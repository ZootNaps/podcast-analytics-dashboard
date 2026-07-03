// Lifetime per-episode metric sources, derived from the NIGHTLY daily tables.
//
// megaphone_episode_total and spotify_episode_total are FROZEN backfill
// snapshots (one-time CSV exports; every megaphone row carries the window
// 2024-01-01 → 2026-07-01) and nothing in the nightly sync refreshes them.
// The daily tables ARE refreshed nightly and cover each episode's entire
// life (spotify_episode_daily back to 2017-01-02; megaphone_episode_daily
// from the 2024 hosting-migration era start — which is when Megaphone
// serving began, so it too is complete). Verified 2026-07-03: summed daily
// equals the snapshots within revision noise (max 14 downloads / 0.2%) and
// is FRESHER for recent episodes, where the snapshots undercount.
//
// Anything that means "this episode's lifetime number" must read these
// sources, never the *_episode_total snapshots. The snapshots stay in the
// database as ingestion artifacts (and for audience_size, which has no
// summable daily equivalent).
//
// Spotify units: lifetime "plays" sums the daily `starts` column — manual
// CSV/DB "plays" ≡ connector `starts`, NOT `streams` (project gotcha,
// verified digit-for-digit 2026-07-02).

/** Subquery yielding (episode_id, value): lifetime Megaphone IAB downloads. */
export const MEGAPHONE_LIFETIME_BY_EPISODE =
  "SELECT episode_id, SUM(downloads) AS value FROM megaphone_episode_daily GROUP BY episode_id";

/** Subquery yielding (episode_id, value): lifetime Spotify plays (= daily starts). */
export const SPOTIFY_PLAYS_LIFETIME_BY_EPISODE =
  "SELECT episode_id, SUM(starts) AS value FROM spotify_episode_daily GROUP BY episode_id";

/** Subquery yielding (episode_id, value): lifetime Spotify streams (>=30s plays). */
export const SPOTIFY_STREAMS_LIFETIME_BY_EPISODE =
  "SELECT episode_id, SUM(streams) AS value FROM spotify_episode_daily GROUP BY episode_id";

/** Scalar (@id): one episode's lifetime Megaphone downloads, 0 when none. */
export const MEGAPHONE_LIFETIME_SCALAR =
  "SELECT COALESCE(SUM(downloads),0) AS v FROM megaphone_episode_daily WHERE episode_id = @id";

/** Scalar (@id): one episode's lifetime Spotify plays (= daily starts), 0 when none. */
export const SPOTIFY_PLAYS_LIFETIME_SCALAR =
  "SELECT COALESCE(SUM(starts),0) AS v FROM spotify_episode_daily WHERE episode_id = @id";
