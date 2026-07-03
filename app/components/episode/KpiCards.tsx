// Episode KPI grid (T4.4): the 4×2 grid of soft color-tinted gradient cards
// from the design. Each card renders its value OR a quiet "not tracked" state
// (muted card, no number) when the source is absent — the availability map
// decides which, upstream in adapt.ts. Tints/icons are transcribed from
// Episode.dc.html; the values + quiet copy come from adaptKpiCards.

import { colors, radii } from "../tokens";
import { KpiIcon, type KpiIconKey } from "./icons";
import type { KpiCardView } from "./adapt";

interface Tint {
  bg: string;
  border: string;
  iconBg: string;
  iconColor: string;
  icon: KpiIconKey;
}

/** Per-card tint + icon, keyed by tile key, verbatim from the design mock. */
const TINTS: Record<string, Tint> = {
  total_plays: {
    bg: "linear-gradient(135deg,rgba(245,180,60,.16),rgba(255,255,255,.4))",
    border: "rgba(245,180,60,.28)",
    iconBg: "rgba(230,150,20,.16)",
    iconColor: "#D9901A",
    icon: "play",
  },
  downloads: {
    bg: "linear-gradient(135deg,rgba(242,104,60,.14),rgba(255,255,255,.4))",
    border: "rgba(242,104,60,.24)",
    iconBg: "rgba(242,104,60,.15)",
    iconColor: "#E4642F",
    icon: "download",
  },
  views: {
    bg: "linear-gradient(135deg,rgba(245,51,63,.12),rgba(255,255,255,.4))",
    border: "rgba(245,51,63,.22)",
    iconBg: "rgba(245,51,63,.13)",
    iconColor: "#F5333F",
    icon: "eye",
  },
  spotify_plays: {
    bg: "linear-gradient(135deg,rgba(29,185,84,.13),rgba(255,255,255,.4))",
    border: "rgba(29,185,84,.24)",
    iconBg: "rgba(29,185,84,.15)",
    iconColor: "#1B9E4B",
    icon: "bars",
  },
  spotify_listeners: {
    bg: "linear-gradient(135deg,rgba(30,99,196,.12),rgba(255,255,255,.4))",
    border: "rgba(30,99,196,.22)",
    iconBg: "rgba(30,99,196,.14)",
    iconColor: "#1E63C4",
    icon: "users",
  },
  median_completion: {
    bg: "linear-gradient(135deg,rgba(14,124,107,.13),rgba(255,255,255,.4))",
    border: "rgba(14,124,107,.22)",
    iconBg: "rgba(14,124,107,.14)",
    iconColor: "#0E7C6B",
    icon: "check",
  },
  avg_view_duration: {
    bg: "linear-gradient(135deg,rgba(99,102,241,.12),rgba(255,255,255,.4))",
    border: "rgba(99,102,241,.22)",
    iconBg: "rgba(99,102,241,.14)",
    iconColor: "#6366F1",
    icon: "clock",
  },
  first_7_days: {
    bg: "linear-gradient(135deg,rgba(242,104,60,.14),rgba(255,255,255,.4))",
    border: "rgba(242,104,60,.24)",
    iconBg: "rgba(242,104,60,.15)",
    iconColor: "#E4642F",
    icon: "trend",
  },
};

/** The muted look for a card whose source is absent for this episode. */
const QUIET_TINT: Tint = {
  bg: colors.tileBg,
  border: colors.tileBorder,
  iconBg: "#EFEDE7",
  iconColor: colors.textFaint,
  icon: "eye",
};

function Card({ card }: { card: KpiCardView }) {
  const full = TINTS[card.key] ?? QUIET_TINT;
  // Quiet cards keep the card's own glyph but go muted (neutral tint, no color).
  const tint: Tint = card.quiet ? { ...QUIET_TINT, icon: full.icon } : full;
  return (
    <div
      style={{
        borderRadius: radii.tileLg,
        padding: 16,
        background: tint.bg,
        border: `1px solid ${tint.border}`,
        opacity: card.quiet ? 0.85 : 1,
      }}
    >
      <div
        style={{
          width: 34,
          height: 34,
          borderRadius: 10,
          background: tint.iconBg,
          display: "grid",
          placeItems: "center",
          marginBottom: 12,
        }}
      >
        <KpiIcon icon={tint.icon} color={tint.iconColor} />
      </div>
      <div style={{ fontSize: 12.5, fontWeight: 600, color: colors.textSecondaryAlt }}>{card.label}</div>
      <div
        style={{
          fontSize: 26,
          fontWeight: 800,
          letterSpacing: "-.03em",
          margin: "3px 0 5px",
          color: card.quiet ? colors.textFaint : colors.textPrimary,
        }}
      >
        {card.value ?? "—"}
      </div>
      <div style={{ fontSize: 11, color: card.quiet ? colors.textFaint : "#9A958C" }}>{card.caption}</div>
    </div>
  );
}

export function KpiCards({ cards, rangeLabel }: { cards: KpiCardView[]; rangeLabel: string }) {
  return (
    <>
      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 14 }}>
        <h2 style={{ margin: 0, fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>Episode Performance Overview</h2>
        <span style={{ fontSize: 12, color: colors.textFaint }}>· {rangeLabel}</span>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(4,minmax(0,1fr))", gap: 14 }}>
        {cards.map((c) => (
          <Card key={c.key} card={c} />
        ))}
      </div>
    </>
  );
}
