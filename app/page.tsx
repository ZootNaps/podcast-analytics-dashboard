// Show Overview (T4.3) — the dashboard's home screen.
//
// Server component: fetches the initial 7-day bundle by calling the read-layer
// queries DIRECTLY (one read-only connection, no self-fetch during SSR) and
// hands plain JSON to the interactive island, which switches timeframes against
// the JSON API routes. `force-dynamic` keeps this per-request (it reads a live
// SQLite file) rather than prerendered at build time.

import { openReadOnlyDb } from "@/lib/db/client";
import {
  showKpis,
  showTimeline,
  platformBreakdown,
  showFollowers,
  topEpisodes,
} from "@/lib/db/queries/show";
import { healthSummary } from "@/lib/db/queries/health";
import type { Timeframe } from "@/lib/db/queries/timeframe";
import { Shell } from "./components/Shell";
import { Overview, type OverviewData } from "./components/overview/Overview";
import { adaptHealth, adaptCoverage } from "./components/overview/adapt";

export const dynamic = "force-dynamic";

const INITIAL_TF: Timeframe = "7d";

function loadInitial(): { data: OverviewData; health: ReturnType<typeof healthSummary> } {
  const db = openReadOnlyDb();
  try {
    return {
      data: {
        kpis: showKpis(db, { tf: INITIAL_TF }),
        timeline: showTimeline(db, { tf: INITIAL_TF }),
        breakdown: platformBreakdown(db, { tf: INITIAL_TF }),
        followers: showFollowers(db, { tf: INITIAL_TF }),
        topEpisodes: topEpisodes(db, { tf: INITIAL_TF }),
      },
      health: healthSummary(db),
    };
  } finally {
    db.close();
  }
}

export default function Page() {
  const { data, health } = loadInitial();
  const healthView = adaptHealth(health);
  const coverage = adaptCoverage(health);

  return (
    <Shell connectedSources={healthView.connectedSources} active="overview">
      <Overview
        initialTf={INITIAL_TF}
        initialData={data}
        health={healthView}
        coverage={coverage}
        asOf={healthView.asOf}
      />
    </Shell>
  );
}
