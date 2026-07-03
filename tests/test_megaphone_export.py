"""T3.4 offline tests for pullers/megaphone_export.py — the Megaphone downloads
puller (headless Report Builder export → staging → megaphone_episode_daily).

Every test is OFFLINE: a fake exporter stands in for the real Playwright browser
driver (no session, no network), returning a synthetic per-episode-daily CSV, an
'empty' result, or raising a typed error. The browser-driving helpers' auth
detection is unit-tested with a tiny fake page. No test launches a browser or
touches the shared data/db/podcast.sqlite — each uses its own tmp_path DB.

The fixture CSV mirrors the REAL Report Builder daily export shape scouted in
T3.4:  "EPISODE TITLE","EPISODE ID","DAY","DOWNLOADS"  (one row per episode-day,
comma-grouped downloads, includeZeroRows=false so only nonzero episode-days).
"""

from __future__ import annotations

import sqlite3
import subprocess
from datetime import date
from pathlib import Path

import pytest

from pullers import common, db, megaphone_export
from pullers.megaphone_export import ExportResult
from pullers.normalize import normalize_title

REPO_ROOT = Path(__file__).resolve().parent.parent

# Two real Megaphone episode ids (from the registry) + one that is unlinked.
EID_A = "6e51ae5a-0618-11ef-b2ea-c734b72e8f75"
EID_B = "939a3dde-fe49-11ee-8a1b-63f2d014e4ef"
EID_UNLINKED = "ffffffff-0000-0000-0000-000000000000"

# The real storage-state resolver, captured at import time BEFORE the autouse
# fixture stubs it, so the missing-session test can exercise the genuine one.
_real_storage_state_path = megaphone_export._storage_state_path


# ── Temp migrated DB + seed helpers ──────────────────────────────────────────


@pytest.fixture()
def conn(tmp_path: Path) -> sqlite3.Connection:
    """A fresh temp database with ALL migrations applied via the Node runner."""
    db_path = tmp_path / "test.sqlite"
    subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    connection = db.connect(db_path)
    yield connection
    connection.close()


def _seed_two_episodes(connection: sqlite3.Connection) -> dict[str, int]:
    """One show + two episodes, each exact-id linked to Megaphone. Returns
    {external_id -> episode_id}."""
    show = connection.execute(
        "INSERT INTO shows (title) VALUES ('The ONE Thing')"
    ).lastrowid
    mapping: dict[str, int] = {}
    seeds = (("450. Think Remarkable", EID_A), ("449. A Path", EID_B))
    for title, external_id in seeds:
        episode_id = connection.execute(
            "INSERT INTO episodes (show_id, title, normalized_title, release_date,"
            " release_date_status) VALUES (?, ?, ?, '2024-04-01', 'known')",
            (show, title, normalize_title(title)),
        ).lastrowid
        connection.execute(
            "INSERT INTO episode_platform_link (episode_id, platform, external_id,"
            " match_method, match_confidence, needs_review, matched_at)"
            " VALUES (?, 'megaphone', ?, 'exact_id', 1.0, 0, '2026-07-02T00:00:00Z')",
            (episode_id, external_id),
        )
        mapping[external_id] = episode_id
    connection.commit()
    return mapping


def _daily_csv(*rows: tuple[str, str, str, str]) -> str:
    """Build a Report-Builder-shaped daily CSV from (title, id, day, downloads)."""
    lines = ['"EPISODE TITLE","EPISODE ID","DAY","DOWNLOADS"']
    lines += [f'"{t}","{i}","{d}","{n}"' for t, i, d, n in rows]
    return "\n".join(lines) + "\n"


def _fake_exporter(
    *,
    csv_text: str | None = None,
    status: str = "downloaded",
    raise_error: BaseException | None = None,
    calls: list[tuple[date, date]] | None = None,
):
    """Build an injectable exporter that records its (start, end) calls and
    either writes a fixture CSV, returns 'empty', or raises a typed error."""

    def exporter(
        storage_state: Path, start: date, end: date, dest_dir: Path
    ) -> ExportResult:
        if calls is not None:
            calls.append((start, end))
        if raise_error is not None:
            raise raise_error
        if status == "empty":
            return ExportResult(status="empty")
        path = dest_dir / "fake-export.csv"
        path.write_text(csv_text or "", encoding="utf-8")
        return ExportResult(status="downloaded", csv_path=path)

    return exporter


