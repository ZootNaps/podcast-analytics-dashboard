"""Spotify-for-Creators puller (T3.2): daily plays/starts, listeners, retention.

This is the Spotify half of the analytics backbone. Spotify has NO official
analytics API — so it rides the openpodcast `spotifyconnector` library, which
replays the private podcasters dashboard API using captured session cookies
(sp_dc / sp_key). The connector was validated live in T3.1
(docs/research/spotify-connector-findings.md); this puller builds on those
verified shapes and MUST NOT re-derive them.

On every nightly run (`run_sync`, called by the orchestrator) it:

  1. EPISODE-ID MAPPING (idempotent, cheap after the first fill): Spotify's
     per-episode metrics need the connector's episode id, but our
     episode_platform_link rows for platform='spotify' were built from ID-less
     CSV exports (T1.6 Matcher) — external_id is empty. So each run lists the
     connector's episodes (name + releaseDate) and re-runs the EXISTING matcher
     confidence ladder (pullers/matcher.py) to decide which registry episode
     each connector episode is, then fills that episode's spotify link
     external_id. Ambiguous → needs_review=1 (its metrics are skipped until a
     human confirms). Manual review decisions are never overwritten. After the
     first success every link carries an id and later runs only map new episodes.

  2. SHOW-LEVEL daily: one streams() + one listeners() call over the trailing
     window → upsert spotify_show_daily. UNITS (verified T3.1): the CSV-era
     backbone's `plays` column IS the connector's `starts` (NOT the ≥30s
     `streams`), so we write plays ← starts, audience ← listeners count. We only
     touch the dates we actually fetched, so CSV-era history outside the window
     is never disturbed.

  3. EPISODE-LEVEL daily: for episodes released in the last 45 days that have a
     mapped external_id, one streams(episode=) + listeners(episode=) call each →
     upsert spotify_episode_daily (starts + streams as named, listeners;
     completions stays NULL — the payload has none). A polite ~0.5s pause spaces
     the per-episode calls; one episode failing is logged and skipped, never
     fatal.

Self-healing + failure isolation come from the shared contract
(pullers/common.py): run_sync computes a trailing window from the last
successful sync_runs row, does ALL its writing inside a no-commit function
handed to common.run_puller (which owns the transaction and returns a
PullerResult instead of raising), so one dead source never halts the others.

A dead session is loud and actionable: the connector's CredentialsExpired maps
to a common.AuthExpired whose suggested_action names the exact one-step fix
(npm run capture:spotify). We NEVER retry past CredentialsExpired — the
connector poisons its own auth state after it, and retrying risks flagging the
account.

The one-time historical backfill lives in `run_backfill` (wired into
scripts/backfill.py as --source=spotify_api); it is NOT part of the nightly run.

Run one nightly sync manually:  uv run python -m pullers.spotify
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from spotifyconnector import CredentialsExpired

from pullers import common, db, matcher

SOURCE = "spotify"

# ── Connector configuration ──────────────────────────────────────────────────
# base_url + client_id mirror scripts/spotify_spike.py so there is ONE documented
# source of truth. The README base_url is a placeholder that 404s; the WORKING
# value (.../podcasters/v0, discovered by sniffing live dashboard traffic in
# T3.1) lives in .env as SPOTIFY_BASE_URL and overrides the default below. If
# Spotify rotates client_id, capture a live request and override SPOTIFY_CLIENT_ID
# in .env (see docs/research/spotify-connector-findings.md §1).
SPOTIFY_BASE_URL_DEFAULT = "https://generic.wg.spotify.com/podcasters/v0123"
SPOTIFY_CLIENT_ID_DEFAULT = "05a1371ee5194c27860b3ff3ff3979d2"

# The focus show existed nowhere before 2017 (CLAUDE.md); the connector returns
# clean rows of zeros before real data, so this is a safe backfill floor.
EPISODES_HISTORY_START = date(2017, 1, 1)

# Nightly episode-level metrics only refresh episodes this recently released —
# older episodes' daily curves are long settled and come from the backfill.
RECENT_EPISODE_DAYS = 45
# When every link already carries an id, the mapping pass only needs to look
# back far enough to catch newly published episodes (kept in step with the
# shared recovery window so a sync that was down for a while still catches up).
RECENT_MAP_DAYS = common.RECOVERY_DAYS
# Polite spacing between the private-API per-episode calls (injectable for tests).
EPISODE_PAUSE_S = 0.5
# Historical show-level backfill is fetched in year-size chunks.
BACKFILL_CHUNK_DAYS = 365

# T3.1 left an open watch: the connector's freshest day undercounts while
# Spotify batch-processes (CSV said 157 for 2026-07-01, the API said 49 a day
# later). We log the fetched value for this date each run — no assertion — to
# watch it converge. Remove once confirmed.
T31_CONVERGENCE_DATE = "2026-07-01"


# ── Suggested-action strings (shown verbatim in the health UI) ───────────────

_REAUTH_ACTION = (
    "The Spotify for Creators session expired (the saved login cookies are no "
    "longer valid). Re-capture it — a quick browser login — with: "
    "npm run capture:spotify"
)
_NO_SHOW_ACTION = (
    "The show's Spotify id is not set. Build the registry first "
    "(uv run python -m pullers.megaphone_api), which fills shows.spotify_show_id."
)
_UPSTREAM_ACTION = (
    "Spotify's connector answered in a shape we did not expect — the private "
    "dashboard API may have changed. Compare the error above with "
    "docs/research/spotify-connector-findings.md, then hand it to Claude Code."
)

_CREDS_EXPIRED_MESSAGE = (
    "Spotify for Creators rejected our saved session — the login cookies have "
    "expired. The connector reported: {error}"
)


# ── .env + connector construction ────────────────────────────────────────────


def _read_env() -> dict[str, str]:
    """Minimal .env parser (KEY=VALUE lines; quotes optional). Secrets read from
    here are never printed or logged."""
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
    return os.environ.get(key) or env.get(key) or None


def _get_show(conn: sqlite3.Connection) -> tuple[int, str]:
    """(show_id, spotify_podcast_id); fails loudly if the show/Spotify id is unset."""
    row = conn.execute(
        "SELECT id, spotify_show_id FROM shows ORDER BY id LIMIT 1"
    ).fetchone()
    if row is None:
        raise common.UpstreamChanged(
            "No show exists in the registry yet, so there is no Spotify show to "
            "pull. Build the registry first: uv run python -m pullers.megaphone_api",
            suggested_action=_NO_SHOW_ACTION,
        )
    show_id, spotify_id = row[0], row[1]
    if not spotify_id:
        raise common.UpstreamChanged(
            "The show has no Spotify id (shows.spotify_show_id is empty), so the "
            "connector does not know which podcast to read.",
            suggested_action=_NO_SHOW_ACTION,
        )
    return int(show_id), str(spotify_id)


def build_connector_from_env(conn: sqlite3.Connection) -> Any:
    """Build a live SpotifyConnector from .env + the show's Spotify id.

    Missing session cookies surface as a typed AuthExpired (recorded as a proper
    heartbeat, with the re-capture command) rather than an opaque crash.
    """
    env = _read_env()
    sp_dc = _env_value(env, "SPOTIFY_SP_DC")
    sp_key = _env_value(env, "SPOTIFY_SP_KEY")
    if not (sp_dc and sp_key):
        raise common.AuthExpired(
            "No saved Spotify for Creators session found (SPOTIFY_SP_DC / "
            "SPOTIFY_SP_KEY are missing from .env).",
            suggested_action=_REAUTH_ACTION,
        )
    base_url = _env_value(env, "SPOTIFY_BASE_URL") or SPOTIFY_BASE_URL_DEFAULT
    client_id = _env_value(env, "SPOTIFY_CLIENT_ID") or SPOTIFY_CLIENT_ID_DEFAULT
    _show_id, podcast_id = _get_show(conn)

    # Imported lazily so the module (and the offline test suite) never needs a
    # live connector just to import.
    from spotifyconnector import SpotifyConnector

    return SpotifyConnector(
        base_url=base_url,
        client_id=client_id,
        podcast_id=podcast_id,
        sp_dc=sp_dc,
        sp_key=sp_key,
    )


# ── Shared plumbing ──────────────────────────────────────────────────────────


def _log(logger: common.JsonlLogger | None, event: str, **fields: Any) -> None:
    if logger is not None:
        logger.log(event, **fields)


def _last_success_date(conn: sqlite3.Connection, source: str) -> date | None:
    """Date of the most recent successful sync for `source`, or None."""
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


def _new_batch(conn: sqlite3.Connection, notes: str) -> int:
    """One ingestion_batches provenance row for a connector pull; returns its id."""
    cursor = conn.execute(
        "INSERT INTO ingestion_batches (source, method, started_at, notes)"
        " VALUES (?, 'connector_pull', ?, ?)",
        (SOURCE, common.now_iso(), notes),
    )
    return int(cursor.lastrowid)


def _detailed_streams(payload: Any, *, context: str) -> list[dict[str, Any]]:
    """The detailedStreams list from a streams() payload, validated loudly."""
    if not isinstance(payload, dict) or "detailedStreams" not in payload:
        raise common.UpstreamChanged(
            f"Spotify streams() for {context} did not return a 'detailedStreams' "
            f"list (got keys: {_shape(payload)}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    rows = payload["detailedStreams"]
    if not isinstance(rows, list):
        raise common.UpstreamChanged(
            f"Spotify streams() for {context} returned a non-list "
            f"'detailedStreams' ({type(rows).__name__}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    return rows


def _listener_counts(payload: Any, *, context: str) -> dict[str, int | None]:
    """{date -> count} from a listeners() payload, validated loudly."""
    if not isinstance(payload, dict) or "counts" not in payload:
        raise common.UpstreamChanged(
            f"Spotify listeners() for {context} did not return a 'counts' list "
            f"(got keys: {_shape(payload)}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    counts = payload["counts"]
    if not isinstance(counts, list):
        raise common.UpstreamChanged(
            f"Spotify listeners() for {context} returned a non-list 'counts' "
            f"({type(counts).__name__}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    return {
        str(entry.get("date")): _to_int(entry.get("count"))
        for entry in counts
        if isinstance(entry, dict) and entry.get("date")
    }


def _follower_counts(payload: Any, *, context: str) -> dict[str, int | None]:
    """{date -> follower count} from a followers() payload, validated loudly.

    Same wire shape as listeners() ({counts: [{date, count}]}) but a different
    metric, so it gets its own validator with follower-specific error text.
    """
    if not isinstance(payload, dict) or "counts" not in payload:
        raise common.UpstreamChanged(
            f"Spotify followers() for {context} did not return a 'counts' list "
            f"(got keys: {_shape(payload)}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    counts = payload["counts"]
    if not isinstance(counts, list):
        raise common.UpstreamChanged(
            f"Spotify followers() for {context} returned a non-list 'counts' "
            f"({type(counts).__name__}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    return {
        str(entry.get("date")): _to_int(entry.get("count"))
        for entry in counts
        if isinstance(entry, dict) and entry.get("date")
    }


def _parse_performance(payload: Any, *, context: str) -> dict[str, Any]:
    """The retention fields from a performance() payload, validated loudly.

    Shape (T3.1 §3.2): {samples: per-second listener array, sampleRate, max,
    seconds, percentiles: {"25","50","75","95","100"}, medianCompletion:
    {percentage, seconds}}. A missing/wrong-typed samples list, percentiles
    dict, or medianCompletion dict is a loud UpstreamChanged — the caller
    catches it per-episode so one bad payload never sinks the whole run.
    """
    if not isinstance(payload, dict) or "samples" not in payload:
        raise common.UpstreamChanged(
            f"Spotify performance() for {context} did not return a 'samples' "
            f"list (got keys: {_shape(payload)}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    samples = payload["samples"]
    if not isinstance(samples, list):
        raise common.UpstreamChanged(
            f"Spotify performance() for {context} returned a non-list 'samples' "
            f"({type(samples).__name__}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    percentiles = payload.get("percentiles")
    if not isinstance(percentiles, dict):
        raise common.UpstreamChanged(
            f"Spotify performance() for {context} is missing its 'percentiles' "
            f"object (got keys: {_shape(payload)}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    median = payload.get("medianCompletion")
    if not isinstance(median, dict):
        raise common.UpstreamChanged(
            f"Spotify performance() for {context} is missing its "
            f"'medianCompletion' object (got keys: {_shape(payload)}).",
            suggested_action=_UPSTREAM_ACTION,
        )
    return {
        "duration_s": _to_int(payload.get("seconds")),
        "sample_rate_ms": _to_int(payload.get("sampleRate")),
        "max_listeners": _to_int(payload.get("max")),
        "median_completion_pct": _to_float(median.get("percentage")),
        "median_completion_s": _to_int(median.get("seconds")),
        "p25": _to_float(percentiles.get("25")),
        "p50": _to_float(percentiles.get("50")),
        "p75": _to_float(percentiles.get("75")),
        "p95": _to_float(percentiles.get("95")),
        "p100": _to_float(percentiles.get("100")),
        "samples_json": json.dumps(samples, separators=(",", ":")),
    }


def _shape(payload: Any) -> str:
    if isinstance(payload, dict):
        return str(list(payload.keys()))
    return f"<{type(payload).__name__}>"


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


# ── Episode-id mapping pass ──────────────────────────────────────────────────


@dataclass
class MapSummary:
    """What one id-mapping pass changed, for the log + the idempotency tests."""

    updated: int = 0  # links whose external_id we filled or (re)created
    reviewed: int = 0  # links written with needs_review=1 (ambiguous)
    unmatched: int = 0  # connector episodes the ladder found no candidate for
    skipped_manual: int = 0  # connector episodes whose target was decided manually


_MISSING = object()  # "no spotify link row at all", distinct from an empty id


def _existing_spotify_links(conn: sqlite3.Connection) -> dict[int, str | None]:
    """{episode_id -> external_id} for every platform='spotify' link row."""
    return {
        row[0]: row[1]
        for row in conn.execute(
            "SELECT episode_id, external_id FROM episode_platform_link"
            " WHERE platform = 'spotify'"
        )
    }


def _has_idless_spotify_links(conn: sqlite3.Connection) -> bool:
    """True while any spotify link still lacks an external_id (first-fill state)."""
    row = conn.execute(
        "SELECT 1 FROM episode_platform_link"
        " WHERE platform = 'spotify'"
        "   AND (external_id IS NULL OR external_id = '')"
        " LIMIT 1"
    ).fetchone()
    return row is not None


def _upsert_spotify_id_link(
    conn: sqlite3.Connection,
    episode_id: int,
    external_id: str,
    confidence: float,
    needs_review: int,
    matched_at: str,
) -> None:
    """Fill (or create) the spotify link for an episode with its connector id.

    Keyed on (episode_id, platform) so it can never duplicate a row: an existing
    ID-less link is updated in place, a brand-new episode gets one link created.
    match_method stays 'fuzzy_title_date' — the id is exact, but the episode
    identity still came from a title+date match (the same rung the Matcher uses).
    """
    conn.execute(
        "INSERT INTO episode_platform_link"
        " (episode_id, platform, external_id, match_method, match_confidence,"
        "  needs_review, matched_at)"
        " VALUES (?, 'spotify', ?, 'fuzzy_title_date', ?, ?, ?)"
        " ON CONFLICT(episode_id, platform) DO UPDATE SET"
        "  external_id = excluded.external_id,"
        "  match_method = excluded.match_method,"
        "  match_confidence = excluded.match_confidence,"
        "  needs_review = excluded.needs_review,"
        "  matched_at = excluded.matched_at",
        (episode_id, external_id, confidence, needs_review, matched_at),
    )


def map_episode_ids(
    conn: sqlite3.Connection,
    connector_episodes: Iterable[dict[str, Any]],
    logger: common.JsonlLogger | None = None,
) -> MapSummary:
    """Fill spotify link external_ids from connector episode ids via the ladder.

    Idempotent: a link that already carries the right id is left untouched, so a
    second run over the same catalog changes nothing. Two connector episodes that
    resolve to the same registry episode, or an episode the ladder can only place
    ambiguously, are written with needs_review=1 (their metrics are skipped) —
    never a silent guess. Manual decisions are respected and never overwritten.
    """
    summary = MapSummary()
    registry = matcher.load_registry(conn)
    if not registry:
        return summary

    manual_ids = matcher._manual_spotify_episode_ids(conn)
    existing = _existing_spotify_links(conn)
    matched_at = common.now_iso()

    # Group connector episodes by the registry episode the ladder assigns them,
    # so two claimants for one episode can be demoted to review together.
    claims: dict[int, list[tuple[str, matcher.MatchResult]]] = {}
    for episode in connector_episodes:
        name = episode.get("name")
        external_id = episode.get("id")
        if not name or not external_id:
            continue
        release_date = matcher.parse_release_date(episode.get("releaseDate"))
        result = matcher.match_spotify_row(name, release_date, registry)
        if result.episode is None:
            summary.unmatched += 1
            _log(
                logger,
                "spotify_map_unmatched",
                name=name,
                external_id=external_id,
                release_date=episode.get("releaseDate"),
            )
            continue
        target = result.episode.id
        if target in manual_ids:
            summary.skipped_manual += 1
            _log(logger, "spotify_map_skip_manual", episode_id=target)
            continue
        claims.setdefault(target, []).append((str(external_id), result))

    for target, claimants in claims.items():
        conflicted = len(claimants) > 1
        external_id, result = max(claimants, key=lambda pair: pair[1].confidence)
        needs_review = 1 if (result.needs_review or conflicted) else 0
        current = existing.get(target, _MISSING)

        if current == external_id:
            continue  # already mapped to this exact id — nothing to do
        if current not in (None, "", _MISSING):
            # The link already carries a DIFFERENT non-empty id — don't churn it.
            _log(
                logger,
                "spotify_map_id_conflict",
                episode_id=target,
                existing=current,
                proposed=external_id,
            )
            continue

        _upsert_spotify_id_link(
            conn, target, external_id, result.confidence, needs_review, matched_at
        )
        existing[target] = external_id
        summary.updated += 1
        if needs_review:
            summary.reviewed += 1
        _log(
            logger,
            "spotify_map_linked",
            episode_id=target,
            external_id=external_id,
            confidence=round(result.confidence, 4),
            needs_review=needs_review,
            conflicted=conflicted,
        )

    # Keep episodes.spotify_matched in step with the links we just touched.
    matcher._refresh_spotify_matched(conn)
    _log(
        logger,
        "spotify_map_summary",
        updated=summary.updated,
        reviewed=summary.reviewed,
        unmatched=summary.unmatched,
        skipped_manual=summary.skipped_manual,
    )
    return summary


def _consume_episodes(connector: Any, start: date, end: date) -> list[dict[str, Any]]:
    """Materialize the connector's episodes() generator for [start, end].

    CredentialsExpired propagates (a dead session must abort the whole run);
    everything else is left to the caller's error handling.
    """
    return list(connector.episodes(start=start, end=end))


def _map_window_start(conn: sqlite3.Connection, end: date) -> date:
    """How far back the mapping pass lists episodes.

    First fill (some link still lacks an id): reach back to the show's start so
    the whole backlog maps. Steady state (every link has an id): only look back
    far enough to catch newly published episodes — that is the "cheap after first
    fill" behavior.
    """
    if _has_idless_spotify_links(conn):
        return EPISODES_HISTORY_START
    return end - timedelta(days=RECENT_MAP_DAYS)


# ── Show-level daily ─────────────────────────────────────────────────────────


def _sync_show_daily(
    conn: sqlite3.Connection,
    connector: Any,
    show_id: int,
    batch_id: int,
    start: date,
    end: date,
    logger: common.JsonlLogger | None,
) -> int:
    """Upsert spotify_show_daily for the fetched window.

    Units: plays ← starts, audience ← listeners count (verified T3.1 §3.4).
    Only the dates actually returned by streams() are written, so CSV-era
    history outside the window is never disturbed.
    """
    streams = _detailed_streams(
        connector.streams(start=start, end=end), context="show"
    )
    listeners = _listener_counts(
        connector.listeners(start=start, end=end), context="show"
    )

    rows: list[dict[str, Any]] = []
    for entry in streams:
        metric_date = str(entry.get("date"))
        rows.append(
            {
                "show_id": show_id,
                "metric_date": metric_date,
                # UNITS: the CSV backbone's `plays` IS the connector's `starts`
                # (T3.1 §3.4), NOT the ≥30s `streams`. Never blend the two.
                "plays": _to_int(entry.get("starts")) or 0,
                "audience": listeners.get(metric_date),
                "ingestion_batch_id": batch_id,
            }
        )

    db.upsert(conn, "spotify_show_daily", rows, ["show_id", "metric_date"])

    # T3.1 convergence watch: log (never assert) the fetched value for the day
    # whose CSV/API counts were still converging.
    for row in rows:
        if row["metric_date"] == T31_CONVERGENCE_DATE:
            _log(
                logger,
                "t31_convergence_check",
                metric_date=T31_CONVERGENCE_DATE,
                fetched_starts=row["plays"],
            )
            break

    _log(
        logger,
        "spotify_show_daily",
        rows_written=len(rows),
        start=str(start),
        end=str(end),
    )
    return len(rows)


# ── Followers (show-level daily) ─────────────────────────────────────────────


def _sync_followers(
    conn: sqlite3.Connection,
    connector: Any,
    show_id: int,
    batch_id: int,
    start: date,
    end: date,
    logger: common.JsonlLogger | None,
) -> int:
    """Upsert spotify_followers_daily for the fetched window.

    One followers() call over the same trailing window as the show daily pull.
    Only the dates actually returned are written, so a re-pull never disturbs
    follower history outside the window. A dead session (CredentialsExpired)
    propagates to the single boundary in _perform_sync.
    """
    counts = _follower_counts(
        connector.followers(start=start, end=end), context="show"
    )
    rows = [
        {
            "show_id": show_id,
            "metric_date": metric_date,
            "followers": followers,
            "ingestion_batch_id": batch_id,
        }
        for metric_date, followers in counts.items()
    ]
    db.upsert(conn, "spotify_followers_daily", rows, ["show_id", "metric_date"])
    _log(
        logger,
        "spotify_followers_daily",
        rows_written=len(rows),
        start=str(start),
        end=str(end),
    )
    return len(rows)


# ── Episode-level daily ──────────────────────────────────────────────────────


def _recent_mapped_episodes(
    conn: sqlite3.Connection, end: date
) -> list[tuple[int, str]]:
    """(episode_id, external_id) for confidently-mapped episodes released recently.

    Only decided links (needs_review=0) with a real id and a known release date
    inside the recent window qualify — ambiguous/rejected links are skipped.
    """
    cutoff = (end - timedelta(days=RECENT_EPISODE_DAYS)).isoformat()
    return [
        (int(row[0]), str(row[1]))
        for row in conn.execute(
            "SELECT l.episode_id, l.external_id"
            " FROM episode_platform_link l"
            " JOIN episodes e ON e.id = l.episode_id"
            " WHERE l.platform = 'spotify'"
            "   AND l.needs_review = 0"
            "   AND l.external_id IS NOT NULL AND l.external_id != ''"
            "   AND e.release_date_status = 'known'"
            "   AND e.release_date IS NOT NULL"
            "   AND e.release_date >= ?"
            " ORDER BY l.episode_id",
            (cutoff,),
        )
    ]


def _episode_daily_rows(
    connector: Any,
    episode_id: int,
    external_id: str,
    batch_id: int,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    """Per-day rows for one episode (starts + streams as named, listeners).

    completions is deliberately omitted (never present in the payload) so the
    upsert leaves that column untouched.
    """
    streams = _detailed_streams(
        connector.streams(start=start, end=end, episode=external_id),
        context=f"episode {external_id}",
    )
    listeners = _listener_counts(
        connector.listeners(start=start, end=end, episode=external_id),
        context=f"episode {external_id}",
    )
    rows: list[dict[str, Any]] = []
    for entry in streams:
        metric_date = str(entry.get("date"))
        rows.append(
            {
                "episode_id": episode_id,
                "metric_date": metric_date,
                "starts": _to_int(entry.get("starts")),
                "streams": _to_int(entry.get("streams")),
                "listeners": listeners.get(metric_date),
                "ingestion_batch_id": batch_id,
            }
        )
    return rows


def _sync_episode_daily(
    conn: sqlite3.Connection,
    connector: Any,
    batch_id: int,
    start: date,
    end: date,
    logger: common.JsonlLogger | None,
    sleep: Callable[[float], None],
) -> int:
    """Refresh spotify_episode_daily for recently-released, mapped episodes.

    One failing episode is logged and skipped so it can never sink the rest;
    CredentialsExpired is NOT caught here — a dead session must abort the run.
    """
    episodes = _recent_mapped_episodes(conn, end)
    all_rows: list[dict[str, Any]] = []
    failures = 0
    for index, (episode_id, external_id) in enumerate(episodes):
        if index > 0:
            sleep(EPISODE_PAUSE_S)  # be polite to the private API
        try:
            rows = _episode_daily_rows(
                connector, episode_id, external_id, batch_id, start, end
            )
        except CredentialsExpired:
            raise  # dead session — abort (converted to AuthExpired at the boundary)
        except Exception as error:  # noqa: BLE001 - one episode never sinks the rest
            failures += 1
            _log(
                logger,
                "spotify_episode_failed",
                episode_id=episode_id,
                external_id=external_id,
                error=f"{type(error).__name__}: {error}",
            )
            continue
        all_rows.extend(rows)

    db.upsert(
        conn, "spotify_episode_daily", all_rows, ["episode_id", "metric_date"]
    )
    _log(
        logger,
        "spotify_episode_daily",
        episodes=len(episodes),
        failed=failures,
        rows_written=len(all_rows),
    )
    return len(all_rows)


# ── Episode-level retention curve ────────────────────────────────────────────


def _retention_row(
    connector: Any, episode_id: int, external_id: str, batch_id: int
) -> dict[str, Any]:
    """One spotify_retention row for an episode from performance().

    performance() takes no date params (the curve is cumulative — it returns the
    whole life-to-date shape every time), so there is one row per episode,
    refreshed in place. Column order is fixed so a batch upsert stays uniform.
    """
    payload = connector.performance(external_id)
    fields = _parse_performance(payload, context=f"episode {external_id}")
    return {
        "episode_id": episode_id,
        "fetched_at": common.now_iso(),
        "duration_s": fields["duration_s"],
        "sample_rate_ms": fields["sample_rate_ms"],
        "max_listeners": fields["max_listeners"],
        "median_completion_pct": fields["median_completion_pct"],
        "median_completion_s": fields["median_completion_s"],
        "p25": fields["p25"],
        "p50": fields["p50"],
        "p75": fields["p75"],
        "p95": fields["p95"],
        "p100": fields["p100"],
        "samples_json": fields["samples_json"],
        "ingestion_batch_id": batch_id,
    }


def _sync_retention(
    conn: sqlite3.Connection,
    connector: Any,
    batch_id: int,
    end: date,
    logger: common.JsonlLogger | None,
    sleep: Callable[[float], None],
) -> int:
    """Refresh spotify_retention for the SAME recent-mapped episodes as the
    episode-daily pass (release <=45d, mapped, needs_review=0).

    One performance() call each, paced by the shared EPISODE_PAUSE_S. One
    failing (or malformed) episode is logged and skipped so it can never sink
    the rest; CredentialsExpired is NOT caught — a dead session aborts the run
    (converted to AuthExpired at the boundary in _perform_sync).
    """
    episodes = _recent_mapped_episodes(conn, end)
    rows: list[dict[str, Any]] = []
    failures = 0
    for index, (episode_id, external_id) in enumerate(episodes):
        if index > 0:
            sleep(EPISODE_PAUSE_S)  # be polite to the private API
        try:
            rows.append(_retention_row(connector, episode_id, external_id, batch_id))
        except CredentialsExpired:
            raise  # dead session — abort (converted to AuthExpired at the boundary)
        except Exception as error:  # noqa: BLE001 - one episode never sinks the rest
            failures += 1
            _log(
                logger,
                "spotify_retention_failed",
                episode_id=episode_id,
                external_id=external_id,
                error=f"{type(error).__name__}: {error}",
            )
            continue

    db.upsert(conn, "spotify_retention", rows, ["episode_id"])
    _log(
        logger,
        "spotify_retention",
        episodes=len(episodes),
        failed=failures,
        rows_written=len(rows),
    )
    return len(rows)


# ── The sync (all writes are no-commit; run_puller owns the transaction) ─────


def _perform_sync(
    conn: sqlite3.Connection,
    connector: Any,
    start: date,
    end: date,
    logger: common.JsonlLogger | None,
    sleep: Callable[[float], None],
) -> int:
    """The no-commit body: map ids, then upsert show + episode daily rows.

    Any CredentialsExpired from any connector call is converted at this single
    boundary into a typed AuthExpired carrying the re-capture command.
    """
    try:
        show_id, _podcast_id = _get_show(conn)
        batch_id = _new_batch(conn, f"Spotify connector sync {start}..{end}")

        map_start = _map_window_start(conn, end)
        connector_episodes = _consume_episodes(connector, map_start, end)
        map_episode_ids(conn, connector_episodes, logger)

        show_rows = _sync_show_daily(
            conn, connector, show_id, batch_id, start, end, logger
        )
        follower_rows = _sync_followers(
            conn, connector, show_id, batch_id, start, end, logger
        )
        episode_rows = _sync_episode_daily(
            conn, connector, batch_id, start, end, logger, sleep
        )
        retention_rows = _sync_retention(
            conn, connector, batch_id, end, logger, sleep
        )
    except CredentialsExpired as error:
        raise common.AuthExpired(
            _CREDS_EXPIRED_MESSAGE.format(error=error),
            suggested_action=_REAUTH_ACTION,
        ) from error

    total = show_rows + follower_rows + episode_rows + retention_rows
    conn.execute(
        "UPDATE ingestion_batches SET row_count = ? WHERE id = ?", (total, batch_id)
    )
    _log(
        logger,
        "spotify_sync_summary",
        show_rows=show_rows,
        follower_rows=follower_rows,
        episode_rows=episode_rows,
        retention_rows=retention_rows,
        window=[str(start), str(end)],
    )
    return total


def run_sync(
    conn: sqlite3.Connection,
    *,
    today: date | None = None,
    logger: common.JsonlLogger | None = None,
    connector: Any | None = None,
    sleep: Callable[[float], None] | None = None,
) -> common.PullerResult:
    """Run one Spotify sync on the shared self-healing + failure-isolation contract.

    `connector` is injectable for offline tests; in production it is built from
    .env inside the no-commit function, so even missing cookies are recorded as a
    proper AuthExpired heartbeat instead of crashing the orchestrator.
    """
    today = today or date.today()
    sleep = sleep if sleep is not None else time.sleep
    last_success = _last_success_date(conn, SOURCE)
    start, end = common.pull_window(last_success, today)

    def fn() -> int:
        active = connector if connector is not None else build_connector_from_env(conn)
        return _perform_sync(conn, active, start, end, logger, sleep)

    return common.run_puller(conn, SOURCE, fn, logger=logger)


# ── One-time historical backfill (NOT part of the nightly run) ───────────────


@dataclass
class BackfillSummary:
    """What the historical backfill produced (for the CLI + the log's tail)."""

    episodes_considered: int = 0
    episodes_backfilled: int = 0
    episodes_skipped: int = 0  # already had history (resumable)
    episodes_failed: int = 0
    episode_rows: int = 0
    show_rows: int = 0
    retention_backfilled: int = 0
    retention_skipped: int = 0  # already had a retention row (resumable)
    retention_failed: int = 0
    follower_rows: int = 0
    # Earliest date followers() actually returned a non-zero count — an empirical
    # finding (how far back Spotify's follower history reaches), never assumed.
    follower_reach: str | None = None
    mapped: MapSummary = field(default_factory=MapSummary)


def _episode_has_history(conn: sqlite3.Connection, episode_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM spotify_episode_daily WHERE episode_id = ? LIMIT 1",
        (episode_id,),
    ).fetchone()
    return row is not None


def _episode_has_retention(conn: sqlite3.Connection, episode_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM spotify_retention WHERE episode_id = ? LIMIT 1",
        (episode_id,),
    ).fetchone()
    return row is not None


def _all_mapped_episodes(conn: sqlite3.Connection) -> list[tuple[int, str, date]]:
    """(episode_id, external_id, release_date) for every confidently-mapped episode."""
    result: list[tuple[int, str, date]] = []
    for row in conn.execute(
        "SELECT l.episode_id, l.external_id, e.release_date"
        " FROM episode_platform_link l"
        " JOIN episodes e ON e.id = l.episode_id"
        " WHERE l.platform = 'spotify'"
        "   AND l.needs_review = 0"
        "   AND l.external_id IS NOT NULL AND l.external_id != ''"
        "   AND e.release_date_status = 'known'"
        "   AND e.release_date IS NOT NULL"
        " ORDER BY l.episode_id"
    ):
        try:
            release = date.fromisoformat(str(row[2])[:10])
        except (ValueError, TypeError):
            continue
        result.append((int(row[0]), str(row[1]), release))
    return result


def _backfill_episode_rows(
    connector: Any,
    episode_id: int,
    external_id: str,
    batch_id: int,
    start: date,
    end: date,
) -> list[dict[str, Any]]:
    """Full-range per-episode rows (starts + streams only).

    listeners/completions are intentionally omitted so this one-time historical
    pass never overwrites a listeners value a nightly run may already have
    written for a recent date.
    """
    streams = _detailed_streams(
        connector.streams(start=start, end=end, episode=external_id),
        context=f"episode {external_id}",
    )
    return [
        {
            "episode_id": episode_id,
            "metric_date": str(entry.get("date")),
            "starts": _to_int(entry.get("starts")),
            "streams": _to_int(entry.get("streams")),
            "ingestion_batch_id": batch_id,
        }
        for entry in streams
    ]


def _existing_show_dates(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT metric_date FROM spotify_show_daily")
    }


def _existing_follower_dates(conn: sqlite3.Connection) -> set[str]:
    return {
        str(row[0])
        for row in conn.execute("SELECT metric_date FROM spotify_followers_daily")
    }


def _chunk_ranges(
    start: date, end: date, chunk_days: int
) -> Iterator[tuple[date, date]]:
    """Consecutive (chunk_start, chunk_end) spans covering [start, end]."""
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=chunk_days - 1), end)
        yield cursor, chunk_end
        cursor = chunk_end + timedelta(days=1)


