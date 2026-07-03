-- Migration 005 (T4.0): the three Spotify/registry additions the approved
-- dashboard design needs but the pullers do not yet store — all three validated
-- live in T3.1 (docs/research/spotify-connector-findings.md §3).
--
-- ADDITIVE ONLY: two new tables plus one nullable column. No existing table's
-- data is touched, so applying this to the live DB leaves every current row
-- (episodes, spotify_show_daily, spotify_episode_daily, …) byte-for-byte intact.
--
--   1. spotify_retention        — per-episode listen curve from performance().
--   2. spotify_followers_daily  — daily follower count from followers().
--   3. episodes.duration_s      — episode length in seconds (Megaphone metadata).

-- ── 1. Spotify per-episode retention curve ───────────────────────────────────
--
-- ONE row per episode, refreshed in place (the curve is cumulative — every
-- performance() call returns the whole life-to-date curve, so there is no daily
-- series to keep). samples_json holds the raw per-second listener array
-- (~10-15 KB/episode, ~8 MB across the show) as a JSON list. FK/NOT-NULL
-- constraints mirror the sibling metric tables in migration 001 (ADR-9: a
-- metric row can never point at a missing episode or batch); ingestion_batch_id
-- is nullable only because provenance is optional here, like the pin allows.
CREATE TABLE spotify_retention (
  episode_id             INTEGER PRIMARY KEY REFERENCES episodes(id),
  fetched_at             TEXT,
  duration_s             INTEGER,
  sample_rate_ms         INTEGER,
  max_listeners          INTEGER,
  median_completion_pct  REAL,
  median_completion_s    INTEGER,
  p25                    REAL,
  p50                    REAL,
  p75                    REAL,
  p95                    REAL,
  p100                   REAL,
  samples_json           TEXT,
  ingestion_batch_id     INTEGER REFERENCES ingestion_batches(id)
);

-- ── 2. Spotify daily follower count (show-level) ─────────────────────────────
--
-- followers() returns a cumulative follower total per day; one row per
-- (show, date). NOT NULL on the key columns matches spotify_show_daily — a
-- composite PRIMARY KEY does NOT imply NOT NULL in SQLite, so it is declared.
CREATE TABLE spotify_followers_daily (
  show_id             INTEGER NOT NULL REFERENCES shows(id),
  metric_date         TEXT NOT NULL,
  followers           INTEGER,
  ingestion_batch_id  INTEGER REFERENCES ingestion_batches(id),
  PRIMARY KEY (show_id, metric_date)
);

-- ── 3. Episode length ────────────────────────────────────────────────────────
--
-- Whole seconds, from the Megaphone `duration` field on /api/search/episodes
-- (covers all 574 episodes). Nullable: episodes staged before this migration
-- fill in on the next registry sync (a full re-list touches every episode).
ALTER TABLE episodes ADD COLUMN duration_s INTEGER;
