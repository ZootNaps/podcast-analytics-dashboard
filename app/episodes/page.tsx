// Episodes list page (T4.4b) — every episode, newest first, each row linking to
// /episodes/{id}. Reachable from the permanent sidebar "Episodes" nav item.
//
// Server component: loads the reverse-chronological roster directly from the read
// layer (one read-only connection, no self-fetch during SSR — the same pattern as
// the Overview home page), adapts it to plain view models, and hands them to the
// client island that owns the title filter. The full 574-row list is delivered
// once and filtered client-side. force-dynamic keeps it per-request against the
// live SQLite file rather than prerendered at build time.

import { openReadOnlyDb } from "@/lib/db/client";
import { listEpisodes } from "@/lib/db/queries/episodes-list";
import { healthSummary } from "@/lib/db/queries/health";
import { Shell } from "../components/Shell";
import { adaptHealth } from "../components/overview/adapt";
import { adaptEpisodesList } from "../components/episodes-list/adapt";
import { EpisodesList } from "../components/episodes-list/EpisodesList";

export const dynamic = "force-dynamic";

function loadEpisodes(): {
  list: ReturnType<typeof listEpisodes>;
  health: ReturnType<typeof healthSummary>;
} {
  const db = openReadOnlyDb();
  try {
    return { list: listEpisodes(db), health: healthSummary(db) };
  } finally {
    db.close();
  }
}

export default function EpisodesPage() {
  const { list, health } = loadEpisodes();
  const view = adaptEpisodesList(list);
  const healthView = adaptHealth(health);

  return (
    <Shell connectedSources={healthView.connectedSources} active="episodes">
      <EpisodesList view={view} />
    </Shell>
  );
}
