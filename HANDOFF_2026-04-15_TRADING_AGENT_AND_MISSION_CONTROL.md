# Handoff — Trading-Agent + Mission Control

_Last updated: 2026-04-15 EDT_

## What we did

### Trading-Agent runtime and execution
- Verified the Trading-Agent pipeline live on David's machine.
- Confirmed that the system can complete Scout → Sage → rebuttal → consensus.
- Ran a full end-to-end execution path and confirmed a real paper trade was placed:
  - **NVDA buy** was added to the Alpaca paper account.
- Identified and patched a major execution/reporting bug:
  - `run_debate.sh` Stage 8 was incorrectly passing `consensus.json` into the executor instead of `latest_signal.json`.
  - This caused execution artifacts to claim the signal was non-executable even when a real broker order had been placed.
- Patched `execute_consensus.py` CLI serialization so refusal/skipped paths no longer crash on `PosixPath` JSON serialization.

### Trading-Agent shell/runtime bugs
- Identified and patched `DATA_DIR` unbound-variable bug in `run_debate.sh` summary/explanation wiring.
- Identified and patched `ALPACA_PAPER` unbound-variable bug in `run_debate.sh`.
- Verified the shell/runtime path with focused tests and safe reruns.

### Claude / Sage debugging
- Confirmed the Sage/Claude failure was not just a prompt issue.
- Direct `claude -p` probe returned **401 Invalid authentication credentials**.
- `claude auth status` reported logged-in state anyway, indicating broken/stale Claude Code auth/session behavior.
- Checked Anthropic status page and found an active incident affecting Claude.ai / Claude Code login/auth behavior.

### Trading-Agent policy / deployment behavior
- Confirmed the project had the *idea* of a 30% reserve, but it was not enforced strongly enough in actual decision logic.
- Tightened deployment policy so the bot now explicitly targets roughly:
  - **30% cash reserve**
  - **70% invested floor** in normal / unknown conditions
  - **65% invested floor** in chop / risk-off conditions
- Strengthened policy context so the bot explicitly recognizes:
  - huge cash drag is a real problem
  - bonds / gold are acceptable deployment vehicles when equities are weak
- Tightened market research behavior so fallback deployment candidates are promoted more aggressively when the portfolio is underinvested and clean equity setups are absent.

### Mission Control trading page
- Audited the live page on port `7777` and found stale + incomplete UI behavior.
- Confirmed the latest debate card was originally using the thin consensus summary instead of the Stage 9 Opus explanation.
- Patched Mission Control so the **latest debate card** resolves the correct Opus explanation by `signal_id`, including archive fallback when `latest_explanation.json` belongs to a newer signal.
- Confirmed the page now shows real Opus sections like:
  - headline
  - what happened
  - why this trade
  - why now
  - why not bigger
  - operator take
- Audited the **Debate History → Summary** tab and confirmed it was still using generic boilerplate from `buildDecisionWhySummary(d)` and `d.reason`.
- Patched Debate History summary rendering so it now extracts and shows the actual historical why/reasoning from archived artifacts/raw log text instead of generic filler.
- Rebuilt and restarted Mission Control cleanly, then rechecked live on `http://localhost:7777/alpaca-trading`.

## Important files created
- `PROJECT_SCOPE.md`
- `OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md`
- `HANDOFF_2026-04-15_TRADING_AGENT_AND_MISSION_CONTROL.md` (this file)

## Important docs already in the repo
- `STATUS.md`
- `AGENT_JOURNEY.md`

## Core architectural issue identified
The system is still too **single-candidate oriented**.

It already:
- scans many symbols
- builds ranked candidate boards
- compares multiple names

But the downstream decision architecture still collapses too early into:
- one chosen candidate
- then either trade or hold

That means if the top pick weakens, the bot can still fall back to hold too easily instead of moving to the next-best valid deployment candidate.

This is the key design problem captured in:
- `OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md`

## Current known state
- Trading-Agent can run end to end.
- Mission Control latest debate UI is now much better grounded in real explanation text.
- Debate History summary tab now uses real why text instead of generic bullets.
- The system can place real paper trades.
- The deployment-policy direction is now closer to David's intent.

## Remaining issues / next steps
1. **Portfolio allocator problem still not fully solved**
   - The bot now sees and reasons over multiple candidates better than before.
   - But it still needs a proper fallback / candidate-ladder / allocator step instead of effectively collapsing to one winner and then hold.

2. **Deployment behavior still needs live observation**
   - We patched the policy and candidate promotion.
   - Need more live cycles to see whether it actually rotates into bonds/gold/beta when equities are weak instead of over-holding cash.

3. **Claude auth/session still needs eventual cleanup**
   - Anthropic incident likely contributed.
   - If Claude Code keeps returning 401 after incident recovery, local auth refresh/relogin will likely be needed.

## Recommended next reading order for future work
1. `PROJECT_SCOPE.md`
2. `STATUS.md`
3. `AGENT_JOURNEY.md`
4. `OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md`
5. this file

## Bottom line
We moved the project from messy/confusing runtime + UI behavior toward a much more honest, inspectable system.

The next real leap is not another cosmetic patch.
It is turning Trading-Agent from a one-pick funnel into a **real portfolio deployment ladder / allocator** that can preserve a ~30% reserve while moving intelligently through multiple alternatives instead of defaulting too easily to hold.
