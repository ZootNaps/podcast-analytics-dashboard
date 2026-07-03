// Engagement Analytics (T4.4): YouTube-only 2×3 grid + the score badge. Five of
// the six cells are simple metric tiles; the fifth slot is the agreed richer CTR
// treatment (CTR value + vs-T20 delta chip + 7-day-smoothed sparkline +
// impressions small-print + "lags ~2 days" tag), degrading to a quiet state
// while reach data is still landing. When the episode isn't on YouTube the whole
// panel goes quiet — audio apps report no engagement.

import { colors, cardStyle } from "../tokens";
import { SparkLinePath } from "../charts/SparkLine";
import type { EngagementView, EngagementCellView, CtrTileView } from "./adapt";

interface Glyph {
  glyph: string;
  color: string;
  soft: string;
}

const CELL_GLYPH: Record<string, Glyph> = {
  likes: { glyph: "♥", color: "#1E63C4", soft: "rgba(30,99,196,.13)" },
  comments: { glyph: "❝", color: "#1B9E4B", soft: "rgba(29,185,84,.13)" },
  shares: { glyph: "⇗", color: "#6C4CF0", soft: "rgba(108,76,240,.13)" },
  subscribers: { glyph: "＋", color: "#E4642F", soft: "rgba(242,104,60,.14)" },
  total_engagement: { glyph: "✦", color: "#EC4899", soft: "rgba(236,72,153,.13)" },
};
const CTR_GLYPH: Glyph = { glyph: "◎", color: "#6366F1", soft: "rgba(99,102,241,.13)" };

function GlyphTile({ g }: { g: Glyph }) {
  return (
    <div
      style={{
        width: 32,
        height: 32,
        borderRadius: 9,
        background: g.soft,
        display: "grid",
        placeItems: "center",
        flex: "none",
        fontWeight: 800,
        fontSize: 14,
        color: g.color,
      }}
    >
      {g.glyph}
    </div>
  );
}

function Tag({ text }: { text: string }) {
  return (
    <span
      style={{
        fontSize: 9.5,
        fontWeight: 600,
        color: colors.textMuted,
        border: `1px solid ${colors.chipBorder}`,
        borderRadius: 20,
        padding: "1px 8px",
        marginTop: 4,
        display: "inline-block",
      }}
    >
      {text}
    </span>
  );
}

function Cell({ cell }: { cell: EngagementCellView }) {
  const g = CELL_GLYPH[cell.key] ?? CTR_GLYPH;
  return (
    <div style={{ display: "flex", gap: 11, alignItems: "flex-start" }}>
      <GlyphTile g={g} />
      <div style={{ minWidth: 0 }}>
        <div style={{ fontSize: 12, color: colors.textMuted, fontWeight: 500 }}>{cell.label}</div>
        <div style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
          <span style={{ fontSize: 19, fontWeight: 800, letterSpacing: "-.02em" }}>{cell.value}</span>
          {cell.sub && <span style={{ fontSize: 11, color: colors.textFaint }}>{cell.sub}</span>}
        </div>
        <Tag text={cell.tag} />
      </div>
    </div>
  );
}

function CtrCell({ ctr }: { ctr: CtrTileView }) {
  return (
    <div style={{ display: "flex", gap: 11, alignItems: "flex-start" }}>
      <GlyphTile g={CTR_GLYPH} />
      <div style={{ minWidth: 0, flex: 1 }}>
        <div style={{ fontSize: 12, color: colors.textMuted, fontWeight: 500 }}>CTR · last 28 days</div>
        {ctr.quiet ? (
          <>
            <div style={{ fontSize: 15, fontWeight: 700, color: colors.textFaint, marginTop: 2 }}>{ctr.quiet}</div>
            <Tag text={ctr.lastUpdatedLabel} />
          </>
        ) : (
          <>
            <div style={{ display: "flex", alignItems: "baseline", gap: 6, flexWrap: "wrap" }}>
              <span style={{ fontSize: 19, fontWeight: 800, letterSpacing: "-.02em" }}>{ctr.ctrLabel}</span>
              {ctr.delta && (
                <span
                  style={{
                    fontSize: 10,
                    fontWeight: 700,
                    color: ctr.delta.color,
                    background: ctr.delta.bg,
                    borderRadius: 6,
                    padding: "1px 6px",
                  }}
                >
                  {ctr.delta.arrow} {ctr.delta.text}
                </span>
              )}
              {ctr.sparkPoints && (
                <span style={{ marginLeft: 2 }}>
                  <SparkLinePath points={ctr.sparkPoints} color={CTR_GLYPH.color} width={52} height={16} />
                </span>
              )}
            </div>
            {ctr.impressionsLabel && (
              <div style={{ fontSize: 10.5, color: colors.textFaint, marginTop: 2 }}>{ctr.impressionsLabel}</div>
            )}
            <Tag text={ctr.lastUpdatedLabel} />
          </>
        )}
      </div>
    </div>
  );
}

export function Engagement({ view }: { view: EngagementView }) {
  // Grid order (design): likes, comments, shares, subscribers, [CTR], total.
  const bySlot = new Map(view.cells.map((c) => [c.key, c]));
  const slot = (k: string) => bySlot.get(k);

  return (
    <section style={{ ...cardStyle, padding: "22px 24px" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start" }}>
        <div>
          <h2 style={{ margin: "0 0 2px", fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>Engagement Analytics</h2>
          <p style={{ margin: 0, fontSize: 12.5, color: colors.textMuted }}>YouTube only — audio apps don&apos;t report engagement</p>
        </div>
        <div style={{ textAlign: "center", flex: "none" }}>
          <div style={{ fontSize: 26, fontWeight: 800, color: view.score.color, lineHeight: 1 }}>{view.score.value}</div>
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 700,
              color: colors.textMuted,
              background: colors.neutralBg,
              borderRadius: 20,
              padding: "2px 9px",
              marginTop: 3,
              display: "inline-block",
            }}
          >
            {view.score.band}
          </span>
        </div>
      </div>

      {view.available ? (
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "16px 20px", marginTop: 20 }}>
          {slot("likes") && <Cell cell={slot("likes")!} />}
          {slot("comments") && <Cell cell={slot("comments")!} />}
          {slot("shares") && <Cell cell={slot("shares")!} />}
          {slot("subscribers") && <Cell cell={slot("subscribers")!} />}
          <CtrCell ctr={view.ctr} />
          {slot("total_engagement") && <Cell cell={slot("total_engagement")!} />}
        </div>
      ) : (
        <div
          style={{
            marginTop: 20,
            background: colors.tileBg,
            border: `1px solid ${colors.tileBorder}`,
            borderRadius: 14,
            padding: "18px 16px",
            fontSize: 12.5,
            color: colors.textSecondary,
            lineHeight: 1.5,
          }}
        >
          This episode isn&apos;t on YouTube, so there&apos;s no engagement data. Audio apps (Apple,
          Spotify) don&apos;t report likes, comments, or shares.
        </div>
      )}
    </section>
  );
}