def _backfill_show_daily(
    conn: sqlite3.Connection,
    connector: Any,
    show_id: int,
    batch_id: int,
    end: date,
    logger: common.JsonlLogger | None,
) -> int:
    """Backfill spotify_show_daily from 2017 in year chunks — ONLY missing dates.

    The CSV backbone stays authoritative wherever it already has a date; equal
    units (plays ≡ starts) make that a no-op anyway, but skipping present dates
    also avoids churning existing rows.
    """
    present = _existing_show_dates(conn)
    written = 0
    for chunk_start, chunk_end in _chunk_ranges(
        EPISODES_HISTORY_START, end, BACKFILL_CHUNK_DAYS
    ):
        streams = _detailed_streams(
            connector.streams(start=chunk_start, end=chunk_end), context="show"
        )
        listeners = _listener_counts(
            connector.listeners(start=chunk_start, end=chunk_end), context="show"
        )
        rows = [
            {
                "show_id": show_id,
                "metric_date": str(entry.get("date")),
                "plays": _to_int(entry.get("starts")) or 0,
                "audience": listeners.get(str(entry.get("date"))),
                "ingestion_batch_id": batch_id,
            }
            for entry in streams
            if str(entry.get("date")) not in present
        ]
        db.upsert(conn, "spotify_show_daily", rows, ["show_id", "metric_date"])
        for row in rows:
            present.add(row["metric_date"])
        written += len(rows)
        _log(
            logger,
            "backfill_show_chunk",
            chunk=[str(chunk_start), str(chunk_end)],
            rows_written=len(rows),
        )
    return written


