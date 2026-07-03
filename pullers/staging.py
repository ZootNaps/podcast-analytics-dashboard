"""Raw CSV staging for the historical backfill (T1.3, ADR-10).

This is the FIRST stage of `npm run backfill`: every CSV under data/samples/
is copied into the database completely untouched, so parsing bugs can be
fixed and re-run later without re-exporting anything from the platforms.

What one staged file looks like:
- one `ingestion_batches` row (source='csv_backfill', method='csv_backfill',
  file_name, started_at, row_count) — the provenance record for the import
- one `raw_import_staging` row per DATA line, carrying source_file,
  row_number (1 = first line after the header), and raw_json — the row's
  values as a JSON object of strings, keyed by the BOM-stripped header names

Idempotency contract (PRD Feature 1, F1 Scenario 1): re-importing a file
whose BYTES are already staged (same file_name AND same content_hash) is
DETECTED and skipped with a clear log line — no duplicate batches, no
duplicate staging rows. A file with the same name but DIFFERENT content —
even a corrected re-export with an identical row count — is treated as a
fresh export and staged as a NEW batch; the parsers read the latest batch
per file name (parsers/common.py:latest_csv_batches), so the new batch
supersedes the old one and its corrected rows win.

Known quirks handled here (solution.md §Implementation Gotchas):
- Spotify daily export starts with a UTF-8 byte-order mark (BOM); reading
  with encoding='utf-8-sig' strips it so the first header is 'Date', not
  '\\ufeffDate'.
- Values like Megaphone's '24,965' are stored EXACTLY as exported — parsing
  into typed numbers is T1.4's job, not staging's.
- data/samples/megaphone/podcast-object.json is API reference material, not
  an export — it is skipped explicitly (logged, never staged).

Every run also appends a structured JSONL log to logs/ (one JSON object per
line: run_start, file_staged / file_skipped per file, run_summary), written
incrementally so a crash mid-run still leaves a complete record of what got
staged.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLES_DIR = REPO_ROOT / "data" / "samples"
DEFAULT_LOG_DIR = REPO_ROOT / "logs"

# Statuses a file can end a run with.
STATUS_STAGED = "staged"
STATUS_SKIPPED_ALREADY_STAGED = "skipped_already_staged"
STATUS_SKIPPED_NOT_CSV = "skipped_not_csv"


@dataclass
class StageResult:
    """Outcome of handling one file, for logs and the CLI summary."""

    file_name: str  # path relative to the samples dir, e.g. 'spotify/daily.csv'
    status: str  # staged | skipped_already_staged | skipped_not_csv
    row_count: int | None = None  # data lines (header excluded); None when skipped
    batch_id: int | None = None  # ingestion_batches.id when staged
    detail: str = ""  # plain-language explanation for skips


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def read_csv_records(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Read a CSV as (header, rows-as-string-dicts), values untouched.

    - encoding='utf-8-sig' strips the UTF-8 BOM some exports (Spotify) start
      with, so header names come back clean.
    - newline='' lets the csv module handle CRLF line endings correctly.
    - Fully blank lines are ignored; a row whose field count differs from
      the header is a hard error naming the exact file and row, because a
      silently mis-aligned row would poison every later parse.
    """
    with open(path, encoding="utf-8-sig", newline="") as f:
        raw_rows = [r for r in csv.reader(f) if r and any(c.strip() for c in r)]

    if not raw_rows:
        raise ValueError(
            f"CSV file is empty (no header, no data): {path}\n"
            "Expected at least a header line. If this file is a placeholder, "
            "remove it from data/samples/; the backfill only stages real exports."
        )

    header, data_rows = raw_rows[0], raw_rows[1:]
    records: list[dict[str, str]] = []
    for i, row in enumerate(data_rows, start=1):
        if len(row) != len(header):
            raise ValueError(
                f"Malformed CSV row in {path} at data row {i} "
                f"(the {i}th line after the header): expected "
                f"{len(header)} fields like the header, found {len(row)}.\n"
                f"Row content: {row!r}\n"
                "Nothing from this file was staged. Fix or re-export the file, "
                "then re-run 'npm run backfill'."
            )
        records.append(dict(zip(header, row, strict=True)))
    return header, records


