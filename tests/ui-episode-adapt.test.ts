// Episode view-model adapter tests (T4.4). Lock the tricky mappings from the
// FIXED read-layer shapes to what the episode components render: availability-
// driven quiet KPI cards, gap-break daily-trends layers (F2 AC-4), launch bar/
// tick geometry + the pre-migration message, distribution vs T20, the engagement
// score + CTR degradation, and dual retention-curve interpolation + drop-offs.

import { describe, expect, it } from "vitest";
import type {
  EpisodeTiles,
  LaunchPanel,
  EpisodeDailyTrends,
  EpisodeDistribution,
  EpisodeEngagement,
  AvailabilityMap,
  EpisodeHeader,
} from "@/lib/db/queries/episode";
import type { EpisodeRetention, NormalizedCurve } from "@/lib/db/queries/retention";
import type { Benchmark } from "@/lib/db/queries";
import {
  adaptHeader,
  adaptKpiCards,
  adaptDailyTrends,
  adaptLaunch,
  adaptDistribution,
  adaptEngagement,
  adaptRetention,
  PODCAST_SERIES_COLOR,
} from "@/app/components/episode/adapt";
import { colors, source } from "@/app/components/tokens";

// ── builders ──────────────────────────────────────────────────────────────────

const allOk: AvailabilityMap = { megaphone: "ok", youtube: "ok", spotify: "ok", reach: "no_data_yet" };

function header(over: Partial<EpisodeHeader> = {}): EpisodeHeader {
  return {
    id: 300,
    showId: 1,
    title: "The Power of Saying No",
    episodeNumber: 142,
    releaseDate: "2026-10-04",
    releaseDateStatus: "known",
    durationS: 4900,
    ...over,
  };
}

function bench(value: number | null, cohortSize = 13, windowConsidered = 14, note = "note"): Benchmark {
  return { value, cohortSize, windowConsidered, coverageNote: note, windowLabel: "Trailing 20 episodes (median)" };
}

function tiles(over: Partial<Record<string, number | null>> = {}): EpisodeTiles {
  const v = (k: string, d: number | null) => (k in over ? over[k]! : d);
  return {
    tf: "30d",
    from: "2026-10-05",
    to: "2026-10-11",
    totalPlays: { unitLabel: "Total plays (mixed units)", definitionText: "additive", fromData: true },
    tiles: [
      { key: "total_plays", label: "Total Plays", value: v("total_plays", 34316), unit: "mixed", mixedUnits: true },
      { key: "downloads", label: "Downloads", value: v("downloads", 16312), unit: "downloads" },
      { key: "views", label: "YouTube Views", value: v("views", 13344), unit: "views" },
      { key: "spotify_plays", label: "Spotify Plays", value: v("spotify_plays", 4660), unit: "plays" },
      { key: "spotify_listeners", label: "Spotify Listeners", value: v("spotify_listeners", 3842), unit: "listeners" },
      { key: "median_completion", label: "Median Completion", value: v("median_completion", 61), unit: "%", publishAnchored: true },
      { key: "avg_view_duration", label: "Avg. View Duration", value: v("avg_view_duration", 1674), unit: "seconds" },
      { key: "first_7_days", label: "First 7 Days", value: v("first_7_days", 34316), unit: "downloads", publishAnchored: true },
    ],
  };
}

function launch(over: Partial<LaunchPanel> = {}): LaunchPanel {
  return {
    preMigration: false,
    message: null,
    checkpoints: [
      { key: "day1", label: "Day 1", value: 14380, shareOfWeek1: 0.419, benchmark: bench(12600), deltaVsT20: { pct: 14.1, direction: "up" } },
      { key: "day2", label: "Day 2", value: 23389, shareOfWeek1: 0.682, benchmark: bench(21400), deltaVsT20: { pct: 9.3, direction: "up" } },
      { key: "day3", label: "Day 3", value: 29347, shareOfWeek1: 0.855, benchmark: bench(26900), deltaVsT20: { pct: 9.1, direction: "up" } },
      { key: "week1", label: "Week 1", value: 34316, shareOfWeek1: 1, benchmark: bench(31200), deltaVsT20: { pct: 10, direction: "up" } },
    ],
    ...over,
  };
}

// ── adaptHeader ──────────────────────────────────────────────────────────────

describe("adaptHeader", () => {
  it("builds the EP tile, meta line, and source dots from availability='ok'", () => {
    const h = adaptHeader(header(), allOk);
    expect(h.epTile).toBe("EP·142");
    expect(h.metaLine).toBe("Episode 142 · Released Oct 4");
    expect(h.sourceDots).toEqual([source.megaphone.color, source.youtube.color, source.spotify.color]);
    expect(h.sourcesSummary).toBe("3 sources · synced nightly");
  });

  it("falls back to EP·— for a null episode number and drops absent-source dots", () => {
    const h = adaptHeader(header({ episodeNumber: null }), { megaphone: "ok", youtube: "not_on_platform", spotify: "ok", reach: "not_on_platform" });
    expect(h.epTile).toBe("EP·—");
    expect(h.metaLine).toBe("Released Oct 4");
    expect(h.sourceDots).toHaveLength(2);
    expect(h.sourcesSummary).toBe("2 sources · synced nightly");
  });
});

