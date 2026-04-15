# Execution Plan: Trading-Agent v2 Data Lanes

## Context

The canonical plan lives at `~/projects/Trading-Agent-/docs/plans/2026-04-14-v2-data-lanes-plan.md` and defines 10 TDD-shaped tasks to split Trading-Agent into explicit regime/discovery/enrichment/debate-packet/debate/execution/portfolio lanes with JSON artifacts.

This file is the **meta-plan**: how to actually execute that plan end-to-end given the current repo state. The v2 plan itself is the source of truth for each task's files, tests, and commit messages — we do not restate it here.

## Current architecture snapshot (pre-execution)

Brief restatement so this file stands alone for handoff. Full detail lives in the canonical plan and `PIPELINE_OVERVIEW.md`.

- **Debate flow today**: `scripts/run_debate.sh` (30KB) runs guard checks, then inline-fetches market data, computes technical indicators, gathers portfolio context, and prepares debate context. Scout → Sage → Scout rebuttal → `consensus.py` produces a deterministic signal artifact → `scorekeeper.py` archives the debate. Ingestion is mixed together; there is no canonical `debate_packet`.
- **Execution flow today**: `scripts/run_execute_latest.sh` (new, ~1.3KB) reads the latest approved signal artifact in a separate window — this is already correctly decoupled and should not be touched by this plan.
- **Artifact layer today**: `src/trading_agent/artifacts/` has `signal_schema.py`, `execution_result_schema.py`, `portfolio_review_schema.py`, plus shared `artifact_io.py` for latest+archive writes. `data/market/`, `data/signals/`, `data/state/`, `data/logs/`, `data/hermes/` exist. Missing dirs (`discovery/`, `fundamentals/`, `decision_inputs/`, `execution/`, `portfolio_review/`, `portfolio/`) will be created by their respective lane tasks.
- **Portfolio path today**: `sync_portfolio.py` exists (untracked). No standalone `portfolio_review.py` module yet — review logic is still in the debate path.

## Current state (from exploration)

- **Task 1 (docs)**: DONE — plan doc, PIPELINE_OVERVIEW.md, ARCHITECTURE.md all present.
- **Tasks 2–6 (schemas + regime/discovery/fundamentals/debate_packet lanes)**: MISSING — no modules, no scripts, no per-lane tests.
- **Task 7 (debate consumes packet)**: PARTIAL — `debate_helpers.py` (492 LOC) and `market_research.py` (868 LOC) still fetch inline.
- **Task 8 (data-lane wrapper + cron)**: MISSING — `run_debate.sh` (30KB old-style) still exists; no `run_data_lane.sh`.
- **Task 9 (portfolio review uses enrichment)**: PARTIAL — `sync_portfolio.py` exists but untracked; no standalone `portfolio_review.py` module.
- **Task 10 (E2E)**: MISSING — data dirs `discovery/`, `fundamentals/`, `decision_inputs/`, `execution/`, `portfolio_review/` do not exist yet.
- **Git**: 1 ahead of origin/main, 16 modified, ~45 untracked. Dirty tree is a blocker for clean per-task commits.
- **Tests**: pytest baseline exists (`pyproject.toml` + `conftest.py`, 23 test files). Runnable with `pytest -q`.

## Execution strategy

Use the **`superpowers:subagent-driven-development`** skill. Each v2-plan task is already self-contained (files list + failing test → implement → pass → commit), which is exactly the shape that skill expects. Dispatch one subagent per task with the plan file path and the task number; review the diff + test output before moving on.

### Phase 0 — Stabilize working tree (HARD GATE before any task)

**Do not begin Task 2 until the Trading-Agent working tree is stabilized.** "Dirty tree" is too vague; this repo has real work mixed with junk, and treating all untracked files as equal will cause silent loss. Phase 0 is a hard gate — no subagent dispatch until it passes.

1. Run `git status` in `~/projects/Trading-Agent-/` and capture the full output.
2. **Classify every untracked file explicitly** into one of: (a) intentional in-progress work to keep, (b) junk / local scratch to discard, (c) unknown — investigate. Record the classification in a temporary note. No blanket `git add .` and no blanket `git clean`.
3. For modified files: same classification — which diffs are real work vs. accidental edits.
4. With user confirmation, stabilize via one of:
   - **Named stash**: `git stash push -u -m "pre-v2-lanes-2026-04-14"` for anything uncertain.
   - **Checkpoint commit**: a single `chore: checkpoint before v2 lanes` commit for intentional in-progress work that should stay on the branch.
   - Explicit deletion only for files confirmed junk, shown to the user by name first.
5. Confirm the tree is clean: `git status` shows nothing pending.
6. Confirm `pytest -q` passes on the stabilized baseline. If it doesn't, fix or quarantine tests before proceeding — otherwise every subsequent task's "re-run tests" step is noise and you won't know whether a failure is new or pre-existing.
7. Tag the baseline commit SHA in this file or a scratch note so we can diff the full v2 effort later.

### Phase 1 — Foundation (Task 2)
- Dispatch subagent on Task 2 (artifact schemas: regime, discovery, debate_packet).
- Verify: `pytest tests/test_artifacts.py -q` PASS, commit made, diff scoped to `src/trading_agent/artifacts/` + `tests/test_artifacts.py`.