def already_staged(
    conn: sqlite3.Connection,
    file_name: str,
    row_count: int,
    content_hash: str,
) -> bool:
    """True if this exact file is already staged (skip it).

    Primary rule (migration 004 and later): a batch with the SAME file_name
    AND the SAME content_hash means these exact bytes were already staged ->
    skip. A DIFFERENT hash — even with an identical row_count — is a corrected
    re-export and must NOT count as already-staged, so stage_file creates a new
    batch that supersedes the old one (parsers read the latest batch per file
    name via parsers/common.py:latest_csv_batches, which picks MAX(id)).

    Backward-compatibility rule: batches staged BEFORE migration 004 have a
    NULL content_hash (their bytes were never hashed). For those we fall back
    to the original (file_name, row_count) match, so applying migration 004 to
    the existing real DB does not re-stage every file wholesale on the next
    backfill. Limitation of legacy NULL-hash batches: a corrected re-export
    that happens to keep the SAME row_count as a pre-004 batch still cannot be
    told apart and is skipped; this only affects those legacy batches, and any
    batch staged from now on carries a hash and is detected correctly.
    """
    exact = conn.execute(
        "SELECT 1 FROM ingestion_batches"
        " WHERE source = 'csv_backfill' AND file_name = ? AND content_hash = ?"
        " LIMIT 1",
        (file_name, content_hash),
    ).fetchone()
    if exact is not None:
        return True

    legacy = conn.execute(
        "SELECT 1 FROM ingestion_batches"
        " WHERE source = 'csv_backfill' AND file_name = ?"
        "   AND content_hash IS NULL AND row_count = ?"
        " LIMIT 1",
        (file_name, row_count),
    ).fetchone()
    return legacy is not None