// ── adaptKpiCards ────────────────────────────────────────────────────────────

describe("adaptKpiCards", () => {
  it("renders all 8 cards with values when every source is ok", () => {
    const cards = adaptKpiCards(tiles(), allOk, launch());
    expect(cards).toHaveLength(8);
    expect(cards.every((c) => !c.quiet)).toBe(true);
    expect(cards.find((c) => c.key === "median_completion")!.value).toBe("61%");
    expect(cards.find((c) => c.key === "avg_view_duration")!.value).toBe("27m 54s");
    expect(cards.find((c) => c.key === "first_7_days")!.caption).toContain("vs trailing-20 median");
  });

  it("goes quiet (no number) for the YouTube cards when the episode isn't on YouTube", () => {
    const avail: AvailabilityMap = { megaphone: "ok", youtube: "not_on_platform", spotify: "ok", reach: "not_on_platform" };
    const cards = adaptKpiCards(tiles(), avail, launch());
    const views = cards.find((c) => c.key === "views")!;
    const avg = cards.find((c) => c.key === "avg_view_duration")!;
    expect(views.quiet).toBe(true);
    expect(views.value).toBeNull();
    expect(views.caption).toBe("Not on YouTube");
    expect(avg.quiet).toBe(true);
    // Non-YouTube cards stay populated.
    expect(cards.find((c) => c.key === "downloads")!.quiet).toBe(false);
  });

  it("quiets First 7 Days for a pre-migration episode regardless of lifetime downloads", () => {
    const cards = adaptKpiCards(tiles(), allOk, launch({ preMigration: true, message: "no launch" }));
    const first7 = cards.find((c) => c.key === "first_7_days")!;
    expect(first7.quiet).toBe(true);
    expect(first7.caption).toContain("Apr 2024");
  });
});

// ── adaptDailyTrends ─────────────────────────────────────────────────────────

function dailyTrends(podcast: (number | null)[], youtube: (number | null)[]): EpisodeDailyTrends {
  const dates = ["2026-10-05", "2026-10-06", "2026-10-07"];
  return {
    from: dates[0],
    to: dates[2],
    series: [
      { key: "podcast", label: "Podcast plays (downloads + Spotify)", points: dates.map((date, i) => ({ date, value: podcast[i] })) },
      { key: "youtube", label: "YouTube views", points: dates.map((date, i) => ({ date, value: youtube[i] })) },
    ],
  };
}

describe("adaptDailyTrends", () => {
  it("colors the combined podcast series in a distinct non-Spotify color (the accent)", () => {
    const vm = adaptDailyTrends(dailyTrends([10, 20, 30], [1, 2, 3]), { podcast: true, youtube: true });
    const podcast = vm.layers.find((l) => l.key === "podcast")!;
    expect(podcast.color).toBe(PODCAST_SERIES_COLOR);
    expect(podcast.color).toBe(colors.accent);
    expect(podcast.color).not.toBe(source.spotify.color);
  });

  it("breaks the podcast line at a null (gap, not a zero)", () => {
    const vm = adaptDailyTrends(dailyTrends([10, null, 30], [1, 2, 3]), { podcast: true, youtube: true });
    expect(vm.layers.find((l) => l.key === "podcast")!.segments).toHaveLength(2);
    expect(vm.layers.find((l) => l.key === "youtube")!.segments).toHaveLength(1);
    const tip = vm.tooltip(1)!;
    expect(tip.rows.find((r) => r.name.startsWith("Podcast"))!.value).toBe("no data");
  });

  it("hiding a series drops its layer; the legend reflects on/off", () => {
    const vm = adaptDailyTrends(dailyTrends([10, 20, 30], [1, 2, 3]), { podcast: true, youtube: false });
    expect(vm.layers.find((l) => l.key === "youtube")).toBeUndefined();
    expect(vm.legend.find((l) => l.key === "youtube")!.on).toBe(false);
    expect(vm.legend.find((l) => l.key === "podcast")!.on).toBe(true);
  });
});

// ── adaptLaunch ──────────────────────────────────────────────────────────────

