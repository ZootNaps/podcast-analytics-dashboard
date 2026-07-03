---
title: "Phase 1: Foundation & Historical Backfill"
status: completed
version: "1.0"
phase: 1
---

# Phase 1: Foundation & Historical Backfill

## Phase Context

**GATE**: Read all referenced files before starting this phase.

**Specification References**:
- `[ref: solution/Data Storage Changes]` — full schema (migration 001 source of truth)
- `[ref: solution/Implementation Examples]` — stitched-view SQL with traced walkthrough; matcher confidence ladder; parsing test fixtures
- `[ref: solution/Building Block View — Backfill Importer, Episode Matcher]`
- `[ref: requirements/Feature 1]` — stitched timeline ACs incl. idempotency
- `[ref: docs/research/platform-data-access.md — Sample data inventory]`

**Key Decisions**: ADR-2 (SQLite/WAL, better-sqlite3), ADR-5 (two runtimes), ADR-9 (per-platform tables), ADR-10 (staging + provenance).

**Dependencies**: none — this phase needs NO new external auth. The Megaphone API token (already validated) is the only credential used. Gus's Megaphone daily export (session task #2) enriches T1.4 when it lands but does not block the phase.

---

## Tasks

Establishes the repository, the database, and the project's hardest domain logic — historical backfill, cross-platform episode matching, and the stitched timeline — proven against the real export files already in `data/samples/`.

- [x] **T1.1 Repository scaffolding & toolchain** `[activity: infrastructure]`

  1. Prime: Read `[ref: solution/Directory Map]` and `[ref: solution/Project Commands]`
  2. Test: `npm test`, `uv run pytest`, lint/typecheck commands all execute (empty suites pass); a hello-world Next.js page builds
  3. Implement: Next.js 16 app skeleton, uv-managed `pullers/` package, test harnesses (vitest/pytest), lint configs, npm scripts matching solution.md §Project Commands
  4. Validate: all commands from plan README Context Priming run clean on a fresh checkout
  5. Success: every documented project command works `[ref: solution/Project Commands]`

- [x] **T1.2 Database schema (migration 001) + metric definitions seed** `[activity: data-architecture]`

  1. Prime: Read `[ref: solution/Data Storage Changes]` in full — it is the schema source of truth
  2. Test: migration applies cleanly twice (idempotent runner); WAL mode active; UNIQUE constraints reject duplicate (episode_id, metric_date); seeded `metric_definitions` rows present (migration boundary 2024-04-01, Spotify plays ≥30s from 2026-06-11)
  3. Implement: `lib/db/migrations/001_init.sql` + migration runner + better-sqlite3 client (app, read-only) + Python connection helper (pullers)
  4. Validate: schema introspection matches solution.md tables/columns exactly
  5. Success: annotation dates live in data, not code `[ref: solution/Implementation Examples — boundary CTE]`; both runtimes read/write the same file under WAL

- [x] **T1.3 Raw staging importer with batch provenance** `[activity: backend]`

  1. Prime: Read `[ref: solution/ADR-10]` and `[ref: requirements/Feature 1 — idempotency AC]`
  2. Test: importing a CSV creates an `ingestion_batches` row + one `raw_import_staging` row per line with source_file/row_number; re-importing the same file is detected and produces no duplicate staging rows
  3. Implement: `scripts/backfill.py` staging stage — reads every file under `data/samples/`, stores untouched rows as JSON strings
  4. Validate: staged row counts equal source line counts (574/574/3467/597 per inventory)
  5. Success: every number is traceable to file + row `[ref: requirements/Tracking Requirements]`

  **Notes (T1.3 completion, 2026-07-02 — Phase-1 drift-remediation amendment):**
  - Verified REAL staged counts against the actual files: 574 Megaphone per-episode rows,
    574 Spotify per-episode rows, 3468 Spotify daily rows, 598 Apple rows. The plan's
    inventory figures (3467 daily / 597 Apple) were fencepost off-by-ones — the daily
    series is 2017-01-02→2026-07-01 INCLUSIVE (3468 days), and the Apple export has 598
    rows. Implemented code uses the verified counts; docs/research/platform-data-access.md
    corrected to match.

