"""Proves the suite's log-directory redirect (tests/conftest.py) actually works.

The autouse ``_redirect_default_log_dir`` fixture rebinds every module-level
``DEFAULT_LOG_DIR`` to a per-test tmp path so no test can spray a real
``<name>-<timestamp>.jsonl`` file into the repo's ``logs/``. These tests fail
loudly if that guarantee ever regresses.
"""

from __future__ import annotations

from pathlib import Path

import pullers.common as common
import pullers.matcher as matcher
import pullers.parsers as parsers
import pullers.staging as staging

# The real, on-disk logs/ dir — computed from the module's own repo root, which
# the fixture does NOT patch, so this always resolves to the true directory.
_REAL_LOGS_DIR = common.REPO_ROOT / "logs"


def _logs_snapshot() -> set[str]:
    if not _REAL_LOGS_DIR.exists():
        return set()
    return {p.name for p in _REAL_LOGS_DIR.iterdir()}


def test_every_default_log_dir_is_redirected_off_repo(
    _redirect_default_log_dir: Path,
) -> None:
    """Under pytest, no module's default log dir points at the real logs/."""
    tmp_log_dir = _redirect_default_log_dir
    for module in (common, matcher, parsers, staging):
        assert module.DEFAULT_LOG_DIR == tmp_log_dir
        assert module.DEFAULT_LOG_DIR != _REAL_LOGS_DIR
        assert _REAL_LOGS_DIR not in module.DEFAULT_LOG_DIR.parents


def test_default_logger_writes_to_tmp_not_repo_logs(
    _redirect_default_log_dir: Path,
) -> None:
    """The shared puller logging path (common.JsonlLogger with no explicit
    log_dir — exactly what orchestrator.run_sync_all uses) writes into the tmp
    redirect and leaves the real logs/ untouched."""
    before = _logs_snapshot()

    # This is the "puller-ish code path": every puller and the orchestrator
    # construct their run log this way.
    logger = common.JsonlLogger("hygiene-proof")
    logger.log("proof", detail="written under pytest")

    # It landed in the redirected tmp dir…
    assert logger.path.parent == _redirect_default_log_dir
    assert logger.path.exists()
    assert "hygiene-proof" in logger.path.name

    # …and the real logs/ gained nothing.
    assert _logs_snapshot() == before
    assert not list(_REAL_LOGS_DIR.glob("hygiene-proof-*.jsonl"))
