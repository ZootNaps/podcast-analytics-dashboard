---
title: "Unified Podcast Analytics Dashboard — The ONE Thing"
status: approved
version: "1.0"
---

# Solution Design Document

## Validation Checklist

### CRITICAL GATES (Must Pass)

- [x] All required sections are complete
- [x] No [NEEDS CLARIFICATION] markers remain
- [x] Architecture pattern is clearly stated with rationale
- [x] **All architecture decisions confirmed by user** (all 10 confirmed by Gus 2026-07-01)
- [x] Every interface has specification

### QUALITY CHECKS (Should Pass)

- [x] All context sources are listed with relevance ratings
- [x] Project commands are discovered from actual project files (greenfield — commands defined by this design)
- [x] Constraints → Strategy → Design → Implementation path is logical
- [x] Every component in diagram has directory mapping
- [x] Error handling covers all error types
- [x] Quality requirements are specific and measurable
- [x] Component names consistent across diagrams
- [x] A developer could implement from this design
- [x] Implementation examples use actual schema column names (schema defined in this document is the source of truth)
- [x] Complex queries include traced walkthroughs with example data
- [x] **MECE: Components** — each component has a single distinct responsibility
- [x] **MECE: Interfaces** — no duplicate interfaces, all communication paths documented
- [x] **MECE: Data Models** — each entity owns a distinct slice of the domain
- [x] **MECE: Acceptance Criteria** — each EARS criterion unique, PRD criteria covered

---

## Constraints

- CON-1 **$0/month hosting on Gus's Mac** (PRD decision 2026-07-01). Everything — web app, database, scheduled pulls — runs locally. The Mac sleeps like any laptop: schedules must self-heal, and remote access must not require public hosting.
- CON-2 **Sole maintainer is Claude Code.** Gus cannot read code or debug. Every failure must be diagnosable from logs and error messages alone; boring, battle-tested technology only.
- CON-3 **No agency dependencies** (the agency owns the Megaphone account). Rules out Megaphone S3 exports, role changes, or scheduled-report requests.
- CON-4 **Platform realities:** Apple and Spotify have no analytics APIs. Spotify data comes via an unofficial session-based connector; Megaphone analytics only via its dashboard (its REST API is metadata-only, 60 req/min); YouTube via official APIs.
- CON-5 **Metric semantics are load-bearing:** Spotify plays (≥30s since 2026-06-11) ≠ Apple plays ≠ Megaphone IAB downloads ≠ YouTube views. The schema and UI must keep units distinct; the April 2024 migration boundary and the Spotify definition change must be annotated wherever crossed.
- CON-6 **Visual design arrives via Claude Design** (Gus designs both pages); this document defines structure and data flow, not pixels. Frontend must be React/Next.js-compatible to accept the design-sync handoff.
- CON-7 **Secrets stay local:** Megaphone API token, Google OAuth refresh token, Spotify session cookies, Megaphone dashboard session — all stored on Gus's Mac only, git-ignored, never in any cloud.

## Implementation Context

**IMPORTANT**: You MUST read and analyze ALL listed context sources to understand constraints, patterns, and existing architecture.

### Required Context Sources

#### Documentation Context
```yaml
- doc: .start/specs/001-podcast-analytics-dashboard/requirements.md
  relevance: CRITICAL
  why: "Approved PRD — every feature and AC this design must satisfy"

- doc: docs/research/platform-data-access.md
  relevance: CRITICAL
  why: "Validated ground truth: Megaphone API endpoints/IDs, sample-data inventory, Flightcast metric mapping, platform gotchas"

- doc: CLAUDE.md
  relevance: HIGH
  why: "Critical Technical Gotchas list and scope decisions"
```

#### Code Context
```yaml
- file: data/samples/megaphone/Custom report 2024-01-01 - 2026-07-01.csv
  relevance: HIGH
  why: "Real Megaphone export shape: comma-formatted numbers, 'NNN. ' title prefixes, column set"

- file: data/samples/spotify/TheONEThing_Performance_all-time.csv
  relevance: HIGH
  why: "Show-level daily series 2017→present (BOM, M/D/YYYY dates) — the pre-migration backbone and backfill source"

- file: data/samples/spotify/2015-05-01_to_2026-07-01.csv
  relevance: HIGH
  why: "Per-episode Spotify export: NO ID column (name + releaseDate only) — drives the fuzzy-matching design"

- file: data/samples/apple/2026-05-02_2026-06-30_the-one-thing.csv
  relevance: MEDIUM
  why: "Apple export shape incl. the epoch-zero release-date artifact (episode 249)"

- file: data/samples/megaphone/podcast-object.json
  relevance: HIGH
  why: "Live API response: podcastId, networkId, cross-platform join keys (itunesIdentifier, spotifyIdentifier)"
```

#### External APIs
```yaml
- service: Megaphone REST API (metadata only)
  doc: https://developers.megaphone.fm/ (base https://cms.megaphone.fm/api)
  relevance: HIGH
  why: "Episode inventory + metadata; auth 'Authorization: Token token=...'; 60 req/min; NO analytics"

- service: Megaphone dashboard (cms.megaphone.fm web UI)
  doc: https://support.megaphone.fm/en/articles/10223001 (Report Builder)
  relevance: CRITICAL
  why: "Only non-agency path to download analytics — CSV export via UI, automated with Playwright"

- service: YouTube Analytics API v2 + Data API v3
  doc: https://developers.google.com/youtube/analytics
  relevance: CRITICAL
  why: "Views/watch/engagement/retention. Retention report requires exactly one video per query. playlistItems.list (1 unit) for episode listing"

- service: YouTube Reporting API (bulk reach reports)
  doc: https://developers.google.com/youtube/reporting
  relevance: MEDIUM
  why: "ONLY source of impressions + CTR (channel_reach_basic_a1); async daily CSVs, ~48h lag"

- service: Spotify for Creators (unofficial, via openpodcast/spotify-connector)
  doc: https://github.com/openpodcast/spotify-connector
  relevance: CRITICAL
  why: "Only Spotify analytics path: sp_dc/sp_key cookies (~1yr) → auto-refreshed hourly bearer; streams/listeners/followers/aggregate/performance endpoints; raises CredentialsExpired on session death"
```

### Implementation Boundaries

- **Must Preserve**: raw sample/export files in `data/` (immutable backfill sources); `.env` secrets pattern; the validated Megaphone account ids (MEGAPHONE_PODCAST_ID / MEGAPHONE_NETWORK_ID in the git-ignored `.env`).
- **Can Modify**: everything else — greenfield repository.
- **Must Not Touch**: platform account settings beyond read access; nothing may require agency action (CON-3); never commit `data/`, `.env`, or browser-session artifacts (`.gitignore` already covers these).

### External Interfaces

#### System Context Diagram

