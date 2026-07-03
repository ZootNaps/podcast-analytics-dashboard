"""Megaphone per-episode totals parser (staging -> megaphone_episode_total).

The real Megaphone export ('Custom report ....csv') is one row per episode
with downloads/plays SUMMED over the report window — not a daily series — so
it lands in the aggregate table `megaphone_episode_total` (see migration 002).
Each CSV row carries the episode's exact Megaphone ID; we link it to the
registry through `episode_platform_link` (platform='megaphone', the exact-id
links T1.5 wrote). A row whose ID has no registry link is SKIPPED and counted,
never guessed onto the wrong episode.
"""

from __future__ import annotations

import sqlite3

from pullers.db import upsert

from .common import (
    CsvBatch,
    ParseResult,
    parse_int,
    report_window_from_file_name,
    staged_records,
)


def parse_megaphone(conn: sqlite3.Connection, batch: CsvBatch) -> ParseResult:
    """Parse one staged Megaphone report batch into megaphone_episode_total."""
    period_start, period_end = report_window_from_file_name(batch.file_name)

    # external_id (the Megaphone episode id) -> registry episode_id.
    links = {
        row["external_id"]: row["episode_id"]
        for row in conn.execute(
            "SELECT episode_id, external_id FROM episode_platform_link"
            " WHERE platform = 'megaphone' AND external_id IS NOT NULL"
        )
    }

    rows: list[dict[str, object]] = []
    skipped = 0
    for row_number, record in staged_records(conn, batch.id):
        episode_id = links.get(record["EPISODE ID"])
        if episode_id is None:
            skipped += 1
            continue
        rows.append(
            {
                "episode_id": episode_id,
                "period_start": period_start,
                "period_end": period_end,
                "downloads": parse_int(
                    record["DOWNLOADS"], "DOWNLOADS", batch.file_name, row_number
                ),
                "plays": parse_int(
                    record["PLAYS"], "PLAYS", batch.file_name, row_number
                ),
                "ingestion_batch_id": batch.id,
            }
        )

    written = upsert(conn, "megaphone_episode_total", rows, ["episode_id"])
    conn.commit()

    detail = (
        f"{written} episode total(s) written; {skipped} row(s) skipped because "
        "their Megaphone episode id has no match in the episode registry "
        "(run 'npm run sync' / the Megaphone registry sync so every episode is "
        "linked, then re-run the backfill)."
    )
    return ParseResult(
        table="megaphone_episode_total",
        rows_written=written,
        rows_skipped_unmatched=skipped,
        detail=detail,
    )
