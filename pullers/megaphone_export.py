"""Megaphone downloads puller (T3.4): daily per-episode downloads via the
dashboard's Report Builder, driven headlessly with Gus's captured browser
session (ADR-6). This is the downloads BACKBONE — Megaphone is the host, so its
IAB downloads cover Apple/RSS/most listening apps for the post-migration era.

Megaphone exposes NO downloads API (CLAUDE.md gotchas), so we automate the
Report Builder UI: navigate → pick the "Downloads" metric grouped by Episode ID
+ Day → set the date range → Create report → Export CSV. The exported CSV is one
row per (episode, day):

    "EPISODE TITLE","EPISODE ID","DAY","DOWNLOADS"
    "450. ...","6e51ae5a-...","2024-04-29","1,563"

which is exactly the shape megaphone_episode_daily wants (episode_id, metric_date,
downloads). The EPISODE ID is the Megaphone episode id we already linked in the
registry (episode_platform_link, platform='megaphone'); a row whose id has no
link is skipped and counted, never guessed onto the wrong episode.

This feed is fragile at runtime BY DESIGN (ADR-6): a browser automation against
someone else's SPA breaks when they redesign it. The whole point of this module
is to make those failures LOUD and TYPED (a dead session → AuthExpired naming
the one re-capture command; an unexpected layout → UpstreamChanged) and NEVER to
ingest an empty or partial CSV as if it were real data. An empty report for a
window that genuinely has no downloads (a valid session, the dashboard's "No
data" state) is a SUCCESS with 0 rows — explicitly distinguished from a failure.

Self-healing + failure isolation come from the shared contract
(pullers/common.py): run_sync computes a trailing window from the last
successful sync, does ALL its DB writing inside a no-commit function handed to
common.run_puller (which owns the transaction and returns a PullerResult instead
of raising), so one dead source never halts the others.

The one-time historical daily backfill lives in run_backfill (wired into
scripts/backfill.py as --source=megaphone_export); it chunks by month, commits
per chunk, and is resumable. It is NOT part of the nightly run.

Run one nightly sync manually:  uv run python -m pullers.megaphone_export

── Re-scouting when this breaks ──────────────────────────────────────────────
Every selector/URL the export depends on is centralized in the SELECTORS block
below. Megaphone's dashboard WILL change; when a run fails with UpstreamChanged,
re-map the flow headlessly with the saved session — load the storage_state into
a headless Chromium, screenshot + dump the DOM at each step — and update ONLY
that block. That is the exact method that mapped these selectors originally.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from pullers import common, db
from pullers.staging import read_csv_records

SOURCE = "megaphone_export"
METHOD = "browser_export"  # ingestion_batches.method (migration 001 vocabulary)

# ── SELECTORS / URLs (CENTRALIZED — see the module docstring's re-scout note) ─
# When the export breaks, this block is almost always the only thing to change.
BASE_URL = "https://cms.megaphone.fm"
SIGN_IN_PATH = "/users/sign_in"
REPORT_BUILDER_PATH = "/organizations/{org}/reports/dashboard/report-builder"
ORG_ID_RE = re.compile(r"/organizations/([0-9a-fA-F-]+)")

# Metrics & dimensions panel: an Encore "visually-hidden" checkbox per option
# (the <input> is hidden; its <label for=...> is the clickable target). We drive
# state by clicking the label and confirming the input's checked property.
SEL_OPEN_DIMENSIONS = 'button[aria-label="Select delivery dimensions"]'
CHECK_DOWNLOADS = "coreMetrics-totalDownloads"  # the "Downloads" metric
CHECK_EPISODE_ID = "episodeId"  # groupBy episode -> per-episode rows (+ title)
CHECK_DAY = "day"  # groupBy day -> daily granularity
BTN_APPLY_CHANGES = "Apply changes"  # commits the metric/dimension selection

# Date range: TWO independent react-datepicker calendars (index 0 = start /
# left, 1 = end / right), each navigated by its own prev/next arrow. The visible
# preset input is read-only, so ranges are set by clicking day cells.
SEL_DATE_RANGE = '[role=button]:has-text("Date range")'
SEL_CAL_MONTH = ".react-datepicker__current-month"  # e.g. "April 2024"
SEL_CAL_PREV = ".react-datepicker__navigation--previous"
SEL_CAL_NEXT = ".react-datepicker__navigation--next"
SEL_CAL_CONTAINER = ".react-datepicker__month-container"
SEL_CAL_DAY = ".react-datepicker__day"
CLASS_OUTSIDE_MONTH = "react-datepicker__day--outside-month"
BTN_DATE_APPLY = "Apply"  # commits the date range (exact — NOT "Apply changes")

BTN_CREATE_REPORT = "Create report"
BTN_EXPORT = "Export"  # appears only once a report with data is rendered
TEXT_NO_DATA = "No data"  # the dashboard's empty-report state ("No data to ...")

# CSV columns we require. EPISODE TITLE is exported too but unused; a header
# missing any of these is treated as an upstream layout change (loud, typed).
REQUIRED_COLUMNS = ("EPISODE ID", "DAY", "DOWNLOADS")

# ── Timeouts (fail loudly rather than hang the nightly sync) ──────────────────
STEP_TIMEOUT_MS = 30_000  # per Playwright action
EXPORT_TIMEOUT_MS = 60_000  # the CSV download itself (nightly: small windows)
# Big months (holiday peaks) take Megaphone longer to generate server-side: the
# December-2024 backfill chunk reproducibly exceeded 60s (observed 2026-07-02),
# so backfill chunks wait longer for the download than the nightly does.
BACKFILL_EXPORT_TIMEOUT_MS = 180_000
BACKFILL_CHUNK_PAUSE_S = 3.0  # politeness between chunk exports (throttle insurance)
OVERALL_EXPORT_TIMEOUT_S = 240  # whole export capped at ~4 min (ADR-6)
WAIT_AFTER_CLICK_MS = 400  # let React settle a checkbox toggle before re-reading
CAL_NAV_WAIT_MS = 90  # between month-arrow clicks
MAX_MONTH_STEPS = 480  # calendar-navigation guard (decades) — never loop forever

# ── Backfill (one-time historical daily downloads) ────────────────────────────
# Start just before the ~April 2024 migration; earlier history is Spotify-era
# (Anchor) and lives in spotify_show_daily, not here (CLAUDE.md).
BACKFILL_START = date(2024, 3, 1)

# ── Suggested-action strings (shown verbatim in the health UI) ────────────────
_REAUTH_ACTION = (
    "The Megaphone dashboard session expired (the saved browser login is no "
    "longer valid). Re-capture it — a quick browser login — with: "
    "npm run capture:megaphone"
)
_UPSTREAM_ACTION = (
    "The Megaphone Report Builder looked different than expected — the dashboard "
    "may have changed on their end. Re-scout it headlessly with the saved "
    "session (see the top of pullers/megaphone_export.py), then hand it to "
    "Claude Code."
)

_WEEKDAYS = [
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
]
_MONTH_NAMES = [
    "", "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
]
_MONTH_INDEX = {name: i for i, name in enumerate(_MONTH_NAMES) if name}


# ── Login detection (mirrors scripts/capture_sessions.py — kept in sync) ──────
# Gus logs into Megaphone via Spotify SSO, so "not on /users/sign_in" is NOT
# enough (the SSO detour lands on accounts.spotify.com and /users/auth/...
# callbacks). Only a cms.megaphone.fm URL OUTSIDE /users/ counts as logged in.


def is_megaphone_logged_in(url: str) -> bool:
    """True only when the browser sits on a Megaphone dashboard page proper."""
    if not url.startswith(BASE_URL):
        return False
    path = url[len(BASE_URL):]
    if path and not path.startswith("/"):
        return False  # lookalike host, e.g. cms.megaphone.fm.evil.com
    return not path.startswith("/users/")


# ── .env + storage-state resolution ───────────────────────────────────────────


def _read_env() -> dict[str, str]:
    """Minimal .env parser (KEY=VALUE lines; quotes optional). Mirrors the other
    pullers so there is one house style; secrets read here are never logged."""
    env: dict[str, str] = {}
    env_file = common.REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip().strip("'\"")
    return env


def _storage_state_path() -> Path:
    """The captured Megaphone session file, or a typed AuthExpired if missing.

    Resolved from .env MEGAPHONE_DASHBOARD_STORAGE_STATE (a repo-relative path
    written by npm run capture:megaphone). A missing key or file is an auth
    problem with a one-step fix, not an opaque crash.
    """
    env = _read_env()
    rel = os.environ.get("MEGAPHONE_DASHBOARD_STORAGE_STATE") or env.get(
        "MEGAPHONE_DASHBOARD_STORAGE_STATE"
    )
    if not rel:
        raise common.AuthExpired(
            "No saved Megaphone dashboard session found "
            "(MEGAPHONE_DASHBOARD_STORAGE_STATE is missing from .env).",
            suggested_action=_REAUTH_ACTION,
        )
    path = common.REPO_ROOT / rel
    if not path.exists():
        raise common.AuthExpired(
            f"The saved Megaphone session file is missing ({path}).",
            suggested_action=_REAUTH_ACTION,
        )
    return path


# ── Export result + injectable exporter seam ──────────────────────────────────


@dataclass
class ExportResult:
    """Outcome of one Report Builder export for a single [start, end] window.

    status is 'downloaded' (csv_path holds a real per-episode-daily CSV) or
    'empty' (a VALID session, but the window has no downloads — the dashboard's
    "No data" state). 'empty' is a success with 0 rows, never a failure.
    """

    status: str  # "downloaded" | "empty"
    csv_path: Path | None = None


# An exporter drives one window and returns an ExportResult, raising
# common.AuthExpired on a dead session or common.UpstreamChanged on a layout it
# cannot drive. Injectable so the offline tests never launch a browser.
ExporterFn = Callable[[Path, date, date, Path], ExportResult]


def _ordinal(n: int) -> str:
    if 11 <= n % 100 <= 13:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def _day_aria(d: date) -> str:
    """The react-datepicker cell aria-label, e.g. 'Choose Tuesday, June 2nd,
    2026'. English names are hardcoded (the dashboard renders English) so this
    never depends on the host's locale."""
    weekday, month = _WEEKDAYS[d.weekday()], _MONTH_NAMES[d.month]
    return f"Choose {weekday}, {month} {_ordinal(d.day)}, {d.year}"


