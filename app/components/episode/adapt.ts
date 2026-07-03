// View-model adapters for the Episode Analytics screen (T4.4). Same idiom as
// overview/adapt.ts: turn the FIXED read-layer shapes (episodeMetrics + friends)
// into exactly what the episode components render. Pure + tested — the tricky
// parts (availability-driven quiet KPI states, gap-break daily-trends layers,
// launch bar/tick geometry, dual retention-curve interpolation, the CTR tile)
// live here, not scattered through JSX. The UI never re-derives a metric.

import type {
  EpisodeHeader,
  EpisodeTiles,
  LaunchPanel,
  EpisodeDailyTrends,
  EpisodeDistribution,
  EpisodeEngagement,
  CtrTile,
  EngagementScore,
} from "@/lib/db/queries/episode";
import type { EpisodeRetention, NormalizedCurve } from "@/lib/db/queries/retention";
import type { AvailabilityMap } from "@/lib/db/queries/episode";
import type { AvailabilityState } from "@/lib/db/queries/types";
import { colors, source, type SourceKey } from "../tokens";
import {
  formatCount,
  formatShare,
  formatShortDate,
  formatDurationSeconds,
  formatDelta,
  EMDASH,
  type DeltaDisplay,
} from "../format";
import {
  CHART_VIEWBOX,
  xAt,
  nonNullSegments,
  zeroFloorScale,
  overlayMax,
  linePoints,
  areaToBaseline,
  sparklinePoints,
  yTicks as buildYTicks,
  type ChartLayer,
  type Segment,
  type YTick,
  type XTick,
  type Point,
} from "../charts/chartMath";
import type { ChartTooltip } from "../overview/adapt";

const { width: W, height: H } = CHART_VIEWBOX;

/**
 * The combined "Podcast plays (downloads + Spotify)" daily-trends series takes a
 * NON-Spotify color: the design drew it in Spotify-green (#1DB954), which
 * collides with green=Spotify in the source-color system (design-review nit).
 * We use the theme ACCENT (violet) — it reads as a derived/composite series
 * (which it is), is distinct from all three source colors and from YouTube red,
 * and matches the Overview's convention of coloring the Total-Plays composite in
 * accent. YouTube keeps its source red.
 */
export const PODCAST_SERIES_COLOR = colors.accent;

// ── Formatting helpers local to the episode screen ───────────────────────────

/** Seconds → "m:ss" clock (retention x-axis + drop-off footer, e.g. "8:40"). */
export function formatClock(totalSeconds: number): string {
  const s = Math.max(0, Math.round(totalSeconds));
  const m = Math.floor(s / 60);
  return `${m}:${String(s % 60).padStart(2, "0")}`;
}

/** A percent stored as a 0–100 number → "61%" (median completion, CTR-free). */
function formatPercentNumber(value: number): string {
  return `${Math.round(value)}%`;
}

// ── Episode header ────────────────────────────────────────────────────────────

export interface HeaderView {
  /** "EP·142", or "EP·—" when episode_number is null. */
  epTile: string;
  title: string;
  published: boolean;
  /** "Episode 142 · Released Oct 4" (parts drop out when unknown). */
  metaLine: string;
  /** Colors of the sources whose availability is 'ok' (the meta-line dots). */
  sourceDots: string[];
  /** "3 sources · synced nightly". */
  sourcesSummary: string;
}

const HEADER_SOURCES: SourceKey[] = ["megaphone", "youtube", "spotify"];

export function adaptHeader(header: EpisodeHeader, availability: AvailabilityMap): HeaderView {
  const epTile = header.episodeNumber === null ? "EP·—" : `EP·${header.episodeNumber}`;

  const metaParts: string[] = [];
  if (header.episodeNumber !== null) metaParts.push(`Episode ${header.episodeNumber}`);
  if (header.releaseDate) metaParts.push(`Released ${formatShortDate(header.releaseDate)}`);
  const metaLine = metaParts.length > 0 ? metaParts.join(" · ") : "Episode details";

  const okSources = HEADER_SOURCES.filter((k) => availability[k] === "ok");
  const sourceDots = okSources.map((k) => source[k].color);
  const count = okSources.length;
  const sourcesSummary =
    count === 0 ? "No sources synced yet" : `${count} source${count === 1 ? "" : "s"} · synced nightly`;

  return { epTile, title: header.title, published: true, metaLine, sourceDots, sourcesSummary };
}

