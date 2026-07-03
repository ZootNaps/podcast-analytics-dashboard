"""T3.0 offline tests for scripts/capture_sessions.py.

Everything here is OFFLINE — no real browser, no network. The Playwright-driven
capture flows are thin wrappers around pure helpers, and those helpers are what
we test: .env round-trip + perms, cookie extraction across mixed domains, and
the Megaphone session-check (redirect detection + the accumulating JSONL log).

scripts/ is not an importable package, so the module is loaded by file path
(same idiom as tests/test_backup.py).
"""

from __future__ import annotations

import importlib.util
import json
import stat
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location(
    "capture_sessions", REPO_ROOT / "scripts" / "capture_sessions.py"
)
assert _spec and _spec.loader
capture = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = capture
_spec.loader.exec_module(capture)


# ── .env read/update/chmod round-trip ────────────────────────────────────────


class TestEnvHelpers:
    def test_update_then_read_round_trips(self, tmp_path: Path) -> None:
        env_path = tmp_path / ".env"
        env_path.write_text("MEGAPHONE_API_TOKEN=abc123\n")

        capture.update_env_key("SPOTIFY_SP_DC", "dcvalue", env_path=env_path)
        capture.update_env_key("SPOTIFY_SP_KEY", "keyvalue", env_path=env_path)

        env = capture.read_env(env_path)
        assert env["MEGAPHONE_API_TOKEN"] == "abc123"  # untouched
        assert env["SPOTIFY_SP_DC"] == "dcvalue"
        assert env["SPOTIFY_SP_KEY"] == "keyvalue"

    def test_update_replaces_existing_key_not_appends(self, tmp_path: Path) -> None:
        env_path = tmp_path / ".env"
        env_path.write_text("SPOTIFY_SP_DC=old\n")
        capture.update_env_key("SPOTIFY_SP_DC", "new", env_path=env_path)

        lines = [line for line in env_path.read_text().splitlines() if line]
        assert lines.count("SPOTIFY_SP_DC=new") == 1
        assert "SPOTIFY_SP_DC=old" not in lines

    def test_update_locks_file_to_owner_only(self, tmp_path: Path) -> None:
        env_path = tmp_path / ".env"
        env_path.write_text("K=v\n")
        capture.update_env_key("SPOTIFY_SP_DC", "dcvalue", env_path=env_path)
        assert stat.S_IMODE(env_path.stat().st_mode) == 0o600

    def test_read_env_missing_file_is_empty(self, tmp_path: Path) -> None:
        assert capture.read_env(tmp_path / "nope.env") == {}

    def test_require_missing_key_exits_with_hint(self) -> None:
        with pytest.raises(SystemExit) as exc:
            capture.require({}, "SPOTIFY_SP_DC", hint="run: npm run capture:spotify")
        assert "SPOTIFY_SP_DC" in str(exc.value)
        assert "npm run capture:spotify" in str(exc.value)


# ── Spotify cookie extraction ────────────────────────────────────────────────


class TestSpotifyCookies:
    def test_finds_cookies_across_mixed_domains(self) -> None:
        cookies = [
            {"name": "sp_t", "value": "junk", "domain": "creators.spotify.com"},
            {"name": "sp_dc", "value": "DCVAL", "domain": "accounts.spotify.com"},
            {"name": "other", "value": "x", "domain": "open.spotify.com"},
            {"name": "sp_key", "value": "KEYVAL", "domain": ".spotify.com"},
        ]
        assert capture.extract_spotify_cookies(cookies) == ("DCVAL", "KEYVAL")

    def test_missing_cookie_raises_loudly(self) -> None:
        # sp_key never appeared -> loud, actionable failure.
        cookies = [{"name": "sp_dc", "value": "DCVAL", "domain": "accounts.spotify"}]
        with pytest.raises(capture.SessionCaptureError) as exc:
            capture.extract_spotify_cookies(cookies)
        # Names the missing cookie and the re-capture command.
        assert "sp_key" in str(exc.value)
        assert "npm run capture:spotify" in str(exc.value)

    def test_empty_cookie_value_counts_as_missing(self) -> None:
        cookies = [
            {"name": "sp_dc", "value": "", "domain": "accounts.spotify.com"},
            {"name": "sp_key", "value": "KEYVAL", "domain": ".spotify.com"},
        ]
        with pytest.raises(capture.SessionCaptureError) as exc:
            capture.extract_spotify_cookies(cookies)
        assert "sp_dc" in str(exc.value)


