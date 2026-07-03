// Episodes list read query (T4.2 addition, consumed by T4.4b's episodes page).
//
// The T4.1 read layer had no "all episodes, newest first" list, so this is the
// one documented additive query the T4.2 brief permits. It composes existing
// per-source total tables (no new metric semantics) into a reverse-chronological
// roster with, per episode: its lifetime per-source values (own units), the
// mixed-units Total Plays, the source-mix shares for the row's mini bar, and a
// per-source availability flag for the "which platforms" dots. One query with
// LEFT JOINs — no N+1 per-episode round-trips.

import type Database from "better-sqlite3";
import { resolveShowId } from "./show";
import { totalPlaysLabel, type CompositeLabel } from "./composite";

type Db = Database.Database;

export interface EpisodeListItem {
  id: number;
  title: string;
  episodeNumber: number | null;
  releaseDate: string | null;
  releaseDateStatus: string;
  durationS: number | null;
  /** Lifetime per-source values in their OWN units (never summed except as totalPlays). */
  downloads: number;
  spotifyPlays: number;
  youtubeViews: number;
  /** Lifetime mixed-units Total Plays (downloads + Spotify plays + YouTube views). */
  totalPlays: number;
  /** Which sources this episode has any lifetime presence on (list availability dots). */
  availability: { megaphone: boolean; youtube: boolean; spotify: boolean };
  /** Source shares of Total Plays for the row's mix bar (each 0..1). */
  sourceMix: { megaphone: number; youtube: number; spotify: number };
}

export interface EpisodeList {
  showId: number;
  count: number;
  /** All episodes, newest release first; unknown-date episodes sort last. */
  episodes: EpisodeListItem[];
  /** The mixed-units caption for the Total Plays column. */
  totalPlays: CompositeLabel;
}

interface Row {
  id: number;
  title: string;
  episode_number: number | null;
  release_date: string | null;
  release_date_status: string;
  duration_s: number | null;
  youtube_video_id: string | null;
  downloads: number;
  plays: number;
  views: number;
  mega_linked: number;
  yt_linked: number;
  sp_linked: number;
}

/** SQL fragment: 1 when the episode has a CONFIRMED (needs_review=0) link on `platform`. */
const confirmedLink = (platform: string): string =>
  `CASE WHEN EXISTS (
     SELECT 1 FROM episode_platform_link l
     WHERE l.episode_id = e.id AND l.platform = '${platform}' AND l.needs_review = 0
   ) THEN 1 ELSE 0 END`;

/**
 * All episodes for the show, newest first, each with lifetime per-source values,
 * Total Plays, source mix, and per-source availability. Presence flags mirror
 * the episode page's "linked" notion (a value, a confirmed link, or a YouTube id
 * signal) without recomputing the four-state availability the list doesn't need.
 */
export function listEpisodes(db: Db, opts: { showId?: number } = {}): EpisodeList {
  const showId = resolveShowId(db, opts.showId);
  const rows = db
    .prepare(
      `SELECT e.id, e.title, e.episode_number, e.release_date, e.release_date_status,
              e.duration_s, e.youtube_video_id,
              COALESCE(mt.downloads, 0) AS downloads,
              COALESCE(st.plays, 0) AS plays,
              COALESCE(yv.views, 0) AS views,
              ${confirmedLink("megaphone")} AS mega_linked,
              ${confirmedLink("youtube")} AS yt_linked,
              ${confirmedLink("spotify")} AS sp_linked
       FROM episodes e
       LEFT JOIN (
         SELECT episode_id, SUM(downloads) AS downloads FROM megaphone_episode_daily GROUP BY episode_id
       ) mt ON mt.episode_id = e.id
       LEFT JOIN (
         SELECT episode_id, SUM(starts) AS plays FROM spotify_episode_daily GROUP BY episode_id
       ) st ON st.episode_id = e.id
       LEFT JOIN (
         SELECT episode_id, SUM(views) AS views FROM youtube_video_daily GROUP BY episode_id
       ) yv ON yv.episode_id = e.id
       WHERE e.show_id = @showId
       ORDER BY (e.release_date IS NULL), e.release_date DESC, e.id DESC`,
    )
    .all({ showId }) as Row[];

  const episodes: EpisodeListItem[] = rows.map((r) => {
    const total = r.downloads + r.plays + r.views;
    const share = (v: number): number => (total > 0 ? v / total : 0);
    return {
      id: r.id,
      title: r.title,
      episodeNumber: r.episode_number,
      releaseDate: r.release_date,
      releaseDateStatus: r.release_date_status,
      durationS: r.duration_s,
      downloads: r.downloads,
      spotifyPlays: r.plays,
      youtubeViews: r.views,
      totalPlays: total,
      availability: {
        megaphone: r.downloads > 0 || r.mega_linked === 1,
        youtube: r.views > 0 || r.youtube_video_id !== null || r.yt_linked === 1,
        spotify: r.plays > 0 || r.sp_linked === 1,
      },
      sourceMix: {
        megaphone: share(r.downloads),
        youtube: share(r.views),
        spotify: share(r.plays),
      },
    };
  });

  return { showId, count: episodes.length, episodes, totalPlays: totalPlaysLabel(db) };
}