// ── KPI grid (8 tinted cards, availability-driven quiet states) ──────────────

export interface KpiCardView {
  key: string;
  label: string;
  /** null renders the quiet state (muted card, no number). */
  value: string | null;
  caption: string;
  quiet: boolean;
}

/** Which source's availability gates each KPI card (undefined = always shown). */
const KPI_AVAIL_SOURCE: Record<string, SourceKey | undefined> = {
  total_plays: undefined,
  downloads: "megaphone",
  views: "youtube",
  spotify_plays: "spotify",
  spotify_listeners: "spotify",
  median_completion: "spotify",
  avg_view_duration: "youtube",
  first_7_days: "megaphone",
};

/** Approved static caption per card when the source is present ('ok'/no_data_yet). */
const KPI_OK_CAPTION: Record<string, string> = {
  total_plays: "Downloads + views + plays · mixed units",
  downloads: "Megaphone · all apps incl. Apple Podcasts",
  views: "YouTube · Shorts excluded",
  // "Plays" here IS Spotify's `starts` metric — never describe it as the
  // distinct `streams ≥30s` metric (CLAUDE.md gotcha: starts ≠ streams).
  spotify_plays: "Spotify · play starts",
  spotify_listeners: "Unique listeners · Spotify only",
  median_completion: "Spotify retention · median listener",
  avg_view_duration: "YouTube · per-view average",
  first_7_days: "First 7 days of downloads",
};

const SOURCE_LABEL: Record<SourceKey, string> = {
  megaphone: "Megaphone",
  youtube: "YouTube",
  spotify: "Spotify",
};

/** The muted caption for a card whose source is absent for this episode. */
function quietCaption(src: SourceKey, state: AvailabilityState): string {
  if (state === "pre_coverage") return `Before ${SOURCE_LABEL[src]} coverage began`;
  return `Not on ${SOURCE_LABEL[src]}`;
}

function formatKpiValue(key: string, value: number | null): string {
  if (value === null) return EMDASH;
  if (key === "avg_view_duration") return formatDurationSeconds(value);
  if (key === "median_completion") return formatPercentNumber(value);
  return formatCount(value);
}

export function adaptKpiCards(
  tiles: EpisodeTiles,
  availability: AvailabilityMap,
  launch: LaunchPanel,
): KpiCardView[] {
  return tiles.tiles.map((t) => {
    const src = KPI_AVAIL_SOURCE[t.key];

    // First 7 Days is publish-anchored: a pre-migration episode has no launch
    // curve at all, so the card goes quiet regardless of lifetime downloads.
    if (t.key === "first_7_days" && launch.preMigration) {
      return {
        key: t.key,
        label: t.label,
        value: null,
        caption: "Launch data starts at the Apr 2024 migration",
        quiet: true,
      };
    }

    if (src && (availability[src] === "not_on_platform" || availability[src] === "pre_coverage")) {
      return {
        key: t.key,
        label: t.label,
        value: null,
        caption: quietCaption(src, availability[src]),
        quiet: true,
      };
    }

    return {
      key: t.key,
      label: t.label,
      value: formatKpiValue(t.key, t.value),
      caption: kpiCaption(t.key, launch),
      quiet: false,
    };
  });
}

/** First-7-Days shows its vs-T20 delta; the rest use the approved static copy. */
function kpiCaption(key: string, launch: LaunchPanel): string {
  if (key !== "first_7_days") return KPI_OK_CAPTION[key];
  const week1 = launch.checkpoints.find((c) => c.key === "week1");
  if (!week1 || week1.benchmark.value === null) {
    return week1?.benchmark.coverageNote ?? KPI_OK_CAPTION.first_7_days;
  }
  const d = formatDelta(week1.deltaVsT20);
  return `${d.arrow} ${d.text} vs trailing-20 median`;
}

/** The KPI section's date-range subhead ("Oct 5 – Oct 11", or "all time"). */
export function kpiRangeLabel(tiles: EpisodeTiles): string {
  if (tiles.tf === "all") return "all time";
  return `${formatShortDate(tiles.from)} – ${formatShortDate(tiles.to)}`;
}

