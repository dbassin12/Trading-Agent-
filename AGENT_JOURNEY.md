# Trading-Agent Journey Log

_Last updated: 2026-04-15 EDT (Phase 0 + Phase 1 of Ladder Cascade shipped)_

This file logs the actual journey of turning Trading-Agent from a promising repo into a working paper-trading multi-stage agent system.

It is intentionally not a clean architecture doc.
It records what broke, what we learned, what got fixed, and how the scope evolved.

---

## 1. Original Goal

The original goal was straightforward:
- build an autonomous trading agent
- use a debate architecture instead of one-shot trading logic
- paper trade first through Alpaca
- surface results in Mission Control
- eventually move toward a real agentic portfolio manager rather than a toy stock picker

At first, the practical question was mostly:

**What should we buy?**

That turned out to be too small a frame.

By the end of this round of work, the more honest question became:

**What should we buy, what do we already own, and what should we still hold / trim / exit / add?**

That shift matters. It changed the architecture.

---

## 2. The Core Architecture We Were Trying to Build

The intended shape of the system was:

1. **Scout** analyzes the market and proposes the best trade thesis
2. **Sage** critiques Scout's reasoning
3. **Scout rebuttal** updates or defends the thesis
4. **Consensus** decides the final action deterministically
5. **Execution** places the order if allowed
6. **Scorekeeper** logs the debate and later outcomes
7. **Mission Control** shows what happened

This is the right basic structure.

But the implementation had a long blocker chain before it actually worked.

---

## 3. The Real Runtime Blocker Chain

We did not trust the docs.
We ran the actual system on David's machine and followed the blocker chain in order.

### 3.1 Missing environment
- `.venv` was missing
- `scripts/run_debate.sh` expected `.venv/bin/activate`
- fixed by creating the venv and installing dependencies

### 3.2 Missing dependency
- runtime failed with:
  - `ModuleNotFoundError: No module named 'pytz'`
- fixed locally by installing `pytz`

### 3.3 Missing credentials
- runtime failed because Alpaca paper credentials were not present in repo-local `.env`
- fixed by adding the paper keys to `~/projects/Trading-Agent-/.env`

### 3.4 Bad / stale key pair
- Alpaca returned `401 Authorization Required`
- fixed by replacing old credentials with a current paper key pair

### 3.5 macOS shell portability bug
- debate script failed with:
  - `timeout: command not found`
- the script assumed GNU `timeout`
- fixed by patching `run_debate.sh` to use `timeout` or `gtimeout` and fail cleanly if neither exists

This got the debate farther, but not all the way.

---

## 4. The Rebuttal Failure That Wasn't Really a Rebuttal Failure

Once the script got deeper into the pipeline, Stage 5 started failing:
- Scout rebuttal would be marked failed
- kill switch would activate
- logs said all Scout models failed on rebuttal

That looked like a model failure.
It wasn't.

### What we found
The important clue was this:
- `data/signals/rebuttal_raw.txt` existed
- it contained valid rebuttal JSON
- but the shell still marked the stage as failed

### Root cause
The OpenClaw path in `run_debate.sh` used a brittle shell pipeline:
- `openclaw ... --json`
- piped through `sed`
- piped into `_openclaw_extract.py`
- all under `set -o pipefail`

That created two failure modes:
1. OpenClaw could emit valid output but exit nonzero afterward, causing a false failure
2. The extractor could get empty or malformed stdin and fail to parse JSON

### Fix
We patched the wrapper so it:
- captures raw OpenClaw output first
- extracts from the raw file robustly
- treats valid extracted output as success
- only fails when no valid payload exists

### Why this mattered
This was a turning point.
It proved the system was not “bad at debating.”
It was failing because of runtime wiring.

That distinction matters for trust.

---

## 5. The Execution Bug After Debate Finally Worked

Once the rebuttal bug was fixed, the pipeline finally made it through:
- Scout
- Sage
- Scout rebuttal
- consensus
- scorekeeper
- execution handoff

Then execution failed with:
- `sqlite3.OperationalError: no such column: signal_id`

### Root cause
The DB schema in `src/trading_agent/db.py` tried to create an index on `trades.signal_id` before the migration had added the column on older DBs.

### Fix
We moved index creation so it happens after migrations.

### Result
After that:
- execute-only path worked
- full debate + execution path worked
- paper orders were actually submitted to Alpaca

That was the point where the project stopped being theoretical.

---

## 6. The First Real Paper Orders

Two honest paper Alpaca orders were submitted during validation:

1. execute-only validation order
2. full debate validation order

This mattered because it proved:
- the signal path worked
- the execution path worked
- the DB logging worked
- the Alpaca connection worked
- the portfolio sync worked

It also surfaced a practical lesson:

