// Rich multi-source fixture for the read-layer (T4.1) query tests.
//
// Builds one show that spans BOTH boundaries (the April 2024 migration and the
// coverage eras) so query tests can exercise stitching, same-coverage-era
// benchmarks, availability states, and gap-vs-zero on one deterministic world.
// All numbers are round so expected values can be reasoned about by hand.
//
// Anchor: "today" = 2026-06-01, so windowed timeframes end 2026-05-31.

import type Database from "better-sqlite3";

export const FIXTURE_TODAY = "2026-06-01";
export const FIXTURE_WINDOW_END = "2026-05-31";
export const FIXTURE_SHOW_ID = 1;

/** Stable episode ids used across the query tests. */
export const EP = {
  preMigrationSpotifyOnly: 100, // 2023-02-01 — Spotify era, no Megaphone/YouTube
  twoSourceNoYoutube: 200, //     2024-05-15 — Megaphone + Spotify, no YouTube
  threeSource: 300, //            2026-05-10 — Megaphone + Spotify + YouTube (+retention)
  noYoutubeLink: 400, //          2026-05-20 — Megaphone + Spotify, no YouTube link
  needsReview: 500, //            2026-05-25 — ambiguous Spotify link (review queue)
  reviewCandidate: 501, //        2026-05-26 — near-date sibling (a review candidate)
} as const;

/** Cohort episode ids (prior post-migration episodes for T20 benchmarks). */
export const COHORT_IDS = [201, 202, 203, 204, 205, 206, 207, 208, 209, 210, 211, 212];

interface Handles {
  showId: number;
  today: string;
}

function insertEpisode(
  db: Database.Database,
  opts: {
    id: number;
    releaseDate: string | null;
    status?: "known" | "unknown_artifact";
    title?: string;
    durationS?: number | null;
    youtubeVideoId?: string | null;
  },
): void {
  const title = opts.title ?? `Episode ${opts.id}`;
  db.prepare(
    "INSERT INTO episodes (id, show_id, title, normalized_title, release_date, release_date_status, episode_number, duration_s, youtube_video_id) " +
      "VALUES (@id, 1, @title, @norm, @rd, @status, @num, @dur, @yt)",
  ).run({
    id: opts.id,
    title,
    norm: title.toLowerCase(),
    rd: opts.releaseDate,
    status: opts.status ?? "known",
    num: opts.id,
    dur: opts.durationS ?? null,
    yt: opts.youtubeVideoId ?? null,
  });
}

function link(
  db: Database.Database,
  episodeId: number,
  platform: string,
  opts: { externalId?: string | null; needsReview?: number; confidence?: number } = {},
): void {
  db.prepare(
    "INSERT INTO episode_platform_link (episode_id, platform, external_id, match_method, match_confidence, needs_review, matched_at) " +
      "VALUES (@id, @platform, @ext, @method, @conf, @nr, '2026-05-30T00:00:00Z')",
  ).run({
    id: episodeId,
    platform,
    ext: opts.externalId ?? null,
    method: opts.needsReview ? "fuzzy_title_date" : "exact_id",
    conf: opts.confidence ?? (opts.needsReview ? 0.6 : 1.0),
    nr: opts.needsReview ?? 0,
  });
}

const megaTotal = (db: Database.Database, id: number, downloads: number): void => {
  db.prepare(
    "INSERT INTO megaphone_episode_total (episode_id, downloads, plays, ingestion_batch_id) VALUES (?, ?, ?, 1)",
  ).run(id, downloads, downloads);
};
const spTotal = (
  db: Database.Database,
  id: number,
  plays: number,
  streams: number,
  audience: number,
): void => {
  db.prepare(
    "INSERT INTO spotify_episode_total (episode_id, plays, streams, audience_size, ingestion_batch_id) VALUES (?, ?, ?, ?, 1)",
  ).run(id, plays, streams, audience);
};

const megaDaily = (db: Database.Database, id: number, date: string, downloads: number): void => {
  db.prepare(
    "INSERT INTO megaphone_episode_daily (episode_id, metric_date, downloads, ingestion_batch_id) VALUES (?, ?, ?, 1)",
  ).run(id, date, downloads);
};
const spEpisodeDaily = (
  db: Database.Database,
  id: number,
  date: string,
  starts: number,
  listeners: number,
): void => {
  db.prepare(
    "INSERT INTO spotify_episode_daily (episode_id, metric_date, streams, starts, completions, listeners, ingestion_batch_id) VALUES (?, ?, ?, ?, ?, ?, 1)",
  ).run(id, date, starts, starts, Math.floor(starts / 2), listeners);
};
const ytDaily = (
  db: Database.Database,
  id: number,
  date: string,
  views: number,
  minutes: number,
  likes = 0,
  comments = 0,
  shares = 0,
  subs = 0,
): void => {
  db.prepare(
    "INSERT INTO youtube_video_daily (episode_id, metric_date, views, estimated_minutes_watched, average_view_duration_s, likes, comments, shares, subscribers_gained, ingestion_batch_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
  ).run(id, date, views, minutes, minutes && views ? Math.round((minutes * 60) / views) : 0, likes, comments, shares, subs);
};

