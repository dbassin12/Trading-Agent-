# Trading Agent

Autonomous AI trading bot connecting Claude to Alpaca Markets. Paper trading first, live later.

> **Start here → [docs/pipeline.html](docs/pipeline.html)** is the canonical
> visual atlas of the whole system: pipeline diagram, cron schedule, ladder
> cascade, and current flag state. Open it locally with `open docs/pipeline.html`
> from the project root. Everything below is source-of-truth detail; the atlas
> is the map.

## Setup

```bash
# 1. Run setup script
bash scripts/setup.sh

# 2. Copy and fill in your API keys
cp .env.example .env
# Edit .env with your Alpaca paper trading keys from https://app.alpaca.markets

# 3. Activate and run
source .venv/bin/activate
python -m trading_agent.main
```

## Architecture

```
src/trading_agent/
  config.py        — Environment config loader
  alpaca_client.py — Thin wrapper around alpaca-py
  risk.py          — Code-enforced risk guardrails (position limits, drawdown kill switches, PDT)
  strategy.py      — Trading strategy (Phase 1: stub)
  market_research.py — Broad-universe scan + candidate ranking for debate input
  policy.py        — Strategy policy / instrument-permission checks + capital deployment posture
  covered_calls.py — Covered-call eligibility + planning-only v1
  db.py            — SQLite trade/snapshot logging
  notifier.py      — Discord + Telegram alerts
  main.py          — 30-min trading cycle orchestrator
```

## Covered-call v1

- Planning module: `src/trading_agent/covered_calls.py`
- Detects whether current stock positions are eligible for covered calls (`100` long shares = `1` contract)
- Produces a planning object for an eligible position using a simple policy:
  - DTE window
  - target OTM percent band
  - minimum premium per share
- Can now fetch a **live Alpaca call chain** for an eligible symbol through `AlpacaClient.get_live_option_chain(...)`, normalize it, and run real candidate selection with `build_live_covered_call_plan(...)`
- Uses Alpaca contract metadata + Alpaca option snapshots (currently the `indicative` feed in this repo) and returns a clean blocker if that data path is unavailable
- Stays honest when nothing is eligible or no contract matches policy: returns a blocked/no-op style result
- Can now attempt a **paper covered-call submission** for an eligible plan via `submit_live_covered_call_order(...)` / `python -m trading_agent.covered_calls submit --symbol AAPL`
- Refuses submission when planning is blocked, no candidate contract exists, or eligible long shares are insufficient
- `sync_portfolio.py` now publishes both:
  - `covered_calls` readiness summary
  - `covered_call_live_plans` planning output, which cleanly skips chain fetches for sub-100-share positions

### Live inspection command

```bash
source .venv/bin/activate
python -m trading_agent.covered_calls
python -m trading_agent.covered_calls submit --symbol SPY
```

The first command prints the current Alpaca-backed covered-call planning snapshot for the account's live positions. The second attempts submission for one symbol, but only after re-checking that the position is eligible and a candidate contract was planned. If no position is eligible yet, it returns a clean blocker instead of pretending an order was placed.

## Strategy policy / instrument-permission v1

- Module: `src/trading_agent/policy.py`
- Purpose: explicit, inspectable permission checks for what the bot is allowed to trade right now.
- Current default posture:
  - stock buy: allowed
  - stock sell to close existing long: allowed
  - naked short stock: blocked
  - covered calls: blocked unless there are at least `100` long shares **and** the available market regime is not `unknown` / `risk_off`
  - uncovered options: blocked
- Inputs considered in v1:
  - current positions / holdings
  - latest saved `market_regime` snapshot if available from `data/market/*.json`
  - conservative defaults when regime data is missing
- Current integrations:
  - `execute_consensus.py` now attaches a `policy` decision to stock execution results and blocks disallowed stock trades before order submission
  - `covered_calls.py` now re-checks policy before live covered-call submission and returns an explicit policy blocker when regime/holdings do not permit the trade

