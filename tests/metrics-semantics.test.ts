// T1.7: lib/metrics/semantics.ts — unit labels + chart annotations.
//
// Annotation dates live in DATA (metric_definitions), never in code: these
// tests verify the module reads the table and that ranges crossing the
// 2024-04-01 migration boundary and the 2026-06-11 Spotify plays-definition
// change emit the right annotations (requirements.md Feature 1 AC-2/AC-3).

import type Database from "better-sqlite3";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  annotationsInRange,
  migrationBoundaryDate,
  unitLabel,
} from "../lib/metrics/semantics";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";

let tmp: TmpDb;
let db: Database.Database;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-semantics-test-");
  db = tmp.open();
});

afterEach(() => {
  db.close();
  tmp.cleanup();
});

describe("unitLabel", () => {
  it("reads unit labels from metric_definitions", () => {
    expect(unitLabel(db, "spotify", "plays")).toBe("Spotify plays");
    expect(unitLabel(db, "megaphone", "downloads")).toBe("Megaphone downloads (IAB)");
  });

  it("fails with a plain-language, actionable error when the definition row is missing", () => {
    expect(() => unitLabel(db, "youtube", "views")).toThrow(/metric_definitions/);
    expect(() => unitLabel(db, "youtube", "views")).toThrow(/youtube/);
  });
});

describe("migrationBoundaryDate", () => {
  it("returns the seeded boundary date", () => {
    expect(migrationBoundaryDate(db)).toBe("2024-04-01");
  });

  it("fails loudly (plain language) if the boundary row was deleted — the stitched view would silently go empty", () => {
    db.prepare(
      "DELETE FROM metric_definitions WHERE platform='show' AND metric_name='migration_boundary'",
    ).run();
    expect(() => migrationBoundaryDate(db)).toThrow(/migration_boundary/);
    expect(() => migrationBoundaryDate(db)).toThrow(/npm run db:migrate/);
  });
});

describe("annotationsInRange", () => {
  it("emits the migration annotation for a range crossing 2024-04-01", () => {
    const anns = annotationsInRange(db, "2024-01-01", "2024-12-31");
    expect(anns).toHaveLength(1);
    expect(anns[0]).toMatchObject({ date: "2024-04-01", kind: "migration" });
    // Label is the plain-language definition_text from the database.
    expect(anns[0].label).toMatch(/Megaphone/);
  });

  it("emits the Spotify plays-definition annotation for a range crossing 2026-06-11", () => {
    const anns = annotationsInRange(db, "2026-01-01", "2026-12-31");
    expect(anns).toHaveLength(1);
    expect(anns[0]).toMatchObject({ date: "2026-06-11", kind: "spotify_plays_definition" });
    expect(anns[0].label).toMatch(/30 seconds/);
  });

  it("emits BOTH annotations, date-ordered, for a range crossing both dates", () => {
    const anns = annotationsInRange(db, "2023-01-01", "2026-12-31");
    expect(anns.map((a) => [a.date, a.kind])).toEqual([
      ["2024-04-01", "migration"],
      ["2026-06-11", "spotify_plays_definition"],
    ]);
  });

  it("emits nothing for a range crossing neither date", () => {
    expect(annotationsInRange(db, "2024-05-01", "2026-06-10")).toEqual([]);
  });

  it("treats both range endpoints as inclusive (a chart starting ON the boundary still shows it)", () => {
    expect(annotationsInRange(db, "2024-04-01", "2024-04-01")).toHaveLength(1);
    expect(annotationsInRange(db, "2026-06-11", "2026-06-11")).toHaveLength(1);
  });

  it("follows the data when an annotation date changes in metric_definitions (never hardcoded)", () => {
    db.prepare(
      "UPDATE metric_definitions SET valid_from_date='2024-05-15' WHERE platform='show' AND metric_name='migration_boundary'",
    ).run();
    const anns = annotationsInRange(db, "2024-05-01", "2024-06-01");
    expect(anns).toHaveLength(1);
    expect(anns[0].date).toBe("2024-05-15");
  });

  it("rejects malformed or reversed date ranges with plain-language errors", () => {
    expect(() => annotationsInRange(db, "04/01/2024", "2024-12-31")).toThrow(/YYYY-MM-DD/);
    expect(() => annotationsInRange(db, "2024-12-31", "2024-01-01")).toThrow(/before/);
  });
});
