// Show-level (overview page) read queries (T4.1).
//
// Serves the design's Overview screen: 8 KPI tiles, the plays-over-time chart
// (windowed 3-source series OR the all-time stitched monthly timeline), the
// platform breakdown, the Spotify followers panel, and the top-episodes table.
//
// UNIT DISCIPLINE (CON-5): every source is summed on its own; the only place
// three sources combine is the labeled mixed-units "Total Plays" composite.
// The stitched all-time timeline NEVER sums post-migration Spotify plays into
// downloads (double-count guard lives in the show_daily_downloads_stitched
// view); Total Plays all-time is the T3.5 additivity sum, computed here from the
// three raw all-time totals — never from the stitched sum plus Spotify (that
// would double-count the pre-boundary Spotify already inside the stitch).

import type Database from "better-sqlite3";
import { seriesWithGaps, type SeriesPoint } from "../../metrics/gaps";
import { coverageForSource } from "../../metrics/coverage";
import { annotationsInRange, unitLabel, type Annotation } from "../../metrics/semantics";
import { ageMatchedDownloadsBenchmark, trailingMedianBenchmark } from "../../metrics/benchmark";
import {
  MEGAPHONE_LIFETIME_BY_EPISODE,
  MEGAPHONE_LIFETIME_SCALAR,
  SPOTIFY_PLAYS_LIFETIME_BY_EPISODE,
  SPOTIFY_PLAYS_LIFETIME_SCALAR,
} from "../../metrics/lifetime";
import {
  resolveTimeframe,
  previousRange,
  todayIso,
  type DateRange,
  type Timeframe,
} from "./timeframe";
import { totalPlaysLabel, type CompositeLabel } from "./composite";
import { deltaVsPrevious, seriesForSparkline } from "./series";
import type { Delta } from "./types";

type Db = Database.Database;

interface DailyRow {
  date: string;
  value: number;
}

// ── Show resolution + shared spans ───────────────────────────────────────────

/** The single show's id (defaults to the lowest id when the caller omits it). */
export function resolveShowId(db: Db, showId?: number): number {
  if (showId !== undefined) return showId;
  const row = db.prepare("SELECT id FROM shows ORDER BY id LIMIT 1").get() as
    | { id: number }
    | undefined;
  if (!row) {
    throw new Error(
      "No show rows exist yet — run the registry sync (npm run pipeline) before " +
        "querying show-level metrics.",
    );
  }
  return row.id;
}

/** Earliest date the stitched timeline has data — the left edge of the "all" window. */
export function showAllStart(db: Db, showId: number): string | null {
  const row = db
    .prepare(
      "SELECT MIN(metric_date) AS lo FROM show_daily_downloads_stitched WHERE show_id = ?",
    )
    .get(showId) as { lo: string | null };
  return row.lo;
}

function rangeFor(db: Db, tf: Timeframe, showId: number, today: string): DateRange {
  const allStart = tf === "all" ? (showAllStart(db, showId) ?? today) : undefined;
  return resolveTimeframe(tf, { today, allStart });
}

// ── Windowed aggregate helpers (each source summed on its own) ───────────────

function scalar(
  db: Db,
  sql: string,
  params: Record<string, unknown> | DateRange,
): number {
  // .get() returns undefined when the query matches NO row (COALESCE only
  // helps when a row exists) — e.g. an episode absent from a totals table.
  // Treat no-row and NULL both as 0 so a partial-coverage episode can never
  // 500 a page (flagged during T4.3's validation).
  const row = db.prepare(sql).get(params as Record<string, unknown>) as
    | { v: number | null }
    | undefined;
  return row?.v ?? 0;
}

const sumMegaphoneDownloads = (db: Db, r: DateRange): number =>
  scalar(
    db,
    "SELECT COALESCE(SUM(downloads),0) AS v FROM megaphone_episode_daily WHERE metric_date BETWEEN @from AND @to",
    r,
  );

const sumYoutubeViews = (db: Db, r: DateRange): number =>
  scalar(
    db,
    "SELECT COALESCE(SUM(views),0) AS v FROM youtube_video_daily WHERE metric_date BETWEEN @from AND @to",
    r,
  );

