// View-model adapters (T4.3): turn the FIXED read-layer shapes into the exact
// things the Overview components render. Pure + tested — the tricky parts
// (stacked/line/stitched layer geometry, gap-break tooltips, the all-time
// coverage row) live here, not scattered through JSX.
//
// The UI adapts to the query shapes; it never re-derives metrics. Every layer
// is built from chartMath so a `null` (gap) becomes a break, never a zero.

import type {
  ShowKpis,
  ShowTimeline,
  PlatformBreakdown,
  FollowersPanel,
  TopEpisodes,
  HealthSummary,
} from "@/lib/db/queries";
import type { Timeframe } from "@/lib/db/queries/timeframe";
import { colors, source, type SourceKey } from "../tokens";
import {
  formatCount,
  formatShare,
  formatPctWidth,
  formatShortDate,
  formatMonthYear,
  formatDelta,
  formatDurationSeconds,
  formatHours,
  formatSigned,
  type DeltaDisplay,
} from "../format";
import {
  CHART_VIEWBOX,
  xAt,
  nonNullSegments,
  zeroFloorScale,
  rangeScale,
  stackedMax,
  overlayMax,
  linePoints,
  areaToBaseline,
  areaBetween,
  sparklinePoints,
  yTicks as buildYTicks,
  type ChartLayer,
  type Segment,
  type YTick,
  type XTick,
  type Point,
} from "../charts/chartMath";

const { width: W, height: H } = CHART_VIEWBOX;
const SOURCE_ORDER: SourceKey[] = ["megaphone", "youtube", "spotify"];

// ── KPI tiles ────────────────────────────────────────────────────────────────

export interface KpiView {
  key: string;
  label: string;
  value: string;
  /** Plain-language definition/caption for the "i" info dot's title attribute. */
  info: string;
  delta: DeltaDisplay;
  sparkPoints: string;
  sparkColor: string;
}

const KPI_SPARK_COLOR: Record<string, string> = {
  total_plays: colors.accent,
  downloads: source.megaphone.color,
  youtube_views: source.youtube.color,
  spotify_plays: source.spotify.color,
  spotify_listeners: source.spotify.color,
  spotify_followers: source.spotify.color,
  youtube_watch_hours: source.youtube.color,
  avg_view_duration: colors.textMuted,
};

function formatKpiValue(key: string, value: number | null): string {
  if (value === null) return formatCount(null);
  if (key === "avg_view_duration") return formatDurationSeconds(value);
  if (key === "youtube_watch_hours") return formatHours(value);
  return formatCount(value);
}

export function adaptKpis(kpis: ShowKpis): KpiView[] {
  const isAll = kpis.tf === "all";
  return kpis.tiles.map((t) => {
    const infoParts = [t.unit, t.caption].filter(Boolean);
    if (t.mixedUnits && kpis.totalPlays.definitionText) {
      infoParts.push(kpis.totalPlays.definitionText);
    }
    return {
      key: t.key,
      // The mixed-units composite (Total Plays) must carry its "mixed units"
      // qualifier as VISIBLE label text — not only in the info-dot hover — so the
      // never-sum-these-naively caveat can't be missed (matches the handoff's
      // literal `Total Plays (mixed units)` tile label).
      label: t.mixedUnits ? `${t.label} (mixed units)` : t.label,
      value: formatKpiValue(t.key, t.value),
      info: infoParts.join(" · "),
      // All-time has no prior period — show a neutral pill carrying the caption.
      delta: isAll ? formatDelta(t.delta, t.caption) : formatDelta(t.delta),
      sparkPoints: sparklinePoints(t.sparkline),
      sparkColor: KPI_SPARK_COLOR[t.key] ?? colors.accent,
    };
  });
}

// ── Plays-over-time chart (windowed + stitched) ──────────────────────────────

export interface TooltipRow {
  name: string;
  color: string;
  value: string;
}
export interface ChartTooltip {
  label: string;
  rows: TooltipRow[];
  /** Mixed-units grand total, or null (stitched / nothing visible). */
  total: string | null;
}

export interface SourceToggle {
  key: SourceKey;
  name: string;
  color: string;
  total: string;
  hidden: boolean;
}

export interface WindowedChartVM {
  mode: "windowed";
  indexCount: number;
  layers: ChartLayer[];
  yTicks: YTick[];
  axisTicks: XTick[];
  toggles: SourceToggle[];
  totalLabel: string;
  sub: string;
  tooltip(index: number): ChartTooltip | null;
}

