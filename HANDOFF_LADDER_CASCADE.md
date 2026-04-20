# Handoff — Ladder Cascade (single-candidate funnel fix)

_Last updated: 2026-04-15 (Phase 1 complete, shadow rollout pending)_
_Branch: `ladder-cascade-phase-0` (Phase 0 = `c63c81a`, Phase 1 = `b1cc755`)_
_Plans:_
  - _Phase 0/1 design: `/Users/davidsopenclaw/.claude/plans/joyful-petting-sifakis.md`_
  - _Phase 1 implementation: `/Users/davidsopenclaw/.claude/plans/witty-crafting-lynx.md`_

## Why this work exists

Trading-Agent scans a ~30-symbol multi-asset universe and ranks a board of
candidates, but the debate/consensus layer collapses to **one** symbol. When
that primary pick falls short of conviction, the system defaults to `hold`
cash — even when candidate #2, #3, or a bond/gold fallback would be a valid
deployment.

**Observed symptom**: portfolio has sat at 78–83% cash. Baseline reserve is
30%, invested floor 70%. Chronic underdeployment, not healthy caution.

**Desired end-state**: convert the decision path into a **ranked deployment
ladder** — debate names a primary + ranked alternatives; if primary is
rejected the system walks the ladder before holding. Hold only when the
ladder is genuinely exhausted.

**Approach chosen**: Option B — pure-Python walk over alternatives Scout/Sage
already return. Zero extra LLM cost, deterministic, one-line rollback via
feature flag. (Option A = second-pass Sage call, deferred. Option C = full
allocator rewrite, out of scope.)

## Phased rollout

| Phase | Scope | Status |
|-------|-------|--------|
| **0** | Replace brittle regex in `extract_json` with brace-balanced parser | **Done — committed `c63c81a`** |
| **1** | Prompt schema (`ranked_alternatives[]`) + `_walk_ladder` + `LADDER_CASCADE=shadow` | **Done — committed `b1cc755`** |
| **2** | Promote to `LADDER_CASCADE=1` (active) after ~1 week shadow observation | **Awaiting shadow data** |
| **3** | Remove flag, make cascade unconditional | Separate follow-up |

Phase 0 is its own ship so we isolate the highest-risk mechanical change
(JSON parser rewrite) from the behavioral change (cascade). If Phase 0
silently regresses anything, it shows up before we stack prompt changes on
top.

## Phase 0 — what was changed

### New file: `scripts/_extract_json.py`

Replaces the brittle regex
(`\{[^{}]*"action"[^{}]*"confidence"[^{}]*\}`) with `json.JSONDecoder.raw_decode`
— same approach as the existing `scripts/_openclaw_extract.py`. Scans every
`{` position, attempts `raw_decode`, returns the first parsed object whose
top-level keys contain `action` and `confidence`.

Exposes:
- `extract_balanced_json(raw: str) -> dict | None`
- `FALLBACK` (unchanged synthetic hold payload)
- CLI entrypoint: `python _extract_json.py <raw_file> <reasoning_file> <json_file>`
  - writes raw → reasoning_file (unchanged)
  - writes parsed or FALLBACK → json_file
  - returns exit 0 even on fallback (preserves `run_debate.sh` contract —
    callers treat the FALLBACK JSON itself as the error signal, not exit code)

### Modified: `scripts/run_debate.sh:178–192`

The inline 13-line Python block inside `extract_json()` is replaced with:

```bash
extract_json() {
    local raw_file="$1" reasoning_file="$2" json_file="$3"
    python "$PROJECT_DIR/scripts/_extract_json.py" "$raw_file" "$reasoning_file" "$json_file" >> "$LOG_FILE" 2>&1
}
```

Three callers untouched: Scout (L475), Sage (L573), Rebuttal (L656).

### New file: `tests/test_extract_json.py`

15 tests — pure-function + CLI contract, following the pattern of
`tests/test_openclaw_extract.py`.

Covers:
- Flat JSON, markdown-fenced JSON, nested array (the
  `ranked_alternatives` case that broke the old regex), nested object,
  escaped quotes in strings.
- Multiple JSON objects — picks first matching required keys.
- Missing `action`, missing `confidence`, malformed, empty, no-JSON-at-all
  → all return `None`.
- Dict recovered from `[{...}]` wrapper (LLM resilience — some models
  occasionally emit array-wrapped candidates).
- CLI: writes reasoning + parsed JSON; writes FALLBACK on unparseable input;
  errors on wrong arg count (exit 2 + usage).

### Modified: `.gitignore`

Added `.claude/` and `tmp_*.txt` to keep plan scratch and sanity-test files
out of commits.

## Verification performed

