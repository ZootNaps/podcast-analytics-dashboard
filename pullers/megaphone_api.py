"""Megaphone REST registry sync: shows + episodes metadata into SQLite (T2.4).

This puller populates the episode REGISTRY — the spine every other data
source (Spotify, YouTube, Megaphone exports) joins onto. It does NOT pull
download numbers: Megaphone analytics are not in the REST API (they arrive
via dashboard exports, T1.4/megaphone_export.py).

It is a backbone puller on the SHARED CONTRACT (pullers/common.py, T2.1):

  SOURCE = "megaphone_api"
  run_sync(conn, *, today=None, logger=None) -> common.PullerResult

`run_sync` is what the orchestrator (T2.5) calls daily. It computes its own
trailing window from `sync_runs`, does all its writing inside a no-commit
function handed to `common.run_puller`, and NEVER raises — a failure comes back
as a typed PullerResult so the other sources still run. Errors use common's
taxonomy (AuthExpired / NetworkTransient / UpstreamChanged); there is no
second, module-local error/heartbeat implementation.

Windowing decision (documented per the task brief): `/api/search/episodes` has
no reliable published date filter — its only parameters are podcastId / page /
per_page. The show is tiny (≈574 episodes = 2 pages, 60 req/min), so each run
does a FULL re-list rather than a partial date-bounded fetch. That is strictly
"inside the window's spirit": a full re-list re-covers every day the trailing
window would have, catches metadata drift on ANY episode (old or new), and is
cheap. The trailing window is still computed and logged for observability and
to keep the shared-interface shape consistent across pullers.

Validated facts (docs/research/platform-data-access.md, live 2026-07-01):
- Base URL https://cms.megaphone.fm/api  (cp.megaphone.fm is DEAD)
- Auth header:  Authorization: Token token="<MEGAPHONE_API_TOKEN>"
- Token role `podcast_viewer` sees ONLY The ONE Thing; network-wide episode
  listing 403s, so /api/search/episodes?podcastId=... is the listing path.
- Pagination: page/per_page params; X-Total response header = episode count.
- Rate limit 60 requests/minute — we pause between requests to stay polite.

What one sync writes (schema: lib/db/migrations/001_init.sql):
- shows: title + megaphone_podcast_id/network_id + cross-platform join keys
  from the podcast object (apple_itunes_id, spotify_show_id, feed_url).
- episodes: title, normalized_title (pullers/normalize.py), release_date
  (ISO date from pubdate; NULL + 'unknown_artifact' for missing/epoch-zero
  dates), episode_number, megaphone_episode_id, megaphone_guid.
- episode_platform_link: platform='megaphone', match_method='exact_id',
  match_confidence=1.0 — Megaphone IDs are authoritative, never fuzzy.
- ingestion_batches (source='megaphone_api', method='api'). The sync_runs
  heartbeat row is owned by common.run_puller, not written here.

The upsert deliberately touches ONLY the columns this source owns, so metadata
drift (a retitled episode → new normalized_title) is applied WITHOUT clobbering
other-platform columns (youtube_video_id, apple_episode_id, spotify_matched) or
breaking the exact-id episode_platform_link rows (episode ids stay stable).

Note: the API also returns a per-episode spotifyIdentifier, but the schema
deliberately has no column for it — Spotify identity is the Matcher's job
(T1.6, episodes.spotify_matched).

Run manually:  uv run python -m pullers.megaphone_api
"""

from __future__ import annotations

import json
import os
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
from pathlib import Path
from typing import Any

from pullers import common, db
from pullers.normalize import normalize_title

SOURCE = "megaphone_api"

BASE_URL = "https://cms.megaphone.fm/api"

# 60 req/min limit → 1.1s between requests keeps us safely under it.
MIN_REQUEST_INTERVAL_S = 1.1
DEFAULT_PER_PAGE = 500  # server honors it (574 episodes = 2 pages)
MAX_RETRIES = 3
REQUEST_TIMEOUT_S = 30.0

REPO_ROOT = Path(__file__).resolve().parent.parent


def _env_or_dotenv(key: str) -> str:
    """Environment first, then the git-ignored .env — same fallback as the
    token loader, because launchd starts jobs with a bare environment."""
    value = os.environ.get(key)
    if value:
        return value
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip().strip("'\"")
    return ""


