"""T1.8 tests for pullers/health.py — the plain-language health summary.

Field-level correctness is checked against a seeded temp database; the
plain-language formatter and the freshness thresholds are checked directly on
HealthReport objects (no DB needed) so both branches are easy to exercise.

HARD RULE: every test uses its own temp database (tmp_path) — NEVER the shared
data/db/podcast.sqlite.
"""

import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pullers.health import (
    HealthReport,
    SourceFreshness,
    _freshness,
    connect_readonly,
    format_health,
    gather_health,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def migrated_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "health.sqlite"
    subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return db_path


def _seed(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO shows (id, title) VALUES (1, 'The ONE Thing')")
    for ep_id, matched in [(1, 1), (2, 1), (3, 0)]:
        conn.execute(
            "INSERT INTO episodes (id, show_id, title, normalized_title,"
            " release_date, spotify_matched) VALUES (?, 1, ?, ?, '2024-12-23', ?)",
            (ep_id, f"Ep {ep_id}", f"ep {ep_id}", matched),
        )
    conn.execute(
        "INSERT INTO ingestion_batches (id, source, method, started_at)"
        " VALUES (1, 'csv_backfill', 'csv_backfill', '2026-07-02T00:00:00Z')"
    )
    # Spotify links: two confident auto-matches, one in the review queue.
    for ep_id, needs_review, conf in [(1, 0, 0.95), (2, 0, 0.95), (3, 1, 0.95)]:
        conn.execute(
            "INSERT INTO episode_platform_link (episode_id, platform, external_id,"
            " match_method, match_confidence, needs_review, matched_at)"
            " VALUES (?, 'spotify', NULL, 'fuzzy_title_date', ?, ?,"
            " '2026-07-02T00:00:00Z')",
            (ep_id, conf, needs_review),
        )
    # Show-level plays: two pre-boundary rows + one post-boundary (excluded from
    # the stitched view but counted in the all-time plays total).
    show_daily = [("2017-01-02", 100), ("2024-03-31", 200), ("2024-05-01", 300)]
    for metric_date, plays in show_daily:
        conn.execute(
            "INSERT INTO spotify_show_daily"
            " (show_id, metric_date, plays, ingestion_batch_id)"
            " VALUES (1, ?, ?, 1)",
            (metric_date, plays),
        )
    # Megaphone per-episode totals (no daily rows yet — mirrors real state).
    for ep_id, downloads in [(1, 24965), (2, 1000)]:
        conn.execute(
            "INSERT INTO megaphone_episode_total"
            " (episode_id, downloads, ingestion_batch_id)"
            " VALUES (?, ?, 1)",
            (ep_id, downloads),
        )
    conn.execute(
        "INSERT INTO sync_runs (source, started_at, finished_at, status, rows_written)"
        " VALUES ('megaphone_api', '2026-07-02T00:00:00Z', '2026-07-02T00:05:00Z',"
        " 'success', 574)"
    )
    conn.commit()


def test_gather_health_numbers(migrated_db: Path) -> None:
    conn = sqlite3.connect(migrated_db)
    _seed(conn)
    conn.close()

    ro = connect_readonly(migrated_db)
    try:
        report = gather_health(ro, now=datetime(2026, 7, 2, 10, 0, tzinfo=UTC))
    finally:
        ro.close()

    assert report.show_title == "The ONE Thing"
    assert report.episode_count == 3
    assert report.spotify_auto_matched == 2
    assert report.spotify_needs_review == 1
    assert report.spotify_matched_episodes == 2
    assert report.spotify_auto_match_rate == pytest.approx(2 / 3)
    assert report.spotify_plays_total == 600  # 100 + 200 + 300 (all-time)
    assert report.megaphone_downloads_total == 25965
    assert report.megaphone_daily_rows == 0
    # Stitched view = pre-boundary rows only (post-boundary Spotify excluded).
    assert report.stitched_first_date == "2017-01-02"
    assert report.stitched_last_date == "2024-03-31"
    assert report.stitched_rows == 2
    assert report.boundary_date == "2024-04-01"
    assert len(report.sources) == 1
    assert report.sources[0].source == "megaphone_api"
    assert report.sources[0].freshness == "green"  # 5h old at the fixed 'now'


def test_missing_database_raises_plain_language_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="npm run pipeline"):
        connect_readonly(tmp_path / "nope.sqlite")


def test_empty_database_reports_no_data(migrated_db: Path) -> None:
    ro = connect_readonly(migrated_db)
    try:
        report = gather_health(ro)
    finally:
        ro.close()
    text = format_health(report)
    assert report.episode_count == 0
    assert "No episodes in the registry yet" in text
    assert "npm run pipeline" in text


class TestFreshness:
    def test_thresholds(self) -> None:
        assert _freshness(1, "success") == "green"
        assert _freshness(47.9, "success") == "green"
        assert _freshness(60, "success") == "amber"
        assert _freshness(80, "success") == "red"
        assert _freshness(1, "failed") == "red"  # a failed run is always red
        assert _freshness(None, "success") == "unknown"


class TestFormatting:
    def _report(self, auto: int, review: int) -> HealthReport:
        return HealthReport(
            generated_at="2026-07-02T10:00:00Z",
            show_title="The ONE Thing",
            episode_count=574,
            spotify_auto_matched=auto,
            spotify_needs_review=review,
            spotify_matched_episodes=auto,
            spotify_plays_total=123456,
            megaphone_downloads_total=1234567,
            megaphone_daily_rows=0,
            stitched_first_date="2017-01-02",
            stitched_last_date="2024-03-31",
            stitched_rows=2646,
            boundary_date="2024-04-01",
            sources=[
                SourceFreshness(
                    source="megaphone_api",
                    started_at="2026-07-02T00:00:00Z",
                    finished_at="2026-07-02T00:05:00Z",
                    status="success",
                    age_hours=5.0,
                    freshness="green",
                )
            ],
        )

    def test_pass_when_rate_at_or_above_kpi(self) -> None:
        text = format_health(self._report(auto=572, review=1))
        assert "99.8% auto-match rate" in text
        assert "PASS" in text
        assert "123,456 plays" in text
        assert "1,234,567 downloads" in text
        assert "2017-01-02  ->  2024-03-31" in text
        assert "Migration boundary: 2024-04-01" in text
        # The daily-export caveat must be shown while megaphone_daily_rows == 0.
        assert "megaphone_episode_daily has 0 rows" in text

    def test_below_target_when_rate_under_kpi(self) -> None:
        text = format_health(self._report(auto=8, review=2))
        assert "BELOW TARGET" in text
