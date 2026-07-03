# Handoff: Podcast Analytics Dashboard (KPN)

## Overview
A multi-source podcast analytics dashboard for a podcast network ("KPN"). It aggregates nightly-synced data from three sources — **Megaphone** (RSS downloads, includes Apple Podcasts), **YouTube** (views/engagement), and **Spotify** (plays/listeners/followers/retention) — into two screens:

1. **Show Overview** (`Overview.dc.html`) — show-level KPIs, plays-over-time chart with timeframe switching, platform breakdown, Spotify follower growth, top-episodes table.
2. **Episode Analytics** (`Episode.dc.html`) — per-episode KPI grid, daily trends chart, launch performance timeline, YouTube engagement, platform distribution vs benchmark, retention curves.

## About the Design Files
The files in this bundle are **design references created in HTML** — interactive prototypes showing intended look and behavior, NOT production code to copy directly. Your task is to **recreate these designs in the target codebase's existing environment** (React, Vue, etc.) using its established patterns, charting libraries, and component conventions. If no frontend exists yet, choose the most appropriate stack for a data-dashboard app (e.g. React + a charting lib like Recharts/visx) and implement there.

The `.dc.html` files open directly in a browser (keep `support.js` next to them). All layout/styling is inline in the markup; all data and chart math is in the `<script data-dc-script>` block at the bottom of each file — read those as the spec for behavior.

## Fidelity
**High-fidelity.** Colors, typography, spacing, radii, copy, and interactions are intentional. Recreate pixel-perfectly, substituting your codebase's charting/UI libraries where sensible. All numeric data is **mock data** — wire to real APIs.

## Domain model (important context)
- **Total Plays** is the top-line metric = Megaphone downloads + YouTube views + Spotify plays. Units are mixed (downloads ≠ views ≠ plays) and the UI says so explicitly ("mixed units").
- Sources ladder up: every plays chart breaks down into components that **sum to Total Plays**.
- Apple Podcasts is not a separate source — it's counted inside Megaphone downloads (noted in sidebar footer).
- Data syncs nightly and lags 1–3 days; the freshest days "settle upward". This caveat appears near every timeframe control.
- Benchmark = **trailing-20-episode median** ("T20"), used for episode deltas.

## Design Tokens

### Colors
- Page background: `#F1F0EC` (warm off-white)
- Card/surface: `#FFFFFF`, border `#ECEAE4`, shadow `0 1px 2px rgba(0,0,0,.03)`
- Inner tile background: `#F8F7F4`, border `#EDEBE5`
- Text primary: `#191714` · secondary: `#4A463F` / `#77726A` · muted: `#8B867D` · faint: `#A8A399` / `#B8B3AA`
- Accent (tweakable prop, default): `#6C4CF0` violet; soft accent = accent @ 11% alpha
- Source colors (used consistently everywhere): Megaphone/Downloads `#F2683C` (orange), YouTube `#F5333F` (red), Spotify/Podcast `#1DB954` (green)
- Positive delta: `#1B9E4B` on `rgba(29,164,74,.12)` · negative: `#D6443A` on `rgba(214,68,58,.12)`
- Track/grid lines: `#F0EEE8`

### Typography
- Font: **Plus Jakarta Sans** (Google Fonts), weights 400–800; system-ui fallback
- H1 (page/episode title): 20px / 800 / letter-spacing -0.02em
- Card H2: 16px / 800 / -0.02em
- KPI values: 26–29px / 800 / -0.03em
- Body/labels: 12–13px / 600–700
- Micro-copy/captions: 10–11.5px, muted colors
- Table headers: 10.5px / 700 / uppercase / letter-spacing 0.05em

### Shape & spacing
- Card radius 20px · inner tiles 14–16px · buttons/selects 11–12px · pills 20px (full)
- Card padding ~22–26px; grid gaps 14–18px
- Sidebar: 236px fixed, white, 1px right border

## Screens

### 1. Show Overview (`Overview.dc.html`)
Layout: fixed sidebar + scrollable main (`padding: 22px 30px 60px`).

**Sidebar** (shared by both screens): KPN logo block + "Network" pill; show-switcher button ("The ONE Thing Podcast / Switch show"); nav (Overview, Episodes, Audience, Platforms, Reports — active item gets soft-accent bg + accent text); bottom "Connected sources" list (Megaphone/YouTube/Spotify, each with color dot + green "● Nightly" status) and Apple-Podcasts footnote.

**Top control strip**: timeframe select (Last 7 / 30 / 90 days / All time (2017 →)); breadcrumb text; italic freshness caveat; "As of Oct 11 · nightly sync" status pill; black "Export" button.

**KPI card**: 4×2 grid of tiles — Total Plays (mixed units), Downloads, YouTube Views, Spotify Plays, Spotify Listeners, Spotify Followers, YouTube Watch Hours, Avg. View Duration. Each tile: label + "i" info dot, big value, delta pill (▲/▼/— with green/red/neutral styling), 64×22 sparkline in source color. KPI values recompute per timeframe.

**Plays over time chart** (~320px tall, custom SVG):
- 7d/30d/90d mode: three source series, **stacked area** (default) or overlaid **lines** (a tweakable prop). Legend chips act as toggles — clicking hides a source (strikethrough + dimmed chip) and rescales the chart. Crosshair hover shows per-source values + "Total (mixed units)" sum.
- All-time mode: single **stitched monthly timeline** — Spotify plays (green) Jan 2017 → Mar 2024, then Megaphone downloads (orange) Apr 2024 →, with a dashed vertical annotation at the boundary labeled "Apr 2024 · source change: Spotify plays → Megaphone downloads", era chips instead of toggles, and a "Coverage" legend row below listing each source's start date.

