#!/bin/bash
# run_force_deploy.sh — One-shot force deployment of available cash.
#
# Reads the most recent consensus signal (normally from the Monday pre-market
# debate) and walks the primary + ranked_alternatives ladder, submitting buys
# sized to consume ~95% of available cash while respecting policy caps.
#
# Invocation:
#   DRY_RUN=1 bash scripts/run_force_deploy.sh         # plan only
#   bash scripts/run_force_deploy.sh                   # actually submit
#
# Intended to run ONCE on 2026-04-20 at ~9:32 AM ET (a couple minutes after
# the pre-market debate's execution window opens).
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

# Source .env so Alpaca credentials and experiment flags are available.
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

source .venv/bin/activate

LOG_DIR="$PROJECT_DIR/data/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/force-deploy-$(date +%Y-%m-%d-%H%M).log"

ARGS=()
if [ "${DRY_RUN:-0}" = "1" ]; then
    ARGS+=(--dry-run)
fi
if [ -n "${CASH_BUFFER_PCT:-}" ]; then
    ARGS+=(--cash-buffer-pct "$CASH_BUFFER_PCT")
fi
if [ -n "${MAX_POSITIONS:-}" ]; then
    ARGS+=(--max-positions "$MAX_POSITIONS")
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] force_deploy starting (dry_run=${DRY_RUN:-0})" | tee -a "$LOG_FILE"
python -m trading_agent.force_deploy ${ARGS[@]+"${ARGS[@]}"} 2>&1 | tee -a "$LOG_FILE"
exit_code=${PIPESTATUS[0]}

if [ "$exit_code" -ne 0 ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] force_deploy FAILED (exit=$exit_code)" | tee -a "$LOG_FILE"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
            "🚨 Trading-Agent force_deploy FAILED (exit $exit_code) — see $LOG_FILE" 2>/dev/null || true
    fi
    exit "$exit_code"
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] force_deploy complete" | tee -a "$LOG_FILE"
