"use client";

// The Show Overview interactive island (T4.3).
//
// DATA-FETCH PATTERN (pinned): the server component (app/page.tsx) fetches the
// initial bundle by calling the read-layer queries DIRECTLY (no self-fetch during
// SSR) and hands it here as plain JSON. Timeframe switching happens on the
// client and hits the JSON API routes — exactly what they exist for. tf + data
// are swapped together only when a fetch resolves, so the chart's discriminated
// `mode` never disagrees with the selected timeframe mid-flight.

import { useState } from "react";
import type {
  ShowKpis,
  ShowTimeline,
  PlatformBreakdown,
  FollowersPanel,
  TopEpisodes,
} from "@/lib/db/queries";
import type { Timeframe } from "@/lib/db/queries/timeframe";
import { colors, radii, theme, type SourceKey } from "../tokens";
import { formatShortDate } from "../format";
import {
  adaptKpis,
  adaptChart,
  adaptBreakdown,
  adaptFollowers,
  adaptTopEpisodes,
  timeframeLabel,
  type ChartVM,
  type CoverageEntry,
  type HealthView,
} from "./adapt";
import { HealthBanner } from "./HealthBanner";
import { KpiGrid } from "./KpiGrid";
import { PlaysSection } from "./PlaysSection";
import { BreakdownCard } from "./BreakdownCard";
import { FollowersCard } from "./FollowersCard";
import { TopEpisodesTable } from "./TopEpisodesTable";

export interface OverviewData {
  kpis: ShowKpis;
  timeline: ShowTimeline;
  breakdown: PlatformBreakdown;
  followers: FollowersPanel;
  topEpisodes: TopEpisodes;
}

const TIMEFRAME_OPTIONS: { value: Timeframe; label: string }[] = [
  { value: "7d", label: "Last 7 days" },
  { value: "30d", label: "Last 30 days" },
  { value: "90d", label: "Last 90 days" },
  { value: "all", label: "All time (2017 →)" },
];

async function fetchBundle(tf: Timeframe): Promise<OverviewData> {
  const get = async (path: string) => {
    const res = await fetch(path, { cache: "no-store" });
    if (!res.ok) throw new Error(`${path} → ${res.status}`);
    return res.json();
  };
  const [kpis, timeline, breakdown, followers, topEpisodes] = await Promise.all([
    get(`/api/show/kpis?tf=${tf}`),
    get(`/api/show/timeline?tf=${tf}`),
    get(`/api/show/breakdown?tf=${tf}`),
    get(`/api/show/followers?tf=${tf}`),
    get(`/api/show/top-episodes?tf=${tf}`),
  ]);
  return { kpis, timeline, breakdown, followers, topEpisodes };
}

