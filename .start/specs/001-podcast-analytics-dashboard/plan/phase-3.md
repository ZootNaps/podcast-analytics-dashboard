---
title: "Phase 3: Session-Based Connectors"
status: completed  # all 6 tasks done + mechanical sweep GREEN 2026-07-02; Gus's three-consecutive-days verification is time-gated → task #23 (July 4); T3.5 verdict presented for his plain-language review (reversible)
version: "1.0"
phase: 3
---

# Phase 3: Session-Based Connectors

## Phase Context

**GATE**: Read all referenced files before starting this phase.

**Specification References**:
- `[ref: solution/External Interfaces — Spotify connector, Megaphone Dashboard rows]`
- `[ref: solution/Implementation Gotchas]` — 29-day impressions constraint, session-lifetime UNVERIFIED, login-redirect loud failure, headless-under-launchd note
- `[ref: requirements/Feature 9]` — retention contingency
- `[ref: requirements/Assumptions — additivity validation]`

**Key Decisions**: ADR-5 (reuse openpodcast connector), ADR-6 (Playwright Megaphone export).

**Dependencies**: Phase 2 (puller contract, orchestrator, scheduling). **T3.1 and T3.3 each need Gus once (log in; ~10 min each).** These two tracks are independent of each other.

---

## Tasks

Delivers the two fragile-by-design feeds — Spotify (session-cookie connector) and Megaphone downloads (browser-automated CSV export) — completing all four data sources, plus the double-count validation that gates the Total Plays tile.

**T3.0 prep complete (2026-07-02, opus build + Fable line-by-line validation, no eject):**
Session tooling built ahead of Gus's logins so T3.1/T3.3 are ~10-min drive-bys. Delivered:
`scripts/capture_sessions.py` (`--spotify`/`--megaphone`, each with `--verify`; cookies →
`.env` `SPOTIFY_SP_DC`/`SPOTIFY_SP_KEY` chmod 600; Megaphone storageState →
`data/sessions/` + path in `.env`; every Megaphone verify appends to
`logs/megaphone-session-checks.jsonl` = the empirical session-lifetime measurement),
`scripts/spotify_spike.py` (12 read-only calls, fixture written the moment each call
returns, `CredentialsExpired` aborts, impressions window exactly 29 days, run-header-first
JSONL log, $0 cost — API is free), deps `playwright==1.61.0` + `spotifyconnector==0.8.3`
(chromium installed, headless launch verified), npm aliases `capture:spotify` /
`capture:megaphone` / `spike:spotify`, +23 offline tests (248 pytest / 55 vitest / ruff all
green, re-run independently). Pre-spike library research (API surface verified from library
source; two method-name corrections vs the guess-list in T3.1 step 2 — `episodes()` is the
episode lister (a generator); `catalog()` lists shows) is banked in
`docs/research/spotify-connector-findings.md` §1; §2 lists exactly what the live spike must
answer. Orchestrator untouched: `pullers/spotify.py`/`pullers/megaphone_export.py`
deliberately NOT created (find_spec both None — nightly sync still skips them cleanly).
**Session-time watch-item (T3.3):** login-completion is detected as "URL left
`/users/sign_in`" — if cms.megaphone.fm ever stops bouncing anonymous visitors to sign-in,
capture would finish instantly with a junk session; the mandatory `--verify` right after
capture catches this with Gus present.

- [x] **T3.1 Spotify session capture + connector spike (WITH GUS, one-time)** `[activity: integration]` `[parallel: true]` `[model: fable]` *(main loop — interactive login with Gus; spike judgment on connector viability/retention stays premiere)* ✅ **COMPLETE 2026-07-02.** Session captured (cookie clock starts 2026-07-02); first run 404'd → real base URL sniffed from live dashboard traffic (`…/podcasters/v0`; README's v0123 is a placeholder) → re-run 12/12 calls OK. **Connector viability CONFIRMED. Feature 9 retention = IN** (per-second listen curve + percentiles + medianCompletion). History reaches 2018+ daily via API (per-episode backfill possible). CSV cross-check PASSED with discovery: CSV/DB "plays" ≡ API `starts` (NOT `streams`); freshest-day lag noted (07-01 convergence check attached to T3.2 first runs). Full results: docs/research/spotify-connector-findings.md §3; landmines added to CLAUDE.md gotchas. Resolves session task #6.

  1. Prime: Read integration research on sp_dc/sp_key mechanics and `CredentialsExpired`
  2. Test: spike calls against the live account — `catalog()`, `metadata()`, `streams()`, `aggregate()`, `performance()`; capture actual JSON shapes to fixtures; determine whether `performance()` carries the retention curve
  3. Implement: `scripts/capture_sessions.py --spotify` guided flow (Gus logs in; cookies extracted; stored git-ignored, chmod 600); spike findings written to `docs/research/spotify-connector-findings.md`
  4. Validate: automated fetch matches the manual CSV numbers for a known episode/date range
  5. Success: connector viability CONFIRMED or fallback documented; retention Feature 9 resolved to in/out `[ref: requirements/Feature 9 AC-2]`; resolves session task #6

