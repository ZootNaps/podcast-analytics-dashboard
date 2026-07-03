// Episode-level (episode analytics page) read queries (T4.1).
//
// Serves the design's Episode screen: the 8-tile KPI grid, daily trends, the
// publish-anchored launch timeline, YouTube engagement (incl. the CTR tile),
// platform distribution vs T20, per-source availability, and dual retention
// curves. This is where the two clocks matter most:
//
//   * WINDOW-RELATIVE (honor the timeframe): the download/view/play/listener
//     tiles, avg view duration, daily trends, engagement grid.
//   * PUBLISH-ANCHORED (fixed to release_date, never move with the selector):
//     launch Day 1/2/3/Week 1 and First 7 Days. These are computed from
//     release_date below and deliberately ignore the timeframe.

import type Database from "better-sqlite3";
import { seriesWithGaps, type SeriesPoint } from "../../metrics/gaps";
import { coverageForSource } from "../../metrics/coverage";
import { unitLabel } from "../../metrics/semantics";
import { addDays } from "../../metrics/dates";
import {
  MEGAPHONE_LIFETIME_SCALAR,
  SPOTIFY_PLAYS_LIFETIME_SCALAR,
} from "../../metrics/lifetime";
import {
  trailingCohort,
  trailingMedianBenchmark,
  median,
  type Benchmark,
} from "../../metrics/benchmark";
import { resolveTimeframe, todayIso, type DateRange, type Timeframe } from "./timeframe";
import { totalPlaysLabel, type CompositeLabel } from "./composite";
import { deltaVsPrevious } from "./series";
import { episodeRetention, type EpisodeRetention } from "./retention";
import { resolveShowId } from "./show";
import type { AvailabilityState, Delta } from "./types";

type Db = Database.Database;

// ── Episode header + link facts ──────────────────────────────────────────────

export interface EpisodeHeader {
  id: number;
  showId: number;
  title: string;
  episodeNumber: number | null;
  releaseDate: string | null;
  releaseDateStatus: string;
  durationS: number | null;
}

export function getEpisode(db: Db, episodeId: number): EpisodeHeader {
  const row = db
    .prepare(
      "SELECT id, show_id, title, episode_number, release_date, release_date_status, duration_s FROM episodes WHERE id = ?",
    )
    .get(episodeId) as
    | {
        id: number;
        show_id: number;
        title: string;
        episode_number: number | null;
        release_date: string | null;
        release_date_status: string;
        duration_s: number | null;
      }
    | undefined;
  if (!row) {
    throw new Error(
      `No episode with id ${episodeId}. The episode analytics query needs a valid ` +
        "episode id from the registry.",
    );
  }
  return {
    id: row.id,
    showId: row.show_id,
    title: row.title,
    episodeNumber: row.episode_number,
    releaseDate: row.release_date,
    releaseDateStatus: row.release_date_status,
    durationS: row.duration_s,
  };
}

function scalar(db: Db, sql: string, params: Record<string, unknown>): number {
  // .get() returns undefined when the query matches NO row — e.g. an episode
  // absent from a totals table (2 of 574 live episodes lack a Spotify total).
  // Treat no-row and NULL both as 0 so such episodes can never 500 the page
  // (same guard as show.ts's scalar; flagged during T4.4's build).
  const row = db.prepare(sql).get(params) as { v: number | null } | undefined;
  return row?.v ?? 0;
}

/** Whether a confirmed (needs_review = 0) link exists for a platform. */
function hasConfirmedLink(db: Db, episodeId: number, platform: string): boolean {
  const row = db
    .prepare(
      "SELECT 1 AS v FROM episode_platform_link WHERE episode_id = @id AND platform = @platform AND needs_review = 0 LIMIT 1",
    )
    .get({ id: episodeId, platform }) as { v: number } | undefined;
  return !!row;
}

// ── Window resolution for an episode ─────────────────────────────────────────

/** Earliest date an episode can have data: its release date (falls back to a floor). */
function episodeAllStart(ep: EpisodeHeader): string {
  return ep.releaseDate ?? "2017-01-01";
}

