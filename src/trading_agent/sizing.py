"""Sizing — pure sizing and action-selection logic for the GPT vs Claude debate.

All thresholds and multipliers live here as named constants so they can be
reviewed and tuned in one place. The main entry point is `decide_size(...)`,
which takes parsed debate positions plus optional deployment context and
returns a deterministic `SizingOutcome` — no I/O, no network, no randomness.

`consensus.build_consensus(...)` is the orchestrator that wraps this: it
parses raw JSON, applies Hermes confidence adjustments, then delegates the
actual action/multiplier choice to `decide_size`.
"""

import logging
import os
from dataclasses import dataclass
from typing import Any

from trading_agent.experiment import is_passive_beta_symbol
from trading_agent.deployment_buckets import deployment_bucket_for_symbol
from trading_agent.policy_constants import (
    DEPLOYMENT_OVERRIDE_MAX_HOLD_CONFIDENCE,
    DEPLOYMENT_OVERRIDE_MIN_BUY_CONFIDENCE,
    DEPLOYMENT_SIZE_DEFAULT,
    DEPLOYMENT_SIZE_DEPLOY,
    DEPLOYMENT_SIZE_WATCHFUL,
    FULL_SIZE_AVG_CONFIDENCE,
    LADDER_BUCKET_PENALTY,
    LADDER_MAX_STEPS,
    LADDER_MIN_ACTIONABLE,
    LADDER_MIN_AVG,
    MIN_ACTIONABLE_CONFIDENCE,
    REDUCED_SIZE_AVG_CONFIDENCE,
    SIZE_FULL,
    SIZE_HALF,
)

# All numeric sizing thresholds live in trading_agent.policy_constants.
# They are re-exported here as module-level names so callers that do
# `from trading_agent.sizing import MIN_ACTIONABLE_CONFIDENCE` still work
# and so test_sizing.py's monkeypatching of these attributes keeps working.
__all__ = (
    "DEPLOYMENT_OVERRIDE_MAX_HOLD_CONFIDENCE",
    "DEPLOYMENT_OVERRIDE_MIN_BUY_CONFIDENCE",
    "DEPLOYMENT_SIZE_DEFAULT",
    "DEPLOYMENT_SIZE_DEPLOY",
    "DEPLOYMENT_SIZE_WATCHFUL",
    "FULL_SIZE_AVG_CONFIDENCE",
    "LADDER_BUCKET_PENALTY",
    "LADDER_MAX_STEPS",
    "LADDER_MIN_ACTIONABLE",
    "LADDER_MIN_AVG",
    "MIN_ACTIONABLE_CONFIDENCE",
    "REDUCED_SIZE_AVG_CONFIDENCE",
    "SIZE_FULL",
    "SIZE_HALF",
    "DebateView",
    "SizingOutcome",
    "classify_sizing",
    "decide_size",
    "determine_convergence",
)

_DEPLOY_BIASES = frozenset({"deploy", "nudge_deploy", "watchful_deploy"})

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DebateView:
    """Minimal view of a parsed debate position used by sizing.

    Kept separate from `consensus.DebatePosition` to avoid a circular import —
    callers pass just the fields sizing actually reads.
    """
    action: str
    symbol: str
    confidence: float


@dataclass(frozen=True)
class SizingOutcome:
    """Deterministic output of the sizing decision."""
    action: str  # "trade", "hold", "blocked"
    symbol: str | None
    side: str | None  # "buy", "sell", or None
    size_multiplier: float
    reason: str
    convergence: str  # "agreed", "gpt_converged", "disagreed", "n/a"
    ladder_trace: tuple[str, ...] = ()  # cascade audit trail


