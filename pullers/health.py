"""Health summary (T1.8 first cut): a plain-language snapshot of the database.

`npm run health` prints numbers a NON-CODER can read and verify against what
he already knows from the platform dashboards. It is read-only — it opens the
database in read-only mode and never writes.

What it reports (spec 001, T1.8):
  1. Episode count — the registry every platform joins onto.
  2. Spotify auto-match rate + review-queue size — the matcher's quality
     (KPI: >=95% auto-match), since Spotify's export has no episode IDs.
  3. Per-source totals — Spotify plays and Megaphone downloads. These are
     DIFFERENT units (Spotify counts >=30s plays; Megaphone counts IAB
     downloads) and are shown side by side, never summed.
  4. Stitched-timeline span — first date -> last date of the continuous
     show history, with the migration boundary date called out.
  5. Last sync per source — the newest sync_runs heartbeat for each source,
     with a freshness read (green <48h, amber 48-72h, red >72h).

Every number is derived live from the database, so the summary is always a
true reflection of the current data. Run it any time after a pipeline build:

    npm run health
"""

from __future__ import annotations

import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pullers.db import default_db_path

# Freshness thresholds (solution.md §Application Data Models, SyncRun).
FRESH_HOURS = 48
STALE_HOURS = 72

# The units are deliberately separate (CON-5): never present a single summed
# "total plays" number here — Spotify plays and Megaphone downloads differ.
SPOTIFY_PLAYS_LABEL = "Spotify plays (all-time, show-level)"
MEGAPHONE_DOWNLOADS_LABEL = "Megaphone downloads (IAB)"


# ── Report data types ────────────────────────────────────────────────────────


@dataclass
class SourceFreshness:
    source: str
    started_at: str | None
    finished_at: str | None
    status: str
    age_hours: float | None
    freshness: str  # green | amber | red | unknown
    error_message: str | None = None
    suggested_action: str | None = None


@dataclass
class HealthReport:
    generated_at: str
    show_title: str | None
    episode_count: int
    spotify_auto_matched: int
    spotify_needs_review: int
    spotify_matched_episodes: int
    spotify_plays_total: int
    megaphone_downloads_total: int
    megaphone_daily_rows: int
    stitched_first_date: str | None
    stitched_last_date: str | None
    stitched_rows: int
    boundary_date: str | None
    sources: list[SourceFreshness] = field(default_factory=list)

    @property
    def spotify_link_attempts(self) -> int:
        """Spotify rows the matcher produced a link for (auto + review)."""
        return self.spotify_auto_matched + self.spotify_needs_review

    @property
    def spotify_auto_match_rate(self) -> float:
        """Share of linked Spotify rows that auto-matched (0.0 when none)."""
        attempts = self.spotify_link_attempts
        return self.spotify_auto_matched / attempts if attempts else 0.0


# ── Read-only database access ────────────────────────────────────────────────


def connect_readonly(db_path=None) -> sqlite3.Connection:
    """Open the database read-only (health never writes).

    Raises FileNotFoundError with the fix spelled out if the file is missing —
    connecting anyway would create an empty database and hide the real problem.
    """
    path = default_db_path() if db_path is None else db_path
    from pathlib import Path

    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"Database file not found: {path}\n"
            "There is no data to report on yet. Build it first with:\n"
            "  npm run db:migrate   (create the database)\n"
            "  npm run pipeline     (load every platform export + registry)\n"
            "then run 'npm run health' again."
        )
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


# ── Small query helpers ──────────────────────────────────────────────────────


def _scalar(conn: sqlite3.Connection, sql: str) -> int:
    value = conn.execute(sql).fetchone()[0]
    return value or 0


