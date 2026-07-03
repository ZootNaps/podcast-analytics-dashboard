// T1.7: show_daily_downloads_stitched — the signature feature.
//
// The view stitches the show's fragmented download history into one series:
//   * BEFORE the migration boundary  -> Spotify plays  ('spotify_pre_migration')
//   * ON/AFTER the boundary          -> SUM of Megaphone episode downloads
//                                       ('megaphone_post_migration')
// The boundary date is READ FROM metric_definitions at query time — never
// hardcoded. Post-migration Spotify plays must NEVER appear (double-count
// guard, solution.md §Implementation Examples traced walkthrough).
//
// HARD RULE: each test uses its own temporary database, never the shared
// data/db/podcast.sqlite.

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { migrate } from "../scripts/db-migrate.mjs";
import { createMigratedTmpDb, seedShow, type TmpDb } from "./helpers/tmpdb";

interface StitchedRow {
  show_id: number;
  metric_date: string;
  value: number;
  source: string;
  unit_label: string;
}

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-stitched-test-");
  db = tmp.open();
});

afterEach(() => {
  db.close();
  tmp.cleanup();
});

/** Fixture data around the seeded 2024-04-01 boundary. */
function seedStitchFixture() {
  seedShow(db, [
    { id: 12, releaseDate: "2024-03-01" },
    { id: 13, releaseDate: "2024-05-01" },
  ]);
  const spotify = db.prepare(
    "INSERT INTO spotify_show_daily (show_id, metric_date, plays, ingestion_batch_id) VALUES (1, ?, ?, 1)",
  );
  spotify.run("2023-06-15", 1200); // pre-boundary  -> must appear
  spotify.run("2024-03-31", 500); //  pre-boundary  -> must appear (last day before)
  spotify.run("2024-04-01", 999); //  boundary day  -> must NOT appear (belongs to Megaphone)
  spotify.run("2024-06-15", 300); //  post-boundary -> must NOT appear (double-count guard)
  spotify.run("2026-06-15", 42); //   post-boundary -> must NOT appear

  const megaphone = db.prepare(
    "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (?, ?, ?, 1)",
  );
  megaphone.run(12, "2024-03-31", 777); // pre-boundary -> must NOT appear
  megaphone.run(12, "2024-04-01", 100); // boundary day -> must appear
  megaphone.run(12, "2024-06-15", 800); // post         -> summed with next row
  megaphone.run(13, "2024-06-15", 400);
}

function allRows(): StitchedRow[] {
  return db
    .prepare(
      "SELECT show_id, metric_date, value, source, unit_label FROM show_daily_downloads_stitched ORDER BY metric_date",
    )
    .all() as StitchedRow[];
}

describe("migration 003 (stitched view)", () => {
  it("is applied by the migration runner and creates the view", () => {
    const view = db
      .prepare(
        "SELECT name FROM sqlite_master WHERE type='view' AND name='show_daily_downloads_stitched'",
      )
      .get();
    expect(view).toBeTruthy();

    const applied = db
      .prepare("SELECT filename FROM schema_migrations ORDER BY filename")
      .all() as { filename: string }[];
    expect(applied.map((r) => r.filename)).toContain("003_stitched_view.sql");
  });

  it("re-running the migration runner is a no-op (idempotent)", () => {
    const second = migrate({ dbPath: tmp.dbPath });
    expect(second.applied).toEqual([]);
    expect(second.alreadyApplied).toContain("003_stitched_view.sql");
  });
});

