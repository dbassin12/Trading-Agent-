# Trading Agent Pipeline Overview

This document describes the **current live pipeline as implemented in code** in `~/projects/Trading-Agent-` after the split between **debate-only** and **execute-only** workflows.

It is written for another AI or engineer to analyze the system honestly. It only describes behavior that is visible in the current repo.

## 1) System purpose and current architecture

The repo implements a paper-trading workflow that:

- gathers market and portfolio state
- runs a two-model debate (`Scout` vs `Sage`)
- converts that debate into a deterministic consensus signal
- optionally hands that signal to a later execution window
- enforces execution with code-based policy, risk, and broker checks
- logs debate artifacts, execution state, and scorekeeping data

Current architecture is split into two main phases:

1. **Debate phase**
   - Main entrypoint: `scripts/run_debate.sh`
   - Produces debate artifacts and `data/signals/consensus.json`
   - Usually does **not** execute trades immediately

2. **Execution phase**
   - Main entrypoint: `scripts/run_execute_latest.sh`
   - Reads the latest saved consensus artifact
   - Validates freshness/mode/execution status/market state
   - Places the paper order if all checks pass

Supporting layers include:

- **Market collection**: `src/trading_agent/collector.py`
- **Technicals**: `src/trading_agent/technical.py`
- **Market research / candidate ranking**: `src/trading_agent/market_research.py`
- **Consensus logic**: `src/trading_agent/consensus.py`
- **Execution logic**: `src/trading_agent/execute_consensus.py`
- **Policy / capital deployment**: `src/trading_agent/policy.py`
- **Risk checks**: `src/trading_agent/risk.py`
- **Scorekeeping**: `src/trading_agent/scorekeeper.py`
- **Debate prompt helpers / exports**: `src/trading_agent/debate_helpers.py`
- **Hermes coaching guard**: `src/trading_agent/hermes_guard.py`

## 2) The split debate/execute redesign

The current design intentionally separates **signal generation** from **signal execution**.

## 2A) What was going wrong before, and why the bot was not trading

Before the recent fixes, the system had **three different problems** that all pushed it toward `hold`.

### Problem 1: capital deployment pressure existed, but mostly as prompt text

The bot did know when the portfolio was badly underinvested.

That logic was being computed in code and injected into the debate prompt, including things like:

- cash %
- invested %
- minimum cash reserve
- target invested floor
- deployment posture (`UNDERINVESTED` vs `ON TARGET`)
- deployment bias (`deploy`, `watchful_deploy`, etc.)

But for a while, that mostly changed **how the prompt was worded**, not how final execution decisions were made.

In practice that meant:

- Scout and Sage could *see* underinvestment pressure
- but if the final debate still drifted to `hold`, there was no strong deterministic code path forcing that pressure to matter much

This made the portfolio-aware context real, but often too soft.

### Problem 2: candidate generation was too weak / fallback-heavy

The earlier pipeline also had an upstream problem: the long-entry board was too often weak, empty, or fallback-based.

Contributing causes included:

- scan/ranking thresholds that often produced no setup-ready ideas
- earlier scan behavior that did not always gather enough useful history/context for ranking
- frequent degradation into fallback / watchlist behavior instead of a convincing ranked board

When the candidate board is weak, both models have an easy path to say:

- the regime may be okay
- the portfolio may be underinvested
- **but there is still no clean entry right now**

That predictably produces `hold`.

### Problem 3: consensus had a real bug

There was also a plain logic bug in `src/trading_agent/consensus.py`.

The old consensus handling treated this case incorrectly:

- both final models agreed on `buy` or `sell`
- but their average confidence was not above the old full-size threshold

Instead of sizing down, the code could fall through to the generic disagreement branch and produce nonsense like:

- `GPT=buy, Claude=buy — no trade`

That was not strategy. That was a bug.

This was one of the main reasons the system could appear to "still not trade" even after the debate started surfacing buys.