# Account-specific identifiers live in .env, never in code (they belong to
# the agency-owned Megaphone account; validated 2026-07-01,
# docs/research/platform-data-access.md).
PODCAST_ID = _env_or_dotenv("MEGAPHONE_PODCAST_ID")
NETWORK_ID = _env_or_dotenv("MEGAPHONE_NETWORK_ID")

# Transport signature: (url, headers, timeout) -> ApiResponse.
# Connection-level problems should raise OSError (urllib.error.URLError is
# one) — the client retries those as transient.
Transport = Callable[[str, dict[str, str], float], "ApiResponse"]


# ── Source-specific suggested actions (shown verbatim in the health UI) ──────
#
# The error TYPES come from the shared taxonomy (pullers/common.py); only the
# one-step fix is source-specific, so we pass these strings when raising.

_AUTH_ACTION = (
    "The Megaphone API rejected our token. Check MEGAPHONE_API_TOKEN in .env — "
    "if it was revoked, get a fresh token from the Megaphone dashboard "
    "(Settings → API) and paste it there."
)
_NETWORK_ACTION = (
    "Network problem reaching cms.megaphone.fm. Usually temporary — check the "
    "internet connection and re-run: uv run python -m pullers.megaphone_api"
)
_UPSTREAM_ACTION = (
    "The Megaphone API responded in an unexpected way. Compare the error above "
    "with docs/research/platform-data-access.md — the API may have changed."
)


# ── HTTP client ──────────────────────────────────────────────────────────────


@dataclass
class ApiResponse:
    status: int
    headers: dict[str, str]  # lowercase keys
    body: bytes


def _urllib_transport(url: str, headers: dict[str, str], timeout: float) -> ApiResponse:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return ApiResponse(
                status=response.status,
                headers={k.lower(): v for k, v in response.headers.items()},
                body=response.read(),
            )
    except urllib.error.HTTPError as error:
        # Non-2xx with a response: hand the status back for typed handling.
        header_items = error.headers.items() if error.headers else []
        return ApiResponse(
            status=error.code,
            headers={k.lower(): v for k, v in header_items},
            body=error.read(),
        )
    # urllib.error.URLError (DNS, refused, timeout) subclasses OSError and
    # propagates — the client treats OSError as transient and retries.


