# Patch Handoff: Fix execute-only signal routing before anything else

## First patch to make

**Name:** Replace the single global `latest_signal.json` execution contract with **mode-aware signal routing** for execute-only jobs.

Blunt version: the executor is reading a single mutable alias for all windows, while the guardrails correctly refuse to execute anything whose `decision_window` does not match the current cron window. That means the pipeline can generate a valid signal and still skip execution simply because a later debate overwrote the alias.

This is the first fix because it is a **deterministic architecture bug in the primary trade path**. It creates false negatives in execution even when everything else is healthy. The guards are doing their job; the reader/writer contract is wrong.

## Why this must be first

1. **It breaks the execute-only cron path by design.**
   - `scripts/run_execute_latest.sh:25` always executes `data/signals/latest_signal.json`.
   - `src/trading_agent/execution/signal_consumer.py:11,23` resolves `latest_signal.json` as the default signal target.
   - `src/trading_agent/execution/guards.py:81-114` rejects mismatched, stale, or expired signals.
2. **This is already causing real production skips.**
   - `data/execution/archive/20260416T153502-0400-midday-20260416T124251-NVDA-BUY-3e4f0ac8.json:9` shows: `"Signal mode mismatch: signal is midday, execution window is preclose"`.
3. **Everything downstream is distorted until this is fixed.**
   - Execution refusal artifacts accumulate for the wrong reason.
   - Scorekeeping/refusal telemetry gets polluted by architecture-induced skips.
   - Operators cannot trust execute-only windows to pick up the intended signal.
4. **The other known issues are secondary.**
   - Kill-switch/recovery cleanup matters, but it is not the core reason valid signals are being missed in normal operation.
   - Scout fallback mismatch and stage hangs are resilience work, not the first broken contract.

## Exact root cause

The repo currently mixes two incompatible assumptions:

- **Writer behavior:** consensus generation writes one global latest signal alias.
  - `src/trading_agent/consensus.py:477` → `write_artifact("signal", signal_artifact)`
  - `src/trading_agent/artifacts/artifact_io.py:19` defines the signal latest path as `data/signals/latest_signal.json`
- **Reader behavior:** execute-only windows expect a signal specific to the current mode.
  - `scripts/run_execute_latest.sh:25` passes `--mode "$EXECUTION_MODE"` and the global alias path.
  - `src/trading_agent/execution/guards.py:81-88` refuses execution if `decision_window != expected_mode`.

That is the mismatch.

A single alias cannot safely serve four execution windows (`premarket`, `midday`, `preclose`, `eod`) when the executor enforces window correctness. The more faithfully the guardrails work, the more often this bad routing contract causes skips.

## Proof already established

- `scripts/run_execute_latest.sh:25`
- `src/trading_agent/execution/signal_consumer.py:11,23`
- `src/trading_agent/execution/guards.py:81-114`
- `data/execution/archive/20260416T153502-0400-midday-20260416T124251-NVDA-BUY-3e4f0ac8.json`

## Proposed design

### Goal
Make execute-only jobs resolve the **latest signal for the requested mode**, not the latest signal across all modes.

### Recommended contract
Keep the current global alias for backward compatibility, but introduce **per-mode latest aliases** as the execution source of truth.

Recommended filenames:

- `data/signals/latest_signal.premarket.json`
- `data/signals/latest_signal.midday.json`
- `data/signals/latest_signal.preclose.json`
- `data/signals/latest_signal.eod.json`

Alternative directory form is also fine (`data/signals/by_mode/<mode>/latest_signal.json`), but the patch should pick one scheme and use it everywhere. The flat filename approach is the least invasive.

### Required behavior changes

1. **Consensus writer** writes both:
   - existing global alias: `data/signals/latest_signal.json`
   - mode-specific alias: `data/signals/latest_signal.<mode>.json`
2. **Execute-only script** stops passing the global alias.
   - It should resolve the alias for `EXECUTION_MODE`.
3. **Signal consumer** gains a mode-aware resolver.
   - If `expected_mode` is provided and no explicit path is passed, it should default to the mode-specific latest alias.
   - If no mode is provided, it may still fall back to the legacy global alias for compatibility.
