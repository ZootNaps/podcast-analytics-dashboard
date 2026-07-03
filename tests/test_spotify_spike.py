"""T3.0 offline tests for scripts/spotify_spike.py.

Everything here is OFFLINE — a duck-typed FakeConnector stands in for the real
Spotify connector (no network) and sleep is stubbed out (instant). We prove the
crash-safe/abort contract the live spike depends on:

  * each call writes its raw JSON fixture the moment it returns,
  * a single call failing is recorded but the run keeps going,
  * CredentialsExpired aborts the whole run immediately,
  * impressions(kind="total") is called with an exactly-29-day window,
  * podcast_id is read from the DB (loud exit when NULL/empty),
  * main() writes the run header as the very first log line.

scripts/ is not an importable package, so the module is loaded by file path.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest
from spotifyconnector import CredentialsExpired

from pullers import common

REPO_ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location(
    "spotify_spike", REPO_ROOT / "scripts" / "spotify_spike.py"
)
assert _spec and _spec.loader
spike = importlib.util.module_from_spec(_spec)
# Register before exec so the module's @dataclass can resolve its own namespace
# (dataclasses look the module up in sys.modules under its name).
sys.modules[_spec.name] = spike
_spec.loader.exec_module(spike)

TODAY = date(2026, 7, 2)

ALL_FIXTURES = [
    "01-me.json",
    "02-catalog.json",
    "03-metadata-show.json",
    "04-episodes.json",
    "05-metadata-episode.json",
    "06-streams-show.json",
    "07-streams-episode.json",
    "08-listeners-show.json",
    "09-followers.json",
    "10-aggregate-show.json",
    "11-performance-episode.json",
    "12-impressions-total.json",
]


class FakeConnector:
    """Duck-typed stand-in for spotifyconnector.SpotifyConnector.

    `fail_on` names methods that raise an ordinary error (non-fatal to the run);
    `raise_expired_on` names the ONE method that raises CredentialsExpired (which
    must abort the run). Records the impressions() date range for the 29-day test.
    """

    def __init__(
        self,
        *,
        episodes_items=None,
        fail_on=None,
        raise_expired_on=None,
    ) -> None:
        self.episodes_items = (
            episodes_items
            if episodes_items is not None
            else [{"id": "ep_newest"}, {"id": "ep_older"}]
        )
        self.fail_on = set(fail_on or ())
        self.raise_expired_on = raise_expired_on
        self.impressions_calls: list[tuple] = []

    def _guard(self, name: str) -> None:
        if name == self.raise_expired_on:
            raise CredentialsExpired("login_required")
        if name in self.fail_on:
            raise RuntimeError(f"boom in {name}")

    def me(self):
        self._guard("me")
        return {"user": "gus"}

    def catalog(self):
        self._guard("catalog")
        return {"shows": [{"id": "s1"}]}

    def metadata(self, episode=None):
        self._guard("metadata")
        return {"episode": episode} if episode else {"show": "The ONE Thing"}

    def episodes(self, start, end=None, **kwargs):
        self._guard("episodes")
        yield from self.episodes_items

    def streams(self, start, end=None, episode=None):
        self._guard("streams")
        return {"detailedStreams": []}

    def listeners(self, start, end=None, episode=None):
        self._guard("listeners")
        return {"counts": []}

    def followers(self, start, end=None):
        self._guard("followers")
        return {"counts": []}

    def aggregate(self, start, end=None, episode=None):
        self._guard("aggregate")
        return {"aggregation": {}}

    def performance(self, episode):
        self._guard("performance")
        return {
            "samples": [
                {"position": 0, "percentile": 1.0},
                {"position": 1, "percentile": 0.82},
            ]
        }

    def impressions(self, kind="total", start=None, end=None):
        self._guard("impressions")
        self.impressions_calls.append((kind, start, end))
        return {"counts": []}


def _logger(tmp_path: Path) -> common.JsonlLogger:
    return common.JsonlLogger("spike-test", log_dir=tmp_path)


def _no_sleep(_seconds: float) -> None:
    return None


# ── run_spike contract ───────────────────────────────────────────────────────


class TestRunSpike:
    def test_happy_path_writes_every_fixture_immediately(self, tmp_path: Path) -> None:
        samples = tmp_path / "samples"
        outcome = spike.run_spike(
            FakeConnector(), _logger(tmp_path), samples, today=TODAY, sleep=_no_sleep
        )
        assert not outcome.aborted
        for name in ALL_FIXTURES:
            assert (samples / name).exists(), f"missing fixture {name}"
        assert all(status == "OK" for _, status, _ in outcome.rows)
        # performance() evidence is captured and names the array it found.
        assert "samples" in outcome.performance_evidence

    def test_single_failure_recorded_but_run_continues(self, tmp_path: Path) -> None:
        samples = tmp_path / "samples"
        outcome = spike.run_spike(
            FakeConnector(fail_on={"followers"}),
            _logger(tmp_path),
            samples,
            today=TODAY,
            sleep=_no_sleep,
        )
        assert not outcome.aborted
        statuses = {method: status for method, status, _ in outcome.rows}
        assert statuses["followers"] == "FAILED"
        # Calls after the failure still ran.
        assert statuses["impressions(total)"] == "OK"
        # A failed call writes NO fixture, but later calls still do.
        assert not (samples / "09-followers.json").exists()
        assert (samples / "12-impressions-total.json").exists()

    def test_credentials_expired_aborts_the_run(self, tmp_path: Path) -> None:
        samples = tmp_path / "samples"
        logger = _logger(tmp_path)
        # catalog() is call #2: me() succeeds first, then the run aborts.
        outcome = spike.run_spike(
            FakeConnector(raise_expired_on="catalog"),
            logger,
            samples,
            today=TODAY,
            sleep=_no_sleep,
        )
        assert outcome.aborted
        assert (samples / "01-me.json").exists()  # ran before the abort
        assert not (samples / "03-metadata-show.json").exists()  # never reached
        entries = [json.loads(line) for line in logger.path.read_text().splitlines()]
        assert any(e["type"] == "run_aborted" for e in entries)

    def test_impressions_window_is_exactly_29_days(self, tmp_path: Path) -> None:
        conn = FakeConnector()
        spike.run_spike(
            conn, _logger(tmp_path), tmp_path / "s", today=TODAY, sleep=_no_sleep
        )
        assert len(conn.impressions_calls) == 1
        kind, start, end = conn.impressions_calls[0]
        assert kind == "total"
        assert (end - start).days == 29

    def test_no_episode_id_skips_per_episode_calls(self, tmp_path: Path) -> None:
        # episodes() yields items with no recognizable id -> per-episode calls skip
        # loudly instead of crashing.
        samples = tmp_path / "samples"
        outcome = spike.run_spike(
            FakeConnector(episodes_items=[{"weird": "shape"}]),
            _logger(tmp_path),
            samples,
            today=TODAY,
            sleep=_no_sleep,
        )
        assert not outcome.aborted
        statuses = {method: status for method, status, _ in outcome.rows}
        assert statuses["performance(episode)"] == "FAILED"  # recorded as skipped
        assert not (samples / "11-performance-episode.json").exists()
        # Show-level calls are unaffected.
        assert (samples / "06-streams-show.json").exists()


# ── podcast_id from the DB ───────────────────────────────────────────────────


def _make_shows_db(tmp_path: Path, spotify_show_id) -> Path:
    db_path = tmp_path / "podcast.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE shows (id INTEGER PRIMARY KEY, spotify_show_id TEXT)")
    conn.execute(
        "INSERT INTO shows (id, spotify_show_id) VALUES (1, ?)", (spotify_show_id,)
    )
    conn.commit()
    conn.close()
    return db_path


class TestReadPodcastId:
    def test_reads_id_from_db(self, tmp_path: Path) -> None:
        db_path = _make_shows_db(tmp_path, "4uUgC03FdqlFAHkA5KmOlr")
        assert spike.read_podcast_id(db_path) == "4uUgC03FdqlFAHkA5KmOlr"

    def test_null_id_exits_loudly(self, tmp_path: Path) -> None:
        db_path = _make_shows_db(tmp_path, None)
        with pytest.raises(SystemExit) as exc:
            spike.read_podcast_id(db_path)
        assert "spotify_show_id" in str(exc.value)

    def test_missing_db_exits_loudly(self, tmp_path: Path) -> None:
        with pytest.raises(SystemExit) as exc:
            spike.read_podcast_id(tmp_path / "does-not-exist.sqlite")
        assert "db:migrate" in str(exc.value)


# ── main() run header ────────────────────────────────────────────────────────


class TestMainRunHeader:
    def test_run_header_is_first_log_line(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setattr(
            spike,
            "read_env",
            lambda *a, **k: {"SPOTIFY_SP_DC": "x", "SPOTIFY_SP_KEY": "y"},
        )
        monkeypatch.setattr(spike, "read_podcast_id", lambda *a, **k: "SHOWID")
        logger = _logger(tmp_path)

        code = spike.main(
            [],
            connector=FakeConnector(),
            logger=logger,
            samples_dir=tmp_path / "samples",
            sleep=_no_sleep,
        )
        assert code == 0

        first = json.loads(logger.path.read_text().splitlines()[0])
        assert first["type"] == "run_header"
        assert first["script"] == "spotify_spike.py"
        assert first["podcast_id"] == "SHOWID"
        assert first["estimated_cost_usd"] == 0
        assert first["spotifyconnector_version"]  # real installed version present

    def test_missing_cookies_exit_before_spike(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr(spike, "read_env", lambda *a, **k: {})
        with pytest.raises(SystemExit) as exc:
            spike.main([], connector=FakeConnector(), logger=_logger(tmp_path))
        assert "npm run capture:spotify" in str(exc.value)
