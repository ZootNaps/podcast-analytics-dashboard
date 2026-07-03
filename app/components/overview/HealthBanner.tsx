// The persistent health banner (T4.3, PRD F2). Slim, sits above the main
// content, and appears ONLY when a source is stale/failed or matches await
// review — fresh + nothing to review renders nothing. Plain-language so Gus can
// act without reading logs. The sidebar's Connected-sources list always shows
// per-source status regardless of this banner.

import Link from "next/link";
import { colors, radii } from "../tokens";
import type { HealthView } from "./adapt";

export function HealthBanner({ health }: { health: HealthView }) {
  if (health.degraded.length === 0 && health.reviewCount === 0) return null;

  return (
    <div
      role="status"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 6,
        background: "#FBF2E2",
        border: "1px solid #F0DFBC",
        borderRadius: radii.controlLg,
        padding: "11px 14px",
        marginBottom: 16,
        fontSize: 12.5,
        color: "#7A5A17",
      }}
    >
      {health.degraded.map((d) => (
        <div key={d.key} style={{ display: "flex", alignItems: "flex-start", gap: 8 }}>
          <span aria-hidden="true" style={{ fontSize: 12, lineHeight: "18px" }}>
            ⚠
          </span>
          <span>{d.message}</span>
        </div>
      ))}
      {health.reviewCount > 0 && (
        <div style={{ display: "flex", alignItems: "flex-start", gap: 8 }}>
          <span aria-hidden="true" style={{ fontSize: 12, lineHeight: "18px" }}>
            ⚠
          </span>
          <span>
            {health.reviewCount} episode match{health.reviewCount === 1 ? "" : "es"} need{health.reviewCount === 1 ? "s" : ""} review —{" "}
            <Link href="/review" style={{ color: colors.accent, fontWeight: 700, textDecoration: "none" }}>
              resolve in the review queue →
            </Link>
          </span>
        </div>
      )}
    </div>
  );
}
