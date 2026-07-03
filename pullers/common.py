"""Shared puller contract — the core every backbone puller builds on (T2.1).

The dashboard's data-collection layer is four independent pullers (YouTube,
Megaphone metadata, Megaphone export, Spotify). This module gives them ONE
shape so the whole system self-heals after laptop sleep and fails loudly with
plain-language, actionable errors (solution.md §Solution Strategy, §System-Wide
Patterns; PRD Feature 2 AC-3/AC-4). Downstream pullers import from here:

  pull_window(last_success_date, today) -> (start, today)
      Always re-fetch a TRAILING WINDOW, never "just yesterday". Because
      upserts make overlap free, whenever the Mac wakes the next run re-covers
      the days it slept through — no gap is ever permanent.

  AuthExpired / UpstreamChanged / ParseFailure / NetworkTransient
      The typed error taxonomy. Every runtime failure maps to exactly one.
      Each carries a plain-language message (what happened) AND a
      suggested_action string the health UI shows the owner VERBATIM (the exact
      one step to fix it — e.g. "run: npm run capture:spotify").

  record_sync_start / record_sync_success / record_sync_failure
      The sync_runs heartbeat. A row is written the moment a run STARTS (marked
      failed-until-proven-successful, so a crash mid-run stays visible as red),
      then finalized to success or a specific failure.

  run_puller(conn, source, fn, ...)
      The failure-isolation boundary. It records the heartbeat, owns the data
      transaction (commit on success, roll back partial writes on failure), and
      RETURNS a PullerResult instead of ever re-raising — so one source failing
      can never halt the others (PRD F2 AC-3; the orchestrator's kill-switch).

  JsonlLogger
      Structured JSON logging to logs/, one object per line, flushed
      immediately (same crash-safe pattern as pullers/staging.py).

WINDOW_DAYS below is the Python half of a cross-runtime constant: it MUST equal
TRAILING_WINDOW_DAYS in lib/metrics/gaps.ts, because the dashboard decides
"true zero vs. data gap" from the same window the pullers actually fetch. A
test (tests/test_common.py) parses the TS constant and asserts equality so the
two can never drift silently.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOG_DIR = REPO_ROOT / "logs"

# ── Trailing-window constants (solution.md §Implementation Examples) ──────────

# Every puller re-fetches this many trailing days on every run. Chosen to
# exceed the longest platform finalization lag (~72h) plus a generous laptop
# sleep allowance. MUST equal TRAILING_WINDOW_DAYS in lib/metrics/gaps.ts —
# see the cross-runtime sync test in tests/test_common.py.
WINDOW_DAYS = 14

# Alias under the TypeScript name, so a reader crossing runtimes sees the two
# constants are the same thing.
TRAILING_WINDOW_DAYS = WINDOW_DAYS

# On a first run (no prior success) or after a long outage, reach back this far
# to backfill/re-cover missed history. Bounds the fetch so a year-old
# last-success can't trigger an unbounded pull.
RECOVERY_DAYS = 90


def now_iso() -> str:
    """UTC timestamp in the exact format the rest of the suite writes
    (seconds precision, trailing 'Z') — matches pullers/megaphone_api._now_iso
    and pullers/staging so sync_runs and logs sort and compare cleanly."""
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def pull_window(last_success_date: date | None, today: date) -> tuple[date, date]:
    """The (start, today) date range this run should fetch — always a trailing
    window, never an assumption that yesterday's run happened.

    Three cases (solution.md §Implementation Examples, extended for recovery):
      - Normal (a recent success): fetch the last WINDOW_DAYS days. Upserts make
        the overlap with already-stored days free.
      - First run (last_success is None): reach back RECOVERY_DAYS to backfill.
      - Post-gap recovery (last success older than the normal window): stretch
        the start back to re-cover every missed day, capped at RECOVERY_DAYS so
        a very old last-success can't fetch unbounded history. This is what
        stops a >14-day outage from leaving a permanent hole a fixed 14-day
        window could never fill.
    """
    normal_start = today - timedelta(days=WINDOW_DAYS)
    recovery_floor = today - timedelta(days=RECOVERY_DAYS)

    if last_success_date is None:
        start = recovery_floor
    elif last_success_date < normal_start:
        # Extend back to the last good day, but never past the recovery floor.
        start = max(last_success_date, recovery_floor)
    else:
        start = normal_start

    return (start, today)


# ── Typed error taxonomy (solution.md §System-Wide Patterns) ─────────────────


class PullerError(Exception):
    """Base for every typed puller failure.

    Subclasses set `error_type` (the sync_runs classification, always the class
    name) and `default_suggested_action` (the one-step fix the health UI shows
    verbatim). A call site may override the action per source — e.g. Spotify
    passing the exact re-capture command — via the keyword argument.
    """

    error_type = "UpstreamChanged"
    default_suggested_action = (
        "Read the error message above, then check the newest log in logs/ for "
        "the step that failed."
    )

    def __init__(self, message: str, *, suggested_action: str | None = None) -> None:
        super().__init__(message)
        self.suggested_action = (
            suggested_action
            if suggested_action is not None
            else self.default_suggested_action
        )


class AuthExpired(PullerError):
    """A credential/session was rejected (401/403, expired cookie, dead token).
    The fix is almost always a human re-auth step, so the action should name it."""

    error_type = "AuthExpired"
    default_suggested_action = (
        "A login/session for this source expired. Re-authenticate it (check the "
        "source's capture/setup step), then re-run: npm run sync"
    )


class UpstreamChanged(PullerError):
    """The external source responded in a shape we did not expect — an API
    changed, a dashboard was redesigned, a column moved."""

    error_type = "UpstreamChanged"
    default_suggested_action = (
        "This source's data or layout looks different than expected — it may "
        "have changed on their end. Compare the error above with "
        "docs/research/platform-data-access.md, then hand it to Claude Code."
    )


class ParseFailure(PullerError):
    """We reached the data but could not turn it into rows (bad CSV, unexpected
    values, a malformed payload)."""

    error_type = "ParseFailure"
    default_suggested_action = (
        "The data was fetched but could not be read into rows. The raw input is "
        "kept for re-processing — hand this error to Claude Code to fix the parser."
    )


class NetworkTransient(PullerError):
    """A temporary network problem after retries (DNS, refused, timeout, 5xx).
    Usually self-clears; a re-run after checking the connection is the fix."""

    error_type = "NetworkTransient"
    default_suggested_action = (
        "A temporary network problem stopped this sync. Check the internet "
        "connection and re-run: npm run sync"
    )


# Map arbitrary (non-typed) exceptions to a safe classification, so even an
# unexpected crash records an actionable row rather than a bare traceback.
_GENERIC_ERROR_TYPE = "UpstreamChanged"
_GENERIC_SUGGESTED_ACTION = (
    "An unexpected error stopped this sync. Read the message above and the "
    "newest log in logs/, then hand it to Claude Code."
)


def classify_error(error: BaseException) -> tuple[str, str, str]:
    """(error_type, error_message, suggested_action) for any exception.

    Typed PullerErrors carry their own type/action; anything else gets the
    generic-but-still-actionable defaults."""
    error_type = getattr(error, "error_type", _GENERIC_ERROR_TYPE)
    suggested_action = getattr(error, "suggested_action", _GENERIC_SUGGESTED_ACTION)
    return (error_type, str(error), suggested_action)


# ── sync_runs heartbeat helpers ──────────────────────────────────────────────
#
# Columns (migration 001): id, source, started_at, finished_at, status
# (success|failed|partial), rows_written, error_type, error_message,
# suggested_action.

# A start-row is written as `failed` with this placeholder message. Rationale:
# there is no "running" status in the schema, and a run that never finalizes
# (crash, kill, laptop shutdown) MUST read as a failure — silent disappearance
# is the one thing the health design forbids. record_sync_success clears these
# fields when (and only when) the run actually completes.
_INCOMPLETE_MESSAGE = (
    "Sync started but has not finished. If this row persists, the process "
    "stopped mid-run before recording success or a specific failure."
)
_INCOMPLETE_ACTION = (
    "Re-run the sync (npm run sync). If it keeps stopping without finishing, "
    "check the newest log in logs/ for the last step it reached."
)


def record_sync_start(
    conn: sqlite3.Connection,
    source: str,
    *,
    started_at: str | None = None,
    commit: bool = True,
) -> int:
    """Write the heartbeat row for a starting run; return its sync_runs id.

    The row is marked `failed` with an "incomplete" message so a crash before
    finalization stays visibly red. Committed by default so the heartbeat
    survives a later rollback of the run's own data writes.
    """
    started_at = started_at or now_iso()
    cursor = conn.execute(
        "INSERT INTO sync_runs"
        " (source, started_at, status, rows_written, error_message, suggested_action)"
        " VALUES (?, ?, 'failed', 0, ?, ?)",
        (source, started_at, _INCOMPLETE_MESSAGE, _INCOMPLETE_ACTION),
    )
    if commit:
        conn.commit()
    return int(cursor.lastrowid)


def record_sync_success(
    conn: sqlite3.Connection,
    sync_run_id: int,
    *,
    rows_written: int,
    finished_at: str | None = None,
    commit: bool = True,
) -> None:
    """Finalize a run as successful: set finished_at, status, rows_written, and
    CLEAR the placeholder error fields so a green row carries no stale text."""
    finished_at = finished_at or now_iso()
    conn.execute(
        "UPDATE sync_runs"
        " SET finished_at = ?, status = 'success', rows_written = ?,"
        "     error_type = NULL, error_message = NULL, suggested_action = NULL"
        " WHERE id = ?",
        (finished_at, rows_written, sync_run_id),
    )
    if commit:
        conn.commit()


def record_sync_failure(
    conn: sqlite3.Connection,
    sync_run_id: int,
    error: BaseException,
    *,
    finished_at: str | None = None,
    commit: bool = True,
) -> None:
    """Finalize a run as failed: record its typed error, the plain-language
    message, and the suggested_action the health UI shows verbatim."""
    finished_at = finished_at or now_iso()
    error_type, error_message, suggested_action = classify_error(error)
    conn.execute(
        "UPDATE sync_runs"
        " SET finished_at = ?, status = 'failed', rows_written = 0,"
        "     error_type = ?, error_message = ?, suggested_action = ?"
        " WHERE id = ?",
        (finished_at, error_type, error_message, suggested_action, sync_run_id),
    )
    if commit:
        conn.commit()


# ── Failure-isolation wrapper ────────────────────────────────────────────────


@dataclass
class PullerResult:
    """The outcome of one puller run, returned by run_puller (never raised).

    The orchestrator collects these across all sources to decide the overall
    run status (partial when some succeed and some fail) and what to notify."""

    source: str
    status: str  # success | failed
    rows_written: int
    sync_run_id: int
    error_type: str | None = None
    error_message: str | None = None
    suggested_action: str | None = None


def run_puller(
    conn: sqlite3.Connection,
    source: str,
    fn: Callable[[], int],
    *,
    logger: JsonlLogger | None = None,
) -> PullerResult:
    """Run one puller with full failure isolation and a sync_runs heartbeat.

    Contract for `fn`:
      - It writes its rows through the SAME `conn` and returns the number of
        rows written (an int).
      - It MUST NOT commit. run_puller owns the transaction: it commits the
        rows together with the success heartbeat (atomic), or rolls back every
        partial write if `fn` raises. (Committing inside `fn` would defeat the
        rollback — new pullers follow this no-commit contract.)

    On success: data + a `success` sync_runs row commit together; returns a
    PullerResult(status="success").

    On ANY exception: the partial data is rolled back, a `failed` sync_runs row
    (typed error + suggested_action) is committed, and a PullerResult is
    RETURNED — never re-raised. That return-don't-raise boundary is the
    kill-switch that lets the orchestrator keep running the remaining sources.
    """
    sync_run_id = record_sync_start(conn, source)
    if logger is not None:
        logger.log("puller_start", source=source, sync_run_id=sync_run_id)

    try:
        rows_written = fn()
        record_sync_success(conn, sync_run_id, rows_written=rows_written, commit=False)
        conn.commit()
    except BaseException as error:  # noqa: BLE001 - boundary must catch everything
        conn.rollback()  # drop fn's partial writes; the start-row already committed
        record_sync_failure(conn, sync_run_id, error)
        error_type, error_message, suggested_action = classify_error(error)
        if logger is not None:
            logger.log(
                "puller_failure",
                source=source,
                sync_run_id=sync_run_id,
                error_type=error_type,
                error_message=error_message,
                suggested_action=suggested_action,
            )
        return PullerResult(
            source=source,
            status="failed",
            rows_written=0,
            sync_run_id=sync_run_id,
            error_type=error_type,
            error_message=error_message,
            suggested_action=suggested_action,
        )

    if logger is not None:
        logger.log(
            "puller_success",
            source=source,
            sync_run_id=sync_run_id,
            rows_written=rows_written,
        )
    return PullerResult(
        source=source,
        status="success",
        rows_written=rows_written,
        sync_run_id=sync_run_id,
    )


# ── Structured JSON logging (pullers/staging.py pattern) ─────────────────────


class JsonlLogger:
    """Append-only JSONL logger: one JSON object per line, flushed immediately.

    Same crash-safe shape as pullers/staging.py — each call writes and flushes,
    so a process killed mid-run still leaves a complete record of what happened
    up to that point. Files land in logs/ as `<name>-<timestamp>.jsonl`.
    """

    def __init__(self, name: str, log_dir: Path | None = None) -> None:
        log_dir = Path(log_dir) if log_dir is not None else DEFAULT_LOG_DIR
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        self.name = name
        self.path = log_dir / f"{name}-{stamp}.jsonl"

    def log(self, type: str, **fields: object) -> None:
        """Append one entry. Every entry carries `type` and a `timestamp`;
        any extra keyword fields are recorded as-is."""
        entry = {"type": type, "timestamp": now_iso(), **fields}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            f.flush()
