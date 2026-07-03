"""T3.5 — Additivity evidence for the "Total Plays" tile (READ-ONLY analysis).

The dashboard wants a "Total Plays" tile. Whether it may sum Spotify plays on
top of Megaphone downloads depends on one factual question: are Spotify's plays
ALREADY inside Megaphone's download counts? Megaphone hosts the RSS feed, and
Spotify may or may not fetch/serve the show through it. If Spotify listening is
already counted inside Megaphone's downloads, adding the two double-counts the
same listens.

This script produces EVIDENCE ONLY — numbers, tables, and a machine-readable
JSON block — for the same episodes over the same days. It renders NO verdict and
writes NOTHING to the database or the spec. The additivity decision is made
upstream and reviewed with the project owner in plain language.

Four independent readings, all over the window where BOTH feeds have per-episode
daily data:
  1. Subset check — per episode-day, is Megaphone downloads >= Spotify plays?
     (If Spotify listens were inside Megaphone, that should hold almost always.)
  2. Magnitude ratio — show-level daily sums of plays vs downloads over time.
  3. Release-spike co-movement — per-episode correlation of the two daily series.
  4. Documentary evidence — the STREAMS column in Megaphone's manual export, and
     the Spotify feed's `hasPassthroughEnabled` flag.

Usage:
    uv run python scripts/additivity_analysis.py
    uv run python scripts/additivity_analysis.py --json           # default path
    uv run python scripts/additivity_analysis.py --json out.json  # explicit path
    uv run python scripts/additivity_analysis.py --exclude-recent-days 3

Read-only: opens the database with a file:...?mode=ro URI so it never disturbs
the live WAL-mode file the dashboard and pullers use. No network, stdlib only.

Vocabulary note (project gotcha): the Spotify connector's `starts` column is
what Spotify's own dashboard calls "plays"; `streams` is a different, larger
count. Additivity is about listens, so this analysis compares Megaphone
`downloads` against Spotify `starts` throughout.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sqlite3
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

# Allow running as a plain script (uv run python scripts/additivity_analysis.py)
# even when the pullers package is not installed into the environment.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pullers.db import default_db_path  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MEGAPHONE_SAMPLES_DIR = REPO_ROOT / "data" / "samples" / "megaphone"


def _display_path(path: Path) -> str:
    """Repo-relative path when possible, else the path as given (for tmp files)."""
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)

DEFAULT_PASSTHROUGH_FIXTURE = (
    REPO_ROOT / "data" / "samples" / "spotify_connector" / "03-metadata-show.json"
)
DEFAULT_ANALYSIS_DIR = REPO_ROOT / "data" / "analysis"

# Below this many overlapping episode-days there is not enough signal to read;
# the caller is told to wait for the Megaphone backfill to finish.
MIN_OVERLAP_EPISODE_DAYS = 30

# Release-spike co-movement: correlate the two daily series for the most recent
# episodes that have at least this many overlapping days, up to this many episodes.
CO_MOVEMENT_MIN_DAYS = 7
CO_MOVEMENT_MAX_EPISODES = 10

# Sentinel for "--json given with no path" -> use the dated default path.
_JSON_DEFAULT_SENTINEL = "__USE_DEFAULT_PATH__"


# ── Read-only DB access ──────────────────────────────────────────────────────


def connect_readonly(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open the database read-only (file:...?mode=ro), or fail with a fix.

    Uses a read-only URI so the analysis can never disturb the live WAL-mode
    database that the pullers write and the dashboard reads.
    """
    path = Path(db_path) if db_path is not None else default_db_path()
    if not path.exists():
        raise FileNotFoundError(
            f"Database file not found: {path}\n"
            "There is no data to analyse yet. Build it first with:\n"
            "  npm run db:migrate   (create the database)\n"
            "  npm run pipeline     (load the platform exports)\n"
            "then run this analysis again."
        )
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


# ── Pure statistics helpers (stdlib only, unit-testable without a DB) ─────────


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def stdev(values: list[float]) -> float | None:
    """Population standard deviation (spread), or None for <2 values."""
    if len(values) < 2:
        return None
    mu = sum(values) / len(values)
    variance = sum((v - mu) ** 2 for v in values) / len(values)
    return math.sqrt(variance)


