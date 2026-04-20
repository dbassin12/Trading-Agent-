# System Status
*Last updated: 2026-04-15 EDT*
*Session summary: Ladder Cascade Phase 0 + Phase 1 shipped on `ladder-cascade-phase-0` branch. Both committed (`c63c81a`, `b1cc755`). Behavior unchanged in production until `LADDER_CASCADE=shadow` is set in `.env`. The single-candidate architectural collapse — the longest-standing design weakness — now has a feature-flagged fix waiting for shadow observation.*

## What Changed This Session

### Phase 0 — Brace-balanced JSON extractor (commit `c63c81a`)
Replaced the brittle regex `\{[^{}]*"action"[^{}]*"confidence"[^{}]*\}` in
`scripts/run_debate.sh::extract_json` — that regex cannot match JSON containing
nested objects or arrays, so once Phase 1 prompts started emitting
`ranked_alternatives`, debate output would have silently fallen back to a
synthetic hold payload.

- New module: [scripts/_extract_json.py](scripts/_extract_json.py) — uses
  `json.JSONDecoder.raw_decode`, same approach as `_openclaw_extract.py`
- New tests: [tests/test_extract_json.py](tests/test_extract_json.py) — 15
  tests covering flat JSON, markdown-fenced JSON, nested arrays, escaped
  quotes, multiple JSON objects, malformed input, CLI contract
- Behavior change: none on existing prompts. Pure robustness fix.

### Phase 1 — Ladder Cascade (commit `b1cc755`)
The architectural fix for single-candidate collapse. Six files modified, 596
insertions, 9 deletions.

**Prompts** ([scripts/run_debate.sh](scripts/run_debate.sh)) — Scout, Sage, and
Rebuttal each now emit `ranked_alternatives`: 2–3 next-best deployment
candidates, preferring a different `deployment_bucket` than the primary.

**Consensus plumbing** ([src/trading_agent/consensus.py](src/trading_agent/consensus.py))
— `DebatePosition.alternatives` and `ConsensusDecision.ranked_alternatives` +
`ladder_trace` fields added. `parse_analysis` normalizes (uppercase symbols,
clamp confidence, drop self-references). `_merge_alternatives` does sage-first
dedup across the three positions.

**Cascade engine** ([src/trading_agent/sizing.py](src/trading_agent/sizing.py))
— `_walk_ladder` + `_try_cascade` wired at three hold-return sites in
`decide_size`. Stricter thresholds than primary (`LADDER_MIN_AVG=0.55` vs
`0.50`, `LADDER_MIN_ACTIONABLE=0.45` vs `0.40`), 0.05 bucket-diversity penalty,
5-step circuit breaker. Pure functions, zero I/O.

**Feature flag** — `LADDER_CASCADE` env var (documented in `.env.example`):
- unset (default) — off, behavior identical to pre-Phase-1
- `shadow` — runs and logs `[shadow cascade]` entries, never changes outcomes
- `1` — active; viable alternative becomes the trade symbol

**Tests** — 24 new (12 in `TestLadderCascade`, 12 in `TestRankedAlternatives`).
Full suite now **288/288 pass**.

## Current State of Services / Systems

| System | Status | Notes |
|--------|--------|-------|
| Trading debate pipeline | Working | Scout → Sage → rebuttal → consensus → scorekeeper |
| Execute-only path | Working | `scripts/run_execute_latest.sh` submits paper orders |
| Alpaca paper trading | Working | Orders reached Alpaca paper account |
| Mission Control historical reasoning | Working | Reads from `scorekeeper.db` |
| Mission Control portfolio review UI | Working | Portfolio Review card on `/alpaca-trading` |
| Portfolio review engine v1 | Working | Deterministic, prompt-visible, synced to MC |
| Live valuation | Partial | v1 lightweight metrics; v2 fair-value engine deferred |
| **Ladder cascade — Phase 0** | **Live (in code)** | JSON extractor handles nested arrays |
| **Ladder cascade — Phase 1** | **Live (in code, gated)** | Prompts/consensus/sizing all wired; off in prod until `LADDER_CASCADE` is set |
| Installed trading cron jobs | Not verified | `crontab -l` did not show Trading-Agent entries last check |

## Active Projects

- **Trading-Agent** (`~/projects/Trading-Agent-`)
  - Branch `ladder-cascade-phase-0` is two commits ahead of `main`
  - **Start here for the visual atlas:** [docs/pipeline.html](docs/pipeline.html)
    — canonical at-a-glance view of the whole system (open in browser)
  - Key docs:
    - [HANDOFF_LADDER_CASCADE.md](HANDOFF_LADDER_CASCADE.md) — full Phase 0/1/2 history
    - [AGENT_JOURNEY.md](AGENT_JOURNEY.md) — narrative of how we got here
    - [PROJECT_SCOPE.md](PROJECT_SCOPE.md) — what this project is and isn't
    - [OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md](OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md) — original framing of the problem cascade solves
