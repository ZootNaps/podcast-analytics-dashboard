"""Daily snapshot backup of the live SQLite database (spec 001, T2.6, ADR-2).

WHY THIS EXISTS
---------------
The dashboard's database runs in WAL mode, which means at any instant it is
really THREE files on disk: ``podcast.sqlite`` plus ``podcast.sqlite-wal`` and
``podcast.sqlite-shm``. If a backup tool (Time Machine, ``cp``, etc.) copies
those three files at slightly different moments, the copy can be corrupt and
un-openable — a documented real-world failure. See CLAUDE.md gotchas.

The safe way to snapshot a live SQLite database is ``VACUUM INTO``: SQLite
itself reads a consistent view of the data and writes ONE clean, standalone
file. That single file is what we keep and what Time Machine is allowed to
back up.

WHAT THIS SCRIPT DOES
---------------------
Run with no arguments (this is what the daily sync calls):
  1. Snapshot  -> data/backups/podcast-YYYY-MM-DD.db  (skipped if today's
     snapshot already exists, so running twice in a day is harmless).
  2. Rotate    -> keep the newest 30 daily snapshots, delete older ones.

Run with ``--verify``:
  Open the newest snapshot READ-ONLY and run SQLite's own integrity check,
  proving the most recent backup could actually be restored.

The live database (and its -wal / -shm siblings) is opened READ-ONLY here, so
this script can never modify or corrupt the database it is protecting.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

# scripts/ -> repo root
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = REPO_ROOT / "data" / "db" / "podcast.sqlite"
DEFAULT_BACKUPS_DIR = REPO_ROOT / "data" / "backups"
KEEP = 30

# Snapshot files are named podcast-YYYY-MM-DD.db — this pattern is how we tell
# our own snapshots apart from anything else that might live in the folder.
_SNAPSHOT_RE = re.compile(r"^podcast-(\d{4}-\d{2}-\d{2})\.db$")


def _snapshot_name(day: date) -> str:
    return f"podcast-{day.isoformat()}.db"


def list_snapshots(backups_dir: Path) -> list[Path]:
    """Return existing snapshot files, oldest first (sorted by their date)."""
    if not backups_dir.exists():
        return []
    dated: list[tuple[str, Path]] = []
    for entry in backups_dir.iterdir():
        match = _SNAPSHOT_RE.match(entry.name)
        if match and entry.is_file():
            dated.append((match.group(1), entry))
    dated.sort(key=lambda pair: pair[0])
    return [path for _, path in dated]


def create_snapshot(
    db_path: Path,
    backups_dir: Path,
    day: date | None = None,
) -> tuple[Path, bool]:
    """Write a consistent single-file snapshot of ``db_path``.

    Returns ``(snapshot_path, created)`` where ``created`` is False when
    today's snapshot already existed (idempotent — safe to call repeatedly).

    Raises FileNotFoundError with a plain-language fix if the database is
    missing, rather than silently creating an empty backup.
    """
    day = day or date.today()
    db_path = Path(db_path)
    backups_dir = Path(backups_dir)

    if not db_path.exists():
        raise FileNotFoundError(
            f"Cannot back up — the database file was not found: {db_path}\n"
            "Nothing was backed up. If this is a brand-new setup, run "
            "'npm run db:migrate' first to create the database."
        )

    backups_dir.mkdir(parents=True, exist_ok=True)
    dest = backups_dir / _snapshot_name(day)

    if dest.exists():
        # Already snapshotted today — don't duplicate work or overwrite a
        # good backup with a later (possibly worse) state.
        return dest, False

    # Write to a temporary name first, then rename into place. That way a
    # crash mid-VACUUM never leaves a half-written file that looks like a
    # valid dated snapshot. VACUUM INTO refuses to overwrite an existing
    # file, so clear any leftover temp from a previous crash.
    tmp_dest = backups_dir / f".{_snapshot_name(day)}.tmp"
    if tmp_dest.exists():
        tmp_dest.unlink()

    # Open the live database READ-ONLY so we can never touch its -wal/-shm
    # files. VACUUM INTO only reads the source, so read-only is sufficient.
    source = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        source.execute("VACUUM INTO ?", [str(tmp_dest)])
    finally:
        source.close()

    tmp_dest.replace(dest)
    return dest, True


def rotate(backups_dir: Path, keep: int = KEEP) -> list[Path]:
    """Delete the oldest snapshots beyond ``keep``. Returns deleted paths."""
    snapshots = list_snapshots(Path(backups_dir))
    if len(snapshots) <= keep:
        return []
    to_delete = snapshots[: len(snapshots) - keep]  # oldest first
    for path in to_delete:
        path.unlink()
    return to_delete


def verify_latest(backups_dir: Path) -> tuple[Path | None, bool, str]:
    """Open the newest snapshot read-only and run SQLite's integrity check.

    Returns ``(path, ok, detail)``. When no snapshot exists, returns
    ``(None, False, message)``.
    """
    snapshots = list_snapshots(Path(backups_dir))
    if not snapshots:
        return None, False, "No snapshots found to verify."
    latest = snapshots[-1]  # newest (list is oldest-first)
    conn = sqlite3.connect(f"file:{latest}?mode=ro", uri=True)
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        conn.close()
    return latest, result == "ok", result


def _run_backup(db_path: Path, backups_dir: Path) -> int:
    try:
        dest, created = create_snapshot(db_path, backups_dir)
    except FileNotFoundError as err:
        print(str(err), file=sys.stderr)
        return 1

    if created:
        size_mb = dest.stat().st_size / (1024 * 1024)
        print(f"Backup created: {dest.name} ({size_mb:.1f} MB)")
    else:
        print(f"Backup for today already exists ({dest.name}) — nothing to do.")

    deleted = rotate(backups_dir, KEEP)
    if deleted:
        names = ", ".join(p.name for p in deleted)
        print(
            f"Cleaned up {len(deleted)} old backup(s) beyond the newest "
            f"{KEEP}: {names}"
        )

    kept = list_snapshots(backups_dir)
    print(f"{len(kept)} daily backup(s) now kept in {backups_dir}")
    return 0


def _run_verify(backups_dir: Path) -> int:
    path, ok, detail = verify_latest(backups_dir)
    if path is None:
        print(
            f"No backups to verify in {backups_dir} — run a backup first.",
            file=sys.stderr,
        )
        return 1
    if ok:
        print(
            f"Backup OK: {path.name} passed SQLite's integrity check "
            "and can be restored."
        )
        return 0
    print(
        f"Backup PROBLEM: {path.name} FAILED the integrity check.\n"
        f"SQLite reported: {detail}\n"
        "This snapshot may be unusable — investigate before relying on it.",
        file=sys.stderr,
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Snapshot backup of the podcast dashboard database.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Instead of backing up, check the newest snapshot is restorable.",
    )
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help="Path to the live database (default: data/db/podcast.sqlite).",
    )
    parser.add_argument(
        "--backups-dir",
        default=str(DEFAULT_BACKUPS_DIR),
        help="Directory for snapshots (default: data/backups).",
    )
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    backups_dir = Path(args.backups_dir)

    if args.verify:
        return _run_verify(backups_dir)
    return _run_backup(db_path, backups_dir)


if __name__ == "__main__":
    sys.exit(main())
