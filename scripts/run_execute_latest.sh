#!/bin/bash
# run_execute_latest.sh — Execute the latest valid consensus signal for a specific window.
# Intended for execute-only cron jobs. This script does NOT rerun the debate.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

source .venv/bin/activate

EXECUTION_MODE="${EXECUTION_MODE:-${1:-}}"
if [ -z "$EXECUTION_MODE" ]; then
    echo "ERROR: set EXECUTION_MODE or pass a mode argument (premarket|midday|preclose|eod)" >&2
    exit 1
fi

LOG_DIR="$PROJECT_DIR/data/logs"
SIGNALS_DIR="$PROJECT_DIR/data/signals"
mkdir -p "$LOG_DIR" "$SIGNALS_DIR"

LOG_FILE="$LOG_DIR/execute-${EXECUTION_MODE}-$(date +%Y-%m-%d-%H%M).log"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Execute-only window starting for mode=$EXECUTION_MODE" | tee -a "$LOG_FILE"
# No explicit signal path — the consumer auto-resolves to
# data/signals/latest_signal.${EXECUTION_MODE}.json. If no debate has produced
# a signal for this window, the executor returns refusal_code=no_signal_for_window
# and no-ops cleanly (instead of falsely consuming another window's signal).
python -m trading_agent.execute_consensus --mode "$EXECUTION_MODE" 2>&1 | tee -a "$LOG_FILE"
EXIT_CODE=${PIPESTATUS[0]}

if [ $EXIT_CODE -ne 0 ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Execute-only window FAILED (exit $EXIT_CODE)" | tee -a "$LOG_FILE"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" "🚨 Trading execute-only window failed for $EXECUTION_MODE (exit $EXIT_CODE)" 2>/dev/null || true
    fi
else
    # Mission Control was only being refreshed during debate-time syncs, which can
    # leave the dashboard stale after the execute-only cron fills orders at 09:35,
    # 12:35, 15:35, or 15:58. Re-sync immediately after execution so filled/live
    # positions show up without waiting for the next debate cycle.
    sleep 5
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Syncing Mission Control portfolio snapshot after execute-only window" | tee -a "$LOG_FILE"
    python -m trading_agent.sync_portfolio 2>&1 | tee -a "$LOG_FILE" || true
fi

exit $EXIT_CODE
