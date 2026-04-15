# Trading-Agent Project Scope

_Last updated: 2026-04-15 EDT_

## What this project is

Trading-Agent is a **paper-first autonomous trading system** built to move beyond a toy single-stock bot into a real **portfolio-aware agentic decision system**.

The intended end-state is not:
- random stock picks
- forced trades for the sake of activity
- one-off chat-generated calls with no operational spine

The intended end-state **is**:
- a repeatable debate-driven decision engine
- real paper execution through Alpaca
- visible audit trail in Mission Control
- portfolio-aware deployment logic
- policy constraints and execution guardrails
- eventually, a system that manages **capital allocation**, not just isolated stock ideas

---

## Core mission

The project’s practical mission is:

> Deploy capital intelligently while keeping roughly a 30% cash reserve, using a debate architecture, clear operator explanations, and strict paper-trading safety before any live ambitions.

That means the system should:
- find valid opportunities
- compare multiple candidates honestly
- understand what is already owned
- decide whether to buy / hold / trim / exit / add
- avoid fake discipline that leaves the portfolio massively underinvested without good reason
- avoid fake confidence that places garbage trades just to be active

---

## Current project scope

## 1. Market data and candidate discovery
The system currently scans a broad multi-asset universe, including:
- indexes / beta: `SPY`, `QQQ`, `IWM`, `DIA`, `VTI`
- major equities: `AAPL`, `MSFT`, `NVDA`, `AMD`, `AMZN`, `META`, `GOOGL`, `TSLA`, etc.
- defensive / deployment assets: `TLT`, `IEF`, `SGOV`, `GLD`
- other macro sleeves: `USO`, `XLE`, `XOM`, `CVX`, etc.

The goal of this layer is to:
- collect fresh bars and quotes
- score multiple candidates
- rank a board of possible deployments
- surface fallbacks when equities are weak

This layer is **not supposed to decide trades by itself**.

---

## 2. Technical analysis layer
The system currently computes technical context such as:
- 20-day return
- SMA20 / SMA50
- MACD histogram
- RSI
- volume ratio
- distance from highs / breakout-style context

Purpose:
- determine whether a setup is clean, stretched, weak, or mixed
- avoid pretending every candidate is equally actionable
- help distinguish momentum continuation vs chase risk

---

## 3. Valuation / fundamentals layer
The system also includes a valuation and fundamentals layer that can use:
- trailing P/E
- forward P/E
- price-to-sales
- EV/EBITDA
- revenue growth
- earnings growth
- owner-earnings / DCF-style estimates
- historical multiple comparison
- scenario weighting
- max-buy / IRR-style framing

Purpose:
- avoid purely technical chasing
- support rerating / mispricing theses when justified
- distinguish:
  - momentum-only ideas
  - valuation-backed ideas
  - mixed cases

Important constraint:
- this layer is useful but not magical
- some valuation outputs are low-confidence / partially derived
- the system must not hallucinate precision when the data is weak

---

## 4. Debate architecture
The intended core reasoning path is:
1. **Scout** proposes the best thesis
2. **Sage** critiques the thesis
3. **Scout rebuttal** updates or defends it
4. **Consensus** turns reasoning into a deterministic final action
5. **Execution** places the order if allowed
6. **Scorekeeper** logs the debate and results
7. **Mission Control** displays the operator-facing view
8. **Opus explanation** provides plain-English reasoning for the operator

This architecture exists because the goal is not just prediction.
The goal is:
- reasoning quality
- auditability
- explainability
- better operator trust

---

## 5. Execution and broker integration
Current broker target:
- **Alpaca paper trading only**

Execution responsibilities include:
- consume the approved signal artifact
- size the order conservatively
- refuse invalid or policy-blocked trades
- log execution artifacts
- sync portfolio state to Mission Control

The project scope absolutely includes:
- real paper orders
- real broker state reconciliation
- honest error reporting

The project scope does **not** include pretending a trade happened when it did not.

---

## 6. Portfolio awareness
The system is no longer just about:
> “What should we buy?”

