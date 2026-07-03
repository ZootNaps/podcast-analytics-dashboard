import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

// T1.2 tests: migration 001 schema, idempotent runner, seeds, read-only client,
// and cross-runtime (Node + Python) access to the same WAL-mode file.
//
// HARD RULE: every test uses its own temporary database file — NEVER the
// shared data/db/podcast.sqlite.

// The implementation under test:
import { migrate } from "../scripts/db-migrate.mjs";
import { openReadOnlyDb } from "../lib/db/client";

const REPO_ROOT = path.resolve(__dirname, "..");

let tmpDir: string;
let dbPath: string;

beforeEach(() => {
  tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "podcast-db-test-"));
  dbPath = path.join(tmpDir, "test.sqlite");
});

afterEach(() => {
  fs.rmSync(tmpDir, { recursive: true, force: true });
});

/** Column names for a table, in declared order. */
function columnsOf(db: Database.Database, table: string): string[] {
  return db
    .prepare(`PRAGMA table_info(${table})`)
    .all()
    .map((r: any) => r.name);
}

describe("migration runner", () => {
  it("applies migration 001 and creates the database file (parent dir auto-created)", () => {
    const nested = path.join(tmpDir, "data", "db", "podcast.sqlite");
    const result = migrate({ dbPath: nested });
    expect(fs.existsSync(nested)).toBe(true);
    expect(result.applied).toContain("001_init.sql");
  });

  it("is idempotent: running twice applies nothing the second time and does not error", () => {
    const first = migrate({ dbPath });
    expect(first.applied).toContain("001_init.sql");

    const second = migrate({ dbPath });
    expect(second.applied).toEqual([]);
    expect(second.alreadyApplied).toContain("001_init.sql");

    const db = new Database(dbPath);
    const rows = db
      .prepare("SELECT filename FROM schema_migrations")
      .all() as { filename: string }[];
    db.close();
    // Exactly one tracking row per migration file — no duplicates from the re-run.
    expect(rows.filter((r) => r.filename === "001_init.sql")).toHaveLength(1);
  });

  it("turns WAL mode on for the database file", () => {
    migrate({ dbPath });
    const db = new Database(dbPath);
    const mode = db.pragma("journal_mode", { simple: true });
    db.close();
    expect(mode).toBe("wal");
  });
});

