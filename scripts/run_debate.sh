#!/bin/bash
# run_debate.sh — Multi-turn debate pipeline with learning integration + provider resilience
# Runs 3x/day: 9:00 AM (morning), 12:30 PM (midday), 3:45 PM (preclose) ET
#
# Pipeline: guard → collect → indicators → Scout (multi-turn, fallback chain)
#           → Sage (multi-turn) → Scout rebuttal → consensus → scorekeeper → execute
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

source .venv/bin/activate

LOG_DIR="$PROJECT_DIR/data/logs"
SIGNALS_DIR="$PROJECT_DIR/data/signals"
HERMES_DIR="$PROJECT_DIR/data/hermes"
STATE_DIR="$PROJECT_DIR/data/state"
mkdir -p "$LOG_DIR" "$SIGNALS_DIR" "$HERMES_DIR" "$STATE_DIR"

LOG_FILE="$LOG_DIR/debate-$(date +%Y-%m-%d-%H%M).log"
TODAY=$(date +%Y-%m-%d)
MAX_TURNS=5

# Debate mode from env or default
DEBATE_MODE="${DEBATE_MODE:-morning}"

# Track which models actually ran (for scorekeeper)
SCOUT_MODEL=""
SAGE_MODEL=""
BRIEF_INJECTED=0
BRIEF_VERSION=0

log() { echo "[$(date '+%H:%M:%S')] $1" | tee -a "$LOG_FILE"; }

notify_failure() {
    local msg="🚨 Trading Debate FAILED at stage: $1"
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" "$msg" 2>/dev/null || true
    fi
}

activate_kill_switch() {
    local reason="$1"
    log "ACTIVATING KILL SWITCH: $reason"
    python -c "
import json
from pathlib import Path
p = Path('data/state/kill_switch.json')
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps({'active': True, 'reason': '$reason', 'activated_at': '$(date -u +%Y-%m-%dT%H:%M:%SZ)'}, indent=2))
"
    notify_failure "$reason — kill switch activated"
}

emit_telemetry() {
    local status="$1" message="$2" meta="${3:-{}}"
    local ts
    ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    local telemetry_dir="$HOME/.openclaw/workspace/logs"
    mkdir -p "$telemetry_dir"
    python -c "
import json, sys
entry = {'ts': '$ts', 'workflow': 'trading-debate', 'status': '$status', 'message': '''$message''', 'meta': $meta}
with open('$telemetry_dir/telemetry.jsonl', 'a') as f:
    f.write(json.dumps(entry) + '\n')
" 2>/dev/null || true
}

emit_activity() {
    local message="$1"
    local memory_dir="$HOME/.openclaw/workspace/memory"
    mkdir -p "$memory_dir"
    local time_str
    time_str=$(date '+%-I:%M %p')
    echo "- $time_str Scout $message" >> "$memory_dir/$TODAY.md"
}

# ─── Model invocation with fallback ────────────────────────────────────────────

try_model() {
    local via="$1" model="$2" prompt="$3" outfile="$4"
    if [ "$via" = "claude-cli" ]; then
        echo "$prompt" | timeout 300 claude -p --model "$model" --max-turns "$MAX_TURNS" \
            > "$outfile" 2>> "$LOG_FILE"
    elif [ "$via" = "scout" ]; then
        echo "$prompt" | timeout 300 "$HOME/.openclaw/workspace/scripts/openclaw-claude.sh" \
            --agent scout --model "$model" --max-turns "$MAX_TURNS" --stdin --quiet \
            > "$outfile" 2>> "$LOG_FILE"
    else
        return 1
    fi
}

run_scout_with_fallback() {
    local prompt="$1" outfile="$2"
    # Read fallback chain from models.json
    local models_file="$PROJECT_DIR/models.json"
    local chain
    chain=$(python -c "import json; m=json.load(open('$models_file')); print(json.dumps(m['scout']))")
    local count
    count=$(echo "$chain" | python -c "import sys,json; print(len(json.load(sys.stdin)))")

    for i in $(seq 0 $((count - 1))); do
        local model via
        model=$(echo "$chain" | python -c "import sys,json; print(json.load(sys.stdin)[$i]['model'])")
        via=$(echo "$chain" | python -c "import sys,json; print(json.load(sys.stdin)[$i]['via'])")

        log "  Trying Scout: $model (via $via)..."
        if try_model "$via" "$model" "$prompt" "$outfile"; then
            SCOUT_MODEL="$model"
            log "  Scout succeeded: $model"
            return 0
        fi
        log "  Scout FAILED: $model — trying next fallback..."
    done

    return 1  # All models failed
}

