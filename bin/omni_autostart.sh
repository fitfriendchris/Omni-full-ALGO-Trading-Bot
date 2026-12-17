#!/bin/bash
# omni_autostart.sh — keep the OMNI stack alive without launchd.
#
# WHY: com.omni.ict.autonomy.plist has been unloaded since Jul 2026 and
# `launchctl bootstrap` is blocked from this environment. The stack was
# therefore running as a child of an interactive shell and died with it on
# 2026-12-16, taking 25 hours of signal generation with it.
#
# This script is idempotent: it starts the watchdog only if it is not already
# running. cron invokes it @reboot and every 5 minutes, so it covers both a
# machine restart and a killed/orphaned watchdog.
set -u

ROOT="/Users/yuhfriendchris/Omni-full-ALGO-Trading-Bot"
PY="$ROOT/.venv/bin/python3"
LOG="$ROOT/logs/autostart.log"
mkdir -p "$ROOT/logs"

ts() { date "+%Y-%m-%d %H:%M:%S"; }
log() { echo "$(ts) $*" >>"$LOG"; }

# Already running? (match on the script path, ignore the pgrep itself)
if pgrep -f "python3 -u python/watchdog.py" >/dev/null 2>&1 || \
   pgrep -f "watchdog.py" >/dev/null 2>&1; then
    exit 0
fi

if [ ! -x "$PY" ]; then
    log "ERROR: interpreter missing at $PY"
    exit 1
fi

cd "$ROOT" || { log "ERROR: cannot cd to $ROOT"; exit 1; }

PMODE="${OMNI_PAPER_MODE:-true}"

# Launch fully detached so the process is reparented to init, not to whatever
# shell or agent session invoked this script.
OMNI_PAPER_MODE="$PMODE" \
    nohup "$PY" -u python/watchdog.py >>"$ROOT/logs/watchdog_manual.log" 2>&1 &
PID=$!
disown 2>/dev/null || true
log "started watchdog pid=$PID (paper_mode=$PMODE)"
exit 0
