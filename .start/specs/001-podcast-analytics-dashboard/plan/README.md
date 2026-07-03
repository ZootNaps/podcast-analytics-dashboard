---
title: "Unified Podcast Analytics Dashboard — The ONE Thing"
status: approved
version: "1.0"
---

# Implementation Plan

## Validation Checklist

### CRITICAL GATES (Must Pass)

- [x] All `[NEEDS CLARIFICATION: ...]` markers have been addressed
- [x] All specification file paths are correct and exist
- [x] Each phase follows TDD: Prime → Test → Implement → Validate
- [x] Every task has verifiable success criteria
- [x] A developer could follow this plan independently

### QUALITY CHECKS (Should Pass)

- [x] Context priming section is complete
- [x] All implementation phases are defined with linked phase files
- [x] Dependencies between phases are clear (no circular dependencies)
- [x] Parallel work is properly tagged with `[parallel: true]`
- [x] Activity hints provided for specialist selection `[activity: type]`
- [x] Every phase references relevant solution.md sections
- [x] Every test references requirements.md acceptance criteria
- [x] Integration & E2E tests defined in final phase
- [x] Project commands match actual project setup (greenfield — commands defined in solution.md §Project Commands, created in T1.1)

---

## Context Priming

*GATE: Read all files in this section before starting any implementation.*

**Specification**:

- `.start/specs/001-podcast-analytics-dashboard/requirements.md` — Product Requirements (Features F1–F10)
- `.start/specs/001-podcast-analytics-dashboard/solution.md` — Solution Design (schema, components, ADRs, gotchas)
- `docs/research/platform-data-access.md` — Validated platform ground truth + sample-data inventory
- `CLAUDE.md` — Critical Technical Gotchas (living list)

**Key Design Decisions**:

- **ADR-1 Local hosting**: everything on Gus's Mac, $0/mo; pulls self-heal via 14-day trailing windows.
- **ADR-2 SQLite (WAL)**: better-sqlite3 + Python sqlite3 on one file; daily `VACUUM INTO` snapshot backups (Time Machine must never back up the live WAL trio).
- **ADR-4 launchd LaunchAgent**: missed-while-asleep jobs run on wake; absolute paths + explicit PATH in plists.
- **ADR-5 Two runtimes**: Python pullers (reuse openpodcast spotify-connector), TypeScript dashboard; SQLite is the contract.
- **ADR-9 Per-platform metric tables**: units can never blend by accident; blending is an explicit, labeled query.

**Implementation Context**:

```bash
# Created in T1.1; authoritative list in solution.md §Project Commands
npm install && uv sync      # install both runtimes
npm test && uv run pytest  # test both sides
npm run lint && uv run ruff check
npm run db:migrate          # apply lib/db/migrations/*.sql
npm run backfill -- --source=all
npm run sync                # run all pullers once (same entry launchd uses)
npm run health              # freshness summary from sync_runs
```

---

## Implementation Phases

Each phase is defined in a separate file. Tasks follow red-green-refactor: **Prime** (understand context), **Test** (red), **Implement** (green), **Validate** (refactor + verify).

**Model routing (added 2026-07-02):** every Phase 2–5 task carries a `[model: sonnet|opus|fable]` tag per `docs/model-routing-rubric.md` (governed by global CLAUDE.md §Sub-Agent Model Discipline). `opus` = Opus 4.8 writes the code, ONE attempt, ejects to the Fable main loop on failure (non-blocking note posted). `sonnet` = non-code/mechanical only. `fable` = main-loop tasks (all four are interactive-with-Gus). Validation is always the Fable main loop checking returned work itself — no spawned reviewer agents.

> **Tracking Principle**: Track logical units that produce verifiable outcomes. The TDD cycle is the method, not separate tracked items.

- [x] [Phase 1: Foundation & Historical Backfill](phase-1.md)
- [x] [Phase 2: Backbone Pullers & Scheduling](phase-2.md) *(complete 2026-07-02 incl. OAuth; time-gated: unattended-nights check July 4)*
- [x] [Phase 3: Session-Based Connectors](phase-3.md) *(complete 2026-07-02; sweep GREEN; time-gated: 3-day all-four-green streak July 4; T3.5 verdict pending Gus review)*
- [ ] [Phase 4: Dashboard](phase-4.md) *(next — phase gate: Gus's go)*
- [ ] [Phase 5: Design Integration & Final Validation](phase-5.md)

**Phase-ordering rationale** (from spec constraints): Phase 1 needs zero new external auth — it proves the hardest domain logic (stitching, matching, idempotency) against real historical files already on disk. Phases 2–3 front-load the two pending validation spikes (YouTube OAuth; Spotify connector + Megaphone export sessions) because their findings de-risk everything downstream; each needs a short hands-on session with Gus. Phase 4 ships a functional dashboard both users can open. Phase 5 is gated on Gus's Claude Design handoff — deliberately last so design timing never blocks data work. Every phase ends with behavior Gus can verify himself.

**External input dependencies** (not tasks, but inputs the plan consumes when they arrive):
- Megaphone daily-downloads export from Gus (session task #2) → ingested by T1.3/T1.4; until it lands, post-migration stitched fidelity is episode-aggregate level. T3.4's automation later backfills daily history itself.
- Claude Design handoff (session task #4) → gates T5.1/T5.2 only.

---

## Plan Verification

| Criterion | Status |
|-----------|--------|
| A developer can follow this plan without additional clarification | ✅ |
| Every task produces a verifiable deliverable | ✅ |
| All requirements.md acceptance criteria map to specific tasks | ✅ (traceability table in each phase file) |
| All solution.md components have implementation tasks | ✅ (Orchestrator T2.5; pullers T2.3/T2.4/T3.2/T3.4; Backfill T1.3–T1.4; Matcher T1.6; Dashboard T4.x; Access T4.6) |
| Dependencies are explicit with no circular references | ✅ |
| Parallel opportunities are marked with `[parallel: true]` | ✅ |
| Each task has specification references `[ref: ...]` | ✅ |
| Project commands in Context Priming are accurate | ✅ (defined by solution.md; created in T1.1) |
| All phase files exist and are linked from this manifest | ✅ |
