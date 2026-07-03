---
title: "Unified Podcast Analytics Dashboard — The ONE Thing"
status: approved
version: "1.0"
---

# Product Requirements Document

## Validation Checklist

### CRITICAL GATES (Must Pass)

- [x] All required sections are complete
- [x] No [NEEDS CLARIFICATION] markers remain (all 6 resolved by Gus, 2026-07-01)
- [x] Problem statement is specific and measurable
- [x] Every feature has testable acceptance criteria (Gherkin format)
- [x] No contradictions between sections

### QUALITY CHECKS (Should Pass)

- [x] Problem is validated by evidence (not assumptions)
- [x] Context → Problem → Solution flow makes sense
- [x] Every persona has at least one user journey
- [x] All MoSCoW categories addressed (Must/Should/Could/Won't)
- [x] Every metric has corresponding tracking events
- [x] No technical implementation details included
- [x] A new team member could understand this PRD
- [x] **MECE: Personas** — each persona is distinct, all user types represented
- [x] **MECE: Journeys** — each journey is a unique path, all paths covered
- [x] **MECE: Features** — no overlapping user stories, no capability gaps
- [x] **MECE: Acceptance Criteria** — each criterion tests a unique condition, all paths covered

---

## Product Overview

### Vision
Every performance signal for The ONE Thing podcast — downloads, video views, streams, and
engagement — lives in one trustworthy, always-current dashboard that Gus and his CMO open
instead of logging into four platforms.

### Problem Statement
Understanding the show's performance today requires visiting four separate dashboards
(Megaphone, Spotify for Creators, Apple Podcasts Connect, YouTube Studio), each with
different metrics, definitions, and time ranges. Worse, the show's download history is
fragmented by an April 2024 hosting migration: Megaphone (the current host) knows nothing
before ~March 2024, while the show's earlier history — roughly half a million Spotify
plays back to 2018 — lives only in Spotify for Creators. Any answer to "how is the show really doing
over time?" currently requires manual CSV exports, spreadsheet stitching, and re-explaining
the migration gap to every viewer. Consequences: hours of manual work per review cycle,
growth trends that understate the show's history by half a million plays if read from any
single platform, and executive decisions made on partial data.

### Value Proposition
Unlike any single platform dashboard, this tool (a) shows the show's *entire* history as
one continuous, honestly-annotated timeline across the hosting migration, (b) combines
host-side downloads with YouTube and Spotify engagement in one per-episode view modeled on
the best-in-class Flightcast layout, and (c) refreshes itself daily with visible data-health
indicators — no manual exports, no second-guessing whether a number is stale or mislabeled.

## User Personas

### Primary Persona: The Producer/Operator (Gus)
- **Demographics:** 25–40, podcast producer and business operator managing multiple shows; non-coder ("agentic engineer") comfortable with dashboards but not code or SQL.
- **Goals:** Decide what to do differently on the next episode — topic, guest, format, promotion timing, platform push — based on how each episode actually performed. Judge launch effectiveness within the first week.
- **Pain Points:** Per-episode truth is scattered across four logins; launch performance is invisible without manual number-gathering; platform metrics use conflicting definitions ("plays" means three different things); no way to compare an episode against the show's own baseline.

### Secondary Personas

**The Executive (CMO)**
- **Demographics:** 30–50, marketing executive; reviews performance weekly/monthly; will not log into hosting platforms or wrangle CSVs.
- **Goals:** Answer "is the show growing, and where?" in under a minute; see aggregate KPIs and platform mix shift over the show's life; trust the numbers without caveats being verbally re-explained.
- **Pain Points:** Any trend view today either omits pre-2024 history or requires a manual explanation of the migration gap; no single link to check the show's trajectory.

### MECE Check: Personas
- [x] Each persona has distinct goals and pain points (episode-level content decisions vs show-level growth assessment)
- [x] All user types represented (exactly two users exist; no admin/ops persona needed — the tool is maintained by Claude Code on Gus's behalf)

## User Journey Maps

### Primary User Journey: Weekly episode review (Producer)
1. **Awareness:** A new episode published Monday; by mid-week Gus wants to know how launch went.
2. **Consideration:** Today he'd open 3–4 platform dashboards and eyeball numbers; with this tool he opens one URL.
3. **Adoption:** The dashboard's episode page shows everything the platforms show, plus launch pacing and platform mix the platforms can't show.
4. **Usage:** Gus opens the episode view → scans the stat tiles (listens/views/streams, unique listeners, completion) → checks the launch performance panel (Day 1/2/3, Week 1) → compares platform distribution against the show average → skims engagement (likes, comments, new subscribers) → decides on promotion or format adjustments.
5. **Retention:** Every episode review takes minutes instead of an hour of tab-hopping; the numbers match what the platforms themselves report.

### Secondary User Journeys

**Monthly growth review (CMO)**
1. **Awareness:** Month-end leadership check-in requires a growth narrative.
2. **Consideration:** Previously asked Gus to assemble numbers manually.
3. **Adoption:** Opens the shared dashboard link, lands on the show-level overview.
4. **Usage:** Reviews the continuous downloads timeline (migration annotated, not hidden) → checks aggregate KPIs and platform mix trend → optionally clicks into a standout episode.
5. **Retention:** One trustworthy link answers the growth question without meetings.

**Data-health recovery (Producer, error path)**
1. **Awareness:** The dashboard's health banner shows "Spotify: last updated 4 days ago" in red, or a failure notification arrives.
2. **Consideration:** Is this a platform outage, an expired session, or a broken connector?
3. **Adoption/Usage:** The health panel states the specific failure and the suggested action (e.g., "Spotify session expired — re-authenticate"); Gus either performs the one-step re-auth himself or hands the logged error to Claude Code for a fix.
4. **Retention:** Failures are loud, specific, and recoverable in minutes; stale data is never silently presented as current.

### MECE Check: Journeys
- [x] Each journey is a distinct path (episode-level review, show-level review, failure recovery)
- [x] Primary, secondary, and error/recovery paths mapped
- [x] Every persona has at least one journey

## Feature Requirements

### Must Have Features

#### Feature 1: Unified historical backfill and continuous timeline
- **User Story:** As the CMO, I want one unbroken downloads-over-time view spanning the show's whole life (2017 → today) so that growth reviews don't require explaining a hosting migration.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given the historical Spotify export (2017→present) and Megaphone data (April 2024→present) are both loaded, When the show-level timeline renders, Then it displays a single continuous series with the pre-migration segment sourced from Spotify plays and the post-migration segment from Megaphone downloads, each visually distinguished and labeled with its source and unit.
  - [ ] Given a chart crosses the April 2024 migration boundary, When it renders, Then a visible annotation marks the migration date and explains the source/unit change.
  - [ ] Given a chart crosses 2026-06-11, When it includes any Spotify plays series, Then a visible annotation marks Spotify's plays-definition change (≥30s threshold).
  - [ ] Given the backfill has already run once, When it is re-run with the same source files, Then no duplicate rows or double-counted totals result (idempotent re-import).
  - [ ] Given pre-migration data exists only at show level (Spotify export has no per-episode daily granularity pre-migration), When a user views a pre-2024 episode, Then per-episode daily history is shown as "not available for this period," not as zeros.

#### Feature 2: Automated daily refresh with visible data health
- **User Story:** As either user, I want the dashboard to update itself daily and tell me plainly how fresh each feed is so that I never present stale numbers as current.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given the daily refresh succeeded for a feed, When any page renders, Then a health indicator shows that feed's last-updated time in green.
  - [ ] Given a feed's last successful refresh is older than 48 hours, When any page renders, Then that feed's indicator turns amber (72h+ → red) with the specific failure reason and a suggested action in plain language.
  - [ ] Given a connector fails (e.g., Spotify session expired), When the failure occurs, Then the system records a specific, actionable error (never silently retries into staleness) and the affected metrics visibly show their true last-updated date.
  - [ ] Given a day has no data because a connector was broken, When charts render that day, Then it appears as a gap/no-data marker — never as a zero.

#### Feature 3: Episode analytics view (stat tiles + daily trends)
- **User Story:** As the Producer, I want one page per episode showing all platform metrics, correctly labeled, with a daily trend chart so that I can judge an episode without visiting three dashboards.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given an episode page renders, When the stat tiles display, Then Listens (Megaphone downloads), Views (YouTube), and Streams (Spotify) each appear as separately-labeled tiles with their platform-specific unit names, and any "Total Plays" figure is explicitly labeled as a sum of differing units.
  - [ ] Given the global timeframe selector is changed, When tiles recompute, Then timeframe-relative tiles (plays, views, streams, trends) update while publish-anchored tiles (First 7 Days, Launch Performance) remain unchanged.
  - [ ] Given the daily trends chart renders, When a user toggles a metric chip (Listens/Streams/Views), Then that series shows/hides without affecting the others.
  - [ ] Given an episode is not published on a platform, When its tiles render, Then that platform shows "Not available on this platform" — never 0.
  - [ ] Given an episode has a corrupt/unknown release date in a source (e.g., epoch-zero artifact), When date-based views render, Then that episode is excluded from date-sorted logic and flagged for review rather than sorted to 1969.

#### Feature 4: Launch performance (day-level)
- **User Story:** As the Producer, I want each episode's launch pacing (Day 1, Day 2, Day 3, Week 1 cumulative) so that I can judge launch-day promotion effectiveness.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given an episode's publish date and daily download data, When the launch panel renders, Then it shows cumulative counts and % of week-1 total at Day 1/2/3/Week 1, with later checkpoints always ≥ earlier ones.
  - [ ] Given the global timeframe selector changes, When the launch panel recomputes, Then its values do not change (anchored to the episode's own publish date).
  - [ ] Given an episode published before the Megaphone migration, When its launch panel renders, Then it displays "launch data not available for pre-migration episodes" rather than misleading partial numbers.

#### Feature 5: Platform distribution vs show average
- **User Story:** As the Producer, I want each platform's share of an episode's consumption compared against the show's own average so that I can spot episodes that over- or under-index on a platform.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given an episode page renders, When the distribution panel displays, Then each platform row shows this episode's value, its % of the episode total, the show-average comparison value, and the % above/below average.
  - [ ] Given platform values use different units, When shares are computed, Then the panel labels the basis of comparison and never presents the blend as a single homogeneous unit without labeling.
  - [ ] Given the show-average comparison computes, When any episode is benchmarked, Then the average is calculated per platform over the trailing 20 published full-length episodes, and the panel labels the window ("vs avg of last 20 episodes").

#### Feature 6: Engagement analytics (YouTube-sourced)
- **User Story:** As the Producer, I want per-episode likes, comments, shares, new subscribers, impressions, and click-through rate so that I can gauge audience interaction beyond passive listening.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given the engagement panel renders, When any metric displays, Then it carries a truthful source tag (e.g., "YouTube") and no engagement metric renders untagged.
  - [ ] Given impressions/CTR data lags other metrics (bulk-report pipeline), When the panel renders, Then impressions/CTR show their own last-updated date where it differs from other metrics.

#### Feature 7: Show-level overview (executive landing page)
- **User Story:** As the CMO, I want a landing view of show-wide KPIs and trends so that I can assess trajectory without opening individual episodes.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given the CMO opens the dashboard root URL, When the page loads, Then a show-level view renders (continuous timeline from Feature 1, aggregate KPIs, platform mix over time, recent-episodes list) without requiring any episode click-through.
  - [ ] Given Gus designs both the show-level and episode-level pages in Claude Design (decision 2026-07-01), When the designs hand off via design-sync, Then implementation matches the delivered designs, with this PRD's content lists (continuous timeline, aggregate KPIs, platform mix, recent episodes for show level) as the minimum content set.

#### Feature 8: Two-person access control
- **User Story:** As either user, I want simple protected access from anywhere so that the dashboard is private but effortless for exactly two people.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given an unauthenticated visitor opens the dashboard URL, When the page loads, Then no analytics data is visible until they pass the login gate.
  - [ ] Given Gus or the CMO authenticates, When they return within a reasonable session window, Then they are not re-prompted on every visit.
  - [ ] Given the tool serves exactly two users, When access control is built, Then it uses a managed/simple mechanism (no custom user-management system, per Won't Have).

### Should Have Features

#### Feature 9: Retention curves (YouTube + Spotify)
- **User Story:** As the Producer, I want within-episode retention curves (audience remaining at each point) for YouTube and Spotify so that I can spot pacing and drop-off problems.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given retention data exists for an episode, When the retention panel renders, Then YouTube and Spotify curves display as two labeled lines (never an Apple line — Apple exposes no retention data), with a summary retention stat labeled by its platform-specific definition.
  - [ ] Given the Spotify connector spike has not yet confirmed retention-curve availability, When this feature is scheduled, Then it is contingent on spike findings — degrade to YouTube-only curve if Spotify granularity is unavailable.
- Classified Should (not Must) because feasibility of the Spotify half is unconfirmed until the spike completes.

#### Feature 10: Consumption mode breakdown
- **User Story:** As the Producer, I want total watch hours vs listen hours per episode (and the show's visual-vs-audio preference) so that I understand how the audience actually consumes the show.
- **Acceptance Criteria (Gherkin Format):**
  - [ ] Given watch-time and listen-time data exist, When the consumption panel renders, Then it shows hours by mode with each mode's source labeled, and mode shares are labeled as "share of total hours" (not forced to sum to 100% across platforms).

### Could Have Features

- **Apple engagement enrichment:** an Apple Podcasts Connect connector adding unique listeners/engaged listeners (explicitly deferred by scope decision; the OpenPodcast Apple connector exists if ever wanted).
- **CSV export from the dashboard:** download any chart's underlying data.
- **Scheduled email digest:** weekly summary email to both users.

### Won't Have (This Phase)

- **Hourly launch precision** (first-24h exact curves) — requires the Megaphone S3 export service, which requires an agency ask; explicitly vetoed.
- **Any dependency on the hosting agency** — no S3 exports, no role changes, no scheduled-report requests.
- **Apple engagement metrics in the core views** — Apple offers no analytics API; the industry standard (including Flightcast) is host-counted downloads only.
- **Real-time or intra-day data** — platforms themselves are 24–72h delayed; daily is the honest ceiling.
- **Multi-show support** — v1 is The ONE Thing only (schema may anticipate more shows, but no UI for them).
- **User management, roles/permissions, audit logs, security compliance tooling** — two users, low-sensitivity data; explicitly out of scope per security research.
- **Clips/Shorts analytics** — episode analytics only; short-form content is excluded from episode metrics (see Open Questions for the filtering rule).
- **Ad revenue / sponsorship metrics** — not part of the reference target.

### MECE Check: Features
- [x] No two user stories describe the same capability
- [x] All capabilities needed for both personas are present (Producer: F3–F6, F9–F10; CMO: F1, F7; both: F2, F8)
- [x] Every feature has testable acceptance criteria
- [x] "Won't Have" explicitly covers confusable capabilities (hourly launch vs day-level; Apple engagement vs Apple downloads)

## Detailed Feature Specifications

### Feature: Unified historical backfill and continuous timeline (Feature 1)
**Description:** One-time import of historical exports (Spotify daily plays 2017→present; Megaphone episode/daily downloads 2024→present) into the dashboard's own data store, stitched into a continuous show-level timeline, after which daily automated pulls append new data. The stitched series is the dashboard's signature capability — no platform can show it.

**User Flow:**
1. User opens the show-level overview.
2. System renders the continuous timeline: Spotify-plays segment (2017 → migration) and Megaphone-downloads segment (migration → today), visually distinct, with the migration boundary annotated.
3. User hovers/taps any point → sees date, value, source platform, and unit.
4. User adjusts the time range → annotations persist wherever boundaries are in view.

**Business Rules:**
- Rule 1: Pre-migration and post-migration segments are never blended into a single unlabeled unit; every rendered value is traceable to its source platform and unit.
- Rule 2: The migration boundary date is stored as data (not hardcoded into charts) and annotated on every crossing series.
- Rule 3: Re-running any import must be idempotent — same inputs produce identical totals, never duplicates.
- Rule 4: Post-migration, Megaphone downloads are the show-level "downloads" source of truth; Spotify streams/plays are engagement detail, displayed additively only if Phase-0 validation confirms Megaphone counts exclude Spotify-app consumption (see Assumptions).
- Rule 5: Every stored metric row records its provenance (which import file or automated pull produced it).

**Edge Cases:**
- Scenario 1: Source CSV re-exported with corrected data → Expected: re-import overwrites the affected rows (no duplicates), and the change is traceable to the new import batch.
- Scenario 2: An episode matches across platforms only by title+date (Spotify exports carry no episode ID) and the match is ambiguous → Expected: the episode enters a review queue and is excluded from cross-platform blends until resolved; never silently mis-joined.
- Scenario 3: Epoch-zero release date (Apple episode 249 artifact) → Expected: treated as unknown date; excluded from date logic; flagged.
- Scenario 4: Days with zero downloads vs days with missing data → Expected: zeros render as zeros only when a successful pull covered that day; uncovered days render as gaps.

## Success Metrics

### Key Performance Indicators

- **Adoption:** Both users access the dashboard weekly within the first month of launch; the CMO uses it for at least one monthly review without requesting manual numbers.
- **Engagement:** Episode reviews consult ≤1 platform dashboard (target: 0) after launch; historical questions answered from the stitched timeline without spreadsheet work.
- **Quality:** ≥95% of days show all-green feed freshness; 100% of feed failures surface visibly (zero silent staleness); ≥95% of episodes auto-match across platforms without manual review; spot-checked numbers match the source platform's own dashboard exactly.
- **Business Impact:** Per-episode review time drops from ~an hour of tab-hopping to minutes; growth reviews no longer require Gus to prepare data manually.

### Tracking Requirements

| Event | Properties | Purpose |
|-------|------------|---------|
| Feed refresh completed/failed | feed, timestamp, rows written, error detail | Powers freshness KPIs and the health banner |
| Backfill/import run | source file, rows, batch id | Verifies idempotency; audit trail for every number |
| Episode match resolved | method (exact/fuzzy/manual), confidence | Tracks auto-match rate KPI |
| Spot-check verification (manual, at launch) | platform, episode, dashboard value vs our value | Validates correctness KPI before "done" |

(Deliberately no user-behavior analytics — instrumenting a 2-person tool's clicks is over-engineering.)

## Constraints and Assumptions

### Constraints
- **No agency dependencies:** nothing may require the hosting agency's action or permission (rules out S3 exports, role upgrades, scheduled email reports).
- **Platform realities:** Apple and Spotify offer no analytics APIs; Spotify data flows through an unofficial session-based connector; Megaphone analytics come only from dashboard exports (its API is metadata-only). Two of three feeds are inherently more fragile than official APIs.
- **Data latency:** all platforms finalize numbers 24–72h behind; "current" means daily-refreshed.
- **Maintainer:** Claude Code performs all engineering and debugging; the system must be diagnosable from logs and error messages alone.
- **Budget & hosting:** $0/month — the dashboard runs on Gus's Mac (Gus's decision 2026-07-01, made with the availability trade-off understood: the dashboard and its daily pulls are unavailable while the Mac is asleep or off). Consequences the design must absorb: daily pulls self-heal by fetching a trailing window on every run rather than assuming yesterday's run happened; CMO access via a private network (e.g., Tailscale free tier) rather than public hosting.
- **Design source:** visual design arrives from the Claude Design track; this PRD defines content and behavior, not pixels.

### Assumptions
- **Additivity (validation pending):** Megaphone's download counts exclude Spotify-app consumption, so Listens + Views + Streams can be summed Flightcast-style with unit labeling. Evidence so far: Megaphone's export shows STREAMS=0 for all episodes. Must be confirmed against overlapping daily data before any "Total Plays" tile ships; if false, Total Plays becomes "Downloads + Views" only.
- **Episode matching:** title+date matching resolves cleanly for most of the 574 episodes (Apple and Spotify titles are identical in sample data once Megaphone's numbering prefix is stripped).
- **Spotify connector viability:** the OpenPodcast connector works for this account (spike pending); its session credential lasts ~a year in practice.
- **YouTube channel mapping:** the channel publishes BOTH full episodes and Shorts (confirmed by Gus 2026-07-01); only full-length episodes count toward episode metrics — Shorts/clips are excluded by filtering (mechanism — playlist membership or duration threshold — decided in solution design).
- **Historical zeros:** confirmed by Gus (2026-07-01) — the show existed nowhere else before 2018; the 2017-01-02 → 2018-01-22 zero-play period is legitimate early history (episodes published from Jan 2017; Spotify listening registered from Jan 2018). The timeline starts at the first episode (2017-01-02).

## Risks and Mitigations

| Risk | Impact | Likelihood | Mitigation |
|------|--------|------------|------------|
| Spotify connector breaks (session revoked or unofficial API changes) | Medium — Spotify detail goes stale; backbone unaffected | Medium (annual-ish) | Loud specific failure + health banner; documented one-step re-auth; backbone (Megaphone+YouTube) unaffected |
| Megaphone export automation breaks (dashboard redesign, 2FA) | High — downloads backbone goes stale | Medium | Fail loudly with staleness display; repair is a known Claude Code task; consider the agency's scheduled-email option only if Gus ever reverses the no-asks rule |
| Double-counting in Total Plays (Megaphone already includes Spotify) | High — flagship KPI wrong | Low (STREAMS=0 evidence suggests safe) | Phase-0 data validation before the tile ships; fallback presentation excludes Spotify from the sum |
| Cross-platform mis-matching of episodes (no Spotify ID) | Medium — wrong per-episode blends | Low-Medium | Confidence thresholds + review queue; never silently auto-join ambiguous cases |
| YouTube OAuth tokens expire weekly if app left in testing mode | Medium — YouTube feed stale weekly | High if unaddressed | Publish the OAuth app to production at setup (verified low-friction for read-only scope) |
| Retention-curve granularity unavailable from Spotify | Low — one Should-Have panel degrades | Medium | Feature 9 is contingent on the spike; degrade to YouTube-only |
| Sole-maintainer fragility (only Claude Code can fix breakage) | Medium | Certain (by design) | Diagnosability requirements: specific errors, health UI, provenance on every row, tests using real sample files |
| Mac asleep/off at pull time or when CMO visits (local hosting) | Medium — missed pulls, dashboard temporarily unreachable | High (laptops sleep) | Pulls fetch a trailing window on every run (self-healing gaps); health banner shows true freshness; accepted trade-off per Gus's hosting decision |

## Open Questions

All six clarifications were resolved by Gus on 2026-07-01:

- [x] #1 Benchmark window → **trailing 20 episodes** (per platform, labeled in the UI).
- [x] #2 Show-level overview → **Gus designs both show-level and episode-level pages in Claude Design**; PRD content lists are the minimum content set.
- [x] #3 Hosting → **free, on Gus's Mac** (availability trade-off accepted; pulls must self-heal; CMO access via private network).
- [x] #4 YouTube content mix → **channel has full episodes AND Shorts; Shorts are excluded** — full-length episodes only (for now).
- [x] #5 Pre-2018 history → **show existed nowhere else before 2018**; early zeros are legitimate; timeline starts 2017-01-02.
- [x] #6 Retention curves → **confirmed Should-Have** (contingent on Spotify spike; YouTube-only fallback).

---

## Supporting Research

### Competitive Analysis
Flightcast (video-first hosting platform by Steven Bartlett / ex-MrBeast engineering) is the
reference product; four screenshots of its per-episode analytics are in `references/`
(flightcast-episode-analytics-overview, -launch-timeline-engagement, -episode-consumption,
-platform-distribution-retention). Key competitive insight: Flightcast's "seamless" data
comes from being the host (download counting) plus the official YouTube API plus Spotify
partner data — and it conspicuously omits Apple engagement, confirming that omission as
industry-standard rather than a gap in our plan. Its clean three-feed model is replicable
for a single show without switching hosts.

### User Research
Phase 0 discovery (2026-07-01) with the primary user: kickoff decisions, scope decisions,
and the Flightcast target confirmed directly by Gus in-session. Validated data landscape in
`docs/research/platform-data-access.md`: live Megaphone API testing, inspection of real
exports from all platforms (574 episodes; daily Spotify series 2017→present; Megaphone
post-migration downloads 1.25M), and four specialist research reports (requirements,
technical, integration, security) synthesized into this PRD.

### Market Data
Not applicable — internal two-person tool, not a market-facing product. The relevant
"market" fact: no existing off-the-shelf tool solves the fragmented-history problem without
a hosting migration (which would fragment history a third time).
