-- Migration 003: show_daily_downloads_stitched — the signature feature (T1.7).
--
-- Stitches the show's fragmented download history into ONE continuous series:
--   * BEFORE the migration boundary: Spotify plays (the Anchor-era backbone,
--     spotify_show_daily) labeled 'spotify_pre_migration'.
--   * ON/AFTER the boundary: Megaphone IAB downloads summed across episodes
--     (megaphone_episode_daily) labeled 'megaphone_post_migration'.
--
-- The boundary date is READ FROM metric_definitions at query time (platform
-- 'show', metric 'migration_boundary') — never hardcoded, so changing the row
-- moves the stitch without touching code.
--
-- DOUBLE-COUNT GUARD (solution.md §Implementation Examples, traced
-- walkthrough): Spotify rows with metric_date >= boundary are EXCLUDED.
-- Post-migration Spotify plays are episode-page engagement detail; letting
-- them into this view would double-count listens that Megaphone already
-- measures as downloads. Dates exactly equal to the boundary belong to
-- Megaphone (>=).
--
-- Dates with no rows are simply ABSENT from the view; the chart layer
-- distinguishes "true zero" from "gap" via sync_runs (lib/metrics/gaps.ts) —
-- the view never fabricates zeros.
--
-- SQL matches solution.md §Implementation Examples exactly.

CREATE VIEW show_daily_downloads_stitched AS
WITH boundary AS (
  SELECT valid_from_date AS b FROM metric_definitions
  WHERE platform = 'show' AND metric_name = 'migration_boundary'
)
SELECT s.show_id, s.metric_date,
       s.plays          AS value,
       'spotify_pre_migration'  AS source,
       'Spotify plays'          AS unit_label
FROM spotify_show_daily s, boundary
WHERE s.metric_date < boundary.b
UNION ALL
SELECT e.show_id, m.metric_date,
       SUM(m.downloads) AS value,
       'megaphone_post_migration' AS source,
       'Megaphone downloads (IAB)' AS unit_label
FROM megaphone_episode_daily m
JOIN episodes e ON e.id = m.episode_id, boundary
WHERE m.metric_date >= boundary.b
GROUP BY e.show_id, m.metric_date;