run_sage() {
    local prompt="$1" outfile="$2"
    # Sage: single attempt, Opus via claude -p. No fallback (GPT-vs-GPT is theater).
    local models_file="$PROJECT_DIR/models.json"
    local model via
    model=$(python -c "import json; print(json.load(open('$models_file'))['sage'][0]['model'])")
    via=$(python -c "import json; print(json.load(open('$models_file'))['sage'][0]['via'])")

    log "  Sage: $model (via $via)..."
    if try_model "$via" "$model" "$prompt" "$outfile"; then
        SAGE_MODEL="$model"
        return 0
    fi
    return 1
}

extract_json() {
    local raw_file="$1" reasoning_file="$2" json_file="$3"
    python -c "
import json, re
raw = open('$raw_file').read()
open('$reasoning_file', 'w').write(raw)
match = re.search(r'\{[^{}]*\"action\"[^{}]*\"confidence\"[^{}]*\}', raw, re.DOTALL)
if match:
    data = json.loads(match.group())
    open('$json_file', 'w').write(json.dumps(data, indent=2))
else:
    fallback = {'action': 'hold', 'symbol': 'SPY', 'confidence': 0.3, 'reasoning': 'Could not parse structured output'}
    open('$json_file', 'w').write(json.dumps(fallback, indent=2))
" >> "$LOG_FILE" 2>&1
}

# ─── Pre-check: Kill switch early exit ─────────────────────────────────────────

