# Trading-Agent v2 Data Lanes & Decision Ingestion Plan

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.

**Goal:** Split Trading-Agent into clean data lanes — regime, discovery, enrichment, debate, execution, and portfolio review — so decision-making reads structured artifacts instead of fetching everything live inside debate.

**Architecture:** Keep cron orchestration simple but split the logic into explicit lanes with timestamped JSON artifacts. Use deterministic Python for data collection, normalization, freshness checks, and packet assembly; reserve Scout/Sage/Claude for discovery interpretation and debate only. Debate should consume one normalized `debate_packet` artifact built from the latest valid lane outputs.

**Tech Stack:** Python, existing `src/trading_agent/*` modules, shell cron wrappers in `scripts/`, JSON artifacts under `data/`, pytest.

---

## Why this plan exists

Current Trading-Agent works, but the live path is still too tightly coupled:
- debate still does too much fetching/orchestration inline
- fundamentals reliability failures can contaminate decision quality
- discovery is not yet a first-class lane
- there is no single canonical ingestion packet for debate

The v2 fix is **not** "add more logic to run_debate.sh." That would be dumb.

The fix is:
1. collect data in separate lanes
2. write lane artifacts
3. build one `debate_packet`
4. let debate reason over that packet
5. let execution remain dumb and strict

---

## Current architecture summary (how it works today)

This section describes the **current** live architecture before the v2 lane split is fully implemented.

### Current live flow
1. `scripts/run_debate.sh` orchestrates the main debate cycle.
2. It runs guard checks, collects market data, computes technical indicators, gathers portfolio context, and prepares debate context.
3. Scout produces an initial thesis.
4. Sage critiques Scout.
5. Scout rebuts.
6. `src/trading_agent/consensus.py` converts the debate into a deterministic signal artifact.
7. `src/trading_agent/scorekeeper.py` archives the debate and reasoning trail.
8. `scripts/run_execute_latest.sh` can later consume the latest approved signal artifact in a separate execution window.
9. `src/trading_agent/portfolio_review.py` separately evaluates existing holdings and produces review recommendations.

### Current key files
- Debate orchestrator: `scripts/run_debate.sh`
- Execute-only orchestrator: `scripts/run_execute_latest.sh`
- Market collection: `src/trading_agent/collector.py`
- Candidate analysis / ranking: `src/trading_agent/market_research.py`
- Technical indicators: `src/trading_agent/technical.py`
- Valuation + fundamentals normalization: `src/trading_agent/valuation.py`
- Debate helpers: `src/trading_agent/debate_helpers.py`
- Consensus + signal artifact writing: `src/trading_agent/consensus.py`
- Execution logic: `src/trading_agent/execute_consensus.py`
- Portfolio review: `src/trading_agent/portfolio_review.py`
- Artifact layer: `src/trading_agent/artifacts/`

### Current artifact reality
Today the system already writes canonical signal and execution artifacts, but the upstream ingestion path is still too mixed together. Market context, discovery-ish candidate surfacing, fundamentals enrichment, and debate prep are not yet fully separated into their own clean lanes. That is the gap this plan is meant to close.

### Current known ops note: Mission Control / port 7777
Do **not** blindly write that the trading page on port 7777 is down unless it is actually confirmed at the time of writing.

Live check performed during this planning session:
- `http://localhost:7777` → HTTP 200
- `http://localhost:7777/alpaca-trading` → HTTP 200

So the honest note right now is:
- Mission Control on port `7777` responded during this session.
- The Alpaca Trading page was reachable during this session.
- If the page is intermittently failing in the browser, document that as an **open issue to investigate**, not as a hard fact unless re-confirmed with a live check.

---

## Target lane model

### Lane 1: Regime
Purpose: broad market state only.

Artifact:
- `data/market/latest_regime.json`
- `data/market/archive/regime-<timestamp>.json`

### Lane 2: Discovery
Purpose: find names worth attention.

Artifact:
- `data/discovery/latest_candidates.json`
- `data/discovery/archive/discovery-<timestamp>.json`

### Lane 3: Enrichment
Purpose: deepen data for holdings, watchlist, and top candidates.

Artifact:
- `data/fundamentals/latest_fundamentals.json`
- `data/fundamentals/archive/fundamentals-<timestamp>.json`

