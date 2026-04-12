# Provider Resilience

## Model Access Map

| Transport | Models | Auth | Risk |
|-----------|--------|------|------|
| Scout (`openclaw-claude.sh`) | GPT-5.4, Gemini 3 Pro | OpenAI/Google keys | Low |
| `claude -p` | Opus | Max subscription | Low |
| Hermes (framework) | Opus | OAuth | **High** (same path already cut for Scout) |

Scout **cannot** use Anthropic models — OAuth was cut. Sage runs through bare `claude -p` on the Max subscription. Two independent auth paths.

## Fallback Chains (`models.json`)

- **Scout**: GPT-5.4 → Gemini 3 Pro (both via Scout/OpenClaw)
- **Sage**: Opus only (no fallback)

### Why Sage has no fallback

If Sage fell back to GPT-5.4 via Scout, both debaters would be the same model — same biases, same blind spots. A GPT-vs-GPT debate is theater, not adversarial reasoning. Better to pause trading.

## Degradation Tiers

| Tier | What broke | Impact | System behavior |
|------|-----------|--------|-----------------|
| 1 | **Hermes OAuth cut** (most likely) | Coaching stops | Debate runs fine. `brief_injected=0`. Stale briefs ignored. Graceful. |
| 2 | **OpenAI down** | Scout dies | Scout tries Gemini fallback. If that fails too → kill switch. Sage unaffected. |
| 3 | **`claude -p` Opus down** | Sage dies | No fallback. Kill switch fires. Trading pauses until Opus recovers. |
| 4 | **Both providers down** | Everything dies | Kill switch. `notify.sh` fires. Wait for recovery. |

## Kill Switch Behavior

The trading kill switch (`data/state/kill_switch.json`) activates automatically when:
- All Scout models fail (Tier 2 escalation)
- Sage (Opus) fails (Tier 3)
- Daily drawdown exceeds 3% (risk.py)
- Weekly drawdown exceeds 7% (risk.py)
- Total drawdown exceeds 15% from peak (risk.py)

When active, the consensus algorithm blocks ALL trades regardless of what Scout and Sage say.

## Model Tracking

The `scout_model` and `sage_model` columns in `scorekeeper.db` track which model actually ran each debate. This is critical — if Scout falls back from GPT-5.4 to Gemini 3 Pro, that's effectively a different agent, and win-rate stats need to account for it.

## Hermes Coaching Resilience

Hermes coaching is always optional. The system works fine without it:
- `brief_injected` column tracks whether coaching was active per debate
- `brief_version` tracks which version of the briefs were used
- `hermes_guard.py` monitors coached vs control win rates
- If coaching degrades performance by 10%, it auto-disables
- Recovery requires Hermes to rewrite briefs + 20 clean debates
