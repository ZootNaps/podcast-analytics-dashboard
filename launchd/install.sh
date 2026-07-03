#!/bin/bash
#
# install.sh — install the daily-sync LaunchAgent (spec 001, T2.6).
#
# Loads com.gus.podcast-sync.plist into launchd so the sync + backup run every
# day at 06:00. Also tells Time Machine to IGNORE the live WAL-mode database
# (Time Machine copying the .sqlite / -wal / -shm files at different instants is
# a documented corruption risk — we back up clean single-file snapshots instead,
# and those DO get backed up by Time Machine). Safe to re-run (idempotent).

set -u

LABEL="com.gus.podcast-sync"
# pwd -P: PHYSICAL path — a logical pwd through a symlink (e.g. the temporary
# ~/Documents link left after the TCC-escape move) would bake the protected
# path right back into the plist and resurrect the EPERM blocker.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
SRC_PLIST="$REPO_ROOT/launchd/$LABEL.plist"
DEST_DIR="$HOME/Library/LaunchAgents"
DEST_PLIST="$DEST_DIR/$LABEL.plist"
GUI_DOMAIN="gui/$(id -u)"
LIVE_DB="$REPO_ROOT/data/db/podcast.sqlite"

echo "== Installing $LABEL =="

# Make sure the log directory exists (launchd will not create it, and a missing
# StandardOutPath directory makes the job fail silently).
mkdir -p "$REPO_ROOT/logs"

# The script launchd runs must be executable.
chmod +x "$REPO_ROOT/scripts/daily_sync.sh"

# Install the plist into the per-user LaunchAgents directory, rewriting the
# baked-in repo path to wherever this checkout actually lives. This makes the
# agent work even if the repo is moved (e.g. out of ~/Documents to escape the
# macOS Full Disk Access restriction — see the T2.6 blocker note in the runbook).
mkdir -p "$DEST_DIR"
BAKED_ROOT="/Users/gusjoseph/Developer/podcast-dashboard"
if [ "$REPO_ROOT" = "$BAKED_ROOT" ]; then
    cp "$SRC_PLIST" "$DEST_PLIST"
else
    sed "s|$BAKED_ROOT|$REPO_ROOT|g" "$SRC_PLIST" > "$DEST_PLIST"
    echo "Rewrote plist paths: $BAKED_ROOT -> $REPO_ROOT"
fi
echo "Installed plist -> $DEST_PLIST"

# Reload cleanly: remove any existing instance first (ignore "not loaded"
# errors on a fresh install), then load the current copy.
launchctl bootout "$GUI_DOMAIN/$LABEL" 2>/dev/null || true
if launchctl bootstrap "$GUI_DOMAIN" "$DEST_PLIST"; then
    echo "LaunchAgent loaded into $GUI_DOMAIN."
else
    echo "ERROR: launchctl bootstrap failed. The plist was copied but not loaded." >&2
    echo "Try: launchctl bootstrap $GUI_DOMAIN \"$DEST_PLIST\"" >&2
    exit 1
fi

# ---- Time Machine: exclude the LIVE WAL trio (never the snapshots) ----------
echo "== Excluding the live WAL database from Time Machine =="
for f in "$LIVE_DB" "$LIVE_DB-wal" "$LIVE_DB-shm"; do
    if [ -e "$f" ]; then
        if tmutil addexclusion "$f" 2>/dev/null; then
            echo "  excluded: $f"
        else
            echo "  WARNING: could not add Time Machine exclusion for $f" \
                 "(non-fatal — Time Machine may not be configured yet)." >&2
        fi
    fi
done

echo ""
echo "== Done. The sync + backup will run daily at 06:00. =="
echo ""
echo "To trigger a run RIGHT NOW (for testing):"
echo "    launchctl kickstart -k $GUI_DOMAIN/$LABEL"
echo ""
echo "To watch it work:"
echo "    tail -f \"$REPO_ROOT/logs/launchd-sync.log\""
echo ""
echo "To remove it later:"
echo "    $REPO_ROOT/launchd/uninstall.sh"