### Concrete historical pattern

The earlier non-trading behavior was usually some combination of:

1. **weak candidate board** → models stayed cautious
2. **underinvestment context lived partly in prompt guidance** → not strong enough by itself
3. **consensus bug** → medium-confidence agreed buys could still collapse into `hold`
4. **market-hours checks** → even valid trade signals would skip execution if the market was closed

### What changed

The recent changes addressed those failures in layers:

- expanded the broader scan universe and fallback universe
- added deployment buckets like bonds, gold, oil, index, and blue-chip names
- made underinvestment affect actual candidate selection/ranking more directly
- added a limited deployment-aware consensus override for buy-vs-hold disagreements
- fixed the consensus bug so agreed medium-confidence `buy`/`sell` outcomes can become **reduced-size trades** instead of fake disagreement holds
- split the pipeline into **debate-only** and **execute-only** windows so premarket thinking and market-hours action are no longer tangled together

### What is still unresolved

Even after the fixes, the system can still legitimately hold.

That is expected when:

- both models agree the setup is not clean enough
- confidence is too weak
- the signal expires before its execution window
- the market is closed
- policy/risk checks block the trade

So the honest current state is:

- some old non-trading behavior was **bad design / weak upstream signal generation / one real consensus bug**
- some current non-trading outcomes are now **legitimate strategy behavior**

### Debate-only workflow

`run_debate.sh` now primarily does:

- guard/coaching checks
- market + portfolio context gathering
- Scout/Sage debate
- deterministic consensus generation
- scorekeeper logging
- execution handoff decision

By default it ends after writing the latest consensus artifact.

### Execute-only workflow

`run_execute_latest.sh` does **not** rerun the debate. It only:

- reads `data/signals/consensus.json`
- checks whether that signal is still valid for the current execution window
- submits the order if allowed
- writes execution metadata back onto the consensus artifact

### Why this matters

This split gives the system:

- a cleaner audit trail between analysis and action
- mode-based freshness enforcement
- a hard barrier against accidental re-debate at execution time
- a way to schedule analysis slightly before execution

## 3) Current schedule

The current cron template is `scripts/cron-entries.txt`.

### Debate-only windows

- **8:45 AM ET** — `DEBATE_MODE=premarket`
- **12:30 PM ET** — `DEBATE_MODE=midday`
- **3:30 PM ET** — `DEBATE_MODE=preclose`
- **3:55 PM ET** — `DEBATE_MODE=eod`

Implemented in:

- `scripts/cron-entries.txt`
- `scripts/run_debate.sh`

### Execute-only windows

- **9:35 AM ET** — `EXECUTION_MODE=premarket`
- **12:35 PM ET** — `EXECUTION_MODE=midday`
- **3:35 PM ET** — `EXECUTION_MODE=preclose`
- **3:58 PM ET** — `EXECUTION_MODE=eod`

Implemented in:

- `scripts/cron-entries.txt`
- `scripts/run_execute_latest.sh`

## 4) End-to-end flow of `scripts/run_debate.sh`

`run_debate.sh` is the main orchestrator for the debate pipeline.

### Stage 0: guard

Files:

- `scripts/run_debate.sh`
- `src/trading_agent/hermes_guard.py`

What happens:

- checks the global trading kill switch in `data/state/kill_switch.json`
- if active and recent, the whole cycle is skipped
- may run a lightweight recovery probe for the kill switch
- runs the Hermes coaching guard before brief injection
- Hermes guard can return statuses like `ok`, `warning`, `disabled`, `insufficient_data`, or `recovered`
- Hermes coaching briefs can also be disabled via `data/hermes/hermes_kill_switch.json`

Important distinction:

- this guard mostly governs **pipeline health / coaching behavior**, not trade direction
- actual trade blocking still also happens later in consensus/execution/risk/policy layers

### Brief injection decision

Files:

