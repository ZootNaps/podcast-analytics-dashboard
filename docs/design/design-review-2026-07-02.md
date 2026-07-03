# Design Handoff Review — 2026-07-02 (Fable)

**Files reviewed:** `references/design-handoff/` (Overview.dc.html, Episode.dc.html, README.md;
moved out of app/ — zip included). **Verdict: BUILDABLE, high quality.** The design correctly
encodes: coverage-honest KPI captions, stitched all-time chart with Apr-2024 boundary
annotation + era chips + coverage row, mixed-units labeling, T20 benchmarks, Shorts exclusion,
1–3-day lag caveats, Apple-inside-Megaphone footnote. All-time Total Plays (1.99M mock) math
coherent with the T3.5 additivity verdict.

## Data flips the design commits us to (Phase 4 scope, both small + validated)
1. **Spotify retention storage** — retention panel, Median Completion KPI, drop-off footer,
   episode duration (x-axis) all depend on it. Resolves the parked decision: ON.
2. **Spotify followers daily** — two Overview KPIs + the followers card.
3. Optional upgrade: YouTube historical backfill (~150 quota units) improves "since Apr 2026"
   captions + launch benchmarks for older episodes. Raise at Phase 4 gate.

## Gaps needing Gus's decision (AskUserQuestion pending, recommendations first)
1. **Episodes list screen missing** from handoff (nav + "View all episodes →" imply it).
   REC: derive from top-episodes table style in build; Gus reviews live.
2. **No empty/partial states** (4 episodes lack YouTube; pre-Apr-2024 = no Megaphone daily;
   pre-Apr-2026 = no YouTube daily; impressions start 2026-07-04).
   REC: implement quiet "not tracked" card states; Gus judges in working app.
3. **Agreed CTR treatment absent** (Impressions tile shows static CTR text; no T20 delta chip,
   no sparkline). REC: build the agreed richer tile (docs/design/available-metrics.md
   §Episode-screen CTR treatment) in the design's tile style.

## Definitional pins for the build (no design change)
- "Spotify Listeners" windowed KPI: daily uniques don't sum — label avg-daily, or use
  all-time audience_size for the All-time timeframe.
- Engagement score "35/Fair": formula undefined. REC: percentile vs trailing-20 episodes,
  or replace with a delta chip.
- Windowed KPI delta pills: define as vs previous equal-length window.
- Launch T20 benchmarks: compare within same-coverage-era cohorts only (never judge a
  2023 episode against three-source launch totals).
- Top-episodes ranking in All-time mode: define metric (downloads vs Total Plays).
- Gap-vs-zero (F2 AC-4): charts must render missing days as gaps, not zeros — implementation
  detail the design doesn't cover; the stitched view already distinguishes them.

## Cosmetic nits
- Episode Daily Trends colors combined "Podcast plays (downloads+Spotify)" in Spotify-green
  (#1DB954) — collides with green=Spotify in the source-color system. Suggest a distinct color.
- Header "Published" pill is static (registry has no draft state) — fine, or drop.

## Build notes
- Custom SVG charts (stacked/lines toggle, crosshair tooltips, legend toggles, checkbox
  legends) — all reproducible in React; design's chart math in the .dc.html script blocks is
  the behavioral spec. Plus Jakarta Sans via next/font. Icons ≈ Lucide shapes. No image assets.
- Prototype runtime (support.js) is explicitly not for production — recreate in our stack.
- Design tokens (colors/typography/radii) fully specified in handoff README.
