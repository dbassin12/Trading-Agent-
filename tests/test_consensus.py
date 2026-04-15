"""Tests for consensus decision logic."""

from datetime import datetime, timedelta, timezone

import pytest
from trading_agent.consensus import (
    _clamp,
    build_consensus,
    build_signal_artifact,
    build_signal_metadata,
    determine_convergence,
    normalize_signal_mode,
    parse_analysis,
    signal_expiry_for_mode,
)


def _pos(action="buy", symbol="SPY", confidence=0.7, model="test"):
    return {"action": action, "symbol": symbol, "confidence": confidence, "reasoning": "test"}


class TestBothAgree:
    def test_both_buy_high_confidence(self):
        d = build_consensus(_pos("buy", confidence=0.8), _pos("buy", confidence=0.7), _pos("buy", confidence=0.8))
        assert d.action == "trade"
        assert d.side == "buy"
        assert d.size_multiplier == 1.0
        assert d.convergence == "agreed"

    def test_both_sell_high_confidence(self):
        d = build_consensus(_pos("sell", confidence=0.8), _pos("sell", confidence=0.7), _pos("sell", confidence=0.8))
        assert d.action == "trade"
        assert d.side == "sell"
        assert d.size_multiplier == 1.0

    def test_both_buy_medium_confidence_trades_reduced_size(self):
        d = build_consensus(_pos("buy", confidence=0.58), _pos("buy", confidence=0.55), _pos("buy", confidence=0.58))
        assert d.action == "trade"
        assert d.side == "buy"
        assert d.size_multiplier == 0.5
        assert d.convergence == "agreed"

    def test_both_sell_medium_confidence_trades_reduced_size(self):
        d = build_consensus(_pos("sell", confidence=0.56), _pos("sell", confidence=0.54), _pos("sell", confidence=0.56))
        assert d.action == "trade"
        assert d.side == "sell"
        assert d.size_multiplier == 0.5
        assert d.convergence == "agreed"

    def test_both_hold(self):
        d = build_consensus(_pos("hold", confidence=0.8), _pos("hold", confidence=0.8), _pos("hold", confidence=0.8))
        assert d.action == "hold"
        assert d.side is None

    def test_agree_but_weak_avg_confidence_holds(self):
        d = build_consensus(_pos("buy", confidence=0.45), _pos("buy", confidence=0.45), _pos("buy", confidence=0.45))
        assert d.action == "hold"
        assert d.side is None
        assert "confidence is too weak" in d.reason


class TestGPTConverged:
    def test_gpt_changes_to_claude(self):
        # GPT initially says sell, Claude says buy, GPT changes to buy.
        # Final buy agreement is now sized by confidence tier rather than falling back to convergence-only sizing.
        d = build_consensus(_pos("sell", confidence=0.7), _pos("buy", confidence=0.7), _pos("buy", confidence=0.7))
        assert d.action == "trade"
        assert d.side == "buy"
        assert d.size_multiplier == 1.0
        assert d.convergence == "gpt_converged"

    def test_gpt_converges_to_hold(self):
        d = build_consensus(_pos("buy", confidence=0.7), _pos("hold", confidence=0.7), _pos("hold", confidence=0.7))
        assert d.action == "hold"
        assert d.convergence == "gpt_converged"


class TestDisagreed:
    def test_disagreed(self):
        # GPT says buy, Claude says sell, GPT holds firm
        d = build_consensus(_pos("buy", confidence=0.7), _pos("sell", confidence=0.7), _pos("buy", confidence=0.7))
        assert d.action == "hold"
        assert d.convergence == "disagreed"
        assert "Disagreed" in d.reason

    def test_underinvested_deployment_override_allows_small_buy_when_one_model_holds(self):
        d = build_consensus(
            _pos("buy", symbol="TLT", confidence=0.63),
            _pos("hold", symbol="TLT", confidence=0.55),
            _pos("buy", symbol="TLT", confidence=0.63),
            capital_deployment={
                "is_underinvested": True,
                "available_deployment_pct": 0.4,
                "invested_pct": 0.1,
                "bias": "deploy",
            },
            deployment_candidates=["TLT", "GLD", "SPY"],
        )
        assert d.action == "trade"
        assert d.side == "buy"
        assert d.symbol == "TLT"
        assert d.size_multiplier == pytest.approx(0.25)
        assert "Deployment override" in d.reason


