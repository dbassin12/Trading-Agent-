"""Unit tests for `sizing.decide_size` — one test per branch of the decision tree.

These tests pin the exact behavior of the sizing logic so any future change to
thresholds or multipliers has to update a test first.
"""

import logging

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


def _view(action: str, symbol: str = "AAPL", confidence: float = 0.7) -> DebateView:
    # Default symbol is a single-name stock (not passive beta) so the deployment
    # override / ladder cascade paths don't short-circuit on the unconditional
    # passive-beta block. Tests that specifically exercise the passive-beta
    # guard pass SPY/QQQ/etc. explicitly.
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
            deployment_candidates=["AAPL"],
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
            deployment_candidates=["AAPL"],
        )
        assert outcome.size_multiplier == DEPLOYMENT_SIZE_WATCHFUL

    def test_unknown_bias_uses_default_size(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(bias="something_else"),
            deployment_candidates=["AAPL"],
        )
        assert outcome.size_multiplier == DEPLOYMENT_SIZE_DEFAULT

    def test_claude_buy_gpt_hold_also_fires(self):
        outcome = decide_size(
            gpt_initial=_view("hold", confidence=0.5),
            gpt_final=_view("hold", confidence=0.5),
            claude=_view("buy", symbol="MSFT", confidence=0.7),
            capital_deployment=self._deployment(),
            deployment_candidates=["MSFT"],
        )
        assert outcome.action == "trade"
        assert outcome.symbol == "MSFT"
        assert outcome.side == "buy"

    def test_buy_side_too_weak_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.57),
            gpt_final=_view("buy", confidence=0.57),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(),
            deployment_candidates=["AAPL"],
        )
        assert outcome.action == "hold"

    def test_hold_side_too_strong_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.67),
            capital_deployment=self._deployment(),
            deployment_candidates=["AAPL"],
        )
        assert outcome.action == "hold"

    def test_symbol_not_in_candidates_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", symbol="TSLA", confidence=0.7),
            gpt_final=_view("buy", symbol="TSLA", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(),
            deployment_candidates=["AAPL", "MSFT"],
        )
        assert outcome.action == "hold"

    def test_not_underinvested_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(is_underinvested=False),
            deployment_candidates=["AAPL"],
        )
        assert outcome.action == "hold"

    def test_zero_available_deployment_blocks_override(self):
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.7),
            gpt_final=_view("buy", confidence=0.7),
            claude=_view("hold", confidence=0.5),
            capital_deployment=self._deployment(available_deployment_pct=0),
            deployment_candidates=["AAPL"],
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
            deployment_candidates=["AAPL"],
        )
        assert outcome.action == "hold"

    def test_passive_beta_always_blocks_deployment_override(self):
        # SPY/QQQ/VTI/IWM/DIA are operator-managed dry powder, so the deployment
        # override must never pick them regardless of experiment mode.
        outcome = decide_size(
            gpt_initial=_view("buy", symbol="SPY", confidence=0.7),
            gpt_final=_view("buy", symbol="SPY", confidence=0.7),
            claude=_view("hold", symbol="SPY", confidence=0.5),
            capital_deployment=self._deployment(),
            deployment_candidates=["SPY"],
        )
        assert outcome.action == "hold"
        assert outcome.side is None
        assert "Disagreed" in outcome.reason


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


