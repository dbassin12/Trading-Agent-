# Handoff — Adventurous Swing Phase 1 + Force-Deploy + Monthly Termination Gate

_Session date: 2026-04-19 (Sunday)_
_Branch: `ladder-cascade-phase-0` (continuing, no new branch)_
_Test status at handoff: **434/434 passing**_
_Plan reference: `/Users/davidsopenclaw/.claude/plans/plan-the-best-solution-rippling-axolotl.md`_

---

## TL;DR for the next chat

Three things were built this session, all on top of the existing `ladder-cascade-phase-0` branch:

1. **Phase 1 policy consolidation** — `policy_constants.py` is now the single source of truth for every numeric threshold in the system. `GUARDRAILS.md` auto-renders from it. The prompts no longer ask the model to compare candidates against passive beta (which the bot is forbidden to buy). The `LADDER_CASCADE` env-drift bug (bash never sourced `.env`) is fixed. Root docs (CLAUDE.md, README.md, etc.) point to GUARDRAILS.md instead of duplicating numbers.

2. **Force-deployment for Monday 2026-04-20** — new `force_deploy.py` reads the pre-market debate's consensus, walks the ranked-alternatives ladder, and submits buys sized to deploy ~95% of available cash. Each fill gets a server-side Alpaca trailing stop attached immediately (4% for high-conviction, 7% default, 10% for bonds/gold). One-shot cron entry at `32 9 20 4 1` (Monday 9:32 AM ET).

3. **Monthly termination gate** — new `monthly_synthesis.py` runs weekly but only produces a verdict every ≥28 days. Criterion: account return > SPY return over the experiment window. On fail, writes `data/state/experiment_kill_switch.json`, which `experiment.py`'s `get_experiment_mode()` honors by downgrading `adventurous_swing` → `slow_swing` automatically. `force_deploy.py` also refuses to run while the kill switch is active.

Nothing has been committed yet. The working tree carries my changes plus pre-existing uncommitted work on the branch.

---

## What changed this session

### New files

| Path | Purpose |
|------|---------|
| `src/trading_agent/policy_constants.py` | All numeric thresholds in one place |
| `src/trading_agent/force_deploy.py` | Cash-deployment ladder walker |
| `src/trading_agent/monthly_synthesis.py` | SPY-beat termination gate |
| `scripts/render_guardrails.py` | Auto-render GUARDRAILS.md numbers block |
| `scripts/run_force_deploy.sh` | Bash wrapper for force-deploy |
| `scripts/run_monthly_synthesis.sh` | Bash wrapper for monthly assessment |
| `tests/test_guardrails_consistency.py` | CI guard on GUARDRAILS.md drift + stray %s in root docs |
| `tests/test_force_deploy.py` | 16 tests for plan builder |
| `tests/test_monthly_synthesis.py` | 10 tests for assessment logic |
| `tests/test_experiment_termination.py` | 5 tests for kill-switch clamp |

### Modified (my edits this session)

- `src/trading_agent/policy.py` — `CapitalDeploymentPolicy` defaults now reference `policy_constants`
- `src/trading_agent/sizing.py` — imports constants; preserves `MIN_ACTIONABLE_CONFIDENCE` etc. as module attrs via re-export
- `src/trading_agent/config.py` — `load_config()` defaults pull from `policy_constants`
- `src/trading_agent/deployment_buckets.py` — deleted local `THEME_CONCENTRATION_LIMIT_PCT` (moved to `policy_constants`)
- `src/trading_agent/experiment.py` — added `is_adventurous_mode()` + termination-clamp in `get_experiment_mode()`
- `src/trading_agent/market_research.py` — import migration only
- `src/trading_agent/debate_helpers.py` — replaced "compare vs passive beta" with "compare vs cash + next ladder candidate" (3 call sites)
- `src/trading_agent/alpaca_client.py` — added `submit_trailing_stop()` method (native Alpaca `TrailingStopOrderRequest`)
- `scripts/run_debate.sh` — sources `.env` at bash level; `LADDER_CASCADE` default now `shadow`; purged "lazy SPY/QQQ beta" compare phrasing in Scout/Sage/Rebuttal prompts
- `scripts/cron-entries.txt` — added monthly_synthesis weekly + force_deploy one-shot
- `tests/test_debate_helpers.py` — 3 test assertions updated to new prompt language; new LADDER_CASCADE-default test
- `GUARDRAILS.md` — rewritten; has begin/end markers for generated block, hand-written precedence and process rules below
- `CLAUDE.md` / `README.md` / `PROJECT_SCOPE.md` / `STATUS.md` — stripped hard-coded %s, point to GUARDRAILS.md

### Not yet committed

20+ files have pre-existing uncommitted modifications on the branch that pre-date this session (e.g., `alpaca_client.py`, `collector.py`, `hermes_guard.py`, `execute_consensus.py`, `consensus.py`, tests thereof, the `CLAUDE_HANDOFF_2026-04-16_*.md` docs). They appear to be in-progress work the operator was doing before this session. Staging strategy is the first open question below.

---

## Open questions for next session

1. **Commit strategy.** `git status` shows my Phase 1 work layered on top of pre-existing uncommitted work. Options: (a) one bundled commit acknowledging the mix, (b) selective staging of only my files (some bundle inevitable on files both sides touched), (c) stash prior work, commit mine, restore. Operator should pick before anything else gets pushed.

2. **Monday cron install — automatic or manual?** The one-shot entry is in `scripts/cron-entries.txt` but `crontab` install is the operator's call. If not installed, run `bash scripts/run_force_deploy.sh` manually at 9:32 AM Monday.

3. **Cash-deploy aggressiveness.** Current default is 95% deploy (5% cash buffer). Can be changed via `CASH_BUFFER_PCT=0.10` env var or `--cash-buffer-pct` CLI arg. Monday's choice is the operator's.