- `scripts/run_debate.sh`
- `src/trading_agent/learnings.py`
- `src/trading_agent/debate_helpers.py`

What happens:

- decides whether to inject Hermes coaching briefs into Scout/Sage prompts
- reads A/B config from `data/hermes/ab_config.json` if present
- may inject:
  - `data/hermes/atlas_brief.md`
  - `data/hermes/sage_brief.md`
- tracks `brief_injected` and `brief_version` for scorekeeping

### Stage 1: data collection

Files:

- `src/trading_agent/collector.py`
- `src/trading_agent/alpaca_client.py`
- `src/trading_agent/market_research.py`

What happens:

- loads live account/positions if available
- scans a broader universe from `SCAN_UNIVERSE`
- ranks candidates via `generate_market_research(...)`
- falls back to deployment watchlist symbols if scan/ranking fails
- collects bars and latest quotes for the active symbol set
- optionally pulls Mission Control research from `http://localhost:7777/api/trading/research`
- saves the market snapshot to `data/market/YYYY-MM-DD.json`

Artifacts include:

- `bars`
- `quotes`
- optional `research`
- `market_research`
- `market_regime`

### Stage 2: technicals

Files:

- `src/trading_agent/technical.py`

What happens:

- computes indicators per symbol from the saved market bars
- includes SMA, RSI, MACD, volume context, and derived textual signals
- saves results to `data/signals/technical.json`

### Stage 3: Scout analysis

Files:

- `scripts/run_debate.sh`
- `models.json`
- `scripts/_openclaw_extract.py`

What happens:

- builds a multi-turn prompt for `Scout`
- prompt includes:
  - recent bars and quotes
  - technical indicators
  - research candidates
  - long-entry candidate board
  - market regime
  - policy constraints
  - optional Hermes brief context
- Scout is run through a fallback chain defined in `models.json`
- current script supports running Scout either through OpenClaw or Claude CLI wrappers, depending on model config
- raw output is saved, then a JSON conclusion is extracted into `data/signals/gpt_analysis.json`

Other artifacts:

- `data/signals/atlas_raw.txt`
- `data/signals/atlas_full_reasoning.txt`

### Stage 4: Sage / Opus critique

Files:

- `scripts/run_debate.sh`
- `models.json`

What happens:

- builds a risk-focused critique prompt for `Sage`
- Sage reads Scout’s structured position and full reasoning
- Sage also receives technicals, candidate board, regime, and policy context
- Sage currently runs as a single configured model path, with no fallback by design in the script
- result is extracted into `data/signals/claude_analysis.json`

Other artifacts:

- `data/signals/sage_raw.txt`
- `data/signals/sage_full_reasoning.txt`

### Stage 5: Scout rebuttal

Files:

- `scripts/run_debate.sh`

What happens:

- Scout reads Sage’s critique
- may defend or change its thesis
- final Scout position is extracted into `data/signals/gpt_rebuttal.json`

Other artifacts:

- `data/signals/rebuttal_raw.txt`
- `data/signals/atlas_rebuttal_reasoning.txt`

### Stage 6: consensus

Files:

- `src/trading_agent/consensus.py`

What happens:

- loads:
  - `gpt_analysis.json`
  - `claude_analysis.json`
  - `gpt_rebuttal.json`
- checks kill switch state from `data/state/kill_switch.json`
- optionally applies Hermes confidence adjustments from `data/hermes/learnings.json`
- optionally loads live capital deployment context and deployment candidates
- builds deterministic `ConsensusDecision`
- writes `data/signals/consensus.json`

### Stage 7: scorekeeper / export

Files:

- `src/trading_agent/debate_helpers.py`
- `src/trading_agent/scorekeeper.py`
- `src/trading_agent/learnings.py`

What happens:

- logs the debate into `data/scorekeeper.db`
- records scout/sage models, brief injection state, and full reasoning transcripts
- immediately marks `hold` and `blocked` outcomes as `no_trade`
- exports track-record material for Hermes review

