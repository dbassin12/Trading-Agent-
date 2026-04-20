# Trading Agent Architecture

> **Visual companion: [pipeline.html](pipeline.html)** — single-page atlas with
> the full pipeline diagram, layer breakdown, cascade state diagram, and cron
> timeline. This markdown doc is the textual source of truth; the HTML atlas
> is the at-a-glance view.

## What Is This?

An autonomous trading bot that uses two AI models to debate whether to buy, sell, or hold stocks. A third AI (Hermes) watches the debate history over time and coaches the debaters to get better. All real trades happen on Alpaca Markets (paper trading — fake money, real market data).

---

## The Three Layers

This system has three completely separate layers. They don't mix.

### Layer 1: The Debate (Scout + Sage)

Two AI models argue about what to do with the market. This is where the actual intelligence lives.

- **Scout** (GPT-5.4) — the analyst. Reads market data, technical indicators, and forms a thesis. Goes first.
- **Sage** (Claude Opus) — the contrarian critic. Reads Scout's analysis and pokes holes in it. Identifies risks Scout missed.
- **Scout rebuts** — reads Sage's critique, either updates his position or defends it with more evidence.

Each model gets up to 5 turns of reasoning (not one-shot). They have access to tools and can pull additional data mid-analysis.

The debate produces three JSON files:
- `data/signals/gpt_analysis.json` — Scout's initial take
- `data/signals/claude_analysis.json` — Sage's critique
- `data/signals/gpt_rebuttal.json` — Scout's final position

### Layer 2: Python Guardrails (Consensus, Risk, Kill Switch)

Boring, deterministic code. No AI, no ML, no decision trees. Just if/else and arithmetic. This is intentional — it makes the system debuggable and provider-independent.

**Consensus algorithm** (`consensus.py`):
- Both agree + avg confidence > 0.6 → **TRADE** (1.0x size)
- Scout changed mind after Sage's critique → **TRADE** (0.5x size, reduced conviction)
- Any confidence < 0.4 → **HOLD**
- They disagree and Scout held firm → **HOLD**
- Kill switch active → **BLOCKED**
- At any HOLD-return site, if `LADDER_CASCADE` is enabled and the debate emitted `ranked_alternatives`, sizing walks the candidate ladder for a viable next-best deployment before settling on hold (`sizing.py::_walk_ladder`). Off in production until the env var is set.

**Risk checks** (`risk.py`):
- Position size limit: no single trade > 10% of portfolio
- Cash reserve: keep 10% cash at all times
- Day trade limit: max 3 (PDT rule)
- Daily drawdown: 3% loss → kill switch
- Weekly drawdown: 7% loss → kill switch
- Consecutive losses: 3 in a row → pause
- Total drawdown: 15% from peak → absolute kill switch

**Watchdog** (`watchdog.py`): runs every 15 minutes during market hours. Checks stop losses (10% per position), drawdowns, writes a heartbeat file so we know it's alive.

**Kill switch** (`data/state/kill_switch.json`): a boolean file. When active, the consensus algorithm blocks ALL trades regardless of what Scout and Sage say.

### Layer 3: Hermes Coaching (Prompt Engineering as Learning)

Hermes is a separate AI framework agent (runs on GPT-5.4 via OpenAI-Codex OAuth) with its own memory, tools, and cron jobs. It has a `trading-bot-coach` skill that reviews debate history and writes coaching briefs.

**How the learning loop works:**

1. Every debate gets logged to `scorekeeper.db` — both models' positions, confidence, reasoning, and the consensus decision.
2. When a trade closes, the outcome (win/loss/breakeven, actual P&L) gets scored against the original predictions.
3. When enough scored outcomes accumulate (10+), Hermes runs its coaching skill.
4. Hermes reads the full debate transcripts and outcomes, spots semantic patterns (e.g., "Scout consistently overestimates tech sector momentum"), and writes coaching briefs.
5. The briefs (`data/hermes/atlas_brief.md`, `sage_brief.md`) get injected into the next debate cycle's prompts.
6. Over time, the briefs get sharper and the models make better-calibrated predictions.

**This is prompt-engineering-as-learning, not ML.** Hermes doesn't train weights or fine-tune models. It writes natural language coaching notes that change how Scout and Sage reason.

**Safety mechanisms:**
- **A/B testing**: some debates run without coaching (control group) to measure if coaching actually helps
- **Brief versioning**: each rewrite increments `brief_version` in `learnings.json` so we can compare v2 vs v3
- **Hermes guard** (`hermes_guard.py`): pure Python threshold check. If coached debates underperform control by 5% → warning. By 10% → coaching disabled automatically.
- **Kill switch**: bad coaching can be auto-reverted without human intervention

---

## Data Flow

```
Market Data (Alpaca API)
    │
    ▼
collector.py ──► data/market/YYYY-MM-DD.json
    │
    ▼
technical.py ──► data/signals/technical.json
    │
    ▼
run_debate.sh orchestrates:
    │
    ├── hermes_guard.py (Step 0 — check if coaching is safe)
    │
    ├── Scout (GPT-5.4) ──► gpt_analysis.json + atlas_full_reasoning.txt
    │
    ├── Sage (Opus) ──► claude_analysis.json + sage_full_reasoning.txt
    │
    ├── Scout rebuttal ──► gpt_rebuttal.json + atlas_rebuttal_reasoning.txt
    │
    ├── consensus.py ──► consensus.json
    │
    ├── scorekeeper ──► scorekeeper.db (permanent archive)
    │
    └── main.py ──► Alpaca order (if consensus = trade + risk checks pass)
            │
            ▼
        notify.sh ──► Discord + Telegram alert
        MC API ──► Mission Control dashboard
```

## Provider Resilience