export interface EraChip {
  key: string;
  name: string;
  color: string;
}
export interface CoverageEntry {
  key: SourceKey;
  name: string;
  color: string;
  label: string;
}
export interface StitchedChartVM {
  mode: "stitched";
  indexCount: number;
  layers: ChartLayer[];
  yTicks: YTick[];
  axisTicks: XTick[];
  annotation: { leftPct: number; label: string } | null;
  eras: EraChip[];
  totalLabel: string;
  sub: string;
  tooltip(index: number): ChartTooltip | null;
}

export type ChartVM = WindowedChartVM | StitchedChartVM;

const SOURCE_SERIES_NAME: Record<SourceKey, string> = {
  megaphone: "Downloads",
  youtube: "YouTube views",
  spotify: "Spotify plays",
};

export function timeframeLabel(tf: Timeframe): string {
  return tfLabel(tf);
}

function tfLabel(tf: Timeframe): string {
  return tf === "7d"
    ? "last 7 days"
    : tf === "30d"
      ? "last 30 days"
      : tf === "90d"
        ? "last 90 days"
        : "all time · Jan 2017 → today";
}

/** Windowed layer count for x-axis label density (matches the handoff cadence). */
function axisTickStride(n: number): number {
  if (n <= 7) return 1;
  if (n <= 31) return 5;
  return 14;
}

export function adaptChart(
  timeline: ShowTimeline,
  tf: Timeframe,
  hidden: Partial<Record<SourceKey, boolean>>,
  chartMode: "Stacked area" | "Lines",
): ChartVM {
  return timeline.mode === "windowed"
    ? adaptWindowed(timeline, tf, hidden, chartMode)
    : adaptStitched(timeline, tf);
}

function adaptWindowed(
  timeline: Extract<ShowTimeline, { mode: "windowed" }>,
  tf: Timeframe,
  hidden: Partial<Record<SourceKey, boolean>>,
  chartMode: "Stacked area" | "Lines",
): WindowedChartVM {
  const byKey = new Map(timeline.series.map((s) => [s.source, s]));
  const ordered = SOURCE_ORDER.map((k) => byKey.get(k)).filter(
    (s): s is (typeof timeline.series)[number] => Boolean(s),
  );
  const dates = ordered[0]?.points.map((p) => p.date) ?? [];
  const indexCount = dates.length;
  const x = (i: number) => xAt(i, indexCount, W);

  const visible = ordered.filter((s) => !hidden[s.source]);
  const visibleValues = visible.map((s) => s.points.map((p) => p.value));

  let layers: ChartLayer[] = [];
  let maxAxis = 1;

  if (visible.length > 0) {
    if (chartMode === "Stacked area") {
      maxAxis = Math.max(stackedMax(visibleValues) * 1.1, 1);
      const y = zeroFloorScale(maxAxis, H);
      const below = new Array(indexCount).fill(0);
      visible.forEach((s, li) => {
        const vals = visibleValues[li];
        const top = below.map((b, i) => b + (vals[i] ?? 0));
        const segments: Segment[] = nonNullSegments(vals).map((run) => ({
          area: areaBetween(run, top, below, x, y),
          line: linePoints(run, top as Point[], x, y),
        }));
        layers.push({
          key: s.source,
          color: source[s.source].color,
          fillColor: source[s.source].color,
          fillOpacity: 0.92,
          strokeColor: colors.cardBg,
          strokeWidth: 1.6,
          segments,
        });
        for (let i = 0; i < indexCount; i++) below[i] = top[i];
      });
    } else {
      maxAxis = Math.max(overlayMax(visibleValues) * 1.15, 1);
      const y = zeroFloorScale(maxAxis, H);
      visible.forEach((s, li) => {
        const vals = visibleValues[li];
        const segments: Segment[] = nonNullSegments(vals).map((run) => ({
          area: areaToBaseline(run, vals, x, y, H),
          line: linePoints(run, vals, x, y),
        }));
        layers.push({
          key: s.source,
          color: source[s.source].color,
          fillColor: source[s.source].color,
          fillOpacity: 0.12,
          strokeColor: source[s.source].color,
          strokeWidth: 2.6,
          segments,
        });
      });
    }
  }

  const yTicks = buildYTicks(maxAxis, (v) => formatCount(v));
  const stride = axisTickStride(indexCount);
  const axisTicks: XTick[] = [];
  dates.forEach((d, i) => {
    if (i % stride === 0 || i === indexCount - 1) {
      axisTicks.push({ label: formatShortDate(d), leftPct: indexCount <= 1 ? 50 : (i / (indexCount - 1)) * 100 });
    }
  });

  const toggles: SourceToggle[] = ordered.map((s) => ({
    key: s.source,
    name: SOURCE_SERIES_NAME[s.source],
    color: source[s.source].color,
    total: formatCount(s.total),
    hidden: Boolean(hidden[s.source]),
  }));

  const tooltip = (index: number): ChartTooltip | null => {
    if (index < 0 || index >= indexCount || visible.length === 0) return null;
    const rows: TooltipRow[] = visible.map((s) => {
      const v = s.points[index]?.value ?? null;
      return {
        name: SOURCE_SERIES_NAME[s.source],
        color: source[s.source].color,
        value: v === null ? "no data" : formatCount(v),
      };
    });
    const present = visible
      .map((s) => s.points[index]?.value)
      .filter((v): v is number => v !== null && v !== undefined);
    return {
      label: formatShortDate(dates[index]),
      rows,
      total: present.length > 0 ? formatCount(present.reduce((a, b) => a + b, 0)) : null,
    };
  };

  return {
    mode: "windowed",
    indexCount,
    layers,
    yTicks,
    axisTicks,
    toggles,
    totalLabel: formatCount(timeline.plottedTotal),
    sub: `total plays (downloads + views + plays · mixed units) · ${tfLabel(tf)}`,
    tooltip,
  };
}

