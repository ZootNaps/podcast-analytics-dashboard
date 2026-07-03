---
title: "Phase 5: Design Integration & Final Validation"
status: in_progress  # claimed 2026-07-03 night by the OAuth/date-matching session (Gus's overnight go, revised scope after Phase 4 found built). Scope: fidelity pass vs references/design-handoff (absorbs T5.1+T5.2 — handoff already in-repo and applied design-first in Phase 4), T5.3 sweep, T5.4 runbook, queued pytest-logs cleanup, morning verification pack. EXCLUDED tonight: T4.6 + T5.5 sign-off (need Gus/CMO).
version: "1.0"
phase: 5
---

# Phase 5: Design Integration & Final Validation

## Phase Context

**GATE**: Read all referenced files before starting this phase.

**Specification References**:
- `[ref: solution/User Interface & UX]` — design-sync handoff, accessibility notes
- `[ref: requirements/Success Metrics]` — KPIs and tracking verification
- `[ref: solution/Acceptance Criteria]` — full EARS sweep
- `[ref: requirements/Feature 7 AC-2]` — implementation matches delivered designs

**Key Decisions**: CON-6 (design arrives via Claude Design; Gus designs both pages).

**Dependencies**: Phase 4 complete. **T5.1 is gated on Gus finishing his Claude Design track (session task #4)** — if design isn't ready, T5.3/T5.4 can run first; T5.1/T5.2 wait.

---

## Tasks

Applies Gus's Claude Design system to the functional dashboard and closes the spec with a full acceptance sweep, regression protection, and an operations runbook.

- [x] **T5.1 Design handoff import (design-sync)** `[activity: frontend-ui]` `[model: opus]` ✅ ABSORBED by Phase 4's design-first build (handoff landed in references/design-handoff/ before Phase 4; pages built from it directly — no separate import step remained).

  1. Prime: Gus's finished Claude Design project (both pages); design-sync tooling
  2. Test: imported components render in Storybook-style harness or directly in pages without console errors
  3. Implement: pull the design system into `components/` via design-sync; map panel components to designed equivalents
  4. Validate: side-by-side vs the Claude Design canvas
  5. Success: implementation matches the delivered designs `[ref: requirements/Feature 7 AC-2]`

- [x] **T5.2 Design application + dataviz standards** `[activity: frontend-ui]` `[model: opus]` ✅ COMPLETE 2026-07-03 night as a FIDELITY PASS (opus, dataviz skill loaded per brief; Fable-validated). Build found remarkably faithful; 5 surgical fixes (visible '(mixed units)' on Total Plays tile, gap separators on both source-mix bars — closes the deuteranopia ΔE 8.0 orange↔red confusion via secondary encoding, banner grammar, /review active-nav). Deviation rulings (Fable): plays-redefinition annotation correctly ABSENT — series uses `starts`, continuous across 2026-06-11, spec's 'annotate OR NORMALIZE' satisfied by normalization (optional info-dot footnote = Gus's call); Spotify caption 'Starts · streams ≥30s' was factually wrong (handoff copy error — starts ≠ streams) → fixed inline by Fable to 'Spotify · play starts'. Gates after fixes: 252 vitest / tsc / build 15 routes / both E2E green. Screenshots in .playwright-mcp/fidelity-0[1-4].png.

  1. Prime: dataviz skill (read BEFORE chart restyling); color-blind-safe palette; annotation legibility
  2. Test: annotations carry text labels (not color alone); gap markers visually distinct from zero in the final theme; unit labels survive the redesign on every tile/tooltip
  3. Implement: restyle both pages + review queue with the design system
  4. Validate: E2E suite still green after restyle (semantics survived the reskin)
  5. Success: PRD data-integrity ACs hold in the final visual design `[ref: requirements/Feature 1 AC-1..3, Feature 3 AC-1]`

