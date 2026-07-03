"""Guided browser-login capture for Spotify for Creators + the Megaphone dashboard.

Two platforms have NO analytics API, so we read their numbers by reusing a real
logged-in browser session. This script opens a visible browser, waits for Gus to
log in by hand (2FA included — he is present), then saves the session so the
nightly pullers can reuse it headlessly. It is the T3.0 tooling that makes the
two ~10-minute human sessions (T3.1 Spotify, T3.3 Megaphone) fast.

Four modes (mirror scripts/youtube_auth.py's house style — plain-language
errors, secrets never printed, .env written with 0600 perms):

  scripts/capture_sessions.py --spotify
      Open Spotify for Creators, wait for Gus to log in, then save the sp_dc /
      sp_key cookies to .env (SPOTIFY_SP_DC / SPOTIFY_SP_KEY) AND the full
      browser storage_state to data/sessions/spotify-storage-state.json.

  scripts/capture_sessions.py --spotify --verify
      No browser. Use the saved cookies to make ONE live connector call and
      confirm the Spotify session still works; loud re-capture message if not.

  scripts/capture_sessions.py --megaphone
      Open the Megaphone dashboard (cms.megaphone.fm — NOT the dead
      cp.megaphone.fm), wait for login, then save storage_state to
      data/sessions/megaphone-storage-state.json and record its path in .env
      (MEGAPHONE_DASHBOARD_STORAGE_STATE).

  scripts/capture_sessions.py --megaphone --verify
      No headed login. Load the saved session into a HEADLESS browser, hit the
      dashboard, and check we are not bounced to /users/sign_in. Every check
      appends one line to logs/megaphone-session-checks.jsonl — that growing
      file is the empirical measurement of how long a Megaphone session lasts
      (its lifetime is undocumented, so we measure it).

Playwright is imported lazily inside the functions that launch a browser, so the
offline test suite never needs the browser binaries.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from pullers.common import now_iso  # noqa: E402  (needs PROJECT_ROOT on sys.path)

ENV_PATH = PROJECT_ROOT / ".env"
SESSIONS_DIR = PROJECT_ROOT / "data" / "sessions"
LOGS_DIR = PROJECT_ROOT / "logs"

# Where each platform's saved browser session lives. Both match the
# `storage-state*.json` .gitignore glob AND live under the ignored data/ dir.
SPOTIFY_STORAGE_STATE = SESSIONS_DIR / "spotify-storage-state.json"
MEGAPHONE_STORAGE_STATE = SESSIONS_DIR / "megaphone-storage-state.json"
# The .env value is the PATH relative to the project root, not the JSON itself.
MEGAPHONE_STORAGE_STATE_REL = "data/sessions/megaphone-storage-state.json"

# The accumulating empirical session-lifetime log (one line per verify run).
MEGAPHONE_SESSION_LOG = LOGS_DIR / "megaphone-session-checks.jsonl"

# Login entry points. Spotify's login flow hops through accounts.spotify.com;
# that is expected — we never filter cookies by domain (see extract_spotify_cookies).
SPOTIFY_CREATORS_URL = "https://creators.spotify.com"
MEGAPHONE_DASHBOARD_URL = "https://cms.megaphone.fm"

# The two cookies the Spotify connector needs. The cookie-setting domain is
# unverified, so we collect cookies across ALL domains and match by name only.
SPOTIFY_COOKIE_NAMES = ("sp_dc", "sp_key")

# Megaphone bounces an expired/absent session back to this path — the single
# reliable "you are logged out" signal (there is no logged-in-only API to probe).
MEGAPHONE_SIGN_IN_PATH = "/users/sign_in"

# A human is typing credentials and maybe a 2FA code, so wait generously.
LOGIN_TIMEOUT_S = 300  # 5 minutes
POLL_INTERVAL_S = 2.0


class SessionCaptureError(Exception):
    """A capture/verify step failed in a way Gus can act on. The CLI turns this
    into a plain-language, non-zero exit (never a raw traceback)."""


# ── .env helpers (scripts/youtube_auth.py idiom, with an optional path so the
#    offline tests can round-trip against a tmp_path .env) ────────────────────


def read_env(env_path: Path = ENV_PATH) -> dict[str, str]:
    """Minimal .env parser (KEY=VALUE lines; quotes optional). Missing file ->
    empty dict, because capture CREATES keys and require() reports what's absent."""
    if not env_path.exists():
        return {}
    env: dict[str, str] = {}
    for line in env_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip("'\"")
    return env


