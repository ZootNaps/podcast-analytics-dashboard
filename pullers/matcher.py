"""Episode Matcher (T1.6): links Spotify's ID-less export rows to the registry.

Spotify's per-episode export carries NO episode ID — only a name and a
releaseDate — so this module decides which registry episode (built from
Megaphone by pullers/megaphone_api.py) each row belongs to, using the
confidence ladder from solution.md §Implementation Examples:

  Rung 1: exact normalized-title match + release date within ±1 day
          → auto-match, confidence 0.95
  Rung 2: title similarity ≥ 0.90 among ±1-day candidates, with a unique
          best (second-best at least 0.05 behind) → auto-match at that score
  Rung 3: everything else → needs_review=1 (review queue, excluded from any
          blended metric until a human confirms) — NEVER a silent guess

Safety rules baked in:
- Episodes whose release_date_status != 'known' never auto-match by date
  (epoch-zero artifacts would otherwise grab unrelated rows).
- If two DIFFERENT export rows claim the SAME episode, the claim is demoted
  to the review queue — a mis-join must never win by accident.
- Manual decisions (confirm_match / reject_match, match_method='manual')
  are permanent: re-running the matcher never overwrites them.

What a run writes (schema: lib/db/migrations/001_init.sql):
- episode_platform_link rows: platform='spotify', external_id=NULL,
  match_method='fuzzy_title_date' (or 'manual' after review),
  match_confidence, needs_review, matched_at.
- episodes.spotify_matched: recomputed from the link table — 1 only when a
  non-review, non-rejected Spotify link exists.

Input rows come from raw_import_staging (staged by scripts/backfill.py):
only the LATEST batch per spotify/ file is consumed, and only rows shaped
like the per-episode export (they have 'name' and 'releaseDate' keys) —
show-level daily rows and other platforms' files are ignored.

Run manually:  uv run python -m pullers.matcher  [--log-dir logs/]
Every run appends a JSONL log (run_start, one entry per unique row,
run_summary) so a crash mid-run still leaves a full record.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

from pullers import db
from pullers.normalize import normalize_title

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOG_DIR = REPO_ROOT / "logs"

# Rung 1: exact normalized title + date within ±1d earns this confidence.
EXACT_CONFIDENCE = 0.95
# Rung 2: fuzzy candidates must score at least this to auto-match…
SIMILARITY_THRESHOLD = 0.90
# …and beat the runner-up by at least this margin (else: ambiguous → review).
UNIQUE_BEST_MARGIN = 0.05
# Release dates may disagree by one day across platforms (time zones).
DATE_WINDOW = timedelta(days=1)
# Float-comparison slack so 0.96 - 0.91 == 0.05 counts as "at the margin".
_EPSILON = 1e-9


# ── Data types ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Episode:
    """One registry episode, as the matcher needs it (a slice of `episodes`)."""

    id: int
    title: str
    normalized_title: str
    release_date: date | None
    release_date_status: str  # known | unknown_artifact

    def is_date_reliable(self) -> bool:
        """Only 'known' dates take part in date-window matching (F3 AC-5)."""
        return self.release_date_status == "known" and self.release_date is not None


@dataclass
class MatchResult:
    """Outcome of the confidence ladder for one export row.

    When needs_review is True, `episode` (if set) is the best PROPOSAL for
    the review UI — not a decision. `candidates` lists every episode id that
    was in contention; the runner uses it to respect manual decisions.
    """

    episode: Episode | None
    method: str = "fuzzy_title_date"
    confidence: float = 0.0
    needs_review: bool = False
    candidates: list[int] = field(default_factory=list)


@dataclass
class MatchReport:
    """Plain-language numbers for the CLI summary and the JSONL log."""

    staged_rows: int = 0  # per-episode Spotify rows consumed (latest batches)
    unique_rows: int = 0  # after collapsing identical duplicates
    duplicate_rows: int = 0  # staged_rows - unique_rows
    auto_matched: int = 0  # links written with needs_review=0
    needs_review: int = 0  # review links written + rows with no candidate
    unlinked: int = 0  # review rows with no candidate (no link row possible)
    skipped_manual: int = 0  # rows whose target already has a manual decision

    @property
    def auto_match_rate(self) -> float:
        """Share of unique rows that auto-matched (0.0 when nothing to match)."""
        return self.auto_matched / self.unique_rows if self.unique_rows else 0.0


# ── Small pure helpers (unit-tested directly) ────────────────────────────────


def parse_release_date(value: str | None) -> date | None:
    """A date from an export cell: ISO (2026-06-29) or US M/D/YYYY (1/2/2017).

    Anything else returns None — the row then goes to the review queue rather
    than auto-matching on a misread date.
    """
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    try:
        return datetime.strptime(text, "%m/%d/%Y").date()
    except ValueError:
        return None


def title_similarity(a: str, b: str) -> float:
    """Similarity of two ALREADY-NORMALIZED titles, 0.0–1.0 (difflib ratio)."""
    if a == b:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def is_unique_best(
    scored: list[tuple[Episode, float]], margin: float = UNIQUE_BEST_MARGIN
) -> bool:
    """True when the top score beats every other score by at least `margin`."""
    if not scored:
        return False
    if len(scored) == 1:
        return True
    ranked = sorted((score for _, score in scored), reverse=True)
    return ranked[0] - ranked[1] >= margin - _EPSILON


def _window_key(episode: Episode, row_date: date) -> tuple[int, int]:
    """Deterministic candidate order: closest date first, then lowest id."""
    assert episode.release_date is not None
    return (abs((episode.release_date - row_date).days), episode.id)


def match_spotify_row(
    name: str, release_date: date | None, episodes: list[Episode]
) -> MatchResult:
    """Run one export row through the confidence ladder (pure, no DB)."""
    nt = normalize_title(name)

    if release_date is None:
        # No usable date → the ladder cannot anchor; a human decides.
        return MatchResult(episode=None, needs_review=True)

    in_window = [
        e
        for e in episodes
        if e.is_date_reliable()
        and abs(e.release_date - release_date) <= DATE_WINDOW  # type: ignore[operator]
    ]

    # Rung 1: exact normalized title within the date window.
    exact = [e for e in in_window if e.normalized_title == nt]
    if len(exact) == 1:
        return MatchResult(
            episode=exact[0],
            confidence=EXACT_CONFIDENCE,
            candidates=[exact[0].id],
        )
    if len(exact) > 1:
        # Two same-titled episodes a day apart (rerun edge) — never guess.
        proposed = sorted(exact, key=lambda e: _window_key(e, release_date))[0]
        return MatchResult(
            episode=proposed,
            confidence=EXACT_CONFIDENCE,
            needs_review=True,
            candidates=[e.id for e in exact],
        )

    # Rung 2: fuzzy similarity among date-window candidates.
    scored = [(e, title_similarity(nt, e.normalized_title)) for e in in_window]
    if scored:
        best_episode, best_score = max(
            scored, key=lambda pair: (pair[1], -pair[0].id)
        )
        near_best = [e.id for e, s in scored if best_score - s < UNIQUE_BEST_MARGIN]
        if best_score >= SIMILARITY_THRESHOLD and is_unique_best(scored):
            return MatchResult(
                episode=best_episode,
                confidence=best_score,
                candidates=[best_episode.id],
            )
        # Rung 3 with a proposal: best guess goes to the review queue.
        return MatchResult(
            episode=best_episode,
            confidence=best_score,
            needs_review=True,
            candidates=near_best,
        )

    # Rung 3 with no candidate at all (nothing released within ±1 day).
    return MatchResult(episode=None, needs_review=True)


# ── Database plumbing ────────────────────────────────────────────────────────


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def load_registry(conn: sqlite3.Connection) -> list[Episode]:
    rows = conn.execute(
        "SELECT id, title, normalized_title, release_date, release_date_status"
        " FROM episodes"
    ).fetchall()
    return [
        Episode(
            id=row[0],
            title=row[1],
            normalized_title=row[2],
            release_date=date.fromisoformat(row[3]) if row[3] else None,
            release_date_status=row[4],
        )
        for row in rows
    ]


@dataclass(frozen=True)
class StagedRow:
    """One consumable per-episode Spotify row, with its provenance."""

    source_file: str
    row_number: int
    name: str
    release_date_raw: str
    release_date: date | None


def load_staged_spotify_rows(conn: sqlite3.Connection) -> list[StagedRow]:
    """Per-episode Spotify rows from the LATEST staged batch of each file.

    A re-exported file is staged as a new batch (pullers/staging.py); the
    newest batch supersedes older ones. Rows are per-episode only when they
    carry 'name' and 'releaseDate' keys — the show-level daily export
    (Date/Plays/Audience) and other platforms' files are not the matcher's
    input and are skipped.
    """
    rows = conn.execute(
        "SELECT s.source_file, s.row_number, s.raw_json"
        " FROM raw_import_staging s"
        " JOIN (SELECT source_file, MAX(batch_id) AS batch_id"
        "         FROM raw_import_staging"
        "        WHERE source_file LIKE 'spotify/%'"
        "        GROUP BY source_file) latest"
        "   ON s.source_file = latest.source_file"
        "  AND s.batch_id = latest.batch_id"
        " ORDER BY s.source_file, s.row_number"
    ).fetchall()

    staged: list[StagedRow] = []
    for source_file, row_number, raw_json in rows:
        record = json.loads(raw_json)
        if "name" not in record or "releaseDate" not in record:
            continue  # show-level daily row, not a per-episode row
        raw_date = record["releaseDate"]
        staged.append(
            StagedRow(
                source_file=source_file,
                row_number=row_number,
                name=record["name"],
                release_date_raw=raw_date,
                release_date=parse_release_date(raw_date),
            )
        )
    return staged


def _manual_spotify_episode_ids(conn: sqlite3.Connection) -> set[int]:
    return {
        row[0]
        for row in conn.execute(
            "SELECT episode_id FROM episode_platform_link"
            " WHERE platform = 'spotify' AND match_method = 'manual'"
        )
    }


def _refresh_spotify_matched(conn: sqlite3.Connection) -> None:
    """Recompute episodes.spotify_matched from the link table.

    An episode counts as matched only when its Spotify link is decided
    (needs_review=0) and not a rejection (rejections keep confidence 0.0),
    so review-queue and rejected rows are excluded from every blend.
    """
    conn.execute(
        "UPDATE episodes SET spotify_matched = CASE WHEN id IN ("
        "  SELECT episode_id FROM episode_platform_link"
        "  WHERE platform = 'spotify' AND needs_review = 0"
        "    AND match_confidence > 0"
        ") THEN 1 ELSE 0 END"
    )


def _upsert_spotify_link(
    conn: sqlite3.Connection,
    episode_id: int,
    confidence: float,
    needs_review: bool,
    matched_at: str,
) -> None:
    conn.execute(
        "INSERT INTO episode_platform_link"
        " (episode_id, platform, external_id, match_method, match_confidence,"
        "  needs_review, matched_at)"
        " VALUES (?, 'spotify', NULL, 'fuzzy_title_date', ?, ?, ?)"
        " ON CONFLICT(episode_id, platform) DO UPDATE SET"
        "  external_id = excluded.external_id,"
        "  match_method = excluded.match_method,"
        "  match_confidence = excluded.match_confidence,"
        "  needs_review = excluded.needs_review,"
        "  matched_at = excluded.matched_at",
        (episode_id, confidence, 1 if needs_review else 0, matched_at),
    )


# ── The run ──────────────────────────────────────────────────────────────────


def _append_log(log_path: Path | None, entry: dict) -> None:
    """One JSON object per line, flushed immediately (crash-safe)."""
    if log_path is None:
        return
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()


def run_matcher(
    conn: sqlite3.Connection, log_path: Path | None = None
) -> MatchReport:
    """Match every staged Spotify per-episode row against the registry.

    Idempotent: identical inputs produce identical links on every run, and
    manual review decisions are never overwritten. Commits on success,
    rolls back on failure.
    """
    _append_log(
        log_path,
        {
            "type": "run_start",
            "timestamp": _now_iso(),
            "script": "pullers/matcher.py",
            "exact_confidence": EXACT_CONFIDENCE,
            "similarity_threshold": SIMILARITY_THRESHOLD,
            "unique_best_margin": UNIQUE_BEST_MARGIN,
        },
    )

    episodes = load_registry(conn)
    if not episodes:
        raise ValueError(
            "The episode registry is empty, so there is nothing to match "
            "Spotify rows against. Build the registry first by running: "
            "uv run python -m pullers.megaphone_api"
        )

    staged = load_staged_spotify_rows(conn)
    if not staged:
        raise ValueError(
            "No Spotify per-episode rows are staged in raw_import_staging. "
            "Stage the export files first by running the backfill: "
            "npm run backfill"
        )

    report = MatchReport(staged_rows=len(staged))

    # Collapse duplicate rows: the real export repeats some episodes with the
    # same title and date — they are one identity claim, not two.
    unique: dict[tuple[str, object], StagedRow] = {}
    for row in staged:
        key = (normalize_title(row.name), row.release_date or row.release_date_raw)
        unique.setdefault(key, row)
    report.unique_rows = len(unique)
    report.duplicate_rows = report.staged_rows - report.unique_rows

    manual_ids = _manual_spotify_episode_ids(conn)
    matched_at = _now_iso()

    # First pass: run the ladder; group claims per episode so two different
    # rows claiming the same episode can be demoted to review.
    claims: dict[int, list[tuple[StagedRow, MatchResult]]] = {}
    unlinked: list[StagedRow] = []
    skipped: list[tuple[StagedRow, MatchResult]] = []
    for row in unique.values():
        result = match_spotify_row(row.name, row.release_date, episodes)
        if any(candidate in manual_ids for candidate in result.candidates):
            skipped.append((row, result))  # a human already decided here
            continue
        if result.episode is None:
            unlinked.append(row)
            continue
        claims.setdefault(result.episode.id, []).append((row, result))

    try:
        for episode_id, claimants in sorted(claims.items()):
            best_row, best = max(claimants, key=lambda pair: pair[1].confidence)
            conflicted = len(claimants) > 1
            needs_review = best.needs_review or conflicted
            _upsert_spotify_link(
                conn, episode_id, best.confidence, needs_review, matched_at
            )
            if needs_review:
                report.needs_review += 1
            else:
                report.auto_matched += 1
            _append_log(
                log_path,
                {
                    "type": "match",
                    "timestamp": _now_iso(),
                    "outcome": "needs_review" if needs_review else "auto_match",
                    "conflicting_rows": len(claimants) if conflicted else None,
                    "episode_id": episode_id,
                    "confidence": round(best.confidence, 4),
                    "row": {
                        "name": best_row.name,
                        "releaseDate": best_row.release_date_raw,
                        "source_file": best_row.source_file,
                        "row_number": best_row.row_number,
                    },
                },
            )

        for row in unlinked:
            report.needs_review += 1
            report.unlinked += 1
            _append_log(
                log_path,
                {
                    "type": "match",
                    "timestamp": _now_iso(),
                    "outcome": "unlinked_review",
                    "episode_id": None,
                    "row": {
                        "name": row.name,
                        "releaseDate": row.release_date_raw,
                        "source_file": row.source_file,
                        "row_number": row.row_number,
                    },
                },
            )

        for row, result in skipped:
            report.skipped_manual += 1
            _append_log(
                log_path,
                {
                    "type": "match",
                    "timestamp": _now_iso(),
                    "outcome": "skipped_manual_decision",
                    "episode_id": result.episode.id if result.episode else None,
                    "row": {"name": row.name, "releaseDate": row.release_date_raw},
                },
            )

        _refresh_spotify_matched(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    _append_log(
        log_path,
        {
            "type": "run_summary",
            "timestamp": _now_iso(),
            "staged_rows": report.staged_rows,
            "unique_rows": report.unique_rows,
            "duplicate_rows": report.duplicate_rows,
            "auto_matched": report.auto_matched,
            "needs_review": report.needs_review,
            "unlinked": report.unlinked,
            "skipped_manual": report.skipped_manual,
            "auto_match_rate": round(report.auto_match_rate, 4),
        },
    )
    return report


# ── Manual review actions (the review UI calls these) ────────────────────────


def _load_spotify_link(conn: sqlite3.Connection, link_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT rowid AS link_id, episode_id, platform, match_method"
        " FROM episode_platform_link WHERE rowid = ?",
        (link_id,),
    ).fetchone()
    if row is None:
        raise ValueError(
            f"No episode-platform link with id {link_id} exists. It may have "
            "been removed by a re-run — reload the review queue and try again."
        )
    if row[2] != "spotify":
        raise ValueError(
            f"Link {link_id} belongs to platform '{row[2]}', not Spotify. "
            "Only Spotify links go through manual review; other platforms "
            "are matched by exact IDs."
        )
    return row


def confirm_match(
    conn: sqlite3.Connection, link_id: int, episode_id: int | None = None
) -> None:
    """Confirm a review-queue link (optionally onto a different episode).

    Sets match_method='manual' with confidence 1.0 — a human decision is
    authoritative and survives every future matcher run.
    """
    link = _load_spotify_link(conn, link_id)
    target = episode_id if episode_id is not None else link[1]

    if target != link[1]:
        exists = conn.execute(
            "SELECT 1 FROM episodes WHERE id = ?", (target,)
        ).fetchone()
        if exists is None:
            raise ValueError(
                f"Cannot confirm link {link_id} onto episode {target}: no such "
                "episode in the registry. Pick an episode id from the episodes "
                "table."
            )
        taken = conn.execute(
            "SELECT rowid FROM episode_platform_link"
            " WHERE platform = 'spotify' AND episode_id = ? AND rowid != ?",
            (target, link_id),
        ).fetchone()
        if taken is not None:
            raise ValueError(
                f"Episode {target} already has a Spotify link (link id "
                f"{taken[0]}). One episode can hold only one Spotify identity — "
                "reject or re-point the existing link first."
            )

    conn.execute(
        "UPDATE episode_platform_link SET episode_id = ?, match_method = 'manual',"
        " match_confidence = 1.0, needs_review = 0, matched_at = ?"
        " WHERE rowid = ?",
        (target, _now_iso(), link_id),
    )
    _refresh_spotify_matched(conn)
    conn.commit()


def reject_match(conn: sqlite3.Connection, link_id: int) -> None:
    """Reject a proposed link: it was a wrong guess and must never auto-match.

    The link row is kept (match_method='manual', confidence 0.0) as the
    record of the decision; the episode stays excluded from Spotify blends.
    """
    _load_spotify_link(conn, link_id)
    conn.execute(
        "UPDATE episode_platform_link SET match_method = 'manual',"
        " match_confidence = 0.0, needs_review = 0, matched_at = ?"
        " WHERE rowid = ?",
        (_now_iso(), link_id),
    )
    _refresh_spotify_matched(conn)
    conn.commit()


# ── CLI: uv run python -m pullers.matcher ────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Match staged Spotify per-episode rows against the episode "
            "registry (confidence ladder + review queue)."
        )
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=DEFAULT_LOG_DIR,
        help="Folder for the JSONL run log (default: logs/)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Database file (default: data/db/podcast.sqlite or $PODCAST_DB_PATH)",
    )
    args = parser.parse_args(argv)

    args.log_dir.mkdir(parents=True, exist_ok=True)
    started = datetime.now(UTC)
    log_path = args.log_dir / f"matcher-{started.strftime('%Y%m%dT%H%M%S%fZ')}.jsonl"

    print("Episode matcher: staged Spotify rows -> episode registry")
    try:
        conn = db.connect(args.db)
    except FileNotFoundError as error:
        sys.stderr.write(f"Cannot start: {error}\n")
        return 1

    try:
        report = run_matcher(conn, log_path=log_path)
    except ValueError as error:
        sys.stderr.write(f"Matcher did not run: {error}\n")
        return 1
    finally:
        conn.close()

    rate = report.auto_match_rate * 100
    print(
        f"Consumed {report.staged_rows} staged Spotify rows "
        f"({report.unique_rows} unique, {report.duplicate_rows} duplicates "
        "collapsed).\n"
        f"Auto-matched {report.auto_matched} of {report.unique_rows} unique rows "
        f"— {rate:.1f}% auto-match rate.\n"
        f"Review queue: {report.needs_review} row(s) "
        f"({report.unlinked} with no candidate episode); "
        f"{report.skipped_manual} row(s) already decided manually.\n"
        f"Log: {log_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
