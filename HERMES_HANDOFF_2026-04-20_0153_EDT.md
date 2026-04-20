# Hermes Handoff — 2026-04-20 01:53 EDT (Monday pre-market)

_Continues from [`HANDOFF_2026-04-19_ADVENTUROUS_SWING_PHASE_1.md`](HANDOFF_2026-04-19_ADVENTUROUS_SWING_PHASE_1.md)._
_Branch: `ladder-cascade-phase-0` (no new branch). Test status: **439 passing** (was 434)._

## TL;DR

Tonight added the missing piece of Part A5 — trailing-stop attachment now happens automatically on every BUY fill in the normal `execute_consensus.py` path, not just inside `force_deploy.py`. Five new tests cover the qty-known / qty-deferred / sell-skipped / attach-failed branches. Then we fired a fresh premarket debate at 01:47 EDT to validate the chain end-to-end: Sage + Scout converged on **JPM BUY** (reduced size, conv 0.57), Hermes Opus generated and pushed the operator explanation to telegram, Mission Control's filesystem reader picks it up automatically.

**force_deploy was NOT fired**. The Monday 9:32 AM cron is also NOT installed. Operator decision pending — see "Open decisions" below.

## State snapshot (01:53 EDT)

| Field | Value |
|---|---|
| Environment | paper (`ALPACA_PAPER=1`) |
| Equity | **$100,492.40** |
| Cash | $43,444.29 (43.2%) |
| Invested | $57,048.11 (56.8%) |
| Positions | NVDA 25.0%, GOOGL 15.3%, META 10.0%, SPY 6.4% (operator) |
| Latest consensus | `data/signals/consensus.json` decided 01:47 EDT — **JPM BUY** (gpt 0.58 / claude 0.56), ladder = MSFT(0.52) → AAPL(0.38) → AMZN(0.25 hold) |
| Hermes explanation | Sent to telegram + saved to `data/explanations/` for `premarket-20260420T014712-JPM-BUY-4dbba976` |
| Hermes track_record | exported to `data/hermes/track_record.json` |
| Kill switch (trading) | inactive (`data/state/kill_switch.json` absent) |
| Kill switch (experiment) | inactive (`data/state/experiment_kill_switch.json` absent) |
| OpenClaw gateway | live (Hermes guard returned `insufficient_data`, not `error`) |
| Branch | `ladder-cascade-phase-0` (3 commits ahead of last push); 30+ untracked + 28 modified, ALL Phase 1 work uncommitted |
| Tests | **439 passed** (Part A5 added 5: `test_trail_pct_for_signal_returns_wide_for_bonds_or_gold_bucket`, `test_execute_consensus_trade_buy_attaches_trailing_stop_when_qty_known`, `test_execute_consensus_trade_buy_defers_trailing_stop_when_qty_unknown`, `test_execute_consensus_trade_sell_does_not_attempt_trailing_stop`, `test_execute_consensus_trade_buy_continues_when_trailing_stop_attach_fails`) |
| GUARDRAILS.md sync | clean (`python scripts/render_guardrails.py --check` exit 0) |

## What this session changed

### Part A5 — auto-attach trailing stops on every BUY fill (normal debate path)

Closed the gap the previous handoff explicitly flagged: `submit_trailing_stop` existed in `alpaca_client.py` and was used inside `force_deploy.py`, but the normal `execute_consensus.submit_signal_order` happy path was leaving every BUY fill unprotected.

- [`src/trading_agent/execute_consensus.py`](src/trading_agent/execute_consensus.py)
  - Added imports: `theme_bucket_for_symbol`, `TRAILING_STOP_PCT_*`, `TRAILING_STOP_CONFIDENCE_TIGHTEN_AT`
  - Added module constant `_WIDE_TRAIL_BUCKETS = frozenset({"bonds", "gold"})`
  - Added `_trail_pct_for_signal(payload)` — mirror of `force_deploy._trail_pct_for` so both deployment paths use identical width selection (wide for bonds/gold buckets, tight ≥0.75 confidence, default otherwise)
  - Added `_attach_trailing_stop_after_buy(client, payload, order)` — best-effort; returns dict, never raises. Defers cleanly when fill response lacks `qty` (typical for fractional notional buys at submit time)
  - Wired into the stock-buy happy path: only fires when `action == "buy"`. Sells skip entirely
  - Result dict now carries `trailing_stop` key with attached/deferred/error info
