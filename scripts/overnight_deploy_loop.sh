#!/bin/bash
# overnight_deploy_loop.sh — run debate+execute cycles until portfolio reaches
# target invested_pct or timeout. Intended for use between market close and
# next market open to close a cash-deployment gap without waiting for cron.
#
# Usage:
#   ./scripts/overnight_deploy_loop.sh                    # default targets
#   TARGET_INVESTED_PCT=0.65 ./scripts/overnight_deploy_loop.sh
#   MAX_CYCLES=4 STOP_AT_HHMM=0800 ./scripts/overnight_deploy_loop.sh
#
# Environment:
#   TARGET_INVESTED_PCT  — stop when invested_pct >= this (default 0.65; policy
#                          floor is 0.70 but each cycle only deploys 0.25x of
#                          the remaining gap, so targeting 0.65 avoids
#                          infinite-loop behavior near the asymptote).
#   MAX_CYCLES           — hard cap on iterations (default 6)
#   STOP_AT_HHMM         — stop if local time >= HHMM (default 0830, so the
#                          premarket cron at 0845 takes over cleanly).
#   MIN_WAIT_SECONDS     — pause between cycles (default 120)
#   DEBATE_MODE          — which mode to run (default premarket — longest
#                          signal-expiry window, safest for overnight runs).

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

TARGET_INVESTED_PCT="${TARGET_INVESTED_PCT:-0.65}"
MAX_CYCLES="${MAX_CYCLES:-6}"
STOP_AT_HHMM="${STOP_AT_HHMM:-0830}"
MIN_WAIT_SECONDS="${MIN_WAIT_SECONDS:-120}"
DEBATE_MODE="${DEBATE_MODE:-premarket}"

LOG_DIR="$PROJECT_DIR/data/logs"
mkdir -p "$LOG_DIR"
LOOP_LOG="$LOG_DIR/overnight-deploy-loop-$(date +%Y-%m-%d-%H%M).log"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] $*" | tee -a "$LOOP_LOG"
}

source .venv/bin/activate

# Safety gate: overnight deploys bypass the market-hours guard so orders can be
# queued by Alpaca for next open. ONLY permitted in paper mode.
if [ "${ALPACA_PAPER:-1}" = "0" ] || [ "${ALPACA_PAPER:-1}" = "false" ]; then
    log "REFUSING to run overnight loop in LIVE mode (ALPACA_PAPER=$ALPACA_PAPER)."
    log "This script bypasses the market-closed guard, which is only safe on paper."
    exit 1
fi
export TRADING_ALLOW_MARKET_CLOSED=1

current_invested_pct() {
    python - <<'PY' 2>/dev/null || echo "-1"
from trading_agent.config import load_config
from trading_agent.alpaca_client import AlpacaClient
cfg = load_config()
c = AlpacaClient(cfg)
acct = c.get_account()
cash = float(acct.get("cash") or 0)
equity = float(acct.get("equity") or 1)
print(f"{1 - cash/equity:.4f}")
PY
}

kill_switch_active() {
    python - <<'PY' 2>/dev/null || echo "false"
import json
from pathlib import Path
p = Path("data/state/kill_switch.json")
if not p.exists():
    print("false")
else:
    data = json.loads(p.read_text())
    print("true" if data.get("active") else "false")
PY
}

log "overnight-deploy-loop starting"
log "target_invested_pct=$TARGET_INVESTED_PCT  max_cycles=$MAX_CYCLES  stop_at_hhmm=$STOP_AT_HHMM  debate_mode=$DEBATE_MODE"

for i in $(seq 1 "$MAX_CYCLES"); do
    now_hour=$(date +%H)
    now_hhmm=$(date +%H%M)
    # Overnight-aware stop: the STOP_AT_HHMM cutoff is meant for the NEXT
    # morning. Only apply it once we've crossed midnight (hour < 12).
    # Evening/night runs (hour >= 12) continue toward MAX_CYCLES.
    if [ "$now_hour" -lt 12 ] && [ "$now_hhmm" -ge "$STOP_AT_HHMM" ]; then
        log "stop_at_hhmm ($STOP_AT_HHMM) reached — exiting so premarket cron can take over"
        break
    fi

    if [ "$(kill_switch_active)" = "true" ]; then
        log "kill switch active — exiting"
        break
    fi

    invested=$(current_invested_pct)
    log "cycle $i/$MAX_CYCLES  invested_pct=$invested"

    awk -v a="$invested" -v b="$TARGET_INVESTED_PCT" 'BEGIN{exit !(a >= b)}' && {
        log "target reached (invested_pct=$invested >= $TARGET_INVESTED_PCT) — exiting"
        break
    }

    log "running debate + execute (DEBATE_MODE=$DEBATE_MODE RUN_EXECUTION=1)..."
    if DEBATE_MODE="$DEBATE_MODE" RUN_EXECUTION=1 ./scripts/run_debate.sh >> "$LOOP_LOG" 2>&1; then
        log "cycle $i complete"
    else
        log "cycle $i failed (exit $?) — check $LOOP_LOG for details"
    fi

    post_invested=$(current_invested_pct)
    log "post-cycle invested_pct=$post_invested (delta=$(awk -v a="$post_invested" -v b="$invested" 'BEGIN{printf "%+.4f", a-b}'))"

    if [ "$i" -lt "$MAX_CYCLES" ]; then
        log "sleeping ${MIN_WAIT_SECONDS}s before next cycle"
        sleep "$MIN_WAIT_SECONDS"
    fi
done

final=$(current_invested_pct)
log "overnight-deploy-loop finished  final_invested_pct=$final"

if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
    bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
        "Overnight deploy loop finished — invested_pct=$final (target $TARGET_INVESTED_PCT)" \
        2>/dev/null || true
fi
