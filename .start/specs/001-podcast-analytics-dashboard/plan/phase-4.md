---
title: "Phase 4: Dashboard"
status: in_progress  # opened 2026-07-02 night (Gus's standing continue directive + design-review answers); design-first build against references/design-handoff/ (decisions log 2026-07-02); scope adds: T4.0 data flips (DONE) + T4.4b episodes list
version: "1.0"
phase: 4
---

# Phase 4: Dashboard

## Phase Context

**GATE**: Read all referenced files before starting this phase.

**Specification References**:
- `[ref: solution/Internal API Changes]` — the four route contracts
- `[ref: solution/User Interface & UX]` — information architecture, gap-vs-zero rendering, annotations
- `[ref: requirements/Features 3–8, 10]` — every panel's ACs
- `[ref: solution/Deployment View — App persistence, Remote access]`

**Key Decisions**: ADR-3 (Next.js self-hosted under PM2), ADR-8 (Tailscale serve, tailnet-only).

**Dependencies**: Phases 1–3 (data present). Functional UI only — visual design lands in Phase 5, so build clean but unstyled/lightly-styled components that the design system can re-skin. **T4.6 needs Gus + the CMO briefly (Tailscale install).**

---

## Tasks

Delivers a working dashboard both users can open from anywhere on the tailnet, rendering every PRD panel with correct semantics. **Amendment 2026-07-02:** the design handoff landed BEFORE this phase (references/design-handoff/), so Phase 4 builds design-first (tokens/layout per handoff); Phase 5 shrinks to a fidelity + final-validation pass. Scope adds per the design review (decisions log): **T4.0 Spotify data flips** and **T4.4b Episodes list page**.

**T4.0 Spotify data flips ✅ COMPLETE 2026-07-03** (opus, no eject; Fable-validated; migration 005 applied to live DB, counts untouched): `spotify_retention` (one row/episode — ALL 572 mapped episodes filled by backfill, 0 failures; raw per-second curves + percentiles + medianCompletion), `spotify_followers_daily` (history measured back to first followers 2018-01-22; 3,469 rows; 19,408 current), `episodes.duration_s` (all 574 filled via megaphone_api registry sync; unit=seconds CONFIRMED live — cross-checked against Spotify's duration within ±1s). Both new collectors run inside the nightly spotify sync (live run #16 green: 15 show + 14 followers + 105 episode + 7 retention rows). T3.1 freshest-day convergence watch CLOSED (07-01 settled at 160 vs CSV's mid-day 157 — lag theory verified).

- [x] **T4.1 Read layer & named queries** `[activity: backend]` `[model: opus]` *(checkboxes T4.1–T4.5 ticked 2026-07-03 by the OAuth/date-matching session to match reality: built overnight 07-02→03 by the parallel session, evidenced by T4.7's 12/12 mechanical sweep + artifacts on disk)* *(subtle timeframe semantics — Fable's inline validation traces publish-anchored vs window-relative math before sign-off)*

  1. Prime: Read `[ref: solution/Internal API Changes]` response shapes; stitched view from T1.7
  2. Test: episode metrics bundle honors window param while publish-anchored values stay fixed; trailing-20 benchmark math (window labeled); availability map distinguishes not-on-platform vs no-data; health query maps freshness thresholds (48h/72h)
  3. Implement: `lib/db/queries/*` returning exactly the API shapes
  4. Validate: query unit tests against a seeded fixture DB
  5. Success: timeframe-selector semantics correct `[ref: requirements/Feature 3 AC-2, Feature 4 AC-2]`; benchmark window labeled `[ref: requirements/Feature 5]`

- [x] **T4.2 API route handlers** `[activity: backend-api]` `[model: opus]`

  1. Prime: `[ref: solution/Internal API Changes]`
  2. Test: contract tests for /api/show/timeline, /api/episodes/{id}/metrics, /api/health, /api/review/{linkId}; plain-language 400s
  3. Implement: Next.js route handlers over T4.1 queries (app read-only except review actions)
  4. Validate: integration tests with the fixture DB
  5. Success: every response field the UI needs exists and is typed `[ref: solution/MECE Interfaces]`

