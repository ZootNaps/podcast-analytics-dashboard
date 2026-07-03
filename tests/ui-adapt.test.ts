// View-model adapter tests (T4.3). These lock the tricky mappings from the
// FIXED read-layer shapes to what the components render: gap-break chart layers
// (PRD F2 AC-4), the all-time stitched boundary + tooltips, KPI/breakdown/
// followers/top-episode formatting, and the health banner/coverage derivation.

import { describe, expect, it } from "vitest";
import type {
  ShowKpis,
  ShowTimeline,
  PlatformBreakdown,
  FollowersPanel,
  TopEpisodes,
} from "@/lib/db/queries";
import type { HealthSummary } from "@/lib/db/queries/health";
import {
  adaptKpis,
  adaptChart,
  adaptBreakdown,
  adaptFollowers,
  adaptTopEpisodes,
  adaptHealth,
  adaptCoverage,
  type WindowedChartVM,
  type StitchedChartVM,
} from "@/app/components/overview/adapt";

// ── Windowed chart: gap-break is the load-bearing assertion ───────────────────

function windowedTimeline(): Extract<ShowTimeline, { mode: "windowed" }> {
  return {
    mode: "windowed",
    from: "2026-06-01",
    to: "2026-06-03",
    plottedTotal: 45,
    annotations: [],
    series: [
      {
        source: "megaphone",
        unit: "Megaphone downloads (IAB)",
        total: 30,
        points: [
          { date: "2026-06-01", value: 10 },
          { date: "2026-06-02", value: null }, // coverage hole
          { date: "2026-06-03", value: 20 },
        ],
      },
      {
        source: "youtube",
        unit: "YouTube views",
        total: 6,
        points: [
          { date: "2026-06-01", value: 1 },
          { date: "2026-06-02", value: 2 },
          { date: "2026-06-03", value: 3 },
        ],
      },
      {
        source: "spotify",
        unit: "Spotify plays",
        total: 9,
        points: [
          { date: "2026-06-01", value: 3 },
          { date: "2026-06-02", value: 3 },
          { date: "2026-06-03", value: 3 },
        ],
      },
    ],
  };
}

describe("adaptChart — windowed gap breaks (F2 AC-4)", () => {
  it("splits the gapped source's layer into two segments (a discontinuity)", () => {
    const vm = adaptChart(windowedTimeline(), "7d", {}, "Stacked area") as WindowedChartVM;
    const mega = vm.layers.find((l) => l.key === "megaphone")!;
    expect(mega.segments).toHaveLength(2); // broken at the null day
    const youtube = vm.layers.find((l) => l.key === "youtube")!;
    expect(youtube.segments).toHaveLength(1); // fully covered
  });

  it("tooltip says 'no data' for the gapped source and drops it from the total", () => {
    const vm = adaptChart(windowedTimeline(), "7d", {}, "Stacked area") as WindowedChartVM;
    const tip = vm.tooltip(1)!; // the gap day
    expect(tip.label).toBe("Jun 2");
    const megaRow = tip.rows.find((r) => r.name === "Downloads")!;
    expect(megaRow.value).toBe("no data");
    // total excludes the gap: youtube 2 + spotify 3 = 5
    expect(tip.total).toBe("5");
  });

  it("also breaks in Lines mode", () => {
    const vm = adaptChart(windowedTimeline(), "7d", {}, "Lines") as WindowedChartVM;
    const mega = vm.layers.find((l) => l.key === "megaphone")!;
    expect(mega.segments).toHaveLength(2);
  });

  it("hiding a source drops its layer and its toggle reads hidden", () => {
    const vm = adaptChart(windowedTimeline(), "7d", { youtube: true }, "Stacked area") as WindowedChartVM;
    expect(vm.layers.find((l) => l.key === "youtube")).toBeUndefined();
    expect(vm.toggles.find((t) => t.key === "youtube")!.hidden).toBe(true);
    // total row now excludes youtube
    const tip = vm.tooltip(0)!;
    expect(tip.rows.map((r) => r.name)).toEqual(["Downloads", "Spotify plays"]);
  });

  it("empty selection produces no layers (allowed empty plot)", () => {
    const vm = adaptChart(
      windowedTimeline(),
      "7d",
      { megaphone: true, youtube: true, spotify: true },
      "Stacked area",
    ) as WindowedChartVM;
    expect(vm.layers).toHaveLength(0);
    expect(vm.tooltip(0)).toBeNull();
  });
});

// ── All-time stitched chart ───────────────────────────────────────────────────

function stitchedTimeline(): Extract<ShowTimeline, { mode: "stitched" }> {
  return {
    mode: "stitched",
    from: "2023-01-01",
    to: "2026-06-30",
    boundary: "2024-04-01",
    plottedTotal: 12000,
    annotations: [],
    points: [
      { month: "2023-01-01", value: 1000, source: "spotify_pre_migration", unit: "Spotify plays" },
      { month: "2024-04-01", value: 5000, source: "megaphone_post_migration", unit: "Megaphone downloads (IAB)" },
      { month: "2024-05-01", value: 6000, source: "megaphone_post_migration", unit: "Megaphone downloads (IAB)" },
    ],
    eras: [
      { source: "spotify_pre_migration", label: "Spotify plays", start: "2023-01-01", end: "2024-03-31" },
      { source: "megaphone_post_migration", label: "Megaphone downloads (IAB)", start: "2024-04-01", end: "2026-06-30" },
    ],
  };
}

