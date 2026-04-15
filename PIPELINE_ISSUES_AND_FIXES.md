# Trading Agent Pipeline Issues, Fixes, and Review History

This companion document holds the heavier audit/review material that used to live at the end of [`PIPELINE_OVERVIEW.md`](./PIPELINE_OVERVIEW.md).

Use [`PIPELINE_OVERVIEW.md`](./PIPELINE_OVERVIEW.md) for the clean architecture and pipeline walkthrough.
Use this file for caveats, follow-up questions, code-review issue tracking, and implementation-status history.

## 1) Known caveats / historical weaknesses

These are visible from the current code and repo state reflected in the original review notes.

- **Single latest consensus artifact**
  - execution reads one file: `data/signals/consensus.json`
  - there is not a separate per-window consensus archive used by execute-only jobs
  - this means the system depends on the latest file remaining the correct one for the upcoming execution window

- **Consensus artifact is overwritten**
  - `run_consensus(...)` writes back to the same default path unless told otherwise
  - this simplifies operations but reduces historical separation at the file level

- **Market snapshot is also single-file-per-day**
  - `collector.py` writes `data/market/YYYY-MM-DD.json`
  - later runs on the same date overwrite the prior daily snapshot instead of creating per-run files

- **Research/regime quality still appears immature**
  - the repo’s current README notes recent live artifacts where `market_research.status` fell back and `market_regime.label` remained `unknown`
  - so the wiring is present, but the ranking/threshold calibration still appears incomplete

- **Prompt context is richer than the actual execution permissions**
  - Scout/Sage can reason about covered calls and deployment posture, but the main debate-to-execution path shown here still executes stock market orders through `execute_consensus.py`

- **Sage has no fallback in the shell pipeline**
  - this is intentional in the script, but it means Sage availability is a hard dependency for the debate run

- **The debate prompt says Scout/Sage can use tools, but the shell pipeline only captures their final text output**
  - that is fine operationally, but Claude should analyze whether actual tool use is consistently available in the invoked runtimes

- **Outcome scoring of executed trades is a separate lifecycle**
  - scorekeeper logs debates immediately, but full win/loss outcome scoring happens later and is not the same as debate-time logging

## 2) Suggested next questions for deeper analysis

1. **Is a single shared `data/signals/consensus.json` robust enough for split scheduling, or should each debate window write a per-mode/per-timestamp artifact that execution resolves explicitly?**
2. **Should `data/market/YYYY-MM-DD.json` be versioned per run instead of overwritten, so each debate is tied to a precise market snapshot?**
3. **Is the deployment override too permissive or too conservative relative to the intended capital deployment policy?**
4. **Are the current expiry windows (`50m/5m/5m/3m`) the right fit for the actual debate/execution gap?**
5. **Should execution enforce stronger idempotency than `executed_at` / `executed_order_id` written back to the same JSON file?**
6. **Should Sage have a fallback path, or is the current hard dependency the correct tradeoff for debate quality?**
7. **Is the regime/ranking layer producing enough setup-ready candidates, or are current thresholds causing too many fallback/unknown states?**
8. **Should policy/capital deployment context be moved deeper into deterministic code instead of living partly in prompt guidance?**
9. **What is the cleanest future path for covered calls and other non-stock actions without polluting the current stock-only execution path?**
10. **How should scorekeeper outcome scoring be tied back to specific `signal_id`s for cleaner post-trade analysis?**

## 3) Identified improvement opportunities (from code review)

This section records gaps found by reading the code against the architecture described in the overview. Each item names the file(s) involved so it can be triaged without re-deriving the issue.

### 3.1 Execute path does not re-check the global trading kill switch
- **Where:** `src/trading_agent/execute_consensus.py`, `validate_execution_guardrails(...)`
- **Gap:** only risk kill switches (drawdown, consecutive loss) fire at execution. `data/state/kill_switch.json` is read during the debate cycle but not re-read before the order is placed.
- **Risk:** if the kill switch is flipped after a debate has written a `trade` consensus and before the execute window runs, the order still goes through.

### 3.2 `signal_id` is not carried onto the executed trade row
- **Where:** `src/trading_agent/execute_consensus.py` (`db.log_trade(...)` call), `src/trading_agent/db.py`, `src/trading_agent/scorekeeper.py`
- **Gap:** consensus generates a rich `signal_id`, but the trade row stores `strategy="debate_consensus"` and a free-text `reasoning`. There is no `signal_id` column in `trades` or `debates`.
- **Risk:** cannot join a debate to the order it produced without weak timestamp+symbol+side proxies, which breaks the Hermes learning loop.

### 3.3 Market snapshot is not pinned in the signal
- **Where:** `src/trading_agent/consensus.py`, `src/trading_agent/collector.py`
- **Gap:** `data/market/YYYY-MM-DD.json` is overwritten on every run, and `consensus.json` does not record the snapshot path, timestamp, or hash that the debate reasoned over.
- **Risk:** decisions are not deterministically replayable. A later run on the same date silently changes the "ground truth" the earlier debate depended on.

