"""Unit tests for `sizing.decide_size` — one test per branch of the decision tree.

These tests pin the exact behavior of the sizing logic so any future change to
thresholds or multipliers has to update a test first.
"""

import pytest

from trading_agent.sizing import (
    DEPLOYMENT_SIZE_DEFAULT,
    DEPLOYMENT_SIZE_DEPLOY,
    DEPLOYMENT_SIZE_WATCHFUL,
    DebateView,
    SIZE_FULL,
    SIZE_HALF,
    decide_size,
    determine_convergence,
)


def _view(action: str, symbol: str = "SPY", confidence: float = 0.7) -> DebateView:
    return DebateView(action=action, symbol=symbol, confidence=confidence)


class TestKillSwitch:
    def test_kill_switch_blocks_everything(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.9),
            gpt_final=_view("buy", confidence=0.9),
            claude=_view("buy", confidence=0.9),
            kill_switch_active=True,
        )
        assert outcome.action == "blocked"
        assert outcome.size_multiplier == 0.0
        assert outcome.side is None
        assert outcome.convergence == "n/a"


class TestLowConfidence:
    def test_low_gpt_confidence_forces_hold(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.35),
            gpt_final=_view("buy", confidence=0.35),
            claude=_view("buy", confidence=0.9),
        )
        assert outcome.action == "hold"
        assert outcome.size_multiplier == 0.0
        assert "Low confidence" in outcome.reason

    def test_low_claude_confidence_forces_hold(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.9),
            gpt_final=_view("buy", confidence=0.9),
            claude=_view("buy", confidence=0.3),
        )
        assert outcome.action == "hold"
        assert "Low confidence" in outcome.reason

    def test_boundary_0_4_is_actionable(self):
        # Strictly < 0.4 is low; 0.4 itself is actionable (covered elsewhere).
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.39),
            gpt_final=_view("buy", confidence=0.39),
            claude=_view("buy", confidence=0.99),
        )
        assert outcome.action == "hold"


class TestBothAgree:
    def test_both_agree_hold(self):
        outcome = decide_size(
            gpt_initial=_view("hold", confidence=0.7),
            gpt_final=_view("hold", confidence=0.7),
            claude=_view("hold", confidence=0.7),
        )
        assert outcome.action == "hold"
        assert outcome.size_multiplier == 0.0
        assert outcome.convergence == "agreed"

    def test_both_agree_buy_full_size(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("buy", confidence=0.7),
        )
        assert outcome.action == "trade"
        assert outcome.side == "buy"
        assert outcome.size_multiplier == SIZE_FULL
        assert outcome.convergence == "agreed"

    def test_both_agree_sell_full_size(self):
        outcome = decide_size(
            gpt_initial=_view("sell", confidence=0.8),
            gpt_final=_view("sell", confidence=0.8),
            claude=_view("sell", confidence=0.8),
        )
        assert outcome.action == "trade"
        assert outcome.side == "sell"
        assert outcome.size_multiplier == SIZE_FULL

    def test_both_agree_reduced_size_at_exact_0_5(self):
        # avg = 0.5 → reduced-size boundary.
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.5),
            gpt_final=_view("buy", confidence=0.5),
            claude=_view("buy", confidence=0.5),
        )
        assert outcome.action == "trade"
        assert outcome.size_multiplier == SIZE_HALF

    def test_both_agree_weak_avg_is_hold(self):
        # avg = 0.45, above low-confidence floor but below reduced-size avg.
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.45),
            gpt_final=_view("buy", confidence=0.45),
            claude=_view("buy", confidence=0.45),
        )
        assert outcome.action == "hold"
        assert outcome.size_multiplier == 0.0
        assert "too weak" in outcome.reason

    def test_both_agree_just_over_full_size_threshold(self):
        # avg = 0.61 → strictly > 0.6 → full size.
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.62),
            gpt_final=_view("buy", confidence=0.62),
            claude=_view("buy", confidence=0.6),
        )
        assert outcome.action == "trade"
        assert outcome.size_multiplier == SIZE_FULL

    def test_both_agree_at_exactly_0_6_is_reduced(self):
        # avg = 0.6 is NOT strictly greater than 0.6 → reduced size.
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.6),
            gpt_final=_view("buy", confidence=0.6),
            claude=_view("buy", confidence=0.6),
        )
        assert outcome.action == "trade"
        assert outcome.size_multiplier == SIZE_HALF


