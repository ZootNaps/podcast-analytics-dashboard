// View-model adapter for the match-review page (T4.5).
//
// Turns the read-layer's ReviewItem[] (lib/db/queries/review.ts) into the exact
// strings the review UI shows, in one pure, tested place — so the presentational
// component and the client island never format ad hoc. The linkId + episodeId
// numbers are preserved verbatim because the client island POSTs them to
// /api/review/{linkId}.

import type { ReviewItem } from "@/lib/db/queries/review";
import { colors, source } from "../tokens";

/** One selectable episode option on a review card (the best guess or a candidate). */
export interface ReviewOptionView {
  episodeId: number;
  title: string;
  dateLabel: string;
  episodeNumberLabel: string | null;
  /** True for the matcher's current best guess (selected by default). */
  isBestGuess: boolean;
}

/** One review-queue card: the platform link plus its selectable episode options. */
export interface ReviewItemView {
  linkId: number;
  platformLabel: string;
  platformColor: string;
  /** e.g. "95% confidence" — how sure the automated match was. */
  confidenceLabel: string;
  /** e.g. "matched by title + date" — how the matcher guessed. */
  matchMethodLabel: string;
  /** e.g. "Flagged Jun 12, 2026" — when it landed in the queue. */
  matchedAtLabel: string;
  /** The matcher's current best-guess episode id (the default Confirm target). */
  bestGuessEpisodeId: number;
  /** Best guess first, then nearby-date candidates. Always at least one entry. */
  options: ReviewOptionView[];
}

const METHOD_LABEL: Record<string, string> = {
  fuzzy_title_date: "matched by title + date",
  exact_id: "matched by exact ID",
  manual: "manual decision",
};

/** Human label for a platform key, using the source palette where we have it. */
function platformDisplay(platform: string): { label: string; color: string } {
  if (platform in source) {
    const key = platform as keyof typeof source;
    const label = platform.charAt(0).toUpperCase() + platform.slice(1);
    return { label, color: source[key].color };
  }
  return { label: platform, color: colors.textMuted };
}

/**
 * Full UTC date ("Sep 17, 2018"). The review page needs the exact day AND year —
 * duplicate episodes can differ by a single day, and the show spans 2017→ — but
 * format.ts only offers day-without-year or month-year, so review builds its own
 * full date here (this is the one place it happens). Null renders as an em dash
 * caption, never a fabricated date.
 */
function formatFullDate(iso: string | null): string {
  if (!iso) return "publish date unknown";
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  });
}

function episodeNumberLabel(n: number | null): string | null {
  return n === null ? null : `Ep ${n}`;
}

export function adaptReviewItem(item: ReviewItem): ReviewItemView {
  const { label: platformLabel, color: platformColor } = platformDisplay(item.platform);

  const bestGuess: ReviewOptionView = {
    episodeId: item.episode.id,
    title: item.episode.title,
    dateLabel: formatFullDate(item.episode.releaseDate),
    episodeNumberLabel: episodeNumberLabel(item.episode.episodeNumber),
    isBestGuess: true,
  };
  const candidates: ReviewOptionView[] = item.candidates.map((c) => ({
    episodeId: c.episodeId,
    title: c.title,
    dateLabel: formatFullDate(c.releaseDate),
    episodeNumberLabel: episodeNumberLabel(c.episodeNumber),
    isBestGuess: false,
  }));

  return {
    linkId: item.linkId,
    platformLabel,
    platformColor,
    confidenceLabel: `${Math.round(item.matchConfidence * 100)}% confidence`,
    matchMethodLabel: METHOD_LABEL[item.matchMethod] ?? item.matchMethod.replace(/_/g, " "),
    matchedAtLabel: `Flagged ${formatFullDate(item.matchedAt)}`,
    bestGuessEpisodeId: item.episode.id,
    options: [bestGuess, ...candidates],
  };
}

export function adaptReviewQueue(items: ReviewItem[]): ReviewItemView[] {
  return items.map(adaptReviewItem);
}