describe("adaptLaunch", () => {
  it("renders 4 rows with a clamped bar + benchmark tick and the always-on cohort note", () => {
    const vm = adaptLaunch(launch());
    expect(vm.preMigration).toBe(false);
    expect(vm.rows).toHaveLength(4);
    const day1 = vm.rows.find((r) => r.key === "day1")!;
    // bar = value/week1 = 14380/34316 ≈ 41.9%; tick = 12600/34316 ≈ 36.7%.
    expect(day1.barWidth).toBe(`${(14380 / 34316) * 100}%`);
    expect(day1.benchLeft).toBe(`${(12600 / 34316) * 100}%`);
    expect(day1.delta.arrow).toBe("▲");
    expect(vm.benchmarkNote).toBe("note");
  });

  it("shows the message card (no rows) for a pre-migration episode", () => {
    const vm = adaptLaunch(launch({ preMigration: true, message: "Launch data not available for pre-migration episodes." }));
    expect(vm.preMigration).toBe(true);
    expect(vm.rows).toHaveLength(0);
    expect(vm.message).toMatch(/pre-migration/);
  });

  it("drops the tick and shows the coverage note when a row's benchmark is null", () => {
    const l = launch();
    l.checkpoints[0].benchmark = bench(null, 0, 14, "No same-era episodes to benchmark this launch against yet.");
    const vm = adaptLaunch(l);
    const day1 = vm.rows.find((r) => r.key === "day1")!;
    expect(day1.benchLeft).toBeNull();
    expect(day1.coverageNote).toContain("No same-era episodes");
  });
});

// ── adaptDistribution ────────────────────────────────────────────────────────

function distribution(): EpisodeDistribution {
  return {
    total: 34316,
    totalPlays: { unitLabel: "Total plays (mixed units)", definitionText: null, fromData: true },
    rows: [
      { source: "megaphone", label: "Megaphone", unit: "downloads · incl. Apple", value: 16312, share: 0.475, benchmark: bench(19904, 13, 14), deltaVsT20: { pct: 18, direction: "down" } },
      { source: "youtube", label: "YouTube", unit: "views", value: 13344, share: 0.389, benchmark: bench(12810, 6, 14), deltaVsT20: { pct: 4.2, direction: "up" } },
      { source: "spotify", label: "Spotify", unit: "plays", value: 4660, share: 0.136, benchmark: bench(5102, 14, 14), deltaVsT20: { pct: 8.7, direction: "down" } },
    ],
  };
}

describe("adaptDistribution", () => {
  it("builds count + delta + T20-median labels and shows a coverage note only for thin cohorts", () => {
    const rows = adaptDistribution(distribution());
    const mega = rows.find((r) => r.key === "megaphone")!;
    expect(mega.countLabel).toBe("16,312 downloads · incl. Apple");
    expect(mega.delta.arrow).toBe("▼");
    expect(mega.benchLabel).toBe("T20 median: 19,904");
    expect(mega.pctLabel).toBe("47.5% of total plays (mixed units)");
    // youtube cohort (6) < window (14) → coverage note present.
    expect(rows.find((r) => r.key === "youtube")!.coverageNote).not.toBeNull();
    // spotify cohort (14) == window (14) → no note.
    expect(rows.find((r) => r.key === "spotify")!.coverageNote).toBeNull();
  });
});

// ── adaptEngagement ──────────────────────────────────────────────────────────

function engagement(over: Partial<EpisodeEngagement> = {}): EpisodeEngagement {
  return {
    availability: "ok",
    grid: [
      { key: "likes", label: "Likes", value: 1390, rate: 0.0173, sourceTag: "YouTube" },
      { key: "comments", label: "Comments", value: 667, rate: 0.0083, sourceTag: "YouTube" },
      { key: "shares", label: "Shares", value: 787, rate: 0.0098, sourceTag: "YouTube" },
      { key: "subscribers", label: "New Subscribers", value: 216, rate: 0.0027, sourceTag: "YouTube" },
      { key: "total_engagement", label: "Total Engagement", value: 2844, rate: 0.0355, sourceTag: "YouTube" },
    ],
    ctr: {
      availability: "no_data_yet",
      ctr: null,
      impressions: null,
      deltaVsT20: { pct: null, direction: "flat" },
      benchmark: bench(null, 0, 14, "CTR benchmark thin"),
      sparkline: [],
      lastUpdated: null,
    },
    score: { score: 35, band: "Fair" },
    ...over,
  };
}

