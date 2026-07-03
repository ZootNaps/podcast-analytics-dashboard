// Small shared helpers so the UI never computes deltas or sparklines ad hoc
// (brief §Sparklines/deltas). Pure functions over already-fetched series.

import type { SeriesPoint } from "../../metrics/gaps";
import type { Delta, DeltaDirection } from "./types";

/**
 * Percent change of `current` vs `previous`, with a direction token.
 *
 *   - previous is null/absent            -> pct null, direction "flat" (no baseline)
 *   - previous is 0 and current is 0     -> pct 0,    "flat"
 *   - previous is 0 and current is > 0   -> pct null, "up"   (undefined %, but a real rise)
 *   - otherwise                          -> ((cur - prev) / |prev|) * 100
 */
export function deltaVsPrevious(
  current: number | null,
  previous: number | null,
): Delta {
  if (current === null || previous === null) return { pct: null, direction: "flat" };
  if (previous === 0) {
    if (current === 0) return { pct: 0, direction: "flat" };
    return { pct: null, direction: current > 0 ? "up" : "down" };
  }
  const pct = ((current - previous) / Math.abs(previous)) * 100;
  const direction: DeltaDirection = pct > 0 ? "up" : pct < 0 ? "down" : "flat";
  return { pct, direction };
}

/**
 * Downsample a gap-aware series to at most `maxPoints` numeric values for a
 * sparkline. Gaps (null) are treated as 0 so the little chart stays continuous
 * — a sparkline is decoration, not the gap-honest main chart.
 */
export function seriesForSparkline(
  points: ReadonlyArray<SeriesPoint>,
  maxPoints = 24,
): number[] {
  const values = points.map((p) => p.value ?? 0);
  if (values.length <= maxPoints) return values;
  // Evenly sample maxPoints indices across the series (endpoints included).
  const out: number[] = [];
  for (let i = 0; i < maxPoints; i++) {
    const idx = Math.round((i / (maxPoints - 1)) * (values.length - 1));
    out.push(values[idx]);
  }
  return out;
}

/** Sum a gap-aware series, counting gaps as 0 (a gap is "unknown", not negative). */
export function sumSeries(points: ReadonlyArray<SeriesPoint>): number {
  return points.reduce((acc, p) => acc + (p.value ?? 0), 0);
}
