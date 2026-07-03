// T4.2: show-level route handlers. Called directly with Request objects (no
// server spawn); the fixture DB is reached via $PODCAST_DB_PATH, exactly how the
// read-only client resolves the file in production.

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { GET as timelineGET } from "@/app/api/show/timeline/route";
import { GET as kpisGET } from "@/app/api/show/kpis/route";
import { GET as breakdownGET } from "@/app/api/show/breakdown/route";
import { GET as followersGET } from "@/app/api/show/followers/route";
import { GET as topEpisodesGET } from "@/app/api/show/top-episodes/route";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let prevDbPath: string | undefined;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-api-show-");
  const seed = tmp.open();
  seedDashboardFixture(seed);
  seed.close();
  prevDbPath = process.env.PODCAST_DB_PATH;
  process.env.PODCAST_DB_PATH = tmp.dbPath;
});
afterEach(() => {
  if (prevDbPath === undefined) delete process.env.PODCAST_DB_PATH;
  else process.env.PODCAST_DB_PATH = prevDbPath;
  tmp.cleanup();
});

const req = (path: string): Request => new Request(`http://localhost${path}`);

describe("GET /api/show/timeline", () => {
  it("returns the stitched mode for tf=all (the all-time monthly timeline)", async () => {
    const res = await timelineGET(req("/api/show/timeline?tf=all"));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.mode).toBe("stitched");
    expect(body.boundary).toBe("2024-04-01");
    expect(Array.isArray(body.points)).toBe(true);
    expect(body.eras.map((e: { source: string }) => e.source)).toEqual([
      "spotify_pre_migration",
      "megaphone_post_migration",
    ]);
  });

  it("returns the windowed mode (three source series) for a fixed timeframe", async () => {
    const res = await timelineGET(req("/api/show/timeline?tf=7d"));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.mode).toBe("windowed");
    expect(body.series.map((s: { source: string }) => s.source)).toEqual([
      "megaphone",
      "youtube",
      "spotify",
    ]);
  });

  it("rejects a missing tf with a 400 naming the valid tokens", async () => {
    const res = await timelineGET(req("/api/show/timeline"));
    expect(res.status).toBe(400);
    const body = await res.json();
    expect(body.error).toMatch(/tf/);
    expect(body.error).toMatch(/7d, 30d, 90d, all/);
  });

  it("rejects an invalid tf value with a 400 naming the received value", async () => {
    const res = await timelineGET(req("/api/show/timeline?tf=lifetime"));
    expect(res.status).toBe(400);
    const body = await res.json();
    expect(body.error).toMatch(/lifetime/);
  });
});

describe("GET /api/show/kpis", () => {
  it("returns the 8 KPI tiles and the labeled Total Plays composite", async () => {
    const res = await kpisGET(req("/api/show/kpis?tf=all"));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.tiles).toHaveLength(8);
    expect(body.tiles.find((t: { key: string }) => t.key === "total_plays").mixedUnits).toBe(true);
    expect(body.totalPlays.unitLabel).toBeTruthy();
  });
});

describe("GET /api/show/breakdown", () => {
  it("returns three source rows summing to the mixed-units total", async () => {
    const res = await breakdownGET(req("/api/show/breakdown?tf=all"));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.rows.map((r: { source: string }) => r.source)).toEqual([
      "megaphone",
      "youtube",
      "spotify",
    ]);
    const shareSum = body.rows.reduce((a: number, r: { share: number }) => a + r.share, 0);
    expect(shareSum).toBeCloseTo(1, 10);
  });
});

describe("GET /api/show/followers", () => {
  it("returns the current total and the daily series", async () => {
    const res = await followersGET(req("/api/show/followers?tf=all"));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(typeof body.current).toBe("number");
    expect(Array.isArray(body.series)).toBe(true);
  });
});

describe("GET /api/show/top-episodes", () => {
  it("all-time ranks by Total Plays", async () => {
    const res = await topEpisodesGET(req("/api/show/top-episodes?tf=all"));
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.rankBy).toBe("total_plays");
    expect(Array.isArray(body.rows)).toBe(true);
    expect(body.rows[0].sourceMix).toBeTruthy();
  });
});