def median(values: list[float | None]) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    n = len(vals)
    mid = n // 2
    if n % 2:
        return float(vals[mid])
    return (vals[mid - 1] + vals[mid]) / 2


def percentile(sorted_values: list[float], q: float) -> float | None:
    """Linear-interpolation percentile of an ALREADY-SORTED list. q in [0, 100]."""
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    k = (len(sorted_values) - 1) * (q / 100.0)
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return float(sorted_values[int(k)])
    return sorted_values[lo] * (hi - k) + sorted_values[hi] * (k - lo)


def summary_stats(values: list[float]) -> dict[str, float | None]:
    """min / p10 / p25 / median / mean / p75 / p90 / max of a value list."""
    if not values:
        keys = ("min", "p10", "p25", "median", "mean", "p75", "p90", "max")
        return dict.fromkeys(keys)
    ordered = sorted(values)
    return {
        "min": float(ordered[0]),
        "p10": percentile(ordered, 10),
        "p25": percentile(ordered, 25),
        "median": percentile(ordered, 50),
        "mean": sum(ordered) / len(ordered),
        "p75": percentile(ordered, 75),
        "p90": percentile(ordered, 90),
        "max": float(ordered[-1]),
    }


def pearson(xs: list[float], ys: list[float]) -> float | None:
    """Pearson correlation of two equal-length series, or None if undefined.

    Returns None when there are fewer than two paired points or when either
    series has zero variance (correlation is not defined for a flat line).
    """
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    denom = math.sqrt(sxx * syy)
    if denom == 0:
        return None
    return sxy / denom


# ── Data access ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PairedRow:
    """One episode-day where BOTH feeds report a number."""

    episode_id: int
    metric_date: str
    downloads: int
    starts: int


def detect_overlap_window(
    conn: sqlite3.Connection, exclude_recent_days: int
) -> tuple[str, str] | None:
    """Auto-detect [start, end] where both daily tables have data.

    start = the later of the two tables' first dates; end = the earlier of the
    two tables' last dates, then pulled back by `exclude_recent_days` because
    each source's freshest days are still settling. Returns None when either
    table is empty or the window collapses to nothing.
    """
    mega = conn.execute(
        "SELECT MIN(metric_date), MAX(metric_date) FROM megaphone_episode_daily"
    ).fetchone()
    spot = conn.execute(
        "SELECT MIN(metric_date), MAX(metric_date) FROM spotify_episode_daily"
    ).fetchone()
    if not mega or not spot or mega[0] is None or spot[0] is None:
        return None

    start = max(mega[0], spot[0])
    end_raw = min(mega[1], spot[1])
    end_date = date.fromisoformat(end_raw) - timedelta(days=exclude_recent_days)
    end = end_date.isoformat()
    if end < start:
        return None
    return start, end


def fetch_paired_rows(
    conn: sqlite3.Connection, start: str, end: str
) -> list[PairedRow]:
    """Inner-join the two daily tables on (episode_id, metric_date) in-window.

    Only episode-days where BOTH feeds report a number are returned (Spotify
    `starts` may be NULL — a NULL means "no data", not zero, so it is excluded).
    Every downstream reading operates on exactly this paired set, so the subset
    check, the ratio, and the correlations all describe the same comparison.
    """
    cursor = conn.execute(
        """
        SELECT m.episode_id, m.metric_date, m.downloads, s.starts
        FROM megaphone_episode_daily m
        JOIN spotify_episode_daily s
          ON s.episode_id = m.episode_id
         AND s.metric_date = m.metric_date
        WHERE m.metric_date BETWEEN ? AND ?
          AND s.starts IS NOT NULL
        ORDER BY m.episode_id, m.metric_date
        """,
        (start, end),
    )
    return [
        PairedRow(
            episode_id=row[0],
            metric_date=row[1],
            downloads=row[2],
            starts=row[3],
        )
        for row in cursor.fetchall()
    ]