// ── Daily Trends chart (two gap-aware overlaid lines) ────────────────────────

export interface DailyLegendItem {
  key: "podcast" | "youtube";
  name: string;
  color: string;
  on: boolean;
}

export interface DailyTrendsView {
  indexCount: number;
  layers: ChartLayer[];
  yTicks: YTick[];
  axisTicks: XTick[];
  legend: DailyLegendItem[];
  rangeLabel: string;
  tooltip(index: number): ChartTooltip | null;
}

const DAILY_COLOR: Record<"podcast" | "youtube", string> = {
  podcast: PODCAST_SERIES_COLOR,
  youtube: source.youtube.color,
};
const DAILY_LEGEND_NAME: Record<"podcast" | "youtube", string> = {
  podcast: "Podcast plays",
  youtube: "YouTube views",
};

function dailyAxisStride(n: number): number {
  if (n <= 7) return 1;
  if (n <= 31) return 5;
  return 14;
}

export function adaptDailyTrends(
  dt: EpisodeDailyTrends,
  visible: Record<"podcast" | "youtube", boolean>,
): DailyTrendsView {
  const dates = dt.series[0]?.points.map((p) => p.date) ?? [];
  const indexCount = dates.length;
  const x = (i: number) => xAt(i, indexCount, W);

  const shown = dt.series.filter((s) => visible[s.key]);
  const shownValues = shown.map((s) => s.points.map((p) => p.value));
  const maxAxis = shown.length > 0 ? Math.max(overlayMax(shownValues) * 1.15, 1) : 1;
  const y = zeroFloorScale(maxAxis, H);

  const layers: ChartLayer[] = shown.map((s, li) => {
    const vals = shownValues[li];
    const segments: Segment[] = nonNullSegments(vals).map((run) => ({
      area: areaToBaseline(run, vals, x, y, H),
      line: linePoints(run, vals, x, y),
    }));
    return {
      key: s.key,
      color: DAILY_COLOR[s.key],
      fillColor: DAILY_COLOR[s.key],
      fillOpacity: 0.18,
      strokeColor: DAILY_COLOR[s.key],
      strokeWidth: 2.6,
      segments,
    };
  });

  const yTicks = buildYTicks(maxAxis, (v) => formatCount(v));
  const stride = dailyAxisStride(indexCount);
  const axisTicks: XTick[] = [];
  dates.forEach((d, i) => {
    if (i % stride === 0 || i === indexCount - 1) {
      axisTicks.push({ label: formatShortDate(d), leftPct: indexCount <= 1 ? 50 : (i / (indexCount - 1)) * 100 });
    }
  });

  const legend: DailyLegendItem[] = dt.series.map((s) => ({
    key: s.key,
    name: DAILY_LEGEND_NAME[s.key],
    color: DAILY_COLOR[s.key],
    on: visible[s.key],
  }));

  const tooltip = (index: number): ChartTooltip | null => {
    if (index < 0 || index >= indexCount || shown.length === 0) return null;
    return {
      label: formatShortDate(dates[index]),
      rows: shown.map((s) => {
        const v = s.points[index]?.value ?? null;
        return {
          name: s.label,
          color: DAILY_COLOR[s.key],
          value: v === null ? "no data" : formatCount(v),
        };
      }),
      total: null,
    };
  };

  const rangeLabel = indexCount > 0 ? `${formatShortDate(dt.from)} – ${formatShortDate(dt.to)}` : "no data yet";

  return { indexCount, layers, yTicks, axisTicks, legend, rangeLabel, tooltip };
}

// ── Launch Performance Timeline ──────────────────────────────────────────────

export interface LaunchRowView {
  key: string;
  label: string;
  valueLabel: string;
  /** "% of Week 1" — cumulative share of the Week-1 total (a pacing fact, never performance). */
  pctOfTotal: string;
  /** Bar fill width (share of Week 1), clamped to 0–100%. */
  barWidth: string;
  color: string;
  /** T20 benchmark tick position (0–100%), or null when there is no benchmark. */
  benchLeft: string | null;
  delta: DeltaDisplay;
  /** Rendered when the benchmark tick can't be shown (thin/absent cohort). */
  coverageNote: string | null;
}

