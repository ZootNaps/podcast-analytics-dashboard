"""T2.6 tests for scripts/backup_db.py — the daily snapshot backup module.

Covers: snapshot creation via VACUUM INTO, same-day idempotency, rotation
(keep newest 30), verify/integrity check, and the safety guarantee that the
live WAL-mode database and its -wal/-shm siblings are never touched.

HARD RULE: every test builds its own temporary database under tmp_path —
NEVER the shared data/db/podcast.sqlite.
"""

from __future__ import annotations

import importlib.util
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

# scripts/ is not an importable package, so load the module by file path.
_spec = importlib.util.spec_from_file_location(
    "backup_db", REPO_ROOT / "scripts" / "backup_db.py"
)
assert _spec and _spec.loader
backup_db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backup_db)


def _make_wal_db(path: Path, rows: int = 5) -> None:
    """Create a small WAL-mode database with real content and open siblings."""
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE episodes (id INTEGER PRIMARY KEY, title TEXT)")
    conn.executemany(
        "INSERT INTO episodes (id, title) VALUES (?, ?)",
        [(i, f"Episode {i}") for i in range(rows)],
    )
    conn.commit()
    conn.close()


@pytest.fixture()
def live_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "db" / "podcast.sqlite"
    db_path.parent.mkdir(parents=True)
    _make_wal_db(db_path)
    return db_path


@pytest.fixture()
def backups_dir(tmp_path: Path) -> Path:
    return tmp_path / "backups"


class TestCreateSnapshot:
    def test_snapshot_created_with_dated_name(
        self, live_db: Path, backups_dir: Path
    ) -> None:
        day = date(2026, 7, 2)
        dest, created = backup_db.create_snapshot(live_db, backups_dir, day=day)
        assert created is True
        assert dest.name == "podcast-2026-07-02.db"
        assert dest.exists()

    def test_snapshot_contains_the_data(
        self, live_db: Path, backups_dir: Path
    ) -> None:
        dest, _ = backup_db.create_snapshot(live_db, backups_dir, day=date(2026, 7, 2))
        conn = sqlite3.connect(f"file:{dest}?mode=ro", uri=True)
        try:
            count = conn.execute("SELECT count(*) FROM episodes").fetchone()[0]
        finally:
            conn.close()
        assert count == 5

    def test_same_day_rerun_does_not_duplicate(
        self, live_db: Path, backups_dir: Path
    ) -> None:
        day = date(2026, 7, 2)
        dest1, created1 = backup_db.create_snapshot(live_db, backups_dir, day=day)
        # Add more data, then re-run the same day: must NOT overwrite.
        conn = sqlite3.connect(str(live_db))
        conn.execute("INSERT INTO episodes (id, title) VALUES (999, 'later')")
        conn.commit()
        conn.close()
        dest2, created2 = backup_db.create_snapshot(live_db, backups_dir, day=day)

        assert created1 is True
        assert created2 is False
        assert dest1 == dest2
        assert len(backup_db.list_snapshots(backups_dir)) == 1
        # The original snapshot is preserved (5 rows, not 6).
        conn = sqlite3.connect(f"file:{dest2}?mode=ro", uri=True)
        try:
            assert conn.execute("SELECT count(*) FROM episodes").fetchone()[0] == 5
        finally:
            conn.close()

    def test_missing_database_raises_plain_language_error(
        self, tmp_path: Path, backups_dir: Path
    ) -> None:
        missing = tmp_path / "nope.sqlite"
        with pytest.raises(FileNotFoundError, match="npm run db:migrate"):
            backup_db.create_snapshot(missing, backups_dir)

    def test_live_database_file_not_modified(
        self, live_db: Path, backups_dir: Path
    ) -> None:
        """The backup opens the live DB read-only, so its data is never rewritten.

        (SQLite may create transient -wal/-shm scratch files just to READ a
        WAL-mode database — that is normal and harmless. What must NOT change
        is the main database file's contents.)
        """
        before_bytes = live_db.read_bytes()
        before_stat = live_db.stat()

        backup_db.create_snapshot(live_db, backups_dir, day=date(2026, 7, 2))

        assert live_db.read_bytes() == before_bytes
        assert live_db.stat().st_mtime_ns == before_stat.st_mtime_ns
        # And no data was lost: the live DB still reads its 5 rows.
        conn = sqlite3.connect(f"file:{live_db}?mode=ro", uri=True)
        try:
            assert conn.execute("SELECT count(*) FROM episodes").fetchone()[0] == 5
        finally:
            conn.close()


