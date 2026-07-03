// T4.1: timeframe semantics — window ends yesterday, previous window is the
// equal-length period immediately before, "all" spans from the show's start.

import { describe, expect, it } from "vitest";
import {
  isTimeframe,
  previousRange,
  resolveTimeframe,
  windowEnd,
} from "../lib/db/queries/timeframe";

const TODAY = "2026-06-01";

describe("resolveTimeframe", () => {
  it("ends every windowed range on YESTERDAY (freshest days settle)", () => {
    expect(windowEnd(TODAY)).toBe("2026-05-31");
    expect(resolveTimeframe("7d", { today: TODAY }).to).toBe("2026-05-31");
  });

  it("7d spans 7 inclusive days ending yesterday", () => {
    expect(resolveTimeframe("7d", { today: TODAY })).toEqual({
      from: "2026-05-25",
      to: "2026-05-31",
    });
  });

  it("30d and 90d span 30 and 90 inclusive days", () => {
    expect(resolveTimeframe("30d", { today: TODAY })).toEqual({
      from: "2026-05-02",
      to: "2026-05-31",
    });
    expect(resolveTimeframe("90d", { today: TODAY })).toEqual({
      from: "2026-03-03",
      to: "2026-05-31",
    });
  });

  it("all spans from the supplied show start to yesterday", () => {
    expect(resolveTimeframe("all", { today: TODAY, allStart: "2017-01-02" })).toEqual({
      from: "2017-01-02",
      to: "2026-05-31",
    });
  });

  it("all without a start is a clear error (never guesses)", () => {
    expect(() => resolveTimeframe("all", { today: TODAY })).toThrow(/allStart/);
  });
});

describe("previousRange", () => {
  it("is the equal-length window immediately before the current one", () => {
    // Current 7d = 05-25..05-31; previous = 05-18..05-24.
    expect(previousRange("7d", { today: TODAY })).toEqual({
      from: "2026-05-18",
      to: "2026-05-24",
    });
  });

  it("30d previous is the 30 days before the current 30", () => {
    // Current 30d = 05-02..05-31; previous = 04-02..05-01.
    expect(previousRange("30d", { today: TODAY })).toEqual({
      from: "2026-04-02",
      to: "2026-05-01",
    });
  });

  it("is null for all-time (no prior period to compare)", () => {
    expect(previousRange("all", { today: TODAY, allStart: "2017-01-02" })).toBeNull();
  });
});

describe("isTimeframe", () => {
  it("accepts the four tokens and rejects others", () => {
    for (const tf of ["7d", "30d", "90d", "all"]) expect(isTimeframe(tf)).toBe(true);
    expect(isTimeframe("1y")).toBe(false);
    expect(isTimeframe("")).toBe(false);
  });
});
