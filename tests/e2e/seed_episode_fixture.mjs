// Standalone fixture-DB builder for the Episode Analytics Playwright E2E (T4.4).
//
//   node tests/e2e/seed_episode_fixture.mjs /path/to/fixture.sqlite
//
// Separate from seed_overview_fixture.mjs (the overview seed has no retention
// curves and no launch cohort). Self-contained (no TS import): runs the real
// migrations, then seeds ONE rich three-source subject episode (id 300) plus a
// small same-era launch cohort, so every episode panel has something to render
// against a REAL running server:
//   * KPI grid: all four tiles populated (megaphone/youtube/spotify + composite);
//   * Daily Trends: ~20 days of podcast + youtube dailies (checkbox toggle);
//   * Launch Timeline: a 7-day megaphone launch curve + a same-era cohort so the
//     trailing-20 benchmark tick renders;
//   * Distribution: lifetime totals + cohort medians;
//   * Engagement: youtube likes/comments/shares/subs (CTR tile stays quiet —
//     reach data starts ~Jul 4, matching production);
//   * Retention: a YouTube 100-pt curve + a Spotify per-second curve + drop-offs.
//
// Dates are computed from the real "today" so the 30-day default window (which
// ends yesterday) always contains the subject's launch + tail whenever it runs.

import { migrate } from "../../scripts/db-migrate.mjs";
import Database from "better-sqlite3";

const dbPath = process.argv[2];
if (!dbPath) {
  console.error("usage: node tests/e2e/seed_episode_fixture.mjs <dbPath>");
  process.exit(1);
}

migrate({ dbPath });
const db = new Database(dbPath);
db.pragma("foreign_keys = ON");

const iso = (d) => d.toISOString().slice(0, 10);
const addDays = (base, n) => {
  const d = new Date(base);
  d.setUTCDate(d.getUTCDate() + n);
  return d;
};
const todayD = new Date(iso(new Date()) + "T00:00:00Z");
const day = (n) => iso(addDays(todayD, n)); // n negative = n days ago
const nowIso = new Date().toISOString();

db.prepare(
  "INSERT INTO shows (id, title, spotify_show_id, youtube_playlist_id) VALUES (1, 'The ONE Thing', 'SHOW', 'PL')",
).run();
db.prepare(
  "INSERT INTO ingestion_batches (id, source, method, started_at) VALUES (1, 'csv_backfill', 'csv_backfill', ?)",
).run(nowIso);

const insEpisode = db.prepare(
  "INSERT INTO episodes (id, show_id, title, normalized_title, release_date, release_date_status, episode_number, duration_s, youtube_video_id) " +
    "VALUES (@id, 1, @title, @norm, @rd, 'known', @num, @dur, @yt)",
);
const insLink = db.prepare(
  "INSERT INTO episode_platform_link (episode_id, platform, external_id, match_method, match_confidence, needs_review, matched_at) " +
    "VALUES (@id, @platform, @ext, 'exact_id', 1.0, 0, ?)",
);
const insMegaTotal = db.prepare(
  "INSERT INTO megaphone_episode_total (episode_id, downloads, plays, ingestion_batch_id) VALUES (?, ?, ?, 1)",
);
const insSpTotal = db.prepare(
  "INSERT INTO spotify_episode_total (episode_id, plays, streams, audience_size, ingestion_batch_id) VALUES (?, ?, ?, ?, 1)",
);
const insMegaDaily = db.prepare(
  "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (?, ?, ?, 1)",
);
const insSpDaily = db.prepare(
  "INSERT INTO spotify_episode_daily (episode_id, metric_date, streams, starts, completions, listeners, ingestion_batch_id) VALUES (?, ?, ?, ?, ?, ?, 1)",
);
const insYtDaily = db.prepare(
  "INSERT INTO youtube_video_daily (episode_id, metric_date, views, estimated_minutes_watched, average_view_duration_s, likes, comments, shares, subscribers_gained, ingestion_batch_id) " +
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
);
const insYtRetention = db.prepare(
  "INSERT INTO youtube_retention_curve (episode_id, elapsed_ratio, audience_watch_ratio, fetched_at) VALUES (?, ?, ?, ?)",
);
const insSpRetention = db.prepare(
  "INSERT INTO spotify_retention (episode_id, fetched_at, duration_s, sample_rate_ms, max_listeners, median_completion_pct, median_completion_s, p25, p50, p75, p95, p100, samples_json, ingestion_batch_id) " +
    "VALUES (?, ?, ?, 1000, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
);
const insSync = db.prepare(
  "INSERT INTO sync_runs (source, started_at, finished_at, status, rows_written) VALUES (?, ?, ?, 'success', 1)",
);
const withLink = (id, platform, ext) => insLink.run({ id, platform, ext }, nowIso);