- [x] **T3.2 Spotify puller** `[activity: backend]` `[parallel: true]` `[model: opus]` ✅ **COMPLETE 2026-07-02** (opus build, one attempt, no eject; Fable line-by-line validation + independent suite re-run 288 pytest / 55 vitest / ruff green; db.upsert partial-column semantics verified so backfill never nulls nightly listeners; audience ≡ connector listeners verified 14/14 vs CSV era). **LIVE SMOKE PASSED (sync run #13, success, 728 rows):** ID-mapping filled ALL 573 links in one pass (0 unmatched; 1 needs_review = the known Atomic Habits duplicate); first-run 90d window → 91 show-daily + 637 episode-daily rows (7 recent episodes, 0 failures); AuthExpired path carries `npm run capture:spotify`. Nightly auto-active in the orchestrator from tonight. One-time historical backfill (`npm run backfill:spotify`, resumable, $0) COMPLETE same evening: 565 backfilled + 7 skipped (nightly-covered), 0 failed, **1,098,385 episode-day rows → spotify_episode_daily now spans 2017-01-02→2026-07-02 across all 572 mapped episodes**. Multi-year single-call ranges verified working (~9-year spans returned complete series). Per-episode daily history exists for the ENTIRE show life — exceeds the plan's assumption (show-level-only pre-migration). Convergence watch (T3.1 §3.4): 07-01 still starts=49 at 20:37Z; check after tonight's sync. Deviations accepted: test_orchestrator example swapped to megaphone_export; `backfill:spotify` npm alias added.

  1. Prime: T3.1 fixtures; `[ref: solution/Implementation Gotchas — 29-day impressions rule]`
  2. Test: daily windowed pulls upsert spotify_episode_daily via Matcher links; historical per-episode backfill via connector where its history reaches; `CredentialsExpired` → AuthExpired sync_runs row with re-capture instructions
  3. Implement: `pullers/spotify.py` wrapping the library; registered in orchestrator
  4. Validate: three consecutive scheduled runs green
  5. Success: Streams/listeners flowing with correct episode joins `[ref: requirements/Feature 3]`; loud, specific expiry failure `[ref: requirements/Feature 2 AC-3]`

- [x] **T3.3 Megaphone dashboard session capture (WITH GUS, one-time)** `[activity: integration]` `[parallel: true]` `[model: fable]` ✅ COMPLETE 2026-07-02 (handled in Gus's parallel session): login via SPOTIFY SSO captured; --verify green headless. Two capture-script fixes landed with it (time.sleep freezes page.url under the sync API; SSO means "left /users/sign_in" ≠ logged in → is_megaphone_logged_in()); both now CLAUDE.md gotchas. Session-lifetime measurement running via logs/megaphone-session-checks.jsonl.

  1. Prime: Read `[ref: solution/Implementation Gotchas — session lifetime UNVERIFIED]`; 2FA status unknown
  2. Test: storageState saved after login; validity re-tested across several days (empirical lifetime measurement begins)
  3. Implement: `scripts/capture_sessions.py --megaphone` (headed Playwright, Gus logs in — including 2FA if enabled — state persisted)
  4. Validate: headless context reuses the session and reaches Report Builder
  5. Success: session mechanics documented (lifetime, 2FA yes/no) in the spec's gotchas

- [x] **T3.4 Megaphone export automation** `[activity: integration]` `[model: opus]` ✅ **COMPLETE 2026-07-02** (opus build, no eject; Fable line-by-line validation + independent suites; builder's reconciliation vs manual export: 574/574 episodes present, 92.7% digit-exact, +0.005% total — snapshot-timing explained). Report Builder flow scouted+documented in-module (selectors centralized; re-scout method noted). ONE inline Fable fix during my live validation (working as designed): December-2024 backfill chunk reproducibly exceeded the 60s download timeout (holiday-peak CSV slow to generate server-side) → download timeout parametrized (backfill 180s, nightly 60s), raw Playwright timeout wrapped in typed UpstreamChanged, 3s politeness pause between chunks. Sequencing note honored: backfill BEFORE first nightly (resume logic skips months containing rows). RESULTS: backfill 29 chunks (20+9 across the timeout interruption), 212,817 daily rows, ALL 574 episodes, 2024-03-13→2026-07-01, 0 unmatched; first real nightly sync run #14 success (22,334 rows); **all four sources green in health; stitched timeline now CONTINUOUS 2017-01-01→2026-07-02 (3,454 days)**. Task #2 (manual export) closed as redundant.

  1. Prime: Read `[ref: solution/ADR-6]`; Report Builder flow; login-redirect detection requirement
  2. Test: scripted export of a daily-granularity downloads report → staging → typed upsert; redirect to /users/sign_in → loud AuthExpired (never an empty CSV); historical daily backfill (max range) run once
  3. Implement: `pullers/megaphone_export.py` (headless Playwright under LaunchAgent context)
  4. Validate: exported numbers reconcile with the manual "Custom report" CSV for overlapping ranges
  5. Success: downloads backbone automated daily `[ref: requirements/Feature 1, Feature 4]`; launch-curve daily data present for post-migration episodes

- [x] **T3.5 Additivity validation (Total Plays gate)** `[activity: validate]` `[model: opus]` ✅ **COMPLETE 2026-07-02** (opus analysis script, no eject, numbers-only by construction — a test enforces no verdict language; Fable-validated core logic + 20 offline directional tests). Full-span run (211,612 paired episode-days): **VERDICT (Fable) = ADDITIVE — Spotify plays are NOT inside Megaphone downloads.** Four convergent lines: 4.3% of episode-days have plays>downloads (impossible under containment); day-over-day delta correlation −0.30 (a component would correlate +); Megaphone's own export STREAMS=0 for all 574 eps + Spotify passthrough serving; ratio ~0.14 with independent drift. Recorded in metric_definitions ('composite'/'total_plays_additivity') + spec Decisions Log. Total Plays tile = labeled mixed-unit sum (downloads + plays + views) per ADR-9. Presented to Gus for plain-language review (reversible).

  1. Prime: Read `[ref: requirements/Assumptions — additivity]`; STREAMS=0 evidence
  2. Test: for N overlapping recent days, compare Megaphone daily downloads vs Spotify daily plays movement for the same episodes; statistical sanity check that Spotify consumption is NOT inside Megaphone counts
  3. Implement: analysis script + written verdict appended to `metric_definitions` notes and the spec decision log
  4. Validate: verdict reviewed with Gus in plain language
  5. Success: Total Plays tile formula decided on evidence (sum incl. Spotify vs Downloads+Views only) `[ref: requirements/Risks — double-counting]`

- [x] **T3.6 Phase Validation** `[activity: validate]` `[model: sonnet]` *(mechanical sweep; Fable correctness call inline)* ✅ **SWEEP COMPLETE 2026-07-02 night** — 13 checks: 12 PASS (327 pytest / 55 vitest / ruff / tsc / prod build / health all-four-green / backup verify / plist lint / launchd loaded exit-0 / data volumes exact / grep sweep clean / orchestrator all four resolve). Fable triage of the flagged items: (a) sync_runs 'failed' youtube row 16:59Z = pre-OAuth loud-failure artifact from earlier today, superseded by two green youtube runs — historical, not live; (b) youtube_reach_daily=0 = known async Reporting-API lag, first CSV ~07-04 (task #23); (c) stale "arrive in Phase 3" health footer (pullers/health.py:345) — FIXED inline by Fable same night, suite re-verified 327 green; (d) 254 stray pytest sync-*.jsonl in logs/ — pre-existing test-hygiene wart, deferred to Phase 4 as cleanup item. **VERDICT: Phase 3 mechanically GREEN.**

  - **Gus verification step (time-gated, folded into task #23 / July 4): `npm run health` shows ALL FOUR sources green for three consecutive days; a spot-check episode's streams/downloads match the platform dashboards.**

## Requirements traceability (this phase)

| PRD item | Task |
|---|---|
| F3 Streams tile data | T3.2 |
| F1/F4 daily downloads (launch curves) | T3.4 |
| F9 retention feasibility resolution | T3.1 |
| Additivity assumption → Total Plays decision | T3.5 |
| F2 loud AuthExpired failures | T3.2, T3.4 |
