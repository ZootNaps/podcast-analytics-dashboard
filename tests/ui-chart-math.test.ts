// Pure chart-geometry tests (T4.3). The gap-break rule (PRD F2 AC-4) lives in
// nonNullSegments; the rest lock the coordinate math the chart components rely
// on so a refactor can't silently move a point.

import { describe, expect, it } from "vitest";
import {
  xAt,
  nonNullSegments,
  zeroFloorScale,
  rangeScale,
  stackedMax,
  overlayMax,
  linePoints,
  areaToBaseline,
  areaBetween,
  yTicks,
  sparklinePoints,
  tooltipIndexFromX,
} from "@/app/components/charts/chartMath";

describe("nonNullSegments (gap breaks)", () => {
  it("splits a series into contiguous non-null runs", () => {
    expect(nonNullSegments([10, null, 20, 30])).toEqual([[0], [2, 3]]);
  });
  it("keeps a fully-covered series as one run", () => {
    expect(nonNullSegments([1, 2, 3])).toEqual([[0, 1, 2]]);
  });
  it("returns nothing for an all-gap series", () => {
    expect(nonNullSegments([null, null])).toEqual([]);
  });
  it("treats a leading gap as a break (no point at the gap)", () => {
    expect(nonNullSegments([null, null, 5, 6])).toEqual([[2, 3]]);
  });
  it("treats NaN as a gap too", () => {
    expect(nonNullSegments([1, NaN, 3])).toEqual([[0], [2]]);
  });
});

describe("xAt", () => {
  it("spreads indices across the width", () => {
    expect(xAt(0, 5, 1000)).toBe(0);
    expect(xAt(4, 5, 1000)).toBe(1000);
    expect(xAt(2, 5, 1000)).toBe(500);
  });
  it("centers a single point", () => {
    expect(xAt(0, 1, 1000)).toBe(500);
  });
});

describe("scales", () => {
  it("zero-floor maps 0 to the bottom and max to the top", () => {
    const y = zeroFloorScale(100, 300);
    expect(y(0)).toBe(300);
    expect(y(100)).toBe(0);
    expect(y(50)).toBe(150);
  });
  it("zero-floor guards a zero max", () => {
    const y = zeroFloorScale(0, 300);
    expect(y(0)).toBe(300);
  });
  it("range scale maps min->bottom, max->top", () => {
    const y = rangeScale(10, 20, 150);
    expect(y(10)).toBe(150);
    expect(y(20)).toBe(0);
    expect(y(15)).toBe(75);
  });
});

describe("stackedMax / overlayMax (gaps count as 0 for geometry)", () => {
  it("stackedMax sums per-index across series", () => {
    expect(stackedMax([[1, 2], [3, null], [1, 1]])).toBe(5); // idx0: 1+3+1=5, idx1: 2+0+1=3
  });
  it("overlayMax is the single largest value", () => {
    expect(overlayMax([[1, 9], [3, null]])).toBe(9);
  });
});

describe("path builders", () => {
  const idx = [0, 1, 2];
  const values = [0, 50, 100];
  const x = (i: number) => xAt(i, 3, 1000);
  const y = zeroFloorScale(100, 300);

  it("linePoints emits x,y pairs", () => {
    expect(linePoints(idx, values, x, y)).toBe("0.0,300.0 500.0,150.0 1000.0,0.0");
  });
  it("areaToBaseline closes the polygon to the baseline", () => {
    expect(areaToBaseline(idx, values, x, y, 300)).toBe(
      "0.0,300.0 500.0,150.0 1000.0,0.0 1000.0,300.0 0.0,300.0",
    );
  });
  it("areaBetween walks the top forward and the bottom back", () => {
    const top = [50, 100];
    const bottom = [0, 0];
    const x2 = (i: number) => xAt(i, 2, 1000);
    const y2 = zeroFloorScale(100, 300);
    expect(areaBetween([0, 1], top, bottom, x2, y2)).toBe(
      "0.0,150.0 1000.0,0.0 1000.0,300.0 0.0,300.0",
    );
  });
  it("empty index list yields an empty area", () => {
    expect(areaToBaseline([], values, x, y, 300)).toBe("");
  });
});

describe("yTicks", () => {
  it("produces 5 ticks top-to-bottom", () => {
    const ticks = yTicks(100, (v) => String(Math.round(v)));
    expect(ticks.map((t) => t.label)).toEqual(["100", "75", "50", "25", "0"]);
    expect(ticks.map((t) => t.topPct)).toEqual([0, 25, 50, 75, 100]);
  });
});

describe("sparklinePoints", () => {
  it("returns empty for no data", () => {
    expect(sparklinePoints([])).toBe("");
  });
  it("plots a flat single value at x=0", () => {
    expect(sparklinePoints([5])).toBe("0.0,20.5");
  });
  it("spreads multiple points across the width", () => {
    const pts = sparklinePoints([0, 10]).split(" ");
    expect(pts).toHaveLength(2);
    expect(pts[0].startsWith("0.0,")).toBe(true);
    expect(pts[1].startsWith("64.0,")).toBe(true);
  });
});

describe("tooltipIndexFromX", () => {
  it("maps the cursor to the nearest index", () => {
    expect(tooltipIndexFromX(0, 1000, 11)).toBe(0);
    expect(tooltipIndexFromX(1000, 1000, 11)).toBe(10);
    expect(tooltipIndexFromX(500, 1000, 11)).toBe(5);
  });
  it("clamps out-of-range offsets", () => {
    expect(tooltipIndexFromX(-50, 1000, 11)).toBe(0);
    expect(tooltipIndexFromX(5000, 1000, 11)).toBe(10);
  });
  it("returns 0 for a single point", () => {
    expect(tooltipIndexFromX(123, 1000, 1)).toBe(0);
  });
});
