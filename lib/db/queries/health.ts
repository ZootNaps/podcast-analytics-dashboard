// Sync health for the persistent health banner (T4.1) — /api/health.
//
// Per source: freshness from sync_runs (last successful run vs 48h/72h
// thresholds, mirroring pullers/health.py so the banner and `npm run health`
// agree) PLUS the real data span for that source (the coverage fix — actual
// MIN/MAX metric_date, not a fixed credit). Plus the review-queue size, which
// the banner surfaces so ambiguous matches never sit silently unresolved.

import type Database from "better-sqlite3";

type Db = Database.Database;

/** Freshness thresholds (solution.md §Application Data Models; match health.py). */
export const FRESH_HOURS = 48;
export const STALE_HOURS = 72;

export type FreshnessStatus = "green" | "amber" | "red" | "unknown";

export interface DataSpan {
  from: string;
  to: string;
}

export interface FeedHealth {
  source: string;
  /** ISO timestamp of the most recent SUCCESSFUL run (null if none). */
  lastSuccessAt: string | null;
  /** ISO timestamp of the most recent run of any status (null if none). */
  lastRunAt: string | null;
  /** Status of that most recent run (success | failed | partial | null). */
  lastRunStatus: string | null;
  /** Age of the freshness anchor in hours (null when no timestamp). */
  ageHours: number | null;
  status: FreshnessStatus;
  errorMessage: string | null;
  suggestedAction: string | null;
  /** Real data span for this source's metric table; null for metadata-only feeds. */
  dataSpan: DataSpan | null;
}

export interface HealthSummary {
  generatedAt: string;
  feeds: FeedHealth[];
  /** Episode-platform links awaiting human confirm/reject (F1 Scenario 2). */
  needsReviewCount: number;
}

/**
 * The representative daily metric table per sync source, for the data-span
 * read. Sources absent here (e.g. megaphone_api = metadata only) report no span.
 */
const SOURCE_SPAN_TABLE: Record<string, string> = {
  megaphone_export: "megaphone_episode_daily",
  spotify: "spotify_show_daily",
  youtube: "youtube_video_daily",
};

const IDENT = /^[a-z_][a-z0-9_]*$/;

function parseIsoMs(value: string | null): number | null {
  if (!value) return null;
  // Treat a naive timestamp (no Z and no ±hh:mm offset) as UTC, exactly as
  // pullers/health.py does — otherwise JS would read it as local time and skew
  // the age by the machine's offset.
  const hasZone = /[Zz]$|[+-]\d{2}:?\d{2}$/.test(value);
  const ms = Date.parse(hasZone ? value : `${value}Z`);
  return Number.isNaN(ms) ? null : ms;
}

function freshness(ageHours: number | null, lastRunStatus: string | null): FreshnessStatus {
  if (lastRunStatus === "failed") return "red";
  if (ageHours === null) return "unknown";
  if (ageHours < FRESH_HOURS) return "green";
  if (ageHours <= STALE_HOURS) return "amber";
  return "red";
}

function dataSpanFor(db: Db, source: string): DataSpan | null {
  const table = SOURCE_SPAN_TABLE[source];
  if (!table) return null;
  if (!IDENT.test(table)) return null; // code-controlled; defensive only
  const span = db
    .prepare(`SELECT MIN(metric_date) AS lo, MAX(metric_date) AS hi FROM ${table}`)
    .get() as { lo: string | null; hi: string | null };
  if (!span.lo || !span.hi) return null;
  return { from: span.lo, to: span.hi };
}

/**
 * Assemble the health summary.
 *
 * @param opts.now ISO-8601 timestamp used as "now" for age math (default: real
 *                 now). Passing it keeps freshness tests deterministic.
 */
export function healthSummary(
  db: Db,
  opts: { now?: string } = {},
): HealthSummary {
  const nowMs = opts.now ? (parseIsoMs(opts.now) ?? Date.now()) : Date.now();

  // Latest run of any status per source (newest id wins, like health.py).
  const latestRuns = db
    .prepare(
      `SELECT s.source, s.started_at, s.finished_at, s.status, s.error_message, s.suggested_action
       FROM sync_runs s
       JOIN (SELECT source, MAX(id) AS mid FROM sync_runs GROUP BY source) latest
         ON s.id = latest.mid
       ORDER BY s.source`,
    )
    .all() as {
    source: string;
    started_at: string;
    finished_at: string | null;
    status: string;
    error_message: string | null;
    suggested_action: string | null;
  }[];

  // Last SUCCESSFUL run timestamp per source (freshness anchor).
  const successRows = db
    .prepare(
      "SELECT source, MAX(COALESCE(finished_at, started_at)) AS last_success " +
        "FROM sync_runs WHERE status = 'success' GROUP BY source",
    )
    .all() as { source: string; last_success: string | null }[];
  const lastSuccessBySource = new Map(
    successRows.map((r) => [r.source, r.last_success]),
  );

  const feeds: FeedHealth[] = latestRuns.map((run) => {
    const lastSuccessAt = lastSuccessBySource.get(run.source) ?? null;
    // Age is measured from the freshest successful run; if there has never been
    // one, fall back to the latest run's stamp so a brand-new failing feed still
    // reports an age (and reads red via status).
    const anchor = lastSuccessAt ?? run.finished_at ?? run.started_at;
    const anchorMs = parseIsoMs(anchor);
    const ageHours = anchorMs === null ? null : (nowMs - anchorMs) / 3_600_000;
    return {
      source: run.source,
      lastSuccessAt,
      lastRunAt: run.finished_at ?? run.started_at,
      lastRunStatus: run.status,
      ageHours,
      status: freshness(lastSuccessAt ? ageHours : null, run.status),
      errorMessage: run.error_message,
      suggestedAction: run.suggested_action,
      dataSpan: dataSpanFor(db, run.source),
    };
  });

  const needsReview = db
    .prepare("SELECT COUNT(*) AS n FROM episode_platform_link WHERE needs_review = 1")
    .get() as { n: number };

  return {
    generatedAt: new Date(nowMs).toISOString(),
    feeds,
    needsReviewCount: needsReview.n,
  };
}