Fallback chains defined in `models.json`:

- **Scout**: GPT-5.4 → Gemini 3 Pro (both via OpenClaw/OpenAI-Codex OAuth)
- **Sage**: Opus only via `claude -p` (no fallback — GPT-vs-GPT debate is theater, not adversarial reasoning)
- **Hermes**: GPT-5.4 via OpenAI-Codex OAuth (same auth path as Scout)

Two independent provider paths: OpenAI (Scout + Hermes) and Anthropic (Sage via Max subscription). If OpenAI goes down, Scout falls back to Gemini and Hermes coaching pauses — but Sage is fine. If Anthropic goes down, only Sage is affected.

The `scout_model` and `sage_model` columns in the scorekeeper DB track which model actually ran each debate. This is critical — if Scout falls back from GPT-5.4 to Gemini 3 Pro, that's effectively a different agent, and win-rate stats need to account for it.

## File Structure

```
Trading-Agent-/
├── models.json                    # Fallback chain config
├── RESILIENCE.md                  # Failover behavior doc
├── src/trading_agent/
│   ├── config.py                  # Environment + settings
│   ├── alpaca_client.py           # Alpaca API wrapper
│   ├── risk.py                    # Pre-trade + post-cycle risk checks
│   ├── db.py                      # SQLite trade log
│   ├── notifier.py                # Discord + Telegram
│   ├── strategy.py                # Trade signal generation
│   ├── main.py                    # Trading cycle entry point
│   ├── collector.py               # Market data fetcher
│   ├── technical.py               # SMA, EMA, RSI, MACD (pure Python)
│   ├── consensus.py               # Deterministic decision matrix
│   ├── watchdog.py                # Position monitor + kill switch
│   ├── scorekeeper.py             # Debate logger + Hermes interface
│   ├── learnings.py               # Hermes coaching file reader
│   ├── debate_helpers.py          # CLI bridge for run_debate.sh
│   ├── sizing.py                  # Position sizing + ladder cascade engine
│   └── hermes_guard.py            # Coaching kill-switch (pure Python)
├── scripts/
│   ├── run_debate.sh              # 8-stage debate pipeline
│   ├── run_watchdog.sh            # Watchdog cron wrapper
│   └── run_hermes_check.sh        # Outcome-based Hermes trigger
├── data/
│   ├── market/                    # Daily OHLCV + quotes
│   ├── signals/                   # Debate outputs + consensus
│   ├── state/                     # Kill switch, heartbeat
│   ├── hermes/                    # Coaching briefs, learnings, A/B config
│   ├── trades.db                  # Trade + portfolio log
│   └── scorekeeper.db             # Debate history + outcomes
└── tests/
    ├── test_risk.py               # 37 tests
    ├── test_technical.py          # 18 tests
    ├── test_consensus.py          # 15 tests
    └── test_scorekeeper.py        # 15 tests
```

## Cron Schedule

| Time | What | Script |
|------|------|--------|
| 9:00 AM ET (Mon-Fri) | Morning debate (pre-open thesis) | `DEBATE_MODE=morning run_debate.sh` |
| 12:30 PM ET (Mon-Fri) | Midday debate (check-in) | `DEBATE_MODE=midday run_debate.sh` |
| 3:45 PM ET (Mon-Fri) | Pre-close debate (hold/exit?) | `DEBATE_MODE=preclose run_debate.sh` |
| Every 15 min (market hours) | Watchdog | `run_watchdog.sh` |
| 8:00 PM ET (Mon-Fri) | Check if Hermes should review | `run_hermes_check.sh` |

## Key Design Decisions

1. **Two-model debate over single-model analysis**: adversarial reasoning catches blind spots a single model misses.
2. **Code-enforced consensus, not prompt-enforced**: the decision matrix is Python if/else, not an LLM prompt. Deterministic and auditable.
3. **Multi-turn reasoning (5 turns) over one-shot JSON**: models can use tools, pull data, and reason through multiple steps.
4. **Python stays boring**: no ML in the guardrails. All intelligence lives in the LLM layer (debate) or the coaching layer (Hermes). Python just moves data and enforces hard rules.
5. **Provider-independent**: fallback chains mean no single API outage kills the system. Model columns track which agent actually ran.
6. **Paper trading first**: $100K Alpaca paper account. Real market data, fake money. Prove the system works before risking real capital.
7. **$0/day operating cost**: Claude via Max subscription, GPT via ChatGPT Plus. No per-token API charges.

## Confidence Adjustments

Hermes can write `confidence_adjustments` to `learnings.json`:

```json
{
  "confidence_adjustments": {
    "atlas": -0.15,
    "sage": 0.05
  }
}
```

This is pure arithmetic in the consensus module:
- Scout says 0.75 confidence → adjusted to 0.60 (0.75 - 0.15)
- Sage says 0.55 confidence → adjusted to 0.60 (0.55 + 0.05)

If Scout consistently overestimates his accuracy, Hermes can dial him down. This shifts the decision matrix thresholds without changing any code.

## The Scorekeeper

Every debate is permanently archived in `scorekeeper.db`:

- Scout's position, confidence, full reasoning transcript
- Sage's position, confidence, full reasoning transcript
- Scout's rebuttal position (did he change his mind?)
- Consensus decision
- Which models actually ran (`scout_model`, `sage_model`)
- Whether coaching was active (`brief_injected`, `brief_version`)
- Trade outcome when scored (win/loss/breakeven, actual P&L)
- Whether Hermes has reviewed it

This creates a complete audit trail. We can answer questions like:
- "What's Scout's win rate when Sage disagrees?"
- "Do coached debates outperform uncoached ones?"
- "Did brief v3 improve or regress vs v2?"
- "What's the win rate when Scout changes his mind after Sage's critique?"
