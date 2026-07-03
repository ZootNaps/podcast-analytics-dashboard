// Standalone fixture-DB builder for the Overview Playwright E2E (T4.3).
//
//   node tests/e2e/seed_overview_fixture.mjs /path/to/fixture.sqlite
//
// Self-contained (no TS import): runs the real migrations, then seeds a compact
// world that exercises every Overview mode against a REAL running server —
//   * all-time stitched: pre-boundary Spotify + post-boundary Megaphone, so the
//     Apr-2024 boundary annotation + era chips + coverage row render;
//   * windowed 90d: Megaphone + Spotify daily for the last 100 days, plus
//     YouTube daily only for the last 40 days — so the earlier ~50 window days
//     are a genuine coverage GAP in the YouTube series (a break, "no data" in
//     the tooltip), never a fabricated zero;
//   * a couple of episodes with totals for the top-episodes table.
//
// Dates are computed from the real "today" so the windowed timeframes (which end
// yesterday) always contain data whenever the test runs.

import { migrate } from "../../scripts/db-migrate.mjs";
import Database from "better-sqlite3";

const dbPath = process.argv[2];
if (!dbPath) {
  console.error("usage: node tests/e2e/seed_overview_fixture.mjs <dbPath>");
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

db.prepare(
  "INSERT INTO shows (id, title, spotify_show_id, youtube_playlist_id) VALUES (1, 'The ONE Thing', 'SHOW', 'PL')",
).run();
db.prepare(
  "INSERT INTO ingestion_batches (id, source, method, started_at) VALUES (1, 'csv_backfill', 'csv_backfill', ?)",
).run(new Date().toISOString());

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
const insYtDaily = db.prepare(
  "INSERT INTO youtube_video_daily (episode_id, metric_date, views, estimated_minutes_watched, average_view_duration_s, likes, comments, shares, subscribers_gained, ingestion_batch_id) " +
    "VALUES (?, ?, ?, ?, ?, 0, 0, 0, 0, 1)",
);
const insSpShowDaily = db.prepare(
  "INSERT INTO spotify_show_daily (show_id, metric_date, plays, audience, ingestion_batch_id) VALUES (1, ?, ?, ?, 1)",
);
const insFollowers = db.prepare(
  "INSERT INTO spotify_followers_daily (show_id, metric_date, followers, ingestion_batch_id) VALUES (1, ?, ?, 1)",
);
const insSync = db.prepare(
  "INSERT INTO sync_runs (source, started_at, finished_at, status, rows_written) VALUES (?, ?, ?, 'success', 1)",
);

const withLink = (id, platform, ext) => insLink.run({ id, platform, ext }, new Date().toISOString());

// ── Backbone episode 10: post-migration Megaphone monthly (stitched orange era) ──
insEpisode.run({ id: 10, title: "The Long Backbone", norm: "the long backbone", rd: "2024-04-05", num: 10, dur: 2400, yt: null });
withLink(10, "megaphone", "mp10");
withLink(10, "spotify", "sp10");
// Lifetime totals — episodeSourceMix() reads BOTH the megaphone and spotify
// total tables per ranked episode, so every episode that can reach the
// top-episodes table needs a row in each (see the eject note in the report).
insMegaTotal.run(10, 900000, 900000);
insSpTotal.run(10, 50000, 40000, 8000);
{
  // one row on the 1st of each month from Apr 2024 through last month
  let y = 2024, m = 4;
  const end = new Date(); // real now
  while (y < end.getUTCFullYear() || (y === end.getUTCFullYear() && m <= end.getUTCMonth() + 1)) {
    const date = `${y}-${String(m).padStart(2, "0")}-01`;
    insMegaDaily.run(10, date, 12000 + ((y * 12 + m) % 5) * 800);
    m += 1;
    if (m > 12) { m = 1; y += 1; }
  }
}

// ── Pre-boundary Spotify backbone (stitched green era): monthly 2017..Mar 2024 ──
{
  let y = 2017, m = 1;
  let base = 1200;
  while (y < 2024 || (y === 2024 && m <= 3)) {
    insSpShowDaily.run(`${y}-${String(m).padStart(2, "0")}-15`, Math.round(base), Math.round(base * 0.7));
    base *= 1.03;
    m += 1;
    if (m > 12) { m = 1; y += 1; }
  }
}

// ── Recent daily backbone (windowed 7/30/90d) ──
// Megaphone + Spotify: last 100 days. YouTube: last 40 days only (leading gap).
// Recent Megaphone dailies live on their OWN episode (id 20) so they never
// collide with episode 10's 1st-of-month monthly rows (UNIQUE episode_id+date).
insEpisode.run({ id: 20, title: "Recent Downloads Backbone", norm: "recent downloads backbone", rd: day(-100), num: 20, dur: 2400, yt: null });
withLink(20, "megaphone", "mp20");
withLink(20, "spotify", "sp20");
insMegaTotal.run(20, 74000, 74000);
insSpTotal.run(20, 12000, 9000, 3000);
for (let n = -100; n <= -1; n++) {
  const d = day(n);
  const wobble = 1 + 0.15 * Math.sin(n / 4);
  insMegaDaily.run(20, d, Math.round(750 * wobble));
  insSpShowDaily.run(d, Math.round(320 * wobble), Math.round(260 * wobble));
}
for (let n = -90; n <= -1; n++) {
  insFollowers.run(day(n), 19000 + (90 + n) * 5);
}

// ── Recent episodes for top-episodes + windowed source mix ──
const recentEpisodes = [
  { id: 300, title: "The Power of Saying No — with James Clear", rel: -8, dl: 24180, sp: 4200, yt: true },
  { id: 301, title: "Your Focus Is Your Superpower", rel: -15, dl: 19640, sp: 3800, yt: true },
  { id: 302, title: "The Domino Effect of Small Wins", rel: -29, dl: 17220, sp: 3100, yt: false },
  { id: 303, title: "Deep Work in a Distracted World", rel: -44, dl: 15050, sp: 2600, yt: false },
];
const LAUNCH_FRACTIONS = [0.18, 0.1, 0.06, 0.04, 0.03, 0.03, 0.02];
for (const e of recentEpisodes) {
  insEpisode.run({ id: e.id, title: e.title, norm: e.title.toLowerCase(), rd: day(e.rel), num: e.id, dur: 3000, yt: e.yt ? `yt${e.id}` : null });
  withLink(e.id, "megaphone", `mp${e.id}`);
  withLink(e.id, "spotify", `sp${e.id}`);
  if (e.yt) withLink(e.id, "youtube", `yt${e.id}`);
  insMegaTotal.run(e.id, e.dl, e.dl);
  insSpTotal.run(e.id, e.sp, Math.round(e.sp * 0.8), Math.round(e.sp * 0.5));
  // launch curve of daily downloads over the first 7 days after release (in-window)
  LAUNCH_FRACTIONS.forEach((f, i) => insMegaDaily.run(e.id, day(e.rel + i), Math.round(e.dl * f)));
}

// ── YouTube daily: last 40 days only, on episode 300 (min date => leading gap) ──
for (let n = -40; n <= -1; n++) {
  const views = Math.round(900 * (1 + 0.2 * Math.sin(n / 3)));
  insYtDaily.run(300, day(n), views, Math.round(views * 4.2), 252);
}

// ── Fresh sync heartbeats for all four sources (green; no banner) ──
const nowIso = new Date().toISOString();
for (const source of ["megaphone_export", "megaphone_api", "spotify", "youtube"]) {
  insSync.run(source, nowIso, nowIso);
}

db.close();
console.log(`seeded overview E2E fixture → ${dbPath}`);