### Lane 4: Debate packet assembly
Purpose: merge the latest valid lane outputs into one input packet for Scout/Sage.

Artifact:
- `data/decision_inputs/latest_debate_packet.json`
- `data/decision_inputs/archive/debate-packet-<timestamp>.json`

### Lane 5: Debate
Purpose: reason over the debate packet and emit canonical signal.

Artifact:
- existing signal artifacts under `data/signals/`

### Lane 6: Execution
Purpose: read the latest approved signal only.

Artifact:
- existing execution artifacts under `data/execution/`

### Lane 7: Portfolio review
Purpose: evaluate current holdings using enrichment + portfolio state.

Artifact:
- existing portfolio review artifacts under `data/portfolio_review/`

---

## Cron family model

Use **3 cron families**, not 20 unrelated spaghetti entries.

### Family A: Data lane cron
Runs multiple times/day and internally executes:
1. regime snapshot
2. discovery snapshot
3. enrichment snapshot
4. debate packet assembly

### Family B: Decision lane cron
Runs multiple times/day and internally executes:
1. debate
2. execution in a separate offset cron or separate execute-only family

### Family C: Portfolio lane cron
Runs 1-3x/day and executes:
1. portfolio snapshot/refresh
2. portfolio review

This preserves clean logical lanes without making cron management annoying.

---

## Proposed schedule

### Premarket block
- 8:35 ET — data lane
- 8:50 ET — debate
- 8:55 ET — execution

### Late morning block
- 10:45 ET — data lane
- 11:00 ET — debate
- 11:05 ET — execution

### Midday block
- 12:15 ET — data lane
- 12:30 ET — debate
- 12:35 ET — execution

### Preclose block
- 3:15 ET — data lane
- 3:30 ET — debate
- 3:35 ET — execution

### Portfolio review
- 8:58 ET
- 1:00 ET
- optional 3:40 ET

---

## Symbol-universe model

### Regime set (small, fixed)
Examples:
- `SPY`, `QQQ`, `IWM`, `VIX`, `TLT`
- sector ETFs like `XLK`, `XLF`, `XLV`, `XLI`, `XLE`, `XLY`, `XLC`

### Core tradable set (20-60 names)
Includes:
- current holdings
- current watchlist
- recent debate candidates
- repeated high-conviction names

### Discovery universe (200-500 liquid names)
Use cheap scans only:
- relative strength
- volume
- sector leadership
- earnings watch
- price acceleration / pullback patterns

Do **not** run deep valuation on the whole discovery universe.
Only enrich the shortlist.

---

## Canonical artifact tree

```text
data/
  market/
    latest_regime.json
    archive/
  discovery/
    latest_candidates.json
    archive/
  fundamentals/
    latest_fundamentals.json
    archive/
  decision_inputs/
    latest_debate_packet.json
    archive/
  portfolio/
    latest_portfolio_snapshot.json
    archive/
  portfolio_review/
    latest_review.json
    archive/
  signals/
    latest_signal.json
    archive/
  execution/
    latest_execution_result.json
    archive/
```

Every artifact must contain at least:
- `generated_at`
- `source`
- `fresh_until` or lane-specific TTL metadata
- `completeness` or `confidence` metadata where relevant

---

## Debate ingestion model

Debate should not freestyle across five files.
It should read one packet:
- `data/decision_inputs/latest_debate_packet.json`

Top-level shape:

```json
{
  "generated_at": "2026-04-14T12:25:00-04:00",
  "window": "midday",
  "regime": {},
  "portfolio": {},
  "holdings_review": {},
  "candidates": [],
  "policy_context": {
    "paper_mode": true,
    "min_cash_reserve_pct": 0.30,
    "max_position_weight": 0.20
  },
  "freshness": {
    "regime_ok": true,
    "discovery_ok": true,
    "fundamentals_ok": true,
    "portfolio_ok": true
  }
}
```

If critical packet inputs are stale, debate should refuse to trade rather than hallucinate certainty.

---

## Implementation tasks

### Task 1: Add v2 architecture plan docs and cron-family documentation

**Objective:** Write down the target lane model so implementation stops drifting.

**Files:**
- Modify: `docs/ARCHITECTURE.md`
- Modify: `PIPELINE_OVERVIEW.md`
- Create: `docs/plans/2026-04-14-v2-data-lanes-plan.md`

