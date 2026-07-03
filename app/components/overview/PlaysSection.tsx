// The "Plays over time" section (T4.3). Wraps the generic TimeSeriesChart with
// the handoff's chrome: header + total, legend-chip toggles (windowed) OR era
// chips + a Coverage row (all-time stitched). All chart geometry is upstream in
// adapt.ts; this file is layout + the toggle affordance.

import { colors, radii, cardStyle } from "../tokens";
import { TimeSeriesChart } from "../charts/TimeSeriesChart";
import type { ChartVM, CoverageEntry, SourceToggle } from "./adapt";
import type { SourceKey } from "../tokens";

function ToggleChip({ t, onToggle }: { t: SourceToggle; onToggle: (k: SourceKey) => void }) {
  return (
    <button
      onClick={() => onToggle(t.key)}
      aria-pressed={!t.hidden}
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 7,
        fontFamily: "inherit",
        fontSize: 11.5,
        fontWeight: 600,
        color: t.hidden ? "#B0ABA1" : colors.textSecondary,
        background: t.hidden ? "#FAF9F6" : colors.cardBg,
        border: `1px solid ${colors.chipBorder}`,
        borderRadius: radii.pill,
        padding: "6px 11px",
        cursor: "pointer",
        textDecoration: t.hidden ? "line-through" : "none",
        opacity: t.hidden ? 0.7 : 1,
        userSelect: "none",
      }}
    >
      <span style={{ width: 9, height: 9, borderRadius: 3, background: t.hidden ? "#C7C3BA" : t.color }} />
      {t.name}
      <span style={{ fontWeight: 700, opacity: 0.65 }}>{t.total}</span>
    </button>
  );
}

export function PlaysSection({
  chart,
  onToggle,
  coverage,
}: {
  chart: ChartVM;
  onToggle: (k: SourceKey) => void;
  coverage: CoverageEntry[];
}) {
  const hiddenBits =
    chart.mode === "windowed" ? chart.toggles.map((t) => (t.hidden ? "1" : "0")).join("") : "";
  const resetKey = `${chart.mode}:${chart.indexCount}:${hiddenBits}`;

  return (
    <section style={{ ...cardStyle, padding: "22px 24px 20px", marginTop: 18 }}>
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 20, flexWrap: "wrap" }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>Plays over time</h2>
          <p style={{ margin: "4px 0 0", fontSize: 12.5, color: colors.textMuted }}>
            <b style={{ color: colors.textPrimary, fontWeight: 700 }}>{chart.totalLabel}</b> {chart.sub}
          </p>
        </div>

        {chart.mode === "stitched" ? (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {chart.eras.map((p) => (
              <span
                key={p.key}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 7,
                  fontSize: 11.5,
                  fontWeight: 600,
                  color: colors.textSecondary,
                  background: colors.cardBg,
                  border: `1px solid ${colors.chipBorder}`,
                  borderRadius: radii.pill,
                  padding: "6px 11px",
                }}
              >
                <span style={{ width: 9, height: 9, borderRadius: 3, background: p.color }} />
                {p.name}
              </span>
            ))}
          </div>
        ) : (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {chart.toggles.map((t) => (
              <ToggleChip key={t.key} t={t} onToggle={onToggle} />
            ))}
          </div>
        )}
      </div>

      <TimeSeriesChart
        layers={chart.layers}
        yTicks={chart.yTicks}
        axisTicks={chart.axisTicks}
        indexCount={chart.indexCount}
        annotation={chart.mode === "stitched" ? chart.annotation : null}
        tooltip={chart.tooltip}
        resetKey={resetKey}
      />

      {chart.mode === "stitched" && (
        <div
          style={{
            display: "flex",
            gap: 16,
            flexWrap: "wrap",
            alignItems: "center",
            margin: "16px 0 0 52px",
            fontSize: 11,
            color: colors.textMuted,
          }}
        >
          <span style={{ fontWeight: 700, textTransform: "uppercase", letterSpacing: ".05em", fontSize: 10, color: colors.textFaint }}>
            Coverage
          </span>
          {coverage.map((c) => (
            <span key={c.key} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <span style={{ width: 8, height: 8, borderRadius: 3, background: c.color }} />
              {c.label}
            </span>
          ))}
        </div>
      )}
    </section>
  );
}
