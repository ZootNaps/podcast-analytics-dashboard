"""YouTube puller (T2.3): daily video metrics, retention curves, and reach.

This is the YouTube half of the analytics backbone. On every run it:

  1. reads the show's YouTube playlist (shows.youtube_playlist_id) and lists
     its videos (Data API v3, playlistItems.list — 1 unit/page);
  2. fetches each video's title + duration (Data API videos.list, batched 50);
  3. EXCLUDES Shorts (PRD Won't-Have): playlist membership is the primary
     filter, a duration guard (< 120s) is the backstop — each exclusion logged;
  4. maps each remaining video to a registry episode by EXACT normalized-title
     match (pullers/normalize.py — the same rules the registry writes). A
     unique match auto-links (episode_platform_link, match_method
     'fuzzy_title_date', confidence 0.95, needs_review=0) and sets
     episodes.youtube_video_id; an ambiguous match (two episodes share a title,
     or two videos claim one episode) goes to the REVIEW QUEUE (needs_review=1)
     — never guessed. Each STILL-unmatched video then gets a DATE-PROXIMITY
     fallback (match_method 'date_proximity', confidence 0.85): it links to a
     single unlinked known-date episode within ±1 day of the video's publish
     date when that is unambiguous both ways, else review; a video that matches
     nothing (including a private item with no publish date) is logged and
     skipped;
  5. for every confidently-mapped video, pulls per-video DAILY metrics
     (Analytics API reports.query, one query per video) into
     youtube_video_daily and a RETENTION curve (elapsedVideoTimeRatio /
     audienceWatchRatio — EXACTLY one video per query, the API's hard rule)
     into youtube_retention_curve;
  6. picks up REACH reports (impressions + CTR — the ONLY source, via the
     Reporting API's channel_reach_basic_a1 job) into youtube_reach_daily.
     Reach lags ~48h and is treated as non-fatal: a reach hiccup never sinks
     the robust daily/retention data (PRD F6 AC-2 — reach carries its own
     freshness).

Self-healing (solution.md §Implementation Examples): run_sync computes a
TRAILING WINDOW from the last successful sync_runs row via common.pull_window,
so a laptop that slept re-covers the gap on the next wake. All writes happen
inside a no-commit inner function executed through common.run_puller, which
owns the transaction and returns a PullerResult instead of raising — one
source failing never halts the others.

Auth (ADR-7): OAuth 2.0, scope yt-analytics.readonly ONLY, app published to
Production (kills the 7-day token expiry). Secrets live in .env
(GOOGLE_OAUTH_CLIENT_ID / _SECRET / _REFRESH_TOKEN, GOOGLE_API_KEY) and are
never printed. Quota per run is logged and stays far under 10k units/day.

Configure the playlist once (after OAuth):
    uv run python -m pullers.youtube --set-playlist <PLAYLIST_ID>
Run a sync:
    uv run python -m pullers.youtube
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pullers import common, db
from pullers.normalize import normalize_title

SOURCE = "youtube"

# ── Shorts filter (PRD Won't-Have) ───────────────────────────────────────────
# Playlist membership is the primary filter; this duration guard is the backstop
# for a Short that somehow lands in the podcast playlist. A video EXACTLY at the
# cutoff is kept (only strictly-shorter videos are treated as Shorts).
SHORTS_MAX_DURATION_S = 120

# ── Match tuning (mirrors the Spotify matcher's exact rung) ───────────────────
# A unique exact normalized-title match is confident but title-derived (the
# video ID is exact, the EPISODE identity came from a title), so it is recorded
# as match_method 'fuzzy_title_date' at 0.95 — the same rung the registry uses
# for Spotify. Ambiguity is never resolved by guessing.
MATCH_METHOD = "fuzzy_title_date"
MATCH_CONFIDENCE = 0.95

# ── Date-proximity fallback (approved 2026-07-02; validated on live data) ─────
# When a video has NO exact-title match (YouTube retitles episodes, so most do
# not), fall back to the video's PUBLISH DATE: link it to a single registry
# episode whose KNOWN release date is within ±1 day — but only when that
# resolves uniquely both ways (exactly one candidate episode, and no other
# still-unmatched video claims that same episode). It is a weaker signal than an
# exact title, so it records a distinct method at a lower confidence; anything
# ambiguous goes to the review queue, never a guess. Exact-title matches always
# win: this only ever sees videos that title-matching left unmatched, and its
# candidate pool excludes every episode already linked above.
DATE_MATCH_METHOD = "date_proximity"
DATE_MATCH_CONFIDENCE = 0.85
DATE_PROXIMITY_DAYS = 1

# ── API endpoints ─────────────────────────────────────────────────────────────
DATA_API_BASE = "https://www.googleapis.com/youtube/v3"
ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"
REPORTING_BASE = "https://youtubereporting.googleapis.com/v1"
SCOPES = ["https://www.googleapis.com/auth/yt-analytics.readonly"]
REACH_REPORT_TYPE = "channel_reach_basic_a1"

# Data API videos.list accepts up to 50 ids per call.
VIDEOS_BATCH_SIZE = 50
DATA_PAGE_SIZE = 50
MAX_RETRIES = 3
REQUEST_TIMEOUT_S = 30.0
# Polite spacing between requests (Analytics/Data quotas are unit-based, not
# rate-based, but a tiny pause avoids hammering during the per-video loop).
MIN_REQUEST_INTERVAL_S = 0.0

# The daily metrics we request, in the Analytics API's metric names. Mapping is
# done by column-header NAME (never position), so this order is not load-bearing.
DAILY_METRICS = [
    "views",
    "estimatedMinutesWatched",
    "averageViewDuration",
    "likes",
    "comments",
    "shares",
    "subscribersGained",
]

# Reach report CSV columns. The Reporting API's channel_reach_basic_a1 schema is
# verified against a LIVE report during the T2.2 smoke run — until then these
# names are our best-documented guess and _reach_rows_from_csv fails loudly
# (UpstreamChanged) if a required column is absent, so a schema surprise is
# visible rather than silent.
REACH_DATE_COLUMN = "date"
REACH_VIDEO_COLUMN = "video_id"
REACH_IMPRESSIONS_COLUMN = "impressions"
REACH_CTR_COLUMNS = ("impressions_click_through_rate", "impressions_ctr")


# ── Suggested-action strings (shown verbatim in the health UI) ───────────────

_SET_PLAYLIST_ACTION = (
    "Set the show's YouTube playlist ID: "
    "uv run python -m pullers.youtube --set-playlist <PLAYLIST_ID>"
)
_REAUTH_ACTION = (
    "YouTube rejected our credentials. Re-authorize the OAuth app: "
    "uv run python scripts/youtube_auth.py authorize"
)
_NETWORK_ACTION = (
    "A temporary network problem stopped the YouTube sync. Check the internet "
    "connection and re-run: npm run sync"
)
_UPSTREAM_ACTION = (
    "The YouTube API answered in an unexpected shape — it may have changed. "
    "Compare the error above with docs/research/platform-data-access.md, then "
    "hand it to Claude Code."
)


# ── Pure helpers ──────────────────────────────────────────────────────────────

_ISO_DURATION = re.compile(
    r"^P(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def parse_iso8601_duration(text: str) -> int:
    """Seconds from an ISO-8601 duration like 'PT1H2M3S' (YouTube video length).

    Raises ParseFailure on anything it cannot read, so a malformed value is a
    loud, recoverable error rather than a silently-zero duration that would
    mis-classify a full episode as a Short.
    """
    match = _ISO_DURATION.match(text.strip()) if isinstance(text, str) else None
    if match is None or text.strip() in ("P", "PT", ""):
        raise common.ParseFailure(
            f"Could not read the YouTube video duration {text!r} as an ISO-8601 "
            "duration (expected e.g. 'PT12M30S'). The Data API may have changed "
            "its contentDetails.duration format.",
            suggested_action=_UPSTREAM_ACTION,
        )
    parts = match.groupdict()
    days = int(parts["days"] or 0)
    hours = int(parts["hours"] or 0)
    minutes = int(parts["minutes"] or 0)
    seconds = int(parts["seconds"] or 0)
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def is_short(duration_s: int) -> bool:
    """True when a video is short enough to be treated as a YouTube Short."""
    return duration_s < SHORTS_MAX_DURATION_S


def _publish_date(published_at: str | None) -> str | None:
    """Just the ISO date from a Data API publishedAt timestamp."""
    if not published_at or len(published_at) < 10:
        return None
    return published_at[:10]


def index_columns(column_headers: list[dict[str, Any]]) -> dict[str, int]:
    """{header name -> column index} for an Analytics reports.query response."""
    return {header["name"]: i for i, header in enumerate(column_headers)}


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def daily_from_row(
    column_headers: list[dict[str, Any]], row: list[Any]
) -> DailyMetric:
    """One Analytics day-row -> a DailyMetric (mapped by header name)."""
    idx = index_columns(column_headers)

    def col(name: str) -> Any:
        return row[idx[name]] if name in idx else None

    return DailyMetric(
        metric_date=str(col("day")),
        views=_to_int(col("views")),
        estimated_minutes_watched=_to_int(col("estimatedMinutesWatched")),
        average_view_duration_s=_to_int(col("averageViewDuration")),
        likes=_to_int(col("likes")),
        comments=_to_int(col("comments")),
        shares=_to_int(col("shares")),
        subscribers_gained=_to_int(col("subscribersGained")),
    )


def retention_from_row(
    column_headers: list[dict[str, Any]], row: list[Any]
) -> RetentionPoint:
    """One Analytics retention-row -> a RetentionPoint (mapped by header name)."""
    idx = index_columns(column_headers)
    return RetentionPoint(
        elapsed_ratio=float(row[idx["elapsedVideoTimeRatio"]]),
        audience_watch_ratio=float(row[idx["audienceWatchRatio"]]),
    )


# ── Domain data types ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class VideoMeta:
    video_id: str
    title: str
    duration_s: int
    published_at: str | None  # ISO date (YYYY-MM-DD) or None


@dataclass(frozen=True)
class DailyMetric:
    metric_date: str
    views: int | None
    estimated_minutes_watched: int | None
    average_view_duration_s: int | None
    likes: int | None
    comments: int | None
    shares: int | None
    subscribers_gained: int | None


@dataclass(frozen=True)
class RetentionPoint:
    elapsed_ratio: float
    audience_watch_ratio: float


@dataclass(frozen=True)
class ReachRow:
    video_id: str
    metric_date: str
    impressions: int | None
    impressions_ctr: float | None


# ── HTTP transport ────────────────────────────────────────────────────────────


@dataclass
class ApiResponse:
    status: int
    headers: dict[str, str]
    body: bytes


# transport(method, url, headers, body, timeout) -> ApiResponse.
# Connection-level problems raise OSError (urllib.error.URLError is one) and are
# retried as transient.
Transport = Callable[[str, str, dict[str, str], bytes | None, float], ApiResponse]


def _urllib_transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float
) -> ApiResponse:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return ApiResponse(
                status=response.status,
                headers={k.lower(): v for k, v in response.headers.items()},
                body=response.read(),
            )
    except urllib.error.HTTPError as error:
        header_items = error.headers.items() if error.headers else []
        return ApiResponse(
            status=error.code,
            headers={k.lower(): v for k, v in header_items},
            body=error.read(),
        )


@dataclass
class YouTubeClient:
    """Typed client for the three YouTube APIs the puller uses.

    transport/token_provider/sleep are injectable so tests run fully offline
    and never mint a real OAuth token. `units` accumulates the quota cost of
    every Data/Analytics/Reporting call for per-run logging.
    """

    api_key: str | None = None
    token_provider: Callable[[], str] | None = None
    transport: Transport = field(default=_urllib_transport)
    sleep: Callable[[float], None] = time.sleep
    min_interval: float = MIN_REQUEST_INTERVAL_S
    max_retries: int = MAX_RETRIES
    units: int = field(default=0, init=False)
    _made_request: bool = field(default=False, init=False, repr=False)

    # -- low-level request with retries + typed-error classification ----------

    def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        body: bytes | None = None,
    ) -> ApiResponse:
        response: ApiResponse | None = None
        last_network_problem: str | None = None
        for attempt in range(self.max_retries + 1):
            if attempt > 0:
                self.sleep(2**attempt)
            self._throttle()
            try:
                response = self.transport(
                    method, url, headers, body, REQUEST_TIMEOUT_S
                )
            except OSError as error:  # DNS/refused/timeout — transient
                last_network_problem = str(error)
                response = None
                continue
            if response.status < 500:
                break

        if response is None:
            raise common.NetworkTransient(
                f"Could not reach {url} after {self.max_retries + 1} attempts. "
                f"Last problem: {last_network_problem}",
                suggested_action=_NETWORK_ACTION,
            )
        if response.status in (401, 403):
            raise common.AuthExpired(
                f"YouTube returned HTTP {response.status} (not authorized) for "
                f"{url}. Body: {response.body[:300]!r}",
                suggested_action=_REAUTH_ACTION,
            )
        if response.status >= 500:
            raise common.NetworkTransient(
                f"YouTube kept returning server errors (last HTTP "
                f"{response.status}) for {url} after {self.max_retries + 1} tries.",
                suggested_action=_NETWORK_ACTION,
            )
        if response.status >= 400:
            raise common.UpstreamChanged(
                f"YouTube returned HTTP {response.status} for {url}. "
                f"Body: {response.body[:300]!r}",
                suggested_action=_UPSTREAM_ACTION,
            )
        return response

    def _throttle(self) -> None:
        if self._made_request and self.min_interval > 0:
            self.sleep(self.min_interval)
        self._made_request = True

    def _bearer_headers(self) -> dict[str, str]:
        if self.token_provider is None:
            raise common.AuthExpired(
                "No YouTube OAuth token available. Finish the one-time OAuth "
                "walkthrough first.",
                suggested_action=_REAUTH_ACTION,
            )
        return {
            "Authorization": f"Bearer {self.token_provider()}",
            "Accept": "application/json",
        }

    def _get_json(self, url: str, *, headers: dict[str, str]) -> Any:
        response = self._request("GET", url, headers=headers)
        try:
            return json.loads(response.body)
        except json.JSONDecodeError as error:
            raise common.UpstreamChanged(
                f"YouTube returned something that is not JSON for {url} "
                f"(parse error: {error}). First bytes: {response.body[:200]!r}",
                suggested_action=_UPSTREAM_ACTION,
            ) from error

    # -- Data API v3 -----------------------------------------------------------

    def _data_url(self, path: str, params: dict[str, Any]) -> str:
        params = {**params, "key": self.api_key or ""}
        return f"{DATA_API_BASE}{path}?" + urllib.parse.urlencode(params)

    def list_playlist_video_ids(self, playlist_id: str) -> list[str]:
        """Every video ID on the playlist (playlistItems.list, 1 unit/page)."""
        ids: list[str] = []
        page_token: str | None = None
        while True:
            params: dict[str, Any] = {
                "part": "contentDetails",
                "playlistId": playlist_id,
                "maxResults": DATA_PAGE_SIZE,
            }
            if page_token:
                params["pageToken"] = page_token
            url = self._data_url("/playlistItems", params)
            data = self._get_json(url, headers={"Accept": "application/json"})
            self.units += 1
            for item in data.get("items", []):
                video_id = item.get("contentDetails", {}).get("videoId")
                if video_id:
                    ids.append(video_id)
            page_token = data.get("nextPageToken")
            if not page_token:
                break
        return ids

    def list_videos(self, video_ids: list[str]) -> list[VideoMeta]:
        """Title + duration + publish date for each video (videos.list, 50/call)."""
        metas: list[VideoMeta] = []
        for start in range(0, len(video_ids), VIDEOS_BATCH_SIZE):
            batch = video_ids[start : start + VIDEOS_BATCH_SIZE]
            url = self._data_url(
                "/videos",
                {"part": "snippet,contentDetails", "id": ",".join(batch)},
            )
            data = self._get_json(url, headers={"Accept": "application/json"})
            self.units += 1
            for item in data.get("items", []):
                snippet = item.get("snippet", {})
                content = item.get("contentDetails", {})
                metas.append(
                    VideoMeta(
                        video_id=item["id"],
                        title=snippet.get("title", ""),
                        duration_s=parse_iso8601_duration(content.get("duration", "")),
                        published_at=_publish_date(snippet.get("publishedAt")),
                    )
                )
        return metas

    def playlist_exists(self, playlist_id: str) -> bool:
        """True when the Data API knows this playlist (validates --set-playlist)."""
        url = self._data_url("/playlists", {"part": "id", "id": playlist_id})
        data = self._get_json(url, headers={"Accept": "application/json"})
        self.units += 1
        return bool(data.get("items"))

    # -- Analytics API v2 ------------------------------------------------------

    def _analytics_query(
        self, *, metrics: str, dimensions: str, video_id: str, start: date, end: date
    ) -> tuple[list[dict[str, Any]], list[list[Any]]]:
        params = {
            "ids": "channel==MINE",
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "metrics": metrics,
            "dimensions": dimensions,
            "filters": f"video=={video_id}",
        }
        url = f"{ANALYTICS_URL}?" + urllib.parse.urlencode(params, safe="=,")
        data = self._get_json(url, headers=self._bearer_headers())
        self.units += 1
        return data.get("columnHeaders", []), data.get("rows", []) or []

    def query_video_daily(
        self, video_id: str, start: date, end: date
    ) -> list[DailyMetric]:
        headers, rows = self._analytics_query(
            metrics=",".join(DAILY_METRICS),
            dimensions="day",
            video_id=video_id,
            start=start,
            end=end,
        )
        return [daily_from_row(headers, row) for row in rows]

    def query_retention(
        self, video_id: str, start: date, end: date
    ) -> list[RetentionPoint]:
        # EXACTLY one video per query — the API's hard rule for the retention
        # dimension (solution.md Implementation Gotchas). We never batch here.
        headers, rows = self._analytics_query(
            metrics="audienceWatchRatio",
            dimensions="elapsedVideoTimeRatio",
            video_id=video_id,
            start=start,
            end=end,
        )
        return [retention_from_row(headers, row) for row in rows]

    # -- Reporting API (reach: impressions + CTR) ------------------------------

    def ensure_reach_job(self) -> str:
        """Return the reach reporting job id, creating it once if absent.

        Idempotent: lists existing jobs first and reuses a channel_reach_basic_a1
        job rather than creating a duplicate every run.
        """
        data = self._get_json(f"{REPORTING_BASE}/jobs", headers=self._bearer_headers())
        self.units += 1
        for job in data.get("jobs", []):
            if job.get("reportTypeId") == REACH_REPORT_TYPE:
                return job["id"]
        # No job yet — create one.
        body = json.dumps(
            {"reportTypeId": REACH_REPORT_TYPE, "name": "podcast-dashboard reach"}
        ).encode()
        headers = {**self._bearer_headers(), "Content-Type": "application/json"}
        response = self._request(
            "POST", f"{REPORTING_BASE}/jobs", headers=headers, body=body
        )
        self.units += 1
        try:
            created = json.loads(response.body)
        except json.JSONDecodeError as error:
            raise common.UpstreamChanged(
                "The Reporting API did not return a job object when creating the "
                f"reach job. First bytes: {response.body[:200]!r}",
                suggested_action=_UPSTREAM_ACTION,
            ) from error
        job_id = created.get("id")
        if not job_id:
            raise common.UpstreamChanged(
                "The Reporting API create-job response has no 'id'. "
                f"Response: {str(created)[:200]}",
                suggested_action=_UPSTREAM_ACTION,
            )
        return job_id

    def fetch_reach_rows(
        self, job_id: str, *, created_after: str | None = None
    ) -> list[ReachRow]:
        """Download the newest available reach report(s) and parse to rows.

        ~48h lag is normal; when no report is available yet this returns [].
        """
        params = {}
        if created_after:
            params["createdAfter"] = created_after
        url = f"{REPORTING_BASE}/jobs/{job_id}/reports"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = self._get_json(url, headers=self._bearer_headers())
        self.units += 1
        reports = data.get("reports", []) or []
        if not reports:
            return []
        # Newest report by createTime wins (it supersedes older windows).
        newest = max(reports, key=lambda r: r.get("createTime", ""))
        download_url = newest.get("downloadUrl")
        if not download_url:
            return []
        response = self._request("GET", download_url, headers=self._bearer_headers())
        self.units += 1
        csv_text = response.body.decode("utf-8", errors="replace")
        return _reach_rows_from_csv(csv_text)


def _reach_rows_from_csv(csv_text: str) -> list[ReachRow]:
    """Parse a reach report CSV into ReachRows (fails loudly on a schema shift)."""
    import csv
    import io

    reader = csv.DictReader(io.StringIO(csv_text))
    fieldnames = reader.fieldnames or []
    for required in (REACH_DATE_COLUMN, REACH_VIDEO_COLUMN, REACH_IMPRESSIONS_COLUMN):
        if required not in fieldnames:
            raise common.UpstreamChanged(
                f"The reach report CSV is missing the {required!r} column "
                f"(saw: {fieldnames}). The channel_reach_basic_a1 report schema "
                "may have changed — verify column names against a live report.",
                suggested_action=_UPSTREAM_ACTION,
            )
    ctr_column = next((c for c in REACH_CTR_COLUMNS if c in fieldnames), None)

    rows: list[ReachRow] = []
    for record in reader:
        raw_date = (record.get(REACH_DATE_COLUMN) or "").strip()
        # Reporting API dates are YYYYMMDD; normalize to ISO YYYY-MM-DD.
        metric_date = (
            f"{raw_date[0:4]}-{raw_date[4:6]}-{raw_date[6:8]}"
            if len(raw_date) == 8 and raw_date.isdigit()
            else raw_date
        )
        rows.append(
            ReachRow(
                video_id=(record.get(REACH_VIDEO_COLUMN) or "").strip(),
                metric_date=metric_date,
                impressions=_to_int(record.get(REACH_IMPRESSIONS_COLUMN)),
                impressions_ctr=(
                    _to_float(record.get(ctr_column)) if ctr_column else None
                ),
            )
        )
    return rows


# ── The sync (all writes are no-commit; run_puller owns the transaction) ─────


def _last_success_date(conn: sqlite3.Connection, source: str) -> date | None:
    """Date of the most recent successful sync for this source, or None."""
    row = conn.execute(
        "SELECT started_at FROM sync_runs"
        " WHERE source = ? AND status = 'success'"
        " ORDER BY id DESC LIMIT 1",
        (source,),
    ).fetchone()
    if row is None or not row[0]:
        return None
    try:
        return date.fromisoformat(str(row[0])[:10])
    except ValueError:
        return None


def _get_playlist(conn: sqlite3.Connection) -> tuple[int, str]:
    """(show_id, playlist_id); fails loudly if the playlist is not configured."""
    row = conn.execute(
        "SELECT id, youtube_playlist_id FROM shows ORDER BY id LIMIT 1"
    ).fetchone()
    if row is None:
        raise common.UpstreamChanged(
            "No show exists in the registry yet, so there is no YouTube playlist "
            "to pull. Build the registry first: uv run python -m pullers.megaphone_api",
            suggested_action=_SET_PLAYLIST_ACTION,
        )
    show_id, playlist_id = row[0], row[1]
    if not playlist_id:
        raise common.UpstreamChanged(
            "YouTube playlist not configured for the show — the puller does not "
            "know which playlist holds the episode videos.",
            suggested_action=_SET_PLAYLIST_ACTION,
        )
    return int(show_id), str(playlist_id)


def _title_to_episode_ids(conn: sqlite3.Connection) -> dict[str, list[int]]:
    """{normalized_title -> [episode id, ...]} for exact-match mapping."""
    mapping: dict[str, list[int]] = {}
    for episode_id, normalized in conn.execute(
        "SELECT id, normalized_title FROM episodes"
    ):
        mapping.setdefault(normalized, []).append(episode_id)
    # Deterministic candidate order (lowest id first) for stable review proposals.
    for ids in mapping.values():
        ids.sort()
    return mapping


def _date_proximity_candidates(conn: sqlite3.Connection) -> list[tuple[int, date]]:
    """(episode_id, release_date) for episodes the date fallback may claim.

    Only episodes with a KNOWN release date that are NOT already linked to a
    YouTube video qualify — the ``youtube_video_id IS NULL`` guard plus the
    ``NOT IN`` link exclusion together drop every episode title-matching (or a
    manual/review decision) already touched this run or in a prior one, so the
    fallback can never overwrite a stronger link. Ordered by id for stable,
    deterministic review proposals; a malformed release_date is skipped rather
    than crashing the whole sync.
    """
    candidates: list[tuple[int, date]] = []
    for episode_id, release_date in conn.execute(
        "SELECT id, release_date FROM episodes"
        " WHERE release_date_status = 'known'"
        "   AND release_date IS NOT NULL"
        "   AND youtube_video_id IS NULL"
        "   AND id NOT IN ("
        "     SELECT episode_id FROM episode_platform_link WHERE platform = 'youtube'"
        "   )"
        " ORDER BY id"
    ):
        try:
            parsed = date.fromisoformat(str(release_date)[:10])
        except (ValueError, TypeError):
            continue
        candidates.append((int(episode_id), parsed))
    return candidates


def _manual_youtube_links(conn: sqlite3.Connection) -> dict[int, str | None]:
    """{episode_id -> external_id} for episodes with a MANUAL youtube link.

    Manual decisions are authoritative: the puller never rewrites them, but it
    still pulls metrics for the video a human mapped.
    """
    return {
        row[0]: row[1]
        for row in conn.execute(
            "SELECT episode_id, external_id FROM episode_platform_link"
            " WHERE platform = 'youtube' AND match_method = 'manual'"
        )
    }


def _upsert_youtube_link(
    conn: sqlite3.Connection,
    episode_id: int,
    external_id: str | None,
    needs_review: int,
    matched_at: str,
    *,
    match_method: str = MATCH_METHOD,
    match_confidence: float = MATCH_CONFIDENCE,
) -> None:
    conn.execute(
        "INSERT INTO episode_platform_link"
        " (episode_id, platform, external_id, match_method, match_confidence,"
        "  needs_review, matched_at)"
        " VALUES (?, 'youtube', ?, ?, ?, ?, ?)"
        " ON CONFLICT(episode_id, platform) DO UPDATE SET"
        "  external_id = excluded.external_id,"
        "  match_method = excluded.match_method,"
        "  match_confidence = excluded.match_confidence,"
        "  needs_review = excluded.needs_review,"
        "  matched_at = excluded.matched_at",
        (
            episode_id,
            external_id,
            match_method,
            match_confidence,
            needs_review,
            matched_at,
        ),
    )


def _log(logger: common.JsonlLogger | None, event: str, **fields: Any) -> None:
    if logger is not None:
        logger.log(event, **fields)


def _perform_sync(
    conn: sqlite3.Connection,
    client: Any,
    start: date,
    end: date,
    logger: common.JsonlLogger | None,
) -> int:
    """The no-commit body: fetch, map, and upsert. Returns metric rows written."""
    show_id, playlist_id = _get_playlist(conn)

    batch_id = conn.execute(
        "INSERT INTO ingestion_batches (source, method, started_at, notes)"
        " VALUES ('youtube', 'api', ?, ?)",
        (common.now_iso(), f"YouTube sync {start}..{end} (playlist {playlist_id})"),
    ).lastrowid

    # 1. Enumerate playlist videos and their metadata.
    video_ids = client.list_playlist_video_ids(playlist_id)
    videos = client.list_videos(video_ids)

    # 2. Shorts filter (duration backstop; membership is the primary filter).
    full_length: list[VideoMeta] = []
    for video in videos:
        if is_short(video.duration_s):
            _log(
                logger,
                "youtube_short_excluded",
                video_id=video.video_id,
                title=video.title,
                duration_s=video.duration_s,
            )
            continue
        full_length.append(video)

    # 3. Map videos to episodes by exact normalized title.
    title_map = _title_to_episode_ids(conn)
    manual = _manual_youtube_links(conn)
    matched_at = common.now_iso()

    # episode_id -> list of videos claiming it (to catch two-videos-one-episode).
    claims: dict[int, list[VideoMeta]] = {}
    # Videos with no exact-title match — handed to the date-proximity fallback
    # (step 4b) after title matching finishes, so titles always win first.
    title_unmatched: list[VideoMeta] = []
    for video in full_length:
        candidates = title_map.get(normalize_title(video.title), [])
        if not candidates:
            title_unmatched.append(video)
            continue
        if len(candidates) > 1:
            # Ambiguous: several episodes share this title -> review, never guess.
            proposal = candidates[0]
            if proposal in manual:
                _log(logger, "youtube_skip_manual", episode_id=proposal)
                continue
            _upsert_youtube_link(conn, proposal, video.video_id, 1, matched_at)
            _log(
                logger,
                "youtube_ambiguous_review",
                video_id=video.video_id,
                title=video.title,
                candidate_episode_ids=candidates,
            )
            continue
        claims.setdefault(candidates[0], []).append(video)

    # 4. Resolve claims; build the confidently-mapped (episode_id, video) set.
    mapped: list[tuple[int, str, str | None]] = []  # (episode_id, video_id, pub_date)

    # Manual links are authoritative: pull their metrics, never rewrite them.
    for episode_id, external_id in manual.items():
        if external_id:
            mapped.append((episode_id, external_id, None))

    for episode_id, claimants in claims.items():
        if episode_id in manual:
            _log(logger, "youtube_skip_manual", episode_id=episode_id)
            continue
        if len(claimants) > 1:
            # Two videos want the same episode -> review, don't attribute either.
            _upsert_youtube_link(
                conn, episode_id, claimants[0].video_id, 1, matched_at
            )
            _log(
                logger,
                "youtube_conflict_review",
                episode_id=episode_id,
                video_ids=[v.video_id for v in claimants],
            )
            continue
        video = claimants[0]
        _upsert_youtube_link(conn, episode_id, video.video_id, 0, matched_at)
        conn.execute(
            "UPDATE episodes SET youtube_video_id = ? WHERE id = ?",
            (video.video_id, episode_id),
        )
        mapped.append((episode_id, video.video_id, video.published_at))

    # 4b. Date-proximity fallback for videos title matching left unmatched. The
    #     candidate pool is loaded AFTER step 4, so every episode a title/manual
    #     match already linked (youtube_video_id set) or queued for review (a
    #     link row) is excluded — titles keep precedence and no link is ever
    #     overwritten. Ambiguity (several candidate episodes, or two videos on
    #     one episode) goes to review exactly like the title path; a video with
    #     no publish date (private item) falls through to the unmatched log.
    date_candidates = _date_proximity_candidates(conn)
    candidate_date = dict(date_candidates)
    date_claims: dict[int, list[VideoMeta]] = {}
    for video in title_unmatched:
        if video.published_at is None:
            _log(
                logger,
                "youtube_video_unmatched",
                video_id=video.video_id,
                title=video.title,
                published=None,
            )
            continue
        video_date = date.fromisoformat(video.published_at)
        near = sorted(
            episode_id
            for episode_id, release_date in date_candidates
            if abs((release_date - video_date).days) <= DATE_PROXIMITY_DAYS
        )
        if not near:
            _log(
                logger,
                "youtube_video_unmatched",
                video_id=video.video_id,
                title=video.title,
                published=video.published_at,
            )
            continue
        if len(near) > 1:
            # Several episodes fall inside the window -> review, never guess.
            _upsert_youtube_link(
                conn,
                near[0],
                video.video_id,
                1,
                matched_at,
                match_method=DATE_MATCH_METHOD,
                match_confidence=DATE_MATCH_CONFIDENCE,
            )
            _log(
                logger,
                "youtube_date_ambiguous_review",
                video_id=video.video_id,
                title=video.title,
                video_published=video.published_at,
                candidate_episode_ids=near,
            )
            continue
        date_claims.setdefault(near[0], []).append(video)

    for episode_id, claimants in date_claims.items():
        if len(claimants) > 1:
            # Two+ videos land on one episode -> review, don't attribute either.
            _upsert_youtube_link(
                conn,
                episode_id,
                claimants[0].video_id,
                1,
                matched_at,
                match_method=DATE_MATCH_METHOD,
                match_confidence=DATE_MATCH_CONFIDENCE,
            )
            _log(
                logger,
                "youtube_date_conflict_review",
                episode_id=episode_id,
                video_ids=[v.video_id for v in claimants],
            )
            continue
        video = claimants[0]
        _upsert_youtube_link(
            conn,
            episode_id,
            video.video_id,
            0,
            matched_at,
            match_method=DATE_MATCH_METHOD,
            match_confidence=DATE_MATCH_CONFIDENCE,
        )
        conn.execute(
            "UPDATE episodes SET youtube_video_id = ? WHERE id = ?",
            (video.video_id, episode_id),
        )
        mapped.append((episode_id, video.video_id, video.published_at))
        _log(
            logger,
            "youtube_video_date_matched",
            video_id=video.video_id,
            episode_id=episode_id,
            video_published=video.published_at,
            release_date=candidate_date[episode_id].isoformat(),
        )

    # 5. Per-video daily metrics + retention (one query each; retention is
    #    strictly one-video-per-query, the API's hard rule).
    daily_rows: list[dict[str, Any]] = []
    retention_rows: list[dict[str, Any]] = []
    fetched_at = common.now_iso()
    retention_floor = date(2015, 1, 1)  # older than the show's earliest content
    for episode_id, video_id, published_at in mapped:
        for metric in client.query_video_daily(video_id, start, end):
            daily_rows.append(
                {
                    "episode_id": episode_id,
                    "metric_date": metric.metric_date,
                    "views": metric.views,
                    "estimated_minutes_watched": metric.estimated_minutes_watched,
                    "average_view_duration_s": metric.average_view_duration_s,
                    "likes": metric.likes,
                    "comments": metric.comments,
                    "shares": metric.shares,
                    "subscribers_gained": metric.subscribers_gained,
                    "ingestion_batch_id": batch_id,
                }
            )
        ret_start = (
            date.fromisoformat(published_at) if published_at else retention_floor
        )
        for point in client.query_retention(video_id, ret_start, end):
            retention_rows.append(
                {
                    "episode_id": episode_id,
                    "elapsed_ratio": point.elapsed_ratio,
                    "audience_watch_ratio": point.audience_watch_ratio,
                    "fetched_at": fetched_at,
                }
            )

    db.upsert(conn, "youtube_video_daily", daily_rows, ["episode_id", "metric_date"])
    db.upsert(
        conn, "youtube_retention_curve", retention_rows, ["episode_id", "elapsed_ratio"]
    )

    # 6. Reach (impressions/CTR) — NON-FATAL: a reach hiccup never sinks the
    #    robust daily/retention data (PRD F6 AC-2, reach carries its own lag).
    video_to_episode = {video_id: eid for eid, video_id, _ in mapped}
    reach_rows: list[dict[str, Any]] = []
    try:
        job_id = client.ensure_reach_job()
        for reach in client.fetch_reach_rows(job_id):
            episode_id = video_to_episode.get(reach.video_id)
            if episode_id is None:
                continue  # a video we did not confidently map — skip
            reach_rows.append(
                {
                    "episode_id": episode_id,
                    "metric_date": reach.metric_date,
                    "impressions": reach.impressions,
                    "impressions_ctr": reach.impressions_ctr,
                    "ingestion_batch_id": batch_id,
                }
            )
    except Exception as error:  # noqa: BLE001 - reach is deliberately non-fatal
        _log(logger, "youtube_reach_failed", error=str(error))
        reach_rows = []

    db.upsert(conn, "youtube_reach_daily", reach_rows, ["episode_id", "metric_date"])

    rows_written = len(daily_rows) + len(retention_rows) + len(reach_rows)
    conn.execute(
        "UPDATE ingestion_batches SET row_count = ? WHERE id = ?",
        (rows_written, batch_id),
    )
    _log(
        logger,
        "youtube_quota",
        units=getattr(client, "units", None),
        mapped_videos=len(mapped),
        daily_rows=len(daily_rows),
        retention_rows=len(retention_rows),
        reach_rows=len(reach_rows),
    )
    return rows_written


def run_sync(
    conn: sqlite3.Connection,
    *,
    today: date | None = None,
    logger: common.JsonlLogger | None = None,
    client: Any | None = None,
) -> common.PullerResult:
    """Run one YouTube sync with the shared self-healing + failure-isolation
    contract. `client` is injectable for tests; production builds it from .env.
    """
    today = today or date.today()
    last_success = _last_success_date(conn, SOURCE)
    start, end = common.pull_window(last_success, today)

    def fn() -> int:
        active_client = client if client is not None else build_client_from_env()
        return _perform_sync(conn, active_client, start, end, logger)

    return common.run_puller(conn, SOURCE, fn, logger=logger)


def set_playlist(conn: sqlite3.Connection, client: Any, playlist_id: str) -> None:
    """Validate a playlist exists via the Data API, then store it on the show."""
    if not client.playlist_exists(playlist_id):
        raise common.UpstreamChanged(
            f"YouTube does not recognize playlist {playlist_id!r} (the Data API "
            "returned no such playlist). Double-check the ID from the playlist "
            "URL (the part after 'list=').",
            suggested_action=_SET_PLAYLIST_ACTION,
        )
    row = conn.execute("SELECT id FROM shows ORDER BY id LIMIT 1").fetchone()
    if row is None:
        raise common.UpstreamChanged(
            "No show exists yet to attach the playlist to. Build the registry "
            "first: uv run python -m pullers.megaphone_api",
            suggested_action=_SET_PLAYLIST_ACTION,
        )
    conn.execute(
        "UPDATE shows SET youtube_playlist_id = ? WHERE id = ?", (playlist_id, row[0])
    )
    conn.commit()


# ── Credentials / client from .env ────────────────────────────────────────────


def _read_env() -> dict[str, str]:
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


def _env_value(env: dict[str, str], key: str) -> str | None:
    import os

    return os.environ.get(key) or env.get(key) or None


def build_client_from_env() -> YouTubeClient:
    """Build a live YouTubeClient from .env. Never prints any secret value."""
    env = _read_env()
    api_key = _env_value(env, "GOOGLE_API_KEY")
    client_id = _env_value(env, "GOOGLE_OAUTH_CLIENT_ID")
    client_secret = _env_value(env, "GOOGLE_OAUTH_CLIENT_SECRET")
    refresh_token = _env_value(env, "GOOGLE_OAUTH_REFRESH_TOKEN")

    if not (client_id and client_secret and refresh_token):
        raise common.AuthExpired(
            "YouTube OAuth is not set up yet (missing GOOGLE_OAUTH_CLIENT_ID / "
            "GOOGLE_OAUTH_CLIENT_SECRET / GOOGLE_OAUTH_REFRESH_TOKEN in .env).",
            suggested_action=_REAUTH_ACTION,
        )
    if not api_key:
        raise common.AuthExpired(
            "GOOGLE_API_KEY is missing from .env — the YouTube Data API (playlist "
            "listing + durations) needs it.",
            suggested_action=(
                "Add GOOGLE_API_KEY=<key> to .env (YouTube Data API v3 key from "
                "the Google Cloud console)."
            ),
        )

    def token_provider() -> str:
        import google.auth.transport.requests
        from google.oauth2.credentials import Credentials

        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
            scopes=SCOPES,
        )
        creds.refresh(google.auth.transport.requests.Request())
        return creds.token

    return YouTubeClient(api_key=api_key, token_provider=token_provider)


# ── CLI ────────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="YouTube puller: daily metrics, retention, and reach."
    )
    parser.add_argument(
        "--set-playlist",
        metavar="PLAYLIST_ID",
        help="Validate and store the show's YouTube playlist ID, then exit.",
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

    try:
        if args.set_playlist:
            try:
                client = build_client_from_env()
                set_playlist(conn, client, args.set_playlist)
            except common.PullerError as error:
                sys.stderr.write(
                    f"Could not set the playlist ({error.error_type}): {error}\n"
                    f"Suggested fix: {error.suggested_action}\n"
                )
                return 1
            print(f"YouTube playlist set to {args.set_playlist}.")
            return 0

        logger = common.JsonlLogger("youtube")
        result = run_sync(conn, logger=logger)
    finally:
        conn.close()

    if result.status == "success":
        print(
            f"YouTube sync OK: {result.rows_written} metric rows written "
            f"(sync run #{result.sync_run_id}). Log: {logger.path}"
        )
        return 0
    sys.stderr.write(
        f"YouTube sync FAILED ({result.error_type}): {result.error_message}\n"
        f"Suggested fix: {result.suggested_action}\n"
        "(Recorded in sync_runs for the health page.)\n"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
