// Read-only SQLite client for the Next.js app.
//
// The dashboard NEVER writes: all writes go through the Python pullers
// (pullers/db.py) or the migration runner (scripts/db-migrate.mjs). Opening
// read-only enforces that rule at the connection level — an accidental
// INSERT/UPDATE throws instead of silently corrupting metric data.
//
// The database file is in WAL mode (set once by the migration runner), so
// these reads never block the pullers' writes.

import fs from "node:fs";
import path from "node:path";
import Database from "better-sqlite3";

const REPO_ROOT = path.resolve(__dirname, "..", "..");
const DEFAULT_DB_PATH = path.join(REPO_ROOT, "data", "db", "podcast.sqlite");

/**
 * In the Turbopack production bundle, __dirname resolves to a placeholder
 * ("/ROOT/…"), so the __dirname-anchored default points nowhere (flagged during
 * T4.3's validation — every route 500s without PODCAST_DB_PATH). `next start`
 * runs from the repo root, so process.cwd() is the reliable anchor there; the
 * __dirname form still serves unbundled callers (migrate script, vitest).
 */
function resolveDefaultDbPath(): string {
  if (fs.existsSync(DEFAULT_DB_PATH)) return DEFAULT_DB_PATH;
  return path.join(process.cwd(), "data", "db", "podcast.sqlite");
}

/** The database file every tool agrees on (PODCAST_DB_PATH overrides for tests/tools). */
export function defaultDbPath(): string {
  return process.env.PODCAST_DB_PATH || resolveDefaultDbPath();
}

/**
 * Open the dashboard's read-only connection.
 *
 * @param dbPath override for tests; production code omits it and gets
 *               data/db/podcast.sqlite (or PODCAST_DB_PATH).
 */
export function openReadOnlyDb(dbPath: string = defaultDbPath()): Database.Database {
  if (!fs.existsSync(dbPath)) {
    throw new Error(
      `Database file not found: ${dbPath}\n` +
        "The dashboard reads a SQLite file that has to be created first. " +
        "Run 'npm run db:migrate' to create it, then 'npm run backfill -- --source=all' " +
        "to load historical data.",
    );
  }

  const db = new Database(dbPath, { readonly: true, fileMustExist: true });
  // Wait up to 5s if a puller holds the write lock (WAL makes this rare).
  db.pragma("busy_timeout = 5000");
  return db;
}
