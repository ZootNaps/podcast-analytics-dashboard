"""Tests for pullers/megaphone_api.py — Megaphone registry daily sync (T2.4).

The registry sync is now a first-class backbone puller on the shared T2.1
contract (pullers/common.py): it exposes SOURCE + run_sync(conn) -> PullerResult,
computes a trailing window from sync_runs, upserts shows/episodes/links, and
records its heartbeat + typed failures via common.run_puller (never raising to
the orchestrator).

Offline tests use a fake transport (no network): pagination, field mapping,
throttling, retries, auth failures, and full syncs writing into a temporary
migrated database. The compat `sync()` wrapper (used by scripts/pipeline.py) is
covered too. The final class is a LIVE smoke test, skipped unless
MEGAPHONE_LIVE_TESTS=1:

    MEGAPHONE_LIVE_TESTS=1 uv run pytest tests/test_megaphone_api.py

HARD RULE: every test uses its own temporary database (tmp_path) — NEVER the
shared data/db/podcast.sqlite.
"""

import json
import os
import sqlite3
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from pullers import common
from pullers.db import connect
from pullers.megaphone_api import (
    NETWORK_ID,
    PODCAST_ID,
    SOURCE,
    ApiResponse,
    MegaphoneClient,
    extract_itunes_id,
    map_episode_row,
    run_sync,
    sync,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

# ── Fixtures ─────────────────────────────────────────────────────────────────

# Field shapes below mirror real API responses (probed live 2026-07-02) and
# the REAL sample file data/samples/megaphone/podcast-object.json.

FAKE_PODCAST = {
    "id": "pod-1",
    "networkId": "net-1",
    "title": "The ONE Thing",
    "itunesIdentifier": "https://podcasts.apple.com/us/podcast/the-one-thing/id1191482456",
    "spotifyIdentifier": "4uUgC03FdqlFAHkA5KmOlr",
    "feedUrl": "https://feeds.megaphone.fm/TNM2162145979",
}

FAKE_EPISODES = [
    {
        "id": "ep-old",
        "guid": "532521e0e3528fed59686801a8677167",
        "title": (
            "0. The ONE Thing: The Surprisingly Simple Truth"
            " Behind Extraordinary Results"
        ),
        "pubdate": "2017-01-02T15:00:00.000Z",
        "episodeNumber": None,
        "spotifyIdentifier": "2jCUE1G11TLTZ4hlrvbgoy",
    },
    {
        "id": "ep-mid",
        "guid": "abc123",
        "title": "484. The Key to Gary Keller’s Extraordinary Success",
        "pubdate": "2024-12-23T10:00:00.000Z",
        "episodeNumber": 484,
        "spotifyIdentifier": "spot-484",
        "duration": 1834,
    },
    {
        "id": "ep-new",
        "guid": None,
        "title": "Change Your Relationship with The Gap (In Business and in Life)",
        "pubdate": "2026-06-29T09:30:00.000Z",
        "episodeNumber": 564,
        "spotifyIdentifier": "2GNa6FTkWZ0WzPheMwiEtg",
    },
]


def make_transport(
    podcast=FAKE_PODCAST, episodes=FAKE_EPISODES, *, x_total=None, scripted=None
):
    """Fake HTTP transport serving canned podcast + paginated episode data.

    scripted: optional list of ApiResponse returned (in order) BEFORE normal
    behavior kicks in — used to script failures like 401s and 500s.
    """
    calls: list[dict] = []
    remaining_scripted = list(scripted or [])

    def transport(url: str, headers: dict, timeout: float) -> ApiResponse:
        parsed = urlparse(url)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        calls.append(
            {"url": url, "path": parsed.path, "params": params, "headers": headers}
        )
        if remaining_scripted:
            return remaining_scripted.pop(0)
        if parsed.path.endswith("/search/episodes"):
            page = int(params.get("page", "1"))
            per_page = int(params.get("per_page", "500"))
            chunk = episodes[(page - 1) * per_page : page * per_page]
            total = len(episodes) if x_total is None else x_total
            return ApiResponse(
                status=200,
                headers={"x-total": str(total)},
                body=json.dumps(chunk).encode(),
            )
        if "/podcasts/" in parsed.path:
            body = json.dumps(podcast).encode()
            return ApiResponse(status=200, headers={}, body=body)
        return ApiResponse(status=404, headers={}, body=b'{"error":"not found"}')

    transport.calls = calls
    return transport


def make_client(transport, **kwargs) -> MegaphoneClient:
    kwargs.setdefault("sleep", lambda s: None)  # never actually wait in tests
    return MegaphoneClient("test-token", transport=transport, **kwargs)


@pytest.fixture()
def migrated_db(tmp_path: Path) -> Path:
    """A fresh temp database with migration 001 applied via the Node runner."""
    db_path = tmp_path / "test.sqlite"
    subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return db_path


# ── Client: auth header, pagination, errors, throttle ────────────────────────


class TestClientRequests:
    def test_sends_megaphone_token_auth_header(self) -> None:
        transport = make_transport()
        client = make_client(transport)
        client.fetch_podcast(network_id="net-1", podcast_id="pod-1")
        auth = transport.calls[0]["headers"]["Authorization"]
        assert auth == 'Token token="test-token"'

    def test_pagination_walks_all_pages(self) -> None:
        transport = make_transport()
        client = make_client(transport)
        episodes = client.fetch_all_episodes(podcast_id="pod-1", per_page=2)
        assert [e["id"] for e in episodes] == ["ep-old", "ep-mid", "ep-new"]
        pages = [c["params"].get("page") for c in transport.calls]
        assert pages == ["1", "2"]
        assert all(c["params"]["podcastId"] == "pod-1" for c in transport.calls)

    def test_single_page_when_per_page_covers_total(self) -> None:
        transport = make_transport()
        client = make_client(transport)
        episodes = client.fetch_all_episodes(podcast_id="pod-1", per_page=500)
        assert len(episodes) == 3
        assert len(transport.calls) == 1

    def test_total_mismatch_raises_plain_language_upstream_error(self) -> None:
        # API claims 5 episodes but only ever serves 3 → someone changed
        # something upstream; never write a silently short registry.
        transport = make_transport(x_total=5)
        client = make_client(transport)
        with pytest.raises(common.UpstreamChanged) as excinfo:
            client.fetch_all_episodes(podcast_id="pod-1", per_page=2)
        message = str(excinfo.value)
        assert "5" in message and "3" in message

    def test_401_raises_auth_expired_with_token_fix(self) -> None:
        transport = make_transport(
            scripted=[
                ApiResponse(status=401, headers={}, body=b'{"error":"unauthorized"}')
            ]
        )
        client = make_client(transport)
        with pytest.raises(common.AuthExpired) as excinfo:
            client.fetch_podcast(network_id="net-1", podcast_id="pod-1")
        assert "MEGAPHONE_API_TOKEN" in excinfo.value.suggested_action

    def test_403_raises_auth_expired(self) -> None:
        transport = make_transport(
            scripted=[ApiResponse(status=403, headers={}, body=b"forbidden")]
        )
        client = make_client(transport)
        with pytest.raises(common.AuthExpired):
            client.fetch_podcast(network_id="net-1", podcast_id="pod-1")

    def test_retries_transient_500_then_succeeds(self) -> None:
        transport = make_transport(
            scripted=[
                ApiResponse(status=500, headers={}, body=b"boom"),
                ApiResponse(status=502, headers={}, body=b"boom"),
            ]
        )
        client = make_client(transport)
        podcast = client.fetch_podcast(network_id="net-1", podcast_id="pod-1")
        assert podcast["title"] == "The ONE Thing"
        assert len(transport.calls) == 3  # two failures + one success

    def test_persistent_500_raises_network_transient_after_retries(self) -> None:
        transport = make_transport(
            scripted=[ApiResponse(status=500, headers={}, body=b"boom")] * 10
        )
        client = make_client(transport)
        with pytest.raises(common.NetworkTransient):
            client.fetch_podcast(network_id="net-1", podcast_id="pod-1")
        assert len(transport.calls) == 4  # initial + 3 retries

    def test_throttles_between_consecutive_requests(self) -> None:
        sleeps: list[float] = []
        transport = make_transport()
        client = MegaphoneClient(
            "test-token", transport=transport, sleep=sleeps.append, min_interval=1.1
        )
        client.fetch_all_episodes(podcast_id="pod-1", per_page=2)  # 2 requests
        client.fetch_podcast(network_id="net-1", podcast_id="pod-1")  # 1 more
        # No pause before the first request; a polite pause before each later one.
        assert sleeps == [1.1, 1.1]


# ── Field mapping ─────────────────────────────────────────────────────────────


class TestFieldMapping:
    def test_maps_all_registry_fields(self) -> None:
        row = map_episode_row(FAKE_EPISODES[1], show_id=7)
        assert row == {
            "show_id": 7,
            "title": "484. The Key to Gary Keller’s Extraordinary Success",
            "normalized_title": "the key to gary keller s extraordinary success",
            "release_date": "2024-12-23",
            "release_date_status": "known",
            "episode_number": 484,
            "megaphone_episode_id": "ep-mid",
            "megaphone_guid": "abc123",
            "duration_s": 1834,
        }

    def test_null_guid_and_episode_number_pass_through(self) -> None:
        row = map_episode_row(FAKE_EPISODES[2], show_id=1)
        assert row["megaphone_guid"] is None
        assert row["episode_number"] is None or row["episode_number"] == 564

    def test_duration_rounds_fractional_and_missing_is_null(self) -> None:
        # Fractional seconds round to a whole second.
        rounded = map_episode_row(dict(FAKE_EPISODES[1], duration=1830.6), show_id=1)
        assert rounded["duration_s"] == 1831
        # An integer value passes straight through.
        assert map_episode_row(FAKE_EPISODES[1], show_id=1)["duration_s"] == 1834
        # A missing duration is NULL, never a fabricated 0.
        missing = map_episode_row(FAKE_EPISODES[0], show_id=1)  # no duration key
        assert missing["duration_s"] is None
        # An unreadable value is also NULL, not a crash.
        junk = map_episode_row(dict(FAKE_EPISODES[1], duration="oops"), show_id=1)
        assert junk["duration_s"] is None

    def test_missing_pubdate_is_unknown_artifact(self) -> None:
        episode = dict(FAKE_EPISODES[0], pubdate=None)
        row = map_episode_row(episode, show_id=1)
        assert row["release_date"] is None
        assert row["release_date_status"] == "unknown_artifact"

    def test_epoch_zero_pubdate_is_unknown_artifact(self) -> None:
        # Same artifact class the Apple export shows for episode 249.
        episode = dict(FAKE_EPISODES[0], pubdate="1969-12-31T23:59:59.000Z")
        row = map_episode_row(episode, show_id=1)
        assert row["release_date"] is None
        assert row["release_date_status"] == "unknown_artifact"

    def test_extract_itunes_id_from_apple_url(self) -> None:
        assert (
            extract_itunes_id(
                "https://podcasts.apple.com/us/podcast/the-one-thing/id1191482456"
            )
            == "1191482456"
        )

    def test_extract_itunes_id_passthrough_and_none(self) -> None:
        assert extract_itunes_id("1191482456") == "1191482456"
        assert extract_itunes_id(None) is None
        assert extract_itunes_id("") is None


# ── run_sync: the backbone-contract entry point ──────────────────────────────


def _run_sync(db_path: Path, transport=None, **kwargs) -> common.PullerResult:
    """Drive run_sync against a temp DB with an injected fake client."""
    transport = transport or make_transport()
    conn = connect(db_path)
    try:
        return run_sync(
            conn,
            client=make_client(transport),
            network_id="net-1",
            podcast_id="pod-1",
            **kwargs,
        )
    finally:
        conn.close()


class TestRunSync:
    def test_module_source_constant(self) -> None:
        assert SOURCE == "megaphone_api"

    def test_returns_success_puller_result(self, migrated_db: Path) -> None:
        result = _run_sync(migrated_db)
        assert isinstance(result, common.PullerResult)
        assert result.source == "megaphone_api"
        assert result.status == "success"
        assert result.rows_written == 3
        assert result.error_type is None

    def test_upserts_show_with_cross_platform_ids(self, migrated_db: Path) -> None:
        _run_sync(migrated_db)
        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        show = conn.execute("SELECT * FROM shows").fetchone()
        assert show["title"] == "The ONE Thing"
        assert show["megaphone_podcast_id"] == "pod-1"
        assert show["megaphone_network_id"] == "net-1"
        assert show["apple_itunes_id"] == "1191482456"
        assert show["spotify_show_id"] == "4uUgC03FdqlFAHkA5KmOlr"
        assert show["feed_url"] == "https://feeds.megaphone.fm/TNM2162145979"
        assert show["youtube_playlist_id"] is None
        conn.close()

    def test_adopts_preexisting_show_row_instead_of_duplicating(
        self, migrated_db: Path
    ) -> None:
        # Another importer (e.g. backfill) may have created the show by title
        # only; the registry sync must claim that row, not add a second show.
        conn = sqlite3.connect(migrated_db)
        conn.execute("INSERT INTO shows (id, title) VALUES (42, 'The ONE Thing')")
        conn.commit()
        conn.close()

        _run_sync(migrated_db)
        conn = sqlite3.connect(migrated_db)
        rows = conn.execute("SELECT id, megaphone_podcast_id FROM shows").fetchall()
        assert rows == [(42, "pod-1")]
        conn.close()

    def test_writes_episodes_and_exact_id_links(self, migrated_db: Path) -> None:
        result = _run_sync(migrated_db)
        assert result.rows_written == 3

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        episodes = conn.execute(
            "SELECT * FROM episodes ORDER BY release_date"
        ).fetchall()
        assert len(episodes) == 3
        oldest = episodes[0]
        assert oldest["megaphone_episode_id"] == "ep-old"
        assert oldest["megaphone_guid"] == "532521e0e3528fed59686801a8677167"
        assert oldest["release_date"] == "2017-01-02"
        assert oldest["release_date_status"] == "known"
        assert oldest["normalized_title"].startswith("the one thing")

        links = conn.execute(
            """SELECT l.platform, l.external_id, l.match_method, l.match_confidence,
                      l.needs_review, l.matched_at, e.megaphone_episode_id
               FROM episode_platform_link l JOIN episodes e ON e.id = l.episode_id"""
        ).fetchall()
        assert len(links) == 3
        for link in links:
            assert link["platform"] == "megaphone"
            assert link["external_id"] == link["megaphone_episode_id"]
            assert link["match_method"] == "exact_id"
            assert link["match_confidence"] == 1.0
            assert link["needs_review"] == 0
            assert link["matched_at"]  # ISO timestamp present
        conn.close()

    def test_duration_fills_and_survives_title_drift(self, migrated_db: Path) -> None:
        # First sync writes duration_s straight from the Megaphone metadata.
        _run_sync(migrated_db)
        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        before = conn.execute(
            "SELECT duration_s FROM episodes WHERE megaphone_episode_id = 'ep-mid'"
        ).fetchone()
        assert before["duration_s"] == 1834
        conn.close()

        # Upstream retitles ep-mid (metadata drift) and its length changes; the
        # full re-list must update BOTH title and duration on the same row.
        drifted = [dict(e) for e in FAKE_EPISODES]
        drifted[1] = dict(drifted[1], title="484. A Retitled Episode", duration=1900)
        _run_sync(migrated_db, transport=make_transport(episodes=drifted))

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        after = conn.execute(
            "SELECT title, duration_s FROM episodes"
            " WHERE megaphone_episode_id = 'ep-mid'"
        ).fetchone()
        assert after["title"] == "484. A Retitled Episode"  # drift applied
        assert after["duration_s"] == 1900  # duration updated alongside the title
        conn.close()

    def test_records_batch_and_success_heartbeat(self, migrated_db: Path) -> None:
        _run_sync(migrated_db)
        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        batch = conn.execute("SELECT * FROM ingestion_batches").fetchone()
        assert batch["source"] == "megaphone_api"
        assert batch["method"] == "api"
        assert batch["row_count"] == 3

        # run_puller writes exactly one sync_runs row per run, finalized green.
        runs = conn.execute("SELECT * FROM sync_runs").fetchall()
        assert len(runs) == 1
        run = runs[0]
        assert run["source"] == "megaphone_api"
        assert run["status"] == "success"
        assert run["rows_written"] == 3
        assert run["finished_at"] is not None
        assert run["error_type"] is None  # cleared on success
        conn.close()

    def test_new_episode_detection_inserts_only_the_new_one(
        self, migrated_db: Path
    ) -> None:
        _run_sync(migrated_db)  # 3 episodes

        # A fourth episode was published upstream since the last sync.
        added = FAKE_EPISODES + [
            {
                "id": "ep-brand-new",
                "guid": "guid-brand-new",
                "title": "565. A Fresh Episode",
                "pubdate": "2026-07-01T09:00:00.000Z",
                "episodeNumber": 565,
                "spotifyIdentifier": "spot-565",
            }
        ]
        result = _run_sync(migrated_db, transport=make_transport(episodes=added))
        assert result.rows_written == 4

        conn = sqlite3.connect(migrated_db)
        ids = {
            r[0]
            for r in conn.execute("SELECT megaphone_episode_id FROM episodes")
        }
        assert ids == {"ep-old", "ep-mid", "ep-new", "ep-brand-new"}
        assert conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0] == 4
        conn.close()

    def test_title_change_updates_normalized_title_and_link_survives(
        self, migrated_db: Path
    ) -> None:
        _run_sync(migrated_db)

        conn = sqlite3.connect(migrated_db)
        before = conn.execute(
            "SELECT e.id, l.matched_at FROM episodes e"
            " JOIN episode_platform_link l ON l.episode_id = e.id"
            " WHERE e.megaphone_episode_id = 'ep-mid' AND l.platform = 'megaphone'"
        ).fetchone()
        episode_id_before = before[0]
        conn.close()

        # Same episode, retitled upstream.
        retitled = [dict(e) for e in FAKE_EPISODES]
        retitled[1]["title"] = "484. The Key to Success (Rebroadcast)"
        _run_sync(migrated_db, transport=make_transport(episodes=retitled))

        conn = sqlite3.connect(migrated_db)
        title, normalized, episode_id_after = conn.execute(
            "SELECT title, normalized_title, id FROM episodes"
            " WHERE megaphone_episode_id = 'ep-mid'"
        ).fetchone()
        assert title == "484. The Key to Success (Rebroadcast)"
        assert normalized == "the key to success rebroadcast"
        # Same episode row (stable id) — not deleted+reinserted.
        assert episode_id_after == episode_id_before

        # The link row still exists, still points at this episode, unbroken.
        link = conn.execute(
            "SELECT episode_id, platform, external_id, match_confidence"
            " FROM episode_platform_link WHERE external_id = 'ep-mid'"
        ).fetchone()
        assert link is not None
        assert link[0] == episode_id_after  # still bound to the same episode
        assert link[1] == "megaphone"
        assert link[2] == "ep-mid"
        assert link[3] == 1.0
        # No duplicate links spawned by the re-sync.
        assert (
            conn.execute("SELECT COUNT(*) FROM episode_platform_link").fetchone()[0]
            == 3
        )
        conn.close()

    def test_resync_never_clobbers_other_platform_columns(
        self, migrated_db: Path
    ) -> None:
        _run_sync(migrated_db)
        conn = sqlite3.connect(migrated_db)
        conn.execute(
            "UPDATE episodes SET youtube_video_id = 'yt-1', apple_episode_id = 'ap-1',"
            " spotify_matched = 1 WHERE megaphone_episode_id = 'ep-mid'"
        )
        conn.execute("UPDATE shows SET youtube_playlist_id = 'pl-1'")
        conn.commit()
        conn.close()

        # Re-sync with a title change on the SAME episode: metadata drift must
        # update normalized_title without touching other platforms' columns.
        retitled = [dict(e) for e in FAKE_EPISODES]
        retitled[1]["title"] = "484. Retitled Again"
        _run_sync(migrated_db, transport=make_transport(episodes=retitled))

        conn = sqlite3.connect(migrated_db)
        row = conn.execute(
            "SELECT youtube_video_id, apple_episode_id, spotify_matched,"
            " normalized_title FROM episodes WHERE megaphone_episode_id = 'ep-mid'"
        ).fetchone()
        assert row[0] == "yt-1"
        assert row[1] == "ap-1"
        assert row[2] == 1  # spotify_matched flag preserved
        assert row[3] == "retitled again"  # drift applied
        playlist = conn.execute("SELECT youtube_playlist_id FROM shows").fetchone()
        assert playlist[0] == "pl-1"
        conn.close()

    def test_idempotent_data_counts_across_two_runs(self, migrated_db: Path) -> None:
        _run_sync(migrated_db)
        _run_sync(migrated_db)
        conn = sqlite3.connect(migrated_db)
        counts = {
            table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
            for table in ("shows", "episodes", "episode_platform_link")
        }
        assert counts == {"shows": 1, "episodes": 3, "episode_platform_link": 3}
        conn.close()

    def test_auth_failure_returns_failed_result_not_raised(
        self, migrated_db: Path
    ) -> None:
        # The contract: run_sync NEVER raises to the orchestrator — a failure
        # comes back as a PullerResult so other sources still run.
        transport = make_transport(
            scripted=[ApiResponse(status=401, headers={}, body=b"no")]
        )
        result = _run_sync(migrated_db, transport=transport)
        assert result.status == "failed"
        assert result.error_type == "AuthExpired"
        assert "MEGAPHONE_API_TOKEN" in result.suggested_action

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        run = conn.execute("SELECT * FROM sync_runs").fetchone()
        assert run["status"] == "failed"
        assert run["error_type"] == "AuthExpired"
        assert "MEGAPHONE_API_TOKEN" in run["suggested_action"]
        # Nothing half-written: partial data rolled back.
        assert conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0] == 0
        conn.close()

    def test_logs_trailing_window_event(
        self, migrated_db: Path, tmp_path: Path
    ) -> None:
        logger = common.JsonlLogger("megaphone_test", log_dir=tmp_path / "logs")
        conn = connect(migrated_db)
        try:
            run_sync(
                conn,
                client=make_client(make_transport()),
                network_id="net-1",
                podcast_id="pod-1",
                logger=logger,
            )
        finally:
            conn.close()
        entries = [
            json.loads(line)
            for line in logger.path.read_text().splitlines()
            if line.strip()
        ]
        types = {e["type"] for e in entries}
        assert "megaphone_window" in types
        window = next(e for e in entries if e["type"] == "megaphone_window")
        assert window["source"] == "megaphone_api"
        assert "window_start" in window and "window_end" in window

    def test_reads_last_success_from_sync_runs(self, migrated_db: Path) -> None:
        # A prior success far in the past → run still completes (full re-list is
        # used, but last-success lookup must not crash or mis-parse).
        conn = sqlite3.connect(migrated_db)
        conn.execute(
            "INSERT INTO sync_runs (source, started_at, finished_at, status,"
            " rows_written) VALUES ('megaphone_api', '2026-01-01T00:00:00Z',"
            " '2026-01-01T00:05:00Z', 'success', 3)"
        )
        conn.commit()
        conn.close()

        result = _run_sync(migrated_db)
        assert result.status == "success"


