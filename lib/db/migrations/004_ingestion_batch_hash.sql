-- Migration 004: add a content hash to ingestion_batches so a corrected
-- re-export can be distinguished from a byte-identical re-import (F1
-- Scenario 1). Fixes the silent re-import skip: staging previously detected
-- re-imports by (file_name, row_count) alone, so a corrected re-export with
-- the same name AND same row count was silently skipped, contradicting the
-- requirement that a re-import "overwrites the affected rows... traceable to
-- the new import batch".
--
-- NULLABLE on purpose: batches staged BEFORE this migration have no hash and
-- keep content_hash = NULL, so existing rows stay valid and the real DB is
-- not re-staged wholesale. staging.already_staged() falls back to the old
-- (file_name, row_count) rule for those legacy NULL-hash batches.
--
-- Hash contents: SHA-256 (lowercase hex) of the RAW file bytes as exported,
-- computed at staging time in pullers/staging.py.

ALTER TABLE ingestion_batches ADD COLUMN content_hash TEXT;