**Validation can create duplicate paper positions if you test both execute-only and full debate execution back-to-back.**

That is not a theory problem. That is an operational workflow issue.

---

## 7. Mission Control Was Lying About Historical Reasoning

Mission Control was showing the message:

> Full Scout/Sage/rebuttal reasoning files were not archived for this historical debate. Showing the preserved pipeline log instead.

That was misleading.

### What was actually true
The reasoning was already archived in `data/scorekeeper.db`.
The UI simply only knew how to read the current live files for the latest debate.
For older debates it fell back to log-only mode.

### Fix
Mission Control was patched to load archived reasoning from `scorekeeper.db` for historical debates.

### Why this mattered
This was about trust again.
If the UI says data is missing when it isn't, the operator stops trusting the system.

---

## 8. Why the Bot Bought GOOGL

The bot did not buy GOOGL because of a hardcoded rule.
It bought GOOGL because:
- both models converged on it
- the regime was risk-on
- the portfolio was severely underinvested
- GOOGL looked less stretched than hotter names like AMD and AMZN

The reasoning was mostly based on:
- regime
- breadth
- sector leadership
- RSI / extension
- volume context
- deployment pressure
- candidate comparison

That exposed another weakness:

**the system had much better market/tape logic than valuation logic.**

That became the next major theme.

---

## 9. The Valuation Realization

David pointed to an older Claude-built tool on the Desktop:
- `~/Desktop/Trading Agent/valuationlabv5.html`

We reviewed it.

### What it had that the live bot did not
- owner-earnings DCF
- bear / base / bull scenario valuation
- bank-specific DDM + P/TBV logic
- implied annual return
- max buy price for target return
- comparison to historical P/E norms

### Honest conclusion
That old valuation lab had a better valuation brain than the live trading bot.

The live bot had:
- technicals
- regime
- deployment context
- LLM judgment

The older valuation lab had:
- a real valuation framework
- but with manually entered assumptions and hardcoded data

The correct conclusion was not “throw one out.”
It was:

**combine them.**

Use the old valuation ideas as a seed for Trading-Agent v2.

---

## 10. Valuation Layer v1 Added to Trading-Agent

As a first step, we added a lightweight valuation layer into the live bot.

### What got added
Per candidate, when available:
- trailing P/E
- forward P/E
- price/sales
- EV/EBITDA
- revenue growth
- earnings growth
- next earnings date

### Prompt impact
The candidate board now includes a valuation/fundamentals line.
Scout and Sage are explicitly told to classify a thesis as:
- momentum
- valuation rerating
- both
- neither

### Honest status
This is not a full valuation engine yet.
It is a useful first layer.

The planned v2 path is to port the strongest pieces of `valuationlabv5.html` into the live trading system:
- owner earnings DCF
- scenario weighting
- implied annual return
- max price for target return
- bank-specific valuation path
- historical multiple sanity check

---

## 11. The Biggest Strategic Shift: Whole Portfolio, Not Just New Buys

This was the most important conceptual shift in the project.

At first the bot was mostly answering:

**What should we buy now?**

But that is incomplete.
A real portfolio agent also has to answer:
- should we still hold this?
- should we trim this?
- should we add to this?
- should we exit this?

That realization changed the architecture.

---

## 12. Portfolio Review v1

We built a first-pass deterministic holdings review engine.

### Current output per holding
- symbol
- shares / market value / portfolio weight
- unrealized P/L
- technical/trend summary
- valuation/fundamentals summary
- next earnings date
- action: `hold` / `trim` / `exit` / `add`
- short reason

### Current heuristics
- oversized concentration (`portfolio_weight >= 20%`) → `trim`
- `expensive_weak_growth` + weak technicals → `exit`
- `growth_premium` + strong trend → `hold` unless overconcentrated
- `rerating_candidate` + strong trend + underweight (`portfolio_weight <= 8%`) → `add`
- earnings within 14 days → caution flag

### Current status
This is v1.
It is intentionally simple.
But it marks the moment the system started becoming a portfolio manager instead of just a buy engine.

---

## 13. Mission Control Portfolio Review UI

Once portfolio review existed, it needed to be visible.

Mission Control was patched to display a Portfolio Review section on the Alpaca Trading page.

It now shows:
- summary line
- heuristics/rules
- per-holding table with action, weight, P/L, technicals, valuation, earnings, cautions, and reason

That means the operator can now see:
- current positions
- current review recommendations
- current debate history
- current portfolio deployment status

in one place.

---

## 14. The Cron / Job Architecture Lesson

David made an important observation during the process:

**Do not put everything into one giant cron job.**

That is correct.

The clean architecture should be:

1. **Debate job**
   - what should we buy / sell / consider now?
   - outputs a signal artifact