# ── Compat wrapper used by scripts/pipeline.py ───────────────────────────────


class TestSyncCompat:
    def test_sync_returns_episodes_synced_dict(self, migrated_db: Path) -> None:
        # scripts/pipeline.py relies on sync(conn, client)["episodes_synced"].
        conn = connect(migrated_db)
        try:
            summary = sync(
                conn,
                make_client(make_transport()),
                network_id="net-1",
                podcast_id="pod-1",
            )
        finally:
            conn.close()
        assert summary["episodes_synced"] == 3

        conn = sqlite3.connect(migrated_db)
        assert conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0] == 3
        run = conn.execute("SELECT status FROM sync_runs").fetchone()
        assert run[0] == "success"
        conn.close()

    def test_sync_raises_typed_error_on_failure(self, migrated_db: Path) -> None:
        # The legacy pipeline path surfaces failures by raising (unlike run_sync).
        transport = make_transport(
            scripted=[ApiResponse(status=401, headers={}, body=b"no")]
        )
        conn = connect(migrated_db)
        try:
            with pytest.raises(common.AuthExpired) as excinfo:
                sync(
                    conn,
                    make_client(transport),
                    network_id="net-1",
                    podcast_id="pod-1",
                )
            assert "MEGAPHONE_API_TOKEN" in excinfo.value.suggested_action
        finally:
            conn.close()

        conn = sqlite3.connect(migrated_db)
        run = conn.execute("SELECT status, error_type FROM sync_runs").fetchone()
        assert run[0] == "failed"
        assert run[1] == "AuthExpired"
        conn.close()


