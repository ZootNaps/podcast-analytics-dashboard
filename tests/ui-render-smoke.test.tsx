// Render smoke test (T4.3): drives the real query layer against a seeded DB,
// adapts the results, and server-renders the chart-bearing components with
// react-dom/server (no DOM lib, no browser). Proves the whole
// query -> adapt -> SVG path composes and that gap-honest markup reaches the DOM.
// Full-page nav (next/link) is exercised by the Playwright E2E instead.

import { describe, expect, it, beforeEach, afterEach } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { createMigratedTmpDb, type TmpDb } from "./helpers/tmpdb";
import { seedDashboardFixture, FIXTURE_TODAY } from "./helpers/fixture";
import {
  showKpis,
  showTimeline,
  platformBreakdown,
  showFollowers,
  topEpisodes,
} from "@/lib/db/queries/show";
import { healthSummary } from "@/lib/db/queries/health";
import {
  adaptKpis,
  adaptChart,
  adaptBreakdown,
  adaptFollowers,
  adaptCoverage,
  timeframeLabel,
} from "@/app/components/overview/adapt";
import { theme } from "@/app/components/tokens";
import { KpiGrid } from "@/app/components/overview/KpiGrid";
import { PlaysSection } from "@/app/components/overview/PlaysSection";
import { BreakdownCard } from "@/app/components/overview/BreakdownCard";
import { FollowersCard } from "@/app/components/overview/FollowersCard";

let tmp: TmpDb;

beforeEach(() => {
  tmp = createMigratedTmpDb("podcast-ui-smoke-");
  const db = tmp.open();
  seedDashboardFixture(db);
  db.close();
});
afterEach(() => tmp.cleanup());

const today = FIXTURE_TODAY;

describe("Overview render smoke (windowed, tf=30d)", () => {
  it("renders the KPI card, plays chart with SVG paths, breakdown, and followers", () => {
    const db = tmp.open();
    const kpis = adaptKpis(showKpis(db, { tf: "30d", today }));
    const chart = adaptChart(showTimeline(db, { tf: "30d", today }), "30d", {}, theme.chartMode);
    const breakdown = adaptBreakdown(platformBreakdown(db, { tf: "30d", today }));
    const followers = adaptFollowers(showFollowers(db, { tf: "30d", today }));
    const coverage = adaptCoverage(healthSummary(db, { now: `${today}T12:00:00Z` }));
    db.close();

    const kpiHtml = renderToStaticMarkup(<KpiGrid kpis={kpis} tfLabel={timeframeLabel("30d")} />);
    expect(kpiHtml).toContain("Overview");
    expect(kpiHtml).toContain("Total Plays");
    expect(kpiHtml).toContain("<polyline"); // sparkline

    const playsHtml = renderToStaticMarkup(
      <PlaysSection chart={chart} onToggle={() => {}} coverage={coverage} />,
    );
    expect(playsHtml).toContain("Plays over time");
    expect(playsHtml).toContain("<svg");
    expect(playsHtml).toContain("<polyline"); // at least one series drawn
    // windowed legend chips
    expect(playsHtml).toContain("Downloads");
    expect(playsHtml).toContain("YouTube views");
    expect(playsHtml).toContain("Spotify plays");

    const breakdownHtml = renderToStaticMarkup(<BreakdownCard rows={breakdown.rows} sub={breakdown.sub} />);
    expect(breakdownHtml).toContain("Platform breakdown");

    const followersHtml = renderToStaticMarkup(<FollowersCard view={followers} />);
    expect(followersHtml).toContain("Spotify followers");
  });
});

describe("Overview render smoke (all-time stitched)", () => {
  it("renders the boundary annotation, era chips, and the Coverage row", () => {
    const db = tmp.open();
    const timeline = showTimeline(db, { tf: "all", today });
    const chart = adaptChart(timeline, "all", {}, theme.chartMode);
    const coverage = adaptCoverage(healthSummary(db, { now: `${today}T12:00:00Z` }));
    db.close();

    expect(timeline.mode).toBe("stitched");
    const html = renderToStaticMarkup(
      <PlaysSection chart={chart} onToggle={() => {}} coverage={coverage} />,
    );
    expect(html).toContain("source change: Spotify plays");
    expect(html).toContain("Coverage");
    expect(html).toContain("Anchor era");
  });

  it("all-time top-episodes ranks by Total Plays", () => {
    const db = tmp.open();
    const top = topEpisodes(db, { tf: "all", today });
    db.close();
    expect(top.rankBy).toBe("total_plays");
  });
});
