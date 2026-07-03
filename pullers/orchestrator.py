"""Sync orchestrator: run every backbone puller once, then report (T2.5).

`npm run sync` (launchd fires it daily / on wake) calls this. It is the top of
the Primary Flow in solution.md §Runtime View:

  1. Open ONE shared writer connection (the pullers are the only writers, and
     running them one-at-a-time on a single connection serializes writes by
     design — no lock contention between sources).
  2. Run each registered source's run_sync(conn, today=..., logger=...) IN
     ORDER: Megaphone API → Megaphone export → YouTube → Spotify.
  3. Failure isolation already lives inside run_sync/run_puller (pullers/common.py):
     each returns a PullerResult and never re-raises, so one dead source can
     never halt the rest. The orchestrator just collects those results — and,
     defensively, catches any source that raises OUTSIDE its own boundary and
     turns it into the same failed PullerResult, so a buggy puller still can't
     take the whole run down.
  4. Derive an overall status — success (all ok), partial (some ok, some failed),
     or failed (all failed).
  5. On ANY failure, fire ONE macOS notification naming the failed source(s)
     (osascript). A notification that itself fails is swallowed — telling the
     owner is best-effort and must never fail the sync.
  6. Print a plain-language run summary and exit 0 (success or partial) or 1
     (total failure / orchestrator-level crash).

Why partial exits 0: launchd/monitoring treat a non-zero exit as "the job
broke". A partial sync did its job — it ran every source and recorded exactly
which one failed. That failure is surfaced to the owner through the health page
and the notification, not through the process exit code. Only a TOTAL failure
(or a crash that stops the orchestrator from running at all) exits 1.

Registry design: SOURCES is a list of (source_name, import_path). Modules are
resolved LAZILY so a source that isn't built yet (megaphone_export, spotify
arrive later) is reported as SKIPPED — with NO sync_runs row — instead of
crashing the run or alarming the health page about an unbuilt feature. An
EXISTING module that fails to import IS a real problem, so it records a failed
row.

Run manually:  npm run sync   (or: uv run python -m pullers.orchestrator)
"""

from __future__ import annotations

import importlib
import importlib.util
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field

from pullers import common, db

# ── Source registry (solution.md §Runtime View — Primary Flow order) ──────────
#
# (source_name, import_path). source_name is the sync_runs `source` value and
# must match what each puller module records. Order is the Primary Flow order:
# Megaphone API → Megaphone export → YouTube → Spotify. Sources whose module
# isn't built yet resolve to NOT_IMPLEMENTED and are skipped (no failed row).
SOURCES: list[tuple[str, str]] = [
    ("megaphone_api", "pullers.megaphone_api"),
    ("megaphone_export", "pullers.megaphone_export"),
    ("youtube", "pullers.youtube"),
    ("spotify", "pullers.spotify"),
]

# The title every sync notification carries (macOS Notification Center groups by
# it, so the owner sees "Podcast sync" alerts together).
NOTIFICATION_TITLE = "Podcast sync"

# Sentinel: a registered source whose module hasn't been built yet. Distinct
# from None so a module accidentally exposing `run_sync = None` can't be mistaken
# for "not implemented".
NOT_IMPLEMENTED = object()


# ── Run summary ──────────────────────────────────────────────────────────────


@dataclass
class OrchestratorSummary:
    """The outcome of one full sync: what ran, what was skipped, and the verdict."""

    overall_status: str  # success | partial | failed
    results: list[common.PullerResult] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def failed_sources(self) -> list[str]:
        """Names of sources that failed, in run order — what the notification lists."""
        return [r.source for r in self.results if r.status == "failed"]

    @property
    def exit_code(self) -> int:
        """0 for success/partial (launchd shouldn't treat a partial as broken),
        1 only for a total failure."""
        return 1 if self.overall_status == "failed" else 0


# ── Module resolution (lazy, skip-vs-fail) ───────────────────────────────────


def _load_run_sync(import_path: str) -> Callable | object:
    """Resolve a source's run_sync callable.

    Returns NOT_IMPLEMENTED if the module doesn't exist yet (a source planned
    for a later phase) — the caller SKIPS it without a failed row. Raises if the
    module exists but can't be imported (a real, fixable problem) — the caller
    records a failed row.
    """
    try:
        spec = importlib.util.find_spec(import_path)
    except ModuleNotFoundError:
        # A parent package is missing — treat as not-yet-built rather than crash.
        return NOT_IMPLEMENTED
    if spec is None:
        return NOT_IMPLEMENTED
    module = importlib.import_module(import_path)  # may raise for a broken module
    return module.run_sync


def _raiser(error: BaseException) -> Callable[[], int]:
    """A zero-arg fn that re-raises `error`, so run_puller can turn an exception
    raised OUTSIDE a puller's own boundary (an import failure, or a run_sync that
    raised instead of returning a result) into a proper failed sync_runs row."""

    def _fn() -> int:
        raise error

    return _fn


