#!/bin/bash
# run_weekly_synthesis.sh — Sunday 22:00 ET reflection cron.
#
# Reads last 7 days of decisions + Hermes track_record, calls Claude Opus once,
# writes data/hermes/weekly_synthesis_YYYY-Www.md. May update atlas/sage briefs
# if the synthesis proposes coaching changes (which also bumps brief_version
# so the existing A/B machinery in run_debate.sh rolls them out).

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"
source .venv/bin/activate

LOG_DIR="$PROJECT_DIR/data/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/weekly-synthesis-$(date +%Y-%m-%d).log"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] $*" | tee -a "$LOG_FILE"; }

log "weekly_synthesis starting"

if python -m trading_agent.weekly_synthesis >> "$LOG_FILE" 2>&1; then
    log "weekly_synthesis complete"
else
    log "weekly_synthesis FAILED (exit $?) — see $LOG_FILE"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
            "🚨 Trading weekly_synthesis FAILED — check $LOG_FILE" 2>/dev/null || true
    fi
    exit 1
fi

# Grab the latest synthesis artifact and notify the operator with a summary.
RESULT_FILE=$(ls -t "$PROJECT_DIR/data/hermes/weekly_synthesis_"*.md 2>/dev/null | head -1)
if [ -n "${RESULT_FILE:-}" ] && [ -f "$RESULT_FILE" ]; then
    SUMMARY=$(head -20 "$RESULT_FILE")
    log "latest artifact: $RESULT_FILE"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
            "📊 Trading weekly_synthesis written:
$SUMMARY" 2>/dev/null || true
    fi
fi
