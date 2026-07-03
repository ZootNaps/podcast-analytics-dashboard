// The "Total Plays" composite label + additivity authority (T4.1).
//
// Total Plays = Megaphone downloads + Spotify plays + YouTube views. Those are
// THREE DIFFERENT UNITS (CON-5), so the tile must always be shown as a labeled
// mixed-units composite, never a single homogeneous count. The authority for
// that label + the additivity verdict is the metric_definitions row
// (platform='composite', metric_name='total_plays_additivity'), written by the
// T3.5 additivity validation.
//
// DRIFT NOTE (flag for the orchestrator): that row lives in the LIVE database
// but is NOT seeded by any migration (migration 001 seeds only three rows, and
// the db-schema test asserts exactly three). So a freshly migrated database —
// every test fixture, and the live DB after any re-migrate — will NOT have it.
// Because migrations are outside this task's boundary, this reader prefers the
// row when present (the authority) and falls back to a built-in label when it
// is absent, so the composite tile still renders correctly on a fresh DB. The
// load-bearing PER-SOURCE unit labels always come from data (semantics.ts);
// only the mixed-units caption falls back. Recommended follow-up: seed this row
// in a migration so every database is consistent.

import type Database from "better-sqlite3";

type Db = Database.Database;

/** Built-in caption used only when the composite metric_definitions row is absent. */
export const FALLBACK_TOTAL_PLAYS_LABEL =
  "Total plays (mixed units: downloads + plays + views)";

export interface CompositeLabel {
  /** The mixed-units caption for the Total Plays tile. */
  unitLabel: string;
  /** The additivity verdict text (why summing is legitimate); null on fallback. */
  definitionText: string | null;
  /** True when read from metric_definitions; false when the fallback was used. */
  fromData: boolean;
}

/**
 * The Total Plays composite label + additivity definition. Reads the authority
 * row when present; otherwise returns the documented fallback caption.
 */
export function totalPlaysLabel(db: Db): CompositeLabel {
  const row = db
    .prepare(
      "SELECT unit_label, definition_text FROM metric_definitions " +
        "WHERE platform = 'composite' AND metric_name = 'total_plays_additivity'",
    )
    .get() as { unit_label: string; definition_text: string } | undefined;

  if (row) {
    return {
      unitLabel: row.unit_label,
      definitionText: row.definition_text,
      fromData: true,
    };
  }
  return {
    unitLabel: FALLBACK_TOTAL_PLAYS_LABEL,
    definitionText: null,
    fromData: false,
  };
}