```bash
cd /Users/davidsopenclaw/projects/Trading-Agent-
pytest -q   # 263/263 pass (15 new + 248 pre-existing)
bash -n scripts/run_debate.sh   # syntax clean
```

End-to-end sanity with a realistic `ranked_alternatives` payload:
constructed a raw file with markdown-fenced JSON containing nested
alternatives, ran `python scripts/_extract_json.py` via the same signature
`run_debate.sh` uses, confirmed extracted JSON matched input exactly.

## What Phase 0 did NOT change

- No prompt changes (Scout/Sage/Rebuttal bodies at `run_debate.sh:411–465,
  492–547, 579–658` are untouched — they still don't emit
  `ranked_alternatives`).
- `ConsensusDecision` schema unchanged.
- `sizing.py` unchanged. All three `return SizingOutcome(action="hold", ...)`
  sites (L193–207, L246–256, L299–306) still fire on rejection with no
  cascade.
- `execute_consensus.py` untouched. Policy layer untouched.
- No new env vars introduced.

Meaning: **Phase 0 is a pure robustness fix.** Behavior identical on
current prompts; only difference is when prompts *start* emitting nested
JSON (Phase 1), the parser won't silently fall through to synthetic-hold.

## Current branch state

```
Branch: ladder-cascade-phase-0
Parent: 0a6e693 (WIP snapshot)
HEAD:   b1cc755 (Phase 1 commit)
History on this branch:
  b1cc755  Phase 1: ladder cascade — fallback to next-best candidate
  c63c81a  Phase 0: brace-balanced JSON extractor for debate output

Working tree: clean (HANDOFF_2026-04-15_*.md untracked, intentional)
```

Both phases are committed. No push has been performed — the branch lives locally
on `ladder-cascade-phase-0`. Push when ready for review/merge.

## Phase 1 — what was changed

Phase 1 landed in commit `b1cc755`. Six files modified, 596 insertions, 9
deletions. Behavior identical to pre-Phase-1 when `LADDER_CASCADE` is unset.

### 1.1 Prompts — `scripts/run_debate.sh`

Three prompt JSON schemas extended to require `ranked_alternatives`:
- Scout (~L446)
- Sage (~L528)
- Rebuttal (~L616)

Each model now must emit, in addition to its primary pick:

```json
"ranked_alternatives": [
  {"symbol": "TICKER", "action": "buy",
   "confidence": 0.0, "deployment_bucket": "bonds|gold|index|blue_chip|other",
   "reason": "why this is next-best"}
]
```

The instruction also nudges models to **prefer alternatives from a different
`deployment_bucket`** than the primary (so a weak META pick ladders to TLT/GLD
rather than another mega-cap).

Back-compat: missing/null `ranked_alternatives` is normalized to `[]` by the
parser, so old-format JSONs still parse.

### 1.2 `consensus.py` — schema + threading