- [x] **T4.3 Show-level overview page (functional)** `[activity: frontend-ui]` `[parallel: true]` `[model: opus]`

  1. Prime: Read `[ref: requirements/Feature 7]` minimum content set; dataviz skill guidance at implementation
  2. Test: stitched timeline renders with source-distinct segments + migration and plays-definition annotations; gaps ≠ zeros visually; KPIs, platform mix, recent episodes render; health banner persistent
  3. Implement: `app/page.tsx` + chart components (Recharts)
  4. Validate: E2E (Playwright) on seeded data crossing both annotation boundaries
  5. Success: F1 ACs visible in a browser `[ref: requirements/Feature 1, Feature 7 AC-1]`

- [x] **T4.4 Episode analytics page (functional)** `[activity: frontend-ui]` `[parallel: true]` `[model: opus]`

  1. Prime: The four Flightcast reference panels `[ref: references/flightcast-*.png]` for content; `[ref: requirements/Features 3,4,5,6,10]`
  2. Test: labeled tiles (never unlabeled blended units); Total Plays formula per T3.5 verdict; metric chips toggle series; launch panel publish-anchored with pre-migration message; distribution vs trailing-20 with deltas; engagement source tags + reach freshness; consumption panel labeled "share of total hours"; retention panel per F9 resolution (YouTube-only fallback OK); "Not available on this platform" states
  3. Implement: `app/episodes/[id]/page.tsx` + panel components
  4. Validate: E2E across edge-case episodes (pre-migration, YouTube-missing, unknown-date)
  5. Success: every Flightcast-reference panel functional `[ref: requirements/Features 3–6, 10]`

- [x] **T4.5 Match review queue page** `[activity: frontend-ui]` `[parallel: true]` `[model: opus]`

  1. Prime: `[ref: solution/Internal API Changes — review actions]`; T1.6 queue data
  2. Test: queue lists needs_review links with candidates; confirm/reject updates links and unblocks blends
  3. Implement: `app/review/page.tsx`
  4. Validate: E2E: resolve a seeded ambiguous match end-to-end
  5. Success: no silent mis-joins, human path exists `[ref: requirements/Feature 1 — Scenario 2]`

- [ ] **T4.6 Serve it: PM2 + Tailscale (WITH GUS + CMO, one-time)** `[activity: infrastructure]` `[model: fable]` *(main loop — interactive with Gus + CMO onboarding)*

  1. Prime: Read `[ref: solution/Deployment View — App persistence, Remote access]`; `pm2 save` rule
  2. Test: production build under PM2 survives reboot (launchd startup hook); `tailscale serve --bg` persists; HTTPS tailnet URL loads from a second device
  3. Implement: PM2 ecosystem file, `pm2 startup launchd` + `pm2 save`, serve config; CMO onboarding (install Tailscale, join tailnet, bookmark URL)
  4. Validate: reboot drill — dashboard reachable again without manual steps
  5. Success: CMO opens the dashboard from her own device `[ref: requirements/Feature 8]`

- [~] **T4.7 Phase Validation** `[activity: validate]` `[model: sonnet]` *(mechanical suite/E2E sweep; Fable correctness call inline; Gus does the side-by-side platform check)*

  **Mechanical sweep ✅ PASSED 2026-07-03 ~04:00 (12/12 checks):** 252 vitest / 338 pytest /
  tsc / lint (known handoff-file findings only) / build (all 15 routes) / ruff / both E2E
  (6 screenshots) / live-server sweep incl. 404+400 paths / **API↔SQL cross-consistency
  digit-exact (downloads 7d: 9,048 = 9,048)** / sync_runs all-four-green / config verified.
  Fable rulings on the 2 anomalies: stray 0-byte data/db/podcast.db DELETED (verified empty,
  unreferenced); pytest logs/-spray wart confirmed worsening (~374 stray sync-*.jsonl) →
  QUEUED as a Phase 5 cleanup item (tests should route JsonlLogger to tmp dirs).

  - REMAINING: T4.6 serve step, then **Gus verification (the PRD's definition of done): open a
    known episode side-by-side with the platform dashboards and confirm the numbers match;
    CMO independently opens the show overview and reads the trend without explanation.**

## Requirements traceability (this phase)

| PRD item | Task |
|---|---|
| F3 tiles/trends/timeframe semantics | T4.1, T4.4 |
| F4 launch panel | T4.1, T4.4 |
| F5 distribution + trailing-20 | T4.1, T4.4 |
| F6 engagement tags + reach lag display | T4.4 |
| F7 show overview | T4.3 |
| F8 two-person access | T4.6 |
| F10 consumption panel | T4.4 |
| F2 health banner display | T4.3 (banner shared) |
| F9 retention panel (as resolved) | T4.4 |