# ── Notifications ────────────────────────────────────────────────────────────


def _applescript_quote(text: str) -> str:
    """Escape a string for embedding inside an AppleScript double-quoted literal."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _send_failure_notification(failed_sources: list[str]) -> None:
    """Best-effort macOS notification naming the failed source(s).

    ANY error here (osascript missing, non-zero exit, timeout) is swallowed:
    failing to notify must never fail the sync itself.
    """
    names = ", ".join(failed_sources) if failed_sources else "one or more sources"
    body = f"Sync failed for: {names}. Run 'npm run health' to see the fix."
    script = (
        f'display notification "{_applescript_quote(body)}" '
        f'with title "{_applescript_quote(NOTIFICATION_TITLE)}"'
    )
    try:
        subprocess.run(
            ["osascript", "-e", script],
            check=False,
            capture_output=True,
            timeout=10,
        )
    except Exception:  # noqa: BLE001 - notification is best-effort, never fatal
        pass


# ── Core orchestration ───────────────────────────────────────────────────────


def _derive_status(results: list[common.PullerResult]) -> str:
    """success (all ok / none ran), failed (all ran-sources failed), else partial."""
    failed = [r for r in results if r.status == "failed"]
    if not failed:
        return "success"
    succeeded = [r for r in results if r.status == "success"]
    return "failed" if not succeeded else "partial"


def run_sync_all(
    conn,
    *,
    today=None,
    logger: common.JsonlLogger | None = None,
    sources: list[tuple[str, str]] | None = None,
) -> OrchestratorSummary:
    """Run every registered source once, print a summary, notify on failure.

    All writes go through the single `conn` (writers serialized by running one
    source at a time). Returns an OrchestratorSummary; never re-raises a source's
    failure. `today` is threaded to each run_sync for deterministic windows in
    tests; `sources` overrides the default registry (used by tests).
    """
    logger = logger or common.JsonlLogger("sync")
    registry = sources if sources is not None else SOURCES

    logger.log("sync_start", sources=[name for name, _ in registry])

    results: list[common.PullerResult] = []
    skipped: list[str] = []

    for name, import_path in registry:
        try:
            run_sync = _load_run_sync(import_path)
        except Exception as err:  # noqa: BLE001 - existing module failed to import
            logger.log("source_import_failed", source=name, error=str(err))
            results.append(common.run_puller(conn, name, _raiser(err), logger=logger))
            continue

        if run_sync is NOT_IMPLEMENTED:
            skipped.append(name)
            logger.log("source_skipped", source=name, reason="not_implemented")
            continue

        try:
            result = run_sync(conn, today=today, logger=logger)
        except BaseException as err:  # noqa: BLE001 - source raised outside its boundary
            # run_sync is supposed to isolate its own failures; if it didn't,
            # convert the raise into a failed row so siblings still run.
            logger.log("source_raised", source=name, error=str(err))
            result = common.run_puller(conn, name, _raiser(err), logger=logger)
        results.append(result)

    overall = _derive_status(results)
    summary = OrchestratorSummary(
        overall_status=overall, results=results, skipped=skipped
    )

    logger.log(
        "sync_summary",
        overall_status=overall,
        succeeded=[r.source for r in results if r.status == "success"],
        failed=summary.failed_sources,
        skipped=skipped,
    )

    print(format_summary(summary))

    if summary.failed_sources:
        _send_failure_notification(summary.failed_sources)

    return summary


def format_summary(summary: OrchestratorSummary) -> str:
    """A plain-language, non-coder-readable run report."""
    lines = [f"Sync complete — overall status: {summary.overall_status.upper()}"]
    for r in summary.results:
        if r.status == "success":
            lines.append(f"  [OK]     {r.source}: {r.rows_written} rows written")
        else:
            lines.append(f"  [FAILED] {r.source}: {r.error_message}")
            if r.suggested_action:
                lines.append(f"           Fix: {r.suggested_action}")
    for name in summary.skipped:
        lines.append(
            f"  [SKIP]   {name}: not built yet (arrives in a later phase) "
            f"— not a failure"
        )
    return "\n".join(lines)


def main() -> int:
    """Entry point for `npm run sync`. Returns the process exit code."""
    logger = common.JsonlLogger("sync")
    try:
        conn = db.connect()
    except Exception as err:  # noqa: BLE001 - can't even open the DB → hard failure
        sys.stderr.write(
            "Sync could not start — the database could not be opened.\n"
            f"{err}\n"
        )
        logger.log("orchestrator_crash", stage="db_connect", error=str(err))
        _send_failure_notification(["(could not start — database unavailable)"])
        return 1

    try:
        summary = run_sync_all(conn, logger=logger)
    finally:
        conn.close()
    return summary.exit_code


if __name__ == "__main__":
    sys.exit(main())
