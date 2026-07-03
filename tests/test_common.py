"""Tests for the shared puller contract (pullers/common.py, T2.1).

This module is the contract EVERY backbone puller (YouTube, Megaphone metadata,
Spotify) builds on:

  1. pull_window()   — the trailing-window calc that makes laptop sleep harmless
  2. typed errors    — AuthExpired / UpstreamChanged / ParseFailure /
                       NetworkTransient, each with a plain-language message AND a
                       suggested_action string the health UI shows verbatim
  3. sync_runs helpers — record_sync_start / _success / _failure heartbeats
  4. run_puller()    — failure-isolation wrapper: one source failing never halts
                       the others (it RETURNS a result, never re-raises)
  5. JsonlLogger     — structured JSON logging to logs/ (staging.py pattern)
  6. cross-runtime constant sync — WINDOW_DAYS must equal the TS
     TRAILING_WINDOW_DAYS in lib/metrics/gaps.ts, forever, or gap-vs-zero
     rendering silently disagrees with what the pullers actually fetch.

HARD RULE: every test uses its own temporary database (tmp_path) — NEVER the
real data/db/podcast.sqlite.
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from pullers import common, db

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
    """Every sync_runs row as plain dicts, oldest first."""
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


# ── 1. Trailing-window calc (solution.md §Implementation Examples) ────────────


class TestPullWindow:
    def test_normal_run_fetches_the_trailing_window(self) -> None:
        """A recent success → re-fetch exactly the last WINDOW_DAYS days."""
        today = date(2026, 7, 2)
        last_success = date(2026, 7, 1)  # yesterday: well inside the window
        start, end = common.pull_window(last_success, today)
        assert end == today
        assert start == date(2026, 6, 18)  # 2026-07-02 minus 14 days
        assert (end - start).days == common.WINDOW_DAYS

    def test_first_run_reaches_back_the_full_recovery_window(self) -> None:
        """No prior success → first run backfills RECOVERY_DAYS, not just 14."""
        today = date(2026, 7, 2)
        start, end = common.pull_window(None, today)
        assert end == today
        assert start == today - timedelta(days=common.RECOVERY_DAYS)
        assert (end - start).days == common.RECOVERY_DAYS

    def test_post_gap_extends_back_to_re_cover_the_missed_days(self) -> None:
        """Laptop off 30 days → the window stretches to re-cover the gap, so a
        14-day window can never leave a permanent hole (self-healing)."""
        today = date(2026, 7, 2)
        last_success = today - timedelta(days=30)  # older than WINDOW_DAYS
        start, end = common.pull_window(last_success, today)
        assert end == today
        # Must reach at least as far back as the last good day.
        assert start <= last_success
        assert (end - start).days >= 30

    def test_post_gap_is_capped_at_the_recovery_window(self) -> None:
        """A very old last-success (a year) must not fetch unbounded history."""
        today = date(2026, 7, 2)
        last_success = today - timedelta(days=365)
        start, end = common.pull_window(last_success, today)
        assert start == today - timedelta(days=common.RECOVERY_DAYS)

    def test_success_exactly_at_window_edge_still_uses_normal_window(self) -> None:
        today = date(2026, 7, 2)
        last_success = today - timedelta(days=common.WINDOW_DAYS)
        start, end = common.pull_window(last_success, today)
        assert start == today - timedelta(days=common.WINDOW_DAYS)


# ── 2. Typed error taxonomy (solution.md §System-Wide Patterns) ───────────────


class TestErrorTaxonomy:
    ALL_ERRORS = [
        common.AuthExpired,
        common.UpstreamChanged,
        common.ParseFailure,
        common.NetworkTransient,
    ]

    def test_every_error_carries_its_type_and_a_default_action(self) -> None:
        for cls in self.ALL_ERRORS:
            err = cls("something went wrong")
            assert err.error_type == cls.__name__
            assert isinstance(err.suggested_action, str)
            assert err.suggested_action.strip(), (
                f"{cls.__name__} must ship a non-empty suggested_action"
            )
            assert str(err) == "something went wrong"

    def test_all_errors_share_the_puller_error_base(self) -> None:
        for cls in self.ALL_ERRORS:
            assert issubclass(cls, common.PullerError)

    def test_suggested_action_is_overridable_per_source(self) -> None:
        """The health UI shows this verbatim, so a source can supply its own
        one-step fix (e.g. the exact command to re-capture a session)."""
        err = common.AuthExpired(
            "Spotify session expired",
            suggested_action="Spotify session expired — run: npm run capture:spotify",
        )
        assert err.suggested_action == (
            "Spotify session expired — run: npm run capture:spotify"
        )

    def test_error_types_are_exactly_the_taxonomy(self) -> None:
        assert {c.__name__ for c in self.ALL_ERRORS} == {
            "AuthExpired",
            "UpstreamChanged",
            "ParseFailure",
            "NetworkTransient",
        }


# ── 3. sync_runs heartbeat helpers ───────────────────────────────────────────


class TestSyncRunHeartbeats:
    def test_record_sync_start_writes_an_in_progress_row(self, migrated_db) -> None:
        conn = db.connect(migrated_db)
        try:
            run_id = common.record_sync_start(conn, "youtube")
        finally:
            conn.close()
        rows = sync_runs_rows(migrated_db)
        assert len(rows) == 1
        row = rows[0]
        assert row["id"] == run_id
        assert row["source"] == "youtube"
        assert row["started_at"]  # NOT NULL, populated
        # Not-yet-finished runs must read as a FAILURE until finalized, so a
        # crash mid-run shows up loud (red) rather than silently vanishing.
        assert row["status"] == "failed"
        assert row["finished_at"] is None

    def test_record_sync_success_finalizes_and_clears_error_fields(
        self, migrated_db
    ) -> None:
        conn = db.connect(migrated_db)
        try:
            run_id = common.record_sync_start(conn, "youtube")
            common.record_sync_success(conn, run_id, rows_written=42)
        finally:
            conn.close()
        row = sync_runs_rows(migrated_db)[0]
        assert row["status"] == "success"
        assert row["rows_written"] == 42
        assert row["finished_at"]
        assert row["error_type"] is None
        assert row["error_message"] is None
        assert row["suggested_action"] is None

    def test_record_sync_failure_writes_type_message_and_action(
        self, migrated_db
    ) -> None:
        conn = db.connect(migrated_db)
        try:
            run_id = common.record_sync_start(conn, "spotify")
            err = common.AuthExpired(
                "Spotify session expired",
                suggested_action="run: npm run capture:spotify",
            )
            common.record_sync_failure(conn, run_id, err)
        finally:
            conn.close()
        row = sync_runs_rows(migrated_db)[0]
        assert row["status"] == "failed"
        assert row["error_type"] == "AuthExpired"
        assert row["error_message"] == "Spotify session expired"
        assert row["suggested_action"] == "run: npm run capture:spotify"
        assert row["rows_written"] == 0

    def test_generic_exception_gets_a_safe_default_action(self, migrated_db) -> None:
        """An unexpected (non-typed) error still records an actionable row —
        never a bare traceback with no next step for the non-coder owner."""
        conn = db.connect(migrated_db)
        try:
            run_id = common.record_sync_start(conn, "youtube")
            common.record_sync_failure(conn, run_id, ValueError("boom"))
        finally:
            conn.close()
        row = sync_runs_rows(migrated_db)[0]
        assert row["status"] == "failed"
        assert row["error_type"]  # some non-empty classification
        assert row["suggested_action"] and row["suggested_action"].strip()


# ── 4. run_puller failure isolation ──────────────────────────────────────────


class TestRunPuller:
    def test_success_commits_data_and_writes_one_success_row(
        self, migrated_db
    ) -> None:
        conn = db.connect(migrated_db)
        try:

            def puller() -> int:
                conn.execute("INSERT INTO shows (title) VALUES ('The ONE Thing')")
                return 1

            result = common.run_puller(conn, "megaphone_api", puller)
        finally:
            conn.close()

        assert result.status == "success"
        assert result.rows_written == 1
        # Data committed.
        conn2 = db.connect(migrated_db)
        try:
            n = conn2.execute("SELECT COUNT(*) FROM shows").fetchone()[0]
        finally:
            conn2.close()
        assert n == 1
        row = sync_runs_rows(migrated_db)[0]
        assert row["status"] == "success"
        assert row["rows_written"] == 1

    def test_failure_returns_and_rolls_back_partial_data(self, migrated_db) -> None:
        """A puller that writes some rows THEN fails must leave NO partial data
        behind, and must NOT raise past run_puller (so siblings keep running)."""
        conn = db.connect(migrated_db)
        try:

            def puller() -> int:
                conn.execute("INSERT INTO shows (title) VALUES ('half-written')")
                raise common.NetworkTransient("connection dropped mid-write")

            result = common.run_puller(conn, "youtube", puller)  # must NOT raise
        finally:
            conn.close()

        assert result.status == "failed"
        assert result.error_type == "NetworkTransient"
        # The half-written show was rolled back.
        conn2 = db.connect(migrated_db)
        try:
            n = conn2.execute("SELECT COUNT(*) FROM shows").fetchone()[0]
        finally:
            conn2.close()
        assert n == 0
        row = sync_runs_rows(migrated_db)[0]
        assert row["status"] == "failed"
        assert row["error_type"] == "NetworkTransient"

    def test_one_failure_does_not_halt_the_other_sources(self, migrated_db) -> None:
        """The kill-switch guarantee: loop over three pullers where the middle
        one blows up; the first and last still complete and record success."""
        conn = db.connect(migrated_db)
        try:

            def ok_a() -> int:
                return 3

            def boom() -> int:
                raise common.AuthExpired("session died")

            def ok_b() -> int:
                return 7

            results = [
                common.run_puller(conn, "megaphone_api", ok_a),
                common.run_puller(conn, "spotify", boom),
                common.run_puller(conn, "youtube", ok_b),
            ]
        finally:
            conn.close()

        by_source = {r.source: r for r in results}
        assert by_source["megaphone_api"].status == "success"
        assert by_source["spotify"].status == "failed"
        assert by_source["youtube"].status == "success"

        rows = {r["source"]: r for r in sync_runs_rows(migrated_db)}
        assert rows["megaphone_api"]["status"] == "success"
        assert rows["youtube"]["status"] == "success"
        assert rows["spotify"]["status"] == "failed"

    def test_run_puller_logs_start_and_outcome_when_given_a_logger(
        self, migrated_db, tmp_path
    ) -> None:
        log_dir = tmp_path / "logs"
        logger = common.JsonlLogger("youtube", log_dir=log_dir)
        conn = db.connect(migrated_db)
        try:
            common.run_puller(conn, "youtube", lambda: 5, logger=logger)
        finally:
            conn.close()
        entries = [json.loads(line) for line in logger.path.read_text().splitlines()]
        types = [e["type"] for e in entries]
        assert "puller_start" in types
        assert "puller_success" in types


# ── 5. Structured JSON logging (staging.py pattern) ──────────────────────────


class TestJsonlLogger:
    def test_writes_one_json_object_per_line_to_logs_dir(self, tmp_path) -> None:
        log_dir = tmp_path / "logs"
        logger = common.JsonlLogger("youtube", log_dir=log_dir)
        logger.log("run_start", source="youtube", window_days=14)
        logger.log("run_summary", rows_written=42)

        assert logger.path.parent == log_dir
        assert logger.path.suffix == ".jsonl"
        lines = logger.path.read_text().splitlines()
        assert len(lines) == 2
        first = json.loads(lines[0])
        assert first["type"] == "run_start"
        assert first["source"] == "youtube"
        assert first["window_days"] == 14
        assert first["timestamp"]  # every entry is timestamped

    def test_log_dir_is_created_if_missing(self, tmp_path) -> None:
        log_dir = tmp_path / "does" / "not" / "exist"
        logger = common.JsonlLogger("spotify", log_dir=log_dir)
        logger.log("run_start")
        assert logger.path.exists()


# ── 6. Cross-runtime constant sync (required by T1.7's completion note) ───────


def test_window_days_matches_typescript_trailing_window_days() -> None:
    """pullers/common.WINDOW_DAYS and lib/metrics/gaps.ts TRAILING_WINDOW_DAYS
    describe the SAME trailing window. If they ever drift, gap-vs-zero rendering
    silently disagrees with what the pullers actually fetch. This test parses
    the TS constant from the file text and asserts equality so drift is caught."""
    ts_text = (REPO_ROOT / "lib" / "metrics" / "gaps.ts").read_text()
    match = re.search(
        r"TRAILING_WINDOW_DAYS\s*=\s*(\d+)", ts_text
    )
    assert match, (
        "Could not find `TRAILING_WINDOW_DAYS = <n>` in lib/metrics/gaps.ts — "
        "the cross-runtime window constant. If it was renamed or moved, update "
        "this test and pullers/common.py together."
    )
    ts_value = int(match.group(1))
    assert ts_value == common.WINDOW_DAYS, (
        f"Window drift: gaps.ts TRAILING_WINDOW_DAYS={ts_value} but "
        f"common.WINDOW_DAYS={common.WINDOW_DAYS}. Both must describe the same "
        "trailing window — change them together."
    )


# ── 7. Simulated-failure validation (end-to-end through run_puller) ──────────


def test_simulated_auth_failure_produces_actionable_sync_row(migrated_db) -> None:
    """A puller raising AuthExpired must land a sync_runs row with
    error_type='AuthExpired' and a non-empty, actionable suggested_action —
    exactly what the health page shows the owner to fix it himself."""
    conn = db.connect(migrated_db)
    try:

        action = "Spotify session expired — run: npm run capture:spotify"

        def puller() -> int:
            raise common.AuthExpired(
                "Spotify for Creators session cookie expired",
                suggested_action=action,
            )

        result = common.run_puller(conn, "spotify", puller)
    finally:
        conn.close()

    assert result.status == "failed"
    row = sync_runs_rows(migrated_db)[0]
    assert row["source"] == "spotify"
    assert row["error_type"] == "AuthExpired"
    assert row["suggested_action"] == (
        "Spotify session expired — run: npm run capture:spotify"
    )
    assert row["error_message"]  # the plain-language what-happened