2. **Execution job**
   - executes the latest valid signal for the current window
   - should never rerun debate

3. **Portfolio review job**
   - independently evaluates current holdings
   - recommends hold / trim / exit / add

This separation makes the system:
- easier to debug
- less fragile
- more auditable
- more honest about where failures happen

---

## 15. Where the System Is Now

The system now has:
- working debate pipeline
- working execute-only path
- real paper Alpaca execution
- scorekeeper logging
- Mission Control history with archived reasoning
- lightweight valuation layer
- portfolio review v1
- Mission Control portfolio review UI

That is a huge jump from where it started.

But it is still not done.

---

## 16. What Still Needs to Happen

### Near-term
- make portfolio review its own scheduled lane
- make valuation more rigorous by porting the strongest parts of `valuationlabv5.html`
- improve live fundamentals reliability for held names
- decide how trim / exit recommendations should eventually influence execution

### Medium-term
- add better historical valuation context
- improve earnings-event handling
- make portfolio review visible and central in daily decision-making
- reduce duplicate execution risk during validation workflows

### Big-picture goal
Turn Trading-Agent from:
- a debate-based buy picker

into:
- a real portfolio-management agent with separated jobs for:
  - new decisions
  - execution
  - portfolio supervision

---

## 17. The Real Story

The story of this agent is not:
- “we built a trading bot and it worked.”

The real story is:
- we built a promising architecture
- discovered the live runtime was full of hidden failure points
- fixed the plumbing step by step
- learned that execution honesty matters more than nice docs
- realized valuation was too weak
- realized the system was asking the wrong initial question
- shifted from single-trade thinking to portfolio thinking

That is the actual journey.

And that shift — from **trade picker** to **portfolio manager** — is the real beginning of version 2.

---

## 18. The Single-Candidate Collapse, Named

After the portfolio-aware shift in section 11, a quieter but equally
important problem became visible:

**The system knew about many symbols, but the decision pipeline still
collapsed to one.**

