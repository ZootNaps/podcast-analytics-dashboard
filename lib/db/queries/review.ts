// Episode-match review queue (T4.1) — the read side of /api/review/{linkId}.
//
// The Matcher (pullers/matcher.py) flags ambiguous or low-confidence links
// needs_review = 1 and EXCLUDES them from cross-platform blends until a human
// confirms or rejects (F1 Scenario 2 — "never silently mis-join"). This query
// lists those links with the episode they were tentatively matched to, plus a
// few nearby-date candidates to help the reviewer. The confirm/reject WRITE is
// T4.2; this module is read-only.

import type Database from "better-sqlite3";

type Db = Database.Database;

export interface ReviewCandidate {
  episodeId: number;
  title: string;
  releaseDate: string | null;
  episodeNumber: number | null;
}

export interface ReviewItem {
  /** The episode_platform_link rowid — the {linkId} the write route acts on. */
  linkId: number;
  platform: string;
  /** The episode this link is tentatively pointing at. */
  episodeId: number;
  matchMethod: string;
  matchConfidence: number;
  matchedAt: string;
  episode: {
    id: number;
    title: string;
    releaseDate: string | null;
    episodeNumber: number | null;
    normalizedTitle: string;
  };
  /** Other plausible episodes near the same release date (reviewer aid; may be empty). */
  candidates: ReviewCandidate[];
}

/** How close (in days) an alternate episode's date must be to count as a candidate. */
const CANDIDATE_DATE_WINDOW_DAYS = 3;

/** All links awaiting review, newest match first, each with episode context + candidates. */
export function reviewQueue(db: Db): ReviewItem[] {
  const links = db
    .prepare(
      `SELECT l.rowid AS link_id, l.platform, l.episode_id, l.match_method,
              l.match_confidence, l.matched_at,
              e.title, e.release_date, e.episode_number, e.normalized_title
       FROM episode_platform_link l
       JOIN episodes e ON e.id = l.episode_id
       WHERE l.needs_review = 1
       ORDER BY l.matched_at DESC, l.rowid DESC`,
    )
    .all() as {
    link_id: number;
    platform: string;
    episode_id: number;
    match_method: string;
    match_confidence: number;
    matched_at: string;
    title: string;
    release_date: string | null;
    episode_number: number | null;
    normalized_title: string;
  }[];

  const candidateStmt = db.prepare(
    `SELECT id, title, release_date, episode_number FROM episodes
     WHERE show_id = (SELECT show_id FROM episodes WHERE id = @episodeId)
       AND id <> @episodeId
       AND release_date IS NOT NULL
       AND release_date_status = 'known'
       AND ABS(julianday(release_date) - julianday(@releaseDate)) <= @windowDays
     ORDER BY ABS(julianday(release_date) - julianday(@releaseDate)) ASC, id ASC
     LIMIT 5`,
  );

  return links.map((l) => {
    const candidates: ReviewCandidate[] =
      l.release_date === null
        ? []
        : (
            candidateStmt.all({
              episodeId: l.episode_id,
              releaseDate: l.release_date,
              windowDays: CANDIDATE_DATE_WINDOW_DAYS,
            }) as {
              id: number;
              title: string;
              release_date: string | null;
              episode_number: number | null;
            }[]
          ).map((c) => ({
            episodeId: c.id,
            title: c.title,
            releaseDate: c.release_date,
            episodeNumber: c.episode_number,
          }));

    return {
      linkId: l.link_id,
      platform: l.platform,
      episodeId: l.episode_id,
      matchMethod: l.match_method,
      matchConfidence: l.match_confidence,
      matchedAt: l.matched_at,
      episode: {
        id: l.episode_id,
        title: l.title,
        releaseDate: l.release_date,
        episodeNumber: l.episode_number,
        normalizedTitle: l.normalized_title,
      },
      candidates,
    };
  });
}