## Capital deployment policy v1

- Module: `src/trading_agent/policy.py` via `CapitalDeploymentPolicy`
- Purpose: treat underdeployment / cash drag as an explicit portfolio posture problem without forcing trades.
- What it measures:
  - cash and invested exposure (both as fractions of equity)
  - target invested floor by regime — see [GUARDRAILS.md](GUARDRAILS.md) for the live values
  - baseline minimum cash reserve — see [GUARDRAILS.md](GUARDRAILS.md)
  - optional per-regime cash-reserve adjustments (also in [GUARDRAILS.md](GUARDRAILS.md))
  - deployment gap and bias summary
- Behavior:
  - the baseline cash reserve is honored before any market-condition adjustment
  - if invested exposure is below the current regime floor, the portfolio is marked `UNDERINVESTED`
  - the debate prompt now tells Scout/Sage that excess cash drag is a real issue, while still saying not to force trades or bypass policy/risk controls
  - `sync_portfolio.py` now publishes a `capital_deployment` block in the live portfolio snapshot for downstream visibility

## Debate market research flow

- `collector.py` now starts with a broader scan universe of liquid ETFs + large-cap stocks, not just the legacy 5-name watchlist.
- `market_research.py` ranks that universe using measurable signals only: 5/10/20-day momentum, price vs SMA20/SMA50, MACD histogram, RSI posture, 20-day volume/dollar-volume filters, and distance from the 20-day high.
- Long-entry strategy v1 now converts that scan into an explicit candidate board with:
  - `setup_type` (`breakout`, `pullback`, `trend`, or `watch`)
  - `long_score` and `tier` (`tier_1` / `tier_2` / `tier_3`)
  - `setup_ready` plus an `entry_trigger` string so Scout sees what would justify an actual buy
  - `passed_filters` / `failed_filters` so the debate can tell strong names from almost-there names
- The collector keeps the legacy watchlist as a fallback and safety net, then merges in the top-ranked scan candidates for the actual bar/quote pull.
- Saved market snapshots now include both `market_research` and `long_entry_strategy` context so the debate prompt can see which names were surfaced, why they ranked, and whether they are buy-ready vs watch-only.
- `run_debate.sh` now injects a dedicated `Long-entry candidate board` into Scout, Sage, and the rebuttal stage, instead of making them infer buy setups from raw JSON alone.
- If the scan fails or finds nothing tradable, the pipeline degrades gracefully back to the old watchlist instead of breaking the debate run.

## Risk Management (code-enforced, not prompt-enforced)

All numeric limits — position size caps, daily / weekly / total drawdown kill
switches, consecutive-loss pause — live in `src/trading_agent/policy_constants.py`
and are rendered into [GUARDRAILS.md](GUARDRAILS.md). PDT protection: max 3
day trades per 5 business days (Alpaca-enforced).

## Tests

```bash
source .venv/bin/activate
pytest tests/ -v
```

## Cron (market hours, ET)

```
30 9 * * 1-5      scripts/run_cycle.sh
0,30 10-15 * * 1-5  scripts/run_cycle.sh
```

## Status — 2026-04-15

The biggest design weakness of this system — collapsing the whole candidate
board into one debated symbol and reflexively holding when conviction is
weak — has been addressed in code on branch `ladder-cascade-phase-0`.

- **Phase 0 (`c63c81a`)** — replaced the brittle regex JSON extractor in
  `scripts/run_debate.sh` with a brace-balanced `json.JSONDecoder.raw_decode`
  parser ([scripts/_extract_json.py](scripts/_extract_json.py)). Pure
  robustness fix, no behavior change.
- **Phase 1 (`b1cc755`)** — the cascade itself. Scout/Sage/Rebuttal prompts
  now emit `ranked_alternatives`, consensus merges them sage-first into a
  candidate ladder, and `decide_size` walks the ladder at the three
  hold-return sites before defaulting to hold. Stricter thresholds
  (`LADDER_MIN_AVG=0.55`, bucket-diversity penalty, 5-step circuit breaker)
  keep low-conviction fallbacks from sneaking in.
