# Opus Explanation Handoff

_Last updated: 2026-04-14 17:33:02 EDT_

This file is the short handoff pointer for a fresh chat.

## What this is

We want to add a **post-debate explanation step** that runs with **Claude Opus via `claude -p`**.

The purpose is to generate a plain-English explanation of each debate decision so the dashboard can show:
- what happened
- why this trade / hold / sell happened
- why now
- why not bigger
- main risks

This explanation step should be:
- **after debate**
- **read-only**
- **non-authoritative**
- explanation only, not decision-making

## Key design decision

Do **not** ask the frontend to improvise explanations from weak signal fields like:
- convergence
- confidence
- short one-line reason

Instead:
1. build one clean explanation input packet
2. run `claude -p` on that packet
3. write a structured explanation artifact
4. let the dashboard render that artifact

## Files to read first in a new chat

1. `~/projects/Trading-Agent-/docs/OPUS_EXPLANATION_INPUT_SCHEMA.md`
2. `~/projects/Trading-Agent-/docs/plans/2026-04-14-v2-data-lanes-plan.md`
3. `~/projects/Trading-Agent-/docs/plans/2026-04-14-v2-execution-plan.md`
4. `~/projects/Trading-Agent-/STATUS.md`
5. `~/projects/Trading-Agent-/AGENT_JOURNEY.md`

## The schema file

The explanation input schema is documented here:
- `~/projects/Trading-Agent-/docs/OPUS_EXPLANATION_INPUT_SCHEMA.md`

That file defines the input packet Opus should read, including:
- `decision`
- `regime`
- `portfolio`
- `selected_candidate`
- `alternatives`
- `sizing_context`
- `debate`
- `artifacts`

## Desired runtime files

Suggested input:
- `data/explanations/latest_explanation_input.json`
- `data/explanations/archive/explanation-input-<timestamp>.json`

Suggested output:
- `data/explanations/latest_explanation.json`
- `data/explanations/archive/explanation-<timestamp>.json`

## What Opus should output

At minimum:
- `headline`
- `what_happened`
- `why_this_trade`
- `why_now`
- `why_not_bigger`
- `main_risks`
- `operator_take`

## Important constraint

The current frontend pain is that summary text is too meta and too numeric.

The new Opus explanation layer should solve that by producing:
- real thesis language
- real risk language
- real operator-facing English

not:
- "they agreed"
- "confidence was 0.53"
- other polished sludge

## Best next-chat opener

Use this in a fresh chat:

> Read `~/projects/Trading-Agent-/OPUS_EXPLANATION_HANDOFF.md` and `~/projects/Trading-Agent-/docs/OPUS_EXPLANATION_INPUT_SCHEMA.md`, then implement the post-debate Opus explanation step using `claude -p` and explanation artifacts for Trading-Agent.

## Short version

If you only remember one thing:

**Build an explanation input packet in code first, then let Opus explain it. Do not make the dashboard fake it.**
