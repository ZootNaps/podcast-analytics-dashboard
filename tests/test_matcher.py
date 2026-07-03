"""T1.6 tests for pullers/matcher.py — episode-identity confidence ladder.

Spotify's per-episode export has NO episode ID (name + releaseDate only), so
the matcher joins those rows onto the Megaphone-built episode registry:

  Rung 1: exact normalized-title match + release date within ±1 day
          → auto-match, confidence 0.95
  Rung 2: title similarity ≥ 0.90 among ±1-day candidates, with a unique
          best (margin ≥ 0.05) → auto-match at that similarity
  Rung 3: everything else → needs_review=1 (queued, excluded from blends)

Episodes whose release_date_status != 'known' NEVER auto-match by date.
Manual confirm/reject set match_method='manual' (the review UI calls these).

HARD RULE: every test uses its own temporary database (tmp_path) — NEVER the
shared data/db/podcast.sqlite.
"""

import json
import os
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from pullers.matcher import (
    EXACT_CONFIDENCE,
    SIMILARITY_THRESHOLD,
    Episode,
    confirm_match,
    is_unique_best,
    match_spotify_row,
    parse_release_date,
    reject_match,
    run_matcher,
    title_similarity,
)
from pullers.normalize import normalize_title

REPO_ROOT = Path(__file__).resolve().parent.parent


# ── Helpers ──────────────────────────────────────────────────────────────────


def ep(
    id: int,
    title: str,
    release_date: str | None,
    status: str = "known",
) -> Episode:
    """Build a registry Episode the way megaphone_api.py would store it."""
    return Episode(
        id=id,
        title=title,
        normalized_title=normalize_title(title),
        release_date=date.fromisoformat(release_date) if release_date else None,
        release_date_status=status,
    )


@pytest.fixture()
def migrated_db(tmp_path: Path) -> Path:
    """A fresh temp database with migration 001 applied via the Node runner."""
    db_path = tmp_path / "test.sqlite"
    subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return db_path


def open_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def seed_registry(conn: sqlite3.Connection, episodes: list[dict]) -> None:
    """Insert a show plus registry episodes (schema: migration 001)."""
    conn.execute("INSERT INTO shows (id, title) VALUES (1, 'The ONE Thing')")
    for e in episodes:
        conn.execute(
            "INSERT INTO episodes (id, show_id, title, normalized_title,"
            " release_date, release_date_status, megaphone_episode_id)"
            " VALUES (?, 1, ?, ?, ?, ?, ?)",
            (
                e["id"],
                e["title"],
                normalize_title(e["title"]),
                e.get("release_date"),
                e.get("status", "known"),
                f"mp-{e['id']}",
            ),
        )
    conn.commit()


def stage_rows(
    conn: sqlite3.Connection,
    rows: list[dict],
    source_file: str = "spotify/2015-05-01_to_2026-07-01.csv",
) -> int:
    """Stage raw rows exactly the way pullers/staging.py stores them."""
    cursor = conn.execute(
        "INSERT INTO ingestion_batches (source, method, file_name, started_at,"
        " row_count) VALUES ('csv_backfill', 'csv_backfill', ?,"
        " '2026-07-02T00:00:00Z', ?)",
        (source_file, len(rows)),
    )
    batch_id = cursor.lastrowid
    conn.executemany(
        "INSERT INTO raw_import_staging (batch_id, source_file, row_number, raw_json)"
        " VALUES (?, ?, ?, ?)",
        [
            (batch_id, source_file, n, json.dumps(row, ensure_ascii=False))
            for n, row in enumerate(rows, start=1)
        ],
    )
    conn.commit()
    return batch_id


def spotify_row(name: str, release_date: str) -> dict:
    """One row shaped like the real per-episode export."""
    return {
        "name": name,
        "plays": "100",
        "streams": "90",
        "audience_size": "80",
        "releaseDate": release_date,
    }


def spotify_links(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT rowid AS link_id, * FROM episode_platform_link"
        " WHERE platform = 'spotify' ORDER BY episode_id"
    ).fetchall()


def spotify_matched_ids(conn: sqlite3.Connection) -> set[int]:
    return {
        r[0]
        for r in conn.execute("SELECT id FROM episodes WHERE spotify_matched = 1")
    }


# ── parse_release_date ───────────────────────────────────────────────────────