describe("show_daily_downloads_stitched semantics", () => {
  beforeEach(seedStitchFixture);

  it("emits pre-boundary Spotify plays labeled spotify_pre_migration / 'Spotify plays'", () => {
    const rows = allRows().filter((r) => r.source === "spotify_pre_migration");
    expect(rows).toEqual([
      {
        show_id: 1,
        metric_date: "2023-06-15",
        value: 1200,
        source: "spotify_pre_migration",
        unit_label: "Spotify plays",
      },
      {
        show_id: 1,
        metric_date: "2024-03-31",
        value: 500,
        source: "spotify_pre_migration",
        unit_label: "Spotify plays",
      },
    ]);
  });

  it("sums Megaphone episode downloads per date, labeled megaphone_post_migration / 'Megaphone downloads (IAB)'", () => {
    const row = allRows().find((r) => r.metric_date === "2024-06-15");
    expect(row).toEqual({
      show_id: 1,
      metric_date: "2024-06-15",
      value: 1200, // 800 (ep 12) + 400 (ep 13)
      source: "megaphone_post_migration",
      unit_label: "Megaphone downloads (IAB)",
    });
  });

  it("boundary edge: a date EQUAL to the boundary belongs to Megaphone, not Spotify", () => {
    const rows = allRows().filter((r) => r.metric_date === "2024-04-01");
    expect(rows).toEqual([
      {
        show_id: 1,
        metric_date: "2024-04-01",
        value: 100,
        source: "megaphone_post_migration",
        unit_label: "Megaphone downloads (IAB)",
      },
    ]);
  });

  it("double-count guard: post-migration Spotify plays NEVER appear in the view", () => {
    const boundary = "2024-04-01";
    const offenders = allRows().filter(
      (r) => r.source === "spotify_pre_migration" && r.metric_date >= boundary,
    );
    expect(offenders).toEqual([]);
    // The specific post-migration Spotify fixture values must be absent entirely.
    expect(allRows().map((r) => r.value)).not.toContain(300);
    expect(allRows().map((r) => r.value)).not.toContain(42);
  });

  it("pre-boundary Megaphone rows are excluded (Megaphone has no valid pre-migration data)", () => {
    const rows = allRows().filter(
      (r) => r.source === "megaphone_post_migration" && r.metric_date < "2024-04-01",
    );
    expect(rows).toEqual([]);
    expect(allRows().map((r) => r.value)).not.toContain(777);
  });

  it("a date with no rows in either source is simply absent (chart layer decides gap vs zero)", () => {
    expect(allRows().map((r) => r.metric_date)).not.toContain("2025-01-01");
  });

  it("total across the boundary equals the sum of both segments (no loss, no double count)", () => {
    const total = db
      .prepare("SELECT SUM(value) AS t FROM show_daily_downloads_stitched")
      .get() as { t: number };
    const spotifyPre = db
      .prepare(
        "SELECT COALESCE(SUM(plays), 0) AS t FROM spotify_show_daily WHERE metric_date < '2024-04-01'",
      )
      .get() as { t: number };
    const megaphonePost = db
      .prepare(
        "SELECT COALESCE(SUM(downloads), 0) AS t FROM megaphone_episode_daily WHERE metric_date >= '2024-04-01'",
      )
      .get() as { t: number };
    expect(total.t).toBe(spotifyPre.t + megaphonePost.t);
    expect(total.t).toBe(1200 + 500 + 100 + 1200);
  });

  it("reads the boundary from metric_definitions at query time — moving the date moves the stitch (never hardcoded)", () => {
    db.prepare(
      "UPDATE metric_definitions SET valid_from_date = '2024-07-01' WHERE platform = 'show' AND metric_name = 'migration_boundary'",
    ).run();

    const rows = allRows();
    // Spotify 2024-04-01 (999) and 2024-06-15 (300) are now PRE-boundary -> appear.
    const spotifyDates = rows
      .filter((r) => r.source === "spotify_pre_migration")
      .map((r) => r.metric_date);
    expect(spotifyDates).toEqual(["2023-06-15", "2024-03-31", "2024-04-01", "2024-06-15"]);
    // All Megaphone fixture rows are now pre-boundary -> none appear.
    expect(rows.filter((r) => r.source === "megaphone_post_migration")).toEqual([]);
  });
});