def _backfill_retention(
    conn: sqlite3.Connection,
    connector: Any,
    batch_id: int,
    *,
    force: bool,
    logger: common.JsonlLogger | None,
    sleep: Callable[[float], None],
) -> tuple[int, int, int]:
    """One-time retention backfill: one performance() call per mapped episode.

    Resumable and independent of the daily backfill: an episode that already
    has a spotify_retention row is skipped unless `force`. Commits after each
    episode so a crash resumes. Returns (backfilled, skipped, failed).

    A dead session (CredentialsExpired) aborts the whole backfill with a typed
    AuthExpired; any other per-episode error is logged and skipped.
    """
    episodes = _all_mapped_episodes(conn)
    backfilled = skipped = failed = 0
    for index, (episode_id, external_id, _release) in enumerate(episodes):
        if not force and _episode_has_retention(conn, episode_id):
            skipped += 1
            _log(
                logger,
                "backfill_retention_episode",
                episode_id=episode_id,
                external_id=external_id,
                status="skipped_has_retention",
            )
            continue
        if index > 0:
            sleep(EPISODE_PAUSE_S)
        try:
            row = _retention_row(connector, episode_id, external_id, batch_id)
        except CredentialsExpired as error:
            _log(
                logger,
                "backfill_aborted",
                reason="CredentialsExpired",
                phase="retention",
                error=str(error),
            )
            raise common.AuthExpired(
                _CREDS_EXPIRED_MESSAGE.format(error=error),
                suggested_action=_REAUTH_ACTION,
            ) from error
        except Exception as error:  # noqa: BLE001 - one episode never sinks the rest
            failed += 1
            _log(
                logger,
                "backfill_retention_episode",
                episode_id=episode_id,
                external_id=external_id,
                status="failed",
                error=f"{type(error).__name__}: {error}",
            )
            continue
        db.upsert(conn, "spotify_retention", [row], ["episode_id"])
        conn.commit()  # persist immediately so a crash resumes from here
        backfilled += 1
        _log(
            logger,
            "backfill_retention_episode",
            episode_id=episode_id,
            external_id=external_id,
            status="backfilled",
        )
    return backfilled, skipped, failed