4. **Artifact loading helpers** should expose a supported way to resolve mode-specific signal aliases instead of forcing every caller to hand-build paths.

## Exact files to change

These are the files that should be in the first patch.

### 1) `scripts/run_execute_latest.sh`
**Why:** current execute-only cron hardcodes the wrong file contract.

**Change:** replace `"$SIGNALS_DIR/latest_signal.json"` with a mode-specific signal path derived from `EXECUTION_MODE`, or stop passing a path and rely on a mode-aware default resolver in Python.

**Preferred result:**
- shell script passes only `--mode "$EXECUTION_MODE"`
- Python resolves the correct mode-specific alias internally

That keeps path logic out of bash and centralizes it in one place.

### 2) `src/trading_agent/execution/signal_consumer.py`
**Why:** this is where the execution-side signal resolution contract should live.

**Change:**
- add a helper for mode-specific latest signal path resolution
- make `resolve_signal_path(...)` accept `expected_mode`
- when `explicit_path is None` and `expected_mode` is set, resolve to `latest_signal.<mode>.json`
- preserve legacy fallback behavior only when mode is absent

**Root-cause fix lives here.**

### 3) `src/trading_agent/execute_consensus.py`
**Why:** currently it parses `--mode`, but still falls back to `_DEFAULT_SIGNAL_PATH` / explicit path semantics built around the global alias.

**Change:**
- thread `expected_mode` into signal-path resolution cleanly
- stop treating the global alias as the natural default when `--mode` is present
- keep explicit-path behavior intact for manual/operator runs

### 4) `src/trading_agent/artifacts/artifact_io.py`
**Why:** the artifact layer currently hardcodes only one latest signal alias.

**Change:**
- add a supported path helper for mode-specific signal aliases, or equivalent artifact config extension
- do **not** keep mode-specific naming as ad hoc string concatenation scattered across callers

### 5) `src/trading_agent/consensus.py`
**Why:** the writer must publish the new mode-specific alias whenever a signal is generated.

**Change:**
- continue writing the archived signal artifact as today
- continue writing global `latest_signal.json` for compatibility
- additionally write `latest_signal.<mode>.json` based on `signal_metadata["mode"]`

Without this writer-side change, the execution-side routing fix has nothing reliable to read.

### 6) Tests
At minimum:
- `tests/test_execute_consensus.py`
- `tests/test_execution_modules.py`

**Why:** current tests are heavily biased toward `data/signals/latest_signal.json` and will not prove the new routing contract unless updated.

## What not to change in patch 1

- Do **not** relax or remove the mode/staleness/expiry guards in `src/trading_agent/execution/guards.py`.
- Do **not** bypass the guard to “make execution work.” That would paper over the real bug and re-open stale-signal execution risk.
- Do **not** bundle kill-switch policy changes or watchdog work into this patch.

## Implementation notes

### Preferred API shape

In Python, the execution path should look like this conceptually:

- `execute_consensus.py` receives `expected_mode`
- `load_signal_for_execution(..., expected_mode=...)`
- `resolve_signal_path(..., expected_mode=...)`
- resolver returns `data/signals/latest_signal.<mode>.json`

That keeps the contract explicit and testable.

### Backward compatibility

Keep these behaviors during migration:

- manual explicit-path execution still works
- legacy readers that still consume `data/signals/latest_signal.json` continue to function
- explanation/reporting code that expects the global alias is not forced into the first patch unless needed

This should be an additive routing fix, not a flag day.

### Failure mode if alias missing

If the mode-specific alias for the requested window does not exist, the executor should fail loudly and specifically:

- say the mode-specific signal artifact is missing
- include the requested mode in the error
- do not silently fall back to the global alias when `expected_mode` is set

Silent fallback would recreate the original bug under a different name.

## Acceptance tests for patch 1

These should be concrete and non-negotiable.

### Unit tests

1. **Mode-aware default resolution**
   - Given `expected_mode="midday"` and no explicit path,
   - resolver returns `data/signals/latest_signal.midday.json`.

2. **Legacy fallback still works without mode**
   - Given no explicit path and no expected mode,
   - resolver returns `data/signals/latest_signal.json`.

3. **Explicit path wins**
   - Given an explicit path plus `expected_mode="preclose"`,
   - executor reads the explicit path and does not rewrite it.

