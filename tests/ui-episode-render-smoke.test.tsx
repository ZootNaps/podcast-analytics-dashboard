// Episode render smoke test (T4.4): drives the REAL query layer against the
// seeded fixture, then server-renders the whole Episode Analytics island with
// react-dom/server (no DOM, no browser). Proves query → adapt → SVG/markup
// composes for the three-source, pre-migration, and no-YouTube episodes, and
// that the availability map actually flips what renders (quiet KPI cards, the
// launch message, the "not on YouTube" engagement state, the empty-retention
// card). Full-page nav + hover are exercised by the Playwright E2E instead.

import { describe, expect, it, beforeEach, afterEach } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { seedDashboardFixture, FIXTURE_TODAY, EP } from "./helpers/fixture";
import { episodeMetrics } from "@/lib/db/queries/episode";
import { EpisodeAnalytics } from "@/app/components/episode/EpisodeAnalytics";

let tmp: TmpDb;
const today = FIXTURE_TODAY;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-episode-smoke-");
  const db = tmp.open();
  seedDashboardFixture(db);
  // Production invariant: every episode has a megaphone_episode_total row (0/574
  // missing in the live DB). The shared fixture's Spotify-only ep100 omits it,
  // which currently trips a read-layer crash (scalar() doesn't guard an absent
  // row — reported to the T4.1 owner). Give ep100 the lifetime total a real
  // pre-migration episode always has: it accrued post-migration downloads, so it
  // has a total but still no launch curve (release predates Megaphone daily).
  db.prepare(
    "INSERT INTO megaphone_episode_total (episode_id, downloads, plays, ingestion_batch_id) VALUES (?, ?, ?, 1)",
  ).run(EP.preMigrationSpotifyOnly, 4200, 4200);
  db.close();
});
afterEach(() => tmp.cleanup());

function render(id: number, tf: "7d" | "30d" | "all") {
  const db = tmp.open();
  const data = episodeMetrics(db, id, { tf, today });
  db.close();
  return renderToStaticMarkup(
    <EpisodeAnalytics episodeId={id} initialTf={tf} initialData={data} asOf={"2026-05-31"} />,
  );
}

describe("three-source modern episode (all panels populated)", () => {
  it("renders every section, KPI values, launch bars, engagement, and two retention curves", () => {
    const html = render(EP.threeSource, "all");
    // Section headers.
    expect(html).toContain("Episode Performance Overview");
    expect(html).toContain("Daily Trends");
    expect(html).toContain("Launch Performance Timeline");
    expect(html).toContain("Engagement Analytics");
    expect(html).toContain("Platform Distribution");
    expect(html).toContain("Episode Retention");
    // Populated (not quiet): a real KPI number + the launch delta pill + T20 caption.
    expect(html).toContain("vs T20");
    expect(html).toContain("T20 median:");
    // Two retention curves drawn as SVG polylines.
    expect((html.match(/<polyline/g) ?? []).length).toBeGreaterThanOrEqual(2);
    // Engagement is available (grid, not the off-YouTube message).
    expect(html).not.toContain("isn&#x27;t on YouTube");
    // On YouTube but reach hasn't started → the CTR tile shows its quiet state.
    expect(html).toContain("First data ~Jul 4");
  });
});

describe("pre-migration Spotify-only episode", () => {
  it("shows the launch message, quiets the Megaphone/YouTube KPI cards, and empties retention", () => {
    const html = render(EP.preMigrationSpotifyOnly, "all");
    // Launch panel renders the pre-migration message instead of bars.
    expect(html).toMatch(/pre-migration episodes/i);
    // Downloads + Views cards go quiet.
    expect(html).toContain("Not on Megaphone");
    expect(html).toContain("Not on YouTube");
    // No retention curve for this episode → the card's quiet state.
    expect(html).toContain("No retention curve for this episode");
    // Header source summary: only Spotify is 'ok' → a single source.
    expect(html).toContain("1 source · synced nightly");
  });
});

describe("two-source (no YouTube) episode", () => {
  it("quiets the YouTube KPI cards and shows the off-YouTube engagement state", () => {
    const html = render(EP.noYoutubeLink, "all");
    expect(html).toContain("Not on YouTube");
    // Engagement panel renders its quiet, off-YouTube message (no grid, so no
    // CTR tile at all — audio-only episodes report no engagement).
    expect(html).toContain("isn&#x27;t on YouTube");
  });
});