Concretely:
- `market_research.py` scanned ~30 symbols and ranked a candidate board
- the debate prompts named one primary pick (Scout's #1)
- consensus operated on that single symbol
- if the primary's conviction was weak, the system defaulted to **hold cash**

That meant the bot could see TLT, GLD, NVDA, MSFT all sitting on the board,
reject META for slightly weak conviction, and still hold 78–83% cash against
a 30% reserve target. **Healthy caution had become chronic underdeployment.**

This wasn't a bug in any single function. It was a *funnel shape*. The
research layer fanned out, the decision layer collapsed, and there was no
ladder between the two.

We documented this in
[OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md](OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md)
and started designing a fix.

---

## 19. Choosing Option B Over A and C

Three approaches were on the table:

- **Option A**: a second-pass Sage call when the primary is rejected. More
  reasoning, more LLM cost, more latency.
- **Option B**: a pure-Python walk over alternatives Scout/Sage already return.
  Zero extra LLM cost, deterministic, easy to roll back.
- **Option C**: full allocator rewrite. Cleanest architecture, biggest blast
  radius.

We chose **Option B**. The reasoning:

- The primary failure mode was structural, not reasoning quality. The models
  often *had* good alternatives in mind — the pipeline just didn't ask for
  them.
- Option B can ship behind a flag and roll back with one env var change.
- Option A and C remained available as future upgrades if Option B proved
  insufficient.

This was a good moment for a deliberate "second-best is sometimes the right
answer." Option A would have been more sophisticated; Option B was more
shippable.

---

## 20. Phase 0 — The Defensive Plumbing First

Before adding any cascade behavior, one piece of infrastructure had to change:
the JSON extractor in `scripts/run_debate.sh::extract_json` used a brittle
regex —

```
\{[^{}]*"action"[^{}]*"confidence"[^{}]*\}
```

— which by definition cannot match JSON containing nested objects or arrays.
The moment we added `ranked_alternatives: [...]` to the prompt schema, the
regex would silently fall through to a synthetic hold payload. Phase 0 fixed
this **before** Phase 1 changed any behavior.

The fix mirrored the existing `_openclaw_extract.py` pattern: scan every `{`
position, attempt `json.JSONDecoder.raw_decode`, return the first object whose
top-level keys contain `action` and `confidence`. New module
[scripts/_extract_json.py](scripts/_extract_json.py), 15 new tests in
[tests/test_extract_json.py](tests/test_extract_json.py), zero behavior change
on existing prompts.

This was committed as `c63c81a`.

The lesson: **isolate the highest-risk mechanical change from the behavioral
change.** If Phase 0 had silently regressed something, it would show up before
we stacked prompt changes on top.

---

## 21. Phase 1 — The Cascade Itself

Phase 1 had four moving parts that all had to land together:

### 21.1 Prompts
Scout, Sage, and Rebuttal all extended to require `ranked_alternatives` in
their final JSON. Each entry: symbol, action, confidence, deployment_bucket,
reason. Models were nudged (not forced) to prefer a *different* deployment
bucket than the primary — so a weak META pick ladders to TLT/GLD rather than
another mega-cap.

### 21.2 Consensus plumbing
`DebatePosition.alternatives` carries each model's alternatives.
`_merge_alternatives` does sage-first dedup across all three positions
(Claude's contrarian voice wins on duplicate symbols). The merged ladder is
threaded through `build_consensus` into `decide_size`.

### 21.3 Cascade engine in `sizing.py`
Two new pure functions:
- `_walk_ladder` iterates `candidate_ladder[:5]`, applies a 0.05
  bucket-diversity penalty, returns `(CascadeHit | None, trace)`.
- `_try_cascade` is the gate: checks env var, deploy bias, ladder presence
  before delegating to `_walk_ladder`.

Wired at three hold-return sites in `decide_size`:
1. Low confidence (either side below 0.4)
2. Both agree but average too weak (between 0.4 and 0.5)
3. Full disagreement after deployment override is ruled out

Two intentionally-not-wired sites: "both agree to hold" and
"gpt_converged to hold". Those are *genuine* holds, not collapses.

### 21.4 Stricter thresholds for the ladder
Cascade alternatives have to clear higher bars than the primary:
- `LADDER_MIN_AVG = 0.55` (vs primary's `0.50`)
- `LADDER_MIN_ACTIONABLE = 0.45` (vs primary's `0.40`)
- 0.05 bucket-diversity penalty if alt shares primary's bucket

Logic: if the system is reaching for the second-best pick, that pick should
have to be *more* convincing than the primary did, not less. We don't want
cascade to become a back door for low-conviction trades.

This was committed as `b1cc755`.

---

## 22. Why We Shipped Behind a Flag

The cascade is gated by `LADDER_CASCADE`:
- unset (default) — off, behavior identical to pre-Phase-1
- `shadow` — runs and logs `[shadow cascade]`, never changes outcomes
- `1` — active, viable alternative becomes the trade symbol

This wasn't about doubt — the 24 new tests cover every branch — it was about
**operator trust**. The point of paper trading is to observe behavior before
committing. The flag lets us:

1. Land the code with zero behavior change in production
2. Flip to `shadow` and watch what cascade *would have* picked across many
   real debates
3. Eyeball whether those picks look sane (are alternatives populating? do
   the bucket choices make sense?)
4. Only flip to `1` after the data justifies it

Promotion criteria for `shadow → 1`:
- ≥10 cascade fires observed
- ≥70% of fires look reasonable on eyeball review
- Zero new parse failures in debate logs

This is the same operational rhythm we used for Phase 0: **change the code,
prove it doesn't break anything, then change the behavior.**

---

## 23. Lessons From This Round

A few things worth carrying forward:

### Find the funnel, not just the bug
The single-candidate collapse was visible in the cash% sitting at 78–83% for
weeks. Nothing was *wrong* with the code on any given debate — the funnel
shape produced underdeployment as an emergent property. Fixing it required
adding a structural piece (the ladder), not patching a function.

### Sequence the risk
Splitting Phase 0 from Phase 1 was the correct call. A 596-line PR mixing
JSON parser changes with cascade logic would have been hard to review and
roll back. Two commits that each do one thing are easier to trust.

### Default to a flag for operator-visible behavior
`LADDER_CASCADE` adds maybe 20 lines of code (env check + branch). What it
buys is the right to ship code without committing to behavior. For a paper
trading system that David watches daily, that's a high-value tradeoff.

### Tests are how you ship without fear
24 new tests, each one pinning a specific branch of the cascade decision
tree, made it possible to land 596 lines of changes without breaking any of
the 264 pre-existing tests. **Test coverage isn't insurance — it's
permission.**

---

## 24. Where the System Is Now

After this round:

- The single-candidate collapse — the longest-standing design weakness — has a
  feature-flagged fix in code.
- Phase 0 + Phase 1 are both committed on `ladder-cascade-phase-0`.
- The cascade is **off in production** until `LADDER_CASCADE=shadow` is set in
  `.env`. That's the next operational step.
- After ~1 week of clean shadow data, flip to `LADDER_CASCADE=1` and start
  Phase 2 monitoring. Expected signal: cash% drifts from 78–83% toward 70%
  over ~2 weeks in paper.

The architecture has finally caught up to the question David has been asking:
**given the whole board, what's the next-best way to deploy capital while
keeping ~30% cash?**

That's not the same question as **what should we buy?**

It's the question this project has been trying to answer all along.