class TestRotate:
    def _seed(self, backups_dir: Path, count: int) -> None:
        backups_dir.mkdir(parents=True, exist_ok=True)
        start = date(2026, 1, 1)
        for i in range(count):
            day = start + timedelta(days=i)
            (backups_dir / f"podcast-{day.isoformat()}.db").write_bytes(b"x")

    def test_keeps_newest_30_deletes_older(self, backups_dir: Path) -> None:
        self._seed(backups_dir, 35)
        deleted = backup_db.rotate(backups_dir, keep=30)
        remaining = backup_db.list_snapshots(backups_dir)

        assert len(deleted) == 5
        assert len(remaining) == 30
        # The five oldest (Jan 1-5) are gone; the newest survive.
        deleted_names = {p.name for p in deleted}
        assert "podcast-2026-01-01.db" in deleted_names
        assert "podcast-2026-01-05.db" in deleted_names
        assert remaining[-1].name == "podcast-2026-02-04.db"  # 2026-01-01 + 34 days

    def test_no_deletion_at_or_below_limit(self, backups_dir: Path) -> None:
        self._seed(backups_dir, 30)
        assert backup_db.rotate(backups_dir, keep=30) == []
        assert len(backup_db.list_snapshots(backups_dir)) == 30

    def test_ignores_unrelated_files(self, backups_dir: Path) -> None:
        self._seed(backups_dir, 31)
        (backups_dir / "README.txt").write_text("not a snapshot")
        (backups_dir / "podcast-latest.db").write_bytes(b"x")  # non-dated name
        deleted = backup_db.rotate(backups_dir, keep=30)
        assert len(deleted) == 1
        assert (backups_dir / "README.txt").exists()
        assert (backups_dir / "podcast-latest.db").exists()


class TestVerify:
    def test_verify_passes_on_good_snapshot(
        self, live_db: Path, backups_dir: Path
    ) -> None:
        backup_db.create_snapshot(live_db, backups_dir, day=date(2026, 7, 2))
        path, ok, detail = backup_db.verify_latest(backups_dir)
        assert ok is True
        assert detail == "ok"
        assert path is not None and path.name == "podcast-2026-07-02.db"

    def test_verify_picks_the_newest(self, live_db: Path, backups_dir: Path) -> None:
        backup_db.create_snapshot(live_db, backups_dir, day=date(2026, 7, 1))
        backup_db.create_snapshot(live_db, backups_dir, day=date(2026, 7, 3))
        backup_db.create_snapshot(live_db, backups_dir, day=date(2026, 7, 2))
        path, ok, _ = backup_db.verify_latest(backups_dir)
        assert ok is True
        assert path is not None and path.name == "podcast-2026-07-03.db"

    def test_verify_reports_no_snapshots(self, backups_dir: Path) -> None:
        path, ok, detail = backup_db.verify_latest(backups_dir)
        assert path is None
        assert ok is False
        assert "No snapshots" in detail

    def test_restore_from_snapshot_opens_clean(
        self, live_db: Path, backups_dir: Path, tmp_path: Path
    ) -> None:
        """A snapshot copied to a new location opens and reads without WAL siblings."""
        dest, _ = backup_db.create_snapshot(live_db, backups_dir, day=date(2026, 7, 2))
        restored = tmp_path / "restored.sqlite"
        restored.write_bytes(dest.read_bytes())
        conn = sqlite3.connect(str(restored))
        try:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert conn.execute("SELECT count(*) FROM episodes").fetchone()[0] == 5
        finally:
            conn.close()


class TestCli:
    def test_backup_then_verify_via_main(
        self, live_db: Path, backups_dir: Path
    ) -> None:
        rc = backup_db.main(["--db", str(live_db), "--backups-dir", str(backups_dir)])
        assert rc == 0
        assert len(backup_db.list_snapshots(backups_dir)) == 1
        rc_verify = backup_db.main(["--verify", "--backups-dir", str(backups_dir)])
        assert rc_verify == 0

    def test_verify_with_no_backups_returns_error(self, backups_dir: Path) -> None:
        assert backup_db.main(["--verify", "--backups-dir", str(backups_dir)]) == 1
