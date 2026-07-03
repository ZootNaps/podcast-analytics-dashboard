"use client";

// The Episode Analytics interactive island (T4.4).
//
// DATA-FETCH PATTERN (pinned, same as Overview): the server component
// (app/episodes/[id]/page.tsx) loads the initial bundle by calling the read
// layer DIRECTLY and hands it here as plain JSON. The timeframe select switches
// on the client and refetches /api/episodes/{id}/metrics?tf=…. tf + data swap
// together only when a fetch resolves, so the panels never disagree with the
// selected timeframe mid-flight. Launch, distribution and retention come back
// publish-anchored/lifetime (identical across tf) — they just re-render; the
// tiles, daily trends and engagement grid are the window-relative parts.

import { useState } from "react";
import type { EpisodeMetrics } from "@/lib/db/queries/episode";
import type { Timeframe } from "@/lib/db/queries/timeframe";
import { colors, radii, theme } from "../tokens";
import { formatShortDate } from "../format";
import {
  adaptHeader,
  adaptKpiCards,
  kpiRangeLabel,
  adaptDailyTrends,
  adaptLaunch,
  adaptDistribution,
  adaptEngagement,
  adaptRetention,
} from "./adapt";
import { EpisodeHeader } from "./EpisodeHeader";
import { KpiCards } from "./KpiCards";
import { DailyTrends } from "./DailyTrends";
import { LaunchTimeline } from "./LaunchTimeline";
import { Engagement } from "./Engagement";
import { Distribution } from "./Distribution";
import { RetentionCard } from "./RetentionCard";

type SeriesKey = "podcast" | "youtube";

const TIMEFRAME_OPTIONS: { value: Timeframe; label: string }[] = [
  { value: "7d", label: "7 days" },
  { value: "30d", label: "30 days" },
  { value: "all", label: "All time" },
];

async function fetchMetrics(episodeId: number, tf: Timeframe): Promise<EpisodeMetrics> {
  const res = await fetch(`/api/episodes/${episodeId}/metrics?tf=${tf}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`metrics ${res.status}`);
  return res.json();
}

export function EpisodeAnalytics({
  episodeId,
  initialTf,
  initialData,
  asOf,
}: {
  episodeId: number;
  initialTf: Timeframe;
  initialData: EpisodeMetrics;
  asOf: string | null;
}) {
  const [tf, setTf] = useState<Timeframe>(initialTf);
  const [selectedTf, setSelectedTf] = useState<Timeframe>(initialTf);
  const [data, setData] = useState<EpisodeMetrics>(initialData);
  const [visible, setVisible] = useState<Record<SeriesKey, boolean>>({ podcast: true, youtube: true });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const onSelectTimeframe = async (next: Timeframe) => {
    if (next === tf && !error) return;
    setSelectedTf(next);
    setLoading(true);
    setError(null);
    try {
      const bundle = await fetchMetrics(episodeId, next);
      setData(bundle);
      setTf(next);
      setVisible({ podcast: true, youtube: true });
    } catch {
      setError("Couldn't load that timeframe — showing the previous view. The nightly data may still be syncing.");
      setSelectedTf(tf);
    } finally {
      setLoading(false);
    }
  };

  const onToggleSeries = (key: SeriesKey) => setVisible((v) => ({ ...v, [key]: !v[key] }));

  const header = adaptHeader(data.header, data.availability);
  const kpiCards = adaptKpiCards(data.tiles, data.availability, data.launch);
  const rangeLabel = kpiRangeLabel(data.tiles);
  const dailyTrends = adaptDailyTrends(data.dailyTrends, visible);
  const launch = adaptLaunch(data.launch);
  const distribution = adaptDistribution(data.distribution);
  const engagement = adaptEngagement(data.engagement);
  const retention = adaptRetention(data.retention);
  const asOfLabel = asOf ? formatShortDate(asOf) : "—";

  return (
    <>
      <EpisodeHeader header={header} />

      {/* tab bar + freshness + timeframe select */}
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", borderBottom: `1px solid ${colors.cardBorder}`, marginBottom: 22, flexWrap: "wrap", gap: 8 }}>
        <div style={{ display: "flex", gap: 4 }}>
          <span style={{ fontSize: 13, fontWeight: 700, color: theme.accent, padding: "11px 14px", boxShadow: `inset 0 -2px 0 ${theme.accent}` }}>
            Analytics
          </span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 12, paddingBottom: 6, flexWrap: "wrap" }}>
          <span style={{ fontSize: 11.5, fontStyle: "italic", color: colors.textFaint }}>
            As of {asOfLabel} · freshest 1–3 days settle upward
          </span>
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
                fontSize: 12.5,
                fontWeight: 700,
                color: colors.textPrimary,
                background: colors.cardBg,
                border: `1px solid ${colors.selectBorder}`,
                borderRadius: radii.control,
                padding: "8px 30px 8px 13px",
                cursor: loading ? "wait" : "pointer",
              }}
            >
              {TIMEFRAME_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
            <span style={{ position: "absolute", right: 12, pointerEvents: "none", color: colors.textMuted, fontSize: 11 }}>⌄</span>
          </div>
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
        <KpiCards cards={kpiCards} rangeLabel={rangeLabel} />
        <DailyTrends view={dailyTrends} onToggle={onToggleSeries} />
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 18, marginTop: 18 }}>
          <LaunchTimeline view={launch} />
          <Engagement view={engagement} />
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1.25fr", gap: 18, marginTop: 18 }}>
          <Distribution rows={distribution} />
          <RetentionCard view={retention} />
        </div>
      </div>
    </>
  );
}