### Stage 8: execution handoff decision

Files:

- `scripts/run_debate.sh`
- `src/trading_agent/execute_consensus.py`

Default behavior now:

- if consensus says `trade`, the signal is **recorded for a later execution window**
- if consensus says `hold` or `blocked`, no handoff is needed

Optional behavior:

- if `RUN_EXECUTION=1`, `run_debate.sh` can still call `python -m trading_agent.execute_consensus`
- but the current cron template is explicitly debate-only for debate jobs

So the honest current default is:

- **debate creates the latest consensus signal**
- **execution happens later in execute-only jobs**

## 5) End-to-end flow of `scripts/run_execute_latest.sh` / `src/trading_agent/execute_consensus.py`

### `scripts/run_execute_latest.sh`

This is a thin wrapper that:

- activates the venv
- requires `EXECUTION_MODE` (or positional mode arg)
- logs to `data/logs/execute-<mode>-YYYY-MM-DD-HHMM.log`
- runs:
  - `python -m trading_agent.execute_consensus --mode "$EXECUTION_MODE" data/signals/consensus.json`
- sends a failure notification if the script exits non-zero

### `execute_consensus.py`

This is the actual execution engine.

High-level flow:

1. load the consensus payload
2. validate execution guardrails
3. if valid, connect to Alpaca / DB / policy / risk layers
4. check market-open state
5. snapshot account/positions/P&L
6. run post-cycle risk checks
7. run strategy-policy checks for the requested side
8. resolve order size
9. submit market order
10. log trade + notify + mark signal as executed

## 6) Consensus logic at a high level

Implemented in `src/trading_agent/consensus.py`.

### Core logic

- **agreed buy/sell, high confidence**
  - if final Scout and Sage actions match on `buy` or `sell`
  - and average confidence is `> 0.6`
  - result: `trade` at **full size** (`size_multiplier = 1.0`)

- **agreed buy/sell, medium confidence**
  - if final Scout and Sage actions match on `buy` or `sell`
  - and average confidence is `>= 0.5`
  - result: `trade` at **reduced size** (`size_multiplier = 0.5`)

- **agreed hold**
  - result: `hold`

- **buy-vs-hold deployment override**
  - if one side is `buy` and the other is `hold`
  - and the portfolio is flagged underinvested
  - and the buy idea is inside approved deployment candidates
  - consensus may still return a small `buy`
  - current override sizing is small (`0.15`, `0.20`, or `0.25`) depending on deployment bias

- **true disagreement**
  - result: `hold`

### Additional rules

- if either final confidence is below `0.4`, consensus becomes `hold`
- if Scout’s rebuttal converges to Sage’s action, consensus can return a reduced-size trade (`0.5x`) or hold if that converged action is hold
- if the kill switch is active, consensus becomes `blocked`

## 7) Capital deployment logic at a high level

Implemented in `src/trading_agent/policy.py` and used both in prompt context and consensus.

Purpose:

- treat excess cash drag as a real portfolio issue
- without forcing trades or bypassing policy/risk rules

What it measures:

- equity
- cash
- invested value
- cash %
- invested %
- minimum cash reserve
- target invested floor by market regime
- deployment gap
- deployment bias

Current targets in code:

- baseline minimum cash reserve: **30%**
- target invested floor:
  - `risk_off`: **35%**
  - `unknown`: **40%**
  - `chop`: **50%**
  - otherwise: **60%**

Bias outcomes include:

- `balanced`
- `nudge_deploy`
- `deploy`
- `watchful_deploy`

How it is used now:

- shown to Scout/Sage in the debate prompt
- used by consensus for the buy-vs-hold deployment override
- published into downstream portfolio context via sync logic

## 8) Expanded universe and fallback buckets

Implemented mainly in:

