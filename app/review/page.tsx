// Match review queue (T4.5) — the human path for ambiguous episode matches
// (PRD F1 Scenario 2: never a silent mis-join). This is an internal utility page
// reached by URL (/review); it is deliberately NOT in the sidebar nav.
//
// Server component: reads the queue directly via one read-only connection (the
// Overview pattern — no self-fetch during SSR) and hands a plain view model to
// the interactive island, which POSTs decisions to /api/review/{linkId} and
// re-fetches. `force-dynamic` keeps it per-request (it reads a live SQLite file).

import { openReadOnlyDb } from "@/lib/db/client";
import { reviewQueue } from "@/lib/db/queries/review";
import { healthSummary } from "@/lib/db/queries/health";
import { Shell } from "../components/Shell";
import { adaptHealth } from "../components/overview/adapt";
import { colors } from "../components/tokens";
import { adaptReviewQueue } from "../components/review/adapt";
import { AllClearCard } from "../components/review/AllClearCard";
import { ReviewQueue } from "../components/review/ReviewQueue";

export const dynamic = "force-dynamic";

function load() {
  const db = openReadOnlyDb();
  try {
    return { items: reviewQueue(db), health: healthSummary(db) };
  } finally {
    db.close();
  }
}

export default function Page() {
  const { items, health } = load();
  const view = adaptReviewQueue(items);
  const { connectedSources } = adaptHealth(health);

  return (
    // No `active` nav id: /review is a URL-only tool, absent from the sidebar nav.
    <Shell connectedSources={connectedSources}>
      <header style={{ marginBottom: 20, maxWidth: 660 }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: 12,
            marginBottom: 6,
          }}
        >
          <h1 style={{ margin: 0, fontSize: 20, fontWeight: 800, letterSpacing: "-.02em" }}>
            Match review
          </h1>
          <span style={{ fontSize: 12.5, fontWeight: 600, color: colors.textMuted }}>
            {view.length === 0 ? "All clear" : `${view.length} waiting`}
          </span>
        </div>
        <p style={{ margin: 0, fontSize: 13, color: colors.textSecondary, lineHeight: 1.55 }}>
          When a Spotify episode can&apos;t be matched to a single show episode with confidence, it&apos;s
          parked here instead of guessed — so a wrong match never slips into your numbers. Confirming or
          rejecting is permanent: the nightly matcher keeps your decision and never re-guesses it.
        </p>
      </header>

      {view.length === 0 ? <AllClearCard /> : <ReviewQueue items={view} />}
    </Shell>
  );
}