- **Mission Control** (`~/projects/mission-control`)
  - `/alpaca-trading` shows historical reasoning + portfolio review

## Key Proof Artifacts

- Phase 0 commit: `c63c81a`
- Phase 1 commit: `b1cc755`
- Test suite: `pytest -q` → 288 passed (24 new)
- Branch state: `git log ladder-cascade-phase-0 --oneline -3` →
  ```
  b1cc755 Phase 1: ladder cascade — fallback to next-best candidate
  c63c81a Phase 0: brace-balanced JSON extractor for debate output
  0a6e693 WIP snapshot: pre-ladder-cascade working tree
  ```

## Known Issues / Gotchas

- Cascade is **off in production** until `LADDER_CASCADE` is set in `.env`. The
  safest first step is `LADDER_CASCADE=shadow`, not `=1`.
- Branch `ladder-cascade-phase-0` has not been pushed or merged to `main`. Keep
  in mind that until merge, the cascade only exists on this branch.
- Two paper GOOGL buys from the prior session (orders
  `cc11aa8d-bc15-4aff-909d-5785362b4ed4` and
  `632ad018-b0bd-4b3d-913a-ee714d394562`) are still real validation positions.
  Don't casually rerun execution without checking current paper position first.
- Live portfolio review still shows `valuation_summary: unavailable` for some
  held names — valuation v2 (fundamentals reliability) remains the next major
  unsolved item.
- Trading cron architecture is conceptually split in `scripts/cron-entries.txt`,
  but actual machine crontab install was not confirmed.

## Next Steps

### Immediate (Phase 2 of cascade rollout)
- [ ] Set `LADDER_CASCADE=shadow` in `~/projects/Trading-Agent-/.env`
- [ ] Run a manual debate (or wait for next cron) and confirm
      `data/logs/debate-*.log` shows `[shadow cascade]` entries
- [ ] Confirm consensus JSON action/symbol unchanged vs prior runs (shadow must
      not change outcomes)
- [ ] Watch shadow output for ~1 week. Promotion criteria for flipping to
      `LADDER_CASCADE=1`:
  - (observed) at least 10 cascade fires seen
  - (observed) at least 70% of fires look reasonable on eyeball review
  - (observed) zero parse failures in debate logs
- [ ] When promotion criteria hit, flip flag to `1` and monitor 2 weeks in
      paper. (Observed baseline drift: cash% at 78–83% pre-cascade; target
      trajectory is toward the current invested floor — see [GUARDRAILS.md](GUARDRAILS.md).)

### Medium-term (deferred, per [HANDOFF_LADDER_CASCADE.md](HANDOFF_LADDER_CASCADE.md))
- [ ] Phase 3: remove the `LADDER_CASCADE` flag, make cascade unconditional
- [ ] Build valuation v2 phase 1 — port owner-earnings DCF, scenario weighting,
      implied annual return, max-buy price from `valuationlabv5.html`
- [ ] Improve live fundamentals reliability for held names
- [ ] Move portfolio review into its own scheduled lane separate from debate +
      execution
- [ ] Decide whether trim/exit recommendations should remain advisory or feed
      execution logic
- [ ] Verify / install actual Trading-Agent cron entries

### Big-picture deferred follow-ups
- B→A upgrade — second-pass Sage call when cascade's best alt is still below
  primary thresholds
- Multi-position signal schema — enables "buy 0.2x TLT + 0.2x NVDA
  simultaneously"
- Full allocator lane (Option C from
  [OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md](OPUS_HANDOFF_SINGLE_CANDIDATE_ARCHITECTURE.md))
- Hermes scorekeeper schema extension to persist `ranked_alternatives` +
  `ladder_trace` for Mission Control observability

## Recommended Project Start for Next Chat

Start the next chat with one of:

> Read `~/projects/Trading-Agent-/STATUS.md` and
> `~/projects/Trading-Agent-/HANDOFF_LADDER_CASCADE.md`, then walk me through
> setting `LADDER_CASCADE=shadow` and verifying the first cascade entries.

Or, if shadow has already been running:

> Read `STATUS.md` and `HANDOFF_LADDER_CASCADE.md`, then check whether shadow
> mode meets the Phase 2 promotion criteria.

Or, if continuing on valuation work:

> Read `STATUS.md` and `AGENT_JOURNEY.md`, then start valuation v2 phase 1.

## Don't Touch Blindly

- Do not flip `LADDER_CASCADE=1` directly — always go through `shadow` first
  and confirm clean output.
- Do not rerun `RUN_EXECUTION=1` casually — it can place additional paper
  orders.
- Do not assume Mission Control warnings about historical artifacts without
  checking DB-backed sources.
- Do not collapse debate + execution + portfolio review into one giant cron
  job.
- Do not trust current valuation availability for held names until live-fetch
  reliability is checked.
- Do not push `ladder-cascade-phase-0` to `main` without a paper-trading
  observation period — the whole point of the feature flag is to derisk.