describe("adaptChart — stitched all-time", () => {
  it("renders the boundary annotation with the source-change copy", () => {
    const vm = adaptChart(stitchedTimeline(), "all", {}, "Stacked area") as StitchedChartVM;
    expect(vm.mode).toBe("stitched");
    expect(vm.annotation!.label).toContain("Apr 2024");
    expect(vm.annotation!.label).toContain("source change: Spotify plays → Megaphone downloads");
    expect(vm.annotation!.leftPct).toBeCloseTo(50, 5); // boundary at index 1 of 3
  });

  it("splits into a green (pre) and orange (post) layer", () => {
    const vm = adaptChart(stitchedTimeline(), "all", {}, "Stacked area") as StitchedChartVM;
    expect(vm.layers).toHaveLength(2);
    expect(vm.layers[0].key).toBe("spotify_pre_migration");
    expect(vm.layers[1].key).toBe("megaphone_post_migration");
    expect(vm.eras).toHaveLength(2);
  });

  it("tooltip names the right source per era", () => {
    const vm = adaptChart(stitchedTimeline(), "all", {}, "Stacked area") as StitchedChartVM;
    expect(vm.tooltip(0)!.rows[0].name).toContain("Spotify");
    expect(vm.tooltip(1)!.rows[0].name).toContain("Megaphone");
    expect(vm.tooltip(0)!.total).toBeNull(); // stitched has no mixed total
  });
});

// ── KPI tiles ─────────────────────────────────────────────────────────────────

describe("adaptKpis", () => {
  it("all-time tiles carry a neutral caption pill and compact values", () => {
    const kpis: ShowKpis = {
      tf: "all",
      from: "2017-01-01",
      to: "2026-06-30",
      totalPlays: { unitLabel: "Total plays (mixed units)", definitionText: "Additive by T3.5 verdict", fromData: true },
      tiles: [
        { key: "total_plays", label: "Total Plays", value: 1990000, unit: "Total plays (mixed units)", delta: { pct: null, direction: "flat" }, sparkline: [1, 2, 3], caption: "all time", mixedUnits: true },
        { key: "avg_view_duration", label: "Avg. View Duration", value: 822, unit: "seconds (avg view duration)", delta: { pct: null, direction: "flat" }, sparkline: [], caption: "current" },
      ],
    };
    const v = adaptKpis(kpis);
    expect(v[0].value).toBe("1.99M");
    expect(v[0].delta.text).toBe("all time");
    expect(v[0].info).toContain("Additive by T3.5 verdict");
    // The mixed-units composite carries its qualifier as visible label text.
    expect(v[0].label).toBe("Total Plays (mixed units)");
    // A single-unit tile keeps its plain label (no qualifier appended).
    expect(v[1].label).toBe("Avg. View Duration");
    expect(v[1].value).toBe("13m 42s");
  });

  it("windowed tiles show the delta percent", () => {
    const kpis: ShowKpis = {
      tf: "7d",
      from: "2026-06-25",
      to: "2026-07-01",
      totalPlays: { unitLabel: "Total plays (mixed units)", definitionText: null, fromData: false },
      tiles: [
        { key: "downloads", label: "Downloads", value: 24180, unit: "Megaphone downloads (IAB)", delta: { pct: 9.1, direction: "up" }, sparkline: [1, 2], caption: "this window" },
      ],
    };
    const v = adaptKpis(kpis);
    expect(v[0].value).toBe("24,180");
    expect(v[0].delta.text).toBe("9.1%");
    expect(v[0].delta.arrow).toBe("▲");
  });
});

// ── Breakdown / followers / top episodes ─────────────────────────────────────

describe("adaptBreakdown", () => {
  it("bars are relative to the largest source; % is share of total", () => {
    const b: PlatformBreakdown = {
      tf: "7d",
      total: 100,
      totalPlays: { unitLabel: "Total plays (mixed units)", definitionText: null, fromData: false },
      rows: [
        { source: "megaphone", label: "Megaphone (incl. Apple)", unit: "Megaphone downloads (IAB)", value: 60, share: 0.6 },
        { source: "youtube", label: "YouTube", unit: "YouTube views", value: 30, share: 0.3 },
        { source: "spotify", label: "Spotify", unit: "Spotify plays", value: 10, share: 0.1 },
      ],
    };
    const v = adaptBreakdown(b);
    expect(v.rows[0].barPct).toBe("100%");
    expect(v.rows[1].barPct).toBe("50%");
    expect(v.rows[0].pctLabel).toBe("60.0%");
    expect(v.rows[0].countLabel).toBe("60 downloads");
    expect(v.rows[1].countLabel).toBe("30 views");
  });
});

