// Database migration runner.
//
// Applies numbered .sql files from lib/db/migrations/ in order, tracks what
// has been applied in a schema_migrations table, and is safe to run any
// number of times (already-applied files are skipped).
//
// Usage:
//   npm run db:migrate                 -> migrates data/db/podcast.sqlite
//   node scripts/db-migrate.mjs --db=/path/to/other.sqlite   (tests use this)
//
// Environment: PODCAST_DB_PATH overrides the default database location.

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import Database from "better-sqlite3";

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const DEFAULT_DB_PATH = path.join(REPO_ROOT, "data", "db", "podcast.sqlite");
const DEFAULT_MIGRATIONS_DIR = path.join(REPO_ROOT, "lib", "db", "migrations");

/** The database file every tool agrees on (env override for tests/tools). */
export function defaultDbPath() {
  return process.env.PODCAST_DB_PATH || DEFAULT_DB_PATH;
}

/**
 * Apply all pending migrations.
 *
 * @param {{dbPath?: string, migrationsDir?: string, log?: (msg: string) => void}} options
 * @returns {{dbPath: string, applied: string[], alreadyApplied: string[]}}
 */
export function migrate({
  dbPath = defaultDbPath(),
  migrationsDir = DEFAULT_MIGRATIONS_DIR,
  log = () => {},
} = {}) {
  if (!fs.existsSync(migrationsDir)) {
    throw new Error(
      `Migrations folder not found: ${migrationsDir}\n` +
        "Expected numbered .sql files in lib/db/migrations/. " +
        "If this folder was moved or deleted, restore it from git.",
    );
  }

  const files = fs
    .readdirSync(migrationsDir)
    .filter((f) => /^\d+_.+\.sql$/.test(f))
    .sort(); // zero-padded numeric prefixes -> lexicographic sort = apply order

  if (files.length === 0) {
    throw new Error(
      `No migration files found in ${migrationsDir}\n` +
        "Expected files named like 001_init.sql. Nothing was changed.",
    );
  }

  // The database lives in data/db/ (git-ignored); create the folder on first run.
  fs.mkdirSync(path.dirname(dbPath), { recursive: true });

  const db = new Database(dbPath);
  const applied = [];
  const alreadyApplied = [];
  try {
    // WAL is persistent for the file once set; must happen OUTSIDE a transaction.
    db.pragma("journal_mode = WAL");
    db.pragma("busy_timeout = 5000");
    db.pragma("foreign_keys = ON");

    db.exec(
      `CREATE TABLE IF NOT EXISTS schema_migrations (
         filename   TEXT PRIMARY KEY,
         applied_at TEXT NOT NULL
       )`,
    );

    const isApplied = db.prepare(
      "SELECT 1 FROM schema_migrations WHERE filename = ?",
    );
    const record = db.prepare(
      "INSERT INTO schema_migrations (filename, applied_at) VALUES (?, ?)",
    );

    for (const file of files) {
      if (isApplied.get(file)) {
        alreadyApplied.push(file);
        continue;
      }
      const sql = fs.readFileSync(path.join(migrationsDir, file), "utf8");
      db.exec("BEGIN");
      try {
        db.exec(sql);
        record.run(file, new Date().toISOString());
        db.exec("COMMIT");
      } catch (err) {
        db.exec("ROLLBACK");
        throw new Error(
          `Migration ${file} failed and was rolled back — the database was NOT ` +
            `left half-migrated.\nDatabase: ${dbPath}\nSQL error: ${err.message}\n` +
            "Fix the .sql file (or restore it from git) and run 'npm run db:migrate' again.",
        );
      }
      applied.push(file);
      log(`applied ${file}`);
    }
  } finally {
    db.close();
  }

  return { dbPath, applied, alreadyApplied };
}

// ── CLI entry point ──────────────────────────────────────────────────────────

function parseCliDbPath(argv) {
  for (const arg of argv) {
    if (arg.startsWith("--db=")) return path.resolve(arg.slice("--db=".length));
    if (arg === "--db") {
      throw new Error("Pass the database path as --db=/path/to/file.sqlite (with the equals sign).");
    }
  }
  return undefined;
}

const isMain =
  process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (isMain) {
  try {
    const dbPath = parseCliDbPath(process.argv.slice(2));
    const result = migrate({ dbPath, log: (msg) => console.log(msg) });
    if (result.applied.length === 0) {
      console.log(
        `Database is already up to date (${result.alreadyApplied.length} migration(s) previously applied).`,
      );
    } else {
      console.log(`Applied ${result.applied.length} migration(s): ${result.applied.join(", ")}`);
    }
    console.log(`Database: ${result.dbPath}`);
  } catch (err) {
    console.error(String(err.message ?? err));
    process.exit(1);
  }
}