@dataclass
class MegaphoneClient:
    """Small typed client for the Megaphone content API.

    transport/sleep are injectable so tests run fully offline and never wait.
    """

    token: str
    base_url: str = BASE_URL
    transport: Transport = field(default=_urllib_transport)
    sleep: Callable[[float], None] = time.sleep
    min_interval: float = MIN_REQUEST_INTERVAL_S
    max_retries: int = MAX_RETRIES
    _made_request: bool = field(default=False, init=False, repr=False)

    def get_json(
        self, path: str, params: dict[str, Any] | None = None
    ) -> tuple[Any, dict[str, str]]:
        """GET a JSON payload; returns (parsed_body, response_headers)."""
        url = f"{self.base_url}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {
            "Authorization": f'Token token="{self.token}"',
            "Accept": "application/json",
        }

        response: ApiResponse | None = None
        last_network_problem: str | None = None
        for attempt in range(self.max_retries + 1):
            if attempt > 0:
                self.sleep(2**attempt)  # exponential backoff: 2s, 4s, 8s
            self._throttle()
            try:
                response = self.transport(url, headers, REQUEST_TIMEOUT_S)
            except OSError as error:  # DNS/refused/timeout — transient
                last_network_problem = str(error)
                response = None
                continue
            if response.status < 500:
                break  # success or a definitive 4xx — no point retrying

        if response is None:
            raise common.NetworkTransient(
                f"Could not reach the Megaphone API at {url} after "
                f"{self.max_retries + 1} attempts. "
                f"Last problem: {last_network_problem}",
                suggested_action=_NETWORK_ACTION,
            )
        if response.status in (401, 403):
            raise common.AuthExpired(
                f"Megaphone API returned HTTP {response.status} (not authorized) "
                f"for {url}.",
                suggested_action=_AUTH_ACTION,
            )
        if response.status >= 500:
            raise common.NetworkTransient(
                f"Megaphone API kept returning server errors (last: HTTP "
                f"{response.status}) for {url} after {self.max_retries + 1} attempts.",
                suggested_action=_NETWORK_ACTION,
            )
        if response.status >= 400:
            raise common.UpstreamChanged(
                f"Megaphone API returned HTTP {response.status} for {url}. "
                f"Response body: {response.body[:500]!r}",
                suggested_action=_UPSTREAM_ACTION,
            )
        try:
            return json.loads(response.body), response.headers
        except json.JSONDecodeError as error:
            raise common.UpstreamChanged(
                f"Megaphone API returned something that is not JSON for {url} "
                f"(parse error: {error}). First bytes: {response.body[:200]!r}",
                suggested_action=_UPSTREAM_ACTION,
            ) from error

    def _throttle(self) -> None:
        """Pause before every request after the first (60 req/min limit)."""
        if self._made_request:
            self.sleep(self.min_interval)
        self._made_request = True

    def fetch_podcast(
        self, network_id: str = NETWORK_ID, podcast_id: str = PODCAST_ID
    ) -> dict[str, Any]:
        """The show object — includes the cross-platform join keys."""
        data, _ = self.get_json(f"/networks/{network_id}/podcasts/{podcast_id}")
        if not isinstance(data, dict) or "id" not in data:
            raise common.UpstreamChanged(
                "Expected the podcast endpoint to return a podcast object with an "
                f"'id' field, got: {str(data)[:200]}",
                suggested_action=_UPSTREAM_ACTION,
            )
        return data

    def fetch_all_episodes(
        self, podcast_id: str = PODCAST_ID, per_page: int = DEFAULT_PER_PAGE
    ) -> list[dict[str, Any]]:
        """Every episode via /api/search/episodes (the only listing path our
        podcast_viewer token can use), following page/X-Total pagination."""
        episodes: list[dict[str, Any]] = []
        total: int | None = None
        page = 1
        while True:
            chunk, headers = self.get_json(
                "/search/episodes",
                {"podcastId": podcast_id, "page": page, "per_page": per_page},
            )
            if not isinstance(chunk, list):
                raise common.UpstreamChanged(
                    f"Expected /search/episodes page {page} to be a JSON list of "
                    f"episodes, got: {str(chunk)[:200]}",
                    suggested_action=_UPSTREAM_ACTION,
                )
            if total is None:
                raw_total = headers.get("x-total")
                if raw_total is None:
                    raise common.UpstreamChanged(
                        "The /search/episodes response is missing its X-Total header, "
                        "so we cannot verify we received every episode.",
                        suggested_action=_UPSTREAM_ACTION,
                    )
                total = int(raw_total)
            episodes.extend(chunk)
            if len(episodes) >= total or not chunk:
                break
            page += 1

        if len(episodes) < total:
            raise common.UpstreamChanged(
                f"The Megaphone API reported {total} episodes (X-Total header) but "
                f"pagination only returned {len(episodes)}. Refusing to write a "
                "partial episode registry — re-run once, and if this repeats the "
                "API's pagination behavior has changed.",
                suggested_action=_UPSTREAM_ACTION,
            )
        return episodes


# ── Field mapping ─────────────────────────────────────────────────────────────

_ITUNES_URL_ID = re.compile(r"/id(\d+)\b")


def extract_itunes_id(itunes_identifier: str | None) -> str | None:
    """Megaphone stores the Apple identifier as a full podcast URL
    (…/the-one-thing/id1191482456); keep just the numeric ID."""
    if not itunes_identifier:
        return None
    match = _ITUNES_URL_ID.search(itunes_identifier)
    return match.group(1) if match else itunes_identifier


def _release_date(pubdate: str | None) -> tuple[str | None, str]:
    """(release_date, release_date_status) from an API pubdate.

    Missing dates and epoch-era artifacts (the 1969/1970 placeholder some
    platforms emit — see requirements F3 AC-5) become NULL + 'unknown_artifact'
    so date logic never trusts them.
    """
    if not pubdate or len(pubdate) < 10:
        return None, "unknown_artifact"
    date_part = pubdate[:10]  # "2017-01-02T15:00:00.000Z" → "2017-01-02"
    if date_part <= "1971-01-01":
        return None, "unknown_artifact"
    return date_part, "known"