```mermaid
graph TB
    Gus[Gus - Producer] -->|Tailscale HTTPS| Dashboard[Next.js Dashboard]
    CMO[CMO - Executive] -->|Tailscale HTTPS| Dashboard

    Dashboard --> DB[(SQLite podcast.sqlite)]

    Scheduler[Daily Sync launchd] --> Pullers[Puller Suite]
    Pullers --> DB

    Pullers -->|REST token auth| MegaphoneAPI[Megaphone REST API metadata]
    Pullers -->|Playwright session| MegaphoneUI[Megaphone Dashboard CSV export]
    Pullers -->|OAuth 2.0| YouTubeAPIs[YouTube Analytics + Data + Reporting]
    Pullers -->|sp_dc cookie session| SpotifyAPI[Spotify for Creators internal API]

    Backfill[One-time Backfill Scripts] --> Staging[(raw_import_staging)]
    Staging --> DB
    SampleCSVs[data/samples CSVs] --> Backfill
```

#### Interface Specifications

```yaml
inbound:
  - name: "Dashboard Web UI"
    type: HTTP over Tailscale (tailnet-only HTTPS)
    format: Next.js pages + JSON route handlers
    authentication: Tailnet membership (device-level; no app login layer)
    data_flow: "Both users view analytics; no write operations from the UI except episode-match review actions"

outbound:
  - name: "Megaphone REST API"
    type: HTTPS
    format: JSON
    authentication: 'Authorization: Token token="<MEGAPHONE_API_TOKEN>"'
    data_flow: "Episode inventory/metadata sync (id, guid, title, pubdate, duration, spotifyIdentifier)"
    criticality: HIGH

  - name: "Megaphone Dashboard (Report Builder)"
    type: HTTPS via Playwright browser automation
    format: CSV download
    authentication: Stored browser session (storageState); re-login flow on expiry
    data_flow: "Daily + per-episode download metrics — the downloads backbone"
    criticality: HIGH

  - name: "YouTube Analytics API v2"
    type: HTTPS
    format: JSON (reports.query)
    authentication: OAuth 2.0, scope yt-analytics.readonly, app published to Production
    data_flow: "Per-video daily views/watch/engagement; per-video retention curves (one video per call)"
    criticality: HIGH

  - name: "YouTube Data API v3"
    type: HTTPS
    format: JSON
    authentication: Same OAuth client
    data_flow: "playlistItems.list on the podcast playlist → video↔episode mapping; video durations for Shorts filtering"
    criticality: HIGH

  - name: "YouTube Reporting API"
    type: HTTPS (async job + daily CSV pickup)
    format: CSV
    authentication: Same OAuth client
    data_flow: "Impressions + CTR (reach reports), ~48h lag, 30-60 day retention"
    criticality: MEDIUM

  - name: "Spotify for Creators internal API (via openpodcast connector)"
    type: HTTPS
    format: JSON
    authentication: sp_dc + sp_key cookies → auto-refreshed bearer token
    data_flow: "Per-episode streams/starts/completions, listeners, followers, aggregate, performance (retention candidate)"
    criticality: MEDIUM

data:
  - name: "Primary Database"
    type: SQLite (single file, WAL mode)
    connection: better-sqlite3 (Node) + sqlite3 stdlib (Python pullers) — same file
    data_flow: "All metrics, episode registry, match links, sync health"

  - name: "Raw import staging"
    type: SQLite tables (append-only, batch-tagged)
    connection: same database file
    data_flow: "Untouched CSV rows before parsing — reprocessable without re-export"
```

### Cross-Component Boundaries

- **API Contracts**: The SQLite schema is THE contract between the puller suite (writers) and the dashboard (reader). Schema changes go through migration files; pullers and dashboard are versioned together in one repo.
- **Team Ownership**: single owner (Claude Code) — no cross-team concerns.
- **Shared Resources**: the SQLite file. Writers are serialized (one daily sync run; WAL allows the dashboard to read concurrently).
- **Breaking Change Policy**: migrations must be backward-compatible within a release; the dashboard and pullers deploy atomically (same git checkout).

### Project Commands

Greenfield repository — these commands are defined by this design and created during implementation:

```bash
# Core Commands
Install: npm install && uv sync          # Node app + Python pullers
Dev:     npm run dev                     # Next.js dev server on :3000
Test:    npm test && uv run pytest      # UI/lib tests + puller tests
Lint:    npm run lint && uv run ruff check
Build:   npm run build                   # Next.js production build

# Database
Migrate: npm run db:migrate              # apply SQL migration files in lib/db/migrations/
Seed:    npm run backfill -- --source=all   # one-time historical import from data/samples/

# Pipeline (Phase-1 drift-remediation amendment, 2026-07-02)
Pipeline: npm run pipeline               # canonical migrate → stage → registry → match → parse rebuild
          npm run pipeline -- --check-idempotent   # rebuild twice and assert byte-identical table counts
# NOTE: `npm run pipeline` calls the LIVE Megaphone API (registry sync step); `npm run backfill`
# is offline-only (reads data/samples/ CSVs, no network).

# Operations
Sync:    npm run sync                    # run all pullers once (same entry launchd uses)
Health:  npm run health                  # print sync_runs freshness summary
```

## Solution Strategy

- **Architecture Pattern**: Local-first, batch-ETL + read-only dashboard. Three layers with the database as the seam: (1) **Pullers** (scheduled, write-only) fetch from four external sources into SQLite; (2) **SQLite** holds per-platform metric tables with strict unit separation plus provenance; (3) **Next.js dashboard** (read-only) renders the approved PRD views. No queues, no services, no network hops between layers — everything is a process on one Mac.
- **Integration Approach**: each external source gets its own puller module with a shared contract: fetch a *trailing window* (not "yesterday"), upsert on natural keys, write a `sync_runs` heartbeat row, fail loudly with a typed, actionable error. Trailing-window + upsert is what makes laptop sleep harmless: whenever the Mac wakes, the next run re-covers the gap.
- **Justification**: matches every constraint — $0 (CON-1), maximum diagnosability with boring tech (CON-2), no agency (CON-3), respects platform realities (CON-4), schema-level unit separation (CON-5).
- **Key Decisions**: see Architecture Decisions — ADR-1 (local hosting, already decided by Gus), ADR-2 SQLite, ADR-3 Next.js self-hosted, ADR-4 launchd + trailing-window self-healing, ADR-5 Python puller suite reusing the OpenPodcast connector, ADR-6 Playwright for Megaphone exports, ADR-7 YouTube official APIs with published OAuth app, ADR-8 Tailscale tailnet-only access, ADR-9 per-platform metric tables, ADR-10 staging + provenance backfill.

## Building Block View

### Components

```mermaid
graph LR
    subgraph Mac["Gus's Mac"]
        LD[launchd daily job] --> ORCH[Sync Orchestrator]
        ORCH --> MP[Megaphone Puller]
        ORCH --> YT[YouTube Puller]
        ORCH --> SP[Spotify Puller]
        MP --> DB[(SQLite)]
        YT --> DB
        SP --> DB
        BF[Backfill Importer] --> STG[(Staging tables)]
        STG --> MATCH[Episode Matcher]
        MATCH --> DB
        WEB[Next.js Dashboard] --> DB
        TS[Tailscale serve] --> WEB
    end
    Gus & CMO -->|tailnet HTTPS| TS
```

