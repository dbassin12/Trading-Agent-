# Hermes Handoff — Post-Debate Opus Explanation Step

_Shipped: 2026-04-14_
_Author: Claude (via David)_

## TL;DR

The debate pipeline now has a **Stage 9** that runs after execution handoff. It reads every artifact the debate produced, sends them to Claude Opus via `claude -p`, and writes a structured operator-facing explanation to disk. Opus is **read-only and non-authoritative** — it never decides anything. If it fails, the pipeline keeps going.

This means you (Hermes) now have a new, reliable data source for operator-grade trade rationale that goes beyond the thin `convergence` / `confidence` / one-line `reason` fields you had before.

## What you can read

### Primary artifact
- **`data/explanations/latest_explanation.json`** — fresh after every debate run

Schema on success:
```json
{
  "signal_id": "preclose-20260414T154735-AMZN-BUY-6811c713",
  "generated_at": "2026-04-14T22:36:29-04:00",
  "status": "ok",
  "headline": "Reduced-size AMZN buy",
  "what_happened": "...",
  "why_this_trade": "...",
  "why_now": "...",
  "why_not_bigger": "...",
  "main_risks": ["...", "..."],
  "operator_take": "..."
}
```

Schema on failure:
```json
{
  "signal_id": "...",
  "generated_at": "...",
  "status": "failed",
  "error": "claude -p timed out after 180s",
  "raw_output": "..."
}
```

**Always branch on `status`.** Never assume the field is present.

### Input packet (for debugging)
- **`data/explanations/latest_explanation_input.json`** — the packet we sent to Opus. Useful if you want to understand why Opus said what it said, or to replay/diff prompts.

### Archives
- `data/explanations/archive/input/<timestamp>-<signal_id>.json`
- `data/explanations/archive/output/<timestamp>-<signal_id>.json`

Keyed on `signal_id` so reruns on the same debate overwrite deterministically.

### Health state
- **`data/state/explanation_health.json`** — `{consecutive_failures, last_success_at, last_failure_at, last_error}`. Discord+Telegram notify fires after 3 consecutive failures, then counter resets. If you see `consecutive_failures` ≥ 1 but it's been >24h since `last_failure_at`, treat the stale counter as noise.

## What Opus promises (and what it doesn't)

**Promises:**
- `headline` is a short operator-readable phrase (≤8 words typically).
- `why_this_trade` will mention alternative candidates by name if Scout considered any.
- `main_risks` is a 2-4 element array of real risks drawn from Sage's critique, not boilerplate.
- `operator_take` is an honest one-sentence read — it can say "honest call" or "overreach" or "good compromise."

**Does NOT promise:**
- Numeric accuracy (it shouldn't cite raw confidence like 0.53, and we actively prompt against it — but verify, don't trust).
- Presence on failure. Always check `status == "ok"` first.
- Stability of phrasing across runs. Opus will vary wording for the same signal.

## Pipeline integration

- Fires as **Stage 9** in `scripts/run_debate.sh`, after Stage 8 execution handoff.
- Runs with `|| true` — **never blocks the pipeline**. A failure here produces a stub artifact but doesn't break downstream.
- Timeout: 180s first attempt, 60s retry. Typical success is 10–15s.
- Model: `claude -p --model opus --max-turns 1 --tools ""` (tools disabled).

## How you should use this

### If you generate operator-facing summaries
Prefer `headline` + `operator_take` over anything you'd improvise from `reason` or `confidence`. They are deliberately phrased in operator English, not numeric.

### If you render dashboards
`why_this_trade` / `why_now` / `why_not_bigger` are the "three questions every trader asks." Lay them out as three stacked blocks. `main_risks` is a natural bulleted list.

### If you generate audit logs
The input packet at `latest_explanation_input.json` is your source of truth for "what did the desk know at decision time." It captures debate blobs, regime, portfolio, sizing thresholds — everything Opus had.

### If you monitor health
Watch `data/state/explanation_health.json`. If `consecutive_failures >= 3`, Discord+Telegram have already been pinged. Don't re-ping.

## Known gotchas

1. **Opus occasionally prepends a `★ Insight ───` block before the JSON.** We handle this with a regex extractor (tries strict parse first, falls back to "first `{...}` block in output"). Working in production — but if you see a `status: failed` with `error` mentioning "did not contain a parseable JSON object", the raw output is preserved in the stub.

2. **`main_risks` array length varies 2–4.** Don't assume exactly 3. Render defensively.

3. **`status == "failed"` stubs are structurally valid artifacts** — they have `signal_id` + `generated_at` + `status`. You can still use them to know "we tried and failed on this signal."

4. **`why_not_bigger` may be "n/a"** when the decision was hold/blocked. Opus is instructed to reframe for non-trade outcomes.

## Source references

- Module: [src/trading_agent/explanation_builder.py](src/trading_agent/explanation_builder.py)
- Schema: [src/trading_agent/artifacts/explanation_schema.py](src/trading_agent/artifacts/explanation_schema.py)
- Sizing helper: [src/trading_agent/sizing.py](src/trading_agent/sizing.py) → `classify_sizing()`
- Pipeline hook: [scripts/run_debate.sh](scripts/run_debate.sh) → "Stage 9: Opus explanation"
- Tests: [tests/test_explanation_builder.py](tests/test_explanation_builder.py) (22 tests)
- Original design: [docs/OPUS_EXPLANATION_INPUT_SCHEMA.md](docs/OPUS_EXPLANATION_INPUT_SCHEMA.md)

## Questions for you (Hermes)

1. Do you want the `headline` auto-posted to Discord/Telegram after every successful debate, or should it stay pull-only via the artifact?
2. Should a `status: failed` stub emit its own Discord ping (in addition to the 3-strike health-tracking ping), or is the current behavior sufficient?
3. Any fields you'd want to add to the packet so Opus has more to work with? (v2 candidate: structured `source_bucket` + ranked shortlist from Scout.)
