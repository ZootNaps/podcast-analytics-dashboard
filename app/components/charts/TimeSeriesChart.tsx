"use client";

// The generic gap-aware time-series chart surface (T4.3) — the plays-over-time
// chart is built on this, and the Episode daily-trends chart (T4.4) reuses it.
//
// It owns only the crosshair: mousemove -> nearest index -> vertical guide +
// tooltip card that flips left past 60% width, clearing on mouseleave. Layers,
// ticks, and the annotation are computed upstream (adapt.ts) and passed in, so
// the same surface renders the windowed stacked/line chart AND the all-time
// stitched timeline. Every layer's `segments` already break at gaps.

import { useRef, useState } from "react";
import { colors, layout, fontStack } from "../tokens";
import { tooltipIndexFromX, type ChartLayer, type YTick, type XTick } from "./chartMath";
import type { ChartTooltip } from "../overview/adapt";

export function TimeSeriesChart({
  layers,
  yTicks,
  axisTicks,
  indexCount,
  annotation,
  tooltip,
  resetKey,
  height = 320,
}: {
  layers: ChartLayer[];
  yTicks: YTick[];
  axisTicks: XTick[];
  indexCount: number;
  annotation?: { leftPct: number; label: string } | null;
  tooltip: (index: number) => ChartTooltip | null;
  /** Changing this (timeframe / toggle) clears the hover, per the handoff. */
  resetKey: string;
  height?: number;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const plotRef = useRef<HTMLDivElement>(null);

  // Clear the crosshair when the timeframe or a legend toggle changes (the
  // handoff's "reset hover" rule) — done during render, the React-recommended
  // way to reset state on a prop change without an effect.
  const [prevResetKey, setPrevResetKey] = useState(resetKey);
  if (resetKey !== prevResetKey) {
    setPrevResetKey(resetKey);
    setHover(null);
  }

  const onMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const el = plotRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    setHover(tooltipIndexFromX(e.clientX - rect.left, rect.width, indexCount));
  };

  const active = hover === null ? null : tooltip(hover);
  const leftPct = hover === null || indexCount <= 1 ? 0 : (hover / (indexCount - 1)) * 100;
  const flip = leftPct > 60;
  const tooltipTop = annotation ? 26 : 8;

  return (
    <>
      <div style={{ position: "relative", height, marginTop: 18 }}>
        {yTicks.map((yt, i) => (
          <div
            key={`ylabel-${i}`}
            style={{
              position: "absolute",
              left: 0,
              top: `${yt.topPct}%`,
              transform: "translateY(-50%)",
              fontSize: 10,
              fontWeight: 600,
              color: colors.textFaintAlt,
              width: layout.chartYGutter - 8,
            }}
          >
            {yt.label}
          </div>
        ))}

        <div
          ref={plotRef}
          data-testid="chart-plot"
          onMouseMove={onMove}
          onMouseLeave={() => setHover(null)}
          style={{
            position: "absolute",
            left: layout.chartYGutter,
            right: 0,
            top: 0,
            bottom: 0,
            cursor: "crosshair",
          }}
        >
          {yTicks.map((yt, i) => (
            <div
              key={`grid-${i}`}
              style={{
                position: "absolute",
                left: 0,
                right: 0,
                top: `${yt.topPct}%`,
                height: 1,
                background: colors.gridLine,
                pointerEvents: "none",
              }}
            />
          ))}

          <svg
            viewBox="0 0 1000 300"
            preserveAspectRatio="none"
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}
          >
            {layers.map((layer: ChartLayer) =>
              layer.segments.map((seg, si) => (
                <g key={`${layer.key}-${si}`}>
                  {seg.area && (
                    <polygon points={seg.area} fill={layer.fillColor} fillOpacity={layer.fillOpacity} stroke="none" />
                  )}
                  <polyline
                    points={seg.line}
                    fill="none"
                    stroke={layer.strokeColor}
                    strokeWidth={layer.strokeWidth}
                    vectorEffect="non-scaling-stroke"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                  />
                </g>
              )),
            )}
          </svg>

          {annotation && (
            <>
              <div
                style={{
                  position: "absolute",
                  left: `${annotation.leftPct}%`,
                  top: 0,
                  bottom: 0,
                  width: 0,
                  borderLeft: "1.5px dashed rgba(25,23,20,.5)",
                  pointerEvents: "none",
                }}
              />
              <div
                style={{
                  position: "absolute",
                  left: `${annotation.leftPct}%`,
                  top: -4,
                  transform: "translateX(-94%)",
                  background: colors.textPrimary,
                  color: "#fff",
                  fontSize: 10,
                  fontWeight: 700,
                  borderRadius: 20,
                  padding: "4px 11px",
                  whiteSpace: "nowrap",
                  pointerEvents: "none",
                  zIndex: 5,
                }}
              >
                {annotation.label}
              </div>
            </>
          )}

          {active && (
            <>
              <div
                style={{
                  position: "absolute",
                  left: `${leftPct}%`,
                  top: 0,
                  bottom: 0,
                  width: "1.5px",
                  background: "rgba(25,23,20,.25)",
                  transform: "translateX(-.75px)",
                  pointerEvents: "none",
                }}
              />
              <div
                style={{
                  position: "absolute",
                  top: tooltipTop,
                  left: `${leftPct}%`,
                  transform: flip ? "translateX(calc(-100% - 14px))" : "translateX(14px)",
                  background: colors.cardBg,
                  border: `1px solid ${colors.cardBorder}`,
                  boxShadow: "0 10px 28px rgba(0,0,0,.13)",
                  borderRadius: 13,
                  padding: "12px 14px",
                  minWidth: 168,
                  pointerEvents: "none",
                  zIndex: 6,
                  fontFamily: fontStack,
                }}
              >
                <div style={{ fontSize: 11, fontWeight: 700, color: colors.textMuted, marginBottom: 8 }}>
                  {active.label}
                </div>
                {active.rows.map((r, i) => (
                  <div key={i} style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 5 }}>
                    <span
                      style={{ width: 8, height: 8, borderRadius: 3, background: r.color, flex: "none" }}
                    />
                    <span style={{ fontSize: 11.5, color: colors.textSecondary }}>{r.name}</span>
                    <span
                      style={{
                        marginLeft: "auto",
                        fontSize: 11.5,
                        fontWeight: 700,
                        color: r.value === "no data" ? colors.textFaint : colors.textPrimary,
                        fontStyle: r.value === "no data" ? "italic" : "normal",
                      }}
                    >
                      {r.value}
                    </span>
                  </div>
                ))}
                {active.total && (
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 8,
                      marginTop: 7,
                      paddingTop: 7,
                      borderTop: `1px solid ${colors.gridLine}`,
                    }}
                  >
                    <span style={{ fontSize: 11.5, fontWeight: 700, color: colors.textMuted }}>
                      Total (mixed units)
                    </span>
                    <span style={{ marginLeft: "auto", fontSize: 12.5, fontWeight: 800 }}>{active.total}</span>
                  </div>
                )}
              </div>
            </>
          )}
        </div>
      </div>

      <div style={{ position: "relative", height: 16, marginLeft: layout.chartYGutter, marginTop: 8 }}>
        {axisTicks.map((t, i) => (
          <div
            key={`xtick-${i}`}
            style={{
              position: "absolute",
              left: `${t.leftPct}%`,
              transform: "translateX(-50%)",
              fontSize: 10.5,
              fontWeight: 500,
              color: colors.textMuted,
              whiteSpace: "nowrap",
            }}
          >
            {t.label}
          </div>
        ))}
      </div>
    </>
  );
}