KILL_SWITCH_FILE="$STATE_DIR/kill_switch.json"
if [ -f "$KILL_SWITCH_FILE" ]; then
    KS_ACTIVE=$(python -c "
import json
data = json.load(open('$KILL_SWITCH_FILE'))
print(data.get('active', False))
" 2>/dev/null || echo "False")

    if [ "$KS_ACTIVE" = "True" ]; then
        KS_REASON=$(python -c "import json; print(json.load(open('$KILL_SWITCH_FILE')).get('reason','unknown'))" 2>/dev/null || echo "unknown")
        KS_ACTIVATED=$(python -c "import json; print(json.load(open('$KILL_SWITCH_FILE')).get('activated_at',''))" 2>/dev/null || echo "")

        # Check how old the kill switch is — only attempt recovery probe after 1 hour
        SHOULD_PROBE=$(python -c "
from datetime import datetime, timezone
activated = '$KS_ACTIVATED'
if not activated:
    print('no')
else:
    try:
        t = datetime.fromisoformat(activated.replace('Z', '+00:00'))
        age_hours = (datetime.now(timezone.utc) - t).total_seconds() / 3600
        print('yes' if age_hours >= 1 else 'no')
    except:
        print('yes')
" 2>/dev/null || echo "yes")

        if [ "$SHOULD_PROBE" = "no" ]; then
            log "Kill switch active (${KS_REASON}), activated < 1 hour ago — skipping cycle"
            emit_telemetry "skipped" "Kill switch active, backoff" \
                "{\"reason\": \"$KS_REASON\", \"mode\": \"$DEBATE_MODE\"}"
            exit 0
        fi

        # Recovery probe: try a lightweight Sage ping (1 turn, 30s timeout)
        log "Kill switch active (${KS_REASON}) — attempting recovery probe..."
        if echo "Reply with OK" | timeout 30 claude -p --model opus --max-turns 1 > /dev/null 2>> "$LOG_FILE"; then
            log "Recovery probe succeeded — clearing kill switch"
            rm -f "$KILL_SWITCH_FILE"
            emit_telemetry "recovered" "Kill switch cleared after recovery probe" \
                "{\"reason\": \"$KS_REASON\", \"mode\": \"$DEBATE_MODE\"}"
            if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
                bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
                    "Trading kill switch cleared — Opus is back online" 2>/dev/null || true
            fi
        else
            log "Recovery probe failed — kill switch remains active, skipping cycle"
            emit_telemetry "skipped" "Kill switch active, recovery probe failed" \
                "{\"reason\": \"$KS_REASON\", \"mode\": \"$DEBATE_MODE\"}"
            exit 0
        fi
    fi
fi

# ─── Stage 0: Hermes Guard (BEFORE everything else) ───────────────────────────

log "Stage 0/8: Running Hermes guard..."
GUARD_RESULT=$(python -m trading_agent.hermes_guard 2>> "$LOG_FILE" || echo '{"status":"error"}')
GUARD_STATUS=$(echo "$GUARD_RESULT" | python -c "import sys,json; print(json.load(sys.stdin).get('status','error'))")
log "Hermes guard: $GUARD_STATUS"

# ─── Brief injection decision (A/B + kill-switch) ─────────────────────────────

# Check hermes kill switch
HERMES_KS=$(python -c "
import json
from pathlib import Path
p = Path('$HERMES_DIR/hermes_kill_switch.json')
print(json.loads(p.read_text()).get('active', False) if p.exists() else False)
" 2>/dev/null || echo "False")

if [ "$HERMES_KS" = "True" ]; then
    BRIEF_INJECTED=0
    log "Brief injection: DISABLED (hermes kill switch)"
else
    # Read A/B config
    AB_MODE=$(python -c "
import json
from pathlib import Path
p = Path('$HERMES_DIR/ab_config.json')
print(json.loads(p.read_text()).get('mode', 'always') if p.exists() else 'always')
" 2>/dev/null || echo "always")

    case "$AB_MODE" in
        always)
            BRIEF_INJECTED=1
            ;;
        disabled)
            BRIEF_INJECTED=0
            ;;
        ab)
            CONTROL_PCT=$(python -c "
import json
from pathlib import Path
p = Path('$HERMES_DIR/ab_config.json')
print(json.loads(p.read_text()).get('control_pct', 0.33) if p.exists() else 0.33)
" 2>/dev/null || echo "0.33")
            # Random coin flip
            BRIEF_INJECTED=$(python -c "import random; print(0 if random.random() < $CONTROL_PCT else 1)")
            ;;
        *)
            BRIEF_INJECTED=1
            ;;
    esac
    log "Brief injection: $BRIEF_INJECTED (mode=$AB_MODE)"
fi

# Get brief version
BRIEF_VERSION=$(python -c "
from trading_agent.learnings import get_brief_version
print(get_brief_version())
" 2>/dev/null || echo "0")

emit_telemetry "start" "$DEBATE_MODE debate cycle starting" \
    "{\"mode\": \"$DEBATE_MODE\", \"brief_injected\": $BRIEF_INJECTED, \"brief_version\": $BRIEF_VERSION}"

# ─── Stage 1: Collect market data ────────────────────────────────────────────

log "Stage 1/8: Collecting market data..."
if ! python -m trading_agent.collector >> "$LOG_FILE" 2>&1; then
    log "FAILED: collector"
    notify_failure "collector"
    emit_telemetry "failure" "Collector failed" "{\"stage\": \"collector\"}"
    exit 1
fi
log "Stage 1 complete: data/market/$TODAY.json"

# ─── Stage 2: Compute technical indicators ───────────────────────────────────

log "Stage 2/8: Computing technical indicators..."
if ! python -m trading_agent.technical >> "$LOG_FILE" 2>&1; then
    log "FAILED: technical"
    notify_failure "technical"
    emit_telemetry "failure" "Technical indicators failed" "{\"stage\": \"technical\"}"
    exit 1
fi
log "Stage 2 complete: data/signals/technical.json"

# ─── Load data + learnings context ───────────────────────────────────────────

MARKET_DATA=$(cat "data/market/$TODAY.json" | python -c "
import sys, json
d = json.load(sys.stdin)
out = {'date': d['date'], 'quotes': d.get('quotes', {})}
bars = {}
for sym, b in d.get('bars', {}).items():
    bars[sym] = b[-5:] if len(b) > 5 else b
out['recent_bars'] = bars
print(json.dumps(out))
")

TECHNICAL_DATA=$(cat "data/signals/technical.json")

# Build context based on brief injection decision
ATLAS_CONTEXT=""
SAGE_CONTEXT=""
if [ "$BRIEF_INJECTED" -eq 1 ]; then
    ATLAS_CONTEXT=$(python -m trading_agent.debate_helpers context atlas 2>/dev/null || echo "")
    SAGE_CONTEXT=$(python -m trading_agent.debate_helpers context sage 2>/dev/null || echo "")
fi

# Mode-specific system context
case "$DEBATE_MODE" in
    morning)
        MODE_CONTEXT="Focus: Analyze for the trading day ahead. Overnight gaps, pre-market volume, sector setup. Set the day's thesis."
        ;;
    midday)
        MODE_CONTEXT="Focus: Reassess the morning thesis. What changed? Should we enter, hold, or exit? Look at volume and momentum shifts."
        ;;
    preclose)
        MODE_CONTEXT="Focus: Final 15-minute decision. Close positions or hold overnight? End-of-day flow, after-hours risk, and overnight catalysts."
        ;;
    *)
        MODE_CONTEXT=""
        ;;
