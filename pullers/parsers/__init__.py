"""Parse stage of the historical backfill (T1.4): staging -> typed tables.

`parse_all` is the second stage of `npm run backfill`. It reads the rows the
staging stage (T1.3) copied verbatim into `raw_import_staging` and turns them
into clean, typed metric rows — WITHOUT re-touching the platform exports.

For every export file it takes the LATEST csv_backfill batch, identifies the
platform from the header names (not the path — both Spotify exports live under
spotify/), dispatches to the matching per-platform parser, and upserts on the
table's natural key so re-running the whole backfill yields identical counts.

A structured JSONL log is written incrementally (run_start, one entry per
file, run_summary) so a crash mid-run still leaves a complete record.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from .apple_csv import parse_apple
from .common import (
    BackfillParseError,
    ParseResult,
    detect_platform,
    latest_csv_batches,
    staged_records,
)
from .megaphone_csv import parse_megaphone
from .spotify_csv import parse_spotify_episode_totals, parse_spotify_show_daily

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_LOG_DIR = REPO_ROOT / "logs"

__all__ = [
    "parse_all",
    "parse_apple",
    "parse_megaphone",
    "parse_spotify_episode_totals",
    "parse_spotify_show_daily",
]

_PARSERS = {
    "megaphone": parse_megaphone,
    "spotify_show_daily": parse_spotify_show_daily,
    "spotify_episode_total": parse_spotify_episode_totals,
    "apple": parse_apple,
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _append_log(log_path: Path, entry: dict) -> None:
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()


def parse_all(
    conn: sqlite3.Connection, log_dir: Path | None = None
) -> list[ParseResult]:
    """Parse every staged export into its typed table; one result per file."""
    log_dir = Path(log_dir) if log_dir is not None else DEFAULT_LOG_DIR
    log_dir.mkdir(parents=True, exist_ok=True)

    started = datetime.now(UTC)
    log_path = log_dir / f"backfill-parse-{started.strftime('%Y%m%dT%H%M%S%fZ')}.jsonl"

    batches = latest_csv_batches(conn)
    _append_log(
        log_path,
        {
            "type": "run_start",
            "timestamp": _now_iso(),
            "script": "scripts/backfill.py (parse stage)",
            "files_found": len(batches),
        },
    )

    results: list[ParseResult] = []
    for batch in batches:
        result = _parse_one(conn, batch)
        results.append(result)
        _append_log(
            log_path,
            {
                "type": "file_parsed" if result.status == "parsed" else "file_skipped",
                "timestamp": _now_iso(),
                "file_name": result.file_name,
                "batch_id": result.batch_id,
                "table": result.table,
                "status": result.status,
                "rows_written": result.rows_written,
                "rows_skipped_unmatched": result.rows_skipped_unmatched,
                "detail": result.detail,
            },
        )

    _append_log(
        log_path,
        {
            "type": "run_summary",
            "timestamp": _now_iso(),
            "files_parsed": sum(1 for r in results if r.status == "parsed"),
            "files_skipped": sum(1 for r in results if r.status != "parsed"),
            "rows_written": sum(r.rows_written for r in results),
            "rows_skipped_unmatched": sum(r.rows_skipped_unmatched for r in results),
        },
    )
    return results


def _parse_one(conn: sqlite3.Connection, batch) -> ParseResult:
    """Dispatch one batch to its platform parser (or report it unrecognised)."""
    headers = batch.headers
    if not headers:
        # Batch with no staged rows — nothing to parse.
        records = staged_records(conn, batch.id)
        if not records:
            return ParseResult(
                table=None,
                file_name=batch.file_name,
                status="skipped_empty",
                detail="No staged rows in this batch — nothing to parse.",
                batch_id=batch.id,
            )
        headers = list(records[0][1].keys())

    platform = detect_platform(headers)
    if platform is None:
        return ParseResult(
            table=None,
            file_name=batch.file_name,
            status="skipped_unrecognized",
            detail=(
                "Unrecognised export: the header columns "
                f"{sorted(headers)} do not match any known platform "
                "(Megaphone, Spotify show-daily, Spotify per-episode, Apple). "
                "This file was left untouched — no rows were parsed."
            ),
            batch_id=batch.id,
        )

    try:
        result = _PARSERS[platform](conn, batch)
    except BackfillParseError as err:
        # One file's business-rule failure (e.g. no show in the registry yet,
        # an unparseable cell) must NOT abort the whole backfill — the other
        # sources still parse. The staging rows are untouched, so a re-run after
        # the fix picks this file up again.
        conn.rollback()
        return ParseResult(
            table=None,
            file_name=batch.file_name,
            status="failed",
            detail=str(err),
            batch_id=batch.id,
        )
    result.file_name = batch.file_name
    result.status = "parsed"
    result.batch_id = batch.id
    return result
