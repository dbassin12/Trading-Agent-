# System Status
*Last updated: 2026-04-20 21:46 EDT*
*Session summary: Diagnosed today's three stacked bugs (global signal slot, tight cron gaps, cron-PATH silent failures). Shipped per-window signal routing + cron PATH fix as code. Two follow-ups (expiry widening + new crontab) are drafted but awaiting operator sign-off before install.*

## What Changed This Session

All edits are **unstaged** on `ladder-cascade-phase-0`. Nothing committed yet.

| File | Change |
|---|---|
| `src/trading_agent/artifacts/artifact_io.py` | Added `SIGNAL_PER_WINDOW_MODES` + `signal_alias_path_for_mode`. Signal writes now produce `latest_signal.<mode>.json` in addition to the global file. |
| `src/trading_agent/execution/signal_consumer.py` | `resolve_signal_path` + `load_signal_for_execution` accept `expected_mode`; per-window file resolution with `no_signal_for_window` refusal when absent. |
| `src/trading_agent/execute_consensus.py` | CLI auto-resolves per-window when no path is passed. Removed unused `_DEFAULT_SIGNAL_PATH` import. |
| `scripts/run_execute_latest.sh` | No longer passes `$SIGNALS_DIR/latest_signal.json` — executor resolves from `$EXECUTION_MODE`. |
| `scripts/run_debate.sh` | `export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"` added so cron can find `timeout`, `gtimeout`, `openclaw`, `claude`. |
| `tests/test_execution_modules.py` | Updated 2 consumer tests to per-window file contract. |
| `tests/test_execute_consensus.py` | Updated Stage-8 drift-guard test at line 999 for new shell script shape. |
| `tests/test_signal_routing.py` (NEW) | 9 regression tests covering today's 2026-04-20 bug. |

## Verification
- `pytest tests/test_signal_routing.py` → 9 passed
- `pytest tests/ --ignore=tests/test_guardrails_consistency.py` → 464 passed
- `test_guardrails_consistency[STATUS.md]` still failing — pre-existing from prior session's STATUS.md percentages, not caused by this session.

## Current State of Services / Systems

| System | Status | Notes |
|---|---|---|
| Trading debate pipeline | **Partial** | Code fixed, cron not updated. Today: 2 of 4 debates completed, 1 hung (midday Scout), 1 never ran (eod PATH issue). |
| Execute-only path | **Code fixed** | Per-window routing applied. Cron still uses old timing until operator installs the new crontab. |
| Alpaca paper trading | Working | 6 positions, trailing stops attached, equity ~$100,807. |
| Force-deploy one-shot | Already fired | `32 9 20 4 1` still in crontab — will re-fire 2027-04-20 unless removed (planned in new cron draft). |
| Daily restop | Live | Fires tomorrow 9:33 AM (first actual cron-triggered run). |
| Test suite | **464 passing** (+1 pre-existing failure not from this session) | Was 460 at last handoff; +9 new routing tests, 5 tests adapted to new contract. |
| `timeout`/`gtimeout` under cron | **Fixed in code** | PATH export added to `run_debate.sh`. Needs next cron firing to confirm live. |

## Active Projects

- **Trading-Agent** (`~/projects/Trading-Agent-`)
  - Branch `ladder-cascade-phase-0`, 0 new commits this session (all edits unstaged)
  - 8 modified files + 1 new test file ready to commit
  - 3 untracked docs kept: `OPUS_HANDOFF_2026-04-20_TRADING_DAY.md` (Hermes's diagnosis that triggered this session), `OPUS_HANDOFF_KRONOS_INTEGRATION.md`, `docs/how-the-trading-agent-works.html`

## Known Issues / Gotchas

- **Midday Scout hang is a separate bug** from the PATH/signal-routing fixes. Today's midday debate reached Stage 3 and hung in `openclaw agent --agent scout`. No stuck processes remain. Possibly related to removal of `ANTHROPIC_API_KEY` from env — OpenClaw's scout agent's internal model config may still reference it. Smoke test: `openclaw agent --agent scout --local --json --message "ping"`.
- **Signal expiry windows are still tight** (`consensus.py:43-48` — midday=10min, preclose=10min, eod=3min). Current cron timing still works because we haven't widened the cron gaps yet. If the new cron draft is installed without widening expiry, signals will expire before executors fire. **Must ship together.**
- **STATUS.md guardrails-consistency test failure** is pre-existing — the prior session wrote hardcoded portfolio percentages into STATUS.md that violate the GUARDRAILS.md policy-numbers-only rule. Needs operator decision: rewrite text, add allowlist, or both.
- **One-shot force_deploy cron** (`32 9 20 4 1`) will re-fire 2027-04-20. Delete planned in the new cron draft but not applied.

## Next Steps (awaiting operator sign-off)

### Pending approval before I apply
- [ ] **Widen expiry windows** in `src/trading_agent/consensus.py` — proposed: midday=30, preclose=30, eod=30, premarket unchanged.
- [ ] **Install new crontab** with revised timing:
  - Debates: 08:45 premarket, 12:10 midday, 15:10 preclose, **16:15 eod (post-close)**
  - Executors: 09:35 premarket, 12:35 midday, 15:35 preclose, **no eod executor**
  - Delete the one-shot force_deploy line
- [ ] **Commit the 8 modified + 1 new test file** as a single PR-worthy commit on `ladder-cascade-phase-0`.

### Also queued
- [ ] Investigate `openclaw agent --agent scout` hang with a ping smoke test.
- [ ] Decide STATUS.md guardrails-consistency fix strategy.
- [ ] Remove dust fractions on JPM (48.000121 sh) and AAPL (54.999759 sh) if the operator wants clean integers.

## Don't Touch

- `data/` — live trading state, today's `consensus.json`, `decisions/`, `state/`, `hermes/track_record.json` all mutated by today's debates.
- `data/state/experiment_kill_switch.json` — absent (good); only `monthly_synthesis` should ever write it.
- `scripts/run_debate.sh`'s `CLAUDE_OAUTH_SCRUB` array — the ANTHROPIC_API_KEY scrub is intentional and already supports the operator's OAuth-only setup.
- SPY position — operator-managed passive beta; `daily_restop` skips it.
- `LADDER_CASCADE` env flag — currently `shadow`, don't flip to `1` without a paper observation period.
- **Any crontab changes** until operator explicitly approves the new schedule. The current cron is broken but stable (known-loud failures, not silent corruption).

## Recommended Project Start for Next Chat

Default opening:
> Read `STATUS.md` plus `STATUS_HISTORY/2026-04-20.md`. I've reviewed the diffs and approve the expiry widening + cron changes — ship them. Back up the crontab first.

If instead you want to inspect before approving:
> Read `STATUS.md`. Show me the git diff of unstaged changes, then walk me through the proposed crontab so I can decide timing.

If pivoting to the midday Scout hang:
> Read `STATUS.md` Known Issues. Run the openclaw scout ping smoke test and tell me whether scout responds cleanly.
