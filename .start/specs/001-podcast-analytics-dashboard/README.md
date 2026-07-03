# Specification: 001-podcast-analytics-dashboard

## Status

| Field | Value |
|-------|-------|
| **Created** | 2026-07-01 |
| **Current Phase** | Decomposition |
| **Last Updated** | 2026-07-02 (Phase-1 drift-remediation; see Drift Log) |

## Documents

| Document | Status | Notes |
|----------|--------|-------|
| requirements.md | completed | Approved by Gus 2026-07-01; all 6 clarifications resolved |
| solution.md | completed | Approved 2026-07-01; all 10 ADRs confirmed at the ADR gate |

**Status values**: `pending` | `in_progress` | `completed` | `skipped`

## Decomposition

| Field | Value |
|-------|-------|
| **Tier** | Incremental |
| **Status** | completed — plan drafted (5 phases, 28 tasks), awaiting Gus's plan review gate |

**Tier values**: `Direct` (no artifacts) | `Incremental` (plan/) | `Factory` (manifest.md + units/ + scenarios/) | `None` (not yet chosen)

For Incremental tier, see `plan/README.md`.
For Factory tier, see `manifest.md`, `units/`, `scenarios/`.
For Direct tier, no decomposition artifacts are produced — implement-direct reads requirements.md and solution.md directly.

## Decisions Log

| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-07-01 | Match Flightcast reference screens as the product target | Gus confirmed the four screenshots in references/flightcast-*.png define the desired per-episode analytics view |
| 2026-07-01 | Three data feeds only: Megaphone host downloads, YouTube API, Spotify connector | Flightcast analysis showed Apple engagement is unobtainable industry-wide; Apple consumption appears as host-counted downloads |
| 2026-07-01 | Zero dependencies on the hosting agency | Agency-side changes don't fit the project's timeline or ownership model; forgo S3 Metrics Export; launch curves are day-level (Day 1/2/3, Week 1) instead of hourly |
| 2026-07-01 | One-time historical backfill + stitching into own database | Show history fragmented: Spotify daily series 2017→present, Megaphone downloads from ~April 2024 migration forward |
| 2026-07-01 | Start with Requirements phase, Standard research mode | Recommended defaults chosen on Gus's behalf (he was AFK after directing "start the spec process"); Standard mode conserves usage budget. Requirements review gate with Gus still applies before Solution |
| 2026-07-01 | Research perspectives: Requirements, Technical, Integration, Security (skip Performance, lean UX) | 2-user daily-batch tool has trivial load; UX direction pinned by Flightcast references + parallel Claude Design track |
| 2026-07-01 | Brainstorm step satisfied by prior in-session discovery rather than re-run | Kickoff Q&A, scope decisions, and Flightcast target were established interactively with Gus earlier this session; re-asking would re-litigate settled decisions |
| 2026-07-01 | PRD drafted with 6 explicit clarification markers | All four research reports synthesized; markers kept only where Gus's input materially changes the build (benchmark window, show-level layout, hosting cost, YouTube content mix, pre-2018 history, retention tier) |
| 2026-07-01 | PRD approved by Gus; all 6 clarifications resolved | Hosting = free on Gus's Mac (availability trade-off accepted, pulls self-heal); Gus designs BOTH pages in Claude Design; benchmark = trailing 20 episodes; Shorts excluded from episode metrics; show pre-2018 existed nowhere else (timeline starts 2017-01-02); retention = Should-Have |
| 2026-07-01 | Phase transition: Requirements → Solution | PRD gate passed; solution design begins on the local-Mac architecture variant |
| 2026-07-01 | All 10 ADRs confirmed by Gus (ADR gate) | SDD approved; Mac-usage assumption verified (stays logged in) |
| 2026-07-01 | Decomposition tier: Incremental (override) | Classifier recommended Factory (10 features, 8 components, parallel markers). Overridden to Incremental on Gus's behalf while AFK: Factory's parallel agent fan-out requires his explicit usage-budget approval per his global rules; Incremental preserves per-phase review gates and is upgradeable later |
| 2026-07-01 | Incremental plan drafted: 5 phases, 28 tasks | Phase order forced by dependencies: foundation/backfill (no auth) → backbone pullers + scheduling (YouTube OAuth with Gus) → session connectors (Spotify + Megaphone export, with Gus) → dashboard → design integration. Spikes front-loaded; Claude Design gates only Phase 5 |
| 2026-07-01 | Plan review gate PASSED — Gus approved the 5-phase plan | Approved explicitly at /start:implement kickoff; phase boundaries remain per-phase review gates |
| 2026-07-01 | Implementation mode: Standard + dynamic workflows; ≤4 concurrent premiere-tier agents (standing approval); git integration skipped | Gus's kickoff choices. Budget approval covers the whole run per his sub-agent discipline rules; no commits until he decides otherwise |
| 2026-07-02 | Model policy ("Quarterback"): Fable orchestrates, implements only the hardest tasks (T1.6 matcher, T1.7 stitched view), and runs all reviews; Opus 4.8 implements routine tasks (T1.4, T1.8); Opus work failing review is retried by Fable | Gus's directive at mid-phase check-in after a session-limit interruption — stretch usage budget while keeping top-tier quality where it matters. Applies to Phases 2–5 as well |
| 2026-07-02 | Model policy REFINED (supersedes above): global CLAUDE.md §Sub-Agent Model Discipline rules 1–7 + docs/model-routing-rubric.md. All Phase 2–5 tasks tagged `[model: …]` in plan files: 13 opus (all code), 4 fable (interactive-with-Gus main-loop tasks only), 5 sonnet (mechanical validation sweeps + runbook docs). Zero Fable sub-agents planned. Validation = Fable main loop inline (no spawned reviewers); eject-don't-loop (one Opus attempt → Fable absorbs inline, posts non-blocking note) | Gus updated the global policy 2026-07-02 and asked Fable to pre-assign models for remaining phases before Phase 2 starts. Phase 1's spawned-Fable-reviewer pattern is retired — inline validation avoids the third expensive pass; the eject rule bounds Opus downside |
| 2026-07-02 | ADDITIVITY VERDICT (T3.5): Spotify plays are NOT inside Megaphone downloads — Total Plays may sum them as a labeled mixed-unit composite | Full-span evidence (211,612 paired episode-days, 2024-03-13..2026-06-29): plays>downloads on 4.3% of episode-days (impossible under containment); day-over-day changes correlate −0.30 (a contained component would correlate positively); Megaphone's own export shows STREAMS=0 for all 574 eps while Spotify serves via passthrough (hasPassthroughEnabled=true); ratio ~0.14 with independent drift. Recorded in metric_definitions ('composite'/'total_plays_additivity'); evidence data/analysis/additivity-evidence-2026-07-02.json; analysis re-runnable read-only. Verdict by Fable main loop; presented to Gus for plain-language review (reversible) |
| 2026-07-02 | PHASE 4 GO + design-first build. Gus's design handoff (references/design-handoff/) arrived BEFORE Phase 4, so Phase 4 builds directly against it (tokens/layout/components) instead of the planned unstyled-then-reskin; Phase 5 becomes a design-fidelity + final-validation pass | Gus's standing "continue with the next phase" directive + his three design-review answers (2026-07-02 night): (1) Episodes list = permanent sidebar nav item, chronological all-episodes list page (derived from the design's table style — new task T4.4b); (2) partial-data episodes degrade quietly — absent sources simply don't render; series begin when their data begins; (3) CTR tile = the agreed richer treatment (vs-T20 delta chip + sparkline; docs/design/available-metrics.md). Design also commits two Tier-2 data flips into scope (new task T4.0): Spotify retention storage (+ episode duration) and Spotify followers daily. Review: docs/design/design-review-2026-07-02.md |

## Drift Log

Phase-1 drift detection (2026-07-02): spec-vs-implementation drift findings and their
resolution. Status values: `Updated` (spec/docs/code aligned), `Deferred` (open task),
`Acknowledged` (real-world data dependency, not code drift).

| # | Finding | Status | Resolution |
|---|---------|--------|------------|
| 1 | Re-import produced duplicate/undetected changes (no file change detection) | Updated — fixed in code | migration 004 adds `ingestion_batches.content_hash` (nullable TEXT, SHA-256 of file bytes) for re-import change detection |
| 2 | Real exports are per-episode totals → new aggregate tables not in schema doc | Updated — solution.md amended | `megaphone_episode_total` + `spotify_episode_total` (migration 002) added to §Data Storage Changes with totals-not-daily rationale |
| 3 | Deployment doc pinned Node 24 LTS; implementation validated on Node 22 | Updated — spec amended | §Deployment View now reads "Node 22 LTS or newer (validated on v22.20.0; better-sqlite3 version-agnostic)" |
| 4 | Per-episode `spotifyIdentifier` deliberately unstored, undocumented | Updated — docs annotated | solution.md §Integration Points annotates show-level-only storage; identity is the Matcher's job |
| 5 | Inventory counts off by fenceposts (3467 daily / 597 apple) | Updated | Verified real counts: 3468 daily, 598 apple, 574/574 per-episode; docs/research + plan notes corrected |
| 6 | Canonical rebuild command (`npm run pipeline`) missing from Project Commands | Updated | §Project Commands adds `npm run pipeline (-- --check-idempotent)`; noted it calls the live Megaphone API vs offline `npm run backfill` |
| 7 | T1.8 Gus ground-truth number verification not yet done | Updated — verified by Gus 2026-07-02 | Gus confirmed the episode count and both platforms' lifetime totals match the platform dashboards digit-for-digit (exact figures in the git-ignored tests/ground_truth_local.py; newest-day-of-data variance noted and accepted — the trailing-window pull re-covers it automatically) |
| 8 | Stitched post-migration leg empty (`megaphone_episode_daily` has 0 rows) | Acknowledged — data dependency | Waiting on Gus's daily-granularity Megaphone export (session task #2); not code drift — the view is correct for whatever daily rows exist |

## Context

Phase 0 discovery completed 2026-07-01 with validated ground truth in
`docs/research/platform-data-access.md`: Megaphone API access tested live (episode metadata
only, analytics via dashboard exports), sample CSVs from all platforms inspected, Flightcast
target metrics mapped to sources. Audience: Gus + CMO (producer + executive personas).
Pending spikes that feed solution design: Spotify session-based connector, YouTube OAuth setup.
Visual design arrives via separate Claude Design track using the same reference images.

---
*This file is managed by the specify-meta skill.*