const STITCHED_ROW = {
  spotify_pre_migration: { name: "Spotify plays (Anchor era)", color: source.spotify.color },
  megaphone_post_migration: { name: "Megaphone downloads · incl. Apple", color: source.megaphone.color },
} as const;

function adaptStitched(
  timeline: Extract<ShowTimeline, { mode: "stitched" }>,
  tf: Timeframe,
): StitchedChartVM {
  const points = timeline.points;
  const n = points.length;
  const values: Point[] = points.map((p) => p.value);
  const months = points.map((p) => p.month);
  const x = (i: number) => xAt(i, n, W);
  const maxAxis = Math.max(Math.max(0, ...points.map((p) => p.value)) * 1.12, 1);
  const y = zeroFloorScale(maxAxis, H);

  const preIdx = points.map((p, i) => (p.source === "spotify_pre_migration" ? i : -1)).filter((i) => i >= 0);
  const postIdx = points.map((p, i) => (p.source === "megaphone_post_migration" ? i : -1)).filter((i) => i >= 0);
  const boundaryIndex = postIdx.length > 0 ? postIdx[0] : n;

  const mkLayer = (key: string, idx: number[], color: string): ChartLayer => ({
    key,
    color,
    fillColor: color,
    fillOpacity: 0.1,
    strokeColor: color,
    strokeWidth: 2.4,
    segments: idx.length ? [{ area: areaToBaseline(idx, values, x, y, H), line: linePoints(idx, values, x, y) }] : [],
  });

  const layers: ChartLayer[] = [
    mkLayer("spotify_pre_migration", preIdx, source.spotify.color),
    mkLayer("megaphone_post_migration", postIdx, source.megaphone.color),
  ];

  const yTicks = buildYTicks(maxAxis, (v) => formatCount(v));

  const axisTicks: XTick[] = [];
  for (let i = 0; i < n; i += 24) {
    axisTicks.push({ label: String(months[i]?.slice(0, 4) ?? ""), leftPct: n <= 1 ? 50 : (i / (n - 1)) * 100 });
  }
  if (n > 0) axisTicks.push({ label: formatMonthYear(months[n - 1]), leftPct: 100 });

  const annotation =
    boundaryIndex < n
      ? {
          leftPct: (boundaryIndex / (n - 1)) * 100,
          label: `${formatMonthYear(timeline.boundary)} · source change: Spotify plays → Megaphone downloads`,
        }
      : null;

  const eras: EraChip[] = timeline.eras.map((e) => {
    if (e.source === "spotify_pre_migration") {
      return {
        key: e.source,
        color: source.spotify.color,
        name: `${e.label} · ${formatMonthYear(e.start)} – ${formatMonthYear(e.end)} (Anchor era)`,
      };
    }
    return {
      key: e.source,
      color: source.megaphone.color,
      name: `${e.label} · ${formatMonthYear(e.start)} → (all apps incl. Apple)`,
    };
  });

  const tooltip = (index: number): ChartTooltip | null => {
    if (index < 0 || index >= n) return null;
    const p = points[index];
    const meta = STITCHED_ROW[p.source as keyof typeof STITCHED_ROW] ?? {
      name: p.source,
      color: colors.textMuted,
    };
    return {
      label: formatMonthYear(p.month),
      rows: [{ name: meta.name, color: meta.color, value: formatCount(p.value) }],
      total: null,
    };
  };

  return {
    mode: "stitched",
    indexCount: n,
    layers,
    yTicks,
    axisTicks,
    annotation,
    eras,
    totalLabel: formatCount(timeline.plottedTotal),
    sub: `stitched monthly · Spotify plays then Megaphone downloads · units differ across the boundary · ${tfLabel(tf)}`,
    tooltip,
  };
}

