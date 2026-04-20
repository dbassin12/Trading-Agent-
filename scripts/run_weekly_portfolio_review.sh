#!/bin/bash
# run_weekly_portfolio_review.sh — Sunday 21:00 ET portfolio-state snapshot.
#
# Runs ONE HOUR BEFORE weekly_synthesis.sh so the synthesis can pick up the
# latest snapshot as a context input. Pulls Alpaca account + positions +
# queued orders and writes a human-readable markdown review plus a
# machine-readable last_snapshot.json used for week-over-week deltas.

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"
source .venv/bin/activate

LOG_DIR="$PROJECT_DIR/data/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/weekly-portfolio-review-$(date +%Y-%m-%d).log"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] $*" | tee -a "$LOG_FILE"; }

log "weekly_portfolio_review starting"

if python -m trading_agent.weekly_portfolio_review >> "$LOG_FILE" 2>&1; then
    log "weekly_portfolio_review complete"
else
    log "weekly_portfolio_review FAILED (exit $?) — see $LOG_FILE"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
            "🚨 Trading weekly_portfolio_review FAILED — check $LOG_FILE" 2>/dev/null || true
    fi
    exit 1
fi

RESULT_FILE=$(ls -t "$PROJECT_DIR/data/portfolio/weekly_snapshot_"*.md 2>/dev/null | head -1)
if [ -n "${RESULT_FILE:-}" ] && [ -f "$RESULT_FILE" ]; then
    SUMMARY=$(head -25 "$RESULT_FILE")
    log "latest artifact: $RESULT_FILE"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
            "📊 Trading weekly_portfolio_review written:
$SUMMARY" 2>/dev/null || true
    fi
fi
