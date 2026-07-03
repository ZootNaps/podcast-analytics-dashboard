"""Spotify parsers: show-level daily series + per-episode all-time totals.

Two different Spotify exports, two different tables:

- 'TheONEThing_Performance_all-time.csv' — show-level DAILY plays/audience
  (UTF-8 BOM, M/D/YYYY dates). This is the pre-migration backbone of the
  stitched timeline, so it lands in `spotify_show_daily` keyed to the single
  registry show.

- '2015-05-01_to_....csv' — per-episode ALL-TIME totals with NO episode id.
  These rows only materialise for episodes the Matcher (T1.6) has already
  linked to Spotify (a confident, non-review episode_platform_link). Rows
  with no confident link are SKIPPED and counted; the pipeline re-runs this
  parser after the matcher, and the upsert makes that safe.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict

from pullers.db import upsert
from pullers.normalize import normalize_title

from .common import (
    BackfillParseError,
    CsvBatch,
    ParseResult,
    parse_date_mdy,
    parse_int,
    staged_records,
)


def _single_show_id(conn: sqlite3.Connection) -> int:
    """The one show the whole dashboard tracks; an actionable error otherwise."""
    show_ids = [row["id"] for row in conn.execute("SELECT id FROM shows ORDER BY id")]
    if not show_ids:
        raise BackfillParseError(
            "Cannot import the Spotify show-level daily export: the episode "
            "registry has no show yet. Run the Megaphone registry sync "
            "(pullers/megaphone_api.py) first so the show exists, then re-run "
            "'npm run backfill'."
        )
    if len(show_ids) > 1:
        raise BackfillParseError(
            f"Expected exactly one show in the registry but found {len(show_ids)}. "
            "The Spotify show-level export is not labelled with a show, so it "
            "can only be attributed when a single show exists. Remove the extra "
            "show(s) or attribute the export manually before re-running."
        )
    return show_ids[0]


def parse_spotify_show_daily(conn: sqlite3.Connection, batch: CsvBatch) -> ParseResult:
    """Parse the Spotify show-level daily export into spotify_show_daily."""
    show_id = _single_show_id(conn)

    rows: list[dict[str, object]] = []
    for row_number, record in staged_records(conn, batch.id):
        rows.append(
            {
                "show_id": show_id,
                "metric_date": parse_date_mdy(
                    record["Date"], field="Date",
                    file_name=batch.file_name, row_number=row_number,
                ),
                "plays": parse_int(
                    record["Plays"], "Plays", batch.file_name, row_number
                ),
                "audience": parse_int(
                    record["Audience"], "Audience", batch.file_name, row_number
                ),
                "ingestion_batch_id": batch.id,
            }
        )

    written = upsert(conn, "spotify_show_daily", rows, ["show_id", "metric_date"])
    conn.commit()
    return ParseResult(
        table="spotify_show_daily",
        rows_written=written,
        detail=f"{written} daily show-level plays row(s) written for show {show_id}.",
    )


def parse_spotify_episode_totals(
    conn: sqlite3.Connection, batch: CsvBatch
) -> ParseResult:
    """Parse the ID-less Spotify per-episode export into spotify_episode_total.

    A CSV row is linked to a registry episode only when EXACTLY ONE confident
    (needs_review=0) Spotify-linked episode shares its normalized title AND
    release date. Zero matches -> skipped (matcher hasn't linked it yet); more
    than one -> ambiguous, skipped (never guessed). Both cases are counted.
    """
    # (normalized_title, release_date) -> episode_ids that carry a confident
    # Spotify link. The link is the Matcher's gate; the title+date is how an
    # ID-less CSV row is re-associated with the linked episode.
    key_to_episodes: dict[tuple[str, str | None], list[int]] = defaultdict(list)
    for row in conn.execute(
        "SELECT e.id, e.normalized_title, e.release_date FROM episodes e"
        " JOIN episode_platform_link l ON l.episode_id = e.id"
        " WHERE l.platform = 'spotify' AND l.needs_review = 0"
    ):
        key = (row["normalized_title"], row["release_date"])
        key_to_episodes[key].append(row["id"])

    rows: list[dict[str, object]] = []
    skipped = 0
    for row_number, record in staged_records(conn, batch.id):
        release_date = (record["releaseDate"] or "").strip() or None
        key = (normalize_title(record["name"]), release_date)
        candidates = key_to_episodes.get(key, [])
        if len(candidates) != 1:
            skipped += 1
            continue
        rows.append(
            {
                "episode_id": candidates[0],
                "plays": parse_int(
                    record["plays"], "plays", batch.file_name, row_number
                ),
                "streams": parse_int(
                    record["streams"], "streams", batch.file_name, row_number
                ),
                "audience_size": parse_int(
                    record["audience_size"], "audience_size",
                    batch.file_name, row_number,
                ),
                "ingestion_batch_id": batch.id,
            }
        )

    written = upsert(conn, "spotify_episode_total", rows, ["episode_id"])
    conn.commit()

    detail = (
        f"{written} episode total(s) written; {skipped} row(s) skipped because "
        "no single confident Spotify episode link matched yet — run the matcher "
        "(pullers/matcher.py) so Spotify episodes are linked, then re-run the "
        "backfill (safe: it upserts, never duplicates)."
    )
    return ParseResult(
        table="spotify_episode_total",
        rows_written=written,
        rows_skipped_unmatched=skipped,
        detail=detail,
    )
