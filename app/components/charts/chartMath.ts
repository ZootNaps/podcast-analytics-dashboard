// Pure SVG chart geometry (T4.3) — the reusable core the Overview plays chart,
// the sparklines, the followers area, and (T4.4) the Episode daily-trends chart
// all build on. No React here: every function is a pure transform from data to
// coordinate strings, so the gnarly parts (gap breaks, stacking, tick math) are
// unit-tested without a DOM.
//
// GAP SEMANTICS (PRD F2 AC-4, the load-bearing rule): a series value of `null`
// is a GAP — "nobody looked" — and must render as a BREAK in the line/area, not
// a point on the zero floor. `nonNullSegments` is where that break is created:
// every path builder here plots segment-by-segment over contiguous non-null
// runs, so a gap is a true discontinuity everywhere downstream inherits it.

/** A plotted value; `null` is a gap (break the path), not a zero. */
export type Point = number | null;

/** The viewBox both plays-chart modes share (matches the handoff's SVG). */
export const CHART_VIEWBOX = { width: 1000, height: 300 } as const;

/** The y-tick fractions the handoff draws, top to bottom. */
export const Y_TICK_FRACTIONS = [1, 0.75, 0.5, 0.25, 0] as const;

/** x pixel for index `i` of `n` points across width `W` (single point centers). */
export function xAt(i: number, n: number, W: number): number {
  return n <= 1 ? W / 2 : (i / (n - 1)) * W;
}

/**
 * Contiguous runs of indices whose value is non-null. `[10, null, 20, 30]`
 * gives `[[0], [2, 3]]` — one run per drawable segment, so a gap splits the
 * path. An all-null series yields `[]` (nothing to draw).
 */
export function nonNullSegments(values: ReadonlyArray<Point>): number[][] {
  const runs: number[][] = [];
  let cur: number[] | null = null;
  values.forEach((v, i) => {
    if (v === null || v === undefined || Number.isNaN(v)) {
      cur = null;
      return;
    }
    if (cur === null) {
      cur = [];
      runs.push(cur);
    }
    cur.push(i);
  });
  return runs;
}

/** A y-scale mapping a value to a pixel row (0 at top). */
export type YScale = (value: number) => number;

/** Zero-floored linear scale: 0 -> bottom (H), `max` -> top (0). */
export function zeroFloorScale(max: number, H: number): YScale {
  const m = max > 0 ? max : 1;
  return (v: number) => H - (v / m) * H;
}

/** Min/max linear scale (for series that never touch zero, e.g. followers). */
export function rangeScale(min: number, max: number, H: number): YScale {
  const span = max - min || 1;
  return (v: number) => H - ((v - min) / span) * H;
}

/** Peak of per-index stacked totals (gaps count as 0 for geometry only). */
export function stackedMax(series: ReadonlyArray<ReadonlyArray<Point>>): number {
  const n = series.reduce((m, s) => Math.max(m, s.length), 0);
  let max = 0;
  for (let i = 0; i < n; i++) {
    let sum = 0;
    for (const s of series) sum += s[i] ?? 0;
    if (sum > max) max = sum;
  }
  return max;
}

/** Largest single value across overlaid series (for line-mode y-axis). */
export function overlayMax(series: ReadonlyArray<ReadonlyArray<Point>>): number {
  let max = 0;
  for (const s of series) for (const v of s) if (v !== null && v !== undefined && v > max) max = v;
  return max;
}

function fmtPt(x: number, y: number): string {
  return `${x.toFixed(1)},${y.toFixed(1)}`;
}

/** Polyline "x,y x,y …" for a set of indices, given x(i) and y(v). */
export function linePoints(
  indices: number[],
  values: ReadonlyArray<Point>,
  x: (i: number) => number,
  y: YScale,
): string {
  return indices.map((i) => fmtPt(x(i), y(values[i] as number))).join(" ");
}

/**
 * Closed area polygon for a segment, from its line down to `baselineY`. Used by
 * overlaid-line fills and simple area charts (followers).
 */
export function areaToBaseline(
  indices: number[],
  values: ReadonlyArray<Point>,
  x: (i: number) => number,
  y: YScale,
  baselineY: number,
): string {
  if (indices.length === 0) return "";
  const top = linePoints(indices, values, x, y);
  const last = indices[indices.length - 1];
  const first = indices[0];
  return `${top} ${fmtPt(x(last), baselineY)} ${fmtPt(x(first), baselineY)}`;
}

/**
 * Closed area polygon between an upper cumulative edge (`top`) and a lower one
 * (`bottom`) over a segment — the band for one layer of a stacked area chart.
 */
export function areaBetween(
  indices: number[],
  topValues: ReadonlyArray<number>,
  bottomValues: ReadonlyArray<number>,
  x: (i: number) => number,
  y: YScale,
): string {
  if (indices.length === 0) return "";
  const topPts = indices.map((i) => fmtPt(x(i), y(topValues[i]))).join(" ");
  const botPts = indices
    .slice()
    .reverse()
    .map((i) => fmtPt(x(i), y(bottomValues[i])))
    .join(" ");
  return `${topPts} ${botPts}`;
}

/** One drawable piece of a chart layer (a gap splits a layer into several). */
export interface Segment {
  /** Closed area polygon points, or null when the layer draws only a line. */
  area: string | null;
  /** Open polyline points for the segment's top edge. */
  line: string;
}

/** A fully-styled chart layer: one series rendered as 1+ gap-split segments. */
export interface ChartLayer {
  key: string;
  color: string;
  fillColor: string;
  fillOpacity: number;
  strokeColor: string;
  strokeWidth: number;
  segments: Segment[];
}

/** A y-axis tick: its label and vertical position (percent from the top). */
export interface YTick {
  label: string;
  topPct: number;
}

/** Build the y-axis ticks for a max value, formatted by `fmt`. */
export function yTicks(maxAxis: number, fmt: (v: number) => string): YTick[] {
  return Y_TICK_FRACTIONS.map((f) => ({
    label: fmt(maxAxis * f),
    topPct: (1 - f) * 100,
  }));
}

/** An x-axis tick: its label and horizontal position (percent from the left). */
export interface XTick {
  label: string;
  leftPct: number;
}

/**
 * Sparkline polyline points for a 64x22 box (the handoff's KPI sparkline math,
 * ported verbatim). Empty/one-point inputs degrade gracefully.
 */
export function sparklinePoints(values: ReadonlyArray<number>, w = 64, h = 22): string {
  const n = values.length;
  if (n === 0) return "";
  const mn = Math.min(...values);
  const mx = Math.max(...values);
  const rng = mx - mn || 1;
  return values
    .map((v, i) => {
      const x = n === 1 ? 0 : (i / (n - 1)) * w;
      const y = h - ((v - mn) / rng) * (h - 3) - 1.5;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
}

/**
 * Map a cursor x-offset (px, within the plot area) to the nearest data index —
 * the crosshair's index (handoff onMove math). Clamped to [0, n-1].
 */
export function tooltipIndexFromX(offsetX: number, width: number, n: number): number {
  if (n <= 1) return 0;
  const w = width || 1;
  const raw = Math.round((offsetX / w) * (n - 1));
  return Math.max(0, Math.min(n - 1, raw));
}