**Step 1: Write doc updates**
- Add a new section describing regime/discovery/enrichment/debate-packet lanes.
- Clarify that debate reads a packet, not raw lane files directly.

**Step 2: Verify docs exist**
Run:
```bash
test -f docs/plans/2026-04-14-v2-data-lanes-plan.md && echo ok
```
Expected: `ok`

**Step 3: Commit**
```bash
git add docs/ARCHITECTURE.md PIPELINE_OVERVIEW.md docs/plans/2026-04-14-v2-data-lanes-plan.md
git commit -m "docs: add v2 data lanes architecture plan"
```

---

### Task 2: Create artifact schemas for regime, discovery, and debate packet

**Objective:** Add explicit schema/models for the new v2 lane artifacts.

**Files:**
- Create: `src/trading_agent/artifacts/regime_schema.py`
- Create: `src/trading_agent/artifacts/discovery_schema.py`
- Create: `src/trading_agent/artifacts/debate_packet_schema.py`
- Modify: `src/trading_agent/artifacts/__init__.py`
- Test: `tests/test_artifacts.py`

**Step 1: Write failing tests**
Add tests asserting:
- regime artifact requires `generated_at`, `market_regime`, `leadership`, `fresh_until`
- discovery artifact requires `generated_at`, `candidates`, `universe_summary`
- debate packet requires `regime`, `portfolio`, `candidates`, `freshness`

Run:
```bash
pytest tests/test_artifacts.py -q
```
Expected: FAIL for missing imports / schema functions.

**Step 2: Implement minimal schema models**
Add minimal constructors/validators consistent with current artifact layer style.

**Step 3: Re-run tests**
Run:
```bash
pytest tests/test_artifacts.py -q
```
Expected: PASS

**Step 4: Commit**
```bash
git add src/trading_agent/artifacts tests/test_artifacts.py
git commit -m "feat: add regime discovery and debate packet artifact schemas"
```

---

### Task 3: Build regime snapshot lane

**Objective:** Create a deterministic regime snapshot job.

**Files:**
- Create: `src/trading_agent/regime_snapshot.py`
- Create: `scripts/run_regime_snapshot.sh`
- Modify: `src/trading_agent/artifacts/artifact_io.py`
- Test: `tests/test_market_research.py` or new `tests/test_regime_snapshot.py`

**Step 1: Write failing tests**
Test that a regime snapshot can be built from mocked market inputs and writes:
- `data/market/latest_regime.json`
- archive copy

Run:
```bash
pytest tests/test_regime_snapshot.py -q
```
Expected: FAIL — module/function missing.

**Step 2: Implement minimal regime builder**
Include:
- index trend labels
- sector leadership summary
- volatility/risk label
- deployment bias hint

**Step 3: Re-run tests**
Run:
```bash
pytest tests/test_regime_snapshot.py -q
```
Expected: PASS

**Step 4: Commit**
```bash
git add src/trading_agent/regime_snapshot.py scripts/run_regime_snapshot.sh tests/test_regime_snapshot.py
git commit -m "feat: add regime snapshot lane"
```

---

### Task 4: Build discovery lane and shortlist artifact

**Objective:** Turn discovery into a first-class lane instead of an inline side effect.

**Files:**
- Create: `src/trading_agent/discovery.py`
- Create: `scripts/run_discovery_snapshot.sh`
- Modify: `src/trading_agent/market_research.py`
- Test: `tests/test_market_research.py` or new `tests/test_discovery.py`

**Step 1: Write failing tests**
Test that discovery:
- scans a mocked universe
- ranks candidates by cheap signals
- writes `data/discovery/latest_candidates.json`
- tags each candidate with `source_bucket`

Run:
```bash
pytest tests/test_discovery.py -q
```
Expected: FAIL — missing module/functions.

**Step 2: Implement minimal discovery flow**
Include candidate fields:
- `symbol`
- `source_bucket`
- `why_now`
- `technical_score`
- `needs_enrichment`
- `generated_at`

**Step 3: Re-run tests**
Run:
```bash
pytest tests/test_discovery.py -q
```
Expected: PASS

**Step 4: Commit**
```bash
git add src/trading_agent/discovery.py scripts/run_discovery_snapshot.sh tests/test_discovery.py
git commit -m "feat: add discovery lane and shortlist artifact"
```

