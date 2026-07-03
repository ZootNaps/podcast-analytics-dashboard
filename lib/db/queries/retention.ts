// Retention curve normalization (T4.1) — one shape for both platforms so the
// design's dual-curve panel plots them together (brief §Retention normalization).
//
// YouTube stores a ready 100-point curve (elapsed_ratio, audience_watch_ratio).
// Spotify stores a raw per-second listener array (samples_json) plus drop-off
// percentiles; we normalize it to a retained-ratio curve, downsample it for the
// chart, and pass the percentiles through for the drop-off footer.

import type Database from "better-sqlite3";

type Db = Database.Database;

/** Max points in a normalized curve — enough for a smooth line, cheap to ship. */
export const MAX_CURVE_POINTS = 120;

export interface RetentionPoint {
  /** Position through the episode, 0..1. */
  elapsedRatio: number;
  /** Share of the starting audience still present at this point, 0..1. */
  retainedRatio: number;
}

/**
 * Spotify drop-off marks (from spotify_retention). Each is the PERCENT of
 * starters still listening AT that position through the episode (p25 = at 25%
 * through), as a 0–100 number — pass-through for the design's drop-off footer.
 */
export interface RetentionPercentiles {
  p25: number | null;
  p50: number | null;
  p75: number | null;
  p95: number | null;
  p100: number | null;
}

/**
 * The design footer's drop-off TIMESTAMPS ("25% @ 8:40" = a quarter of starters
 * are gone by 8:40). This is the INVERSE of the stored p25..p100 marks (which
 * are %-retained AT position marks) — computed here from the full per-second
 * curve so the UI never derives it ad hoc. Definitional call made at T4.1
 * sign-off (design-review flag #2).
 */
export interface DropoffMark {
  /** Share of starters gone, 0..1 (0.25 = a quarter have dropped off). */
  shareGone: number;
  /** First second where retention falls below (1 − shareGone); null if it never does. */
  atSecond: number | null;
}

export interface NormalizedCurve {
  platform: "youtube" | "spotify";
  points: RetentionPoint[];
  /** Episode length in seconds (x-axis scale); null when unknown. */
  durationS: number | null;
  /** Spotify only: the stored drop-off marks for the footer. */
  percentiles?: RetentionPercentiles;
  /** Spotify only: the median completion point (pct through + seconds). */
  medianCompletion?: { pct: number | null; seconds: number | null };
  /** Spotify only: footer drop-off timestamps at 25/50/75/95% of starters gone. */
  dropoffs?: DropoffMark[];
}

export interface EpisodeRetention {
  youtube: NormalizedCurve | null;
  spotify: NormalizedCurve | null;
}

/** Evenly sample `count` indices across [0, length-1] (endpoints included). */
function evenIndices(length: number, count: number): number[] {
  if (length <= 0) return [];
  if (length === 1) return [0];
  const n = Math.min(count, length);
  const out: number[] = [];
  for (let i = 0; i < n; i++) {
    out.push(Math.round((i / (n - 1)) * (length - 1)));
  }
  return out;
}

/** YouTube retention as-is: elapsed_ratio + audience_watch_ratio rows, ordered. */
export function youtubeRetention(db: Db, episodeId: number): NormalizedCurve | null {
  const rows = db
    .prepare(
      "SELECT elapsed_ratio, audience_watch_ratio FROM youtube_retention_curve " +
        "WHERE episode_id = ? ORDER BY elapsed_ratio",
    )
    .all(episodeId) as { elapsed_ratio: number; audience_watch_ratio: number }[];
  if (rows.length === 0) return null;

  const duration = db
    .prepare("SELECT duration_s FROM episodes WHERE id = ?")
    .get(episodeId) as { duration_s: number | null } | undefined;

  return {
    platform: "youtube",
    points: rows.map((r) => ({
      elapsedRatio: r.elapsed_ratio,
      retainedRatio: r.audience_watch_ratio,
    })),
    durationS: duration?.duration_s ?? null,
  };
}

/** The footer's share-gone thresholds (design: "25% @ … · 50% @ … · 75% @ … · 95% @ …"). */
const DROPOFF_SHARES = [0.25, 0.5, 0.75, 0.95] as const;

/**
 * First second at which retention crosses below (1 − shareGone), from the FULL
 * per-second samples (not the downsampled chart points). `secondsPerSample`
 * comes from sample_rate_ms (1000 ⇒ one sample per second).
 */
function dropoffMarks(
  samples: number[],
  base: number,
  secondsPerSample: number,
): DropoffMark[] {
  return DROPOFF_SHARES.map((shareGone) => {
    const threshold = 1 - shareGone;
    let atSecond: number | null = null;
    for (let i = 0; i < samples.length; i++) {
      if (Number(samples[i]) / base < threshold) {
        atSecond = Math.round(i * secondsPerSample);
        break;
      }
    }
    return { shareGone, atSecond };
  });
}

interface SpotifyRetentionRow {
  duration_s: number | null;
  sample_rate_ms: number | null;
  median_completion_pct: number | null;
  median_completion_s: number | null;
  p25: number | null;
  p50: number | null;
  p75: number | null;
  p95: number | null;
  p100: number | null;
  samples_json: string | null;
}

/**
 * Spotify retention normalized to a retained-ratio curve.
 *
 * retainedRatio = samples[i] / samples[0]. If the first sample is 0 (or the
 * array is missing/empty) the curve cannot be normalized, so `points` is empty
 * ("null curve" guard) — but the stored percentiles + median completion still
 * come through for the footer. Returns null only when the episode has no
 * spotify_retention row at all.
 */
export function spotifyRetention(db: Db, episodeId: number): NormalizedCurve | null {
  const row = db
    .prepare(
      "SELECT duration_s, sample_rate_ms, median_completion_pct, median_completion_s, " +
        "p25, p50, p75, p95, p100, samples_json " +
        "FROM spotify_retention WHERE episode_id = ?",
    )
    .get(episodeId) as SpotifyRetentionRow | undefined;
  if (!row) return null;

  const percentiles: RetentionPercentiles = {
    p25: row.p25,
    p50: row.p50,
    p75: row.p75,
    p95: row.p95,
    p100: row.p100,
  };

  let points: RetentionPoint[] = [];
  let dropoffs: DropoffMark[] | undefined;
  if (row.samples_json) {
    let samples: unknown;
    try {
      samples = JSON.parse(row.samples_json);
    } catch {
      samples = null;
    }
    if (Array.isArray(samples) && samples.length > 0) {
      const base = Number(samples[0]);
      // Guard: a 0 (or non-finite) baseline makes samples[i]/samples[0] meaningless.
      if (Number.isFinite(base) && base > 0) {
        const idxs = evenIndices(samples.length, MAX_CURVE_POINTS);
        const n = idxs.length;
        points = idxs.map((origIdx, i) => ({
          elapsedRatio: n === 1 ? 0 : i / (n - 1),
          retainedRatio: Number(samples[origIdx]) / base,
        }));
        dropoffs = dropoffMarks(
          samples as number[],
          base,
          (row.sample_rate_ms ?? 1000) / 1000,
        );
      }
    }
  }

  return {
    platform: "spotify",
    points,
    durationS: row.duration_s,
    percentiles,
    medianCompletion: {
      pct: row.median_completion_pct,
      seconds: row.median_completion_s,
    },
    dropoffs,
  };
}

/** Both platforms' normalized retention for one episode (either may be null). */
export function episodeRetention(db: Db, episodeId: number): EpisodeRetention {
  return {
    youtube: youtubeRetention(db, episodeId),
    spotify: spotifyRetention(db, episodeId),
  };
}