def fetch_episode_meta(conn: sqlite3.Connection) -> dict[int, dict[str, str | None]]:
    """episode_id -> {title, release_date} for labelling the co-movement table."""
    cursor = conn.execute("SELECT id, title, release_date FROM episodes")
    return {
        row[0]: {"title": row[1], "release_date": row[2]} for row in cursor.fetchall()
    }


# ── Reading 1: subset check ──────────────────────────────────────────────────


def run_subset_test(rows: list[PairedRow]) -> dict:
    """Per episode-day and per episode-lifetime: does Megaphone contain Spotify?

    If Spotify listens were already inside Megaphone downloads, then downloads
    would be >= starts on essentially every episode-day. Days where starts
    exceed downloads are days Megaphone's number could NOT have contained.
    """
    diffs = [r.downloads - r.starts for r in rows]  # Megaphone minus Spotify
    violations = [d for d in diffs if d < 0]  # starts > downloads

    # Episode-lifetime aggregate: sum each side per episode over the window.
    per_episode: dict[int, dict[str, int]] = {}
    for r in rows:
        acc = per_episode.setdefault(r.episode_id, {"downloads": 0, "starts": 0})
        acc["downloads"] += r.downloads
        acc["starts"] += r.starts
    episodes_starts_gt_downloads = sum(
        1 for acc in per_episode.values() if acc["starts"] > acc["downloads"]
    )

    total_days = len(rows)
    total_eps = len(per_episode)
    return {
        "episode_days_total": total_days,
        "episodes_total": total_eps,
        "day_level": {
            "violations_starts_gt_downloads": len(violations),
            "violation_share": (len(violations) / total_days) if total_days else None,
            "diff_downloads_minus_starts": summary_stats([float(d) for d in diffs]),
        },
        "lifetime_level": {
            "episodes_starts_gt_downloads": episodes_starts_gt_downloads,
            "episode_share": (episodes_starts_gt_downloads / total_eps)
            if total_eps
            else None,
        },
    }


# ── Reading 2: magnitude ratio ───────────────────────────────────────────────


def run_magnitude_ratio(rows: list[PairedRow]) -> dict:
    """Show-level daily sums of plays vs downloads, overall and by month.

    A stable ratio well below 1 with frequent subset violations reads as two
    independent audiences; a ratio near or above 1 with no violations would be
    suspicious of inclusion. (Reading only — no threshold is applied here.)
    """
    # Per-day show-level sums.
    per_day: dict[str, dict[str, int]] = {}
    for r in rows:
        acc = per_day.setdefault(r.metric_date, {"downloads": 0, "starts": 0})
        acc["downloads"] += r.downloads
        acc["starts"] += r.starts

    total_starts = sum(acc["starts"] for acc in per_day.values())
    total_downloads = sum(acc["downloads"] for acc in per_day.values())

    # Group days into calendar months; report the aggregate month ratio plus
    # the mean and spread of the individual daily ratios inside the month.
    per_month: dict[str, list[str]] = {}
    for day in per_day:
        per_month.setdefault(day[:7], []).append(day)

    monthly = []
    for month in sorted(per_month):
        days = per_month[month]
        m_starts = sum(per_day[d]["starts"] for d in days)
        m_downloads = sum(per_day[d]["downloads"] for d in days)
        daily_ratios = [
            per_day[d]["starts"] / per_day[d]["downloads"]
            for d in days
            if per_day[d]["downloads"] > 0
        ]
        monthly.append(
            {
                "month": month,
                "days": len(days),
                "sum_starts": m_starts,
                "sum_downloads": m_downloads,
                "ratio": (m_starts / m_downloads) if m_downloads else None,
                "daily_ratio_mean": mean(daily_ratios),
                "daily_ratio_stdev": stdev(daily_ratios),
            }
        )

    return {
        "sum_starts": total_starts,
        "sum_downloads": total_downloads,
        "overall_ratio": (total_starts / total_downloads) if total_downloads else None,
        "monthly": monthly,
    }


# ── Reading 3: release-spike co-movement ─────────────────────────────────────