**Platform breakdown + Spotify followers** (2-col grid, 1.05fr/1fr): breakdown card with per-source horizontal bars (count · % of Total Plays); followers card with green gradient-filled area chart, current total (19,412) and "▲ +92 this wk" pill.

**Top episodes table**: columns # / Episode (title + publish date) / Source mix (130px stacked segment bar in the 3 source colors) / Downloads (right-aligned) / vs T20 (▲/▼ % in green/red). "View all episodes →" link in accent color.

### 2. Episode Analytics (`Episode.dc.html`)
**Header**: 56px "EP·142" gradient tile; title "The Power of Saying No — with James Clear" + green "Published" pill; meta line "Episode 142 · Released Oct 4" + three source dots + "3 sources · synced nightly".

**Tab bar**: single "Analytics" tab (accent color, 2px inset underline) — reserved for future tabs. Right side: freshness caveat + timeframe select (7 days / 30 days / All time).

**Episode Performance Overview**: 4×2 KPI grid. Each card has a soft color-tinted gradient background (`linear-gradient(135deg, <tint ~.13 alpha>, rgba(255,255,255,.4))`), tinted 1px border, 34px icon tile, label, 26px value, caveat micro-copy. Cards: Total Plays 34,316 · Downloads 16,312 (Megaphone incl. Apple) · Views 13,344 (YouTube, Shorts excluded) · Spotify Plays 4,660 · Spotify Listeners 3,842 · Median Completion 61% · Avg. View Duration 27m 54s · First 7 Days 34,316 (▲10% vs T20).

**Daily Trends chart** (280px, custom SVG): two series that sum to Total Plays —
- Podcast plays (downloads + Spotify), green `#1DB954`
- YouTube views, red `#F5333F`
Each series = 2.6px line + matching fill at 0.18 opacity. Legend items are **checkboxes** (15px rounded square, filled with series color + white ✓ when on, hollow when off; label dims to `#B8B3AA`) — toggling hides a series and rescales the Y axis. Crosshair hover shows visible series only.

**Launch Performance Timeline**: 4 rows (Day 1 / Day 2 / Day 3 / Week 1) of cumulative plays. Each: label + green "▲ N% vs T20" pill, value + "% of total", 11px progress bar (row colors ramp red→orange→yellow→green: `#F0533F`, `#F2913C`, `#EFC64B`, `#25B15C`) with a dark 2px tick marking the T20 benchmark position.

**Engagement Analytics** (YouTube only — header notes audio apps don't report engagement; score "35 / Fair" top-right): 2×3 grid of Likes 1,390 (1.73%) · Comments 667 (0.83%) · Shares 787 (0.98%) · New Subscribers 216 (0.27%) · Impressions 497,928 (CTR 1.79%, "lags ~2 days" tag) · Total Engagement 2,844 (3.55%). Each: colored glyph tile + label + value + rate + source tag pill.

**Platform Distribution vs T20** (left, 1fr): per-source rows — icon tile, name, count, ▲/▼ delta pill vs T20 median, "% of total plays (mixed units)" vs "T20 median: N" caption, progress bar.

**Episode Retention** (right, 1.25fr, 250px SVG): two curves of % of starters still listening — YouTube (red, 100-point curve) and Spotify (green, per-second). Gradient fills fade to transparent. Engineered drop-offs at ~18% and ~63% of duration. X axis = timestamps (episode ≈ 82 min). Crosshair hover shows both percentages at a timestamp. Footer row: "Spotify drop-off: 25% @ 8:40 · 50% @ 41:20 · 75% @ 62:05 · 95% @ 78:52".

## Interactions & Behavior
- **Timeframe select (Overview)**: recomputes KPIs, chart series, axis ticks, breakdown; resets hidden-series and hover state. "All time" switches the chart into stitched-timeline mode.
- **Legend toggles**: Overview uses chip-style toggles (strikethrough when off); Episode uses checkbox-style. Both rescale Y axis to visible series and clear hover on toggle. Empty selection = empty plot (allowed).
- **Chart hover**: mousemove maps cursor X → nearest data index; renders a 1.5px vertical guide + white tooltip card (radius 13px, `0 10px 28px rgba(0,0,0,.13)` shadow). Tooltip flips to the left of the cursor past 60% width. Clears on mouseleave.
- **Hover targets**: chart areas use `cursor: crosshair`; interactive chips/legend `cursor: pointer` with `user-select: none`.
- No routing is implemented — sidebar nav, tabs, "Export", "View all episodes" are static. Wire them to real routes.

## State Management
Per screen, minimal local UI state:
- Overview: `tf` (timeframe), `hidden` (per-source visibility map), `hover` (data index | null)
- Episode: `dtVisible` (per-series visibility), `dtHover`, `retHover` (data indices | null)
- Tweakable props (theme-level): `accent` color, `chartMode` ('Stacked area' | 'Lines'), `sparklines` boolean
- Data fetching: everything is mock. Real implementation needs show-level and episode-level endpoints per source, a nightly-sync status endpoint, and T20-median benchmarks computed server-side.

## Assets
None — no images. Icons are tiny inline SVG strokes (play, download, eye, bars, users, check, clock, trend) and a few unicode glyphs; substitute your icon library (e.g. Lucide — the shapes match Lucide conventions). Font loaded from Google Fonts.

## Files
- `Overview.dc.html` — Show Overview screen (markup + data/chart logic in bottom script)
- `Episode.dc.html` — Episode Analytics screen (same structure)
- `support.js` — prototype runtime only; ignore for implementation
