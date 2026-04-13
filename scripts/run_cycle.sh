#!/bin/bash
# run_cycle.sh — Cron wrapper for trading bot
# Activates venv, runs the trading cycle, logs output, notifies on failure.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

# Create log directory if needed
mkdir -p data/logs

LOG_FILE="data/logs/cycle_$(date +%Y%m%d_%H%M).log"

# Activate venv and run
source .venv/bin/activate
python -m trading_agent.main 2>&1 | tee -a "$LOG_FILE"
EXIT_CODE=${PIPESTATUS[0]}

if [ $EXIT_CODE -ne 0 ]; then
    ~/.openclaw/workspace/scripts/notify.sh "[TRADING BOT ERROR] Cycle failed with exit code $EXIT_CODE. Check $LOG_FILE"
fi

exit $EXIT_CODE
