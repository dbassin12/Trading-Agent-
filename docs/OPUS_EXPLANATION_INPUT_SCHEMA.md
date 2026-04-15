# Opus Explanation Input Schema

_Last updated: 2026-04-14 17:33:02 EDT_

This file defines the input packet that should be built for **Claude Opus via `claude -p`** after each debate run.

The goal is simple:
- stop making the dashboard improvise explanations from weak frontend fields
- give Opus one clean packet
- let Opus write a plain-English operator explanation artifact

## Purpose

Opus should explain:
- what happened
- why this trade / hold / sell happened
- why now
- why not bigger
- main risks

Opus should **not**:
- make the trade decision
- change execution
- override consensus

It is a **post-debate explanation layer**, not a decision layer.

---

## Input file

Suggested runtime path:
- `data/explanations/latest_explanation_input.json`

Suggested archive path:
- `data/explanations/archive/explanation-input-<timestamp>.json`

---

## Top-level schema

```json
{
  "generated_at": "2026-04-14T15:47:30-04:00",
  "mode": "preclose",
  "signal_id": "preclose-20260414T154730-AMZN-BUY-xxxx",
  "decision": {},
  "regime": {},
  "portfolio": {},
  "selected_candidate": {},
  "alternatives": [],
  "sizing_context": {},
  "debate": {},
  "artifacts": {}
}
```

---

## 1. `decision`

What happened.

```json
{
  "action": "trade",
  "symbol": "AMZN",
  "side": "buy",
  "size_multiplier": 0.5,
  "reason": "Both final models agree: buy at reduced size (avg confidence 0.53)",
  "convergence": "agreed",
  "gpt_action": "buy",
  "claude_action": "buy",
  "gpt_confidence": 0.53,
  "claude_confidence": 0.52,
  "debate_mode": "preclose",
  "approved_for_execution": true,
  "execution_status": "pending"
}
```

This tells Opus:
- what the desk decided
- what symbol it acted on
- whether the trade was full or reduced size
- whether execution is allowed

---

## 2. `regime`

What kind of market environment this happened in.

```json
{
  "label": "risk_on",
  "summary": "Broad tape remains constructive with capital still favoring large-cap leadership.",
  "sector_leadership": ["XLK", "XLY"],
  "volatility_state": "contained",
  "deployment_bias": "deploy"
}
```

This tells Opus whether the environment supported offense, caution, or defense.

---

## 3. `portfolio`

What the current book looks like.

```json
{
  "equity": 100257.98,
  "cash": 83637.89,
  "buying_power": 183895.87,
  "cash_pct": 0.834,
  "invested_pct": 0.166,
  "positions_count": 2,
  "holdings": [
    {
      "symbol": "GOOGL",
      "qty": 45.8288,
      "avg_entry_price": 327.37,
      "current_price": 332.38,
      "market_value": 15232.35,
      "unrealized_pl": 229.57,
      "unrealized_plpc": 0.015
    },
    {
      "symbol": "SPY",
      "qty": 2,
      "avg_entry_price": 679.67,
      "current_price": 693.87,
      "market_value": 1387.74,
      "unrealized_pl": 28.41,
      "unrealized_plpc": 0.021
    }
  ],
  "deployment_context": {
    "is_underinvested": true,
    "target_invested_floor_pct": 0.6,
    "deployment_gap_pct": 0.434,
    "bias_summary": "Portfolio remains heavily in cash and underdeployed relative to policy."
  }
}
```

This tells Opus whether the trade was:
- high-conviction
- deployment-driven
- defensive
- concentration-sensitive

---

## 4. `selected_candidate`

Why this name was chosen.

```json
{
  "symbol": "AMZN",
  "source_bucket": "relative_strength",
  "why_now": "Held trend structure better than peers and remained acceptable for incremental deployment.",
  "technical_summary": "20d trend positive, momentum still constructive, not as stretched as hotter peers.",
  "valuation_summary": "Still not cheap, but acceptable relative to growth and compared with stronger extensions elsewhere.",
  "valuation_signal": "growth_premium",
  "earnings_context": "No immediate earnings catalyst forcing delay.",
  "caution_flags": []
}
```

