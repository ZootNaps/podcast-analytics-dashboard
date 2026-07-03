# Podcast Analytics Dashboard

A self-hosted analytics dashboard that unifies a podcast's performance data from
**Megaphone** (host-side downloads), **Spotify for Creators**, and **YouTube**
into one continuous, honest picture — built because the show's history was
fragmented across four platform dashboards with incompatible metrics, and two of
those platforms offer no analytics API at all.

![Dashboard overview](docs/images/overview-demo.png)
*Screenshots use seeded demo data — no real analytics are published in this repo.*

## The interesting problems

- **Fragmented history, stitched honestly.** The show migrated hosting providers
  in April 2024. Its early history (2017→2024) exists only in Spotify for
  Creators; everything after lives in Megaphone. A SQL view stitches both eras
  into one continuous timeline with the migration boundary annotated — never
  silently mixing units across it.
- **No analytics APIs? Pull anyway — carefully.** Apple and Spotify have no
  official analytics APIs, and Megaphone's REST API is metadata-only. The
  Spotify feed rides an unofficial session-cookie connector; the pipeline is
  designed so these fragile feeds fail loudly, self-heal via trailing-window
  re-pulls, and never corrupt the backbone.
- **Metric semantics are load-bearing.** Spotify "plays" (≥30s since a mid-2026
  redefinition) ≠ Megaphone IAB downloads ≠ YouTube views. Units stay distinct
  everywhere; composite numbers are explicitly labeled as mixed-unit sums, and
  the additivity of the composite was verified against 200k+ paired
  episode-days before shipping.
- **Benchmarks that don't lie.** "Is this episode doing well?" is answered
  age-matched: every episode is compared against the trailing-20 median of what
  previous episodes had earned *at the same age* — a lifetime total will always
  dwarf a week-old episode, so naive comparisons guarantee false alarms.
  Medians (not means) keep one viral episode from skewing the baseline.
- **Gaps are not zeroes.** Coverage tracking distinguishes "we know it was 0"
  from "the sync didn't run that day"; charts render true gaps as breaks, never
  fabricated zeroes.
- **Humans decide ambiguous matches.** Cross-platform episode identity is
  resolved by a confidence ladder (exact id → fuzzy title+date → review queue).
  Low-confidence matches are parked for one-click human confirm/reject — a
  decision the nightly matcher then never second-guesses.

## Architecture

```
┌────────────┐  nightly (launchd)  ┌──────────────┐   reads    ┌─────────────┐
│ Platform   │ ───────────────────▶│  SQLite       │◀──────────│  Next.js 16 │
│ pullers    │  Python, typed      │  (WAL, one    │  read-only │  dashboard  │
│ (Megaphone │  errors, atomic     │  writer: the  │            │  4 pages,   │
│  Spotify   │  heartbeat commits  │  sync job)    │            │  15+ routes │
│  YouTube)  │                     └──────────────┘            └─────────────┘
└────────────┘   orchestrator: every source isolated — one failing feed
                 never blocks the others; every run leaves a heartbeat row
```

- **Backend / pipeline:** Python 3 (uv), stdlib-first; per-source pullers with
  typed failure taxonomy (auth-expired / upstream-changed / parse-failure /
  network-transient), JSONL structured logs, idempotent backfills, SHA-256
  re-import detection, daily database backups via `VACUUM INTO`.
- **Frontend:** Next.js 16 + React 19 over better-sqlite3, custom SVG charts
  (no chart library), design-first build from a hand-off spec. The app is
  read-only except one audited write path: the match review queue.
- **Quality gates:** `npm run validate` runs six stages — vitest (260 tests),
  `tsc --noEmit`, ruff, pytest (340+ tests incl. integration), Playwright
  browser E2E against seeded fixture databases, and a production `next build`.

## Repo notes

All credentials, session artifacts, raw platform exports, the SQLite database,
and the show's real analytics figures are git-ignored by design — this repo
contains code, tests, specs, and docs only. The `.start/specs/` directory holds
the full spec-driven build trail: requirements (10 features, EARS acceptance
criteria), solution design (10 ADRs), a 5-phase / 28-task implementation plan,
decision log, and drift log.

Built almost entirely with [Claude Code](https://claude.com/claude-code) as the
engineering partner — specs, implementation, tests, debugging, and validation —
with human product direction, design, and sign-off at every phase gate.