### Phase 2 — Lanes (Tasks 3 → 4 → 5, strictly sequential)
- Task 3: regime snapshot.
- Task 4: discovery.
- Task 5: fundamentals enrichment.
- Must be sequential (not parallel) because Task 6 reads all three lane artifacts; parallel diffs on `valuation.py` / `market_research.py` would conflict.

### Phase 3 — Packet + Debate integration (Tasks 6 → 7)
- Task 6: debate packet assembler.
- Task 7: swap debate ingestion to read the packet.

> **⚠ TASK 7 IS THE MAIN REGRESSION RISK IN THE WHOLE PLAN.**
>
> `run_debate.sh` is 30KB and `debate_helpers.py` is ~492 LOC. This is the step where you can silently:
> - break the currently-working debate flow,
> - reintroduce execution coupling that `run_execute_latest.sh` already correctly decoupled,
> - break Scout/Sage prompt wiring,
> - lose valuation / portfolio context that today flows through inline assembly.
>
> **Rules for Task 7:**
> - Do NOT combine it with any adjacent cleanup, refactor, rename, or "while I'm here" edit. Ingestion swap only.
> - Before committing, diff every touched file and confirm no behavior change beyond ingestion source.
> - After commit, MANDATORY paper-mode dry run: `RUN_EXECUTION=0 DEBATE_MODE=premarket ./scripts/run_debate.sh`. Compare the resulting signal artifact to a pre-Task-7 baseline signal — packet-derived context should be present, valuation should not collapse to `unavailable`, portfolio context should still be populated.
> - If the dry run regresses, stop immediately. Do not proceed to Phase 4.

### Phase 4 — Ops + portfolio + E2E (Tasks 8 → 9 → 10)
- Task 8: `run_data_lane.sh` wrapper + cron template. Do NOT install cron entries yet — just update `scripts/cron-entries.txt`. Cron installation is a separate user-confirmed step.
- Task 9: portfolio review consumes enrichment artifacts.
- Task 10: E2E verification — run data lane, run debate with `RUN_EXECUTION=0`, inspect `data/signals/latest_signal.json`, run focused test suite, then full `pytest -q`.

## Critical files to watch

- `src/trading_agent/artifacts/__init__.py` — will be modified in Tasks 2, 3, 5, 6. Watch for import churn.
- `src/trading_agent/debate_helpers.py` — touched in Tasks 6 and 7. Largest refactor surface.
- `src/trading_agent/market_research.py` (868 LOC) — modified in Tasks 4 and 7. Highest risk of merge-style conflicts if phases run out of order.
- `src/trading_agent/valuation.py` — modified in Task 5 only. Reuse existing normalization functions; do not rewrite.
- `scripts/run_debate.sh` — 30KB, modified only in Task 7. Prefer surgical edits over rewrite.
- `scripts/cron-entries.txt` — Task 8 only. Template update, not cron install.

## Reuse (do not reinvent)

- Existing artifact schemas: `signal_schema.py`, `execution_result_schema.py`, `portfolio_review_schema.py` — mirror their style for the three new schemas in Task 2.
- Existing artifact writer pattern in `src/trading_agent/artifacts/artifact_io.py` — reuse for latest + archive writes in every lane.
- Existing valuation normalization in `valuation.py` — Task 5 should call it, not duplicate it.
- Existing `conftest.py` + pytest fixtures — new lane tests should reuse them.

## Verification (end-to-end)

Exactly as defined in Task 10 of the source plan:
1. `bash scripts/run_data_lane.sh` → fresh regime/discovery/fundamentals/debate-packet artifacts.
2. **Explicit artifact freshness check** — open each of the following and confirm `generated_at` is from this run (not a stale prior value) and that `fresh_until` / TTL metadata is present and in the future:
   - `data/market/latest_regime.json`
   - `data/discovery/latest_candidates.json`
   - `data/fundamentals/latest_fundamentals.json`
   - `data/decision_inputs/latest_debate_packet.json`
   - Also confirm the debate packet's `freshness` map shows all lanes `ok: true`. A "pass" on stale `latest_*` files with old timestamps is not a pass.
3. `RUN_EXECUTION=0 DEBATE_MODE=premarket ./scripts/run_debate.sh` → successful debate, signal artifact written, packet-derived context (valuation ≠ blindly `unavailable`).
4. `pytest tests/test_artifacts.py tests/test_market_research.py tests/test_debate_helpers.py tests/test_consensus.py tests/test_valuation_v2.py tests/test_sync_portfolio.py -q` → PASS.
5. `pytest -q` (full suite) → PASS.
6. Inspect `data/signals/latest_signal.json` for valid `signal_id` + packet-derived fields + fresh `generated_at`.

## Guardrails

- **Paper mode only** for all verification runs (`RUN_EXECUTION=0`). No live trades during this execution.
- **No cron installation** as part of this plan — Task 8 only updates the template file. A separate user-confirmed step installs the crons after E2E passes.
- **One task = one commit**, as specified in the source plan. If a task's scope grows, stop and reassess rather than expanding the commit.
- **Stop on red**: if any task's tests fail after implementation and the root cause isn't obvious within one debug pass, stop and report — do not keep stacking tasks on a broken foundation.