---

### Task 5: Build enrichment snapshot lane for holdings + shortlist

**Objective:** Separate deep enrichment from debate.

**Files:**
- Create: `src/trading_agent/fundamentals_snapshot.py`
- Create: `scripts/run_fundamentals_snapshot.sh`
- Modify: `src/trading_agent/valuation.py`
- Modify: `src/trading_agent/portfolio_review.py`
- Test: `tests/test_valuation_v2.py`
- Test: `tests/test_sync_portfolio.py`

**Step 1: Write failing tests**
Test that enrichment:
- merges holdings + watchlist + top discovery candidates
- fetches/normalizes fundamentals once
- writes `data/fundamentals/latest_fundamentals.json`
- preserves confidence / assumption flags

Run:
```bash
pytest tests/test_valuation_v2.py tests/test_sync_portfolio.py -q
```
Expected: FAIL for missing snapshot writer / fields.

**Step 2: Implement minimal enrichment writer**
It should:
- call existing valuation normalization
- include partial-data summaries when full valuation is unavailable
- write latest + archive artifacts

**Step 3: Re-run tests**
Run:
```bash
pytest tests/test_valuation_v2.py tests/test_sync_portfolio.py -q
```
Expected: PASS

**Step 4: Commit**
```bash
git add src/trading_agent/fundamentals_snapshot.py scripts/run_fundamentals_snapshot.sh src/trading_agent/valuation.py src/trading_agent/portfolio_review.py
git commit -m "feat: add fundamentals enrichment lane"
```

---

### Task 6: Build debate packet assembler

**Objective:** Create one canonical ingestion packet for debate.

**Files:**
- Create: `src/trading_agent/debate_packet.py`
- Create: `scripts/run_debate_packet.sh`
- Modify: `src/trading_agent/debate_helpers.py`
- Test: `tests/test_debate_helpers.py`
- Test: `tests/test_artifacts.py`

**Step 1: Write failing tests**
Test that packet assembly:
- reads latest regime/discovery/fundamentals/portfolio artifacts
- enforces TTL/freshness rules
- produces one normalized packet
- marks stale lanes explicitly

Run:
```bash
pytest tests/test_debate_helpers.py tests/test_artifacts.py -q
```
Expected: FAIL — packet builder missing.

**Step 2: Implement minimal packet builder**
Packet should include:
- regime
n- portfolio snapshot
- optional holdings review
- top candidate list
- freshness map
- policy context

**Step 3: Re-run tests**
Run:
```bash
pytest tests/test_debate_helpers.py tests/test_artifacts.py -q
```
Expected: PASS

**Step 4: Commit**
```bash
git add src/trading_agent/debate_packet.py scripts/run_debate_packet.sh src/trading_agent/debate_helpers.py tests/test_debate_helpers.py tests/test_artifacts.py
git commit -m "feat: add debate packet assembly"
```

---

### Task 7: Make debate read the debate packet instead of assembling everything inline

**Objective:** Move decision ingestion to the packet layer.

**Files:**
- Modify: `scripts/run_debate.sh`
- Modify: `src/trading_agent/debate_helpers.py`
- Modify: `src/trading_agent/market_research.py`
- Test: `tests/test_debate_helpers.py`
- Test: `tests/test_consensus.py`

**Step 1: Write failing tests**
Test that the debate helper can consume a packet artifact and still emit a valid signal path.

Run:
```bash
pytest tests/test_debate_helpers.py tests/test_consensus.py -q
```
Expected: FAIL if packet input path is unsupported.

**Step 2: Implement minimal integration**
Keep the current debate logic, but swap its ingestion source from ad hoc live assembly to the canonical packet.

**Step 3: Re-run tests**
Run:
```bash
pytest tests/test_debate_helpers.py tests/test_consensus.py -q
```
Expected: PASS

**Step 4: Commit**
```bash
git add scripts/run_debate.sh src/trading_agent/debate_helpers.py src/trading_agent/market_research.py tests/test_debate_helpers.py tests/test_consensus.py
git commit -m "refactor: make debate consume canonical packet"
```

---

### Task 8: Add data-lane orchestration script and cron template

**Objective:** Replace future cron spaghetti with one clean data-lane wrapper.

