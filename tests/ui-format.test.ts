// Formatting tests (T4.3): the exact display strings the handoff shows, plus
// the gap-honest "—" for nulls and UTC-stable date formatting.

import { describe, expect, it } from "vitest";
import {
  formatCount,
  formatSigned,
  formatHours,
  formatDurationSeconds,
  formatShare,
  formatShortDate,
  formatMonthYear,
  formatDelta,
  EMDASH,
} from "@/app/components/format";

describe("formatCount", () => {
  it("groups mid-size integers", () => {
    expect(formatCount(24180)).toBe("24,180");
    expect(formatCount(19412)).toBe("19,412");
  });
  it("compacts large magnitudes", () => {
    expect(formatCount(1990000)).toBe("1.99M");
    expect(formatCount(526000)).toBe("526K");
    expect(formatCount(214000)).toBe("214K");
    expect(formatCount(100000)).toBe("100K");
  });
  it("shows a dash for null (never a fabricated zero)", () => {
    expect(formatCount(null)).toBe(EMDASH);
    expect(formatCount(undefined)).toBe(EMDASH);
  });
  it("renders a real zero as 0", () => {
    expect(formatCount(0)).toBe("0");
  });
});

describe("formatSigned / formatHours", () => {
  it("signs follower deltas", () => {
    expect(formatSigned(92)).toBe("+92");
    expect(formatSigned(-14)).toBe("-14");
    expect(formatSigned(null)).toBe(EMDASH);
  });
  it("suffixes watch hours", () => {
    expect(formatHours(500)).toBe("500 h");
    expect(formatHours(120000)).toBe("120K h");
    expect(formatHours(null)).toBe(EMDASH);
  });
});

describe("formatDurationSeconds", () => {
  it("renders minutes and seconds", () => {
    expect(formatDurationSeconds(822)).toBe("13m 42s");
    expect(formatDurationSeconds(0)).toBe("0m 00s");
  });
  it("switches to hours past 60 minutes", () => {
    expect(formatDurationSeconds(3785)).toBe("1h 03m");
  });
  it("dashes null", () => {
    expect(formatDurationSeconds(null)).toBe(EMDASH);
  });
});

describe("dates + share", () => {
  it("formats a share to one decimal percent", () => {
    expect(formatShare(0.628)).toBe("62.8%");
  });
  it("formats an ISO day as short month + day (UTC-stable)", () => {
    expect(formatShortDate("2026-10-06")).toBe("Oct 6");
    expect(formatShortDate("2026-05-31T00:00:00Z")).toBe("May 31");
    expect(formatShortDate(null)).toBe(EMDASH);
  });
  it("formats month + year", () => {
    expect(formatMonthYear("2024-04-01")).toBe("Apr 2024");
  });
});

describe("formatDelta", () => {
  it("renders an up pill with green + arrow", () => {
    const d = formatDelta({ pct: 12.4, direction: "up" });
    expect(d.arrow).toBe("▲");
    expect(d.text).toBe("12.4%");
  });
  it("renders a down pill with red", () => {
    const d = formatDelta({ pct: -6.2, direction: "down" });
    expect(d.arrow).toBe("▼");
    expect(d.text).toBe("6.2%");
  });
  it("renders a neutral dash with no baseline", () => {
    const d = formatDelta({ pct: null, direction: "flat" });
    expect(d.arrow).toBe(EMDASH);
    expect(d.text).toBe(EMDASH);
  });
  it("says 'new' when it rose from zero", () => {
    expect(formatDelta({ pct: null, direction: "up" }).text).toBe("new");
  });
  it("carries a neutral caption in all-time mode", () => {
    const d = formatDelta({ pct: 5, direction: "up" }, "since migration");
    expect(d.arrow).toBe(EMDASH);
    expect(d.text).toBe("since migration");
  });
});