- `src/trading_agent/market_research.py`
- `src/trading_agent/collector.py`
- `src/trading_agent/debate_helpers.py`

### Broader scan universe

The system no longer debates only a tiny legacy watchlist. It scans a larger liquid universe including:

- index ETFs
- sector ETFs
- large-cap tech
- financials
- energy
- defensives
- bond ETFs
- gold
- oil

Examples from `SCAN_UNIVERSE`:

- `SPY`, `QQQ`, `IWM`, `SMH`, `XLF`, `XLE`, `XLV`
- `AAPL`, `MSFT`, `NVDA`, `AMD`, `AMZN`, `META`, `GOOGL`, `TSLA`
- `JPM`, `XOM`, `UNH`, `COST`, `CRM`
- `DIA`, `VTI`, `TLT`, `IEF`, `SGOV`, `GLD`, `USO`, `JNJ`, `PG`, `CVX`

### Fallback deployment buckets

The code explicitly groups fallback ideas into buckets such as:

- **bonds**: `TLT`, `IEF`, `SGOV`
- **gold**: `GLD`
- **oil**: `USO`, `XLE`, `XOM`, `CVX`
- **index**: `SPY`, `QQQ`, `IWM`, `DIA`, `VTI`
- **blue chip**: `AAPL`, `MSFT`, `AMZN`, `GOOGL`, `META`, `JPM`, `JNJ`, `PG`, `COST`, `UNH`

How this is used:

- if the ranked long board is weak but the portfolio is underinvested, the prompt explicitly tells the debate to compare fallback ideas across these buckets before defaulting to hold
- the collector falls back to `DEPLOYMENT_FALLBACK_SYMBOLS` if market scanning/ranking fails

## 9) Signal metadata fields

Built in `src/trading_agent/consensus.py`, enforced in `src/trading_agent/execute_consensus.py`.

`data/signals/consensus.json` includes these metadata fields:

- **`signal_id`**
  - unique identifier for the signal
  - format includes mode, timestamp, symbol, side, and a short random suffix

- **`mode`**
  - normalized time-window label
  - one of: `premarket`, `midday`, `preclose`, `eod`
  - used for execution-window matching

- **`decided_at`**
  - ISO timestamp for when the consensus signal was generated
  - anchor time for freshness logic

- **`expires_at`**
  - ISO timestamp after which execution should refuse the signal
  - current expiry windows in code:
    - `premarket`: 50 minutes
    - `midday`: 5 minutes
    - `preclose`: 5 minutes
    - `eod`: 3 minutes

- **`executed_at`**
  - null until an order is actually submitted
  - once set, execute-only flow should skip re-execution

- **`executed_order_id`**
  - null until an order is submitted
  - stores the broker order id after execution

## 10) Safety and guardrails

### Freshness

Implemented in `validate_execution_guardrails(...)` in `src/trading_agent/execute_consensus.py`.

- execution refuses expired signals
- `expires_at` must not be earlier than `decided_at`

### Mode matching

Also in `validate_execution_guardrails(...)`.

- execution window mode must match the signal mode
- e.g. a `midday` execution job should skip a `premarket` signal

### Execution lock / duplicate prevention

Also in `validate_execution_guardrails(...)` and `mark_signal_executed(...)`.

- if `executed_at` or `executed_order_id` already exists, execution skips the signal
- after submission, the consensus file is updated with execution metadata

### Market-open check

Implemented in `execute_consensus_trade(...)`.

- calls `client.is_market_open()`
- if market is closed, execution is skipped even if the signal is otherwise valid

### Policy checks

Implemented in `src/trading_agent/policy.py` and used in `execute_consensus.py`.

Current stock policy posture:

- stock buys: allowed by default conservative policy
- stock sells: only allowed to close existing long shares
- naked short stock: blocked
- uncovered options: blocked
- covered calls: blocked unless policy conditions are satisfied

### Risk checks

Implemented in `src/trading_agent/risk.py` and used in `execute_consensus.py`.

