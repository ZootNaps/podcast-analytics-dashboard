// T4.2: review queue GET + the confirm/reject POST write path, end-to-end
// against a seeded fixture reached via $PODCAST_DB_PATH (how the route resolves
// its DB). Proves the row changes, the episodes.spotify_matched refresh, and
// that a resolved link leaves the queue.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { GET as reviewQueueGET } from "@/app/api/review/route";
import { POST as reviewPOST } from "@/app/api/review/[linkId]/route";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { EP, seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let prevDbPath: string | undefined;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-api-review-");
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

/** The single needs_review link id in the fixture (ep500's ambiguous Spotify link). */
function needsReviewLinkId(): number {
  const db = tmp.open();
  const row = db
    .prepare("SELECT rowid AS id FROM episode_platform_link WHERE needs_review = 1")
    .get() as { id: number };
  db.close();
  return row.id;
}

/** Read one column off an episode via a fresh connection. */
function spotifyMatched(episodeId: number): number {
  const db = tmp.open();
  const row = db
    .prepare("SELECT spotify_matched AS v FROM episodes WHERE id = ?")
    .get(episodeId) as { v: number };
  db.close();
  return row.v;
}

const postReq = (linkId: number, body: unknown): Request =>
  new Request(`http://localhost/api/review/${linkId}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
const params = (linkId: string) => ({ params: Promise.resolve({ linkId }) });

describe("GET /api/review", () => {
  it("lists the one link awaiting review with a stable linkId", async () => {
    const res = await reviewQueueGET();
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body).toHaveLength(1);
    expect(body[0].platform).toBe("spotify");
    expect(body[0].episodeId).toBe(EP.needsReview);
    expect(typeof body[0].linkId).toBe("number");
  });
});

describe("POST /api/review/{linkId} — confirm", () => {
  it("locks the match (manual, confidence 1.0), refreshes spotify_matched, and clears the queue", async () => {
    const linkId = needsReviewLinkId();
    expect(spotifyMatched(EP.needsReview)).toBe(0); // not matched while under review

    const res = await reviewPOST(postReq(linkId, { action: "confirm" }), params(String(linkId)));
    expect(res.status).toBe(200);
    const updated = await res.json();
    expect(updated.linkId).toBe(linkId);
    expect(updated.needsReview).toBe(0);
    expect(updated.matchMethod).toBe("manual");
    expect(updated.matchConfidence).toBe(1);

    // A confirmed link (needs_review=0, confidence>0) now counts as matched.
    expect(spotifyMatched(EP.needsReview)).toBe(1);

    // And the queue is empty.
    const after = await (await reviewQueueGET()).json();
    expect(after).toHaveLength(0);
  });
});

describe("POST /api/review/{linkId} — reject", () => {
  it("records the decision (manual, confidence 0.0), leaves spotify_matched 0, and clears the queue", async () => {
    const linkId = needsReviewLinkId();

    const res = await reviewPOST(postReq(linkId, { action: "reject" }), params(String(linkId)));
    expect(res.status).toBe(200);
    const updated = await res.json();
    expect(updated.needsReview).toBe(0);
    expect(updated.matchMethod).toBe("manual"); // NOT 'rejected' — survives the nightly matcher
    expect(updated.matchConfidence).toBe(0);

    // A rejection (confidence 0.0) stays excluded from Spotify blends.
    expect(spotifyMatched(EP.needsReview)).toBe(0);

    const after = await (await reviewQueueGET()).json();
    expect(after).toHaveLength(0);
  });
});

describe("POST /api/review/{linkId} — input validation", () => {
  it("400s on an unknown action", async () => {
    const linkId = needsReviewLinkId();
    const res = await reviewPOST(postReq(linkId, { action: "delete" }), params(String(linkId)));
    expect(res.status).toBe(400);
    expect((await res.json()).error).toMatch(/confirm, reject/);
  });

  it("400s on a non-numeric linkId", async () => {
    const res = await reviewPOST(postReq(0, { action: "confirm" }), params("abc"));
    expect(res.status).toBe(400);
    expect((await res.json()).error).toMatch(/linkId/);
  });

  it("404s on a linkId that matches no link", async () => {
    const res = await reviewPOST(postReq(999999, { action: "confirm" }), params("999999"));
    expect(res.status).toBe(404);
    expect((await res.json()).error).toMatch(/999999/);
  });

  it("400s on a malformed JSON body", async () => {
    const linkId = needsReviewLinkId();
    const bad = new Request(`http://localhost/api/review/${linkId}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: "{not json",
    });
    const res = await reviewPOST(bad, params(String(linkId)));
    expect(res.status).toBe(400);
  });
});

// Guard: the queue read never 500s just because nothing needs review.
describe("GET /api/review — empty queue", () => {
  it("returns an empty array once everything is resolved", async () => {
    const db: Database.Database = tmp.open();
    db.prepare("UPDATE episode_platform_link SET needs_review = 0 WHERE needs_review = 1").run();
    db.close();
    const res = await reviewQueueGET();
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual([]);
  });
});
