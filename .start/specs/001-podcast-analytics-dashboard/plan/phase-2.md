---
title: "Phase 2: Backbone Pullers & Scheduling"
status: in_progress
version: "1.0"
phase: 2
---

# Phase 2: Backbone Pullers & Scheduling

## Phase Context

**GATE**: Read all referenced files before starting this phase.

**Specification References**:
- `[ref: solution/Integration Points]` and `[ref: solution/External Interfaces]` — YouTube API contracts
- `[ref: solution/Implementation Examples — trailing-window pull]`
- `[ref: solution/Deployment View]` — LaunchAgent semantics, PATH gotcha, VACUUM INTO backups
- `[ref: requirements/Feature 2]` — refresh + health ACs
- `[ref: requirements/Feature 6]` — engagement source-tagging ACs

**Key Decisions**: ADR-4 (launchd LaunchAgent + trailing window), ADR-7 (YouTube official APIs, OAuth published to Production day one).

**Dependencies**: Phase 1 complete (schema, registry, common helpers). **T2.2 needs Gus at the keyboard (~15 min, one time).**

---

## Tasks

Delivers automated daily data collection from the two robust sources (YouTube APIs + Megaphone REST metadata) under self-healing scheduling with visible health.

- [x] **T2.1 Puller contract (shared core)** `[activity: backend]` `[model: opus]` ✅ Fable-validated inline 2026-07-02 (code read line-by-line; suites re-run independently). Recovery extension: pull_window reaches back to last_success (capped 90d) so >14-day outages leave no permanent hole — an improvement over the spec example, accepted. Known cosmetic edge logged in CLAUDE.md gotchas (coverage credit vs recovery span).

  1. Prime: Read `[ref: solution/Implementation Examples — trailing-window pull]`, `[ref: solution/System-Wide Patterns — error taxonomy]`
  2. Test: window calc (normal, first-run, post-gap); upsert overwrite behavior; sync_runs rows on success/failure with error_type + suggested_action; one source's failure doesn't halt others
  3. Implement: `pullers/common.py` — window calc, upsert helpers, typed errors (AuthExpired/UpstreamChanged/ParseFailure/NetworkTransient), structured JSON logging
  4. Validate: unit suite; simulated failure produces actionable sync_runs row
  5. Success: every puller inherits self-healing + loud failures `[ref: requirements/Feature 2 AC-3,4]`

