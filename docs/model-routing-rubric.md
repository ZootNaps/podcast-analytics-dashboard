# Model Routing Rubric — Podcast Analytics Dashboard

Project-level application of the global model policy in **global `CLAUDE.md` → §Sub-Agent Model
Discipline** (rules 1–10). The global file holds the *universal* rules — set `model` AND `effort`
explicitly, premiere-orchestrates, the code floor (cheap tier = Sonnet only; Haiku banned), the
approval gates, the eject button, context hygiene, and cut-waste-never-quality. This file holds
the concrete `[model: … | effort: …]` **tag scheme** and worked examples for spec 001.

> **On any conflict, the global file wins.** This is the application, not the source of truth.

---

## The shape (how the global rules land here)

- **Orchestrator = Fable (the main loop).** It decomposes, delegates, and **validates returned
  work itself** (global rule 2). Run spec-implementation sessions on Fable so ejects absorb inline
  without tripping the premiere-sub-agent approval gate.
- **Code workers = Opus 4.8 sub-agents.** The code floor (global rule 4) — *never* Sonnet/Haiku
  for writing or modifying code.
- **Non-code workers = Sonnet 5 sub-agents.** Research, docs, fact-gathering, and *mechanical*
  review passes (run tests, lint, summarize a diff). Sonnet never writes/modifies code and is
  never the sole judge of whether hard domain logic is correct — that judgment stays premiere.
  Sonnet is the ONLY cheap tier — **Haiku is banned** (global rule 4, Gus 2026-07-02).
- **Eject, don't loop** (global rule 7): an Opus worker gets **one** attempt; on failure it
  ejects to the Fable orchestrator, which absorbs it inline and posts a non-blocking note each
  time. No Opus retry spirals.
- **Effort rides the same tags** (global rule 8): effort scales with the *cost of being wrong*,
  not task size. Session default = `high`; shift to `xhigh` deliberately at decision gates and
  back down after. ⚠️ Sub-agents inherit the session's effort unless explicitly set — an xhigh
  session silently spawns xhigh workers, so the tag decides it at decomposition, not mid-flight.

---

## The tags (assign during decomposition — both dials)

| Tag | Meaning | Use when |
|---|---|---|
| `[model: sonnet \| effort: low]` | Non-code worker (bump to `medium` for synthesis-heavy summaries) | Research, reading/summarizing docs, inspecting sample data, mechanical review passes |
| `[model: opus \| effort: high]` | Opus 4.8 writes code (first attempt); Fable validates; ejects to Fable on failure | **Default for essentially all code** — the eject net makes a wrong guess cost one pass, not a spiral |
| `[model: opus \| effort: medium]` | Same eject net, dialed down | Scaffolding, config, boilerplate, test plumbing — mechanical code where a mistake is cheap and obvious |
| `[model: fable \| effort: xhigh]` | Fable takes the code directly (main loop, or a flagged Fable sub-agent per global rule 3) | Code so subtle/high-stakes that even an Opus first attempt would just burn a pass before ejecting |

Validation is **always** the Fable main loop checking returned work itself (global rule 2) — not
a separately-spawned reviewer. Cheap Sonnet passes are fine for *mechanical* verification, but the
correctness call on hard logic stays premiere.

---

## Why `opus` is the default (the token-efficiency logic)

A review isn't cheap — the reviewer must load the code, the requirements, and trace the logic. But
because Fable already orchestrates (and holds the context), its validation is **inline**, not a
third expensive pass. And the eject button **bounds the downside** of betting on Opus: one attempt,
then escalate. So bet on `opus` for nearly all code, and reserve `fable` only for tasks where
you're genuinely confident the Opus attempt would fail — there, skipping straight to Fable avoids
the wasted pass. The real token killer is a retry loop, which the eject rule forbids outright.

---

## Worked examples (spec 001)

| Task | Tag | Why |
|---|---|---|
| T1.1 Repository scaffolding & toolchain | `[model: opus \| effort: medium]` | Routine, bounded, mistakes obvious |
| T1.3 Raw staging importer | `[model: opus \| effort: high]` | Routine backend, but data-correctness logic — worth full effort |
| T1.6 Episode Matcher (confidence ladder) | `[model: opus \| effort: high]` | Hard, but attemptable — Fable's inline validation catches a slip; eject if it can't land it |
| T1.7 Stitched view + double-count guard | `[model: opus \| effort: high]` | Same — the silent-wrong-number risk is guarded by Fable's inline validation (at `xhigh` — this IS a decision gate), not by pre-assigning Fable |
| Platform data-access research / doc reads | `[model: sonnet \| effort: low]` | Non-code, fact-fetch |
| T1.8 Phase validation summary | `[model: opus \| effort: medium]` (Fable validates) | Mechanical run + plain-language summary; Fable signs off the hard-logic phase |

> Note: with the eject net, even the hardest Phase-1 logic tags as `opus` — the guard against a
> subtle bug is Fable's inline validation **plus** the eject, not pre-assigning Fable. Reserve
> `[model: fable]` for tasks you're genuinely sure Opus can't land.

---

*Governed by global `CLAUDE.md` §Sub-Agent Model Discipline (rules 1–10); the global file wins on
any conflict. Fable tags the remaining plan phases (2–5) from this rubric — both dials per task.
One standing exception on the books: a bounded multi-agent verification workflow (models+efforts
pinned, cost estimate first, Gus approves) is pre-blessed *in concept* for T1.7-class stitching /
double-count logic — the substitute for the second pair of eyes this project doesn't have.
Refined 2026-07-02 (effort dial + Haiku ban added).*
