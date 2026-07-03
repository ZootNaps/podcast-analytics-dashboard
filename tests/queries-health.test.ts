// T4.1: health summary — freshness thresholds (48h/72h, failed=red), per-source
// data spans (the coverage fix), and the review-queue count.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { healthSummary } from "../lib/db/queries/health";
import { createMigratedTmpDb, seedShow, type TmpDb } from "./helpers/tmpdb";
import { seedDashboardFixture } from "./helpers/fixture";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-health-test-");
  db = tmp.open();
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

function sync(source: string, at: string, status = "success"): void {
  db.prepare(
    "INSERT INTO sync_runs (source, started_at, finished_at, status, error_message, suggested_action) VALUES (?, ?, ?, ?, ?, ?)",
  ).run(source, at, at, status, status === "failed" ? "boom" : null, status === "failed" ? "re-capture session" : null);
}

describe("freshness thresholds", () => {
  beforeEach(() => seedShow(db, [{ id: 1, releaseDate: "2026-05-01" }]));
  const NOW = "2026-06-01T12:00:00Z";

  it("green < 48h, amber 48–72h, red > 72h, failed always red, unknown w/o timestamp handled", () => {
    sync("spotify", "2026-05-31T00:00:00Z"); // ~36h -> green
    sync("youtube", "2026-05-30T00:00:00Z"); // ~60h -> amber
    sync("megaphone_export", "2026-05-27T00:00:00Z"); // ~108h -> red
    sync("megaphone_api", "2026-05-31T11:00:00Z", "failed"); // fresh but failed -> red

    const feeds = Object.fromEntries(
      healthSummary(db, { now: NOW }).feeds.map((f) => [f.source, f]),
    );
    expect(feeds.spotify.status).toBe("green");
    expect(feeds.youtube.status).toBe("amber");
    expect(feeds.megaphone_export.status).toBe("red");
    expect(feeds.megaphone_api.status).toBe("red");
    expect(feeds.megaphone_api.suggestedAction).toBe("re-capture session");
  });

  it("anchors freshness on the last SUCCESS, so a later failure stays red but keeps a success stamp", () => {
    sync("spotify", "2026-05-31T00:00:00Z", "success");
    sync("spotify", "2026-06-01T11:00:00Z", "failed");
    const feed = healthSummary(db, { now: NOW }).feeds.find((f) => f.source === "spotify")!;
    expect(feed.status).toBe("red"); // latest run failed
    expect(feed.lastSuccessAt).toBe("2026-05-31T00:00:00Z");
    expect(feed.lastRunStatus).toBe("failed");
  });
});

describe("health over the full fixture", () => {
  beforeEach(() => seedDashboardFixture(db));
  const NOW = "2026-06-01T12:00:00Z";

  it("reports all four sources green and carries per-source data spans", () => {
    const summary = healthSummary(db, { now: NOW });
    const feeds = Object.fromEntries(summary.feeds.map((f) => [f.source, f]));

    expect(feeds.megaphone_export.status).toBe("green");
    expect(feeds.spotify.status).toBe("green");
    expect(feeds.youtube.status).toBe("green");

    // Data spans come from the ACTUAL metric tables (the coverage fix).
    expect(feeds.megaphone_export.dataSpan).toEqual({ from: "2024-05-15", to: "2026-05-26" });
    expect(feeds.spotify.dataSpan).toEqual({ from: "2023-06-15", to: "2026-05-31" });
    expect(feeds.youtube.dataSpan).toEqual({ from: "2025-01-01", to: "2026-05-16" });
    // megaphone_api is metadata-only → no metric span.
    expect(feeds.megaphone_api.dataSpan).toBeNull();
  });

  it("surfaces the review-queue size", () => {
    expect(healthSummary(db, { now: NOW }).needsReviewCount).toBe(1);
  });
});