function episodeRange(ep: EpisodeHeader, tf: Timeframe, today: string): DateRange {
  const allStart = tf === "all" ? episodeAllStart(ep) : undefined;
  return resolveTimeframe(tf, { today, allStart });
}

// ── Availability map (four states per source) ────────────────────────────────

interface SourceAvail {
  table: string;
  platform: string;
  /** Extra "linked" signal for YouTube (a video id counts even without a link row). */
  videoIdColumn?: boolean;
}

const AVAIL_SOURCES: Record<string, SourceAvail> = {
  megaphone: { table: "megaphone_episode_daily", platform: "megaphone" },
  youtube: { table: "youtube_video_daily", platform: "youtube", videoIdColumn: true },
  spotify: { table: "spotify_episode_daily", platform: "spotify" },
  reach: { table: "youtube_reach_daily", platform: "youtube", videoIdColumn: true },
};

/** Global era start (earliest date any episode has data) for a source table. */
function sourceEraStart(db: Db, table: string): string | null {
  const row = db.prepare(`SELECT MIN(metric_date) AS lo FROM ${table}`).get() as {
    lo: string | null;
  };
  return row.lo;
}

function availabilityFor(
  db: Db,
  ep: EpisodeHeader,
  key: keyof typeof AVAIL_SOURCES,
  range: DateRange,
): AvailabilityState {
  const spec = AVAIL_SOURCES[key];
  let linked = hasConfirmedLink(db, ep.id, spec.platform);
  if (!linked && spec.videoIdColumn) {
    const yt = db
      .prepare("SELECT youtube_video_id FROM episodes WHERE id = ?")
      .get(ep.id) as { youtube_video_id: string | null } | undefined;
    linked = !!yt?.youtube_video_id;
  }
  if (!linked) return "not_on_platform";

  const inRange = scalar(
    db,
    `SELECT COUNT(*) AS v FROM ${spec.table} WHERE episode_id = @id AND metric_date BETWEEN @from AND @to`,
    { id: ep.id, ...range },
  );
  if (inRange > 0) return "ok";

  const ever = scalar(db, `SELECT COUNT(*) AS v FROM ${spec.table} WHERE episode_id = @id`, {
    id: ep.id,
  });
  if (ever > 0) return "no_data_yet"; // has data, just not in this window
  const eraStart = sourceEraStart(db, spec.table);
  if (ep.releaseDate && eraStart && ep.releaseDate < eraStart) return "pre_coverage";
  return "no_data_yet";
}

export type AvailabilityMap = Record<keyof typeof AVAIL_SOURCES, AvailabilityState>;

export function episodeAvailability(
  db: Db,
  episodeId: number,
  opts: { tf?: Timeframe; today?: string } = {},
): AvailabilityMap {
  const ep = getEpisode(db, episodeId);
  const today = opts.today ?? todayIso();
  const range = episodeRange(ep, opts.tf ?? "all", today);
  return {
    megaphone: availabilityFor(db, ep, "megaphone", range),
    youtube: availabilityFor(db, ep, "youtube", range),
    spotify: availabilityFor(db, ep, "spotify", range),
    reach: availabilityFor(db, ep, "reach", range),
  };
}

// ── Launch timeline (publish-anchored) ───────────────────────────────────────

/** Day offsets from release for each launch checkpoint (cumulative windows). */
const LAUNCH_CHECKPOINTS = [
  { key: "day1", label: "Day 1", offset: 0 },
  { key: "day2", label: "Day 2", offset: 1 },
  { key: "day3", label: "Day 3", offset: 2 },
  { key: "week1", label: "Week 1", offset: 6 },
] as const;

/** Cumulative Megaphone downloads for one episode from release through release+offset. */
function cumulativeDownloads(
  db: Db,
  episodeId: number,
  releaseDate: string,
  offset: number,
): number {
  return scalar(
    db,
    "SELECT COALESCE(SUM(downloads),0) AS v FROM megaphone_episode_daily WHERE episode_id = @id AND metric_date BETWEEN @from AND @to",
    { id: episodeId, from: releaseDate, to: addDays(releaseDate, offset) },
  );
}

