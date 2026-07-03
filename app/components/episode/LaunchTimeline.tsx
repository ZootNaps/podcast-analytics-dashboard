// Launch Performance Timeline (T4.4): 4 cumulative-download rows (Day 1/2/3 /
// Week 1), each a colored progress bar with a dark tick at the trailing-20
// median position. Publish-anchored — it never moves with the timeframe. A
// pre-migration episode has no launch curve, so the panel renders the message
// card instead of bars; a row whose benchmark is thin drops the fake tick and
// shows the coverage note. The cohort caveat is always visible below the header.

import { colors, cardStyle } from "../tokens";
import type { LaunchView, LaunchRowView } from "./adapt";

function Row({ row }: { row: LaunchRowView }) {
  return (
    <div>
      <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", marginBottom: 7 }}>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontSize: 13, fontWeight: 700 }}>{row.label}</span>
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 700,
              color: row.delta.color,
              background: row.delta.bg,
              borderRadius: 7,
              padding: "2px 7px",
            }}
          >
            {row.delta.arrow} {row.delta.text} vs T20
          </span>
        </span>
        <div style={{ textAlign: "right" }}>
          <span style={{ fontSize: 15, fontWeight: 800, letterSpacing: "-.02em" }}>{row.valueLabel}</span>{" "}
          <span style={{ fontSize: 11, color: colors.textMuted }}>{row.pctOfTotal}</span>
        </div>
      </div>
      <div style={{ position: "relative", height: 11, borderRadius: 6, background: colors.gridLine }}>
        <div style={{ height: "100%", borderRadius: 6, width: row.barWidth, background: row.color }} />
        {row.benchLeft !== null && (
          <div
            style={{
              position: "absolute",
              left: row.benchLeft,
              top: -3,
              height: 17,
              width: 2,
              borderRadius: 2,
              background: colors.textPrimary,
              opacity: 0.4,
            }}
          />
        )}
      </div>
      {row.coverageNote && (
        <div style={{ fontSize: 10.5, color: colors.textFaint, marginTop: 5 }}>{row.coverageNote}</div>
      )}
    </div>
  );
}

export function LaunchTimeline({ view }: { view: LaunchView }) {
  return (
    <section style={{ ...cardStyle, padding: "22px 24px" }}>
      <h2 style={{ margin: "0 0 2px", fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>Launch Performance Timeline</h2>
      <p style={{ margin: "0 0 4px", fontSize: 12.5, color: colors.textMuted }}>
        Cumulative plays after publishing, day-level · ▏marker = trailing-20 median
      </p>

      {view.preMigration ? (
        <div
          style={{
            marginTop: 16,
            background: colors.tileBg,
            border: `1px solid ${colors.tileBorder}`,
            borderRadius: 14,
            padding: "18px 16px",
            fontSize: 12.5,
            color: colors.textSecondary,
            lineHeight: 1.5,
          }}
        >
          {view.message}
        </div>
      ) : (
        <>
          {view.benchmarkNote && (
            <p style={{ margin: "0 0 16px", fontSize: 11, color: colors.textFaint }}>{view.benchmarkNote}</p>
          )}
          <div style={{ display: "flex", flexDirection: "column", gap: 18, marginTop: view.benchmarkNote ? 0 : 16 }}>
            {view.rows.map((r) => (
              <Row key={r.key} row={r} />
            ))}
          </div>
        </>
      )}
    </section>
  );
}
