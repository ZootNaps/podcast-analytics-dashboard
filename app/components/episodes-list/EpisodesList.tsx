"use client";

// The Episodes list interactive island (T4.4b).
//
// The whole 574-row roster is delivered once by the server component; the only
// interactivity is a lightweight title filter over that already-delivered list
// (no pagination, no per-keystroke fetch). Header = "Episodes" + the span
// caption; while filtering, the caption also reports the match count.

import { useState } from "react";
import { colors, radii } from "../tokens";
import { filterEpisodeRows, type EpisodesListView } from "./adapt";
import { EpisodesTable } from "./EpisodesTable";

export function EpisodesList({ view }: { view: EpisodesListView }) {
  const [query, setQuery] = useState("");
  const rows = filterEpisodeRows(view.rows, query);
  const filtering = query.trim().length > 0;

  return (
    <>
      <div
        style={{
          display: "flex",
          alignItems: "flex-end",
          justifyContent: "space-between",
          gap: 16,
          flexWrap: "wrap",
        }}
      >
        <div>
          <h2 style={{ margin: "0 0 4px", fontSize: 20, fontWeight: 800, letterSpacing: "-.02em", color: colors.textPrimary }}>
            Episodes
          </h2>
          <p style={{ margin: 0, fontSize: 12.5, color: colors.textMuted }}>
            {view.spanLabel}
            {filtering && <span style={{ color: colors.textFaint }}> · {rows.length} matching</span>}
          </p>
        </div>

        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search episodes…"
          aria-label="Search episodes by title"
          style={{
            fontFamily: "inherit",
            fontSize: 13,
            fontWeight: 600,
            color: colors.textPrimary,
            background: colors.cardBg,
            border: `1px solid ${colors.selectBorder}`,
            borderRadius: radii.control,
            padding: "9px 14px",
            width: 260,
            maxWidth: "100%",
            boxShadow: colors.cardShadow,
            outline: "none",
          }}
        />
      </div>

      <EpisodesTable rows={rows} query={query} />
    </>
  );
}
