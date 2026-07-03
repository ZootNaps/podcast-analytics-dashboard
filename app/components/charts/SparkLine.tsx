// A 64x22 KPI sparkline (T4.3). Pure render over a precomputed points string
// (chartMath.sparklinePoints), so it works in both server and client trees.

import { sparklinePoints } from "./chartMath";

export function SparkLine({
  values,
  color,
  width = 64,
  height = 22,
}: {
  values: ReadonlyArray<number>;
  color: string;
  width?: number;
  height?: number;
}) {
  const points = sparklinePoints(values, width, height);
  if (!points) return <svg width={width} height={height} aria-hidden="true" />;
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      width={width}
      height={height}
      preserveAspectRatio="none"
      style={{ overflow: "visible" }}
      aria-hidden="true"
    >
      <polyline
        points={points}
        fill="none"
        stroke={color}
        strokeWidth={1.8}
        strokeLinecap="round"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}

/** Variant that takes a precomputed points string (adapt.ts already built it). */
export function SparkLinePath({
  points,
  color,
  width = 64,
  height = 22,
}: {
  points: string;
  color: string;
  width?: number;
  height?: number;
}) {
  if (!points) return <svg width={width} height={height} aria-hidden="true" />;
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      width={width}
      height={height}
      preserveAspectRatio="none"
      style={{ overflow: "visible" }}
      aria-hidden="true"
    >
      <polyline
        points={points}
        fill="none"
        stroke={color}
        strokeWidth={1.8}
        strokeLinecap="round"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