- **Feature flag**: `LADDER_CASCADE` env var — `unset` (off, default),
  `shadow` (logs only, no behavior change), `1` (active).
- **Behavior in production**: unchanged until the flag is set. Tests:
  288/288 pass.

For full rollout protocol, promotion criteria, and what's next, see
[HANDOFF_LADDER_CASCADE.md](HANDOFF_LADDER_CASCADE.md) and
[STATUS.md](STATUS.md).

## Status — 2026-04-13

### What changed today

- Fixed the Alpaca recent-orders fetch bug in commit `3ada474` (`Fix Alpaca recent orders request`).
- `get_recent_orders` now calls `GetOrdersRequest(status=QueryOrderStatus.ALL, limit=limit)`.
- Added a regression test in `tests/test_alpaca_client.py` so the recent-orders path stays covered.
- Patched the debate execution path so Stage 8 no longer calls the unrelated SPY stub in `main.py`.
- Added `src/trading_agent/execute_consensus.py` so consensus output now drives paper execution honestly.
- Rewired `scripts/run_debate.sh` to call `python -m trading_agent.execute_consensus "$SIGNALS_DIR/consensus.json"` when consensus says `trade`.
- Added `tests/test_execute_consensus.py` to prevent the old dishonest wiring from creeping back in.
- Added `src/trading_agent/market_research.py` for a tight v1 candidate-generation layer.
- Rewired `collector.py` to scan a broader liquid universe, rank candidates, and gracefully fall back to the legacy watchlist if the scan fails.
- Updated `scripts/run_debate.sh` so Scout and Sage both receive a `Research candidates` section in the debate context.
- Added `tests/test_market_research.py` covering ranking, fallback behavior, collector integration, and prompt wiring.
- Added a tight v1 `market_regime` layer so the bot can classify the tape (`risk_on`, `risk_off`, `trend`, `chop`, or fallback `unknown`) before debate.
- Updated debate prompts so Scout, Sage, and the rebuttal stage all receive explicit `Market regime` context.
- Patched sell execution so the bot now refuses illegal naked fractional short sells and only allows `sell` to close an existing long position using share quantity.
- Re-ran `tests/test_execute_consensus.py` after the sell-path fix: **5 passed**.
- Added a dynamic strategy-policy prompt layer so Scout/Sage now see live portfolio and policy constraints before proposing trades.
- The debate prompt now explicitly includes things like current long shares, naked short stock blocked, uncovered options blocked, and per-symbol sell / covered-call permissions.
- Added a long-entry strategy v1 board to the debate prompts so Scout/Sage can see ranked long setups, setup type, tier, and entry triggers instead of only raw research blobs.
- Added capital deployment policy v1 so the bot now treats underdeployment and cash drag as real portfolio issues instead of assuming high cash is automatically safe.
- Capital deployment policy now surfaces a baseline cash reserve + per-regime adjustments (see [GUARDRAILS.md](GUARDRAILS.md) for the live values).

### Latest debate runs

- Midday debate log: `data/logs/debate-2026-04-13-1142.log`
- Midday result: **HOLD on MSFT**
- Midday consensus: Scout `hold` at 0.65, Sage `hold` at 0.62, convergence `gpt_converged`
- Midday rationale: "GPT converged to hold (confidence GPT=0.65, Claude=0.62)"
- Midday execution outcome: **no trade was placed**, because the actual debate result was HOLD

- Preclose debate log: `data/logs/debate-2026-04-13-1224.log`
- Preclose result: **TRADE on MSFT (sell)**
- Preclose consensus: Scout `sell` at 0.69, Sage `sell` at 0.68, convergence `agreed`
- Preclose rationale: "Both agree: sell (avg confidence 0.69)"
- Preclose execution outcome at first: **order failed** with Alpaca error `fractional orders cannot be sold short`
- After the sell-path fix, re-running the same consensus locally now returns: `Cannot sell MSFT: no existing long position to close; refusing illegal fractional short sell`
- That is the correct honest behavior for the current paper book, because we do not hold any MSFT shares to sell

