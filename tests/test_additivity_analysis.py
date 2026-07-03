"""T3.5 tests for scripts/additivity_analysis.py — the read-only additivity evidence.

Two synthetic worlds anchor the behavioural tests:

* "independence"  — Spotify plays are frequently BIGGER than Megaphone downloads
  (many subset violations, ratio > 1, the two daily series move on unrelated
  cycles). This is what two separate audiences look like.
* "inclusion"     — downloads = starts + non-negative noise, so downloads are
  ALWAYS >= starts (zero subset violations, ratio < 1, the series move together).
  This is what it would look like if Megaphone already contained Spotify.

The tests assert the evidence metrics move the right way between those worlds —
never that the script reaches a verdict (it must not).

HARD RULE (project convention): every test uses its own temp database (tmp_path)
— NEVER the shared data/db/podcast.sqlite.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts.additivity_analysis import (
    build_evidence,
    connect_readonly,
    detect_overlap_window,
    main,
    median,
    pearson,
    percentile,
    read_passthrough_evidence,
    run_co_movement,
    run_magnitude_ratio,
    run_subset_test,
    scan_streams_evidence,
    summary_stats,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


# ── Fixtures & seeding helpers ───────────────────────────────────────────────


@pytest.fixture()
def migrated_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "additivity.sqlite"
    subprocess.run(
        ["node", "scripts/db-migrate.mjs", f"--db={db_path}"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return db_path


def _base(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO shows (id, title) VALUES (1, 'The ONE Thing')")
    conn.execute(
        "INSERT INTO ingestion_batches (id, source, method, started_at)"
        " VALUES (1, 'csv_backfill', 'csv_backfill', '2026-07-02T00:00:00Z')"
    )


def _episode(conn: sqlite3.Connection, ep_id: int, release_date: str) -> None:
    conn.execute(
        "INSERT INTO episodes (id, show_id, title, normalized_title, release_date)"
        " VALUES (?, 1, ?, ?, ?)",
        (ep_id, f"Episode {ep_id}", f"episode {ep_id}", release_date),
    )


def _dates(start: str, n_days: int) -> list[str]:
    d0 = date.fromisoformat(start)
    return [(d0 + timedelta(days=i)).isoformat() for i in range(n_days)]


def _insert_day(
    conn: sqlite3.Connection,
    ep_id: int,
    metric_date: str,
    downloads: int,
    starts: int | None,
) -> None:
    conn.execute(
        "INSERT INTO megaphone_episode_daily"
        " (episode_id, metric_date, downloads, ingestion_batch_id)"
        " VALUES (?, ?, ?, 1)",
        (ep_id, metric_date, downloads),
    )
    conn.execute(
        "INSERT INTO spotify_episode_daily"
        " (episode_id, metric_date, streams, starts, completions, listeners,"
        " ingestion_batch_id) VALUES (?, ?, ?, ?, ?, ?, 1)",
        (ep_id, metric_date, (starts or 0) * 2, starts, None, None),
    )


def _seed_scenario(
    conn: sqlite3.Connection,
    *,
    mode: str,
    n_episodes: int = 4,
    n_days: int = 20,
    start: str = "2024-04-01",
) -> None:
    """Populate both daily tables under the 'independence' or 'inclusion' world."""
    _base(conn)
    dates = _dates(start, n_days)
    for ep in range(1, n_episodes + 1):
        rel = (date.fromisoformat(start) - timedelta(days=ep)).isoformat()
        _episode(conn, ep, release_date=rel)
        for i, d in enumerate(dates):
            if mode == "inclusion":
                # downloads = starts + non-negative noise -> downloads always >= starts,
                # and the two series rise/fall together (deltas correlate).
                starts = 100 + (i * 13 + ep) % 40
                downloads = starts + (i * 7) % 15
            elif mode == "independence":
                # starts consistently bigger, on an unrelated cycle from downloads.
                downloads = 10 + (i % 7) + ep
                starts = 50 + (i * 11) % 30
            else:  # pragma: no cover - guard
                raise ValueError(mode)
            _insert_day(conn, ep, d, downloads=downloads, starts=starts)
    conn.commit()


# ── Pure statistics helpers ──────────────────────────────────────────────────


def test_pearson_perfect_and_undefined() -> None:
    assert pearson([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert pearson([1, 2, 3, 4], [8, 6, 4, 2]) == pytest.approx(-1.0)
    assert pearson([5, 5, 5], [1, 2, 3]) is None  # zero variance -> undefined
    assert pearson([1], [1]) is None  # too few points


def test_percentile_and_median() -> None:
    values = [1.0, 2.0, 3.0, 4.0]
    assert percentile(values, 0) == 1.0
    assert percentile(values, 100) == 4.0
    assert percentile(values, 50) == pytest.approx(2.5)
    assert median([3, 1, 2]) == 2
    assert median([4, 1, 2, 3]) == pytest.approx(2.5)
    assert median([None, None]) is None


def test_summary_stats_keys() -> None:
    stats = summary_stats([1.0, 2.0, 3.0])
    assert set(stats) == {"min", "p10", "p25", "median", "mean", "p75", "p90", "max"}
    assert stats["min"] == 1.0
    assert stats["max"] == 3.0
    assert stats["mean"] == pytest.approx(2.0)


# ── Subset test moves the right way between worlds ───────────────────────────


def test_subset_test_independence_shows_violations(migrated_db: Path) -> None:
    conn = sqlite3.connect(migrated_db)
    _seed_scenario(conn, mode="independence")
    conn.close()

    ro = connect_readonly(migrated_db)
    try:
        window = detect_overlap_window(ro, exclude_recent_days=0)
        assert window is not None
        from scripts.additivity_analysis import fetch_paired_rows

        rows = fetch_paired_rows(ro, *window)
    finally:
        ro.close()

    subset = run_subset_test(rows)
    # Every day has starts > downloads in the independence world.
    assert subset["day_level"]["violation_share"] == pytest.approx(1.0)
    assert subset["lifetime_level"]["episode_share"] == pytest.approx(1.0)
    # Gap (downloads - starts) is negative throughout.
    assert subset["day_level"]["diff_downloads_minus_starts"]["max"] < 0


def test_subset_test_inclusion_has_no_violations(migrated_db: Path) -> None:
    conn = sqlite3.connect(migrated_db)
    _seed_scenario(conn, mode="inclusion")
    conn.close()

    ro = connect_readonly(migrated_db)
    try:
        window = detect_overlap_window(ro, exclude_recent_days=0)
        from scripts.additivity_analysis import fetch_paired_rows

        rows = fetch_paired_rows(ro, *window)
    finally:
        ro.close()

    subset = run_subset_test(rows)
    assert subset["day_level"]["violations_starts_gt_downloads"] == 0
    assert subset["day_level"]["violation_share"] == 0.0
    assert subset["lifetime_level"]["episodes_starts_gt_downloads"] == 0
    # Gap is always >= 0 (downloads contain starts + noise).
    assert subset["day_level"]["diff_downloads_minus_starts"]["min"] >= 0


# ── Magnitude ratio & co-movement move the right way ─────────────────────────


def test_ratio_and_comovement_contrast_between_worlds(migrated_db: Path) -> None:
    from scripts.additivity_analysis import fetch_episode_meta, fetch_paired_rows

    def evidence_for(mode: str) -> tuple[dict, dict]:
        conn = sqlite3.connect(migrated_db)
        # Clear any prior seed so the two modes don't co-mingle.
        conn.execute("DELETE FROM megaphone_episode_daily")
        conn.execute("DELETE FROM spotify_episode_daily")
        conn.execute("DELETE FROM episodes")
        conn.execute("DELETE FROM ingestion_batches")
        conn.execute("DELETE FROM shows")
        conn.commit()
        _seed_scenario(conn, mode=mode)
        conn.close()

        ro = connect_readonly(migrated_db)
        try:
            window = detect_overlap_window(ro, exclude_recent_days=0)
            rows = fetch_paired_rows(ro, *window)
            meta = fetch_episode_meta(ro)
        finally:
            ro.close()
        return run_magnitude_ratio(rows), run_co_movement(rows, meta)

    incl_ratio, incl_move = evidence_for("inclusion")
    indep_ratio, indep_move = evidence_for("independence")

    # Ratio (plays / downloads): < 1 when downloads contain plays, > 1 when plays
    # are the larger, independent audience.
    assert incl_ratio["overall_ratio"] < 1.0
    assert indep_ratio["overall_ratio"] > 1.0

    # Day-over-day co-movement is markedly higher when one series contains the other.
    assert incl_move["median_r_deltas"] is not None
    assert indep_move["median_r_deltas"] is not None
    assert incl_move["median_r_deltas"] > indep_move["median_r_deltas"]


def test_co_movement_picks_most_recent_eligible_episodes(migrated_db: Path) -> None:
    from scripts.additivity_analysis import fetch_episode_meta, fetch_paired_rows

    conn = sqlite3.connect(migrated_db)
    _base(conn)
    dates = _dates("2024-04-01", 10)
    # Episode 1: only 3 overlapping days (below the 7-day floor -> excluded).
    _episode(conn, 1, release_date="2024-03-31")
    for d in dates[:3]:
        _insert_day(conn, 1, d, downloads=20, starts=15)
    # Episodes 2 & 3: 10 days each, episode 3 the most recent by release date.
    _episode(conn, 2, release_date="2024-01-01")
    _episode(conn, 3, release_date="2024-02-01")
    for ep in (2, 3):
        for i, d in enumerate(dates):
            _insert_day(conn, ep, d, downloads=20 + i, starts=15 + i)
    conn.commit()
    conn.close()

    ro = connect_readonly(migrated_db)
    try:
        window = detect_overlap_window(ro, exclude_recent_days=0)
        rows = fetch_paired_rows(ro, *window)
        meta = fetch_episode_meta(ro)
    finally:
        ro.close()

    move = run_co_movement(rows, meta, min_days=7, max_episodes=10)
    chosen_ids = [e["episode_id"] for e in move["episodes"]]
    assert chosen_ids == [3, 2]  # episode 1 excluded (too few days), 3 is most recent


# ── Overlap window auto-detection ────────────────────────────────────────────


def test_overlap_window_intersects_and_trims_recent(migrated_db: Path) -> None:
    conn = sqlite3.connect(migrated_db)
    _base(conn)
    _episode(conn, 1, release_date="2024-03-01")
    # Megaphone: 2024-04-01 .. 2024-04-30 ; Spotify: 2024-03-01 .. 2024-04-25.
    for d in _dates("2024-04-01", 30):
        conn.execute(
            "INSERT INTO megaphone_episode_daily"
            " (episode_id, metric_date, downloads, ingestion_batch_id)"
            " VALUES (1, ?, 5, 1)",
            (d,),
        )
    for d in _dates("2024-03-01", 56):  # 03-01 .. 04-25
        conn.execute(
            "INSERT INTO spotify_episode_daily"
            " (episode_id, metric_date, streams, starts, ingestion_batch_id)"
            " VALUES (1, ?, 10, 7, 1)",
            (d,),
        )
    conn.commit()
    conn.close()

    ro = connect_readonly(migrated_db)
    try:
        window = detect_overlap_window(ro, exclude_recent_days=3)
    finally:
        ro.close()

    # start = later first date (04-01); end = earlier last date (04-25) minus 3 days.
    assert window == ("2024-04-01", "2024-04-22")


def test_overlap_window_none_when_a_table_empty(migrated_db: Path) -> None:
    conn = sqlite3.connect(migrated_db)
    _base(conn)
    _episode(conn, 1, release_date="2024-03-01")
    for d in _dates("2024-04-01", 5):
        conn.execute(
            "INSERT INTO megaphone_episode_daily"
            " (episode_id, metric_date, downloads, ingestion_batch_id)"
            " VALUES (1, ?, 5, 1)",
            (d,),
        )
    conn.commit()
    conn.close()

    ro = connect_readonly(migrated_db)
    try:
        assert detect_overlap_window(ro, exclude_recent_days=3) is None
    finally:
        ro.close()


# ── Insufficient-data exit path ──────────────────────────────────────────────


def test_insufficient_overlap_returns_none(migrated_db: Path) -> None:
    conn = sqlite3.connect(migrated_db)
    _base(conn)
    _episode(conn, 1, release_date="2024-03-01")
    # Only 5 paired episode-days — far below the 30 floor.
    for d in _dates("2024-04-01", 5):
        _insert_day(conn, 1, d, downloads=20, starts=10)
    conn.commit()
    conn.close()

    ro = connect_readonly(migrated_db)
    try:
        assert build_evidence(ro, exclude_recent_days=0) is None
    finally:
        ro.close()


def test_main_exits_1_on_insufficient_data(migrated_db: Path, capsys) -> None:
    conn = sqlite3.connect(migrated_db)
    _base(conn)
    _episode(conn, 1, release_date="2024-03-01")
    for d in _dates("2024-04-01", 5):
        _insert_day(conn, 1, d, downloads=20, starts=10)
    conn.commit()
    conn.close()

    code = main(["--db", str(migrated_db), "--exclude-recent-days", "0"])
    assert code == 1
    err = capsys.readouterr().err
    assert "Not enough overlapping data" in err
    assert "backfill" in err.lower()


def test_main_missing_database_exits_1(tmp_path: Path, capsys) -> None:
    code = main(["--db", str(tmp_path / "nope.sqlite")])
    assert code == 1
    assert "Database file not found" in capsys.readouterr().err


# ── Full run + JSON evidence file structure ──────────────────────────────────


def test_main_writes_json_evidence_structure(migrated_db: Path, tmp_path: Path) -> None:
    conn = sqlite3.connect(migrated_db)
    _seed_scenario(conn, mode="independence")
    conn.close()

    out = tmp_path / "evidence.json"
    code = main(
        ["--db", str(migrated_db), "--exclude-recent-days", "0", "--json", str(out)]
    )
    assert code == 0
    assert out.exists()

    data = json.loads(out.read_text())
    # Top-level shape.
    assert set(data) >= {
        "generated_at",
        "read_only",
        "overlap_window",
        "subset_test",
        "magnitude_ratio",
        "co_movement",
        "streams_zero_evidence",
        "spotify_passthrough",
    }
    assert data["read_only"] is True
    # Nested shape spot-checks.
    assert data["overlap_window"]["episode_days"] > 0
    assert "violation_share" in data["subset_test"]["day_level"]
    assert "overall_ratio" in data["magnitude_ratio"]
    assert isinstance(data["co_movement"]["episodes"], list)
    # The evidence never contains a verdict word.
    blob = json.dumps(data).lower()
    for banned in ("verdict", "confirmed additive", "recommend"):
        assert banned not in blob


def test_console_output_has_no_verdict_words(migrated_db: Path, capsys) -> None:
    conn = sqlite3.connect(migrated_db)
    _seed_scenario(conn, mode="inclusion")
    conn.close()

    code = main(["--db", str(migrated_db), "--exclude-recent-days", "0"])
    assert code == 0
    out = capsys.readouterr().out.lower()
    assert "additivity evidence" in out
    for banned in ("verdict", "confirmed additive", "recommend "):
        assert banned not in out


# ── Documentary evidence readers ─────────────────────────────────────────────


def test_scan_streams_all_zero(tmp_path: Path) -> None:
    csv_path = tmp_path / "report.csv"
    csv_path.write_text(
        '"EPISODE TITLE","DOWNLOADS","STREAMS","PLAYS"\n'
        '"Ep A","24,965","0","8,018"\n'
        '"Ep B","12,742","0","2,674"\n',
        encoding="utf-8",
    )
    result = scan_streams_evidence(tmp_path)
    assert len(result["files"]) == 1
    entry = result["files"][0]
    assert entry["column"] == "STREAMS"
    assert entry["rows_with_value"] == 2
    assert entry["nonzero_count"] == 0
    assert entry["all_zero"] is True


def test_scan_streams_detects_nonzero(tmp_path: Path) -> None:
    csv_path = tmp_path / "report.csv"
    csv_path.write_text(
        '"EPISODE TITLE","DOWNLOADS","STREAMS"\n'
        '"Ep A","100","5"\n'
        '"Ep B","200","0"\n',
        encoding="utf-8",
    )
    entry = scan_streams_evidence(tmp_path)["files"][0]
    assert entry["nonzero_count"] == 1
    assert entry["max_value"] == 5
    assert entry["all_zero"] is False


def test_scan_streams_real_sample_is_all_zero() -> None:
    # Regression guard on the real documentary evidence: the manual Megaphone
    # export's STREAMS column is entirely zero.
    result = scan_streams_evidence()
    assert result["files"], "expected the real Megaphone sample CSV to be present"
    for entry in result["files"]:
        assert entry["column"] == "STREAMS"
        assert entry["all_zero"] is True


def test_passthrough_reader_synthetic(tmp_path: Path) -> None:
    fixture = tmp_path / "meta.json"
    fixture.write_text(
        json.dumps({"hasPassthroughEnabled": True, "feedUrl": "https://x/feed"}),
        encoding="utf-8",
    )
    result = read_passthrough_evidence(fixture)
    assert result["available"] is True
    assert result["hasPassthroughEnabled"] is True
    assert result["feedUrl"] == "https://x/feed"


def test_passthrough_reader_real_fixture() -> None:
    result = read_passthrough_evidence()
    assert result["available"] is True
    # Documented reality from the connector fixture.
    assert result["hasPassthroughEnabled"] is True


def test_passthrough_reader_missing_file(tmp_path: Path) -> None:
    result = read_passthrough_evidence(tmp_path / "absent.json")
    assert result["available"] is False
