// Standalone fixture-DB builder for the Match-Review Playwright E2E (T5.3).
//
//   node tests/e2e/seed_review_fixture.mjs /path/to/fixture.sqlite
//
// Self-contained (no TS import): runs the real migrations, then seeds a world
// with TWO ambiguous Spotify links parked in the review queue (needs_review = 1),
// each with a nearby-date candidate episode so the review card offers a real
// choice — exactly the F1 Scenario-2 situation the queue exists for ("never a
// silent mis-join"). The E2E then resolves both through the browser: CONFIRM one
// (the app's only write path → the link locks, leaves the queue) and REJECT the
// other, ending on the all-clear state. This exercises the full loop the unit/
// route tests can't: real server render → POST /api/review/{linkId} →
// router.refresh() re-reads the DB → the resolved item is gone.
//
// Green sync heartbeats are seeded for all four sources so the health banner is
// quiet and doesn't compete with the queue under test.

import { migrate } from "../../scripts/db-migrate.mjs";
import Database from "better-sqlite3";

const dbPath = process.argv[2];
if (!dbPath) {
  console.error("usage: node tests/e2e/seed_review_fixture.mjs <dbPath>");
  process.exit(1);
}

migrate({ dbPath });
const db = new Database(dbPath);
db.pragma("foreign_keys = ON");

const nowIso = new Date().toISOString();

db.prepare(
  "INSERT INTO shows (id, title, spotify_show_id, youtube_playlist_id) VALUES (1, 'The ONE Thing', 'SHOW', 'PL')",
).run();

const insEpisode = db.prepare(
  "INSERT INTO episodes (id, show_id, title, normalized_title, release_date, release_date_status, episode_number, duration_s, youtube_video_id) " +
    "VALUES (@id, 1, @title, @norm, @rd, 'known', @num, @dur, NULL)",
);
// An ambiguous, low-confidence Spotify link the matcher parked for a human.
const insReviewLink = db.prepare(
  "INSERT INTO episode_platform_link (episode_id, platform, external_id, match_method, match_confidence, needs_review, matched_at) " +
    "VALUES (@id, 'spotify', @ext, 'fuzzy_title_date', @conf, 1, @at)",
);
const insSync = db.prepare(
  "INSERT INTO sync_runs (source, started_at, finished_at, status, rows_written) VALUES (?, ?, ?, 'success', 1)",
);

// ── Ambiguous match A (resolved by CONFIRM in the E2E) ──
insEpisode.run({ id: 500, title: "The Discipline Myth", norm: "the discipline myth", rd: "2026-05-30", num: 500, dur: 2600 });
insEpisode.run({ id: 501, title: "The Discipline Myth (Rebroadcast)", norm: "the discipline myth rebroadcast", rd: "2026-06-01", num: 501, dur: 2600 });
insReviewLink.run({ id: 500, ext: "spEpisodeA", conf: 0.6, at: "2026-06-30T09:00:00Z" });

// ── Ambiguous match B (resolved by REJECT in the E2E) ──
insEpisode.run({ id: 510, title: "Momentum Beats Motivation", norm: "momentum beats motivation", rd: "2026-06-15", num: 510, dur: 2700 });
insEpisode.run({ id: 511, title: "Momentum Over Motivation", norm: "momentum over motivation", rd: "2026-06-16", num: 511, dur: 2700 });
insReviewLink.run({ id: 510, ext: "spEpisodeB", conf: 0.55, at: "2026-06-30T10:00:00Z" });

// ── Fresh sync heartbeats for all four sources (green; no banner noise) ──
for (const source of ["megaphone_export", "megaphone_api", "spotify", "youtube"]) {
  insSync.run(source, nowIso, nowIso);
}

db.close();
console.log(`seeded review-queue E2E fixture (2 ambiguous links) → ${dbPath}`);
