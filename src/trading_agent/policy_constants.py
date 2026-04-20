"""Canonical numeric constants for Trading-Agent policy.

Single source of truth. Any policy number that shows up in code, docs, prompts,
or tests must live here and be imported — never duplicated as a literal.

GUARDRAILS.md renders a generated block from this file. A consistency test
fails CI if the two drift.
"""

from __future__ import annotations

from typing import Final

# ---------------------------------------------------------------------------
# Position sizing — per-trade and concentration caps
# ---------------------------------------------------------------------------

#: Max notional of any single new position, as a fraction of total equity.
MAX_POSITION_PCT: Final[float] = 0.15

#: Concentration cap for a single theme bucket (e.g. "semis", "bonds") as a
#: fraction of currently invested capital.
THEME_CONCENTRATION_LIMIT_PCT: Final[float] = 0.60

# ---------------------------------------------------------------------------
# Drawdown kill switches
# ---------------------------------------------------------------------------

#: Halt trading for the day if realized + unrealized losses exceed this fraction
#: of equity.
MAX_DAILY_LOSS_PCT: Final[float] = 0.03

#: Halt trading for the week if cumulative losses exceed this fraction of equity.
MAX_WEEKLY_LOSS_PCT: Final[float] = 0.07

#: Absolute drawdown vs starting equity at which the account is locked.
MAX_TOTAL_DRAWDOWN_PCT: Final[float] = 0.15

#: Consecutive losing trades that trigger a cool-down pause.
MAX_CONSECUTIVE_LOSSES: Final[int] = 3

# ---------------------------------------------------------------------------
# Capital deployment — reserve floors and invested floors by regime
# ---------------------------------------------------------------------------

#: Baseline minimum cash reserve as a fraction of equity. Regime adjustments
#: below can lower this. Historical note: this was 0.30 before 2026-04-17;
#: tuned to 0.25 to unstick chronic underdeployment.
BASELINE_MIN_CASH_RESERVE_PCT: Final[float] = 0.25

#: Per-regime deltas applied to BASELINE_MIN_CASH_RESERVE_PCT. Negative values
#: lower the reserve (more aggressive deployment) in constructive regimes.
CASH_RESERVE_ADJUSTMENTS_BY_REGIME: Final[dict[str, float]] = {
    "risk_on": -0.05,
    "trend": -0.05,
}

#: Target invested floor by regime. When invested < floor, the policy enters
#: a "deploy" bias and loosens the selection thresholds.
TARGET_INVESTED_FLOOR_BY_REGIME: Final[dict[str, float]] = {
    "risk_on": 0.80,
    "trend": 0.75,
    "risk_off": 0.65,
    "chop": 0.65,
    "unknown": 0.70,
}

#: Fallback floor when regime is missing or unrecognized.
DEFAULT_TARGET_INVESTED_FLOOR_PCT: Final[float] = 0.75

# ---------------------------------------------------------------------------
# Sizing — confidence thresholds for buy/sell decisions
# ---------------------------------------------------------------------------

#: Below this on either side, we always hold — too uncertain to size anything.
MIN_ACTIONABLE_CONFIDENCE: Final[float] = 0.4

#: At or above this average (both sides agreeing), a trade earns reduced size.
REDUCED_SIZE_AVG_CONFIDENCE: Final[float] = 0.5

#: Strictly above this average (both sides agreeing), a trade earns full size.
FULL_SIZE_AVG_CONFIDENCE: Final[float] = 0.6

#: Minimum buy-side confidence to qualify for a deployment override
#: (buy vs hold when portfolio is underinvested).
DEPLOYMENT_OVERRIDE_MIN_BUY_CONFIDENCE: Final[float] = 0.58

#: Maximum hold-side confidence that still allows the deployment override.
#: A stronger hold vote vetoes the override.
DEPLOYMENT_OVERRIDE_MAX_HOLD_CONFIDENCE: Final[float] = 0.66

# ---------------------------------------------------------------------------
# Sizing — multipliers applied to max position size on a successful signal
# ---------------------------------------------------------------------------

SIZE_FULL: Final[float] = 1.0
SIZE_HALF: Final[float] = 0.5
DEPLOYMENT_SIZE_DEPLOY: Final[float] = 0.25
DEPLOYMENT_SIZE_WATCHFUL: Final[float] = 0.20
DEPLOYMENT_SIZE_DEFAULT: Final[float] = 0.15

# ---------------------------------------------------------------------------
# Ladder cascade — walk ranked alternatives when primary pick is rejected
# ---------------------------------------------------------------------------

#: Stricter confidence floor for ladder alternatives than for the primary pick.
LADDER_MIN_ACTIONABLE: Final[float] = 0.45

#: Stricter average-confidence bar for ladder hits.
LADDER_MIN_AVG: Final[float] = 0.55

#: Subtracted from a ladder candidate's confidence if it shares the primary
#: pick's deployment bucket (diversity preference).
LADDER_BUCKET_PENALTY: Final[float] = 0.05

#: Maximum number of alternatives evaluated before giving up and holding.
LADDER_MAX_STEPS: Final[int] = 5

# ---------------------------------------------------------------------------
# Passive beta — symbols the bot must never buy directly (operator territory)
# ---------------------------------------------------------------------------

#: The bot must never submit a buy for any of these. They are allocation
#: decisions the operator manages manually. Kept as a frozenset for O(1)
#: membership checks.
PASSIVE_BETA_SYMBOLS: Final[frozenset[str]] = frozenset(
    {"SPY", "QQQ", "VTI", "DIA", "IWM"}
)

# ---------------------------------------------------------------------------
# Trailing stop — protects gains on filled positions via Alpaca server-side
# ---------------------------------------------------------------------------

#: Default trailing-stop width as a fraction (7% = 0.07). Loose enough to not
#: whipsaw on normal swing volatility. Overridden per-regime in sizing.
TRAILING_STOP_PCT_DEFAULT: Final[float] = 0.07

#: Tight trail for high-conviction or mean-reverting signals (congressional,
#: squeeze). Political signals tend to fade once the disclosure is picked up.
TRAILING_STOP_PCT_TIGHT: Final[float] = 0.04

#: Wide trail for lower-volatility deployment assets (bonds, gold).
TRAILING_STOP_PCT_WIDE: Final[float] = 0.10

#: Confidence threshold above which trailing stops auto-tighten by one band.
TRAILING_STOP_CONFIDENCE_TIGHTEN_AT: Final[float] = 0.75

# ---------------------------------------------------------------------------
# Options — execution constraints (defined-risk only)
# ---------------------------------------------------------------------------

#: Minimum days to expiry for any option execution. No same-day or next-day.
OPTION_MIN_DTE_DAYS: Final[int] = 7

#: Maximum days to expiry. Longer than this is research-only for now.
OPTION_MAX_DTE_DAYS: Final[int] = 45

#: Max debit (as fraction of equity × size_multiplier) for a long-call trade.
OPTION_LONG_CALL_MAX_DEBIT_PCT: Final[float] = 0.10
