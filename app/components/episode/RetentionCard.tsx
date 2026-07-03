// Episode Retention (T4.4): the dual-curve panel — YouTube (100-pt) and Spotify
// (per-second) share-of-starters curves plotted together, with a time crosshair
// that reads both platforms at a timestamp. Built on the shared TimeSeriesChart
// (the two curves are chart layers; the crosshair tooltip shows both %s + the
// time). The footer renders Spotify's drop-off timestamps. A single-platform
// episode draws one curve + a note; both missing shows the card's quiet state.

import { colors, cardStyle, source } from "../tokens";
import { TimeSeriesChart } from "../charts/TimeSeriesChart";
import type { RetentionView } from "./adapt";

function LegendItem({ color, text }: { color: string; text: string }) {
  return (
    <span style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12, fontWeight: 600, color: colors.textSecondary }}>
      <span style={{ width: 9, height: 9, borderRadius: "50%", background: color }} />
      {text}
    </span>
  );
}

export function RetentionCard({ view }: { view: RetentionView }) {
  return (
    <section style={{ ...cardStyle, padding: "22px 24px 20px" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 12 }}>
        <h2 style={{ margin: 0, fontSize: 16, fontWeight: 800, letterSpacing: "-.02em" }}>
          Episode Retention{" "}
          <span style={{ fontWeight: 600, color: colors.textMuted, fontSize: 12.5 }}>· share of starters still listening</span>
        </h2>
        <div style={{ display: "flex", gap: 14, flexWrap: "wrap" }}>
          {view.hasYoutube && <LegendItem color={source.youtube.color} text="YouTube · 100-pt curve" />}
          {view.hasSpotify && <LegendItem color={source.spotify.color} text="Spotify · per-second" />}
        </div>
      </div>

      {view.empty ? (
        <div
          style={{
            marginTop: 16,
            background: colors.tileBg,
            border: `1px solid ${colors.tileBorder}`,
            borderRadius: 14,
            padding: "18px 16px",
            fontSize: 12.5,
            color: colors.textSecondary,
            lineHeight: 1.5,
          }}
        >
          No retention curve for this episode yet — neither YouTube nor Spotify has reported one.
        </div>
      ) : (
        <>
          <TimeSeriesChart
            layers={view.layers}
            yTicks={view.yTicks}
            axisTicks={view.axisTicks}
            indexCount={view.indexCount}
            tooltip={view.tooltip}
            resetKey={`ret:${view.indexCount}`}
            height={250}
          />
          {view.note && <div style={{ fontSize: 11, color: colors.textFaint, margin: "10px 0 0 52px" }}>{view.note}</div>}
          {view.dropoffs.length > 0 && (
            <div style={{ display: "flex", gap: 14, flexWrap: "wrap", margin: "12px 0 0 52px", fontSize: 11, color: colors.textMuted }}>
              <span>
                Spotify drop-off: <b style={{ color: colors.textPrimary }}>{view.dropoffs[0].label} @ {view.dropoffs[0].at}</b>
              </span>
              {view.dropoffs.slice(1).map((d, i) => (
                <span key={i}>
                  <b style={{ color: colors.textPrimary }}>{d.label} @ {d.at}</b>
                </span>
              ))}
            </div>
          )}
        </>
      )}
    </section>
  );
}
