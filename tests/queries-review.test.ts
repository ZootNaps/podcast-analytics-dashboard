// T4.1: review queue read — lists needs_review links with episode context and
// nearby-date candidates.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { reviewQueue } from "../lib/db/queries/review";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { EP, seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-review-test-");
  db = tmp.open();
  seedDashboardFixture(db);
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

describe("reviewQueue", () => {
  it("lists only needs_review links, with a stable linkId and episode context", () => {
    const queue = reviewQueue(db);
    expect(queue).toHaveLength(1);
    const item = queue[0];
    expect(item.platform).toBe("spotify");
    expect(item.episodeId).toBe(EP.needsReview);
    expect(item.episode.title).toBe("Ambiguous Episode");
    expect(item.matchConfidence).toBe(0.6);
    expect(typeof item.linkId).toBe("number");
  });

  it("suggests nearby-date candidates and excludes the linked episode itself", () => {
    const item = reviewQueue(db)[0];
    const ids = item.candidates.map((c) => c.episodeId);
    expect(ids).toContain(EP.reviewCandidate); // 2026-05-26, one day away
    expect(ids).not.toContain(EP.needsReview);
  });

  it("returns an empty queue once nothing needs review", () => {
    db.prepare("UPDATE episode_platform_link SET needs_review = 0 WHERE needs_review = 1").run();
    expect(reviewQueue(db)).toEqual([]);
  });
});