export interface LaunchCheckpoint {
  key: string;
  label: string;
  value: number | null;
  /** Share of the Week 1 total (0..1); null when Week 1 is 0/unknown. */
  shareOfWeek1: number | null;
  benchmark: Benchmark;
  deltaVsT20: Delta;
}

export interface LaunchPanel {
  /** True when the episode predates Megaphone daily coverage — launch is unavailable. */
  preMigration: boolean;
  message: string | null;
  checkpoints: LaunchCheckpoint[];
}

/**
 * The launch performance timeline — cumulative Megaphone downloads at Day 1/2/3
 * and Week 1, PUBLISH-ANCHORED (fixed to release_date, never moved by the
 * timeframe selector). Benchmarks are the trailing-20 MEDIAN of cohort episodes'
 * cumulative downloads at the SAME offset, restricted to the same coverage era
 * (post-migration cohort episodes only — a pre-2024 episode has no Megaphone
 * launch data and must never zero-drag the median).
 */
export function episodeLaunch(db: Db, episodeId: number): LaunchPanel {
  const ep = getEpisode(db, episodeId);
  const megaEraStart = sourceEraStart(db, "megaphone_episode_daily");

  const preMigration =
    ep.releaseDate === null ||
    ep.releaseDateStatus !== "known" ||
    megaEraStart === null ||
    ep.releaseDate < megaEraStart;

  if (preMigration || ep.releaseDate === null) {
    return {
      preMigration: true,
      message:
        "Launch data not available for pre-migration episodes (Megaphone daily downloads begin at the April 2024 hosting migration).",
      checkpoints: LAUNCH_CHECKPOINTS.map((c) => ({
        key: c.key,
        label: c.label,
        value: null,
        shareOfWeek1: null,
        benchmark: emptyBenchmark(),
        deltaVsT20: { pct: null, direction: "flat" },
      })),
    };
  }

  // Same-coverage-era cohort: prior episodes that are themselves post-migration.
  const cohort = trailingCohort(db, { showId: ep.showId, subjectEpisodeId: ep.id });
  const eligible = cohort.episodes.filter(
    (c) => megaEraStart !== null && c.releaseDate >= megaEraStart,
  );

  const week1 = cumulativeDownloads(db, ep.id, ep.releaseDate, 6);

  const checkpoints: LaunchCheckpoint[] = LAUNCH_CHECKPOINTS.map((c) => {
    const value = cumulativeDownloads(db, ep.id, ep.releaseDate!, c.offset);
    const cohortValues = eligible.map((e) =>
      cumulativeDownloads(db, e.id, e.releaseDate, c.offset),
    );
    const benchValue = median(cohortValues);
    const benchmark: Benchmark = {
      value: benchValue,
      cohortSize: cohortValues.length,
      windowConsidered: cohort.windowConsidered,
      coverageNote:
        cohortValues.length === 0
          ? "No same-era episodes to benchmark this launch against yet."
          : `Median of ${cohortValues.length} same-era prior episodes at ${c.label}.`,
      windowLabel: "Trailing 20 episodes (median)",
    };
    return {
      key: c.key,
      label: c.label,
      value,
      shareOfWeek1: week1 > 0 ? value / week1 : null,
      benchmark,
      deltaVsT20: deltaVsPrevious(value, benchValue),
    };
  });

  return { preMigration: false, message: null, checkpoints };
}

function emptyBenchmark(): Benchmark {
  return {
    value: null,
    cohortSize: 0,
    windowConsidered: 0,
    coverageNote: "Not available.",
    windowLabel: "Trailing 20 episodes (median)",
  };
}

// ── KPI tiles ────────────────────────────────────────────────────────────────