Added to `DebatePosition` ([consensus.py:51–60](src/trading_agent/consensus.py#L51-L60)):
```python
alternatives: list[dict] = field(default_factory=list)
```

Added to `ConsensusDecision` ([consensus.py:62–76](src/trading_agent/consensus.py#L62-L76)):
```python
ranked_alternatives: list[dict] = field(default_factory=list)
ladder_trace:        list[str]  = field(default_factory=list)
```

`parse_analysis` ([consensus.py:79–102](src/trading_agent/consensus.py#L79-L102))
now normalizes raw alternatives — uppercases symbols, lowercases actions,
clamps confidence to [0,1], drops self-references and empty-symbol entries.

New helper `_merge_alternatives` ([consensus.py:128–143](src/trading_agent/consensus.py#L128-L143))
merges alt lists from all three positions with **sage-first dedup** (Claude's
contrarian voice wins on duplicate symbols). Primary symbol always excluded.

`build_consensus` ([consensus.py:271–298](src/trading_agent/consensus.py#L271-L298))
threads the merged ladder into `decide_size` and surfaces both
`ranked_alternatives` and `ladder_trace` on the returned decision.

### 1.3 `sizing.py` — cascade engine

New constants ([sizing.py:42–48](src/trading_agent/sizing.py#L42-L48)):
```python
LADDER_MIN_ACTIONABLE = 0.45            # stricter than primary's 0.4
LADDER_MIN_AVG        = 0.55            # stricter than primary's 0.5
LADDER_BUCKET_PENALTY = 0.05            # penalty if alt shares primary's bucket
LADDER_MAX_STEPS      = 5               # circuit breaker
_DEPLOY_BIASES = frozenset({"deploy", "nudge_deploy", "watchful_deploy"})
```

`SizingOutcome` gained an immutable `ladder_trace: tuple[str, ...] = ()` field
([sizing.py:65–74](src/trading_agent/sizing.py#L65-L74)).

New pure functions:
- `_bucket_for_symbol` + inline `_BUCKET_MAP` — preserves zero-I/O contract by
  not importing `market_research`. Update both if bucket taxonomy changes.
- `_walk_ladder` — iterates `candidate_ladder[:5]`, applies bucket penalty,
  returns `(CascadeHit | None, trace_tuple)`.
- `_try_cascade` — gate function; checks env var, deploy bias, and ladder
  presence before delegating to `_walk_ladder`. In `shadow` mode it always
  returns `None` after logging; in `1` mode it returns a real `SizingOutcome`
  on hit.

Wired at three hold-return sites in `decide_size`:
- **Site 1** (low confidence) — [sizing.py:325–333](src/trading_agent/sizing.py#L325-L333)
- **Site 2** (both agree but avg too weak) — [sizing.py:383–391](src/trading_agent/sizing.py#L383-L391)
- **Site 3** (full disagreement, no override) — [sizing.py:445–453](src/trading_agent/sizing.py#L445-L453)

Sites that **do not** cascade (intentionally):
- Both agree to hold — that's a genuine hold
- `gpt_converged` to hold — that's also a genuine hold

### 1.4 `.env.example` — flag documented

```
LADDER_CASCADE=
#   unset (default) — off
#   shadow          — runs + logs `[shadow cascade]`, does not change outcomes
#   1               — active, viable alternative becomes trade symbol
```

### 1.5 Tests — 24 new, 288/288 pass

`tests/test_sizing.py::TestLadderCascade` (12 tests):
- Active mode hits a viable alt at low-confidence site
- Exhaustion falls back to hold
- Shadow mode logs but never changes outcome
- Off when env unset
- Off when bias is `balanced`
- Off when ladder is empty
- Bucket penalty rejects same-bucket marginal alt
- Bucket penalty accepts different-bucket alt at same confidence
- Stricter threshold rejects alt that would pass primary's 0.4 floor
- Cascade fires at site 2 (weak avg)
- Cascade fires at site 3 (full disagreement)
- `LADDER_MAX_STEPS` circuit breaker (only first 5 evaluated)

`tests/test_consensus.py::TestRankedAlternatives` (12 tests):
- Missing key returns `[]` (back-compat)
- Explicit null returns `[]` (defensive)
- Dedupes self-reference
- Uppercases symbol, lowercases action
- Clamps out-of-range confidence
- Defaults missing optional fields
- Skips empty-symbol entries
- `_merge_alternatives` sage-first wins on dupes
- `_merge_alternatives` excludes primary symbol
- `_merge_alternatives` preserves order across sources
- `build_consensus` end-to-end threads alts onto decision
- `build_consensus` with no alts still produces valid decision

### 1.6 Verification performed

```bash
cd /Users/davidsopenclaw/projects/Trading-Agent-
pytest -q                          # 288/288 pass (24 new + 264 pre-existing)
bash -n scripts/run_debate.sh      # syntax clean
python -c "import trading_agent.consensus; import trading_agent.sizing"
                                    # imports OK
```

## Phase 2 — what to do next (shadow rollout + observation)

1. **Set `LADDER_CASCADE=shadow` in `.env`** (note: `.env` not `.env.example`).
2. Let the next debate cycle run. Confirm consensus JSON still has the same
   `action` / `symbol` as before — shadow must not change behavior.
3. Tail debate logs and grep for cascade activity:
   ```bash
   grep "\[shadow cascade\]" data/logs/debate-*.log | wc -l
   jq '.decision.ranked_alternatives' data/signals/consensus*.json | head -40
   ```
4. Observe for ~1 week. Collect:
   - Do alternatives populate reasonably (sane symbols, plausible confidences)?
   - Do shadow cascade picks look like trades you'd actually want?
   - Any debate-log parse failures (`Could not parse structured output`)?

## Phase 2 promotion criteria

Flip to `LADDER_CASCADE=1` only when:
- ≥10 shadow cascade fires observed
- ≥70% of fires look reasonable on eyeball review
- Zero parse failures in debate logs since Phase 1 landed

Monitor 2 weeks in paper. Expected signal: portfolio cash% drifts from 78–83%
toward 70% over ~2 weeks.

## Rollback protocol

At any phase, `unset LADDER_CASCADE` (or set to `shadow`) reverts to current
behavior. If env is externally configured, no redeploy needed.

## Hard boundaries — do not touch in this work

- **Valuation v1/v2** — separate next step per `STATUS.md`.
- **Portfolio review v1** (`hold/trim/exit/add`) — stays advisory.
- **Cron splitting** into debate / execution / portfolio-review lanes —
  acknowledged in `AGENT_JOURNEY.md` §14, but orthogonal.
- **`execute_consensus.py`** — signal artifact still emits one symbol
  (cascade winner). Execution path unchanged.
- **Policy action-level blocks** — policy.py:226–287 will automatically
  re-validate any cascade winner.
- **`market_research.py`** scoring or bucket logic — reuse only.

## Deferred follow-ups (tracked, not in this plan)

- **B→A upgrade**: second-pass Sage call when cascade's best alt is still
  below primary thresholds.
- **Multi-position signal schema**: enables "buy 0.2x TLT + 0.2x NVDA
  simultaneously".
- **Allocator lane** (full Option C).
- **Hermes scorekeeper schema extension** to persist
  `ranked_alternatives` + `ladder_trace` (Mission Control observability).

## Key file pointers

| Purpose | Path | Lines |
|---------|------|-------|
| Phase 0/1 design plan | `~/.claude/plans/joyful-petting-sifakis.md` | all |
| Phase 1 implementation plan | `~/.claude/plans/witty-crafting-lynx.md` | all |
| Phase 0 module | [scripts/_extract_json.py](scripts/_extract_json.py) | all |
| Phase 0 caller | [scripts/run_debate.sh](scripts/run_debate.sh) | 178–192 |
| Phase 0 tests | [tests/test_extract_json.py](tests/test_extract_json.py) | all |
| Scout prompt (`ranked_alternatives`) | [scripts/run_debate.sh](scripts/run_debate.sh) | ~446 |
| Sage prompt (`ranked_alternatives`) | [scripts/run_debate.sh](scripts/run_debate.sh) | ~528 |
| Rebuttal prompt (`ranked_alternatives`) | [scripts/run_debate.sh](scripts/run_debate.sh) | ~616 |
| `DebatePosition.alternatives` | [src/trading_agent/consensus.py](src/trading_agent/consensus.py#L51-L60) | 51–60 |
| `ConsensusDecision.ranked_alternatives` | [src/trading_agent/consensus.py](src/trading_agent/consensus.py#L62-L76) | 62–76 |
| `parse_analysis` (alts normalization) | [src/trading_agent/consensus.py](src/trading_agent/consensus.py#L79-L102) | 79–102 |
| `_merge_alternatives` | [src/trading_agent/consensus.py](src/trading_agent/consensus.py#L128-L143) | 128–143 |
| `build_consensus` (ladder threading) | [src/trading_agent/consensus.py](src/trading_agent/consensus.py#L271-L298) | 271–298 |
| Sizing thresholds (primary + cascade) | [src/trading_agent/sizing.py](src/trading_agent/sizing.py#L18-L48) | 18–48 |
| `_walk_ladder` | [src/trading_agent/sizing.py](src/trading_agent/sizing.py#L205-L247) | 205–247 |
| `_try_cascade` | [src/trading_agent/sizing.py](src/trading_agent/sizing.py#L250-L293) | 250–293 |
| Cascade hold-return site 1 (low conf) | [src/trading_agent/sizing.py](src/trading_agent/sizing.py#L325-L344) | 325–344 |
| Cascade hold-return site 2 (weak avg) | [src/trading_agent/sizing.py](src/trading_agent/sizing.py#L383-L402) | 383–402 |
| Cascade hold-return site 3 (disagree) | [src/trading_agent/sizing.py](src/trading_agent/sizing.py#L445-L461) | 445–461 |
| `TestLadderCascade` | [tests/test_sizing.py](tests/test_sizing.py) | end of file |
| `TestRankedAlternatives` | [tests/test_consensus.py](tests/test_consensus.py) | end of file |
| Candidate schema (research) | [src/trading_agent/market_research.py](src/trading_agent/market_research.py) | 526–551 |
| Deployment fallback (research) | [src/trading_agent/market_research.py](src/trading_agent/market_research.py) | 805–845 |
| Policy re-check | [src/trading_agent/policy.py](src/trading_agent/policy.py) | 226–287 |

## Verification checklist for next session

When you resume this work:

```bash
cd /Users/davidsopenclaw/projects/Trading-Agent-
git status                    # confirm clean working tree on ladder-cascade-phase-0
git log --oneline -5          # confirm b1cc755 (Phase 1) is HEAD
pytest -q                     # should be 288/288
bash -n scripts/run_debate.sh # syntax check
grep "^LADDER_CASCADE=" .env  # confirm shadow rollout active
```

If `.env` does not have `LADDER_CASCADE=shadow` and the user is ready to
observe Phase 1: set that line, run a debate manually with
`bash scripts/run_debate.sh`, then check
`data/logs/debate-*.log` for `[shadow cascade]` entries.

If shadow has been running for ≥1 week and the promotion criteria below are
met: flip to `LADDER_CASCADE=1` and start Phase 2 monitoring.
