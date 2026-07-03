// Daily Trends section (T4.4): the two-series (Podcast plays + YouTube views)
// gap-aware chart with CHECKBOX-style legend toggles (the design's affordance).
// The chart surface is the shared, tested TimeSeriesChart — this file owns the
// header, the checkbox legend, and passing the adapter's layers/ticks/tooltip
// through. Toggling a checkbox hides that series and rescales the Y axis.

import { colors, cardStyle } from "../tokens";
import { TimeSeriesChart } from "../charts/TimeSeriesChart";
import type { DailyTrendsView, DailyLegendItem } from "./adapt";

function LegendCheckbox({ item, onToggle }: { item: DailyLegendItem; onToggle: (k: "podcast" | "youtube") => void }) {
  return (
    <button
      type="button"
      onClick={() => onToggle(item.key)}
      aria-pressed={item.on}
      style={{
        display: "flex",
        alignItems: "center",
        gap: 7,
        fontFamily: "inherit",
        fontSize: 12,
        fontWeight: 600,
        color: item.on ? colors.textSecondary : colors.textFaintAlt,
        background: "none",
        border: "none",
        padding: 0,
        cursor: "pointer",
        userSelect: "none",
      }}
    >
      <span
        style={{
          width: 15,
          height: 15,
          borderRadius: 5,
          border: `1.5px solid ${item.on ? item.color : colors.textFaintAlt}`,
          background: item.on ? item.color : colors.cardBg,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          fontSize: 10,
          fontWeight: 800,
          color: "#fff",
          lineHeight: 1,
          flex: "none",
        }}
      >
        {item.on ? "✓" : ""}
      </span>
      {item.name}
    </button>
  );
}

export function DailyTrends({
  view,
  onToggle,
}: {
  view: DailyTrendsView;
  onToggle: (k: "podcast" | "youtube") => void;
}) {
  const hiddenBits = view.legend.map((l) => (l.on ? "1" : "0")).join("");
  const resetKey = `daily:${view.indexCount}:${hiddenBits}`;

  return (
    <section style={{ ...cardStyle, padding: "22px 24px 20px", marginTop: 18 }}>
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 16, flexWrap: "wrap" }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>Daily Trends</h2>
          <p style={{ margin: "4px 0 0", fontSize: 12.5, color: colors.textMuted }}>
            Daily plays by source · {view.rangeLabel} · sources add up to Total Plays
          </p>
        </div>
        <div style={{ display: "flex", gap: 14, alignItems: "center", flexWrap: "wrap" }}>
          {view.legend.map((l) => (
            <LegendCheckbox key={l.key} item={l} onToggle={onToggle} />
          ))}
        </div>
      </div>

      {view.indexCount === 0 ? (
        <div style={{ padding: "40px 4px", fontSize: 12.5, color: colors.textMuted }}>
          No daily data in this timeframe yet.
        </div>
      ) : (
        <TimeSeriesChart
          layers={view.layers}
          yTicks={view.yTicks}
          axisTicks={view.axisTicks}
          indexCount={view.indexCount}
          tooltip={view.tooltip}
          resetKey={resetKey}
          height={280}
        />
      )}
    </section>
  );
}