def classify_sizing(
    *, size_multiplier: float, gpt_confidence: float, claude_confidence: float
) -> dict[str, Any]:
    """Post-hoc classification of a completed sizing decision.

    Returns label + the raw threshold constants + avg confidence so the
    explanation layer (Opus) can phrase the 'why not bigger' narrative without
    the sizing module authoring prose templates.
    """
    avg_confidence = round((gpt_confidence + claude_confidence) / 2, 4)
    deployment_sizes = {
        DEPLOYMENT_SIZE_DEPLOY,
        DEPLOYMENT_SIZE_WATCHFUL,
        DEPLOYMENT_SIZE_DEFAULT,
    }
    deployment_override = size_multiplier in deployment_sizes
    if deployment_override:
        label = "deployment_starter"
    elif size_multiplier == SIZE_FULL:
        label = "full"
    elif size_multiplier == SIZE_HALF:
        label = "reduced"
    elif size_multiplier == 0.0:
        label = "hold"
    else:
        label = "unknown"
    return {
        "label": label,
        "size_multiplier": size_multiplier,
        "avg_confidence": avg_confidence,
        "thresholds": {
            "min_actionable": MIN_ACTIONABLE_CONFIDENCE,
            "reduced": REDUCED_SIZE_AVG_CONFIDENCE,
            "full": FULL_SIZE_AVG_CONFIDENCE,
        },
        "deployment_override": deployment_override,
    }


def determine_convergence(
    gpt_initial: DebateView, gpt_final: DebateView, claude: DebateView
) -> str:
    """Label debate dynamics: who agreed with whom, and who moved."""
    if gpt_initial.action == claude.action:
        return "agreed"
    if gpt_final.action == claude.action and gpt_initial.action != claude.action:
        return "gpt_converged"
    return "disagreed"


def _deployment_override_size(capital_deployment: dict[str, Any]) -> float:
    """Pick a size multiplier based on the deployment bias."""
    bias = capital_deployment.get("bias")
    if bias == "deploy":
        return DEPLOYMENT_SIZE_DEPLOY
    if bias == "watchful_deploy":
        return DEPLOYMENT_SIZE_WATCHFUL
    return DEPLOYMENT_SIZE_DEFAULT


def _deployment_override_candidate(
    *,
    gpt_final: DebateView,
    claude: DebateView,
    capital_deployment: dict[str, Any] | None,
    deployment_candidates: list[str] | None,
) -> tuple[str, float, str] | None:
    """Check if buy-vs-hold qualifies for a deployment override.

    Returns (symbol, size_multiplier, reason) when the override fires, else None.
    """
    if not isinstance(capital_deployment, dict):
        return None
    if not capital_deployment.get("is_underinvested"):
        return None
    if capital_deployment.get("available_deployment_pct", 0.0) <= 0:
        return None

    if gpt_final.action == "buy" and claude.action == "hold":
        buy_side, hold_side = gpt_final, claude
    elif claude.action == "buy" and gpt_final.action == "hold":
        buy_side, hold_side = claude, gpt_final
    else:
        return None

    if buy_side.confidence < DEPLOYMENT_OVERRIDE_MIN_BUY_CONFIDENCE:
        return None
    if hold_side.confidence > DEPLOYMENT_OVERRIDE_MAX_HOLD_CONFIDENCE:
        return None
    if is_passive_beta_symbol(buy_side.symbol):
        # Passive beta (SPY/QQQ/VTI/IWM/DIA) is operator-managed dry powder, not a bot pick.
        return None

    if deployment_candidates:
        candidate_set = {str(symbol).upper() for symbol in deployment_candidates}
        if buy_side.symbol.upper() not in candidate_set:
            return None

    size_multiplier = _deployment_override_size(capital_deployment)
    reason = (
        f"Deployment override: portfolio is underinvested "
        f"({capital_deployment.get('invested_pct', 0.0):.0%} invested) "
        f"and {buy_side.symbol.upper()} remains a policy-compliant fallback "
        f"candidate despite one hold vote"
    )
    return buy_side.symbol, size_multiplier, reason


@dataclass(frozen=True)
class CascadeHit:
    """Result of a successful ladder cascade step."""
    symbol: str
    side: str
    multiplier: float
    reason_chain: str


def _bucket_for_symbol(symbol: str) -> str:
    return deployment_bucket_for_symbol(symbol)