It is now explicitly about:
> “What should we buy, what do we already own, and what should we hold / trim / exit / add?”

That means scope includes:
- current holdings review
- concentration awareness
- deployment gap awareness
- reserve target awareness
- portfolio sync
- portfolio review output in Mission Control

This was a major scope shift and is now part of the real project.

---

## 7. Operator visibility / Mission Control
Mission Control is part of scope.

The project is not done if the bot trades but the operator cannot tell:
- what it decided
- why it decided it
- what the history says
- what the portfolio currently is

Mission Control should surface:
- live holdings
- latest debate
- Opus explanation for the matching signal
- archived debate history
- portfolio review
- execution / state context

Operator trust is part of the product, not a nice-to-have.

---

## 8. Current reserve / deployment objective
This is the intended policy direction:
- maintain roughly **30% cash reserve**
- deploy excess cash intelligently
- do **not** force trades just to be active
- when equity setups are weak, consider:
  - bonds
  - gold
  - broad beta
  - other fallback deployment candidates

This is a crucial part of scope.

The bot should not behave like:
- “one stock or nothing”
- “if top stock is weak, stay 80% cash forever”

It should behave like:
- “what is the next best way to deploy capital while staying within policy?”

---

## What is already working
At this point, the project already includes live-working pieces:
- broad candidate scan
- technical indicator generation
- valuation/fundamental enrichment
- Scout/Sage/rebuttal debate flow
- deterministic consensus artifact generation
- scorekeeper logging
- real Alpaca paper connectivity
- actual paper fills
- execution artifacts
- portfolio sync to Mission Control
- Opus explanation generation
- historical debate archive display in Mission Control

This is no longer a mockup.

---

## What is still unfinished / weak
These are still within scope and still need real work:

### 1. Single-candidate decision collapse
The current architecture still tends to:
- rank many names
- debate one winner
- if that winner fails, default too easily to hold

This is the biggest design weakness right now.

### 2. Portfolio allocator behavior
The system is not yet a true multi-asset allocator.
It is still too close to a one-pick funnel.

Desired future behavior:
- ranked candidate ladder
- fallback candidates
- deployment alternatives (bonds/gold/indexes) evaluated explicitly
- hold only after the ladder is exhausted

### 3. Valuation confidence honesty
Valuation is helpful, but still partly model-heavy and sometimes low-confidence.
This needs continued hardening.

### 4. Runtime robustness
The project has repeatedly surfaced honest runtime bugs:
- auth failures
- shell variable bugs
- wrong artifact passed between stages
- reporting mismatches

Reliability work is still in scope.

---

## What this project is NOT
It is not:
- a high-frequency system
- a day-trading toy
- a brute-force “always do something” bot
- a pure quant backtester
- a fully built portfolio optimization engine yet
- a live-money system

It is also not supposed to be:
- a system that hides behind fake prudence while keeping absurdly high cash
- a system that overtrades junk just to feel active

---

## Near-term architectural direction
The next honest evolution is:

### Move from
**single-candidate winner-take-all**

to

### ranked deployment ladder / portfolio allocator
That means:
- compare multiple serious candidates
- preserve a ranked shortlist
- if top candidate fails, move to next-best valid deployment candidate
- include fallback assets like bonds/gold when equities are weak
- hold only when the whole board is truly unattractive

That is now the core design problem to solve.

---

## Best files to point someone to for full scope
For the full picture, pair this file with:
- `STATUS.md` — current system state and what changed recently
- `AGENT_JOURNEY.md` — the actual blocker/fix history and runtime lessons
- `OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md` — the specific architecture problem around one-pick collapse

Recommended order:
1. `PROJECT_SCOPE.md`
2. `STATUS.md`
3. `AGENT_JOURNEY.md`
4. `OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md`

---

## Bottom line
Trading-Agent is scoped as a **paper-first, debate-driven, operator-visible portfolio deployment system**.

It already does real work.

But the major unfinished step is still this:

> turn it from a one-pick stock chooser into a real deployment-aware portfolio allocator that can see the board, keep roughly 30% cash, and move down a ladder of valid alternatives instead of collapsing too early to hold.
