// Timeframe semantics for the read layer (T4.1) — the subtle part the
// orchestrator traces line-by-line.
//
// Two kinds of metric live on the dashboard and they answer to DIFFERENT
// clocks (solution.md AC "F3/F4/F5 — episode views", design-review pins):
//
//   * WINDOW-RELATIVE — tiles, trends, deltas, distribution. These honor the
//     selected timeframe {7d, 30d, 90d, all}. This module resolves those
//     windows. The window END is YESTERDAY relative to "today" because the
//     freshest 1–3 days settle upward (design: "as of yesterday"); plotting
//     today would show a number guaranteed to be revised.
//
//   * PUBLISH-ANCHORED — launch Day 1/2/3/Week 1 and "First 7 Days". These are
//     fixed relative to each episode's release_date and NEVER move with the
//     selector. They are computed from release_date in the episode queries and
//     deliberately do NOT pass through this module — that independence is the
//     property the tests assert.

import { addDays, assertIsoDate } from "../../metrics/dates";

export type Timeframe = "7d" | "30d" | "90d" | "all";

export interface DateRange {
  /** ISO inclusive start. */
  from: string;
  /** ISO inclusive end (yesterday, for windowed timeframes). */
  to: string;
}

export const TIMEFRAMES: readonly Timeframe[] = ["7d", "30d", "90d", "all"] as const;

/** Number of days each fixed window spans (inclusive of both ends). */
const WINDOW_DAYS: Record<Exclude<Timeframe, "all">, number> = {
  "7d": 7,
  "30d": 30,
  "90d": 90,
};

/** True for one of the four supported timeframe tokens. */
export function isTimeframe(value: string): value is Timeframe {
  return (TIMEFRAMES as readonly string[]).includes(value);
}

/** Today's date (UTC) as ISO — the default "now" when a caller passes none. */
export function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

/**
 * The end of every windowed timeframe: yesterday relative to `today`. Exposed
 * so callers keep one definition of "as of" across tiles, trends, and deltas.
 */
export function windowEnd(today: string = todayIso()): string {
  assertIsoDate(today, "today");
  return addDays(today, -1);
}

/**
 * Resolve a timeframe token to an inclusive [from, to] date range.
 *
 * @param allStart the earliest date the show has any data — the left edge of
 *                 the "all" window (required only for "all"; a windowed request
 *                 ignores it).
 */
export function resolveTimeframe(
  tf: Timeframe,
  opts: { today?: string; allStart?: string } = {},
): DateRange {
  const today = opts.today ?? todayIso();
  const end = windowEnd(today);
  if (tf === "all") {
    if (!opts.allStart) {
      throw new Error(
        "resolveTimeframe('all', ...) needs allStart — the show's earliest data " +
          "date — to know where the all-time window begins. Pass the MIN metric " +
          "date for the subject (or the stitched-timeline first date).",
      );
    }
    assertIsoDate(opts.allStart, "allStart");
    return { from: opts.allStart, to: end };
  }
  const days = WINDOW_DAYS[tf];
  return { from: addDays(end, -(days - 1)), to: end };
}

/**
 * The equal-length window immediately BEFORE the current one — the baseline for
 * KPI delta pills ("vs previous equal-length window", design-review pin).
 * Returns null for "all": an all-time value has no prior period to compare to.
 */
export function previousRange(
  tf: Timeframe,
  opts: { today?: string; allStart?: string } = {},
): DateRange | null {
  if (tf === "all") return null;
  const current = resolveTimeframe(tf, opts);
  const days = WINDOW_DAYS[tf];
  return { from: addDays(current.from, -days), to: addDays(current.from, -1) };
}
