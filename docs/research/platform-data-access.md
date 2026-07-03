# Platform Data Access Research

**Purpose:** Pre-kickoff scouting of how we can automatically pull podcast analytics from each of
the four target platforms. This informs Phase 0 discovery and the eventual spec.

**Researched:** 2026-07-01 (all sources verified on this date unless noted)
**Status:** Desk research only — nothing here has been validated against real accounts yet.
That validation is the core of Phase 0.

---

## Summary

| Platform | Official analytics API? | Path to automated data |
|---|---|---|
| Megaphone | Partial | REST API (content) + dedicated Metrics/Impressions Export Services (analytics) |
| YouTube | Yes | YouTube Analytics API, OAuth 2.0, free |
| Apple Podcasts Connect | **No** | Dashboard CSV export → browser automation, or unofficial OpenPodcast connector |
| Spotify for Creators | **No** | Dashboard CSV export → browser automation, or unofficial OpenPodcast connector |

**Key architectural insight:** Megaphone is the hosting platform, so its download metrics cover
consumption across *all* listening apps (Apple, Spotify, Overcast, etc.). It is the candidate
"source of truth" for downloads. Apple/Spotify/YouTube add platform-specific engagement data
(followers, listeners, watch time) on top. The dashboard backbone can run entirely on official
pipelines (Megaphone + YouTube); the fragile workarounds only affect the enrichment layer.

---

## Megaphone — VALIDATED with real account 2026-07-01

- **Base URL: `https://cms.megaphone.fm/api`** — NOT cp.megaphone.fm (that host no longer
  exists; NXDOMAIN as of 2026-07-01). Docs at https://developers.megaphone.fm/ (JS-rendered
  Apiary iframe: https://jsapi.apiary.io/apis/megaphoneapi.html).
- **Auth:** header `Authorization: Token token="<token>"`. Gus's token → the agency's org,
  role **`podcast_viewer`**, scoped to exactly The ONE Thing podcast.
- **Rate limit:** 60 requests/minute.
- **What the token CAN do (tested):**
  - `GET /api/organizations` → 200 (org + role info)
  - `GET /api/search/episodes` → 200, X-Total=574, full episode metadata (title, pubdate,
    duration, episodeNumber, guid, spotifyIdentifier, audio URLs, …)
  - `GET /api/networks/{networkId}/podcasts/{podcastId}` → 200, full show object including
    cross-platform join keys (itunesIdentifier, spotifyIdentifier)
  - The ONE Thing: podcast + network ids validated and stored as
    MEGAPHONE_PODCAST_ID / MEGAPHONE_NETWORK_ID in the git-ignored `.env`;
    574 episodes, Megaphone record created 2024-03-13 (migration ~April 2024).
    Full object: `data/samples/megaphone/podcast-object.json`
- **What it CANNOT do (tested):** `GET /api/organizations/{id}/networks` → 403 (role limit;
  irrelevant for our needs).
- **Analytics:** confirmed NOT in the REST API (docs "Data Exports" section). Two paths:
  dashboard CSV exports (sample: `data/samples/megaphone/`), or the Metrics/Impressions
  Export Services — a daily cron delivering IABv2 JSON download logs to a customer-owned
  Amazon S3 bucket, set up through Megaphone support at org level (i.e., needs agency).
  - https://support.megaphone.fm/en/articles/2678649-metrics-export-service
  - https://support.megaphone.fm/en/articles/3706391-impressions-export-service
- **v2 migration note:** legacy **Direct Sales/Promos (ad) endpoints** sunset 2026-07-14;
  content endpoints (podcasts/episodes/search) are unaffected.
- **Sources:** live API responses 2026-07-01; https://developers.megaphone.fm/;
  https://support.megaphone.fm/en/articles/2247461-megaphone-api

## YouTube

- **API:** YouTube Analytics API (targeted queries) and YouTube Reporting API (bulk daily reports).
  For a dashboard, Analytics API is the primary tool.
- **Metrics:** views, watch time, average view duration, subscriber change, traffic sources,
  demographics, per-video and channel-level.
- **Auth:** OAuth 2.0, channel owner authorizes with scope `yt-analytics.readonly`.
- **Cost:** Free. Data API quota is 10,000 units/day (plenty for one dashboard); Analytics API has
  its own generous quota.
- **UNVERIFIED gotcha (verify in Phase 0):** Google OAuth apps left in "testing" mode reportedly
  have refresh tokens that expire after ~7 days, forcing weekly re-authorization. Either publish
  the OAuth app or confirm current rules before building the auth flow. From training knowledge,
  not verified this session.
- **Sources:** https://developers.google.com/youtube/analytics/channel_reports,
  https://developers.google.com/youtube/analytics/reference (verified 2026-07-01)

## Apple Podcasts Connect

- **API:** No analytics API. Apple's official API/key mechanism covers *publishing/delivery only*;
  Apple explicitly states delegated API keys get no access to listening analytics.
- **Analytics live in:** the Podcasts Connect web dashboard ("Analytics" tab): plays, listeners,
  followers, engagement, geography. Manual CSV/export available from the dashboard.
