// T4.2: health route — returns the summary shape with per-source data spans and
// the review-queue count.

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { GET as healthGET } from "@/app/api/health/route";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let prevDbPath: string | undefined;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-api-health-");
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

describe("GET /api/health", () => {
  it("returns per-source feeds with real data spans and the review-queue count", async () => {
    const res = await healthGET();
    expect(res.status).toBe(200);
    const body = await res.json();

    const feeds = Object.fromEntries(
      body.feeds.map((f: { source: string }) => [f.source, f]),
    );
    // Data spans come from the ACTUAL metric tables (the coverage fix).
    expect(feeds.megaphone_export.dataSpan).toEqual({ from: "2024-05-15", to: "2026-05-26" });
    expect(feeds.spotify.dataSpan).toEqual({ from: "2023-06-15", to: "2026-05-31" });
    // megaphone_api is metadata-only → no metric span.
    expect(feeds.megaphone_api.dataSpan).toBeNull();

    expect(body.needsReviewCount).toBe(1);
  });
});