def _duration_seconds(duration: Any) -> int | None:
    """Episode length in whole seconds from the Megaphone `duration` field.

    Megaphone reports episode length in seconds (the value can be fractional);
    we round to whole seconds. Missing or unreadable → NULL so nothing
    downstream ever trusts a fabricated 0-second episode. (Field name/units
    verified from docs/research/platform-data-access.md; confirm on the first
    live sync — a raw episode JSON was not staged offline.)
    """
    if duration is None:
        return None
    try:
        return int(round(float(duration)))
    except (TypeError, ValueError):
        return None


def map_episode_row(episode: dict[str, Any], show_id: int) -> dict[str, Any]:
    """One API episode object → one episodes-table row.

    Deliberately EXCLUDES columns owned by other sources (apple_episode_id,
    youtube_video_id, spotify_matched) so a re-sync never clobbers them:
    the upsert only updates the columns present here. duration_s IS included —
    episode length is Megaphone metadata (registry-owned), and because each
    sync re-lists every episode the column fills for all rows on the next run.
    """
    release_date, status = _release_date(episode.get("pubdate"))
    return {
        "show_id": show_id,
        "title": episode["title"],
        "normalized_title": normalize_title(episode["title"]),
        "release_date": release_date,
        "release_date_status": status,
        "episode_number": episode.get("episodeNumber"),
        "megaphone_episode_id": episode["id"],
        "megaphone_guid": episode.get("guid"),
        "duration_s": _duration_seconds(episode.get("duration")),
    }


def upsert_show(conn: sqlite3.Connection, podcast: dict[str, Any]) -> int:
    """Insert or update the shows row for this podcast; returns shows.id.

    If another importer already created the show (title only, e.g. the CSV
    backfill), that row is ADOPTED — updated in place — instead of creating a
    duplicate show. youtube_playlist_id is never touched (YouTube's column).
    """
    fields = {
        "title": podcast["title"],
        "megaphone_podcast_id": podcast["id"],
        "megaphone_network_id": podcast.get("networkId"),
        "apple_itunes_id": extract_itunes_id(podcast.get("itunesIdentifier")),
        "spotify_show_id": podcast.get("spotifyIdentifier"),
        "feed_url": podcast.get("feedUrl"),
    }

    existing = conn.execute(
        "SELECT id FROM shows WHERE megaphone_podcast_id = ?", (podcast["id"],)
    ).fetchone()
    if existing is None:
        existing = conn.execute(
            "SELECT id FROM shows WHERE title = ? AND megaphone_podcast_id IS NULL",
            (podcast["title"],),
        ).fetchone()

    if existing is not None:
        show_id = existing[0]
        assignments = ", ".join(f"{column} = ?" for column in fields)
        conn.execute(
            f"UPDATE shows SET {assignments} WHERE id = ?",  # noqa: S608
            (*fields.values(), show_id),
        )
        return show_id

    cursor = conn.execute(
        f"INSERT INTO shows ({', '.join(fields)}) "  # noqa: S608
        f"VALUES ({', '.join('?' for _ in fields)})",
        tuple(fields.values()),
    )
    return cursor.lastrowid


# ── Registry write (no commit, no heartbeat — run_puller owns those) ─────────


@dataclass
class RegistrySummary:
    """What one registry write produced, for callers that want the details."""

    show_id: int
    show_title: str
    episodes_synced: int
    x_total: int
    batch_id: int


