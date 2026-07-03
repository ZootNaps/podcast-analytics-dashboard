"""Shared helpers for the T1.4 platform parsers (staging -> typed tables).

The parsers all follow the same shape:
  1. pick the LATEST csv_backfill batch per file (a newer export supersedes
     an older one of the same name) via `latest_csv_batches`;
  2. read that batch's untouched `raw_import_staging` rows;
  3. convert the messy export values into clean typed columns using the
     parse_* helpers here (comma ints, long/M-D-Y dates, epoch-zero dates);
  4. upsert on the table's natural key so a re-run overwrites, never
     duplicates.

Every parse failure raises `BackfillParseError` with a PLAIN-LANGUAGE message
that names the file, the row, and the offending value — the sole maintainer
is an AI agent reading CLI output, so an error has to be diagnosable without
reading the code.

Design decision recorded here (see migration 002 header too): the real
Megaphone and Spotify per-episode exports are period/all-time TOTALS, not
daily series, so they land in dedicated *_total tables. The *_daily tables
stay empty until a daily-granularity export arrives.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime


class BackfillParseError(Exception):
    """A staged export row (or a whole file) could not be parsed.

    The message is written for a human/agent reading CLI output: it names the
    field, the file, the row, and the exact fix — never a bare stack trace.
    """


# ── Result types ─────────────────────────────────────────────────────────────


@dataclass
class ParseResult:
    """Outcome of parsing one staged file into its typed table.

    Used both by the per-platform parsers (which set table/rows_*/detail) and
    by `parse_all` (which additionally fills file_name/status/batch_id).
    """

    table: str | None = None
    file_name: str = ""
    status: str = "parsed"  # parsed | skipped_unrecognized | skipped_empty
    rows_written: int = 0
    rows_skipped_unmatched: int = 0
    detail: str = ""
    batch_id: int | None = None


@dataclass
class CsvBatch:
    """One staged CSV import, identified for the parse stage."""

    id: int
    file_name: str
    row_count: int | None = None
    headers: list[str] = field(default_factory=list)


# ── Batch + staged-row access ────────────────────────────────────────────────


def latest_csv_batches(conn: sqlite3.Connection) -> list[CsvBatch]:
    """The most recent csv_backfill batch for EACH distinct file name.

    Re-exporting a file under the same name creates a new batch (the staging
    stage stages it as fresh when its content hash differs — see
    already_staged() in pullers/staging.py); the parse stage always works
    from the newest one so stale rows are never re-materialised.
    """
    rows = conn.execute(
        "SELECT b.id, b.file_name, b.row_count FROM ingestion_batches b"
        " WHERE b.source = 'csv_backfill'"
        "   AND b.id = (SELECT MAX(b2.id) FROM ingestion_batches b2"
        "               WHERE b2.file_name = b.file_name"
        "                 AND b2.source = 'csv_backfill')"
        " ORDER BY b.file_name"
    ).fetchall()

    batches: list[CsvBatch] = []
    for row in rows:
        batch = CsvBatch(
            id=row["id"], file_name=row["file_name"], row_count=row["row_count"]
        )
        first = conn.execute(
            "SELECT raw_json FROM raw_import_staging"
            " WHERE batch_id = ? ORDER BY row_number LIMIT 1",
            (batch.id,),
        ).fetchone()
        if first is not None:
            batch.headers = list(json.loads(first["raw_json"]).keys())
        batches.append(batch)
    return batches


def staged_records(
    conn: sqlite3.Connection, batch_id: int
) -> list[tuple[int, dict[str, str]]]:
    """Every staged row of a batch as (row_number, values-dict), in order."""
    rows = conn.execute(
        "SELECT row_number, raw_json FROM raw_import_staging"
        " WHERE batch_id = ? ORDER BY row_number",
        (batch_id,),
    ).fetchall()
    return [(row["row_number"], json.loads(row["raw_json"])) for row in rows]


# ── Value parsing (solution.md §Implementation Gotchas) ──────────────────────


def parse_int(value: str, field: str, file_name: str, row_number: int) -> int:
    """Read a whole number from an export cell.

    Handles the comma grouping the platforms export ('24,965' -> 24965) and
    surrounding whitespace. A value that is not a whole number is a hard,
    named error — a silently-wrong number would corrupt every total.
    """
    cleaned = (value or "").strip().replace(",", "")
    try:
        return int(cleaned)
    except ValueError as err:
        raise BackfillParseError(
            f"Could not read a whole number from the {field!r} column in "
            f"{file_name} row {row_number}: got {value!r}. "
            "Expected digits (commas allowed, e.g. '24,965'). "
            "Fix or re-export the file, then re-run 'npm run backfill'."
        ) from err


def parse_date_long(value: str, *, field: str, file_name: str, row_number: int) -> str:
    """'December 23, 2024' -> '2024-12-23' (Megaphone PUBLISHED DATE format)."""
    text = (value or "").strip()
    try:
        return datetime.strptime(text, "%B %d, %Y").strftime("%Y-%m-%d")
    except ValueError as err:
        raise BackfillParseError(
            f"Could not read a date from the {field!r} column in {file_name} "
            f"row {row_number}: got {value!r}. Expected a 'Month D, YYYY' date "
            "like 'December 23, 2024'. Fix or re-export the file, then re-run "
            "'npm run backfill'."
        ) from err


def parse_date_mdy(value: str, *, field: str, file_name: str, row_number: int) -> str:
    """'1/2/2017' or '12/31/2024' -> ISO 'YYYY-MM-DD' (Spotify daily format)."""
    text = (value or "").strip()
    try:
        return datetime.strptime(text, "%m/%d/%Y").strftime("%Y-%m-%d")
    except ValueError as err:
        raise BackfillParseError(
            f"Could not read a date from the {field!r} column in {file_name} "
            f"row {row_number}: got {value!r}. Expected an M/D/YYYY date like "
            "'1/2/2017'. Fix or re-export the file, then re-run 'npm run backfill'."
        ) from err


# Apple exports the epoch (1969-12-31 in the export's local zone, 1970-01-01 in
# UTC) for episodes whose real publish date is unknown — never a real 1969 show.
_EPOCH_ARTIFACT_DATES = {"1969-12-31", "1970-01-01"}


def release_date_from_export(value: str | None) -> tuple[str | None, str]:
    """Map an exported release date to (release_date, release_date_status).

    An empty cell or an epoch-zero artifact date becomes (None,
    'unknown_artifact') so the episode is excluded from all date-based logic
    (F3 AC-5); any other date is taken as-is and marked 'known'.
    """
    text = (value or "").strip()
    if not text or text in _EPOCH_ARTIFACT_DATES:
        return (None, "unknown_artifact")
    return (text, "known")


# ── File-name / dispatch helpers ─────────────────────────────────────────────

_ISO_DATE_IN_NAME = re.compile(r"\d{4}-\d{2}-\d{2}")


def report_window_from_file_name(file_name: str) -> tuple[str | None, str | None]:
    """Two ISO dates in the export name -> (period_start, period_end).

    e.g. 'megaphone/Custom report 2024-01-01 - 2026-07-01.csv'
         -> ('2024-01-01', '2026-07-01'). Returns (None, None) when the name
    carries no recognisable window.
    """
    matches = _ISO_DATE_IN_NAME.findall(file_name)
    if len(matches) >= 2:
        return matches[0], matches[1]
    return None, None


# Header signatures identify a staged file's platform WITHOUT trusting its
# path (both Spotify exports live under spotify/, so the folder is ambiguous).
_MEGAPHONE_HEADERS = {"EPISODE ID", "DOWNLOADS", "PUBLISHED DATE"}
_SPOTIFY_SHOW_DAILY_HEADERS = {"Date", "Plays", "Audience"}
_SPOTIFY_EPISODE_HEADERS = {"name", "plays", "streams", "audience_size", "releaseDate"}
_APPLE_HEADERS = {"Episode GUID", "Episode ID", "Show Name"}


def detect_platform(headers: list[str] | set[str]) -> str | None:
    """Return which parser a staged file belongs to, from its header names."""
    header_set = set(headers)
    if _MEGAPHONE_HEADERS <= header_set:
        return "megaphone"
    if _SPOTIFY_SHOW_DAILY_HEADERS <= header_set:
        return "spotify_show_daily"
    if _SPOTIFY_EPISODE_HEADERS <= header_set:
        return "spotify_episode_total"
    if _APPLE_HEADERS <= header_set:
        return "apple"
    return None