def _require_logged_in(page: Any) -> None:
    """Raise a typed AuthExpired the moment the browser is bounced to sign-in.

    Called at every step so a mid-run session death is caught BEFORE we could
    ever export or ingest an empty/partial CSV (ADR-6 loud-failure rule).
    """
    url = page.url
    if not is_megaphone_logged_in(url):
        raise common.AuthExpired(
            "The Megaphone dashboard bounced us to the sign-in page (saved "
            f"session no longer valid). Landed on: {url}",
            suggested_action=_REAUTH_ACTION,
        )


def _open_report_builder(page: Any) -> None:
    """Navigate to the dashboard (auth gate + org-id discovery), then to the
    Report Builder. Raises AuthExpired on a sign-in bounce."""
    page.goto(BASE_URL, wait_until="domcontentloaded", timeout=STEP_TIMEOUT_MS)
    page.wait_for_timeout(2500)  # let the SSO/redirect settle (page.url updates)
    _require_logged_in(page)

    match = ORG_ID_RE.search(page.url)
    if not match:
        raise common.UpstreamChanged(
            "Logged in to Megaphone, but the dashboard URL no longer contains an "
            f"organization id we could read (got {page.url}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    org_id = match.group(1)
    page.goto(
        BASE_URL + REPORT_BUILDER_PATH.format(org=org_id),
        wait_until="domcontentloaded",
        timeout=STEP_TIMEOUT_MS,
    )
    page.wait_for_timeout(4000)
    _require_logged_in(page)


def _ensure_checked(page: Any, checkbox_id: str) -> None:
    """Idempotently turn ON one visually-hidden checkbox by clicking its label.

    Reads the input's checked property (works even though the input is hidden),
    clicks the label only if needed, and confirms — so a changed default can
    never silently leave the metric/dimension unselected.
    """
    inp = page.locator(f"#{checkbox_id}")
    if inp.count() == 0:
        raise common.UpstreamChanged(
            f"The Report Builder option '{checkbox_id}' was not found — the "
            "metrics & dimensions panel looks different than expected.",
            suggested_action=_UPSTREAM_ACTION,
        )
    if not inp.is_checked():
        page.locator(f'label[for="{checkbox_id}"]').click(timeout=STEP_TIMEOUT_MS)
        page.wait_for_timeout(WAIT_AFTER_CLICK_MS)
    if not inp.is_checked():
        raise common.UpstreamChanged(
            f"Could not enable the Report Builder option '{checkbox_id}' "
            "(clicking its label did not check it).",
            suggested_action=_UPSTREAM_ACTION,
        )


def _select_downloads_by_episode_day(page: Any) -> None:
    """Configure the report: Downloads metric, grouped by Episode ID + Day."""
    page.locator(SEL_OPEN_DIMENSIONS).click(timeout=STEP_TIMEOUT_MS)
    page.wait_for_timeout(1200)
    for checkbox_id in (CHECK_DOWNLOADS, CHECK_EPISODE_ID, CHECK_DAY):
        _ensure_checked(page, checkbox_id)
    page.get_by_role("button", name=BTN_APPLY_CHANGES).click(timeout=STEP_TIMEOUT_MS)
    page.wait_for_timeout(1200)


def _calendar_month(page: Any, side: int) -> tuple[int, int]:
    """(year, month) currently shown by calendar `side` (0 = start, 1 = end)."""
    text = page.locator(SEL_CAL_MONTH).nth(side).inner_text().strip()
    name, _, year = text.partition(" ")
    if name not in _MONTH_INDEX or not year.isdigit():
        raise common.UpstreamChanged(
            f"Could not read the calendar month header (got {text!r}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    return int(year), _MONTH_INDEX[name]


def _navigate_calendar(page: Any, side: int, target: date) -> None:
    """Step calendar `side` back/forward until it shows target's month."""
    for _ in range(MAX_MONTH_STEPS):
        current = _calendar_month(page, side)
        if current == (target.year, target.month):
            return
        arrow = SEL_CAL_PREV if current > (target.year, target.month) else SEL_CAL_NEXT
        page.locator(arrow).nth(side).click(timeout=STEP_TIMEOUT_MS)
        page.wait_for_timeout(CAL_NAV_WAIT_MS)
    raise common.UpstreamChanged(
        f"Could not navigate the Report Builder calendar to {target} within "
        f"{MAX_MONTH_STEPS} month steps.",
        suggested_action=_UPSTREAM_ACTION,
    )


def _click_calendar_day(page: Any, side: int, d: date) -> None:
    """Click day `d` in calendar `side`, scoped to that month container so a
    same-date 'outside-month' twin in the other calendar can't be hit."""
    container = page.locator(SEL_CAL_CONTAINER).nth(side)
    cell = container.locator(
        f'{SEL_CAL_DAY}[aria-label="{_day_aria(d)}"]:not(.{CLASS_OUTSIDE_MONTH})'
    ).first
    cell.click(timeout=STEP_TIMEOUT_MS)


def _set_date_range(page: Any, start: date, end: date) -> None:
    """Set the report's [start, end] window via the two-calendar picker."""
    page.locator(SEL_DATE_RANGE).first.click(timeout=STEP_TIMEOUT_MS)
    page.wait_for_timeout(1200)
    _navigate_calendar(page, 0, start)
    _click_calendar_day(page, 0, start)
    page.wait_for_timeout(400)
    _navigate_calendar(page, 1, end)
    _click_calendar_day(page, 1, end)
    page.wait_for_timeout(400)
    page.get_by_role("button", name=BTN_DATE_APPLY, exact=True).click(
        timeout=STEP_TIMEOUT_MS
    )
    page.wait_for_timeout(1000)


def _await_report(page: Any, deadline: float) -> str:
    """After Create report, wait for the outcome: 'normal' (Export button up) or
    'empty' (the "No data" state). Re-checks the session each poll (a mid-render
    bounce → AuthExpired), and caps at the overall deadline so a stuck report
    fails loudly instead of hanging the sync."""
    while time.monotonic() < deadline:
        _require_logged_in(page)
        if page.get_by_role("button", name=BTN_EXPORT).count() > 0:
            return "normal"
        if TEXT_NO_DATA in page.locator("body").inner_text():
            return "empty"
        page.wait_for_timeout(1000)
    raise common.UpstreamChanged(
        "The Megaphone report did not finish rendering (no Export button and no "
        "'No data' message appeared) within the time limit.",
        suggested_action=_UPSTREAM_ACTION,
    )


def export_daily_downloads(
    storage_state_path: Path,
    start: date,
    end: date,
    dest_dir: Path,
    *,
    headless: bool = True,
    download_timeout_ms: int = EXPORT_TIMEOUT_MS,
) -> ExportResult:
    """Drive the Report Builder headlessly and export one [start, end] daily
    downloads-by-episode CSV. The real (Playwright) exporter.

    Playwright is imported lazily so importing this module (and the offline test
    suite) never needs the browser binaries. Raises common.AuthExpired on a dead
    session and common.UpstreamChanged on a layout it cannot drive; the browser
    is always closed. One line for future debuggers: if this passes in Terminal
    but fails under the launchd LaunchAgent, suspect the launchd session-context
    (WindowServer/Aqua) distinction first (solution.md's headless-under-launchd
    landmine).
    """
    from playwright.sync_api import sync_playwright

    deadline = time.monotonic() + OVERALL_EXPORT_TIMEOUT_S
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=headless)
        try:
            context = browser.new_context(
                storage_state=str(storage_state_path), accept_downloads=True
            )
            page = context.new_page()
            page.set_default_timeout(STEP_TIMEOUT_MS)

            _open_report_builder(page)
            _select_downloads_by_episode_day(page)
            _set_date_range(page, start, end)
            page.get_by_role("button", name=BTN_CREATE_REPORT).click(
                timeout=STEP_TIMEOUT_MS
            )

            outcome = _await_report(page, deadline)
            if outcome == "empty":
                return ExportResult(status="empty")

            dest = dest_dir / f"megaphone-daily-{start}_{end}.csv"
            from playwright.sync_api import TimeoutError as PlaywrightTimeout

            try:
                with page.expect_download(
                    timeout=download_timeout_ms
                ) as download_info:
                    page.get_by_role("button", name=BTN_EXPORT).first.click()
                download_info.value.save_as(str(dest))
            except PlaywrightTimeout as error:
                raise common.UpstreamChanged(
                    f"The Megaphone CSV export for {start}..{end} never delivered "
                    f"its download within {download_timeout_ms // 1000}s. Big "
                    "windows can be slow to generate server-side — retry, or "
                    "split the window.",
                    suggested_action=_UPSTREAM_ACTION,
                ) from error
            _require_logged_in(page)  # a login page can masquerade as a download
            return ExportResult(status="downloaded", csv_path=dest)
        finally:
            browser.close()


# ── CSV → staging → megaphone_episode_daily (all no-commit) ───────────────────


def _validate_header(header: list[str], file_name: str) -> None:
    """Loud, typed check that the export still has the columns we parse."""
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise common.UpstreamChanged(
            f"The Megaphone export {file_name} is missing expected column(s) "
            f"{missing}. Got columns: {header}. The Report Builder export format "
            "may have changed.",
            suggested_action=_UPSTREAM_ACTION,
        )


def _parse_downloads(value: str, file_name: str, row_number: int) -> int:
    """Read Megaphone's comma-grouped downloads cell ('1,907' -> 1907)."""
    cleaned = (value or "").strip().replace(",", "")
    try:
        return int(cleaned)
    except ValueError as error:
        raise common.ParseFailure(
            f"Could not read a whole number of downloads from {file_name} row "
            f"{row_number}: got {value!r}.",
        ) from error


def _parse_metric_date(value: str, file_name: str, row_number: int) -> str:
    """Validate the DAY cell is an ISO date ('2026-06-22') and return it as-is."""
    text = (value or "").strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as error:
        raise common.ParseFailure(
            f"Could not read an ISO date (YYYY-MM-DD) from the DAY column in "
            f"{file_name} row {row_number}: got {value!r}.",
        ) from error


def _megaphone_links(conn: sqlite3.Connection) -> dict[str, int]:
    """{Megaphone episode id -> registry episode_id} from the exact-id links."""
    return {
        row["external_id"]: row["episode_id"]
        for row in conn.execute(
            "SELECT episode_id, external_id FROM episode_platform_link"
            " WHERE platform = 'megaphone' AND external_id IS NOT NULL"
        )
    }


@dataclass
class IngestSummary:
    """What ingesting one export CSV produced, for logs + the backfill loop."""

    rows_written: int = 0
    rows_skipped_unmatched: int = 0
    batch_id: int | None = None
    reused_batch: bool = False  # the exact bytes were already staged (SHA-256)


def _stage_and_parse(
    conn: sqlite3.Connection,
    csv_path: Path,
    *,
    file_name: str,
    notes: str,
) -> IngestSummary:
    """Stage the export CSV (provenance + SHA-256 re-import dedupe), then parse
    it into megaphone_episode_daily. Does NOT commit — the caller owns the
    transaction (run_puller for the nightly sync; the backfill loop per chunk).

    Staging mirrors the T1.3 pattern (one ingestion_batches row + one
    raw_import_staging row per data line) but under source='megaphone_export' so
    the CSV-backfill parse stage never mistakes a daily export for the totals
    export. Byte-identical re-exports (same SHA-256) reuse the existing batch
    instead of re-staging.
    """
    raw_bytes = csv_path.read_bytes()
    content_hash = hashlib.sha256(raw_bytes).hexdigest()
    header, records = read_csv_records(csv_path)
    _validate_header(header, file_name)

    existing = conn.execute(
        "SELECT id FROM ingestion_batches"
        " WHERE source = ? AND content_hash = ? ORDER BY id DESC LIMIT 1",
        (SOURCE, content_hash),
    ).fetchone()
    if existing is not None:
        batch_id = int(existing[0])
        reused = True
    else:
        cursor = conn.execute(
            "INSERT INTO ingestion_batches"
            " (source, method, file_name, started_at, row_count, notes, content_hash)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                SOURCE,
                METHOD,
                file_name,
                common.now_iso(),
                len(records),
                notes,
                content_hash,
            ),
        )
        batch_id = int(cursor.lastrowid)
        conn.executemany(
            "INSERT INTO raw_import_staging"
            " (batch_id, source_file, row_number, raw_json) VALUES (?, ?, ?, ?)",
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
        reused = False

    links = _megaphone_links(conn)
    rows: list[dict[str, Any]] = []
    skipped = 0
    for row_number, record in enumerate(records, start=1):
        episode_id = links.get(record["EPISODE ID"])
        if episode_id is None:
            skipped += 1
            continue
        rows.append(
            {
                "episode_id": episode_id,
                "metric_date": _parse_metric_date(
                    record["DAY"], file_name, row_number
                ),
                "downloads": _parse_downloads(
                    record["DOWNLOADS"], file_name, row_number
                ),
                "ingestion_batch_id": batch_id,
            }
        )

    written = db.upsert(
        conn, "megaphone_episode_daily", rows, ["episode_id", "metric_date"]
    )
    return IngestSummary(
        rows_written=written,
        rows_skipped_unmatched=skipped,
        batch_id=batch_id,
        reused_batch=reused,
    )


# ── Shared plumbing ───────────────────────────────────────────────────────────


def _log(logger: common.JsonlLogger | None, event: str, **fields: Any) -> None:
    if logger is not None:
        logger.log(event, **fields)


def _last_success_date(conn: sqlite3.Connection, source: str) -> date | None:
    """Date of the most recent successful sync for `source`, or None (mirrors
    the other pullers so the trailing-window math is identical everywhere)."""
    row = conn.execute(
        "SELECT started_at FROM sync_runs"
        " WHERE source = ? AND status = 'success' ORDER BY id DESC LIMIT 1",
        (source,),
    ).fetchone()
    if row is None or not row[0]:
        return None
    try:
        return date.fromisoformat(str(row[0])[:10])
    except ValueError:
        return None


def _month_chunks(start: date, end: date) -> Iterator[tuple[date, date]]:
    """Calendar-month [chunk_start, chunk_end] spans covering [start, end].

    Month chunks keep each Report Builder export small and fast and make the
    backfill resumable at a natural boundary (the UI showed no hard range limit
    while scouting, but per-month is the safe default for a fragile export).
    """
    cursor = start
    while cursor <= end:
        if cursor.month == 12:
            month_end = date(cursor.year, 12, 31)
        else:
            month_end = date(cursor.year, cursor.month + 1, 1) - timedelta(days=1)
        yield cursor, min(month_end, end)
        cursor = month_end + timedelta(days=1)


# ── Nightly sync (no-commit body handed to run_puller) ────────────────────────


def _perform_sync(
    conn: sqlite3.Connection,
    exporter: ExporterFn,
    storage_state: Path,
    start: date,
    end: date,
    logger: common.JsonlLogger | None,
) -> int:
    """Export the trailing window, stage it, and upsert daily rows (no commit).

    An 'empty' export (valid session, no downloads in the window) is a success
    with 0 rows — never confused with an auth/layout failure, which the exporter
    raises as a typed error handled by run_puller.
    """
    with tempfile.TemporaryDirectory(prefix="megaphone-export-") as tmp:
        result = exporter(storage_state, start, end, Path(tmp))
        if result.status == "empty" or result.csv_path is None:
            _log(logger, "megaphone_export_empty", start=str(start), end=str(end))
            return 0

        file_name = f"{SOURCE}/daily-{start}_{end}.csv"
        summary = _stage_and_parse(
            conn,
            result.csv_path,
            file_name=file_name,
            notes=f"Megaphone daily downloads export {start}..{end}",
        )
    _log(
        logger,
        "megaphone_export_ingested",
        start=str(start),
        end=str(end),
        rows_written=summary.rows_written,
        rows_skipped_unmatched=summary.rows_skipped_unmatched,
        batch_id=summary.batch_id,
        reused_batch=summary.reused_batch,
    )
    return summary.rows_written


def run_sync(
    conn: sqlite3.Connection,
    *,
    today: date | None = None,
    logger: common.JsonlLogger | None = None,
    exporter: ExporterFn | None = None,
) -> common.PullerResult:
    """Run one Megaphone downloads sync on the shared self-healing +
    failure-isolation contract.

    `exporter` is injectable for offline tests; in production the real Playwright
    exporter is built inside the no-commit function, so even a missing session
    file is recorded as a proper AuthExpired heartbeat rather than crashing the
    orchestrator.
    """
    today = today or date.today()
    last_success = _last_success_date(conn, SOURCE)
    start, end = common.pull_window(last_success, today)

    def fn() -> int:
        active = exporter if exporter is not None else export_daily_downloads
        storage_state = _storage_state_path()
        return _perform_sync(conn, active, storage_state, start, end, logger)

    return common.run_puller(conn, SOURCE, fn, logger=logger)


# ── One-time historical daily backfill (NOT part of the nightly run) ──────────


@dataclass
class BackfillSummary:
    """What the historical daily backfill produced (for the CLI + the log tail)."""

    chunks_total: int = 0
    chunks_ingested: int = 0
    chunks_empty: int = 0
    chunks_skipped: int = 0  # already had rows in range (resumable)
    rows_written: int = 0
    rows_skipped_unmatched: int = 0


def _chunk_has_rows(conn: sqlite3.Connection, start: date, end: date) -> bool:
    """True if megaphone_episode_daily already covers this chunk (resume skip).

    Each chunk commits atomically, so 'any row in range' means the chunk was
    fully ingested — never a half-written chunk. Genuinely empty (pre-migration)
    chunks have no rows and are cheaply re-checked each run.
    """
    row = conn.execute(
        "SELECT 1 FROM megaphone_episode_daily"
        " WHERE metric_date >= ? AND metric_date <= ? LIMIT 1",
        (start.isoformat(), end.isoformat()),
    ).fetchone()
    return row is not None


def run_backfill(
    conn: sqlite3.Connection,
    *,
    today: date | None = None,
    exporter: ExporterFn | None = None,
    logger: common.JsonlLogger | None = None,
    force: bool = False,
) -> BackfillSummary:
    """One-time historical daily backfill (BACKFILL_START → yesterday), by month.

    Owns its own transaction: commits after each chunk so completed work
    survives a crash and a re-run resumes (chunks already covered are skipped
    unless `force`). Follows the incremental-logging law — the caller writes the
    run-header, and this logs one line per chunk the moment it is processed.
    A dead session aborts loudly (AuthExpired); it is NOT retried.
    """
    today = today or date.today()
    end = today - timedelta(days=1)  # yesterday (today is still accumulating)
    if exporter is not None:
        active = exporter
    else:
        # Backfill chunks are whole months — big ones (holiday peaks) need the
        # longer download timeout (see BACKFILL_EXPORT_TIMEOUT_MS note above).
        def active(state: Path, s: date, e: date, dest: Path) -> ExportResult:
            return export_daily_downloads(
                state, s, e, dest, download_timeout_ms=BACKFILL_EXPORT_TIMEOUT_MS
            )

    storage_state = _storage_state_path()

    summary = BackfillSummary()
    chunks = list(_month_chunks(BACKFILL_START, end))
    summary.chunks_total = len(chunks)

    # Project law: the run-header is the very FIRST log line, so the log is
    # understandable on its own and a crash mid-run loses nothing recoverable.
    _log(
        logger,
        "run_header",
        script="pullers.megaphone_export.run_backfill",
        source=SOURCE,
        window=[str(BACKFILL_START), str(end)],
        chunks=len(chunks),
        force=force,
        estimated_cost_usd=0,
        note="Megaphone dashboard export is free — no metered API cost.",
    )

    with tempfile.TemporaryDirectory(prefix="megaphone-backfill-") as tmp:
        tmp_dir = Path(tmp)
        exported_any = False
        for chunk_start, chunk_end in chunks:
            if not force and _chunk_has_rows(conn, chunk_start, chunk_end):
                summary.chunks_skipped += 1
                _log(
                    logger,
                    "backfill_chunk",
                    chunk=[str(chunk_start), str(chunk_end)],
                    status="skipped_has_rows",
                )
                continue

            if exported_any:
                time.sleep(BACKFILL_CHUNK_PAUSE_S)  # politeness between exports
            exported_any = True
            result = active(storage_state, chunk_start, chunk_end, tmp_dir)
            if result.status == "empty" or result.csv_path is None:
                summary.chunks_empty += 1
                _log(
                    logger,
                    "backfill_chunk",
                    chunk=[str(chunk_start), str(chunk_end)],
                    status="empty",
                )
                continue

            file_name = f"{SOURCE}/backfill-{chunk_start}_{chunk_end}.csv"
            ingest = _stage_and_parse(
                conn,
                result.csv_path,
                file_name=file_name,
                notes=f"Megaphone daily downloads backfill {chunk_start}..{chunk_end}",
            )
            conn.commit()  # persist this chunk so a crash resumes from here
            summary.chunks_ingested += 1
            summary.rows_written += ingest.rows_written
            summary.rows_skipped_unmatched += ingest.rows_skipped_unmatched
            _log(
                logger,
                "backfill_chunk",
                chunk=[str(chunk_start), str(chunk_end)],
                status="ingested",
                rows_written=ingest.rows_written,
                rows_skipped_unmatched=ingest.rows_skipped_unmatched,
                batch_id=ingest.batch_id,
            )

    _log(
        logger,
        "backfill_summary",
        chunks_total=summary.chunks_total,
        chunks_ingested=summary.chunks_ingested,
        chunks_empty=summary.chunks_empty,
        chunks_skipped=summary.chunks_skipped,
        rows_written=summary.rows_written,
        rows_skipped_unmatched=summary.rows_skipped_unmatched,
    )
    return summary


# ── CLI ────────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Megaphone downloads puller: nightly daily per-episode export."
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Database file (default: data/db/podcast.sqlite or $PODCAST_DB_PATH).",
    )
    args = parser.parse_args(argv)

    try:
        conn = db.connect(args.db)
    except FileNotFoundError as error:
        sys.stderr.write(f"Cannot start: {error}\n")
        return 1

    logger = common.JsonlLogger(SOURCE)
    try:
        result = run_sync(conn, logger=logger)
    finally:
        conn.close()

    if result.status == "success":
        print(
            f"Megaphone export sync OK: {result.rows_written} daily rows written "
            f"(sync run #{result.sync_run_id}). Log: {logger.path}"
        )
        return 0
    sys.stderr.write(
        f"Megaphone export sync FAILED ({result.error_type}): {result.error_message}\n"
        f"Suggested fix: {result.suggested_action}\n"
        "(Recorded in sync_runs for the health page.)\n"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
