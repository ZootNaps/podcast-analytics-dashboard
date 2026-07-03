"""Live Spotify-for-Creators connector spike (T3.1 — run WITH Gus present).

This makes a handful of real, read-only calls against the openpodcast
`spotifyconnector` library using the cookies captured by
`capture_sessions.py --spotify`, and writes each raw JSON response to a fixture
file the moment it arrives. Two things it must produce:

  1. Real JSON shapes for every method, saved under
     data/samples/spotify_connector/ so later pullers/tests can work offline.
  2. Evidence on the open question that gates a PRD feature: does performance()
     carry a per-episode retention curve? We print what the payload contains as
     EVIDENCE — the go/no-go call is made upstream, not here.

Cost: $0. Spotify for Creators has no paid/metered tier (docs/research/
platform-data-access.md, "Cost posture"), so no pre-run cost gate is needed —
but we still log every call incrementally (project law) so a crash mid-spike
loses nothing.

Every call is isolated: a failure is recorded and the spike moves on — EXCEPT
CredentialsExpired, which aborts immediately (the connector poisons its own auth
state after that, and retrying risks flagging the account).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import date, timedelta
from importlib.metadata import version as pkg_version
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# CredentialsExpired is cheap to import and load-bearing (it changes control
# flow), so it is a module-level import; the live connector class is imported
# lazily in main() because only a real run needs it.
from spotifyconnector import CredentialsExpired  # noqa: E402

from pullers import common  # noqa: E402  (needs PROJECT_ROOT on sys.path)

ENV_PATH = PROJECT_ROOT / ".env"
SAMPLES_DIR = PROJECT_ROOT / "data" / "samples" / "spotify_connector"
DB_PATH = PROJECT_ROOT / "data" / "db" / "podcast.sqlite"

# base_url + client_id come from the openpodcast README (verified against the
# installed library, 2026-07-02). Spotify may ROTATE client_id — if auth starts
# failing, capture a live network request and override via .env SPOTIFY_CLIENT_ID.
SPOTIFY_BASE_URL_DEFAULT = "https://generic.wg.spotify.com/podcasters/v0123"
SPOTIFY_CLIENT_ID_DEFAULT = "05a1371ee5194c27860b3ff3ff3979d2"

# The focus show's Spotify id lives in the DB; row id 1 is The ONE Thing.
PODCAST_ID_SQL = "SELECT spotify_show_id FROM shows WHERE id = 1"

# Trailing window for the time-series calls. The show's history starts 2017;
# episodes() is release-date filtered, so we widen its window to be sure recent
# episodes appear (it yields newest-first, so we still get the latest ones).
STREAMS_WINDOW_DAYS = 14
EPISODES_HISTORY_START = date(2017, 1, 1)
MAX_EPISODES = 5

# impressions(kind="total") is HARD-enforced by the library to exactly 29 days
# (IMPRESSIONS_DAYS_DIFF); passing end = start + 29 avoids its override warning.
IMPRESSIONS_DAYS = 29

ESTIMATED_COST_USD = 0  # Spotify for Creators API is free (no metered tier)


# ── .env + DB helpers (scripts/youtube_auth.py idiom) ────────────────────────


def read_env(env_path: Path = ENV_PATH) -> dict[str, str]:
    """Minimal .env parser (KEY=VALUE lines; quotes optional)."""
    if not env_path.exists():
        return {}
    env: dict[str, str] = {}
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip("'\"")
    return env


def require(env: dict[str, str], key: str, *, hint: str) -> str:
    value = env.get(key, "")
    if not value:
        sys.exit(f"ERROR: {key} is missing from .env.\n{hint}")
    return value


def read_podcast_id(db_path: Path = DB_PATH) -> str:
    """Read The ONE Thing's Spotify show id from the DB (read-only), or exit loudly.

    A read-only URI connection is used so the spike never disturbs the live
    WAL-mode database the dashboard reads from."""
    if not db_path.exists():
        sys.exit(
            f"ERROR: database not found at {db_path}.\n"
            "Create it first with: npm run db:migrate"
        )
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute(PODCAST_ID_SQL).fetchone()
    finally:
        conn.close()
    podcast_id = (row[0] if row else None) or ""
    if not podcast_id.strip():
        sys.exit(
            "ERROR: shows.spotify_show_id is empty for The ONE Thing (id=1).\n"
            "Set the show's Spotify id in the database before running the spike."
        )
    return podcast_id.strip()


# ── Spike core (fully injectable → offline-testable with a fake connector) ───


@dataclass
class SpikeOutcome:
    """The result of a spike run, returned (never raised) so the caller reports it."""

    # Each row is (method, "OK"/"FAILED"/"ABORTED", detail).
    rows: list[tuple[str, str, str]] = field(default_factory=list)
    aborted: bool = False
    performance_evidence: str = ""


def _write_sample(samples_dir: Path, filename: str, payload: object) -> Path:
    """Write one raw JSON response immediately (crash-safe: before we log success)."""
    samples_dir.mkdir(parents=True, exist_ok=True)
    path = samples_dir / filename
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False, default=str)
    return path


def _top_level_keys(payload: object) -> list[str] | str:
    if isinstance(payload, dict):
        return list(payload.keys())
    return f"<{type(payload).__name__}>"


def _episode_id(episode: dict) -> str | None:
    """Best-effort extraction of an episode id from an episodes() item.

    The episode dict's exact shape is one of the things this spike discovers, so
    we try the likely keys and fall back to None (per-episode calls then skip)."""
    for key in ("id", "episodeId", "episode_id", "uri"):
        value = episode.get(key)
        if value:
            return str(value)
    return None


def _retention_evidence(payload: object) -> str:
    """Describe, as EVIDENCE (not a verdict), whether performance() looks like it
    carries a time-bucketed retention curve. Scans for a list-of-dicts and reports
    the key names found so a human can confirm from the saved fixture."""
    if not isinstance(payload, dict):
        return (
            f"performance() returned a {type(payload).__name__}, not a dict — "
            "inspect the fixture."
        )
    for key, value in payload.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            sample_keys = sorted(value[0].keys())
            return (
                f"performance() contains array '{key}' with {len(value)} entries; "
                f"first entry keys = {sample_keys} (does this look like a "
                "position/percentile retention curve?)"
            )
    return (
        "performance() contains no obvious array-of-objects — top-level keys are "
        f"{_top_level_keys(payload)}. Inspect 11-performance-episode.json by hand."
    )


def run_spike(
    connector,
    logger: common.JsonlLogger,
    samples_dir: Path,
    *,
    today: date,
    sleep=None,
) -> SpikeOutcome:
    """Run the full spike sequence against an (injected) connector.

    Each call: log intent → call → write raw JSON immediately → log outcome, with
    a pause between calls. Any call may fail independently and is recorded; only
    CredentialsExpired aborts the whole run. `connector` is duck-typed so tests
    inject a fake; `sleep` is injectable so tests run instantly."""
    if sleep is None:
        import time

        sleep = time.sleep

    outcome = SpikeOutcome()
    yesterday = today - timedelta(days=1)
    streams_start = yesterday - timedelta(days=STREAMS_WINDOW_DAYS)
    imp_start = yesterday - timedelta(days=IMPRESSIONS_DAYS)
    imp_end = imp_start + timedelta(days=IMPRESSIONS_DAYS)  # exactly 29 days

    def call(method: str, filename: str, fn) -> object | None:
        """Run one isolated call. Returns payload, or None on (non-fatal) failure.
        CredentialsExpired is NOT caught here — it propagates to abort the run."""
        logger.log("call_start", method=method)
        try:
            payload = fn()
        except CredentialsExpired:
            raise
        except Exception as error:  # noqa: BLE001 - spike records and continues
            detail = f"{type(error).__name__}: {error}"
            logger.log("call_failure", method=method, error=detail)
            outcome.rows.append((method, "FAILED", detail))
            return None
        _write_sample(samples_dir, filename, payload)
        keys = _top_level_keys(payload)
        logger.log("call_success", method=method, sample=filename, top_level_keys=keys)
        outcome.rows.append((method, "OK", str(keys)))
        sleep(1.0)
        return payload

    def skip(method: str, reason: str) -> None:
        logger.log("call_skipped", method=method, reason=reason)
        outcome.rows.append((method, "FAILED", f"skipped: {reason}"))

    try:
        call("me", "01-me.json", connector.me)
        call("catalog", "02-catalog.json", connector.catalog)
        call("metadata(show)", "03-metadata-show.json", connector.metadata)

        # episodes() is a generator; consume up to MAX_EPISODES (newest-first).
        episode_id = _consume_episodes(
            connector, logger, samples_dir, outcome, streams_start=streams_start,
            yesterday=yesterday, sleep=sleep,
        )

        if episode_id is not None:
            call(
                "metadata(episode)", "05-metadata-episode.json",
                lambda: connector.metadata(episode=episode_id),
            )
        else:
            skip("metadata(episode)", "no episode id from episodes()")

        call(
            "streams(show)", "06-streams-show.json",
            lambda: connector.streams(start=streams_start, end=yesterday),
        )
        if episode_id is not None:
            call(
                "streams(episode)", "07-streams-episode.json",
                lambda: connector.streams(
                    start=streams_start, end=yesterday, episode=episode_id
                ),
            )
        else:
            skip("streams(episode)", "no episode id from episodes()")

        call(
            "listeners(show)", "08-listeners-show.json",
            lambda: connector.listeners(start=streams_start, end=yesterday),
        )
        call(
            "followers", "09-followers.json",
            lambda: connector.followers(start=streams_start, end=yesterday),
        )
        call(
            "aggregate(show)", "10-aggregate-show.json",
            lambda: connector.aggregate(start=streams_start, end=yesterday),
        )

        if episode_id is not None:
            performance = call(
                "performance(episode)", "11-performance-episode.json",
                lambda: connector.performance(episode_id),
            )
            if performance is not None:
                outcome.performance_evidence = _retention_evidence(performance)
        else:
            skip("performance(episode)", "no episode id from episodes()")
            outcome.performance_evidence = (
                "performance() NOT exercised — episodes() yielded no episode id."
            )

        # kind="total" is library-forced to an exactly-29-day window (IMPRESSIONS_DAYS).
        call(
            "impressions(total)", "12-impressions-total.json",
            lambda: connector.impressions(kind="total", start=imp_start, end=imp_end),
        )
    except CredentialsExpired as error:
        logger.log("run_aborted", reason="CredentialsExpired", error=str(error))
        outcome.aborted = True
        outcome.rows.append(("<run>", "ABORTED", f"CredentialsExpired: {error}"))

    return outcome


def _consume_episodes(
    connector,
    logger: common.JsonlLogger,
    samples_dir: Path,
    outcome: SpikeOutcome,
    *,
    streams_start: date,
    yesterday: date,
    sleep,
) -> str | None:
    """Consume up to MAX_EPISODES from the episodes() generator, write them, and
    return the newest episode's id (episodes yield newest-first). Non-fatal on
    error; CredentialsExpired propagates to abort the run."""
    logger.log("call_start", method="episodes")
    collected: list[dict] = []
    try:
        for episode in connector.episodes(start=EPISODES_HISTORY_START, end=yesterday):
            collected.append(episode)
            if len(collected) >= MAX_EPISODES:
                break
    except CredentialsExpired:
        raise
    except Exception as error:  # noqa: BLE001 - spike records and continues
        detail = f"{type(error).__name__}: {error}"
        logger.log("call_failure", method="episodes", error=detail)
        outcome.rows.append(("episodes", "FAILED", detail))
        return None

    _write_sample(samples_dir, "04-episodes.json", collected)
    logger.log(
        "call_success",
        method="episodes",
        sample="04-episodes.json",
        count=len(collected),
    )
    outcome.rows.append(("episodes", "OK", f"{len(collected)} episode(s)"))
    sleep(1.0)

    episode_id = _episode_id(collected[0]) if collected else None
    if episode_id is None:
        logger.log("episodes_no_id", count=len(collected))
    return episode_id


def _print_summary(outcome: SpikeOutcome) -> None:
    print("\n=== Spotify connector spike — summary ===")
    width = max((len(method) for method, _, _ in outcome.rows), default=10)
    for method, status, detail in outcome.rows:
        print(f"  {method:<{width}}  {status:<7}  {detail}")
    print("\n=== Retention-curve evidence (performance()) ===")
    print(f"  {outcome.performance_evidence or 'no evidence gathered'}")
    if outcome.aborted:
        print(
            "\nRUN ABORTED: the Spotify session expired mid-spike.\n"
            "Re-capture with: npm run capture:spotify, then: npm run spike:spotify"
        )


def main(
    argv: list[str] | None = None,
    *,
    connector=None,
    logger: common.JsonlLogger | None = None,
    samples_dir: Path | None = None,
    sleep=None,
) -> int:
    """Entry point. The keyword-only injection seams (connector/logger/samples_dir/
    sleep) exist so the offline test suite can exercise the whole path with a fake
    connector and no browser, network, or repo side effects; a live run passes none
    of them and gets the real connector, a timestamped log, and the real fixtures."""
    argparse.ArgumentParser(
        prog="spotify_spike.py",
        description=(
            "Make live read-only Spotify for Creators connector calls, save raw "
            "JSON fixtures, and report whether performance() carries a retention "
            "curve. Run after: npm run capture:spotify."
        ),
    ).parse_args(argv)

    env = read_env()
    hint = "Capture a Spotify session first with: npm run capture:spotify"
    sp_dc = require(env, "SPOTIFY_SP_DC", hint=hint)
    sp_key = require(env, "SPOTIFY_SP_KEY", hint=hint)
    podcast_id = read_podcast_id()

    if connector is None:
        from spotifyconnector import SpotifyConnector

        base_url = env.get("SPOTIFY_BASE_URL") or SPOTIFY_BASE_URL_DEFAULT
        client_id = env.get("SPOTIFY_CLIENT_ID") or SPOTIFY_CLIENT_ID_DEFAULT
        connector = SpotifyConnector(
            base_url=base_url,
            client_id=client_id,
            podcast_id=podcast_id,
            sp_dc=sp_dc,
            sp_key=sp_key,
        )

    if logger is None:
        logger = common.JsonlLogger("spotify-spike")
    if samples_dir is None:
        samples_dir = SAMPLES_DIR

    today = date.today()
    yesterday = today - timedelta(days=1)
    # The run header MUST be the first line (project law: a log is understandable
    # on its own). estimated_cost is $0 — Spotify for Creators is free.
    logger.log(
        "run_header",
        script="spotify_spike.py",
        spotifyconnector_version=pkg_version("spotifyconnector"),
        podcast_id=podcast_id,
        streams_window=[
            str(yesterday - timedelta(days=STREAMS_WINDOW_DAYS)),
            str(yesterday),
        ],
        impressions_window_days=IMPRESSIONS_DAYS,
        estimated_cost_usd=ESTIMATED_COST_USD,
        note="Spotify for Creators API is free — no metered cost.",
    )

    print(f"Running spike (fixtures → {samples_dir}, log → {logger.path}).")
    outcome = run_spike(connector, logger, samples_dir, today=today, sleep=sleep)
    _print_summary(outcome)
    return 1 if outcome.aborted else 0


if __name__ == "__main__":
    sys.exit(main())
