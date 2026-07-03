#!/usr/bin/env node
// One-command full validation sweep (T5.3): the single green-light gate for the
// whole two-runtime repo. Runs every check in sequence, streams each stage's
// output live, and prints a per-stage PASS/FAIL summary at the end. Exits
// non-zero if ANY stage fails, so it is safe to wire into a pre-release check.
//
//   npm run validate            # run all stages, report the full picture
//   npm run validate -- --fail-fast   # stop at the first failing stage
//
// Stages (in order):
//   1. vitest      — TypeScript unit/component/query/API tests
//   2. tsc         — TypeScript type-check (no emit)
//   3. ruff        — Python lint
//   4. pytest      — Python unit + integration tests (browser E2E auto-skips here)
//   5. e2e         — Playwright browser E2E (overview, episode, episodes-list,
//                    review queue). Gated by E2E_TESTS=1; skips cleanly if
//                    Chromium isn't installed.
//   6. next build  — production build compiles (all routes)
//
// E2E runs BEFORE `next build` on purpose: `next build` rewrites .next/ and
// leaves the dev-server compile cache cold, which makes the first lazy route
// compile in a `next dev`-backed E2E slow enough to trip the tests' own
// intermediate timeouts. To make the E2E stage robust even on a cold checkout,
// a best-effort warmup boots one throwaway `next dev`, compiles the routes the
// E2E suite exercises into .next/cache, and tears it down — so every E2E server
// that follows starts warm. The warmup never fails the sweep; if it can't run,
// the E2E stage simply pays the cold-compile cost itself.
//
// A stage "passes" on child exit code 0. pytest treats skipped tests as success
// (exit 0), so the pytest/e2e stages stay green when optional fixtures (real
// captures, Chromium) are absent — the sweep never goes red for a missing local
// artifact.

