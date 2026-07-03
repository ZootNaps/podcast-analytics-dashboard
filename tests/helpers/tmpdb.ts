// Shared test helper: every test gets its OWN temporary migrated database.
//
// HARD RULE (plan/phase-1.md): tests NEVER touch the shared
// data/db/podcast.sqlite — that file is only for real backfill/registry runs.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import Database from "better-sqlite3";

// The real migration runner — tests exercise the exact code production uses.
import { migrate } from "../../scripts/db-migrate.mjs";

export interface TmpDb {
  /** Absolute path to the temporary SQLite file (all migrations applied). */
  dbPath: string;
  /** Open a writable handle (tests seed fixture rows through this). */
  open(): Database.Database;
  /** Delete the temporary directory. Call in afterEach. */
  cleanup(): void;
}

/** Create a fresh temp database with ALL migrations applied. */
export function createMigratedTmpDb(prefix = "podcast-metrics-test-"): TmpDb {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), prefix));
  const dbPath = path.join(dir, "test.sqlite");
  migrate({ dbPath });
  return {
    dbPath,
    open() {
      const db = new Database(dbPath);
      db.pragma("foreign_keys = ON");
      return db;
    },
    cleanup() {
      fs.rmSync(dir, { recursive: true, force: true });
    },
  };
}

/**
 * Seed the minimal registry rows most metric tests need:
 * one show (id 1), episodes with known release dates, one ingestion batch (id 1).
 */
export function seedShow(
  db: Database.Database,
  episodes: Array<{
    id: number;
    releaseDate: string | null;
    status?: "known" | "unknown_artifact";
    title?: string;
  }>,
): void {
  db.prepare("INSERT INTO shows (id, title) VALUES (1, 'The ONE Thing')").run();
  db.prepare(
    "INSERT INTO ingestion_batches (id, source, method, started_at) " +
      "VALUES (1, 'csv_backfill', 'csv_backfill', '2026-07-01T00:00:00Z')",
  ).run();
  const insert = db.prepare(
    "INSERT INTO episodes (id, show_id, title, normalized_title, release_date, release_date_status) " +
      "VALUES (?, 1, ?, ?, ?, ?)",
  );
  for (const e of episodes) {
    const title = e.title ?? `Episode ${e.id}`;
    insert.run(e.id, title, title.toLowerCase(), e.releaseDate, e.status ?? "known");
  }
}
