// The dashboard's ONLY write path (T4.2): confirm/reject a review-queue match.
//
// Every other DB access in the app is read-only (lib/db/client.ts). Here — and
// only here — a read-WRITE connection is opened, the decision is applied inside
// a transaction, and the connection is closed. The SQL mirrors
// pullers/matcher.py's confirm_match / reject_match / _refresh_spotify_matched
// so a human decision made in the UI and the nightly Python matcher never
// disagree.
//
// WHY reject keeps match_method='manual' (not 'rejected'): the nightly matcher
// skips ONLY links whose match_method is 'manual' (matcher.py
// _manual_spotify_episode_ids). A rejection must therefore also be 'manual'
// (distinguished by confidence 0.0) or the next matcher run would re-guess it
// and silently undo the human's decision. This is why we mirror matcher.py
// rather than any sketch that writes match_method='rejected'.

import fs from "node:fs";
import Database from "better-sqlite3";
import { defaultDbPath } from "../client";

type Db = Database.Database;

export type ReviewAction = "confirm" | "reject";

export interface UpdatedLink {
  linkId: number;
  episodeId: number;
  platform: string;
  matchMethod: string;
  matchConfidence: number;
  needsReview: number;
  matchedAt: string;
}

/** Error carrying the HTTP status the route should surface for this failure. */
export class ReviewError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ReviewError";
  }
}

// Byte-for-byte parity with pullers/matcher.py _refresh_spotify_matched: an
// episode counts as Spotify-matched only when its Spotify link is decided
// (needs_review = 0) and not a rejection (rejections keep confidence 0.0). Keep
// these two in sync — they are the same rule expressed in two languages.
const REFRESH_SPOTIFY_MATCHED =
  "UPDATE episodes SET spotify_matched = CASE WHEN id IN (" +
  "  SELECT episode_id FROM episode_platform_link" +
  "  WHERE platform = 'spotify' AND needs_review = 0" +
  "    AND match_confidence > 0" +
  ") THEN 1 ELSE 0 END";

function nowIso(): string {
  return new Date().toISOString();
}

interface LinkRow {
  linkId: number;
  episodeId: number;
  platform: string;
  matchMethod: string;
}

/** Load a review link, enforcing it exists and is a Spotify link (matcher.py parity). */
function loadSpotifyLink(db: Db, linkId: number): LinkRow {
  const row = db
    .prepare(
      "SELECT rowid AS linkId, episode_id AS episodeId, platform, match_method AS matchMethod " +
        "FROM episode_platform_link WHERE rowid = ?",
    )
    .get(linkId) as LinkRow | undefined;
  if (!row) {
    throw new ReviewError(
      404,
      `No episode-platform link with id ${linkId} exists. It may have been ` +
        "removed by a re-run — reload the review queue and try again.",
    );
  }
  if (row.platform !== "spotify") {
    throw new ReviewError(
      400,
      `Link ${linkId} belongs to platform '${row.platform}', not Spotify. Only ` +
        "Spotify links go through manual review; other platforms are matched by exact IDs.",
    );
  }
  return row;
}

function readLink(db: Db, linkId: number): UpdatedLink {
  return db
    .prepare(
      "SELECT rowid AS linkId, episode_id AS episodeId, platform, " +
        "match_method AS matchMethod, match_confidence AS matchConfidence, " +
        "needs_review AS needsReview, matched_at AS matchedAt " +
        "FROM episode_platform_link WHERE rowid = ?",
    )
    .get(linkId) as UpdatedLink;
}

/**
 * Confirm a review-queue link, optionally re-pointing it at a different episode.
 * Sets match_method='manual', confidence 1.0, needs_review=0 — an authoritative
 * human decision that survives every future matcher run. Mirrors
 * pullers/matcher.py confirm_match. Transactional (UPDATE + spotify_matched
 * refresh commit or roll back together).
 */
export function confirmMatch(db: Db, linkId: number, episodeId?: number): UpdatedLink {
  const run = db.transaction((): UpdatedLink => {
    const link = loadSpotifyLink(db, linkId);
    const target = episodeId ?? link.episodeId;

    if (target !== link.episodeId) {
      const exists = db.prepare("SELECT 1 AS v FROM episodes WHERE id = ?").get(target);
      if (!exists) {
        throw new ReviewError(
          400,
          `Cannot confirm link ${linkId} onto episode ${target}: no such episode ` +
            "in the registry. Pick an episode id from the episodes list.",
        );
      }
      const taken = db
        .prepare(
          "SELECT rowid AS linkId FROM episode_platform_link " +
            "WHERE platform = 'spotify' AND episode_id = ? AND rowid != ?",
        )
        .get(target, linkId) as { linkId: number } | undefined;
      if (taken) {
        throw new ReviewError(
          400,
          `Episode ${target} already has a Spotify link (link id ${taken.linkId}). ` +
            "One episode can hold only one Spotify identity — reject or re-point the " +
            "existing link first.",
        );
      }
    }

    db.prepare(
      "UPDATE episode_platform_link SET episode_id = ?, match_method = 'manual', " +
        "match_confidence = 1.0, needs_review = 0, matched_at = ? WHERE rowid = ?",
    ).run(target, nowIso(), linkId);
    db.prepare(REFRESH_SPOTIFY_MATCHED).run();
    return readLink(db, linkId);
  });
  return run();
}

/**
 * Reject a proposed link: keep the row as the record of the decision
 * (match_method='manual', confidence 0.0, needs_review=0) so it stays excluded
 * from Spotify blends and the nightly matcher never re-guesses it. Mirrors
 * pullers/matcher.py reject_match. Transactional.
 */
export function rejectMatch(db: Db, linkId: number): UpdatedLink {
  const run = db.transaction((): UpdatedLink => {
    loadSpotifyLink(db, linkId);
    db.prepare(
      "UPDATE episode_platform_link SET match_method = 'manual', " +
        "match_confidence = 0.0, needs_review = 0, matched_at = ? WHERE rowid = ?",
    ).run(nowIso(), linkId);
    db.prepare(REFRESH_SPOTIFY_MATCHED).run();
    return readLink(db, linkId);
  });
  return run();
}

/**
 * Open a read-WRITE connection, apply the review action transactionally, and
 * close it. The route handler calls this so it never holds a writable handle.
 *
 * @param opts.dbPath override for tests; production omits it and gets
 *                    data/db/podcast.sqlite (or PODCAST_DB_PATH).
 */
export function applyReviewAction(
  input: { action: ReviewAction; linkId: number; episodeId?: number },
  opts: { dbPath?: string } = {},
): UpdatedLink {
  const db = openWritableDb(opts.dbPath);
  try {
    if (input.action === "confirm") return confirmMatch(db, input.linkId, input.episodeId);
    if (input.action === "reject") return rejectMatch(db, input.linkId);
    throw new ReviewError(
      400,
      `Invalid action '${String(input.action)}'. Valid actions are: confirm, reject.`,
    );
  } finally {
    db.close();
  }
}

function openWritableDb(dbPath: string = defaultDbPath()): Db {
  if (!fs.existsSync(dbPath)) {
    throw new ReviewError(
      500,
      `Database file not found: ${dbPath}. Run 'npm run db:migrate' to create it ` +
        "before reviewing matches.",
    );
  }
  const db = new Database(dbPath);
  // Wait up to 5s if a puller holds the write lock (WAL makes contention rare).
  db.pragma("busy_timeout = 5000");
  db.pragma("foreign_keys = ON");
  return db;
}
