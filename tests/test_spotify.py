"""T3.2 offline tests for pullers/spotify.py — the Spotify puller.

All tests are OFFLINE. A duck-typed FakeConnector stands in for the real
spotifyconnector.SpotifyConnector (no network, no cookies), and sleep is stubbed
(instant). Two layers, mirroring test_youtube.py:

  * Unit tests exercise the id-mapping pass directly against a temp DB.
  * Full-sync/backfill tests inject a FakeConnector into run_sync / run_backfill
    so the DB write behaviour (units, windows, review-skips, resumability) is
    exercised against a fresh migrated database.

The final class is a LIVE smoke test, skipped unless SPOTIFY_LIVE_TESTS=1 AND
captured cookies are present. The offline suite always passes without it.

HARD RULE: every test uses its own temporary database (tmp_path) — NEVER the
shared data/db/podcast.sqlite. Synthetic fixtures are embedded here, never read
from the git-ignored data/samples/ captures.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from datetime import date
from pathlib import Path

import pytest
from spotifyconnector import CredentialsExpired

from pullers import common, db, spotify
from pullers.normalize import normalize_title

REPO_ROOT = Path(__file__).resolve().parent.parent


# ── Temp migrated DB + seed helpers ──────────────────────────────────────────


@pytest.fixture()
def migrated_db(tmp_path: Path) -> Path:
    """A fresh temp database with ALL migrations applied via the Node runner."""
    db_path = tmp_path / "test.sqlite"
    subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return db_path


def _insert_show(conn: sqlite3.Connection, spotify_show_id: str | None) -> int:
    cur = conn.execute(
        "INSERT INTO shows (title, spotify_show_id) VALUES (?, ?)",
        ("The ONE Thing", spotify_show_id),
    )
    conn.commit()
    return int(cur.lastrowid)


def _insert_episode(
    conn: sqlite3.Connection,
    show_id: int,
    title: str,
    release_date: str | None,
    *,
    status: str = "known",
) -> int:
    cur = conn.execute(
        "INSERT INTO episodes (show_id, title, normalized_title,"
        " release_date, release_date_status) VALUES (?, ?, ?, ?, ?)",
        (show_id, title, normalize_title(title), release_date, status),
    )
    conn.commit()
    return int(cur.lastrowid)


def _insert_spotify_link(
    conn: sqlite3.Connection,
    episode_id: int,
    *,
    external_id: str | None = None,
    match_method: str = "fuzzy_title_date",
    confidence: float = 0.95,
    needs_review: int = 0,
) -> None:
    conn.execute(
        "INSERT INTO episode_platform_link"
        " (episode_id, platform, external_id, match_method, match_confidence,"
        "  needs_review, matched_at)"
        " VALUES (?, 'spotify', ?, ?, ?, ?, '2026-07-02T00:00:00Z')",
        (episode_id, external_id, match_method, confidence, needs_review),
    )
    conn.commit()


def _csv_batch(conn: sqlite3.Connection) -> int:
    """A csv_backfill ingestion_batches row to satisfy the FK on seeded metrics."""
    cur = conn.execute(
        "INSERT INTO ingestion_batches (source, method, started_at)"
        " VALUES ('csv_backfill', 'csv_backfill', '2026-01-01T00:00:00Z')"
    )
    conn.commit()
    return int(cur.lastrowid)


def _episode(name: str, external_id: str, release_date: str) -> dict:
    """A minimal connector episodes() item (the fields the mapper reads)."""
    return {"name": name, "id": external_id, "releaseDate": release_date}


def _streams(series: list[tuple[str, int, int]]) -> dict:
    """A streams() payload from (date, starts, streams) triples."""
    return {
        "detailedStreams": [
            {"date": d, "starts": s, "streams": st} for d, s, st in series
        ]
    }


def _listeners(series: list[tuple[str, int]]) -> dict:
    """A listeners() payload from (date, count) pairs."""
    return {"counts": [{"date": d, "count": c} for d, c in series]}


def _followers(series: list[tuple[str, int]]) -> dict:
    """A followers() payload from (date, count) pairs (same wire shape)."""
    return {"counts": [{"date": d, "count": c} for d, c in series]}


def _performance(
    *,
    samples: list[int] | None = None,
    sample_rate: int = 1000,
    max_listeners: int = 187,
    seconds: int | None = None,
    percentiles: dict | None = None,
    median: dict | None = None,
) -> dict:
    """A performance() payload mirroring the live T3.1 fixture shape."""
    samples = samples if samples is not None else [181, 150, 120]
    seconds = seconds if seconds is not None else len(samples)
    percentiles = percentiles or {"25": 71, "50": 57, "75": 48, "95": 41, "100": 37}
    median = median or {"percentage": 69, "seconds": 1639}
    return {
        "samples": samples,
        "sampleRate": sample_rate,
        "max": max_listeners,
        "seconds": seconds,
        "percentiles": percentiles,
        "medianCompletion": median,
    }


def _no_sleep(_seconds: float) -> None:
    return None


def _logger(tmp_path: Path) -> common.JsonlLogger:
    return common.JsonlLogger("spotify-test", log_dir=tmp_path)


def _read_log(logger: common.JsonlLogger) -> list[dict]:
    return [json.loads(line) for line in logger.path.read_text().splitlines()]


def _link(conn: sqlite3.Connection, episode_id: int) -> sqlite3.Row:
    conn.row_factory = sqlite3.Row
    return conn.execute(
        "SELECT * FROM episode_platform_link"
        " WHERE episode_id = ? AND platform = 'spotify'",
        (episode_id,),
    ).fetchone()


# ── FakeConnector ────────────────────────────────────────────────────────────


class FakeConnector:
    """Duck-typed stand-in for spotifyconnector.SpotifyConnector.

    `raise_expired_on` names the ONE call that raises CredentialsExpired:
    'episodes', 'streams_show', 'listeners_show', 'followers',
    ('streams_episode', id), or ('performance', id).
    `fail_episode_ids` names per-episode streams() calls that raise an ordinary
    error (non-fatal); `fail_performance_ids` does the same for performance().
    Records every per-episode streams()/performance() call for assertions.
    """

    def __init__(
        self,
        *,
        episodes_items=None,
        show_streams=None,
        show_listeners=None,
        episode_streams=None,
        episode_listeners=None,
        followers=None,
        performance=None,
        raise_expired_on=None,
        fail_episode_ids=None,
        fail_performance_ids=None,
    ) -> None:
        self.episodes_items = episodes_items or []
        self.show_streams = show_streams or _streams([])
        self.show_listeners = show_listeners or _listeners([])
        self.episode_streams = episode_streams or {}
        self.episode_listeners = episode_listeners or {}
        self.followers_payload = followers if followers is not None else _followers([])
        self.performance_payloads = performance or {}
        self.raise_expired_on = raise_expired_on
        self.fail_episode_ids = set(fail_episode_ids or ())
        self.fail_performance_ids = set(fail_performance_ids or ())
        self.episode_stream_calls: list[tuple[str, date, date]] = []
        self.follower_calls: list[tuple[date, date]] = []
        self.performance_calls: list[str] = []

    def episodes(self, start, end=None, **kwargs):
        if self.raise_expired_on == "episodes":
            raise CredentialsExpired("login_required")
        yield from self.episodes_items

    def streams(self, start, end=None, episode=None):
        if episode is None:
            if self.raise_expired_on == "streams_show":
                raise CredentialsExpired("login_required")
            return self.show_streams
        self.episode_stream_calls.append((episode, start, end))
        if self.raise_expired_on == ("streams_episode", episode):
            raise CredentialsExpired("login_required")
        if episode in self.fail_episode_ids:
            raise RuntimeError(f"boom in streams(episode={episode})")
        return self.episode_streams.get(episode, _streams([]))

    def listeners(self, start, end=None, episode=None):
        if episode is None:
            return self.show_listeners
        return self.episode_listeners.get(episode, _listeners([]))

    def followers(self, start, end=None):
        self.follower_calls.append((start, end))
        if self.raise_expired_on == "followers":
            raise CredentialsExpired("login_required")
        return self.followers_payload

    def performance(self, episode):
        self.performance_calls.append(episode)
        if self.raise_expired_on == ("performance", episode):
            raise CredentialsExpired("login_required")
        if episode in self.fail_performance_ids:
            raise RuntimeError(f"boom in performance({episode})")
        return self.performance_payloads.get(episode, _performance())


# ── 1. Episode-id mapping pass ───────────────────────────────────────────────


class TestMapEpisodeIds:
    def test_fills_empty_external_ids_and_is_idempotent(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        ep1 = _insert_episode(conn, show_id, "Episode One", "2026-06-29")
        ep2 = _insert_episode(conn, show_id, "Episode Two", "2026-06-22")
        _insert_spotify_link(conn, ep1, external_id=None)  # ID-less (CSV-era)
        _insert_spotify_link(conn, ep2, external_id=None)

        items = [
            _episode("Episode One", "SP1", "2026-06-29"),
            _episode("Episode Two", "SP2", "2026-06-22"),
        ]
        first = spotify.map_episode_ids(conn, items)
        assert first.updated == 2
        assert _link(conn, ep1)["external_id"] == "SP1"
        assert _link(conn, ep2)["external_id"] == "SP2"

        # Second pass over the same catalog changes nothing.
        second = spotify.map_episode_ids(conn, items)
        assert second.updated == 0
        conn.close()

    def test_ambiguous_title_goes_to_review(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        # Two registry episodes share a normalized title within the date window
        # -> the ladder cannot pick one -> review, never a guess.
        ep_a = _insert_episode(conn, show_id, "Ambiguous Show", "2026-06-20")
        ep_b = _insert_episode(conn, show_id, "Ambiguous Show", "2026-06-21")
        _insert_spotify_link(conn, ep_a, external_id=None)
        _insert_spotify_link(conn, ep_b, external_id=None)

        summary = spotify.map_episode_ids(
            conn, [_episode("Ambiguous Show", "SPX", "2026-06-20")]
        )
        assert summary.reviewed == 1
        # The proposed episode's link is flagged for review; metrics skip it.
        proposal = _link(conn, ep_a)
        assert proposal["needs_review"] == 1
        assert spotify._recent_mapped_episodes(conn, date(2026, 6, 25)) == []
        conn.close()

    def test_manual_link_is_never_overwritten(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        ep = _insert_episode(conn, show_id, "Episode One", "2026-06-29")
        _insert_spotify_link(
            conn, ep, external_id=None, match_method="manual", confidence=1.0
        )

        summary = spotify.map_episode_ids(
            conn, [_episode("Episode One", "SP1", "2026-06-29")]
        )
        assert summary.skipped_manual == 1
        assert summary.updated == 0
        # Untouched: still manual, still ID-less (a human decision stands).
        row = _link(conn, ep)
        assert row["match_method"] == "manual"
        assert row["external_id"] is None
        conn.close()

    def test_new_episode_without_a_link_gets_one_created(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        ep = _insert_episode(conn, show_id, "Brand New", "2026-06-30")
        # No pre-existing spotify link at all (a newly published episode).

        summary = spotify.map_episode_ids(
            conn, [_episode("Brand New", "SPNEW", "2026-06-30")]
        )
        assert summary.updated == 1
        row = _link(conn, ep)
        assert row is not None
        assert row["external_id"] == "SPNEW"
        assert row["needs_review"] == 0
        conn.close()


# ── 2. Show-level daily ──────────────────────────────────────────────────────


class TestShowDaily:
    def test_maps_plays_from_starts_and_audience_from_listeners(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        _insert_show(conn, "SHOW")
        fake = FakeConnector(
            show_streams=_streams(
                [("2026-06-24", 218, 203), ("2026-06-25", 170, 157)]
            ),
            show_listeners=_listeners([("2026-06-24", 132), ("2026-06-25", 106)]),
        )
        result = spotify.run_sync(
            conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep
        )
        assert result.status == "success"
        conn.row_factory = sqlite3.Row
        rows = {
            r["metric_date"]: r
            for r in conn.execute(
                "SELECT * FROM spotify_show_daily ORDER BY metric_date"
            )
        }
        # plays <- starts (NOT streams); audience <- listeners count.
        assert rows["2026-06-24"]["plays"] == 218
        assert rows["2026-06-24"]["audience"] == 132
        assert rows["2026-06-25"]["plays"] == 170
        assert rows["2026-06-25"]["audience"] == 106
        conn.close()

    def test_touches_only_fetched_dates_csv_history_survives(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        batch = _csv_batch(conn)
        # A CSV-era row well OUTSIDE the pulled window must survive byte-identical.
        conn.execute(
            "INSERT INTO spotify_show_daily"
            " (show_id, metric_date, plays, audience, ingestion_batch_id)"
            " VALUES (?, '2020-01-01', 999, 888, ?)",
            (show_id, batch),
        )
        conn.commit()

        fake = FakeConnector(
            show_streams=_streams([("2026-06-25", 170, 157)]),
            show_listeners=_listeners([("2026-06-25", 106)]),
        )
        spotify.run_sync(conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep)

        conn.row_factory = sqlite3.Row
        old = conn.execute(
            "SELECT * FROM spotify_show_daily WHERE metric_date = '2020-01-01'"
        ).fetchone()
        assert old["plays"] == 999
        assert old["audience"] == 888
        assert old["ingestion_batch_id"] == batch
        conn.close()

    def test_convergence_date_is_logged_when_in_window(
        self, migrated_db: Path, tmp_path: Path
    ) -> None:
        conn = db.connect(migrated_db)
        _insert_show(conn, "SHOW")
        logger = _logger(tmp_path)
        fake = FakeConnector(
            show_streams=_streams([("2026-07-01", 49, 47)]),
            show_listeners=_listeners([("2026-07-01", 38)]),
        )
        spotify.run_sync(
            conn, today=date(2026, 7, 2), connector=fake, sleep=_no_sleep, logger=logger
        )
        events = _read_log(logger)
        conv = [e for e in events if e["type"] == "t31_convergence_check"]
        assert len(conv) == 1
        assert conv[0]["metric_date"] == "2026-07-01"
        assert conv[0]["fetched_starts"] == 49
        conn.close()


# ── 3. Episode-level daily ───────────────────────────────────────────────────


class TestEpisodeDaily:
    def _setup_two_recent(self, conn: sqlite3.Connection):
        show_id = _insert_show(conn, "SHOW")
        # Both released within 45 days of the 2026-06-26 run end.
        ep1 = _insert_episode(conn, show_id, "Episode One", "2026-06-29")
        ep2 = _insert_episode(conn, show_id, "Episode Two", "2026-06-22")
        _insert_spotify_link(conn, ep1, external_id="SP1")
        _insert_spotify_link(conn, ep2, external_id="SP2")
        return ep1, ep2

    def test_writes_starts_streams_and_listeners(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        ep1, _ep2 = self._setup_two_recent(conn)
        fake = FakeConnector(
            episode_streams={"SP1": _streams([("2026-06-25", 62, 57)])},
            episode_listeners={"SP1": _listeners([("2026-06-25", 40)])},
        )
        spotify.run_sync(conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep)

        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM spotify_episode_daily WHERE episode_id = ?", (ep1,)
        ).fetchone()
        assert row["starts"] == 62
        assert row["streams"] == 57
        assert row["listeners"] == 40
        assert row["completions"] is None  # never in the payload
        conn.close()

    def test_only_recent_episodes_are_pulled(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        recent = _insert_episode(conn, show_id, "Recent", "2026-06-20")
        old = _insert_episode(conn, show_id, "Ancient", "2024-01-01")
        _insert_spotify_link(conn, recent, external_id="SP_RECENT")
        _insert_spotify_link(conn, old, external_id="SP_OLD")
        fake = FakeConnector(
            episode_streams={
                "SP_RECENT": _streams([("2026-06-25", 10, 9)]),
                "SP_OLD": _streams([("2026-06-25", 1, 1)]),
            }
        )
        spotify.run_sync(conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep)

        pulled_ids = {call[0] for call in fake.episode_stream_calls}
        assert pulled_ids == {"SP_RECENT"}  # the >45-day-old episode is skipped
        conn.row_factory = sqlite3.Row
        seen = {
            r["episode_id"]
            for r in conn.execute("SELECT episode_id FROM spotify_episode_daily")
        }
        assert seen == {recent}
        conn.close()

    def test_one_failing_episode_does_not_kill_the_run(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        ep1, ep2 = self._setup_two_recent(conn)
        fake = FakeConnector(
            episode_streams={
                "SP1": _streams([("2026-06-25", 62, 57)]),
                "SP2": _streams([("2026-06-25", 80, 75)]),
            },
            fail_episode_ids={"SP1"},
        )
        result = spotify.run_sync(
            conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep
        )
        assert result.status == "success"  # the healthy episode still wrote
        conn.row_factory = sqlite3.Row
        seen = {
            r["episode_id"]
            for r in conn.execute("SELECT episode_id FROM spotify_episode_daily")
        }
        assert seen == {ep2}
        conn.close()


# ── 3b. Followers (show-level daily) ─────────────────────────────────────────


class TestFollowers:
    def test_writes_followers_daily_from_counts(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        fake = FakeConnector(
            followers=_followers([("2026-06-24", 19380), ("2026-06-25", 19388)])
        )
        result = spotify.run_sync(
            conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep
        )
        assert result.status == "success"
        conn.row_factory = sqlite3.Row
        rows = {
            r["metric_date"]: r
            for r in conn.execute("SELECT * FROM spotify_followers_daily")
        }
        assert rows["2026-06-24"]["followers"] == 19380
        assert rows["2026-06-24"]["show_id"] == show_id
        assert rows["2026-06-25"]["followers"] == 19388
        # Exactly one followers() call over the trailing window.
        assert len(fake.follower_calls) == 1
        conn.close()

    def test_only_touches_fetched_dates(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        batch = _csv_batch(conn)
        # A follower row well OUTSIDE the pulled window must survive untouched.
        conn.execute(
            "INSERT INTO spotify_followers_daily"
            " (show_id, metric_date, followers, ingestion_batch_id)"
            " VALUES (?, '2020-01-01', 5000, ?)",
            (show_id, batch),
        )
        conn.commit()

        fake = FakeConnector(followers=_followers([("2026-06-25", 19388)]))
        spotify.run_sync(conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep)

        conn.row_factory = sqlite3.Row
        old = conn.execute(
            "SELECT * FROM spotify_followers_daily WHERE metric_date = '2020-01-01'"
        ).fetchone()
        assert old["followers"] == 5000
        assert old["ingestion_batch_id"] == batch
        conn.close()


# ── 3c. Episode-level retention curve ────────────────────────────────────────


class TestRetention:
    def _setup_two_recent(self, conn: sqlite3.Connection):
        show_id = _insert_show(conn, "SHOW")
        ep1 = _insert_episode(conn, show_id, "Episode One", "2026-06-29")
        ep2 = _insert_episode(conn, show_id, "Episode Two", "2026-06-22")
        _insert_spotify_link(conn, ep1, external_id="SP1")
        _insert_spotify_link(conn, ep2, external_id="SP2")
        return ep1, ep2

    def test_writes_one_row_per_recent_mapped_episode_with_fields(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        ep1, _ep2 = self._setup_two_recent(conn)
        fake = FakeConnector(
            performance={
                "SP1": _performance(
                    samples=[181, 150, 120, 90],
                    sample_rate=1000,
                    max_listeners=187,
                    seconds=2389,
                    percentiles={
                        "25": 71,
                        "50": 57,
                        "75": 48,
                        "95": 41,
                        "100": 37,
                    },
                    median={"percentage": 69, "seconds": 1639},
                )
            }
        )
        result = spotify.run_sync(
            conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep
        )
        assert result.status == "success"
        # Both recent mapped episodes had performance() pulled.
        assert set(fake.performance_calls) == {"SP1", "SP2"}

        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM spotify_retention WHERE episode_id = ?", (ep1,)
        ).fetchone()
        assert row["duration_s"] == 2389
        assert row["sample_rate_ms"] == 1000
        assert row["max_listeners"] == 187
        assert row["median_completion_pct"] == 69.0
        assert row["median_completion_s"] == 1639
        assert row["p25"] == 71.0
        assert row["p50"] == 57.0
        assert row["p75"] == 48.0
        assert row["p95"] == 41.0
        assert row["p100"] == 37.0
        assert json.loads(row["samples_json"]) == [181, 150, 120, 90]
        assert row["ingestion_batch_id"] is not None
        # One row per episode — both recent episodes covered.
        total = conn.execute("SELECT COUNT(*) FROM spotify_retention").fetchone()[0]
        assert total == 2
        conn.close()

    def test_upsert_refreshes_in_place_and_fetched_at_advances(
        self, migrated_db: Path, monkeypatch
    ) -> None:
        conn = db.connect(migrated_db)
        ep1, _ep2 = self._setup_two_recent(conn)
        fake = FakeConnector()

        monkeypatch.setattr(common, "now_iso", lambda: "2026-06-26T00:00:00Z")
        spotify.run_sync(conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep)
        conn.row_factory = sqlite3.Row
        first = conn.execute(
            "SELECT fetched_at FROM spotify_retention WHERE episode_id = ?", (ep1,)
        ).fetchone()["fetched_at"]
        assert first == "2026-06-26T00:00:00Z"

        # A later sync refreshes the SAME row in place (no duplicate); it advances.
        monkeypatch.setattr(common, "now_iso", lambda: "2026-06-27T00:00:00Z")
        spotify.run_sync(conn, today=date(2026, 6, 27), connector=fake, sleep=_no_sleep)
        rows = conn.execute(
            "SELECT fetched_at FROM spotify_retention WHERE episode_id = ?", (ep1,)
        ).fetchall()
        assert len(rows) == 1  # refreshed in place, not duplicated
        assert rows[0]["fetched_at"] == "2026-06-27T00:00:00Z"  # advanced
        total = conn.execute("SELECT COUNT(*) FROM spotify_retention").fetchone()[0]
        assert total == 2
        conn.close()

    def test_malformed_payload_is_logged_and_run_continues(
        self, migrated_db: Path, tmp_path: Path
    ) -> None:
        conn = db.connect(migrated_db)
        _ep1, ep2 = self._setup_two_recent(conn)
        logger = _logger(tmp_path)
        # SP1's payload is missing 'samples' -> loud typed failure, then skipped.
        fake = FakeConnector(
            performance={"SP1": {"percentiles": {}, "medianCompletion": {}}}
        )
        result = spotify.run_sync(
            conn,
            today=date(2026, 6, 26),
            connector=fake,
            sleep=_no_sleep,
            logger=logger,
        )
        assert result.status == "success"  # the healthy episode still wrote
        conn.row_factory = sqlite3.Row
        seen = {
            r["episode_id"]
            for r in conn.execute("SELECT episode_id FROM spotify_retention")
        }
        assert seen == {ep2}  # SP1 failed loudly and was skipped

        events = _read_log(logger)
        failed = [e for e in events if e["type"] == "spotify_retention_failed"]
        assert len(failed) == 1
        assert "UpstreamChanged" in failed[0]["error"]  # a typed, loud failure
        conn.close()

    def test_credentials_expired_in_performance_aborts_and_rolls_back(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        self._setup_two_recent(conn)
        fake = FakeConnector(raise_expired_on=("performance", "SP1"))
        result = spotify.run_sync(
            conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep
        )
        assert result.status == "failed"
        assert result.error_type == "AuthExpired"
        assert "capture:spotify" in (result.suggested_action or "")
        # The whole transaction rolled back — no partial retention rows survive.
        n = conn.execute("SELECT COUNT(*) FROM spotify_retention").fetchone()[0]
        assert n == 0
        conn.close()

    def test_rows_written_counts_followers_and_retention(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        self._setup_two_recent(conn)
        fake = FakeConnector(
            show_streams=_streams([("2026-06-25", 170, 157)]),
            show_listeners=_listeners([("2026-06-25", 106)]),
            followers=_followers([("2026-06-25", 19388)]),
            episode_streams={
                "SP1": _streams([("2026-06-25", 62, 57)]),
                "SP2": _streams([("2026-06-25", 80, 75)]),
            },
        )
        result = spotify.run_sync(
            conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep
        )
        # 1 show day + 1 follower day + 2 episode days + 2 retention rows.
        assert result.rows_written == 6
        conn.row_factory = sqlite3.Row
        batch = conn.execute(
            "SELECT row_count FROM ingestion_batches"
            " WHERE source = 'spotify' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert batch["row_count"] == 6
        conn.close()


# ── 4. Auth / credentials ────────────────────────────────────────────────────


class TestAuth:
    def test_credentials_expired_becomes_auth_expired_result(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        _insert_show(conn, "SHOW")
        fake = FakeConnector(raise_expired_on="streams_show")
        result = spotify.run_sync(
            conn, today=date(2026, 6, 26), connector=fake, sleep=_no_sleep
        )
        assert result.status == "failed"
        assert result.error_type == "AuthExpired"
        assert "capture:spotify" in (result.suggested_action or "")
        conn.close()

    def test_missing_cookies_raise_auth_expired(
        self, migrated_db: Path, monkeypatch
    ) -> None:
        conn = db.connect(migrated_db)
        _insert_show(conn, "SHOW")
        monkeypatch.setattr(spotify, "_read_env", lambda: {})
        monkeypatch.delenv("SPOTIFY_SP_DC", raising=False)
        monkeypatch.delenv("SPOTIFY_SP_KEY", raising=False)
        with pytest.raises(common.AuthExpired) as exc:
            spotify.build_connector_from_env(conn)
        assert "capture:spotify" in exc.value.suggested_action
        conn.close()


# ── 5. Historical backfill ───────────────────────────────────────────────────


class TestBackfill:
    def _setup(self, conn: sqlite3.Connection):
        show_id = _insert_show(conn, "SHOW")
        ep1 = _insert_episode(conn, show_id, "Episode One", "2026-06-29")
        ep2 = _insert_episode(conn, show_id, "Episode Two", "2026-06-22")
        _insert_spotify_link(conn, ep1, external_id="SP1")
        _insert_spotify_link(conn, ep2, external_id="SP2")
        return ep1, ep2

    def _fake(self) -> FakeConnector:
        return FakeConnector(
            episodes_items=[
                _episode("Episode One", "SP1", "2026-06-29"),
                _episode("Episode Two", "SP2", "2026-06-22"),
            ],
            episode_streams={
                "SP1": _streams([("2026-06-29", 62, 57), ("2026-06-30", 80, 75)]),
                "SP2": _streams([("2026-06-22", 219, 195)]),
            },
            show_streams=_streams([("2019-06-01", 5, 5)]),
            show_listeners=_listeners([("2019-06-01", 3)]),
        )

    def test_run_header_is_first_and_logs_per_episode(
        self, migrated_db: Path, tmp_path: Path
    ) -> None:
        conn = db.connect(migrated_db)
        self._setup(conn)
        logger = _logger(tmp_path)
        summary = spotify.run_backfill(
            conn, self._fake(), today=date(2026, 7, 1), logger=logger, sleep=_no_sleep
        )
        assert summary.episodes_backfilled == 2
        assert summary.episode_rows == 3  # 2 days for SP1 + 1 for SP2

        events = _read_log(logger)
        assert events[0]["type"] == "run_header"  # project law: header first
        assert events[0]["estimated_cost_usd"] == 0
        assert events[0]["spotifyconnector_version"]
        # One immediate line per backfilled episode.
        backfilled = [
            e
            for e in events
            if e["type"] == "backfill_episode" and e.get("status") == "backfilled"
        ]
        assert len(backfilled) == 2
        conn.close()

    def test_resumable_second_run_skips_episodes_with_history(
        self, migrated_db: Path, tmp_path: Path
    ) -> None:
        conn = db.connect(migrated_db)
        self._setup(conn)
        first = spotify.run_backfill(
            conn, self._fake(), today=date(2026, 7, 1), sleep=_no_sleep
        )
        assert first.episodes_backfilled == 2

        # Re-run without --force: both episodes now have history -> skipped.
        second = spotify.run_backfill(
            conn, self._fake(), today=date(2026, 7, 1), sleep=_no_sleep
        )
        assert second.episodes_backfilled == 0
        assert second.episodes_skipped == 2

        # With force: both are re-pulled.
        forced = spotify.run_backfill(
            conn, self._fake(), today=date(2026, 7, 1), force=True, sleep=_no_sleep
        )
        assert forced.episodes_backfilled == 2
        conn.close()

    def test_show_backfill_fills_only_missing_dates(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        batch = _csv_batch(conn)
        # A CSV-era show date already present must NOT be overwritten.
        conn.execute(
            "INSERT INTO spotify_show_daily"
            " (show_id, metric_date, plays, audience, ingestion_batch_id)"
            " VALUES (?, '2019-06-01', 500, 400, ?)",
            (show_id, batch),
        )
        conn.commit()

        fake = FakeConnector(
            show_streams=_streams([("2019-06-01", 111, 100), ("2019-06-02", 7, 6)]),
            show_listeners=_listeners([("2019-06-01", 9), ("2019-06-02", 4)]),
        )
        spotify.run_backfill(conn, fake, today=date(2026, 7, 1), sleep=_no_sleep)

        conn.row_factory = sqlite3.Row
        kept = conn.execute(
            "SELECT * FROM spotify_show_daily WHERE metric_date = '2019-06-01'"
        ).fetchone()
        assert kept["plays"] == 500  # CSV backbone stays authoritative
        assert kept["ingestion_batch_id"] == batch
        filled = conn.execute(
            "SELECT * FROM spotify_show_daily WHERE metric_date = '2019-06-02'"
        ).fetchone()
        assert filled["plays"] == 7  # missing date filled from the connector
        conn.close()

    def test_retention_backfill_fills_mapped_and_is_resumable(
        self, migrated_db: Path, tmp_path: Path
    ) -> None:
        conn = db.connect(migrated_db)
        self._setup(conn)  # ep1/ep2 mapped to SP1/SP2
        logger = _logger(tmp_path)
        first = spotify.run_backfill(
            conn, self._fake(), today=date(2026, 7, 1), logger=logger, sleep=_no_sleep
        )
        assert first.retention_backfilled == 2
        n = conn.execute("SELECT COUNT(*) FROM spotify_retention").fetchone()[0]
        assert n == 2
        # Retention uses its OWN event type, distinct from the streams backfill.
        events = _read_log(logger)
        ret = [
            e
            for e in events
            if e["type"] == "backfill_retention_episode"
            and e.get("status") == "backfilled"
        ]
        assert len(ret) == 2

        # Re-run without force: both already have a retention row -> skipped.
        second = spotify.run_backfill(
            conn, self._fake(), today=date(2026, 7, 1), sleep=_no_sleep
        )
        assert second.retention_backfilled == 0
        assert second.retention_skipped == 2

        # With force: both re-pulled.
        forced = spotify.run_backfill(
            conn, self._fake(), today=date(2026, 7, 1), force=True, sleep=_no_sleep
        )
        assert forced.retention_backfilled == 2
        conn.close()

    def test_followers_history_backfill_fills_missing_and_logs_reach(
        self, migrated_db: Path, tmp_path: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "SHOW")
        batch = _csv_batch(conn)
        # A follower date already present must NOT be overwritten by the backfill.
        conn.execute(
            "INSERT INTO spotify_followers_daily"
            " (show_id, metric_date, followers, ingestion_batch_id)"
            " VALUES (?, '2019-06-01', 400, ?)",
            (show_id, batch),
        )
        conn.commit()

        logger = _logger(tmp_path)
        # The fake returns a fixed set of dates for every chunk (start/end ignored).
        fake = FakeConnector(
            followers=_followers([("2019-06-01", 500), ("2019-06-02", 510)])
        )
        summary = spotify.run_backfill(
            conn, fake, today=date(2026, 7, 1), logger=logger, sleep=_no_sleep
        )

        conn.row_factory = sqlite3.Row
        kept = conn.execute(
            "SELECT * FROM spotify_followers_daily WHERE metric_date = '2019-06-01'"
        ).fetchone()
        assert kept["followers"] == 400  # existing row stays authoritative
        assert kept["ingestion_batch_id"] == batch
        filled = conn.execute(
            "SELECT * FROM spotify_followers_daily WHERE metric_date = '2019-06-02'"
        ).fetchone()
        assert filled["followers"] == 510  # missing date filled once

        # The reach is a measured finding — earliest non-zero date, logged.
        assert summary.follower_reach == "2019-06-01"
        events = _read_log(logger)
        reach = [e for e in events if e["type"] == "follower_history_reach"]
        assert len(reach) == 1
        assert reach[0]["earliest_nonzero"] == "2019-06-01"
        conn.close()


# ── 6. Source resolution (orchestrator auto-activation) ──────────────────────


class TestSourceResolves:
    def test_spotify_source_resolves_and_exposes_run_sync(self) -> None:
        import importlib.util

        # find_spec no longer None -> the orchestrator now RUNS this source.
        assert importlib.util.find_spec("pullers.spotify") is not None
        assert callable(spotify.run_sync)

    def test_orchestrator_registers_spotify(self) -> None:
        from pullers import orchestrator

        assert ("spotify", "pullers.spotify") in orchestrator.SOURCES


# ── 7. LIVE smoke test (opt-in) ──────────────────────────────────────────────


def _have_cookies() -> bool:
    env_file = REPO_ROOT / ".env"
    if not env_file.exists():
        return False
    keys = {"SPOTIFY_SP_DC", "SPOTIFY_SP_KEY"}
    have = set()
    for line in env_file.read_text().splitlines():
        for key in keys:
            if line.strip().startswith(f"{key}=") and line.split("=", 1)[1].strip():
                have.add(key)
    return keys <= have


@pytest.mark.skipif(
    os.environ.get("SPOTIFY_LIVE_TESTS") != "1" or not _have_cookies(),
    reason="live Spotify smoke test — set SPOTIFY_LIVE_TESTS=1 and capture cookies",
)
class TestLiveSmoke:
    def test_real_sync_records_a_result(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        _insert_show(conn, os.environ.get("SPOTIFY_TEST_SHOW_ID", ""))
        result = spotify.run_sync(conn)
        conn.close()
        assert result.status in ("success", "failed")
        if result.status == "failed":
            assert result.suggested_action
