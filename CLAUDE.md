# Podcast Analytics Dashboard

## What this project is

A single unified dashboard that combines podcast analytics from four platforms — Apple Podcasts
Connect, Spotify for Creators, Megaphone, and YouTube — so Gus can understand performance across
the shows he manages without visiting four separate dashboards.

## Current status (2026-07-01)

**Phase 0 discovery in progress.** Platform data-access research done and Megaphone API
access VALIDATED (see `docs/research/platform-data-access.md` for endpoints, IDs, and the
sample-data inventory). Kickoff decisions made by Gus:

1. **Scope:** ONE focus show — **The ONE Thing** (Keller Podcast Network), migrated to
   Megaphone ~April 2024. Its download data is FRAGMENTED: early history lives in Spotify
   for Creators (Anchor-era hosting), post-migration data lives in Megaphone. Stitching
   these into one continuous view is a core requirement.
2. **Audience:** Gus + his CMO. Two personas: producers/operators (content decisions,
   episode-level performance) and executives (growth trends, KPIs). Needs to be shareable
   between two people — simple auth/hosting, not client-grade.
3. **Design:** Claude Design runs as a parallel track — Gus iterates on look-and-feel at
   claude.ai/design with his reference images; hands off via design-sync when ready.
4. **Access:** Gus has admin on Apple, Spotify, YouTube. On Megaphone he has an API token
   but NOT admin (agency owns the account) — token's role scope determines what we can pull.

**Scope decisions (Gus, 2026-07-01):** Build to closely match the Flightcast reference screens
(`references/flightcast-*.png`). Three data feeds only: Megaphone downloads (host-side, covers
Apple/RSS consumption), YouTube API, Spotify connector. Apple engagement metrics are OUT of
scope (Flightcast ignores them too). Zero agency dependencies by design — nothing may require
action on the agency-owned Megaphone account, so no S3 Metrics Export; launch curves are
day-level (Day 1/2/3, Week 1), not hourly.
Megaphone analytics come via automated dashboard-export pulls.

**PRD approved 2026-07-01** (spec 001, all clarifications resolved): hosting = **free on
Gus's Mac** (availability trade-off accepted — pulls self-heal via trailing-window fetches;
CMO access via private network e.g. Tailscale); Gus designs BOTH show-level and episode-level
pages in Claude Design; benchmark = trailing 20 episodes; YouTube Shorts excluded from
episode metrics; show history starts 2017-01-02 (existed nowhere before 2018 on other
platforms); retention curves = Should-Have pending Spotify spike. Current phase: **Solution
design**. Still pending from Phase 0: Spotify connector spike, YouTube OAuth setup — both
validate solution-design assumptions.

`references/` = Gus's dashboard inspiration images. `data/samples/` = manual platform
exports for field inspection (git-ignored). `.env` = Megaphone API token (git-ignored).

## Architecture direction (not yet decided, from research)

- Megaphone (current host) = source of truth for downloads across ALL listening apps, but
  only from the migration date forward; Spotify for Creators holds the earlier history.
  YouTube via official Analytics API. Apple + Spotify have NO analytics APIs — they need
  CSV-export automation or unofficial connectors (enrichment layer, allowed to be more fragile
  than the backbone).

## Critical Technical Gotchas

- **Apple and Spotify have NO official analytics APIs.** Do not design against imagined endpoints.
  Apple's API is publishing-only and explicitly excludes analytics. Verified 2026-07-01; sources in
  `docs/research/platform-data-access.md`.
- **Spotify redefined "plays" on 2026-06-11** (now ≥30s of listening). Historical Spotify metrics
  have a step-change at that date; the dashboard must annotate or normalize it.
- **Megaphone analytics are NOT in its REST API** — they come via dashboard CSV exports or the
  Metrics Export Service (daily IABv2 JSON to a customer-owned S3 bucket, org-level setup via
  support → requires the agency). The API token is scoped to one user role + one organization.
- **Megaphone API base URL is `cms.megaphone.fm`** — cp.megaphone.fm from older docs/libraries
  is DEAD (NXDOMAIN). Rate limit 60 req/min. Gus's token = role `podcast_viewer`, sees ONLY
  The ONE Thing; `/api/search/episodes` is the reliable listing path (network listing 403s).
- **Metric semantics differ per platform and must never be summed naively:** Spotify "plays"
  (≥30s, since 2026-06-11) ≠ Apple "plays" ≠ Megaphone "downloads" (IAB).
- **Google OAuth testing-mode refresh tokens reportedly expire after ~7 days** (UNVERIFIED —
  confirm in Phase 0 before building YouTube auth). Publishing the OAuth app avoids it.
- **The focus show's download history is split across two platforms.** Spotify for Creators
  (Anchor era) holds the early data; Megaphone holds post-migration data. Never present
  Megaphone alone as "all-time downloads" — it undercounts the show's history.
