// T4.1: show-level queries — Total Plays additivity (no double count), KPI
// windowing + deltas, stitched vs windowed timeline, breakdown, top episodes.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  platformBreakdown,
  showFollowers,
  showKpis,
  showTimeline,
  topEpisodes,
  totalPlaysAllTime,
} from "../lib/db/queries/show";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { EP, FIXTURE_TODAY, seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let db: Database.Database;
const TODAY = FIXTURE_TODAY;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-show-test-");
  db = tmp.open();
  seedDashboardFixture(db);
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

const raw = (sql: string): number =>
  (db.prepare(sql).get() as { v: number | null }).v ?? 0;

describe("totalPlaysAllTime — additivity, no double count", () => {
  it("equals all-time downloads + all-time Spotify plays + all-time YouTube views", () => {
    const dl = raw("SELECT COALESCE(SUM(downloads),0) v FROM megaphone_episode_daily");
    const plays = raw("SELECT COALESCE(SUM(plays),0) v FROM spotify_show_daily WHERE show_id=1");
    const views = raw("SELECT COALESCE(SUM(views),0) v FROM youtube_video_daily");
    expect(totalPlaysAllTime(db, 1)).toBe(dl + plays + views);
  });

  it("does NOT double-count the stitched pre-boundary Spotify (stitched sum ≠ downloads total)", () => {
    const stitched = raw("SELECT COALESCE(SUM(value),0) v FROM show_daily_downloads_stitched WHERE show_id=1");
    const plays = raw("SELECT COALESCE(SUM(plays),0) v FROM spotify_show_daily WHERE show_id=1");
    const views = raw("SELECT COALESCE(SUM(views),0) v FROM youtube_video_daily");
    // The naive "stitched + all Spotify + views" would double-count pre-boundary
    // Spotify (already inside the stitch); the real total must differ from it.
    expect(totalPlaysAllTime(db, 1)).not.toBe(stitched + plays + views);
  });
});

describe("showKpis", () => {
  it("all-time tiles use the additivity total and raw all-time source sums; deltas neutral", () => {
    const k = Object.fromEntries(showKpis(db, { tf: "all", today: TODAY }).tiles.map((t) => [t.key, t]));
    expect(k.total_plays.value).toBe(totalPlaysAllTime(db, 1));
    expect(k.total_plays.mixedUnits).toBe(true);
    expect(k.downloads.value).toBe(raw("SELECT SUM(downloads) v FROM megaphone_episode_daily"));
    expect(k.spotify_plays.value).toBe(raw("SELECT SUM(plays) v FROM spotify_show_daily WHERE show_id=1"));
    expect(k.youtube_views.value).toBe(raw("SELECT SUM(views) v FROM youtube_video_daily"));
    expect(k.total_plays.delta.pct).toBeNull(); // no baseline for all-time
  });

  it("windowed tiles sum each source over the window and rise vs an empty previous window", () => {
    const k = Object.fromEntries(showKpis(db, { tf: "30d", today: TODAY }).tiles.map((t) => [t.key, t]));
    // 30d window = 2026-05-02..05-31.
    expect(k.downloads.value).toBe(3800); // ep300 launch 2000 + ep400 launch 1800
    expect(k.youtube_views.value).toBe(4900); // ep300 launch-week views
    expect(k.spotify_plays.value).toBe(1050); // show-level daily plays in window
    expect(k.total_plays.value).toBe(3800 + 4900 + 1050);
    // Previous 30d window (Apr) is empty → a real rise.
    expect(k.total_plays.delta.direction).toBe("up");
  });
});

describe("showTimeline", () => {
  it("windowed mode returns three gap-aware source series that total the window", () => {
    const tl = showTimeline(db, { tf: "30d", today: TODAY });
    if (tl.mode !== "windowed") throw new Error("expected windowed mode");
    expect(tl.series.map((s) => s.source)).toEqual(["megaphone", "youtube", "spotify"]);
    const mega = tl.series.find((s) => s.source === "megaphone")!;
    expect(mega.total).toBe(3800);
    // A covered-but-empty day is a true zero (not a gap): 2026-05-05 sits inside
    // Megaphone's coverage span but has no data.
    const may5 = mega.points.find((p) => p.date === "2026-05-05");
    expect(may5).toEqual({ date: "2026-05-05", value: 0 });
    expect(tl.plottedTotal).toBe(3800 + 4900 + 1050);
  });

  it("all-time mode returns the stitched monthly timeline with the migration boundary + eras", () => {
    const tl = showTimeline(db, { tf: "all", today: TODAY });
    if (tl.mode !== "stitched") throw new Error("expected stitched mode");
    expect(tl.boundary).toBe("2024-04-01");
    // Pre-boundary months are Spotify plays; post are Megaphone downloads.
    const pre = tl.points.find((p) => p.month === "2023-06-01");
    const post = tl.points.find((p) => p.month === "2024-05-01");
    expect(pre?.source).toBe("spotify_pre_migration");
    expect(post?.source).toBe("megaphone_post_migration");
    // Plotted total equals the stitched view sum (no loss, no double count).
    expect(tl.plottedTotal).toBe(
      raw("SELECT COALESCE(SUM(value),0) v FROM show_daily_downloads_stitched WHERE show_id=1"),
    );
    // Migration annotation is in range; the 2026-06-11 plays-def is beyond yesterday.
    expect(tl.annotations.map((a) => a.kind)).toContain("migration");
    expect(tl.annotations.map((a) => a.kind)).not.toContain("spotify_plays_definition");
    expect(tl.eras.map((e) => e.source)).toEqual([
      "spotify_pre_migration",
      "megaphone_post_migration",
    ]);
  });
});

describe("platformBreakdown", () => {
  it("all-time shares of Total Plays sum to 1 (mixed units, labeled)", () => {
    const bd = platformBreakdown(db, { tf: "all", today: TODAY });
    expect(bd.total).toBe(totalPlaysAllTime(db, 1));
    const shareSum = bd.rows.reduce((a, r) => a + r.share, 0);
    expect(shareSum).toBeCloseTo(1, 10);
    expect(bd.totalPlays.unitLabel).toBeTruthy();
  });
});

describe("topEpisodes", () => {
  it("all-time ranks by Total Plays (design pin); the 3-source episode leads", () => {
    const top = topEpisodes(db, { tf: "all", today: TODAY });
    expect(top.rankBy).toBe("total_plays");
    expect(top.rows[0].episodeId).toBe(EP.threeSource); // 2000+1960+4900 = 8860 (summed daily)
    expect(top.rows[0].value).toBe(8860);
  });

  it("windowed ranks by downloads in the window", () => {
    const top = topEpisodes(db, { tf: "30d", today: TODAY });
    expect(top.rankBy).toBe("downloads");
    expect(top.rows[0].episodeId).toBe(EP.threeSource); // 2000 downloads > ep400's 1800
    expect(top.rows[0].value).toBe(2000);
  });

  it("windowed deltas are AGE-MATCHED: downloads-so-far vs the T20 median at the same age", () => {
    const top = topEpisodes(db, { tf: "30d", today: TODAY });
    const ep300 = top.rows.find((r) => r.episodeId === EP.threeSource)!;
    // ep300 is 22 days old on 2026-06-01 with 2000 cumulative downloads. Its 13
    // same-era cohort episodes each accumulated 1800 by day 22 (launch curves
    // end at week 1), so the benchmark is 1800 — NOT a lifetime median, which
    // would make every young episode read as a disaster.
    expect(ep300.benchmarkValue).toBe(1800);
    expect(ep300.deltaVsT20.direction).toBe("up"); // 2000 > 1800
    expect(ep300.deltaVsT20.pct).toBeCloseTo(((2000 - 1800) / 1800) * 100, 5);
  });
});

describe("showFollowers", () => {
  it("reports current total, the daily series, and a positive week change", () => {
    const f = showFollowers(db, { tf: "30d", today: TODAY });
    expect(f.current).toBe(19240);
    // Week change: 2026-05-31 (19240) minus the level just before 2026-05-25 (18960).
    expect(f.weekChange).toBe(280);
    expect(f.series.find((p) => p.date === "2026-05-31")?.value).toBe(19240);
  });
});