const sumSpotifyShowPlays = (db: Db, showId: number, r: DateRange): number =>
  scalar(
    db,
    "SELECT COALESCE(SUM(plays),0) AS v FROM spotify_show_daily WHERE show_id = @showId AND metric_date BETWEEN @from AND @to",
    { showId, ...r },
  );

function avgSpotifyListeners(db: Db, showId: number, r: DateRange): number | null {
  const row = db
    .prepare(
      "SELECT AVG(audience) AS v FROM spotify_show_daily WHERE show_id = @showId AND metric_date BETWEEN @from AND @to AND audience IS NOT NULL",
    )
    .get({ showId, ...r }) as { v: number | null };
  return row.v;
}

const sumYoutubeWatchMinutes = (db: Db, r: DateRange): number =>
  scalar(
    db,
    "SELECT COALESCE(SUM(estimated_minutes_watched),0) AS v FROM youtube_video_daily WHERE metric_date BETWEEN @from AND @to",
    r,
  );

/** Weighted average view duration (seconds) over a range: total watch time / total views. */
function avgViewDurationSeconds(db: Db, r: DateRange): number | null {
  const row = db
    .prepare(
      "SELECT COALESCE(SUM(estimated_minutes_watched),0) AS mins, COALESCE(SUM(views),0) AS views FROM youtube_video_daily WHERE metric_date BETWEEN @from AND @to",
    )
    .get(r) as { mins: number; views: number };
  if (row.views === 0) return null;
  return (row.mins * 60) / row.views;
}

/** Latest known follower total on or before `date` (cumulative series). */
function currentFollowers(db: Db, showId: number, date: string): number | null {
  const row = db
    .prepare(
      "SELECT followers FROM spotify_followers_daily WHERE show_id = @showId AND metric_date <= @date AND followers IS NOT NULL ORDER BY metric_date DESC LIMIT 1",
    )
    .get({ showId, date }) as { followers: number | null } | undefined;
  return row?.followers ?? null;
}

/** Net follower change across a range (end level − start-of-window level). */
function followerNetChange(db: Db, showId: number, r: DateRange): number | null {
  const end = currentFollowers(db, showId, r.to);
  const before = currentFollowers(db, showId, addDaysLocal(r.from, -1));
  if (end === null || before === null) return null;
  return end - before;
}

// Local date add without pulling the whole dates module surface into callers.
function addDaysLocal(iso: string, n: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}

// ── All-time aggregates ──────────────────────────────────────────────────────

const allTimeDownloads = (db: Db): number =>
  scalar(db, "SELECT COALESCE(SUM(downloads),0) AS v FROM megaphone_episode_daily", {});
const allTimeSpotifyPlays = (db: Db, showId: number): number =>
  scalar(db, "SELECT COALESCE(SUM(plays),0) AS v FROM spotify_show_daily WHERE show_id = @showId", { showId });
const allTimeYoutubeViews = (db: Db): number =>
  scalar(db, "SELECT COALESCE(SUM(views),0) AS v FROM youtube_video_daily", {});
const allTimeWatchMinutes = (db: Db): number =>
  scalar(db, "SELECT COALESCE(SUM(estimated_minutes_watched),0) AS v FROM youtube_video_daily", {});

/**
 * All-time Total Plays — the T3.5 additivity sum: all-time Spotify plays +
 * all-time Megaphone downloads + all-time YouTube views. Equivalent to
 * (stitched pre-boundary Spotify) + (post-boundary downloads) + (post-boundary
 * Spotify) + views, but computed from the three raw totals so the stitched view
 * and Spotify are never both counted.
 */
export function totalPlaysAllTime(db: Db, showId: number): number {
  return allTimeDownloads(db) + allTimeSpotifyPlays(db, showId) + allTimeYoutubeViews(db);
}

// ── Daily series (for sparklines + the windowed timeline) ────────────────────

function dailySeries(
  db: Db,
  sql: string,
  params: Record<string, unknown> | DateRange,
): DailyRow[] {
  return db.prepare(sql).all(params as Record<string, unknown>) as DailyRow[];
}

const megaphoneDaily = (db: Db, r: DateRange): DailyRow[] =>
  dailySeries(
    db,
    "SELECT metric_date AS date, SUM(downloads) AS value FROM megaphone_episode_daily WHERE metric_date BETWEEN @from AND @to GROUP BY metric_date ORDER BY metric_date",
    r,
  );
