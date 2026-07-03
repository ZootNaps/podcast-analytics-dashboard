"""End-to-end browser test for the Match-Review queue (T5.3).

Env-gated (SKIPPED by default) because it starts a real Next dev server and
drives Chromium — heavy for the normal suite. Run it explicitly:

    E2E_TESTS=1 uv run pytest tests/test_review_e2e.py -s

It builds an isolated fixture database (tests/e2e/seed_review_fixture.mjs) with
TWO ambiguous Spotify links parked in the review queue, points the read-only app
at it via PODCAST_DB_PATH, starts `next dev` on a free port, then resolves both
matches through the browser end-to-end — the path the unit/route tests can't
cover, because it exercises the real server render → POST /api/review/{linkId}
(the app's only write path) → router.refresh() re-read → the resolved item
leaving the queue:
  1. loads /review, asserts both ambiguous cards render ("2 waiting");
  2. CONFIRMS the first card, asserts the queue drops to "1 waiting";
  3. REJECTS the remaining card, asserts the all-clear state renders.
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
    not E2E, reason="set E2E_TESTS=1 to run the Match-Review browser E2E"
)

REPO = Path(__file__).resolve().parents[1]
SCREENSHOT_DIR = Path(
    os.environ.get("E2E_SCREENSHOT_DIR", tempfile.mkdtemp(prefix="review-e2e-shots-"))
)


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
    tmp = Path(tempfile.mkdtemp(prefix="review-e2e-db-"))
    db_path = tmp / "fixture.sqlite"
    subprocess.run(
        ["node", "tests/e2e/seed_review_fixture.mjs", str(db_path)],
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


def test_review_resolve_end_to_end(server: str):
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

        page = browser.new_page(viewport={"width": 1440, "height": 1100})
        # First dev compile can be slow.
        page.goto(
            f"{server}/review", wait_until="domcontentloaded", timeout=90_000
        )

        # 1. Both ambiguous cards render; the header counts them.
        page.wait_for_selector("text=Match review", timeout=45_000)
        page.wait_for_selector("text=2 waiting", timeout=30_000)
        confirm_buttons = page.locator("button", has_text="Confirm match")
        confirm_buttons.first.wait_for(state="visible", timeout=15_000)
        assert confirm_buttons.count() == 2
        page.screenshot(
            path=str(SCREENSHOT_DIR / "review-two-waiting.png"), full_page=True
        )

        # 2. Confirm the first card → the write commits, the link leaves the queue,
        #    the server re-renders (router.refresh) and the count drops to one.
        confirm_buttons.first.click()
        page.wait_for_selector("text=1 waiting", timeout=30_000)
        # Exactly one card remains, so exactly one Confirm button remains.
        page.wait_for_function(
            "document.querySelectorAll('button').length > 0 && "
            "Array.from(document.querySelectorAll('button'))"
            ".filter(b => b.textContent.includes('Confirm match')).length === 1",
            timeout=15_000,
        )
        page.screenshot(
            path=str(SCREENSHOT_DIR / "review-one-waiting.png"), full_page=True
        )

        # 3. Reject the remaining card → the queue empties to the all-clear state.
        page.locator("button", has_text="Reject").first.click()
        page.wait_for_selector("text=No matches waiting for review", timeout=30_000)
        assert page.locator("text=All clear").first.is_visible()
        page.screenshot(
            path=str(SCREENSHOT_DIR / "review-all-clear.png"), full_page=True
        )

        browser.close()

    print(f"\nE2E screenshots written to: {SCREENSHOT_DIR}")
