#!/bin/bash
# run_debate.sh — Multi-turn debate pipeline with learning integration + provider resilience
# Debate-only windows: 8:45 AM (premarket), 12:30 PM (midday), 3:30 PM (preclose), 3:55 PM (eod) ET
#
# Pipeline: guard → collect → indicators → Scout (multi-turn, fallback chain)
#           → Sage (multi-turn) → Scout rebuttal → consensus → scorekeeper
set -euo pipefail

# Cron runs with a minimal PATH (/usr/bin:/bin) that doesn't include homebrew.
# `timeout`, `gtimeout`, `openclaw`, and `claude` all live under /opt/homebrew/bin
# on Apple Silicon, so prepend it unconditionally. Without this line, the
# timeout-bin check below fires `exit 1` under cron before any stage runs —
# exactly what happened to the 2026-04-20 EOD debate.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

# Source .env at the bash level so env-gated flags (LADDER_CASCADE, EXPERIMENT_MODE,
# TRAILING_STOP_PCT, etc.) are honored before any `export ... :-default` guard
# below. Without this step, cron runs silently ignored `.env` and picked up the
# bash-level defaults — a known drift bug we burned a phase chasing.
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

source .venv/bin/activate

# Portability: macOS ships without GNU `timeout`. Prefer `timeout`, fall back
# to `gtimeout` (brew coreutils), otherwise fail loudly so the user installs it.
if command -v timeout >/dev/null 2>&1; then
    TIMEOUT_BIN="timeout"
elif command -v gtimeout >/dev/null 2>&1; then
    TIMEOUT_BIN="gtimeout"
else
    echo "ERROR: neither 'timeout' nor 'gtimeout' found on PATH." >&2
    echo "Install GNU coreutils: brew install coreutils" >&2
    exit 1
fi

# Env vars that make claude -p silently switch from Claude Max OAuth to
# API-key auth (different rate limits, billable, and observed to hang
# on repeated calls inside a Claude Code session on 2026-04-17). Scrubbed
# before every claude -p invocation so behavior is consistent whether run
# under cron (clean env, no-op) or from inside a Claude Code session.
# 2026-04-20: .zshrc no longer exports ANTHROPIC_API_KEY, so this is now
# defense-in-depth — kept to prevent regression if the export is restored.
CLAUDE_OAUTH_SCRUB=(
    env
    -u ANTHROPIC_API_KEY
    -u CLAUDECODE
    -u CLAUDE_CODE_ENTRYPOINT
    -u CLAUDE_CODE_EXECPATH
    -u CLAUDE_AGENT_SDK_VERSION
    -u CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING
    -u CLAUDE_CODE_SESSION_ID
)

DATA_DIR="$PROJECT_DIR/data"
LOG_DIR="$DATA_DIR/logs"
SIGNALS_DIR="$DATA_DIR/signals"
HERMES_DIR="$DATA_DIR/hermes"
STATE_DIR="$DATA_DIR/state"
mkdir -p "$LOG_DIR" "$SIGNALS_DIR" "$HERMES_DIR" "$STATE_DIR"

LOG_FILE="$LOG_DIR/debate-$(date +%Y-%m-%d-%H%M).log"
TODAY=$(date +%Y-%m-%d)
MAX_TURNS=5

# Debate mode from env or default
DEBATE_MODE="${DEBATE_MODE:-premarket}"
case "$DEBATE_MODE" in
    morning) DEBATE_MODE="premarket" ;;
    end_of_day|end-of-day) DEBATE_MODE="eod" ;;
esac

RUN_EXECUTION="${RUN_EXECUTION:-0}"