const youtubeViewsDaily = (db: Db, r: DateRange): DailyRow[] =>
  dailySeries(
    db,
    "SELECT metric_date AS date, SUM(views) AS value FROM youtube_video_daily WHERE metric_date BETWEEN @from AND @to GROUP BY metric_date ORDER BY metric_date",
    r,
  );
const spotifyPlaysDaily = (db: Db, showId: number, r: DateRange): DailyRow[] =>
  dailySeries(
    db,
    "SELECT metric_date AS date, plays AS value FROM spotify_show_daily WHERE show_id = @showId AND metric_date BETWEEN @from AND @to ORDER BY metric_date",
    { showId, ...r },
  );

// ── KPI tiles ────────────────────────────────────────────────────────────────

export interface Kpi {
  key: string;
  label: string;
  value: number | null;
  unit: string;
  delta: Delta;
  sparkline: number[];
  /** Framing caption from the design (e.g. "all time", "daily avg", "since Mar 2024"). */
  caption: string;
  /** True only for the labeled mixed-units composite (Total Plays). */
  mixedUnits?: boolean;
}

export interface ShowKpis {
  tf: Timeframe;
  from: string;
  to: string;
  tiles: Kpi[];
  totalPlays: CompositeLabel;
}

/**
 * The 8 Overview KPI tiles for a timeframe. Window-relative values honor the
 * timeframe; deltas compare to the previous equal-length window (null for "all").
 */
export function showKpis(
  db: Db,
  opts: { tf: Timeframe; today?: string; showId?: number } = { tf: "7d" },
): ShowKpis {
  const today = opts.today ?? todayIso();
  const showId = resolveShowId(db, opts.showId);
  const range = rangeFor(db, opts.tf, showId, today);
  const prev = opts.tf === "all" ? null : previousRange(opts.tf, { today });
  const isAll = opts.tf === "all";
  const composite = totalPlaysLabel(db);

  const spotifyUnit = unitLabel(db, "spotify", "plays");
  const megaphoneUnit = unitLabel(db, "megaphone", "downloads");

  // Current-window source aggregates.
  const dl = isAll ? allTimeDownloads(db) : sumMegaphoneDownloads(db, range);
  const views = isAll ? allTimeYoutubeViews(db) : sumYoutubeViews(db, range);
  const plays = isAll ? allTimeSpotifyPlays(db, showId) : sumSpotifyShowPlays(db, showId, range);
  const total = isAll ? totalPlaysAllTime(db, showId) : dl + views + plays;
  const listeners = avgSpotifyListeners(db, showId, range);
  const followers = currentFollowers(db, showId, range.to);
  const followersChange = followerNetChange(db, showId, range);
  const watchHours = (isAll ? allTimeWatchMinutes(db) : sumYoutubeWatchMinutes(db, range)) / 60;
  const avgDuration = avgViewDurationSeconds(db, range);

  // Deltas vs previous window (windowed only).
  const delta = (cur: number | null, prevVal: number | null): Delta =>
    prev ? deltaVsPrevious(cur, prevVal) : { pct: null, direction: "flat" };

  const prevDl = prev ? sumMegaphoneDownloads(db, prev) : null;
  const prevViews = prev ? sumYoutubeViews(db, prev) : null;
  const prevPlays = prev ? sumSpotifyShowPlays(db, showId, prev) : null;
  const prevTotal = prev && prevDl !== null && prevViews !== null && prevPlays !== null
    ? prevDl + prevViews + prevPlays
    : null;
  const prevListeners = prev ? avgSpotifyListeners(db, showId, prev) : null;
  const prevFollowersChange = prev ? followerNetChange(db, showId, prev) : null;
  const prevWatchHours = prev ? sumYoutubeWatchMinutes(db, prev) / 60 : null;
  const prevAvgDuration = prev ? avgViewDurationSeconds(db, prev) : null;

  // Sparklines from each metric's daily series in the current window.
  const spark = (rows: DailyRow[]): number[] => seriesForSparkline(rows as SeriesPoint[]);
  const megaSpark = spark(megaphoneDaily(db, range));
  const viewsSpark = spark(youtubeViewsDaily(db, range));
  const playsSpark = spark(spotifyPlaysDaily(db, showId, range));

  const tiles: Kpi[] = [
    {
      key: "total_plays",
      label: "Total Plays",
      value: total,
      unit: composite.unitLabel,
      delta: delta(total, prevTotal),
      sparkline: megaSpark,
      caption: isAll ? "all time" : "this window",
      mixedUnits: true,
    },
    {
      key: "downloads",
      label: "Downloads",
      value: dl,
      unit: megaphoneUnit,
      delta: delta(dl, prevDl),
      sparkline: megaSpark,
      caption: isAll ? "since migration" : "this window",
    },
    {
      key: "youtube_views",
      label: "YouTube Views",
      value: views,
      unit: "YouTube views",
      delta: delta(views, prevViews),
      sparkline: viewsSpark,
      caption: isAll ? "since YouTube coverage" : "this window",
    },
    {
      key: "spotify_plays",
      label: "Spotify Plays",
      value: plays,
      unit: spotifyUnit,
      delta: delta(plays, prevPlays),
      sparkline: playsSpark,
      caption: isAll ? "since 2017" : "this window",
    },
    {
      key: "spotify_listeners",
      label: "Spotify Listeners",
      value: listeners,
      unit: "Spotify listeners (daily average)",
      delta: delta(listeners, prevListeners),
      sparkline: spark(
        dailySeries(
          db,
          "SELECT metric_date AS date, audience AS value FROM spotify_show_daily WHERE show_id = @showId AND metric_date BETWEEN @from AND @to AND audience IS NOT NULL ORDER BY metric_date",
          { showId, ...range },
        ),
      ),
      caption: "daily avg",
    },
    {
      key: "spotify_followers",
      label: "Spotify Followers",
      value: followers,
      unit: "Spotify followers",
      delta: delta(followersChange, prevFollowersChange),
      sparkline: spark(
        dailySeries(
          db,
          "SELECT metric_date AS date, followers AS value FROM spotify_followers_daily WHERE show_id = @showId AND metric_date BETWEEN @from AND @to AND followers IS NOT NULL ORDER BY metric_date",
          { showId, ...range },
        ),
      ),
      caption: "current total",
    },
    {
      key: "youtube_watch_hours",
      label: "YouTube Watch Hours",
      value: watchHours,
      unit: "hours watched",
      delta: delta(watchHours, prevWatchHours),
      sparkline: viewsSpark,
      caption: isAll ? "since YouTube coverage" : "this window",
    },
    {
      key: "avg_view_duration",
      label: "Avg. View Duration",
      value: avgDuration,
      unit: "seconds (avg view duration)",
      delta: delta(avgDuration, prevAvgDuration),
      sparkline: viewsSpark,
      caption: "current",
    },
  ];

  return { tf: opts.tf, from: range.from, to: range.to, tiles, totalPlays: composite };
}