// ── Platform breakdown ───────────────────────────────────────────────────────

export interface BreakdownRowView {
  key: SourceKey;
  name: string;
  color: string;
  soft: string;
  initial: string;
  countLabel: string;
  pctLabel: string;
  barPct: string;
}

export function adaptBreakdown(b: PlatformBreakdown): {
  rows: BreakdownRowView[];
  sub: string;
} {
  const maxValue = Math.max(0, ...b.rows.map((r) => r.value));
  const rows: BreakdownRowView[] = b.rows.map((r) => ({
    key: r.source,
    name: r.label,
    color: source[r.source].color,
    soft: source[r.source].soft,
    initial: source[r.source].initial,
    countLabel: `${formatCount(r.value)} ${source[r.source].unitWord}`,
    pctLabel: formatShare(r.share),
    barPct: maxValue > 0 ? formatPctWidth(r.value / maxValue) : "0%",
  }));
  return {
    rows,
    sub: `Share of Total Plays · mixed units (downloads + views + plays) · ${tfLabel(b.tf)}`,
  };
}

// ── Spotify followers card ───────────────────────────────────────────────────

export interface FollowersView {
  current: string;
  weekPill: { arrow: "▲" | "▼"; text: string; color: string; bg: string } | null;
  segments: Segment[];
  axisLabels: string[];
}

const FOLLOWERS_VB = { width: 560, height: 150 } as const;

export function adaptFollowers(f: FollowersPanel): FollowersView {
  const n = f.series.length;
  const values: Point[] = f.series.map((p) => p.value);
  const present = values.filter((v): v is number => v !== null && v !== undefined);

  let segments: Segment[] = [];
  if (present.length >= 2) {
    const min = Math.min(...present) * 0.997;
    const max = Math.max(...present) * 1.003;
    const y = rangeScale(min, max, FOLLOWERS_VB.height);
    const x = (i: number) => xAt(i, n, FOLLOWERS_VB.width);
    segments = nonNullSegments(values).map((run) => ({
      area: areaToBaseline(run, values, x, y, FOLLOWERS_VB.height),
      line: linePoints(run, values, x, y),
    }));
  }

  const weekPill =
    f.weekChange === null
      ? null
      : {
          arrow: (f.weekChange >= 0 ? "▲" : "▼") as "▲" | "▼",
          text: `${formatSigned(f.weekChange)} this wk`,
          color: f.weekChange >= 0 ? colors.positiveText : colors.negativeText,
          bg: f.weekChange >= 0 ? colors.positiveBg : colors.negativeBg,
        };

  const dates = f.series.map((p) => p.date);
  const axisLabels =
    n === 0
      ? []
      : [0, Math.floor(n / 3), Math.floor((2 * n) / 3), n - 1].map((i) => formatShortDate(dates[i]));

  return { current: formatCount(f.current), weekPill, segments, axisLabels };
}

// ── Top episodes table ───────────────────────────────────────────────────────

export interface TopEpisodeView {
  rank: number;
  episodeId: number;
  title: string;
  dateLabel: string;
  valueLabel: string;
  mix: { color: string; width: string }[];
  delta: DeltaDisplay;
}

export function adaptTopEpisodes(t: TopEpisodes): {
  columnLabel: string;
  trendLabel: string;
  rows: TopEpisodeView[];
} {
  const rows: TopEpisodeView[] = t.rows.map((r) => ({
    rank: r.rank,
    episodeId: r.episodeId,
    title: r.title,
    dateLabel: `Published ${formatShortDate(r.releaseDate)}`,
    valueLabel: formatCount(r.value),
    mix: SOURCE_ORDER.map((k) => ({ color: source[k].color, width: formatPctWidth(r.sourceMix[k]) })),
    delta: formatDelta(r.deltaVsT20),
  }));
  return {
    columnLabel: t.rankBy === "total_plays" ? "Total Plays" : "Downloads",
    trendLabel:
      t.rankBy === "total_plays"
        ? "trend vs trailing-20 median"
        : "trend vs typical episode at the same age (trailing-20 median)",
    rows,
  };
}

