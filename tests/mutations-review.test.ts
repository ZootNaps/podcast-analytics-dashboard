// T4.2: the review write module directly (on a writable handle), covering the
// re-target guard rails that the fixture's single review link can exercise but
// the route tests don't reach: confirming onto a missing or already-linked
// episode, and that a rejected guard-rail failure leaves the row unchanged.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { confirmMatch, rejectMatch, ReviewError } from "@/lib/db/mutations/review";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { EP, seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-mut-review-");
  db = tmp.open();
  seedDashboardFixture(db);
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

const reviewLinkId = (): number =>
  (
    db
      .prepare("SELECT rowid AS id FROM episode_platform_link WHERE needs_review = 1")
      .get() as { id: number }
  ).id;

const needsReviewOf = (linkId: number): number =>
  (
    db
      .prepare("SELECT needs_review AS v FROM episode_platform_link WHERE rowid = ?")
      .get(linkId) as { v: number }
  ).v;

describe("confirmMatch — re-target guard rails", () => {
  it("rejects a target episode that does not exist (400) and leaves the link under review", () => {
    const linkId = reviewLinkId();
    expect(() => confirmMatch(db, linkId, 999999)).toThrowError(ReviewError);
    try {
      confirmMatch(db, linkId, 999999);
    } catch (err) {
      expect((err as ReviewError).status).toBe(400);
    }
    expect(needsReviewOf(linkId)).toBe(1); // transaction rolled back / never wrote
  });

  it("rejects a target that already has a Spotify link (400)", () => {
    const linkId = reviewLinkId();
    // ep501 (reviewCandidate) already holds a Spotify link in the fixture.
    expect(() => confirmMatch(db, linkId, EP.reviewCandidate)).toThrowError(/already has a Spotify link/);
    expect(needsReviewOf(linkId)).toBe(1);
  });

  it("confirms onto the same episode when no target is given", () => {
    const linkId = reviewLinkId();
    const updated = confirmMatch(db, linkId);
    expect(updated.episodeId).toBe(EP.needsReview);
    expect(updated.needsReview).toBe(0);
    expect(updated.matchConfidence).toBe(1);
  });
});

describe("rejectMatch", () => {
  it("is idempotent-safe and keeps match_method='manual'", () => {
    const linkId = reviewLinkId();
    const first = rejectMatch(db, linkId);
    expect(first.matchMethod).toBe("manual");
    expect(first.matchConfidence).toBe(0);
    // Rejecting again (already resolved) still succeeds — the link still exists.
    const second = rejectMatch(db, linkId);
    expect(second.needsReview).toBe(0);
  });

  it("404s on a link that does not exist", () => {
    expect(() => rejectMatch(db, 999999)).toThrowError(ReviewError);
    try {
      rejectMatch(db, 999999);
    } catch (err) {
      expect((err as ReviewError).status).toBe(404);
    }
  });
});