describe("adaptFollowers", () => {
  it("breaks the area at a gap and builds the week pill", () => {
    const f: FollowersPanel = {
      current: 19412,
      changeInWindow: 200,
      weekChange: 92,
      series: [
        { date: "2026-05-25", value: 19000 },
        { date: "2026-05-26", value: null },
        { date: "2026-05-27", value: 19100 },
        { date: "2026-05-28", value: 19412 },
      ],
    };
    const v = adaptFollowers(f);
    expect(v.current).toBe("19,412");
    expect(v.weekPill!.arrow).toBe("▲");
    expect(v.weekPill!.text).toBe("+92 this wk");
    expect(v.segments).toHaveLength(2); // gap splits the area
    expect(v.axisLabels).toHaveLength(4);
  });

  it("shows a down pill for a negative week and no pill when unknown", () => {
    const down = adaptFollowers({ current: 100, changeInWindow: -5, weekChange: -5, series: [] });
    expect(down.weekPill!.arrow).toBe("▼");
    const none = adaptFollowers({ current: 100, changeInWindow: null, weekChange: null, series: [] });
    expect(none.weekPill).toBeNull();
  });
});

describe("adaptTopEpisodes", () => {
  it("labels the value column by rankBy and builds a clean source-mix", () => {
    const t: TopEpisodes = {
      tf: "7d",
      rankBy: "downloads",
      rows: [
        {
          rank: 1,
          episodeId: 300,
          title: "The Power of Saying No",
          releaseDate: "2026-05-10",
          value: 24180,
          rankMetricUnit: "Megaphone downloads (IAB)",
          sourceMix: { megaphone: 0.5, youtube: 0.3, spotify: 0.2 },
          deltaVsT20: { pct: 31, direction: "up" },
          benchmarkValue: 18000,
        },
      ],
    };
    const v = adaptTopEpisodes(t);
    expect(v.columnLabel).toBe("Downloads");
    expect(v.rows[0].valueLabel).toBe("24,180");
    expect(v.rows[0].dateLabel).toBe("Published May 10");
    expect(v.rows[0].mix.map((m) => m.width)).toEqual(["50%", "30%", "20%"]);
    expect(v.rows[0].delta.text).toBe("31.0%");
  });

  it("relabels the column for all-time (Total Plays)", () => {
    const v = adaptTopEpisodes({ tf: "all", rankBy: "total_plays", rows: [] });
    expect(v.columnLabel).toBe("Total Plays");
  });
});

// ── Health: banner, connected sources, coverage ──────────────────────────────

function healthSummary(): HealthSummary {
  return {
    generatedAt: "2026-07-02T00:00:00Z",
    needsReviewCount: 2,
    feeds: [
      {
        source: "megaphone_export",
        lastSuccessAt: "2026-07-01T02:00:00Z",
        lastRunAt: "2026-07-01T02:00:00Z",
        lastRunStatus: "success",
        ageHours: 10,
        status: "green",
        errorMessage: null,
        suggestedAction: null,
        dataSpan: { from: "2024-04-01", to: "2026-07-01" },
      },
      {
        source: "youtube",
        lastSuccessAt: "2026-06-29T02:00:00Z",
        lastRunAt: "2026-07-02T02:00:00Z",
        lastRunStatus: "failed",
        ageHours: 72,
        status: "red",
        errorMessage: "OAuth token expired",
        suggestedAction: "Re-run npm run sync after re-authing YouTube",
        dataSpan: { from: "2026-04-15", to: "2026-06-28" },
      },
      {
        source: "spotify",
        lastSuccessAt: "2026-07-01T02:00:00Z",
        lastRunAt: "2026-07-01T02:00:00Z",
        lastRunStatus: "success",
        ageHours: 12,
        status: "green",
        errorMessage: null,
        suggestedAction: null,
        dataSpan: { from: "2017-01-02", to: "2026-07-01" },
      },
    ],
  };
}

describe("adaptHealth", () => {
  it("maps the three display sources with statuses", () => {
    const v = adaptHealth(healthSummary());
    expect(v.connectedSources.map((s) => s.name)).toEqual(["Megaphone", "YouTube", "Spotify"]);
    expect(v.connectedSources[0].statusLabel).toBe("● Nightly");
    expect(v.connectedSources[1].statusLabel).toBe("● Stale");
  });

  it("degrades only the failing source with a plain-language message", () => {
    const v = adaptHealth(healthSummary());
    expect(v.degraded).toHaveLength(1);
    expect(v.degraded[0].message).toContain("YouTube data is 3 days old");
    expect(v.degraded[0].message).toContain("last sync failed");
    expect(v.degraded[0].message).toContain("Re-run npm run sync");
  });

  it("carries the review count and freshest data date", () => {
    const v = adaptHealth(healthSummary());
    expect(v.reviewCount).toBe(2);
    expect(v.asOf).toBe("2026-07-01");
  });

  it("derives the coverage row from real data spans", () => {
    const cov = adaptCoverage(healthSummary());
    expect(cov.map((c) => c.key)).toEqual(["megaphone", "youtube", "spotify"]);
    expect(cov[2].label).toContain("Jan 2017");
    expect(cov[0].label).toContain("Apr 2024");
  });
});