| Component | Single responsibility | PRD features owned |
|---|---|---|
| **Sync Orchestrator** | Run pullers in sequence, record `sync_runs`, surface failures (macOS notification + log) | F2 (refresh + health data) |
| **Megaphone Puller** | Metadata via REST API; downloads via Playwright CSV export from Report Builder | F1 (post-migration series), F3 Listens, F4 launch data |
| **YouTube Puller** | Daily Analytics queries, playlist mapping + Shorts filtering, retention loop, Reporting-API reach job pickup | F3 Views, F6 engagement, F9 YouTube retention, F10 watch time |
| **Spotify Puller** | Wrap openpodcast spotify-connector: streams/listeners/followers/aggregate/performance | F3 Streams, F9 Spotify retention (pending spike), F10 listen time |
| **Backfill Importer** | One-time CSV ingest: staging → parse → typed tables, batch-tagged, idempotent | F1 (historical stitch) |
| **Episode Matcher** | Cross-platform identity: exact IDs first, normalized-title+date fuzzy for Spotify, review queue for ambiguity | F1, F3, F5 (correct joins everywhere) |
| **Dashboard (Next.js)** | Read-only rendering of all PRD views + health banner + match-review page | F3–F10, F2 (health display), F7 |
| **Access Layer (Tailscale)** | Tailnet-only HTTPS exposure of the local app | F8 |

### Directory Map

**Component**: single repository, two runtimes (Node for app, Python for pullers)
```
.
├── app/                          # NEW: Next.js App Router
│   ├── page.tsx                  # NEW: show-level overview (F7)
│   ├── episodes/[id]/page.tsx    # NEW: episode analytics view (F3-F6, F9-F10)
│   ├── review/page.tsx           # NEW: episode-match review queue
│   └── api/                      # NEW: JSON route handlers (charts read via these)
├── components/                   # NEW: UI components (Claude Design handoff lands here)
├── lib/
│   ├── db/
│   │   ├── migrations/           # NEW: numbered .sql files — SCHEMA SOURCE OF TRUTH
│   │   ├── client.ts             # NEW: better-sqlite3 wrapper, read-only for app
│   │   └── queries/              # NEW: named queries (stitched series, benchmarks, health)
│   └── metrics/
│       ├── semantics.ts          # NEW: unit labels, annotation dates (migration, plays-def)
│       └── benchmark.ts          # NEW: trailing-20-episode averages
├── pullers/                      # NEW: Python (uv-managed)
│   ├── orchestrator.py           # NEW: runs all pullers, sync_runs, notifications
│   ├── megaphone_api.py          # NEW: metadata sync (REST)
│   ├── megaphone_export.py       # NEW: Playwright Report Builder CSV export
│   ├── youtube.py                # NEW: Analytics/Data/Reporting pulls + Shorts filter
│   ├── spotify.py                # NEW: openpodcast connector wrapper
│   ├── matcher.py                # NEW: episode identity resolution
│   └── common.py                 # NEW: trailing-window calc, upserts, typed errors, logging
├── scripts/
│   ├── backfill.py               # NEW: staging → typed tables from data/samples/
│   └── capture_sessions.py       # NEW: guided Spotify/Megaphone session capture
├── launchd/                      # NEW: plist templates (sync job + app KeepAlive)
├── data/
│   ├── db/podcast.sqlite         # NEW: git-ignored
│   └── samples/                  # EXISTS: immutable backfill sources
└── tests/                        # NEW: fixtures = real files from data/samples/
```

### MECE Check: Components
- [x] Each component has a single, distinct responsibility
- [x] Every PRD requirement maps to exactly one component (table above)
- [x] No two components own the same domain logic (pullers never render; dashboard never writes metrics; only Matcher assigns identity)

### Interface Specifications

#### Interface Documentation References

```yaml
interfaces:
  - name: "Platform data-access contracts (all four external sources)"
    doc: docs/research/platform-data-access.md
    relevance: CRITICAL
    sections: [megaphone_validated, target_metrics_mapping, sample_data_inventory]
    why: "Validated endpoints, auth, and export shapes this design builds on"
```

#### Data Storage Changes

