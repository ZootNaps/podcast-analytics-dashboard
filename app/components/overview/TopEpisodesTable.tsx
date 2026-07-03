// Top episodes table (T4.3): rank, title + publish date, a 3-color source-mix
// bar, the rank metric value, and the vs-T20 delta. The value column relabels
// itself (Downloads for windowed, Total Plays for all-time) from the query's
// rankBy. "View all episodes" links to the real /episodes route (T4.4b).

import Link from "next/link";
import { colors, radii, cardStyle, theme } from "../tokens";
import type { TopEpisodeView } from "./adapt";

const GRID = "28px 1fr 150px 130px 88px";

export function TopEpisodesTable({
  rows,
  columnLabel,
  trendLabel,
  tfLabel,
}: {
  rows: TopEpisodeView[];
  columnLabel: string;
  trendLabel: string;
  tfLabel: string;
}) {
  return (
    <section style={{ ...cardStyle, padding: "22px 24px 8px", marginTop: 18 }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 16 }}>
        <div>
          <h2 style={{ margin: "0 0 3px", fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>Top episodes</h2>
          <p style={{ margin: 0, fontSize: 12.5, color: colors.textMuted }}>
            Ranked by {columnLabel} · {tfLabel} · {trendLabel}
          </p>
        </div>
        <Link
          href="/episodes"
          style={{ fontSize: 12.5, fontWeight: 700, color: theme.accent, textDecoration: "none" }}
        >
          View all episodes →
        </Link>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: GRID,
          gap: 14,
          alignItems: "center",
          padding: "0 4px 10px",
          fontSize: 10.5,
          fontWeight: 700,
          letterSpacing: ".05em",
          textTransform: "uppercase",
          color: colors.textFaint,
          borderBottom: `1px solid ${colors.gridLine}`,
        }}
      >
        <span>#</span>
        <span>Episode</span>
        <span>Source mix</span>
        <span style={{ textAlign: "right" }}>{columnLabel}</span>
        <span style={{ textAlign: "right" }}>vs T20</span>
      </div>

      {rows.length === 0 && (
        <div style={{ padding: "18px 4px", fontSize: 12.5, color: colors.textMuted }}>
          No episodes with data in this timeframe yet.
        </div>
      )}

      {rows.map((e) => (
        <div
          key={e.episodeId}
          style={{
            display: "grid",
            gridTemplateColumns: GRID,
            gap: 14,
            alignItems: "center",
            padding: "14px 4px",
            borderBottom: `1px solid ${colors.rowBorder}`,
          }}
        >
          <span style={{ fontSize: 14, fontWeight: 800, color: "#C7C3BA", textAlign: "center" }}>{e.rank}</span>
          <div style={{ minWidth: 0 }}>
            <div style={{ fontSize: 13.5, fontWeight: 700, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
              {e.title}
            </div>
            <div style={{ fontSize: 11.5, color: colors.textMuted, marginTop: 2 }}>{e.dateLabel}</div>
          </div>
          {/* A 2px surface-gap between segments (dataviz mark spec) — the
              secondary encoding that keeps the Megaphone-orange / YouTube-red
              pair distinguishable, since those two source colors sit inside the
              color-blind confusion band and here abut with no legend. The inset
              shadow paints the gap without shifting the segments' proportions. */}
          <div style={{ display: "flex", height: 8, borderRadius: 5, overflow: "hidden", background: colors.gridLine, width: 130 }}>
            {e.mix.map((seg, i) => (
              <div
                key={i}
                style={{
                  width: seg.width,
                  background: seg.color,
                  boxShadow: i < e.mix.length - 1 ? `inset -2px 0 0 ${colors.cardBg}` : undefined,
                }}
              />
            ))}
          </div>
          <span style={{ fontSize: 15, fontWeight: 800, textAlign: "right", letterSpacing: "-.02em" }}>{e.valueLabel}</span>
          <span style={{ fontSize: 12.5, fontWeight: 700, textAlign: "right", color: e.delta.color }}>
            {e.delta.arrow} {e.delta.text}
          </span>
        </div>
      ))}
    </section>
  );
}