// ── Same-era launch cohort (older post-migration episodes) ──
// Each gets a 7-day megaphone launch curve + totals so the subject's trailing-20
// benchmark has same-era episodes to take a median of (the launch tick renders).
const COHORT = [201, 202, 203, 204, 205];
COHORT.forEach((id, i) => {
  const rel = day(-120 + i * 8);
  insEpisode.run({ id, title: `Cohort Episode ${id}`, norm: `cohort episode ${id}`, rd: rel, num: id, dur: 2600, yt: `ytC${id}` });
  withLink(id, "megaphone", `mpC${id}`);
  withLink(id, "spotify", `spC${id}`);
  withLink(id, "youtube", `ytC${id}`);
  insMegaTotal.run(id, 12000, 12000);
  insSpTotal.run(id, 3000, 2400, 1500);
  const curve = [1200, 800, 500, 350, 300, 260, 240]; // offsets 0..6
  curve.forEach((v, o) => insMegaDaily.run(id, addDays(new Date(rel + "T00:00:00Z"), o).toISOString().slice(0, 10), v));
  insYtDaily.run(id, rel, 2600, 260 * 60, 260, 60, 20, 12, 8);
});

// ── Subject: three-source modern episode (id 300), released 20 days ago ──
const SUBJECT = 300;
const rel = day(-20);
insEpisode.run({
  id: SUBJECT,
  title: "The Power of Saying No — with James Clear",
  norm: "the power of saying no with james clear",
  rd: rel,
  num: 142,
  dur: 4920,
  yt: "ytVID300",
});
withLink(SUBJECT, "megaphone", "mp300");
withLink(SUBJECT, "spotify", "sp300");
withLink(SUBJECT, "youtube", "yt300");
insMegaTotal.run(SUBJECT, 16312, 16312);
insSpTotal.run(SUBJECT, 4660, 3911, 3842);

// Daily series release..yesterday: a launch curve for the first 7 days, then a tail.
const megaLaunch = [1900, 1300, 900, 650, 520, 470, 430];
for (let n = -20; n <= -1; n++) {
  const d = day(n);
  const o = n + 20; // 0 on release day
  const dl = o < 7 ? megaLaunch[o] : Math.round(300 * (1 + 0.2 * Math.sin(o)));
  insMegaDaily.run(SUBJECT, d, dl);
  const starts = Math.max(40, Math.round(320 * Math.exp(-o / 9)));
  insSpDaily.run(SUBJECT, d, Math.round(starts * 0.85), starts, Math.round(starts * 0.55), Math.round(starts * 0.7));
  const views = Math.max(120, Math.round(1100 * Math.exp(-o / 8)));
  insYtDaily.run(SUBJECT, d, views, Math.round(views * 4.6), 276, Math.round(views * 0.05), Math.round(views * 0.02), Math.round(views * 0.015), Math.round(views * 0.01));
}

// YouTube retention: a 100-point curve with two engineered drop-offs.
for (let i = 0; i < 100; i++) {
  const t = i / 99;
  let r = 0.95 - 0.55 * t;
  if (t > 0.16 && t < 0.21) r -= 0.12;
  if (t > 0.6 && t < 0.66) r -= 0.09;
  insYtRetention.run(SUBJECT, t, Math.max(0.08, r), nowIso);
}

// Spotify retention: per-second samples (starts at 200) with matching drop-offs.
const dur = 4920;
const samples = [];
for (let s = 0; s < dur; s++) {
  const t = s / (dur - 1);
  let r = 0.98 - 0.6 * t;
  if (t > 0.16 && t < 0.21) r -= 0.15;
  if (t > 0.6 && t < 0.66) r -= 0.16;
  samples.push(Math.max(20, Math.round(200 * Math.max(0.1, r))));
}
insSpRetention.run(SUBJECT, nowIso, dur, 200, 61, Math.round(dur * 0.61), 88, 71, 55, 40, 33, JSON.stringify(samples));

// ── Fresh sync heartbeats for all four sources (green; asOf resolves) ──
for (const src of ["megaphone_export", "megaphone_api", "spotify", "youtube"]) {
  insSync.run(src, nowIso, nowIso);
}

db.close();
console.log(`seeded episode E2E fixture (subject id ${SUBJECT}) → ${dbPath}`);