def run_co_movement(
    rows: list[PairedRow],
    episode_meta: dict[int, dict[str, str | None]],
    *,
    min_days: int = CO_MOVEMENT_MIN_DAYS,
    max_episodes: int = CO_MOVEMENT_MAX_EPISODES,
) -> dict:
    """Correlate the two daily series for the most recent well-covered episodes.

    Reports Pearson r on the raw levels AND on day-over-day changes, per episode
    plus the medians. IMPORTANT: high level-correlation alone is NOT evidence of
    double-counting — both series track the same underlying popularity, so they
    rise and fall together whether or not one contains the other.
    """
    by_episode: dict[int, list[PairedRow]] = {}
    for r in rows:
        by_episode.setdefault(r.episode_id, []).append(r)

    # Keep episodes with enough overlapping days, then take the most recent by
    # release date (unknown release dates sort last and are effectively skipped).
    eligible = [ep for ep, series in by_episode.items() if len(series) >= min_days]

    def release_key(ep: int) -> str:
        meta = episode_meta.get(ep) or {}
        return meta.get("release_date") or ""

    eligible.sort(key=release_key, reverse=True)
    chosen = eligible[:max_episodes]

    episodes = []
    for ep in chosen:
        series = sorted(by_episode[ep], key=lambda r: r.metric_date)
        downloads = [float(r.downloads) for r in series]
        starts = [float(r.starts) for r in series]
        # Day-over-day changes across consecutive available days.
        d_downloads = [b - a for a, b in zip(downloads, downloads[1:], strict=False)]
        d_starts = [b - a for a, b in zip(starts, starts[1:], strict=False)]
        meta = episode_meta.get(ep) or {}
        episodes.append(
            {
                "episode_id": ep,
                "title": meta.get("title"),
                "release_date": meta.get("release_date"),
                "n_days": len(series),
                "sum_downloads": int(sum(downloads)),
                "sum_starts": int(sum(starts)),
                "r_levels": pearson(downloads, starts),
                "r_deltas": pearson(d_downloads, d_starts),
            }
        )

    return {
        "min_days": min_days,
        "max_episodes": max_episodes,
        "episodes_considered": len(eligible),
        "episodes": episodes,
        "median_r_levels": median([e["r_levels"] for e in episodes]),
        "median_r_deltas": median([e["r_deltas"] for e in episodes]),
    }


# ── Reading 4: documentary evidence ──────────────────────────────────────────

# Columns in the Megaphone manual export that carry a streaming-like count. If
# every value is zero, the export is documenting that Spotify streaming is not
# in Megaphone's numbers.
_STREAM_LIKE_COLUMNS = ("STREAMS",)


def scan_streams_evidence(samples_dir: Path = DEFAULT_MEGAPHONE_SAMPLES_DIR) -> dict:
    """Report what the STREAMS-like column(s) hold in Megaphone's manual CSVs.

    Numbers in the export are quoted with thousands separators ("24,965"), so
    values are de-quoted and comma-stripped before summing.
    """
    files = []
    for csv_path in sorted(samples_dir.glob("*.csv")):
        with csv_path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            header = reader.fieldnames or []
            data_rows = list(reader)
        for column in _STREAM_LIKE_COLUMNS:
            if column not in header:
                continue
            rows_seen = 0
            nonzero = 0
            max_value = 0
            for row in data_rows:
                raw = (row.get(column) or "").replace(",", "").strip()
                if raw == "":
                    continue
                try:
                    value = int(raw)
                except ValueError:
                    continue
                rows_seen += 1
                if value != 0:
                    nonzero += 1
                max_value = max(max_value, value)
            files.append(
                {
                    "file": _display_path(csv_path),
                    "column": column,
                    "rows_with_value": rows_seen,
                    "nonzero_count": nonzero,
                    "max_value": max_value,
                    "all_zero": rows_seen > 0 and nonzero == 0,
                }
            )
    return {"files": files}


def read_passthrough_evidence(
    fixture_path: Path = DEFAULT_PASSTHROUGH_FIXTURE,
) -> dict:
    """Quote `hasPassthroughEnabled` (and the feed URL) from the Spotify metadata.

    Passthrough / the feed host are context for how Spotify serves the show; the
    value is reported verbatim, not interpreted.
    """
    if not fixture_path.exists():
        return {"fixture": str(fixture_path), "available": False}
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    return {
        "fixture": _display_path(fixture_path),
        "available": True,
        "hasPassthroughEnabled": data.get("hasPassthroughEnabled"),
        "feedUrl": data.get("feedUrl"),
    }