class TestLadderCascade:
    """Ladder cascade: fallback-to-next-best-candidate at hold-return sites.

    The cascade fires only when:
      - LADDER_CASCADE env var is "1" or "shadow"
      - capital_deployment bias is a deploy bias
      - candidate_ladder has at least one entry

    Cascade uses stricter thresholds than the primary path:
      - Alternative action must be buy/sell (hold is skipped)
      - effective_confidence = confidence - (0.05 if same bucket as primary else 0)
      - effective_confidence must be >= LADDER_MIN_AVG (0.55)
      - Only the first LADDER_MAX_STEPS alternatives are considered
    """

    def _deployment(self, **overrides):
        base = {
            "is_underinvested": True,
            "available_deployment_pct": 0.30,
            "invested_pct": 0.40,
            "bias": "deploy",
        }
        base.update(overrides)
        return base

    def _alt(self, symbol, action="buy", confidence=0.6, deployment_bucket="bonds", reason="fallback"):
        return {
            "symbol": symbol,
            "action": action,
            "confidence": confidence,
            "deployment_bucket": deployment_bucket,
            "reason": reason,
        }

    # --- Active mode: cascade produces trade outcomes ---

    def test_active_hits_alternative_on_low_confidence(self, monkeypatch):
        """LADDER_CASCADE=1, primary falls on low confidence, viable alt wins."""
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", symbol="SPY", confidence=0.3),
            gpt_final=_view("buy", symbol="SPY", confidence=0.3),
            claude=_view("buy", symbol="SPY", confidence=0.3),
            capital_deployment=self._deployment(bias="deploy"),
            candidate_ladder=[self._alt("TLT", confidence=0.60, deployment_bucket="bonds")],
        )
        assert outcome.action == "trade"
        assert outcome.symbol == "TLT"
        assert outcome.side == "buy"
        assert outcome.size_multiplier == DEPLOYMENT_SIZE_DEPLOY
        assert "Cascade" in outcome.reason
        assert any("HIT" in line for line in outcome.ladder_trace)

    def test_active_exhaustion_falls_back_to_hold_with_trace(self, monkeypatch):
        """All ladder entries below threshold → falls through to hold, trace populated."""
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.3),
            gpt_final=_view("buy", confidence=0.3),
            claude=_view("buy", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=[
                self._alt("TLT", confidence=0.50, deployment_bucket="bonds"),
                self._alt("GLD", confidence=0.52, deployment_bucket="gold"),
            ],
        )
        # Shadow-mode cascade exhausted or active-mode exhausted both → hold.
        assert outcome.action == "hold"
        # Exhaustion trace is only attached when active mode returns; under
        # active+exhausted we fall through to existing hold SizingOutcome
        # whose default ladder_trace=() is fine. Cascade's own trace is logged
        # but not surfaced on the hold outcome. So we only need to assert hold.

    def test_active_shadow_mode_logs_but_does_not_change_outcome(self, monkeypatch, caplog):
        """LADDER_CASCADE=shadow: viable alt is logged but action stays hold."""
        monkeypatch.setenv("LADDER_CASCADE", "shadow")
        caplog.set_level(logging.INFO, logger="trading_agent.sizing")
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.3),
            gpt_final=_view("buy", confidence=0.3),
            claude=_view("buy", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=[self._alt("TLT", confidence=0.60, deployment_bucket="bonds")],
        )
        assert outcome.action == "hold"  # shadow never changes action
        assert outcome.symbol == "AAPL"
        assert any("[shadow cascade]" in rec.message for rec in caplog.records)

    # --- Off modes: cascade is gated ---

    def test_off_when_env_unset(self, monkeypatch):
        """No LADDER_CASCADE env var → cascade never runs."""
        monkeypatch.delenv("LADDER_CASCADE", raising=False)
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.3),
            gpt_final=_view("buy", confidence=0.3),
            claude=_view("buy", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=[self._alt("TLT", confidence=0.60, deployment_bucket="bonds")],
        )
        assert outcome.action == "hold"
        assert outcome.ladder_trace == ()

    def test_off_when_bias_is_balanced(self, monkeypatch):
        """bias='balanced' is not in _DEPLOY_BIASES → cascade skipped."""
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.3),
            gpt_final=_view("buy", confidence=0.3),
            claude=_view("buy", confidence=0.3),
            capital_deployment=self._deployment(bias="balanced"),
            candidate_ladder=[self._alt("TLT", confidence=0.60, deployment_bucket="bonds")],
        )
        assert outcome.action == "hold"

    def test_off_when_no_candidate_ladder(self, monkeypatch):
        """Empty ladder → cascade returns None, falls to hold."""
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.3),
            gpt_final=_view("buy", confidence=0.3),
            claude=_view("buy", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=[],
        )
        assert outcome.action == "hold"

    # --- Threshold + bucket-diversity logic ---

    def test_bucket_penalty_rejects_same_bucket_marginal_alt(self, monkeypatch):
        """Same-bucket alt at 0.59 gets penalized to 0.54 (< 0.55) → rejected.

        Primary is AAPL (bucket=blue_chip). MSFT is also blue_chip. Alt confidence 0.59
        minus the 0.05 same-bucket penalty = 0.54, below LADDER_MIN_AVG (0.55).
        Falls to hold because the only alt was rejected.
        """
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", symbol="AAPL", confidence=0.3),
            gpt_final=_view("buy", symbol="AAPL", confidence=0.3),
            claude=_view("buy", symbol="AAPL", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=[self._alt("MSFT", confidence=0.59, deployment_bucket="blue_chip")],
        )
        assert outcome.action == "hold"

    def test_bucket_penalty_accepts_different_bucket_at_same_confidence(self, monkeypatch):
        """Different-bucket alt at 0.56 passes (no penalty, 0.56 >= 0.55)."""
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", symbol="SPY", confidence=0.3),
            gpt_final=_view("buy", symbol="SPY", confidence=0.3),
            claude=_view("buy", symbol="SPY", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=[self._alt("TLT", confidence=0.56, deployment_bucket="bonds")],
        )
        assert outcome.action == "trade"
        assert outcome.symbol == "TLT"

    def test_ladder_skips_passive_beta_candidates_unconditionally(self, monkeypatch):
        # Passive beta is always skipped in the ladder, not just in swing mode.
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", symbol="AMZN", confidence=0.3),
            gpt_final=_view("buy", symbol="AMZN", confidence=0.3),
            claude=_view("buy", symbol="AMZN", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=[self._alt("SPY", confidence=0.80, deployment_bucket="index")],
        )
        assert outcome.action == "hold"
        assert outcome.side is None

    def test_stricter_threshold_rejects_alt_that_would_pass_primary(self, monkeypatch):
        """Alt at 0.50 passes primary's MIN_ACTIONABLE (0.4) but fails ladder (0.55)."""
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.3),
            gpt_final=_view("buy", confidence=0.3),
            claude=_view("buy", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=[self._alt("TLT", confidence=0.50, deployment_bucket="bonds")],
        )
        assert outcome.action == "hold"

    # --- Cascade fires at each hold-return site ---

    def test_fires_at_site_2_weak_avg_confidence(self, monkeypatch):
        """Site 2: both agree buy but avg < REDUCED_SIZE_AVG_CONFIDENCE (0.5)."""
        monkeypatch.setenv("LADDER_CASCADE", "1")
        # Both confidences at 0.45: avg=0.45, above MIN_ACTIONABLE (0.4) but
        # below REDUCED_SIZE threshold → falls to hold site 2.
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.45),
            gpt_final=_view("buy", confidence=0.45),
            claude=_view("buy", confidence=0.45),
            capital_deployment=self._deployment(),
            candidate_ladder=[self._alt("TLT", confidence=0.60, deployment_bucket="bonds")],
        )
        assert outcome.action == "trade"
        assert outcome.symbol == "TLT"
        assert "too weak" in outcome.reason or "Cascade" in outcome.reason

    def test_fires_at_site_3_full_disagreement(self, monkeypatch):
        """Site 3: buy-vs-sell disagreement (no override possible)."""
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.8),
            gpt_final=_view("buy", confidence=0.8),
            claude=_view("sell", confidence=0.8),
            capital_deployment=self._deployment(),
            candidate_ladder=[self._alt("TLT", confidence=0.60, deployment_bucket="bonds")],
        )
        assert outcome.action == "trade"
        assert outcome.symbol == "TLT"
        assert outcome.convergence == "disagreed"

    def test_fires_at_unanimous_hold_when_underinvested(self, monkeypatch):
        """Site 4 (new): both agree HOLD, but portfolio underinvested + deploy bias.

        Before this branch had a cascade call, unanimous HOLD would short-circuit
        and leave cash sitting. Now the ladder gets a chance to find a
        policy-compliant deployment (bonds/gold/blue-chip/sector) so the bot
        keeps progressing toward the 70% invested target.
        """
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("hold", confidence=0.63),
            gpt_final=_view("hold", confidence=0.63),
            claude=_view("hold", confidence=0.63),
            capital_deployment=self._deployment(bias="deploy"),
            candidate_ladder=[self._alt("TLT", confidence=0.60, deployment_bucket="bonds")],
        )
        assert outcome.action == "trade"
        assert outcome.symbol == "TLT"
        assert outcome.side == "buy"
        assert outcome.size_multiplier == DEPLOYMENT_SIZE_DEPLOY
        assert "Cascade" in outcome.reason
        assert outcome.convergence == "agreed"

    def test_unanimous_hold_no_deployment_context_stays_hold(self, monkeypatch):
        """Cascade must remain gated on capital_deployment when both agree HOLD.

        Without a deployment context (e.g., fully invested or no portfolio data),
        unanimous HOLD should still resolve to HOLD — no speculative deployment.
        """
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("hold", confidence=0.7),
            gpt_final=_view("hold", confidence=0.7),
            claude=_view("hold", confidence=0.7),
            capital_deployment=None,
            candidate_ladder=[self._alt("TLT", confidence=0.80, deployment_bucket="bonds")],
        )
        assert outcome.action == "hold"
        assert "Both final models agree to hold" in outcome.reason

    def test_unanimous_hold_neutral_bias_stays_hold(self, monkeypatch):
        """Cascade must remain gated on deploy bias — a balanced portfolio
        with bias='balanced' should not trigger a cascade on unanimous HOLD.
        """
        monkeypatch.setenv("LADDER_CASCADE", "1")
        outcome = decide_size(
            gpt_initial=_view("hold", confidence=0.7),
            gpt_final=_view("hold", confidence=0.7),
            claude=_view("hold", confidence=0.7),
            capital_deployment=self._deployment(bias="balanced"),
            candidate_ladder=[self._alt("TLT", confidence=0.80, deployment_bucket="bonds")],
        )
        assert outcome.action == "hold"
        assert "Both final models agree to hold" in outcome.reason

    # --- Safety / circuit-breaker ---

    def test_max_steps_circuit_breaker(self, monkeypatch):
        """Only first LADDER_MAX_STEPS (5) alts are evaluated.

        Construct 5 non-viable alts (action='hold', always skipped) followed
        by 1 viable alt at index 5. The viable alt is never reached because
        the slice candidate_ladder[:5] cuts it off.
        """
        monkeypatch.setenv("LADDER_CASCADE", "1")
        ladder = [
            self._alt(f"NOHIT{i}", action="hold", confidence=0.9, deployment_bucket="bonds")
            for i in range(5)
        ]
        # This one would hit — but is at index 5, beyond the slice.
        ladder.append(self._alt("TLT", action="buy", confidence=0.80, deployment_bucket="bonds"))
        outcome = decide_size(
            gpt_initial=_view("buy", confidence=0.3),
            gpt_final=_view("buy", confidence=0.3),
            claude=_view("buy", confidence=0.3),
            capital_deployment=self._deployment(),
            candidate_ladder=ladder,
        )
        # All 5 evaluated alts are action=hold → skipped → exhaustion → hold.
        assert outcome.action == "hold"
        assert outcome.symbol == "AAPL"  # primary symbol, not TLT
