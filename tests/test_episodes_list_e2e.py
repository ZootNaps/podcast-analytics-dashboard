"""End-to-end browser test for the Episodes list page (T5.3).

Env-gated (SKIPPED by default) because it starts a real Next dev server and
drives Chromium — heavy for the normal suite. Run it explicitly:

    E2E_TESTS=1 uv run pytest tests/test_episodes_list_e2e.py -s

Reuses the Overview fixture seed (tests/e2e/seed_overview_fixture.mjs) — it
already seeds a roster of episodes with links and totals, which is exactly what
the /episodes list renders. Points the read-only app at it via PODCAST_DB_PATH,
starts `next dev` on a free port, then covers the roster's two core behaviors
against a REAL running server:
  1. loads /episodes, asserts the roster renders with episode rows;
  2. types in the search box, asserts client-side filtering hides non-matches;
  3. clicks a row link, asserts it navigates to that episode's analytics page
     (the CMO's 2-click path: overview → roster → episode).
screenshotting each step. Set E2E_SCREENSHOT_DIR to choose where PNGs land
(default: a temp dir; the paths are printed).

Requires Chromium for Playwright: `uv run playwright install chromium`.
"""

from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

E2E = os.environ.get("E2E_TESTS") == "1"
pytestmark = pytest.mark.skipif(
    not E2E, reason="set E2E_TESTS=1 to run the Episodes-list browser E2E"
)

REPO = Path(__file__).resolve().parents[1]
SCREENSHOT_DIR = Path(
    os.environ.get("E2E_SCREENSHOT_DIR", tempfile.mkdtemp(prefix="epslist-e2e-shots-"))
)

# Titles seeded by seed_overview_fixture.mjs (episode ids 300 and 10).
SUBJECT_TITLE = "The Power of Saying No"
OTHER_TITLE = "The Long Backbone"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_http(url: str, timeout: float, log_path: Path) -> None:
    deadline = time.time() + timeout
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, OSError) as exc:  # noqa: PERF203
            last_err = exc
        time.sleep(1.0)
    tail = log_path.read_text()[-2000:] if log_path.exists() else "(no server log)"
    raise AssertionError(
        f"server never became ready at {url}: {last_err}\n"
        f"--- server log tail ---\n{tail}"
    )


@pytest.fixture(scope="module")
def server():
    tmp = Path(tempfile.mkdtemp(prefix="episodes-list-e2e-db-"))
    db_path = tmp / "fixture.sqlite"
    subprocess.run(
        ["node", "tests/e2e/seed_overview_fixture.mjs", str(db_path)],
        cwd=REPO,
        check=True,
    )

    port = _free_port()
    log_path = SCREENSHOT_DIR / "next-dev.log"
    SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PODCAST_DB_PATH": str(db_path), "PORT": str(port)}
    with open(log_path, "w") as log:
        proc = subprocess.Popen(
            ["npx", "next", "dev", "-p", str(port)],
            cwd=REPO,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        base = f"http://localhost:{port}"
        _wait_http(f"{base}/api/health", timeout=120, log_path=log_path)
        yield base
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_episodes_list_end_to_end(server: str):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:  # pragma: no cover
        pytest.skip("playwright not installed")

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # pragma: no cover - browser binary missing
            pytest.skip(
                f"Chromium not available for Playwright ({exc}). "
                "Run: uv run playwright install chromium"
            )

        page = browser.new_page(viewport={"width": 1440, "height": 1200})
        page.goto(
            f"{server}/episodes", wait_until="domcontentloaded", timeout=90_000
        )

        # 1. The roster renders with episode rows (link to the subject episode).
        page.wait_for_selector(f"text={SUBJECT_TITLE}", timeout=45_000)
        subject_link = page.locator("a[href='/episodes/300']").first
        subject_link.wait_for(state="visible", timeout=15_000)
        assert page.locator(f"text={OTHER_TITLE}").first.is_visible()
        page.screenshot(path=str(SCREENSHOT_DIR / "episodes-list.png"), full_page=True)

        # 2. Client-side search filters the roster (no reload, no server round-trip).
        #    Real keystrokes (press_sequentially), so the controlled input's React
        #    onChange fires — a bare fill() can bypass it.
        search = page.get_by_label("Search episodes by title")
        search.click()
        search.press_sequentially("Power", delay=25)
        # The match-count caption proves the filter ran; the non-matching row drops.
        page.wait_for_selector("text=matching", timeout=10_000)
        page.wait_for_selector(f"text={OTHER_TITLE}", state="detached", timeout=10_000)
        assert page.locator(f"text={SUBJECT_TITLE}").first.is_visible()
        page.screenshot(
            path=str(SCREENSHOT_DIR / "episodes-list-filtered.png"), full_page=True
        )

        # 3. Click the row → navigate to that episode's analytics page (2-click path).
        page.locator("a[href='/episodes/300']").first.click()
        page.wait_for_url("**/episodes/300", timeout=30_000)
        page.wait_for_selector("text=Episode Performance Overview", timeout=45_000)
        page.screenshot(
            path=str(SCREENSHOT_DIR / "episodes-list-clickthrough.png"), full_page=True
        )

        browser.close()

    print(f"\nE2E screenshots written to: {SCREENSHOT_DIR}")
