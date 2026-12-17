#!/bin/bash
# omni_launchd.sh — launchd entrypoint for the OMNI stack.
#
# The old plist ran /usr/local/bin/python3 (system python, no venv) which cannot
# import the project's deps, and it carried the Telegram token inline. This
# wrapper sources .env and execs the project venv instead, so launchd supervises
# the real interpreter and no secrets live in the plist.
set -u

ROOT="/Users/yuhfriendchris/Omni-full-ALGO-Trading-Bot"
cd "$ROOT" || exit 1

# Load .env into the environment (exported, so child services inherit it).
if [ -f "$ROOT/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    . "$ROOT/.env"
    set +a
fi

export PYTHONUNBUFFERED=1
export OMNI_PAPER_MODE="${OMNI_PAPER_MODE:-true}"

exec "$ROOT/.venv/bin/python3" -u "$ROOT/python/watchdog.py"
