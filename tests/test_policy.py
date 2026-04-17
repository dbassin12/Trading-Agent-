from pathlib import Path

from trading_agent.policy import (
    CapitalDeploymentPolicy,
    StrategyPolicy,
    build_policy_context,
    load_latest_market_regime,
)


def test_strategy_policy_allows_stock_buy_by_default_even_when_regime_unknown():
    policy = StrategyPolicy(positions=[], market_regime={"label": "unknown", "status": "fallback"})

    decision = policy.allow_stock_buy("AAPL")

    assert decision.allowed is True
    assert decision.permission == "stock_buy"
    assert decision.reason == "stock buys are enabled by the default conservative policy"


def test_strategy_policy_blocks_stock_buy_when_theme_bucket_is_already_over_cap():
    policy = StrategyPolicy(
        positions=[
            {"symbol": "NVDA", "qty": 10.0, "market_value": 650.0},
            {"symbol": "MSFT", "qty": 1.0, "market_value": 350.0},
        ],
        market_regime={"label": "risk_on", "status": "ok"},
    )

    decision = policy.allow_stock_buy("AMD")

    assert decision.allowed is False
    assert decision.permission == "stock_buy"
    assert "theme concentration guard" in decision.reason
    assert decision.details["theme_bucket"] == "semis"
    assert decision.details["theme_bucket_pct_of_invested"] == 0.65
    assert decision.details["max_theme_bucket_pct_of_invested"] == 0.60


def test_strategy_policy_blocks_naked_short_sell_when_no_long_position_exists():
    policy = StrategyPolicy(positions=[{"symbol": "SPY", "qty": 2.0}], market_regime=None)

    decision = policy.allow_stock_sell("MSFT")

    assert decision.allowed is False
    assert decision.permission == "naked_short_stock"
    assert decision.reason == "no existing long shares are available to sell; naked short stock is disabled by policy"


def test_strategy_policy_allows_sell_to_close_existing_long_position():
    policy = StrategyPolicy(positions=[{"symbol": "MSFT", "qty": 4.0}], market_regime=None)

    decision = policy.allow_stock_sell("MSFT")

    assert decision.allowed is True
    assert decision.permission == "stock_sell"
    assert decision.reason == "existing long shares are available to sell"
    assert decision.details["long_shares"] == 4.0


def test_strategy_policy_blocks_covered_calls_when_regime_is_unknown():
    policy = StrategyPolicy(
        positions=[{"symbol": "AAPL", "qty": 100.0}],
        market_regime={"label": "unknown", "status": "fallback"},
    )

    decision = policy.allow_covered_call("AAPL")

    assert decision.allowed is False
    assert decision.permission == "covered_call"
    assert decision.reason == "market regime is unavailable or unknown; covered calls stay disabled by default"


def test_strategy_policy_allows_covered_calls_for_eligible_long_in_supported_regime():
    policy = StrategyPolicy(
        positions=[{"symbol": "AAPL", "qty": 250.0}],
        market_regime={"label": "chop", "status": "ok"},
    )

    decision = policy.allow_covered_call("AAPL")

    assert decision.allowed is True
    assert decision.permission == "covered_call"
    assert decision.reason == "eligible covered-call inventory exists and market regime did not veto the trade"
    assert decision.details["eligible_contracts"] == 2
    assert decision.details["regime_label"] == "chop"


def test_strategy_policy_blocks_uncovered_options_by_default():
    policy = StrategyPolicy(positions=[{"symbol": "AAPL", "qty": 250.0}], market_regime={"label": "risk_on"})

    decision = policy.allow_uncovered_option("AAPL")

    assert decision.allowed is False
    assert decision.permission == "uncovered_option"
    assert decision.reason == "uncovered options are disabled by the default conservative policy"



def test_strategy_policy_allows_defined_risk_long_calls_only():
    policy = StrategyPolicy(positions=[{"symbol": "AAPL", "qty": 250.0}], market_regime={"label": "risk_on"})

    allowed = policy.allow_defined_risk_option_buy(
        "NVDA",
        {"asset_class": "option", "structure": "long_call", "defined_risk": True, "time_horizon": "multi_day_swing", "same_day_timing": False},
    )
    blocked = policy.allow_defined_risk_option_buy(
        "NVDA",
        {"asset_class": "option", "structure": "call_debit_spread", "defined_risk": True},
    )
    blocked_same_day = policy.allow_defined_risk_option_buy(
        "NVDA",
        {"asset_class": "option", "structure": "long_call", "defined_risk": True, "time_horizon": "same_day", "same_day_timing": True},
    )

    assert allowed.allowed is True
    assert allowed.permission == "defined_risk_option_buy"
    assert allowed.details["time_horizon"] == "multi_day_swing"
    assert blocked.allowed is False
    assert "only single-leg long calls" in blocked.reason
    assert blocked_same_day.allowed is False
    assert "same-day timing trades are blocked" in blocked_same_day.reason