export interface LaunchView {
  preMigration: boolean;
  message: string | null;
  rows: LaunchRowView[];
  /** The always-visible cohort caveat (the flattering-delta caution, T4.1). */
  benchmarkNote: string | null;
}

/** Row bar colors ramp red→orange→yellow→green (design). */
const LAUNCH_COLORS: Record<string, string> = {
  day1: "#F0533F",
  day2: "#F2913C",
  day3: "#EFC64B",
  week1: "#25B15C",
};

function clampPct(fraction: number): number {
  return Math.max(0, Math.min(1, fraction)) * 100;
}

export function adaptLaunch(launch: LaunchPanel): LaunchView {
  if (launch.preMigration) {
    return { preMigration: true, message: launch.message, rows: [], benchmarkNote: null };
  }

  const week1 = launch.checkpoints.find((c) => c.key === "week1")?.value ?? 0;

  const rows: LaunchRowView[] = launch.checkpoints.map((c) => {
    const shareOfWeek1 = week1 > 0 && c.value !== null ? c.value / week1 : 0;
    const hasBench = c.benchmark.value !== null;
    return {
      key: c.key,
      label: c.label,
      valueLabel: formatCount(c.value),
      pctOfTotal: `${formatShare(shareOfWeek1)} of Week 1`,
      barWidth: `${clampPct(shareOfWeek1)}%`,
      color: LAUNCH_COLORS[c.key] ?? colors.accent,
      benchLeft: hasBench && week1 > 0 ? `${clampPct((c.benchmark.value as number) / week1)}%` : null,
      delta: formatDelta(c.deltaVsT20),
      coverageNote: hasBench ? null : c.benchmark.coverageNote,
    };
  });

  // Always surface the cohort caveat: pick a representative checkpoint's note so
  // a thin same-era cohort (a flattering delta near the coverage boundary) is
  // never presented as an unqualified win (T4.1 sign-off).
  const withBench = launch.checkpoints.find((c) => c.benchmark.value !== null);
  const benchmarkNote = (withBench ?? launch.checkpoints[0])?.benchmark.coverageNote ?? null;

  return { preMigration: false, message: null, rows, benchmarkNote };
}

// ── Platform Distribution vs T20 ─────────────────────────────────────────────

export interface DistributionRowView {
  key: SourceKey;
  name: string;
  color: string;
  soft: string;
  initial: string;
  countLabel: string;
  delta: DeltaDisplay;
  pctLabel: string;
  benchLabel: string;
  barWidth: string;
  coverageNote: string | null;
}

export function adaptDistribution(dist: EpisodeDistribution): DistributionRowView[] {
  return dist.rows.map((r) => {
    const unitWord = source[r.source].unitWord;
    const count =
      r.source === "megaphone"
        ? `${formatCount(r.value)} ${unitWord} · incl. Apple`
        : `${formatCount(r.value)} ${unitWord}`;
    const thin = r.benchmark.cohortSize < r.benchmark.windowConsidered;
    return {
      key: r.source,
      name: SOURCE_LABEL[r.source],
      color: source[r.source].color,
      soft: source[r.source].soft,
      initial: source[r.source].initial,
      countLabel: count,
      delta: formatDelta(r.deltaVsT20),
      pctLabel: `${formatShare(r.share)} of total plays (mixed units)`,
      benchLabel: `T20 median: ${formatCount(r.benchmark.value)}`,
      barWidth: `${clampPct(r.share)}%`,
      coverageNote: thin ? r.benchmark.coverageNote : null,
    };
  });
}

// ── YouTube engagement (grid + score + CTR tile) ─────────────────────────────

export interface EngagementCellView {
  key: string;
  label: string;
  value: string;
  /** Rate vs views, e.g. "(1.73%)"; null when views are 0. */
  sub: string | null;
  tag: string;
}

export interface ScoreView {
  value: string;
  band: string;
  color: string;
}

export interface CtrTileView {
  /** Quiet copy while reach data has not started (or the episode isn't on YT). */
  quiet: string | null;
  ctrLabel: string;
  delta: DeltaDisplay | null;
  sparkPoints: string;
  impressionsLabel: string;
  lastUpdatedLabel: string;
}

