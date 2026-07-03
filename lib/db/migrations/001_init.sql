-- Migration 001: full initial schema.
-- Source of truth: .start/specs/001-podcast-analytics-dashboard/solution.md
-- §Data Storage Changes. Table and column names match that spec EXACTLY.
--
-- NOT here on purpose: show_daily_downloads_stitched (a VIEW, arrives with
-- T1.7 in a later migration) and schema_migrations (owned by the runner).
--
-- All dates/timestamps are TEXT: ISO dates (YYYY-MM-DD) for metric_date /
-- release_date / valid_from_date, ISO-8601 timestamps for *_at columns.

-- ── Registry ────────────────────────────────────────────────────────────────

CREATE TABLE shows (
  id                    INTEGER PRIMARY KEY,
  title                 TEXT NOT NULL,
  megaphone_podcast_id  TEXT UNIQUE,
  megaphone_network_id  TEXT,
  apple_itunes_id       TEXT,
  spotify_show_id       TEXT,
  youtube_playlist_id   TEXT,
  feed_url              TEXT
);

CREATE TABLE episodes (
  id                    INTEGER PRIMARY KEY,
  show_id               INTEGER NOT NULL REFERENCES shows(id),
  title                 TEXT NOT NULL,
  -- lowercased, "NNN. " prefix + punctuation stripped
  normalized_title      TEXT NOT NULL,
  -- ISO date; NULL when unknown (epoch-zero artifacts)
  release_date          TEXT,
  -- known | unknown_artifact
  release_date_status   TEXT NOT NULL DEFAULT 'known',
  episode_number        INTEGER,
  megaphone_episode_id  TEXT UNIQUE,
  megaphone_guid        TEXT,
  apple_episode_id      TEXT,
  youtube_video_id      TEXT,
  -- Spotify has no ID; set by Matcher
  spotify_matched       INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX idx_episodes_normtitle_date
  ON episodes (normalized_title, release_date);

CREATE TABLE episode_platform_link (
  episode_id        INTEGER NOT NULL REFERENCES episodes(id),
  -- megaphone | apple | youtube | spotify
  platform          TEXT NOT NULL,
  -- NULL for spotify
  external_id       TEXT,
  -- exact_id | guid | fuzzy_title_date | manual
  match_method      TEXT NOT NULL,
  -- 1.0 for exact
  match_confidence  REAL NOT NULL,
  needs_review      INTEGER NOT NULL DEFAULT 0,
  matched_at        TEXT NOT NULL,
  UNIQUE (episode_id, platform)
);

-- ── Provenance (referenced by every metric table) ───────────────────────────

CREATE TABLE ingestion_batches (
  id          INTEGER PRIMARY KEY,
  -- megaphone_api | megaphone_export | youtube | spotify | csv_backfill
  source      TEXT NOT NULL,
  -- api | connector_pull | browser_export | csv_backfill
  method      TEXT NOT NULL,
  -- for backfills
  file_name   TEXT,
  started_at  TEXT NOT NULL,
  row_count   INTEGER,
  notes       TEXT
);

CREATE TABLE raw_import_staging (
  id           INTEGER PRIMARY KEY,
  batch_id     INTEGER NOT NULL REFERENCES ingestion_batches(id),
  source_file  TEXT NOT NULL,
  row_number   INTEGER NOT NULL,
  -- untouched row as JSON object of strings
  raw_json     TEXT NOT NULL
);

-- ── Per-platform daily metric tables (ADR-9: units never blend by accident) ─

CREATE TABLE megaphone_episode_daily (
  episode_id          INTEGER NOT NULL REFERENCES episodes(id),
  metric_date         TEXT NOT NULL,
  downloads           INTEGER NOT NULL,
  ingestion_batch_id  INTEGER NOT NULL REFERENCES ingestion_batches(id),
  UNIQUE (episode_id, metric_date)
);

CREATE TABLE youtube_video_daily (
  episode_id                 INTEGER NOT NULL REFERENCES episodes(id),
  metric_date                TEXT NOT NULL,
  views                      INTEGER,
  estimated_minutes_watched  INTEGER,
  average_view_duration_s    INTEGER,
  likes                      INTEGER,
  comments                   INTEGER,
  shares                     INTEGER,
  subscribers_gained         INTEGER,
  ingestion_batch_id         INTEGER NOT NULL REFERENCES ingestion_batches(id),
  UNIQUE (episode_id, metric_date)
);

-- impressions/CTR: separate lag + pipeline
CREATE TABLE youtube_reach_daily (
  episode_id          INTEGER NOT NULL REFERENCES episodes(id),
  metric_date         TEXT NOT NULL,
  impressions         INTEGER,
  impressions_ctr     REAL,
  ingestion_batch_id  INTEGER NOT NULL REFERENCES ingestion_batches(id),
  UNIQUE (episode_id, metric_date)
);

CREATE TABLE youtube_retention_curve (
  episode_id            INTEGER NOT NULL REFERENCES episodes(id),
  -- 0.00-1.00
  elapsed_ratio         REAL NOT NULL,
  audience_watch_ratio  REAL NOT NULL,
  fetched_at            TEXT NOT NULL,
  UNIQUE (episode_id, elapsed_ratio)
);

CREATE TABLE spotify_episode_daily (
  episode_id          INTEGER NOT NULL REFERENCES episodes(id),
  metric_date         TEXT NOT NULL,
  streams             INTEGER,
  starts              INTEGER,
  completions         INTEGER,
  listeners           INTEGER,
  ingestion_batch_id  INTEGER NOT NULL REFERENCES ingestion_batches(id),
  UNIQUE (episode_id, metric_date)
);

-- pre-migration backbone lives here (show-level only)
CREATE TABLE spotify_show_daily (
  show_id             INTEGER NOT NULL REFERENCES shows(id),
  metric_date         TEXT NOT NULL,
  plays               INTEGER NOT NULL,
  audience            INTEGER,
  ingestion_batch_id  INTEGER NOT NULL REFERENCES ingestion_batches(id),
  UNIQUE (show_id, metric_date)
);

-- ── Semantics + operations ──────────────────────────────────────────────────

-- Annotation dates live in DATA, not code: charts read this table, never
-- hardcode boundary/definition dates.
CREATE TABLE metric_definitions (
  platform         TEXT NOT NULL,
  metric_name      TEXT NOT NULL,
  definition_text  TEXT NOT NULL,
  unit_label       TEXT NOT NULL,
  valid_from_date  TEXT NOT NULL
);

CREATE TABLE sync_runs (
  id                INTEGER PRIMARY KEY,
  source            TEXT NOT NULL,
  started_at        TEXT NOT NULL,
  finished_at       TEXT,
  -- success | failed | partial
  status            TEXT NOT NULL,
  rows_written      INTEGER,
  error_type        TEXT,
  error_message     TEXT,
  -- shown verbatim in the health banner
  suggested_action  TEXT
);

-- ── Seed: metric definitions (solution.md §Data Storage Changes) ────────────

INSERT INTO metric_definitions
  (platform, metric_name, definition_text, unit_label, valid_from_date)
VALUES
  (
    'show',
    'migration_boundary',
    'The ONE Thing moved hosting from Anchor/Spotify to Megaphone in April 2024. Before this date the show timeline shows Spotify plays; on and after it, Megaphone downloads. The two units are different and are never summed.',
    'n/a (annotation)',
    '2024-04-01'
  ),
  (
    'spotify',
    'plays',
    'Spotify counts a play when someone listens or watches an episode for at least 30 seconds. Spotify switched to this definition on 2026-06-11, so Spotify numbers have a step-change at that date and older values are not directly comparable.',
    'Spotify plays',
    '2026-06-11'
  ),
  (
    'megaphone',
    'downloads',
    'IAB-standard download count measured by Megaphone across ALL listening apps (Apple Podcasts, Spotify via RSS, and others). Valid from the April 2024 hosting migration; Megaphone has no data before that date.',
    'Megaphone downloads (IAB)',
    '2024-04-01'
  );