describe("migration 001 schema", () => {
  const expectedTables: Record<string, string[]> = {
    shows: [
      "id",
      "title",
      "megaphone_podcast_id",
      "megaphone_network_id",
      "apple_itunes_id",
      "spotify_show_id",
      "youtube_playlist_id",
      "feed_url",
    ],
    episodes: [
      "id",
      "show_id",
      "title",
      "normalized_title",
      "release_date",
      "release_date_status",
      "episode_number",
      "megaphone_episode_id",
      "megaphone_guid",
      "apple_episode_id",
      "youtube_video_id",
      "spotify_matched",
      // Migration 005 (T4.0): episode length in seconds, from Megaphone
      // metadata. Appended by ALTER TABLE, so it sorts last in table_info.
      "duration_s",
    ],
    episode_platform_link: [
      "episode_id",
      "platform",
      "external_id",
      "match_method",
      "match_confidence",
      "needs_review",
      "matched_at",
    ],
    megaphone_episode_daily: [
      "episode_id",
      "metric_date",
      "downloads",
      "ingestion_batch_id",
    ],
    youtube_video_daily: [
      "episode_id",
      "metric_date",
      "views",
      "estimated_minutes_watched",
      "average_view_duration_s",
      "likes",
      "comments",
      "shares",
      "subscribers_gained",
      "ingestion_batch_id",
    ],
    youtube_reach_daily: [
      "episode_id",
      "metric_date",
      "impressions",
      "impressions_ctr",
      "ingestion_batch_id",
    ],
    youtube_retention_curve: [
      "episode_id",
      "elapsed_ratio",
      "audience_watch_ratio",
      "fetched_at",
    ],
    spotify_episode_daily: [
      "episode_id",
      "metric_date",
      "streams",
      "starts",
      "completions",
      "listeners",
      "ingestion_batch_id",
    ],
    spotify_show_daily: [
      "show_id",
      "metric_date",
      "plays",
      "audience",
      "ingestion_batch_id",
    ],
    // Migration 005 (T4.0): per-episode Spotify retention curve (one row per
    // episode, refreshed in place) and daily follower count. See
    // 005_spotify_retention_followers_duration.sql.
    spotify_retention: [
      "episode_id",
      "fetched_at",
      "duration_s",
      "sample_rate_ms",
      "max_listeners",
      "median_completion_pct",
      "median_completion_s",
      "p25",
      "p50",
      "p75",
      "p95",
      "p100",
      "samples_json",
      "ingestion_batch_id",
    ],
    spotify_followers_daily: [
      "show_id",
      "metric_date",
      "followers",
      "ingestion_batch_id",
    ],
    // Migration 002 (T1.4): the real backfill exports are per-episode TOTALS,
    // not daily series — they get their own aggregate tables so period sums
    // never masquerade as daily rows. See 002_backfill_episode_totals.sql.
    megaphone_episode_total: [
      "episode_id",
      "period_start",
      "period_end",
      "downloads",
      "plays",
      "ingestion_batch_id",
    ],
    spotify_episode_total: [
      "episode_id",
      "plays",
      "streams",
      "audience_size",
      "ingestion_batch_id",
    ],
    metric_definitions: [
      "platform",
      "metric_name",
      "definition_text",
      "unit_label",
      "valid_from_date",
    ],
    ingestion_batches: [
      "id",
      "source",
      "method",
      "file_name",
      "started_at",
      "row_count",
      "notes",
      // Migration 004 (T1.3 drift fix): SHA-256 of the raw export bytes, so a
      // corrected re-export (same name + row count) is staged as a new batch
      // instead of being silently skipped. NULL for pre-004 batches.
      "content_hash",
    ],
    raw_import_staging: [
      "id",
      "batch_id",
      "source_file",
      "row_number",
      "raw_json",
    ],
    sync_runs: [
      "id",
      "source",
      "started_at",
      "finished_at",
      "status",
      "rows_written",
      "error_type",
      "error_message",
      "suggested_action",
    ],
  };

  it("creates every table from solution.md with exactly the specified columns", () => {
    migrate({ dbPath });
    const db = new Database(dbPath, { readonly: true });
    const actualTables = db
      .prepare(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'",
      )
      .all()
      .map((r: any) => r.name)
      .sort();

    // All spec tables plus the runner's own schema_migrations tracker.
    expect(actualTables).toEqual(
      [...Object.keys(expectedTables), "schema_migrations"].sort(),
    );

    for (const [table, columns] of Object.entries(expectedTables)) {
      expect(columnsOf(db, table), `columns of ${table}`).toEqual(columns);
    }
    db.close();
  });

  it("creates the idx_episodes_normtitle_date index on episodes", () => {
    migrate({ dbPath });
    const db = new Database(dbPath, { readonly: true });
    const idx = db
      .prepare(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='episodes' AND name='idx_episodes_normtitle_date'",
      )
      .get();
    db.close();
    expect(idx).toBeTruthy();
  });

  // Updated by T1.7: migration 003 now creates the stitched view (its
  // behavior is tested in tests/stitched-view.test.ts).
  it("creates exactly one view: show_daily_downloads_stitched (migration 003, T1.7)", () => {
    migrate({ dbPath });
    const db = new Database(dbPath, { readonly: true });
    const views = db
      .prepare("SELECT name FROM sqlite_master WHERE type='view'")
      .all()
      .map((r: any) => r.name);
    db.close();
    expect(views).toEqual(["show_daily_downloads_stitched"]);
  });

  it("rejects duplicate (episode_id, metric_date) rows in each per-episode daily table", () => {
    migrate({ dbPath });
    const db = new Database(dbPath);
    db.pragma("foreign_keys = ON");
    db.prepare("INSERT INTO shows (id, title) VALUES (1, 'The ONE Thing')").run();
    db.prepare(
      "INSERT INTO episodes (id, show_id, title, normalized_title) VALUES (10, 1, '1. Test', 'test')",
    ).run();
    db.prepare(
      "INSERT INTO ingestion_batches (id, source, method, started_at) VALUES (1, 'csv_backfill', 'csv_backfill', '2026-07-01T00:00:00Z')",
    ).run();

    for (const [table, insert] of [
      [
        "megaphone_episode_daily",
        "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (10, '2024-06-15', 800, 1)",
      ],
      [
        "youtube_video_daily",
        "INSERT INTO youtube_video_daily (episode_id, metric_date, views, ingestion_batch_id) VALUES (10, '2024-06-15', 5, 1)",
      ],
      [
        "youtube_reach_daily",
        "INSERT INTO youtube_reach_daily (episode_id, metric_date, impressions, ingestion_batch_id) VALUES (10, '2024-06-15', 100, 1)",
      ],
      [
        "spotify_episode_daily",
        "INSERT INTO spotify_episode_daily (episode_id, metric_date, streams, ingestion_batch_id) VALUES (10, '2024-06-15', 7, 1)",
      ],
    ] as const) {
      db.prepare(insert).run();
      expect(() => db.prepare(insert).run(), `${table} UNIQUE`).toThrow(
        /UNIQUE/,
      );
    }

    // Show-level table: UNIQUE (show_id, metric_date)
    const showInsert =
      "INSERT INTO spotify_show_daily (show_id, metric_date, plays, ingestion_batch_id) VALUES (1, '2023-06-15', 1200, 1)";
    db.prepare(showInsert).run();
    expect(() => db.prepare(showInsert).run()).toThrow(/UNIQUE/);

    // Retention curve: UNIQUE (episode_id, elapsed_ratio)
    const retInsert =
      "INSERT INTO youtube_retention_curve (episode_id, elapsed_ratio, audience_watch_ratio, fetched_at) VALUES (10, 0.5, 0.62, '2026-07-01T00:00:00Z')";
    db.prepare(retInsert).run();
    expect(() => db.prepare(retInsert).run()).toThrow(/UNIQUE/);

    // Platform links: UNIQUE (episode_id, platform)
    const linkInsert =
      "INSERT INTO episode_platform_link (episode_id, platform, external_id, match_method, match_confidence, matched_at) VALUES (10, 'megaphone', 'abc', 'exact_id', 1.0, '2026-07-01T00:00:00Z')";
    db.prepare(linkInsert).run();
    expect(() => db.prepare(linkInsert).run()).toThrow(/UNIQUE/);

    // Migration 005 — Spotify retention: PRIMARY KEY (episode_id), one row/episode
    const retentionInsert =
      "INSERT INTO spotify_retention (episode_id, fetched_at, ingestion_batch_id) VALUES (10, '2026-07-01T00:00:00Z', 1)";
    db.prepare(retentionInsert).run();
    expect(() => db.prepare(retentionInsert).run()).toThrow(/UNIQUE/);

    // Migration 005 — Spotify followers: PRIMARY KEY (show_id, metric_date)
    const followersInsert =
      "INSERT INTO spotify_followers_daily (show_id, metric_date, followers, ingestion_batch_id) VALUES (1, '2026-07-01', 19400, 1)";
    db.prepare(followersInsert).run();
    expect(() => db.prepare(followersInsert).run()).toThrow(/UNIQUE/);

    db.close();
  });
});