# Ladder cascade defaults to `shadow` (log-only) so a missing `.env` never
# silently promotes the feature to active. Explicit operator override via
# `.env` (LADDER_CASCADE=1 or =shadow) is honored via the .env sourcing above.
export LADDER_CASCADE="${LADDER_CASCADE:-shadow}"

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
        # Disable tools: Sage's critique only needs the inline Scout analysis and
        # technical data in the prompt. With tools enabled, Opus burns all 5 turns
        # on exploration and exits with "Reached max turns" before producing JSON.
        echo "$prompt" | "$TIMEOUT_BIN" 300 "${CLAUDE_OAUTH_SCRUB[@]}" claude -p --model "$model" --max-turns "$MAX_TURNS" \
            --tools "" > "$outfile" 2>> "$LOG_FILE"
    elif [ "$via" = "openclaw" ]; then
        # $model is the OpenClaw agent id (e.g. "scout"). Model routing/fallback
        # happens inside OpenClaw via the agent's own agent.json config.
        # Capture the full stream first: OpenClaw can emit logs before/after the JSON
        # envelope, and timeout/openclaw may exit non-zero even after producing a
        # usable payload. Treat a valid extracted outfile as success; otherwise fail.
        local rawfile status
        rawfile=$(mktemp "${TMPDIR:-/tmp}/openclaw.${model}.XXXXXX")
        set +e
        "$TIMEOUT_BIN" 300 openclaw agent --agent "$model" --message "$prompt" --local --json > "$rawfile" 2>&1
        status=$?
        set -e

        if python "$PROJECT_DIR/scripts/_openclaw_extract.py" "$rawfile" "$outfile" >> "$LOG_FILE" 2>&1; then
            rm -f "$rawfile"
            return 0
        fi

        echo "openclaw wrapper failed for $model (exit=$status)" >> "$LOG_FILE"
        rm -f "$rawfile"
        if [ "$status" -ne 0 ]; then
            return "$status"
        fi
        return 1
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
    python "$PROJECT_DIR/scripts/_extract_json.py" "$raw_file" "$reasoning_file" "$json_file" >> "$LOG_FILE" 2>&1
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
        if echo "Reply with OK" | "$TIMEOUT_BIN" 30 "${CLAUDE_OAUTH_SCRUB[@]}" claude -p --model opus --max-turns 1 > /dev/null 2>> "$LOG_FILE"; then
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

log "Stage 0/9: Running Hermes guard..."
GUARD_RESULT=$(python -m trading_agent.hermes_guard 2>> "$LOG_FILE" || echo '{"status":"error","harness":{"openclaw_degraded":true,"hermes_degraded":true}}')
GUARD_STATUS=$(echo "$GUARD_RESULT" | python -c "import sys,json; print(json.load(sys.stdin).get('status','error'))")
log "Hermes guard: $GUARD_STATUS"

# Harness health: parse the `harness` field appended by hermes_guard's CLI.
# When the OpenClaw gateway is down, we log + notify loudly; the Scout
# fallback chain in models.json picks up claude-cli as option 2, so the
# debate still runs (losing multi-provider triangulation for this cycle).
# When Hermes is unreadable, we skip brief injection (similar to hermes_ks).
OPENCLAW_DEGRADED=$(echo "$GUARD_RESULT" | python -c "import sys,json; print(int(json.load(sys.stdin).get('harness',{}).get('openclaw_degraded', False)))")
HERMES_DEGRADED=$(echo "$GUARD_RESULT" | python -c "import sys,json; print(int(json.load(sys.stdin).get('harness',{}).get('hermes_degraded', False)))")
OPENCLAW_REASON=$(echo "$GUARD_RESULT" | python -c "import sys,json; print(json.load(sys.stdin).get('harness',{}).get('openclaw_reason',''))")
HERMES_REASON=$(echo "$GUARD_RESULT" | python -c "import sys,json; print(json.load(sys.stdin).get('harness',{}).get('hermes_reason',''))")

if [ "$OPENCLAW_DEGRADED" = "1" ]; then
    log "⚠️ OpenClaw DEGRADED: $OPENCLAW_REASON — Scout will try claude-cli fallback (multi-provider compromised this cycle)"
    export OPENCLAW_DEGRADED=1
    if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
        bash "$HOME/.openclaw/workspace/scripts/notify.sh" \
            "⚠️ Trading: OpenClaw harness degraded ($OPENCLAW_REASON) — debate proceeding with claude-cli fallback" 2>/dev/null || true
    fi
fi

if [ "$HERMES_DEGRADED" = "1" ]; then
    log "⚠️ Hermes DEGRADED: $HERMES_REASON — skipping brief injection this cycle"
fi

# ─── Brief injection decision (A/B + kill-switch + harness) ─────────────────────

