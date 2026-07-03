"""Suite-wide safety net: keep pytest from writing into the repo's real logs/.

Several puller entrypoints (the orchestrator, the per-source pullers, the
staging/parse stages) build a JSONL run log in ``logs/`` whenever they are
called without an explicit ``log_dir``. A test that exercises one of those
entrypoints therefore sprays a real ``<name>-<timestamp>.jsonl`` file into the
repo — over time that accumulated into hundreds of stray files (mostly
``sync-*.jsonl`` from the orchestrator tests).

This autouse fixture rebinds every module-level ``DEFAULT_LOG_DIR`` constant to
a per-test ``tmp_path`` for the duration of each test, then lets pytest's
``monkeypatch`` restore the originals afterward. Production behaviour is
UNCHANGED: nothing here runs outside pytest, so real sync/backfill runs still
default to ``logs/`` exactly as before. The redirect is proven end-to-end in
``tests/test_log_hygiene.py``.

Each listed module reads its ``DEFAULT_LOG_DIR`` global at call time (inside the
function that constructs the log path), so replacing the attribute is enough —
no call site captured the old value at import.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import pullers.common as common
import pullers.matcher as matcher
import pullers.parsers as parsers
import pullers.staging as staging

# Every module defining `DEFAULT_LOG_DIR = REPO_ROOT / "logs"` as its fallback
# when no explicit log_dir is passed. Add new puller log-dir owners here.
_LOG_DIR_MODULES = (common, matcher, parsers, staging)


@pytest.fixture(autouse=True)
def _redirect_default_log_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Point every default JSONL log directory at a throwaway tmp dir."""
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    for module in _LOG_DIR_MODULES:
        monkeypatch.setattr(module, "DEFAULT_LOG_DIR", log_dir)
    return log_dir
