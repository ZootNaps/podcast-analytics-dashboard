-- Migration 002: per-episode AGGREGATE tables for the historical backfill (T1.4).
--
-- WHY THESE EXIST (decision documented in plan/phase-1.md T1.4 notes):
-- the real export files in data/samples/ are per-episode TOTALS, not daily
-- series:
--   * megaphone/Custom report ....csv = one row per episode with downloads
--     summed over the report window (2024-01-01..2026-07-01) — Megaphone's
--     Report Builder export. The daily table (megaphone_episode_daily,
--     migration 001) stays empty until Gus's daily-granularity export lands.
--   * spotify/2015-05-01_to_....csv = one row per episode with all-time
--     plays/streams/audience_size (and NO episode id — the Matcher, T1.6,
--     links these rows by title+date).
-- Storing period totals in the *_daily tables would poison the stitched
-- timeline (a whole period summed into one date), so aggregates get their
-- own tables. Naming and provenance follow solution.md conventions
-- (ADR-9 per-platform tables, ADR-10 ingestion_batch_id on every row).
--
-- Upsert key is episode_id alone: a re-import (or a newer export) overwrites
-- the episode's totals — latest import wins, never duplicates.

-- Megaphone Report Builder per-episode totals over the report window.
CREATE TABLE megaphone_episode_total (
  episode_id          INTEGER NOT NULL REFERENCES episodes(id),
  -- report window, ISO dates, parsed from the export file name when the
  -- name carries one (e.g. 'Custom report 2024-01-01 - 2026-07-01.csv');
  -- NULL when the file name has no recognizable window
  period_start        TEXT,
  period_end          TEXT,
  -- IAB downloads over the window (the CSV's comma-formatted 'DOWNLOADS')
  downloads           INTEGER NOT NULL,
  -- Megaphone's 'PLAYS' column over the same window
  plays               INTEGER,
  ingestion_batch_id  INTEGER NOT NULL REFERENCES ingestion_batches(id),
  UNIQUE (episode_id)
);

-- Spotify for Creators per-episode all-time totals (ID-less export; rows
-- only land here once the Matcher has linked the episode to Spotify).
CREATE TABLE spotify_episode_total (
  episode_id          INTEGER NOT NULL REFERENCES episodes(id),
  plays               INTEGER,
  streams             INTEGER,
  audience_size       INTEGER,
  ingestion_batch_id  INTEGER NOT NULL REFERENCES ingestion_batches(id),
  UNIQUE (episode_id)
);