- [`tests/test_execute_consensus.py`](tests/test_execute_consensus.py): +5 tests covering all branches

### Smoke test — fresh premarket debate fired

Ran `DEBATE_MODE=premarket RUN_EXECUTION=0 bash scripts/run_debate.sh` at 01:41 EDT. Completed clean in ~6 min:

- Stage 0 Hermes guard: `insufficient_data` (expected — not an error)
- Stage 1-2 market data + technicals
- Stage 3 Scout (`scout` model via openclaw): primary pick MSFT
- Stage 4 Sage (`opus` via claude-cli): critiqued MSFT for stacking 88.6% tech concentration
- Stage 5 Scout rebuttal: agreed
- Stage 6 consensus: JPM primary, MSFT/AAPL/AMZN as ranked alternatives
- Stage 7 scorekeeper: debate #40 logged
- Stage 9 Hermes Opus explanation generated and pushed to telegram + saved

This consensus will be **superseded** by the regular 8:45 AM premarket cron — tonight's run was a smoke test only.

## Open decisions BEFORE 9:30 AM ET market open

These three decisions were carried over from the prior handoff and are still open:

### 1. How does force_deploy fire today?

The 1:47 AM consensus is fresh enough (within 24h) for force_deploy to act on, but **the morning premarket cron will overwrite it at 8:45 AM**. So practically, force_deploy fires off the morning consensus. Two paths:

- **(A) Install the one-shot cron** (line 50 in `scripts/cron-entries.txt`):
  ```
  32 9 20 4 1 /bin/bash /Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_force_deploy.sh >> /tmp/trading-force-deploy.log 2>&1
  ```
  Auto-fires at 9:32 AM after the 8:45 AM debate. Operator does nothing.
- **(B) Skip cron, manually trigger** at any point after 8:45 AM debate completes:
  ```
  bash scripts/run_force_deploy.sh
  ```
  More control over timing relative to open volatility, but requires being awake.

The handoff originally flagged this; today is the day. Pick one.

### 2. Commit strategy for the working tree

`git status` shows my Part A5 changes layered on top of the previous session's Phase 1 work, all of which is uncommitted (~30 untracked + 28 modified files). Options the prior handoff listed:
- (a) one bundled commit for the whole branch
- (b) selective staging (some bundle inevitable on files both sides touched — `execute_consensus.py`, `alpaca_client.py`, etc.)
- (c) stash prior work, commit Part A5, restore

### 3. Per-fill telegram alerts in force_deploy

force_deploy currently sends ONE summary alert at end (`"Force deploy complete: N/M orders submitted, ~$X each. Symbols: A, B, C..."`). The normal `execute_consensus` path sends per-trade alerts via `format_trade_alert`. If you want force_deploy to ping per fill too, add it inside the fill loop (~30 lines including the format_trade_alert call). Optional — flagged as "want per-fill?" earlier this session.

## Hermes-specific next steps

These are the ones that matter for the explanation/operator-take pipeline specifically:

- [ ] **Wire Hermes explanation generation into force_deploy fills.** Right now `force_deploy.write_decision_entry` writes `thesis_type="forced_deployment"` to the decision journal but skips the Hermes explanation pipeline that normal debate signals get. This means:
  - Mission Control sees the trade in the portfolio + decision journal
  - Telegram gets ONE summary, not per-fill operator takes
  - The "why now / why this trade / why not bigger / risks" structured explainer is missing for force_deploy entries
- [ ] **Per-fill Hermes Opus call in force_deploy** vs **single batch explanation for the whole deployment**. The latter would be one Opus call summarizing the multi-symbol deploy as a portfolio rebalance ("here's why we deployed cash in this bucket mix today"). Cheaper + arguably more useful than per-symbol explanations of small ladder fills.
- [ ] **Hermes monthly synthesis hook into the kill switch.** `monthly_synthesis.py` writes `data/state/experiment_kill_switch.json` on SPY-beat fail. Hermes could surface this on the next telegram with operator-friendly context ("we underperformed SPY by X% over Y days; here's what the trade attribution says drove it"). Currently silent.