# ── Megaphone session verify (redirect detection + JSONL log) ────────────────


class FakePage:
    """Duck-typed stand-in for a Playwright page: goto() records the call and
    sets .url to the URL the navigation 'lands' on (simulating any redirect)."""

    def __init__(self, final_url: str) -> None:
        self._final_url = final_url
        self.url = "about:blank"
        self.goto_calls: list[tuple[str, dict]] = []

    def goto(self, url: str, **kwargs: object) -> None:
        self.goto_calls.append((url, kwargs))
        self.url = self._final_url


class TestMegaphoneVerify:
    def test_signed_out_url_detected(self) -> None:
        assert capture.is_megaphone_signed_out(
            "https://cms.megaphone.fm/users/sign_in"
        )
        assert not capture.is_megaphone_signed_out(
            "https://cms.megaphone.fm/organizations/1/podcasts"
        )

    def test_expired_session_returns_1_and_logs(self, tmp_path: Path) -> None:
        log_path = tmp_path / "megaphone-session-checks.jsonl"
        page = FakePage("https://cms.megaphone.fm/users/sign_in")

        code = capture.verify_megaphone_session(page, log_path)

        assert code == 1
        assert page.goto_calls  # it actually navigated
        lines = log_path.read_text().splitlines()
        assert len(lines) == 1
        entry = json.loads(lines[0])
        assert entry["ok"] is False
        assert "/users/sign_in" in entry["final_url"]
        assert entry["timestamp"]  # crash-safe record carries a timestamp

    def test_valid_session_returns_0_and_logs(self, tmp_path: Path) -> None:
        log_path = tmp_path / "megaphone-session-checks.jsonl"
        page = FakePage("https://cms.megaphone.fm/organizations/1/podcasts")

        code = capture.verify_megaphone_session(page, log_path)

        assert code == 0
        entry = json.loads(log_path.read_text().splitlines()[0])
        assert entry["ok"] is True

    def test_checks_accumulate_in_one_file(self, tmp_path: Path) -> None:
        # The lifetime measurement depends on this file GROWING, never truncating.
        log_path = tmp_path / "megaphone-session-checks.jsonl"
        capture.verify_megaphone_session(
            FakePage("https://cms.megaphone.fm/podcasts"), log_path
        )
        capture.verify_megaphone_session(
            FakePage("https://cms.megaphone.fm/users/sign_in"), log_path
        )
        assert len(log_path.read_text().splitlines()) == 2


class TestMegaphoneVerifyCli:
    def test_missing_storage_state_exits_naming_capture(self, monkeypatch) -> None:
        # No MEGAPHONE_DASHBOARD_STORAGE_STATE key -> loud exit before any browser.
        monkeypatch.setattr(capture, "read_env", lambda *a, **k: {})
        with pytest.raises(SystemExit) as exc:
            capture.run_megaphone_verify()
        assert "npm run capture:megaphone" in str(exc.value)


# ── Megaphone login detection (Spotify-SSO aware) ────────────────────────────


