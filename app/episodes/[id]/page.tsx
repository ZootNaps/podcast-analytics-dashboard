// Episode Analytics page (T4.4) — the per-episode detail screen.
//
// Server component: mirrors the Overview loader. It resolves the episode id,
// 404s (Next.js notFound) on a non-numeric or unknown id with a plain-language
// message, then fetches the initial bundle by calling the read layer DIRECTLY
// (one read-only connection, no self-fetch during SSR) and hands plain JSON to
// the interactive island, which switches timeframes against the JSON API route.
// `force-dynamic` keeps this per-request (it reads a live SQLite file).

import { notFound } from "next/navigation";
import { openReadOnlyDb } from "@/lib/db/client";
import { episodeMetrics } from "@/lib/db/queries/episode";
import { healthSummary } from "@/lib/db/queries/health";
import type { Timeframe } from "@/lib/db/queries/timeframe";
import { Shell } from "@/app/components/Shell";
import { adaptHealth } from "@/app/components/overview/adapt";
import { EpisodeAnalytics } from "@/app/components/episode/EpisodeAnalytics";

export const dynamic = "force-dynamic";

const INITIAL_TF: Timeframe = "30d";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^\d+$/.test(id)) notFound();
  const episodeId = Number(id);

  const db = openReadOnlyDb();
  let loaded;
  try {
    const exists = db.prepare("SELECT 1 AS v FROM episodes WHERE id = ?").get(episodeId);
    if (!exists) return notFound();
    loaded = {
      data: episodeMetrics(db, episodeId, { tf: INITIAL_TF }),
      health: adaptHealth(healthSummary(db)),
    };
  } finally {
    db.close();
  }

  return (
    <Shell connectedSources={loaded.health.connectedSources} active="episodes">
      <EpisodeAnalytics
        episodeId={episodeId}
        initialTf={INITIAL_TF}
        initialData={loaded.data}
        asOf={loaded.health.asOf}
      />
    </Shell>
  );
}
