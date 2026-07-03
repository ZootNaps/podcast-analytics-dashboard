// Trailing-20-episode benchmark scaffold (T1.7) — PRD F5.
//
// "Platform benchmarks are trailing-20-full-length-episode averages per
// platform, window labeled in the UI." An episode's numbers are compared
// against the show's own recent baseline: the average of the most recent 20
// full-length episodes.
//
// "Full-length" today means every row in the episodes table: YouTube Shorts
// are filtered OUT at the video→episode mapping layer and never become
// episodes (solution.md, PRD F6). If a duration-based backstop lands later,
// it belongs in the WHERE clause built below.
//
// Per-episode lifetime metrics are summed from the NIGHTLY daily tables (see
// lib/metrics/lifetime.ts for why the *_episode_total snapshots must not be
// read). Add new metrics to METRIC_SOURCES — each entry is a whitelisted
// subquery, never caller-supplied SQL.

import type Database from "better-sqlite3";
import { addDays, assertIsoDate } from "./dates";
import {
  MEGAPHONE_LIFETIME_BY_EPISODE,
  SPOTIFY_PLAYS_LIFETIME_BY_EPISODE,
  SPOTIFY_STREAMS_LIFETIME_BY_EPISODE,
} from "./lifetime";

type Db = Database.Database;

export const DEFAULT_BENCHMARK_WINDOW = 20;

/**
 * Whitelisted per-episode metric sources. Each subquery yields
 * (episode_id, value) — one row per episode at most.
 */
const METRIC_SOURCES = {
  megaphone_downloads: MEGAPHONE_LIFETIME_BY_EPISODE,
  spotify_plays: SPOTIFY_PLAYS_LIFETIME_BY_EPISODE,
  spotify_streams: SPOTIFY_STREAMS_LIFETIME_BY_EPISODE,
  youtube_views:
    "SELECT episode_id, SUM(views) AS value FROM youtube_video_daily GROUP BY episode_id",
} as const;

export type BenchmarkMetric = keyof typeof METRIC_SOURCES;

export interface BenchmarkResult {
  /** Mean over the window's episodes that HAVE data; null when none do (never a fake 0). */
  average: number | null;
  /** How many episodes fell inside the trailing window (≤ the window size). */
  episodesConsidered: number;
  /** How many of those actually had a value for this metric. */
  episodesWithData: number;
  /** Ready-made UI label, e.g. "Trailing 20 full-length episodes" (PRD F5: label the window). */
  windowLabel: string;
}

export interface BenchmarkOptions {
  showId: number;
  /** Window size; defaults to the PRD's trailing 20. */
  count?: number;
  /** Exclude the episode being compared, so it isn't averaged against itself. */
  excludeEpisodeId?: number;
  /** Benchmark "as of" a date: only episodes released on or before it. */
  onOrBeforeDate?: string;
}

/**
 * Average `metric` over the show's trailing `count` most recent episodes.
 *
 * Episodes with unreliable dates (release_date_status != 'known' or NULL
 * release_date — the epoch-zero artifacts) never enter the window: a
 * benchmark ordered by dates we don't trust would be silently wrong.
 */
export function trailingAverage(
  db: Db,
  metric: BenchmarkMetric,
  options: BenchmarkOptions,
): BenchmarkResult {
  const source = METRIC_SOURCES[metric];
  if (!source) {
    throw new Error(
      `Unknown benchmark metric "${String(metric)}". Valid metrics are: ` +
        `${Object.keys(METRIC_SOURCES).join(", ")}. Add new ones to METRIC_SOURCES ` +
        "in lib/metrics/benchmark.ts (whitelisted subqueries only).",
    );
  }
  const count = options.count ?? DEFAULT_BENCHMARK_WINDOW;
  if (options.onOrBeforeDate !== undefined) {
    assertIsoDate(options.onOrBeforeDate, "onOrBeforeDate");
  }

  const rows = db
    .prepare(
      `SELECT e.id AS episode_id, m.value AS value
       FROM episodes e
       LEFT JOIN (${source}) m ON m.episode_id = e.id
       WHERE e.show_id = @showId
         AND e.release_date_status = 'known'
         AND e.release_date IS NOT NULL
         AND (@onOrBeforeDate IS NULL OR e.release_date <= @onOrBeforeDate)
         AND (@excludeEpisodeId IS NULL OR e.id <> @excludeEpisodeId)
       ORDER BY e.release_date DESC, e.id DESC
       LIMIT @count`,
    )
    .all({
      showId: options.showId,
      onOrBeforeDate: options.onOrBeforeDate ?? null,
      excludeEpisodeId: options.excludeEpisodeId ?? null,
      count,
    }) as { episode_id: number; value: number | null }[];

  const values = rows
    .map((r) => r.value)
    .filter((v): v is number => v !== null && v !== undefined);

  return {
    average: values.length === 0 ? null : values.reduce((a, b) => a + b, 0) / values.length,
    episodesConsidered: rows.length,
    episodesWithData: values.length,
    windowLabel: `Trailing ${count} full-length episodes`,
  };
}

