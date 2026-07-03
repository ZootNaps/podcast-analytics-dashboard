"""End-to-end browser test for the Episode Analytics page (T4.4).

Env-gated (SKIPPED by default) because it starts a real Next server and drives
Chromium — heavy for the normal suite. Run it explicitly:

    E2E_TESTS=1 uv run pytest tests/test_episode_e2e.py -s

It builds an isolated fixture database (tests/e2e/seed_episode_fixture.mjs) with
one rich three-source subject episode (id 300), points the read-only app at it
via PODCAST_DB_PATH, starts `next dev` on a free port, then:
  1. loads /episodes/300, asserts the KPI grid + launch bars + retention curves
     render;
  2. toggles a Daily Trends checkbox (hides the YouTube series);
  3. hovers the retention chart, asserts the dual-platform crosshair tooltip
     appears;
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
    not E2E, reason="set E2E_TESTS=1 to run the Episode Analytics browser E2E"
)

REPO = Path(__file__).resolve().parents[1]
SUBJECT_ID = 300
SCREENSHOT_DIR = Path(
    os.environ.get("E2E_SCREENSHOT_DIR", tempfile.mkdtemp(prefix="episode-e2e-shots-"))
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
    tmp = Path(tempfile.mkdtemp(prefix="episode-e2e-db-"))
    db_path = tmp / "fixture.sqlite"
    subprocess.run(
        ["node", "tests/e2e/seed_episode_fixture.mjs", str(db_path)],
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


def test_episode_end_to_end(server: str):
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

        page = browser.new_page(viewport={"width": 1440, "height": 1600})
        # First dev compile can be slow.
        page.goto(
            f"{server}/episodes/{SUBJECT_ID}",
            wait_until="domcontentloaded",
            timeout=90_000,
        )

        # 1. KPI grid + launch bars + retention curves render.
        page.wait_for_selector("text=Episode Performance Overview", timeout=45_000)
        assert page.locator("text=Total Plays").first.is_visible()
        assert page.locator("text=Launch Performance Timeline").first.is_visible()
        # Launch delta pills prove the cohort benchmark rendered.
        assert page.locator("text=vs T20").first.is_visible()
        # Two retention curves = two polylines inside the retention section.
        retention = page.locator("section", has_text="Episode Retention").first
        retention.wait_for(state="visible", timeout=15_000)
        assert retention.locator("polyline").count() >= 2
        page.screenshot(
            path=str(SCREENSHOT_DIR / "episode-default.png"), full_page=True
        )

        # 2. Toggle the YouTube series off in Daily Trends (checkbox legend).
        yt_checkbox = page.locator("button", has_text="YouTube views").first
        yt_checkbox.wait_for(state="visible", timeout=15_000)
        assert yt_checkbox.get_attribute("aria-pressed") == "true"
        yt_checkbox.click()
        assert yt_checkbox.get_attribute("aria-pressed") == "false"
        page.screenshot(
            path=str(SCREENSHOT_DIR / "episode-daily-toggle.png"), full_page=True
        )

        # 3. Hover the retention chart → the dual-platform crosshair tooltip.
        plot = retention.get_by_test_id("chart-plot")
        plot.wait_for(state="visible", timeout=10_000)
        box = plot.bounding_box()
        assert box is not None
        page.mouse.move(box["x"] + box["width"] * 0.55, box["y"] + box["height"] * 0.5)
        page.wait_for_selector("text=Time:", timeout=10_000)
        page.screenshot(
            path=str(SCREENSHOT_DIR / "episode-retention-hover.png"), full_page=True
        )

        browser.close()

    print(f"\nE2E screenshots written to: {SCREENSHOT_DIR}")