- [x] **T1.4 Platform parsers (staging → typed tables)** `[activity: backend]` `[parallel: true]`

  1. Prime: Read `[ref: solution/Implementation Gotchas]` — comma-formatted ints, "NNN. " prefixes, "December 23, 2024" dates, UTF-8 BOM, M/D/YYYY, epoch-zero artifact
  2. Test: fixtures are the REAL files in `data/samples/` — parse Megaphone "24,965"→24965; Spotify BOM+M/D/YYYY dates; Apple episode 249 → release_date NULL + status 'unknown_artifact'; upsert-on-conflict overwrites rather than duplicates
  3. Implement: per-platform parser modules in `pullers/` writing `spotify_show_daily`, `spotify_episode_*` (aggregates), `megaphone_episode_daily` (when daily export lands; episode aggregates meanwhile), `apple` reference data (metadata only — engagement out of scope)
  4. Validate: full backfill run; totals reconcile with known ground truth (measured platform totals + episode count; exact figures in the git-ignored tests/ground_truth_local.py)
  5. Success: re-running the entire backfill yields byte-identical table counts `[ref: requirements/Feature 1 AC-4]`

  **Notes (T1.4 completion, 2026-07-02 — Phase-1 drift-remediation amendment):**
  - The real Megaphone export is per-episode TOTALS (not a daily series), so parsers write
    to two AGGREGATE tables — `megaphone_episode_total` and `spotify_episode_total` — added
    by `002_backfill_episode_totals.sql`. Rationale: summing a whole report period into one
    date would poison the stitched timeline, so period totals get their own tables (upsert
    key = episode_id alone; latest import wins). `megaphone_episode_daily` (migration 001)
    stays EMPTY until Gus's daily-granularity export lands (session task #2). solution.md
    §Data Storage Changes amended with both table definitions.

- [x] **T1.5 Episode registry sync (Megaphone REST metadata)** `[activity: backend]`

  1. Prime: Read `[ref: docs/research/platform-data-access.md — Megaphone VALIDATED]`; token in `.env`; 60 req/min limit
  2. Test: mocked-response tests for pagination + field mapping (id, guid, title→normalized_title, pubdate, episodeNumber, spotifyIdentifier); live smoke test fetches 574 episodes
  3. Implement: `pullers/megaphone_api.py` populating `shows` + `episodes` with exact-ID links in `episode_platform_link` (match_method='exact_id', confidence=1.0)
  4. Validate: episode count matches X-Total header; normalized titles strip "NNN. " prefixes
  5. Success: registry is the spine every other source joins onto `[ref: solution/Building Block View]`

  **Notes (T1.5 completion, 2026-07-02 — Phase-1 drift-remediation amendment):**
  - The per-episode `spotifyIdentifier` from the Megaphone API is deliberately UNSTORED.
    Show-level Spotify identity lives in `shows.spotify_show_id`; per-episode Spotify
    identity is the Matcher's job (fuzzy title+date on the ID-less Spotify export). The
    value remains available in the live API if the Matcher ever needs exact per-episode
    IDs. solution.md §Integration Points annotated to record this.

- [x] **T1.6 Episode Matcher (confidence ladder + review queue)** `[activity: domain-modeling]`

  1. Prime: Read `[ref: solution/Implementation Examples — matcher confidence ladder]`
  2. Test: exact normalized-title+date(±1d) → 0.95 auto-match; ambiguous candidates → needs_review=1 and excluded from blends; unknown-date episodes never auto-match by date; manual confirm/reject updates match_method='manual'
  3. Implement: `pullers/matcher.py` + title normalization shared with T1.5
  4. Validate: run against the real Spotify per-episode export (574 ID-less rows); measure auto-match rate
  5. Success: ≥95% auto-match `[ref: requirements/KPI — quality]`; zero silent mis-joins (ambiguity always queues) `[ref: requirements/Feature 1 — Scenario 2]`