**Files:**
- Create: `scripts/run_data_lane.sh`
- Modify: `scripts/cron-entries.txt`
- Test: `tests/test_openclaw_extract.py` only if shell testing already exists; otherwise verify with shell smoke checks

**Step 1: Write smoke verification plan**
Decide the script order:
1. regime snapshot
2. discovery snapshot
3. fundamentals snapshot
4. debate packet assembly

**Step 2: Implement shell wrapper**
The wrapper should fail loudly if a critical upstream lane fails.

**Step 3: Verify locally**
Run:
```bash
bash scripts/run_data_lane.sh
```
Expected:
- latest regime artifact updated
- latest discovery artifact updated
- latest fundamentals artifact updated
- latest debate packet updated

**Step 4: Update cron template**
Replace the old debate-everything style with data-lane + debate + execution family entries.

**Step 5: Commit**
```bash
git add scripts/run_data_lane.sh scripts/cron-entries.txt
git commit -m "feat: add data lane orchestration and cron template"
```

---

### Task 9: Update portfolio review to read enrichment artifacts first

**Objective:** Make portfolio review a proper consumer of the enrichment lane.

**Files:**
- Modify: `src/trading_agent/portfolio_review.py`
- Modify: `src/trading_agent/sync_portfolio.py`
- Test: `tests/test_sync_portfolio.py`

**Step 1: Write failing tests**
Test that portfolio review can consume precomputed fundamentals/enrichment artifacts for held names.

Run:
```bash
pytest tests/test_sync_portfolio.py -q
```
Expected: FAIL if direct-only live fetch is still assumed.

**Step 2: Implement minimal change**
Portfolio review should prefer enrichment artifacts and only degrade gracefully if they are stale/missing.

**Step 3: Re-run tests**
Run:
```bash
pytest tests/test_sync_portfolio.py -q
```
Expected: PASS

**Step 4: Commit**
```bash
git add src/trading_agent/portfolio_review.py src/trading_agent/sync_portfolio.py tests/test_sync_portfolio.py
git commit -m "refactor: make portfolio review consume enrichment artifacts"
```

---

### Task 10: End-to-end verification on paper mode

**Objective:** Prove the split data-lane architecture works without placing accidental trades.

**Files:**
- No new files required
- Verify artifacts under `data/`

**Step 1: Run data lane safely**
```bash
bash scripts/run_data_lane.sh
```
Expected:
- fresh regime artifact
- fresh discovery artifact
- fresh fundamentals artifact
- fresh debate packet

**Step 2: Run debate safely**
```bash
RUN_EXECUTION=0 DEBATE_MODE=premarket ./scripts/run_debate.sh
```
Expected:
- successful debate
- latest signal written
- signal contains real packet-informed data

**Step 3: Verify signal artifact**
Read:
- `data/signals/latest_signal.json`
Expected:
- proper `signal_id`
- packet-derived portfolio context
- valuation summary not blindly hardcoded to `unavailable`

**Step 4: Run focused test suite**
```bash
pytest tests/test_artifacts.py tests/test_market_research.py tests/test_debate_helpers.py tests/test_consensus.py tests/test_valuation_v2.py tests/test_sync_portfolio.py -q
```
Expected: PASS

**Step 5: Run full suite**
```bash
pytest -q
```
Expected: PASS

---

## Order of implementation

Do this in order:
1. docs and schemas
2. regime lane
3. discovery lane
4. enrichment lane
5. debate packet assembler
6. debate integration
7. data-lane wrapper + cron template
8. portfolio-review integration
9. end-to-end verification

Do **not** start with cron installation.
Do **not** start with more prompt hacks.
Do **not** shove discovery back into `run_debate.sh`.

---

## Acceptance criteria

The plan is successful when:
- regime, discovery, and enrichment are separate artifact-producing lanes
- debate consumes one canonical `latest_debate_packet.json`
- execution still reads only signal artifacts
- portfolio review prefers enrichment artifacts
- cron setup is understandable as 3 families
- a safe debate run succeeds without live-fetch chaos contaminating the whole pipeline

---

## First implementation task to hand Forge

Start with **Task 2: Create artifact schemas for regime, discovery, and debate packet**.

Why first:
- it defines the contracts
- it constrains the later lanes
- it prevents architecture drift
- it is the cleanest next dependency