export interface EpisodeTile {
  key: string;
  label: string;
  value: number | null;
  unit: string;
  /** True only for the labeled mixed-units composite (Total Plays). */
  mixedUnits?: boolean;
  /** True when the value is fixed to release_date and ignores the timeframe. */
  publishAnchored?: boolean;
}

export interface EpisodeTiles {
  tf: Timeframe;
  from: string;
  to: string;
  tiles: EpisodeTile[];
  totalPlays: CompositeLabel;
}

export function episodeTiles(
  db: Db,
  episodeId: number,
  opts: { tf: Timeframe; today?: string } = { tf: "all" },
): EpisodeTiles {
  const ep = getEpisode(db, episodeId);
  const today = opts.today ?? todayIso();
  const range = episodeRange(ep, opts.tf, today);
  const isAll = opts.tf === "all";
  const composite = totalPlaysLabel(db);

  const dl = isAll
    ? scalar(db, MEGAPHONE_LIFETIME_SCALAR, { id: ep.id })
    : scalar(db, "SELECT COALESCE(SUM(downloads),0) AS v FROM megaphone_episode_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to", { id: ep.id, ...range });
  const views = isAll
    ? scalar(db, "SELECT COALESCE(SUM(views),0) AS v FROM youtube_video_daily WHERE episode_id=@id", { id: ep.id })
    : scalar(db, "SELECT COALESCE(SUM(views),0) AS v FROM youtube_video_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to", { id: ep.id, ...range });
  const plays = isAll
    ? scalar(db, SPOTIFY_PLAYS_LIFETIME_SCALAR, { id: ep.id })
    : scalar(db, "SELECT COALESCE(SUM(starts),0) AS v FROM spotify_episode_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to", { id: ep.id, ...range });
  const total = dl + views + plays;

  const listeners = isAll
    ? nullableScalar(db, "SELECT audience_size AS v FROM spotify_episode_total WHERE episode_id=@id", { id: ep.id })
    : nullableScalar(db, "SELECT AVG(listeners) AS v FROM spotify_episode_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to AND listeners IS NOT NULL", { id: ep.id, ...range });

  const medianCompletion = nullableScalar(db, "SELECT median_completion_pct AS v FROM spotify_retention WHERE episode_id=@id", { id: ep.id });
  const avgDuration = avgViewDurationSeconds(db, ep.id, range);

  // First 7 Days = Week 1 cumulative downloads — publish-anchored, identical to
  // the launch panel's Week 1 (null for pre-migration episodes).
  const launch = episodeLaunch(db, episodeId);
  const first7 = launch.checkpoints.find((c) => c.key === "week1")?.value ?? null;

  const tiles: EpisodeTile[] = [
    { key: "total_plays", label: "Total Plays", value: total, unit: composite.unitLabel, mixedUnits: true },
    { key: "downloads", label: "Downloads", value: dl, unit: `${unitLabel(db, "megaphone", "downloads")} · incl. Apple` },
    { key: "views", label: "YouTube Views", value: views, unit: "YouTube views (Shorts excluded)" },
    { key: "spotify_plays", label: "Spotify Plays", value: plays, unit: unitLabel(db, "spotify", "plays") },
    { key: "spotify_listeners", label: "Spotify Listeners", value: listeners, unit: isAll ? "Spotify listeners (audience size)" : "Spotify listeners (daily avg)" },
    { key: "median_completion", label: "Median Completion", value: medianCompletion, unit: "% completed (Spotify)", publishAnchored: true },
    { key: "avg_view_duration", label: "Avg. View Duration", value: avgDuration, unit: "seconds (YouTube)" },
    { key: "first_7_days", label: "First 7 Days", value: first7, unit: unitLabel(db, "megaphone", "downloads"), publishAnchored: true },
  ];

  return { tf: opts.tf, from: range.from, to: range.to, tiles, totalPlays: composite };
}

function nullableScalar(db: Db, sql: string, params: Record<string, unknown>): number | null {
  const row = db.prepare(sql).get(params) as { v: number | null } | undefined;
  return row?.v ?? null;
}