- [x] **T2.2 YouTube OAuth setup (WITH GUS, one-time)** `[activity: infrastructure]` `[model: fable]` ✅ DONE 2026-07-02 (Gus ran authorize interactively; refresh token in .env; probe returned real channel views — 2,172 for 06-24..06-30). Playlist configured: channel `The1ThingBook` (UCQ8YRjRyvhxooeISpXxGUYg) found via Data API search, ownership PROVEN via Analytics (owned episode video → 516 June views; non-owned control → 0); playlist `PL92ylsJARDQzFYlEOKkoiPE5L6UBT4KQw` "The ONE Thing Podcast" (147 items; separate "Podcast Shorts" playlist exists, confirming curation). REMAINING (time-gated): day-8 token-survival probe ~2026-07-10 (session task #1).

  1. Prime: Read `[ref: solution/ADR-7]`; integration research on publish-to-Production
  2. Test: a scripted probe fetches one real Analytics row using the stored refresh token
  3. Implement: guided walkthrough — Google Cloud project, enable Analytics+Data+Reporting APIs, OAuth consent (scope `yt-analytics.readonly` ONLY, never monetary), **publish app to Production immediately**, authorize channel, persist refresh token to `.env`
  4. Validate: token survives >7 days (calendar check task noted in runbook); probe re-run succeeds
  5. Success: no weekly re-auth `[ref: solution/Risks — OAuth 7-day expiry]`; also resolves session task #3

- [x] **T2.3 YouTube puller** `[activity: backend]` `[model: opus]` ✅ Fable-validated inline 2026-07-02 (suites re-run; real `npm run sync` exercised the no-OAuth failure path: loud AuthExpired + exact fix, run isolated). **LIVE SMOKE PASSED 2026-07-02** (post-OAuth): sync run #11 OK — 59 quota units (≪10k), 25 videos mapped, 1,202 daily rows (2026-04-03..06-30, first-run 90d window), 2,500 retention points, reach job created (0 rows day-one as expected, first CSV ~07-04, session task #2). Analytics field names now LIVE-verified; reach-CSV columns still pending first report. **FINDING RESOLVED same day (Gus chose date-proximity):** YouTube retitles episodes, so exact-title matched only 25/146. Gus approved ±1-day publish-date matching; hypothesis DATA-VALIDATED before build (dry run: 117 unique, 0 ambiguous, 0 collisions, agreed with all 25 title links). Opus built the fallback (match_method 'date_proximity', conf 0.85, title precedence, ambiguity→review queue; 9 new tests), Fable-validated line-by-line, suites green (261 pytest incl. an unrelated staging-test expectation fix for T3.1's spike fixtures / 55 vitest / ruff). LIVE run #12: **142/146 videos linked** (25 title + 117 date, 0 review items, 4 unmatched incl. 1 webinar), retention curves for all 142, 292 quota units. NOTE: daily-metric history starts at first pull (90d recovery cap, per design) — YouTube launch curves only exist for episodes released ≳April 2026; a one-time historical backfill (~150 units) is possible if Gus ever wants it. Reach failures are deliberately non-fatal (log-only, per F6 AC-2) — a persistent reach breakage shows in logs, not the health banner.

  1. Prime: Read `[ref: solution/External Interfaces — YouTube rows]`; retention = exactly one video per query; playlistItems = 1 unit
  2. Test: playlist→episode mapping via youtube_video_id; **Shorts excluded** (playlist membership; duration guard backstop); daily metrics upsert; retention loop writes youtube_retention_curve; reach-report job created once and daily CSVs picked up into youtube_reach_daily
  3. Implement: `pullers/youtube.py`
  4. Validate: live pull for a trailing window; quota usage logged (must be ≪10k units)
  5. Success: Views/engagement/watch-time populated with source tags `[ref: requirements/Feature 6 AC-1]`; impressions/CTR carry their own freshness `[ref: requirements/Feature 6 AC-2]`; Shorts absent `[ref: requirements/Won't Have — clips]`

- [x] **T2.4 Megaphone metadata daily sync** `[activity: backend]` `[parallel: true]` `[model: opus]` ✅ Fable-validated inline 2026-07-02: migrated onto the T2.1 contract (ad-hoc errors/heartbeats deleted), run_sync live-verified via real `npm run sync` (574 rows, success heartbeat). Title-drift updates normalized_title without breaking links; other-platform columns preserved.

  1. Prime: T1.5 module; this task makes it a scheduled, windowed sync (new episodes, metadata drift)
  2. Test: new-episode detection; title change updates normalized_title without breaking existing links
  3. Implement: orchestrator-callable entry in `pullers/megaphone_api.py`
  4. Validate: run against live API; sync_runs row written
  5. Success: registry stays current daily `[ref: solution/Building Block View]`

- [x] **T2.5 Sync Orchestrator + notifications** `[activity: backend]` `[model: opus]` ✅ Fable-validated inline 2026-07-02: code read in full; real end-to-end `npm run sync` on the live DB → megaphone_api OK (574 rows), youtube failed-loudly-isolated, megaphone_export/spotify cleanly SKIPPED (no false alarms), overall PARTIAL, notification fired. Kill-switch (F2 AC-3) demonstrated on the real system, not just in tests. Registry design: creating pullers/spotify.py or pullers/megaphone_export.py in Phase 3 auto-activates the source.

  1. Prime: Read `[ref: solution/Runtime View — Primary Flow]`
  2. Test: sources run in order; failure isolation (status=partial); macOS notification fires on failure (osascript)
  3. Implement: `pullers/orchestrator.py`; `npm run sync` entry
  4. Validate: kill-switch test — one puller raising AuthExpired doesn't stop the rest
  5. Success: PRD F2 flow demonstrable end-to-end `[ref: requirements/Feature 2]`

- [x] **T2.6 launchd LaunchAgent + backup step** `[activity: infrastructure]` `[model: opus]`

  **Notes (T2.6 completion, 2026-07-02):** Complete after one EJECT (working as designed).
  Opus built+tested all deliverables but hit macOS TCC — launchd cannot execute jobs under
  ~/Documents (EPERM; evidence preserved in logs). Ejected honestly; Gus chose the
  recommended fix: **repo moved to `/Users/gusjoseph/Developer/podcast-dashboard`**. Fable
  absorbed the remainder inline, catching+fixing a second trap (install.sh used logical
  `pwd`, which followed the temporary ~/Documents symlink and re-baked the protected path
  into the plist — now `pwd -P`). PROOF: `launchctl kickstart` ran the full job from real
  launchd context — sync PARTIAL-as-expected (megaphone_api 574 rows OK; youtube
  failed-loud pre-OAuth), backup idempotent, exit 0. Schedule daily 06:00, runs-on-wake;
  Time Machine exclusions applied to the live WAL trio; snapshots in data/backups/ (keep
  30). REMAINING (time-gated): two consecutive unattended nights → check on 2026-07-04.

  1. Prime: Read `[ref: solution/Deployment View — Scheduling, Database runtime]`; the in-session PATH bug
  2. Test: plist validates (`plutil -lint`); job runs from launchd context (not just Terminal); sleep-through-schedule → runs on wake (manual verification note); `VACUUM INTO` snapshot created post-sync; snapshot restore opens clean
  3. Implement: `launchd/com.gus.podcast-sync.plist` (absolute paths, explicit PATH, StartCalendarInterval), install script, backup rotation (keep 30)
  4. Validate: two consecutive days of unattended runs recorded in sync_runs
  5. Success: wake-after-sleep behavior confirmed `[ref: solution/ADR-4]`; backups exist and restore `[ref: solution/ADR-2]`

- [x] **T2.7 Phase Validation** `[activity: validate]` `[model: sonnet]` *(mechanical suite/lint sweep + summary; Fable main loop makes the correctness call inline; any fix that touches code goes to opus/eject)*

  - Full suite + lint. **Gus verification step: after two nights of doing nothing, `npm run health` shows Megaphone-metadata and YouTube green with fresh timestamps — the system updated itself.**

  **Notes (T2.7 mechanical sweep, 2026-07-02):** Sonnet sweep ALL GREEN — 13 checks (both
  suites, both linters, tsc, prod build, health, backup --verify, plist lint, launchd state,
  sync_runs sanity, stale-path grep, launchd log statuses). Three anomalies triaged by Fable:
  (1) launchd source templates still carried the old ~/Documents path — cosmetic (install.sh's
  rewrite handles moves; Sonnet's "would reinstall stale path" claim was WRONG, verified) but
  cleaned anyway: templates + BAKED_ROOT now bake the ~/Developer path; (2) stale health footer
  ("arrive in Phase 2") corrected to Phase 3; (3) stray ~/package-lock.json (outside repo,
  Sept 2025) causes a cosmetic Next.js workspace-root build warning — flagged to Gus, his file,
  his call. Suites re-verified green after fixes (225 pytest / 55 vitest). REMAINING for full
  phase close: Gus's two-unattended-nights check (~2026-07-04, task #23) + OAuth-gated items
  (T2.2/T2.3 live smoke).

## Requirements traceability (this phase)

| PRD item | Task |
|---|---|
| F2 AC-1..4 (refresh, freshness, loud failures, gaps) | T2.1, T2.5, T2.6 |
| F6 AC-1,2 (engagement tags, reach lag) | T2.3 |
| Won't Have: Shorts excluded | T2.3 |
| SDD EARS: run-on-wake self-healing | T2.1, T2.6 |