describe("adaptEngagement", () => {
  it("maps the score band color and quiets the CTR tile while reach is still landing", () => {
    const vm = adaptEngagement(engagement());
    expect(vm.available).toBe(true);
    expect(vm.score.value).toBe("35");
    expect(vm.score.band).toBe("Fair");
    expect(vm.cells).toHaveLength(5);
    expect(vm.ctr.quiet).toBe("First data ~Jul 4");
  });

  it("renders the rich CTR treatment when reach data is present", () => {
    const vm = adaptEngagement(
      engagement({
        ctr: {
          availability: "ok",
          ctr: 0.0179,
          impressions: 497928,
          deltaVsT20: { pct: 6.2, direction: "up" },
          benchmark: bench(0.0165, 12, 14),
          sparkline: [0.01, 0.012, 0.015, 0.018],
          lastUpdated: "2026-10-09",
        },
      }),
    );
    expect(vm.ctr.quiet).toBeNull();
    expect(vm.ctr.ctrLabel).toBe("1.8%");
    expect(vm.ctr.delta!.arrow).toBe("▲");
    expect(vm.ctr.sparkPoints).not.toBe("");
    expect(vm.ctr.impressionsLabel).toBe("498K impressions");
  });

  // F6 AC-2 / EARS F3-F6: "WHEN impressions/CTR lag behind other YouTube metrics,
  // THE SYSTEM SHALL display their own last-updated date." The reach report lags
  // ~2 days behind the other engagement metrics, so the CTR tile must surface its
  // OWN as-of date when reach has landed, and never fabricate one before it has.
  it("surfaces reach's own last-updated date on the CTR tile (F6 AC-2)", () => {
    const withReach = adaptEngagement(
      engagement({
        ctr: {
          availability: "ok",
          ctr: 0.0179,
          impressions: 497928,
          deltaVsT20: { pct: 6.2, direction: "up" },
          benchmark: bench(0.0165, 12, 14),
          sparkline: [0.01, 0.012, 0.015, 0.018],
          lastUpdated: "2026-10-09",
        },
      }),
    );
    // The tile carries reach's own freshness date, distinct from the other metrics.
    expect(withReach.ctr.lastUpdatedLabel).toBe("Reach · as of Oct 9");

    // Before reach lands, it degrades to a generic lag note — never a fake date.
    const noReach = adaptEngagement(engagement());
    expect(noReach.ctr.lastUpdatedLabel).toBe("Reach · lags ~2 days");
  });

  it("shows a no-data score and marks the panel unavailable off-YouTube", () => {
    const vm = adaptEngagement(engagement({ availability: "not_on_platform", score: { score: null, band: "Unknown" } }));
    expect(vm.available).toBe(false);
    expect(vm.score.value).toBe("—");
    expect(vm.score.band).toBe("No data");
  });
});

// ── adaptRetention ───────────────────────────────────────────────────────────

function curve(platform: "youtube" | "spotify", pts: [number, number][], durationS: number | null, dropoffs?: NormalizedCurve["dropoffs"]): NormalizedCurve {
  return {
    platform,
    points: pts.map(([elapsedRatio, retainedRatio]) => ({ elapsedRatio, retainedRatio })),
    durationS,
    dropoffs,
  };
}

describe("adaptRetention", () => {
  it("interpolates both curves onto a shared grid and formats the Spotify drop-off footer", () => {
    const retention: EpisodeRetention = {
      youtube: curve("youtube", [[0, 1], [0.5, 0.5], [1, 0.2]], 4900),
      spotify: curve("spotify", [[0, 1], [0.5, 0.6], [1, 0.3]], 4900, [
        { shareGone: 0.25, atSecond: 520 },
        { shareGone: 0.5, atSecond: 2480 },
        { shareGone: 0.75, atSecond: null }, // never crosses → omitted
      ]),
    };
    const vm = adaptRetention(retention);
    expect(vm.empty).toBe(false);
    expect(vm.hasYoutube && vm.hasSpotify).toBe(true);
    expect(vm.layers).toHaveLength(2);
    expect(vm.note).toBeNull();
    // Crosshair at the start reads ~100% for both; at the end reads the tails.
    const tip0 = vm.tooltip(0)!;
    expect(tip0.label).toBe("Time: 0:00");
    expect(tip0.rows.find((r) => r.name === "YouTube")!.value).toBe("100.0%");
    // Drop-off footer: null atSecond dropped, times formatted m:ss.
    expect(vm.dropoffs).toHaveLength(2);
    expect(vm.dropoffs[0]).toEqual({ label: "25%", at: "8:40" });
    expect(vm.dropoffs[1]).toEqual({ label: "50%", at: "41:20" });
  });

  it("draws a single curve + a note when only one platform reported", () => {
    const vm = adaptRetention({ youtube: null, spotify: curve("spotify", [[0, 1], [1, 0.4]], 3000) });
    expect(vm.empty).toBe(false);
    expect(vm.layers).toHaveLength(1);
    expect(vm.note).toContain("Spotify retention only");
  });

  it("is empty (card quiet state) when neither platform reported a curve", () => {
    expect(adaptRetention({ youtube: null, spotify: null }).empty).toBe(true);
    // An empty points array counts as no curve.
    expect(adaptRetention({ youtube: null, spotify: curve("spotify", [], 3000) }).empty).toBe(true);
  });
});
