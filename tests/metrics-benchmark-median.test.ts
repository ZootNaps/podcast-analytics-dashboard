// T4.1: trailing-20 MEDIAN benchmark with the same-coverage-era rule.
// The scaffold's trailingAverage (mean) stays; this covers the median path the
// design + PRD F5 require.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  median,
  trailingCohort,
  trailingMedianBenchmark,
} from "../lib/metrics/benchmark";
import { createMigratedTmpDb, seedShow, type TmpDb } from "./helpers/tmpdb";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-median-test-");
  db = tmp.open();
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

describe("median()", () => {
  it("returns the middle value for odd counts", () => {
    expect(median([300, 100, 200])).toBe(200);
  });
  it("averages the two middles for even counts", () => {
    expect(median([100, 200, 300, 400])).toBe(250);
  });
  it("is null for an empty list (never a fake 0)", () => {
    expect(median([])).toBeNull();
  });
});

describe("trailingCohort — release-order, subject excluded", () => {
  beforeEach(() => {
    const eps = [];
    for (let i = 1; i <= 25; i++) {
      eps.push({ id: i, releaseDate: `2026-01-${String(i).padStart(2, "0")}` });
    }
    seedShow(db, eps);
  });

  it("takes the 20 episodes released immediately before the subject", () => {
    const cohort = trailingCohort(db, { showId: 1, subjectEpisodeId: 25 });
    expect(cohort.windowConsidered).toBe(20);
    // Newest first: 24, 23, ... 5. Never the subject (25) itself.
    expect(cohort.episodes[0].id).toBe(24);
    expect(cohort.episodes.map((e) => e.id)).not.toContain(25);
    expect(cohort.episodes.at(-1)!.id).toBe(5);
  });

  it("returns fewer for a young show and never includes the subject", () => {
    const cohort = trailingCohort(db, { showId: 1, subjectEpisodeId: 3 });
    expect(cohort.windowConsidered).toBe(2); // only eps 1 and 2 precede ep 3
    expect(cohort.episodes.map((e) => e.id)).toEqual([2, 1]);
  });
});

describe("trailingMedianBenchmark — same-coverage-era", () => {
  beforeEach(() => {
    // Subject ep 100 (2026-01-01). Cohort of 7 prior episodes: 5 post-migration
    // WITH Megaphone daily data, 2 pre-migration WITHOUT — the latter must not
    // zero-drag the Megaphone median. Lifetime = summed daily rows
    // (lib/metrics/lifetime.ts); the *_episode_total snapshots are not read.
    seedShow(db, [
      { id: 100, releaseDate: "2026-01-01" },
      { id: 1, releaseDate: "2025-01-01" },
      { id: 2, releaseDate: "2025-02-01" },
      { id: 3, releaseDate: "2025-03-01" },
      { id: 4, releaseDate: "2025-04-01" },
      { id: 5, releaseDate: "2025-05-01" },
      { id: 6, releaseDate: "2023-01-01" }, // pre-migration, no Megaphone data
      { id: 7, releaseDate: "2023-02-01" }, // pre-migration, no Megaphone data
    ]);
    const lifetimes = { 1: 100, 2: 200, 3: 300, 4: 400, 5: 500 } as Record<number, number>;
    for (const [id, dl] of Object.entries(lifetimes)) {
      db.prepare(
        "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (?, ?, ?, 1)",
      ).run(Number(id), `2025-0${id}-01`, dl);
    }
  });

  it("medians ONLY the cohort episodes that have the source's data", () => {
    const b = trailingMedianBenchmark(db, "megaphone_downloads", {
      showId: 1,
      subjectEpisodeId: 100,
    });
    expect(b.value).toBe(300); // median of 100,200,300,400,500
    expect(b.cohortSize).toBe(5); // 5 contributed
    expect(b.windowConsidered).toBe(7); // 7 were in the trailing window
    expect(b.coverageNote).toMatch(/5 of the 7/);
  });

  it("reports value null (not 0) when no cohort episode has the metric", () => {
    const b = trailingMedianBenchmark(db, "youtube_views", {
      showId: 1,
      subjectEpisodeId: 100,
    });
    expect(b.value).toBeNull();
    expect(b.cohortSize).toBe(0);
  });

  it("supports the total_plays composite metric", () => {
    // Give one cohort episode Spotify so total_plays > its downloads
    // (Spotify lifetime plays = summed daily `starts`).
    db.prepare(
      "INSERT INTO spotify_episode_daily (episode_id, metric_date, starts, ingestion_batch_id) VALUES (5, '2025-05-01', 1000, 1)",
    ).run();
    const b = trailingMedianBenchmark(db, "total_plays", { showId: 1, subjectEpisodeId: 100 });
    // Episode 5 total_plays = 500 + 1000 = 1500; others = their downloads.
    // Values: 100,200,300,400,1500 -> median 300.
    expect(b.value).toBe(300);
    expect(b.cohortSize).toBe(5);
  });

  it("rejects unknown metric keys with a plain-language error", () => {
    expect(() =>
      // @ts-expect-error deliberately wrong key
      trailingMedianBenchmark(db, "apple_plays", { showId: 1, subjectEpisodeId: 100 }),
    ).toThrow(/megaphone_downloads/);
  });
});
