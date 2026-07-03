// The Overview KPI card (T4.3): a 4x2 grid of tiles — label + info dot, big
// value, delta pill, and a source-colored sparkline. Presentational; the tile
// view models (value strings, delta styling, spark points) come from adapt.ts.

import { colors, radii, cardStyle, theme } from "../tokens";
import { SparkLinePath } from "../charts/SparkLine";
import type { KpiView } from "./adapt";

export function KpiGrid({ kpis, tfLabel }: { kpis: KpiView[]; tfLabel: string }) {
  return (
    <section style={{ ...cardStyle, padding: "26px 26px 28px" }}>
      <div style={{ display: "flex", alignItems: "flex-start", gap: 14, marginBottom: 22 }}>
        <div
          style={{
            width: 42,
            height: 42,
            borderRadius: radii.controlLg,
            background: theme.accentSoft,
            display: "grid",
            placeItems: "center",
            flex: "none",
          }}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke={theme.accent} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M4.9 19.1a10 10 0 0 1 0-14.2" />
            <path d="M7.8 16.2a6 6 0 0 1 0-8.4" />
            <circle cx="12" cy="12" r="2" />
            <path d="M16.2 7.8a6 6 0 0 1 0 8.4" />
            <path d="M19.1 4.9a10 10 0 0 1 0 14.2" />
          </svg>
        </div>
        <div>
          <h1 style={{ margin: 0, fontSize: 20, fontWeight: 800, letterSpacing: "-.02em" }}>Overview</h1>
          <p style={{ margin: "3px 0 0", fontSize: 13, color: colors.textMuted }}>
            Key performance indicators for your show · {tfLabel}
          </p>
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: 14 }}>
        {kpis.map((k) => (
          <div
            key={k.key}
            style={{
              background: colors.tileBg,
              border: `1px solid ${colors.tileBorder}`,
              borderRadius: radii.tile,
              padding: "16px 16px 15px",
              display: "flex",
              flexDirection: "column",
              gap: 11,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <span style={{ fontSize: 12.5, fontWeight: 600, color: colors.textSecondaryAlt }}>{k.label}</span>
              <span
                title={k.info}
                aria-label={k.info}
                style={{
                  width: 15,
                  height: 15,
                  borderRadius: "50%",
                  border: "1px solid #D7D3CA",
                  display: "grid",
                  placeItems: "center",
                  fontSize: 9,
                  color: "#B0ABA1",
                  cursor: "help",
                  flex: "none",
                }}
              >
                i
              </span>
            </div>
            <div style={{ fontSize: 29, fontWeight: 800, letterSpacing: "-.03em", lineHeight: 1 }}>{k.value}</div>
            <div style={{ display: "flex", alignItems: "flex-end", justifyContent: "space-between", gap: 8 }}>
              <span
                title={k.delta.text}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 4,
                  fontSize: 11,
                  fontWeight: 700,
                  color: k.delta.color,
                  background: k.delta.bg,
                  borderRadius: 7,
                  padding: "3px 7px",
                  maxWidth: "70%",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {k.delta.arrow} {k.delta.text}
              </span>
              {theme.sparklines && k.sparkPoints && (
                <SparkLinePath points={k.sparkPoints} color={k.sparkColor} />
              )}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