function addDays(iso: string, n: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}

/** Standard launch curve summing to week1 = 1800 (day1 = 800). */
function seedLaunchCurve(db: Database.Database, id: number, release: string, day1 = 800): void {
  const curve = [day1, 400, 200, 100, 100, 100, 100]; // offsets 0..6
  curve.forEach((v, offset) => megaDaily(db, id, addDays(release, offset), v));
}

/**
 * Build the full fixture into a freshly migrated DB. Returns the anchor "today".
 */
export function seedDashboardFixture(db: Database.Database): Handles {
  db.prepare(
    "INSERT INTO shows (id, title, spotify_show_id, youtube_playlist_id) VALUES (1, 'The ONE Thing', 'SHOW', 'PL')",
  ).run();
  db.prepare(
    "INSERT INTO ingestion_batches (id, source, method, started_at) VALUES (1, 'csv_backfill', 'csv_backfill', '2026-05-30T00:00:00Z')",
  ).run();

  // ── ep100: pre-migration Spotify-only (2023) ──
  insertEpisode(db, { id: EP.preMigrationSpotifyOnly, releaseDate: "2023-02-01", durationS: 1800 });
  link(db, EP.preMigrationSpotifyOnly, "spotify");
  spTotal(db, EP.preMigrationSpotifyOnly, 1000, 800, 500);
  spEpisodeDaily(db, EP.preMigrationSpotifyOnly, "2023-02-01", 400, 300);
  spEpisodeDaily(db, EP.preMigrationSpotifyOnly, "2023-02-02", 200, 150);

  // ── ep200: two-source, no YouTube (2024-05) ──
  insertEpisode(db, { id: EP.twoSourceNoYoutube, releaseDate: "2024-05-15", durationS: 2000 });
  link(db, EP.twoSourceNoYoutube, "megaphone", { externalId: "mp200" });
  link(db, EP.twoSourceNoYoutube, "spotify");
  megaTotal(db, EP.twoSourceNoYoutube, 5000);
  spTotal(db, EP.twoSourceNoYoutube, 1000, 800, 500);
  seedLaunchCurve(db, EP.twoSourceNoYoutube, "2024-05-15");
  spEpisodeDaily(db, EP.twoSourceNoYoutube, "2024-05-15", 300, 200);

  // ── cohort 201..212: post-migration, all with launch curves + totals ──
  COHORT_IDS.forEach((id, i) => {
    const month = String(i + 1).padStart(2, "0");
    const release = `2025-${month}-01`;
    insertEpisode(db, { id, releaseDate: release, durationS: 1900 });
    link(db, id, "megaphone", { externalId: `mp${id}` });
    link(db, id, "spotify");
    megaTotal(db, id, 2000);
    spTotal(db, id, 1000, 800, 500);
    seedLaunchCurve(db, id, release);
    // First 6 cohort episodes also have YouTube coverage.
    if (i < 6) {
      link(db, id, "youtube", { externalId: `yt${id}` });
      ytDaily(db, id, release, 3000, 300, 30, 10, 5, 2);
    }
  });

  // ── ep300: three-source modern episode (2026-05) with retention ──
  insertEpisode(db, {
    id: EP.threeSource,
    releaseDate: "2026-05-10",
    durationS: 2400,
    youtubeVideoId: "ytVID300",
  });
  link(db, EP.threeSource, "megaphone", { externalId: "mp300" });
  link(db, EP.threeSource, "spotify");
  link(db, EP.threeSource, "youtube", { externalId: "yt300" });
  megaTotal(db, EP.threeSource, 10000);
  spTotal(db, EP.threeSource, 2000, 1600, 900);
  // Launch curve: day1 = 1000 (beats the 800 cohort median), week1 = 2200.
  seedLaunchCurve(db, EP.threeSource, "2026-05-10", 1000);
  // Spotify + YouTube daily across the launch week.
  for (let o = 0; o < 7; o++) {
    spEpisodeDaily(db, EP.threeSource, addDays("2026-05-10", o), 400 - o * 40, 300 - o * 20);
    ytDaily(db, EP.threeSource, addDays("2026-05-10", o), 1000 - o * 100, 90 - o * 5, 200, 90, 110, 30);
  }
  // YouTube retention curve (5 points, as-is passthrough).
  for (const [er, awr] of [[0.0, 1.0], [0.25, 0.7], [0.5, 0.5], [0.75, 0.35], [1.0, 0.2]] as const) {
    db.prepare(
      "INSERT INTO youtube_retention_curve (episode_id, elapsed_ratio, audience_watch_ratio, fetched_at) VALUES (?, ?, ?, '2026-05-31T00:00:00Z')",
    ).run(EP.threeSource, er, awr);
  }
  // Spotify retention (per-second samples starting at 200; median completion 61%).
  const samples = Array.from({ length: 300 }, (_, i) => Math.max(50, 200 - Math.floor(i / 2)));
  db.prepare(
    "INSERT INTO spotify_retention (episode_id, fetched_at, duration_s, sample_rate_ms, max_listeners, median_completion_pct, median_completion_s, p25, p50, p75, p95, p100, samples_json, ingestion_batch_id) " +
      "VALUES (?, '2026-05-31T00:00:00Z', 300, 1000, 200, 61, 183, 88, 71, 55, 40, 33, ?, 1)",
  ).run(EP.threeSource, JSON.stringify(samples));

  // ── ep400: Megaphone + Spotify, NO YouTube link (2026-05) ──
  insertEpisode(db, { id: EP.noYoutubeLink, releaseDate: "2026-05-20", durationS: 2100 });
  link(db, EP.noYoutubeLink, "megaphone", { externalId: "mp400" });
  link(db, EP.noYoutubeLink, "spotify");
  megaTotal(db, EP.noYoutubeLink, 3000);
  spTotal(db, EP.noYoutubeLink, 800, 600, 400);
  seedLaunchCurve(db, EP.noYoutubeLink, "2026-05-20");
  spEpisodeDaily(db, EP.noYoutubeLink, "2026-05-20", 250, 180);

  // ── ep500: needs_review Spotify link + a near-date candidate ──
  insertEpisode(db, { id: EP.needsReview, releaseDate: "2026-05-25", title: "Ambiguous Episode" });
  link(db, EP.needsReview, "spotify", { needsReview: 1, confidence: 0.6 });
  insertEpisode(db, { id: EP.reviewCandidate, releaseDate: "2026-05-26", title: "Nearby Episode" });
  link(db, EP.reviewCandidate, "spotify");

  // ── Show-level Spotify daily backbone (pre + post boundary) ──
  const showDaily: Array<[string, number, number]> = [
    ["2023-06-15", 1200, 800], // pre-boundary
    ["2024-03-31", 800, 600], //  pre-boundary (last day before)
    ["2024-05-15", 300, 250], //  post-boundary
    ["2026-05-10", 500, 400],
    ["2026-05-11", 400, 350],
    ["2026-05-25", 100, 90],
    ["2026-05-31", 50, 45],
  ];
  for (const [date, plays, audience] of showDaily) {
    db.prepare(
      "INSERT INTO spotify_show_daily (show_id, metric_date, plays, audience, ingestion_batch_id) VALUES (1, ?, ?, ?, 1)",
    ).run(date, plays, audience);
  }

  // ── Spotify followers daily (recent window; two weeks so net-change has a baseline) ──
  const followers: Array<[string, number]> = [
    ["2026-05-18", 18800],
    ["2026-05-19", 18840],
    ["2026-05-20", 18880],
    ["2026-05-21", 18920],
    ["2026-05-22", 18960],
    ["2026-05-23", 18960],
    ["2026-05-24", 18960],
    ["2026-05-25", 19000],
    ["2026-05-26", 19040],
    ["2026-05-27", 19080],
    ["2026-05-28", 19120],
    ["2026-05-29", 19160],
    ["2026-05-30", 19200],
    ["2026-05-31", 19240],
  ];
  for (const [date, f] of followers) {
    db.prepare(
      "INSERT INTO spotify_followers_daily (show_id, metric_date, followers, ingestion_batch_id) VALUES (1, ?, ?, 1)",
    ).run(date, f);
  }

  // ── Sync heartbeats (all four sources fresh as of 2026-05-31) ──
  const sync: Array<[string, string, string]> = [
    ["megaphone_export", "2026-05-31T02:00:00Z", "success"],
    ["megaphone_api", "2026-05-31T02:05:00Z", "success"],
    ["spotify", "2026-05-31T02:10:00Z", "success"],
    ["youtube", "2026-05-31T02:15:00Z", "success"],
  ];
  for (const [source, at, status] of sync) {
    db.prepare(
      "INSERT INTO sync_runs (source, started_at, finished_at, status, rows_written) VALUES (?, ?, ?, ?, 1)",
    ).run(source, at, at, status);
  }

  return { showId: FIXTURE_SHOW_ID, today: FIXTURE_TODAY };
}