## Carried forward from previous handoff (still open)

- [ ] Part A4 — enforce `invalidation_trigger` + `expected_holding_period_days` + `thesis_type` on all buys at JSON-schema + consensus level (consensus rejects buys missing these fields; `force_deploy` already journals `thesis_type` so it's compatible, but `execute_consensus` path's rejection logic isn't wired)
- [ ] Weekly rebalance advisory (deferred from session before)
- [ ] Congressional copy-trade + CSP wheel surfaces (Part B3 + B4) gated by `is_adventurous_mode()`
- [ ] **MAX_POSITION_PCT mismatch** — `policy_constants.py` says 0.15 (15%) but `.env` overrides to 0.10 (10%). `load_config()` honors env. Either update `.env` to 0.15 OR update `policy_constants.py` + GUARDRAILS to 0.10 to match the live runtime. This shows up in force_deploy sizing — currently caps each ladder slot at $10K instead of $15K

## Don't touch

- Anything under `data/` — live trading state. Tonight's smoke-test debate already mutated `data/signals/consensus.json`, `data/hermes/track_record.json`, `data/scorekeeper.db`, and added a new file under `data/explanations/`. The 8:45 AM cron will overwrite consensus.json again — that's expected.
- `scripts/run_debate.sh`'s model-fallback chain and OAuth scrub list. They exist because of specific production incidents; changes need their own context.

## Verification (re-run before next changes)

```bash
cd /Users/davidsopenclaw/projects/Trading-Agent- && source .venv/bin/activate

# 1. All tests
pytest -q
# Expect: 439 passed

# 2. GUARDRAILS.md in sync with code
python scripts/render_guardrails.py --check
# Expect: exit 0, no output

# 3. Bash syntax on all wrappers
bash -n scripts/run_force_deploy.sh scripts/run_monthly_synthesis.sh scripts/run_debate.sh

# 4. Show today's consensus
jq '.decision | {symbol, side, action, gpt_confidence, claude_confidence}' data/signals/consensus.json

# 5. Show kill switches
ls -la data/state/ | grep -E "kill_switch"
# Expect: NO experiment_kill_switch.json (system not terminated)
# Expect: NO kill_switch.json (trading not paused)
```

## Key file pointers

- This session's main code change: [`src/trading_agent/execute_consensus.py`](src/trading_agent/execute_consensus.py) (lines ~50-115 for helpers, ~530 + ~587 for the wiring)
- This session's tests: [`tests/test_execute_consensus.py`](tests/test_execute_consensus.py) lines 629-810 (5 new tests)
- Force-deploy entry: [`src/trading_agent/force_deploy.py`](src/trading_agent/force_deploy.py) + [`scripts/run_force_deploy.sh`](scripts/run_force_deploy.sh)
- Cron entry to install (one-shot): [`scripts/cron-entries.txt:50`](scripts/cron-entries.txt#L50)
- Hermes explanation generator: search `format_hermes_explanation_summary` in [`src/trading_agent/notifier.py`](src/trading_agent/notifier.py)
- Decision journal (where force_deploy fills land): [`src/trading_agent/decision_journal.py`](src/trading_agent/decision_journal.py) + `data/decisions/*.json`
- MC's filesystem reader: [`/Users/davidsopenclaw/projects/mission-control/lib/parseTrading.ts:8`](../mission-control/lib/parseTrading.ts#L8)

## Numbers

- Tests at session start: 434
- Tests at session end: **439 (+5)**
- New files: 0
- Modified files this session: 2 (`execute_consensus.py`, `test_execute_consensus.py`)
- Lines added (this session): ~280 (helpers + wiring + 5 tests)
- Time-sensitive: **Monday 2026-04-20 9:30 AM ET market open** — open decisions above must be resolved before then