def _backfill_followers(
    conn: sqlite3.Connection,
    connector: Any,
    show_id: int,
    batch_id: int,
    end: date,
    logger: common.JsonlLogger | None,
) -> tuple[int, str | None]:
    """Backfill spotify_followers_daily from 2017 in year chunks — missing dates
    only, so nightly-written recent days are never churned.

    Returns (rows_written, follower_reach) where follower_reach is the earliest
    date the API actually returned a NON-ZERO follower count — an empirical
    finding about how far Spotify's follower history reaches, logged and never
    assumed. Commits per chunk so a crash resumes.
    """
    present = _existing_follower_dates(conn)
    written = 0
    earliest_nonzero: str | None = None
    earliest_returned: str | None = None
    latest_returned: str | None = None
    for chunk_start, chunk_end in _chunk_ranges(
        EPISODES_HISTORY_START, end, BACKFILL_CHUNK_DAYS
    ):
        counts = _follower_counts(
            connector.followers(start=chunk_start, end=chunk_end), context="show"
        )
        rows: list[dict[str, Any]] = []
        for metric_date, followers in counts.items():
            if earliest_returned is None or metric_date < earliest_returned:
                earliest_returned = metric_date
            if latest_returned is None or metric_date > latest_returned:
                latest_returned = metric_date
            if followers and (
                earliest_nonzero is None or metric_date < earliest_nonzero
            ):
                earliest_nonzero = metric_date
            if metric_date not in present:
                rows.append(
                    {
                        "show_id": show_id,
                        "metric_date": metric_date,
                        "followers": followers,
                        "ingestion_batch_id": batch_id,
                    }
                )
        db.upsert(
            conn, "spotify_followers_daily", rows, ["show_id", "metric_date"]
        )
        for row in rows:
            present.add(row["metric_date"])
        conn.commit()  # persist per chunk so a crash resumes from here
        written += len(rows)
        _log(
            logger,
            "backfill_followers_chunk",
            chunk=[str(chunk_start), str(chunk_end)],
            rows_written=len(rows),
        )
    _log(
        logger,
        "follower_history_reach",
        earliest_returned=earliest_returned,
        earliest_nonzero=earliest_nonzero,
        latest_returned=latest_returned,
        note="how far back Spotify's follower history actually reaches (measured)",
    )
    return written, earliest_nonzero


