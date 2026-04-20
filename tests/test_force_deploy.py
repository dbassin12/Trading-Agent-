"""Unit tests for force_deploy.build_deployment_plan.

The plan builder is the interesting logic; the Alpaca submission path is
glue code tested manually (paper account) before the Monday 2026-04-20 run.

Covers:
  - happy path: 5 diversified candidates, all accepted, cash spread evenly
  - passive-beta filter: SPY/QQQ/etc. never reach the order path
  - already-at-max filter: existing positions at MAX_POSITION_PCT are skipped
  - theme-concentration guard: same-bucket stacking is capped
  - zero-cash edge: returns empty plan with safe defaults
  - stale consensus: refused with a clear error
  - hold/sell actions in ladder: skipped silently
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trading_agent.force_deploy import (
    _extract_ladder,
    _is_consensus_fresh,
    _trail_pct_for,
    build_deployment_plan,
    Candidate,
    run_force_deploy,
)
from trading_agent.policy_constants import (
    MAX_POSITION_PCT,
    THEME_CONCENTRATION_LIMIT_PCT,
    TRAILING_STOP_PCT_DEFAULT,
    TRAILING_STOP_PCT_TIGHT,
    TRAILING_STOP_PCT_WIDE,
)


def _make_consensus(
    primary_symbol: str = "NVDA",
    alternatives: list[dict] | None = None,
    *,
    decided_at: str | None = None,
    primary_action: str = "buy",
) -> dict:
    decided_at = decided_at or datetime.now(timezone.utc).isoformat()
    return {
        "decided_at": decided_at,
        "decision": {
            "symbol": primary_symbol,
            "side": primary_action,
            "action": "trade" if primary_action in ("buy", "sell") else primary_action,
            "gpt_confidence": 0.65,
            "claude_confidence": 0.70,
            "ranked_alternatives": alternatives or [],
        },
    }


# ---------------------------------------------------------------------------
# _is_consensus_fresh
# ---------------------------------------------------------------------------


def test_fresh_consensus_within_24h_accepted():
    now = datetime(2026, 4, 20, 14, 0, tzinfo=timezone.utc)
    decided = (now - timedelta(hours=5)).isoformat()
    assert _is_consensus_fresh({"decided_at": decided}, now=now) is True


def test_stale_consensus_older_than_24h_rejected():
    now = datetime(2026, 4, 20, 14, 0, tzinfo=timezone.utc)
    decided = (now - timedelta(hours=25)).isoformat()
    assert _is_consensus_fresh({"decided_at": decided}, now=now) is False


def test_missing_decided_at_rejected():
    assert _is_consensus_fresh({"decision": {}}) is False


# ---------------------------------------------------------------------------
# _extract_ladder
# ---------------------------------------------------------------------------


def test_ladder_includes_primary_first_then_alternatives_in_order():
    consensus = _make_consensus(
        "NVDA",
        alternatives=[
            {"symbol": "TLT", "action": "buy", "confidence": 0.55, "deployment_bucket": "bonds"},
            {"symbol": "GLD", "action": "buy", "confidence": 0.50, "deployment_bucket": "gold"},
        ],
    )
    ladder = _extract_ladder(consensus)
    assert [c.symbol for c in ladder] == ["NVDA", "TLT", "GLD"]
    assert [c.source for c in ladder] == ["primary", "alt_1", "alt_2"]


def test_ladder_skips_non_buy_actions():
    consensus = _make_consensus(
        "NVDA",
        alternatives=[
            {"symbol": "TLT", "action": "hold", "confidence": 0.55},
            {"symbol": "GLD", "action": "sell", "confidence": 0.50},
            {"symbol": "AAPL", "action": "buy", "confidence": 0.60},
        ],
    )
    ladder = _extract_ladder(consensus)
    # primary (NVDA) + AAPL (buy only)
    assert [c.symbol for c in ladder] == ["NVDA", "AAPL"]


def test_ladder_excludes_primary_when_it_is_not_a_buy():
    consensus = _make_consensus(
        "NVDA",
        primary_action="hold",
        alternatives=[{"symbol": "TLT", "action": "buy", "confidence": 0.55}],
    )
    ladder = _extract_ladder(consensus)
    assert [c.symbol for c in ladder] == ["TLT"]


# ---------------------------------------------------------------------------
# build_deployment_plan — happy path
# ---------------------------------------------------------------------------


def test_diversified_ladder_all_accepted_cash_split_evenly():
    consensus = _make_consensus(
        "NVDA",
        alternatives=[
            {"symbol": "TLT", "action": "buy", "confidence": 0.55, "deployment_bucket": "bonds"},
            {"symbol": "GLD", "action": "buy", "confidence": 0.50, "deployment_bucket": "gold"},
            {"symbol": "AAPL", "action": "buy", "confidence": 0.58, "deployment_bucket": "blue_chip"},
        ],
    )
    plan = build_deployment_plan(
        consensus,
        account={"equity": 100_000, "cash": 80_000},
        positions=[],
    )
    assert len(plan.candidates) == 4
    assert plan.skipped == []
    # 80k cash × 95% deploy target = 76k / 4 = 19k, capped by max_per_position = 15k.
    assert plan.per_position_notional == 100_000 * MAX_POSITION_PCT  # $15k
    assert plan.cash_buffer == 4_000
    assert plan.cash_to_deploy == 76_000


# ---------------------------------------------------------------------------
# Passive-beta filter
# ---------------------------------------------------------------------------


def test_passive_beta_symbols_are_always_filtered():
    consensus = _make_consensus(
        "SPY",  # primary is forbidden
        alternatives=[
            {"symbol": "QQQ", "action": "buy", "confidence": 0.6},
            {"symbol": "VTI", "action": "buy", "confidence": 0.55},
            {"symbol": "NVDA", "action": "buy", "confidence": 0.5},
        ],
    )
    plan = build_deployment_plan(
        consensus,
        account={"equity": 100_000, "cash": 80_000},
        positions=[],
    )
    accepted_symbols = [c.symbol for c in plan.candidates]
    assert "SPY" not in accepted_symbols
    assert "QQQ" not in accepted_symbols
    assert "VTI" not in accepted_symbols
    assert "NVDA" in accepted_symbols
    passive_skipped = {s["symbol"] for s in plan.skipped if s["reason"] == "passive_beta_forbidden"}
    assert passive_skipped == {"SPY", "QQQ", "VTI"}


# ---------------------------------------------------------------------------
# Already-at-max filter
# ---------------------------------------------------------------------------


def test_already_at_max_position_is_skipped():
    consensus = _make_consensus(
        "NVDA",
        alternatives=[{"symbol": "TLT", "action": "buy", "confidence": 0.55}],
    )
    # NVDA already at 15% of equity (exactly the cap)
    positions = [{"symbol": "NVDA", "qty": 100, "market_value": 15_000}]
    plan = build_deployment_plan(
        consensus,
        account={"equity": 100_000, "cash": 80_000},
        positions=positions,
    )
    accepted_symbols = [c.symbol for c in plan.candidates]
    assert "NVDA" not in accepted_symbols
    assert "TLT" in accepted_symbols
    assert any(s["symbol"] == "NVDA" and s["reason"] == "already_at_max_position" for s in plan.skipped)


# ---------------------------------------------------------------------------
# Theme-concentration guard
# ---------------------------------------------------------------------------


def test_theme_concentration_guard_stops_same_bucket_stacking():
    # PG, COST, UNH, JNJ are all "defensive" theme. 4 of 5 ≈ 80% > 60% cap.
    consensus = _make_consensus(
        "PG",
        alternatives=[
            {"symbol": "COST", "action": "buy", "confidence": 0.60},
            {"symbol": "UNH", "action": "buy", "confidence": 0.58},
            {"symbol": "JNJ", "action": "buy", "confidence": 0.55},
            {"symbol": "AAPL", "action": "buy", "confidence": 0.50},
        ],
    )
    plan = build_deployment_plan(
        consensus,
        account={"equity": 100_000, "cash": 80_000},
        positions=[],
    )
    accepted_symbols = [c.symbol for c in plan.candidates]
    # At most 3 defensive can fit under the 60% cap
    defensive_accepted = [s for s in accepted_symbols if s in ("PG", "COST", "UNH", "JNJ")]
    assert len(defensive_accepted) <= 3
    assert "AAPL" in accepted_symbols
    breaches = [s for s in plan.skipped if s["reason"] == "theme_concentration_breach"]
    assert breaches, "JNJ or similar should hit the theme cap"
    assert breaches[0]["projected_bucket_pct"] > THEME_CONCENTRATION_LIMIT_PCT


# ---------------------------------------------------------------------------
# Edge: no cash
# ---------------------------------------------------------------------------


def test_no_cash_returns_empty_plan_safely():
    consensus = _make_consensus("NVDA", alternatives=[])
    plan = build_deployment_plan(
        consensus,
        account={"equity": 100_000, "cash": 0},
        positions=[],
    )
    assert plan.candidates == []
    assert plan.cash_to_deploy == 0.0
    assert any(s["reason"] == "no_cash_to_deploy" for s in plan.skipped)


def test_zero_equity_raises():
    consensus = _make_consensus("NVDA")
    with pytest.raises(ValueError, match="equity must be positive"):
        build_deployment_plan(
            consensus,
            account={"equity": 0, "cash": 10_000},
            positions=[],
        )


# ---------------------------------------------------------------------------
# Edge: hold primary with only alt buys
# ---------------------------------------------------------------------------


def test_ladder_with_hold_primary_uses_alternatives():
    consensus = _make_consensus(
        "NVDA",
        primary_action="hold",
        alternatives=[
            {"symbol": "TLT", "action": "buy", "confidence": 0.55, "deployment_bucket": "bonds"},
            {"symbol": "GLD", "action": "buy", "confidence": 0.50, "deployment_bucket": "gold"},
        ],
    )
    plan = build_deployment_plan(
        consensus,
        account={"equity": 100_000, "cash": 80_000},
        positions=[],
    )
    assert [c.symbol for c in plan.candidates] == ["TLT", "GLD"]


# ---------------------------------------------------------------------------
# Trailing-stop width selection by bucket + conviction
# ---------------------------------------------------------------------------


def test_trail_pct_wide_for_bonds_bucket():
    cand = Candidate(
        symbol="TLT",
        action="buy",
        confidence=0.55,
        deployment_bucket="bonds",
        reason="",
        source="primary",
    )
    assert _trail_pct_for(cand) == TRAILING_STOP_PCT_WIDE


def test_trail_pct_tight_for_high_conviction_single_name():
    cand = Candidate(
        symbol="NVDA",
        action="buy",
        confidence=0.80,
        deployment_bucket="semis",
        reason="",
        source="primary",
    )
    assert _trail_pct_for(cand) == TRAILING_STOP_PCT_TIGHT


def test_trail_pct_default_for_moderate_conviction_equity():
    cand = Candidate(
        symbol="AAPL",
        action="buy",
        confidence=0.55,
        deployment_bucket="blue_chip",
        reason="",
        source="primary",
    )
    assert _trail_pct_for(cand) == TRAILING_STOP_PCT_DEFAULT


# ---------------------------------------------------------------------------
# Experiment kill switch honors
# ---------------------------------------------------------------------------


def test_force_deploy_refuses_when_experiment_kill_switch_active(monkeypatch, tmp_path: Path):
    """If monthly_synthesis activated the termination gate, force_deploy must
    not push more cash in until the operator manually clears it.
    """
    ks_path = tmp_path / "experiment_kill_switch.json"
    ks_path.write_text(json.dumps({"active": True, "reason": "SPY beat failed"}))
    monkeypatch.setattr(
        "trading_agent.monthly_synthesis._EXPERIMENT_KILL_SWITCH_PATH",
        ks_path,
    )

    with pytest.raises(RuntimeError, match="Experiment kill switch is active"):
        run_force_deploy(consensus_path=tmp_path / "nonexistent.json")
