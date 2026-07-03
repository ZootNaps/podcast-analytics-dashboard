// T4.1: the coverage-credit-vs-recovery-span FIX. Coverage is derived from the
// ACTUAL data span (min/max metric_date) plus sync freshness, not a fixed
// 14-day credit — so a zero-value day recovered from a long outage reads as a
// true zero, not a gap.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { coverageForSource, lastSuccessfulSyncDay } from "../lib/metrics/coverage";
import { seriesWithGaps } from "../lib/metrics/gaps";
import { createMigratedTmpDb, seedShow, type TmpDb } from "./helpers/tmpdb";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-coverage-test-");
  db = tmp.open();
  seedShow(db, [{ id: 1, releaseDate: "2024-05-01" }]);
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

function mega(date: string, downloads: number): void {
  db.prepare(
    "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (1, ?, ?, 1)",
  ).run(date, downloads);
}
function sync(source: string, day: string, status = "success"): void {
  db.prepare(
    "INSERT INTO sync_runs (source, started_at, status) VALUES (?, ?, ?)",
  ).run(source, `${day}T02:00:00Z`, status);
}

describe("coverageForSource — actual data span", () => {
  it("spans MIN..MAX of the source's metric dates", () => {
    mega("2024-06-01", 100);
    mega("2024-06-10", 200);
    expect(coverageForSource(db, { table: "megaphone_episode_daily" })).toEqual([
      { start: "2024-06-01", end: "2024-06-10" },
    ]);
  });

  it("returns NO coverage for a source that has written nothing (→ gap, not zeros)", () => {
    expect(coverageForSource(db, { table: "youtube_video_daily" })).toEqual([]);
  });

  it("extends the span END forward to the freshest successful sync day", () => {
    mega("2024-06-01", 100);
    mega("2024-06-05", 200);
    sync("megaphone_export", "2024-06-09");
    expect(
      coverageForSource(db, { table: "megaphone_episode_daily", syncSource: "megaphone_export" }),
    ).toEqual([{ start: "2024-06-01", end: "2024-06-09" }]);
  });

  it("does NOT extend the end when the latest success is older than the last data day", () => {
    mega("2024-06-01", 100);
    mega("2024-06-20", 200);
    sync("megaphone_export", "2024-06-10");
    expect(
      coverageForSource(db, { table: "megaphone_episode_daily", syncSource: "megaphone_export" }),
    ).toEqual([{ start: "2024-06-01", end: "2024-06-20" }]);
  });

  it("scopes coverage to one episode when keyCol/keyVal are given", () => {
    db.prepare(
      "INSERT INTO episodes (id, show_id, title, normalized_title, release_date) VALUES (2, 1, 'B', 'b', '2024-05-02')",
    ).run();
    mega("2024-06-01", 100); // episode 1
    db.prepare(
      "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (2, '2024-07-01', 5, 1)",
    ).run();
    expect(
      coverageForSource(db, { table: "megaphone_episode_daily", keyCol: "episode_id" }, { keyVal: 2 }),
    ).toEqual([{ start: "2024-07-01", end: "2024-07-01" }]);
  });

  it("only successful syncs move the freshness edge", () => {
    sync("megaphone_export", "2024-06-30", "failed");
    expect(lastSuccessfulSyncDay(db, "megaphone_export")).toBeNull();
  });
});

describe("the recovery-span fix (interior outage zeros)", () => {
  it("classifies a zero-value day recovered from a >14-day outage as ZERO, not gap", () => {
    // Megaphone omits zero-download days, so the outage interior has no rows. A
    // recovery pull writes rows on both sides; the span now covers the interior.
    mega("2024-06-01", 500); // before the outage
    // outage 2024-06-02 .. 2024-06-25 (24 days, all genuinely zero → no rows)
    mega("2024-06-26", 400); // recovered, after the outage
    const coverage = coverageForSource(db, { table: "megaphone_episode_daily" });

    const series = seriesWithGaps({
      from: "2024-06-01",
      to: "2024-06-26",
      rows: [
        { date: "2024-06-01", value: 500 },
        { date: "2024-06-26", value: 400 },
      ],
      coverage,
    });
    // A day 20 days into the outage — older than the old fixed 14-day credit —
    // must now be a true zero (value 0), not a null gap.
    const midOutage = series.find((p) => p.date === "2024-06-20");
    expect(midOutage).toEqual({ date: "2024-06-20", value: 0 });
    expect(series.every((p) => p.value !== null)).toBe(true);
  });
});
