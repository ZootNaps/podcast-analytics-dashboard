#!/bin/bash
#
# daily_sync.sh — the single command the launchd daily job runs (spec 001, T2.6).
#
# WHY THIS SCRIPT EXISTS (and why it looks paranoid):
# launchd starts jobs with a BARE-BONES environment — it does NOT read your
# shell profile, so PATH is nearly empty and tools like `node`, `uv`, and
# `npm` are invisible. This bit the project before. So this script sets PATH
# EXPLICITLY and uses ABSOLUTE paths for everything. On this Mac:
#     uv       -> /opt/homebrew/bin
#     node/npm -> /usr/local/bin
#     sqlite3  -> /usr/bin
# so PATH must cover all three (plus the standard system dirs).
#
# WHAT IT DOES, in order:
#   1. Sync the data      (npm run sync)   — pulls from every configured source.
#   2. Snapshot the DB    (backup_db.py)   — a consistent single-file backup.
# The backup ALWAYS runs even if the sync only partly succeeded: a partial
# sync still changed the database and still deserves a fresh snapshot. Each
# step's exit status is logged so a human (or Claude) can see what happened.

set -u  # treat unset variables as errors; we do NOT use -e because we want to
        # keep going (and still back up) after a partial/failed sync.

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

# Absolute path to the repo, derived from this script's own location.
# pwd -P (physical) so a symlinked invocation can never anchor us to a
# TCC-protected logical path (see launchd/install.sh).
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$REPO_ROOT" || {
    echo "[daily_sync] FATAL: could not cd into repo at $REPO_ROOT" >&2
    exit 1
}

timestamp() { date "+%Y-%m-%dT%H:%M:%S%z"; }

echo "===== [daily_sync] run started $(timestamp) ====="
echo "[daily_sync] repo:  $REPO_ROOT"
echo "[daily_sync] PATH:  $PATH"

# ---- Step 1: sync ----------------------------------------------------------
echo "[daily_sync] step 1/2: npm run sync"
/usr/local/bin/npm run sync
SYNC_STATUS=$?
if [ "$SYNC_STATUS" -eq 0 ]; then
    echo "[daily_sync] sync finished cleanly (exit 0)."
else
    echo "[daily_sync] sync exited $SYNC_STATUS (a source failed or the run was partial)." \
         "Backing up anyway — a partial sync still deserves a snapshot." >&2
fi

# ---- Step 2: backup (always attempted) -------------------------------------
echo "[daily_sync] step 2/2: database snapshot"
/opt/homebrew/bin/uv run python "$REPO_ROOT/scripts/backup_db.py"
BACKUP_STATUS=$?
if [ "$BACKUP_STATUS" -ne 0 ]; then
    echo "[daily_sync] backup exited $BACKUP_STATUS — see the message above." >&2
fi

echo "===== [daily_sync] run finished $(timestamp)" \
     "(sync=$SYNC_STATUS backup=$BACKUP_STATUS) ====="

# Fail the job only if the BACKUP failed (data protection is the job's core
# promise). A partial sync is expected and self-heals via the trailing window,
# so it does not mark the launchd job as failed.
exit "$BACKUP_STATUS"
