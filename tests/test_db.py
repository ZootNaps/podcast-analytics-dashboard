"""T1.2 tests for pullers/db.py — the Python writer helper.

Covers: WAL + busy_timeout connection settings, the upsert helper
(insert / overwrite-on-conflict / identifier validation), UNIQUE constraint
enforcement, and the cross-runtime contract (Node runner migrates the file,
Python writes it).

HARD RULE: every test uses its own temporary database (tmp_path) — NEVER the
shared data/db/podcast.sqlite.
"""

import sqlite3
import subprocess
from pathlib import Path

import pytest

from pullers.db import connect, upsert

REPO_ROOT = Path(__file__).resolve().parent.parent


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


def _seed_parents(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO shows (id, title) VALUES (1, 'The ONE Thing')")
    conn.execute(
        "INSERT INTO episodes (id, show_id, title, normalized_title)"
        " VALUES (10, 1, '1. Test', 'test')"
    )
    conn.execute(
        "INSERT INTO ingestion_batches (id, source, method, started_at)"
        " VALUES (1, 'csv_backfill', 'csv_backfill', '2026-07-01T00:00:00Z')"
    )


class TestConnect:
    def test_wal_and_busy_timeout_and_foreign_keys(self, migrated_db: Path) -> None:
        conn = connect(migrated_db)
        try:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        finally:
            conn.close()

    def test_missing_database_raises_plain_language_error(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError, match="npm run db:migrate"):
            connect(tmp_path / "does-not-exist.sqlite")

    def test_rows_are_dict_accessible(self, migrated_db: Path) -> None:
        conn = connect(migrated_db)
        try:
            row = conn.execute(
                "SELECT valid_from_date FROM metric_definitions"
                " WHERE platform='show' AND metric_name='migration_boundary'"
            ).fetchone()
            assert row["valid_from_date"] == "2024-04-01"
        finally:
            conn.close()


class TestUpsert:
    def test_insert_then_overwrite_on_conflict(self, migrated_db: Path) -> None:
        conn = connect(migrated_db)
        try:
            _seed_parents(conn)
            upsert(
                conn,
                "megaphone_episode_daily",
                [
                    {
                        "episode_id": 10,
                        "metric_date": "2024-06-15",
                        "downloads": 800,
                        "ingestion_batch_id": 1,
                    }
                ],
                ["episode_id", "metric_date"],
            )
            # Re-pull of the same trailing window: same key, new value.
            upsert(
                conn,
                "megaphone_episode_daily",
                [
                    {
                        "episode_id": 10,
                        "metric_date": "2024-06-15",
                        "downloads": 850,
                        "ingestion_batch_id": 1,
                    }
                ],
                ["episode_id", "metric_date"],
            )
            rows = conn.execute(
                "SELECT episode_id, metric_date, downloads FROM megaphone_episode_daily"
            ).fetchall()
            got = [(r["episode_id"], r["metric_date"], r["downloads"]) for r in rows]
            assert got == [(10, "2024-06-15", 850)]
        finally:
            conn.close()

    def test_returns_row_count_and_handles_empty(self, migrated_db: Path) -> None:
        conn = connect(migrated_db)
        try:
            _seed_parents(conn)
            rows = [
                {
                    "episode_id": 10,
                    "metric_date": f"2024-06-{day:02d}",
                    "downloads": day,
                    "ingestion_batch_id": 1,
                }
                for day in (1, 2, 3)
            ]
            key = ["episode_id", "metric_date"]
            assert upsert(conn, "megaphone_episode_daily", rows, key) == 3
            assert upsert(conn, "megaphone_episode_daily", [], key) == 0
        finally:
            conn.close()

    def test_rejects_unsafe_identifiers(self, migrated_db: Path) -> None:
        conn = connect(migrated_db)
        try:
            with pytest.raises(ValueError, match="table"):
                upsert(conn, "bad; DROP TABLE shows", [{"a": 1}], ["a"])
            with pytest.raises(ValueError, match="column"):
                upsert(conn, "shows", [{"title; --": "x"}], ["title; --"])
        finally:
            conn.close()

    def test_unique_constraint_still_rejects_raw_duplicate_inserts(
        self, migrated_db: Path
    ) -> None:
        conn = connect(migrated_db)
        try:
            _seed_parents(conn)
            insert = (
                "INSERT INTO spotify_show_daily"
                " (show_id, metric_date, plays, ingestion_batch_id)"
                " VALUES (1, '2023-06-15', 1200, 1)"
            )
            conn.execute(insert)
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(insert)
        finally:
            conn.close()


class TestCrossRuntime:
    def test_python_written_rows_visible_to_a_second_reader_under_wal(
        self, migrated_db: Path
    ) -> None:
        """Writer holds its connection open while a reader connects — WAL's job."""
        writer = connect(migrated_db)
        try:
            _seed_parents(writer)
            upsert(
                writer,
                "spotify_show_daily",
                [
                    {
                        "show_id": 1,
                        "metric_date": "2023-06-15",
                        "plays": 1200,
                        "audience": None,
                        "ingestion_batch_id": 1,
                    }
                ],
                ["show_id", "metric_date"],
            )
            writer.commit()
            # Node-side read while the Python writer connection is still open.
            node_script = (
                "const Database = require('better-sqlite3');"
                f"const db = new Database({str(migrated_db)!r}, {{readonly: true}});"
                "const row = db"
                ".prepare('SELECT plays FROM spotify_show_daily')"
                ".get();"
                "console.log(JSON.stringify(row));"
            )
            out = subprocess.run(
                ["node", "-e", node_script],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
                text=True,
            )
            assert '"plays":1200' in out.stdout
        finally:
            writer.close()
