// Spotify followers card (T4.3): current total + "this wk" pill and a green
// gradient-filled area of the daily follower series. Gap-aware (a coverage hole
// breaks the area), so it never fabricates a follower reading.

import { colors, radii, cardStyle, source } from "../tokens";
import type { FollowersView } from "./adapt";

const GRAD_ID = "followers-area-grad";

export function FollowersCard({ view }: { view: FollowersView }) {
  return (
    <section style={{ ...cardStyle, padding: "22px 24px", display: "flex", flexDirection: "column" }}>
      <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between" }}>
        <div>
          <h2 style={{ margin: "0 0 3px", fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>Spotify followers</h2>
          <p style={{ margin: 0, fontSize: 12.5, color: colors.textMuted }}>Daily series · Spotify only</p>
        </div>
        <div style={{ textAlign: "right" }}>
          <div style={{ fontSize: 22, fontWeight: 800, letterSpacing: "-.02em" }}>{view.current}</div>
          {view.weekPill && (
            <span
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 4,
                fontSize: 11,
                fontWeight: 700,
                color: view.weekPill.color,
                background: view.weekPill.bg,
                borderRadius: 7,
                padding: "3px 7px",
                marginTop: 4,
              }}
            >
              {view.weekPill.arrow} {view.weekPill.text}
            </span>
          )}
        </div>
      </div>

      <div style={{ flex: 1, minHeight: 150, marginTop: 16 }}>
        <svg viewBox="0 0 560 150" preserveAspectRatio="none" style={{ width: "100%", height: "100%", overflow: "visible" }}>
          <defs>
            <linearGradient id={GRAD_ID} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor={source.spotify.color} stopOpacity="0.22" />
              <stop offset="1" stopColor={source.spotify.color} stopOpacity="0" />
            </linearGradient>
          </defs>
          {view.segments.map((seg, i) => (
            <g key={i}>
              {seg.area && <polygon points={seg.area} fill={`url(#${GRAD_ID})`} stroke="none" />}
              <polyline
                points={seg.line}
                fill="none"
                stroke={source.spotify.color}
                strokeWidth={2.5}
                vectorEffect="non-scaling-stroke"
                strokeLinejoin="round"
                strokeLinecap="round"
              />
            </g>
          ))}
        </svg>
      </div>

      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10.5, fontWeight: 500, color: colors.textMuted, marginTop: 6 }}>
        {view.axisLabels.map((l, i) => (
          <span key={i}>{l}</span>
        ))}
      </div>
    </section>
  );
}