- **Gus is not admin on the Megaphone account** (agency owns it). His API token is role-scoped;
  if metrics access is missing, request the specific permission from the agency rather than
  full admin.
- **Coverage credit vs recovery span (cosmetic, fix in T4.1):** `lib/metrics/gaps.ts
  coverageFromSyncRuns()` credits each successful sync with a FIXED 14-day coverage window,
  but `pullers/common.pull_window()` can fetch up to 90 days on post-outage recovery. After a
  >14-day outage, recovered zero-value days older than 14 days render as "gap" instead of "0"
  until normal windows catch up. Dates WITH data are unaffected. When building the read layer
  (T4.1), consider deriving coverage from actual pulled spans.
- **run_puller no-commit contract:** puller fetch functions passed to
  `pullers/common.run_puller()` must NOT commit — run_puller owns the transaction (atomic
  data+heartbeat commit; rollback on failure). A puller that commits internally silently
  defeats failure rollback.
- **Spotify connector base URL: the library README's `…/podcasters/v0123` is a PLACEHOLDER
  and 404s on everything.** Real base URL (sniffed from live dashboard traffic 2026-07-02):
  `https://generic.wg.spotify.com/podcasters/v0` — set via `SPOTIFY_BASE_URL` in `.env`.
  If paths break again, replay `data/sessions/spotify-storage-state.json` headless and sniff
  the dashboard's own requests (method: docs/research/spotify-connector-findings.md §3.1).
- **Spotify units: manual-CSV/DB "plays" ≡ connector `starts`, NOT `streams` (≥30s).**
  Verified digit-for-digit on 14/15 days (2026-07-02, findings §3.4) — even for dates after
  the 2026-06-11 plays redefinition. Stitching against CSV-era history must use `starts`;
  store both columns. Also: the connector's freshest day lags real-time dashboard counts
  (last-day undercount self-heals via trailing re-pull) — never alarm on a low most-recent day.
- **Playwright sync API: `time.sleep()` freezes `page.url`.** The sync API only pumps browser
  events during Playwright calls, so a poll loop of `page.url` + `time.sleep()` never sees
  navigations (validated live 2026-07-02 — it made every Megaphone capture time out AFTER a
  successful login). Wait with `page.wait_for_timeout()` instead. Polls that make a real RPC
  each pass (e.g. `context.cookies()`) are immune.
- **Gus logs into Megaphone via Spotify SSO**, so "URL left /users/sign_in" does NOT mean
  logged in — the flow hops through accounts.spotify.com and /users/auth/... callbacks.
  `capture_sessions.is_megaphone_logged_in()` (cms.megaphone.fm outside /users/, confirmed by
  a fresh dashboard load) is the correct signal for any future Megaphone-dashboard automation.
- **`npm run health`'s `fix:` line only appears when the last run FAILED** (`pullers/health.py`:
  prints only `if status == "failed" and suggested_action`). A source that's red/STALE from pure
  staleness (last run succeeded but nothing synced 72+ hours — e.g. the launchd job stopped
  firing) shows NO fix line. "No fix line" ≠ "nothing to do" — it means check whether the job
  itself is running (`launchctl list | grep com.gus.podcast-sync`). Runbook §1/§6 cover this.
- **`npm run validate`'s e2e stage FAILS if a dev server is already running** — Next.js 16
  refuses to boot a second `next dev` in the same project dir ("Another next dev server is
  already running", exit 1 after ~2min of timeouts per test). Stop any running dev server
  (`lsof -iTCP:3000`) before validating; restart it after. Cost us a red validate 2026-07-03.
- **`*_episode_total` tables are FROZEN backfill snapshots (through 2026-07-01) — never read
  them for lifetime numbers.** Nightly sync only updates the `*_daily` tables, which cover
  each episode's entire life and match the snapshots within 0.2%. Lifetime = summed daily via
  `lib/metrics/lifetime.ts` (Spotify plays ≡ daily `starts`). Only `audience_size` still comes
  from the snapshot (no daily equivalent). Windowed vs-T20 deltas must be AGE-MATCHED
  (`ageMatchedDownloadsBenchmark`) — comparing a window slice or a young episode's total to
  lifetime medians reads as fake "-80..-98%" (the 2026-07-03 T20 bug).
- **There is NO automated database-restore script** — only `scripts/backup_db.py` (backup +
  `--verify` of the newest snapshot). Restore = manually copy a `data/backups/podcast-*.db`
  snapshot over `data/db/podcast.sqlite` (snapshots are standalone `VACUUM INTO` files, no
  -wal/-shm siblings needed; format validated by `tests/test_backup.py::
  test_restore_from_snapshot_opens_clean`, but the live swap-into-place has never been
  rehearsed). Don't hunt for a `restore` command; follow runbook §5.