import { spawnSync, spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { dirname, resolve, join } from "node:path";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import net from "node:net";

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const failFast = process.argv.includes("--fail-fast");

/** @type {{name: string, cmd: string, args: string[], env?: Record<string,string>}[]} */
const STAGES = [
  { name: "vitest", cmd: "npx", args: ["vitest", "run", "--passWithNoTests"] },
  { name: "tsc --noEmit", cmd: "npx", args: ["tsc", "--noEmit"] },
  { name: "ruff", cmd: "uv", args: ["run", "ruff", "check"] },
  { name: "pytest", cmd: "uv", args: ["run", "pytest", "-q"] },
  {
    name: "e2e (playwright)",
    cmd: "uv",
    args: [
      "run", "pytest", "-q", "-p", "no:cacheprovider",
      "tests/test_overview_e2e.py",
      "tests/test_episode_e2e.py",
      "tests/test_episodes_list_e2e.py",
      "tests/test_review_e2e.py",
    ],
    env: { E2E_TESTS: "1" },
    warmup: true,
  },
  { name: "next build", cmd: "npx", args: ["next", "build"] },
];

function freePort() {
  return new Promise((res, rej) => {
    const srv = net.createServer();
    srv.on("error", rej);
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close(() => res(port));
    });
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * Best-effort: boot one throwaway `next dev` against a seeded fixture DB and hit
 * every route the E2E suite touches, so their modules compile into .next/cache
 * before the timed E2E tests run. Never throws — logs and returns on any problem.
 */
async function warmupDevRoutes() {
  console.log("\n\x1b[2m··· warming dev routes for E2E (best-effort) ···\x1b[0m");
  let tmp;
  let proc;
  try {
    tmp = mkdtempSync(join(tmpdir(), "validate-warmup-"));
    const dbPath = join(tmp, "fixture.sqlite");
    const seed = spawnSync("node", ["tests/e2e/seed_overview_fixture.mjs", dbPath], {
      cwd: REPO,
      encoding: "utf8",
    });
    if (seed.status !== 0) {
      console.log("    (warmup skipped: could not seed fixture DB)");
      return;
    }

    const port = await freePort();
    proc = spawn("npx", ["next", "dev", "-p", String(port)], {
      cwd: REPO,
      env: { ...process.env, PODCAST_DB_PATH: dbPath, PORT: String(port) },
      stdio: "ignore",
    });

    const base = `http://127.0.0.1:${port}`;
    const deadline = Date.now() + 120_000;
    let ready = false;
    while (Date.now() < deadline) {
      try {
        const r = await fetch(`${base}/api/health`, { signal: AbortSignal.timeout(3000) });
        if (r.ok) { ready = true; break; }
      } catch {
        // not up yet
      }
      await sleep(1000);
    }
    if (!ready) {
      console.log("    (warmup skipped: dev server never became ready)");
      return;
    }

    // Compilation happens on first hit regardless of response status, so error
    // responses (missing params) still warm the route module.
    const paths = [
      "/", "/episodes", "/episodes/300", "/review", "/api/health", "/api/review",
      "/api/show/timeline?tf=all", "/api/show/timeline?tf=90d",
      "/api/show/kpis?tf=all", "/api/show/breakdown?tf=all",
      "/api/show/followers?tf=all", "/api/show/top-episodes?tf=all",
      "/api/episodes/300/metrics?tf=30d",
    ];
    for (const p of paths) {
      try {
        await fetch(`${base}${p}`, { signal: AbortSignal.timeout(60_000) });
      } catch {
        // best-effort — a slow/failed warm hit is not fatal
      }
    }
    console.log("    (warmup done: E2E routes precompiled)");
  } catch (err) {
    console.log(`    (warmup skipped: ${err instanceof Error ? err.message : String(err)})`);
  } finally {
    if (proc) {
      proc.kill("SIGTERM");
      await sleep(500);
      if (!proc.killed) proc.kill("SIGKILL");
    }
    if (tmp) {
      try { rmSync(tmp, { recursive: true, force: true }); } catch { /* ignore */ }
    }
  }
}

const results = [];
const started = Date.now();

for (const stage of STAGES) {
  if (stage.warmup) {
    await warmupDevRoutes();
  }

  const banner = `━━━ ${stage.name} ━━━`;
  console.log(`\n\x1b[1m${banner}\x1b[0m`);
  console.log(`$ ${[stage.cmd, ...stage.args].join(" ")}\n`);

  const t0 = Date.now();
  const proc = spawnSync(stage.cmd, stage.args, {
    cwd: REPO,
    stdio: "inherit",
    env: { ...process.env, ...(stage.env ?? {}) },
  });
  const seconds = ((Date.now() - t0) / 1000).toFixed(1);

  let ok;
  let note = "";
  if (proc.error) {
    ok = false;
    note = `could not launch (${proc.error.code ?? proc.error.message})`;
  } else if (proc.status === null) {
    ok = false;
    note = `terminated by signal ${proc.signal}`;
  } else {
    ok = proc.status === 0;
    if (!ok) note = `exit ${proc.status}`;
  }

  results.push({ name: stage.name, ok, seconds, note });
  console.log(`\n${ok ? "\x1b[32m✓ PASS\x1b[0m" : "\x1b[31m✗ FAIL\x1b[0m"} — ${stage.name} (${seconds}s)${note ? ` — ${note}` : ""}`);

  if (!ok && failFast) {
    console.log("\n--fail-fast: stopping at first failure.");
    break;
  }
}

// ── Per-stage summary ──
const totalSeconds = ((Date.now() - started) / 1000).toFixed(1);
console.log("\n\x1b[1m════════ VALIDATE SUMMARY ════════\x1b[0m");
for (const r of results) {
  const tag = r.ok ? "\x1b[32mPASS\x1b[0m" : "\x1b[31mFAIL\x1b[0m";
  console.log(`  ${tag}  ${r.name.padEnd(18)} ${r.seconds.padStart(6)}s${r.note ? `  (${r.note})` : ""}`);
}
const ran = results.length;
const failed = results.filter((r) => !r.ok).length;
const skippedStages = STAGES.length - ran;
console.log(
  `\n  ${ran} stage(s) run, ${ran - failed} passed, ${failed} failed` +
    (skippedStages ? `, ${skippedStages} not reached` : "") +
    ` — ${totalSeconds}s total`,
);

if (failed > 0) {
  console.log("\n\x1b[31mVALIDATE FAILED\x1b[0m — see the failing stage(s) above.\n");
  process.exit(1);
}
console.log("\n\x1b[32mVALIDATE PASSED\x1b[0m — every stage green.\n");
