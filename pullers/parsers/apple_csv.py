"""Apple export parser — episode reference/metadata enrichment ONLY.

Apple engagement metrics are OUT of scope (the dashboard mirrors Flightcast,
which ignores them). This parser does two safe, additive things per row whose
Apple 'Episode GUID' matches a registry episode's RSS guid:

  1. records the Apple episode id on the episode + an exact 'guid' link in
     episode_platform_link (so the episode page can deep-link to Apple);
  2. fills a MISSING release date from Apple's — but never overwrites a date
     the registry already knows, and never lets Apple's epoch-zero artifact
     (episode 249's 1969-12-31) become a real 1969 date (F3 AC-5).

Rows with no GUID match are skipped and counted.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from pullers.db import upsert

from .common import (
    CsvBatch,
    ParseResult,
    release_date_from_export,
    staged_records,
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def parse_apple(conn: sqlite3.Connection, batch: CsvBatch) -> ParseResult:
    """Enrich the registry from the Apple export (metadata only)."""
    # RSS guid -> registry episode row (id + current date/status).
    episode_by_guid = {
        row["megaphone_guid"]: row
        for row in conn.execute(
            "SELECT id, megaphone_guid, release_date, release_date_status"
            " FROM episodes WHERE megaphone_guid IS NOT NULL"
        )
    }

    now = _now_iso()
    link_rows: list[dict[str, object]] = []
    written = 0
    skipped = 0
    for _row_number, record in staged_records(conn, batch.id):
        episode = episode_by_guid.get(record["Episode GUID"])
        if episode is None:
            skipped += 1
            continue

        episode_id = episode["id"]
        apple_episode_id = record["Episode ID"]
        new_date, _status = release_date_from_export(record["Release Date"])

        # Fill a missing/unknown date from Apple, but never touch a known one,
        # and never accept Apple's epoch-zero artifact (new_date is None then).
        if episode["release_date_status"] != "known" and new_date is not None:
            conn.execute(
                "UPDATE episodes SET apple_episode_id = ?, release_date = ?,"
                " release_date_status = 'known' WHERE id = ?",
                (apple_episode_id, new_date, episode_id),
            )
        else:
            conn.execute(
                "UPDATE episodes SET apple_episode_id = ? WHERE id = ?",
                (apple_episode_id, episode_id),
            )

        link_rows.append(
            {
                "episode_id": episode_id,
                "platform": "apple",
                "external_id": apple_episode_id,
                "match_method": "guid",
                "match_confidence": 1.0,
                "needs_review": 0,
                "matched_at": now,
            }
        )
        written += 1

    upsert(conn, "episode_platform_link", link_rows, ["episode_id", "platform"])
    conn.commit()

    detail = (
        f"{written} Apple episode(s) matched by GUID and enriched; "
        f"{skipped} export row(s) had no matching registry episode (engagement "
        "metrics are intentionally out of scope)."
    )
    return ParseResult(
        table="episodes",
        rows_written=written,
        rows_skipped_unmatched=skipped,
        detail=detail,
    )
