"""Canonical full-rebuild pipeline (T1.8): one command, correct order.

THE CANONICAL PIPELINE ORDER (each stage depends on the ones before it):

    1. migrate         create/upgrade the schema        (node scripts/db-migrate.mjs)
    2. stage           copy every data/samples/ CSV -> raw_import_staging
    3. registry sync   Megaphone REST API -> shows + episodes + megaphone links
    4. matcher         link Spotify's ID-less rows -> registry episodes
    5. parsers         staging -> typed metric tables

Why this order — the dependencies are real, not arbitrary:
  - The PARSERS need the REGISTRY: the Megaphone per-episode parser attaches
    downloads to episodes via the exact-id links the registry sync writes, and
    the Spotify show-level parser needs the one show to exist.
  - The SPOTIFY per-episode parser needs the MATCHER: those export rows have no
    IDs, so only episodes the matcher has confidently linked receive their
    per-episode totals.
  - The MATCHER needs both the REGISTRY (episodes to match against) and STAGING
    (the Spotify rows to match).
Running the parsers before the registry/matcher simply skips the not-yet-linked
rows (counted, never guessed) — so a parser RE-RUN after linking is always safe
(every table upserts on its natural key).

IDEMPOTENCY (PRD Feature 1 AC-4): running the whole pipeline again must not
change the DATA. It does NOT, for the metric/registry tables — every write is an
upsert on a natural key, and staging skips files already staged. Two tables DO
grow on every run, ON PURPOSE: `sync_runs` (one heartbeat per registry sync) and
`ingestion_batches` (one provenance row per registry sync). That is provenance
working as designed, not a bug — so the idempotency check asserts the DATA tables
are byte-identical and reports the append-only audit tables separately.

Usage:
    npm run pipeline                     # full rebuild on the real database
    npm run pipeline -- --check-idempotent   # run twice, assert DATA counts match
    uv run python scripts/pipeline.py --db=/tmp/x.sqlite --check-idempotent

The registry sync makes LIVE Megaphone API calls (needs MEGAPHONE_API_TOKEN in
.env). Tests inject a fake client instead — this module never hits the network
on its own in a test.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from pullers import db  # noqa: E402
from pullers.matcher import run_matcher  # noqa: E402
from pullers.megaphone_api import (  # noqa: E402
    MegaphoneClient,
    load_megaphone_token,
    sync,
)
from pullers.parsers import parse_all  # noqa: E402
from pullers.staging import DEFAULT_SAMPLES_DIR, stage_all  # noqa: E402

# The idempotency contract: re-running the pipeline must leave these counts
# byte-identical (PRD F1 AC-4). Registry/metrics upsert; staging de-duplicates.
DATA_TABLES = [
    "shows",
    "episodes",
    "episode_platform_link",
    "raw_import_staging",
    "spotify_show_daily",
    "spotify_episode_daily",
    "spotify_episode_total",
    "megaphone_episode_daily",
    "megaphone_episode_total",
    "youtube_video_daily",
    "youtube_reach_daily",
    "youtube_retention_curve",
    "metric_definitions",
]

# Append-only provenance/heartbeat: these GROW by design (one row per registry
# sync), so they are reported but NOT part of the identical-count assertion.
AUDIT_TABLES = ["ingestion_batches", "sync_runs"]


@dataclass
class PipelineResult:
    """What one full pipeline run produced, for the CLI + the idempotency check."""

    migrated: list[str] = field(default_factory=list)
    staged_files: int = 0
    already_staged_files: int = 0
    registry_episodes: int = 0
    auto_matched: int = 0
    needs_review: int = 0
    files_parsed: int = 0
    rows_parsed: int = 0
    data_counts: dict[str, int] = field(default_factory=dict)
    audit_counts: dict[str, int] = field(default_factory=dict)


def table_counts(conn, tables: list[str]) -> dict[str, int]:
    """COUNT(*) for each named table (safe: names come from our own lists)."""
    counts: dict[str, int] = {}
    for table in tables:
        counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # noqa: S608
    return counts


def _run_migrate(db_path: Path) -> list[str]:
    """Apply migrations via the Node runner (the schema source of truth)."""
    result = subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "The schema migration step failed, so the pipeline stopped before "
            "touching any data.\n"
            f"Database: {db_path}\n"
            f"Migration output:\n{result.stdout}\n{result.stderr}"
        )
    # Lines like "applied 001_init.sql" tell us what ran (empty on a re-run).
    return [
        line.split("applied ", 1)[1].strip()
        for line in result.stdout.splitlines()
        if line.startswith("applied ")
    ]


def run_pipeline(
    db_path: Path,
    *,
    client: MegaphoneClient | None = None,
    token: str | None = None,
    samples_dir: Path | None = None,
    log_dir: Path | None = None,
    do_migrate: bool = True,
) -> PipelineResult:
    """Run the canonical pipeline end-to-end and return what it produced.

    client: inject a MegaphoneClient (tests pass a fake transport). When None,
    a real client is built from `token` (or MEGAPHONE_API_TOKEN via .env) — the
    token value is never printed or logged.
    """
    samples_dir = samples_dir or DEFAULT_SAMPLES_DIR
    result = PipelineResult()

    # 1. migrate
    if do_migrate:
        result.migrated = _run_migrate(db_path)

    if client is None:
        client = MegaphoneClient(token or load_megaphone_token())

    conn = db.connect(db_path)
    try:
        # 2. stage
        stage_results = stage_all(conn, samples_dir, source="all", log_dir=log_dir)
        result.staged_files = sum(1 for r in stage_results if r.status == "staged")
        result.already_staged_files = sum(
            1 for r in stage_results if r.status == "skipped_already_staged"
        )

        # 3. registry sync (live Megaphone API)
        sync_summary = sync(conn, client)
        result.registry_episodes = sync_summary["episodes_synced"]

        # 4. matcher
        match_report = run_matcher(conn, log_path=None)
        result.auto_matched = match_report.auto_matched
        result.needs_review = match_report.needs_review

        # 5. parsers (safe to re-run: every parser upserts on its natural key)
        parse_results = parse_all(conn, log_dir=log_dir)
        result.files_parsed = sum(1 for r in parse_results if r.status == "parsed")
        result.rows_parsed = sum(r.rows_written for r in parse_results)

        result.data_counts = table_counts(conn, DATA_TABLES)
        result.audit_counts = table_counts(conn, AUDIT_TABLES)
    finally:
        conn.close()
    return result


def check_idempotent(
    db_path: Path,
    *,
    client: MegaphoneClient | None = None,
    token: str | None = None,
    samples_dir: Path | None = None,
    log_dir: Path | None = None,
) -> tuple[bool, PipelineResult, PipelineResult]:
    """Run the FULL pipeline twice and compare DATA-table counts.

    Returns (is_idempotent, first_run, second_run). is_idempotent is True when
    every DATA table has the same count after both runs (the audit tables are
    expected to grow and are excluded from the comparison).
    """
    first = run_pipeline(
        db_path, client=client, token=token, samples_dir=samples_dir, log_dir=log_dir
    )
    second = run_pipeline(
        db_path, client=client, token=token, samples_dir=samples_dir, log_dir=log_dir
    )
    is_idempotent = first.data_counts == second.data_counts
    return is_idempotent, first, second


# ── CLI ──────────────────────────────────────────────────────────────────────


def _print_run(result: PipelineResult, label: str) -> None:
    print(f"[{label}]")
    if result.migrated:
        print(f"  migrated: applied {', '.join(result.migrated)}")
    else:
        print("  migrated: schema already up to date")
    print(
        f"  staged:   {result.staged_files} file(s) newly staged, "
        f"{result.already_staged_files} already staged"
    )
    print(f"  registry: {result.registry_episodes} episodes synced from Megaphone")
    print(
        f"  matcher:  {result.auto_matched} auto-matched, "
        f"{result.needs_review} in review queue"
    )
    print(
        f"  parsers:  {result.files_parsed} file(s) parsed, "
        f"{result.rows_parsed} typed row(s) written"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Run the canonical full-rebuild pipeline: migrate -> stage -> "
            "registry sync -> matcher -> parsers."
        )
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Database file (default: data/db/podcast.sqlite or $PODCAST_DB_PATH).",
    )
    parser.add_argument(
        "--check-idempotent",
        action="store_true",
        help="Run the whole pipeline TWICE and assert DATA-table counts match.",
    )
    parser.add_argument(
        "--samples-dir",
        default=None,
        help=f"Folder holding the exports (default: {DEFAULT_SAMPLES_DIR}).",
    )
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else db.default_db_path()
    samples_dir = Path(args.samples_dir) if args.samples_dir else None

    try:
        if args.check_idempotent:
            ok, first, second = check_idempotent(db_path, samples_dir=samples_dir)
            _print_run(first, "run 1 of 2")
            _print_run(second, "run 2 of 2")
            print()
            print("IDEMPOTENCY CHECK (data tables must be identical across runs):")
            for table in DATA_TABLES:
                a, b = first.data_counts[table], second.data_counts[table]
                flag = "OK " if a == b else "!! "
                print(f"  {flag}{table:<26} run1={a:<8} run2={b}")
            print()
            print("APPEND-ONLY AUDIT TABLES (grow by design — provenance, not a bug):")
            for table in AUDIT_TABLES:
                a, b = first.audit_counts[table], second.audit_counts[table]
                print(f"     {table:<26} run1={a:<8} run2={b}  (+{b - a})")
            print()
            if ok:
                print("RESULT: PASS — every data table is byte-identical across runs.")
                return 0
            print("RESULT: FAIL — a data table changed on the 2nd run (see !! above).")
            return 1

        result = run_pipeline(db_path, samples_dir=samples_dir)
        _print_run(result, "pipeline")
        print()
        print("Data-table counts:")
        for table, count in result.data_counts.items():
            print(f"  {table:<26} {count:,}")
        print("\nRun 'npm run health' for a plain-language summary you can verify.")
        return 0
    except (RuntimeError, ValueError, FileNotFoundError) as error:
        sys.stderr.write(f"Pipeline failed: {error}\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