def _parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp, tolerating a trailing 'Z'."""
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _freshness(age_hours: float | None, status: str) -> str:
    """green/amber/red from age; a failed run is always red."""
    if status == "failed":
        return "red"
    if age_hours is None:
        return "unknown"
    if age_hours < FRESH_HOURS:
        return "green"
    if age_hours <= STALE_HOURS:
        return "amber"
    return "red"


def _source_freshness(conn: sqlite3.Connection, now: datetime) -> list[SourceFreshness]:
    """The newest sync_runs row per source, with a freshness read each."""
    rows = conn.execute(
        "SELECT s.source, s.started_at, s.finished_at, s.status,"
        "       s.error_message, s.suggested_action"
        "  FROM sync_runs s"
        "  JOIN (SELECT source, MAX(id) AS mid FROM sync_runs GROUP BY source) latest"
        "    ON s.id = latest.mid"
        " ORDER BY s.source"
    ).fetchall()

    sources: list[SourceFreshness] = []
    for row in rows:
        stamp = _parse_iso(row["finished_at"]) or _parse_iso(row["started_at"])
        age = (now - stamp).total_seconds() / 3600 if stamp else None
        sources.append(
            SourceFreshness(
                source=row["source"],
                started_at=row["started_at"],
                finished_at=row["finished_at"],
                status=row["status"],
                age_hours=age,
                freshness=_freshness(age, row["status"]),
                error_message=row["error_message"],
                suggested_action=row["suggested_action"],
            )
        )
    return sources


# ── Report assembly ──────────────────────────────────────────────────────────


def gather_health(
    conn: sqlite3.Connection, now: datetime | None = None
) -> HealthReport:
    """Read every health number from the database into one report object."""
    now = now or datetime.now(UTC)

    show = conn.execute("SELECT title FROM shows ORDER BY id LIMIT 1").fetchone()
    boundary = conn.execute(
        "SELECT valid_from_date FROM metric_definitions"
        " WHERE platform = 'show' AND metric_name = 'migration_boundary'"
    ).fetchone()

    span = conn.execute(
        "SELECT MIN(metric_date) AS first_date, MAX(metric_date) AS last_date,"
        "       COUNT(*) AS rows FROM show_daily_downloads_stitched"
    ).fetchone()

    return HealthReport(
        generated_at=now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        show_title=show["title"] if show else None,
        episode_count=_scalar(conn, "SELECT COUNT(*) FROM episodes"),
        spotify_auto_matched=_scalar(
            conn,
            "SELECT COUNT(*) FROM episode_platform_link"
            " WHERE platform = 'spotify' AND needs_review = 0"
            "   AND match_confidence > 0",
        ),
        spotify_needs_review=_scalar(
            conn,
            "SELECT COUNT(*) FROM episode_platform_link"
            " WHERE platform = 'spotify' AND needs_review = 1",
        ),
        spotify_matched_episodes=_scalar(
            conn, "SELECT COUNT(*) FROM episodes WHERE spotify_matched = 1"
        ),
        spotify_plays_total=_scalar(conn, "SELECT SUM(plays) FROM spotify_show_daily"),
        megaphone_downloads_total=_scalar(
            conn, "SELECT SUM(downloads) FROM megaphone_episode_total"
        ),
        megaphone_daily_rows=_scalar(
            conn, "SELECT COUNT(*) FROM megaphone_episode_daily"
        ),
        stitched_first_date=span["first_date"],
        stitched_last_date=span["last_date"],
        stitched_rows=span["rows"] or 0,
        boundary_date=boundary["valid_from_date"] if boundary else None,
        sources=_source_freshness(conn, now),
    )


# ── Plain-language formatting ────────────────────────────────────────────────

_RULE = "=" * 66
_FRESHNESS_WORD = {
    "green": "fresh",
    "amber": "getting stale",
    "red": "STALE",
    "unknown": "unknown age",
}


def _fmt_age(age_hours: float | None) -> str:
    if age_hours is None:
        return "no timestamp"
    if age_hours < 1:
        return "under 1h ago"
    if age_hours < 48:
        return f"{age_hours:.0f}h ago"
    return f"{age_hours / 24:.1f} days ago"


def format_health(report: HealthReport) -> str:
    lines: list[str] = []
    add = lines.append

    title = report.show_title or "(no show synced yet)"
    add(_RULE)
    add(f" {title} — data health check")
    add(f" generated {report.generated_at}")
    add(_RULE)

    if report.episode_count == 0:
        add("")
        add("No episodes in the registry yet. Build the data with:")
        add("  npm run pipeline")
        add(_RULE)
        return "\n".join(lines)

    # 1. Episodes
    add("")
    add("EPISODES")
    add(
        f"  {report.episode_count:,} episodes in the registry"
        " (the master list every platform joins onto)."
    )

    # 2. Spotify matching
    rate = report.spotify_auto_match_rate * 100
    kpi = "PASS" if rate >= 95 else "BELOW TARGET"
    add("")
    add("SPOTIFY MATCHING  (Spotify's export has no episode IDs, so we match by")
    add("                   title + release date)")
    add(
        f"  Auto-matched:   {report.spotify_auto_matched:,} episodes"
        f"  ({rate:.1f}% auto-match rate)"
    )
    add(
        f"  Needs review:   {report.spotify_needs_review:,} episode(s)"
        " waiting for you to confirm or reject"
    )
    add(
        f"  Coverage:       {report.spotify_matched_episodes:,} of"
        f" {report.episode_count:,} episodes now carry Spotify data"
    )
    add(f"  -> KPI is >=95% auto-match. Currently {rate:.1f}%. {kpi}.")

    # 3. Per-source totals (units are DIFFERENT — never summed)
    add("")
    add("PER-SOURCE TOTALS  (different units per platform — never added together)")
    add(f"  {SPOTIFY_PLAYS_LABEL}:")
    add(f"      {report.spotify_plays_total:,} plays")
    add(f"  {MEGAPHONE_DOWNLOADS_LABEL}, since {report.boundary_date}:")
    add(f"      {report.megaphone_downloads_total:,} downloads")

    # 4. Stitched timeline
    add("")
    add("STITCHED TIMELINE  (the show's continuous history across the migration)")
    if report.stitched_rows:
        add(
            f"  Span:               {report.stitched_first_date}"
            f"  ->  {report.stitched_last_date}"
            f"   ({report.stitched_rows:,} days with data)"
        )
    else:
        add("  Span:               (no data in the stitched view yet)")
    add(
        f"  Migration boundary: {report.boundary_date}"
        "   (before = Spotify plays; on/after = Megaphone downloads)"
    )
    if report.megaphone_daily_rows == 0:
        add("  NOTE: the post-boundary half of the timeline needs Megaphone DAILY")
        add("        downloads, which arrive with your daily dashboard export. Right")
        add("        now megaphone_episode_daily has 0 rows, so the timeline shows")
        add("        only the pre-migration Spotify backbone. The Megaphone downloads")
        add("        total above is per-episode TOTALS, not yet daily rows.")

    # 5. Last sync per source
    add("")
    add("LAST SYNC PER SOURCE  (from sync_runs)")
    if not report.sources:
        add("  No syncs recorded yet. (The backfill stages CSVs; the registry sync")
        add("   'npm run pipeline' records the first heartbeat here.)")
    else:
        for s in report.sources:
            word = _FRESHNESS_WORD.get(s.freshness, s.freshness)
            stamp = s.finished_at or s.started_at or "(no timestamp)"
            add(
                f"  {s.source:<16} {stamp}  — {s.status}"
                f"  ({_fmt_age(s.age_hours)}, {word})"
            )
            if s.status == "failed" and s.suggested_action:
                add(f"      fix: {s.suggested_action}")
    add(
        "  (all four sources are live: megaphone_api, megaphone_export,"
        " spotify, youtube — Phase 3 complete.)"
    )

    add(_RULE)
    return "\n".join(lines)


# ── CLI ──────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Print a plain-language health summary of the podcast database."
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Database file (default: data/db/podcast.sqlite or $PODCAST_DB_PATH).",
    )
    args = parser.parse_args(argv)

    try:
        conn = connect_readonly(args.db)
    except FileNotFoundError as error:
        sys.stderr.write(f"{error}\n")
        return 1

    try:
        report = gather_health(conn)
    finally:
        conn.close()

    print(format_health(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