- Post-policy-alignment midday log: `data/logs/debate-2026-04-13-1423.log`
- Post-policy-alignment result: **HOLD**
- Post-policy-alignment consensus: Scout `hold` at 0.58, Sage `hold` at 0.55, convergence `agreed`
- Post-policy-alignment execution outcome: **no trade was placed**
- The prompt now included live strategy-policy constraints before the debate, including: `SPY: 2.0 shares long`, `Naked short stock: BLOCKED`, `Uncovered options: BLOCKED`, and `MSFT: stock sell BLOCKED`

- Post-long-entry-strategy preclose log: `data/logs/debate-2026-04-13-1447.log`
- Post-long-entry-strategy result: **HOLD**
- Post-long-entry-strategy consensus: Scout `hold` at 0.56, Sage `hold` at 0.55, convergence `agreed`
- Post-long-entry-strategy execution outcome: **no trade was placed**
- The long-entry prompt board for this run said: `Strategy status: standby` and `No setup-ready long entries yet; keep ranked names in debate context but allow hold until a clean trigger appears.`

- Post-capital-deployment-policy midday log: `data/logs/debate-2026-04-13-1512.log`
- Post-capital-deployment-policy result: **HOLD**
- Post-capital-deployment-policy consensus: Scout `hold` at 0.57, Sage `hold` at 0.55, convergence `gpt_converged`
- Post-capital-deployment-policy execution outcome: **no trade was placed**
- (historical) The prompt now explicitly framed underdeployment as a live issue: `Cash: $98,640.67 (98.6%)`, `Minimum cash reserve: 30.0%`, `Target invested floor: 40.0%`, `Deployment posture: UNDERINVESTED`, and `Deployment bias: deploy`. Numbers shown here are the state on 2026-04-13; current thresholds live in [GUARDRAILS.md](GUARDRAILS.md).

### Research layer status

- The new market research layer is live and scanned a broader 20-name liquid universe.
- On the latest run, `data/market/2026-04-13.json` recorded `market_research.status = "fallback"` with summary: `"No qualifying scan candidates; falling back to legacy watchlist. Regime: Regime unavailable: insufficient market history in the scan universe."`
- So the new research path is operational, but today it did **not** surface better candidates than the legacy list.
- The new regime layer is also live, but the current saved artifact is still reporting `market_regime.label = "unknown"` because the regime detector did not yet have enough eligible scan history in this run.
- Practical takeaway: candidate discovery and regime classification are now wired into the pipeline, but the current scoring/eligibility thresholds still need tuning before they start surfacing better names and cleaner tape labels in live runs.

### Manual paper execution test

- Existing paper position confirmed: `SPY qty 1` bought at `679.68`
- Forced manual paper buy placed to test brokerage plumbing: **1 more share of SPY**
- Manual test order ID: `29201e11-eb22-4739-b4b7-bd6aa8d695df`
- Result after fill: `SPY qty 2`, average entry `679.665`, cash `98640.67`
- This proves Alpaca paper execution works, but it is **separate** from proving the debate pipeline can generate and execute its own real trade signal

### Current thinking

- This is still **paper trading**, not real-money deployment.
- (observed) Sitting 100% cash in the paper portfolio forever is not a useful success condition; we do need the system to deploy some paper capital and manage it.
- But forcing random trades through the debate layer is still bad validation. The right target is: a genuine debate `trade` signal should flow through consensus, risk checks, execution, logging, and Mission Control without any fake shortcuts.
- The manual SPY buy proved the Alpaca brokerage pipe works.
- The honest execution fix means the next genuine debate `trade` signal should now execute the debated symbol/side instead of the old `$5 SPY` stub.
- Practical stance: keep the system live today, watch the scheduled debates, and use the next real trade signal as the full end-to-end validation moment.
