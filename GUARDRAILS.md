# Trading-Agent Guardrails (constitutional)

These rules are absolute. They override any coaching brief, any model
recommendation, and any strategy change. Every debate MUST respect them.

## Numeric thresholds (auto-generated)

The section below is rendered from `src/trading_agent/policy_constants.py`.
**Never edit the numbers here by hand** — change the constants in code and
run `python scripts/render_guardrails.py --write` to regenerate. CI enforces
that this block is in sync via `tests/test_guardrails_consistency.py`.

<!-- policy-constants-begin -->

<!-- GENERATED from src/trading_agent/policy_constants.py — do not edit by hand.
     Run `python scripts/render_guardrails.py --write` to regenerate. -->

**Position sizing:**
- Max notional per single new position: **15%** of equity (`MAX_POSITION_PCT`)
- Single-theme concentration cap: **60%** of invested capital (`THEME_CONCENTRATION_LIMIT_PCT`)

**Cash reserve and deployment:**
- Baseline minimum cash reserve: **25%** (`BASELINE_MIN_CASH_RESERVE_PCT`)
- Per-regime cash adjustments: risk_on −5%, trend −5%
- Target invested floor by regime: chop **65%**, risk_off **65%**, risk_on **80%**, trend **75%**, unknown **70%**; default **75%**

**Kill-switch drawdown limits:**
- Daily loss cap: **3%**
- Weekly loss cap: **7%**
- Total drawdown cap (peak-to-trough): **15%**
- Consecutive losses pause: **3**

**Confidence thresholds (debate consensus):**
- Below **40%** confidence on either side → hold (no size)
- **50%+** average agreement → reduced size (0.5×)
- **60%+** average agreement → full size (1×)
- Deployment override (underinvested + buy): buy-side ≥ **58%**, hold-side ≤ **66%**
- Deployment override sizes: deploy 0.25×, watchful 0.2×, default 0.15×

**Ladder cascade (walk ranked alternatives when primary is rejected):**
- Alternatives need ≥ **45%** confidence (stricter than primary's 40%)
- Average confidence ≥ **55%** to hit
- 5% penalty to same-bucket alternatives (diversity preference)
- Max **5** alternatives evaluated per debate

**Trailing stops (Alpaca server-side, attached to every buy fill):**
- Default trail: **7%**
- Tight trail (high-conviction or mean-reverting plays): **4%**
- Wide trail (bonds / gold): **10%**
- Auto-tighten when confidence ≥ **75%**

**Options execution:**
- DTE band: **7–45 days** (no same-day or next-day)
- Long-call max debit: **10%** of equity × size_multiplier

**Passive-beta symbols the bot may NEVER buy:** DIA, IWM, QQQ, SPY, VTI
(These are operator-managed dry powder. The bot's hurdle to beat is cash + next ladder candidate, not passive beta — because passive beta is not a buy action the bot can take.)
<!-- policy-constants-end -->

## Instrument rules (hand-written)

- Stocks and ETFs only for cash equities.
- Options execution is limited to:
  - Single-leg long calls with an explicit multi-day thesis.
  - Covered calls against existing long positions.
  - Cash-secured puts on approved watchlist names (requires reserved cash ≥ strike × 100 × contracts).
- No intraday / same-day options timing. No multi-leg spreads. No leverage. No shorting. No crypto.

## Process rules (hand-written)

- Every BUY must name (a) the specific thesis / mispricing, (b) the invalidation trigger, and (c) the expected holding period in days. These fields are machine-enforced by the consensus module — a buy without them is forced to hold.
- HOLD is only correct when every policy-compliant BUY has worse expected
  risk-adjusted return than cash AND than the next-ranked ladder candidate.
  Passive beta is not a valid hurdle because the bot cannot buy it.
- SELL signals require either invalidation of thesis or stop-loss breach.

## Precedence

If a coaching brief (`atlas_brief.md`, `sage_brief.md`) conflicts with these
rules, follow these rules. Coaching can refine the *how*; it cannot loosen
the *what*.