- [x] **T5.3 Full test & acceptance sweep** `[activity: validate]` `[parallel: true]` `[model: opus]` ✅ COMPLETE 2026-07-03 night (opus, no eject; Fable independently re-ran `npm run validate` → 6/6 green 58s, and verified live DB untouched — needs_review still exactly 1). Delivered: full EARS+AC evidence table (all PASS except human-gated: F8/T4.6 Tailscale, side-by-side check, freshness-week, sign-off; F10 consumption = DEFERRED Should-Have → Gus keep/drop call); gaps closed with NEW tests (review-queue E2E resolving seeded ambiguous matches end-to-end — the app's only write path; episodes-list E2E w/ real-keystroke search; Spotify connector integration test replaying REAL T3.1 captures field-for-field; F6 AC-2 reach-date assertion); `npm run validate` wired (scripts/validate.mjs, 6 stages, E2E-before-build with warmup — the one 'failure' during development was a cold-compile pipeline timing issue, proven not an app bug, fixed in the pipeline only). Totals now 342 pytest / 253 vitest.

  1. Prime: `[ref: solution/Acceptance Criteria]` — all EARS criteria; `[ref: requirements — every feature's ACs]`
  2. Test: integration tests for every puller (recorded responses); E2E for both pages + review queue; backfill regression (re-run → identical counts); simulated failure drill for each source (AuthExpired path → banner shows suggested action)
  3. Implement: fill any coverage gaps found
  4. Validate: single command (`npm run validate`) runs everything green
  5. Success: every EARS criterion checked off with evidence `[ref: solution/Acceptance Criteria]`

- [x] **T5.4 Runbook & documentation** `[activity: documentation]` `[parallel: true]` `[model: sonnet]` ✅ COMPLETE 2026-07-03 night (sonnet build; Fable fact-checked inline: fix-line behavior vs health.py:342, restore test vs test_backup.py:192, all commands vs package.json, .env key names, backup filename pattern — all verified). `docs/runbook.md`: symptom→action table, health reading guide, both re-capture flows, YouTube re-auth, snapshot restore (honest UNVERIFIED marker: procedure test-validated but never live-rehearsed), reboot recovery (T4.6 part marked pending), credential-leak response per key, command appendix. Two new CLAUDE.md gotchas folded in (no-fix-line-on-staleness; no restore script exists). 3 UNVERIFIED markers kept honest (restore rehearsal; Megaphone token revocation = agency; Megaphone independent device-logout undocumented).

  1. Prime: session-capture flows (T3.1, T3.3); pm2 save rule; backup restore; leak responses from security research
  2. Test: a fresh Claude Code session can execute each runbook procedure from the doc alone (dry-run the words)
  3. Implement: `docs/runbook.md` — plain-language procedures: re-capture Spotify session, re-capture Megaphone session, restore from snapshot, reboot recovery, credential-leak responses; update project CLAUDE.md gotchas with everything learned in implementation
  4. Validate: Gus reads it and understands his three possible manual jobs (two re-logins + "tell Claude")
  5. Success: the tool is operable across future sessions without re-discovery `[ref: requirements/Constraints — maintainer]`

- [ ] **T5.5 Final validation & spec closeout** `[activity: validate]` `[model: sonnet]` *(mechanical KPI/freshness measurement; final judgment = Fable inline + Gus/CMO behavioral sign-off)*

  - Full `npm run validate`; KPI spot-checks recorded (numbers vs platform dashboards for 3 episodes + show totals); freshness ≥95%-green measured over the trailing week; **Gus + CMO sign off on the PRD's behavioral definition of done.** Update spec README to Ready.

## Requirements traceability (this phase)

| PRD item | Task |
|---|---|
| F7 AC-2 design match | T5.1, T5.2 |
| Data-integrity ACs in final theme | T5.2 |
| All EARS criteria | T5.3 |
| Quality KPIs (spot-check, freshness) | T5.5 |
| Maintainability constraint (runbook) | T5.4 |
