// Metric semantics: unit labels + chart annotations (T1.7).
//
// CON-5 (solution.md): metric semantics are load-bearing — Spotify "plays"
// ≠ Megaphone "downloads" ≠ YouTube "views", and two dates change meaning
// mid-series (the April 2024 hosting migration; Spotify's 2026-06-11 plays
// redefinition). Those dates live in the metric_definitions TABLE, seeded by
// migration 001 — this module reads them; nothing in the codebase hardcodes
// them into charts.

import type Database from "better-sqlite3";
import { assertOrderedRange } from "./dates";

type Db = Database.Database;

/** Source labels emitted by the show_daily_downloads_stitched view. */
export const STITCHED_SOURCES = {
  spotifyPreMigration: "spotify_pre_migration",
  megaphonePostMigration: "megaphone_post_migration",
} as const;

export type AnnotationKind = "migration" | "spotify_plays_definition";

export interface Annotation {
  /** ISO date the annotation marks (from metric_definitions.valid_from_date). */
  date: string;
  kind: AnnotationKind;
  /** Plain-language explanation (metric_definitions.definition_text). */
  label: string;
}

interface DefinitionRow {
  definition_text: string;
  unit_label: string;
  valid_from_date: string;
}

/**
 * Which metric_definitions rows become chart annotations, and what the API
 * calls each kind (solution.md §Internal API Changes). The DATES come from
 * the table at query time; only this row→kind mapping is code.
 */
const ANNOTATION_SOURCES: ReadonlyArray<{
  platform: string;
  metricName: string;
  kind: AnnotationKind;
}> = [
  { platform: "show", metricName: "migration_boundary", kind: "migration" },
  { platform: "spotify", metricName: "plays", kind: "spotify_plays_definition" },
];

function getDefinition(db: Db, platform: string, metricName: string): DefinitionRow | undefined {
  return db
    .prepare(
      "SELECT definition_text, unit_label, valid_from_date FROM metric_definitions " +
        "WHERE platform = ? AND metric_name = ?",
    )
    .get(platform, metricName) as DefinitionRow | undefined;
}

function missingDefinitionError(db: Db, platform: string, metricName: string): Error {
  const available = (
    db.prepare("SELECT platform, metric_name FROM metric_definitions ORDER BY platform").all() as {
      platform: string;
      metric_name: string;
    }[]
  )
    .map((r) => `${r.platform}/${r.metric_name}`)
    .join(", ");
  return new Error(
    `No metric definition found for "${platform}/${metricName}" in the metric_definitions table. ` +
      `Rows currently in the table: ${available || "(none)"}. ` +
      "These rows are seeded by migration 001 — if they are missing, run 'npm run db:migrate' " +
      "against a fresh database, or re-insert the deleted row. Do NOT hardcode the value in " +
      "code instead; annotation dates and unit labels must live in data.",
  );
}

/**
 * The display unit for a platform metric (e.g. spotify/plays -> "Spotify plays").
 * Read from metric_definitions; throws a plain-language error if the row is missing.
 */
export function unitLabel(db: Db, platform: string, metricName: string): string {
  const row = getDefinition(db, platform, metricName);
  if (!row) throw missingDefinitionError(db, platform, metricName);
  return row.unit_label;
}

/**
 * The hosting-migration boundary date (ISO) that splits the stitched timeline.
 *
 * The show_daily_downloads_stitched view reads the same row internally — but a
 * VIEW cannot fail loudly: if this row were deleted, the view would silently
 * return NO rows. Route handlers should call this first so a missing/broken
 * seed becomes a clear error instead of an empty chart.
 */
export function migrationBoundaryDate(db: Db): string {
  const row = getDefinition(db, "show", "migration_boundary");
  if (!row) {
    throw new Error(
      "The metric_definitions table has no 'show/migration_boundary' row, so the stitched " +
        "timeline cannot determine where Spotify history ends and Megaphone data begins " +
        "(the show_daily_downloads_stitched view silently returns nothing without it). " +
        "This row is seeded by migration 001 — run 'npm run db:migrate' on a fresh database " +
        "or restore the row with its original date (2024-04-01, per the approved PRD).",
    );
  }
  return row.valid_from_date;
}

/**
 * Annotations whose date falls inside [from, to] (both ends inclusive) —
 * the migration boundary and the Spotify plays-definition change. Charts call
 * this for every rendered range (requirements Feature 1 AC-2/AC-3).
 */
export function annotationsInRange(db: Db, from: string, to: string): Annotation[] {
  assertOrderedRange(from, to);
  const annotations: Annotation[] = [];
  for (const src of ANNOTATION_SOURCES) {
    const row = getDefinition(db, src.platform, src.metricName);
    if (!row) throw missingDefinitionError(db, src.platform, src.metricName);
    if (row.valid_from_date >= from && row.valid_from_date <= to) {
      annotations.push({
        date: row.valid_from_date,
        kind: src.kind,
        label: row.definition_text,
      });
    }
  }
  annotations.sort((a, b) => a.date.localeCompare(b.date));
  return annotations;
}
