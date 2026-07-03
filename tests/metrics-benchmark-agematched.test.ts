// Age-matched T20 benchmark (Top Episodes fix, 2026-07-03): every cohort
// episode is measured at the SUBJECT's current age, so young episodes are
// judged against what the typical episode had earned by the same day — never
// against lifetime totals they haven't had time to accumulate.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { ageMatchedDownloadsBenchmark } from "../lib/metrics/benchmark";
import { createMigratedTmpDb, seedShow, type TmpDb } from "./helpers/tmpdb";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-agematched-test-");
  db = tmp.open();
});
afterEach(() => {
  db.close();
  tmp.cleanup();
});

const daily = (id: number, date: string, downloads: number): void => {
  db.prepare(
    "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (?, ?, ?, 1)",
  ).run(id, date, downloads);
};

describe("ageMatchedDownloadsBenchmark", () => {
  it("medians the cohort at the subject's age, ignoring cohort downloads earned after that age", () => {
    // Episodes 1..24 released daily Jan 1..24; subject 25 released Jan 20.
    // Each cohort episode: id*100 downloads on release day, plus 999 at
    // day 11 — which must NOT count when the subject is only 5 days old.
    const episodes = [];
    for (let i = 1; i <= 24; i++) {
      episodes.push({ id: i, releaseDate: `2026-01-${String(i).padStart(2, "0")}` });
    }
    episodes.push({ id: 25, releaseDate: "2026-01-20" });
    seedShow(db, episodes);
    for (let i = 1; i <= 24; i++) {
      daily(i, `2026-01-${String(i).padStart(2, "0")}`, i * 100);
      daily(i, `2026-02-${String(i).padStart(2, "0")}`, 999); // beyond subject age
    }
    daily(25, "2026-01-20", 1000);
    daily(25, "2026-01-23", 500);

    const r = ageMatchedDownloadsBenchmark(db, {
      showId: 1,
      subjectEpisodeId: 25,
      today: "2026-01-25",
    });
    expect(r.ageDays).toBe(5);
    expect(r.subjectValue).toBe(1500); // 1000 + 500, both within 5 days of release
    // Cohort = eps 1..20 (Jan 1..19 precede the subject; ep20 ties Jan 20 with a
    // lower id; eps 21..24 release AFTER and never qualify). Cumulative at age 5
    // = i*100 (the 999s land past each episode's day-5 window) → median of
    // 100..2000 = 1050. If the 999s leaked in, this would read 2049.
    expect(r.benchmark.windowConsidered).toBe(20);
    expect(r.benchmark.cohortSize).toBe(20);
    expect(r.benchmark.value).toBe(1050);
    expect(r.benchmark.coverageNote).toMatch(/20 same-era prior episodes/);
    expect(r.benchmark.windowLabel).toMatch(/same age/);
  });

  it("excludes pre-era cohort episodes rather than letting them zero-drag the median", () => {
    seedShow(db, [
      { id: 1, releaseDate: "2025-06-01" }, // pre-era: released before any daily data
      { id: 2, releaseDate: "2026-01-05" },
      { id: 3, releaseDate: "2026-01-10" }, // subject
    ]);
    daily(2, "2026-01-05", 700);
    daily(3, "2026-01-10", 400);

    const r = ageMatchedDownloadsBenchmark(db, {
      showId: 1,
      subjectEpisodeId: 3,
      today: "2026-01-12",
    });
    expect(r.benchmark.windowConsidered).toBe(2); // both priors are in the window
    expect(r.benchmark.cohortSize).toBe(1); // only ep2 is same-era
    expect(r.benchmark.value).toBe(700);
    expect(r.subjectValue).toBe(400);
  });

  it("returns no benchmark for a pre-migration subject (its own launch history doesn't exist)", () => {
    seedShow(db, [
      { id: 1, releaseDate: "2023-06-01" }, // subject predates the daily era
      { id: 2, releaseDate: "2026-01-05" },
    ]);
    daily(2, "2026-01-05", 700);

    const r = ageMatchedDownloadsBenchmark(db, {
      showId: 1,
      subjectEpisodeId: 1,
      today: "2026-01-12",
    });
    expect(r.subjectValue).toBeNull();
    expect(r.benchmark.value).toBeNull();
    expect(r.benchmark.coverageNote).toMatch(/pre-migration/);
  });

  it("returns no benchmark for unreliable dates and future-scheduled episodes", () => {
    seedShow(db, [
      { id: 1, releaseDate: null, status: "unknown_artifact" },
      { id: 2, releaseDate: "2026-03-01" }, // future relative to today
      { id: 3, releaseDate: "2026-01-05" },
    ]);
    daily(3, "2026-01-05", 700);

    const artifact = ageMatchedDownloadsBenchmark(db, {
      showId: 1,
      subjectEpisodeId: 1,
      today: "2026-01-12",
    });
    expect(artifact.benchmark.value).toBeNull();
    expect(artifact.benchmark.coverageNote).toMatch(/reliable release date/);

    const future = ageMatchedDownloadsBenchmark(db, {
      showId: 1,
      subjectEpisodeId: 2,
      today: "2026-01-12",
    });
    expect(future.benchmark.value).toBeNull();
    expect(future.benchmark.coverageNote).toMatch(/future/);
  });

  it("works on release day (age 0): cohort measured at day 1 only", () => {
    seedShow(db, [
      { id: 1, releaseDate: "2026-01-05" },
      { id: 2, releaseDate: "2026-01-12" }, // subject, released "today"
    ]);
    daily(1, "2026-01-05", 800); // day 1
    daily(1, "2026-01-06", 999); // must not count at age 0
    daily(2, "2026-01-12", 650);

    const r = ageMatchedDownloadsBenchmark(db, {
      showId: 1,
      subjectEpisodeId: 2,
      today: "2026-01-12",
    });
    expect(r.ageDays).toBe(0);
    expect(r.subjectValue).toBe(650);
    expect(r.benchmark.value).toBe(800);
  });

  it("throws a plain-language error for an unknown episode id", () => {
    seedShow(db, [{ id: 1, releaseDate: "2026-01-05" }]);
    expect(() =>
      ageMatchedDownloadsBenchmark(db, { showId: 1, subjectEpisodeId: 42, today: "2026-01-12" }),
    ).toThrow(/no episode id 42/);
  });
});
