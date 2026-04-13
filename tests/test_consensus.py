"""Tests for consensus decision logic."""

import pytest
from trading_agent.consensus import build_consensus, determine_convergence, parse_analysis, DebatePosition, _clamp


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

    def test_both_hold(self):
        d = build_consensus(_pos("hold", confidence=0.8), _pos("hold", confidence=0.8), _pos("hold", confidence=0.8))
        assert d.action == "hold"
        assert d.side is None

    def test_agree_but_low_avg_confidence(self):
        # Both say buy at 0.5 each → avg 0.5 < 0.6 threshold
        # But individual confidence >= 0.4 so not the low-confidence path
        # They agree but avg <= 0.6, falls through to disagreed (neither converged)
        d = build_consensus(_pos("buy", confidence=0.5), _pos("buy", confidence=0.5), _pos("buy", confidence=0.5))
        # avg = 0.5 which is NOT > 0.6, so it won't be "trade" from the agreed path
        assert d.action == "hold"


class TestGPTConverged:
    def test_gpt_changes_to_claude(self):
        # GPT initially says sell, Claude says buy, GPT changes to buy
        d = build_consensus(_pos("sell", confidence=0.7), _pos("buy", confidence=0.7), _pos("buy", confidence=0.7))
        assert d.action == "trade"
        assert d.side == "buy"
        assert d.size_multiplier == 0.5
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
        # 0.65 confidence → adjusted to 0.55. Still > 0.4, both agree, but avg 0.575 < 0.6 → hold
        d = build_consensus(
            _pos("buy", confidence=0.65),
            _pos("buy", confidence=0.5),
            _pos("buy", confidence=0.65),
            confidence_adjustments={"atlas": -0.10, "sage": 0.0},
        )
        # gpt_final.confidence = 0.55, claude.confidence = 0.5
        # avg = 0.525 < 0.6 → falls through agreed path → hold
        assert d.action == "hold"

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