export interface EngagementView {
  available: boolean;
  score: ScoreView;
  cells: EngagementCellView[];
  ctr: CtrTileView;
}

const SCORE_COLOR: Record<EngagementScore["band"], string> = {
  Great: colors.positiveText,
  Good: colors.positiveText,
  Fair: "#E4642F",
  Poor: colors.negativeText,
  Unknown: colors.textFaint,
};

function adaptScore(score: EngagementScore): ScoreView {
  if (score.score === null) return { value: EMDASH, band: "No data", color: SCORE_COLOR.Unknown };
  return { value: String(Math.round(score.score)), band: score.band, color: SCORE_COLOR[score.band] };
}

function adaptCtr(ctr: CtrTile): CtrTileView {
  const base: CtrTileView = {
    quiet: null,
    ctrLabel: EMDASH,
    delta: null,
    sparkPoints: "",
    impressionsLabel: "",
    lastUpdatedLabel: "Reach · lags ~2 days",
  };

  if (ctr.availability !== "ok" || ctr.ctr === null) {
    // Reach lands ~2026-07-04, then daily per-episode; until then, quiet.
    return {
      ...base,
      quiet: ctr.availability === "not_on_platform" ? "Not on YouTube" : "First data ~Jul 4",
    };
  }

  const hasBench = ctr.benchmark.value !== null;
  return {
    ...base,
    ctrLabel: formatShare(ctr.ctr),
    delta: hasBench ? formatDelta(ctr.deltaVsT20) : null,
    sparkPoints: ctr.sparkline.length > 0 ? sparklinePoints(ctr.sparkline) : "",
    impressionsLabel: ctr.impressions !== null ? `${formatCount(ctr.impressions)} impressions` : "",
    lastUpdatedLabel: ctr.lastUpdated ? `Reach · as of ${formatShortDate(ctr.lastUpdated)}` : "Reach · lags ~2 days",
  };
}

export function adaptEngagement(eng: EpisodeEngagement): EngagementView {
  const cells: EngagementCellView[] = eng.grid.map((m) => ({
    key: m.key,
    label: m.label,
    value: formatCount(m.value),
    sub: m.rate === null ? null : `(${formatShare(m.rate)})`,
    tag: m.sourceTag,
  }));

  return {
    available: eng.availability === "ok",
    score: adaptScore(eng.score),
    cells,
    ctr: adaptCtr(eng.ctr),
  };
}

// ── Episode Retention (dual curve, interpolated onto a shared grid) ──────────

/** Points on the shared crosshair grid — one per retention sample column. */
export interface RetentionSample {
  time: string;
  youtube: string | null;
  spotify: string | null;
}

export interface RetentionDropoff {
  label: string;
  at: string;
}

export interface RetentionView {
  hasYoutube: boolean;
  hasSpotify: boolean;
  /** Both curves missing — the card shows its quiet state instead of a chart. */
  empty: boolean;
  /** A single-platform note ("Spotify retention only", etc.), or null. */
  note: string | null;
  indexCount: number;
  layers: ChartLayer[];
  yTicks: YTick[];
  axisTicks: XTick[];
  dropoffs: RetentionDropoff[];
  tooltip(index: number): ChartTooltip | null;
}

/** Number of columns the two curves are interpolated onto for a shared crosshair. */
const RETENTION_GRID = 100;

/** Linear-interpolate a curve's retainedRatio at a target elapsedRatio (flat ends). */
function sampleCurve(curve: NormalizedCurve, ratio: number): number | null {
  const pts = curve.points;
  if (pts.length === 0) return null;
  if (ratio <= pts[0].elapsedRatio) return pts[0].retainedRatio;
  if (ratio >= pts[pts.length - 1].elapsedRatio) return pts[pts.length - 1].retainedRatio;
  for (let i = 1; i < pts.length; i++) {
    if (ratio <= pts[i].elapsedRatio) {
      const a = pts[i - 1];
      const b = pts[i];
      const span = b.elapsedRatio - a.elapsedRatio || 1;
      const t = (ratio - a.elapsedRatio) / span;
      return a.retainedRatio + t * (b.retainedRatio - a.retainedRatio);
    }
  }
  return pts[pts.length - 1].retainedRatio;
}

function clampRatio(v: number): number {
  return Math.max(0, Math.min(1, v));
}

