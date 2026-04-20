#!/bin/bash
# run_daily_restop.sh — Daily protective-stop refresh for all long positions.
#
# Cron-driven companion to broker_submit.notional_to_whole_shares: new buys
# round down to whole shares so they can carry GTC trailing stops, but any
# pre-existing fractional positions need their DAY-tif stops re-attached
# every morning (DAY stops auto-cancel at market close).
#
# Skips passive-beta symbols. Sends a one-line telegram summary at end.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

source .venv/bin/activate

LOG_DIR="$PROJECT_DIR/data/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/daily-restop-$(date +%Y-%m-%d-%H%M).log"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] daily_restop starting" | tee -a "$LOG_FILE"
python -m trading_agent.daily_restop 2>&1 | tee -a "$LOG_FILE"
exit_code=${PIPESTATUS[0]}

if [ "$exit_code" -ne 0 ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] daily_restop FAILED (exit=$exit_code)" | tee -a "$LOG_FILE"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
            "Trading-Agent daily_restop FAILED (exit $exit_code) — see $LOG_FILE" 2>/dev/null || true
    fi
    exit "$exit_code"
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] daily_restop complete" | tee -a "$LOG_FILE"
