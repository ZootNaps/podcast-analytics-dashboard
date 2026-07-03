"""Tests for the sync orchestrator (pullers/orchestrator.py, T2.5).

The orchestrator runs every registered puller ONCE, in order, against one shared
connection, then reports. Its job is NOT to isolate failures (run_sync/run_puller
already do that) but to:

  1. run each source's run_sync(conn, today=..., logger=...) in order,
  2. gracefully SKIP sources whose module isn't built yet (no failed sync_runs
     row — an unbuilt feature must never alarm the health page),
  3. record a FAILED row when an EXISTING module can't be imported,
  4. collect the PullerResults and derive an overall status
     (success / partial / failed),
  5. fire ONE macOS notification on any failure, naming the failed source(s),
  6. print a plain-language run summary and return the right exit code
     (0 on success/partial, 1 on total failure).

HARD RULE: every test uses its own temporary database (tmp_path) migrated via
the Node runner — NEVER the real data/db/podcast.sqlite. The puller MODULES are
mocked (we code against the shared run_sync interface), so these tests never
touch a live platform API.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pullers import common, db, orchestrator

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def migrated_db(tmp_path: Path) -> Path:
    """A fresh temp database with all migrations applied via the Node runner."""
    db_path = tmp_path / "test.sqlite"
    subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return db_path


def sync_runs_rows(db_path: Path) -> list[dict]:
    conn = db.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT id, source, started_at, finished_at, status, rows_written,"
            " error_type, error_message, suggested_action"
            " FROM sync_runs ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ── Fake puller modules (the shared run_sync interface) ──────────────────────


def make_success_run_sync(name: str, rows: int):
    """A fake run_sync that succeeds by writing `rows` via the real contract.

    Mirrors a real module: it records its heartbeat under its OWN source name
    (the module's SOURCE constant), which matches the registry entry."""

    def run_sync(conn, *, today=None, logger=None):
        return common.run_puller(conn, name, lambda: rows, logger=logger)

    return run_sync


def make_raising_run_sync(error: BaseException):
    """A fake run_sync that RAISES (as a buggy/expired source would) — the
    orchestrator must catch it and turn it into a failed row + result."""

    def run_sync(conn, *, today=None, logger=None):
        raise error

    return run_sync


def install_fake_loader(monkeypatch, mapping: dict[str, object]) -> None:
    """Patch the orchestrator's module loader so each import_path resolves to a
    fake run_sync callable, the NOT_IMPLEMENTED sentinel, or raises (for the
    'existing module fails to import' case, pass an Exception instance)."""

    def fake_load(import_path: str):
        value = mapping[import_path]
        if isinstance(value, BaseException):
            raise value
        return value

    monkeypatch.setattr(orchestrator, "_load_run_sync", fake_load)


def silence_notifications(monkeypatch) -> list[list[str]]:
    """Record notification bodies without shelling out to osascript."""
    sent: list[list[str]] = []
    monkeypatch.setattr(
        orchestrator, "_send_failure_notification", lambda failed: sent.append(failed)
    )
    return sent


# ── 1. Sources run in order against one connection ───────────────────────────


def test_all_success_reports_success_and_exit_zero(
    migrated_db, monkeypatch
) -> None:
    silence_notifications(monkeypatch)
    sources = [("alpha", "pkg.alpha"), ("beta", "pkg.beta")]
    install_fake_loader(
        monkeypatch,
        {
            "pkg.alpha": make_success_run_sync("alpha", 3),
            "pkg.beta": make_success_run_sync("beta", 7),
        },
    )
    conn = db.connect(migrated_db)
    try:
        summary = orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()

    assert summary.overall_status == "success"
    assert summary.exit_code == 0
    assert [r.source for r in summary.results] == ["alpha", "beta"]
    assert [r.rows_written for r in summary.results] == [3, 7]
    rows = sync_runs_rows(migrated_db)
    assert [r["source"] for r in rows] == ["alpha", "beta"]
    assert all(r["status"] == "success" for r in rows)


def test_sources_run_in_registry_order(migrated_db, monkeypatch) -> None:
    silence_notifications(monkeypatch)
    order: list[str] = []

    def tracker(name):
        def run_sync(conn, *, today=None, logger=None):
            order.append(name)
            return common.run_puller(conn, name, lambda: 1, logger=logger)

        return run_sync

    sources = [("a", "pkg.a"), ("b", "pkg.b"), ("c", "pkg.c")]
    install_fake_loader(
        monkeypatch,
        {"pkg.a": tracker("a"), "pkg.b": tracker("b"), "pkg.c": tracker("c")},
    )
    conn = db.connect(migrated_db)
    try:
        orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()
    assert order == ["a", "b", "c"]


# ── 2. Not-yet-built modules skip WITHOUT a failed sync_runs row ──────────────


def test_unbuilt_module_is_skipped_not_failed(migrated_db, monkeypatch) -> None:
    """A source whose module isn't built yet must be reported as skipped and
    must NOT write a failed sync_runs row (unbuilt features never alarm health)."""
    silence_notifications(monkeypatch)
    sources = [("built", "pkg.built"), ("future", "pkg.future")]
    install_fake_loader(
        monkeypatch,
        {
            "pkg.built": make_success_run_sync("built", 2),
            "pkg.future": orchestrator.NOT_IMPLEMENTED,
        },
    )
    conn = db.connect(migrated_db)
    try:
        summary = orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()

    assert summary.skipped == ["future"]
    assert summary.overall_status == "success"
    rows = sync_runs_rows(migrated_db)
    # Only the built source wrote a heartbeat; the skipped one wrote nothing.
    assert [r["source"] for r in rows] == ["built"]


def test_real_missing_module_resolves_to_not_implemented() -> None:
    """The real loader must classify a module that doesn't exist yet as
    NOT_IMPLEMENTED, not raise.

    (pullers.spotify and pullers.megaphone_export used to be examples here too;
    building them in T3.2 / T3.4 intentionally auto-activates each source, so
    they now resolve to run_sync. We use a permanently-nonexistent module as the
    not-yet-built stand-in.)"""
    assert (
        orchestrator._load_run_sync("pullers.nonexistent_source")
        is orchestrator.NOT_IMPLEMENTED
    )
    # The now-built sources resolve to real callables (auto-activation on build).
    assert callable(orchestrator._load_run_sync("pullers.spotify"))
    assert callable(orchestrator._load_run_sync("pullers.megaphone_export"))


# ── 3. An EXISTING module that fails to import records a FAILED row ───────────


def test_existing_module_import_error_records_failed_row(
    migrated_db, monkeypatch
) -> None:
    silence_notifications(monkeypatch)
    sources = [("broken", "pkg.broken"), ("good", "pkg.good")]
    install_fake_loader(
        monkeypatch,
        {
            "pkg.broken": ImportError("cannot import name 'foo' from pkg.broken"),
            "pkg.good": make_success_run_sync("good", 1),
        },
    )
    conn = db.connect(migrated_db)
    try:
        summary = orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()

    assert summary.overall_status == "partial"
    rows = {r["source"]: r for r in sync_runs_rows(migrated_db)}
    assert rows["broken"]["status"] == "failed"
    assert rows["broken"]["suggested_action"]  # actionable, never blank
    assert rows["good"]["status"] == "success"
    # The good source still ran despite the broken one.
    assert "good" in {r.source for r in summary.results}


# ── 4. Overall status derivation ─────────────────────────────────────────────


def test_all_failed_is_status_failed_and_exit_one(migrated_db, monkeypatch) -> None:
    silence_notifications(monkeypatch)
    sources = [("x", "pkg.x"), ("y", "pkg.y")]
    install_fake_loader(
        monkeypatch,
        {
            "pkg.x": make_raising_run_sync(common.NetworkTransient("down")),
            "pkg.y": make_raising_run_sync(common.AuthExpired("expired")),
        },
    )
    conn = db.connect(migrated_db)
    try:
        summary = orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()
    assert summary.overall_status == "failed"
    assert summary.exit_code == 1


def test_mixed_is_partial_and_exit_zero(migrated_db, monkeypatch) -> None:
    silence_notifications(monkeypatch)
    sources = [("ok", "pkg.ok"), ("bad", "pkg.bad")]
    install_fake_loader(
        monkeypatch,
        {
            "pkg.ok": make_success_run_sync("ok", 5),
            "pkg.bad": make_raising_run_sync(common.AuthExpired("expired")),
        },
    )
    conn = db.connect(migrated_db)
    try:
        summary = orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()
    # Partial is visible via health, NOT via a non-zero exit code (launchd
    # must not treat a partial sync as a hard failure).
    assert summary.overall_status == "partial"
    assert summary.exit_code == 0


# ── 5. Notifications ─────────────────────────────────────────────────────────


def test_notification_fires_once_naming_failed_sources(
    migrated_db, monkeypatch
) -> None:
    sent = silence_notifications(monkeypatch)
    sources = [("ok", "pkg.ok"), ("bad", "pkg.bad"), ("worse", "pkg.worse")]
    install_fake_loader(
        monkeypatch,
        {
            "pkg.ok": make_success_run_sync("ok", 1),
            "pkg.bad": make_raising_run_sync(common.AuthExpired("expired")),
            "pkg.worse": make_raising_run_sync(common.NetworkTransient("down")),
        },
    )
    conn = db.connect(migrated_db)
    try:
        orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()
    # Exactly one notification for the whole run, naming both failed sources.
    assert len(sent) == 1
    assert sent[0] == ["bad", "worse"]


def test_no_notification_when_all_succeed(migrated_db, monkeypatch) -> None:
    sent = silence_notifications(monkeypatch)
    sources = [("ok", "pkg.ok")]
    install_fake_loader(monkeypatch, {"pkg.ok": make_success_run_sync("ok", 1)})
    conn = db.connect(migrated_db)
    try:
        orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()
    assert sent == []


def test_send_failure_notification_shells_out_to_osascript(monkeypatch) -> None:
    """The real notifier calls osascript with a display-notification script that
    names the failed sources under the 'Podcast sync' title."""
    calls: list[dict] = []

    def fake_run(args, **kwargs):
        calls.append({"args": args, "kwargs": kwargs})

        class _R:
            returncode = 0

        return _R()

    monkeypatch.setattr(orchestrator.subprocess, "run", fake_run)
    orchestrator._send_failure_notification(["spotify", "youtube"])

    assert len(calls) == 1
    argv = calls[0]["args"]
    assert argv[0] == "osascript"
    assert "-e" in argv
    script = argv[argv.index("-e") + 1]
    assert "display notification" in script
    assert "Podcast sync" in script
    assert "spotify" in script and "youtube" in script


def test_notification_failure_never_raises(monkeypatch) -> None:
    """osascript blowing up (or being absent) must never fail the sync."""

    def boom(*args, **kwargs):
        raise OSError("osascript not found")

    monkeypatch.setattr(orchestrator.subprocess, "run", boom)
    # Must swallow, not raise.
    orchestrator._send_failure_notification(["spotify"])


# ── 6. Kill-switch: the phase's named validation ─────────────────────────────


def test_kill_switch_auth_expired_midsequence(migrated_db, monkeypatch) -> None:
    """A source raising AuthExpired mid-sequence must NOT stop the later sources;
    overall status is 'partial', the notification fires, and the failed source's
    sync_runs row carries the verbatim suggested_action for the health page."""
    sent = silence_notifications(monkeypatch)
    action = "Re-capture the session — run: npm run capture:spotify"
    sources = [
        ("megaphone_api", "pkg.mega"),
        ("spotify", "pkg.spotify"),
        ("youtube", "pkg.youtube"),
    ]
    install_fake_loader(
        monkeypatch,
        {
            "pkg.mega": make_success_run_sync("megaphone_api", 4),
            "pkg.spotify": make_raising_run_sync(
                common.AuthExpired("session cookie expired", suggested_action=action)
            ),
            "pkg.youtube": make_success_run_sync("youtube", 9),
        },
    )
    conn = db.connect(migrated_db)
    try:
        summary = orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()

    assert summary.overall_status == "partial"
    assert summary.exit_code == 0
    # The source AFTER the failure still ran and succeeded.
    by_source = {r.source: r for r in summary.results}
    assert by_source["megaphone_api"].status == "success"
    assert by_source["spotify"].status == "failed"
    assert by_source["youtube"].status == "success"
    # Notification fired once, naming the failed source.
    assert sent == [["spotify"]]
    # The failed row carries the verbatim, actionable suggested_action.
    rows = {r["source"]: r for r in sync_runs_rows(migrated_db)}
    assert rows["spotify"]["status"] == "failed"
    assert rows["spotify"]["error_type"] == "AuthExpired"
    assert rows["spotify"]["suggested_action"] == action


# ── 7. Summary formatting + default registry ─────────────────────────────────


def test_format_summary_is_plain_language(migrated_db, monkeypatch) -> None:
    silence_notifications(monkeypatch)
    sources = [("ok", "pkg.ok"), ("bad", "pkg.bad"), ("future", "pkg.future")]
    action = "Re-run: npm run sync"
    install_fake_loader(
        monkeypatch,
        {
            "pkg.ok": make_success_run_sync("ok", 11),
            "pkg.bad": make_raising_run_sync(
                common.NetworkTransient("down", suggested_action=action)
            ),
            "pkg.future": orchestrator.NOT_IMPLEMENTED,
        },
    )
    conn = db.connect(migrated_db)
    try:
        summary = orchestrator.run_sync_all(conn, sources=sources)
    finally:
        conn.close()
    text = orchestrator.format_summary(summary)
    assert "ok" in text and "11" in text
    assert "bad" in text and action in text  # failed source shows its fix
    assert "future" in text  # skipped source is visible, labeled not-a-failure
    assert "PARTIAL" in text.upper()


def test_default_registry_matches_runtime_view_order() -> None:
    """The default SOURCES registry runs in the solution's Primary Flow order:
    Megaphone API → Megaphone export → YouTube → Spotify."""
    names = [name for name, _ in orchestrator.SOURCES]
    assert names == ["megaphone_api", "megaphone_export", "youtube", "spotify"]