def test_load_latest_market_regime_reads_latest_snapshot(tmp_path: Path):
    market_dir = tmp_path / "data" / "market"
    market_dir.mkdir(parents=True)
    (market_dir / "2026-04-12.json").write_text('{"market_regime": {"label": "risk_on", "status": "ok"}}')
    (market_dir / "2026-04-13.json").write_text('{"market_regime": {"label": "risk_off", "status": "ok"}}')

    regime = load_latest_market_regime(project_root=tmp_path)

    assert regime == {"label": "risk_off", "status": "ok"}


def test_build_policy_context_packages_positions_and_latest_regime(tmp_path: Path):
    market_dir = tmp_path / "data" / "market"
    market_dir.mkdir(parents=True)
    (market_dir / "2026-04-13.json").write_text('{"market_regime": {"label": "trend", "status": "ok"}}')

    context = build_policy_context(
        positions=[{"symbol": "MSFT", "qty": 4.0}],
        project_root=tmp_path,
    )

    assert context.positions == [{"symbol": "MSFT", "qty": 4.0}]
    assert context.market_regime == {"label": "trend", "status": "ok"}


def test_capital_deployment_policy_flags_underinvestment_relative_to_target_floor():
    policy = CapitalDeploymentPolicy(market_regime={"label": "trend", "status": "ok"})

    assessment = policy.evaluate(
        account={"equity": 1000.0, "cash": 780.0, "portfolio_value": 1000.0},
        positions=[{"symbol": "SPY", "qty": 1.0, "market_value": 220.0}],
    )

    assert assessment.cash_pct == 0.78
    assert assessment.invested_pct == 0.22
    assert assessment.target_invested_floor_pct == 0.75
    assert assessment.min_cash_reserve_pct == 0.20
    assert assessment.is_underinvested is True
    assert assessment.deployment_gap_pct == 0.53
    assert assessment.available_deployment_pct == 0.58
    assert assessment.bias == "deploy"


def test_capital_deployment_policy_uses_more_constructive_floor_in_risk_on_regime():
    policy = CapitalDeploymentPolicy(market_regime={"label": "risk_on", "status": "ok"})

    assessment = policy.evaluate(
        account={"equity": 1000.0, "cash": 760.0, "portfolio_value": 1000.0},
        positions=[{"symbol": "SPY", "qty": 1.0, "market_value": 240.0}],
    )

    assert assessment.target_invested_floor_pct == 0.80
    assert assessment.min_cash_reserve_pct == 0.20
    assert assessment.deployment_gap_pct == 0.56
    assert assessment.available_deployment_pct == 0.56


def test_capital_deployment_policy_respects_more_defensive_floor_in_risk_off_regime():
    policy = CapitalDeploymentPolicy(market_regime={"label": "risk_off", "status": "ok"})

    assessment = policy.evaluate(
        account={"equity": 1000.0, "cash": 700.0, "portfolio_value": 1000.0},
        positions=[{"symbol": "TLT", "qty": 3.0, "market_value": 300.0}],
    )

    assert assessment.target_invested_floor_pct == 0.65
    assert assessment.is_underinvested is True
    assert assessment.deployment_gap_pct == 0.35
    assert assessment.bias == "watchful_deploy"


def test_capital_deployment_policy_supports_future_regime_cash_reserve_adjustments():
    policy = CapitalDeploymentPolicy(
        market_regime={"label": "risk_off", "status": "ok"},
        cash_reserve_adjustments_by_regime={"risk_off": 0.10},
    )

    assessment = policy.evaluate(
        account={"equity": 1000.0, "cash": 450.0, "portfolio_value": 1000.0},
        positions=[{"symbol": "TLT", "qty": 5.0, "market_value": 550.0}],
    )

    assert assessment.min_cash_reserve_pct == 0.35
    assert assessment.available_deployment_pct == 0.10
