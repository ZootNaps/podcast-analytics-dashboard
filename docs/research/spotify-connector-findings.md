# Spotify Connector — Spike Findings (T3.1)

**Status: SPIKE COMPLETE 2026-07-02 — connector viability CONFIRMED; Feature 9 retention = IN.**
Section 1 is verified library research (web + library source). Section 2 lists what the live spike
had to answer. Section 3 holds the live results and verdicts (all §2 questions resolved).

---

## 1. Pre-spike library research (verified 2026-07-02)

### Library identity & health

| Fact | Value | Source |
|---|---|---|
| Library | openpodcast/spotify-connector | https://github.com/openpodcast/spotify-connector (accessed 2026-07-02) |
| PyPI package | `spotifyconnector` | https://pypi.org/project/spotifyconnector/ (accessed 2026-07-02) |
| Latest release | v0.8.3, 2026-05-04 (confirmed via GitHub Releases API + PyPI JSON API) | same |
| Maintenance | Active — last push 2026-05-04 (migrated to uv), not archived, 0 open issues | GitHub, accessed 2026-07-02 |
| Python compat | `requires-python >=3.10`, no upper bound → 3.12 OK on paper (no explicit 3.12 CI matrix seen — minor UNVERIFIED) | repo pyproject.toml |
| Deps | requests, loguru, PyYAML, tenacity | repo pyproject.toml |
| Rebrand impact | None reported. podcasters.spotify.com still 302-redirects to creators.spotify.com (curl-verified 2026-07-02); connector's hardcoded `redirect_uri=https://podcasters.spotify.com` still works | curl + GitHub issues sweep |
| Alternatives | None purpose-built for authenticated creator analytics. (SpotifyScraper/Apify scrapers cover public catalog data only.) | web sweep 2026-07-02 |

### Verified API surface (read from `spotifyconnector/connector.py` source on `main`, 2026-07-02)

Class: `SpotifyConnector` (module `spotifyconnector.connector`, re-exported at package root).

Constructor — all args required, no defaults:
`SpotifyConnector(base_url, client_id, podcast_id, sp_dc, sp_key)`
- `base_url` README example: `https://generic.wg.spotify.com/podcasters/v0123`
- `client_id`: static value shared by all users: `05a1371ee5194c27860b3ff3ff3979d2` (README warns Spotify could rotate it — if auth breaks, capture live network requests to re-derive)
- `podcast_id`: our show's Spotify ID = `4uUgC03FdqlFAHkA5KmOlr` (already in DB: `shows.spotify_show_id`)