# ── Orchestration ────────────────────────────────────────────────────────────


def build_evidence(
    conn: sqlite3.Connection,
    *,
    exclude_recent_days: int,
    samples_dir: Path = DEFAULT_MEGAPHONE_SAMPLES_DIR,
    passthrough_fixture: Path = DEFAULT_PASSTHROUGH_FIXTURE,
) -> dict | None:
    """Assemble the full evidence object, or None if the overlap is too small.

    The two documentary readings (STREAMS column, passthrough flag) never depend
    on the database, so they are gathered regardless; a None return means the
    per-episode overlap is below MIN_OVERLAP_EPISODE_DAYS.
    """
    window = detect_overlap_window(conn, exclude_recent_days)
    if window is None:
        return None
    start, end = window

    rows = fetch_paired_rows(conn, start, end)
    if len(rows) < MIN_OVERLAP_EPISODE_DAYS:
        return None

    episode_meta = fetch_episode_meta(conn)
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "read_only": True,
        "note": (
            "Evidence only — no conclusion is drawn here. Spotify 'plays' = "
            "connector `starts`. Comparison is limited to episode-days where both "
            "feeds report a number."
        ),
        "overlap_window": {
            "start": start,
            "end": end,
            "excluded_recent_days": exclude_recent_days,
            "episode_days": len(rows),
            "episodes": len({r.episode_id for r in rows}),
        },
        "subset_test": run_subset_test(rows),
        "magnitude_ratio": run_magnitude_ratio(rows),
        "co_movement": run_co_movement(rows, episode_meta),
        "streams_zero_evidence": scan_streams_evidence(samples_dir),
        "spotify_passthrough": read_passthrough_evidence(passthrough_fixture),
    }


# ── Console rendering (plain language, no jargon, no verdict) ─────────────────