class TestParseReleaseDate:
    def test_iso_format(self) -> None:
        assert parse_release_date("2026-06-29") == date(2026, 6, 29)

    def test_us_slash_format(self) -> None:
        # The Spotify daily export uses M/D/YYYY; tolerate it here too.
        assert parse_release_date("1/2/2017") == date(2017, 1, 2)

    def test_garbage_and_empty_return_none(self) -> None:
        assert parse_release_date("not a date") is None
        assert parse_release_date("") is None
        assert parse_release_date(None) is None


# ── The confidence ladder (pure logic, no DB) ────────────────────────────────


class TestExactRung:
    def test_exact_title_and_date_auto_matches_at_095(self) -> None:
        episodes = [
            ep(1, "484. The Key to Gary Keller's Extraordinary Success", "2024-12-23"),
            ep(2, "485. Something Completely Different", "2024-12-30"),
        ]
        result = match_spotify_row(
            "The Key to Gary Keller's Extraordinary Success",
            date(2024, 12, 23),
            episodes,
        )
        assert result.episode is not None and result.episode.id == 1
        assert result.method == "fuzzy_title_date"
        assert result.confidence == EXACT_CONFIDENCE == 0.95
        assert result.needs_review is False

    @pytest.mark.parametrize("row_date", [date(2024, 12, 22), date(2024, 12, 24)])
    def test_exact_title_within_one_day_auto_matches(self, row_date: date) -> None:
        episodes = [ep(1, "484. The Key to Success", "2024-12-23")]
        result = match_spotify_row("The Key to Success", row_date, episodes)
        assert result.episode is not None and result.episode.id == 1
        assert result.confidence == EXACT_CONFIDENCE

    def test_exact_title_but_date_off_by_two_days_goes_to_review(self) -> None:
        episodes = [ep(1, "484. The Key to Success", "2024-12-23")]
        result = match_spotify_row("The Key to Success", date(2024, 12, 25), episodes)
        assert result.needs_review is True

    def test_two_exact_candidates_within_window_are_ambiguous(self) -> None:
        # Rerun aired a day apart — same title twice inside the ±1d window.
        episodes = [
            ep(1, "How Billionaires Set Goals Part 1", "2019-05-06"),
            ep(2, "999. How Billionaires Set Goals Part 1", "2019-05-07"),
        ]
        result = match_spotify_row(
            "How Billionaires Set Goals Part 1", date(2019, 5, 6), episodes
        )
        assert result.needs_review is True

    def test_rerun_years_apart_disambiguates_by_date(self) -> None:
        episodes = [
            ep(1, "How Billionaires Set Goals Part 1", "2019-05-06"),
            ep(2, "How Billionaires Set Goals Part 1", "2023-08-14"),
        ]
        result = match_spotify_row(
            "How Billionaires Set Goals Part 1", date(2023, 8, 14), episodes
        )
        assert result.episode is not None and result.episode.id == 2
        assert result.confidence == EXACT_CONFIDENCE
        assert result.needs_review is False


class TestFuzzyRung:
    def test_similar_title_within_window_auto_matches_at_similarity(self) -> None:
        # Punctuation/word tweaks survive: similarity ≥ 0.90 but not exact.
        habits = "158. Atomic Habits: An Easy & Proven Way to Build Good Habits"
        episodes = [
            ep(1, habits, "2018-09-17"),
            ep(2, "159. A Totally Unrelated Episode About Real Estate", "2018-09-24"),
        ]
        result = match_spotify_row(
            "Atomic Habits: An Easy and Proven Way to Build Good Habits",
            date(2018, 9, 17),
            episodes,
        )
        assert result.episode is not None and result.episode.id == 1
        assert result.method == "fuzzy_title_date"
        assert SIMILARITY_THRESHOLD <= result.confidence < 1.0
        assert result.needs_review is False

    def test_low_similarity_goes_to_review(self) -> None:
        episodes = [ep(1, "A Show About Gardening", "2020-01-06")]
        result = match_spotify_row(
            "Quarterly Finance Deep Dive", date(2020, 1, 6), episodes
        )
        assert result.needs_review is True
        assert result.episode is None or result.confidence < SIMILARITY_THRESHOLD

    def test_no_candidate_in_date_window_goes_to_review(self) -> None:
        episodes = [ep(1, "The Power of Habit", "2020-01-06")]
        result = match_spotify_row("The Power of Habit", date(2021, 6, 1), episodes)
        assert result.needs_review is True

    def test_is_unique_best_margin(self) -> None:
        a, b = ep(1, "A", "2020-01-01"), ep(2, "B", "2020-01-01")
        assert is_unique_best([(a, 0.96), (b, 0.90)], margin=0.05) is True
        assert is_unique_best([(a, 0.96), (b, 0.93)], margin=0.05) is False
        assert is_unique_best([(a, 0.96)], margin=0.05) is True

    def test_title_similarity_bounds(self) -> None:
        assert title_similarity("same words", "same words") == 1.0
        assert 0.0 <= title_similarity("aaaa", "zzzz") < 0.5


