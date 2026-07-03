"""Integration test: the Spotify puller against the REAL recorded connector
captures (T5.3 coverage gap).

The offline suite in tests/test_spotify.py exercises pullers/spotify.py against
hand-authored dicts that *claim* to mirror the live connector shapes. This test
closes that gap for the highest-fidelity source available: it replays the actual
JSON payloads captured from the live Spotify connector by scripts/spotify_spike.py
(data/samples/spotify_connector/*.json) through the puller's real fetch->map->persist
path, and asserts the rows written to a migrated SQLite DB match the ground-truth
payloads field-for-field. If the connector's response shape ever drifts — or the
puller's parsing regresses — this catches it against a real capture rather than a
synthetic stand-in.

The captures live under data/samples/ (git-ignored; produced locally by the
spike). Consistent with the repo's live-smoke idiom, this test SKIPS cleanly when
they are absent, so `npm run validate` stays green on a fresh checkout while
giving real-shape regression protection wherever the captures exist.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from pullers import common, db, spotify
from pullers.normalize import normalize_title

REPO_ROOT = Path(__file__).resolve().parent.parent
CAPTURES = REPO_ROOT / "data" / "samples" / "spotify_connector"

# The captured payloads this test replays (each produced by one live connector call).
_SHOW_STREAMS = "06-streams-show.json"
_EPISODE_STREAMS = "07-streams-episode.json"
_SHOW_LISTENERS = "08-listeners-show.json"
_FOLLOWERS = "09-followers.json"
_SUBJECT_META = "05-metadata-episode.json"
_EPISODES = "04-episodes.json"
_PERFORMANCE = "11-performance-episode.json"

_REQUIRED = [
    _SHOW_STREAMS, _EPISODE_STREAMS, _SHOW_LISTENERS, _FOLLOWERS,
    _SUBJECT_META, _EPISODES, _PERFORMANCE,
]

pytestmark = pytest.mark.skipif(
    not all((CAPTURES / f).exists() for f in _REQUIRED),
    reason=(
        "real Spotify connector captures (data/samples/spotify_connector/*.json) "
        "not present — run `npm run spike:spotify` to produce them"
    ),
)

# `today` sits just past the captured window (2026-06-17..07-01) so the puller's
# self-healing window covers the capture and the subject counts as recent.
_TODAY = date(2026, 7, 2)


def _load(name: str) -> Any:
    return json.loads((CAPTURES / name).read_text())


def _no_sleep(_seconds: float) -> None:
    return None


class RecordedConnector:
    """Duck-typed stand-in for spotifyconnector.SpotifyConnector that returns the
    REAL captured payloads (dates ignored — the captures are a fixed window)."""

    def __init__(self, subject_external_id: str) -> None:
        self._subject = subject_external_id
        self._episodes_items = _load(_EPISODES)
        self._show_streams = _load(_SHOW_STREAMS)
        self._episode_streams = _load(_EPISODE_STREAMS)
        self._show_listeners = _load(_SHOW_LISTENERS)
        self._followers = _load(_FOLLOWERS)
        self._performance = _load(_PERFORMANCE)

    def episodes(self, start, end=None, **kwargs):
        yield from self._episodes_items

    def streams(self, start, end=None, episode=None):
        if episode is None:
            return self._show_streams
        # Only the subject episode has a captured per-episode series.
        if episode == self._subject:
            return self._episode_streams
        return {"detailedStreams": []}

    def listeners(self, start, end=None, episode=None):
        if episode is None:
            return self._show_listeners
        return {"counts": []}  # no per-episode listener capture exists

    def followers(self, start, end=None):
        return self._followers

    def performance(self, episode):
        return self._performance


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


def _run(conn: sqlite3.Connection, connector: RecordedConnector, log_dir: Path):
    """Run one sync over the recorded captures at the fixed capture window."""
    logger = common.JsonlLogger("spotify-conn-integ", log_dir=log_dir)
    return spotify.run_sync(
        conn,
        today=_TODAY,
        connector=connector,
        sleep=_no_sleep,
        logger=logger,
    )


def _seed_subject(conn: sqlite3.Connection) -> tuple[int, str]:
    """Seed the show + the one subject episode whose per-episode series was
    captured (05-metadata / 07-streams / 11-performance are all for this episode),
    already Spotify-mapped so the daily + retention passes pick it up."""
    meta = _load(_SUBJECT_META)
    external_id = str(meta["id"])
    conn.execute(
        "INSERT INTO shows (id, title, spotify_show_id)"
        " VALUES (1, 'The ONE Thing', 'SHOW')"
    )
    cur = conn.execute(
        "INSERT INTO episodes (show_id, title, normalized_title, release_date,"
        " release_date_status) VALUES (1, ?, ?, ?, 'known')",
        (meta["name"], normalize_title(meta["name"]), meta["releaseDate"]),
    )
    episode_id = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO episode_platform_link (episode_id, platform, external_id,"
        " match_method, match_confidence, needs_review, matched_at)"
        " VALUES (?, 'spotify', ?, 'fuzzy_title_date', 0.95, 0,"
        " '2026-07-01T00:00:00Z')",
        (episode_id, external_id),
    )
    conn.commit()
    return episode_id, external_id


def _rows(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute(sql, params).fetchall()


def test_spotify_puller_persists_recorded_connector_payloads(
    migrated_db: Path,
) -> None:
    conn = db.connect(migrated_db)
    episode_id, external_id = _seed_subject(conn)
    result = _run(conn, RecordedConnector(external_id), migrated_db.parent)
    assert result.status == "success"

    # ── Show-level daily: plays ← starts, audience ← listeners count, per date ──
    show_streams = {e["date"]: e for e in _load(_SHOW_STREAMS)["detailedStreams"]}
    show_listeners = {c["date"]: c["count"] for c in _load(_SHOW_LISTENERS)["counts"]}
    show_rows = {
        r["metric_date"]: r
        for r in _rows(
            conn, "SELECT metric_date, plays, audience FROM spotify_show_daily"
        )
    }
    # Exactly the captured dates — no fabricated rows.
    assert set(show_rows) == set(show_streams)
    for d, entry in show_streams.items():
        assert show_rows[d]["plays"] == entry["starts"], f"plays != starts on {d}"
        assert show_rows[d]["audience"] == show_listeners.get(d), f"audience @ {d}"

    # ── Followers: one row per captured date, count preserved verbatim ──
    followers = {c["date"]: c["count"] for c in _load(_FOLLOWERS)["counts"]}
    follower_rows = {
        r["metric_date"]: r["followers"]
        for r in _rows(
            conn, "SELECT metric_date, followers FROM spotify_followers_daily"
        )
    }
    assert follower_rows == followers

    # ── Episode-level daily for the subject: starts + streams as-named ──
    ep_streams = {e["date"]: e for e in _load(_EPISODE_STREAMS)["detailedStreams"]}
    ep_rows = {
        r["metric_date"]: r
        for r in _rows(
            conn,
            "SELECT metric_date, starts, streams FROM spotify_episode_daily"
            " WHERE episode_id = ?",
            (episode_id,),
        )
    }
    assert set(ep_rows) == set(ep_streams)
    for d, entry in ep_streams.items():
        assert ep_rows[d]["starts"] == entry["starts"], f"starts @ {d}"
        assert ep_rows[d]["streams"] == entry["streams"], f"streams @ {d}"

    # ── Retention: the cumulative performance() curve mapped field-for-field ──
    perf = _load(_PERFORMANCE)
    ret = _rows(
        conn,
        "SELECT duration_s, sample_rate_ms, max_listeners, median_completion_pct,"
        " median_completion_s, p25, p50, p75, p95, p100, samples_json"
        " FROM spotify_retention WHERE episode_id = ?",
        (episode_id,),
    )
    assert len(ret) == 1, "one retention row per episode (refreshed in place)"
    row = ret[0]
    assert row["duration_s"] == perf["seconds"]
    assert row["sample_rate_ms"] == perf["sampleRate"]
    assert row["max_listeners"] == perf["max"]
    assert row["median_completion_pct"] == perf["medianCompletion"]["percentage"]
    assert row["median_completion_s"] == perf["medianCompletion"]["seconds"]
    assert row["p25"] == perf["percentiles"]["25"]
    assert row["p50"] == perf["percentiles"]["50"]
    assert row["p75"] == perf["percentiles"]["75"]
    assert row["p95"] == perf["percentiles"]["95"]
    assert row["p100"] == perf["percentiles"]["100"]
    assert len(json.loads(row["samples_json"])) == len(perf["samples"])

    conn.close()


def test_spotify_puller_is_idempotent_on_recorded_payloads(
    migrated_db: Path,
) -> None:
    """Re-running the sync over the same captures overwrites in place — identical
    row counts, never duplicates (the upsert contract, on real data)."""
    conn = db.connect(migrated_db)
    _, external_id = _seed_subject(conn)
    connector = RecordedConnector(external_id)

    def counts() -> dict[str, int]:
        conn.row_factory = sqlite3.Row
        return {
            t: int(conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"])
            for t in (
                "spotify_show_daily",
                "spotify_followers_daily",
                "spotify_episode_daily",
                "spotify_retention",
            )
        }

    _run(conn, connector, migrated_db.parent)
    first = counts()
    _run(conn, connector, migrated_db.parent)
    second = counts()

    assert first == second, f"counts drifted across re-run: {first} -> {second}"
    # Sanity: the captures actually produced data (guards an all-empty pass).
    assert first["spotify_show_daily"] == len(_load(_SHOW_STREAMS)["detailedStreams"])
    assert first["spotify_retention"] == 1
    conn.close()