class TestMegaphoneLoggedInUrl:
    def test_sign_in_page_is_not_logged_in(self) -> None:
        assert not capture.is_megaphone_logged_in(
            "https://cms.megaphone.fm/users/sign_in"
        )

    def test_spotify_sso_hop_is_not_logged_in(self) -> None:
        # Mid-login detour: no /users/sign_in in this URL, yet NOT logged in.
        assert not capture.is_megaphone_logged_in(
            "https://accounts.spotify.com/oauth2/authorize?client_id=x"
        )

    def test_sso_callback_is_not_logged_in(self) -> None:
        assert not capture.is_megaphone_logged_in(
            "https://cms.megaphone.fm/users/auth/spotify/callback?code=x"
        )

    def test_dashboard_urls_are_logged_in(self) -> None:
        assert capture.is_megaphone_logged_in("https://cms.megaphone.fm")
        assert capture.is_megaphone_logged_in("https://cms.megaphone.fm/")
        assert capture.is_megaphone_logged_in(
            "https://cms.megaphone.fm/organizations/1/podcasts"
        )

    def test_lookalike_host_is_not_logged_in(self) -> None:
        assert not capture.is_megaphone_logged_in(
            "https://cms.megaphone.fm.evil.com/"
        )

    def test_blank_page_is_not_logged_in(self) -> None:
        assert not capture.is_megaphone_logged_in("about:blank")


class FakeLoginPage:
    """Duck-typed page for the login wait: each wait_for_timeout() advances to
    the next scripted URL (simulating the user progressing through SSO), and
    goto() lands on the next scripted confirmation URL."""

    def __init__(self, urls: list[str], goto_lands_on: list[str]) -> None:
        self._urls = list(urls)
        self.url = self._urls.pop(0)
        self._goto_lands_on = list(goto_lands_on)
        self.goto_calls: list[str] = []
        self.waits = 0

    def wait_for_timeout(self, ms: float) -> None:
        self.waits += 1
        if self._urls:
            self.url = self._urls.pop(0)

    def goto(self, url: str, **kwargs: object) -> None:
        self.goto_calls.append(url)
        self.url = self._goto_lands_on.pop(0)


class TestWaitForMegaphoneLogin:
    def test_full_spotify_sso_flow_completes(self) -> None:
        page = FakeLoginPage(
            urls=[
                "https://cms.megaphone.fm/users/sign_in",
                "https://accounts.spotify.com/oauth2/authorize?x=1",
                "https://cms.megaphone.fm/users/auth/spotify/callback?code=1",
                "https://cms.megaphone.fm/",  # landed on the dashboard
            ],
            goto_lands_on=["https://cms.megaphone.fm/"],
        )
        capture._wait_for_megaphone_login(page, timeout_s=30)
        assert page.goto_calls == [capture.MEGAPHONE_DASHBOARD_URL]
        assert page.waits == 3  # one wait per pre-dashboard URL

    def test_premature_candidate_bounces_then_succeeds(self) -> None:
        # First confirmation load bounces to sign_in (session not live yet);
        # the wait continues and the second confirmation succeeds.
        page = FakeLoginPage(
            urls=[
                "https://cms.megaphone.fm/podcasts",
                "https://cms.megaphone.fm/podcasts",
            ],
            goto_lands_on=[
                "https://cms.megaphone.fm/users/sign_in",  # bounce: not live
                "https://cms.megaphone.fm/podcasts",  # now live
            ],
        )
        capture._wait_for_megaphone_login(page, timeout_s=30)
        assert len(page.goto_calls) == 2

    def test_timeout_names_recapture_command(self) -> None:
        page = FakeLoginPage(
            urls=["https://cms.megaphone.fm/users/sign_in"], goto_lands_on=[]
        )
        with pytest.raises(capture.SessionCaptureError) as exc:
            capture._wait_for_megaphone_login(page, timeout_s=0)
        assert "npm run capture:megaphone" in str(exc.value)

    def test_closed_window_raises_actionable_error(self) -> None:
        class ClosedPage:
            url = "https://cms.megaphone.fm/users/sign_in"

            def wait_for_timeout(self, ms: float) -> None:
                raise RuntimeError("Target page, context or browser has been closed")

        with pytest.raises(capture.SessionCaptureError) as exc:
            capture._wait_for_megaphone_login(ClosedPage(), timeout_s=30)
        assert "npm run capture:megaphone" in str(exc.value)