```yaml
# New database — full schema (migration 001). SQLite, WAL mode.

Table: shows
  id: INTEGER PRIMARY KEY
  title: TEXT NOT NULL
  megaphone_podcast_id: TEXT UNIQUE
  megaphone_network_id: TEXT
  apple_itunes_id: TEXT
  spotify_show_id: TEXT
  youtube_playlist_id: TEXT
  feed_url: TEXT

Table: episodes
  id: INTEGER PRIMARY KEY
  show_id: INTEGER NOT NULL REFERENCES shows(id)
  title: TEXT NOT NULL
  normalized_title: TEXT NOT NULL        -- lowercased, "NNN. " prefix + punctuation stripped
  release_date: TEXT                     -- ISO date; NULL when unknown (epoch-zero artifacts)
  release_date_status: TEXT NOT NULL DEFAULT 'known'   -- known | unknown_artifact
  episode_number: INTEGER
  megaphone_episode_id: TEXT UNIQUE
  megaphone_guid: TEXT
  apple_episode_id: TEXT
  youtube_video_id: TEXT
  spotify_matched: INTEGER NOT NULL DEFAULT 0   -- Spotify has no ID; set by Matcher
  ADD INDEX: idx_episodes_normtitle_date (normalized_title, release_date)

Table: episode_platform_link
  episode_id: INTEGER NOT NULL REFERENCES episodes(id)
  platform: TEXT NOT NULL               -- megaphone | apple | youtube | spotify
  external_id: TEXT                     -- NULL for spotify
  match_method: TEXT NOT NULL           -- exact_id | guid | fuzzy_title_date | manual
  match_confidence: REAL NOT NULL       -- 1.0 for exact
  needs_review: INTEGER NOT NULL DEFAULT 0
  matched_at: TEXT NOT NULL
  UNIQUE (episode_id, platform)

Table: megaphone_episode_daily
  episode_id: INTEGER NOT NULL REFERENCES episodes(id)
  metric_date: TEXT NOT NULL
  downloads: INTEGER NOT NULL
  ingestion_batch_id: INTEGER NOT NULL REFERENCES ingestion_batches(id)
  UNIQUE (episode_id, metric_date)

Table: youtube_video_daily
  episode_id: INTEGER NOT NULL REFERENCES episodes(id)
  metric_date: TEXT NOT NULL
  views: INTEGER, estimated_minutes_watched: INTEGER,
  average_view_duration_s: INTEGER, likes: INTEGER, comments: INTEGER,
  shares: INTEGER, subscribers_gained: INTEGER
  ingestion_batch_id: INTEGER NOT NULL
  UNIQUE (episode_id, metric_date)

Table: youtube_reach_daily              -- impressions/CTR: separate lag + pipeline
  episode_id: INTEGER NOT NULL REFERENCES episodes(id)
  metric_date: TEXT NOT NULL
  impressions: INTEGER, impressions_ctr: REAL
  ingestion_batch_id: INTEGER NOT NULL
  UNIQUE (episode_id, metric_date)

Table: youtube_retention_curve
  episode_id: INTEGER NOT NULL REFERENCES episodes(id)
  elapsed_ratio: REAL NOT NULL          -- 0.00-1.00
  audience_watch_ratio: REAL NOT NULL
  fetched_at: TEXT NOT NULL
  UNIQUE (episode_id, elapsed_ratio)

Table: spotify_episode_daily
  episode_id: INTEGER NOT NULL REFERENCES episodes(id)
  metric_date: TEXT NOT NULL
  streams: INTEGER, starts: INTEGER, completions: INTEGER, listeners: INTEGER
  ingestion_batch_id: INTEGER NOT NULL
  UNIQUE (episode_id, metric_date)

Table: spotify_show_daily               -- pre-migration backbone lives here (show-level only)
  show_id: INTEGER NOT NULL REFERENCES shows(id)
  metric_date: TEXT NOT NULL
  plays: INTEGER NOT NULL
  audience: INTEGER
  ingestion_batch_id: INTEGER NOT NULL
  UNIQUE (show_id, metric_date)

# --- Phase-1 drift-remediation amendment (2026-07-02) ---
# The real export files in data/samples/ are per-episode TOTALS, not daily series,
# so migration 002 (002_backfill_episode_totals.sql, applied to the real DB during T1.4)
# added two AGGREGATE tables. RATIONALE (from the migration header): storing period
# totals in the *_daily tables would poison the stitched timeline (a whole period
# summed into one date), so aggregates get their own tables. Upsert key is episode_id
# alone — a re-import or newer export overwrites the episode's totals (latest import
# wins, never duplicates). megaphone_episode_daily (migration 001, above) stays EMPTY
# until Gus's daily-granularity Megaphone export lands.

Table: megaphone_episode_total          -- Megaphone Report Builder per-episode totals over the report window (migration 002)
  episode_id: INTEGER NOT NULL REFERENCES episodes(id)
  period_start: TEXT                     -- report-window ISO start, parsed from the export file name; NULL when the name carries no window
  period_end: TEXT                       -- report-window ISO end; NULL when unknown
  downloads: INTEGER NOT NULL            -- IAB downloads over the window (the CSV's comma-formatted 'DOWNLOADS')
  plays: INTEGER                         -- Megaphone's 'PLAYS' column over the same window
  ingestion_batch_id: INTEGER NOT NULL REFERENCES ingestion_batches(id)
  UNIQUE (episode_id)

Table: spotify_episode_total            -- Spotify for Creators per-episode all-time totals; ID-less export, rows land only after the Matcher links the episode (migration 002)
  episode_id: INTEGER NOT NULL REFERENCES episodes(id)
  plays: INTEGER
  streams: INTEGER
  audience_size: INTEGER
  ingestion_batch_id: INTEGER NOT NULL REFERENCES ingestion_batches(id)
  UNIQUE (episode_id)

Table: show_daily_downloads_stitched    -- materialized by queries, or a VIEW; see queries/
  (implemented as SQL VIEW joining spotify_show_daily [< migration_date] with
   SUM(megaphone_episode_daily) [>= migration_date], each row carrying source label)

Table: metric_definitions
  platform: TEXT NOT NULL, metric_name: TEXT NOT NULL,
  definition_text: TEXT NOT NULL, unit_label: TEXT NOT NULL,
  valid_from_date: TEXT NOT NULL
  -- seeded rows include: spotify/plays ≥30s valid_from 2026-06-11; megaphone/downloads IAB;
  -- show/migration_boundary 2024-04-01 (annotation source of truth, NOT hardcoded in charts)

Table: ingestion_batches
  id: INTEGER PRIMARY KEY
  source: TEXT NOT NULL                 -- megaphone_api | megaphone_export | youtube | spotify | csv_backfill
  method: TEXT NOT NULL                 -- api | connector_pull | browser_export | csv_backfill
  file_name: TEXT                       -- for backfills
  started_at: TEXT NOT NULL, row_count: INTEGER, notes: TEXT
  # Phase-1 drift-remediation amendment (2026-07-02): migration 004 adds
  #   content_hash: TEXT                 -- nullable; SHA-256 of the raw file bytes
  # for re-import change detection (an unchanged file re-import is a no-op; a
  # changed file re-imports). Added by a concurrent Phase-1 task; design trusted.

Table: raw_import_staging
  id: INTEGER PRIMARY KEY
  batch_id: INTEGER NOT NULL REFERENCES ingestion_batches(id)
  source_file: TEXT NOT NULL
  row_number: INTEGER NOT NULL
  raw_json: TEXT NOT NULL               -- untouched row as JSON object of strings

Table: sync_runs
  id: INTEGER PRIMARY KEY
  source: TEXT NOT NULL
  started_at: TEXT NOT NULL, finished_at: TEXT,
  status: TEXT NOT NULL                 -- success | failed | partial
  rows_written: INTEGER, error_type: TEXT, error_message: TEXT,
  suggested_action: TEXT                -- shown verbatim in the health banner

migration_scripts: lib/db/migrations/
```

#### Internal API Changes

```yaml
# Next.js route handlers (read-only; consumed by the dashboard pages)
Endpoint: Stitched show timeline
  Method: GET
  Path: /api/show/timeline?from=YYYY-MM-DD&to=YYYY-MM-DD
  Response:
    success:
      points: [{date, value, source: "spotify_pre_migration"|"megaphone_post_migration", unit}]
      annotations: [{date, kind: "migration"|"spotify_plays_definition", label}]

Endpoint: Episode metrics bundle
  Method: GET
  Path: /api/episodes/{id}/metrics?window=7d|30d|90d|all
  Response:
    success:
      tiles: {listens, views, streams, unique_listeners, completion_rate, avg_listen_time,
              first_7_days}            # first_7_days always publish-anchored (PRD F3/F4)
      daily: [{date, listens, views, streams}]
      launch: {day1, day2, day3, week1, pre_migration: bool}
      distribution: [{platform, value, unit, share, avg20, delta_pct}]
      engagement: [{metric, value, source_tag, last_updated}]
      availability: {youtube: bool, spotify: bool, megaphone: bool}  # drives "Not available" states

Endpoint: Sync health
  Method: GET
  Path: /api/health
  Response:
    success:
      feeds: [{source, last_success_at, status: green|amber|red, error_message, suggested_action}]

Endpoint: Match review actions
  Method: POST
  Path: /api/review/{linkId}
  Request: {action: "confirm"|"reject", episode_id: int (when confirming a different target)}
  Response: {success: {updated_link}}
```

#### Application Data Models

```pseudocode
ENTITY: Episode (NEW)
  FIELDS: (see schema — episodes table is authoritative)
  BEHAVIORS:
    normalizedTitle(): strip "^\d+\.\s*" prefix, lowercase, collapse punctuation/whitespace
    isDateReliable(): release_date_status == 'known'

ENTITY: SyncRun (NEW)
  BEHAVIORS:
    freshnessStatus(now): green (<48h) | amber (48-72h) | red (>72h)  # PRD F2 thresholds

ENTITY: MetricSeries (NEW, in lib/metrics/)
  BEHAVIORS:
    gapsVsZeros(syncCoverage): a date renders 0 only if a successful run covered it; else gap
    annotationsInRange(from, to): reads metric_definitions — never hardcoded dates
```

#### Integration Points

