// T4.2: episodes-list route + episode-metrics route (id validation + 404/400).

import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { GET as episodesGET } from "@/app/api/episodes/route";
import { GET as metricsGET } from "@/app/api/episodes/[id]/metrics/route";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { EP, seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let prevDbPath: string | undefined;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-api-episodes-");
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
const params = (id: string) => ({ params: Promise.resolve({ id }) });

describe("GET /api/episodes", () => {
  it("returns every episode newest-first, with availability + source mix", async () => {
    const res = await episodesGET();
    expect(res.status).toBe(200);
    const body = await res.json();
    // 1 pre-migration + 1 two-source + 12 cohort + ep300/400/500/501 = 18.
    expect(body.count).toBe(18);
    expect(body.episodes).toHaveLength(18);

    // Newest known release date is ep501 (2026-05-26); it is Spotify-linked only.
    const first = body.episodes[0];
    expect(first.id).toBe(EP.reviewCandidate);
    expect(first.releaseDate).toBe("2026-05-26");
    expect(first.availability).toEqual({ megaphone: false, youtube: false, spotify: true });

    // ep300 is the three-source episode; lifetime = summed daily:
    // 2000 downloads + 1960 plays + 4900 views.
    const ep300 = body.episodes.find((e: { id: number }) => e.id === EP.threeSource);
    expect(ep300.totalPlays).toBe(8860);
    expect(ep300.availability).toEqual({ megaphone: true, youtube: true, spotify: true });
    const mixSum =
      ep300.sourceMix.megaphone + ep300.sourceMix.youtube + ep300.sourceMix.spotify;
    expect(mixSum).toBeCloseTo(1, 10);
  });
});

describe("GET /api/episodes/{id}/metrics", () => {
  it("returns the full bundle for a known episode", async () => {
    const res = await metricsGET(
      req(`/api/episodes/${EP.threeSource}/metrics?tf=all`),
      params(String(EP.threeSource)),
    );
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.header.id).toBe(EP.threeSource);
    expect(body.tiles.tiles).toHaveLength(8);
    expect(body.availability.megaphone).toBe("ok");
    expect(body.availability.youtube).toBe("ok");
  });

  it("400s on a non-numeric id (before touching the database)", async () => {
    const res = await metricsGET(req("/api/episodes/abc/metrics?tf=all"), params("abc"));
    expect(res.status).toBe(400);
    const body = await res.json();
    expect(body.error).toMatch(/episode id/);
  });

  it("404s on a numeric id that matches no episode", async () => {
    const res = await metricsGET(req("/api/episodes/999999/metrics?tf=all"), params("999999"));
    expect(res.status).toBe(404);
    const body = await res.json();
    expect(body.error).toMatch(/999999/);
  });

  it("400s on a missing tf (numeric id, no window)", async () => {
    const res = await metricsGET(
      req(`/api/episodes/${EP.threeSource}/metrics`),
      params(String(EP.threeSource)),
    );
    expect(res.status).toBe(400);
  });
});