function avgViewDurationSeconds(db: Db, episodeId: number, r: DateRange): number | null {
  const row = db
    .prepare(
      "SELECT COALESCE(SUM(estimated_minutes_watched),0) AS mins, COALESCE(SUM(views),0) AS views FROM youtube_video_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to",
    )
    .get({ id: episodeId, ...r }) as { mins: number; views: number };
  if (row.views === 0) return null;
  return (row.mins * 60) / row.views;
}

// ── Daily trends (podcast plays + YouTube views) ─────────────────────────────

export interface EpisodeDailyTrends {
  from: string;
  to: string;
  series: { key: "podcast" | "youtube"; label: string; points: SeriesPoint[] }[];
}

/**
 * The daily trends chart: two gap-aware series that sum to Total Plays —
 * "Podcast plays" (Megaphone downloads + Spotify starts, per day) and
 * "YouTube views". Podcast coverage is the union of the Megaphone and Spotify
 * episode spans (a day either source looked at is a true zero, not a gap).
 */
export function episodeDailyTrends(
  db: Db,
  episodeId: number,
  opts: { tf: Timeframe; today?: string } = { tf: "30d" },
): EpisodeDailyTrends {
  const ep = getEpisode(db, episodeId);
  const today = opts.today ?? todayIso();
  const range = episodeRange(ep, opts.tf, today);

  const mega = db
    .prepare(
      "SELECT metric_date AS date, downloads AS value FROM megaphone_episode_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to",
    )
    .all({ id: ep.id, ...range }) as { date: string; value: number }[];
  const starts = db
    .prepare(
      "SELECT metric_date AS date, starts AS value FROM spotify_episode_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to",
    )
    .all({ id: ep.id, ...range }) as { date: string; value: number | null }[];

  // Merge downloads + starts per date into "podcast plays".
  const byDate = new Map<string, number>();
  for (const m of mega) byDate.set(m.date, (byDate.get(m.date) ?? 0) + m.value);
  for (const s of starts) byDate.set(s.date, (byDate.get(s.date) ?? 0) + (s.value ?? 0));
  const podcastRows = [...byDate.entries()]
    .map(([date, value]) => ({ date, value }))
    .sort((a, b) => a.date.localeCompare(b.date));

  const podcastCoverage = [
    ...coverageForSource(db, { table: "megaphone_episode_daily", keyCol: "episode_id", syncSource: "megaphone_export" }, { keyVal: ep.id }),
    ...coverageForSource(db, { table: "spotify_episode_daily", keyCol: "episode_id", syncSource: "spotify" }, { keyVal: ep.id }),
  ];
  const youtubeRows = db
    .prepare(
      "SELECT metric_date AS date, views AS value FROM youtube_video_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to",
    )
    .all({ id: ep.id, ...range }) as { date: string; value: number }[];
  const youtubeCoverage = coverageForSource(
    db,
    { table: "youtube_video_daily", keyCol: "episode_id", syncSource: "youtube" },
    { keyVal: ep.id },
  );

  return {
    from: range.from,
    to: range.to,
    series: [
      {
        key: "podcast",
        label: "Podcast plays (downloads + Spotify)",
        points: seriesWithGaps({ from: range.from, to: range.to, rows: podcastRows, coverage: podcastCoverage }),
      },
      {
        key: "youtube",
        label: "YouTube views",
        points: seriesWithGaps({ from: range.from, to: range.to, rows: youtubeRows, coverage: youtubeCoverage }),
      },
    ],
  };
}

// ── Platform distribution vs T20 (lifetime) ──────────────────────────────────

export interface DistributionRow {
  source: "megaphone" | "youtube" | "spotify";
  label: string;
  unit: string;
  value: number;
  /** Share of the episode's mixed-units Total Plays (0..1). */
  share: number;
  benchmark: Benchmark;
  deltaVsT20: Delta;
}

export interface EpisodeDistribution {
  rows: DistributionRow[];
  total: number;
  totalPlays: CompositeLabel;
}

