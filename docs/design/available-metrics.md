# Available Metrics — feed this to Claude Design

**What this is:** the definitive list of what The ONE Thing dashboard can actually show,
based on what the data layer pulls today (verified against the live database, 2026-07-02).
Design against Tier 1 freely. Tier 2 items exist upstream and can be switched on with a
small task each — keep them in the design only if they earn their place. Tier 3 items are
arriving on their own shortly. **Remove anything in the CUT list — we cannot get it.**

---

## TIER 1 — IN THE DATABASE NOW, updating nightly

### Show-level (the whole podcast)

| Metric | Granularity | History | Notes for design |
|---|---|---|---|
| **Stitched downloads timeline** | daily | **2017-01-02 → today, continuous** | THE headline chart. Pre-Apr-2024 = Spotify plays (Anchor era), after = Megaphone downloads (all listening apps incl. Apple). Each point carries its source + unit label; show the migration boundary (2024-04-01) as an annotation, never as a seam to hide |
| **Megaphone downloads** (all-apps consumption) | daily, per episode → any rollup | 2024-03-13 → today | IAB-standard downloads. This is the "industry standard" number (~1.25M all-time) |
| **Spotify plays** | daily | 2017 → today | ~526K all-time. Consistent definition across the whole history (no step-change in our stored series) |
| **Spotify daily listeners** (unique people) | daily | 2017 → today | Stored as "audience" |
| **Total Plays composite** | daily or totals | overlap era (2024-04 →) | VALIDATED tonight: Spotify plays are NOT inside Megaphone downloads, so summing is legitimate. MUST be labeled as a mixed-unit sum (downloads + plays + views), never presented as one homogeneous count |
| **YouTube channel rollups** | daily, per video → rollup | ~Apr 2026 → today | Sum of per-video metrics below |

### Episode-level (574 episodes, all matched cross-platform)

| Metric | Granularity | History | Notes for design |
|---|---|---|---|
| Title, episode #, release date, platform links | — | all 574 episodes | 142/146 YouTube videos linked too |
| **Megaphone downloads per episode** | daily | 2024-03-13 → today | Launch curves (Day 1 / 2 / 3, Week 1) for post-migration episodes — **day-level, not hourly** |
| **Spotify plays (starts) per episode** | daily | **back to each episode's release day, 2017 →** | Launch curves for EVERY episode in show history, even 2017 ones |
| **Spotify streams (≥30s) per episode** | daily | same | Stricter engagement-ish count; if shown, label the definition |
| **Spotify listeners per episode** | daily | recent windows (nightly) | |
| Spotify all-time totals per episode | snapshot | plays, streams, audience size | |
| Megaphone all-time totals per episode | period totals | downloads | |
| **YouTube per video**: views, watch-time minutes, avg view duration, likes, comments, shares, subscribers gained | daily | ~Apr 2026 → today | Shorts are EXCLUDED by decision. Pre-Apr-2026 daily history: see Tier 2 |
| **YouTube retention curve per video** | 100 points (percent-through vs share-watching) | current snapshot, 142 videos | Ready for a retention panel today |
| **Trailing-20-episode benchmark** | computed | any metric above | The PRD's approved benchmark window ("vs the show's recent normal") |

---

## TIER 2 — AVAILABLE & VALIDATED upstream, one small task to store (keep in design only if wanted)

| Metric | What we verified | Cost to enable |
|---|---|---|
| **Spotify retention curve per episode** | Per-SECOND listener curve + 25/50/75/95/100% drop-off points + median completion — finer than YouTube's | Small task (this is the parked decision — if your design has a Spotify/combined retention panel, say so and it's on. No history is lost by waiting; curves are cumulative) |
| **Spotify followers** | Daily series (~19.4K currently) | Small task |
| **Spotify audience demographics** | Age buckets, gender, country (show-level) | Small task |
| **Spotify impressions — SHOW-level only** (verified live 2026-07-02) | Daily impression counts (~1.5–3.2K/day) + a 30-day breakdown by Spotify surface: HOME / SEARCH / LIBRARY (e.g. 63.3K impressions: 57% HOME, 30% SEARCH, 12% LIBRARY). **No per-episode variant exists and NO conversion/CTR field is exposed** — a "plays ÷ impressions" ratio could be derived but it is not a true conversion rate (plays include existing subscribers) and must be labeled as such or skipped | Small task |
| **YouTube daily history before Apr 2026** | One-time backfill possible (~150 quota units, cheap) | Small task — enables YouTube launch curves for older episodes |
| **Megaphone downloads by geography** | Report Builder has a Geolocation report our automation could also pull | Modest task |
| Episode duration | Available from platform metadata, not yet a column | Trivial |

## TIER 3 — ARRIVING ON ITS OWN (design for it, expect a short delay)

| Metric | When |
|---|---|
| **YouTube impressions + click-through rate** (reach) | First data ~July 4, then daily, **per episode** — a good fit for the episode detail screen's YouTube section (CTR = thumbnail/title performance, one of the few post-publish levers). Note: reach always lags ~2 days behind other YouTube metrics — give it its own freshness stamp per the PRD |

---

## CUT LIST — not obtainable; remove from the design

1. **Any Apple-specific engagement**: Apple listeners, engaged plays, time listened, Apple
   followers/ratings. Apple has NO analytics API and we decided against manual-export
   workflows. (Apple *consumption* is already counted inside Megaphone downloads — say
   "includes Apple Podcasts" on the downloads metric instead.)
2. **Hourly launch curves** (e.g., Flightcast's hour-by-hour Day 1). Everything we have is
   day-level. Day 1 / Day 2 / Day 3 / Week 1 is the finest launch resolution.
3. **Real-time / "today so far" numbers.** All sources lag: the freshest 1–3 days undercount
   and settle upward. Design "as of yesterday" framing; avoid a live-ticker feel.
4. **YouTube Shorts metrics** — excluded from episode metrics by decision.
5. **Per-app breakdown beyond our platforms** (Overcast vs Castbox etc.) — not stored, not
   planned. (A Megaphone "Technology report" could approximate it later; treat as out of
   scope for v1.)
6. **Spotify followers/demographics HISTORY before we switch them on** — Tier 2 items begin
   accumulating from enable-date (except retention, which is retroactive).

## Episode-screen CTR treatment (agreed direction, 2026-07-02)

On the episode detail screen's YouTube section: a single compact tile —
**CTR (last 28 days) + a delta chip vs show-normal (trailing-20 benchmark, compared at the
same episode age) + an inline axis-less sparkline (7-day-smoothed)** — with the impressions
count in small print (CTR without volume is noise). NO full-size CTR chart: YouTube CTR
naturally declines as a video reaches colder audiences, so a big trend line over-reads as
decay; the sparkline exists for before/after thumbnail-test checks. Degrade gracefully to
number-only while the benchmark is thin (reach data starts ~2026-07-04).

## Design-relevant ground rules (from the approved spec)

- **Never sum unlabeled units.** A download ≠ a play ≠ a view. The Total Plays tile is a
  labeled composite; per-platform tiles carry their unit names.
- **Migration boundary 2024-04-01** and **coverage differences** (YouTube starts Apr 2026;
  Megaphone daily starts Mar 2024; Spotify spans everything) should be visible, not hidden —
  the stitched chart annotates rather than smooths.
- **Benchmark = trailing 20 episodes** (approved), not all-time averages.
- Two personas: producer (episode drill-down) + executive (trends/KPIs) — both pages exist.