class TestGptConverged:
    """When GPT moves to Claude's side during debate, the final positions agree —
    so the "both agree" branch handles the trade sizing with normal confidence
    tiering. The convergence label is preserved on the outcome for auditability.
    """

    def test_gpt_converged_to_buy_uses_both_agree_sizing(self):
        outcome = decide_size(
            gpt_initial=_view("hold", confidence=0.5),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("buy", confidence=0.7),
        )
        assert outcome.action == "trade"
        assert outcome.side == "buy"
        # avg 0.7 > 0.6 → full size via the both-agree branch.
        assert outcome.size_multiplier == SIZE_FULL
        assert outcome.convergence == "gpt_converged"

    def test_gpt_converged_to_hold_is_hold(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.5),
            gpt_final=_view("hold", confidence=0.5),
            claude=_view("hold", confidence=0.5),
        )
        assert outcome.action == "hold"
        assert outcome.convergence == "gpt_converged"


class TestDeploymentOverride:
    def _deployment(self, **overrides):
        base = {
            "is_underinvested": True,
            "available_deployment_pct": 0.30,
            "invested_pct": 0.40,
            "bias": "deploy",
        }
        base.update(overrides)
        return base

    def test_deploy_bias_uses_deploy_size(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(bias="deploy"),
            deployment_candidates=["SPY"],
        )
        assert outcome.action == "trade"
        assert outcome.side == "buy"
        assert outcome.size_multiplier == DEPLOYMENT_SIZE_DEPLOY
        assert "Deployment override" in outcome.reason

    def test_watchful_deploy_bias_uses_watchful_size(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(bias="watchful_deploy"),
            deployment_candidates=["SPY"],
        )
        assert outcome.size_multiplier == DEPLOYMENT_SIZE_WATCHFUL

    def test_unknown_bias_uses_default_size(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(bias="something_else"),
            deployment_candidates=["SPY"],
        )
        assert outcome.size_multiplier == DEPLOYMENT_SIZE_DEFAULT

    def test_claude_buy_gpt_hold_also_fires(self):
        outcome = decide_size(
            gpt_initial=_view("hold", confidence=0.5),
            gpt_final=_view("hold", confidence=0.5),
            claude=_view("buy", symbol="QQQ", confidence=0.7),
            capital_deployment=self._deployment(),
            deployment_candidates=["QQQ"],
        )
        assert outcome.action == "trade"
        assert outcome.symbol == "QQQ"
        assert outcome.side == "buy"

    def test_buy_side_too_weak_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.57),
            gpt_final=_view("buy", confidence=0.57),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(),
            deployment_candidates=["SPY"],
        )
        assert outcome.action == "hold"

    def test_hold_side_too_strong_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.67),
            capital_deployment=self._deployment(),
            deployment_candidates=["SPY"],
        )
        assert outcome.action == "hold"

    def test_symbol_not_in_candidates_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", symbol="TSLA", confidence=0.7),
            gpt_final=_view("buy", symbol="TSLA", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(),
            deployment_candidates=["SPY", "QQQ"],
        )
        assert outcome.action == "hold"

    def test_not_underinvested_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(is_underinvested=False),
            deployment_candidates=["SPY"],
        )
        assert outcome.action == "hold"

    def test_zero_available_deployment_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(available_deployment_pct=0),
            deployment_candidates=["SPY"],
        )
        assert outcome.action == "hold"

    def test_no_deployment_context_is_plain_disagree(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
        )
        assert outcome.action == "hold"
        assert "Disagreed" in outcome.reason

    def test_sell_vs_hold_does_not_fire_override(self):
        # Override is explicitly buy-vs-hold only; sell-vs-hold must stay a disagreement.
        outcome = decide_size(
            gpt_initial=_view("sell", confidence=0.7),
            gpt_final=_view("sell", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(),
            deployment_candidates=["SPY"],
        )
        assert outcome.action == "hold"


class TestDisagreement:
    def test_buy_vs_sell_is_hold(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.8),
            gpt_final=_view("buy", confidence=0.8),
            claude=_view("sell", confidence=0.8),
        )
        assert outcome.action == "hold"
        assert outcome.convergence == "disagreed"
        assert "Disagreed" in outcome.reason


class TestDetermineConvergence:
    def test_initial_agreement_is_agreed(self):
        gi = _view("buy")
        gf = _view("buy")
        c = _view("buy")
        assert determine_convergence(gi, gf, c) == "agreed"

    def test_gpt_moved_to_claude_is_gpt_converged(self):
        gi = _view("hold")
        gf = _view("buy")
        c = _view("buy")
        assert determine_convergence(gi, gf, c) == "gpt_converged"

    def test_no_agreement_is_disagreed(self):
        gi = _view("buy")
        gf = _view("buy")
        c = _view("sell")
        assert determine_convergence(gi, gf, c) == "disagreed"