def _walk_ladder(
    *,
    candidate_ladder: list[dict],
    capital_deployment: dict[str, Any],
    primary_bucket: str,
    reject_reason: str,
) -> tuple[CascadeHit | None, tuple[str, ...]]:
    """Walk alternatives until one passes stricter thresholds or ladder exhausted.

    Pure — no I/O, no mutation.
    """
    trace: list[str] = [f"primary rejected: {reject_reason}"]
    size = _deployment_override_size(capital_deployment)

    for i, alt in enumerate(candidate_ladder[:LADDER_MAX_STEPS]):
        symbol = alt["symbol"]
        action = alt.get("action", "hold")
        confidence = alt.get("confidence", 0.0)
        bucket = alt.get("deployment_bucket", "other")

        if is_passive_beta_symbol(symbol):
            trace.append(f"  #{i+1} {symbol}: skip (passive-beta reserved for operator — not a bot deployment target)")
            continue

        if action not in ("buy", "sell"):
            trace.append(f"  #{i+1} {symbol}: skip (action={action})")
            continue

        effective = confidence - (LADDER_BUCKET_PENALTY if bucket == primary_bucket else 0.0)

        if effective < LADDER_MIN_AVG:
            trace.append(f"  #{i+1} {symbol}: reject (eff={effective:.2f} < {LADDER_MIN_AVG})")
            continue

        trace.append(f"  #{i+1} {symbol}: HIT -> {action} at {size:.2f}x")
        return CascadeHit(
            symbol=symbol,
            side=action,
            multiplier=size,
            reason_chain=(
                f"Cascade: {reject_reason} -> #{i+1} {symbol} "
                f"(conf={confidence:.2f}, bucket={bucket}, size={size:.2f}x)"
            ),
        ), tuple(trace)

    trace.append("  ladder exhausted -> hold")
    return None, tuple(trace)


def _try_cascade(
    *,
    candidate_ladder: list[dict] | None,
    capital_deployment: dict[str, Any] | None,
    primary_symbol: str,
    reject_reason: str,
    convergence: str,
) -> SizingOutcome | None:
    """Attempt cascade at a hold-return site. Returns SizingOutcome or None."""
    mode = os.environ.get("LADDER_CASCADE", "").strip().lower()
    if mode not in ("1", "shadow"):
        return None
    if not candidate_ladder or not isinstance(capital_deployment, dict):
        return None
    if capital_deployment.get("bias", "") not in _DEPLOY_BIASES:
        return None

    hit, trace = _walk_ladder(
        candidate_ladder=candidate_ladder,
        capital_deployment=capital_deployment,
        primary_bucket=_bucket_for_symbol(primary_symbol),
        reject_reason=reject_reason,
    )

    if mode == "shadow":
        logger.info(
            "[shadow cascade] primary=%s hit=%s trace=%s",
            primary_symbol,
            hit.symbol if hit else "none",
            " | ".join(trace),
        )
        return None

    if hit:
        return SizingOutcome(
            action="trade",
            symbol=hit.symbol,
            side=hit.side,
            size_multiplier=hit.multiplier,
            reason=hit.reason_chain,
            convergence=convergence,
            ladder_trace=trace,
        )
    return None


