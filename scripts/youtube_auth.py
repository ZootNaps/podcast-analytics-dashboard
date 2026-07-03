"""YouTube OAuth setup + probe (spec 001, T2.2 — run WITH Gus, one time).

Two subcommands:

  uv run python scripts/youtube_auth.py authorize
      Opens a browser for the one-time Google consent flow (log into the
      account that manages The ONE Thing's YouTube channel). On success the
      refresh token is written to .env as GOOGLE_OAUTH_REFRESH_TOKEN.
      Requires GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET in .env.

  uv run python scripts/youtube_auth.py probe
      Proves the stored refresh token works WITHOUT a browser: mints a fresh
      access token and fetches the channel's daily views for the last 7 days
      from the YouTube Analytics API. This is the re-runnable health check —
      if it works after 7+ days, the token survived (the reason we publish
      the OAuth app to Production).

Scope is yt-analytics.readonly ONLY — this credential can read analytics,
never videos, comments, or anything monetary. Secrets live in .env
(git-ignored) and are never printed.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"
SCOPES = ["https://www.googleapis.com/auth/yt-analytics.readonly"]
ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"


def read_env() -> dict[str, str]:
    """Minimal .env parser (KEY=VALUE lines; quotes optional)."""
    if not ENV_PATH.exists():
        sys.exit(
            "ERROR: .env not found at project root.\n"
            "Create it and add GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET "
            "from the Google Cloud console (see T2.2 walkthrough)."
        )
    env: dict[str, str] = {}
    for line in ENV_PATH.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip("'\"")
    return env


def update_env_key(key: str, value: str) -> None:
    """Set or replace one KEY=VALUE line in .env, preserving everything else."""
    lines = ENV_PATH.read_text().splitlines() if ENV_PATH.exists() else []
    out, replaced = [], False
    for line in lines:
        if line.strip().startswith(f"{key}="):
            out.append(f"{key}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    ENV_PATH.write_text("\n".join(out) + "\n")
    ENV_PATH.chmod(0o600)


def require(env: dict[str, str], key: str) -> str:
    value = env.get(key, "")
    if not value:
        sys.exit(
            f"ERROR: {key} is missing from .env.\n"
            "Paste the value from the Google Cloud console (Credentials page) "
            f"into .env, as a line like: {key}=<the value>"
        )
    return value


def authorize() -> None:
    from google_auth_oauthlib.flow import InstalledAppFlow

    env = read_env()
    client_id = require(env, "GOOGLE_OAUTH_CLIENT_ID")
    client_secret = require(env, "GOOGLE_OAUTH_CLIENT_SECRET")

    flow = InstalledAppFlow.from_client_config(
        {
            "installed": {
                "client_id": client_id,
                "client_secret": client_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        },
        scopes=SCOPES,
    )
    print(
        "A browser window will open. Log into the Google account that manages\n"
        "The ONE Thing's YouTube channel, then approve the (read-only analytics)\n"
        "access. If Google shows 'Google hasn't verified this app', click\n"
        "'Advanced' then 'Go to ... (unsafe)' — you are the app's owner."
    )
    # access_type=offline + prompt=consent guarantees a refresh token is issued
    # even if this account authorized the app before.
    creds = flow.run_local_server(
        port=0, access_type="offline", prompt="consent", open_browser=True
    )
    if not creds.refresh_token:
        sys.exit(
            "ERROR: Google did not return a refresh token. Re-run this command; "
            "if it repeats, remove the app's access at "
            "myaccount.google.com/permissions and try once more."
        )
    update_env_key("GOOGLE_OAUTH_REFRESH_TOKEN", creds.refresh_token)
    print("SUCCESS: refresh token saved to .env as GOOGLE_OAUTH_REFRESH_TOKEN.")
    print("Next: uv run python scripts/youtube_auth.py probe")


def probe() -> None:
    import google.auth.transport.requests
    from google.oauth2.credentials import Credentials

    env = read_env()
    creds = Credentials(
        token=None,
        refresh_token=require(env, "GOOGLE_OAUTH_REFRESH_TOKEN"),
        token_uri="https://oauth2.googleapis.com/token",
        client_id=require(env, "GOOGLE_OAUTH_CLIENT_ID"),
        client_secret=require(env, "GOOGLE_OAUTH_CLIENT_SECRET"),
        scopes=SCOPES,
    )
    creds.refresh(google.auth.transport.requests.Request())

    end = date.today() - timedelta(days=2)  # avoid the not-yet-finalized days
    start = end - timedelta(days=6)
    params = (
        f"ids=channel%3D%3DMINE&startDate={start}&endDate={end}"
        "&metrics=views&dimensions=day&sort=day"
    )
    req = urllib.request.Request(
        f"{ANALYTICS_URL}?{params}",
        headers={"Authorization": f"Bearer {creds.token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:500]
        sys.exit(
            f"ERROR: Analytics API returned HTTP {e.code}.\n{body}\n"
            "If 403: check the YouTube Analytics API is ENABLED on the Cloud project "
            "and you authorized with the channel-managing account."
        )

    rows = data.get("rows") or []
    if not rows:
        print(
            f"Token WORKS (API answered) but returned no rows for {start}..{end}. "
            "If this account manages multiple channels, we may need content-owner "
            "scoping in T2.3 — flag it."
        )
        return
    total = sum(int(r[1]) for r in rows)
    print(f"SUCCESS: refresh token works. Channel views {start}..{end}:")
    for day, views in rows:
        print(f"  {day}  {int(views):>8,} views")
    print(f"  {'total':>10}  {total:>8,} views")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "authorize":
        authorize()
    elif cmd == "probe":
        probe()
    else:
        sys.exit("Usage: uv run python scripts/youtube_auth.py [authorize|probe]")


if __name__ == "__main__":
    main()
