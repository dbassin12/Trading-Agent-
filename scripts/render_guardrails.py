"""Render the auto-generated constants block in GUARDRAILS.md.

Reads every numeric threshold from `trading_agent.policy_constants` and
produces a markdown block that goes between the `<!-- policy-constants-begin -->`
and `<!-- policy-constants-end -->` markers.

Usage:
    python scripts/render_guardrails.py            # print the block to stdout
    python scripts/render_guardrails.py --check    # exit 1 if GUARDRAILS.md is stale
    python scripts/render_guardrails.py --write    # rewrite GUARDRAILS.md in place
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Make the src directory importable when run directly.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT / "src"))

from trading_agent import policy_constants as pc  # noqa: E402

BEGIN_MARKER = "<!-- policy-constants-begin -->"
END_MARKER = "<!-- policy-constants-end -->"
GUARDRAILS_PATH = _PROJECT_ROOT / "GUARDRAILS.md"


def _pct(value: float) -> str:
    """Format a 0-1 float as a percent string with no trailing zeros."""
    return f"{value * 100:g}%"


def _signed_pct(value: float) -> str:
    sign = "+" if value >= 0 else "−"
    return f"{sign}{abs(value) * 100:g}%"


def _regime_floor_line() -> str:
    pairs = sorted(pc.TARGET_INVESTED_FLOOR_BY_REGIME.items())
    formatted = ", ".join(f"{name} **{_pct(pct)}**" for name, pct in pairs)
    return f"{formatted}; default **{_pct(pc.DEFAULT_TARGET_INVESTED_FLOOR_PCT)}**"


def _cash_adjustment_line() -> str:
    if not pc.CASH_RESERVE_ADJUSTMENTS_BY_REGIME:
        return "none — baseline applies in every regime"
    pairs = sorted(pc.CASH_RESERVE_ADJUSTMENTS_BY_REGIME.items())
    return ", ".join(f"{name} {_signed_pct(pct)}" for name, pct in pairs)


def render_constants_block() -> str:
    """Produce the markdown block that sits between the begin/end markers.

    The returned string does NOT include the markers themselves — callers
    insert them on either side.
    """
    passive_beta = ", ".join(sorted(pc.PASSIVE_BETA_SYMBOLS))
    lines = [
        "",
        "<!-- GENERATED from src/trading_agent/policy_constants.py — do not edit by hand.",
        "     Run `python scripts/render_guardrails.py --write` to regenerate. -->",
        "",
        "**Position sizing:**",
        f"- Max notional per single new position: **{_pct(pc.MAX_POSITION_PCT)}** of equity (`MAX_POSITION_PCT`)",
        f"- Single-theme concentration cap: **{_pct(pc.THEME_CONCENTRATION_LIMIT_PCT)}** of invested capital (`THEME_CONCENTRATION_LIMIT_PCT`)",
        "",
        "**Cash reserve and deployment:**",
        f"- Baseline minimum cash reserve: **{_pct(pc.BASELINE_MIN_CASH_RESERVE_PCT)}** (`BASELINE_MIN_CASH_RESERVE_PCT`)",
        f"- Per-regime cash adjustments: {_cash_adjustment_line()}",
        f"- Target invested floor by regime: {_regime_floor_line()}",
        "",
        "**Kill-switch drawdown limits:**",
        f"- Daily loss cap: **{_pct(pc.MAX_DAILY_LOSS_PCT)}**",
        f"- Weekly loss cap: **{_pct(pc.MAX_WEEKLY_LOSS_PCT)}**",
        f"- Total drawdown cap (peak-to-trough): **{_pct(pc.MAX_TOTAL_DRAWDOWN_PCT)}**",
        f"- Consecutive losses pause: **{pc.MAX_CONSECUTIVE_LOSSES}**",
        "",
        "**Confidence thresholds (debate consensus):**",
        f"- Below **{_pct(pc.MIN_ACTIONABLE_CONFIDENCE)}** confidence on either side → hold (no size)",
        f"- **{_pct(pc.REDUCED_SIZE_AVG_CONFIDENCE)}+** average agreement → reduced size ({pc.SIZE_HALF:g}×)",
        f"- **{_pct(pc.FULL_SIZE_AVG_CONFIDENCE)}+** average agreement → full size ({pc.SIZE_FULL:g}×)",
        f"- Deployment override (underinvested + buy): buy-side ≥ **{_pct(pc.DEPLOYMENT_OVERRIDE_MIN_BUY_CONFIDENCE)}**, hold-side ≤ **{_pct(pc.DEPLOYMENT_OVERRIDE_MAX_HOLD_CONFIDENCE)}**",
        f"- Deployment override sizes: deploy {pc.DEPLOYMENT_SIZE_DEPLOY:g}×, watchful {pc.DEPLOYMENT_SIZE_WATCHFUL:g}×, default {pc.DEPLOYMENT_SIZE_DEFAULT:g}×",
        "",
        "**Ladder cascade (walk ranked alternatives when primary is rejected):**",
        f"- Alternatives need ≥ **{_pct(pc.LADDER_MIN_ACTIONABLE)}** confidence (stricter than primary's {_pct(pc.MIN_ACTIONABLE_CONFIDENCE)})",
        f"- Average confidence ≥ **{_pct(pc.LADDER_MIN_AVG)}** to hit",
        f"- {_pct(pc.LADDER_BUCKET_PENALTY)} penalty to same-bucket alternatives (diversity preference)",
        f"- Max **{pc.LADDER_MAX_STEPS}** alternatives evaluated per debate",
        "",
        "**Trailing stops (Alpaca server-side, attached to every buy fill):**",
        f"- Default trail: **{_pct(pc.TRAILING_STOP_PCT_DEFAULT)}**",
        f"- Tight trail (high-conviction or mean-reverting plays): **{_pct(pc.TRAILING_STOP_PCT_TIGHT)}**",
        f"- Wide trail (bonds / gold): **{_pct(pc.TRAILING_STOP_PCT_WIDE)}**",
        f"- Auto-tighten when confidence ≥ **{_pct(pc.TRAILING_STOP_CONFIDENCE_TIGHTEN_AT)}**",
        "",
        "**Options execution:**",
        f"- DTE band: **{pc.OPTION_MIN_DTE_DAYS}–{pc.OPTION_MAX_DTE_DAYS} days** (no same-day or next-day)",
        f"- Long-call max debit: **{_pct(pc.OPTION_LONG_CALL_MAX_DEBIT_PCT)}** of equity × size_multiplier",
        "",
        f"**Passive-beta symbols the bot may NEVER buy:** {passive_beta}",
        "(These are operator-managed dry powder. The bot's hurdle to beat is cash + next ladder candidate, not passive beta — because passive beta is not a buy action the bot can take.)",
        "",
    ]
    return "\n".join(lines)


def read_current_block(path: Path) -> tuple[str, str, str] | None:
    """Return (before_block, current_block, after_block) or None if markers missing."""
    content = path.read_text()
    begin_idx = content.find(BEGIN_MARKER)
    end_idx = content.find(END_MARKER)
    if begin_idx < 0 or end_idx < 0 or end_idx < begin_idx:
        return None
    before = content[: begin_idx + len(BEGIN_MARKER)]
    current = content[begin_idx + len(BEGIN_MARKER) : end_idx]
    after = content[end_idx:]
    return before, current, after


def write_block(path: Path, rendered: str) -> None:
    parts = read_current_block(path)
    if parts is None:
        raise SystemExit(f"{path}: missing {BEGIN_MARKER}/{END_MARKER} markers")
    before, _current, after = parts
    path.write_text(before + "\n" + rendered + after)


def check_in_sync(path: Path, rendered: str) -> bool:
    parts = read_current_block(path)
    if parts is None:
        return False
    _before, current, _after = parts
    return current.strip() == rendered.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="exit 1 if GUARDRAILS.md is stale")
    group.add_argument("--write", action="store_true", help="rewrite GUARDRAILS.md in place")
    args = parser.parse_args()

    rendered = render_constants_block()

    if args.write:
        write_block(GUARDRAILS_PATH, rendered)
        print(f"Wrote {GUARDRAILS_PATH}")
        return 0

    if args.check:
        if check_in_sync(GUARDRAILS_PATH, rendered):
            return 0
        print(
            f"{GUARDRAILS_PATH} is out of sync with policy_constants.py. "
            "Run `python scripts/render_guardrails.py --write`.",
            file=sys.stderr,
        )
        return 1

    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
