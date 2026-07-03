# Operations Runbook

This is the "something feels off" guide for the podcast dashboard. It is written for Gus,
who runs this tool through Claude Code rather than by writing code directly. You have
exactly three jobs a machine can't do for you:

1. **Re-log into Spotify** when asked (a guided browser window walks you through it).
2. **Re-log into Megaphone** when asked (same, via "Log in with Spotify").
3. **Tell Claude Code what you saw** — an error message, a stale number, anything that
   doesn't look right — so Claude can diagnose from there.

Everything else in this document is written as something to *ask Claude Code to do*. Every
command shown is copy-pasteable and exists exactly as written in this repo's `package.json`
or its scripts — nothing here is invented.

---

## Symptom → action (read this first)

| You see / notice | What it means | What to do |
|---|---|---|
| `npm run health` shows a source as `red` / `STALE`, **with** a `fix:` line under it | That source's last run actually failed, and health is naming the exact repair | Do what the `fix:` line says (almost always one of the re-capture commands below) |
| `npm run health` shows a source as `red` / `STALE`, **no** `fix:` line | The last run succeeded, but nothing has synced in 72+ hours — likely the daily job itself isn't running | Check [Reboot recovery](#6-reboot-recovery) to confirm the sync job is loaded, or ask Claude Code to run `npm run sync` manually |
| Health's `fix:` line says the Spotify session expired | Spotify's saved login cookies died | [Re-capture Spotify](#2-re-capture-the-spotify-session) |
| Health's `fix:` line says the Megaphone session expired | The saved Megaphone browser login died | [Re-capture Megaphone](#3-re-capture-the-megaphone-session) |
| `youtube` shows `failed` and it's brand new / OAuth was never finished | YouTube was never authorized | [YouTube token re-auth](#4-youtube-token-re-auth-rare) |
| YouTube numbers seem to stop ~2 days ago | Expected lag — YouTube's own reporting API is ~48h behind | Do nothing; it self-heals on the next sync |
| Today's Spotify number looks low compared to the platform's own dashboard | Expected — the freshest day always undercounts, then catches up as Spotify finishes processing | Do nothing; re-check tomorrow |
| The database looks corrupted, missing episodes, or a bad sync overwrote something | Data damage | [Restore from backup](#5-restore-from-a-backup-snapshot) |
| The Mac rebooted or lost power | Sync should recover on its own | [Reboot recovery](#6-reboot-recovery) |
| A secret (`.env`, a session file) was exposed — laptop lost/stolen, accidentally committed/shared, etc. | Credential leak | [Credential-leak response](#7-credential-leak-response) — act same day |
| You just don't know what's going on | — | Ask Claude Code: "run npm run health and explain what you see in plain language" |

---

## 1. Is everything healthy?

Ask Claude Code to run:

```
npm run health
```

This prints a plain-language report — no code reading required. It's read-only; it can
never change your data. What to look for:

- **EPISODES / SPOTIFY MATCHING / PER-SOURCE TOTALS / STITCHED TIMELINE** — informational
  numbers. Spotify "plays" and Megaphone "downloads" are shown separately on purpose; they
  measure different things and are never added together.
- **LAST SYNC PER SOURCE** — this is the section that tells you if something's wrong. Each
  of the four sources (`megaphone_api`, `megaphone_export`, `spotify`, `youtube`) gets one
  line with a freshness word:
  - **fresh** (green) — synced within the last 48 hours. Nothing to do.
  - **getting stale** (amber) — 48–72 hours since last success. Usually resolves itself
    overnight; only act if it's still amber tomorrow.
  - **STALE** (red) — either the last run outright failed, or nothing has synced
    successfully in 72+ hours. If a `fix:` line appears under the source, that names the
    exact one-step repair (almost always one of the re-capture commands below) — do that.
    If there's no `fix:` line, the last run actually succeeded but the *job itself* likely
    isn't running anymore; see [Reboot recovery](#6-reboot-recovery).
  - **unknown age** — no timestamp recorded yet (e.g. brand new source, not yet run).

**Known lags that are NOT problems — do nothing:**
- YouTube's reach numbers lag about 48 hours behind real-time; this is the platform's own
  reporting delay, not a bug.
- Spotify's most recent day always reads lower than the live dashboard the same day, then
  catches up automatically as the nightly sync re-pulls a trailing window. Only worry if a
  day is *still* low a week later.

If health says a source is stale with no `fix:` hint, ask Claude Code to look at
`logs/launchd-sync.log` and the newest rows in the `sync_runs` table for that source's
`error_message` — that's where the full story lives.

---

## 2. Re-capture the Spotify session

**When:** `npm run health` shows `spotify` as failed/stale, or its `fix:` line mentions a
"Spotify for Creators session expired" — this is the exact message the sync produces when
the saved login cookies die (`pullers/spotify.py`).

**Ask Claude Code to run:**

```
npm run capture:spotify
```

**What you'll see:** a real Chrome/Chromium window opens on Spotify for Creators. Log in
normally with the account that manages The ONE Thing (2FA is fine, take your time — there's
a 5-minute window). The window closes itself the moment the login is captured; you don't
need to do anything else in it.

**How you know it worked:** the terminal prints something like:

```
SUCCESS: captured sp_dc (211 chars) and sp_key (36 chars) to .env, plus storage_state at
data/sessions/spotify-storage-state.json.
```

To double-check without opening a browser again, ask Claude Code to run:

```
npm run capture:spotify -- --verify
```

This makes one live, harmless test call with the saved cookies. `SUCCESS: Spotify session
is valid` means you're done — the next nightly sync will pick it up automatically. You don't
need to manually trigger a sync.

---

## 3. Re-capture the Megaphone session

**When:** `npm run health` shows `megaphone_export` as failed/stale with a "Megaphone
dashboard session expired" message (`pullers/megaphone_export.py`).

**One important quirk:** you log into Megaphone **via Spotify SSO** ("Log in with Spotify"),
not a separate Megaphone password. The tooling knows this and correctly waits through the
Spotify-login detour before considering you logged in — you don't need to do anything
differently, just log in the normal way you always do.

**Ask Claude Code to run:**

```
npm run capture:megaphone
```

**What you'll see:** a browser window opens on the Megaphone dashboard. Log in the way you
normally do (through Spotify). The window closes itself once it detects you're on a real
Megaphone dashboard page (not still mid-login).

**How you know it worked:** the terminal prints:

```
SUCCESS: captured the Megaphone dashboard session to data/sessions/megaphone-storage-state.json
and recorded its path in .env.
```

**Always verify this one** — ask Claude Code to run:

```
npm run capture:megaphone -- --verify
```

This loads the saved session into a hidden (headless) browser and confirms it actually
reaches the dashboard rather than bouncing to the sign-in page. `SUCCESS: Megaphone
dashboard session still valid` confirms it. This verify step also feeds
`logs/megaphone-session-checks.jsonl`, the file we're using to learn how long a Megaphone
session actually lasts (undocumented by Megaphone itself), so running it is useful even
when you're just curious.

---

## 4. YouTube token re-auth (rare)

**When:** `npm run health` shows `youtube` as failed and it isn't a known ~48h reporting
lag — most likely because OAuth was never completed, or (much less likely, since the app is
published to Production) Google revoked access.

**Ask Claude Code to run:**

```
uv run python scripts/youtube_auth.py authorize
```

A browser window opens for Google's consent screen. Log in with **the Google account that
manages The ONE Thing's YouTube channel** — this is the single most common mistake, per
`docs/setup/youtube-oauth-walkthrough.md`. If Google warns "Google hasn't verified this
app," click **Advanced → Go to podcast-dashboard (unsafe)** — that warning is for strangers'
apps; you own this one.

**How you know it worked:**

```
SUCCESS: refresh token saved to .env as GOOGLE_OAUTH_REFRESH_TOKEN.
```

Then confirm the token actually works (no browser needed) by asking Claude Code to run:

```
uv run python scripts/youtube_auth.py probe
```

Success looks like your channel's last-7-days daily view counts printed in the terminal. If
you see an HTTP 403, the walkthrough's troubleshooting note applies: check that the YouTube
Analytics API is enabled on the Cloud project and that you authorized with the
channel-managing account.

For full first-time setup (new Google Cloud project, enabling APIs, publishing the app), see
`docs/setup/youtube-oauth-walkthrough.md` — that's the from-scratch guide; this section is
for re-running the same flow if a token needs replacing.

---

## 5. Restore from a backup snapshot

**When:** the database looks damaged, a bad sync overwrote data, or you just want to roll
back to an earlier day's numbers.

**How backups work (context, not action):** every night, right after the sync, the system
writes a clean single-file snapshot to `data/backups/podcast-YYYY-MM-DD.db` and keeps the
newest 30 (older ones are deleted automatically). Each snapshot is a fully
self-contained, standalone SQLite file — no extra files needed to restore it.

### What to ask Claude Code to do

Say something like: **"Restore the database from the backup snapshot dated [date], or the
most recent one if you're not sure which."** Claude Code can do the whole thing for you —
list available snapshots, verify the chosen one is intact, and swap it in.

### The underlying steps (for reference / a second pair of eyes)

1. **List available snapshots:**
   ```
   ls -la data/backups/
   ```
   Filenames are `podcast-YYYY-MM-DD.db`.

2. **Verify the snapshot you want is not corrupted** before trusting it:
   ```
   uv run python scripts/backup_db.py --verify
   ```
   This checks the *newest* snapshot specifically and prints `Backup OK: ... passed
   SQLite's integrity check` or a loud failure. (To verify an older, non-newest snapshot,
   ask Claude Code to run the same integrity check directly against that file.)

3. **Stop anything that might be writing to the live database** — ask Claude Code to
   confirm no sync is mid-run (check `npm run health`'s "LAST SYNC PER SOURCE" isn't
   actively running, and that the dashboard dev/prod server, if running, is stopped).

4. **Copy the snapshot over the live database.** The live file lives at
   `data/db/podcast.sqlite`. As a safety net, first move the current live file aside
   (e.g. rename it with a timestamp) rather than deleting it outright, then copy the chosen
   snapshot to `data/db/podcast.sqlite`.

5. **Confirm it opened clean** by asking Claude Code to run `npm run health` again — a
   readable report with sensible-looking numbers confirms the restore worked.

**UNVERIFIED — confirm with Gus:** there is no single automated `restore` command in this
repo (only `backup` and `backup --verify`). The steps above are the correct manual
procedure — copying a `VACUUM INTO` snapshot into place is exactly what the test suite
(`tests/test_backup.py::test_restore_from_snapshot_opens_clean`) validates works, and the
snapshot format needs no companion `-wal`/`-shm` files — but the exact restore hasn't been
rehearsed end-to-end against the live `data/db/podcast.sqlite` path. If this is ever needed
for real, have Claude Code do it and verify carefully with `npm run health` and a spot-check
against a platform dashboard afterward.

---

## 6. Reboot recovery

**What already recovers itself:** the daily sync (`launchd/com.gus.podcast-sync.plist`) is
installed into `~/Library/LaunchAgents/`, which macOS reloads automatically at every login —
no action needed after a restart. It runs once a day at 06:00; if the Mac was asleep at that
time, launchd runs it once on wake instead. If the Mac was fully powered off through 06:00,
that day's run is simply skipped and the next day's trailing-window sync fills the gap
automatically (this is by design — see CLAUDE.md's coverage-window gotcha for the one known
cosmetic side effect of a long gap).

To confirm the sync job is loaded after a reboot, ask Claude Code to run:
```
launchctl list | grep com.gus.podcast-sync
```
Seeing a line printed (rather than nothing) means it's loaded.

**What does NOT yet recover itself (pending T4.6 setup):** serving the actual dashboard
website (the PM2 process + `tailscale serve` that would let you and the CMO open it as a
web page) has not been set up yet — that's a not-yet-built step in the project plan. Once
T4.6 is complete, this section should be updated with its own reboot-recovery check. Until
then, running the dashboard locally is a separate, manual "ask Claude Code to start it"
action, not something a reboot needs to recover.

---

## 7. Credential-leak response

Act the same day you notice or suspect exposure (lost/stolen laptop, a secret pasted
somewhere public, an accidental commit, etc.). This project's secrets live in exactly two
places, both already excluded from git by `.gitignore`:

**`.env`** (repo root, chmod 600) — holds:

| Key | What it is | Where to revoke / rotate |
|---|---|---|
| `MEGAPHONE_API_TOKEN` | Megaphone REST API token, role `podcast_viewer` | **UNVERIFIED — confirm with Gus.** The Megaphone account is owned by the agency (Gus is not admin), so revoking/rotating this token requires contacting the agency — there's no self-service path documented in this repo. |
| `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET` | The Google Cloud OAuth app's identity (Desktop app credentials) | Google Cloud Console → the `podcast-dashboard` project → APIs & Services → Credentials. Delete/regenerate the OAuth client, then re-run [YouTube token re-auth](#4-youtube-token-re-auth-rare) with the new values. |
| `GOOGLE_OAUTH_REFRESH_TOKEN` | Long-lived YouTube Analytics (read-only) access | Two options: revoke at `myaccount.google.com/permissions` (find "podcast-dashboard" and remove access), or simply rotate — re-run `uv run python scripts/youtube_auth.py authorize` to mint a fresh token (old one still works until explicitly revoked, so revoke if the leak is a real concern, not just hygiene). |
| `GOOGLE_API_KEY` | YouTube Data API v3 key (public playlist reads only) | Google Cloud Console → Credentials → delete/regenerate the key, then update `.env`. |
| `SPOTIFY_SP_DC` / `SPOTIFY_SP_KEY` | Spotify for Creators session cookies | Log out of Spotify on all devices (Spotify account settings → security/devices → sign out everywhere), which invalidates these cookies, then re-run [Re-capture Spotify](#2-re-capture-the-spotify-session). Changing your Spotify password also invalidates them. |
| `SPOTIFY_BASE_URL` | Not a secret — a corrected API base URL. No action needed. |
| `MEGAPHONE_DASHBOARD_STORAGE_STATE` | Not a secret itself — just the file path to the session file below. No action needed on this line. |

**`data/sessions/*.json`** (full browser storage state, chmod 600) — these contain the same
Spotify cookies and the full Megaphone dashboard login session:

- `spotify-storage-state.json` → same fix as `SPOTIFY_SP_DC`/`SPOTIFY_SP_KEY` above: sign
  out of Spotify everywhere (or change the password), then re-run
  `npm run capture:spotify`.
- `megaphone-storage-state.json` → since login is via Spotify SSO, signing out of Spotify
  everywhere also kills this session. **UNVERIFIED — confirm with Gus:** whether Megaphone
  itself has an independent "log out all devices" control is not documented in this repo;
  the Spotify sign-out is the confirmed path since that's the actual login mechanism. After
  invalidating it, re-run `npm run capture:megaphone`.

**After any rotation:** ask Claude Code to run `npm run health` to confirm all four sources
re-authenticate cleanly on the next sync, and double check `.env` and both session files
still show `-rw-------` (owner-only) permissions with `ls -la .env data/sessions/`.

---

## Appendix — command reference

All commands below are copied verbatim from this repo (`package.json`'s `scripts` block,
or the scripts they call). Run any of them by asking Claude Code, or by prefixing with `!`
yourself in a Claude Code session.

| Command | What it does |
|---|---|
| `npm run health` | Read-only plain-language data health report |
| `npm run sync` | Manually trigger a full sync of all four sources right now (normally automatic, nightly at 06:00) |
| `npm run capture:spotify` | Open a browser to re-log into Spotify for Creators |
| `npm run capture:spotify -- --verify` | Test the saved Spotify session without opening a browser |
| `npm run capture:megaphone` | Open a browser to re-log into Megaphone (via Spotify SSO) |
| `npm run capture:megaphone -- --verify` | Test the saved Megaphone session headlessly |
| `npm run backup` | Take a database snapshot right now (normally automatic, nightly) |
| `uv run python scripts/backup_db.py --verify` | Confirm the newest snapshot is intact and restorable |
| `uv run python scripts/youtube_auth.py authorize` | (Re-)run the YouTube OAuth consent flow |
| `uv run python scripts/youtube_auth.py probe` | Confirm the saved YouTube token still works, no browser needed |
| `npm run test` | Run the automated test suite |
| `launchctl list \| grep com.gus.podcast-sync` | Confirm the daily sync job is loaded after a reboot |
| `launchctl kickstart -k gui/$(id -u)/com.gus.podcast-sync` | Force the daily sync+backup job to run right now, exactly as launchd would |
| `tail -f logs/launchd-sync.log` | Watch the daily job's live output |