Methods (real names — note two corrections vs. the plan doc's guess list):
- `metadata(episode=None)` — show or episode metadata
- `streams(start, end=None, episode=None)` — starts/completions ("detailedStreams")
- `listeners(start, end=None, episode=None)`
- `followers(start, end=None)`
- `impressions(kind="total"|"daily"|"faceted", start=None, end=None)` — **total/faceted require an EXACTLY-29-day range (hardcoded `IMPRESSIONS_DAYS_DIFF = 29`)**
- `aggregate(start, end=None, episode=None)` — demographics (age/country/gender)
- `episodes(start, end=None, page=1, size=50, ...)` — **generator yielding episode dicts** (paginates internally); this is the episode-listing path, NOT catalog()
- `catalog()` — lists all SHOWS the user can access (trailing 30-day window), not episodes
- `performance(episode)` — GET `episodes/{episode}/performance`, no date params — **the retention candidate**
- `me()` — current user info

Exceptions (module `spotifyconnector.connector`):
- `CredentialsExpired` — raised when the auth response HTML contains `login_required` (cookies dead). The connector then poisons its internal auth state so it stops retrying (ban protection). **Never retry past this — re-capture cookies instead.**
- `MaxRetriesException` — retries exhausted
- `AuthenticationError` — malformed/unexpected auth response (e.g., state mismatch)

### Auth mechanics

- The library POSTs the `sp_dc`/`sp_key` cookies to `accounts.spotify.com/oauth2/v2/auth`
  (OAuth-PKCE-style code flow), exchanges the code at `accounts.spotify.com/api/token` for a
  Bearer token valid ~1 hour, and auto-refreshes. So the cookies are *consumed* against
  accounts.spotify.com.
- Which domain *sets* sp_dc/sp_key at login: UNVERIFIED (no first-party statement found).
  Mitigation baked into our capture tooling: after Gus logs in at creators.spotify.com, we scan
  cookies across ALL domains in the Playwright context and also persist the full storage_state.
- Cookie lifetime: "supposedly last 1 year" per a comment in the library source; corroborated by
  third-party community sources only (den.dev, spotube discussions) — **UNVERIFIED first-party**.
  Matches requirements.md's explicitly-unvalidated assumption; T3.1 starts the empirical clock.

### Playwright for Python (capture-tooling substrate)

- Latest 1.61.0 (PyPI, verified 2026-07-02). Headed login → `context.storage_state(path=...)`;
  later headless reuse via `browser.new_context(storage_state=...)` (playwright.dev/python/docs/auth).
- Headless Chromium under a macOS launchd LaunchAgent: no direct documentation/issue evidence
  either way. Known general launchd landmine: env/PATH not inherited (set `PLAYWRIGHT_BROWSERS_PATH`
  and absolute paths in the plist). Smoke-test under real launchd context belongs to T3.4, not T3.1.

## 2. What the live spike (T3.1) must still answer

1. **Does `performance()` carry the listen/retention curve?** Shape is undocumented everywhere.
   → Resolves requirements.md Feature 9 AC-2: Spotify retention in, or degrade to YouTube-only.
2. Actual JSON shapes of `streams()`, `listeners()`, `aggregate()`, `episodes()` → captured as
   fixtures for T3.2's puller tests.
3. How far back the connector's history reaches for our show (Anchor-era 2017 data visible?).
4. Whether `client_id 05a1…79d2` is still accepted (auth succeeds at all).
5. Automated numbers match the manual CSV export for a known episode/date range (validation gate).
6. Cookie-capture flow works end-to-end via `scripts/capture_sessions.py --spotify` (which domain
   the cookies appear under — recorded for posterity).

## 3. Live spike results (T3.1) — COMPLETE 2026-07-02

Gus captured the session via `npm run capture:spotify` (sp_dc 211 chars / sp_key 36 chars;
cookie-lifetime clock starts 2026-07-02). Spike run: ALL 12 CALLS OK. Fixtures in
`data/samples/spotify_connector/` (git-ignored); crash-safe run log
`logs/spotify-spike-20260702T200619036040Z.jsonl`.

### 3.1 Base URL correction (REQUIRED — the README value is a placeholder)

The README's `.../podcasters/v0123` 404s on every endpoint. Sniffing the live dashboard's own
network traffic (headless replay of the captured storage_state) revealed the real base URL:

    SPOTIFY_BASE_URL=https://generic.wg.spotify.com/podcasters/v0

Now set in `.env` (the override we built for exactly this). First spike run 404'd on all calls;
re-run after the fix was 12/12 green. `client_id 05a1371ee5194c27860b3ff3ff3979d2` confirmed
LIVE from the login flow's authorize URL — unrotated, matches the library default.

### 3.2 Retention verdict — Feature 9 = IN (Spotify curve available, superb granularity)

`performance(episode)` returns:
- `samples`: listener count for EVERY SECOND of the episode (fixture: 2,389 values for a
  2,389-second episode; `sampleRate` 1000 ms) — a full second-by-second listen curve
- `percentiles`: audience retained at the 25/50/75/95/100% marks (fixture: 71/57/48/41/37)
- `medianCompletion`: {percentage: 69, seconds: 1639}, plus `max` concurrent listeners

This exceeds Feature 9's needs (YouTube's curve is 100 sampled points; Spotify's is per-second).
**Requirements F9 AC-2 resolved: Spotify retention curve is IN — no degrade to YouTube-only.**

### 3.3 History depth — full daily series reachable via API

`streams(show)` probes: 2018-06 window → real data (495 streams/14 days); 2022-01 → real data;
2017-01 → rows of zeros (clean, no error). The connector can therefore backfill PER-EPISODE
daily history via API — richer than the show-level-only manual CSV. T3.2's backfill should pull
episode-level daily history from the API rather than relying on the CSV backbone alone.

### 3.4 CSV cross-check — PASSED, with a metric-semantics discovery

Fixture window 2026-06-17→07-01 vs `spotify_show_daily` (loaded from Gus's manual CSV export):

- **CSV "plays" ≡ API "starts"** — exact match 14/15 days. NOT the API's `streams` (≥30s) count,
  even for post-2026-06-11 dates. So the dashboard-export "plays" our DB backbone holds is the
  legacy/starts metric; the ≥30s "plays" redefinition applies to other surfaces, not this export
  field. T3.2 must store BOTH `starts` and `streams` per day and metric_definitions must name
  which one stitches against CSV history (starts).
- **One mismatch: the freshest day** (07-01: CSV 157 vs API 49 a day later) — API's most recent
  day lags behind real-time dashboard counts while Spotify batch-processes. Self-healing under
  our 14-day trailing re-pull design. **CONVERGENCE CONFIRMED 2026-07-03 (sync run #16): 07-01
  settled at 160 starts (CSV's mid-day snapshot was 157). Lag theory verified; watch closed.**

### 3.5 Odds and ends

- `episodes()` items carry `id`, `name`, `releaseDate`, `duration`, `sparkLine`, media fields —
  `id` is the per-episode key for `performance()`/`streams(episode=…)`.
- `catalog()` returned `totalShows: 0` despite dashboard access to two shows (a second show,
  `3MIF7ihK877S62a3NcMjUN`, appeared in dashboard traffic) — catalog appears date-window-scoped
  or otherwise quirky; non-essential, we never need it (podcast_id comes from our DB).
- `metadata(show)` includes lifetime totals (`starts`, `streams`, `listeners`, `followers`) and a
  `sparkLine` — handy for cheap sanity tiles.
- `aggregate()` gives age/country/gender faceted counts; `impressions(total)` worked with the
  exactly-29-day window.
- Session task #6 (validate automated Spotify pull) resolved by this spike.