# ── LIVE smoke test (opt-in: MEGAPHONE_LIVE_TESTS=1) ─────────────────────────


@pytest.mark.skipif(
    os.environ.get("MEGAPHONE_LIVE_TESTS") != "1",
    reason="live Megaphone API smoke test — set MEGAPHONE_LIVE_TESTS=1 to run",
)
class TestLiveSmoke:
    def test_full_sync_against_real_api(self, migrated_db: Path) -> None:
        conn = connect(migrated_db)
        try:
            result = run_sync(conn, network_id=NETWORK_ID, podcast_id=PODCAST_ID)
        finally:
            conn.close()

        assert result.status == "success"
        # Research doc (validated 2026-07-01): X-Total = 574 episodes.
        assert result.rows_written >= 574

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        show = conn.execute("SELECT * FROM shows").fetchone()
        assert show["megaphone_podcast_id"] == PODCAST_ID
        assert show["megaphone_network_id"] == NETWORK_ID
        assert show["title"] == "The ONE Thing"

        n_episodes = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
        n_links = conn.execute(
            "SELECT COUNT(*) FROM episode_platform_link WHERE platform='megaphone'"
        ).fetchone()[0]
        assert n_episodes == n_links == result.rows_written

        # Normalized titles must have shed their "NNN. " prefixes.
        prefixed = conn.execute(
            "SELECT COUNT(*) FROM episodes WHERE normalized_title GLOB '[0-9]*. *'"
        ).fetchone()[0]
        assert prefixed == 0

        run = conn.execute("SELECT status FROM sync_runs").fetchone()
        assert run["status"] == "success"
        conn.close()
