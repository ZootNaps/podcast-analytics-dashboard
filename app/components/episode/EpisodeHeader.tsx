// Episode header (T4.4): the gradient EP tile, title + "Published" pill, and the
// meta line (Episode N · Released <date> · source dots · "N sources · synced
// nightly"). The dots reflect only sources with 'ok' availability for this
// episode — an absent source isn't faked into the header.

import { colors } from "../tokens";
import type { HeaderView } from "./adapt";

export function EpisodeHeader({ header }: { header: HeaderView }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 16, marginBottom: 16 }}>
      <div
        style={{
          width: 56,
          height: 56,
          borderRadius: 13,
          background: "linear-gradient(135deg,#2A2540,#6C4CF0)",
          flex: "none",
          display: "grid",
          placeItems: "center",
          color: "#fff",
          fontWeight: 800,
          fontSize: 11,
          letterSpacing: ".04em",
        }}
      >
        {header.epTile}
      </div>
      <div style={{ minWidth: 0, flex: 1 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <h1 style={{ margin: 0, fontSize: 20, fontWeight: 800, letterSpacing: "-.02em" }}>{header.title}</h1>
          {header.published && (
            <span
              style={{
                fontSize: 11,
                fontWeight: 700,
                color: colors.positiveText,
                background: colors.positiveBg,
                borderRadius: 20,
                padding: "3px 10px",
              }}
            >
              Published
            </span>
          )}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 14, marginTop: 5, fontSize: 12, color: colors.textMuted, flexWrap: "wrap" }}>
          <span>{header.metaLine}</span>
          <span style={{ display: "flex", alignItems: "center", gap: 7 }}>
            {header.sourceDots.map((c, i) => (
              <span key={i} style={{ width: 8, height: 8, borderRadius: 3, background: c }} />
            ))}
            <span style={{ fontSize: 11 }}>{header.sourcesSummary}</span>
          </span>
        </div>
      </div>
    </div>
  );
}