def _fmt(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "n/a"
    if digits == 0:
        return f"{value:,.0f}"
    return f"{value:,.{digits}f}"


def _pct(share: float | None) -> str:
    return "n/a" if share is None else f"{share * 100:.1f}%"


def format_console(evidence: dict) -> str:
    """Render the evidence as a labelled, non-coder-readable report."""
    w = evidence["overlap_window"]
    subset = evidence["subset_test"]
    ratio = evidence["magnitude_ratio"]
    comovement = evidence["co_movement"]
    streams = evidence["streams_zero_evidence"]
    passthrough = evidence["spotify_passthrough"]

    lines: list[str] = []
    bar = "=" * 80
    rule = "-" * 80
    lines.append(bar)
    lines.append("ADDITIVITY EVIDENCE — The ONE Thing")
    lines.append("Does Spotify listening appear to be inside Megaphone downloads?")
    lines.append(
        f"Generated {evidence['generated_at']}  |  READ-ONLY  |  "
        "numbers only, no conclusion drawn"
    )
    lines.append(bar)
    lines.append("")

    # Window.
    lines.append("OVERLAP WINDOW — days where BOTH feeds have per-episode data")
    lines.append(
        f"  {w['start']} -> {w['end']}   "
        f"(last {w['excluded_recent_days']} day(s) trimmed — freshest days settling)"
    )
    lines.append(
        f"  Episode-days compared: {w['episode_days']:,}   "
        f"across {w['episodes']:,} episode(s)"
    )
    lines.append(
        '  ("Spotify plays" = the connector\'s `starts` metric, which Spotify calls'
    )
    lines.append(
        "   plays. Megaphone downloads = IAB downloads across all listening apps.)"
    )
    lines.append("")

    # Reading 1.
    day = subset["day_level"]
    diff = day["diff_downloads_minus_starts"]
    life = subset["lifetime_level"]
    lines.append(rule)
    lines.append("TEST 1 — THE SUBSET CHECK  (the core reading)")
    lines.append(
        "  If Spotify listens were ALREADY inside Megaphone's download number, then"
    )
    lines.append(
        "  on almost every episode-day Megaphone downloads would be at least as big"
    )
    lines.append(
        "  as Spotify plays. Episode-days where plays are BIGGER than downloads are"
    )
    lines.append("  days Megaphone's number could not have contained.")
    lines.append("")
    viol = day["violations_starts_gt_downloads"]
    lines.append(
        f"  Episode-days where Spotify plays > Megaphone downloads: "
        f"{viol:,} of {subset['episode_days_total']:,} "
        f"({_pct(day['violation_share'])})"
    )
    lines.append("  Gap per episode-day (Megaphone downloads minus Spotify plays):")
    lines.append(f"      lowest    {_fmt(diff['min']):>10}")
    lines.append(f"      10th pct  {_fmt(diff['p10']):>10}")
    lines.append(f"      median    {_fmt(diff['median']):>10}")
    lines.append(f"      mean      {_fmt(diff['mean']):>10}")
    lines.append(f"      90th pct  {_fmt(diff['p90']):>10}")
    lines.append(f"      highest   {_fmt(diff['max']):>10}")
    lines.append("  (Negative = Spotify plays exceeded Megaphone downloads that day.)")
    lines.append("")
    lines.append("  At episode-lifetime level (summing each episode over the window):")
    lines.append(
        f"      Episodes whose total plays exceed total downloads: "
        f"{life['episodes_starts_gt_downloads']:,} of {subset['episodes_total']:,} "
        f"({_pct(life['episode_share'])})"
    )
    lines.append("")

    # Reading 2.
    lines.append(rule)
    lines.append("TEST 2 — MAGNITUDE RATIO  (how big is Spotify vs Megaphone?)")
    lines.append(
        f"  Over the whole window: {ratio['sum_starts']:,} Spotify plays vs "
        f"{ratio['sum_downloads']:,} Megaphone downloads"
    )
    overall = _fmt(ratio["overall_ratio"], 2)
    lines.append(f"      overall ratio (plays / downloads): {overall}")
    lines.append("  By month (aggregate ratio, plus the spread of daily ratios):")
    lines.append(
        f"      {'month':<9}{'plays':>12}{'downloads':>12}{'ratio':>8}"
        f"{'daily mean':>12}{'daily sd':>10}"
    )
    for m in ratio["monthly"]:
        lines.append(
            f"      {m['month']:<9}{m['sum_starts']:>12,}{m['sum_downloads']:>12,}"
            f"{_fmt(m['ratio'], 2):>8}{_fmt(m['daily_ratio_mean'], 2):>12}"
            f"{_fmt(m['daily_ratio_stdev'], 2):>10}"
        )
    lines.append("")

    # Reading 3.
    lines.append(rule)
    lines.append("TEST 3 — RELEASE-SPIKE CO-MOVEMENT  (do the series move together?)")
    lines.append(
        f"  The {len(comovement['episodes'])} most recent episode(s) with "
        f">= {comovement['min_days']} overlapping days "
        f"(of {comovement['episodes_considered']} eligible)."
    )
    lines.append(
        "  r = correlation (1.0 = move in lockstep). CAUTION: a high 'levels' r"
    )
    lines.append(
        "  alone is NOT evidence of double-counting — both series track the same"
    )
    lines.append(
        "  underlying popularity, so they rise and fall together either way."
    )
    lines.append("")
    lines.append(
        f"      {'episode':<40}{'days':>5}{'downloads':>11}{'plays':>9}"
        f"{'r(lvl)':>8}{'r(chg)':>8}"
    )
    for e in comovement["episodes"]:
        title = (e["title"] or f"episode {e['episode_id']}")[:38]
        r_lvl = _fmt(e["r_levels"], 2)
        r_chg = _fmt(e["r_deltas"], 2)
        lines.append(
            f"      {title:<40}{e['n_days']:>5}{e['sum_downloads']:>11,}"
            f"{e['sum_starts']:>9,}{r_lvl:>8}{r_chg:>8}"
        )
    lines.append(
        f"  Median r across these episodes — levels: "
        f"{_fmt(comovement['median_r_levels'], 2)}, "
        f"day-over-day changes: {_fmt(comovement['median_r_deltas'], 2)}"
    )
    lines.append("")

    # Reading 4.
    lines.append(rule)
    lines.append("TEST 4 — DOCUMENTARY EVIDENCE  (what the raw exports say)")
    if streams["files"]:
        for f in streams["files"]:
            state = "ALL ZERO" if f["all_zero"] else f"max {f['max_value']:,}"
            lines.append(
                f"  Megaphone export {f['file']}"
            )
            lines.append(
                f"      column {f['column']}: {f['rows_with_value']:,} rows, "
                f"{f['nonzero_count']:,} non-zero, {state}"
            )
    else:
        lines.append("  No Megaphone CSV export with a STREAMS column was found.")
    if passthrough.get("available"):
        lines.append(
            f"  Spotify feed metadata ({passthrough['fixture']}):"
        )
        lines.append(
            f"      hasPassthroughEnabled = {passthrough.get('hasPassthroughEnabled')}"
        )
        lines.append(f"      feedUrl = {passthrough.get('feedUrl')}")
    else:
        lines.append("  Spotify metadata fixture not found; passthrough flag unread.")
    lines.append("")
    lines.append(bar)
    lines.append(
        "Evidence complete. The additivity decision is made and reviewed separately."
    )
    lines.append(bar)
    return "\n".join(lines)


def _insufficient_data_message(
    conn: sqlite3.Connection, exclude_recent_days: int
) -> str:
    """Explain why there is not enough overlap, with the current data extent."""
    window = detect_overlap_window(conn, exclude_recent_days)
    mega = conn.execute(
        "SELECT MIN(metric_date), MAX(metric_date), COUNT(*) "
        "FROM megaphone_episode_daily"
    ).fetchone()
    detail = (
        f"Megaphone daily rows: {mega[2]:,} "
        f"(covering {mega[0]} -> {mega[1]})"
        if mega and mega[0] is not None
        else "Megaphone daily table is empty"
    )
    if window is None:
        overlap = "No overlapping window yet."
    else:
        overlap = (
            f"Overlap window {window[0]} -> {window[1]} has fewer than "
            f"{MIN_OVERLAP_EPISODE_DAYS} paired episode-days."
        )
    return (
        "Not enough overlapping data to analyse additivity yet.\n"
        f"  {detail}\n"
        f"  {overlap}\n"
        "The Megaphone daily-downloads backfill is still filling in post-migration\n"
        "days. Wait for it to finish (it extends toward yesterday), then re-run\n"
        "this analysis."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "READ-ONLY additivity evidence for the Total Plays tile: compares "
            "Megaphone downloads against Spotify plays for the same episodes over "
            "the same days. Prints evidence only — no conclusion drawn."
        )
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Database file (default: data/db/podcast.sqlite).",
    )
    parser.add_argument(
        "--exclude-recent-days",
        type=int,
        default=3,
        help=(
            "Trim this many days off the end of the overlap window because each "
            "source's freshest days are still settling (default: 3)."
        ),
    )
    parser.add_argument(
        "--json",
        nargs="?",
        const=_JSON_DEFAULT_SENTINEL,
        default=None,
        help=(
            "Also write the full evidence object as JSON. With no path, writes to "
            "data/analysis/additivity-evidence-<date>.json."
        ),
    )
    args = parser.parse_args(argv)

    if args.exclude_recent_days < 0:
        print("ERROR: --exclude-recent-days cannot be negative.", file=sys.stderr)
        return 1

    db_path = Path(args.db) if args.db else default_db_path()
    try:
        conn = connect_readonly(db_path)
    except FileNotFoundError as err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 1

    try:
        evidence = build_evidence(conn, exclude_recent_days=args.exclude_recent_days)
        if evidence is None:
            msg = _insufficient_data_message(conn, args.exclude_recent_days)
            print(msg, file=sys.stderr)
            return 1
    finally:
        conn.close()

    print(format_console(evidence))

    if args.json is not None:
        if args.json == _JSON_DEFAULT_SENTINEL:
            stamp = datetime.now(UTC).strftime("%Y-%m-%d")
            out_path = DEFAULT_ANALYSIS_DIR / f"additivity-evidence-{stamp}.json"
        else:
            out_path = Path(args.json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print(f"\nJSON evidence written to: {out_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
