# YouTube OAuth Setup — Walkthrough for Gus (T2.2, ~15 minutes, one time)

**Why this matters:** the dashboard's YouTube feed (views, watch time, retention curves,
impressions) can't pull anything until this exists. Until then, `npm run sync` and
`npm run health` will show the `youtube` source as failed with a pointer to this file —
that's expected, not broken. Everything else works without it.

**The one rule that matters most:** in step 4 you must **publish the app to Production**.
In "Testing" mode Google kills the login token every 7 days — meaning you'd have to re-do
the login weekly, forever. Published = token lives indefinitely.

---

## Part 1 — In the browser (~10 min)

Go to [console.cloud.google.com](https://console.cloud.google.com) and **log in with the
Google account that manages The ONE Thing's YouTube channel** (this is the single most
common mistake — the analytics come from whichever account you authorize).

1. **Create a project** — top bar → project picker → **New project**. Name it
   `podcast-dashboard`. Make sure it's selected afterward (shown in the top bar).

2. **Enable three APIs** — left menu **APIs & Services → Library**. Search for each of
   these and click **Enable**:
   - `YouTube Analytics API`
   - `YouTube Data API v3`
   - `YouTube Reporting API`

3. **Set up the consent screen** — **APIs & Services → OAuth consent screen** (Google
   sometimes brands this "Google Auth Platform"). Choose **External**, app name
   `podcast-dashboard`, your email in both required email fields, skip everything
   optional, save through the steps.

4. **⭐ Publish to Production** — on that same consent-screen page, find **"Publish app"**
   and confirm. Google may mention "verification" — ignore it; verification is only for
   apps used by the public. This app's only user is you.

5. **Create the OAuth credentials** — **APIs & Services → Credentials → + Create
   Credentials → OAuth client ID** → Application type: **Desktop app**. Google shows you a
   **Client ID** and a **Client secret** — keep this tab open for Part 2.

6. **Create an API key too (while you're there)** — **+ Create Credentials → API key**.
   (This lets the puller read your public playlist cheaply.) Optionally click "Restrict
   key" → limit it to *YouTube Data API v3*.

## Part 2 — Back in Claude Code (~3 min)

7. Type `! open -e .env` in the prompt — TextEdit opens the secrets file. Add these three
   lines with your real values from steps 5–6, then save:

   ```
   GOOGLE_OAUTH_CLIENT_ID=paste-client-id-here
   GOOGLE_OAUTH_CLIENT_SECRET=paste-client-secret-here
   GOOGLE_API_KEY=paste-api-key-here
   ```

8. Type `! uv run python scripts/youtube_auth.py authorize` — a browser window opens; log
   in with the channel account and approve. If Google says *"Google hasn't verified this
   app"*, click **Advanced → Go to podcast-dashboard (unsafe)** — that warning is aimed at
   strangers' apps; you own this one. The login token saves itself to `.env`.

9. Type `! uv run python scripts/youtube_auth.py probe` — success looks like your
   channel's last 7 days of daily view counts printed in the terminal.

## Part 3 — Tell Claude

Say **"OAuth is done"** in the session. Claude will then:
- identify the show's YouTube playlist and configure it
  (`uv run python -m pullers.youtube --set-playlist <ID>`),
- run the YouTube puller's live smoke test,
- run a full `npm run sync` and confirm the `youtube` source goes green in
  `npm run health`,
- verify the two deferred API assumptions the offline tests couldn't prove
  (reach-report CSV columns; Analytics field names).

**Follow-up (calendar reminder, ~8 days later):** run
`! uv run python scripts/youtube_auth.py probe` once more. If it still prints numbers,
the Production publish worked and the token survived past Google's 7-day testing-mode
cutoff — the last box of T2.2 checked.