export function Overview({
  initialTf,
  initialData,
  health,
  coverage,
  asOf,
}: {
  initialTf: Timeframe;
  initialData: OverviewData;
  health: HealthView;
  coverage: CoverageEntry[];
  asOf: string | null;
}) {
  const [tf, setTf] = useState<Timeframe>(initialTf);
  const [data, setData] = useState<OverviewData>(initialData);
  const [selectedTf, setSelectedTf] = useState<Timeframe>(initialTf);
  const [hidden, setHidden] = useState<Partial<Record<SourceKey, boolean>>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onSelectTimeframe = async (next: Timeframe) => {
    if (next === tf && !error) return;
    setSelectedTf(next);
    setLoading(true);
    setError(null);
    try {
      const bundle = await fetchBundle(next);
      setData(bundle);
      setTf(next);
      setHidden({});
    } catch {
      setError("Couldn't load that timeframe — showing the previous view. The nightly data may still be syncing.");
      setSelectedTf(tf);
    } finally {
      setLoading(false);
    }
  };

  const onToggle = (key: SourceKey) =>
    setHidden((h) => ({ ...h, [key]: !h[key] }));

  const tfLabel = timeframeLabel(tf);
  const kpis = adaptKpis(data.kpis);
  const chart: ChartVM = adaptChart(data.timeline, tf, hidden, theme.chartMode);
  const breakdown = adaptBreakdown(data.breakdown);
  const followers = adaptFollowers(data.followers);
  const top = adaptTopEpisodes(data.topEpisodes);
  const asOfLabel = asOf ? formatShortDate(asOf) : "—";

  return (
    <>
      <HealthBanner health={health} />

      {/* top control strip */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 16, marginBottom: 20, flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <div style={{ position: "relative", display: "inline-flex", alignItems: "center" }}>
            <select
              value={selectedTf}
              disabled={loading}
              onChange={(e) => onSelectTimeframe(e.target.value as Timeframe)}
              aria-label="Timeframe"
              style={{
                appearance: "none",
                WebkitAppearance: "none",
                fontFamily: "inherit",
                fontSize: 13,
                fontWeight: 700,
                color: colors.textPrimary,
                background: colors.cardBg,
                border: `1px solid ${colors.selectBorder}`,
                borderRadius: radii.control,
                padding: "9px 34px 9px 14px",
                cursor: loading ? "wait" : "pointer",
                boxShadow: colors.cardShadow,
              }}
            >
              {TIMEFRAME_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <span style={{ position: "absolute", right: 13, pointerEvents: "none", color: colors.textMuted, fontSize: 11 }}>⌄</span>
          </div>
          <span style={{ fontSize: 12, color: colors.textFaint }}>Overview · The ONE Thing Podcast</span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
          <span style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 11.5, fontStyle: "italic", color: colors.textFaint }}>
            <span
              style={{
                width: 14,
                height: 14,
                borderRadius: "50%",
                border: "1px solid #C7C3BA",
                display: "grid",
                placeItems: "center",
                fontSize: 9,
                fontStyle: "normal",
                color: colors.textFaint,
              }}
            >
              i
            </span>
            Sources lag 1–3 days — the freshest days settle upward
          </span>
          <span
            style={{
              display: "flex",
              alignItems: "center",
              gap: 8,
              fontSize: 11.5,
              color: colors.textMuted,
              background: "#F7F6F3",
              border: `1px solid ${colors.tileBorder}`,
              borderRadius: radii.pill,
              padding: "6px 12px",
            }}
          >
            <span style={{ width: 7, height: 7, borderRadius: "50%", background: colors.positiveText }} />
            As of {asOfLabel} · nightly sync
          </span>
          <button
            disabled
            title="Export coming later"
            style={{
              fontFamily: "inherit",
              fontSize: 12.5,
              fontWeight: 700,
              color: "#fff",
              background: colors.textPrimary,
              border: "none",
              borderRadius: radii.control,
              padding: "9px 16px",
              cursor: "not-allowed",
              opacity: 0.55,
            }}
          >
            Export
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          style={{
            background: colors.negativeBg,
            border: `1px solid ${colors.negativeText}`,
            color: colors.negativeText,
            borderRadius: radii.controlLg,
            padding: "10px 14px",
            marginBottom: 16,
            fontSize: 12.5,
          }}
        >
          {error}
        </div>
      )}

      <div style={{ opacity: loading ? 0.55 : 1, transition: "opacity .15s ease", pointerEvents: loading ? "none" : "auto" }}>
        <KpiGrid kpis={kpis} tfLabel={tfLabel} />
        <PlaysSection chart={chart} onToggle={onToggle} coverage={coverage} />
        <div style={{ display: "grid", gridTemplateColumns: "1.05fr 1fr", gap: 18, marginTop: 18 }}>
          <BreakdownCard rows={breakdown.rows} sub={breakdown.sub} />
          <FollowersCard view={followers} />
        </div>
        <TopEpisodesTable rows={top.rows} columnLabel={top.columnLabel} trendLabel={top.trendLabel} tfLabel={tfLabel} />
      </div>
    </>
  );
}
