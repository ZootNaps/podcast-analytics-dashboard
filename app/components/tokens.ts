// Design tokens for the dashboard UI (T4.3) — the single source of truth for
// colors, source colors, typography, radii, and spacing.
//
// Values are transcribed verbatim from the approved design handoff
// (references/design-handoff/README.md §Design Tokens + the inline styles in
// Overview.dc.html). Tailwind is not configured in this project, so components
// style with inline React style objects that mirror the handoff's own inline
// approach; these constants keep that consistent across every card and chart.

/** The three data sources, in the handoff's canonical order + colors. */
export type SourceKey = "megaphone" | "youtube" | "spotify";

export const colors = {
  // Surfaces
  pageBg: "#F1F0EC",
  cardBg: "#FFFFFF",
  cardBorder: "#ECEAE4",
  cardShadow: "0 1px 2px rgba(0,0,0,.03)",
  tileBg: "#F8F7F4",
  tileBorder: "#EDEBE5",

  // Text
  textPrimary: "#191714",
  textSecondary: "#4A463F",
  textSecondaryAlt: "#77726A",
  textMuted: "#8B867D",
  textFaint: "#A8A399",
  textFaintAlt: "#B8B3AA",

  // Accent (violet) + its 11%-alpha soft wash
  accent: "#6C4CF0",
  accentSoft: "rgba(108,76,240,.11)",

  // Delta pills
  positiveText: "#1B9E4B",
  positiveBg: "rgba(29,164,74,.12)",
  negativeText: "#D6443A",
  negativeBg: "rgba(214,68,58,.12)",
  neutralText: "#77726A",
  neutralBg: "#F0EEE8",

  // Lines
  gridLine: "#F0EEE8",
  selectBorder: "#E4E1DA",
  chipBorder: "#E7E4DD",
  rowBorder: "#F5F3EE",
  hairline: "#F0EEE8",
} as const;

/** Per-source solid + soft-wash + short unit word, used everywhere consistently. */
export const source: Record<
  SourceKey,
  { color: string; soft: string; unitWord: string; initial: string }
> = {
  megaphone: { color: "#F2683C", soft: "rgba(242,104,60,.13)", unitWord: "downloads", initial: "M" },
  youtube: { color: "#F5333F", soft: "rgba(245,51,63,.12)", unitWord: "views", initial: "Y" },
  spotify: { color: "#1DB954", soft: "rgba(29,185,84,.13)", unitWord: "plays", initial: "S" },
};

export const radii = {
  card: 20,
  tile: 14,
  tileLg: 16,
  control: 11,
  controlLg: 12,
  pill: 20,
} as const;

/** Type ramp (px) — weights and letter-spacing from the handoff. */
export const type = {
  h1: { size: 20, weight: 800, tracking: "-.02em" },
  h2: { size: 16, weight: 800, tracking: "-.02em" },
  kpiValue: { size: 29, weight: 800, tracking: "-.03em" },
  kpiValueSm: { size: 22, weight: 800, tracking: "-.02em" },
  body: { size: 13, weight: 600 },
  label: { size: 12.5, weight: 600 },
  micro: { size: 11, weight: 500 },
  tableHead: { size: 10.5, weight: 700, tracking: ".05em" },
} as const;

/** Font stack — Plus Jakarta Sans is wired via next/font in app/layout.tsx and
 *  exposed as the `--font-jakarta` CSS variable; this is the fallback chain. */
export const fontStack =
  "var(--font-jakarta), 'Plus Jakarta Sans', system-ui, sans-serif";

/** Theme-level tweakable props from the handoff (defaults). Not user controls. */
export const theme = {
  accent: colors.accent,
  accentSoft: colors.accentSoft,
  chartMode: "Stacked area" as "Stacked area" | "Lines",
  sparklines: true,
};

export const layout = {
  sidebarWidth: 236,
  /** Left gutter reserved for the plays-chart y-axis tick labels. */
  chartYGutter: 52,
} as const;

/** The shared white-card surface every section sits on. */
export const cardStyle = {
  background: colors.cardBg,
  border: `1px solid ${colors.cardBorder}`,
  borderRadius: radii.card,
  boxShadow: colors.cardShadow,
} as const;
