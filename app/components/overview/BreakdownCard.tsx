// Platform breakdown card (T4.3): per-source horizontal bars showing each
// source's contribution to the mixed-units Total Plays. Bar widths are relative
// to the largest source (the handoff's ratio bars); the "%" is share of total.

import { colors, radii, cardStyle } from "../tokens";
import type { BreakdownRowView } from "./adapt";

export function BreakdownCard({ rows, sub }: { rows: BreakdownRowView[]; sub: string }) {
  return (
    <section style={{ ...cardStyle, padding: "22px 24px" }}>
      <h2 style={{ margin: "0 0 3px", fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>Platform breakdown</h2>
      <p style={{ margin: "0 0 20px", fontSize: 12.5, color: colors.textMuted }}>{sub}</p>
      <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
        {rows.map((b) => (
          <div key={b.key} style={{ display: "flex", alignItems: "center", gap: 13 }}>
            <div
              style={{
                width: 34,
                height: 34,
                borderRadius: 9,
                background: b.soft,
                display: "grid",
                placeItems: "center",
                flex: "none",
                fontWeight: 800,
                fontSize: 14,
                color: b.color,
              }}
            >
              {b.initial}
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 10, marginBottom: 6 }}>
                <span style={{ fontSize: 13, fontWeight: 700 }}>{b.name}</span>
                <span style={{ fontSize: 12, color: colors.textMuted }}>
                  <b style={{ color: colors.textPrimary, fontWeight: 700 }}>{b.countLabel}</b> · {b.pctLabel}
                </span>
              </div>
              <div style={{ height: 9, borderRadius: 5, background: colors.gridLine, overflow: "hidden" }}>
                <div style={{ height: "100%", borderRadius: 5, width: b.barPct, background: b.color }} />
              </div>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
