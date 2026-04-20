#!/bin/bash
# run_monthly_synthesis.sh — weekly cron fires this; monthly_synthesis gates
# itself to only produce a real assessment every ≥28 days. Between assessments
# it logs a "not yet" message and exits 0.
#
# Env overrides:
#   FORCE=1   — ignore the 28-day gate and run an assessment now (testing)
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
LOG_FILE="$LOG_DIR/monthly-synthesis-$(date +%Y-%m-%d-%H%M).log"

ARGS=()
if [ "${FORCE:-0}" = "1" ]; then
    ARGS+=(--force)
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] monthly_synthesis starting (force=${FORCE:-0})" | tee -a "$LOG_FILE"
python -m trading_agent.monthly_synthesis "${ARGS[@]}" 2>&1 | tee -a "$LOG_FILE"
exit_code=${PIPESTATUS[0]}

if [ "$exit_code" -ne 0 ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] monthly_synthesis FAILED (exit=$exit_code)" | tee -a "$LOG_FILE"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
            "⚠️ monthly_synthesis script failed (exit $exit_code) — see $LOG_FILE" 2>/dev/null || true
    fi
    exit "$exit_code"
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] monthly_synthesis complete" | tee -a "$LOG_FILE"
