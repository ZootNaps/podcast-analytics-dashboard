"""T1.8 tests for scripts/pipeline.py — the canonical full-rebuild pipeline.

These run FULLY OFFLINE: the Megaphone registry sync is driven by a fake HTTP
transport (no network, no token), and the CSV exports are tiny synthetic files
built in tmp_path whose IDs/GUIDs/titles line up so every parser can link.

They prove the two things T1.8 is responsible for:
  1. the canonical order (migrate -> stage -> registry -> matcher -> parsers)
     actually populates the typed tables end to end, and
  2. running the whole pipeline TWICE leaves every DATA table byte-identical
     while the append-only audit tables (sync_runs, ingestion_batches) grow by
     design (PRD Feature 1 AC-4).

HARD RULE: every test uses its own temp database (tmp_path) — NEVER the shared
data/db/podcast.sqlite.
"""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from pullers.db import connect
from pullers.megaphone_api import ApiResponse, MegaphoneClient
from scripts.pipeline import (
    AUDIT_TABLES,
    DATA_TABLES,
    check_idempotent,
    run_pipeline,
    table_counts,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

# ── Fake Megaphone registry (offline) ────────────────────────────────────────

FAKE_PODCAST = {
    "id": "pod-1",
    "networkId": "net-1",
    "title": "The ONE Thing",
    "itunesIdentifier": "https://podcasts.apple.com/us/podcast/x/id1191482456",
    "spotifyIdentifier": "4uUgC03FdqlFAHkA5KmOlr",
    "feedUrl": "https://feeds.megaphone.fm/TNM2162145979",
}

FAKE_EPISODES = [
    {
        "id": "ep-a",
        "guid": "guid-a",
        "title": "484. The Key to Success",
        "pubdate": "2024-12-23T10:00:00.000Z",
        "episodeNumber": 484,
        "spotifyIdentifier": "spot-a",
    },
    {
        "id": "ep-b",
        "guid": "guid-b",
        "title": "Change Your Relationship with The Gap",
        "pubdate": "2026-06-29T09:30:00.000Z",
        "episodeNumber": 564,
        "spotifyIdentifier": "spot-b",
    },
]


def _fake_client() -> MegaphoneClient:
    def transport(url: str, headers: dict, timeout: float) -> ApiResponse:
        parsed = urlparse(url)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        if parsed.path.endswith("/search/episodes"):
            page = int(params.get("page", "1"))
            per_page = int(params.get("per_page", "500"))
            chunk = FAKE_EPISODES[(page - 1) * per_page : page * per_page]
            return ApiResponse(
                status=200,
                headers={"x-total": str(len(FAKE_EPISODES))},
                body=json.dumps(chunk).encode(),
            )
        if "/podcasts/" in parsed.path:
            body = json.dumps(FAKE_PODCAST).encode()
            return ApiResponse(status=200, headers={}, body=body)
        return ApiResponse(status=404, headers={}, body=b'{"error":"not found"}')

    return MegaphoneClient(token="fake", transport=transport, sleep=lambda _s: None)


def _run(db_path: Path, samples_dir: Path, tmp_path: Path):
    """Run the pipeline once with the offline fake client and a temp log dir."""
    return run_pipeline(
        db_path,
        client=_fake_client(),
        samples_dir=samples_dir,
        log_dir=tmp_path / "logs",
    )


# ── Synthetic exports whose keys line up with FAKE_EPISODES ───────────────────


@pytest.fixture()
def samples_dir(tmp_path: Path) -> Path:
    root = tmp_path / "samples"
    (root / "megaphone").mkdir(parents=True)
    (root / "spotify").mkdir(parents=True)
    (root / "apple").mkdir(parents=True)

    (root / "megaphone" / "Custom report 2024-01-01 - 2026-07-01.csv").write_text(
        '"EPISODE TITLE","PUBLISHED DATE","EPISODE ID","DOWNLOADS","PLAYS"\n'
        '"484. The Key to Success","December 23, 2024","ep-a","24,965","8,018"\n'
        '"Change Your Relationship with The Gap","June 29, 2026",'
        '"ep-b","1,000","500"\n',
        encoding="utf-8",
    )

    # Show-level daily (BOM + M/D/YYYY) — pre- and post-boundary rows.
    (root / "spotify" / "TheONEThing_Performance_all-time.csv").write_text(
        "﻿Date,Plays,Audience\n"
        "1/2/2017,100,50\n"
        "3/31/2024,200,80\n"
        "4/1/2024,300,90\n",
        encoding="utf-8",
    )

    # Per-episode, ID-less — names/dates match FAKE_EPISODES so the matcher links.
    (root / "spotify" / "2015-05-01_to_2026-07-01.csv").write_text(
        '"name","plays","streams","audience_size","releaseDate"\n'
        '"484. The Key to Success","1000","900","800","2024-12-23"\n'
        '"Change Your Relationship with The Gap","172","160","137","2026-06-29"\n',
        encoding="utf-8",
    )

    (root / "apple" / "2026-05-02_2026-06-30_the-one-thing.csv").write_text(
        "Show Name,Episode ID,Episode GUID,Episode Number,Episode Title,Release Date\n"
        '"The ONE Thing",111,"guid-a",484,"484. The Key to Success",2024-12-23\n'
        '"The ONE Thing",222,"guid-b",564,"Change...",2026-06-29\n',
        encoding="utf-8",
    )
    return root


# ── Tests ────────────────────────────────────────────────────────────────────


def test_pipeline_populates_every_typed_table(
    tmp_path: Path, samples_dir: Path
) -> None:
    """The canonical order links registry -> matcher -> parsers end to end."""
    result = _run(tmp_path / "pipe.sqlite", samples_dir, tmp_path)

    assert result.migrated == [
        "001_init.sql",
        "002_backfill_episode_totals.sql",
        "003_stitched_view.sql",
        "004_ingestion_batch_hash.sql",
        "005_spotify_retention_followers_duration.sql",
        "006_seed_additivity_definition.sql",
    ]
    assert result.registry_episodes == 2
    assert result.data_counts["episodes"] == 2
    # megaphone(2) + apple(2) + spotify(2) exact/fuzzy links
    assert result.data_counts["episode_platform_link"] == 6
    assert result.data_counts["megaphone_episode_total"] == 2
    assert result.data_counts["spotify_episode_total"] == 2
    assert result.data_counts["spotify_show_daily"] == 3
    assert result.auto_matched == 2
    assert result.needs_review == 0


def test_pipeline_is_idempotent_on_data_tables(
    tmp_path: Path, samples_dir: Path
) -> None:
    """Second full run: DATA tables identical; audit tables grow by design."""
    ok, first, second = check_idempotent(
        tmp_path / "pipe.sqlite",
        client=_fake_client(),
        samples_dir=samples_dir,
        log_dir=tmp_path / "logs",
    )

    assert ok, (
        "Pipeline is not idempotent — a data table changed on the second run:\n"
        f"run1={first.data_counts}\nrun2={second.data_counts}"
    )
    assert first.data_counts == second.data_counts
    # Registry sync writes one heartbeat + one provenance row per run, so these
    # append-only tables grow by exactly one each on the second run.
    assert second.audit_counts["sync_runs"] == first.audit_counts["sync_runs"] + 1
    assert (
        second.audit_counts["ingestion_batches"]
        == first.audit_counts["ingestion_batches"] + 1
    )
    # No table appears in both the data-contract and the audit set.
    assert set(DATA_TABLES).isdisjoint(AUDIT_TABLES)


def test_second_run_skips_already_staged_files(
    tmp_path: Path, samples_dir: Path
) -> None:
    """Staging de-dupes: run 2 stages nothing new (raw_import_staging stable)."""
    db_path = tmp_path / "pipe.sqlite"
    first = _run(db_path, samples_dir, tmp_path)
    second = _run(db_path, samples_dir, tmp_path)
    assert first.staged_files == 4 and first.already_staged_files == 0
    assert second.staged_files == 0 and second.already_staged_files == 4
    assert (
        first.data_counts["raw_import_staging"]
        == second.data_counts["raw_import_staging"]
    )


def test_table_counts_reads_named_tables(tmp_path: Path, samples_dir: Path) -> None:
    db_path = tmp_path / "pipe.sqlite"
    _run(db_path, samples_dir, tmp_path)
    conn = connect(db_path)
    try:
        counts = table_counts(conn, DATA_TABLES)
    finally:
        conn.close()
    assert counts["episodes"] == 2
    assert set(counts.keys()) == set(DATA_TABLES)