def update_env_key(key: str, value: str, env_path: Path = ENV_PATH) -> None:
    """Set or replace one KEY=VALUE line in .env, preserving everything else,
    then lock the file to owner-only (0600) since it holds session secrets."""
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    out, replaced = [], False
    for line in lines:
        if line.strip().startswith(f"{key}="):
            out.append(f"{key}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    env_path.write_text("\n".join(out) + "\n")
    env_path.chmod(0o600)


def require(env: dict[str, str], key: str, *, hint: str) -> str:
    """Return env[key] or exit loudly, naming the key and the one step to fix it."""
    value = env.get(key, "")
    if not value:
        sys.exit(f"ERROR: {key} is missing from .env.\n{hint}")
    return value


# ── Pure helpers (unit-tested offline; no browser, no network) ───────────────


def extract_spotify_cookies(cookies: list[dict]) -> tuple[str, str]:
    """Pull sp_dc and sp_key out of a Playwright cookies() list.

    `cookies` is the full cross-domain list; we match by NAME only because which
    domain sets these cookies is unverified. Raises loudly if either is absent
    (a login that didn't complete, or Spotify changed its cookie names)."""
    by_name = {c.get("name"): c.get("value") for c in cookies}
    found = {name: by_name.get(name) for name in SPOTIFY_COOKIE_NAMES}
    missing = [name for name, value in found.items() if not value]
    if missing:
        raise SessionCaptureError(
            "Spotify login did not produce the expected cookies "
            f"({', '.join(missing)} missing). Make sure you finished logging in "
            "to Spotify for Creators in the browser window, then re-run: "
            "npm run capture:spotify"
        )
    return found["sp_dc"], found["sp_key"]  # type: ignore[return-value]


def is_megaphone_signed_out(url: str) -> bool:
    """True when a URL is (or was redirected to) the Megaphone sign-in page —
    the one reliable "session dead" signal, reused by the export puller later."""
    return MEGAPHONE_SIGN_IN_PATH in url


def is_megaphone_logged_in(url: str) -> bool:
    """True only when the browser sits on a Megaphone dashboard page proper.

    "Not on /users/sign_in" is NOT enough: Gus logs in via Spotify SSO, so the
    flow detours through accounts.spotify.com and back via /users/auth/...
    callbacks — URLs that lack the sign-in path but are still mid-login. Only
    a cms.megaphone.fm URL outside /users/ counts as logged in."""
    if not url.startswith(MEGAPHONE_DASHBOARD_URL):
        return False
    path = url[len(MEGAPHONE_DASHBOARD_URL) :]
    if path and not path.startswith("/"):
        return False  # lookalike host, e.g. cms.megaphone.fm.evil.com
    return not path.startswith("/users/")


def _append_session_check(log_path: Path, *, ok: bool, final_url: str) -> None:
    """Append one crash-safe JSON line recording a Megaphone session check.

    This file accumulates across runs and IS the empirical session-lifetime
    measurement — never truncate it."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"timestamp": now_iso(), "ok": ok, "final_url": final_url}
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        f.flush()


def verify_megaphone_session(page, log_path: Path = MEGAPHONE_SESSION_LOG) -> int:
    """Navigate the given (already-authenticated) page to the dashboard, detect a
    sign-in redirect, log the outcome, and return a process exit code.

    `page` is any object with a .goto(url, ...) method and a .url attribute — the
    real Playwright page in production, a fake in tests. Returns 0 if the session
    is still valid, 1 if it expired (message names the re-capture command)."""
    page.goto(MEGAPHONE_DASHBOARD_URL, wait_until="domcontentloaded")
    final_url = page.url
    ok = not is_megaphone_signed_out(final_url)
    _append_session_check(log_path, ok=ok, final_url=final_url)
    if ok:
        print(f"SUCCESS: Megaphone dashboard session still valid (at {final_url}).")
        return 0
    print(
        "Megaphone session expired — the dashboard bounced us to the sign-in "
        f"page ({final_url}).\nRe-capture it with: npm run capture:megaphone"
    )
    return 1


# ── Live browser flows (Playwright imported lazily; not unit-tested) ─────────


def _wait_for_cookies(context, names: tuple[str, ...], *, timeout_s: int) -> list[dict]:
    """Poll the browser context's cookies (all domains) until every named cookie
    is present, or time out. Returns the full cookie list on success."""
    import time

    deadline = time.monotonic() + timeout_s
    wanted = set(names)
    while time.monotonic() < deadline:
        cookies = context.cookies()
        if wanted.issubset({c.get("name") for c in cookies}):
            return cookies
        time.sleep(POLL_INTERVAL_S)
    raise SessionCaptureError(
        f"Timed out after {timeout_s // 60} minutes waiting for the Spotify "
        f"cookies ({', '.join(names)}). Was the login finished? Re-run: "
        "npm run capture:spotify"
    )


def _wait_for_megaphone_login(page, *, timeout_s: int) -> None:
    """Poll until the browser sits on a logged-in Megaphone dashboard page.

    A candidate hit is confirmed with a fresh dashboard load: a live session
    stays on the dashboard, while a mid-login state (e.g. an SSO callback
    still processing) bounces back to /users/sign_in and the wait continues."""
    import time

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            if is_megaphone_logged_in(page.url):
                page.goto(MEGAPHONE_DASHBOARD_URL, wait_until="domcontentloaded")
                if is_megaphone_logged_in(page.url):
                    return
            # wait_for_timeout, NOT time.sleep: sleeping blocks the sync API's
            # event pump, so page.url never updates and the wait times out
            # even after a successful login.
            page.wait_for_timeout(POLL_INTERVAL_S * 1000)
        except Exception as error:
            raise SessionCaptureError(
                "The Megaphone login window closed (or the browser died) "
                f"before the session was captured: {error}. "
                "Re-run: npm run capture:megaphone"
            ) from error
    raise SessionCaptureError(
        f"Timed out after {timeout_s // 60} minutes waiting for the Megaphone "
        "login to finish. Re-run: npm run capture:megaphone"
    )


def run_spotify_capture() -> int:
    """Headed login → save sp_dc/sp_key to .env and full storage_state to disk."""
    from playwright.sync_api import sync_playwright

    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    print(
        "A browser window will open on Spotify for Creators. Log in with the "
        "account that manages The ONE Thing (2FA is fine — take your time). "
        "This window will close itself once the session is captured."
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(SPOTIFY_CREATORS_URL)
        try:
            cookies = _wait_for_cookies(
                context, SPOTIFY_COOKIE_NAMES, timeout_s=LOGIN_TIMEOUT_S
            )
            sp_dc, sp_key = extract_spotify_cookies(cookies)
            update_env_key("SPOTIFY_SP_DC", sp_dc)
            update_env_key("SPOTIFY_SP_KEY", sp_key)
            context.storage_state(path=str(SPOTIFY_STORAGE_STATE))
            SPOTIFY_STORAGE_STATE.chmod(0o600)
        finally:
            browser.close()
    print(
        f"SUCCESS: captured sp_dc ({len(sp_dc)} chars) and sp_key "
        f"({len(sp_key)} chars) to .env, plus storage_state at "
        f"{SPOTIFY_STORAGE_STATE.relative_to(PROJECT_ROOT)}.\n"
        "Next: npm run spike:spotify"
    )
    return 0


def run_spotify_verify() -> int:
    """Use the saved cookies for ONE live connector call to prove they still work.

    me() ignores podcast_id, so we pass a harmless placeholder rather than
    touching the database — this stays a lightweight cookie health check."""
    # Kept in sync with scripts/spotify_spike.py (its copy is canonical). Spotify
    # may rotate client_id; override via .env SPOTIFY_CLIENT_ID / SPOTIFY_BASE_URL.
    base_url = "https://generic.wg.spotify.com/podcasters/v0123"
    client_id = "05a1371ee5194c27860b3ff3ff3979d2"

    env = read_env()
    hint = "Capture a Spotify session first with: npm run capture:spotify"
    sp_dc = require(env, "SPOTIFY_SP_DC", hint=hint)
    sp_key = require(env, "SPOTIFY_SP_KEY", hint=hint)
    base_url = env.get("SPOTIFY_BASE_URL") or base_url
    client_id = env.get("SPOTIFY_CLIENT_ID") or client_id

    # Imported only after the credential check, so a missing cookie exits without
    # loading the connector.
    from spotifyconnector import CredentialsExpired, SpotifyConnector

    connector = SpotifyConnector(
        base_url=base_url,
        client_id=client_id,
        podcast_id="0",  # unused by me(); avoids a needless DB read here
        sp_dc=sp_dc,
        sp_key=sp_key,
    )
    try:
        connector.me()
    except CredentialsExpired:
        print(
            "Spotify session expired — the saved cookies were rejected.\n"
            "Re-capture with: npm run capture:spotify"
        )
        return 1
    print("SUCCESS: Spotify session is valid (me() answered).")
    return 0


def run_megaphone_capture() -> int:
    """Headed login → save storage_state to disk and its path to .env."""
    from playwright.sync_api import sync_playwright

    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
    print(
        "A browser window will open on the Megaphone dashboard "
        "(cms.megaphone.fm). Log in by hand — the 'Log in with Spotify' "
        "route and 2FA are both fine. The window closes itself once the "
        "session is captured."
    )
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(MEGAPHONE_DASHBOARD_URL)
        try:
            _wait_for_megaphone_login(page, timeout_s=LOGIN_TIMEOUT_S)
            context.storage_state(path=str(MEGAPHONE_STORAGE_STATE))
            MEGAPHONE_STORAGE_STATE.chmod(0o600)
        finally:
            browser.close()
    update_env_key("MEGAPHONE_DASHBOARD_STORAGE_STATE", MEGAPHONE_STORAGE_STATE_REL)
    print(
        "SUCCESS: captured the Megaphone dashboard session to "
        f"{MEGAPHONE_STORAGE_STATE.relative_to(PROJECT_ROOT)} and recorded its "
        "path in .env.\nCheck it any time with: "
        "uv run python scripts/capture_sessions.py --megaphone --verify"
    )
    return 0


def run_megaphone_verify() -> int:
    """Load the saved session into a HEADLESS browser and confirm it still works.

    NOTE for future debuggers: if this passes in Terminal but fails under the
    launchd LaunchAgent, suspect the launchd session-context (WindowServer/Aqua)
    distinction first — solution.md flags it as the usual headless-under-launchd
    landmine."""
    env = read_env()
    rel_path = require(
        env,
        "MEGAPHONE_DASHBOARD_STORAGE_STATE",
        hint="Capture a Megaphone dashboard session first with: "
        "npm run capture:megaphone",
    )
    state_path = PROJECT_ROOT / rel_path
    if not state_path.exists():
        sys.exit(
            f"ERROR: the saved Megaphone session file is missing ({state_path}).\n"
            "Re-capture it with: npm run capture:megaphone"
        )

    # Imported only after the session file is confirmed present.
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(storage_state=str(state_path))
        page = context.new_page()
        try:
            return verify_megaphone_session(page, MEGAPHONE_SESSION_LOG)
        finally:
            browser.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="capture_sessions.py",
        description=(
            "Capture (or verify) a logged-in browser session for Spotify for "
            "Creators or the Megaphone dashboard, so the nightly pullers can "
            "reuse it. Run WITH Gus present — he logs in by hand."
        ),
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--spotify",
        action="store_true",
        help="Capture the Spotify for Creators session.",
    )
    target.add_argument(
        "--megaphone",
        action="store_true",
        help="Capture the Megaphone dashboard session.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Test the already-saved session instead of opening a login window.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.spotify:
            return run_spotify_verify() if args.verify else run_spotify_capture()
        return run_megaphone_verify() if args.verify else run_megaphone_capture()
    except SessionCaptureError as error:
        sys.exit(f"ERROR: {error}")


if __name__ == "__main__":
    sys.exit(main())