class TestLowConfidence:
    def test_gpt_low(self):
        d = build_consensus(_pos("buy", confidence=0.3), _pos("buy", confidence=0.8), _pos("buy", confidence=0.3))
        assert d.action == "hold"
        assert "Low confidence" in d.reason

    def test_claude_low(self):
        d = build_consensus(_pos("buy", confidence=0.8), _pos("buy", confidence=0.3), _pos("buy", confidence=0.8))
        assert d.action == "hold"

    def test_both_low(self):
        d = build_consensus(_pos("buy", confidence=0.2), _pos("sell", confidence=0.1), _pos("buy", confidence=0.2))
        assert d.action == "hold"


class TestKillSwitch:
    def test_kill_switch_blocks_trade(self):
        d = build_consensus(
            _pos("buy", confidence=0.9),
            _pos("buy", confidence=0.9),
            _pos("buy", confidence=0.9),
            kill_switch_active=True,
        )
        assert d.action == "blocked"
        assert d.size_multiplier == 0.0
        assert "Kill switch" in d.reason

    def test_kill_switch_overrides_everything(self):
        d = build_consensus(
            _pos("sell", confidence=1.0),
            _pos("sell", confidence=1.0),
            _pos("sell", confidence=1.0),
            kill_switch_active=True,
        )
        assert d.action == "blocked"


class TestConvergence:
    def test_agreed(self):
        gpt_init = parse_analysis(_pos("buy"), "gpt")
        gpt_reb = parse_analysis(_pos("buy"), "gpt")
        claude = parse_analysis(_pos("buy"), "claude")
        assert determine_convergence(gpt_init, gpt_reb, claude) == "agreed"

    def test_gpt_converged(self):
        gpt_init = parse_analysis(_pos("sell"), "gpt")
        gpt_reb = parse_analysis(_pos("buy"), "gpt")
        claude = parse_analysis(_pos("buy"), "claude")
        assert determine_convergence(gpt_init, gpt_reb, claude) == "gpt_converged"

    def test_disagreed(self):
        gpt_init = parse_analysis(_pos("buy"), "gpt")
        gpt_reb = parse_analysis(_pos("buy"), "gpt")
        claude = parse_analysis(_pos("sell"), "claude")
        assert determine_convergence(gpt_init, gpt_reb, claude) == "disagreed"


class TestConfidenceAdjustments:
    def test_atlas_adjusted_down(self):
        # 0.65 confidence → adjusted to 0.55. Both final models still agree and avg 0.525 → reduced-size trade.
        d = build_consensus(
            _pos("buy", confidence=0.65),
            _pos("buy", confidence=0.5),
            _pos("buy", confidence=0.65),
            confidence_adjustments={"atlas": -0.10, "sage": 0.0},
        )
        assert d.action == "trade"
        assert d.size_multiplier == 0.5

    def test_sage_adjusted_up(self):
        # Sage bumped from 0.55 to 0.65. Both agree buy, avg = (0.8+0.65)/2 = 0.725 > 0.6 → trade
        d = build_consensus(
            _pos("buy", confidence=0.8),
            _pos("buy", confidence=0.55),
            _pos("buy", confidence=0.8),
            confidence_adjustments={"atlas": 0.0, "sage": 0.10},
        )
        assert d.action == "trade"

    def test_clamp_prevents_negative(self):
        assert _clamp(-0.5) == 0.0

    def test_clamp_prevents_over_one(self):
        assert _clamp(1.5) == 1.0

    def test_adjustment_shifts_below_threshold(self):
        # Atlas at 0.45, adjusted by -0.10 → 0.35 < 0.4 → hold (low confidence)
        d = build_consensus(
            _pos("buy", confidence=0.45),
            _pos("buy", confidence=0.8),
            _pos("buy", confidence=0.45),
            confidence_adjustments={"atlas": -0.10},
        )
        assert d.action == "hold"
        assert "Low confidence" in d.reason

    def test_no_adjustments_is_noop(self):
        d1 = build_consensus(_pos("buy", confidence=0.8), _pos("buy", confidence=0.7), _pos("buy", confidence=0.8))
        d2 = build_consensus(
            _pos("buy", confidence=0.8), _pos("buy", confidence=0.7), _pos("buy", confidence=0.8),
            confidence_adjustments={"atlas": 0.0, "sage": 0.0},
        )
        assert d1.action == d2.action
        assert d1.gpt_confidence == d2.gpt_confidence