def stage_file(
    conn: sqlite3.Connection, path: Path, samples_dir: Path
) -> StageResult:
    """Stage one CSV: one batch row + one staging row per data line.

    All-or-nothing: the batch row and its staging rows commit together, so a
    failure partway leaves no half-staged file behind.
    """
    file_name = path.relative_to(samples_dir).as_posix()

    if path.suffix.lower() != ".csv":
        return StageResult(
            file_name=file_name,
            status=STATUS_SKIPPED_NOT_CSV,
            detail=(
                "Not a CSV export — skipped on purpose. "
                "(podcast-object.json is Megaphone API reference material.)"
            ),
        )

    _header, records = read_csv_records(path)
    row_count = len(records)
    # SHA-256 of the RAW exported bytes — identifies the exact content so a
    # corrected re-export (same name + row count, changed cell) is staged as a
    # fresh batch instead of being silently skipped (F1 Scenario 1).
    content_hash = hashlib.sha256(path.read_bytes()).hexdigest()

    if already_staged(conn, file_name, row_count, content_hash):
        return StageResult(
            file_name=file_name,
            status=STATUS_SKIPPED_ALREADY_STAGED,
            row_count=row_count,
            detail=(
                f"Already staged ({row_count} rows, identical content) — "
                "skipping so re-runs never create duplicate staging rows."
            ),
        )

    try:
        cursor = conn.execute(
            "INSERT INTO ingestion_batches"
            " (source, method, file_name, started_at, row_count, content_hash)"
            " VALUES ('csv_backfill', 'csv_backfill', ?, ?, ?, ?)",
            (file_name, _now_iso(), row_count, content_hash),
        )
        batch_id = cursor.lastrowid
        conn.executemany(
            "INSERT INTO raw_import_staging"
            " (batch_id, source_file, row_number, raw_json)"
            " VALUES (?, ?, ?, ?)",
            [
                (
                    batch_id,
                    file_name,
                    row_number,
                    json.dumps(record, ensure_ascii=False),
                )
                for row_number, record in enumerate(records, start=1)
            ],
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return StageResult(
        file_name=file_name,
        status=STATUS_STAGED,
        row_count=row_count,
        batch_id=batch_id,
    )


def list_backfill_files(samples_dir: Path, source: str = "all") -> list[Path]:
    """Every file under data/samples/ (or one platform subfolder), sorted.

    Returns ALL files, not just CSVs, so non-CSV files can be logged as
    explicitly skipped rather than silently ignored.
    """
    samples_dir = Path(samples_dir)
    if not samples_dir.is_dir():
        raise FileNotFoundError(
            f"Samples folder not found: {samples_dir}\n"
            "The backfill reads platform exports from data/samples/. "
            "Check that you are running from the project root."
        )

    if source == "all":
        root = samples_dir
    else:
        root = samples_dir / source
        if not root.is_dir():
            available = sorted(
                p.name for p in samples_dir.iterdir() if p.is_dir()
            )
            raise ValueError(
                f"Unknown --source '{source}': there is no folder "
                f"{root}.\nAvailable sources: {', '.join(available)} "
                "(or 'all' for everything)."
            )

    return sorted(p for p in root.rglob("*") if p.is_file())


def _append_log(log_path: Path, entry: dict) -> None:
    """Append one JSON object per line, flushed immediately (crash-safe)."""
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()


def stage_all(
    conn: sqlite3.Connection,
    samples_dir: Path | None = None,
    source: str = "all",
    log_dir: Path | None = None,
) -> list[StageResult]:
    """Stage every export under the samples dir; returns one result per file.

    Writes a structured JSONL log to log_dir (default logs/) as it goes:
    run_start, then one file_staged/file_skipped entry per file, then
    run_summary — so the log is complete even if a later file fails.
    """
    samples_dir = Path(samples_dir) if samples_dir is not None else DEFAULT_SAMPLES_DIR
    log_dir = Path(log_dir) if log_dir is not None else DEFAULT_LOG_DIR
    log_dir.mkdir(parents=True, exist_ok=True)

    started = datetime.now(UTC)
    log_path = log_dir / f"backfill-{started.strftime('%Y%m%dT%H%M%S%fZ')}.jsonl"

    files = list_backfill_files(samples_dir, source)
    _append_log(
        log_path,
        {
            "type": "run_start",
            "timestamp": _now_iso(),
            "script": "scripts/backfill.py (staging stage)",
            "source": source,
            "samples_dir": str(samples_dir),
            "files_found": len(files),
        },
    )

    results: list[StageResult] = []
    for path in files:
        result = stage_file(conn, path, samples_dir)
        results.append(result)
        if result.status == STATUS_STAGED:
            _append_log(
                log_path,
                {
                    "type": "file_staged",
                    "timestamp": _now_iso(),
                    "file_name": result.file_name,
                    "batch_id": result.batch_id,
                    "row_count": result.row_count,
                },
            )
        else:
            _append_log(
                log_path,
                {
                    "type": "file_skipped",
                    "timestamp": _now_iso(),
                    "file_name": result.file_name,
                    "reason": result.status,
                    "detail": result.detail,
                    "row_count": result.row_count,
                },
            )

    _append_log(
        log_path,
        {
            "type": "run_summary",
            "timestamp": _now_iso(),
            "staged_files": sum(1 for r in results if r.status == STATUS_STAGED),
            "skipped_already_staged": sum(
                1 for r in results if r.status == STATUS_SKIPPED_ALREADY_STAGED
            ),
            "skipped_not_csv": sum(
                1 for r in results if r.status == STATUS_SKIPPED_NOT_CSV
            ),
            "rows_staged": sum(
                r.row_count or 0 for r in results if r.status == STATUS_STAGED
            ),
        },
    )
    return results