/**
 * Platform distribution vs the trailing-20 median. Uses LIFETIME per-episode
 * totals (a platform mix is a lifetime characteristic, so this panel does NOT
 * follow the timeframe selector — documented decision). Each source's benchmark
 * is the same-coverage-era T20 median of that per-episode total.
 */
export function episodeDistribution(db: Db, episodeId: number): EpisodeDistribution {
  const ep = getEpisode(db, episodeId);
  const dl = scalar(db, MEGAPHONE_LIFETIME_SCALAR, { id: ep.id });
  const views = scalar(db, "SELECT COALESCE(SUM(views),0) AS v FROM youtube_video_daily WHERE episode_id=@id", { id: ep.id });
  const plays = scalar(db, SPOTIFY_PLAYS_LIFETIME_SCALAR, { id: ep.id });
  const total = dl + views + plays;
  const share = (v: number): number => (total > 0 ? v / total : 0);

  const bench = (metric: "megaphone_downloads" | "youtube_views" | "spotify_plays") =>
    trailingMedianBenchmark(db, metric, { showId: ep.showId, subjectEpisodeId: ep.id });

  const rows: DistributionRow[] = [
    { source: "megaphone", label: "Megaphone", unit: `${unitLabel(db, "megaphone", "downloads")} · incl. Apple`, value: dl, share: share(dl), benchmark: bench("megaphone_downloads"), deltaVsT20: deltaVsPrevious(dl, bench("megaphone_downloads").value) },
    { source: "youtube", label: "YouTube", unit: "YouTube views", value: views, share: share(views), benchmark: bench("youtube_views"), deltaVsT20: deltaVsPrevious(views, bench("youtube_views").value) },
    { source: "spotify", label: "Spotify", unit: unitLabel(db, "spotify", "plays"), value: plays, share: share(plays), benchmark: bench("spotify_plays"), deltaVsT20: deltaVsPrevious(plays, bench("spotify_plays").value) },
  ];

  return { rows, total, totalPlays: totalPlaysLabel(db) };
}

// ── YouTube engagement (grid + CTR tile + score) ─────────────────────────────

export interface EngagementMetric {
  key: string;
  label: string;
  value: number;
  /** Rate vs views (0..1); null when views are 0. */
  rate: number | null;
  sourceTag: string;
}

export interface CtrTile {
  availability: AvailabilityState;
  /** Weighted CTR (0..1) over the last 28 days; null when no reach data. */
  ctr: number | null;
  impressions: number | null;
  /** Delta vs the trailing-20 median CTR, same-coverage-era; null while thin. */
  deltaVsT20: Delta;
  benchmark: Benchmark;
  /** 7-day-smoothed CTR sparkline for before/after thumbnail checks. */
  sparkline: number[];
  /** Freshest reach date (reach lags ~2 days behind other YouTube metrics). */
  lastUpdated: string | null;
}

export interface EngagementScore {
  /** Percentile (0..100) vs the trailing-20 cohort's total-engagement rate; null when thin. */
  score: number | null;
  band: "Poor" | "Fair" | "Good" | "Great" | "Unknown";
}

export interface EpisodeEngagement {
  availability: AvailabilityState;
  grid: EngagementMetric[];
  ctr: CtrTile;
  score: EngagementScore;
}

/**
 * YouTube engagement (audio apps report none). Grid metrics are summed over the
 * window; the CTR tile is the agreed treatment (28-day CTR + T20 delta at the
 * same episode age + 7-day-smoothed sparkline + impressions); the score is a
 * percentile vs the trailing-20 cohort's total-engagement rate.
 */
