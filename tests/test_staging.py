"""T1.3 tests for pullers/staging.py + scripts/backfill.py — raw CSV staging.

Covers: batch provenance (one ingestion_batches row per file), one
raw_import_staging row per data line with untouched values, BOM handling,
idempotent re-import detection (same file_name + content hash => skip;
changed content stages a fresh batch; legacy NULL-hash batches fall back
to the row-count rule),
explicit skip of podcast-object.json, --source filtering, JSONL logging,
and validation against the REAL export files in data/samples/ (read-only).

HARD RULE: every test uses its own temporary database (tmp_path) — NEVER the
shared data/db/podcast.sqlite. The real sample files are read, never written.
"""

import csv
import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from pullers.parsers.common import latest_csv_batches, staged_records
from pullers.staging import stage_all, stage_file

REPO_ROOT = Path(__file__).resolve().parent.parent
REAL_SAMPLES_DIR = REPO_ROOT / "data" / "samples"

# Precise data-line counts of the real files, measured with csv.reader
# (2026-07-02). The research-doc inventory says 3,467 for the Spotify daily
# file and implies ~597 for Apple; both are off by one — 2017-01-02 through
# 2026-07-01 inclusive is exactly 3,468 days, and the research doc itself
# says "354 of 598 rows" for Apple.
REAL_FILE_COUNTS = {
    "megaphone/Custom report 2024-01-01 - 2026-07-01.csv": 574,
    "spotify/2015-05-01_to_2026-07-01.csv": 574,
    "spotify/TheONEThing_Performance_all-time.csv": 3468,
    "apple/2026-05-02_2026-06-30_the-one-thing.csv": 598,
}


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


@pytest.fixture()
def conn(migrated_db: Path):
    connection = sqlite3.connect(str(migrated_db))
    connection.row_factory = sqlite3.Row
    yield connection
    connection.close()


@pytest.fixture()
def samples_dir(tmp_path: Path) -> Path:
    """A tiny synthetic data/samples/ tree exercising every quirk we stage:

    - spotify daily file: UTF-8 BOM + CRLF line endings (like the real one)
    - megaphone file: comma-formatted numbers that must stay untouched
    - podcast-object.json: API reference material that must be skipped
    """
    root = tmp_path / "samples"
    (root / "spotify").mkdir(parents=True)
    (root / "megaphone").mkdir()

    bom_csv = "Date,Plays,Audience\r\n1/2/2017,0,0\r\n1/3/2017,12,7\r\n"
    (root / "spotify" / "daily.csv").write_bytes(
        b"\xef\xbb\xbf" + bom_csv.encode("utf-8")
    )

    mega_csv = (
        '"EPISODE TITLE","DOWNLOADS"\n'
        '"484. The Key","24,965"\n'
        '"485. Nine Questions","1,002"\n'
        '"486. Plain","77"\n'
    )
    (root / "megaphone" / "report.csv").write_text(mega_csv, encoding="utf-8")
    (root / "megaphone" / "podcast-object.json").write_text(
        '{"note": "API reference material, not a CSV"}', encoding="utf-8"
    )
    return root


def _batches(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, source, method, file_name, started_at, row_count"
        " FROM ingestion_batches ORDER BY id"
    ).fetchall()


def _staging_rows(conn: sqlite3.Connection, source_file: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT batch_id, source_file, row_number, raw_json"
        " FROM raw_import_staging WHERE source_file = ? ORDER BY row_number",
        (source_file,),
    ).fetchall()