class TestUnknownDates:
    def test_unreliable_registry_date_never_auto_matches(self) -> None:
        # Even with the date column populated, status != 'known' disqualifies.
        episodes = [
            ep(1, "The Epoch Zero Episode", "2024-05-01", status="unknown_artifact")
        ]
        result = match_spotify_row("The Epoch Zero Episode", date(2024, 5, 1), episodes)
        assert result.needs_review is True

    def test_null_registry_date_never_auto_matches(self) -> None:
        episodes = [ep(1, "The Dateless Episode", None, status="unknown_artifact")]
        result = match_spotify_row("The Dateless Episode", date(2024, 5, 1), episodes)
        assert result.needs_review is True

    def test_row_without_parseable_date_never_auto_matches(self) -> None:
        episodes = [ep(1, "A Perfectly Normal Episode", "2024-05-01")]
        result = match_spotify_row("A Perfectly Normal Episode", None, episodes)
        assert result.needs_review is True


# ── run_matcher: end-to-end against a migrated temp DB ───────────────────────


class TestRunMatcher:
    def test_auto_match_writes_link_and_sets_spotify_matched(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn,
            [
                {"id": 1, "title": "100. First Episode", "release_date": "2020-01-06"},
                {"id": 2, "title": "101. Second Episode", "release_date": "2020-01-13"},
            ],
        )
        stage_rows(
            conn,
            [
                spotify_row("First Episode", "2020-01-06"),
                spotify_row("Second Episode", "2020-01-13"),
            ],
        )
        report = run_matcher(conn)

        links = spotify_links(conn)
        assert [link["episode_id"] for link in links] == [1, 2]
        for link in links:
            assert link["platform"] == "spotify"
            assert link["external_id"] is None
            assert link["match_method"] == "fuzzy_title_date"
            assert link["match_confidence"] == EXACT_CONFIDENCE
            assert link["needs_review"] == 0
            assert link["matched_at"]
        assert spotify_matched_ids(conn) == {1, 2}
        assert report.auto_matched == 2
        assert report.needs_review == 0

    def test_ambiguous_row_queues_for_review_and_stays_unmatched(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn,
            [
                {"id": 1, "title": "Goal Setting Special",
                 "release_date": "2019-05-06"},
                {"id": 2, "title": "Goal Setting Special",
                 "release_date": "2019-05-07"},
            ],
        )
        stage_rows(conn, [spotify_row("Goal Setting Special", "2019-05-06")])
        report = run_matcher(conn)

        links = spotify_links(conn)
        assert len(links) == 1
        assert links[0]["needs_review"] == 1
        assert spotify_matched_ids(conn) == set()  # excluded from blends
        assert report.auto_matched == 0
        assert report.needs_review == 1

    def test_duplicate_identical_rows_collapse_to_one_auto_link(
        self, migrated_db: Path
    ) -> None:
        # The REAL export lists "158. Atomic Habits…" twice with the same date.
        conn = open_db(migrated_db)
        seed_registry(
            conn,
            [{"id": 1, "title": "158. Atomic Habits", "release_date": "2018-09-17"}],
        )
        stage_rows(
            conn,
            [
                spotify_row("Atomic Habits", "2018-09-17"),
                spotify_row("Atomic Habits", "2018-09-17"),
            ],
        )
        report = run_matcher(conn)

        links = spotify_links(conn)
        assert len(links) == 1
        assert links[0]["needs_review"] == 0
        assert spotify_matched_ids(conn) == {1}
        assert report.auto_matched == 1
        assert report.duplicate_rows == 1

    def test_conflicting_rows_claiming_same_episode_are_demoted_to_review(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn,
            [{"id": 1, "title": "The Power of Focus in Your Life",
              "release_date": "2020-03-02"}],
        )
        stage_rows(
            conn,
            [
                # Exact rung claim…
                spotify_row("The Power of Focus in Your Life", "2020-03-02"),
                # …and a DIFFERENT row whose fuzzy match lands on the same episode.
                spotify_row("The Power of Focus in Your Own Life", "2020-03-03"),
            ],
        )
        report = run_matcher(conn)

        links = spotify_links(conn)
        assert len(links) == 1
        assert links[0]["needs_review"] == 1  # never silently mis-join
        assert spotify_matched_ids(conn) == set()
        assert report.auto_matched == 0

    def test_rerun_is_idempotent(self, migrated_db: Path) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn, [{"id": 1, "title": "1. Hello World", "release_date": "2020-01-06"}]
        )
        stage_rows(conn, [spotify_row("Hello World", "2020-01-06")])
        run_matcher(conn)
        first = [tuple(link) for link in spotify_links(conn)]
        run_matcher(conn)
        second = [tuple(link) for link in spotify_links(conn)]
        assert len(second) == 1
        # Same link row (ignoring matched_at, the last column before rowid
        # ordering) — compare identity-defining columns explicitly.
        keep = ["episode_id", "platform", "external_id", "match_method",
                "match_confidence", "needs_review"]
        rows1 = [{k: link[k] for k in keep} for link in spotify_links(conn)]
        run_matcher(conn)
        rows2 = [{k: link[k] for k in keep} for link in spotify_links(conn)]
        assert rows1 == rows2 and len(first) == len(second)

    def test_only_per_episode_spotify_rows_are_consumed(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn, [{"id": 1, "title": "1. Hello World", "release_date": "2017-01-02"}]
        )
        # Show-level daily rows (Date/Plays/Audience) must be ignored.
        stage_rows(
            conn,
            [{"Date": "1/2/2017", "Plays": "0", "Audience": "0"}],
            source_file="spotify/TheONEThing_Performance_all-time.csv",
        )
        # Non-Spotify files must be ignored too.
        stage_rows(
            conn,
            [{"Episodes": "Hello World", "DOWNLOADS": "24,965"}],
            source_file="megaphone/Custom report.csv",
        )
        stage_rows(conn, [spotify_row("Hello World", "2017-01-02")])
        report = run_matcher(conn)
        assert report.staged_rows == 1
        assert report.auto_matched == 1

    def test_only_latest_batch_per_file_is_consumed(self, migrated_db: Path) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn,
            [
                {"id": 1, "title": "1. Old Cut", "release_date": "2020-01-06"},
                {"id": 2, "title": "2. New Cut", "release_date": "2020-06-01"},
            ],
        )
        stage_rows(conn, [spotify_row("Old Cut", "2020-01-06")])
        stage_rows(conn, [spotify_row("New Cut", "2020-06-01")])  # re-export
        report = run_matcher(conn)
        assert report.staged_rows == 1
        links = spotify_links(conn)
        assert [link["episode_id"] for link in links] == [2]

    def test_empty_registry_fails_with_plain_language_error(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        # Staging exists but the registry was never synced.
        conn.execute("INSERT INTO shows (id, title) VALUES (1, 'The ONE Thing')")
        stage_rows(conn, [spotify_row("Hello World", "2020-01-06")])
        with pytest.raises(ValueError, match="megaphone_api"):
            run_matcher(conn)

    def test_no_staged_rows_fails_with_plain_language_error(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn, [{"id": 1, "title": "1. Hello World", "release_date": "2020-01-06"}]
        )
        with pytest.raises(ValueError, match="backfill"):
            run_matcher(conn)


# ── Manual confirm / reject (the review UI calls these) ──────────────────────


def _seed_review_case(conn: sqlite3.Connection) -> int:
    """Ambiguous pair → one needs_review link; returns its link_id (rowid)."""
    seed_registry(
        conn,
        [
            {"id": 1, "title": "Goal Setting Special", "release_date": "2019-05-06"},
            {"id": 2, "title": "Goal Setting Special", "release_date": "2019-05-07"},
        ],
    )
    stage_rows(conn, [spotify_row("Goal Setting Special", "2019-05-06")])
    run_matcher(conn)
    links = spotify_links(conn)
    assert len(links) == 1 and links[0]["needs_review"] == 1
    return links[0]["link_id"]


class TestManualReview:
    def test_confirm_sets_manual_method_and_matches_episode(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        link_id = _seed_review_case(conn)
        confirm_match(conn, link_id)
        links = spotify_links(conn)
        assert links[0]["match_method"] == "manual"
        assert links[0]["match_confidence"] == 1.0
        assert links[0]["needs_review"] == 0
        assert spotify_matched_ids(conn) == {links[0]["episode_id"]}

    def test_confirm_with_different_target_moves_the_link(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        link_id = _seed_review_case(conn)
        proposed = spotify_links(conn)[0]["episode_id"]
        other = 2 if proposed == 1 else 1
        confirm_match(conn, link_id, episode_id=other)
        links = spotify_links(conn)
        assert len(links) == 1
        assert links[0]["episode_id"] == other
        assert links[0]["match_method"] == "manual"
        assert spotify_matched_ids(conn) == {other}

    def test_confirm_onto_already_matched_episode_is_a_clear_error(
        self, migrated_db: Path
    ) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn,
            [
                {"id": 1, "title": "Solid Episode", "release_date": "2020-01-06"},
                {"id": 2, "title": "Goal Setting Special",
                 "release_date": "2019-05-06"},
                {"id": 3, "title": "Goal Setting Special",
                 "release_date": "2019-05-07"},
            ],
        )
        stage_rows(
            conn,
            [
                spotify_row("Solid Episode", "2020-01-06"),
                spotify_row("Goal Setting Special", "2019-05-06"),
            ],
        )
        run_matcher(conn)
        review = [
            link for link in spotify_links(conn) if link["needs_review"] == 1
        ][0]
        with pytest.raises(ValueError, match="already"):
            confirm_match(conn, review["link_id"], episode_id=1)

    def test_reject_records_manual_rejection(self, migrated_db: Path) -> None:
        conn = open_db(migrated_db)
        link_id = _seed_review_case(conn)
        reject_match(conn, link_id)
        links = spotify_links(conn)
        assert links[0]["match_method"] == "manual"
        assert links[0]["match_confidence"] == 0.0
        assert links[0]["needs_review"] == 0
        assert spotify_matched_ids(conn) == set()

    def test_unknown_link_id_is_a_clear_error(self, migrated_db: Path) -> None:
        conn = open_db(migrated_db)
        with pytest.raises(ValueError, match="[Nn]o.*link"):
            confirm_match(conn, 99999)
        with pytest.raises(ValueError, match="[Nn]o.*link"):
            reject_match(conn, 99999)

    def test_rerun_never_clobbers_manual_decisions(self, migrated_db: Path) -> None:
        conn = open_db(migrated_db)
        link_id = _seed_review_case(conn)
        reject_match(conn, link_id)
        run_matcher(conn)  # staged rows still resolve to the same episodes
        links = spotify_links(conn)
        assert len(links) == 1
        assert links[0]["match_method"] == "manual"
        assert links[0]["match_confidence"] == 0.0
        assert spotify_matched_ids(conn) == set()


# ── CLI entry point: uv run python -m pullers.matcher ────────────────────────


class TestCli:
    def test_module_entry_point_runs_and_reports(
        self, migrated_db: Path, tmp_path: Path
    ) -> None:
        conn = open_db(migrated_db)
        seed_registry(
            conn, [{"id": 1, "title": "1. Hello World", "release_date": "2020-01-06"}]
        )
        stage_rows(conn, [spotify_row("Hello World", "2020-01-06")])
        conn.close()

        env = dict(os.environ, PODCAST_DB_PATH=str(migrated_db))
        result = subprocess.run(
            [sys.executable, "-m", "pullers.matcher", "--log-dir", str(tmp_path)],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert "auto-match" in result.stdout.lower()
        # A JSONL log survives the run (incremental result logging).
        logs = list(tmp_path.glob("matcher-*.jsonl"))
        assert len(logs) == 1
        lines = [json.loads(line) for line in logs[0].read_text().splitlines()]
        assert lines[0]["type"] == "run_start"
        assert lines[-1]["type"] == "run_summary"
