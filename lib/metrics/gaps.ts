// Gap-vs-zero rendering (T1.7) — solution.md §Complex Logic, PRD F2 AC-4.
//
// The dashboard must never fabricate a zero. A date with no metric row is a
// TRUE ZERO only when a successful sync run's trailing window covered that
// date (the puller looked and found nothing); otherwise it is a GAP (nobody
// looked — laptop asleep, source down, feed not yet built).
//
// ALGORITHM (verbatim from the solution design):
//   1. FOR each date d in D:
//   2.   IF exists row in R at d                                -> render value
//   3.   ELSE IF exists success run in S whose window covered d -> render 0
//   4.   ELSE                                                   -> render gap

import { addDays, assertIsoDate, assertOrderedRange } from "./dates";

/**
 * Pullers always re-fetch a trailing window of this many days (solution.md
 * §Implementation Examples, pull_window). MUST stay equal to WINDOW_DAYS in
 * pullers/common.py — the cross-runtime sync test in tests/test_common.py
 * (test_window_days_matches_typescript_trailing_window_days) parses this
 * constant and fails if the two ever drift. Change them together.
 */
export const TRAILING_WINDOW_DAYS = 14;

/** A closed date interval a successful sync run covered (both ends inclusive). */
export interface CoverageInterval {
  start: string;
  end: string;
}

/** The shape of a sync_runs row this module needs (extra columns are fine). */
export interface SyncRunLike {
  source: string;
  /** ISO-8601 timestamp, e.g. "2026-07-02T13:59:40Z". */
  started_at: string;
  /** success | failed | partial */
  status: string;
}

export type DateRender =
  | { date: string; render: "value"; value: number }
  | { date: string; render: "zero" }
  | { date: string; render: "gap" };

/**
 * The shape every timeline/trend series returns to the UI: one point per date,
 * where `value === null` means "no coverage" (a GAP the chart must break, not
 * plot as 0) and `value === 0` means a TRUE ZERO the puller actually observed.
 * This is the contract the design's charts consume (solution.md §User Interface
 * & UX: "gaps ≠ zeros").
 */
export interface SeriesPoint {
  date: string;
  value: number | null;
}

/**
 * Classify every date in [from, to] as value / true-zero / gap.
 *
 * `rows` are the metric rows for ONE source (dates outside the range are
 * ignored). `coverage` is what successful syncs covered — build it with
 * coverageFromSyncRuns(), plus any backfill span the caller knows about
 * (a CSV backfill covers its export's date range).
 */
export function gapsVsZeros(opts: {
  from: string;
  to: string;
  rows: ReadonlyArray<{ date: string; value: number }>;
  coverage: ReadonlyArray<CoverageInterval>;
}): DateRender[] {
  const { from, to, rows, coverage } = opts;
  assertOrderedRange(from, to);
  for (const c of coverage) {
    assertOrderedRange(c.start, c.end);
  }

  const valueByDate = new Map<string, number>();
  for (const r of rows) {
    assertIsoDate(r.date, "A metric row date");
    valueByDate.set(r.date, r.value);
  }

  const out: DateRender[] = [];
  for (let d = from; d <= to; d = addDays(d, 1)) {
    const value = valueByDate.get(d);
    if (value !== undefined) {
      out.push({ date: d, render: "value", value });
    } else if (coverage.some((c) => c.start <= d && d <= c.end)) {
      out.push({ date: d, render: "zero" });
    } else {
      out.push({ date: d, render: "gap" });
    }
  }
  return out;
}

/**
 * Same classification as gapsVsZeros(), but flattened into the {date, value}
 * point list the UI actually plots: a gap becomes `value: null`, a true zero
 * becomes `value: 0`, and a measured value passes through. Route/query code
 * should call this so no caller re-derives the null-vs-zero rule by hand.
 */
export function seriesWithGaps(opts: {
  from: string;
  to: string;
  rows: ReadonlyArray<{ date: string; value: number }>;
  coverage: ReadonlyArray<CoverageInterval>;
}): SeriesPoint[] {
  return gapsVsZeros(opts).map((d) =>
    d.render === "gap"
      ? { date: d.date, value: null }
      : d.render === "zero"
        ? { date: d.date, value: 0 }
        : { date: d.date, value: d.value },
  );
}

/**
 * Convert sync_runs rows into the date intervals they covered.
 *
 * Only SUCCESSFUL runs count (a failed or partial run proved nothing about
 * any date). Each success covered the trailing window ending on its run day:
 * [run day - windowDays, run day].
 *
 * NOTE (T4.1): this fixed-window credit UNDER-counts coverage after a long
 * outage — a recovery pull can fetch up to 90 days (pullers/common.pull_window),
 * so zero-value days older than `windowDays` would wrongly render as gaps. The
 * read layer therefore derives coverage from ACTUAL data spans instead; see
 * lib/metrics/coverage.ts (coverageForSource). This function is retained for the
 * freshness-only case and the cross-runtime window-constant test.
 */
export function coverageFromSyncRuns(
  runs: ReadonlyArray<SyncRunLike>,
  opts: { windowDays?: number } = {},
): CoverageInterval[] {
  const windowDays = opts.windowDays ?? TRAILING_WINDOW_DAYS;
  const intervals: CoverageInterval[] = [];
  for (const run of runs) {
    if (run.status !== "success") continue;
    const runDay = run.started_at.slice(0, 10);
    assertIsoDate(runDay, `The started_at of a sync run for "${run.source}"`);
    intervals.push({ start: addDays(runDay, -windowDays), end: runDay });
  }
  return intervals;
}
