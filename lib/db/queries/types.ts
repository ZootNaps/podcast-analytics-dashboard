// Shared return-shape types for the read layer (T4.1).
//
// These are the contracts the four API routes (T4.2) and the approved design
// consume. Where a shape EXTENDS the solution.md route contract to serve the
// design handoff, the extension is noted in that field's comment.

export type { SeriesPoint } from "../../metrics/gaps";
export type { Timeframe, DateRange } from "./timeframe";
export type { Benchmark } from "../../metrics/benchmark";

/** Direction of a period-over-period change (design delta pills ▲/▼/—). */
export type DeltaDirection = "up" | "down" | "flat";

/** A KPI delta pill: percent change vs the previous equal-length window. */
export interface Delta {
  /** Percent change (e.g. 12.4 for +12.4%); null when there is no baseline. */
  pct: number | null;
  direction: DeltaDirection;
}

/**
 * Per-source availability for one episode (drives the design's quiet
 * "not tracked" degradation, brief §Availability map):
 *   - ok             — the source has data for this episode in range
 *   - not_on_platform— no link / no video for this source
 *   - no_data_yet    — linked and in the coverage era, but zero rows in range
 *   - pre_coverage   — the episode predates this source's data era entirely
 */
export type AvailabilityState =
  | "ok"
  | "not_on_platform"
  | "no_data_yet"
  | "pre_coverage";

/** A labeled metric value that must never be shown without its unit. */
export interface UnitValue {
  value: number | null;
  /** e.g. "Megaphone downloads (IAB)", "Spotify plays", "YouTube views". */
  unit: string;
}
