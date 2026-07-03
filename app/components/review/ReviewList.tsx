// Presentational review-queue list (T4.5) — pure, no hooks, no router, so the
// render smoke test can exercise it directly (mirrors how KpiGrid/TopEpisodesTable
// stay pure while the Overview island owns state). The client island
// (ReviewQueue.tsx) supplies the selection/busy/error state and the action
// callbacks; this file only draws.

import { colors, radii, cardStyle } from "../tokens";
import type { ReviewItemView, ReviewOptionView } from "./adapt";

export interface ReviewListProps {
  items: ReviewItemView[];
  /** linkId → chosen episodeId. Absent = default to the card's best guess. */
  selected: Record<number, number>;
  /** The linkId whose action is in flight (both buttons disabled), or null. */
  busyLinkId: number | null;
  /** linkId → plain-language error text from the last failed action. */
  errors: Record<number, string>;
  onSelect: (linkId: number, episodeId: number) => void;
  onConfirm: (linkId: number) => void;
  onReject: (linkId: number) => void;
}

const metaText: React.CSSProperties = { fontSize: 11.5, color: colors.textMuted };

function OptionRow({
  linkId,
  option,
  checked,
  disabled,
  onSelect,
}: {
  linkId: number;
  option: ReviewOptionView;
  checked: boolean;
  disabled: boolean;
  onSelect: (linkId: number, episodeId: number) => void;
}) {
  return (
    <label
      style={{
        display: "flex",
        alignItems: "flex-start",
        gap: 10,
        padding: "10px 12px",
        borderRadius: radii.tile,
        border: `1px solid ${checked ? colors.accent : colors.tileBorder}`,
        background: checked ? colors.accentSoft : colors.tileBg,
        cursor: disabled ? "default" : "pointer",
      }}
    >
      <input
        type="radio"
        name={`review-${linkId}`}
        checked={checked}
        disabled={disabled}
        onChange={() => onSelect(linkId, option.episodeId)}
        style={{ marginTop: 2, accentColor: colors.accent }}
      />
      <span style={{ minWidth: 0 }}>
        <span style={{ display: "block", fontSize: 13, fontWeight: 700, color: colors.textPrimary }}>
          {option.title}
        </span>
        <span style={{ ...metaText, marginTop: 2, display: "block" }}>
          {option.dateLabel}
          {option.episodeNumberLabel ? ` · ${option.episodeNumberLabel}` : ""}
          {` · episode #${option.episodeId}`}
          {option.isBestGuess ? " · current best guess" : ""}
        </span>
      </span>
    </label>
  );
}

function ReviewCard({
  item,
  selectedEpisodeId,
  busy,
  error,
  onSelect,
  onConfirm,
  onReject,
}: {
  item: ReviewItemView;
  selectedEpisodeId: number;
  busy: boolean;
  error: string | undefined;
  onSelect: (linkId: number, episodeId: number) => void;
  onConfirm: (linkId: number) => void;
  onReject: (linkId: number) => void;
}) {
  return (
    <section style={{ ...cardStyle, padding: "20px 22px", marginBottom: 16 }}>
      {/* Which platform link needs a decision + how sure the auto-match was. */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 4 }}>
        <span
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 7,
            fontSize: 12.5,
            fontWeight: 700,
            color: colors.textPrimary,
          }}
        >
          <span style={{ width: 9, height: 9, borderRadius: "50%", background: item.platformColor }} />
          {item.platformLabel} link
        </span>
        <span
          style={{
            fontSize: 11,
            fontWeight: 700,
            color: colors.neutralText,
            background: colors.neutralBg,
            borderRadius: radii.pill,
            padding: "3px 10px",
          }}
        >
          {item.confidenceLabel}
        </span>
        <span style={metaText}>{item.matchMethodLabel}</span>
        <span style={{ ...metaText, marginLeft: "auto" }}>{item.matchedAtLabel}</span>
      </div>

      <p style={{ margin: "0 0 12px", fontSize: 12.5, color: colors.textSecondary }}>
        Pick the episode this {item.platformLabel} identity belongs to, then confirm — or reject if none fit.
      </p>

      <fieldset style={{ border: "none", margin: 0, padding: 0, display: "flex", flexDirection: "column", gap: 8 }}>
        <legend
          style={{
            padding: 0,
            fontSize: 10.5,
            fontWeight: 700,
            letterSpacing: ".05em",
            textTransform: "uppercase",
            color: colors.textFaint,
            marginBottom: 2,
          }}
        >
          Candidate episodes
        </legend>
        {item.options.map((option) => (
          <OptionRow
            key={option.episodeId}
            linkId={item.linkId}
            option={option}
            checked={option.episodeId === selectedEpisodeId}
            disabled={busy}
            onSelect={onSelect}
          />
        ))}
      </fieldset>

      {error && (
        <p
          role="alert"
          style={{ margin: "12px 0 0", fontSize: 12, color: colors.negativeText }}
        >
          {error}
        </p>
      )}

      <div style={{ display: "flex", gap: 10, marginTop: 16 }}>
        <button
          type="button"
          disabled={busy}
          onClick={() => onConfirm(item.linkId)}
          style={{
            fontFamily: "inherit",
            fontSize: 12.5,
            fontWeight: 700,
            color: "#fff",
            background: colors.textPrimary,
            border: "none",
            borderRadius: radii.control,
            padding: "9px 18px",
            cursor: busy ? "wait" : "pointer",
            opacity: busy ? 0.55 : 1,
          }}
        >
          {busy ? "Saving…" : "Confirm match"}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => onReject(item.linkId)}
          style={{
            fontFamily: "inherit",
            fontSize: 12.5,
            fontWeight: 700,
            color: colors.textSecondary,
            background: colors.cardBg,
            border: `1px solid ${colors.selectBorder}`,
            borderRadius: radii.control,
            padding: "9px 18px",
            cursor: busy ? "wait" : "pointer",
            opacity: busy ? 0.55 : 1,
          }}
        >
          Reject
        </button>
      </div>
    </section>
  );
}

export function ReviewList({
  items,
  selected,
  busyLinkId,
  errors,
  onSelect,
  onConfirm,
  onReject,
}: ReviewListProps) {
  return (
    <div>
      {items.map((item) => (
        <ReviewCard
          key={item.linkId}
          item={item}
          selectedEpisodeId={selected[item.linkId] ?? item.bestGuessEpisodeId}
          busy={busyLinkId === item.linkId}
          error={errors[item.linkId]}
          onSelect={onSelect}
          onConfirm={onConfirm}
          onReject={onReject}
        />
      ))}
    </div>
  );
}