export function episodeEngagement(
  db: Db,
  episodeId: number,
  opts: { tf: Timeframe; today?: string } = { tf: "all" },
): EpisodeEngagement {
  const ep = getEpisode(db, episodeId);
  const today = opts.today ?? todayIso();
  const range = episodeRange(ep, opts.tf, today);
  const availability = availabilityFor(db, ep, "youtube", range);

  const agg = db
    .prepare(
      `SELECT COALESCE(SUM(views),0) AS views, COALESCE(SUM(likes),0) AS likes,
              COALESCE(SUM(comments),0) AS comments, COALESCE(SUM(shares),0) AS shares,
              COALESCE(SUM(subscribers_gained),0) AS subs
       FROM youtube_video_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to`,
    )
    .get({ id: ep.id, ...range }) as {
    views: number;
    likes: number;
    comments: number;
    shares: number;
    subs: number;
  };
  const totalEngagement = agg.likes + agg.comments + agg.shares;
  const rate = (v: number): number | null => (agg.views > 0 ? v / agg.views : null);

  const grid: EngagementMetric[] = [
    { key: "likes", label: "Likes", value: agg.likes, rate: rate(agg.likes), sourceTag: "YouTube" },
    { key: "comments", label: "Comments", value: agg.comments, rate: rate(agg.comments), sourceTag: "YouTube" },
    { key: "shares", label: "Shares", value: agg.shares, rate: rate(agg.shares), sourceTag: "YouTube" },
    { key: "subscribers", label: "New Subscribers", value: agg.subs, rate: rate(agg.subs), sourceTag: "YouTube" },
    { key: "total_engagement", label: "Total Engagement", value: totalEngagement, rate: rate(totalEngagement), sourceTag: "YouTube" },
  ];

  return {
    availability,
    grid,
    ctr: ctrTile(db, ep, today),
    score: engagementScore(db, ep),
  };
}

/** CTR over the trailing 28 days (impressions-weighted) + same-age T20 delta. */
function ctrTile(db: Db, ep: EpisodeHeader, today: string): CtrTile {
  const to = addDays(today, -1);
  const from = addDays(to, -27);
  const availability = availabilityFor(db, ep, "reach", { from, to });

  const agg = db
    .prepare(
      `SELECT COALESCE(SUM(impressions),0) AS impressions,
              SUM(impressions * impressions_ctr) AS weighted
       FROM youtube_reach_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to`,
    )
    .get({ id: ep.id, from, to }) as { impressions: number; weighted: number | null };
  const ctr = agg.impressions > 0 && agg.weighted !== null ? agg.weighted / agg.impressions : null;

  // 7-day-smoothed CTR sparkline over the 28-day window.
  const daily = db
    .prepare(
      "SELECT metric_date AS date, impressions, impressions_ctr AS ctr FROM youtube_reach_daily WHERE episode_id=@id AND metric_date BETWEEN @from AND @to ORDER BY metric_date",
    )
    .all({ id: ep.id, from, to }) as { date: string; impressions: number; ctr: number | null }[];
  const sparkline = smooth(daily.map((d) => d.ctr ?? 0), 7);

  const lastUpdatedRow = db
    .prepare("SELECT MAX(metric_date) AS d FROM youtube_reach_daily WHERE episode_id=@id", )
    .get({ id: ep.id }) as { d: string | null };

  // Same-coverage-era T20 median CTR (episodes that have reach data at all).
  const cohort = trailingCohort(db, { showId: ep.showId, subjectEpisodeId: ep.id });
  const cohortCtrs: number[] = [];
  for (const c of cohort.episodes) {
    const row = db
      .prepare(
        "SELECT SUM(impressions) AS imp, SUM(impressions * impressions_ctr) AS w FROM youtube_reach_daily WHERE episode_id=@id",
      )
      .get({ id: c.id }) as { imp: number | null; w: number | null };
    if (row.imp && row.imp > 0 && row.w !== null) cohortCtrs.push(row.w / row.imp);
  }
  const benchValue = median(cohortCtrs);
  const benchmark: Benchmark = {
    value: benchValue,
    cohortSize: cohortCtrs.length,
    windowConsidered: cohort.windowConsidered,
    coverageNote:
      cohortCtrs.length === 0
        ? "CTR benchmark thin — reach data is still accumulating."
        : `Median CTR of ${cohortCtrs.length} prior episodes with reach data.`,
    windowLabel: "Trailing 20 episodes (median)",
  };

  return {
    availability,
    ctr,
    impressions: agg.impressions > 0 ? agg.impressions : null,
    deltaVsT20: deltaVsPrevious(ctr, benchValue),
    benchmark,
    sparkline,
    lastUpdated: lastUpdatedRow.d,
  };
}