describe("metric_definitions seed", () => {
  it("seeds the migration boundary, Spotify plays definition, and Megaphone downloads definition", () => {
    migrate({ dbPath });
    const db = new Database(dbPath, { readonly: true });
    const rows = db
      .prepare(
        "SELECT platform, metric_name, definition_text, unit_label, valid_from_date FROM metric_definitions ORDER BY platform",
      )
      .all() as any[];

    const boundary = rows.find(
      (r) => r.platform === "show" && r.metric_name === "migration_boundary",
    );
    expect(boundary).toBeTruthy();
    expect(boundary.valid_from_date).toBe("2024-04-01");

    const spotifyPlays = rows.find(
      (r) => r.platform === "spotify" && r.metric_name === "plays",
    );
    expect(spotifyPlays).toBeTruthy();
    expect(spotifyPlays.valid_from_date).toBe("2026-06-11");
    expect(spotifyPlays.definition_text).toMatch(/30 seconds/);
    expect(spotifyPlays.unit_label).toBe("Spotify plays");

    const megaphoneDownloads = rows.find(
      (r) => r.platform === "megaphone" && r.metric_name === "downloads",
    );
    expect(megaphoneDownloads).toBeTruthy();
    expect(megaphoneDownloads.definition_text).toMatch(/IAB/);
    expect(megaphoneDownloads.unit_label).toBe("Megaphone downloads (IAB)");

    // Migration 006: the T3.5 additivity verdict (Total Plays composite label).
    const additivity = rows.find(
      (r) => r.platform === "composite" && r.metric_name === "total_plays_additivity",
    );
    expect(additivity).toBeTruthy();
    expect(additivity.definition_text).toMatch(/NOT contained/);
    expect(additivity.unit_label).toBe("mixed units — labeled composite");

    db.close();
  });

  it("does not duplicate seed rows when the migration runner is re-run", () => {
    migrate({ dbPath });
    migrate({ dbPath });
    const db = new Database(dbPath, { readonly: true });
    const count = db
      .prepare("SELECT COUNT(*) AS n FROM metric_definitions")
      .get() as { n: number };
    db.close();
    expect(count.n).toBe(4); // 3 from 001 + the additivity row from 006
  });
});