This is one of the most important sections. Without it, Opus cannot really answer:
- why this name
- why now

---

## 5. `alternatives`

What else was under consideration.

```json
[
  {
    "symbol": "META",
    "summary": "Constructive but weaker conviction / less attractive entry."
  },
  {
    "symbol": "AMD",
    "summary": "More extended; upside looked less clean at this entry."
  },
  {
    "symbol": "GOOGL",
    "summary": "Already held; less compelling as the next deployment target."
  }
]
```

This gives Opus comparison context.

Without alternatives, the explanation becomes shallow and sounds like vibes.

---

## 6. `sizing_context`

Why full size or reduced size.

```json
{
  "target_size": 0.5,
  "sizing_label": "reduced",
  "why_not_full_size": [
    "Conviction was positive but not dominant.",
    "Both models agreed, but only at moderate confidence.",
    "Setup was good enough to act on, not strong enough to press."
  ],
  "risk_constraints": [
    "Preserve policy cash buffer",
    "Avoid oversized first deployment"
  ]
}
```

This answers one of the key operator questions:
- why did we buy, but only a little?

---

## 7. `debate`

The actual argument.

```json
{
  "scout_thesis": "AMZN offered the cleanest acceptable long among current candidates because the trend remained intact without the same extension risk seen elsewhere.",
  "sage_critique": "The setup was tradable but not dominant; upside existed, but conviction did not justify aggressive sizing.",
  "rebuttal": "Scout maintained the long thesis but accepted reduced size because the setup cleared the bar for action without warranting full conviction.",
  "what_changed": "No thesis reversal; only sizing discipline tightened after critique."
}
```

This gives Opus:
- the bull case
- the skeptical case
- what survived the critique

This is the core of a real explanation.

---

## 8. `artifacts`

Pointers to source material.

```json
{
  "signal_path": "data/signals/latest_signal.json",
  "market_snapshot_path": "data/market/latest_regime.json",
  "fundamentals_path": "data/fundamentals/latest_fundamentals.json",
  "history_entry_path": "data/trading/history/2026-04-14-1547.json",
  "scout_reasoning_path": "data/signals/atlas_full_reasoning.txt",
  "sage_reasoning_path": "data/signals/sage_full_reasoning.txt",
  "rebuttal_reasoning_path": "data/signals/atlas_rebuttal_reasoning.txt"
}
```

These are for traceability.

Opus should not need to scrape all of them if the packet is built correctly.

---

## Minimum viable packet

If we want to start lean, the minimum useful Opus packet is:
- `decision`
- `regime`
- `portfolio.deployment_context`
- `selected_candidate`
- `alternatives`
- `sizing_context`
- `debate`

That is enough for decent explanations.

---

## Expected Opus output

Suggested runtime output path:
- `data/explanations/latest_explanation.json`

Suggested structure:

```json
{
  "headline": "Reduced-size AMZN buy",
  "what_happened": "The desk approved a modest AMZN buy.",
  "why_this_trade": "AMZN looked like the cleanest acceptable long relative to alternatives.",
  "why_now": "The market backdrop supported incremental deployment and the setup was strong enough to act on without waiting for perfect confirmation.",
  "why_not_bigger": "Conviction was good but not overwhelming, so size stayed reduced.",
  "main_risks": [
    "The setup may not be strong enough to survive a momentum stall.",
    "This was acceptable, not dominant."
  ],
  "operator_take": "This was a measured deployment decision, not a high-conviction swing."
}
```

---

## Design rule

Do **not** make Opus infer all of this from scattered files in the frontend.

Build this packet in code first.
Then run `claude -p` on the packet.

That is the clean path.