/** Simple trailing moving average of window `w` (edges use the available prefix). */
function smooth(values: readonly number[], w: number): number[] {
  return values.map((_, i) => {
    const start = Math.max(0, i - w + 1);
    const slice = values.slice(start, i + 1);
    return slice.reduce((a, b) => a + b, 0) / slice.length;
  });
}

/**
 * Percentile of the episode's LIFETIME total-engagement RATE vs the trailing-20
 * cohort's lifetime rates. Lifetime (not windowed) so a subject and its older
 * cohort are compared on the same footing — cohort episodes' data lives in their
 * own earlier weeks, so a shared window would wrongly return no cohort data.
 */
function engagementScore(db: Db, ep: EpisodeHeader): EngagementScore {
  const subjectRate = engagementRateLifetime(db, ep.id);
  if (subjectRate === null) return { score: null, band: "Unknown" };

  const cohort = trailingCohort(db, { showId: ep.showId, subjectEpisodeId: ep.id });
  const rates = cohort.episodes
    .map((c) => engagementRateLifetime(db, c.id))
    .filter((r): r is number => r !== null);
  if (rates.length === 0) return { score: null, band: "Unknown" };

  const below = rates.filter((r) => r < subjectRate).length;
  const score = (below / rates.length) * 100;
  const band =
    score >= 75 ? "Great" : score >= 50 ? "Good" : score >= 25 ? "Fair" : "Poor";
  return { score, band };
}

/** Lifetime total-engagement rate (likes+comments+shares over views) for an episode. */
function engagementRateLifetime(db: Db, episodeId: number): number | null {
  const agg = db
    .prepare(
      "SELECT COALESCE(SUM(views),0) AS views, COALESCE(SUM(likes),0)+COALESCE(SUM(comments),0)+COALESCE(SUM(shares),0) AS eng FROM youtube_video_daily WHERE episode_id=@id",
    )
    .get({ id: episodeId }) as { views: number; eng: number };
  if (agg.views === 0) return null;
  return agg.eng / agg.views;
}

// ── The full episode metrics bundle ──────────────────────────────────────────

export interface EpisodeMetrics {
  header: EpisodeHeader;
  tf: Timeframe;
  tiles: EpisodeTiles;
  dailyTrends: EpisodeDailyTrends;
  launch: LaunchPanel;
  distribution: EpisodeDistribution;
  engagement: EpisodeEngagement;
  availability: AvailabilityMap;
  retention: EpisodeRetention;
}

/**
 * The complete episode analytics bundle for the episode page (T4.2 wraps this in
 * /api/episodes/{id}/metrics). Window-relative panels honor `tf`; launch + First
 * 7 Days stay publish-anchored regardless.
 */
export function episodeMetrics(
  db: Db,
  episodeId: number,
  opts: { tf: Timeframe; today?: string } = { tf: "all" },
): EpisodeMetrics {
  const header = getEpisode(db, episodeId);
  // Ensure the episode belongs to a known show (validates registry wiring).
  resolveShowId(db, header.showId);
  const today = opts.today ?? todayIso();
  return {
    header,
    tf: opts.tf,
    tiles: episodeTiles(db, episodeId, { tf: opts.tf, today }),
    dailyTrends: episodeDailyTrends(db, episodeId, { tf: opts.tf, today }),
    launch: episodeLaunch(db, episodeId),
    distribution: episodeDistribution(db, episodeId),
    engagement: episodeEngagement(db, episodeId, { tf: opts.tf, today }),
    availability: episodeAvailability(db, episodeId, { tf: opts.tf, today }),
    retention: episodeRetention(db, episodeId),
  };
}