// ── Plays-over-time timeline ─────────────────────────────────────────────────

export interface TimelineSeries {
  source: "megaphone" | "youtube" | "spotify";
  unit: string;
  points: SeriesPoint[];
  total: number;
}

export interface StitchedPoint {
  /** First day of the month (ISO), the monthly bucket the design plots. */
  month: string;
  value: number;
  source: string;
  unit: string;
}

export interface TimelineEra {
  source: string;
  label: string;
  start: string | null;
  end: string | null;
}

export type ShowTimeline =
  | {
      mode: "windowed";
      from: string;
      to: string;
      series: TimelineSeries[];
      /** Sum of the three plotted series — the chart's own total caption (mixed units). */
      plottedTotal: number;
      annotations: Annotation[];
    }
  | {
      mode: "stitched";
      from: string;
      to: string;
      boundary: string;
      points: StitchedPoint[];
      eras: TimelineEra[];
      /** Sum of the plotted stitched values (NOT the additivity Total Plays KPI). */
      plottedTotal: number;
      annotations: Annotation[];
    };

/**
 * The plays-over-time chart data. Windowed timeframes return three gap-aware
 * daily source series (the stacked/line chart); "all" returns the stitched
 * monthly timeline with the migration boundary + era coverage row.
 *
 * EXTENSION over solution.md /api/show/timeline (documented): the contract
 * specified a single stitched point list; the design also needs the windowed
 * 3-series mode, so this returns a discriminated union on `mode`.
 */
