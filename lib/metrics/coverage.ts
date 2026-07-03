// Per-source coverage from ACTUAL data spans (T4.1) — the fix for the
// "coverage credit vs recovery span" gotcha (CLAUDE.md).
//
// THE BUG being fixed: gaps.ts coverageFromSyncRuns() credited every successful
// sync a FIXED 14-day window. But pullers/common.pull_window() re-fetches up to
// 90 days on post-outage recovery, so after an outage longer than 14 days the
// recovered zero-value days older than 14 days rendered as "gap" instead of the
// true "0" the puller had actually observed.
//
// THE FIX: derive a source's covered span from the data it actually wrote —
// [MIN(metric_date), MAX(metric_date)] over that source's table — because the
// trailing-window + upsert contract guarantees the whole interior of that span
// has been swept at least once. A zero-activity day inside the span therefore
// has no row on purpose (e.g. megaphone_export omits zero rows, includeZeroRows
// = false) and is a TRUE ZERO; a day outside every span was never looked at and
// is a GAP. The span end is then extended forward to the freshest SUCCESSFUL
// sync day (when later than the last data day) so trailing zero-activity days a
// sync confirmed it looked at also read as zeros, not gaps.
//
// A source with NO rows yields NO coverage (empty list) — every date is a gap,
// which the availability layer surfaces as "no data yet" rather than a
// fabricated wall of zeros.

import type Database from "better-sqlite3";
import { assertIsoDate } from "./dates";
import type { CoverageInterval } from "./gaps";

type Db = Database.Database;

/**
 * A source's metric table + the sync_runs.source string that writes it.
 * `keyCol` lets the caller scope coverage to one episode (per-episode tables)
 * or one show; omit `keyVal` for show-wide coverage.
 */
export interface SourceSpec {
  table: string;
  /** The date column to span over (default 'metric_date'). */
  dateCol?: string;
  /** Column to filter on when scoping to one row-owner (e.g. 'episode_id'). */
  keyCol?: string;
  /** The sync_runs.source whose freshness may extend the span end forward. */
  syncSource?: string;
}

/** Column/table identifiers are code-controlled here (never caller SQL); this guards typos. */
const IDENT = /^[a-z_][a-z0-9_]*$/;

function assertIdent(value: string, what: string): void {
  if (!IDENT.test(value)) {
    throw new Error(
      `${what} must be a plain lowercase SQL identifier (letters, digits, ` +
        `underscores), but got "${value}". Coverage specs are defined in code, ` +
        "so this indicates a programming error, not bad user input.",
    );
  }
}

/** The ISO day (YYYY-MM-DD) of the latest SUCCESSFUL sync for `source`, or null. */
export function lastSuccessfulSyncDay(db: Db, source: string): string | null {
  const row = db
    .prepare(
      "SELECT MAX(started_at) AS latest FROM sync_runs " +
        "WHERE source = ? AND status = 'success'",
    )
    .get(source) as { latest: string | null } | undefined;
  const latest = row?.latest;
  if (!latest) return null;
  return latest.slice(0, 10);
}

/**
 * The covered interval(s) for one source, derived from its real data span and
 * (optionally) extended to the freshest successful sync. Returns [] when the
 * source has written no rows for the requested scope.
 */
export function coverageForSource(
  db: Db,
  spec: SourceSpec,
  opts: { keyVal?: number } = {},
): CoverageInterval[] {
  const dateCol = spec.dateCol ?? "metric_date";
  assertIdent(spec.table, "A coverage table name");
  assertIdent(dateCol, "A coverage date column");
  if (spec.keyCol) assertIdent(spec.keyCol, "A coverage key column");

  const where =
    spec.keyCol && opts.keyVal !== undefined ? `WHERE ${spec.keyCol} = @keyVal` : "";
  const span = db
    .prepare(
      `SELECT MIN(${dateCol}) AS lo, MAX(${dateCol}) AS hi FROM ${spec.table} ${where}`,
    )
    .get({ keyVal: opts.keyVal ?? null }) as { lo: string | null; hi: string | null };

  if (!span.lo || !span.hi) return [];
  assertIsoDate(span.lo, `MIN(${dateCol}) of ${spec.table}`);
  assertIsoDate(span.hi, `MAX(${dateCol}) of ${spec.table}`);

  let end = span.hi;
  if (spec.syncSource) {
    const syncDay = lastSuccessfulSyncDay(db, spec.syncSource);
    if (syncDay && syncDay > end) end = syncDay;
  }
  return [{ start: span.lo, end }];
}

/**
 * Coverage for the stitched show-level downloads timeline: the union of the
 * Spotify pre-migration backbone span and the Megaphone post-migration span.
 * Inside this union an absent date is a true zero; outside it is a gap.
 */
export function coverageForShowTimeline(db: Db, showId: number): CoverageInterval[] {
  return [
    ...coverageForSource(
      db,
      { table: "spotify_show_daily", keyCol: "show_id", syncSource: "spotify" },
      { keyVal: showId },
    ),
    ...coverageForSource(db, {
      table: "megaphone_episode_daily",
      syncSource: "megaphone_export",
    }),
  ];
}