// ── Health: banner, connected sources, coverage row, "as of" ─────────────────

/** Maps the sidebar's three display sources to their sync_runs feed source key. */
const DISPLAY_SOURCE_FEED: Record<SourceKey, string> = {
  megaphone: "megaphone_export",
  youtube: "youtube",
  spotify: "spotify",
};
const DISPLAY_SOURCE_NAME: Record<SourceKey, string> = {
  megaphone: "Megaphone",
  youtube: "YouTube",
  spotify: "Spotify",
};

const STATUS_COLOR: Record<string, string> = {
  green: colors.positiveText,
  amber: "#B4791F",
  red: colors.negativeText,
  unknown: colors.textFaint,
};

export interface ConnectedSource {
  key: SourceKey;
  name: string;
  color: string;
  statusLabel: string;
  statusColor: string;
}

export interface DegradedNotice {
  key: string;
  message: string;
}

export interface HealthView {
  connectedSources: ConnectedSource[];
  degraded: DegradedNotice[];
  reviewCount: number;
  /** Freshest actual data date across sources (the "As of …" pill), or null. */
  asOf: string | null;
}

function ageDays(hours: number | null): number | null {
  return hours === null ? null : Math.floor(hours / 24);
}

function statusLabelFor(status: string, hours: number | null): string {
  if (status === "green") return "● Nightly";
  if (status === "unknown") return "● No data";
  const d = ageDays(hours);
  if (status === "amber") return d !== null && d >= 1 ? `● ${d}d old` : "● Delayed";
  return "● Stale"; // red
}

export function adaptHealth(health: HealthSummary): HealthView {
  const feedBysource = new Map(health.feeds.map((f) => [f.source, f]));

  const connectedSources: ConnectedSource[] = SOURCE_ORDER.map((key) => {
    const feed = feedBysource.get(DISPLAY_SOURCE_FEED[key]);
    const status = feed?.status ?? "unknown";
    return {
      key,
      name: DISPLAY_SOURCE_NAME[key],
      color: source[key].color,
      statusLabel: statusLabelFor(status, feed?.ageHours ?? null),
      statusColor: STATUS_COLOR[status] ?? colors.textFaint,
    };
  });

  const degraded: DegradedNotice[] = [];
  for (const key of SOURCE_ORDER) {
    const feed = feedBysource.get(DISPLAY_SOURCE_FEED[key]);
    if (!feed || feed.status === "green") continue;
    const name = DISPLAY_SOURCE_NAME[key];
    const d = ageDays(feed.ageHours);
    const agePhrase =
      feed.status === "unknown"
        ? `${name} has no synced data yet`
        : d !== null && d >= 1
          ? `${name} data is ${d} day${d === 1 ? "" : "s"} old`
          : `${name} data is delayed`;
    const failPhrase = feed.lastRunStatus === "failed" ? " — last sync failed" : "";
    const action = feed.suggestedAction ?? feed.errorMessage ?? "";
    degraded.push({ key, message: `${agePhrase}${failPhrase}${action ? `: ${action}` : "."}` });
  }

  const spans = health.feeds
    .map((f) => f.dataSpan?.to)
    .filter((d): d is string => Boolean(d))
    .sort();
  const asOf = spans.length ? spans[spans.length - 1] : null;

  return { connectedSources, degraded, reviewCount: health.needsReviewCount, asOf };
}

/** The all-time chart's Coverage row: each source's real data-span start date. */
export function adaptCoverage(health: HealthSummary): CoverageEntry[] {
  const feedBySource = new Map(health.feeds.map((f) => [f.source, f]));
  const labels: Record<SourceKey, string> = {
    megaphone: "Megaphone (incl. Apple)",
    youtube: "YouTube",
    spotify: "Spotify",
  };
  return SOURCE_ORDER.map((key) => {
    const feed = feedBySource.get(DISPLAY_SOURCE_FEED[key]);
    const start = feed?.dataSpan?.from ?? null;
    return {
      key,
      name: labels[key],
      color: source[key].color,
      label: `${labels[key]} · ${start ? `${formatMonthYear(start)} →` : "not yet tracked"}`,
    };
  });
}
