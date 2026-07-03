"""Historical backfill: data/samples/ CSVs -> staging (-> typed tables, T1.4).

Usage (via npm):
    npm run backfill -- --source=all          # every platform export
    npm run backfill -- --source=spotify      # just one platform's folder

What this does today (T1.3): copies every CSV under data/samples/ into the
database untouched — one ingestion_batches row per file, one
raw_import_staging row per data line — so every number in the dashboard can
be traced back to an exact file and row. Re-running is safe: files that are
already staged are detected and skipped.

The second stage (parsing staged rows into typed metric tables) arrives in
T1.4 and will run from the SAME staged rows, no re-export needed.

One special source is NOT a CSV import: ``--source=spotify_api`` runs the
one-time historical Spotify backfill through the live connector (T3.2,
pullers/spotify.run_backfill) instead of staging files. It is resumable
(``--force`` re-pulls episodes that already have history) and follows the
incremental-logging law (a run-header first, one line per episode as it goes).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running as a plain script (uv run python scripts/backfill.py) even
# if the pullers package is not installed into the environment.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pullers.db import connect, default_db_path  # noqa: E402
from pullers.parsers import parse_all  # noqa: E402
from pullers.staging import (  # noqa: E402
    DEFAULT_LOG_DIR,
    DEFAULT_SAMPLES_DIR,
    STATUS_SKIPPED_ALREADY_STAGED,
    STATUS_SKIPPED_NOT_CSV,
    STATUS_STAGED,
    stage_all,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "One-time historical import: stage the platform CSV exports "
            "from data/samples/ into the database with full provenance."
        )
    )
    parser.add_argument(
        "--source",
        default="all",
        help=(
            "Which platform folder under data/samples/ to import "
            "(e.g. megaphone, spotify, apple), or 'all' (default). The special "
            "value 'spotify_api' runs the live-connector Spotify history backfill "
            "instead of a CSV import."
        ),
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Database file (default: data/db/podcast.sqlite).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "For --source=spotify_api: re-pull episodes that already have "
            "history (otherwise they are skipped so a re-run resumes)."
        ),
    )
    parser.add_argument(
        "--samples-dir",
        default=None,
        help=f"Folder holding the exports (default: {DEFAULT_SAMPLES_DIR}).",
    )
    parser.add_argument(
        "--log-dir",
        default=None,
        help=f"Where the JSONL run log is written (default: {DEFAULT_LOG_DIR}).",
    )
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else default_db_path()
    samples_dir = Path(args.samples_dir) if args.samples_dir else DEFAULT_SAMPLES_DIR
    log_dir = Path(args.log_dir) if args.log_dir else DEFAULT_LOG_DIR

    # spotify_api is a live-connector backfill, not a CSV import — dispatch before
    # the staging path (which would look for a non-existent spotify_api/ folder).
    if args.source == "spotify_api":
        return _run_spotify_api_backfill(db_path, log_dir, force=args.force)

    # megaphone_export is a live Playwright backfill (Report Builder daily CSV
    # exports), also not a CSV-folder import — dispatch before the staging path.
    if args.source == "megaphone_export":
        return _run_megaphone_export_backfill(db_path, log_dir, force=args.force)

    try:
        conn = connect(db_path)
    except FileNotFoundError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1

    try:
        results = stage_all(conn, samples_dir, source=args.source, log_dir=log_dir)
        parse_results = parse_all(conn, log_dir=log_dir)
        summary = _reconciliation_summary(conn)
    except (ValueError, FileNotFoundError) as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1
    finally:
        conn.close()

    staged = [r for r in results if r.status == STATUS_STAGED]
    already = [r for r in results if r.status == STATUS_SKIPPED_ALREADY_STAGED]
    not_csv = [r for r in results if r.status == STATUS_SKIPPED_NOT_CSV]

    print(f"Backfill run (source={args.source}) — {len(results)} file(s).")
    print("Stage 1 — raw staging:")
    for r in staged:
        print(
            f"  staged           {r.file_name}: {r.row_count} rows"
            f" (batch {r.batch_id})"
        )
    for r in already:
        print(
            f"  already staged   {r.file_name}: {r.row_count} rows"
            " — skipped, no duplicates"
        )
    for r in not_csv:
        print(f"  skipped non-CSV  {r.file_name} ({r.detail})")

    total_rows = sum(r.row_count or 0 for r in staged)
    print(
        f"  Done staging: {len(staged)} file(s) staged ({total_rows} rows), "
        f"{len(already)} already staged, {len(not_csv)} non-CSV skipped."
    )

    print("Stage 2 — parse into typed tables:")
    for r in parse_results:
        if r.status == "parsed":
            print(
                f"  {r.file_name} -> {r.table}: {r.rows_written} written, "
                f"{r.rows_skipped_unmatched} skipped (unmatched)."
            )
        else:
            print(f"  {r.file_name}: {r.status} — {r.detail}")

    print("Reconciliation (per-source totals from the typed tables):")
    print(
        f"  Megaphone downloads (IAB): {summary['megaphone_downloads']:,} "
        f"across {summary['megaphone_episodes']:,} episode(s)"
    )
    print(
        f"  Spotify show-level plays:  {summary['spotify_plays']:,} "
        f"across {summary['spotify_daily_rows']:,} daily row(s)"
    )
    print(f"  Registry episodes:         {summary['episodes']:,}")
    return 0


def _run_spotify_api_backfill(db_path: Path, log_dir: Path, *, force: bool) -> int:
    """Live-connector Spotify history backfill (T3.2).

    Builds the connector from .env, writes a run-header first (project law),
    then runs pullers.spotify.run_backfill — which logs one line per episode and
    commits after each so a crash resumes. Missing/expired cookies surface as a
    typed AuthExpired with the exact re-capture command.
    """
    from pullers import common, spotify

    try:
        conn = connect(db_path)
    except FileNotFoundError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1

    # run_backfill writes the run-header as its first log line (project law).
    logger = common.JsonlLogger("spotify-backfill", log_dir=log_dir)

    print("Spotify historical backfill (live connector) — this can take ~10 minutes.")
    try:
        connector = spotify.build_connector_from_env(conn)
        summary = spotify.run_backfill(conn, connector, force=force, logger=logger)
    except common.PullerError as err:
        sys.stderr.write(
            f"Spotify backfill FAILED ({err.error_type}): {err}\n"
            f"Suggested fix: {err.suggested_action}\n"
        )
        return 1
    finally:
        conn.close()

    reach = summary.follower_reach or "no non-zero data returned"
    print(
        f"Done. Considered {summary.episodes_considered} mapped episode(s): "
        f"{summary.episodes_backfilled} backfilled "
        f"({summary.episode_rows:,} episode-day rows), "
        f"{summary.episodes_skipped} already had history, "
        f"{summary.episodes_failed} failed.\n"
        f"Retention curves: {summary.retention_backfilled} pulled, "
        f"{summary.retention_skipped} already had one, "
        f"{summary.retention_failed} failed.\n"
        f"Show-level history: {summary.show_rows:,} missing day(s) filled.\n"
        f"Followers history: {summary.follower_rows:,} missing day(s) filled "
        f"(data reaches back to {reach}).\n"
        f"Episode-id mapping: {summary.mapped.updated} link(s) filled "
        f"({summary.mapped.reviewed} sent to review).\n"
        f"Log: {logger.path}"
    )
    return 0


def _run_megaphone_export_backfill(db_path: Path, log_dir: Path, *, force: bool) -> int:
    """Live Playwright historical daily-downloads backfill (T3.4).

    Drives the Megaphone Report Builder headlessly (Gus's captured session),
    month by month from the migration era to yesterday. Writes a run-header
    first (project law), then one line per chunk as it goes and commits per
    chunk, so a crash resumes. A dead/missing session surfaces as a typed
    AuthExpired with the exact re-capture command.
    """
    from pullers import common, megaphone_export

    try:
        conn = connect(db_path)
    except FileNotFoundError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1

    # run_backfill writes the run-header as its first log line (project law).
    logger = common.JsonlLogger("megaphone-export-backfill", log_dir=log_dir)

    print(
        "Megaphone historical daily-downloads backfill (headless Report Builder) "
        "— this drives the browser month by month and can take several minutes."
    )
    try:
        summary = megaphone_export.run_backfill(conn, force=force, logger=logger)
    except common.PullerError as err:
        sys.stderr.write(
            f"Megaphone backfill FAILED ({err.error_type}): {err}\n"
            f"Suggested fix: {err.suggested_action}\n"
        )
        return 1
    finally:
        conn.close()

    print(
        f"Done. {summary.chunks_total} month chunk(s): "
        f"{summary.chunks_ingested} ingested "
        f"({summary.rows_written:,} daily rows, "
        f"{summary.rows_skipped_unmatched:,} rows skipped as unmatched), "
        f"{summary.chunks_empty} empty (no downloads), "
        f"{summary.chunks_skipped} already had data.\n"
        f"Log: {logger.path}"
    )
    return 0


def _reconciliation_summary(conn) -> dict[str, int]:
    """Per-source totals from the typed tables, for the CLI's plain summary."""

    def scalar(sql: str) -> int:
        value = conn.execute(sql).fetchone()[0]
        return value or 0

    return {
        "megaphone_downloads": scalar(
            "SELECT SUM(downloads) FROM megaphone_episode_total"
        ),
        "megaphone_episodes": scalar("SELECT COUNT(*) FROM megaphone_episode_total"),
        "spotify_plays": scalar("SELECT SUM(plays) FROM spotify_show_daily"),
        "spotify_daily_rows": scalar("SELECT COUNT(*) FROM spotify_show_daily"),
        "episodes": scalar("SELECT COUNT(*) FROM episodes"),
    }


if __name__ == "__main__":
    sys.exit(main())
