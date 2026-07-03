// T4.1: retention normalization — one shape for both platforms; YouTube
// passthrough, Spotify downsample + samples[0]=0 guard + percentiles footer.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  MAX_CURVE_POINTS,
  episodeRetention,
  spotifyRetention,
  youtubeRetention,
} from "../lib/db/queries/retention";
import { createMigratedTmpDb, seedShow, type TmpDb } from "./helpers/tmpdb";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-retention-test-");
  db = tmp.open();
  seedShow(db, [{ id: 1, releaseDate: "2026-05-10" }]);
  db.prepare("UPDATE episodes SET duration_s = 2400 WHERE id = 1").run();
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

function seedYoutube(): void {
  for (const [er, awr] of [[0.0, 1.0], [0.5, 0.6], [1.0, 0.3]] as const) {
    db.prepare(
      "INSERT INTO youtube_retention_curve (episode_id, elapsed_ratio, audience_watch_ratio, fetched_at) VALUES (1, ?, ?, '2026-05-31T00:00:00Z')",
    ).run(er, awr);
  }
}
function seedSpotify(samples: number[], firstIsZero = false): void {
  const arr = firstIsZero ? [0, ...samples.slice(1)] : samples;
  db.prepare(
    "INSERT INTO spotify_retention (episode_id, fetched_at, duration_s, sample_rate_ms, max_listeners, median_completion_pct, median_completion_s, p25, p50, p75, p95, p100, samples_json, ingestion_batch_id) " +
      "VALUES (1, '2026-05-31T00:00:00Z', 2400, 1000, 200, 61, 1464, 88, 71, 55, 40, 33, ?, 1)",
  ).run(JSON.stringify(arr));
}

describe("youtubeRetention — passthrough", () => {
  it("returns the stored points as-is (elapsed + audience_watch_ratio), ordered", () => {
    seedYoutube();
    const curve = youtubeRetention(db, 1)!;
    expect(curve.platform).toBe("youtube");
    expect(curve.durationS).toBe(2400);
    expect(curve.points).toEqual([
      { elapsedRatio: 0.0, retainedRatio: 1.0 },
      { elapsedRatio: 0.5, retainedRatio: 0.6 },
      { elapsedRatio: 1.0, retainedRatio: 0.3 },
    ]);
  });

  it("is null when the episode has no YouTube curve", () => {
    expect(youtubeRetention(db, 1)).toBeNull();
  });
});

describe("spotifyRetention — normalize + downsample + guard", () => {
  it("normalizes retainedRatio = samples[i]/samples[0] and downsamples to <= MAX_CURVE_POINTS", () => {
    const samples = Array.from({ length: 1000 }, (_, i) => 200 - Math.floor(i / 10));
    seedSpotify(samples);
    const curve = spotifyRetention(db, 1)!;
    expect(curve.platform).toBe("spotify");
    expect(curve.points.length).toBeLessThanOrEqual(MAX_CURVE_POINTS);
    expect(curve.points.length).toBe(MAX_CURVE_POINTS);
    // First point is the baseline (ratio 1.0) at elapsed 0.
    expect(curve.points[0]).toEqual({ elapsedRatio: 0, retainedRatio: 1 });
    // Last point elapsed ratio is exactly 1.
    expect(curve.points.at(-1)!.elapsedRatio).toBe(1);
    // Ratios are monotone-ish downward and never exceed 1.
    expect(curve.points.every((p) => p.retainedRatio <= 1)).toBe(true);
  });

  it("passes the drop-off percentiles + median completion through for the footer", () => {
    seedSpotify([200, 150, 100]);
    const curve = spotifyRetention(db, 1)!;
    expect(curve.percentiles).toEqual({ p25: 88, p50: 71, p75: 55, p95: 40, p100: 33 });
    expect(curve.medianCompletion).toEqual({ pct: 61, seconds: 1464 });
  });

  it("guards samples[0] = 0 → empty points, but keeps the footer data", () => {
    seedSpotify([100, 90, 80], true); // first sample forced to 0
    const curve = spotifyRetention(db, 1)!;
    expect(curve.points).toEqual([]);
    expect(curve.percentiles!.p25).toBe(88); // footer still available
    expect(curve.dropoffs).toBeUndefined(); // no baseline → no timestamps either
  });

  it("computes footer drop-off TIMESTAMPS (first second below 1 − shareGone)", () => {
    // Stepped decline with a known crossing at each threshold:
    // 100 → 74 (@10s, 25% gone) → 49 (@20s, 50%) → 24 (@30s, 75%) → 4 (@40s, 95%).
    const samples = [
      ...Array(10).fill(100),
      ...Array(10).fill(74),
      ...Array(10).fill(49),
      ...Array(10).fill(24),
      ...Array(10).fill(4),
    ];
    seedSpotify(samples);
    const marks = spotifyRetention(db, 1)!.dropoffs!;
    expect(marks.map((m) => [m.shareGone, m.atSecond])).toEqual([
      [0.25, 10],
      [0.5, 20],
      [0.75, 30],
      [0.95, 40],
    ]);
  });

  it("drop-off timestamp is null when retention never falls that far", () => {
    seedSpotify(Array(30).fill(100)); // nobody ever leaves
    const marks = spotifyRetention(db, 1)!.dropoffs!;
    expect(marks.every((m) => m.atSecond === null)).toBe(true);
  });

  it("is null when the episode has no Spotify retention row", () => {
    expect(spotifyRetention(db, 1)).toBeNull();
  });
});

describe("episodeRetention — both platforms in one call", () => {
  it("returns each platform independently (either may be null)", () => {
    seedYoutube();
    const r = episodeRetention(db, 1);
    expect(r.youtube).not.toBeNull();
    expect(r.spotify).toBeNull();
  });
});