def decide_size(
    *,
    gpt_initial: DebateView,
    gpt_final: DebateView,
    claude: DebateView,
    kill_switch_active: bool = False,
    capital_deployment: dict[str, Any] | None = None,
    deployment_candidates: list[str] | None = None,
    candidate_ladder: list[dict] | None = None,
) -> SizingOutcome:
    """Return the final (action, symbol, side, size_multiplier, reason, convergence)
    for the debate. Pure — no I/O, no mutation of inputs.
    """
    if kill_switch_active:
        return SizingOutcome(
            action="blocked",
            symbol=None,
            side=None,
            size_multiplier=0.0,
            reason="Kill switch active — all trading halted",
            convergence="n/a",
        )

    convergence = determine_convergence(gpt_initial, gpt_final, claude)

    if (
        gpt_final.confidence < MIN_ACTIONABLE_CONFIDENCE
        or claude.confidence < MIN_ACTIONABLE_CONFIDENCE
    ):
        cascade = _try_cascade(
            candidate_ladder=candidate_ladder,
            capital_deployment=capital_deployment,
            primary_symbol=gpt_final.symbol,
            reject_reason=f"Low confidence: GPT={gpt_final.confidence:.2f}, Claude={claude.confidence:.2f}",
            convergence=convergence,
        )
        if cascade:
            return cascade
        return SizingOutcome(
            action="hold",
            symbol=gpt_final.symbol,
            side=None,
            size_multiplier=0.0,
            reason=(
                f"Low confidence: GPT={gpt_final.confidence:.2f}, "
                f"Claude={claude.confidence:.2f}"
            ),
            convergence=convergence,
        )

    avg_confidence = (gpt_final.confidence + claude.confidence) / 2

    if gpt_final.action == claude.action:
        action = gpt_final.action
        if action == "hold":
            cascade = _try_cascade(
                candidate_ladder=candidate_ladder,
                capital_deployment=capital_deployment,
                primary_symbol=gpt_final.symbol,
                reject_reason=f"Both agree hold but portfolio underinvested (avg {avg_confidence:.2f})",
                convergence=convergence,
            )
            if cascade:
                return cascade
            return SizingOutcome(
                action="hold",
                symbol=gpt_final.symbol,
                side=None,
                size_multiplier=0.0,
                reason=f"Both final models agree to hold (avg confidence {avg_confidence:.2f})",
                convergence=convergence,
            )
        if avg_confidence > FULL_SIZE_AVG_CONFIDENCE:
            return SizingOutcome(
                action="trade",
                symbol=gpt_final.symbol,
                side=action,
                size_multiplier=SIZE_FULL,
                reason=(
                    f"Both final models agree: {action} at full size "
                    f"(avg confidence {avg_confidence:.2f})"
                ),
                convergence=convergence,
            )
        if avg_confidence >= REDUCED_SIZE_AVG_CONFIDENCE:
            return SizingOutcome(
                action="trade",
                symbol=gpt_final.symbol,
                side=action,
                size_multiplier=SIZE_HALF,
                reason=(
                    f"Both final models agree: {action} at reduced size "
                    f"(avg confidence {avg_confidence:.2f})"
                ),
                convergence=convergence,
            )
        cascade = _try_cascade(
            candidate_ladder=candidate_ladder,
            capital_deployment=capital_deployment,
            primary_symbol=gpt_final.symbol,
            reject_reason=f"Agree on {action} but avg {avg_confidence:.2f} too weak",
            convergence=convergence,
        )
        if cascade:
            return cascade
        return SizingOutcome(
            action="hold",
            symbol=gpt_final.symbol,
            side=None,
            size_multiplier=0.0,
            reason=(
                f"Both final models agree on {action}, but confidence is too "
                f"weak (avg confidence {avg_confidence:.2f})"
            ),
            convergence=convergence,
        )

    if convergence == "gpt_converged":
        action = gpt_final.action
        if action == "hold":
            return SizingOutcome(
                action="hold",
                symbol=gpt_final.symbol,
                side=None,
                size_multiplier=0.0,
                reason=(
                    f"GPT converged to hold "
                    f"(confidence GPT={gpt_final.confidence:.2f}, "
                    f"Claude={claude.confidence:.2f})"
                ),
                convergence=convergence,
            )
        return SizingOutcome(
            action="trade",
            symbol=gpt_final.symbol,
            side=action,
            size_multiplier=SIZE_HALF,
            reason=f"GPT converged to Claude: {action} at 0.5x (was {gpt_initial.action})",
            convergence=convergence,
        )

    deployment_override = _deployment_override_candidate(
        gpt_final=gpt_final,
        claude=claude,
        capital_deployment=capital_deployment,
        deployment_candidates=deployment_candidates,
    )
    if deployment_override is not None:
        symbol, size_multiplier, reason = deployment_override
        return SizingOutcome(
            action="trade",
            symbol=symbol,
            side="buy",
            size_multiplier=size_multiplier,
            reason=reason,
            convergence=convergence,
        )

    cascade = _try_cascade(
        candidate_ladder=candidate_ladder,
        capital_deployment=capital_deployment,
        primary_symbol=gpt_final.symbol,
        reject_reason=f"Disagreed: GPT={gpt_final.action}, Claude={claude.action}",
        convergence=convergence,
    )
    if cascade:
        return cascade
    return SizingOutcome(
        action="hold",
        symbol=gpt_final.symbol,
        side=None,
        size_multiplier=0.0,
        reason=f"Disagreed: GPT={gpt_final.action}, Claude={claude.action} — no trade",
        convergence=convergence,
    )
