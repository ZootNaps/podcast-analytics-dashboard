// Platform Distribution vs T20 (T4.4): per-source rows — icon tile, name, count,
// a ▲/▼ delta pill vs the trailing-20 median, the share-of-total caption with
// the "T20 median: N" figure, and a share bar. Uses LIFETIME totals (a platform
// mix is a lifetime characteristic), so it does NOT follow the timeframe. A row
// whose cohort is thinner than the window shows the coverage note.

import { colors, cardStyle } from "../tokens";
import type { DistributionRowView } from "./adapt";

function Row({ row }: { row: DistributionRowView }) {
  return (
    <div>
      <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 10 }}>
        <div
          style={{
            width: 36,
            height: 36,
            borderRadius: 10,
            background: row.soft,
            display: "grid",
            placeItems: "center",
            flex: "none",
            fontWeight: 800,
            fontSize: 15,
            color: row.color,
          }}
        >
          {row.initial}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 14, fontWeight: 700 }}>{row.name}</div>
          <div style={{ fontSize: 12, color: colors.textMuted }}>{row.countLabel}</div>
        </div>
        <div style={{ textAlign: "right", flex: "none" }}>
          <span
            style={{
              fontSize: 11,
              fontWeight: 700,
              color: row.delta.color,
              background: row.delta.bg,
              borderRadius: 7,
              padding: "3px 8px",
            }}
          >
            {row.delta.arrow} {row.delta.text}
          </span>
          <div style={{ fontSize: 10.5, color: colors.textFaint, marginTop: 3 }}>vs T20 median</div>
        </div>
      </div>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: colors.textMuted, marginBottom: 6 }}>
        <span>{row.pctLabel}</span>
        <span>{row.benchLabel}</span>
      </div>
      <div style={{ height: 9, borderRadius: 5, background: colors.gridLine, overflow: "hidden" }}>
        <div style={{ height: "100%", borderRadius: 5, width: row.barWidth, background: row.color }} />
      </div>
      {row.coverageNote && (
        <div style={{ fontSize: 10.5, color: colors.textFaint, marginTop: 5 }}>{row.coverageNote}</div>
      )}
    </div>
  );
}

export function Distribution({ rows }: { rows: DistributionRowView[] }) {
  return (
    <section style={{ ...cardStyle, padding: "22px 24px" }}>
      <h2 style={{ margin: "0 0 20px", fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>
        Platform Distribution{" "}
        <span style={{ fontWeight: 600, color: colors.textMuted, fontSize: 13 }}>vs trailing-20 median</span>
      </h2>
      <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
        {rows.map((r) => (
          <Row key={r.key} row={r} />
        ))}
      </div>
    </section>
  );
}
