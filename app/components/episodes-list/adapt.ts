// View-model adapter for the Episodes list page (T4.4b). Pure + tested: turns the
// FIXED read-layer EpisodeList (reverse-chronological roster with per-source
// availability, source mix, and lifetime values) into the exact row shapes the
// list table renders, plus the header span caption and the client-side title
// filter. The read order is preserved as-is — the query owns the reverse-chron
// sort (unknown-date episodes already sort last); this adapter only flags them.
//
// Extends the Overview's top-episodes visual language, but this list has NO T20
// benchmark in its query, so every row's vs-T20 cell is a neutral em-dash pill
// (rendered by the table, not carried per-row).

import type { EpisodeList, EpisodeListItem } from "@/lib/db/queries/episodes-list";
import { source, type SourceKey } from "../tokens";
import { formatCount, formatPctWidth, formatShortDate, EMDASH } from "../format";

// Canonical source order for the row's 3-color mix bar (matches the handoff).
const SOURCE_ORDER: SourceKey[] = ["megaphone", "youtube", "spotify"];

export interface EpisodeMixSegment {
  color: string;
  /** CSS width percent of the row's Total-Plays mix (only present sources appear). */
  width: string;
}

export interface EpisodeRowView {
  id: number;
  /** Whole-row link target. */
  href: string;
  /** Episode number, or an em dash when the episode has none. */
  numberLabel: string;
  title: string;
  /** "Jun 29, 2026", or "date unknown" when the release date isn't known. */
  dateLabel: string;
  dateUnknown: boolean;
  /** Stacked mix segments; absent sources (0 share) get no segment. */
  mix: EpisodeMixSegment[];
  /** Megaphone downloads, or an em dash when Megaphone isn't a source for this episode. */
  downloadsLabel: string;
}

export interface EpisodesListView {
  count: number;
  /** e.g. "574 episodes · 2017 → today". */
  spanLabel: string;
  /** Rows in the query's reverse-chronological order (unknown-date last). */
  rows: EpisodeRowView[];
}

/** Short date plus an explicit year — the roster spans ~10 years, so "Jun 29"
 *  alone would be ambiguous. Uses only UTC-safe formatters. */
function episodeDateLabel(iso: string): string {
  return `${formatShortDate(iso)}, ${iso.slice(0, 4)}`;
}

function adaptRow(e: EpisodeListItem): EpisodeRowView {
  const dateUnknown = e.releaseDateStatus !== "known" || !e.releaseDate;
  return {
    id: e.id,
    href: `/episodes/${e.id}`,
    numberLabel: e.episodeNumber === null ? EMDASH : String(e.episodeNumber),
    title: e.title,
    dateLabel: dateUnknown ? "date unknown" : episodeDateLabel(e.releaseDate as string),
    dateUnknown,
    mix: SOURCE_ORDER.filter((k) => e.sourceMix[k] > 0).map((k) => ({
      color: source[k].color,
      width: formatPctWidth(e.sourceMix[k]),
    })),
    // Never fabricate a 0: an episode with no Megaphone presence shows an em dash,
    // not "0 downloads" (its listens live on Spotify/YouTube — see the mix bar).
    downloadsLabel: e.availability.megaphone ? formatCount(e.downloads) : EMDASH,
  };
}

/** "N episodes · <earliest year> → <latest year or "today">", built from the
 *  known release dates. `now` is injectable so the "today" branch is testable. */
function buildSpanLabel(count: number, episodes: EpisodeListItem[], now: Date): string {
  const noun = count === 1 ? "episode" : "episodes";
  const years = episodes
    .filter((e) => e.releaseDate && e.releaseDateStatus === "known")
    .map((e) => Number((e.releaseDate as string).slice(0, 4)))
    .filter((y) => Number.isFinite(y));
  if (years.length === 0) return `${count} ${noun}`;
  const earliest = Math.min(...years);
  const latest = Math.max(...years);
  const end = latest >= now.getUTCFullYear() ? "today" : String(latest);
  return `${count} ${noun} · ${earliest} → ${end}`;
}

export function adaptEpisodesList(list: EpisodeList, now: Date = new Date()): EpisodesListView {
  return {
    count: list.count,
    spanLabel: buildSpanLabel(list.count, list.episodes, now),
    rows: list.episodes.map(adaptRow),
  };
}

/** Case-insensitive title filter over the already-delivered rows. Empty/whitespace
 *  query returns every row (the list's default state). */
export function filterEpisodeRows(rows: EpisodeRowView[], query: string): EpisodeRowView[] {
  const q = query.trim().toLowerCase();
  if (!q) return rows;
  return rows.filter((r) => r.title.toLowerCase().includes(q));
}
