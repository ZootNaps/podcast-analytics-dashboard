// T4.1: episode-level queries — the subtle bit. Window-relative panels honor
// the timeframe; launch + First 7 Days stay publish-anchored. Plus Total Plays
// composition, same-coverage-era launch benchmarks, availability states,
// distribution vs T20, engagement score, and gap-vs-zero in daily trends.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  episodeAvailability,
  episodeDailyTrends,
  episodeDistribution,
  episodeEngagement,
  episodeLaunch,
  episodeMetrics,
  episodeTiles,
} from "../lib/db/queries/episode";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { EP, FIXTURE_TODAY, seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let db: Database.Database;
const TODAY = FIXTURE_TODAY;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-episode-test-");
  db = tmp.open();
  seedDashboardFixture(db);
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

describe("window-relative vs publish-anchored independence", () => {
  it("changing the timeframe never changes the launch panel or First 7 Days", () => {
    const launch7 = episodeMetrics(db, EP.threeSource, { tf: "7d", today: TODAY }).launch;
    const launch30 = episodeMetrics(db, EP.threeSource, { tf: "30d", today: TODAY }).launch;
    const launchAll = episodeMetrics(db, EP.threeSource, { tf: "all", today: TODAY }).launch;
    expect(launch7).toEqual(launch30);
    expect(launch30).toEqual(launchAll);

    const first7 = (tf: "7d" | "30d" | "all") =>
      episodeTiles(db, EP.threeSource, { tf, today: TODAY }).tiles.find((t) => t.key === "first_7_days")!.value;
    expect(first7("7d")).toBe(first7("30d"));
    expect(first7("30d")).toBe(first7("all"));
  });

  it("window-relative tiles DO change with the timeframe (downloads: 7d < 30d)", () => {
    const dl = (tf: "7d" | "30d" | "all") =>
      episodeTiles(db, EP.threeSource, { tf, today: TODAY }).tiles.find((t) => t.key === "downloads")!.value!;
    // ep300 downloads land 2026-05-10..16; the 7d window (05-25..05-31) misses them.
    expect(dl("7d")).toBe(0);
    expect(dl("30d")).toBe(2000);
    expect(dl("all")).toBe(2000); // lifetime = summed daily; the stale 10000 snapshot is never read
  });
});

describe("Total Plays composition", () => {
  it("all-time = megaphone lifetime + spotify lifetime plays + youtube views (mixed units)", () => {
    const t = episodeTiles(db, EP.threeSource, { tf: "all", today: TODAY }).tiles.find((x) => x.key === "total_plays")!;
    // Lifetime per source = summed daily: 2000 downloads + 1960 starts + 4900 views.
    expect(t.value).toBe(2000 + 1960 + 4900);
    expect(t.mixedUnits).toBe(true);
  });

  it("windowed = downloads + Spotify starts + views over the window", () => {
    const t = episodeTiles(db, EP.threeSource, { tf: "30d", today: TODAY }).tiles.find((x) => x.key === "total_plays")!;
    // 30d: downloads 2000 + starts 1960 + views 4900.
    expect(t.value).toBe(2000 + 1960 + 4900);
  });
});

describe("launch panel — publish-anchored + same-coverage-era benchmarks", () => {
  it("computes cumulative downloads and a same-era T20 median that excludes pre-migration episodes", () => {
    const launch = episodeLaunch(db, EP.threeSource);
    expect(launch.preMigration).toBe(false);
    const day1 = launch.checkpoints.find((c) => c.key === "day1")!;
    const week1 = launch.checkpoints.find((c) => c.key === "week1")!;
    expect(day1.value).toBe(1000);
    expect(week1.value).toBe(2000);
    // Cohort = 14 prior episodes; 13 are same-era (ep100, a 2023 episode, is excluded).
    expect(day1.benchmark.windowConsidered).toBe(14);
    expect(day1.benchmark.cohortSize).toBe(13);
    expect(day1.benchmark.value).toBe(800); // all same-era launches share this curve
    expect(week1.benchmark.value).toBe(1800);
    expect(day1.deltaVsT20.direction).toBe("up"); // 1000 > 800
  });

  it("reports launch unavailable for a pre-migration episode", () => {
    const launch = episodeLaunch(db, EP.preMigrationSpotifyOnly);
    expect(launch.preMigration).toBe(true);
    expect(launch.message).toMatch(/pre-migration/);
    expect(launch.checkpoints.every((c) => c.value === null)).toBe(true);
  });
});

describe("availability map — four states", () => {
  it("classifies each source for the three-source, no-YouTube, and pre-migration episodes", () => {
    const three = episodeAvailability(db, EP.threeSource, { tf: "all", today: TODAY });
    expect(three.megaphone).toBe("ok");
    expect(three.youtube).toBe("ok");
    expect(three.spotify).toBe("ok");
    expect(three.reach).toBe("no_data_yet"); // linked via YouTube, but no reach rows yet

    const noYt = episodeAvailability(db, EP.noYoutubeLink, { tf: "all", today: TODAY });
    expect(noYt.youtube).toBe("not_on_platform");
    expect(noYt.megaphone).toBe("ok");

    const pre = episodeAvailability(db, EP.preMigrationSpotifyOnly, { tf: "all", today: TODAY });
    expect(pre.megaphone).toBe("not_on_platform"); // no Megaphone link at all
    expect(pre.spotify).toBe("ok");
  });

  it("distinguishes pre_coverage (linked but predates the source era) from no_data_yet", () => {
    // A linked-to-YouTube episode released before the YouTube data era, no rows.
    db.prepare(
      "INSERT INTO episodes (id, show_id, title, normalized_title, release_date) VALUES (600, 1, 'Old YT', 'old yt', '2024-01-01')",
    ).run();
    db.prepare(
      "INSERT INTO episode_platform_link (episode_id, platform, external_id, match_method, match_confidence, needs_review, matched_at) VALUES (600, 'youtube', 'yt600', 'exact_id', 1.0, 0, '2026-05-30T00:00:00Z')",
    ).run();
    const avail = episodeAvailability(db, 600, { tf: "all", today: TODAY });
    // YouTube data era starts 2025-01-01; ep 600 (2024-01-01) predates it.
    expect(avail.youtube).toBe("pre_coverage");
  });
});

describe("distribution vs T20 (lifetime, same-era median)", () => {
  it("uses lifetime per-source totals and same-coverage-era medians", () => {
    const dist = episodeDistribution(db, EP.threeSource);
    const byId = Object.fromEntries(dist.rows.map((r) => [r.source, r]));
    expect(byId.megaphone.value).toBe(2000); // summed daily launch curve
    expect(byId.youtube.value).toBe(4900);
    expect(byId.spotify.value).toBe(1960); // summed daily starts
    // Megaphone median: ep200 (1800) + 12 cohort (1800) = 13 contributors → 1800.
    expect(byId.megaphone.benchmark.value).toBe(1800);
    expect(byId.megaphone.benchmark.cohortSize).toBe(13);
    // YouTube median: only the 6 cohort episodes with YouTube data → 3000.
    expect(byId.youtube.benchmark.value).toBe(3000);
    expect(byId.youtube.benchmark.cohortSize).toBe(6);
    expect(byId.megaphone.deltaVsT20.direction).toBe("up"); // 2000 > 1800
    const shareSum = dist.rows.reduce((a, r) => a + r.share, 0);
    expect(shareSum).toBeCloseTo(1, 10);
  });
});

describe("engagement (YouTube)", () => {
  it("sums the grid over the window and scores against the trailing-20 cohort", () => {
    const eng = episodeEngagement(db, EP.threeSource, { tf: "all", today: TODAY });
    expect(eng.availability).toBe("ok");
    const byKey = Object.fromEntries(eng.grid.map((m) => [m.key, m]));
    expect(byKey.likes.value).toBe(1400); // 200 × 7 days
    expect(byKey.total_engagement.value).toBe(1400 + 630 + 770); // likes+comments+shares
    // Subject engagement rate far exceeds the cohort's → top band.
    expect(eng.score.band).toBe("Great");
    expect(eng.score.score).toBe(100);
    // No reach rows yet → CTR tile degrades gracefully.
    expect(eng.ctr.availability).toBe("no_data_yet");
    expect(eng.ctr.ctr).toBeNull();
    expect(eng.ctr.impressions).toBeNull();
  });
});

describe("daily trends — gap vs zero", () => {
  it("breaks the line before coverage (null) but shows true zeros inside coverage", () => {
    const trends = episodeDailyTrends(db, EP.threeSource, { tf: "30d", today: TODAY });
    const podcast = trends.series.find((s) => s.key === "podcast")!;
    const at = (d: string) => podcast.points.find((p) => p.date === d)!;
    // ep300 podcast data is 2026-05-10..16; coverage starts 05-10.
    expect(at("2026-05-05").value).toBeNull(); // before coverage → gap
    expect(at("2026-05-10").value).toBe(1400); // downloads 1000 + starts 400
    expect(at("2026-05-20").value).toBe(0); // covered, no data → true zero
  });
});

describe("episodeMetrics bundle", () => {
  it("assembles every panel for the modern episode", () => {
    const m = episodeMetrics(db, EP.threeSource, { tf: "30d", today: TODAY });
    expect(m.header.title).toBeTruthy();
    expect(m.tiles.tiles).toHaveLength(8);
    expect(m.launch.checkpoints).toHaveLength(4);
    expect(m.distribution.rows).toHaveLength(3);
    expect(m.retention.youtube).not.toBeNull();
    expect(m.retention.spotify).not.toBeNull();
    expect(m.availability.megaphone).toBe("ok");
  });
});