// ── Trailing-20 MEDIAN benchmark (T4.1) ──────────────────────────────────────
//
// The design and PRD F5 specify a trailing-20-episode MEDIAN, not the mean the
// scaffold above computes (design README: "Benchmark = trailing-20-episode
// median (T20)"). The median resists a single viral or dead episode dragging the
// baseline. Two rules make it honest:
//
//   1. RELEASE-ORDER COHORT — the 20 episodes released immediately BEFORE the
//      subject (excluding the subject), by release order, fewer for a young show.
//   2. SAME-COVERAGE-ERA — a cohort episode contributes to a per-source median
//      ONLY where it actually has that source's data. A 2023 episode has no
//      Megaphone launch data, so it must never zero-drag a 2026 episode's launch
//      benchmark. cohortSize reports how many actually contributed.

/** Median of a numeric list; null when empty. Average of the two middles for even counts. */
export function median(nums: readonly number[]): number | null {
  if (nums.length === 0) return null;
  const sorted = [...nums].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

export interface CohortEpisode {
  id: number;
  releaseDate: string;
}

export interface Cohort {
  /** The ≤count episodes released immediately before the subject, newest first. */
  episodes: CohortEpisode[];
  /** How many episodes fell inside the trailing window (≤ count). */
  windowConsidered: number;
}

/**
 * The trailing cohort for a subject episode: up to `count` reliably-dated
 * episodes of the same show released strictly before it, in reverse release
 * order (ties broken by id). Excludes the subject and any unknown-date artifact.
 */
export function trailingCohort(
  db: Db,
  opts: { showId: number; subjectEpisodeId: number; count?: number },
): Cohort {
  const count = opts.count ?? DEFAULT_BENCHMARK_WINDOW;
  const subject = db
    .prepare(
      "SELECT release_date, release_date_status FROM episodes WHERE id = @id AND show_id = @showId",
    )
    .get({ id: opts.subjectEpisodeId, showId: opts.showId }) as
    | { release_date: string | null; release_date_status: string }
    | undefined;

  if (!subject) {
    throw new Error(
      `Cannot build a trailing cohort: no episode id ${opts.subjectEpisodeId} in ` +
        `show ${opts.showId}. Check the episode id passed to the benchmark.`,
    );
  }
  // A subject with no reliable date has no defined "release order", so it has no
  // cohort — the caller renders the benchmark as unavailable.
  if (subject.release_date === null || subject.release_date_status !== "known") {
    return { episodes: [], windowConsidered: 0 };
  }

  const rows = db
    .prepare(
      `SELECT id, release_date FROM episodes
       WHERE show_id = @showId
         AND release_date_status = 'known'
         AND release_date IS NOT NULL
         AND id <> @subjectId
         AND ( release_date < @subjectDate
               OR (release_date = @subjectDate AND id < @subjectId) )
       ORDER BY release_date DESC, id DESC
       LIMIT @count`,
    )
    .all({
      showId: opts.showId,
      subjectId: opts.subjectEpisodeId,
      subjectDate: subject.release_date,
      count,
    }) as { id: number; release_date: string }[];

  return {
    episodes: rows.map((r) => ({ id: r.id, releaseDate: r.release_date })),
    windowConsidered: rows.length,
  };
}

/**
 * Per-episode LIFETIME metric sources for median benchmarks (distribution rows,
 * top-episodes deltas). Each subquery yields (episode_id, value); an episode
 * absent here has no data for that source and is excluded from its median
 * (same-coverage-era rule). `total_plays` is the labeled mixed-units composite.
 */
const EPISODE_TOTAL_SOURCES = {
  megaphone_downloads: MEGAPHONE_LIFETIME_BY_EPISODE,
  spotify_plays: SPOTIFY_PLAYS_LIFETIME_BY_EPISODE,
  spotify_streams: SPOTIFY_STREAMS_LIFETIME_BY_EPISODE,
  youtube_views:
    "SELECT episode_id, SUM(views) AS value FROM youtube_video_daily GROUP BY episode_id",
  total_plays: `SELECT e.id AS episode_id,
      COALESCE(mt.value, 0) + COALESCE(st.value, 0) + COALESCE(yv.value, 0) AS value
    FROM episodes e
    LEFT JOIN (${MEGAPHONE_LIFETIME_BY_EPISODE}) mt ON mt.episode_id = e.id
    LEFT JOIN (${SPOTIFY_PLAYS_LIFETIME_BY_EPISODE}) st ON st.episode_id = e.id
    LEFT JOIN (SELECT episode_id, SUM(views) AS value FROM youtube_video_daily GROUP BY episode_id) yv
      ON yv.episode_id = e.id
    WHERE mt.episode_id IS NOT NULL OR st.episode_id IS NOT NULL OR yv.episode_id IS NOT NULL`,
} as const;

export type EpisodeTotalMetric = keyof typeof EPISODE_TOTAL_SOURCES;

export interface Benchmark {
  /** Median over the cohort episodes that HAVE this source's data; null when none do. */
  value: number | null;
  /** How many cohort episodes actually contributed (had a value). */
  cohortSize: number;
  /** How many episodes were in the trailing window (≤ count). */
  windowConsidered: number;
  /** Plain-language note describing what the median was taken over (for the UI caption). */
  coverageNote: string;
  /** e.g. "Trailing 20 episodes (median)". */
  windowLabel: string;
}

/**
 * Trailing-20 MEDIAN of a per-episode lifetime metric, restricted to the
 * subject's same-coverage-era cohort. `value` is null when no cohort episode has
 * the metric (never a fake 0).
 */
// ── Age-matched T20 benchmark (Top Episodes fix, 2026-07-03) ─────────────────
//
// "Is this episode doing well?" is only answerable by comparing episodes at
// the SAME age: a lifetime total keeps growing for months, so any young
// episode loses a lifetime-vs-lifetime comparison simply by being young. This
// benchmark measures every cohort episode's cumulative Megaphone downloads at
// exactly the subject's current age (days since release) — the same clock the
// launch panel uses at Day 1/2/3/Week 1, extended to arbitrary ages.
//
// Cohort episodes are all released BEFORE the subject, so their same-age
// window always ends on or before today — cohort values are never partial.
// Pre-migration cohort episodes (released before Megaphone daily coverage)
// are excluded rather than allowed to zero-drag the median, and a
// pre-migration SUBJECT gets no benchmark at all (its own launch history
// doesn't exist to measure).

export interface AgeMatchedBenchmark {
  /** Subject's cumulative downloads from release through today; null when unmeasurable. */
  subjectValue: number | null;
  /** Whole days since release (0 on release day); null when unmeasurable. */
  ageDays: number | null;
  benchmark: Benchmark;
}

/** Days between two ISO dates (b - a), by UTC calendar-day arithmetic. */
function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(`${b}T00:00:00Z`) - Date.parse(`${a}T00:00:00Z`)) / 86_400_000);
}