4. **Consensus writer publishes both aliases**
   - Building a `midday` signal writes:
     - archived signal artifact
     - `data/signals/latest_signal.json`
     - `data/signals/latest_signal.midday.json`

5. **Execute-only routing no longer hits wrong-mode alias**
   - Arrange:
     - `latest_signal.json` contains a `preclose` signal
     - `latest_signal.midday.json` contains a valid `midday` signal
   - Run execution with `expected_mode="midday"`
   - Assert the midday signal is used and the run does **not** return `mode_mismatch`.

6. **Mode-specific missing file is a hard failure**
   - No `latest_signal.preclose.json` present
   - Run execution with `expected_mode="preclose"`
   - Assert clear missing-artifact error, not fallback to global alias

### Regression test from real failure

7. **Reproduce the archived mismatch scenario and prove the fix**
   - Model the conditions behind:
     - `data/execution/archive/20260416T153502-0400-midday-20260416T124251-NVDA-BUY-3e4f0ac8.json`
   - Before fix: execution returns `mode_mismatch`
   - After fix: preclose execute-only run does not try to consume a midday alias in the first place

### Script-level test

8. **`run_execute_latest.sh` resolves by mode**
   - With `EXECUTION_MODE=midday`, the invoked Python path should target the midday alias or no path at all with Python resolving midday internally
   - It must not pass `data/signals/latest_signal.json`

## Migration / rollout notes

1. Ship writer + reader changes together.
   - Reader-only patch breaks because mode-specific aliases will not exist.
   - Writer-only patch does not solve execution.
2. Keep `latest_signal.json` during the transition.
   - It is likely still consumed by reporting/explanation code and existing operator habits.
3. Update tests first or alongside code.
   - The existing suite encodes the broken global-alias assumption in many places.
4. Verify cron environment after deploy.
   - A staging/manual run should confirm execute-only windows are pulling the correct alias for each mode.

## Phase plan

### Phase 1 — first patch: mode-aware signal routing
Fix the single-latest-signal / mode-mismatch architecture exactly as above.

**Success condition:** execute-only jobs consume the latest signal for their own window and stop producing false `mode_mismatch` / stale-signal refusals due to alias overwrites.

### Phase 2 — kill-switch / recovery cleanup
Address the control-flow contradiction where:
- `scripts/overnight_deploy_loop.sh:93-95` exits immediately when kill switch is active
- `scripts/run_debate.sh:223-238` contains a recovery probe intended to clear the kill switch after backoff

This should be cleaned up after Phase 1 because it affects recovery behavior, not the baseline routing contract.

Also include the Scout fallback mismatch here:
- `scripts/run_debate.sh:251-265` claims degraded OpenClaw can fall back through `models.json`
- actual behavior needs verification and alignment so comments, logging, and runtime path match

### Phase 3 — stage watchdogs / hang detection
Add stronger per-stage timeouts, subprocess watchdogs, and health assertions.

This includes:
- better timeout handling around model subprocesses
- explicit per-stage heartbeat/logging
- detection/reporting for partial hangs and wrapper extraction stalls

Important, but second-order compared with fixing the wrong signal being routed into execution.

## Follow-up fixes after patch 1

1. **Kill-switch flow cleanup**
   - Make overnight loop either honor recovery semantics or intentionally bypass them with explicit design.
   - Right now it undercuts the recovery probe logic.

2. **Scout degraded fallback truthfulness**
   - Ensure the degraded-mode comments and notifications match the actual fallback chain behavior.
   - If there is no real fallback in some paths, say so and fail accordingly.

3. **Watchdogs and hang containment**
   - Per-stage timeout ownership
   - better subprocess kill/cleanup
   - explicit artifact freshness checks between stages

4. **Optional later cleanup: richer signal indexing**
   - Once the mode-specific alias fix is stable, consider a cleaner signal registry/index instead of flat aliases.
   - Do not do this in patch 1.

## Bottom line

The first patch is not “improve retries” or “tune the kill switch.”

The first patch is: **stop execute-only jobs from reading the wrong signal artifact.**

The guards are correctly rejecting bad inputs. The system is feeding them the wrong input.