export function showTimeline(
  db: Db,
  opts: { tf: Timeframe; today?: string; showId?: number } = { tf: "7d" },
): ShowTimeline {
  const today = opts.today ?? todayIso();
  const showId = resolveShowId(db, opts.showId);
  const range = rangeFor(db, opts.tf, showId, today);
  const annotations = annotationsInRange(db, range.from, range.to);

  if (opts.tf !== "all") {
    const build = (
      source: "megaphone" | "youtube" | "spotify",
      rows: DailyRow[],
      unit: string,
      coverage: ReturnType<typeof coverageForSource>,
    ): TimelineSeries => {
      const points = seriesWithGaps({
        from: range.from,
        to: range.to,
        rows,
        coverage,
      });
      const total = rows.reduce((a, r) => a + r.value, 0);
      return { source, unit, points, total };
    };

    const series: TimelineSeries[] = [
      build(
        "megaphone",
        megaphoneDaily(db, range),
        unitLabel(db, "megaphone", "downloads"),
        coverageForSource(db, { table: "megaphone_episode_daily", syncSource: "megaphone_export" }),
      ),
      build(
        "youtube",
        youtubeViewsDaily(db, range),
        "YouTube views",
        coverageForSource(db, { table: "youtube_video_daily", syncSource: "youtube" }),
      ),
      build(
        "spotify",
        spotifyPlaysDaily(db, showId, range),
        unitLabel(db, "spotify", "plays"),
        coverageForSource(
          db,
          { table: "spotify_show_daily", keyCol: "show_id", syncSource: "spotify" },
          { keyVal: showId },
        ),
      ),
    ];
    const plottedTotal = series.reduce((a, s) => a + s.total, 0);
    return { mode: "windowed", from: range.from, to: range.to, series, plottedTotal, annotations };
  }

  // All-time: stitched monthly timeline from the view.
  const boundaryRow = db
    .prepare(
      "SELECT valid_from_date AS b FROM metric_definitions WHERE platform='show' AND metric_name='migration_boundary'",
    )
    .get() as { b: string } | undefined;
  const boundary = boundaryRow?.b ?? "2024-04-01";

  const monthly = db
    .prepare(
      `SELECT substr(metric_date,1,7) AS ym, source, unit_label AS unit, SUM(value) AS value
       FROM show_daily_downloads_stitched
       WHERE show_id = @showId AND metric_date BETWEEN @from AND @to
       GROUP BY ym, source, unit
       ORDER BY ym`,
    )
    .all({ showId, ...range }) as {
    ym: string;
    source: string;
    unit: string;
    value: number;
  }[];

  const points: StitchedPoint[] = monthly.map((m) => ({
    month: `${m.ym}-01`,
    value: m.value,
    source: m.source,
    unit: m.unit,
  }));
  const plottedTotal = points.reduce((a, p) => a + p.value, 0);

  const spotifySpan = db
    .prepare(
      "SELECT MIN(metric_date) AS lo, MAX(metric_date) AS hi FROM spotify_show_daily WHERE show_id = ? AND metric_date < ?",
    )
    .get(showId, boundary) as { lo: string | null; hi: string | null };
  const megaSpan = db
    .prepare(
      "SELECT MIN(metric_date) AS lo, MAX(metric_date) AS hi FROM megaphone_episode_daily WHERE metric_date >= ?",
    )
    .get(boundary) as { lo: string | null; hi: string | null };

  const eras: TimelineEra[] = [
    {
      source: "spotify_pre_migration",
      label: unitLabel(db, "spotify", "plays"),
      start: spotifySpan.lo,
      end: spotifySpan.hi,
    },
    {
      source: "megaphone_post_migration",
      label: unitLabel(db, "megaphone", "downloads"),
      start: megaSpan.lo,
      end: megaSpan.hi,
    },
  ];

  return {
    mode: "stitched",
    from: range.from,
    to: range.to,
    boundary,
    points,
    eras,
    plottedTotal,
    annotations,
  };
}

// ── Platform breakdown ───────────────────────────────────────────────────────

export interface BreakdownRow {
  source: "megaphone" | "youtube" | "spotify";
  label: string;
  unit: string;
  value: number;
  /** Share of the mixed-units Total Plays composite (0..1). */
  share: number;
}

