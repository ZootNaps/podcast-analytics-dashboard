// Shown by notFound() when the episode id is non-numeric or has no episode
// (T4.4). Plain-language, with a way back to the episodes list — no dashboard
// chrome, since there's no valid episode to frame.

import Link from "next/link";
import { colors, radii, cardStyle } from "@/app/components/tokens";

export default function EpisodeNotFound() {
  return (
    <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", padding: 24, background: colors.pageBg }}>
      <div style={{ ...cardStyle, maxWidth: 460, padding: "28px 30px", textAlign: "center" }}>
        <div style={{ fontSize: 40, marginBottom: 8 }}>🔍</div>
        <h1 style={{ margin: "0 0 8px", fontSize: 20, fontWeight: 800, letterSpacing: "-.02em" }}>Episode not found</h1>
        <p style={{ margin: "0 0 20px", fontSize: 13.5, color: colors.textMuted, lineHeight: 1.55 }}>
          We couldn&apos;t find an episode with that id. It may have been removed, or the link may
          be mistyped. Pick an episode from the list to see its analytics.
        </p>
        <Link
          href="/episodes"
          style={{
            display: "inline-block",
            fontSize: 13,
            fontWeight: 700,
            color: "#fff",
            background: colors.accent,
            borderRadius: radii.control,
            padding: "10px 18px",
            textDecoration: "none",
          }}
        >
          Browse all episodes →
        </Link>
      </div>
    </div>
  );
}