def _write_registry(
    conn: sqlite3.Connection,
    podcast: dict[str, Any],
    episodes: list[dict[str, Any]],
    *,
    podcast_id: str,
) -> RegistrySummary:
    """Upsert shows + episodes + links + one ingestion_batches provenance row.

    Pure writer: it does NOT commit and does NOT touch sync_runs — the caller
    (common.run_puller) owns the transaction and the heartbeat. Raises the
    shared typed errors on any problem so run_puller can classify them.
    """
    x_total = len(episodes)
    started_at = common.now_iso()

    show_id = upsert_show(conn, podcast)

    episode_rows = [map_episode_row(episode, show_id) for episode in episodes]
    db.upsert(conn, "episodes", episode_rows, ["megaphone_episode_id"])

    # Map Megaphone IDs → our (stable) episode ids for the identity links.
    id_map = {
        megaphone_id: episode_id
        for episode_id, megaphone_id in conn.execute(
            "SELECT id, megaphone_episode_id FROM episodes"
            " WHERE megaphone_episode_id IS NOT NULL"
        )
    }
    matched_at = common.now_iso()
    link_rows = [
        {
            "episode_id": id_map[row["megaphone_episode_id"]],
            "platform": "megaphone",
            "external_id": row["megaphone_episode_id"],
            "match_method": "exact_id",
            "match_confidence": 1.0,
            "needs_review": 0,
            "matched_at": matched_at,
        }
        for row in episode_rows
    ]
    db.upsert(conn, "episode_platform_link", link_rows, ["episode_id", "platform"])

    batch_cursor = conn.execute(
        "INSERT INTO ingestion_batches"
        " (source, method, started_at, row_count, notes)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            SOURCE,
            "api",
            started_at,
            len(episode_rows),
            f"Registry sync for podcast {podcast_id} ({podcast['title']}); "
            f"X-Total={x_total}",
        ),
    )

    return RegistrySummary(
        show_id=show_id,
        show_title=podcast["title"],
        episodes_synced=len(episode_rows),
        x_total=x_total,
        batch_id=int(batch_cursor.lastrowid),
    )


def _fetch_and_write(
    conn: sqlite3.Connection,
    client: MegaphoneClient,
    *,
    network_id: str,
    podcast_id: str,
) -> RegistrySummary:
    """Fetch the show + all episodes, then write the registry (no commit)."""
    podcast = client.fetch_podcast(network_id=network_id, podcast_id=podcast_id)
    episodes = client.fetch_all_episodes(podcast_id=podcast_id)
    return _write_registry(conn, podcast, episodes, podcast_id=podcast_id)


# ── Trailing window ──────────────────────────────────────────────────────────


def _last_success_date(conn: sqlite3.Connection, source: str) -> date | None:
    """Date of the most recent successful sync for `source`, or None.

    Reads sync_runs (the shared heartbeat) and parses the started_at date. Used
    only to compute/log the trailing window — the fetch itself re-lists in full.
    """
    row = conn.execute(
        "SELECT started_at FROM sync_runs"
        " WHERE source = ? AND status = 'success'"
        " ORDER BY started_at DESC LIMIT 1",
        (source,),
    ).fetchone()
    if row is None or not row[0]:
        return None
    return date.fromisoformat(str(row[0])[:10])


# ── Entry points ─────────────────────────────────────────────────────────────


def run_sync(
    conn: sqlite3.Connection,
    *,
    today: date | None = None,
    logger: common.JsonlLogger | None = None,
    client: MegaphoneClient | None = None,
    network_id: str = NETWORK_ID,
    podcast_id: str = PODCAST_ID,
) -> common.PullerResult:
    """Daily registry sync on the shared backbone contract.

    Computes its trailing window from sync_runs (logged for observability),
    then does ALL its writing inside a no-commit function handed to
    common.run_puller — which records the sync_runs heartbeat, commits on
    success / rolls back partial writes on failure, and RETURNS a PullerResult
    instead of raising. A missing token, an expired token, a network blip, or an
    unexpected API shape therefore all come back as a typed failed result, never
    an exception that could halt the orchestrator.

    `client` is injectable for offline tests; in production it is built from
    MEGAPHONE_API_TOKEN inside the no-commit function, so even a missing token
    is recorded as a proper AuthExpired heartbeat.
    """
    today = today or date.today()
    last_success = _last_success_date(conn, SOURCE)
    window_start, window_end = common.pull_window(last_success, today)
    if logger is not None:
        logger.log(
            "megaphone_window",
            source=SOURCE,
            last_success=last_success.isoformat() if last_success else None,
            window_start=window_start.isoformat(),
            window_end=window_end.isoformat(),
            note="full re-list (API has no reliable date filter); window is advisory",
        )

    def fn() -> int:
        if not network_id or not podcast_id:
            raise common.AuthExpired(
                "MEGAPHONE_PODCAST_ID / MEGAPHONE_NETWORK_ID are not set. Add both "
                f"to {REPO_ROOT / '.env'} (git-ignored) — the ids are visible in the "
                "Megaphone dashboard URL when viewing the podcast.",
                suggested_action=(
                    "Add MEGAPHONE_PODCAST_ID and MEGAPHONE_NETWORK_ID to .env"
                ),
            )
        active_client = (
            client if client is not None else MegaphoneClient(load_megaphone_token())
        )
        summary = _fetch_and_write(
            conn, active_client, network_id=network_id, podcast_id=podcast_id
        )
        if logger is not None:
            logger.log(
                "megaphone_written",
                source=SOURCE,
                episodes_synced=summary.episodes_synced,
                x_total=summary.x_total,
                batch_id=summary.batch_id,
            )
        return summary.episodes_synced

    return common.run_puller(conn, SOURCE, fn, logger=logger)