function retentionLayer(
  key: string,
  values: Array<number | null>,
  color: string,
  x: (i: number) => number,
  y: (v: number) => number,
): ChartLayer {
  const geometryVals: Point[] = values.map((v) => (v === null ? null : clampRatio(v)));
  const segments: Segment[] = nonNullSegments(geometryVals).map((run) => ({
    area: areaToBaseline(run, geometryVals, x, y, H),
    line: linePoints(run, geometryVals, x, y),
  }));
  return {
    key,
    color,
    fillColor: color,
    fillOpacity: 0.14,
    strokeColor: color,
    strokeWidth: 2.4,
    segments,
  };
}

export function adaptRetention(retention: EpisodeRetention): RetentionView {
  const yt = retention.youtube;
  const sp = retention.spotify;
  const hasYoutube = !!yt && yt.points.length > 0;
  const hasSpotify = !!sp && sp.points.length > 0;

  const emptyView: RetentionView = {
    hasYoutube,
    hasSpotify,
    empty: true,
    note: null,
    indexCount: 0,
    layers: [],
    yTicks: [],
    axisTicks: [],
    dropoffs: [],
    tooltip: () => null,
  };
  if (!hasYoutube && !hasSpotify) return emptyView;

  const n = RETENTION_GRID;
  const x = (i: number) => xAt(i, n, W);
  const y = zeroFloorScale(1, H); // fixed 0–100% domain

  const ytVals: Array<number | null> = [];
  const spVals: Array<number | null> = [];
  for (let i = 0; i < n; i++) {
    const ratio = n <= 1 ? 0 : i / (n - 1);
    ytVals.push(hasYoutube ? sampleCurve(yt as NormalizedCurve, ratio) : null);
    spVals.push(hasSpotify ? sampleCurve(sp as NormalizedCurve, ratio) : null);
  }

  const layers: ChartLayer[] = [];
  if (hasYoutube) layers.push(retentionLayer("youtube", ytVals, source.youtube.color, x, y));
  if (hasSpotify) layers.push(retentionLayer("spotify", spVals, source.spotify.color, x, y));

  const yTicks = buildYTicks(1, (v) => `${Math.round(v * 100)}%`);

  // x-axis: prefer a real duration so ticks read as timestamps; else % through.
  const durationS = sp?.durationS ?? yt?.durationS ?? null;
  const axisTicks: XTick[] = [0, 0.25, 0.5, 0.75, 1].map((f) => ({
    leftPct: f * 100,
    label: durationS ? formatClock(f * durationS) : `${Math.round(f * 100)}%`,
  }));

  const percentLabel = (v: number | null): string | null => (v === null ? null : `${(clampRatio(v) * 100).toFixed(1)}%`);

  const tooltip = (index: number): ChartTooltip | null => {
    if (index < 0 || index >= n) return null;
    const ratio = n <= 1 ? 0 : index / (n - 1);
    const rows: ChartTooltip["rows"] = [];
    if (hasYoutube) rows.push({ name: "YouTube", color: source.youtube.color, value: percentLabel(ytVals[index]) ?? "no data" });
    if (hasSpotify) rows.push({ name: "Spotify", color: source.spotify.color, value: percentLabel(spVals[index]) ?? "no data" });
    return {
      label: durationS ? `Time: ${formatClock(ratio * durationS)}` : `${Math.round(ratio * 100)}% through`,
      rows,
      total: null,
    };
  };

  // Drop-off footer (Spotify only): "25% @ 8:40 · 50% @ …"; null atSecond omitted.
  const dropoffs: RetentionDropoff[] =
    sp?.dropoffs
      ?.filter((d) => d.atSecond !== null)
      .map((d) => ({ label: `${Math.round(d.shareGone * 100)}%`, at: formatClock(d.atSecond as number) })) ?? [];

  const note = hasYoutube && hasSpotify ? null : hasYoutube ? "YouTube retention only — no Spotify curve for this episode." : "Spotify retention only — no YouTube curve for this episode.";

  return {
    hasYoutube,
    hasSpotify,
    empty: false,
    note,
    indexCount: n,
    layers,
    yTicks,
    axisTicks,
    dropoffs,
    tooltip,
  };
}