# Check hermes kill switch
HERMES_KS=$(python -c "
import json
from pathlib import Path
p = Path('$HERMES_DIR/hermes_kill_switch.json')
print(json.loads(p.read_text()).get('active', False) if p.exists() else False)
" 2>/dev/null || echo "False")

if [ "$HERMES_DEGRADED" = "1" ]; then
    # Harness-level degradation: the track_record.json the briefs depend on is
    # unreadable, so don't inject a stale/empty brief into Scout + Sage.
    BRIEF_INJECTED=0
    log "Brief injection: DISABLED (hermes harness degraded)"
elif [ "$HERMES_KS" = "True" ]; then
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

log "Stage 1/9: Collecting market data..."
if ! python -m trading_agent.collector >> "$LOG_FILE" 2>&1; then
    log "FAILED: collector"
    notify_failure "collector"
    emit_telemetry "failure" "Collector failed" "{\"stage\": \"collector\"}"
    exit 1
fi
log "Stage 1 complete: data/market/$TODAY.json"

# ─── Stage 2: Compute technical indicators ───────────────────────────────────

log "Stage 2/9: Computing technical indicators..."
if ! python -m trading_agent.technical >> "$LOG_FILE" 2>&1; then
    log "FAILED: technical"
    notify_failure "technical"
    emit_telemetry "failure" "Technical indicators failed" "{\"stage\": \"technical\"}"
    exit 1
fi
log "Stage 2 complete: data/signals/technical.json"

# ─── Load data + learnings context ───────────────────────────────────────────

MARKET_DATA=$(python -c "
import json
from pathlib import Path
d = json.loads(Path('data/market/$TODAY.json').read_text())
out = {
    'date': d['date'],
    'quotes': d.get('quotes', {}),
    'market_regime': d.get('market_regime', {}),
    'market_research': d.get('market_research', {}),
}
bars = {}
for sym, b in d.get('bars', {}).items():
    bars[sym] = b[-5:] if len(b) > 5 else b
out['recent_bars'] = bars
print(json.dumps(out))
")

RESEARCH_CANDIDATES=$(python -c "
import json
from pathlib import Path
d = json.loads(Path('data/market/$TODAY.json').read_text())
print(json.dumps(d.get('market_research', {})))
")

MARKET_REGIME=$(python -c "
import json
from pathlib import Path
d = json.loads(Path('data/market/$TODAY.json').read_text())
print(json.dumps(d.get('market_regime', d.get('market_research', {}).get('regime', {}))))
")

TECHNICAL_DATA=$(cat "data/signals/technical.json")
GUARDRAILS_CONTEXT=$(python -m trading_agent.debate_helpers guardrails_context 2>/dev/null || echo "")
POLICY_CONTEXT=$(python -m trading_agent.debate_helpers policy_context 2>/dev/null || echo "")
LONG_ENTRY_CONTEXT=$(python -m trading_agent.debate_helpers market_research_context 2>/dev/null || echo "")
PORTFOLIO_REVIEW_CONTEXT=$(python -m trading_agent.debate_helpers portfolio_review_context 2>/dev/null || echo "")

# Build context based on brief injection decision
ATLAS_CONTEXT=""
SAGE_CONTEXT=""
if [ "$BRIEF_INJECTED" -eq 1 ]; then
    ATLAS_CONTEXT=$(python -m trading_agent.debate_helpers context atlas 2>/dev/null || echo "")
    SAGE_CONTEXT=$(python -m trading_agent.debate_helpers context sage 2>/dev/null || echo "")
fi

# Mode-specific system context
case "$DEBATE_MODE" in
    premarket)
        MODE_CONTEXT="Focus: Premarket setup. Analyze the trading day ahead: overnight gaps, pre-market volume, sector setup, and opening-risk posture. Set the day's thesis without placing a trade yet."
        ;;
    midday)
        MODE_CONTEXT="Focus: Midday reassessment. What changed from the premarket thesis? Should we prepare to enter, hold, trim, or stay flat? Look at volume and momentum shifts."
        ;;
    preclose)
        MODE_CONTEXT="Focus: Preclose decision. Final intraday setup before the close: closing flow, liquidity conditions, and whether an intraday signal still merits action before the end-of-day window."
        ;;
    eod)
        MODE_CONTEXT="Focus: End-of-day / overnight risk management. Decide whether to carry, reduce, exit, or establish an overnight position based on closing flow, after-hours catalysts, and overnight gap risk."
        ;;
    *)
        echo "ERROR: unsupported DEBATE_MODE '$DEBATE_MODE'. Use premarket, midday, preclose, or eod." >&2
        exit 1
        ;;