export function ageMatchedDownloadsBenchmark(
  db: Db,
  opts: { showId: number; subjectEpisodeId: number; today: string; count?: number },
): AgeMatchedBenchmark {
  assertIsoDate(opts.today, "today");
  const count = opts.count ?? DEFAULT_BENCHMARK_WINDOW;
  const windowLabel = `Trailing ${count} episodes (median at same age)`;
  const unavailable = (coverageNote: string): AgeMatchedBenchmark => ({
    subjectValue: null,
    ageDays: null,
    benchmark: { value: null, cohortSize: 0, windowConsidered: 0, coverageNote, windowLabel },
  });

  const subject = db
    .prepare(
      "SELECT release_date, release_date_status FROM episodes WHERE id = @id AND show_id = @showId",
    )
    .get({ id: opts.subjectEpisodeId, showId: opts.showId }) as
    | { release_date: string | null; release_date_status: string }
    | undefined;
  if (!subject) {
    throw new Error(
      `Cannot build an age-matched benchmark: no episode id ${opts.subjectEpisodeId} ` +
        `in show ${opts.showId}. Check the episode id passed to the benchmark.`,
    );
  }
  if (subject.release_date === null || subject.release_date_status !== "known") {
    return unavailable("No reliable release date, so “same age” is undefined for this episode.");
  }
  if (subject.release_date > opts.today) {
    return unavailable("Episode is scheduled in the future — nothing to benchmark yet.");
  }

  const eraStart = (
    db.prepare("SELECT MIN(metric_date) AS v FROM megaphone_episode_daily").get() as {
      v: string | null;
    }
  ).v;
  if (eraStart === null || subject.release_date < eraStart) {
    return unavailable(
      "Launch history not available for pre-migration episodes (Megaphone daily downloads begin at the April 2024 hosting migration).",
    );
  }

  const ageDays = daysBetween(subject.release_date, opts.today);
  const cohort = trailingCohort(db, { ...opts, count });
  const eligible = cohort.episodes.filter((e) => e.releaseDate >= eraStart);

  const cumStmt = db.prepare(
    "SELECT COALESCE(SUM(downloads),0) AS v FROM megaphone_episode_daily " +
      "WHERE episode_id = @id AND metric_date BETWEEN @from AND @to",
  );
  const cumulativeAtAge = (episodeId: number, releaseDate: string): number =>
    (cumStmt.get({ id: episodeId, from: releaseDate, to: addDays(releaseDate, ageDays) }) as {
      v: number;
    }).v;

  const subjectValue = cumulativeAtAge(opts.subjectEpisodeId, subject.release_date);
  const cohortValues = eligible.map((e) => cumulativeAtAge(e.id, e.releaseDate));

  return {
    subjectValue,
    ageDays,
    benchmark: {
      value: median(cohortValues),
      cohortSize: cohortValues.length,
      windowConsidered: cohort.windowConsidered,
      coverageNote:
        cohortValues.length === 0
          ? "No same-era prior episodes to benchmark against yet."
          : `Median of ${cohortValues.length} same-era prior episodes at day ${ageDays + 1} after release.`,
      windowLabel,
    },
  };
}

