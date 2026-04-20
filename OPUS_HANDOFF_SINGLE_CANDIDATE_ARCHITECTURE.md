# Handoff: Trading-Agent single-candidate decision bug

_Last updated: 2026-04-15 EDT_

---

## ✅ Resolution status (2026-04-15)

**The architectural problem described below has been addressed in code.** This
document is preserved as the original problem framing — the work referenced
here is now built and waiting for shadow rollout.

**What was built:** Option B from the recommended approaches section — a
pure-Python walk over alternatives that Scout/Sage already return. Zero extra
LLM cost, deterministic, gated behind a feature flag.

**Where it lives:**
- Phase 0 commit: `c63c81a` — defensive JSON parser swap (precondition)
- Phase 1 commit: `b1cc755` — full cascade implementation
- Branch: `ladder-cascade-phase-0` (not yet merged to `main`)
- Active doc: [HANDOFF_LADDER_CASCADE.md](HANDOFF_LADDER_CASCADE.md) — full
  rollout protocol, what was changed, what's next

**Behavior in production:** unchanged until `LADDER_CASCADE=shadow` (or `1`)
is set in `.env`. The feature is **gated**, not live.

**What's deferred:**
- Option A — second-pass Sage call when cascade exhausts. Tracked as a
  follow-up upgrade if Phase 2 paper observation shows cascade alone is
  insufficient.
- Option C — full allocator rewrite. Tracked as the long-term clean
  architecture; depends on multi-position signal schema arriving first.

The problem statement, recommended architecture, and concrete examples below
remain accurate as **why** the cascade was built. They are no longer a
specification of what to build — they are the historical context.

---

## Problem statement

Trading-Agent is currently **too single-candidate oriented**.

It does build a multi-symbol research board, but the end-to-end decision path still collapses too early into **one chosen symbol** plus a binary outcome:
- trade that symbol
- or hold

That means the bot can see multiple plausible deployment options, reject the top pick for weak conviction / timing / policy reasons, and then still fall back to **hold cash** instead of moving to the next-best candidate.

This is the core architectural problem we identified.

## Why this matters

David's real objective is **portfolio deployment with a ~30% cash reserve**, not one-off stock picking for its own sake.

When the portfolio is badly underinvested, the system should not behave like:
1. pick one symbol
2. debate that symbol
3. if confidence is slightly weak, hold cash

It should behave more like:
1. build a ranked board of deployment candidates
2. debate the best candidate
3. if that candidate fails, evaluate the next-best valid candidate
4. continue until either:
   - a trade is justified, or
   - the whole board is genuinely too weak

Right now the architecture is too close to:
> one winner or nothing

That is why the bot can remain massively underdeployed even when there are acceptable alternatives in bonds, gold, beta, or secondary equity names.

## What is already true in the code

### 1) The system already looks at multiple symbols
`src/trading_agent/market_research.py` scans a broad universe including:
- equities: AAPL, MSFT, NVDA, AMZN, META, GOOGL, etc.
- beta/indexes: SPY, QQQ, IWM, DIA, VTI
- bonds/cash-like: TLT, IEF, SGOV
- commodities/defensive alternatives: GLD, USO

### 2) The system already computes a ranked candidate board
Research output already includes fields like:
- `symbol`
- `long_score`
- `tier`
- `setup_ready`
- `deployment_bucket`
- `summary`

So this is **not** a case of the bot only seeing one thing from the beginning.

### 3) The final decision path still collapses to one symbol
The downstream debate / consensus / execution flow still expects a single main action:
- `action`
- `symbol`
- `side`
- `size_multiplier`

That makes the architecture effectively:
> many candidates in, one debated pick out

If that one pick fails conviction, the usual result is hold.

## What we observed in practice

### Example failure mode
The bot can say something like:
- META is best
- but conviction is slightly too weak
- therefore hold

But this skips the more important portfolio question:
- if META is weak, is **NVDA / MSFT / SPY / TLT / GLD / IEF** good enough?

That missing fallback path is the real problem.

### Why this becomes dangerous
Because the portfolio has been sitting with a huge deployment gap (often ~78-83% cash), the current architecture can accidentally convert:
- healthy caution
into
- chronic underdeployment

That is not the intended behavior.

## What was already patched recently
These are important but **not the same problem**:

