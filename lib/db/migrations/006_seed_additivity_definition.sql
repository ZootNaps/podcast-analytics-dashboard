-- Migration 006: seed the T3.5 additivity verdict into metric_definitions.
--
-- WHY THIS EXISTS: the verdict row was written directly to the LIVE database on
-- 2026-07-02 (T3.5 close-out), so fresh/test databases built from migrations
-- alone lacked it — flagged during T4.1 as drift. This migration makes the row
-- migration-sourced everywhere. WHERE NOT EXISTS keeps it idempotent against
-- the live DB, where the row is already present.
INSERT INTO metric_definitions
  (platform, metric_name, definition_text, unit_label, valid_from_date)
SELECT
  'composite',
  'total_plays_additivity',
  'ADDITIVITY VERDICT (2026-07-02, T3.5, full post-migration span 2024-03-13..2026-06-29, 211,612 paired episode-days): Spotify plays are NOT contained in Megaphone downloads — the two may be SUMMED in a clearly-labeled composite tile. Evidence: (1) Spotify plays exceeded Megaphone downloads on 9,061 episode-days (4.3%) — impossible under containment; (2) day-over-day changes correlate at −0.30 (a contained component would correlate positively); (3) Megaphone''s own export attributes STREAMS=0 to all 574 episodes while Spotify serves via passthrough (hasPassthroughEnabled=true), i.e. Spotify consumption never touches Megaphone''s counters; (4) plays run ~14% the size of downloads with independent month-to-month drift. CAVEAT: units remain semantically different (IAB download ≠ ≥30s-play-era Spotify play ≠ YouTube view) — the composite is a labeled mixed-unit sum per ADR-9, never presented as one homogeneous metric. Evidence file: data/analysis/additivity-evidence-2026-07-02.json; analysis: scripts/additivity_analysis.py (re-runnable read-only).',
  'mixed units — labeled composite',
  '2024-04-01'
WHERE NOT EXISTS (
  SELECT 1 FROM metric_definitions
  WHERE platform = 'composite' AND metric_name = 'total_plays_additivity'
);