esac

# ─── Stage 3: Scout — multi-turn analysis (with fallback) ──────────────────

log "Stage 3/9: Scout analyzing market (up to $MAX_TURNS turns)..."

ATLAS_SYSTEM=""
if [ -n "$ATLAS_CONTEXT" ]; then
    ATLAS_SYSTEM="

$ATLAS_CONTEXT"
fi

GPT_PROMPT="You are Scout, a senior quantitative analyst for an autonomous trading system.

$MODE_CONTEXT

You have access to tools to read files and search for information. Use them.
Think step by step. Take multiple turns to reason through this properly.
Your objective is highest expected return subject to policy compliance — not minimizing regret, not sounding prudent, and not defaulting to passive beta.

Your job:
1. Study the market data and technical indicators carefully
2. Look for patterns, divergences, and anomalies
3. Consider macro context and sector rotation
4. Assess risk/reward ratio for each potential trade
5. Actively compare at least 3 plausible buy candidates when that many exist across the research list / long-entry board
6. For any blue-chip buy, require a specific sale / mispricing thesis (e.g. overreaction, valuation disconnect, temporary sentiment dislocation, or underappreciated catalyst) rather than generic quality-company hand-waving
7. Treat hold as an earned conclusion only after explaining why the best policy-compliant buy candidate still has worse expected return than (a) holding cash AND (b) the next-ranked ladder candidate. Passive beta (SPY/QQQ/VTI/DIA/IWM) is NOT a valid hurdle — you are forbidden from buying it, so comparing to it is pointless.
8. Form a thesis with clear reasoning and pick the single best action

Important behavioral rules:
- Do not hide in SPY, QQQ, or hold just because they feel safer.
- If the portfolio is underinvested in a risk-on or constructive tape, search harder for a real buy before settling on hold.
- An imperfect setup is not enough by itself to reject a trade; decide whether the imperfection is small enough that expected return is still attractive.
- Your reasoning must include a ranked shortlist of the best buy ideas you considered and why the winner beats the alternatives.

Market data:
$MARKET_DATA

Technical indicators:
$TECHNICAL_DATA

Research candidates:
$RESEARCH_CANDIDATES

Long-entry candidate board:
$LONG_ENTRY_CONTEXT

Current portfolio review:
$PORTFOLIO_REVIEW_CONTEXT

Market regime:
$MARKET_REGIME

$GUARDRAILS_CONTEXT

Policy constraints you must obey:
$POLICY_CONTEXT
${ATLAS_SYSTEM}