### Recently fixed / improved
- `run_debate.sh` shell/runtime bugs (`DATA_DIR`, `ALPACA_PAPER` unbound variable issues)
- execution/reporting mismatch around `latest_signal.json` vs `consensus.json`
- Mission Control latest debate card now resolves the matching Opus explanation by `signal_id`
- deployment policy got tighter:
  - baseline cash reserve still ~30%
  - target invested floor increased to push deployment harder
- policy/prompt context now explicitly says bonds/gold are valid deployment vehicles when equities are weak

### Still not fixed by those patches
Even after those fixes, the system still lacks a real:
- **candidate ladder / fallback selection architecture**
- **multi-candidate deployment allocator mindset**

That is the real design gap.

## The design issue in one sentence

The system currently answers:
> "What is the single best trade right now?"

But David actually needs it to answer:
> "Given the whole board and the current portfolio, what is the next best way to deploy capital while keeping about 30% cash?"

Those are not the same question.

## Recommended architecture change

## Goal
Move from **single-candidate winner-take-all** to **ranked candidate ladder with fallback**.

## Proposed behavior

### Step 1 — Build a ranked board
Research should output a top board that is already grouped by deployment type, e.g.:
- primary equity candidates
- secondary equity candidates
- index/beta fallback
- bonds/gold fallback

### Step 2 — Debate the top 3 explicitly
The debate prompt should require:
- ranking the top 3 serious candidates
- naming why #1 beats #2 and #3
- naming the best fallback if #1 is rejected

### Step 3 — Add fallback selection after hold/weak-confidence rejection
If the top candidate ends as:
- weak conviction
- bad timing
- blocked
- not executable

then the system should **not** immediately default to hold.

Instead it should ask:
> Given that candidate #1 is rejected, is candidate #2 or #3 the correct deployment action?

### Step 4 — Only hold when the ladder is exhausted
Hold should mean:
- top candidate rejected
- next-best candidates rejected
- fallback deployment assets rejected
- therefore cash is genuinely best

That is a much stronger standard than the current behavior.

## Minimal implementation direction

A likely pragmatic path:

### Option A — Two-pass debate
1. Pass 1: produce ranked shortlist + preferred winner
2. Pass 2: if winner fails conviction / execution threshold, rerun constrained fallback decision over the remaining shortlist

### Option B — Consensus-aware fallback
Keep the existing research/debate, but modify post-debate logic:
- if final outcome is hold because winner is weak
- and portfolio is materially underinvested
- rerun selection over remaining high-ranking candidates / fallback buckets

### Option C — Explicit deployment allocator lane (best long-term)
Separate the system into:
- candidate generation
- ranking
- deployment allocator
- debate on only the top small set

This is more work, but is the clean architecture.

## Constraints to preserve

Any redesign should still preserve:
- no forced garbage trades just to deploy
- no going below the cash reserve floor
- respect for concentration limits
- policy blocks on naked shorting / illegal actions
- honesty when all candidates are weak

The point is **not** to overtrade.
The point is to stop using a one-pick architecture that overproduces hold decisions in an underinvested portfolio.

## Concrete examples the new logic should handle

### Scenario A
- top pick = META
- rejected for weak conviction
- second-best = NVDA
- third-best = GLD
- portfolio cash = 78%

Current bad behavior:
- hold

Desired behavior:
- evaluate NVDA / GLD as fallback deployments before settling on hold

### Scenario B
- all equities are overbought / weak volume
- TLT / IEF / GLD offer acceptable defensive deployment
- cash is far above reserve target

Current bad behavior:
- hold cash

Desired behavior:
- choose the best acceptable non-equity deployment vehicle

### Scenario C
- all candidates genuinely weak
- fallback assets also unattractive
- concentration / policy constraints bind

Desired behavior:
- hold, explicitly and honestly

## Files likely relevant for implementation

- `src/trading_agent/market_research.py`
- `src/trading_agent/debate_helpers.py`
- `src/trading_agent/consensus.py`
- `src/trading_agent/policy.py`
- possibly `src/trading_agent/execute_consensus.py`
- `scripts/run_debate.sh`

## Bottom line

The issue is **not** that the system sees only one symbol from the start.

The issue is that it still behaves too much like a **single-pick funnel**, when it should behave like a **portfolio deployment ladder**.

That is the problem Opus should solve in the next draft:

> How do we redesign the Trading-Agent so it can see the whole board, preserve discipline, keep ~30% cash, and move to the next-best deployment candidate instead of reflexively falling back to hold?
