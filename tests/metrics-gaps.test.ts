// T1.7: gap-vs-zero rendering (solution.md §Complex Logic, PRD F2 AC-4).
//
// A missing date renders 0 ONLY if a successful sync run's window covered it;
// otherwise it renders as a gap — the dashboard never fabricates a zero.

import { describe, expect, it } from "vitest";
import { coverageFromSyncRuns, gapsVsZeros } from "../lib/metrics/gaps";

describe("gapsVsZeros — the three outcomes", () => {
  it("value when a row exists; zero when covered-but-empty; gap when uncovered", () => {
    const out = gapsVsZeros({
      from: "2026-06-01",
      to: "2026-06-05",
      rows: [{ date: "2026-06-02", value: 120 }],
      coverage: [{ start: "2026-06-01", end: "2026-06-03" }],
    });
    expect(out).toEqual([
      { date: "2026-06-01", render: "zero" }, // covered, no row -> true zero
      { date: "2026-06-02", render: "value", value: 120 },
      { date: "2026-06-03", render: "zero" },
      { date: "2026-06-04", render: "gap" }, // no coverage -> gap, never 0
      { date: "2026-06-05", render: "gap" },
    ]);
  });

  it("a stored 0 renders as a value (a real measurement, not a fabricated zero)", () => {
    const out = gapsVsZeros({
      from: "2026-06-01",
      to: "2026-06-01",
      rows: [{ date: "2026-06-01", value: 0 }],
      coverage: [],
    });
    expect(out).toEqual([{ date: "2026-06-01", render: "value", value: 0 }]);
  });

  it("coverage interval endpoints are inclusive", () => {
    const out = gapsVsZeros({
      from: "2026-06-01",
      to: "2026-06-03",
      rows: [],
      coverage: [{ start: "2026-06-02", end: "2026-06-02" }],
    });
    expect(out.map((r) => r.render)).toEqual(["gap", "zero", "gap"]);
  });

  it("a row wins even without coverage (data present is data present)", () => {
    const out = gapsVsZeros({
      from: "2026-06-01",
      to: "2026-06-01",
      rows: [{ date: "2026-06-01", value: 7 }],
      coverage: [],
    });
    expect(out).toEqual([{ date: "2026-06-01", render: "value", value: 7 }]);
  });

  it("handles month boundaries when iterating dates", () => {
    const out = gapsVsZeros({
      from: "2026-01-30",
      to: "2026-02-02",
      rows: [],
      coverage: [{ start: "2026-01-01", end: "2026-12-31" }],
    });
    expect(out.map((r) => r.date)).toEqual([
      "2026-01-30",
      "2026-01-31",
      "2026-02-01",
      "2026-02-02",
    ]);
  });

  it("rejects malformed dates and reversed ranges with plain-language errors", () => {
    expect(() =>
      gapsVsZeros({ from: "6/1/2026", to: "2026-06-05", rows: [], coverage: [] }),
    ).toThrow(/YYYY-MM-DD/);
    expect(() =>
      gapsVsZeros({ from: "2026-06-05", to: "2026-06-01", rows: [], coverage: [] }),
    ).toThrow(/before/);
  });
});

describe("coverageFromSyncRuns", () => {
  it("turns each SUCCESSFUL run into its trailing window (run day minus windowDays through run day)", () => {
    const intervals = coverageFromSyncRuns(
      [{ source: "spotify", started_at: "2026-07-02T13:59:40Z", status: "success" }],
      { windowDays: 14 },
    );
    expect(intervals).toEqual([{ start: "2026-06-18", end: "2026-07-02" }]);
  });

  it("ignores failed and partial runs — they covered nothing reliably", () => {
    const intervals = coverageFromSyncRuns([
      { source: "spotify", started_at: "2026-07-01T05:00:00Z", status: "failed" },
      { source: "spotify", started_at: "2026-07-02T05:00:00Z", status: "partial" },
    ]);
    expect(intervals).toEqual([]);
  });

  it("defaults to the 14-day trailing window from the solution design", () => {
    const intervals = coverageFromSyncRuns([
      { source: "megaphone_export", started_at: "2026-07-02T00:00:00Z", status: "success" },
    ]);
    expect(intervals).toEqual([{ start: "2026-06-18", end: "2026-07-02" }]);
  });

  it("end-to-end with gapsVsZeros: dates before the first successful run render as gaps", () => {
    const coverage = coverageFromSyncRuns([
      { source: "spotify", started_at: "2026-07-02T05:00:00Z", status: "success" },
    ]);
    const out = gapsVsZeros({
      from: "2026-06-16",
      to: "2026-06-19",
      rows: [{ date: "2026-06-19", value: 3 }],
      coverage,
    });
    expect(out).toEqual([
      { date: "2026-06-16", render: "gap" },
      { date: "2026-06-17", render: "gap" },
      { date: "2026-06-18", render: "zero" },
      { date: "2026-06-19", render: "value", value: 3 },
    ]);
  });
});