```yaml
# Inter-Component Communication
- from: pullers (Python)
  to: dashboard (Next.js)
    - protocol: shared SQLite file (WAL) — pullers write, app reads
    - endpoints: n/a (schema is the contract; migrations are versioned)
    - data_flow: "All metric tables + sync_runs"

- from: launchd
  to: orchestrator.py
    - protocol: process invocation, daily schedule + run-on-wake semantics
    - data_flow: "Trigger only; all state in SQLite"

# External System Integration
Megaphone_REST:
  - integration: "Daily metadata sync; validates episode inventory (574 eps)"
  - critical_data: [episode ids, guids, titles, pubdates, spotifyIdentifier]
  # Phase-1 drift-remediation amendment (2026-07-02): spotifyIdentifier is stored at
  # SHOW level only (→ shows.spotify_show_id); the per-episode spotifyIdentifier value is
  # deliberately UNSTORED — Spotify episode identity belongs to the Matcher (fuzzy
  # title+date on the ID-less Spotify export), and the API still carries it if the
  # Matcher ever needs an exact per-episode ID.
Megaphone_Dashboard_Export:
  - integration: "Playwright: login (stored session) → Report Builder → daily-granularity CSV → staging → upsert"
  - critical_data: [per-episode daily downloads]
YouTube:
  - integration: "playlistItems for mapping; reports.query per day + per-episode retention loop; reach-report job pickup"
  - critical_data: [views, watch time, engagement, retention, impressions+CTR]
Spotify_Connector:
  - integration: "Daily trailing-window calls; CredentialsExpired → red health + re-capture instructions"
  - critical_data: [streams, starts/completions, listeners, followers, performance payload]
```

### MECE Check: Interfaces & Data Models
- [x] No two interfaces serve the same consumer-to-provider path
- [x] All component-to-component and component-to-external paths documented
- [x] Each entity owns a distinct slice (per-platform daily tables; identity only in episodes/episode_platform_link; health only in sync_runs)
- [x] All data referenced in interfaces and acceptance criteria is modeled

### Implementation Examples

#### Example: Stitched timeline query (the signature feature)

**Why this example**: the migration stitch is the one query where a subtle mistake silently misleads both users. Column names below match migration 001 exactly.

**Schema reference:** `spotify_show_daily(show_id, metric_date, plays, audience, ingestion_batch_id)`, `megaphone_episode_daily(episode_id, metric_date, downloads, ingestion_batch_id)`, `episodes(id, show_id, ...)`, `metric_definitions(platform, metric_name, definition_text, unit_label, valid_from_date)`. There is NO `downloads` column on `spotify_show_daily` (it stores `plays`) and NO show-level Megaphone table (post-migration show totals are summed from episode rows).

```sql
-- VIEW: show_daily_downloads_stitched
-- boundary date comes from metric_definitions (platform='show', metric_name='migration_boundary')
WITH boundary AS (
  SELECT valid_from_date AS b FROM metric_definitions
  WHERE platform = 'show' AND metric_name = 'migration_boundary'
)
SELECT s.show_id, s.metric_date,
       s.plays          AS value,
       'spotify_pre_migration'  AS source,
       'Spotify plays'          AS unit_label
FROM spotify_show_daily s, boundary
WHERE s.metric_date < boundary.b
UNION ALL
SELECT e.show_id, m.metric_date,
       SUM(m.downloads) AS value,
       'megaphone_post_migration' AS source,
       'Megaphone downloads (IAB)' AS unit_label
FROM megaphone_episode_daily m
JOIN episodes e ON e.id = m.episode_id, boundary
WHERE m.metric_date >= boundary.b
GROUP BY e.show_id, m.metric_date;
```

**Traced walkthrough** (boundary = 2024-04-01):
- Row `spotify_show_daily(show 1, 2023-06-15, plays=1200)` → date < boundary → emitted as `(2023-06-15, 1200, spotify_pre_migration, "Spotify plays")`.
- Rows `megaphone_episode_daily(ep 12, 2024-06-15, downloads=800)` and `(ep 13, 2024-06-15, downloads=400)` → date ≥ boundary → summed → `(2024-06-15, 1200, megaphone_post_migration, "Megaphone downloads (IAB)")`.
- Row `spotify_show_daily(show 1, 2024-06-15, plays=300)` → date ≥ boundary → **excluded** from the stitched view (post-migration Spotify plays are engagement detail on the episode pages, never double-stitched into the downloads timeline).

**Edge cases:** no rows for a date → the date is absent from the view; the chart layer distinguishes "absent + sync covered it" (true zero) from "absent + no sync coverage" (gap) using `sync_runs` — never render a fabricated 0. NULL `audience` is irrelevant to this view. Dates exactly equal to the boundary belong to Megaphone (>=).

#### Example: Trailing-window self-healing pull

**Why this example**: this is the mechanism that makes laptop-sleep harmless (CON-1) and late-finalizing platform numbers self-correct.

```python
# pullers/common.py
WINDOW_DAYS = 14  # > longest platform finalization lag (72h) + generous sleep allowance

def pull_window(last_success_date: date | None, today: date) -> tuple[date, date]:
    """Always re-fetch a trailing window; never assume yesterday's run happened.
    Upserts make overlap free; gaps close automatically on the next wake."""
    start = today - timedelta(days=WINDOW_DAYS)
    if last_success_date is None:                    # first run / recovery
        start = min(start, today - timedelta(days=90))
    return (start, today)

# every puller ends with:
#   UPSERT rows ON CONFLICT(episode_id, metric_date) DO UPDATE  ← re-pulls overwrite, never duplicate
#   INSERT INTO sync_runs(source, status, rows_written, error_type, error_message, suggested_action)
```

#### Example: Episode matcher confidence ladder

**Why this example**: Spotify rows have no ID (name+releaseDate only) — this codifies "never silently mis-join" (PRD Feature 1, Scenario 2).

```python
def match_spotify_row(name: str, release_date: date, episodes: list[Episode]) -> MatchResult:
    nt = normalize_title(name)                       # same rules as episodes.normalized_title
    exact = [e for e in episodes if e.normalized_title == nt
             and e.is_date_reliable() and abs(e.release_date - release_date) <= timedelta(days=1)]
    if len(exact) == 1:
        return MatchResult(episode=exact[0], method="fuzzy_title_date", confidence=0.95)
    candidates = [e for e in episodes if abs(e.release_date - release_date) <= timedelta(days=1)
                  and e.is_date_reliable()]
    scored = [(e, title_similarity(nt, e.normalized_title)) for e in candidates]
    best = max(scored, key=lambda x: x[1], default=None)
    if best and best[1] >= 0.90 and is_unique_best(scored, margin=0.05):
        return MatchResult(episode=best[0], method="fuzzy_title_date", confidence=best[1])
    return MatchResult(episode=None, needs_review=True)   # review queue, excluded from blends
```

#### Test Examples as Interface Documentation