export interface PlatformBreakdown {
  tf: Timeframe;
  rows: BreakdownRow[];
  total: number;
  totalPlays: CompositeLabel;
}

/** The platform-mix panel: each source's contribution to Total Plays (mixed units). */
export function platformBreakdown(
  db: Db,
  opts: { tf: Timeframe; today?: string; showId?: number } = { tf: "7d" },
): PlatformBreakdown {
  const today = opts.today ?? todayIso();
  const showId = resolveShowId(db, opts.showId);
  const range = rangeFor(db, opts.tf, showId, today);
  const isAll = opts.tf === "all";

  const dl = isAll ? allTimeDownloads(db) : sumMegaphoneDownloads(db, range);
  const views = isAll ? allTimeYoutubeViews(db) : sumYoutubeViews(db, range);
  const plays = isAll ? allTimeSpotifyPlays(db, showId) : sumSpotifyShowPlays(db, showId, range);
  const total = dl + views + plays;
  const share = (v: number): number => (total > 0 ? v / total : 0);

  const rows: BreakdownRow[] = [
    { source: "megaphone", label: "Megaphone (incl. Apple)", unit: unitLabel(db, "megaphone", "downloads"), value: dl, share: share(dl) },
    { source: "youtube", label: "YouTube", unit: "YouTube views", value: views, share: share(views) },
    { source: "spotify", label: "Spotify", unit: unitLabel(db, "spotify", "plays"), value: plays, share: share(plays) },
  ];

  return { tf: opts.tf, rows, total, totalPlays: totalPlaysLabel(db) };
}

// ── Spotify followers panel ──────────────────────────────────────────────────

export interface FollowersPanel {
  current: number | null;
  /** Net change across the requested window. */
  changeInWindow: number | null;
  /** Net change across the trailing 7 days (the design's "+92 this wk" pill). */
  weekChange: number | null;
  series: SeriesPoint[];
}

/** The Spotify followers card: current total, recent growth, and the daily series. */
export function showFollowers(
  db: Db,
  opts: { tf: Timeframe; today?: string; showId?: number } = { tf: "7d" },
): FollowersPanel {
  const today = opts.today ?? todayIso();
  const showId = resolveShowId(db, opts.showId);
  const range = rangeFor(db, opts.tf, showId, today);

  const rows = dailySeries(
    db,
    "SELECT metric_date AS date, followers AS value FROM spotify_followers_daily WHERE show_id = @showId AND metric_date BETWEEN @from AND @to AND followers IS NOT NULL ORDER BY metric_date",
    { showId, ...range },
  );
  const coverage = coverageForSource(
    db,
    { table: "spotify_followers_daily", keyCol: "show_id", syncSource: "spotify" },
    { keyVal: showId },
  );
  const series = seriesWithGaps({ from: range.from, to: range.to, rows, coverage });

  const weekRange: DateRange = { from: addDaysLocal(range.to, -6), to: range.to };
  return {
    current: currentFollowers(db, showId, range.to),
    changeInWindow: followerNetChange(db, showId, range),
    weekChange: followerNetChange(db, showId, weekRange),
    series,
  };
}

// ── Top episodes table ───────────────────────────────────────────────────────

export interface TopEpisodeRow {
  rank: number;
  episodeId: number;
  title: string;
  releaseDate: string | null;
  /** The value the table ranks + displays (downloads for windowed, Total Plays for all-time). */
  value: number;
  rankMetricUnit: string;
  /** Source shares for the mix bar (megaphone/youtube/spotify), each 0..1. */
  sourceMix: { megaphone: number; youtube: number; spotify: number };
  /**
   * Windowed views: the episode's cumulative downloads-so-far vs the T20
   * median at the SAME age (a 7-day slice must never be compared to lifetime
   * medians — that math guarantees every row reads down 80-95%). All-time
   * view: lifetime Total Plays vs the T20 lifetime median.
   */
  deltaVsT20: Delta;
  benchmarkValue: number | null;
}

export interface TopEpisodes {
  tf: Timeframe;
  rankBy: "downloads" | "total_plays";
  rows: TopEpisodeRow[];
}

/**
 * The top-episodes table. All-time ranks by Total Plays (design-review pin);
 * windowed ranks by downloads-in-window (the visible column). Each row carries
 * its source mix and a delta vs the trailing-20 median (same-coverage-era).
 */