Current code-enforced limits:

- max position size: **10%** of equity
- minimum post-trade cash reserve in `pre_trade_check`: **10%**
- day-trade count limit: **3**
- daily drawdown kill switch: **3%**
- weekly drawdown kill switch: **7%**
- total drawdown kill switch: **15%**
- consecutive loss pause: **3**

### Pipeline / coaching kill switches

Implemented in:

- `scripts/run_debate.sh`
- `src/trading_agent/hermes_guard.py`
- `src/trading_agent/consensus.py`

There are two related but distinct concepts:

- **global trading kill switch** in `data/state/kill_switch.json`
  - can block consensus or skip the debate cycle
- **Hermes coaching kill switch** in `data/hermes/hermes_kill_switch.json`
  - disables brief injection when coaching appears to underperform

## 11) Key file map

### Scheduling and orchestration

- `scripts/cron-entries.txt` — current cron template for debate-only and execute-only jobs
- `scripts/run_debate.sh` — main debate orchestrator
- `scripts/run_execute_latest.sh` — execute-only wrapper for the latest consensus signal
- `scripts/run_watchdog.sh` — watchdog wrapper
- `scripts/run_hermes_check.sh` — Hermes review trigger wrapper

### Debate pipeline

- `src/trading_agent/collector.py` — market/account/research collection
- `src/trading_agent/technical.py` — indicator generation
- `src/trading_agent/debate_helpers.py` — prompt-context builders, debate logging, export helpers
- `src/trading_agent/consensus.py` — deterministic consensus engine and signal metadata generation
- `src/trading_agent/hermes_guard.py` — coaching guard / kill-switch logic
- `src/trading_agent/learnings.py` — Hermes brief + learnings integration
- `models.json` — Scout/Sage model routing config used by the shell script

### Execution and brokerage

- `src/trading_agent/execute_consensus.py` — execution guardrails and order submission
- `src/trading_agent/alpaca_client.py` — Alpaca wrapper
- `src/trading_agent/policy.py` — permission checks and capital deployment logic
- `src/trading_agent/risk.py` — pre-trade and post-cycle risk enforcement
- `src/trading_agent/db.py` — SQLite logging for trades, snapshots, risk events
- `src/trading_agent/notifier.py` — formatted trade/error notifications
- `src/trading_agent/sync_portfolio.py` — downstream portfolio publication/sync path

### Research and candidate selection

- `src/trading_agent/market_research.py` — universe scan, regime detection, ranking, deployment buckets
- `src/trading_agent/strategy.py` — legacy watchlist / strategy constants used by collector and prompt helpers

### Evaluation and memory

- `src/trading_agent/scorekeeper.py` — debate logging and later outcome scoring
- `data/scorekeeper.db` — SQLite debate history
- `data/hermes/` — Hermes briefs, learnings, A/B config, coaching kill-switch state
- `data/signals/` — debate + consensus artifacts
- `data/market/` — saved market snapshots
- `data/state/` — global trading kill-switch state

## 12) Bottom line

The current system is **not** a generic loop that debates and immediately trades every time. The important redesign is:

- **debate jobs analyze and write a structured consensus signal**
- **execute jobs later read that signal and decide whether it is still safe and valid to place**

That split is real in the code today, and most of the current pipeline is organized around preserving that separation.

## 13) Companion doc for caveats, issues, fixes, and review history

The concise explanation of why the bot historically failed to trade remains in [Section 2A](#2a-what-was-going-wrong-before-and-why-the-bot-was-not-trading).

For the heavier review material — known caveats, suggested follow-up questions, code-review issue tracking, and implementation-status history — see [`PIPELINE_ISSUES_AND_FIXES.md`](./PIPELINE_ISSUES_AND_FIXES.md).

That companion doc is the better place for audit trails and change-history details; this overview stays focused on the live architecture and pipeline behavior.