### 3.4 Single shared `consensus.json` instead of per-window artifacts
- **Where:** `src/trading_agent/consensus.py` (default write path), `scripts/run_execute_latest.sh`
- **Gap:** execution resolves "the signal" by reading a single shared file, not by resolving `<today>-<EXECUTION_MODE>`.
- **Risk:** a failed earlier debate leaves a stale file that only fails to execute by accident (via `expires_at`), not by design.

### 3.5 Same-day check is implicit, not explicit
- **Where:** `src/trading_agent/execute_consensus.py`, `validate_execution_guardrails(...)`
- **Gap:** only `decided_at <= expires_at` is checked. A hypothetical signal with a stale `decided_at` but a manually-advanced `expires_at` would not be caught.
- **Risk:** freshness is safe today by arithmetic coincidence, not by an asserted invariant.

### 3.6 Execution refusals are not logged to the scorekeeper
- **Where:** `src/trading_agent/execute_consensus.py`, `src/trading_agent/scorekeeper.py`
- **Gap:** when execution refuses a signal (expired, mode mismatch, market closed, kill switch, already executed), no row is written to the scorekeeper. The debate row exists, but its "what happened next" tail is missing.
- **Risk:** the Hermes review layer can see "we decided to trade" but cannot see "execution refused because X."

### 3.7 Sage-unavailable aborts the cycle silently
- **Where:** `scripts/run_debate.sh`, `run_sage(...)`
- **Gap:** the "no fallback for Sage" policy is deliberate (see `RESILIENCE.md`). But on Sage failure the current path exits the shell without writing a debate row.
- **Risk:** Sage downtime is invisible in scorekeeper stats. A deterministic `hold` consensus with `reason=sage_unavailable` would preserve the rule and surface the outage.

### 3.8 Covered-call execution is implemented but not reachable from consensus
- **Where:** `src/trading_agent/covered_calls.py`, `src/trading_agent/execute_consensus.py`, `src/trading_agent/consensus.py`
- **Gap:** `covered_calls.py` already supports live planning + submission via `submit_live_covered_call_order(...)`. The debate prompt reasons about covered calls. But `execute_consensus.py` only routes stock actions — there is no action type that produces a covered-call order through the consensus path.
- **Risk:** the prompt reasoning is stranded. Either the consensus schema should gain a `covered_call` action routed to `submit_live_covered_call_order`, or the prompt should stop discussing covered calls.

### 3.9 Midday / preclose execute windows are tightly spaced
- **Where:** `src/trading_agent/consensus.py` (`_MODE_EXPIRY_MINUTES`), `scripts/cron-entries.txt`
- **Gap:** 5-minute gap between debate and execute at midday and preclose. If either LLM rate-limits or retries, the signal can expire before execution.
- **Risk:** lost cycles on slow-debate days. Premarket (50m) and EOD (3m) gaps are fine for their purposes; midday and preclose deserve more headroom.

### 3.10 Sizing logic is scattered
- **Where:** `src/trading_agent/consensus.py`, `src/trading_agent/policy.py`, debate prompt strings
- **Gap:** the buy-vs-hold deployment override sizes (0.15 / 0.20 / 0.25) and the confidence thresholds (0.58 / 0.66) live across multiple files and the prompt. There is no single pure function that answers "given (scout, sage, deployment_ctx, regime), what action and multiplier?"
- **Risk:** hard to unit-test every branch, hard to change thresholds confidently, hard to snapshot-test historical decisions.

## 4) Implementation status (2026-04-13)

This section preserves the implementation-status material that had been appended to the overview. It is retained here as historical review context.

Every gap listed in section 3 is marked closed in these notes. Test suite: **191 passing** (28 new sizing unit tests, 4 new scorekeeper refusal tests, +1 updated expiry-window test).

### 4.1 Kill switch re-check at execution time (closes 3.1)
- `validate_execution_guardrails` in `src/trading_agent/execute_consensus.py` now re-reads `data/state/kill_switch.json` via `check_kill_switch()` at the start of every execute call. A flip between debate and execute windows produces a `skipped` result with `refusal_code="kill_switch"`.

### 4.2 `signal_id` linkage across debates → trades (closes 3.2)
- `trades` table: added `signal_id TEXT` column via `_TRADES_MIGRATIONS` ALTER TABLE + `idx_trades_signal_id` index. `db.log_trade(...)` accepts an optional `signal_id` kwarg and the execute path passes `payload["signal_id"]`.
- `debates` table: added `signal_id TEXT` via `_MIGRATIONS` ALTER TABLE. `Scorekeeper.log_debate(...)` accepts `signal_id=""` and falls back to `consensus["signal_id"]` when omitted.
- A Hermes-style join `debates JOIN trades ON debates.signal_id = trades.signal_id` is now 1:1.

### 4.3 Market snapshot pinned in the signal (closes 3.3)
- `collector.save_market_data(...)` writes both the versioned `data/market/YYYY-MM-DD-HHMMSS.json` (immutable history) and the date-level alias `YYYY-MM-DD.json` (legacy readers).
- `consensus.run_consensus(...)` records `market_snapshot_path` and `market_snapshot_hash` (SHA-256 via `_hash_file`) inside every signal. Replays verify the pinned hash against the on-disk snapshot.

