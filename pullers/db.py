"""SQLite writer helper for the Python puller suite.

The pullers are the ONLY writers of metric data (the Next.js app opens the
same file read-only via lib/db/client.ts). The schema itself is owned by the
Node migration runner (npm run db:migrate) — this module never creates
tables, it only connects and writes.

Key contract (solution.md, ADR-2/ADR-9):
- WAL mode + busy_timeout=5000 so pulls and dashboard reads never block
  each other for long.
- upsert() implements "INSERT ... ON CONFLICT(natural key) DO UPDATE":
  re-pulling a trailing window overwrites existing rows instead of
  duplicating them, which is what makes every sync idempotent.
"""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = REPO_ROOT / "data" / "db" / "podcast.sqlite"

# SQL identifiers we generate (table/column names) must be plain snake_case.
# Everything else is a hard error — values always go through ? placeholders.
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def default_db_path() -> Path:
    """The database file every tool agrees on (PODCAST_DB_PATH overrides)."""
    return Path(os.environ.get("PODCAST_DB_PATH", DEFAULT_DB_PATH))


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open a writer connection with the project's standard settings.

    Raises FileNotFoundError (with the fix spelled out) if the database has
    not been created yet — connecting anyway would silently make an EMPTY
    database file, and every later insert would fail confusingly.
    """
    path = Path(db_path) if db_path is not None else default_db_path()
    if not path.exists():
        raise FileNotFoundError(
            f"Database file not found: {path}\n"
            "The pullers write into a SQLite file that has to be created first. "
            "Run 'npm run db:migrate' to create it."
        )

    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _validate_identifier(name: str, kind: str) -> str:
    if not _IDENTIFIER_RE.match(name):
        raise ValueError(
            f"Unsafe SQL {kind} name: {name!r}. "
            f"Only letters, digits, and underscores are allowed in {kind} names; "
            "this protects against SQL injection through generated statements."
        )
    return name


def upsert(
    conn: sqlite3.Connection,
    table: str,
    rows: list[dict[str, Any]],
    conflict_columns: list[str],
) -> int:
    """Insert rows; on natural-key conflict, overwrite the non-key columns.

    All rows must share the same column set (one prepared statement runs for
    the whole batch). Returns the number of rows written. Does NOT commit —
    callers own the transaction so a pull can be all-or-nothing.
    """
    if not rows:
        return 0

    _validate_identifier(table, "table")
    columns = list(rows[0].keys())
    for column in columns:
        _validate_identifier(column, "column")
    for key in conflict_columns:
        _validate_identifier(key, "column")
        if key not in columns:
            raise ValueError(
                f"Conflict column {key!r} is missing from the row data for "
                f"table {table!r}. Every natural-key column must be present "
                f"in each row. Row columns: {columns}"
            )

    for i, row in enumerate(rows):
        if list(row.keys()) != columns:
            raise ValueError(
                f"Row {i} for table {table!r} has columns {list(row.keys())}, "
                f"but the first row has {columns}. All rows in one upsert() "
                "call must share the same columns — split differing rows into "
                "separate calls."
            )

    update_columns = [c for c in columns if c not in conflict_columns]
    conflict_sql = ", ".join(conflict_columns)
    if update_columns:
        assignments = ", ".join(f"{c} = excluded.{c}" for c in update_columns)
        on_conflict = f"ON CONFLICT({conflict_sql}) DO UPDATE SET {assignments}"
    else:
        on_conflict = f"ON CONFLICT({conflict_sql}) DO NOTHING"

    sql = (
        f"INSERT INTO {table} ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)}) {on_conflict}"
    )
    conn.executemany(sql, [tuple(row[c] for c in columns) for row in rows])
    return len(rows)