class TestSignalMetadata:
    def test_normalize_signal_mode_accepts_aliases(self):
        assert normalize_signal_mode("morning") == "premarket"
        assert normalize_signal_mode("end-of-day") == "eod"

    def test_signal_expiry_matches_window(self):
        decided_at = datetime(2026, 4, 13, 15, 55, tzinfo=timezone.utc)
        assert signal_expiry_for_mode(decided_at, "premarket") == decided_at + timedelta(minutes=50)
        assert signal_expiry_for_mode(decided_at, "midday") == decided_at + timedelta(minutes=10)
        assert signal_expiry_for_mode(decided_at, "preclose") == decided_at + timedelta(minutes=10)
        assert signal_expiry_for_mode(decided_at, "eod") == decided_at + timedelta(minutes=3)

    def test_build_signal_metadata_includes_execution_lock_fields(self):
        decided_at = datetime(2026, 4, 13, 8, 45, tzinfo=timezone.utc)
        decision = build_consensus(
            _pos("buy", symbol="TSLA", confidence=0.8),
            _pos("buy", symbol="TSLA", confidence=0.7),
            _pos("buy", symbol="TSLA", confidence=0.8),
        )

        metadata = build_signal_metadata(mode="premarket", decided_at=decided_at, decision=decision)

        assert metadata["signal_id"].startswith("premarket-20260413T084500-TSLA-BUY-")
        assert metadata["mode"] == "premarket"
        assert metadata["decided_at"] == decided_at.isoformat()
        assert metadata["expires_at"] == (decided_at + timedelta(minutes=50)).isoformat()
        assert metadata["executed_at"] is None
        assert metadata["executed_order_id"] is None

    def test_build_signal_artifact_outputs_canonical_contract_fields(self):
        decided_at = datetime(2026, 4, 13, 8, 45, tzinfo=timezone.utc)
        decision = build_consensus(
            _pos("buy", symbol="TSLA", confidence=0.8),
            _pos("buy", symbol="TSLA", confidence=0.7),
            _pos("buy", symbol="TSLA", confidence=0.8),
        )
        metadata = build_signal_metadata(mode="premarket", decided_at=decided_at, decision=decision)

        artifact = build_signal_artifact(
            decision=decision,
            signal_metadata=metadata,
            environment="paper",
            portfolio_context={"cash_percent": 55.0},
            reasoning_refs=["data/signals/gpt_analysis.json", "data/signals/claude_analysis.json"],
        )

        assert artifact["signal_id"] == metadata["signal_id"]
        assert artifact["generated_at"] == decided_at.isoformat()
        assert artifact["decision_window"] == "premarket"
        assert artifact["environment"] == "paper"
        assert artifact["symbol"] == "TSLA"
        assert artifact["action"] == "buy"
        assert artifact["approved_for_execution"] is True
        assert artifact["execution_status"] == "pending"
        assert artifact["position_sizing"]["size_multiplier"] == 1.0
        assert artifact["duplicate_guard_hash"]

    def test_build_signal_artifact_uses_passed_valuation_summary_when_available(self):
        decided_at = datetime(2026, 4, 13, 8, 45, tzinfo=timezone.utc)
        decision = build_consensus(
            _pos("buy", symbol="META", confidence=0.8),
            _pos("buy", symbol="META", confidence=0.7),
            _pos("buy", symbol="META", confidence=0.8),
        )
        metadata = build_signal_metadata(mode="premarket", decided_at=decided_at, decision=decision)

        artifact = build_signal_artifact(
            decision=decision,
            signal_metadata=metadata,
            environment="paper",
            valuation_summary="wFV $780 | IRR 12.0% | tPE 27.0 | view rerating_candidate",
        )

        assert artifact["valuation_summary"] == "wFV $780 | IRR 12.0% | tPE 27.0 | view rerating_candidate"