describe("read-only app client (lib/db/client.ts)", () => {
  it("opens read-only with busy_timeout=5000 and can query seeded data", () => {
    migrate({ dbPath });
    const db = openReadOnlyDb(dbPath);
    expect(db.pragma("busy_timeout", { simple: true })).toBe(5000);
    const boundary = db
      .prepare(
        "SELECT valid_from_date FROM metric_definitions WHERE platform='show' AND metric_name='migration_boundary'",
      )
      .get() as { valid_from_date: string };
    expect(boundary.valid_from_date).toBe("2024-04-01");
    db.close();
  });

  it("refuses writes (the app must never write)", () => {
    migrate({ dbPath });
    const db = openReadOnlyDb(dbPath);
    expect(() =>
      db.prepare("INSERT INTO shows (title) VALUES ('nope')").run(),
    ).toThrow(/readonly/i);
    db.close();
  });

  it("gives a plain-language error when the database file does not exist", () => {
    expect(() => openReadOnlyDb(path.join(tmpDir, "missing.sqlite"))).toThrow(
      /npm run db:migrate/,
    );
  });
});

describe("cross-runtime access (Node migrates + reads, Python writes) under WAL", () => {
  it("Python (pullers/db.py) can upsert into a Node-migrated DB, and the Node client reads it back", () => {
    migrate({ dbPath });

    const pythonSnippet = `
import json, sys
from pullers.db import connect, upsert
conn = connect(${JSON.stringify(dbPath)})
assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
conn.execute("INSERT INTO shows (id, title) VALUES (1, 'The ONE Thing')")
conn.execute("INSERT INTO episodes (id, show_id, title, normalized_title) VALUES (10, 1, '1. T', 't')")
conn.execute("INSERT INTO ingestion_batches (id, source, method, started_at) VALUES (1, 'megaphone_export', 'browser_export', '2026-07-01T00:00:00Z')")
n = upsert(conn, "megaphone_episode_daily",
           [{"episode_id": 10, "metric_date": "2024-06-15", "downloads": 800, "ingestion_batch_id": 1}],
           ["episode_id", "metric_date"])
# Second upsert on the same natural key must overwrite, not duplicate (trailing-window contract).
upsert(conn, "megaphone_episode_daily",
       [{"episode_id": 10, "metric_date": "2024-06-15", "downloads": 850, "ingestion_batch_id": 1}],
       ["episode_id", "metric_date"])
conn.commit()
conn.close()
print(json.dumps({"inserted": n}))
`;
    const out = execFileSync("uv", ["run", "python", "-c", pythonSnippet], {
      cwd: REPO_ROOT,
      encoding: "utf8",
    });
    expect(JSON.parse(out.trim().split("\n").at(-1)!)).toEqual({ inserted: 1 });

    const db = openReadOnlyDb(dbPath);
    const rows = db
      .prepare(
        "SELECT episode_id, metric_date, downloads FROM megaphone_episode_daily",
      )
      .all();
    db.close();
    expect(rows).toEqual([
      { episode_id: 10, metric_date: "2024-06-15", downloads: 850 },
    ]);
  }, 60_000);
});
