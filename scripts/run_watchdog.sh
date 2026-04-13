#!/bin/bash
# run_watchdog.sh — Cron wrapper for watchdog (every 15 min, market hours)
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

source .venv/bin/activate

LOG_DIR="$PROJECT_DIR/data/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/watchdog-$(date +%Y-%m-%d).log"

echo "=== Watchdog $(date) ===" >> "$LOG_FILE"
python -m trading_agent.watchdog >> "$LOG_FILE" 2>&1

EXIT_CODE=$?
if [ $EXIT_CODE -ne 0 ]; then
    echo "[$(date)] Watchdog FAILED (exit $EXIT_CODE)" >> "$LOG_FILE"
    # Use notify.sh if available
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" "🚨 Trading Watchdog FAILED (exit $EXIT_CODE)"
    fi
fi