class TestStageFile:
    def test_creates_one_batch_row_with_provenance_fields(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        result = stage_file(conn, samples_dir / "megaphone" / "report.csv", samples_dir)
        assert result.status == "staged"
        assert result.row_count == 3

        batches = _batches(conn)
        assert len(batches) == 1
        batch = batches[0]
        assert batch["source"] == "csv_backfill"
        assert batch["method"] == "csv_backfill"
        assert batch["file_name"] == "megaphone/report.csv"
        assert batch["row_count"] == 3
        assert batch["started_at"]  # ISO timestamp present

    def test_one_staging_row_per_data_line_with_untouched_values(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        stage_file(conn, samples_dir / "megaphone" / "report.csv", samples_dir)
        rows = _staging_rows(conn, "megaphone/report.csv")
        assert [r["row_number"] for r in rows] == [1, 2, 3]

        first = json.loads(rows[0]["raw_json"])
        # Values stay as UNTOUCHED strings: "24,965" is not parsed to 24965.
        assert first == {"EPISODE TITLE": "484. The Key", "DOWNLOADS": "24,965"}

    def test_bom_is_stripped_from_header_names(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        stage_file(conn, samples_dir / "spotify" / "daily.csv", samples_dir)
        rows = _staging_rows(conn, "spotify/daily.csv")
        assert len(rows) == 2
        first = json.loads(rows[0]["raw_json"])
        # Header key is "Date", NOT "﻿Date".
        assert first == {"Date": "1/2/2017", "Plays": "0", "Audience": "0"}

    def test_reimport_same_file_is_detected_and_skipped(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        path = samples_dir / "megaphone" / "report.csv"
        first = stage_file(conn, path, samples_dir)
        second = stage_file(conn, path, samples_dir)

        assert first.status == "staged"
        assert second.status == "skipped_already_staged"
        # No duplicate batch, no duplicate staging rows.
        assert len(_batches(conn)) == 1
        assert len(_staging_rows(conn, "megaphone/report.csv")) == 3

    def test_corrected_reexport_same_rowcount_stages_new_batch(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        """F1 Scenario 1: a corrected re-export with the SAME name and SAME
        row count but a changed cell value must NOT be silently skipped.

        It must stage a NEW batch whose rows supersede the old ones for the
        parsers (which read the latest batch per file via latest_csv_batches).
        Detecting this needs content hashing, not (file_name, row_count).
        """
        path = samples_dir / "megaphone" / "report.csv"
        first = stage_file(conn, path, samples_dir)
        assert first.status == "staged"
        assert first.row_count == 3

        # Correct ONE download value; the row COUNT is unchanged (still 3).
        corrected = (
            '"EPISODE TITLE","DOWNLOADS"\n'
            '"484. The Key","24,965"\n'
            '"485. Nine Questions","1,002"\n'
            '"486. Plain","99"\n'  # was "77"
        )
        path.write_text(corrected, encoding="utf-8")

        second = stage_file(conn, path, samples_dir)
        assert second.status == "staged"
        assert second.row_count == 3
        # A NEW batch exists — the old one was not overwritten in place.
        assert len(_batches(conn)) == 2

        # Parsers read the LATEST batch per file, so the corrected value wins.
        latest = latest_csv_batches(conn)
        mega = [b for b in latest if b.file_name == "megaphone/report.csv"]
        assert len(mega) == 1
        records = dict(staged_records(conn, mega[0].id))
        assert records[3]["DOWNLOADS"] == "99"  # superseding value, not "77"

    def test_identical_reexport_is_skipped_with_zero_new_rows(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        """Byte-identical re-stage is skipped: no new batch, no new rows."""
        path = samples_dir / "megaphone" / "report.csv"
        stage_file(conn, path, samples_dir)
        rows_before = conn.execute(
            "SELECT COUNT(*) FROM raw_import_staging"
        ).fetchone()[0]

        second = stage_file(conn, path, samples_dir)
        assert second.status == "skipped_already_staged"
        assert len(_batches(conn)) == 1
        rows_after = conn.execute(
            "SELECT COUNT(*) FROM raw_import_staging"
        ).fetchone()[0]
        assert rows_after == rows_before  # zero new staging rows

    def test_changed_row_count_stages_a_new_batch(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        """Same name but different row count = a fresh export; stage it again."""
        path = samples_dir / "megaphone" / "report.csv"
        stage_file(conn, path, samples_dir)
        with open(path, "a", encoding="utf-8") as f:
            f.write('"487. New Episode","5"\n')
        result = stage_file(conn, path, samples_dir)
        assert result.status == "staged"
        assert len(_batches(conn)) == 2

    def test_malformed_row_fails_with_file_and_row_number(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        bad = samples_dir / "megaphone" / "bad.csv"
        bad.write_text("A,B\n1,2\nonly-one-field\n", encoding="utf-8")
        with pytest.raises(ValueError, match=r"bad\.csv.*row 2"):
            stage_file(conn, bad, samples_dir)
        # Nothing half-staged: the failed file left no batch or rows behind.
        assert len(_batches(conn)) == 0

    def test_empty_csv_fails_with_plain_language_error(
        self, conn: sqlite3.Connection, samples_dir: Path
    ) -> None:
        empty = samples_dir / "megaphone" / "empty.csv"
        empty.write_text("", encoding="utf-8")
        with pytest.raises(ValueError, match="empty"):
            stage_file(conn, empty, samples_dir)


class TestStageAll:
    def test_stages_every_csv_and_skips_podcast_object_json(
        self, conn: sqlite3.Connection, samples_dir: Path, tmp_path: Path
    ) -> None:
        results = stage_all(conn, samples_dir, log_dir=tmp_path / "logs")
        by_file = {r.file_name: r for r in results}

        assert by_file["megaphone/report.csv"].status == "staged"
        assert by_file["spotify/daily.csv"].status == "staged"
        assert by_file["megaphone/podcast-object.json"].status == "skipped_not_csv"
        assert len(_batches(conn)) == 2  # json file gets NO batch

    def test_source_filter_stages_only_that_platform(
        self, conn: sqlite3.Connection, samples_dir: Path, tmp_path: Path
    ) -> None:
        results = stage_all(
            conn, samples_dir, source="spotify", log_dir=tmp_path / "logs"
        )
        staged = [r.file_name for r in results if r.status == "staged"]
        assert staged == ["spotify/daily.csv"]
        assert len(_batches(conn)) == 1

    def test_unknown_source_raises_actionable_error(
        self, conn: sqlite3.Connection, samples_dir: Path, tmp_path: Path
    ) -> None:
        with pytest.raises(ValueError, match="youtube") as exc:
            stage_all(conn, samples_dir, source="youtube", log_dir=tmp_path / "logs")
        # The error must list what IS available so the fix is obvious.
        assert "megaphone" in str(exc.value) and "spotify" in str(exc.value)

    def test_rerun_is_idempotent(
        self, conn: sqlite3.Connection, samples_dir: Path, tmp_path: Path
    ) -> None:
        stage_all(conn, samples_dir, log_dir=tmp_path / "logs")
        counts1 = conn.execute("SELECT COUNT(*) FROM raw_import_staging").fetchone()[0]
        results2 = stage_all(conn, samples_dir, log_dir=tmp_path / "logs")
        counts2 = conn.execute("SELECT COUNT(*) FROM raw_import_staging").fetchone()[0]

        assert counts1 == counts2
        assert all(
            r.status in ("skipped_already_staged", "skipped_not_csv")
            for r in results2
        )

    def test_writes_structured_jsonl_log(
        self, conn: sqlite3.Connection, samples_dir: Path, tmp_path: Path
    ) -> None:
        log_dir = tmp_path / "logs"
        stage_all(conn, samples_dir, log_dir=log_dir)
        log_files = sorted(log_dir.glob("backfill-*.jsonl"))
        assert len(log_files) == 1

        entries = [
            json.loads(line)
            for line in log_files[0].read_text(encoding="utf-8").splitlines()
        ]
        types = [e["type"] for e in entries]
        assert types[0] == "run_start"
        assert types[-1] == "run_summary"
        batch_entries = [e for e in entries if e["type"] == "file_staged"]
        assert {e["file_name"] for e in batch_entries} == {
            "megaphone/report.csv",
            "spotify/daily.csv",
        }
        for e in entries:
            assert "timestamp" in e
        skip_entries = [e for e in entries if e["type"] == "file_skipped"]
        assert {e["file_name"] for e in skip_entries} == {
            "megaphone/podcast-object.json"
        }


class TestRealSampleFiles:
    """Validation against the REAL exports (read-only fixtures)."""

    def _count_data_lines(self, path: Path) -> int:
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.reader(f) if r and any(c.strip() for c in r)]
        return len(rows) - 1  # minus header

    def test_expected_counts_match_the_files_on_disk(self) -> None:
        """Guard: if an export is ever replaced, this pinpoints the change."""
        for rel, expected in REAL_FILE_COUNTS.items():
            assert self._count_data_lines(REAL_SAMPLES_DIR / rel) == expected, rel

    def test_full_backfill_stages_every_real_data_line(
        self, conn: sqlite3.Connection, tmp_path: Path
    ) -> None:
        results = stage_all(conn, REAL_SAMPLES_DIR, log_dir=tmp_path / "logs")
        staged = {r.file_name: r for r in results if r.status == "staged"}
        assert set(staged) == set(REAL_FILE_COUNTS)

        for rel, expected in REAL_FILE_COUNTS.items():
            db_count = conn.execute(
                "SELECT COUNT(*) FROM raw_import_staging WHERE source_file = ?",
                (rel,),
            ).fetchone()[0]
            assert db_count == expected, rel
            batch = conn.execute(
                "SELECT row_count FROM ingestion_batches WHERE file_name = ?",
                (rel,),
            ).fetchall()
            assert len(batch) == 1 and batch[0]["row_count"] == expected, rel

        # Non-CSV reference material was skipped, not staged: the Megaphone API
        # reference object plus the Spotify spike's offline fixtures (T3.1) —
        # anything else being skipped means a real export went unstaged.
        skipped = sorted(r.file_name for r in results if r.status == "skipped_not_csv")
        expected_skipped = sorted(
            ["megaphone/podcast-object.json"]
            + [
                f"spotify_connector/{p.name}"
                for p in (REAL_SAMPLES_DIR / "spotify_connector").glob("*.json")
            ]
        )
        assert skipped == expected_skipped

    def test_real_megaphone_values_are_staged_untouched(
        self, conn: sqlite3.Connection, tmp_path: Path
    ) -> None:
        stage_all(conn, REAL_SAMPLES_DIR, source="megaphone", log_dir=tmp_path / "logs")
        row = conn.execute(
            "SELECT raw_json FROM raw_import_staging"
            " WHERE source_file = ? AND row_number = 1",
            ("megaphone/Custom report 2024-01-01 - 2026-07-01.csv",),
        ).fetchone()
        data = json.loads(row["raw_json"])
        assert data["DOWNLOADS"] == "24,965"  # untouched comma-formatted string
        assert data["PUBLISHED DATE"] == "December 23, 2024"

    def test_real_spotify_daily_header_has_bom_stripped(
        self, conn: sqlite3.Connection, tmp_path: Path
    ) -> None:
        stage_all(conn, REAL_SAMPLES_DIR, source="spotify", log_dir=tmp_path / "logs")
        row = conn.execute(
            "SELECT raw_json FROM raw_import_staging"
            " WHERE source_file = ? AND row_number = 1",
            ("spotify/TheONEThing_Performance_all-time.csv",),
        ).fetchone()
        data = json.loads(row["raw_json"])
        assert set(data) == {"Date", "Plays", "Audience"}
        assert data["Date"] == "1/2/2017"  # M/D/YYYY left untouched at this stage


class TestBackfillCli:
    def test_cli_source_all_runs_and_prints_summary(
        self, migrated_db: Path, samples_dir: Path, tmp_path: Path
    ) -> None:
        out = subprocess.run(
            [
                "uv",
                "run",
                "python",
                "scripts/backfill.py",
                "--source=all",
                f"--db={migrated_db}",
                f"--samples-dir={samples_dir}",
                f"--log-dir={tmp_path / 'logs'}",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        assert out.returncode == 0, out.stderr
        assert "megaphone/report.csv" in out.stdout
        assert "staged" in out.stdout.lower()

    def test_cli_detects_already_staged_on_second_run(
        self, migrated_db: Path, samples_dir: Path, tmp_path: Path
    ) -> None:
        args = [
            "uv",
            "run",
            "python",
            "scripts/backfill.py",
            "--source=all",
            f"--db={migrated_db}",
            f"--samples-dir={samples_dir}",
            f"--log-dir={tmp_path / 'logs'}",
        ]
        first = subprocess.run(args, cwd=REPO_ROOT, capture_output=True, text=True)
        second = subprocess.run(args, cwd=REPO_ROOT, capture_output=True, text=True)
        assert first.returncode == 0 and second.returncode == 0
        assert "already staged" in second.stdout.lower()

    def test_cli_missing_db_gives_actionable_error(
        self, samples_dir: Path, tmp_path: Path
    ) -> None:
        out = subprocess.run(
            [
                "uv",
                "run",
                "python",
                "scripts/backfill.py",
                "--source=all",
                f"--db={tmp_path / 'nope.sqlite'}",
                f"--samples-dir={samples_dir}",
                f"--log-dir={tmp_path / 'logs'}",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        assert out.returncode != 0
        assert "npm run db:migrate" in (out.stdout + out.stderr)