def run_backfill(
    conn: sqlite3.Connection,
    connector: Any,
    *,
    today: date | None = None,
    force: bool = False,
    logger: common.JsonlLogger | None = None,
    sleep: Callable[[float], None] | None = None,
) -> BackfillSummary:
    """One-time historical Spotify backfill (episode + show daily) via the connector.

    Follows the incremental-logging law: the caller writes a run-header first,
    and this writes one line per episode the moment it is processed, so a crash
    mid-run loses nothing and a re-run resumes (episodes that already have
    history are skipped unless `force`). Owns its own transaction: commits after
    each episode so completed work survives a later crash.
    """
    today = today or date.today()
    end = today - timedelta(days=1)  # yesterday (today is still accumulating)
    sleep = sleep if sleep is not None else time.sleep

    # Project law: the run-header is the very FIRST log line, so the log is
    # understandable on its own and a crash mid-run loses nothing recoverable.
    from importlib.metadata import version as pkg_version

    _log(
        logger,
        "run_header",
        script="pullers.spotify.run_backfill",
        spotifyconnector_version=pkg_version("spotifyconnector"),
        force=force,
        estimated_cost_usd=0,
        note="Spotify for Creators API is free — no metered cost.",
    )

    show_id, _podcast_id = _get_show(conn)
    batch_id = _new_batch(conn, f"Spotify historical backfill through {end}")

    # Ensure every episode carries its connector id before pulling per-episode.
    connector_episodes = _consume_episodes(connector, EPISODES_HISTORY_START, end)
    summary = BackfillSummary(mapped=map_episode_ids(conn, connector_episodes, logger))
    conn.commit()

    episodes = _all_mapped_episodes(conn)
    summary.episodes_considered = len(episodes)
    for index, (episode_id, external_id, release_date) in enumerate(episodes):
        if not force and _episode_has_history(conn, episode_id):
            summary.episodes_skipped += 1
            _log(
                logger,
                "backfill_episode",
                episode_id=episode_id,
                external_id=external_id,
                status="skipped_has_history",
            )
            continue
        if index > 0:
            sleep(EPISODE_PAUSE_S)
        try:
            rows = _backfill_episode_rows(
                connector, episode_id, external_id, batch_id, release_date, end
            )
        except CredentialsExpired as error:
            _log(
                logger,
                "backfill_aborted",
                reason="CredentialsExpired",
                error=str(error),
            )
            raise common.AuthExpired(
                _CREDS_EXPIRED_MESSAGE.format(error=error),
                suggested_action=_REAUTH_ACTION,
            ) from error
        except Exception as error:  # noqa: BLE001 - one episode never sinks the rest
            summary.episodes_failed += 1
            _log(
                logger,
                "backfill_episode",
                episode_id=episode_id,
                external_id=external_id,
                status="failed",
                error=f"{type(error).__name__}: {error}",
            )
            continue
        db.upsert(
            conn, "spotify_episode_daily", rows, ["episode_id", "metric_date"]
        )
        conn.commit()  # persist immediately so a crash resumes from here
        summary.episodes_backfilled += 1
        summary.episode_rows += len(rows)
        _log(
            logger,
            "backfill_episode",
            episode_id=episode_id,
            external_id=external_id,
            status="backfilled",
            rows_written=len(rows),
        )

    # Per-episode retention curves (independent resumability: skips episodes
    # that already have a retention row unless force).
    (
        summary.retention_backfilled,
        summary.retention_skipped,
        summary.retention_failed,
    ) = _backfill_retention(
        conn, connector, batch_id, force=force, logger=logger, sleep=sleep
    )

    summary.show_rows = _backfill_show_daily(
        conn, connector, show_id, batch_id, end, logger
    )
    summary.follower_rows, summary.follower_reach = _backfill_followers(
        conn, connector, show_id, batch_id, end, logger
    )
    conn.execute(
        "UPDATE ingestion_batches SET row_count = ? WHERE id = ?",
        (
            summary.episode_rows
            + summary.show_rows
            + summary.retention_backfilled
            + summary.follower_rows,
            batch_id,
        ),
    )
    conn.commit()
    _log(
        logger,
        "backfill_summary",
        episodes_considered=summary.episodes_considered,
        episodes_backfilled=summary.episodes_backfilled,
        episodes_skipped=summary.episodes_skipped,
        episodes_failed=summary.episodes_failed,
        episode_rows=summary.episode_rows,
        show_rows=summary.show_rows,
        retention_backfilled=summary.retention_backfilled,
        retention_skipped=summary.retention_skipped,
        retention_failed=summary.retention_failed,
        follower_rows=summary.follower_rows,
        follower_reach=summary.follower_reach,
    )
    return summary


# ── CLI ──────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Spotify puller: nightly plays/starts, listeners, and mapping."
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

    logger = common.JsonlLogger(SOURCE)
    try:
        result = run_sync(conn, logger=logger)
    finally:
        conn.close()

    if result.status == "success":
        print(
            f"Spotify sync OK: {result.rows_written} metric rows written "
            f"(sync run #{result.sync_run_id}). Log: {logger.path}"
        )
        return 0
    sys.stderr.write(
        f"Spotify sync FAILED ({result.error_type}): {result.error_message}\n"
        f"Suggested fix: {result.suggested_action}\n"
        "(Recorded in sync_runs for the health page.)\n"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