### 4.4 Per-window consensus artifacts (closes 3.4)
- `run_consensus` writes `data/signals/consensus-<YYYY-MM-DD>-<mode>.json` as the primary artifact and `consensus.json` as a pointer file. `resolve_consensus_path(...)` in `execute_consensus.py` prefers the per-window artifact for today's mode and falls back to the shared file only for legacy/first-rollout cases. A failed earlier debate can no longer leak a stale file into a later execute window.

### 4.5 Explicit same-day check (closes 3.5)
- `validate_execution_guardrails` now asserts `decided_at.date() == current_time.date()`; mismatch returns `refusal_code="stale_date"`. The freshness invariant no longer depends on expiry arithmetic.

### 4.6 Execution refusals logged to scorekeeper (closes 3.6)
- `Scorekeeper.mark_refused(signal_id, refusal_code)` writes `outcome = "refused_<code>"` on the matching debate row, only if the row has no outcome yet (so a refusal cannot clobber a real trade result).
- `execute_consensus_trade(...)` wraps every skip/block path in a `_refuse(...)` helper. Refusal codes emitted: `hold_signal`, `kill_switch`, `mode_mismatch`, `stale_date`, `expired`, `already_executed`, `market_closed`, `risk_kill_switch`, `policy_blocked`, `risk_blocked`, `no_position_to_sell`, `covered_call_blocked`. Scorekeeper writes are best-effort (never block the execute path).

### 4.7 Sage-unavailable emits deterministic hold (closes 3.7)
- `scripts/run_debate.sh` no longer calls `exit 1` on Sage failure. Instead it activates the kill switch, writes a stub `claude_analysis.json` with `action=hold, reason=sage_unavailable`, sets `SAGE_UNAVAILABLE=1`, and synthesizes a matching rebuttal so the scorekeeper still receives a row. The `RESILIENCE.md` "no Sage fallback" rule is preserved — Sage isn't replaced, Sage downtime is just now *visible*.

### 4.8 Covered-call routing from consensus to execute (closes 3.8)
- `execute_consensus.py` now accepts `action="covered_call"` alongside `action="trade"` (see `_EXECUTABLE_ACTIONS`). The covered-call branch runs after all guardrails (mode, freshness, same-day, kill switch, `executed_at`, market-open, cycle risk) pass, then delegates to `submit_live_covered_call_for_symbol(...)`. Success writes `executed_order_id` to the signal; failure returns `refusal_code="covered_call_blocked"`.
- The sizing module does not yet produce `covered_call` actions — this is guarded wiring for future prompt evolution. Previously the debate could reason about covered calls but the execution path ignored them.

### 4.9 Widened midday/preclose windows (closes 3.9)
- `_MODE_EXPIRY_MINUTES` in `consensus.py`: `midday` and `preclose` changed from 5 → 10 minutes. Premarket (50m) and EOD (3m) unchanged.
- `scripts/cron-entries.txt`: midday and preclose debate crons moved from `:30` to `:25` (execute still fires at `:35`), giving a 10-minute gap for LLM rate-limit retries.

### 4.10 Sizing extracted to a pure module (closes 3.10)
- New file `src/trading_agent/sizing.py` owns all thresholds and multipliers as named constants: `MIN_ACTIONABLE_CONFIDENCE=0.4`, `REDUCED_SIZE_AVG_CONFIDENCE=0.5`, `FULL_SIZE_AVG_CONFIDENCE=0.6`, `DEPLOYMENT_OVERRIDE_MIN_BUY_CONFIDENCE=0.58`, `DEPLOYMENT_OVERRIDE_MAX_HOLD_CONFIDENCE=0.66`, and sizes `SIZE_FULL=1.0`, `SIZE_HALF=0.5`, `DEPLOYMENT_SIZE_DEPLOY=0.25`, `DEPLOYMENT_SIZE_WATCHFUL=0.20`, `DEPLOYMENT_SIZE_DEFAULT=0.15`.
- Pure entry point `decide_size(*, gpt_initial, gpt_final, claude, kill_switch_active, capital_deployment, deployment_candidates) -> SizingOutcome`. No I/O, no mutation.
- `consensus.build_consensus(...)` is now a thin orchestrator that parses JSON, applies Hermes confidence adjustments, and delegates to `decide_size`. `tests/test_sizing.py` covers every branch of the decision tree (28 tests).

### 4.11 Consensus versioning (closes 3 meta)
- `CONSENSUS_VERSION = "v3"` is written into every signal as `consensus_version`. Bump when sizing thresholds or override logic changes so historical replays can be interpreted unambiguously.

## 5) Notable finding during the refactor

Extracting sizing into a unit-tested module surfaced that the `gpt_converged` branch inside `decide_size` is unreachable when both final actions are actionable: by definition `gpt_converged ⇒ gpt_final.action == claude.action`, which the preceding "both agree" branch already handles. The behavior was preserved (no-op change) so the convergence *label* is still written for auditability, but the dead-code branch is now documented in the sizing tests.
