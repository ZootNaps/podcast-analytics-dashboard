// T1.7: lib/metrics/benchmark.ts — trailing-20-full-length-episode average
// scaffold (PRD F5: "trailing-20-full-length-episode averages per platform,
// window labeled in the UI"). Lifetime values are summed from the NIGHTLY
// daily tables (lib/metrics/lifetime.ts) — the *_episode_total snapshots are
// frozen backfill artifacts and must never feed benchmarks.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { trailingAverage } from "../lib/metrics/benchmark";
import { createMigratedTmpDb, seedShow, type TmpDb } from "./helpers/tmpdb";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-benchmark-test-");
  db = tmp.open();
});

afterEach(() => {
  db.close();
  tmp.cleanup();
});

/**
 * 25 episodes, one per day (2026-01-01 .. 2026-01-25), episode id = day.
 * Lifetime downloads (one daily row on release day) = id * 100 so expected
 * averages are exact.
 */
function seedBenchmarkFixture() {
  const episodes = [];
  for (let i = 1; i <= 25; i++) {
    episodes.push({ id: i, releaseDate: `2026-01-${String(i).padStart(2, "0")}` });
  }
  seedShow(db, episodes);
  const insert = db.prepare(
    "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (?, ?, ?, 1)",
  );
  for (let i = 1; i <= 25; i++) insert.run(i, `2026-01-${String(i).padStart(2, "0")}`, i * 100);
}

describe("trailingAverage — trailing-20 benchmark scaffold", () => {
  beforeEach(seedBenchmarkFixture);

  it("averages the 20 most recent episodes by release date", () => {
    const result = trailingAverage(db, "megaphone_downloads", { showId: 1 });
    // Most recent 20 = episodes 6..25 -> avg(600..2500) = 1550.
    expect(result.average).toBe(1550);
    expect(result.episodesConsidered).toBe(20);
    expect(result.episodesWithData).toBe(20);
  });

  it("labels the window so the UI can display it (PRD F5)", () => {
    const result = trailingAverage(db, "megaphone_downloads", { showId: 1 });
    expect(result.windowLabel).toMatch(/[Tt]railing 20/);
  });

  it("can exclude the episode under comparison (benchmark = the 20 BEFORE it)", () => {
    const result = trailingAverage(db, "megaphone_downloads", {
      showId: 1,
      excludeEpisodeId: 25,
    });
    // Episodes 5..24 -> avg(500..2400) = 1450.
    expect(result.average).toBe(1450);
  });

  it("respects onOrBeforeDate (benchmark as of a past moment)", () => {
    const result = trailingAverage(db, "megaphone_downloads", {
      showId: 1,
      onOrBeforeDate: "2026-01-20",
    });
    // Episodes 1..20 -> avg(100..2000) = 1050.
    expect(result.average).toBe(1050);
    expect(result.episodesConsidered).toBe(20);
  });

  it("excludes episodes with unreliable dates (unknown_artifact) from the window", () => {
    // A 26th episode with an artifact date must never enter date-based logic
    // (requirements Feature 1 / F3 AC-5).
    db.prepare(
      "INSERT INTO episodes (id, show_id, title, normalized_title, release_date, release_date_status) " +
        "VALUES (26, 1, 'Artifact', 'artifact', NULL, 'unknown_artifact')",
    ).run();
    db.prepare(
      "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (26, '2026-01-26', 999999, 1)",
    ).run();
    const result = trailingAverage(db, "megaphone_downloads", { showId: 1 });
    expect(result.average).toBe(1550); // unchanged — episode 26 ignored
  });

  it("averages only episodes WITH data, and reports both counts so the UI can say 'avg of N of last 20'", () => {
    db.prepare("DELETE FROM megaphone_episode_daily WHERE episode_id IN (24, 25)").run();
    const result = trailingAverage(db, "megaphone_downloads", { showId: 1 });
    expect(result.episodesConsidered).toBe(20);
    expect(result.episodesWithData).toBe(18);
    // Episodes 6..23 -> avg(600..2300) = 1450.
    expect(result.average).toBe(1450);
  });

  it("returns average null (not 0) when no episode in the window has data", () => {
    db.prepare("DELETE FROM megaphone_episode_daily").run();
    const result = trailingAverage(db, "megaphone_downloads", { showId: 1 });
    expect(result.average).toBeNull();
    expect(result.episodesWithData).toBe(0);
  });

  it("works with fewer than 20 episodes (young shows) and says how many it used", () => {
    db.prepare("DELETE FROM megaphone_episode_daily WHERE episode_id > 5").run();
    db.prepare("DELETE FROM episodes WHERE id > 5").run();
    const result = trailingAverage(db, "megaphone_downloads", { showId: 1 });
    expect(result.episodesConsidered).toBe(5);
    expect(result.average).toBe(300); // avg(100..500)
  });

  it("supports the Spotify per-episode totals metric", () => {
    // Spotify lifetime "plays" sums the daily `starts` column (plays ≡ starts).
    db.prepare(
      "INSERT INTO spotify_episode_daily (episode_id, metric_date, streams, starts, ingestion_batch_id) VALUES (25, '2026-01-25', 4000, 5000, 1)",
    ).run();
    const plays = trailingAverage(db, "spotify_plays", { showId: 1 });
    expect(plays.average).toBe(5000);
    expect(plays.episodesWithData).toBe(1);
  });

  it("rejects unknown metric keys with a plain-language error listing the valid ones", () => {
    // @ts-expect-error — deliberately wrong key
    expect(() => trailingAverage(db, "apple_plays", { showId: 1 })).toThrow(
      /megaphone_downloads/,
    );
  });
});
