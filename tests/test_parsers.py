"""T1.4 tests: pullers/parsers/ — staged CSV rows -> typed tables.

Fixtures are the REAL export files in data/samples/ (read-only, never
modified, git-ignored). Ground-truth row counts and metric sums were measured
directly from those files (2026-07-02) and live in the git-ignored
tests/ground_truth_local.py. File quirks the parsers must survive:

- megaphone CSV: comma-formatted ints, 'December 23, 2024' dates,
  'NNN. ' title prefixes
- spotify daily CSV: UTF-8 BOM, M/D/YYYY dates
- spotify per-episode CSV: NO id column
- apple CSV: includes an epoch-zero (1969-12-31) release-date artifact

HARD RULE: every test uses its own temporary database (tmp_path) — NEVER
the shared data/db/podcast.sqlite.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from pullers.db import connect
from pullers.normalize import normalize_title
from pullers.parsers import parse_all
from pullers.parsers.apple_csv import parse_apple
from pullers.parsers.common import (
    BackfillParseError,
    latest_csv_batches,
    parse_date_long,
    parse_date_mdy,
    parse_int,
    release_date_from_export,
)
from pullers.parsers.megaphone_csv import parse_megaphone
from pullers.parsers.spotify_csv import (
    parse_spotify_episode_totals,
    parse_spotify_show_daily,
)
from pullers.staging import read_csv_records, stage_file

REPO_ROOT = Path(__file__).resolve().parent.parent
SAMPLES = REPO_ROOT / "data" / "samples"
MEGAPHONE_CSV = SAMPLES / "megaphone" / "Custom report 2024-01-01 - 2026-07-01.csv"
SPOTIFY_DAILY_CSV = SAMPLES / "spotify" / "TheONEThing_Performance_all-time.csv"
SPOTIFY_EPISODE_CSV = SAMPLES / "spotify" / "2015-05-01_to_2026-07-01.csv"
APPLE_CSV = SAMPLES / "apple" / "2026-05-02_2026-06-30_the-one-thing.csv"

# Ground truth measured from the real (git-ignored) sample files lives in the
# equally git-ignored tests/ground_truth_local.py — the sums are the show's
# actual business metrics. Public checkouts have neither the samples nor the
# totals; every test that needs them already skips when the files are absent.
try:
    from tests.ground_truth_local import (
        APPLE_ROWS,
        MEGAPHONE_DOWNLOADS_TOTAL,
        MEGAPHONE_ROWS,
        SPOTIFY_DAILY_ROWS,
        SPOTIFY_EPISODE_ROWS,
        SPOTIFY_PLAYS_TOTAL,
    )
except ImportError:  # public checkout — sample-dependent tests skip anyway
    MEGAPHONE_ROWS = MEGAPHONE_DOWNLOADS_TOTAL = 0
    SPOTIFY_DAILY_ROWS = SPOTIFY_PLAYS_TOTAL = SPOTIFY_EPISODE_ROWS = APPLE_ROWS = 0


# ── fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def migrated_db(tmp_path: Path) -> Path:
    """A fresh temp database with ALL migrations applied via the Node runner."""
    db_path = tmp_path / "test.sqlite"
    subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return db_path


@pytest.fixture()
def conn(migrated_db: Path):
    connection = connect(migrated_db)
    yield connection
    connection.close()


def insert_show(conn: sqlite3.Connection, title: str = "The ONE Thing") -> int:
    cursor = conn.execute("INSERT INTO shows (title) VALUES (?)", (title,))
    conn.commit()
    return cursor.lastrowid


def insert_episode(
    conn: sqlite3.Connection,
    show_id: int,
    title: str,
    release_date: str | None,
    *,
    status: str = "known",
    megaphone_episode_id: str | None = None,
    megaphone_guid: str | None = None,
) -> int:
    cursor = conn.execute(
        "INSERT INTO episodes (show_id, title, normalized_title, release_date,"
        " release_date_status, megaphone_episode_id, megaphone_guid)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            show_id,
            title,
            normalize_title(title),
            release_date,
            status,
            megaphone_episode_id,
            megaphone_guid,
        ),
    )
    return cursor.lastrowid


def insert_link(
    conn: sqlite3.Connection,
    episode_id: int,
    platform: str,
    external_id: str | None = None,
    *,
    needs_review: int = 0,
) -> None:
    conn.execute(
        "INSERT INTO episode_platform_link (episode_id, platform, external_id,"
        " match_method, match_confidence, needs_review, matched_at)"
        " VALUES (?, ?, ?, 'exact_id', 1.0, ?, '2026-07-02T00:00:00Z')",
        (episode_id, platform, external_id, needs_review),
    )


def seed_registry_from_megaphone_csv(conn: sqlite3.Connection) -> int:
    """A registry the way T1.5 leaves it: one show, one episode + exact-id
    megaphone link per row of the real Megaphone export."""
    show_id = insert_show(conn)
    _header, records = read_csv_records(MEGAPHONE_CSV)
    for record in records:
        episode_id = insert_episode(
            conn,
            show_id,
            record["EPISODE TITLE"],
            parse_date_long(
                record["PUBLISHED DATE"],
                field="PUBLISHED DATE",
                file_name="seed",
                row_number=0,
            ),
            megaphone_episode_id=record["EPISODE ID"],
        )
        insert_link(conn, episode_id, "megaphone", record["EPISODE ID"])
    conn.commit()
    return show_id


def stage(conn: sqlite3.Connection, path: Path) -> int:
    """Stage one real sample file; returns its ingestion batch id."""
    result = stage_file(conn, path, SAMPLES)
    assert result.batch_id is not None, result
    return result.batch_id


def one_batch(conn: sqlite3.Connection, file_name_fragment: str):
    batches = [
        b for b in latest_csv_batches(conn) if file_name_fragment in b.file_name
    ]
    assert len(batches) == 1, f"expected one batch matching {file_name_fragment!r}"
    return batches[0]


# ── field parsing (Implementation Gotchas) ───────────────────────────────────


class TestFieldParsing:
    def test_comma_formatted_int_from_real_megaphone_row(self):
        _header, records = read_csv_records(MEGAPHONE_CSV)
        first = records[0]
        assert first["DOWNLOADS"] == "24,965"  # the raw export really is this
        assert parse_int(first["DOWNLOADS"], "DOWNLOADS", "m.csv", 1) == 24965

    def test_plain_int_and_zero(self):
        assert parse_int("0", "PLAYS", "m.csv", 1) == 0
        assert parse_int("1234", "plays", "s.csv", 2) == 1234

    def test_bad_int_is_a_plain_language_error(self):
        with pytest.raises(BackfillParseError) as excinfo:
            parse_int("12x4", "DOWNLOADS", "megaphone/report.csv", 7)
        message = str(excinfo.value)
        assert "DOWNLOADS" in message
        assert "megaphone/report.csv" in message
        assert "row 7" in message

    def test_long_date_december_23_2024(self):
        assert (
            parse_date_long("December 23, 2024", field="PUBLISHED DATE",
                            file_name="m.csv", row_number=1)
            == "2024-12-23"
        )

    def test_long_date_invalid_is_actionable(self):
        with pytest.raises(BackfillParseError) as excinfo:
            parse_date_long("23/12/2024", field="PUBLISHED DATE",
                            file_name="m.csv", row_number=3)
        assert "PUBLISHED DATE" in str(excinfo.value)

    def test_mdy_dates_single_and_double_digit(self):
        assert parse_date_mdy("1/2/2017", field="Date",
                              file_name="s.csv", row_number=1) == "2017-01-02"
        assert parse_date_mdy("12/31/2024", field="Date",
                              file_name="s.csv", row_number=1) == "2024-12-31"

    def test_epoch_zero_release_date_is_unknown_artifact(self):
        assert release_date_from_export("1969-12-31") == (None, "unknown_artifact")
        assert release_date_from_export("") == (None, "unknown_artifact")
        assert release_date_from_export("2020-06-22") == ("2020-06-22", "known")


# ── Megaphone parser ─────────────────────────────────────────────────────────


class TestMegaphoneParser:
    def test_totals_reconcile_with_ground_truth(self, conn):
        seed_registry_from_megaphone_csv(conn)
        batch_id = stage(conn, MEGAPHONE_CSV)
        result = parse_megaphone(conn, one_batch(conn, "megaphone/"))

        assert result.rows_written == MEGAPHONE_ROWS
        assert result.rows_skipped_unmatched == 0
        count, downloads, batches = conn.execute(
            "SELECT COUNT(*), SUM(downloads), COUNT(DISTINCT ingestion_batch_id)"
            " FROM megaphone_episode_total"
        ).fetchone()
        assert count == MEGAPHONE_ROWS
        assert downloads == MEGAPHONE_DOWNLOADS_TOTAL
        assert batches == 1
        only_batch = conn.execute(
            "SELECT DISTINCT ingestion_batch_id FROM megaphone_episode_total"
        ).fetchone()[0]
        assert only_batch == batch_id

    def test_report_window_parsed_from_file_name(self, conn):
        seed_registry_from_megaphone_csv(conn)
        stage(conn, MEGAPHONE_CSV)
        parse_megaphone(conn, one_batch(conn, "megaphone/"))
        period_start, period_end = conn.execute(
            "SELECT DISTINCT period_start, period_end FROM megaphone_episode_total"
        ).fetchone()
        assert (period_start, period_end) == ("2024-01-01", "2026-07-01")

    def test_reparse_overwrites_never_duplicates(self, conn):
        seed_registry_from_megaphone_csv(conn)
        stage(conn, MEGAPHONE_CSV)
        batch = one_batch(conn, "megaphone/")
        parse_megaphone(conn, batch)
        # Corrupt one value, re-parse: the correct value must come back and
        # the row count must not grow.
        conn.execute("UPDATE megaphone_episode_total SET downloads = 1")
        conn.commit()
        parse_megaphone(conn, batch)
        count, downloads = conn.execute(
            "SELECT COUNT(*), SUM(downloads) FROM megaphone_episode_total"
        ).fetchone()
        assert count == MEGAPHONE_ROWS
        assert downloads == MEGAPHONE_DOWNLOADS_TOTAL

    def test_rows_without_a_registry_match_are_skipped_and_counted(self, conn):
        seed_registry_from_megaphone_csv(conn)
        # Break one link: that CSV row must be skipped, not guessed.
        conn.execute(
            "DELETE FROM episode_platform_link WHERE platform = 'megaphone'"
            " AND external_id = (SELECT megaphone_episode_id FROM episodes"
            "                    WHERE megaphone_episode_id IS NOT NULL LIMIT 1)"
        )
        conn.commit()
        stage(conn, MEGAPHONE_CSV)
        result = parse_megaphone(conn, one_batch(conn, "megaphone/"))
        assert result.rows_written == MEGAPHONE_ROWS - 1
        assert result.rows_skipped_unmatched == 1
        assert "registry" in result.detail.lower()


# ── Spotify show-level daily parser ──────────────────────────────────────────


class TestSpotifyShowDaily:
    def test_daily_series_reconciles_with_ground_truth(self, conn):
        insert_show(conn)
        batch_id = stage(conn, SPOTIFY_DAILY_CSV)
        result = parse_spotify_show_daily(conn, one_batch(conn, "Performance"))

        assert result.rows_written == SPOTIFY_DAILY_ROWS
        count, plays, first, last = conn.execute(
            "SELECT COUNT(*), SUM(plays), MIN(metric_date), MAX(metric_date)"
            " FROM spotify_show_daily"
        ).fetchone()
        assert count == SPOTIFY_DAILY_ROWS
        assert plays == SPOTIFY_PLAYS_TOTAL
        # M/D/YYYY converted to ISO — sortable, boundary-comparable dates.
        assert first == "2017-01-02"
        assert last == "2026-07-01"
        assert conn.execute(
            "SELECT COUNT(*) FROM spotify_show_daily WHERE ingestion_batch_id != ?",
            (batch_id,),
        ).fetchone()[0] == 0

    def test_reparse_is_idempotent(self, conn):
        insert_show(conn)
        stage(conn, SPOTIFY_DAILY_CSV)
        batch = one_batch(conn, "Performance")
        parse_spotify_show_daily(conn, batch)
        parse_spotify_show_daily(conn, batch)
        count = conn.execute("SELECT COUNT(*) FROM spotify_show_daily").fetchone()[0]
        assert count == SPOTIFY_DAILY_ROWS

    def test_no_show_in_registry_is_an_actionable_error(self, conn):
        stage(conn, SPOTIFY_DAILY_CSV)
        with pytest.raises(BackfillParseError) as excinfo:
            parse_spotify_show_daily(conn, one_batch(conn, "Performance"))
        assert "megaphone_api" in str(excinfo.value)  # names the fix command

    def test_two_shows_is_an_error_not_a_guess(self, conn):
        insert_show(conn, "The ONE Thing")
        insert_show(conn, "Some Other Show")
        stage(conn, SPOTIFY_DAILY_CSV)
        with pytest.raises(BackfillParseError):
            parse_spotify_show_daily(conn, one_batch(conn, "Performance"))


# ── Spotify per-episode totals parser ────────────────────────────────────────


class TestSpotifyEpisodeTotals:
    def test_without_matcher_links_every_row_is_skipped_and_counted(self, conn):
        # The matcher (T1.6) has not run: zero spotify links exist yet.
        insert_show(conn)
        stage(conn, SPOTIFY_EPISODE_CSV)
        result = parse_spotify_episode_totals(conn, one_batch(conn, "2015-05-01"))
        assert result.rows_written == 0
        assert result.rows_skipped_unmatched == SPOTIFY_EPISODE_ROWS
        assert "matcher" in result.detail.lower()
        assert conn.execute(
            "SELECT COUNT(*) FROM spotify_episode_total"
        ).fetchone()[0] == 0

    def test_linked_episode_rows_are_written(self, conn):
        show_id = insert_show(conn)
        _header, records = read_csv_records(SPOTIFY_EPISODE_CSV)
        row = records[0]  # real row: name/plays/streams/audience_size/releaseDate
        episode_id = insert_episode(conn, show_id, row["name"], row["releaseDate"])
        insert_link(conn, episode_id, "spotify")
        conn.commit()

        stage(conn, SPOTIFY_EPISODE_CSV)
        result = parse_spotify_episode_totals(conn, one_batch(conn, "2015-05-01"))

        assert result.rows_written == 1
        assert result.rows_skipped_unmatched == SPOTIFY_EPISODE_ROWS - 1
        stored = conn.execute(
            "SELECT plays, streams, audience_size FROM spotify_episode_total"
            " WHERE episode_id = ?",
            (episode_id,),
        ).fetchone()
        assert tuple(stored) == (
            int(row["plays"]),
            int(row["streams"]),
            int(row["audience_size"]),
        )

    def test_needs_review_links_are_excluded(self, conn):
        show_id = insert_show(conn)
        _header, records = read_csv_records(SPOTIFY_EPISODE_CSV)
        row = records[0]
        episode_id = insert_episode(conn, show_id, row["name"], row["releaseDate"])
        insert_link(conn, episode_id, "spotify", needs_review=1)
        conn.commit()

        stage(conn, SPOTIFY_EPISODE_CSV)
        result = parse_spotify_episode_totals(conn, one_batch(conn, "2015-05-01"))
        assert result.rows_written == 0

    def test_same_title_disambiguated_by_release_date(self, conn):
        show_id = insert_show(conn)
        _header, records = read_csv_records(SPOTIFY_EPISODE_CSV)
        row = records[0]
        # Two linked episodes share the title; only one matches the row's date.
        near = insert_episode(conn, show_id, row["name"], row["releaseDate"])
        far = insert_episode(conn, show_id, row["name"], "2019-01-01")
        insert_link(conn, near, "spotify")
        insert_link(conn, far, "spotify")
        conn.commit()

        stage(conn, SPOTIFY_EPISODE_CSV)
        result = parse_spotify_episode_totals(conn, one_batch(conn, "2015-05-01"))
        assert result.rows_written == 1
        written = conn.execute(
            "SELECT episode_id FROM spotify_episode_total"
        ).fetchall()
        assert [tuple(r) for r in written] == [(near,)]

    def test_truly_ambiguous_rows_are_skipped_never_guessed(self, conn):
        show_id = insert_show(conn)
        _header, records = read_csv_records(SPOTIFY_EPISODE_CSV)
        row = records[0]
        twin_a = insert_episode(conn, show_id, row["name"], row["releaseDate"])
        twin_b = insert_episode(conn, show_id, row["name"], row["releaseDate"])
        insert_link(conn, twin_a, "spotify")
        insert_link(conn, twin_b, "spotify")
        conn.commit()

        stage(conn, SPOTIFY_EPISODE_CSV)
        result = parse_spotify_episode_totals(conn, one_batch(conn, "2015-05-01"))
        assert conn.execute(
            "SELECT COUNT(*) FROM spotify_episode_total"
        ).fetchone()[0] == 0
        assert result.rows_skipped_unmatched == SPOTIFY_EPISODE_ROWS


# ── Apple parser (metadata enrichment only) ──────────────────────────────────


def apple_rows() -> list[dict[str, str]]:
    _header, records = read_csv_records(APPLE_CSV)
    return records


class TestAppleParser:
    def test_guid_matched_rows_enrich_apple_episode_id_and_link(self, conn):
        show_id = insert_show(conn)
        rows = apple_rows()
        normal = rows[0]  # a regular row with a real GUID + known date
        episode_id = insert_episode(
            conn,
            show_id,
            normal["Episode Title"],
            normal["Release Date"],
            megaphone_guid=normal["Episode GUID"],
        )
        conn.commit()

        stage(conn, APPLE_CSV)
        result = parse_apple(conn, one_batch(conn, "apple/"))

        assert result.rows_written == 1
        assert result.rows_skipped_unmatched == APPLE_ROWS - 1
        apple_id = conn.execute(
            "SELECT apple_episode_id FROM episodes WHERE id = ?", (episode_id,)
        ).fetchone()[0]
        assert apple_id == normal["Episode ID"]
        link = conn.execute(
            "SELECT external_id, match_method, match_confidence, needs_review"
            " FROM episode_platform_link WHERE episode_id = ? AND platform='apple'",
            (episode_id,),
        ).fetchone()
        assert tuple(link) == (normal["Episode ID"], "guid", 1.0, 0)

    def test_episode_249_epoch_zero_never_becomes_a_1969_date(self, conn):
        """F3 AC-5: the real epoch-zero artifact row (episode 249) must end as
        release_date NULL + release_date_status='unknown_artifact'."""
        rows = apple_rows()
        artifact = [
            r for r in rows
            if r["Episode Number"] == "249" and r["Release Date"] == "1969-12-31"
        ]
        assert len(artifact) == 1, "the real file carries exactly one artifact row"
        artifact_row = artifact[0]

        show_id = insert_show(conn)
        # Registry knows this feed item only by GUID; its date is unknown
        # (that is exactly what an epoch-zero pubdate produces upstream).
        episode_id = insert_episode(
            conn,
            show_id,
            artifact_row["Episode Title"],
            None,
            status="unknown_artifact",
            megaphone_guid=artifact_row["Episode GUID"],
        )
        conn.commit()

        stage(conn, APPLE_CSV)
        parse_apple(conn, one_batch(conn, "apple/"))

        release_date, status = conn.execute(
            "SELECT release_date, release_date_status FROM episodes WHERE id = ?",
            (episode_id,),
        ).fetchone()
        assert release_date is None
        assert status == "unknown_artifact"

    def test_apple_date_fills_a_registry_unknown_date(self, conn):
        show_id = insert_show(conn)
        rows = apple_rows()
        normal = rows[0]
        episode_id = insert_episode(
            conn,
            show_id,
            normal["Episode Title"],
            None,
            status="unknown_artifact",
            megaphone_guid=normal["Episode GUID"],
        )
        conn.commit()

        stage(conn, APPLE_CSV)
        parse_apple(conn, one_batch(conn, "apple/"))

        release_date, status = conn.execute(
            "SELECT release_date, release_date_status FROM episodes WHERE id = ?",
            (episode_id,),
        ).fetchone()
        assert release_date == normal["Release Date"]
        assert status == "known"

    def test_apple_never_overwrites_a_known_registry_date(self, conn):
        show_id = insert_show(conn)
        rows = apple_rows()
        normal = rows[0]
        # Registry (Megaphone) already knows a date — it stays authoritative.
        episode_id = insert_episode(
            conn,
            show_id,
            normal["Episode Title"],
            "2020-01-01",
            megaphone_guid=normal["Episode GUID"],
        )
        conn.commit()

        stage(conn, APPLE_CSV)
        parse_apple(conn, one_batch(conn, "apple/"))

        release_date = conn.execute(
            "SELECT release_date FROM episodes WHERE id = ?", (episode_id,)
        ).fetchone()[0]
        assert release_date == "2020-01-01"

    def test_reparse_is_idempotent(self, conn):
        show_id = insert_show(conn)
        rows = apple_rows()
        insert_episode(
            conn,
            show_id,
            rows[0]["Episode Title"],
            rows[0]["Release Date"],
            megaphone_guid=rows[0]["Episode GUID"],
        )
        conn.commit()
        stage(conn, APPLE_CSV)
        batch = one_batch(conn, "apple/")
        parse_apple(conn, batch)
        parse_apple(conn, batch)
        links = conn.execute(
            "SELECT COUNT(*) FROM episode_platform_link WHERE platform='apple'"
        ).fetchone()[0]
        assert links == 1


# ── parse_all wiring ─────────────────────────────────────────────────────────


class TestParseAll:
    def test_dispatches_every_real_file_to_the_right_table(self, conn, tmp_path):
        seed_registry_from_megaphone_csv(conn)
        for path in (MEGAPHONE_CSV, SPOTIFY_DAILY_CSV, SPOTIFY_EPISODE_CSV,
                     APPLE_CSV):
            stage(conn, path)

        results = parse_all(conn, log_dir=tmp_path)

        by_file = {r.file_name: r for r in results}
        assert len(by_file) == 4
        assert by_file[
            "megaphone/Custom report 2024-01-01 - 2026-07-01.csv"
        ].table == "megaphone_episode_total"
        assert by_file[
            "spotify/TheONEThing_Performance_all-time.csv"
        ].table == "spotify_show_daily"
        assert by_file[
            "spotify/2015-05-01_to_2026-07-01.csv"
        ].table == "spotify_episode_total"
        assert by_file[
            "apple/2026-05-02_2026-06-30_the-one-thing.csv"
        ].table == "episodes"

        # JSONL run log written incrementally.
        logs = list(tmp_path.glob("backfill-parse-*.jsonl"))
        assert len(logs) == 1
        lines = logs[0].read_text().strip().splitlines()
        assert '"run_start"' in lines[0]
        assert '"run_summary"' in lines[-1]

    def test_only_the_latest_batch_per_file_is_parsed(self, conn, tmp_path):
        import json as jsonlib

        insert_show(conn)
        stage(conn, SPOTIFY_DAILY_CSV)
        # A newer export arrives under the same name with only two rows.
        cursor = conn.execute(
            "INSERT INTO ingestion_batches (source, method, file_name,"
            " started_at, row_count) VALUES ('csv_backfill', 'csv_backfill',"
            " 'spotify/TheONEThing_Performance_all-time.csv',"
            " '2026-07-02T00:00:00Z', 2)"
        )
        new_batch = cursor.lastrowid
        for i, (date, plays) in enumerate([("7/2/2026", "10"), ("7/3/2026", "20")]):
            conn.execute(
                "INSERT INTO raw_import_staging (batch_id, source_file,"
                " row_number, raw_json) VALUES (?, ?, ?, ?)",
                (
                    new_batch,
                    "spotify/TheONEThing_Performance_all-time.csv",
                    i + 1,
                    jsonlib.dumps({"Date": date, "Plays": plays, "Audience": "5"}),
                ),
            )
        conn.commit()

        parse_all(conn, log_dir=tmp_path)
        count = conn.execute("SELECT COUNT(*) FROM spotify_show_daily").fetchone()[0]
        assert count == 2  # only the newest batch, not the 3468-row one

    def test_unrecognized_headers_are_reported_not_fatal(self, conn, tmp_path):
        import json as jsonlib

        insert_show(conn)
        cursor = conn.execute(
            "INSERT INTO ingestion_batches (source, method, file_name,"
            " started_at, row_count) VALUES ('csv_backfill', 'csv_backfill',"
            " 'mystery/whoami.csv', '2026-07-02T00:00:00Z', 1)"
        )
        conn.execute(
            "INSERT INTO raw_import_staging (batch_id, source_file, row_number,"
            " raw_json) VALUES (?, 'mystery/whoami.csv', 1, ?)",
            (cursor.lastrowid, jsonlib.dumps({"Foo": "1", "Bar": "2"})),
        )
        conn.commit()

        results = parse_all(conn, log_dir=tmp_path)
        assert len(results) == 1
        assert results[0].status == "skipped_unrecognized"
        assert "header" in results[0].detail.lower()


# ── end-to-end: scripts/backfill.py (staging + parse stages) ────────────────


class TestBackfillCli:
    def test_full_backfill_twice_is_idempotent_and_reconciles(
        self, migrated_db: Path, tmp_path: Path
    ):
        seed_conn = connect(migrated_db)
        seed_registry_from_megaphone_csv(seed_conn)
        seed_conn.close()

        def run_backfill():
            return subprocess.run(
                [
                    sys.executable,
                    "scripts/backfill.py",
                    "--source=all",
                    f"--db={migrated_db}",
                    f"--log-dir={tmp_path}",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )

        def table_counts(conn):
            return {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in (
                    "raw_import_staging",
                    "ingestion_batches",
                    "megaphone_episode_total",
                    "spotify_show_daily",
                    "spotify_episode_total",
                    "episodes",
                )
            }

        first = run_backfill()
        assert first.returncode == 0, first.stderr
        check = connect(migrated_db)
        counts_after_first = table_counts(check)

        second = run_backfill()
        assert second.returncode == 0, second.stderr
        counts_after_second = table_counts(check)
        assert counts_after_second == counts_after_first  # PRD F1 idempotency

        downloads = check.execute(
            "SELECT SUM(downloads) FROM megaphone_episode_total"
        ).fetchone()[0]
        plays = check.execute(
            "SELECT SUM(plays) FROM spotify_show_daily"
        ).fetchone()[0]
        episodes = check.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
        check.close()
        assert downloads == MEGAPHONE_DOWNLOADS_TOTAL
        assert plays == SPOTIFY_PLAYS_TOTAL
        assert episodes == MEGAPHONE_ROWS

        # The CLI reports the parse stage in plain language.
        assert "spotify" in first.stdout.lower()
        assert (
            f"{SPOTIFY_PLAYS_TOTAL:,}" in first.stdout
            or str(SPOTIFY_PLAYS_TOTAL) in first.stdout
        )