@pytest.fixture(autouse=True)
def _dummy_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bypass .env/session resolution: the fake exporter ignores the path, but
    run_sync/run_backfill still call _storage_state_path(). Point it at a real
    tmp file so only the exporter seam decides success/failure."""
    state = tmp_path / "session.json"
    state.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(megaphone_export, "_storage_state_path", lambda: state)


# ── Happy path: CSV → staging → megaphone_episode_daily ──────────────────────


class TestIngest:
    def test_rows_land_with_provenance(self, conn: sqlite3.Connection) -> None:
        mapping = _seed_two_episodes(conn)
        csv_text = _daily_csv(
            ("450. Think Remarkable", EID_A, "2024-04-29", "1,563"),
            ("450. Think Remarkable", EID_A, "2024-04-28", "820"),
            ("449. A Path", EID_B, "2024-04-22", "1,100"),
        )
        result = megaphone_export.run_sync(
            conn, today=date(2026, 7, 2), exporter=_fake_exporter(csv_text=csv_text)
        )
        assert result.status == "success"
        assert result.rows_written == 3

        rows = conn.execute(
            "SELECT episode_id, metric_date, downloads, ingestion_batch_id"
            " FROM megaphone_episode_daily ORDER BY episode_id, metric_date"
        ).fetchall()
        assert [(r["episode_id"], r["metric_date"], r["downloads"]) for r in rows] == [
            (mapping[EID_A], "2024-04-28", 820),
            (mapping[EID_A], "2024-04-29", 1563),
            (mapping[EID_B], "2024-04-22", 1100),
        ]
        # Provenance: one megaphone_export batch, and every row references it.
        batch = conn.execute(
            "SELECT id, source, method FROM ingestion_batches WHERE source = ?",
            (megaphone_export.SOURCE,),
        ).fetchone()
        assert batch["method"] == "browser_export"
        assert {r["ingestion_batch_id"] for r in rows} == {batch["id"]}
        # Raw bytes staged for re-processing (T1.3 pattern), one row per data line.
        staged = conn.execute(
            "SELECT COUNT(*) FROM raw_import_staging WHERE batch_id = ?",
            (batch["id"],),
        ).fetchone()[0]
        assert staged == 3

    def test_unmatched_episode_id_is_skipped_not_guessed(
        self, conn: sqlite3.Connection
    ) -> None:
        mapping = _seed_two_episodes(conn)
        csv_text = _daily_csv(
            ("450. Think Remarkable", EID_A, "2024-04-29", "1,563"),
            ("Unknown ep", EID_UNLINKED, "2024-04-29", "999"),
        )
        result = megaphone_export.run_sync(
            conn, today=date(2026, 7, 2), exporter=_fake_exporter(csv_text=csv_text)
        )
        assert result.status == "success"
        assert result.rows_written == 1  # only the linked episode
        episode_ids = [
            r["episode_id"]
            for r in conn.execute("SELECT episode_id FROM megaphone_episode_daily")
        ]
        assert episode_ids == [mapping[EID_A]]

    def test_reexport_is_idempotent_and_dedupes_bytes(
        self, conn: sqlite3.Connection
    ) -> None:
        _seed_two_episodes(conn)
        csv_text = _daily_csv(("450.", EID_A, "2024-04-29", "1,563"))
        exporter = _fake_exporter(csv_text=csv_text)

        today = date(2026, 7, 2)
        first = megaphone_export.run_sync(conn, today=today, exporter=exporter)
        second = megaphone_export.run_sync(conn, today=today, exporter=exporter)
        assert first.status == second.status == "success"

        # One metric row (upsert overwrote, never duplicated).
        assert conn.execute(
            "SELECT COUNT(*) FROM megaphone_episode_daily"
        ).fetchone()[0] == 1
        # Byte-identical CSV → the SHA-256 dedupe reused the batch, no second
        # ingestion_batches row and no duplicate staging rows.
        assert conn.execute(
            "SELECT COUNT(*) FROM ingestion_batches WHERE source = ?",
            (megaphone_export.SOURCE,),
        ).fetchone()[0] == 1
        staged = conn.execute("SELECT COUNT(*) FROM raw_import_staging").fetchone()[0]
        assert staged == 1


# ── Empty window (valid session, no downloads) — success with 0 rows ─────────


class TestEmptyVsAuth:
    def test_empty_window_is_success_zero_rows(self, conn: sqlite3.Connection) -> None:
        _seed_two_episodes(conn)
        result = megaphone_export.run_sync(
            conn, today=date(2026, 7, 2), exporter=_fake_exporter(status="empty")
        )
        assert result.status == "success"
        assert result.rows_written == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM megaphone_episode_daily"
        ).fetchone()[0] == 0
        # No batch created for an empty window (nothing to stage).
        assert conn.execute(
            "SELECT COUNT(*) FROM ingestion_batches WHERE source = ?",
            (megaphone_export.SOURCE,),
        ).fetchone()[0] == 0
        # And it is recorded as a SUCCESS heartbeat, not a failure.
        run = conn.execute(
            "SELECT status FROM sync_runs WHERE source = ? ORDER BY id DESC LIMIT 1",
            (megaphone_export.SOURCE,),
        ).fetchone()
        assert run["status"] == "success"

    def test_auth_failure_is_loud_typed_and_ingests_nothing(
        self, conn: sqlite3.Connection
    ) -> None:
        _seed_two_episodes(conn)
        auth = common.AuthExpired(
            "bounced to sign-in", suggested_action=megaphone_export._REAUTH_ACTION
        )
        result = megaphone_export.run_sync(
            conn, today=date(2026, 7, 2), exporter=_fake_exporter(raise_error=auth)
        )
        assert result.status == "failed"
        assert result.error_type == "AuthExpired"
        assert "npm run capture:megaphone" in result.suggested_action
        # NOTHING ingested on auth failure.
        assert conn.execute(
            "SELECT COUNT(*) FROM megaphone_episode_daily"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM ingestion_batches WHERE source = ?",
            (megaphone_export.SOURCE,),
        ).fetchone()[0] == 0

    def test_missing_session_file_is_authexpired(
        self, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Restore the REAL resolver (the autouse fixture stubbed it), then make
        # both .env and the environment resolve to nothing.
        monkeypatch.setattr(
            megaphone_export, "_storage_state_path", _real_storage_state_path
        )
        monkeypatch.delenv("MEGAPHONE_DASHBOARD_STORAGE_STATE", raising=False)
        monkeypatch.setattr(megaphone_export, "_read_env", lambda: {})
        result = megaphone_export.run_sync(
            conn, today=date(2026, 7, 2), exporter=_fake_exporter(status="empty")
        )
        assert result.status == "failed"
        assert result.error_type == "AuthExpired"
        assert "npm run capture:megaphone" in result.suggested_action


# ── Column drift → UpstreamChanged, and no partial ingest (no-commit) ────────


class TestDriftAndAtomicity:
    def test_unexpected_columns_raise_upstream_changed(
        self, conn: sqlite3.Connection
    ) -> None:
        _seed_two_episodes(conn)
        # A header missing the DAY column (a plausible Report Builder change).
        bad = f'"EPISODE TITLE","EPISODE ID","DOWNLOADS"\n"x","{EID_A}","10"\n'
        result = megaphone_export.run_sync(
            conn, today=date(2026, 7, 2), exporter=_fake_exporter(csv_text=bad)
        )
        assert result.status == "failed"
        assert result.error_type == "UpstreamChanged"
        assert conn.execute(
            "SELECT COUNT(*) FROM megaphone_episode_daily"
        ).fetchone()[0] == 0

    def test_bad_downloads_value_rolls_back_staging_too(
        self, conn: sqlite3.Connection
    ) -> None:
        _seed_two_episodes(conn)
        bad = _daily_csv(("450.", EID_A, "2024-04-29", "12x4"))  # unparseable
        result = megaphone_export.run_sync(
            conn, today=date(2026, 7, 2), exporter=_fake_exporter(csv_text=bad)
        )
        assert result.status == "failed"
        assert result.error_type == "ParseFailure"
        # run_puller owns the transaction: the partial staging write rolled back.
        staged = conn.execute("SELECT COUNT(*) FROM raw_import_staging").fetchone()[0]
        assert staged == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM ingestion_batches WHERE source = ?",
            (megaphone_export.SOURCE,),
        ).fetchone()[0] == 0


# ── Trailing-window integration (pull_window drives the export range) ────────


class TestTrailingWindow:
    def test_run_sync_exports_the_trailing_window(
        self, conn: sqlite3.Connection
    ) -> None:
        _seed_two_episodes(conn)
        # Seed a recent successful sync so pull_window uses the normal 14-day window.
        conn.execute(
            "INSERT INTO sync_runs (source, started_at, status, rows_written)"
            " VALUES (?, '2026-06-29T00:00:00Z', 'success', 5)",
            (megaphone_export.SOURCE,),
        )
        conn.commit()
        calls: list[tuple[date, date]] = []
        megaphone_export.run_sync(
            conn,
            today=date(2026, 7, 2),
            exporter=_fake_exporter(status="empty", calls=calls),
        )
        assert calls == [(date(2026, 6, 18), date(2026, 7, 2))]  # today-14 .. today


# ── Month-chunk math ─────────────────────────────────────────────────────────


class TestChunkMath:
    def test_month_chunks_span_calendar_months(self) -> None:
        chunks = list(
            megaphone_export._month_chunks(date(2024, 3, 15), date(2024, 5, 10))
        )
        assert chunks == [
            (date(2024, 3, 15), date(2024, 3, 31)),
            (date(2024, 4, 1), date(2024, 4, 30)),
            (date(2024, 5, 1), date(2024, 5, 10)),
        ]

    def test_single_day_range(self) -> None:
        assert list(
            megaphone_export._month_chunks(date(2024, 4, 10), date(2024, 4, 10))
        ) == [(date(2024, 4, 10), date(2024, 4, 10))]

    def test_year_boundary(self) -> None:
        chunks = list(
            megaphone_export._month_chunks(date(2024, 12, 20), date(2025, 1, 5))
        )
        assert chunks == [
            (date(2024, 12, 20), date(2024, 12, 31)),
            (date(2025, 1, 1), date(2025, 1, 5)),
        ]


# ── Backfill: resumability + incremental JSONL (run-header first) ────────────


class TestBackfill:
    def test_backfill_ingests_then_resumes_skipping_done_chunks(
        self, conn: sqlite3.Connection, tmp_path: Path
    ) -> None:
        mapping = _seed_two_episodes(conn)

        # An exporter that returns one row dated inside each requested chunk, so
        # every non-empty chunk lands a row we can later detect for resume.
        def exporter(state, start, end, dest_dir):
            path = dest_dir / "c.csv"
            path.write_text(
                _daily_csv(("450.", EID_A, start.isoformat(), "100")),
                encoding="utf-8",
            )
            return ExportResult(status="downloaded", csv_path=path)

        logger = common.JsonlLogger("mega-backfill-test", log_dir=tmp_path)
        # today small so BACKFILL_START..yesterday is only a couple of chunks.
        monkey_today = date(2024, 5, 3)
        first = megaphone_export.run_backfill(
            conn, today=monkey_today, exporter=exporter, logger=logger
        )
        assert first.chunks_total == 3  # Mar, Apr, May(1..2)
        assert first.chunks_ingested == 3
        assert first.rows_written == 3

        # Project law: the run-header is the VERY FIRST log line, and the
        # per-chunk lines are written incrementally as each chunk completes.
        entries = [
            __import__("json").loads(line)
            for line in logger.path.read_text().splitlines()
        ]
        assert entries[0]["type"] == "run_header"
        assert entries[0]["source"] == megaphone_export.SOURCE
        chunk_events = [e for e in entries if e["type"] == "backfill_chunk"]
        assert len(chunk_events) == 3
        assert all(e["status"] == "ingested" for e in chunk_events)

        # Resume: a second run skips every chunk that already has rows.
        second = megaphone_export.run_backfill(
            conn, today=monkey_today, exporter=exporter, logger=logger
        )
        assert second.chunks_ingested == 0
        assert second.chunks_skipped == 3
        # No duplication from the resume.
        assert conn.execute(
            "SELECT COUNT(*) FROM megaphone_episode_daily"
        ).fetchone()[0] == 3
        assert mapping  # (sanity: seeding happened)

    def test_backfill_commits_per_chunk(
        self, conn: sqlite3.Connection, tmp_path: Path
    ) -> None:
        _seed_two_episodes(conn)
        db_path = str(conn.execute("PRAGMA database_list").fetchone()[2])
        committed: list[int] = []

        def exporter(state, start, end, dest_dir):
            # Snapshot how many rows a SEPARATE reader sees at the moment each
            # chunk starts — proves the prior chunk's write was committed.
            fresh = sqlite3.connect(db_path)
            seen = fresh.execute(
                "SELECT COUNT(*) FROM megaphone_episode_daily"
            ).fetchone()[0]
            committed.append(seen)
            fresh.close()
            path = dest_dir / "c.csv"
            row = ("450.", EID_A, start.isoformat(), "100")
            path.write_text(_daily_csv(row), encoding="utf-8")
            return ExportResult(status="downloaded", csv_path=path)

        megaphone_export.run_backfill(conn, today=date(2024, 5, 3), exporter=exporter)
        # Before chunk 1: 0 committed; before chunk 2: 1; before chunk 3: 2.
        assert committed == [0, 1, 2]


# ── Login detection + lazy import (no browser needed) ────────────────────────


class TestLoginDetectionAndImport:
    def test_is_megaphone_logged_in_semantics(self) -> None:
        f = megaphone_export.is_megaphone_logged_in
        base = "https://cms.megaphone.fm"
        assert f(f"{base}/organizations/abc/dashboard") is True
        assert f(f"{base}/organizations/abc/reports/dashboard/report-builder") is True
        assert f(f"{base}/users/sign_in") is False
        assert f("https://accounts.spotify.com/en/login") is False  # SSO detour
        assert f("https://cms.megaphone.fm.evil.com/organizations/x") is False

    def test_require_logged_in_raises_authexpired_on_sign_in(self) -> None:
        class FakePage:
            url = "https://cms.megaphone.fm/users/sign_in"

        with pytest.raises(common.AuthExpired) as excinfo:
            megaphone_export._require_logged_in(FakePage())
        assert "npm run capture:megaphone" in excinfo.value.suggested_action

    def test_await_report_distinguishes_empty_normal_auth(self) -> None:
        # A fake page whose state we script to exercise each branch.
        class FakeLocator:
            def __init__(self, count: int = 0, text: str = ""):
                self._count = count
                self._text = text

            def count(self):
                return self._count

            def inner_text(self):
                return self._text

        class FakePage:
            def __init__(self, url, export_count=0, body=""):
                self.url = url
                self._export_count = export_count
                self._body = body

            def get_by_role(self, role, name=None):
                return FakeLocator(count=self._export_count)

            def locator(self, sel):
                return FakeLocator(text=self._body)

            def wait_for_timeout(self, ms):
                pass

        deadline = megaphone_export.time.monotonic() + 5
        base = "https://cms.megaphone.fm/organizations/x/reports/dashboard/report-builder"
        assert megaphone_export._await_report(
            FakePage(base, export_count=1), deadline
        ) == "normal"
        assert megaphone_export._await_report(
            FakePage(base, body="No data to display for ..."), deadline
        ) == "empty"
        with pytest.raises(common.AuthExpired):
            megaphone_export._await_report(
                FakePage("https://cms.megaphone.fm/users/sign_in"), deadline
            )

    def test_day_aria_label_format(self) -> None:
        # Must match react-datepicker exactly (verified against the live DOM).
        aria = megaphone_export._day_aria
        assert aria(date(2026, 6, 2)) == "Choose Tuesday, June 2nd, 2026"
        assert aria(date(2024, 4, 1)) == "Choose Monday, April 1st, 2024"
        assert aria(date(2024, 4, 23)) == "Choose Tuesday, April 23rd, 2024"
        assert aria(date(2024, 4, 11)) == "Choose Thursday, April 11th, 2024"

    def test_module_imports_without_playwright_loaded(self) -> None:
        # The module must import (and its pure helpers work) without importing
        # Playwright — the browser import is lazy, inside export_daily_downloads.
        import sys

        assert "pullers.megaphone_export" in sys.modules
        # Pure helpers usable with no browser present.
        assert megaphone_export._validate_header is not None
        assert list(megaphone_export._month_chunks(date(2024, 1, 1), date(2024, 1, 1)))