esac

# ─── Stage 3: Scout — multi-turn analysis (with fallback) ──────────────────

log "Stage 3/8: Scout analyzing market (up to $MAX_TURNS turns)..."

ATLAS_SYSTEM=""
if [ -n "$ATLAS_CONTEXT" ]; then
    ATLAS_SYSTEM="

$ATLAS_CONTEXT"
fi

GPT_PROMPT="You are Scout, a senior quantitative analyst for an autonomous trading system.

$MODE_CONTEXT

You have access to tools to read files and search for information. Use them.
Think step by step. Take multiple turns to reason through this properly.

Your job:
1. Study the market data and technical indicators carefully
2. Look for patterns, divergences, and anomalies
3. Consider macro context and sector rotation
4. Assess risk/reward ratio for each potential trade
5. Form a thesis with clear reasoning

Market data:
$MARKET_DATA

Technical indicators:
$TECHNICAL_DATA
${ATLAS_SYSTEM}

After your analysis, output your FINAL conclusion as a JSON block:
\`\`\`json
{
  \"action\": \"buy\" or \"sell\" or \"hold\",
  \"symbol\": \"TICKER\",
  \"confidence\": 0.0 to 1.0,
  \"reasoning\": \"your full reasoning — be detailed, Sage will read this\"
}
\`\`\`"

if ! run_scout_with_fallback "$GPT_PROMPT" "$SIGNALS_DIR/atlas_raw.txt"; then
    log "FATAL: All Scout models failed"
    activate_kill_switch "All Scout models failed"
    emit_telemetry "failure" "All Scout models failed — kill switch activated" \
        "{\"stage\": \"scout_analysis\", \"error\": \"all_models_failed\"}"
    exit 1
fi

extract_json "$SIGNALS_DIR/atlas_raw.txt" "$SIGNALS_DIR/atlas_full_reasoning.txt" "$SIGNALS_DIR/gpt_analysis.json"
log "Stage 3 complete: Scout ($SCOUT_MODEL) analysis saved"

# ─── Stage 4: Sage (Claude Opus) — multi-turn critique ──────────────────────

log "Stage 4/8: Sage critiquing Scout (up to $MAX_TURNS turns)..."

GPT_ANALYSIS=$(cat "$SIGNALS_DIR/gpt_analysis.json")
ATLAS_REASONING=$(cat "$SIGNALS_DIR/atlas_full_reasoning.txt" 2>/dev/null || echo "$GPT_ANALYSIS")

SAGE_SYSTEM=""
if [ -n "$SAGE_CONTEXT" ]; then
    SAGE_SYSTEM="

$SAGE_CONTEXT"
fi

CLAUDE_PROMPT="You are Sage, a risk-focused contrarian analyst for an autonomous trading system.

$MODE_CONTEXT

You have access to tools to read files and search for information. Use them.
Think step by step. Take multiple turns to reason through this properly.

Your job:
1. Read Scout's FULL analysis and reasoning carefully
2. Identify weak assumptions, logical gaps, and overlooked risks
3. Consider what could go wrong — tail risks, liquidity issues, macro shifts
4. Form your own independent thesis
5. Be honest — if Scout is right, say so. Don't be contrarian for the sake of it.

Scout's structured position:
$GPT_ANALYSIS

Scout's full reasoning:
$ATLAS_REASONING

Technical indicators:
$TECHNICAL_DATA
${SAGE_SYSTEM}

After your critique, output your FINAL conclusion as a JSON block:
\`\`\`json
{
  \"action\": \"buy\" or \"sell\" or \"hold\",
  \"symbol\": \"TICKER\",
  \"confidence\": 0.0 to 1.0,
  \"reasoning\": \"your full reasoning — include specific critique of Scout's position\"
}
\`\`\`"

if ! run_sage "$CLAUDE_PROMPT" "$SIGNALS_DIR/sage_raw.txt"; then
    log "FATAL: Sage (Opus) failed — no fallback (GPT-vs-GPT is theater)"
    activate_kill_switch "Sage (Opus) unavailable"
    emit_telemetry "failure" "Sage (opus) unavailable — kill switch activated" \
        "{\"stage\": \"sage_critique\", \"error\": \"claude_cli_timeout\"}"
    exit 1
fi

extract_json "$SIGNALS_DIR/sage_raw.txt" "$SIGNALS_DIR/sage_full_reasoning.txt" "$SIGNALS_DIR/claude_analysis.json"
log "Stage 4 complete: Sage ($SAGE_MODEL) critique saved"

# ─── Stage 5: Scout rebuttal — multi-turn ───────────────────────────────────

log "Stage 5/8: Scout rebutting Sage's critique..."

CLAUDE_ANALYSIS=$(cat "$SIGNALS_DIR/claude_analysis.json")
SAGE_REASONING=$(cat "$SIGNALS_DIR/sage_full_reasoning.txt" 2>/dev/null || echo "$CLAUDE_ANALYSIS")

REBUTTAL_PROMPT="You are Scout. Sage (Claude Opus) has critiqued your market analysis.

$MODE_CONTEXT

Think through this carefully — you can use tools to pull additional data if needed.

1. Read Sage's full critique and reasoning
2. Identify which criticisms are valid vs unfounded
3. If Sage makes a good point, update your position — don't be stubborn
4. If you can defend your thesis with additional evidence, do so
5. Form your FINAL position

Your original analysis:
$GPT_ANALYSIS

Sage's structured position:
$CLAUDE_ANALYSIS

Sage's full reasoning:
$SAGE_REASONING

Output your FINAL position as a JSON block:
\`\`\`json
{
  \"action\": \"buy\" or \"sell\" or \"hold\",
  \"symbol\": \"TICKER\",
  \"confidence\": 0.0 to 1.0,
  \"reasoning\": \"final position after considering Sage's critique\"
}
\`\`\`"

if ! run_scout_with_fallback "$REBUTTAL_PROMPT" "$SIGNALS_DIR/rebuttal_raw.txt"; then
    log "FATAL: All Scout models failed on rebuttal"
    activate_kill_switch "All Scout models failed on rebuttal"
    emit_telemetry "failure" "All Scout models failed on rebuttal" \
        "{\"stage\": \"scout_rebuttal\", \"error\": \"all_models_failed\"}"
    exit 1
fi

extract_json "$SIGNALS_DIR/rebuttal_raw.txt" "$SIGNALS_DIR/atlas_rebuttal_reasoning.txt" "$SIGNALS_DIR/gpt_rebuttal.json"
log "Stage 5 complete: Scout rebuttal saved"

# ─── Stage 6: Consensus (code-enforced) ─────────────────────────────────────

log "Stage 6/8: Running consensus algorithm..."
if ! python -m trading_agent.consensus >> "$LOG_FILE" 2>&1; then
    log "FAILED: consensus"
    notify_failure "consensus"
    emit_telemetry "failure" "Consensus algorithm failed" "{\"stage\": \"consensus\"}"
    exit 1
fi
log "Stage 6 complete: consensus decision saved"

# ─── Stage 7: Log to scorekeeper ────────────────────────────────────────────

log "Stage 7/8: Logging debate to scorekeeper..."
DEBATE_RESULT=$(python -m trading_agent.debate_helpers log_debate \
    --scout-model "$SCOUT_MODEL" \
    --sage-model "$SAGE_MODEL" \
    --brief-injected "$BRIEF_INJECTED" \
    --brief-version "$BRIEF_VERSION" \
    2>> "$LOG_FILE" || echo '{"debate_id": -1}')
DEBATE_ID=$(echo "$DEBATE_RESULT" | python -c "import sys,json; print(json.load(sys.stdin).get('debate_id', -1))")
log "Stage 7 complete: debate #$DEBATE_ID logged to scorekeeper"

# Export track record for Hermes
python -m trading_agent.debate_helpers export 2>> "$LOG_FILE" || true

# ─── Stage 8: Execute if trade signal ────────────────────────────────────────

log "Stage 8/8: Checking consensus for trade execution..."

CONSENSUS=$(cat "$SIGNALS_DIR/consensus.json")
ACTION=$(echo "$CONSENSUS" | python -c "import sys,json; print(json.load(sys.stdin)['decision']['action'])")

if [ "$ACTION" = "trade" ]; then
    log "TRADE signal — executing via main cycle..."
    python -m trading_agent.main >> "$LOG_FILE" 2>&1 || true
    log "Execution complete"
else
    log "No trade: $ACTION"
fi

# ─── Summary + notifications ────────────────────────────────────────────────

SUMMARY=$(python -c "
import json
c = json.loads(open('$SIGNALS_DIR/consensus.json').read())
d = c['decision']
print(f'Debate #{$DEBATE_ID} ({c[\"date\"]} $DEBATE_MODE)')
print(f'Scout ($SCOUT_MODEL): {d[\"gpt_action\"]} ({d[\"gpt_confidence\"]:.0%})')
print(f'Sage ($SAGE_MODEL): {d[\"claude_action\"]} ({d[\"claude_confidence\"]:.0%})')
print(f'Convergence: {d[\"convergence\"]}')
print(f'Decision: {d[\"action\"].upper()} — {d[\"reason\"]}')
if $BRIEF_INJECTED:
    print(f'Coaching: active (v{$BRIEF_VERSION})')
else:
    print(f'Coaching: off')
")

log "$SUMMARY"

# Telemetry: success
SYMBOL=$(echo "$CONSENSUS" | python -c "import sys,json; d=json.load(sys.stdin)['decision']; print(d.get('symbol',''))" 2>/dev/null || echo "")
SCOUT_CONF=$(echo "$CONSENSUS" | python -c "import sys,json; print(json.load(sys.stdin)['decision']['gpt_confidence'])" 2>/dev/null || echo "0")
SAGE_CONF=$(echo "$CONSENSUS" | python -c "import sys,json; print(json.load(sys.stdin)['decision']['claude_confidence'])" 2>/dev/null || echo "0")

emit_telemetry "success" "Debate #$DEBATE_ID: $ACTION ${SYMBOL} (Scout+Sage)" \
    "{\"debate_id\": $DEBATE_ID, \"action\": \"$ACTION\", \"symbol\": \"$SYMBOL\", \"scout_model\": \"$SCOUT_MODEL\", \"sage_model\": \"$SAGE_MODEL\", \"brief_injected\": $BRIEF_INJECTED, \"brief_version\": $BRIEF_VERSION, \"mode\": \"$DEBATE_MODE\", \"scout_confidence\": $SCOUT_CONF, \"sage_confidence\": $SAGE_CONF}"

# Activity feed
DECISION_LINE="Trading debate ($DEBATE_MODE): $ACTION"
if [ "$ACTION" = "trade" ] && [ -n "$SYMBOL" ]; then
    DECISION_LINE="Trading debate ($DEBATE_MODE): ${ACTION^^} $SYMBOL — Scout+Sage ($(python -c "print(f'{($SCOUT_CONF + $SAGE_CONF) / 2:.0%}')" 2>/dev/null || echo '?') confidence)"
fi
emit_activity "$DECISION_LINE"

# Post to MC if running
curl -s -X POST "http://localhost:7777/api/trading/signals" \
    -H "Content-Type: application/json" \
    -d @"$SIGNALS_DIR/consensus.json" 2>/dev/null || true

# Send notification
if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
    bash "$HOME/.openclaw/workspace/scripts/notify.sh" "$SUMMARY" 2>/dev/null || true
fi

log "Pipeline complete."