- [x] **T1.7 Stitched timeline view + gap-vs-zero logic** `[activity: backend]`

  1. Prime: Read `[ref: solution/Implementation Examples — stitched view SQL + traced walkthrough]` and `[ref: solution/Complex Logic — gap-vs-zero algorithm]`
  2. Test: pre-boundary dates emit Spotify plays with source label; post-boundary emit summed Megaphone downloads; post-migration Spotify plays NEVER appear in the stitched view (double-count guard); a date with no coverage renders as gap, with coverage-but-no-rows renders as 0
  3. Implement: SQL view + `lib/metrics/` helpers (annotations from metric_definitions; trailing-20 benchmark scaffold)
  4. Validate: totals across the boundary equal the sum of both segments; boundary annotation appears for any crossing range
  5. Success: the PRD's signature feature works on real data `[ref: requirements/Feature 1 AC-1..3]`

  **Notes (T1.7 completion, 2026-07-02):**
  - View landed as `lib/db/migrations/003_stitched_view.sql` (NOT 002 — that number was
    taken by T1.4's `002_backfill_episode_totals.sql`, already applied to the real DB).
    SQL matches solution.md §Implementation Examples exactly; boundary read from
    `metric_definitions` at query time (tests prove moving the row moves the stitch).
  - Real-DB state: T1.4 landed Megaphone as per-episode TOTALS, so `megaphone_episode_daily`
    has 0 rows until Gus's daily export (session task #2) lands. The view is correct for
    whatever daily rows exist: on the real DB it currently emits the Spotify pre-boundary
    backbone only (2,646 rows, 342,111 plays, 2017-01-02→2024-03-31) and correctly excludes
    all 822 post-boundary Spotify rows (184,300 plays — the double-count guard, verified).
    The Megaphone summing path is fully covered by unit tests on synthetic daily rows.
  - Helpers: `lib/metrics/semantics.ts` (unit labels, `migrationBoundaryDate()`,
    `annotationsInRange()`), `lib/metrics/benchmark.ts` (`trailingAverage()` scaffold),
    `lib/metrics/gaps.ts` (`gapsVsZeros()` + `coverageFromSyncRuns()`, 14-day window
    mirroring the puller design), `lib/metrics/dates.ts` (ISO-date utilities).
  - Cross-boundary edit: updated ONE T1.2 test in `tests/db-schema.test.ts` that asserted
    "no views exist yet (arrives with T1.7)" — now asserts the view exists.

- [x] **T1.8 Phase Validation** `[activity: validate]`

  - Run full suite + lint + typecheck. Execute `npm run backfill -- --source=all` twice; assert idempotency. Produce a plain-language CLI summary (`npm run health` first cut) that Gus can read: episode count, match rate, per-source totals, timeline span. **Gus verification step: the summary's numbers match what he knows from the platforms.**

  **Notes (T1.8 completion, 2026-07-02 — Phase-1 drift-remediation amendment):**
  - Idempotency validation was actually executed via `npm run pipeline -- --check-idempotent`
    (canonical migrate→stage→registry→match→parse rebuild, run twice, table counts asserted
    byte-identical) PLUS the backfill-twice check. Full suite green, lint + typecheck clean.
  - GUS SIGN-OFF (2026-07-02): ground-truth verification PASSED. Gus confirmed the episode
    count and both platforms' lifetime totals match the platform dashboards ("almost
    exactly" — the platforms had updated their newest day of data since the pull; variance
    accepted, and the daily trailing-window pull re-covers it automatically). Exact figures:
    git-ignored tests/ground_truth_local.py. Phase 1 gate fully closed. See spec README
    Drift Log row 7 (Updated).

## Requirements traceability (this phase)

| PRD item | Task |
|---|---|
| F1 stitched timeline ACs 1–5 | T1.7 (+T1.4 data) |
| F1 idempotent backfill | T1.3, T1.4, T1.8 |
| F1 Scenario 2 (ambiguous match → review) | T1.6 |
| F3 AC-5 (epoch-zero date artifact) | T1.4 |
| KPI ≥95% auto-match | T1.6 |
| Provenance tracking requirement | T1.3 |