After your analysis, output your FINAL conclusion as a JSON block. In addition to your primary pick, include ranked_alternatives: 2–3 next-best deployment candidates, preferring alternatives from a DIFFERENT deployment_bucket than the primary when possible:
\`\`\`json
{
  \"action\": \"buy\" or \"sell\" or \"hold\",
  \"symbol\": \"TICKER\",
  \"confidence\": 0.0 to 1.0,
  \"reasoning\": \"your full reasoning — be detailed, Sage will read this\",
  \"ranked_alternatives\": [
    {\"symbol\": \"TICKER\", \"action\": \"buy\", \"confidence\": 0.0, \"deployment_bucket\": \"bonds|gold|index|blue_chip|other\", \"reason\": \"why this is next-best\"}
  ]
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

log "Stage 4/9: Sage critiquing Scout (up to $MAX_TURNS turns)..."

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
Your role is to improve decision quality, not to reward caution for its own sake.

Your job:
1. Read Scout's FULL analysis and reasoning carefully
2. Identify weak assumptions, logical gaps, and overlooked risks
3. Consider what could go wrong — tail risks, liquidity issues, macro shifts
4. Form your own independent thesis with the best policy-compliant alternative
5. If you reject Scout's preferred buy, propose the next-best higher-expected-return compliant buy instead of lazily collapsing to hold
6. Hold is allowed only when you can explain why every plausible candidate buy is inferior to both cash/hold AND the next-ranked ladder candidate. Passive beta is forbidden to buy, so it is not a valid hurdle.
7. Be honest — if Scout is right, say so. Don't be contrarian for the sake of it.

Important behavioral rules:
- Do not auto-prefer SPY/QQQ/hold just because they have lower regret.
- If a blue-chip long is attractive, require a concrete mispricing or sale thesis; if Scout's blue-chip thesis is weak, replace it with a stronger candidate rather than merely vetoing risk.
- Your reasoning must rank the best alternatives you considered and explain why your final pick has the highest expected return after risk-adjustment.

Scout's structured position:
$GPT_ANALYSIS

Scout's full reasoning:
$ATLAS_REASONING

Technical indicators:
$TECHNICAL_DATA

Research candidates:
$RESEARCH_CANDIDATES

Long-entry candidate board:
$LONG_ENTRY_CONTEXT

Current portfolio review:
$PORTFOLIO_REVIEW_CONTEXT

Market regime:
$MARKET_REGIME

$GUARDRAILS_CONTEXT

Policy constraints you must obey:
$POLICY_CONTEXT
${SAGE_SYSTEM}

After your critique, output your FINAL conclusion as a JSON block. In addition to your primary pick, include ranked_alternatives: 2–3 next-best deployment candidates, preferring alternatives from a DIFFERENT deployment_bucket than the primary when possible:
\`\`\`json
{
  \"action\": \"buy\" or \"sell\" or \"hold\",
  \"symbol\": \"TICKER\",
  \"confidence\": 0.0 to 1.0,
  \"reasoning\": \"your full reasoning — include specific critique of Scout's position\",
  \"ranked_alternatives\": [
    {\"symbol\": \"TICKER\", \"action\": \"buy\", \"confidence\": 0.0, \"deployment_bucket\": \"bonds|gold|index|blue_chip|other\", \"reason\": \"why this is next-best\"}
  ]
}
\`\`\`"

if ! run_sage "$CLAUDE_PROMPT" "$SIGNALS_DIR/sage_raw.txt"; then
    log "Sage (Opus) failed — activating kill switch and emitting synthetic hold consensus"
    # Policy stays from RESILIENCE.md: no LLM fallback for Sage (GPT-vs-GPT is theater).
    # But instead of exiting silently, synthesize a stub Sage analysis so the
    # downstream consensus + scorekeeper stages still run. Consensus will see the
    # kill switch active and return `blocked`, producing a visible debate row
    # recording that Sage was unavailable — otherwise this failure mode is
    # invisible to the scorekeeper and the Hermes learning loop.
    activate_kill_switch "Sage (Opus) unavailable"
    SAGE_MODEL="unavailable"
    SAGE_UNAVAILABLE=1
    cat > "$SIGNALS_DIR/claude_analysis.json" <<'SAGEJSON'
{
  "action": "hold",
  "symbol": "NONE",
  "confidence": 0.0,
  "reasoning": "Sage unavailable — synthetic hold emitted by run_debate.sh to preserve scorekeeper visibility"
}
SAGEJSON
    : > "$SIGNALS_DIR/sage_full_reasoning.txt"
    : > "$SIGNALS_DIR/sage_raw.txt"
    emit_telemetry "failure" "Sage (opus) unavailable — kill switch activated, continuing to log synthetic hold" \
        "{\"stage\": \"sage_critique\", \"error\": \"claude_cli_timeout\"}"
else
    extract_json "$SIGNALS_DIR/sage_raw.txt" "$SIGNALS_DIR/sage_full_reasoning.txt" "$SIGNALS_DIR/claude_analysis.json"
    log "Stage 4 complete: Sage ($SAGE_MODEL) critique saved"
fi

# ─── Stage 5: Scout rebuttal — multi-turn ───────────────────────────────────

log "Stage 5/9: Scout rebutting Sage's critique..."

CLAUDE_ANALYSIS=$(cat "$SIGNALS_DIR/claude_analysis.json")
SAGE_REASONING=$(cat "$SIGNALS_DIR/sage_full_reasoning.txt" 2>/dev/null || echo "$CLAUDE_ANALYSIS")

REBUTTAL_PROMPT="You are Scout. Sage (Claude Opus) has critiqued your market analysis.

$MODE_CONTEXT

Think through this carefully — you can use tools to pull additional data if needed.

1. Read Sage's full critique and reasoning
2. Identify which criticisms are valid vs unfounded
3. If Sage makes a good point, update your position — don't be stubborn
4. If you can defend your thesis with additional evidence, do so
5. End with a ranked best-buy decision among the serious candidates you considered
6. Only choose hold if you can state the concrete blocker that makes every plausible buy inferior to both holding cash AND the next-ranked ladder candidate. (Passive beta is forbidden to buy, so it is not a valid hurdle.)
7. If a discounted blue-chip is your final pick, state the exact mispricing / sale thesis that makes it buyable now
8. Form your FINAL position

Important behavioral rules:
- Do not retreat to SPY/QQQ/hold without proving it beats the named alternatives on expected return.
- If the account is materially underinvested, your default posture should be to find the best compliant deployment candidate, not to rationalize inertia.

Your original analysis:
$GPT_ANALYSIS

Sage's structured position:
$CLAUDE_ANALYSIS

Sage's full reasoning:
$SAGE_REASONING

Research candidates:
$RESEARCH_CANDIDATES

Long-entry candidate board:
$LONG_ENTRY_CONTEXT

Current portfolio review:
$PORTFOLIO_REVIEW_CONTEXT

Market regime:
$MARKET_REGIME

$GUARDRAILS_CONTEXT

Policy constraints you must obey:
$POLICY_CONTEXT

Output your FINAL position as a JSON block. In addition to your primary pick, include ranked_alternatives: 2–3 next-best deployment candidates, preferring alternatives from a DIFFERENT deployment_bucket than the primary when possible:
\`\`\`json
{
  \"action\": \"buy\" or \"sell\" or \"hold\",
  \"symbol\": \"TICKER\",
  \"confidence\": 0.0 to 1.0,
  \"reasoning\": \"final position after considering Sage's critique\",
  \"ranked_alternatives\": [
    {\"symbol\": \"TICKER\", \"action\": \"buy\", \"confidence\": 0.0, \"deployment_bucket\": \"bonds|gold|index|blue_chip|other\", \"reason\": \"why this is next-best\"}
  ]
}
\`\`\`"

if [ "${SAGE_UNAVAILABLE:-0}" = "1" ]; then
    log "Skipping Scout rebuttal because Sage was unavailable — synthesizing hold rebuttal"
    cat > "$SIGNALS_DIR/gpt_rebuttal.json" <<'REBUTTALJSON'
{
  "action": "hold",
  "symbol": "NONE",
  "confidence": 0.0,
  "reasoning": "Scout rebuttal skipped because Sage was unavailable"
}
REBUTTALJSON
    : > "$SIGNALS_DIR/atlas_rebuttal_reasoning.txt"
    : > "$SIGNALS_DIR/rebuttal_raw.txt"
elif ! run_scout_with_fallback "$REBUTTAL_PROMPT" "$SIGNALS_DIR/rebuttal_raw.txt"; then
    log "FATAL: All Scout models failed on rebuttal"
    activate_kill_switch "All Scout models failed on rebuttal"
    emit_telemetry "failure" "All Scout models failed on rebuttal" \
        "{\"stage\": \"scout_rebuttal\", \"error\": \"all_models_failed\"}"
    exit 1
else
    extract_json "$SIGNALS_DIR/rebuttal_raw.txt" "$SIGNALS_DIR/atlas_rebuttal_reasoning.txt" "$SIGNALS_DIR/gpt_rebuttal.json"
    log "Stage 5 complete: Scout rebuttal saved"
fi

# ─── Stage 6: Consensus (code-enforced) ─────────────────────────────────────

log "Stage 6/9: Running consensus algorithm..."
if ! python -m trading_agent.consensus --mode "$DEBATE_MODE" >> "$LOG_FILE" 2>&1; then
    log "FAILED: consensus"
    notify_failure "consensus"
    emit_telemetry "failure" "Consensus algorithm failed" "{\"stage\": \"consensus\"}"
    exit 1
fi
log "Stage 6 complete: consensus decision saved"

# ─── Stage 7: Log to scorekeeper ────────────────────────────────────────────

log "Stage 7/9: Logging debate to scorekeeper..."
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

# ─── Stage 8: Execution handoff / optional execution ─────────────────────────

log "Stage 8/9: Evaluating execution handoff..."

CONSENSUS=$(cat "$SIGNALS_DIR/consensus.json")
ACTION=$(echo "$CONSENSUS" | python -c "import sys,json; print(json.load(sys.stdin)['decision']['action'])")

if [ "$RUN_EXECUTION" = "1" ] && [ "$ACTION" = "trade" ]; then
    log "TRADE signal — RUN_EXECUTION=1 so executing consensus order now..."
    python -m trading_agent.execute_consensus --mode "$DEBATE_MODE" "$SIGNALS_DIR/latest_signal.json" >> "$LOG_FILE" 2>&1 || true
    log "Execution step complete"
elif [ "$ACTION" = "trade" ]; then
    log "TRADE signal recorded for later execution window (debate-only mode)"
else
    log "No trade handoff required: $ACTION"
fi

# ─── Stage 9: Opus explanation (read-only, non-authoritative) ───────────────

log "Stage 9/9: Opus explanation"
python -m trading_agent.explanation_builder >> "$LOG_FILE" 2>&1 || true

# ─── Summary + notifications ────────────────────────────────────────────────

SUMMARY=$(python - <<PY
import json
from pathlib import Path

from trading_agent.notifier import format_hermes_explanation_summary

consensus = json.loads(Path("$SIGNALS_DIR/consensus.json").read_text())
d = consensus["decision"]
summary = None
explanation_path = Path("$DATA_DIR/explanations/latest_explanation.json")

if explanation_path.exists():
    try:
        explanation = json.loads(explanation_path.read_text())
        if explanation.get("status") == "ok" and explanation.get("signal_id") == consensus.get("signal_id"):
            summary = format_hermes_explanation_summary(
                explanation,
                signal={
                    "environment": "paper" if "${ALPACA_PAPER:-1}" not in {"0", "false", "False"} else "live",
                    "symbol": d.get("symbol"),
                    "action": d.get("side") or d.get("action"),
                },
            )
    except Exception:
        summary = None

if not summary:
    lines = [
        f'Debate #{$DEBATE_ID} ({consensus["date"]} $DEBATE_MODE)',
        f'Scout ($SCOUT_MODEL): {d["gpt_action"]} ({d["gpt_confidence"]:.0%})',
        f'Sage ($SAGE_MODEL): {d["claude_action"]} ({d["claude_confidence"]:.0%})',
        f'Convergence: {d["convergence"]}',
        f'Decision: {d["action"].upper()} — {d["reason"]}',
        f'Symbol: {d.get("symbol") or "n/a"}',
    ]
    if $BRIEF_INJECTED:
        lines.append(f'Coaching: active (v{$BRIEF_VERSION})')
    else:
        lines.append('Coaching: off')
    summary = "\n".join(lines)

print(summary)
PY
)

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
    ACTION_LABEL=$(printf '%s' "$ACTION" | tr '[:lower:]' '[:upper:]')
    DECISION_LINE="Trading debate ($DEBATE_MODE): $ACTION_LABEL $SYMBOL — Scout+Sage ($(python -c "print(f'{($SCOUT_CONF + $SAGE_CONF) / 2:.0%}')" 2>/dev/null || echo '?') confidence)"
fi
emit_activity "$DECISION_LINE"

# Post to MC if running
curl -s -X POST "http://localhost:7777/api/trading/signals" \
    -H "Content-Type: application/json" \
    -d @"$SIGNALS_DIR/consensus.json" 2>/dev/null || true
python -m trading_agent.sync_portfolio >> "$LOG_FILE" 2>&1 || true

# Send notification
if [ -f "$HOME/.openclaw/workspace/scripts/notify.sh" ]; then
    bash "$HOME/.openclaw/workspace/scripts/notify.sh" "$SUMMARY" 2>/dev/null || true
fi

log "Pipeline complete."