export function trailingMedianBenchmark(
  db: Db,
  metric: EpisodeTotalMetric,
  opts: { showId: number; subjectEpisodeId: number; count?: number },
): Benchmark {
  const source = EPISODE_TOTAL_SOURCES[metric];
  if (!source) {
    throw new Error(
      `Unknown benchmark metric "${String(metric)}". Valid metrics are: ` +
        `${Object.keys(EPISODE_TOTAL_SOURCES).join(", ")}. Add new ones to ` +
        "EPISODE_TOTAL_SOURCES in lib/metrics/benchmark.ts (whitelisted subqueries only).",
    );
  }
  const count = opts.count ?? DEFAULT_BENCHMARK_WINDOW;
  const cohort = trailingCohort(db, { ...opts, count });
  if (cohort.episodes.length === 0) {
    return {
      value: null,
      cohortSize: 0,
      windowConsidered: 0,
      coverageNote: "No prior episodes to benchmark against yet.",
      windowLabel: `Trailing ${count} episodes (median)`,
    };
  }

  const ids = cohort.episodes.map((e) => e.id);
  const placeholders = ids.map(() => "?").join(", ");
  const rows = db
    .prepare(
      `SELECT m.value AS value FROM (${source}) m WHERE m.episode_id IN (${placeholders})`,
    )
    .all(...ids) as { value: number | null }[];

  const values = rows
    .map((r) => r.value)
    .filter((v): v is number => v !== null && v !== undefined);

  return {
    value: median(values),
    cohortSize: values.length,
    windowConsidered: cohort.windowConsidered,
    coverageNote:
      values.length === 0
        ? `None of the ${cohort.windowConsidered} prior episodes have this data yet.`
        : `Median of ${values.length} of the ${cohort.windowConsidered} prior episodes with this data.`,
    windowLabel: `Trailing ${count} episodes (median)`,
  };
}
