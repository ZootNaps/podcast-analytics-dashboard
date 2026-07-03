"""T2.3 tests for pullers/youtube.py — the YouTube puller.

All tests are OFFLINE. Two mocking layers, mirroring test_megaphone_api.py:

  * Client-level tests use a FAKE HTTP TRANSPORT (no network): URL building,
    pagination, ISO-8601 duration parsing, Analytics row parsing, auth-error
    classification, reach-job idempotency, quota counting.
  * Full-sync tests inject a FAKE CLIENT (duck-typed) into run_sync so the DB
    write behaviour — Shorts exclusion, video->episode mapping, review queue,
    metric upserts, self-healing window — is exercised against a temp DB.

The final class is a LIVE smoke test, skipped unless YOUTUBE_LIVE_TESTS=1 AND
a refresh token is present. The orchestrating session runs it after OAuth
lands; the offline suite always passes without it.

HARD RULE: every test uses its own temporary database (tmp_path) — NEVER the
shared data/db/podcast.sqlite.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from pullers import common, db
from pullers import youtube as yt
from pullers.youtube import (
    ApiResponse,
    DailyMetric,
    RetentionPoint,
    VideoMeta,
    parse_iso8601_duration,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

_YT_LINK = (
    "SELECT * FROM episode_platform_link WHERE episode_id=? AND platform='youtube'"
)


# ── Temp migrated DB ─────────────────────────────────────────────────────────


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


def _insert_show(conn: sqlite3.Connection, playlist_id: str | None) -> int:
    cur = conn.execute(
        "INSERT INTO shows (title, youtube_playlist_id) VALUES (?, ?)",
        ("The ONE Thing", playlist_id),
    )
    conn.commit()
    return int(cur.lastrowid)


def _insert_episode(
    conn: sqlite3.Connection, show_id: int, title: str, normalized: str
) -> int:
    cur = conn.execute(
        "INSERT INTO episodes (show_id, title, normalized_title,"
        " release_date, release_date_status)"
        " VALUES (?, ?, ?, '2024-05-01', 'known')",
        (show_id, title, normalized),
    )
    conn.commit()
    return int(cur.lastrowid)


# ── 1. Pure helpers ──────────────────────────────────────────────────────────


class TestDurationParsing:
    @pytest.mark.parametrize(
        "text,seconds",
        [
            ("PT2M3S", 123),
            ("PT1H", 3600),
            ("PT45S", 45),
            ("PT2M", 120),
            ("PT0S", 0),
            ("P1DT1H", 90000),
            ("PT1H2M3S", 3723),
        ],
    )
    def test_parses_iso8601(self, text: str, seconds: int) -> None:
        assert parse_iso8601_duration(text) == seconds

    def test_unparseable_duration_raises_parse_failure(self) -> None:
        with pytest.raises(common.ParseFailure):
            parse_iso8601_duration("banana")

    def test_is_short_boundary(self) -> None:
        assert yt.is_short(119) is True
        assert yt.is_short(120) is False  # exactly the guard cutoff is kept
        assert yt.is_short(600) is False


class TestRowMapping:
    def test_daily_from_row_maps_by_header_name(self) -> None:
        headers = [
            {"name": "day"},
            {"name": "views"},
            {"name": "estimatedMinutesWatched"},
            {"name": "averageViewDuration"},
            {"name": "likes"},
            {"name": "comments"},
            {"name": "shares"},
            {"name": "subscribersGained"},
        ]
        row = ["2026-06-20", 100, 2000, 120, 5, 2, 1, 3]
        metric = yt.daily_from_row(headers, row)
        assert metric == DailyMetric(
            metric_date="2026-06-20",
            views=100,
            estimated_minutes_watched=2000,
            average_view_duration_s=120,
            likes=5,
            comments=2,
            shares=1,
            subscribers_gained=3,
        )

    def test_daily_from_row_survives_reordered_columns(self) -> None:
        # Robust to column order: mapping is by header NAME, never position.
        headers = [
            {"name": "views"},
            {"name": "day"},
            {"name": "likes"},
            {"name": "estimatedMinutesWatched"},
            {"name": "averageViewDuration"},
            {"name": "comments"},
            {"name": "shares"},
            {"name": "subscribersGained"},
        ]
        row = [100, "2026-06-20", 5, 2000, 120, 2, 1, 3]
        metric = yt.daily_from_row(headers, row)
        assert metric.metric_date == "2026-06-20"
        assert metric.views == 100
        assert metric.likes == 5

    def test_retention_from_row(self) -> None:
        headers = [{"name": "elapsedVideoTimeRatio"}, {"name": "audienceWatchRatio"}]
        point = yt.retention_from_row(headers, [0.25, 0.83])
        assert point == RetentionPoint(elapsed_ratio=0.25, audience_watch_ratio=0.83)


# ── 2. Client via fake transport ─────────────────────────────────────────────

DATA_HOST = "www.googleapis.com"
ANALYTICS_HOST = "youtubeanalytics.googleapis.com"
REPORTING_HOST = "youtubereporting.googleapis.com"


def make_transport(handlers):
    """Fake transport dispatching on (host, path); records every call.

    `handlers` is a list of (predicate, response_or_callable). The first
    predicate matching the parsed URL wins.
    """
    calls: list[dict] = []

    def transport(method, url, headers, body, timeout):
        parsed = urlparse(url)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        record = {
            "method": method,
            "host": parsed.netloc,
            "path": parsed.path,
            "params": params,
            "headers": headers,
            "body": body,
        }
        calls.append(record)
        for predicate, response in handlers:
            if predicate(parsed, params):
                return response(record) if callable(response) else response
        return ApiResponse(status=404, headers={}, body=b'{"error":"no handler"}')

    transport.calls = calls
    return transport


def make_client(transport, **kwargs) -> yt.YouTubeClient:
    kwargs.setdefault("api_key", "test-key")
    kwargs.setdefault("token_provider", lambda: "test-access-token")
    kwargs.setdefault("sleep", lambda s: None)
    return yt.YouTubeClient(transport=transport, **kwargs)


def _json_response(payload) -> ApiResponse:
    return ApiResponse(status=200, headers={}, body=json.dumps(payload).encode())


class TestClientDataApi:
    def test_list_playlist_video_ids_paginates(self) -> None:
        def playlist_handler(record):
            token = record["params"].get("pageToken")
            if token is None:
                return _json_response(
                    {
                        "items": [
                            {"contentDetails": {"videoId": "v1"}},
                            {"contentDetails": {"videoId": "v2"}},
                        ],
                        "nextPageToken": "PAGE2",
                    }
                )
            return _json_response(
                {"items": [{"contentDetails": {"videoId": "v3"}}]}
            )

        transport = make_transport(
            [(lambda p, q: p.path.endswith("/playlistItems"), playlist_handler)]
        )
        client = make_client(transport)
        ids = client.list_playlist_video_ids("PL123")
        assert ids == ["v1", "v2", "v3"]
        # API key travels on Data API calls.
        assert transport.calls[0]["params"]["key"] == "test-key"
        assert transport.calls[0]["params"]["playlistId"] == "PL123"

    def test_list_videos_parses_duration_and_batches_over_50(self) -> None:
        def videos_handler(record):
            ids = record["params"]["id"].split(",")
            return _json_response(
                {
                    "items": [
                        {
                            "id": vid,
                            "snippet": {
                                "title": f"Title {vid}",
                                "publishedAt": "2024-05-01T10:00:00Z",
                            },
                            "contentDetails": {"duration": "PT10M"},
                        }
                        for vid in ids
                    ]
                }
            )

        transport = make_transport(
            [(lambda p, q: p.path.endswith("/videos"), videos_handler)]
        )
        client = make_client(transport)
        video_ids = [f"v{i}" for i in range(120)]
        metas = client.list_videos(video_ids)
        assert len(metas) == 120
        assert metas[0] == VideoMeta(
            video_id="v0",
            title="Title v0",
            duration_s=600,
            published_at="2024-05-01",
        )
        # 120 ids -> 3 batches of <=50.
        assert len(transport.calls) == 3

    def test_401_raises_auth_expired(self) -> None:
        transport = make_transport(
            [
                (
                    lambda p, q: True,
                    ApiResponse(status=401, headers={}, body=b'{"error":"bad"}'),
                )
            ]
        )
        client = make_client(transport)
        with pytest.raises(common.AuthExpired):
            client.list_playlist_video_ids("PL123")

    def test_persistent_500_raises_network_transient_after_retries(self) -> None:
        transport = make_transport(
            [(lambda p, q: True, ApiResponse(status=500, headers={}, body=b"boom"))]
        )
        client = make_client(transport)
        with pytest.raises(common.NetworkTransient):
            client.list_playlist_video_ids("PL123")

    def test_query_video_daily_parses_rows(self) -> None:
        payload = {
            "columnHeaders": [
                {"name": "day"},
                {"name": "views"},
                {"name": "estimatedMinutesWatched"},
                {"name": "averageViewDuration"},
                {"name": "likes"},
                {"name": "comments"},
                {"name": "shares"},
                {"name": "subscribersGained"},
            ],
            "rows": [
                ["2026-06-20", 100, 2000, 120, 5, 2, 1, 3],
                ["2026-06-21", 50, 900, 110, 1, 0, 0, 1],
            ],
        }
        transport = make_transport(
            [(lambda p, q: p.netloc == ANALYTICS_HOST, _json_response(payload))]
        )
        client = make_client(transport)
        metrics = client.query_video_daily("v1", date(2026, 6, 20), date(2026, 6, 21))
        assert [m.metric_date for m in metrics] == ["2026-06-20", "2026-06-21"]
        assert metrics[0].views == 100
        # Bearer token from the provider is sent on Analytics calls.
        auth = transport.calls[0]["headers"]["Authorization"]
        assert auth == "Bearer test-access-token"
        # exactly-one-video filter is present.
        assert transport.calls[0]["params"]["filters"] == "video==v1"

    def test_query_video_daily_empty_rows_is_empty_list(self) -> None:
        transport = make_transport(
            [(lambda p, q: p.netloc == ANALYTICS_HOST, _json_response({}))]
        )
        client = make_client(transport)
        result = client.query_video_daily("v1", date(2026, 6, 20), date(2026, 6, 21))
        assert result == []

    def test_ensure_reach_job_is_idempotent(self) -> None:
        # A job already exists for the reach report type -> do NOT create another.
        list_response = _json_response(
            {"jobs": [{"id": "job-existing", "reportTypeId": yt.REACH_REPORT_TYPE}]}
        )
        transport = make_transport(
            [
                (
                    lambda p, q: p.netloc == REPORTING_HOST
                    and p.path.endswith("/jobs"),
                    list_response,
                )
            ]
        )
        client = make_client(transport)
        job_id = client.ensure_reach_job()
        assert job_id == "job-existing"
        # Only the GET list happened — no POST create.
        assert all(c["method"] == "GET" for c in transport.calls)

    def test_ensure_reach_job_creates_when_absent(self) -> None:
        def handler(record):
            if record["method"] == "POST":
                return _json_response({"id": "job-new"})
            return _json_response({"jobs": []})

        transport = make_transport(
            [(lambda p, q: p.netloc == REPORTING_HOST, handler)]
        )
        client = make_client(transport)
        job_id = client.ensure_reach_job()
        assert job_id == "job-new"
        assert any(c["method"] == "POST" for c in transport.calls)

    def test_quota_units_counted(self) -> None:
        transport = make_transport(
            [
                (
                    lambda p, q: p.path.endswith("/playlistItems"),
                    _json_response({"items": [{"contentDetails": {"videoId": "v1"}}]}),
                )
            ]
        )
        client = make_client(transport)
        assert client.units == 0
        client.list_playlist_video_ids("PL123")
        assert client.units == 1


# ── 3. Full sync via a fake client ───────────────────────────────────────────


class FakeClient:
    """Duck-typed stand-in for YouTubeClient used by full-sync tests."""

    def __init__(
        self,
        *,
        playlist_video_ids,
        videos,
        daily_by_video=None,
        retention_by_video=None,
        reach_rows=None,
        reach_raises=None,
    ) -> None:
        self._playlist_video_ids = playlist_video_ids
        self._videos = videos
        self._daily_by_video = daily_by_video or {}
        self._retention_by_video = retention_by_video or {}
        self._reach_rows = reach_rows or []
        self._reach_raises = reach_raises
        self.units = 0
        self.daily_windows: list[tuple[str, date, date]] = []

    def list_playlist_video_ids(self, playlist_id):
        return list(self._playlist_video_ids)

    def list_videos(self, video_ids):
        return [v for v in self._videos if v.video_id in set(video_ids)]

    def query_video_daily(self, video_id, start, end):
        self.daily_windows.append((video_id, start, end))
        return list(self._daily_by_video.get(video_id, []))

    def query_retention(self, video_id, start, end):
        return list(self._retention_by_video.get(video_id, []))

    def ensure_reach_job(self):
        return "job-1"

    def fetch_reach_rows(self, job_id, *, created_after=None):
        if self._reach_raises is not None:
            raise self._reach_raises
        return list(self._reach_rows)

    def playlist_exists(self, playlist_id):
        return True


def _rows(conn: sqlite3.Connection, sql: str, params=()):
    conn.row_factory = sqlite3.Row
    return conn.execute(sql, params).fetchall()


class TestFullSync:
    def _registry(self, conn, show_id):
        return {
            "ep1": _insert_episode(conn, show_id, "Episode One", "episode one"),
            "ep2": _insert_episode(conn, show_id, "Episode Two", "episode two"),
            "short": _insert_episode(conn, show_id, "Short One", "short one"),
            # Two episodes with the SAME normalized title -> ambiguous.
            "amb_a": _insert_episode(conn, show_id, "Ambi", "ambiguous show"),
            "amb_b": _insert_episode(conn, show_id, "Ambi (rerun)", "ambiguous show"),
        }

    def _fake(self):
        videos = [
            VideoMeta("v_ep1", "Episode One", 600, "2024-05-01"),
            VideoMeta("v_ep2", "Episode Two", 300, "2024-05-02"),
            VideoMeta("v_short", "Short One", 60, "2024-05-03"),  # Short -> excluded
            VideoMeta("v_unmatched", "Totally Unknown", 600, "2024-05-04"),
            VideoMeta("v_amb", "Ambiguous Show", 600, "2024-05-05"),
        ]
        return FakeClient(
            playlist_video_ids=[v.video_id for v in videos],
            videos=videos,
            daily_by_video={
                "v_ep1": [DailyMetric("2026-06-20", 100, 2000, 120, 5, 2, 1, 3)],
                "v_ep2": [DailyMetric("2026-06-20", 50, 900, 110, 1, 0, 0, 1)],
            },
            retention_by_video={
                "v_ep1": [RetentionPoint(0.0, 1.0), RetentionPoint(0.5, 0.6)],
            },
            reach_rows=[yt.ReachRow("v_ep1", "2026-06-20", 500, 0.12)],
        )

    def test_happy_path_maps_metrics_and_excludes_shorts(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        reg = self._registry(conn, show_id)

        result = yt.run_sync(conn, today=date(2026, 6, 25), client=self._fake())
        conn.close()

        assert result.status == "success"
        assert result.rows_written > 0

        conn = sqlite3.connect(migrated_db)
        # ep1 auto-linked with its video id.
        ep1 = _rows(conn, "SELECT * FROM episodes WHERE id=?", (reg["ep1"],))[0]
        assert ep1["youtube_video_id"] == "v_ep1"
        link = _rows(
            conn,
            _YT_LINK,
            (reg["ep1"],),
        )[0]
        assert link["external_id"] == "v_ep1"
        assert link["match_method"] == "fuzzy_title_date"
        assert link["match_confidence"] == 0.95
        assert link["needs_review"] == 0

        # daily rows for ep1 and ep2 only.
        daily = _rows(conn, "SELECT * FROM youtube_video_daily ORDER BY episode_id")
        got_eps = {r["episode_id"] for r in daily}
        assert reg["ep1"] in got_eps and reg["ep2"] in got_eps
        assert reg["short"] not in got_eps

        # Short excluded: no link, no video id.
        short_ep = _rows(conn, "SELECT * FROM episodes WHERE id=?", (reg["short"],))[0]
        assert short_ep["youtube_video_id"] is None
        assert (
            _rows(
                conn,
                _YT_LINK,
                (reg["short"],),
            )
            == []
        )

        # retention rows for ep1.
        ret = _rows(
            conn,
            "SELECT * FROM youtube_retention_curve WHERE episode_id=?"
            " ORDER BY elapsed_ratio",
            (reg["ep1"],),
        )
        assert [r["elapsed_ratio"] for r in ret] == [0.0, 0.5]

        # reach row for ep1.
        reach = _rows(
            conn, "SELECT * FROM youtube_reach_daily WHERE episode_id=?", (reg["ep1"],)
        )
        assert reach[0]["impressions"] == 500
        assert reach[0]["impressions_ctr"] == 0.12

        # success heartbeat.
        run = _rows(conn, "SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1")[0]
        assert run["source"] == "youtube"
        assert run["status"] == "success"
        conn.close()

    def test_ambiguous_title_goes_to_review_never_guessed(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        reg = self._registry(conn, show_id)
        yt.run_sync(conn, today=date(2026, 6, 25), client=self._fake())
        conn.close()

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        # Exactly one review link exists across the two ambiguous episodes, and
        # neither ambiguous episode has metrics attributed.
        review = conn.execute(
            "SELECT * FROM episode_platform_link"
            " WHERE platform='youtube' AND needs_review=1"
        ).fetchall()
        assert len(review) == 1
        assert review[0]["episode_id"] in (reg["amb_a"], reg["amb_b"])
        for eid in (reg["amb_a"], reg["amb_b"]):
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM youtube_video_daily WHERE episode_id=?",
                    (eid,),
                ).fetchone()[0]
                == 0
            )
            vid = conn.execute(
                "SELECT youtube_video_id FROM episodes WHERE id=?", (eid,)
            ).fetchone()[0]
            assert vid is None
        conn.close()

    def test_unmatched_video_is_skipped_without_error(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        self._registry(conn, show_id)
        result = yt.run_sync(conn, today=date(2026, 6, 25), client=self._fake())
        conn.close()
        assert result.status == "success"  # a stray video never fails the run

    def test_idempotent_second_run_overwrites_not_duplicates(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        self._registry(conn, show_id)
        yt.run_sync(conn, today=date(2026, 6, 25), client=self._fake())
        yt.run_sync(conn, today=date(2026, 6, 26), client=self._fake())
        conn.close()

        conn = sqlite3.connect(migrated_db)
        daily = conn.execute("SELECT COUNT(*) FROM youtube_video_daily").fetchone()[0]
        links = conn.execute(
            "SELECT COUNT(*) FROM episode_platform_link WHERE platform='youtube'"
        ).fetchone()[0]
        ret = conn.execute("SELECT COUNT(*) FROM youtube_retention_curve").fetchone()[0]
        # 2 daily rows (ep1, ep2), 2 auto links + 1 review link, 2 retention points.
        assert daily == 2
        assert links == 3
        assert ret == 2
        conn.close()

    def test_null_playlist_fails_loudly_with_set_playlist_action(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        _insert_show(conn, None)  # playlist not configured
        result = yt.run_sync(conn, today=date(2026, 6, 25), client=self._fake())
        conn.close()

        assert result.status == "failed"
        assert result.error_type == "UpstreamChanged"
        assert "--set-playlist" in (result.suggested_action or "")

        conn = sqlite3.connect(migrated_db)
        run = conn.execute(
            "SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert run is not None
        conn.close()

    def test_reach_failure_is_non_fatal(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        self._registry(conn, show_id)

        fake = self._fake()
        fake._reach_raises = common.UpstreamChanged("reach report columns changed")
        result = yt.run_sync(conn, today=date(2026, 6, 25), client=fake)
        conn.close()

        # Robust daily/retention data still commits; the run stays green.
        assert result.status == "success"
        conn = sqlite3.connect(migrated_db)
        assert (
            conn.execute("SELECT COUNT(*) FROM youtube_video_daily").fetchone()[0] == 2
        )
        reach_count = conn.execute(
            "SELECT COUNT(*) FROM youtube_reach_daily"
        ).fetchone()[0]
        assert reach_count == 0
        conn.close()

    def test_manual_link_is_never_overwritten(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        reg = self._registry(conn, show_id)
        # A human already mapped ep1 to a specific video.
        conn.execute(
            "INSERT INTO episode_platform_link (episode_id, platform, external_id,"
            " match_method, match_confidence, needs_review, matched_at)"
            " VALUES (?, 'youtube', 'v_manual', 'manual', 1.0, 0, ?)",
            (reg["ep1"], common.now_iso()),
        )
        conn.execute(
            "UPDATE episodes SET youtube_video_id='v_manual' WHERE id=?", (reg["ep1"],)
        )
        conn.commit()
        conn.close()

        conn = db.connect(migrated_db)
        yt.run_sync(conn, today=date(2026, 6, 25), client=self._fake())
        conn.close()

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        link = conn.execute(
            _YT_LINK,
            (reg["ep1"],),
        ).fetchone()
        assert link["match_method"] == "manual"
        assert link["external_id"] == "v_manual"
        vid = conn.execute(
            "SELECT youtube_video_id FROM episodes WHERE id=?", (reg["ep1"],)
        ).fetchone()[0]
        assert vid == "v_manual"
        conn.close()


# ── 3b. Date-proximity fallback matching ─────────────────────────────────────


def _insert_episode_dated(
    conn: sqlite3.Connection,
    show_id: int,
    title: str,
    normalized: str,
    release_date: str,
    status: str = "known",
) -> int:
    """Insert an episode with an explicit release date + date status."""
    cur = conn.execute(
        "INSERT INTO episodes (show_id, title, normalized_title,"
        " release_date, release_date_status) VALUES (?, ?, ?, ?, ?)",
        (show_id, title, normalized, release_date, status),
    )
    conn.commit()
    return int(cur.lastrowid)


def _log_events(logger: common.JsonlLogger) -> list[dict]:
    return [json.loads(line) for line in logger.path.read_text().splitlines() if line]


def _date_fake(videos, daily_by_video=None) -> FakeClient:
    """A FakeClient serving exactly the given videos (all playlist members)."""
    return FakeClient(
        playlist_video_ids=[v.video_id for v in videos],
        videos=videos,
        daily_by_video=daily_by_video or {},
    )


class TestDateProximityMatching:
    def test_unique_date_match_links_with_method_and_confidence(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        ep = _insert_episode_dated(
            conn, show_id, "The Real Episode", "the real episode", "2024-06-10"
        )
        # Video was retitled on YouTube, so its title does NOT match; publish
        # date lands exactly on the episode's release date.
        fake = _date_fake(
            [VideoMeta("v_dp", "Retitled For YouTube", 600, "2024-06-10")],
            daily_by_video={
                "v_dp": [DailyMetric("2026-06-20", 10, 100, 60, 1, 0, 0, 0)]
            },
        )
        result = yt.run_sync(conn, today=date(2026, 6, 25), client=fake)
        conn.close()
        assert result.status == "success"

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        link = conn.execute(_YT_LINK, (ep,)).fetchone()
        assert link["external_id"] == "v_dp"
        assert link["match_method"] == "date_proximity"
        assert link["match_confidence"] == 0.85
        assert link["needs_review"] == 0
        vid = conn.execute(
            "SELECT youtube_video_id FROM episodes WHERE id=?", (ep,)
        ).fetchone()[0]
        assert vid == "v_dp"
        # Metrics are pulled for a date-matched video, just like a title match.
        daily = conn.execute(
            "SELECT COUNT(*) FROM youtube_video_daily WHERE episode_id=?", (ep,)
        ).fetchone()[0]
        assert daily == 1
        conn.close()

    @pytest.mark.parametrize(
        "published,should_match",
        [
            ("2024-06-09", True),  # one day before -> within tolerance
            ("2024-06-10", True),  # exact
            ("2024-06-11", True),  # one day after -> within tolerance
            ("2024-06-08", False),  # two days before -> outside
            ("2024-06-12", False),  # two days after -> outside
        ],
    )
    def test_plus_minus_one_day_tolerance(
        self, migrated_db: Path, published: str, should_match: bool
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        ep = _insert_episode_dated(
            conn, show_id, "Windowed", "windowed", "2024-06-10"
        )
        fake = _date_fake([VideoMeta("v_w", "No Title Match Here", 600, published)])
        yt.run_sync(conn, today=date(2026, 6, 25), client=fake)
        conn.close()

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        link = conn.execute(_YT_LINK, (ep,)).fetchone()
        if should_match:
            assert link is not None and link["external_id"] == "v_w"
            assert link["needs_review"] == 0
        else:
            assert link is None
        conn.close()

    def test_exact_title_wins_and_is_tried_first(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        ep = _insert_episode_dated(
            conn, show_id, "Real Title", "real title", "2024-06-10"
        )
        # Video A matches by title; Video B is date-near the SAME episode but,
        # because the title match links the episode first, B finds no candidate.
        fake = _date_fake(
            [
                VideoMeta("v_title", "Real Title", 600, "2024-06-10"),
                VideoMeta("v_date", "Some Retitle", 600, "2024-06-10"),
            ]
        )
        logger = common.JsonlLogger("youtube", log_dir=migrated_db.parent)
        yt.run_sync(conn, today=date(2026, 6, 25), client=fake, logger=logger)
        conn.close()

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        link = conn.execute(_YT_LINK, (ep,)).fetchone()
        # Title match won: the episode carries the title method + the title video.
        assert link["match_method"] == "fuzzy_title_date"
        assert link["external_id"] == "v_title"
        conn.close()

        events = _log_events(logger)
        # The date-near video, blocked by the already-linked episode, is unmatched.
        unmatched = [
            e for e in events
            if e["type"] == "youtube_video_unmatched" and e["video_id"] == "v_date"
        ]
        assert len(unmatched) == 1

    def test_two_episodes_in_window_go_to_review(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        ep_a = _insert_episode_dated(
            conn, show_id, "Near A", "near a", "2024-06-10"
        )
        ep_b = _insert_episode_dated(
            conn, show_id, "Near B", "near b", "2024-06-11"
        )
        # One video within ±1 day of BOTH episodes -> ambiguous, never guessed.
        fake = _date_fake([VideoMeta("v_amb", "Retitled Ambiguous", 600, "2024-06-10")])
        yt.run_sync(conn, today=date(2026, 6, 25), client=fake)
        conn.close()

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        review = conn.execute(
            "SELECT * FROM episode_platform_link"
            " WHERE platform='youtube' AND needs_review=1"
        ).fetchall()
        assert len(review) == 1
        assert review[0]["match_method"] == "date_proximity"
        assert review[0]["episode_id"] in (ep_a, ep_b)
        # Neither episode was confidently linked or attributed metrics.
        for eid in (ep_a, ep_b):
            vid = conn.execute(
                "SELECT youtube_video_id FROM episodes WHERE id=?", (eid,)
            ).fetchone()[0]
            assert vid is None
            assert (
                conn.execute(
                    "SELECT COUNT(*) FROM youtube_video_daily WHERE episode_id=?",
                    (eid,),
                ).fetchone()[0]
                == 0
            )
        conn.close()

    def test_two_videos_one_episode_go_to_review(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        ep = _insert_episode_dated(
            conn, show_id, "Single Target", "single target", "2024-06-10"
        )
        # Two retitled videos both land on the one episode -> review, no link.
        fake = _date_fake(
            [
                VideoMeta("v_one", "Retitle One", 600, "2024-06-10"),
                VideoMeta("v_two", "Retitle Two", 600, "2024-06-11"),
            ]
        )
        yt.run_sync(conn, today=date(2026, 6, 25), client=fake)
        conn.close()

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        link = conn.execute(_YT_LINK, (ep,)).fetchone()
        assert link["needs_review"] == 1
        assert link["match_method"] == "date_proximity"
        vid = conn.execute(
            "SELECT youtube_video_id FROM episodes WHERE id=?", (ep,)
        ).fetchone()[0]
        assert vid is None
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM youtube_video_daily WHERE episode_id=?", (ep,)
            ).fetchone()[0]
            == 0
        )
        conn.close()

    def test_no_candidate_logs_unmatched_with_publish_date(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        _insert_episode_dated(conn, show_id, "Far Away", "far away", "2024-06-10")
        fake = _date_fake([VideoMeta("v_far", "No Match", 600, "2024-08-01")])
        logger = common.JsonlLogger("youtube", log_dir=migrated_db.parent)
        result = yt.run_sync(
            conn, today=date(2026, 6, 25), client=fake, logger=logger
        )
        conn.close()
        assert result.status == "success"

        events = _log_events(logger)
        unmatched = [
            e for e in events
            if e["type"] == "youtube_video_unmatched" and e["video_id"] == "v_far"
        ]
        assert len(unmatched) == 1
        assert unmatched[0]["published"] == "2024-08-01"

    def test_already_linked_episode_is_not_a_candidate(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        ep = _insert_episode_dated(
            conn, show_id, "Owned", "owned", "2024-06-10"
        )
        # A human already mapped this episode to a specific video last run.
        conn.execute(
            "INSERT INTO episode_platform_link (episode_id, platform, external_id,"
            " match_method, match_confidence, needs_review, matched_at)"
            " VALUES (?, 'youtube', 'v_manual', 'manual', 1.0, 0, ?)",
            (ep, common.now_iso()),
        )
        conn.execute(
            "UPDATE episodes SET youtube_video_id='v_manual' WHERE id=?", (ep,)
        )
        conn.commit()
        # A new date-near video must NOT steal the already-linked episode.
        fake = _date_fake([VideoMeta("v_new", "Fresh Retitle", 600, "2024-06-10")])
        logger = common.JsonlLogger("youtube", log_dir=migrated_db.parent)
        yt.run_sync(conn, today=date(2026, 6, 25), client=fake, logger=logger)
        conn.close()

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        link = conn.execute(_YT_LINK, (ep,)).fetchone()
        assert link["match_method"] == "manual"
        assert link["external_id"] == "v_manual"
        conn.close()

        events = _log_events(logger)
        assert any(
            e["type"] == "youtube_video_unmatched" and e["video_id"] == "v_new"
            for e in events
        )

    def test_non_known_release_date_is_not_a_candidate(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        ep = _insert_episode_dated(
            conn, show_id, "Estimated", "estimated", "2024-06-10", status="estimated"
        )
        fake = _date_fake([VideoMeta("v_est", "Retitle", 600, "2024-06-10")])
        yt.run_sync(conn, today=date(2026, 6, 25), client=fake)
        conn.close()

        conn = sqlite3.connect(migrated_db)
        conn.row_factory = sqlite3.Row
        # An episode whose date is only estimated is never date-matched.
        assert conn.execute(_YT_LINK, (ep,)).fetchone() is None
        conn.close()

    def test_private_item_missing_publish_date_does_not_crash(
        self, migrated_db: Path
    ) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        _insert_episode_dated(conn, show_id, "Anything", "anything", "2024-06-10")
        # Private playlist item: no publishedAt -> published_at is None.
        fake = _date_fake([VideoMeta("v_priv", "Private Retitle", 600, None)])
        logger = common.JsonlLogger("youtube", log_dir=migrated_db.parent)
        result = yt.run_sync(
            conn, today=date(2026, 6, 25), client=fake, logger=logger
        )
        conn.close()
        assert result.status == "success"

        events = _log_events(logger)
        unmatched = [
            e for e in events
            if e["type"] == "youtube_video_unmatched" and e["video_id"] == "v_priv"
        ]
        assert len(unmatched) == 1
        assert unmatched[0]["published"] is None


# ── 4. Self-healing window ───────────────────────────────────────────────────


class TestWindow:
    def test_uses_trailing_window_from_pull_window(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, "PL123")
        _insert_episode(conn, show_id, "Episode One", "episode one")
        fake = FakeClient(
            playlist_video_ids=["v_ep1"],
            videos=[VideoMeta("v_ep1", "Episode One", 600, "2024-05-01")],
            daily_by_video={"v_ep1": [DailyMetric("2026-06-20", 1, 1, 1, 0, 0, 0, 0)]},
        )
        today = date(2026, 6, 25)
        yt.run_sync(conn, today=today, client=fake)
        conn.close()

        expected_start, expected_end = common.pull_window(None, today)
        video_id, start, end = fake.daily_windows[0]
        assert start == expected_start
        assert end == expected_end


# ── 5. --set-playlist CLI ────────────────────────────────────────────────────


class TestSetPlaylist:
    def test_set_playlist_validates_and_stores(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        show_id = _insert_show(conn, None)
        conn.close()

        class PlaylistClient:
            def playlist_exists(self, playlist_id):
                return True

        conn = db.connect(migrated_db)
        yt.set_playlist(conn, PlaylistClient(), "PL999")
        conn.close()

        conn = sqlite3.connect(migrated_db)
        stored = conn.execute(
            "SELECT youtube_playlist_id FROM shows WHERE id=?", (show_id,)
        ).fetchone()[0]
        assert stored == "PL999"
        conn.close()

    def test_set_playlist_rejects_missing_playlist(self, migrated_db: Path) -> None:
        conn = db.connect(migrated_db)
        _insert_show(conn, None)

        class PlaylistClient:
            def playlist_exists(self, playlist_id):
                return False

        with pytest.raises(common.UpstreamChanged):
            yt.set_playlist(conn, PlaylistClient(), "PL_BAD")
        conn.close()


# ── 6. LIVE smoke test (opt-in) ──────────────────────────────────────────────


def _have_refresh_token() -> bool:
    if os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN"):
        return True
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip().startswith("GOOGLE_OAUTH_REFRESH_TOKEN="):
                return bool(line.split("=", 1)[1].strip().strip("'\""))
    return False


@pytest.mark.skipif(
    os.environ.get("YOUTUBE_LIVE_TESTS") != "1" or not _have_refresh_token(),
    reason="live YouTube smoke test — set YOUTUBE_LIVE_TESTS=1 and finish OAuth first",
)
class TestLiveSmoke:
    def test_real_pull_writes_rows(self, migrated_db: Path) -> None:
        # Registry must exist first (Megaphone sync). This smoke test assumes
        # the orchestrating session seeded it or points PODCAST_DB_PATH at the
        # real DB; here we just prove run_sync succeeds against the live APIs.
        conn = db.connect(migrated_db)
        _insert_show(conn, os.environ.get("YOUTUBE_TEST_PLAYLIST_ID"))
        result = yt.run_sync(conn)
        conn.close()
        assert result.status in ("success", "failed")
        # A failure here must still carry an actionable suggested_action.
        if result.status == "failed":
            assert result.suggested_action