```python
def test_megaphone_number_parsing():
    """Real export fixture: comma-formatted strings must parse."""
    row = load_fixture("megaphone/Custom report 2024-01-01 - 2026-07-01.csv")[0]
    assert parse_megaphone_int(row["DOWNLOADS"]) == 24965      # from "24,965"

def test_epoch_zero_release_date_is_unknown():
    """Apple episode 249 artifact: 1969-12-31 → unknown, excluded from date logic."""
    ep = ingest_apple_row(fixture_row(episode_number=249))
    assert ep.release_date is None and ep.release_date_status == "unknown_artifact"

def test_backfill_idempotent():
    run_backfill(all_samples); counts1 = table_counts()
    run_backfill(all_samples); assert table_counts() == counts1   # PRD F1 idempotency AC
```

## Runtime View

### Primary Flow

#### Primary Flow: Daily sync (unattended)
1. launchd fires the daily job (or on wake, if the Mac slept through the scheduled time)
2. Orchestrator computes each source's trailing window from `sync_runs`
3. Pullers run sequentially: Megaphone API (metadata) → Megaphone export (Playwright CSV) → YouTube → Spotify
4. Each puller upserts rows + writes its `sync_runs` heartbeat
5. On any failure: typed error + suggested action recorded; macOS notification fires; remaining pullers still run
6. Dashboard reflects new data and per-feed freshness on next page load

```mermaid
sequenceDiagram
    participant LD as launchd
    participant OR as Orchestrator
    participant MP as Megaphone Pullers
    participant YT as YouTube Puller
    participant SP as Spotify Puller
    participant DB as SQLite

    LD->>OR: daily trigger (or on wake)
    OR->>DB: read last_success per source
    OR->>MP: pull trailing window
    MP->>DB: upsert + sync_runs
    OR->>YT: pull trailing window (+retention loop, reach pickup)
    YT->>DB: upsert + sync_runs
    OR->>SP: pull trailing window
    SP-->>OR: CredentialsExpired (example failure)
    OR->>DB: sync_runs(status=failed, suggested_action="re-capture Spotify session")
    OR->>OR: macOS notification "Spotify sync failed - session expired"
```

#### Secondary Flow: Episode page view
1. User opens `/episodes/{id}` over Tailscale
2. Route handler executes named queries (tiles, daily, launch, distribution, engagement)
3. Availability map + sync coverage decide "Not available on this platform" vs 0 vs gap
4. Charts render with annotations from `metric_definitions`

### Error Handling

- **Invalid input** (route params): 400 with plain-language message; no stack traces to UI.
- **Network failure during pulls**: connector-level retries (Spotify lib has backoff built in; others use 3× exponential); after final failure → `sync_runs` failed row + notification; dashboard shows amber/red with the exact `suggested_action` (e.g., "Spotify session expired — run: npm run capture:spotify").
- **Business-rule violations** (ambiguous match, unparseable row): row quarantined (staging keeps the original), `needs_review` queue surfaces it; never silently dropped or guessed.
- **Partial sync**: sources are independent; one failure never blocks others (status=partial at orchestrator level).

### Complex Logic

```
ALGORITHM: Gap-vs-zero rendering (PRD F2 AC-4)
INPUT: date range D, metric rows R, sync_runs S for the source
OUTPUT: per-date render decision

1. FOR each date d in D:
2.   IF exists row in R at d           -> render value
3.   ELSE IF exists success run in S whose window covered d -> render 0 (true zero)
4.   ELSE                              -> render gap marker (no data; do not fabricate 0)
```

## Deployment View

- **Environment**: Gus's Mac only. Next.js production build served locally; pullers run from the same checkout; SQLite file lives in `data/db/`.
- **Configuration**: `.env` (git-ignored): MEGAPHONE_API_TOKEN, GOOGLE_OAUTH_CLIENT_ID/SECRET/REFRESH_TOKEN, SPOTIFY_SP_DC, SPOTIFY_SP_KEY, MEGAPHONE_DASHBOARD_STORAGE_STATE path, SHOW ids. FileVault on (verify once).
- **Dependencies**: Node 22 LTS or newer (validated on v22.20.0; better-sqlite3 per ADR-2 is version-agnostic here — Phase-1 drift-remediation amendment 2026-07-02), Python 3.12+ via uv, Playwright Chromium, PM2, Tailscale app (both users).
- **Performance**: trivial load (2 users). Targets in Quality Requirements.
- **Scheduling (verified 2026-07-01, research-localmac)**: daily sync = **LaunchAgent** (`~/Library/LaunchAgents/`, user context — required for Keychain/user-file access) with `StartCalendarInterval`. Apple-documented semantics: job missed during SLEEP runs on wake (multiple misses coalesce into one run); missed while POWERED OFF does not run until the next scheduled time — the 14-day trailing window absorbs both. Plists use absolute paths and set PATH explicitly (launchd inherits a minimal environment).
- **App persistence**: Next.js server supervised by **PM2**, installed into launchd via `pm2 startup launchd` + `pm2 save` (survives reboot; restart-on-crash; `pm2 logs`/`pm2 monit` for diagnosis). Operational rule: after any change to the PM2 process list, re-run `pm2 save` or a reboot restores an empty list.
- **Database runtime**: better-sqlite3, WAL mode on. **Backup**: after each daily sync, `VACUUM INTO data/backups/podcast-YYYY-MM-DD.db` (consistent single-file snapshot; keep ~30). Time Machine must back up the snapshots folder — NOT be trusted with the live WAL-mode DB (documented real-world corruption risk when .db/.db-wal/.db-shm are captured at different instants).
- **Remote access**: `tailscale serve --bg` proxying the local port; config persists in tailscaled (a system service from the Tailscale app) and auto-resumes on reboot — independent of terminal sessions. CMO: install Tailscale app, log into the tailnet (free plan: 6 users), open `https://<mac-name>.<tailnet>.ts.net` (HTTPS cert auto-provisioned). Verified 2026-07-01: serve is free-plan; **Funnel (public exposure) is paid-only** — irrelevant to us but forecloses a casual "just make it public" flip.
- **Known dependency on login state**: LaunchAgents only run within a logged-in user session. If the Mac sits at the login window (e.g., after a reboot), sync and app stall until Gus logs in. Acceptable for a daily-driver laptop; gut-checked with Gus at the ADR gate.

## Cross-Cutting Concepts

### Pattern Documentation

```yaml
- pattern: docs/research/platform-data-access.md (target metrics mapping)
  relevance: CRITICAL
  why: "The metric→source contract every puller and chart implements"
- pattern: docs/patterns/puller-contract.md (NEW — to be written at implementation)
  relevance: HIGH
  why: "Trailing window + upsert + heartbeat + typed errors: identical shape for all four sources"
```

### User Interface & UX