- **Workaround options (evaluate in Phase 0):**
  1. Scheduled browser automation (Playwright) that logs in and downloads dashboard exports.
     Risks: 2FA handling, breaks on dashboard redesigns. Mitigation: robust logging + alerts.
  2. OpenPodcast apple connector (https://github.com/openpodcast — community project) — pulls the
     same data the dashboard shows using the logged-in session. Unofficial; can break without
     notice; mild ToS gray area (own data, own credentials, unblessed access path).
- **Sources:** https://podcasters.apple.com/support/5392-listener-analytics,
  https://podcasters.apple.com/support/3956-publish-subscriptions-with-hosting-provider
  (verified 2026-07-01)

## Spotify for Creators

- **API:** No public analytics API. The Distribution API announced 2026-01-07 covers publishing/
  monetization of video content, not analytics (secondary source; confirm against official docs
  if it ever becomes relevant).
- **Analytics live in:** the Spotify for Creators dashboard. CSV export supported per chart/date
  range: https://support.spotify.com/us/creators/article/downloading-your-shows-analytics-data/
- **Metric change landmine:** On 2026-06-11 Spotify redefined "plays" (now requires ≥30 seconds of
  listening/watching) and shipped new analytics tools. Historical comparisons will show a
  step-change around this date — the dashboard must annotate or handle it.
  https://newsroom.spotify.com/2026-06-11/spotify-for-creators-tools-plays-analytics-updates/
- **Workaround options:** same two paths as Apple. OpenPodcast has a Spotify connector:
  https://github.com/openpodcast/spotify-connector
- **Open Phase 0 question:** Spotify owns Megaphone — check whether Spotify consumption data for
  Megaphone-hosted shows surfaces anywhere in Megaphone's exports (would reduce or remove the need
  for the Spotify workaround).
- **Sources:** verified 2026-07-01, listed inline above.

---

## Claude Design (for the dashboard's look)

- Beta on Pro/Max/Team/Enterprise plans; access at claude.ai/design or the desktop app sidebar.
- Supports uploading reference/inspiration images; iterate via chat, pinned comments, or direct
  canvas editing; hands off to Claude Code via design-sync so implementation starts from the
  actual design.
- Source: https://support.claude.com/en/articles/14604416-get-started-with-claude-design,
  https://www.anthropic.com/news/claude-design-anthropic-labs (verified 2026-07-01)

## Cost posture

All platform data access identified above is **free** (Megaphone API is part of the hosting plan;
YouTube APIs are free with quota; Apple/Spotify exports are free). No paid APIs in the stack so far.

---

## Sample data inventory (inspected 2026-07-01, files in data/samples/)

Focus show: **The ONE Thing** (Keller Podcast Network). Megaphone migration ~April 2024.

| File | Coverage | Granularity | Key facts |
|---|---|---|---|
| spotify/TheONEThing_Performance_all-time.csv | 2017-01-02 → 2026-07-01 | DAILY (Date, Plays, Audience) | 3,468 days (2017-01-02→2026-07-01 inclusive; corrected from 3,467 fencepost — Phase-1 drift-remediation 2026-07-02); first nonzero plays 2018-01-22. The pre-migration backbone. Measured totals: tests/ground_truth_local.py (git-ignored). |
| spotify/2015-05-01_to_2026-07-01.csv | all-time | per-episode (plays, streams, audience_size, releaseDate) | 574 episodes |
| megaphone/Custom report 2024-01-01 - 2026-07-01.csv | Jan 2024 → Jul 2026 | per-episode aggregates (downloads, plays, delivery) | 574 episodes incl. 455 pre-migration back-catalog; POST-migration consumption only |
| apple/2026-05-02_2026-06-30_the-one-thing.csv | 2-month window | per-episode (plays, unique listeners, engaged, consumption) | 354 of 598 rows had activity; one metadata glitch (ep 249 release date = 1969-12-31) |

Semantics warning: Spotify "plays" (≥30s since 2026-06-11) ≠ Apple "plays" ≠ Megaphone
"downloads" (IAB). These units must be labeled distinctly and never summed naively.

## Target metrics mapping (Flightcast reference screens, 2026-07-01)

Gus's target per-episode view = `references/flightcast-*.png`. Decoding those screens shows
Flightcast runs on just THREE data feeds — and we have a path to all three:

| Target metric (per episode) | Flightcast's source | Our source |
|---|---|---|
| "Listens" (RSS downloads) | They host the files | Megaphone (our host) |
| Views, likes, comments, shares, new subs, impressions+CTR | YouTube API | YouTube API (official, same data) |
| Watch time, avg view duration, YouTube retention curve | YouTube API | YouTube API |
| Spotify streams, listen time, completion, retention curve | Spotify (host-partner access) | Spotify connector (spike) |
| Unique listeners (YT+Spotify) | Both above | Both above |
| Total plays / platform distribution / consumption ratios | Computed | Computed in our DB |
| Launch windows (first 24/48/72h, first week) | Host-side download timestamps | Megaphone daily data (day-level approximation; exact hours only via S3 Metrics Export logs) |

**Key insight:** Apple appears in Flightcast ONLY as "Apple/RSS listens" — i.e., host-counted
downloads, no Apple engagement metrics anywhere. Even well-funded platforms don't crack
Apple analytics. Consequence for us: the Spotify connector is the critical workaround;
an Apple connector is optional enrichment (unique listeners, engaged listeners) and can
ship later or never.

**Honest caveat:** hour-precision launch windows (24/48/72h) need per-download timestamps,
which only the S3 Metrics Export Service provides (agency ask). With dashboard-export daily
data we can build day-level launch curves (day 1 / day 2 / day 3 / week 1).

## Phase 0 checklist (hands-on validation with real accounts)

- [ ] Megaphone: locate API token, hit the API, confirm show/episode inventory matches reality
- [ ] Megaphone: determine what Metrics/Impressions Export Services deliver and how (may require
      support contact)
- [ ] YouTube: set up Google Cloud project + OAuth, pull one real analytics report; verify refresh
      token behavior (testing vs published app)
- [ ] Apple: perform one manual CSV export; document exact fields/granularity we get
- [ ] Spotify: perform one manual CSV export; document exact fields/granularity
- [ ] Spotify↔Megaphone: check if Spotify consumption data appears in Megaphone exports
- [ ] Confirm admin access level on every platform for every show managed
- [ ] Inventory: list of shows, which platforms each is on, hosting arrangement per show
