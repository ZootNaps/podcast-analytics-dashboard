// Episodes list table (T4.4b) — the roster grid, extending the Overview's
// top-episodes visual language (same tokens, card surface, 10.5px uppercase
// headers). Each row is a whole-row link to /episodes/{id} with a hover wash.
// Presentational + pure: the client island (EpisodesList) owns the filter state
// and hands this the already-filtered rows, so this renders fine server-side.

import Link from "next/link";
import { colors, cardStyle } from "../tokens";
import { EMDASH } from "../format";
import type { EpisodeRowView } from "./adapt";

// #, Episode (title + date), Source mix bar, Downloads (right), vs T20 (right).
const GRID = "40px 1fr 168px 118px 72px";
const ROW_CLASS = "epl-row";
const MIX_BAR_WIDTH = 148;

export function EpisodesTable({ rows, query }: { rows: EpisodeRowView[]; query: string }) {
  return (
    <section style={{ ...cardStyle, padding: "6px 22px 10px", marginTop: 16 }}>
      {/* Hover wash on the whole-row link — a scoped rule so no per-row state is
          needed and the markup still renders identically server-side. */}
      <style
        dangerouslySetInnerHTML={{
          __html: `.${ROW_CLASS}{transition:background .12s ease}.${ROW_CLASS}:hover{background:${colors.tileBg}}`,
        }}
      />

      <div
        style={{
          display: "grid",
          gridTemplateColumns: GRID,
          gap: 14,
          alignItems: "center",
          padding: "14px 10px 10px",
          fontSize: 10.5,
          fontWeight: 700,
          letterSpacing: ".05em",
          textTransform: "uppercase",
          color: colors.textFaint,
          borderBottom: `1px solid ${colors.gridLine}`,
        }}
      >
        <span style={{ textAlign: "center" }}>#</span>
        <span>Episode</span>
        <span>Source mix</span>
        <span style={{ textAlign: "right" }}>Downloads</span>
        <span style={{ textAlign: "right" }}>vs T20</span>
      </div>

      {rows.length === 0 && (
        <div style={{ padding: "24px 10px", fontSize: 12.5, color: colors.textMuted }}>
          No episodes match “{query.trim()}”.
        </div>
      )}

      {rows.map((e) => (
        <Link
          key={e.id}
          href={e.href}
          className={ROW_CLASS}
          style={{
            display: "grid",
            gridTemplateColumns: GRID,
            gap: 14,
            alignItems: "center",
            padding: "13px 10px",
            borderBottom: `1px solid ${colors.rowBorder}`,
            textDecoration: "none",
            color: "inherit",
            borderRadius: 9,
          }}
        >
          <span style={{ fontSize: 13.5, fontWeight: 800, color: "#C7C3BA", textAlign: "center" }}>
            {e.numberLabel}
          </span>

          <div style={{ minWidth: 0 }}>
            <div
              style={{
                fontSize: 13.5,
                fontWeight: 700,
                whiteSpace: "nowrap",
                overflow: "hidden",
                textOverflow: "ellipsis",
                color: colors.textPrimary,
              }}
            >
              {e.title}
            </div>
            <div
              style={{
                fontSize: 11.5,
                marginTop: 2,
                color: e.dateUnknown ? colors.textFaint : colors.textMuted,
                fontStyle: e.dateUnknown ? "italic" : "normal",
              }}
            >
              {e.dateLabel}
            </div>
          </div>

          {/* 2px surface-gap between segments (dataviz mark spec): the
              secondary encoding that keeps Megaphone-orange / YouTube-red — a
              color-blind confusion pair — readable where they abut. The inset
              shadow paints the gap without altering the segments' proportions. */}
          <div
            style={{
              display: "flex",
              height: 8,
              width: MIX_BAR_WIDTH,
              borderRadius: 5,
              overflow: "hidden",
              background: colors.gridLine,
            }}
          >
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

          <span
            style={{
              fontSize: 14.5,
              fontWeight: 800,
              textAlign: "right",
              letterSpacing: "-.02em",
              color: e.downloadsLabel === EMDASH ? colors.textFaint : colors.textPrimary,
            }}
          >
            {e.downloadsLabel}
          </span>

          {/* This list has no T20 benchmark — a neutral em-dash pill keeps the
              column consistent with the Overview's top-episodes table. */}
          <span
            style={{
              justifySelf: "end",
              fontSize: 11,
              fontWeight: 700,
              color: colors.neutralText,
              background: colors.neutralBg,
              borderRadius: 20,
              padding: "3px 10px",
            }}
          >
            {EMDASH}
          </span>
        </Link>
      ))}
    </section>
  );
}