4. **Weekly rebalance advisory** — deferred. The user's "weekly + monthly" ask was partially filled (monthly is live, weekly piggybacks on existing `weekly_synthesis.py` which already reads decision_journal + updates briefs). A dedicated rebalance-action advisory is the next-session candidate.

---

## Next steps

### Operator before Monday 2026-04-20

- [ ] Decide commit strategy for the mixed working tree.
- [ ] Dry-run: `cd ~/projects/Trading-Agent- && DRY_RUN=1 bash scripts/run_force_deploy.sh` — confirm plan looks sane.
- [ ] Install the new cron entries from `scripts/cron-entries.txt`, or skip and run manually.
- [ ] (Optional) Set `EXPERIMENT_MODE=adventurous_swing` in `.env` — not required for force-deploy itself, but will matter once congressional/CSP surfaces get built.

### Next chat session

- [ ] Build weekly rebalance advisory (deferred from this session).
- [ ] Part A4 from plan — enforce `invalidation_trigger` + `expected_holding_period_days` + `thesis_type` on all buys at the JSON-schema + consensus level.
- [ ] Part A5 full wiring — auto-attach trailing stops on every normal debate BUY fill inside `execute_consensus.py` (the `submit_trailing_stop` method exists; force_deploy already uses it; execute_consensus's happy-path `submit_signal_order` branch still needs the companion call added).
- [ ] Build the congressional copy-trade + CSP wheel surfaces gated by `is_adventurous_mode()` (per approved plan Part B3 + B4).

---

## Known gotchas

- **`.env` vs bash defaults.** `run_debate.sh` now sources `.env` before any `export VAR="${VAR:-default}"`. If you add a new env-gated flag, put it in `.env` and the script will pick it up; the bash default only fires if `.env` is missing or unset. A missing `.env` leaves `LADDER_CASCADE=shadow` (fail-safe) and `EXPERIMENT_MODE=slow_swing` (via `get_experiment_mode`'s fallback).
- **Force-deploy won't run on a stale consensus.** The script requires `decided_at` within 24h. If something crashed the pre-market debate, the force-deploy refuses with a clear error rather than acting on day-old signals.
- **Theme-concentration guard always allows slot 1 in a bucket.** Otherwise the very first deployment into an empty portfolio would trip the guard and reject every candidate (1 candidate = 100% of invested value = breaches 60% cap trivially). The guard trips only on slot 2+ within a bucket. This is the right call but worth knowing.
- **Native Alpaca trailing stops use `time_in_force="gtc"` by default.** Survive across sessions. Alpaca does its own DAY/GTC swap at close.
- **Experiment kill switch is a simple JSON file.** Operator clears by deleting `data/state/experiment_kill_switch.json` or setting `{"active": false}` inside it. There's no auto-recovery logic yet.
- **MAX_POSITION_PCT in `.env` currently overrides to 0.10** (10%) despite `policy_constants` saying 0.15 (15%). Config honors env. This only matters for someone reading `load_config()` output — the `policy_constants` / GUARDRAILS claim is 15%, but the live runtime value is 10% until `.env` is updated. Flag or fix in a doc-sweep next session.

---

## Don't touch

- Anything under `data/` — that's live trading state (decisions, snapshots, kill switches). Let the production scripts write to it.
- `data/hermes/track_record.json` and the `*_brief.md` files — they mutate on the weekly cron, manual edits will drift.
- `scripts/run_debate.sh`'s model-fallback chain and OAuth scrub list. They exist because of specific production incidents; changes need their own context.

---

## Verification before next session

```bash
cd /Users/davidsopenclaw/projects/Trading-Agent-
source .venv/bin/activate

# 1. All tests
pytest -q
# Expect: 434 passed

# 2. GUARDRAILS.md in sync with code
python scripts/render_guardrails.py --check
# Expect: exit 0, no output

# 3. Bash syntax on the two new wrappers
bash -n scripts/run_force_deploy.sh scripts/run_monthly_synthesis.sh
# Expect: no output

# 4. Force-deploy dry run (no orders submitted)
DRY_RUN=1 bash scripts/run_force_deploy.sh
# Expect: plan JSON printed; 0 fills; 0 errors

# 5. LADDER_CASCADE env is honored from .env
grep '^LADDER_CASCADE=' .env
# Expect: LADDER_CASCADE=shadow (fail-safe)
```

---

## Key file pointers (copy-paste for the new chat)

- Audit + plan that drove this session: `/Users/davidsopenclaw/.claude/plans/plan-the-best-solution-rippling-axolotl.md`
- Canonical constants: `src/trading_agent/policy_constants.py`
- Force-deploy entry: `src/trading_agent/force_deploy.py` + `scripts/run_force_deploy.sh`
- Monthly termination gate: `src/trading_agent/monthly_synthesis.py` + `scripts/run_monthly_synthesis.sh`
- Experiment-mode clamp: `src/trading_agent/experiment.py` (see `get_experiment_mode`, `_experiment_terminated`, `is_adventurous_mode`)
- Kill-switch path honored by both sides: `data/state/experiment_kill_switch.json`
- GUARDRAILS.md auto-renderer: `scripts/render_guardrails.py`
- Decision journal (where all trades get attributed for monthly assessment): `src/trading_agent/decision_journal.py` + `data/decisions/*.json`

---

## Numbers

- Tests at session start: 396 passing
- Tests at session end: **434 passing (+38 new)**
- New files: 10
- Modified files (mine): 14
- Lines added (my work): ~1,400 net
- Time-sensitive deliverable: **force-deploy must fire before or at Monday 2026-04-20 market open (9:30 AM ET)**
