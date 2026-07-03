#!/bin/bash
#
# uninstall.sh — remove the daily-sync LaunchAgent (spec 001, T2.6).
#
# Stops and unloads the job, then deletes the installed plist. Does NOT delete
# any data, backups, or logs, and does NOT undo the Time Machine exclusion
# (removing the exclusion could re-expose the live DB to corruption; leave it).
# Safe to re-run.

set -u

LABEL="com.gus.podcast-sync"
DEST_PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
GUI_DOMAIN="gui/$(id -u)"

echo "== Uninstalling $LABEL =="

# Unload from launchd (ignore "not loaded").
if launchctl bootout "$GUI_DOMAIN/$LABEL" 2>/dev/null; then
    echo "LaunchAgent unloaded from $GUI_DOMAIN."
else
    echo "LaunchAgent was not loaded (nothing to unload) — continuing."
fi

# Remove the installed plist.
if [ -f "$DEST_PLIST" ]; then
    rm "$DEST_PLIST"
    echo "Removed $DEST_PLIST"
else
    echo "No installed plist at $DEST_PLIST — already clean."
fi

echo "== Done. The daily job will no longer run. =="
echo "(Your data, backups, and logs were left untouched.)"