# Map an error_type string back to its class, so the legacy `sync()` wrapper can
# re-raise the SAME typed error run_puller classified (it swallows the original).
_ERROR_CLASSES: dict[str, type[common.PullerError]] = {
    "AuthExpired": common.AuthExpired,
    "NetworkTransient": common.NetworkTransient,
    "UpstreamChanged": common.UpstreamChanged,
    "ParseFailure": common.ParseFailure,
}


def sync(
    conn: sqlite3.Connection,
    client: MegaphoneClient,
    *,
    network_id: str = NETWORK_ID,
    podcast_id: str = PODCAST_ID,
) -> dict[str, Any]:
    """Backward-compatible entry used by scripts/pipeline.py.

    Runs the registry sync through the SAME shared contract as run_sync (one
    heartbeat + error taxonomy, not a second module-local one), then returns the
    legacy summary dict. Unlike run_sync, it RE-RAISES on failure because the
    pipeline's linear flow surfaces errors by propagation. Prefer run_sync() for
    orchestration.
    """
    captured: dict[str, RegistrySummary] = {}

    def fn() -> int:
        summary = _fetch_and_write(
            conn, client, network_id=network_id, podcast_id=podcast_id
        )
        captured["summary"] = summary
        return summary.episodes_synced

    result = common.run_puller(conn, SOURCE, fn)
    if result.status != "success":
        error_class = _ERROR_CLASSES.get(
            result.error_type or "", common.UpstreamChanged
        )
        raise error_class(
            result.error_message or "Megaphone registry sync failed.",
            suggested_action=result.suggested_action,
        )

    summary = captured["summary"]
    return {
        "show_id": summary.show_id,
        "show_title": summary.show_title,
        "episodes_synced": summary.episodes_synced,
        "x_total": summary.x_total,
        "batch_id": summary.batch_id,
        "sync_run_id": result.sync_run_id,
    }


# ── CLI ──────────────────────────────────────────────────────────────────────


def load_megaphone_token() -> str:
    """MEGAPHONE_API_TOKEN from the environment, falling back to .env.

    The token value itself is never printed or logged anywhere.
    """
    token = os.environ.get("MEGAPHONE_API_TOKEN")
    if token:
        return token

    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line.startswith("MEGAPHONE_API_TOKEN="):
                token = line.split("=", 1)[1].strip().strip("'\"")
                if token:
                    return token

    raise common.AuthExpired(
        "MEGAPHONE_API_TOKEN is not set. Add a line 'MEGAPHONE_API_TOKEN=<token>' "
        f"to {env_file} (git-ignored) — the token lives in the Megaphone dashboard "
        "under Settings → API.",
        suggested_action=_AUTH_ACTION,
    )


def main() -> int:
    print("Megaphone registry sync: shows + episodes metadata → SQLite")
    try:
        conn = db.connect()
    except FileNotFoundError as error:
        sys.stderr.write(f"Cannot start: {error}\n")
        return 1

    logger = common.JsonlLogger(SOURCE)
    try:
        result = run_sync(conn, logger=logger)
    finally:
        conn.close()

    if result.status != "success":
        sys.stderr.write(
            f"Sync FAILED ({result.error_type}): {result.error_message}\n"
            f"Suggested fix: {result.suggested_action}\n"
            "(This failure was recorded in sync_runs for the health page.)\n"
        )
        return 1

    print(
        f"Done. {result.rows_written} episodes in the registry. "
        f"Sync run #{result.sync_run_id} recorded (see logs/{Path(logger.path).name})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