export function topEpisodes(
  db: Db,
  opts: { tf: Timeframe; today?: string; showId?: number; limit?: number } = { tf: "7d" },
): TopEpisodes {
  const today = opts.today ?? todayIso();
  const showId = resolveShowId(db, opts.showId);
  const range = rangeFor(db, opts.tf, showId, today);
  const limit = opts.limit ?? 5;
  const isAll = opts.tf === "all";
  const rankBy = isAll ? "total_plays" : "downloads";

  // Per-episode values for the ranking metric.
  const ranked = isAll
    ? (db
        .prepare(
          `SELECT e.id AS episode_id, e.title, e.release_date,
                  (COALESCE(mt.value,0) + COALESCE(st.value,0) + COALESCE(yv.views,0)) AS value
           FROM episodes e
           LEFT JOIN (${MEGAPHONE_LIFETIME_BY_EPISODE}) mt ON mt.episode_id = e.id
           LEFT JOIN (${SPOTIFY_PLAYS_LIFETIME_BY_EPISODE}) st ON st.episode_id = e.id
           LEFT JOIN (SELECT episode_id, SUM(views) AS views FROM youtube_video_daily GROUP BY episode_id) yv ON yv.episode_id = e.id
           WHERE e.show_id = @showId
           ORDER BY value DESC, e.release_date DESC, e.id DESC
           LIMIT @limit`,
        )
        .all({ showId, limit }) as { episode_id: number; title: string; release_date: string | null; value: number }[])
    : (db
        .prepare(
          `SELECT e.id AS episode_id, e.title, e.release_date,
                  COALESCE(SUM(m.downloads),0) AS value
           FROM episodes e
           JOIN megaphone_episode_daily m ON m.episode_id = e.id AND m.metric_date BETWEEN @from AND @to
           WHERE e.show_id = @showId
           GROUP BY e.id
           ORDER BY value DESC, e.release_date DESC, e.id DESC
           LIMIT @limit`,
        )
        .all({ showId, ...range, limit }) as { episode_id: number; title: string; release_date: string | null; value: number }[]);

  const rows: TopEpisodeRow[] = ranked.map((r, i) => {
    const mix = episodeSourceMix(db, r.episode_id);
    // All-time: lifetime vs lifetime median is consistent. Windowed: the row
    // value is a window slice, so the delta instead compares the episode's
    // cumulative downloads against the T20 median at the same age.
    const { current, benchmarkValue } = isAll
      ? (() => {
          const b = trailingMedianBenchmark(db, "total_plays", {
            showId,
            subjectEpisodeId: r.episode_id,
          });
          return { current: r.value as number | null, benchmarkValue: b.value };
        })()
      : (() => {
          const am = ageMatchedDownloadsBenchmark(db, {
            showId,
            subjectEpisodeId: r.episode_id,
            today,
          });
          return { current: am.subjectValue, benchmarkValue: am.benchmark.value };
        })();
    return {
      rank: i + 1,
      episodeId: r.episode_id,
      title: r.title,
      releaseDate: r.release_date,
      value: r.value,
      rankMetricUnit: isAll ? totalPlaysLabel(db).unitLabel : unitLabel(db, "megaphone", "downloads"),
      sourceMix: mix,
      deltaVsT20: deltaVsPrevious(current, benchmarkValue),
      benchmarkValue,
    };
  });

  return { tf: opts.tf, rankBy, rows };
}

/** Lifetime source-mix shares for one episode (megaphone/youtube/spotify), each 0..1. */
function episodeSourceMix(
  db: Db,
  episodeId: number,
): { megaphone: number; youtube: number; spotify: number } {
  const dl = scalar(db, MEGAPHONE_LIFETIME_SCALAR, { id: episodeId });
  const plays = scalar(db, SPOTIFY_PLAYS_LIFETIME_SCALAR, { id: episodeId });
  const views = scalar(db, "SELECT COALESCE(SUM(views),0) AS v FROM youtube_video_daily WHERE episode_id = @id", { id: episodeId });
  const total = dl + plays + views;
  if (total === 0) return { megaphone: 0, youtube: 0, spotify: 0 };
  return { megaphone: dl / total, youtube: views / total, spotify: plays / total };
}