- **Information Architecture**: two pages + review queue. Show overview (`/`) = CMO landing: stitched timeline, aggregate KPIs, platform mix, recent episodes. Episode page (`/episodes/{id}`) = the four Flightcast reference panels. Health banner persistent on both.
- **Design System**: arrives from Gus's Claude Design project via design-sync; components land in `components/`. Charts: Recharts (v3), matching shadcn/ui conventions for design-sync compatibility.
- **Interaction Design**: date-range selector (with the PRD's publish-anchored exceptions), metric chips on trend charts, hover tooltips carrying unit labels + source, review-queue confirm/reject.
- **State Management**: server components + route handlers; no client state library (read-only app).
- **Feedback**: skeleton loading, per-feed freshness chips, gap markers visually distinct from zero.
- **Accessibility**: color-blind-safe series palette; all annotations carry text labels, not color alone (dataviz skill guidance applies at implementation).

### System-Wide Patterns

- **Security**: tailnet membership = access control (no public exposure); secrets in `.env` + Playwright storageState file, both git-ignored, chmod 600; YouTube scope yt-analytics.readonly ONLY (never monetary); leak responses documented per credential (security report 2026-07-01).
- **Error Handling**: typed error taxonomy (AuthExpired / UpstreamChanged / ParseFailure / NetworkTransient) — every runtime error maps to one, each with a suggested_action string that the health UI shows verbatim.
- **Performance**: pre-aggregated daily tables; indexes on (episode_id, metric_date); no live external calls in any page render (pullers are the only writers/fetchers).
- **Logging/Auditing**: structured JSON logs to `logs/` (rotated) + sync_runs in DB; every metric row traceable via ingestion_batch_id (PRD provenance requirement).

## Architecture Decisions

- [x] **ADR-1 Hosting: all-local on Gus's Mac + $0/month**: run app, DB, and pullers on the laptop.
  - Rationale: Gus's explicit decision (2026-07-01) after the availability trade-off was explained; zero cost; secrets never leave the machine.
  - Trade-offs: dashboard and pulls unavailable during sleep/off; mitigated by self-healing windows and run-on-wake scheduling.
  - User confirmed: **Confirmed (2026-07-01, PRD gate)**

- [x] **ADR-2 Database: SQLite (single file, WAL) accessed by both runtimes**: better-sqlite3 in the app (chosen over Node's built-in `node:sqlite`, which is Release Candidate but not yet Stable as of Node 24.15), Python sqlite3 in pullers.
  - Rationale: zero-ops local file fits CON-1/CON-2; volumes are tiny (low-millions of rows worst case); WAL lets the dashboard read while pullers write; daily `VACUUM INTO` snapshots give guaranteed-consistent backups.
  - Trade-offs: backups are our own daily snapshots, not managed (Time Machine cannot be trusted with the live WAL files — verified corruption risk); if hosting ever moves to cloud, a Postgres migration is a known, mechanical lift.
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

- [x] **ADR-3 App framework: Next.js 16 (App Router), self-hosted production build**
  - Rationale: Claude Design hands off React; Next.js is the boring, battle-tested default with route handlers for the internal API; self-hosting is one `npm run build && next start`.
  - Trade-offs: heavier than a static SPA; accepted for design-sync compatibility and one-framework simplicity.
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

- [x] **ADR-4 Scheduling: launchd LaunchAgent with StartCalendarInterval + trailing-window self-healing pulls**
  - Rationale: Apple-documented wake behavior (missed-while-asleep jobs run on wake, coalesced) is exactly the laptop-friendly semantics we need — better than cron or an in-process Node scheduler, which drop missed runs; LaunchAgent (not Daemon) for Keychain/user-context access; combined with 14-day trailing windows + upserts, sleep and missed runs self-correct. Verified 2026-07-01.
  - Trade-offs: macOS-only (fine — CON-1); runs only while logged into the user session (login-window stalls until next login — acceptable on a daily-driver laptop).
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

- [x] **ADR-5 Puller runtime: Python (uv) reusing openpodcast/spotify-connector; dashboard stays TypeScript**
  - Rationale: the maintained Spotify connector is Python — reusing it directly (vs re-implementing its cookie→token dance in TS) is the single biggest reliability win for the most fragile feed; Playwright and CSV parsing are first-class in Python; SQLite is the clean contract between the two runtimes.
  - Trade-offs: two languages in one repo; accepted because the boundary is a database file, not an API, and each side stays idiomatic and simple.
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

- [x] **ADR-6 Megaphone downloads via Playwright automation of Report Builder (stored session)**
  - Rationale: only non-agency path (CON-3); no direct export URL exists; UI automation with a persisted session is the fallback the integration research validated.
  - Trade-offs: most fragile piece of the stack (breaks on dashboard redesigns; possible 2FA wrinkle — checked at spike); loud failures + staging make breakage visible and recoverable. The agency scheduled-email option remains documented as a one-line-ask upgrade if Gus ever reverses the no-asks rule.
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

- [x] **ADR-7 YouTube: official Analytics+Data APIs with the OAuth app published to Production; Reporting API only for impressions/CTR**
  - Rationale: kills the 7-day token expiry (verified); playlistItems (1 unit) for episode mapping; reach reports are the only impressions source.
  - Trade-offs: impressions/CTR lag ~48h behind other metrics (labeled in UI per PRD F6 AC-2); retention requires a per-episode query loop (cheap at 1 unit/call).
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

- [x] **ADR-8 Access: Tailscale tailnet-only (tailscale serve) — no public URL, no app login**
  - Rationale: verified 2026-07-01 — serve is included in the free plan (6 users), persists across reboots via tailscaled, auto-provisions HTTPS; the dashboard is never exposed to the internet, so tailnet membership IS the auth (simplest sane option per security research); CMO does a one-time Tailscale install + login and uses a stable https://<mac-name>.<tailnet>.ts.net URL.
  - Trade-offs: CMO must have Tailscale running to view; no access from arbitrary devices. Note: Funnel (public exposure) is now paid-only, so "just make it public later" would require either a paid plan or the Cloudflare fallback — documented, not built.
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

- [x] **ADR-9 Schema: per-platform daily metric tables (no unified metrics table)**
  - Rationale: enforces CON-5 structurally — units can't blend by accident; each platform's columns match what it actually provides; queries stay simple and debuggable (CON-2).
  - Trade-offs: cross-platform views need explicit UNION/JOIN queries (deliberate: blending must be a visible, labeled act).
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

- [x] **ADR-10 Backfill: append-only raw staging + typed upserts + batch provenance on every row**
  - Rationale: PRD requires idempotent re-runs and per-number traceability; staging lets parsing bugs be fixed and re-run without re-exporting from platforms.
  - Trade-offs: storage duplication (raw + typed) — trivial at this scale.
  - User confirmed: **Confirmed (2026-07-01, ADR gate)**

## Quality Requirements

- **Performance**: dashboard pages interactive < 2s on the local network; full daily sync < 15 min including the Playwright export; per-episode retention loop ≤ 1 API unit × 574 episodes stays far under YouTube's 10k/day quota.
- **Usability**: both users reach any PRD view within 2 clicks of landing; freshness always visible without navigation; all failure states readable by a non-coder (plain language + suggested action).
- **Security**: no public network exposure; secrets git-ignored with 600 perms; YouTube scope read-only-analytics only; per-credential leak-response documented.
- **Reliability**: ≥95% of days all-green freshness (PRD KPI); zero silent staleness (every stale feed visibly amber/red); backfill re-runs byte-identical (idempotency test in CI).

## Acceptance Criteria

**Main Flow Criteria: [PRD F1 — stitched timeline]**
- [ ] THE SYSTEM SHALL render the show timeline as Spotify plays before the migration boundary and summed Megaphone downloads on/after it, each point labeled with source and unit, with the boundary date read from `metric_definitions`.
- [ ] WHEN a rendered range crosses the migration boundary or 2026-06-11, THE SYSTEM SHALL display the corresponding annotation from `metric_definitions`.

**Main Flow Criteria: [PRD F2 — refresh + health]**
- [ ] WHEN the daily sync completes for a source, THE SYSTEM SHALL write a `sync_runs` row and reflect freshness (green <48h, amber 48–72h, red >72h) on every page.
- [ ] WHEN the Mac wakes after sleeping through a scheduled sync, THE SYSTEM SHALL run the sync on wake and re-cover the trailing window such that missed days are filled without duplicates.
- [ ] IF a puller fails, THEN THE SYSTEM SHALL record error_type + suggested_action, notify via macOS notification, and continue with remaining sources.

**Main Flow Criteria: [PRD F3/F4/F5 — episode views]**
- [ ] WHEN the global timeframe changes, THE SYSTEM SHALL recompute window-relative tiles while publish-anchored values (First 7 Days, launch panel) remain unchanged.
- [ ] THE SYSTEM SHALL compute launch checkpoints (Day 1/2/3/Week 1) cumulatively from each episode's publish date, and display "launch data not available for pre-migration episodes" where applicable.
- [ ] THE SYSTEM SHALL compute platform benchmarks as trailing-20-full-length-episode averages per platform and label the window in the UI.

**Error Handling Criteria: [PRD F1/F2 edge cases]**
- [ ] IF a date has no metric row AND no successful sync covered it, THEN THE SYSTEM SHALL render a gap marker, never a zero.
- [ ] IF an episode-platform match is below confidence threshold or ambiguous, THEN THE SYSTEM SHALL queue it for review and exclude it from cross-platform blends until resolved.
- [ ] IF a source row has an epoch-zero/unparseable date, THEN THE SYSTEM SHALL store release_date_status='unknown_artifact' and exclude the episode from date-based logic.

**Edge Case Criteria: [PRD F3/F6]**
- [ ] WHILE an episode exists on some platforms only, THE SYSTEM SHALL show "Not available on this platform" for the others (never 0).
- [ ] THE SYSTEM SHALL exclude YouTube Shorts from all episode metrics via the mapping filter (playlist membership; duration guard as backstop).
- [ ] WHEN impressions/CTR lag behind other YouTube metrics, THE SYSTEM SHALL display their own last-updated date.

### MECE Check: Acceptance Criteria
- [x] Each EARS criterion specifies a unique system behavior
- [x] Every PRD acceptance criterion has a corresponding EARS criterion (traced per feature above)
- [x] Happy path, error handling, and edge cases covered per component

## Risks and Technical Debt

### Known Technical Issues
- Spotify `performance()` payload shape unverified (spike pending) — retention Feature 9 is contingent (PRD already classifies it Should-Have with YouTube-only fallback).
- Megaphone dashboard 2FA status unknown for Gus's login — checked at spike; if 2FA is enforced, the capture flow needs a manual-code step during session refresh (not during routine runs).
- "Unique listeners" (YouTube Monthly Audience) likely unavailable via API — the unique-listeners tile may be Spotify-only or omitted; resolved during implementation against live API.

### Technical Debt
- None yet (greenfield). Debt intentionally accepted at design time: two-runtime repo (ADR-5) and Playwright UI automation (ADR-6) — both documented with mitigations.

### Implementation Gotchas
- Megaphone CSV: comma-formatted integers, "NNN. " title prefixes, "December 23, 2024" date format.
- Spotify CSV: UTF-8 BOM, M/D/YYYY dates, no episode ID column.
- Spotify connector `impressions(kind="total"|"faceted")` requires an exactly-29-day range (library enforces).
- YouTube retention report: exactly one video per query — loop, don't batch.
- Post-migration Spotify plays must NEVER enter the stitched downloads view (double-count guard; see traced walkthrough).
- Total Plays tile is gated on the additivity validation (PRD assumption): confirm Megaphone daily downloads and Spotify daily plays are disjoint before shipping the summed tile.
- launchd plist paths must be absolute; jobs inherit a minimal PATH (this bit us in-session: `command not found: curl` — set PATH explicitly in the plist/env).
- Time Machine + live WAL-mode SQLite = documented corruption risk. Back up only the `VACUUM INTO` snapshots; never rely on TM copies of the live .db/.db-wal/.db-shm trio.
- `pm2 save` must be re-run after any PM2 process-list change, or a reboot restores an empty list (app silently not running).
- Megaphone dashboard session lifetime is UNVERIFIED (no public docs; typical Rails apps expire on browser close unless configured longer) — measure empirically at the spike: capture storageState, retest after several days.
- Headless Chromium under launchd: works in a LaunchAgent on a logged-in laptop; if it ever fails under launchd but succeeds in Terminal, check the launchd session-context (WindowServer/Aqua) distinction first.
- Megaphone export script must detect a redirect back to /users/sign_in and fail loudly ("session expired — re-run capture") rather than producing an empty CSV.

## Glossary

### Domain Terms

| Term | Definition | Context |
|------|------------|---------|
| Downloads (Megaphone) | IAB-standard file-download count across ALL listening apps | Post-migration backbone metric |
| Plays (Spotify) | Listens/watches ≥30 seconds (since 2026-06-11; previously different) | Pre-migration backbone + episode detail |
| Streams (Spotify) | Spotify's per-episode stream count from the connector | Episode tiles |
| Views (YouTube) | YouTube video view count | Episode tiles |
| Migration boundary | ~April 2024 hosting move (Anchor/Spotify → Megaphone) | Stitching + annotations |
| Launch window | Day 1/2/3/Week 1 cumulative performance after publish | F4, day-level by decision |
| Stitched timeline | Continuous show-level series across the migration | F1, the signature feature |

### Technical Terms

| Term | Definition | Context |
|------|------------|---------|
| Trailing-window pull | Re-fetching the last N days every run instead of "yesterday" | Self-healing after sleep; late-finalizing data |
| Upsert | Insert-or-update on a natural key | Idempotency everywhere |
| WAL | SQLite Write-Ahead Logging — concurrent read while writing | Dashboard reads during syncs |
| storageState | Playwright's persisted browser session (cookies/localStorage) | Megaphone dashboard login reuse |
| sp_dc / sp_key | Spotify long-lived session cookies (~1 year) | Spotify connector auth |
| Tailnet | Private Tailscale network between enrolled devices | Access control (ADR-8) |
| launchd | macOS's native service/job scheduler | Daily sync + app persistence |
| EARS | Easy Approach to Requirements Syntax | Acceptance criteria format |

### API/Interface Terms

| Term | Definition | Context |
|------|------------|---------|
| reports.query | YouTube Analytics API targeted query endpoint | Daily metrics + retention |
| channel_reach_basic_a1 | YouTube Reporting API job type carrying impressions/CTR | youtube_reach_daily |
| elapsedVideoTimeRatio / audienceWatchRatio | YouTube retention curve dimensions/metrics | youtube_retention_curve |
| Report Builder | Megaphone dashboard's custom-report + CSV export UI | Playwright target |
| sync_runs | Heartbeat table: one row per puller run | Health banner + gap-vs-zero logic |
