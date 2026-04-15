from datetime import date

from trading_agent.covered_calls import (
    CoveredCallPolicy,
    build_covered_call_plan,
    build_live_covered_call_plan,
    submit_live_covered_call_order,
    summarize_covered_call_readiness,
)


def test_summarize_covered_call_readiness_blocks_under_100_share_positions():
    positions = [
        {"symbol": "SPY", "qty": 2.0, "current_price": 525.0},
        {"symbol": "AAPL", "qty": 99.0, "current_price": 190.0},
    ]

    summary = summarize_covered_call_readiness(positions)

    assert summary["status"] == "no_eligible_positions"
    assert summary["eligible_positions"] == []
    assert summary["eligible_contracts_total"] == 0
    assert summary["blocked_positions"] == [
        {
            "symbol": "SPY",
            "shares_held": 2,
            "eligible_contracts": 0,
            "uncovered_shares": 2,
            "reason": "requires at least 100 long shares per covered-call contract",
        },
        {
            "symbol": "AAPL",
            "shares_held": 99,
            "eligible_contracts": 0,
            "uncovered_shares": 99,
            "reason": "requires at least 100 long shares per covered-call contract",
        },
    ]


def test_build_covered_call_plan_sizes_contracts_and_selects_candidate():
    position = {"symbol": "AAPL", "qty": 250.0, "current_price": 150.0}
    option_chain = [
        {
            "symbol": "AAPL260515C00158000",
            "expiration_date": "2026-05-15",
            "strike_price": 158.0,
            "bid_price": 1.30,
            "ask_price": 1.50,
            "open_interest": 1200,
            "source": "mock_chain",
        },
        {
            "symbol": "AAPL260424C00154000",
            "expiration_date": "2026-04-24",
            "strike_price": 154.0,
            "bid_price": 0.12,
            "ask_price": 0.18,
            "open_interest": 800,
            "source": "mock_chain",
        },
    ]
    policy = CoveredCallPolicy(
        target_dte_min=7,
        target_dte_max=45,
        target_dte_days=21,
        min_otm_pct=0.03,
        target_otm_pct=0.05,
        max_otm_pct=0.08,
        min_premium_per_share=0.25,
    )

    plan = build_covered_call_plan(
        position,
        option_chain,
        policy=policy,
        as_of=date(2026, 4, 13),
    )

    assert plan["status"] == "planned"
    assert plan["symbol"] == "AAPL"
    assert plan["shares_held"] == 250
    assert plan["contract_count"] == 2
    assert plan["shares_reserved"] == 200
    assert plan["uncovered_shares"] == 50
    assert plan["execution_status"] == "planning_only"
    assert plan["candidate"]["symbol"] == "AAPL260515C00158000"
    assert plan["candidate"]["days_to_expiry"] == 32
    assert plan["candidate"]["otm_pct"] == 0.0533
    assert plan["candidate"]["premium_per_share"] == 1.4
    assert plan["estimated_total_premium"] == 280.0
    assert plan["policy"]["target_otm_pct"] == 0.05


def test_build_covered_call_plan_blocks_when_no_contract_matches_policy():
    position = {"symbol": "AAPL", "qty": 100.0, "current_price": 150.0}
    option_chain = [
        {
            "symbol": "AAPL260417C00149000",
            "expiration_date": "2026-04-17",
            "strike_price": 149.0,
            "bid_price": 3.10,
            "ask_price": 3.40,
        },
        {
            "symbol": "AAPL260620C00170000",
            "expiration_date": "2026-06-20",
            "strike_price": 170.0,
            "bid_price": 0.45,
            "ask_price": 0.65,
        },
    ]

    plan = build_covered_call_plan(
        position,
        option_chain,
        as_of=date(2026, 4, 13),
    )

    assert plan["status"] == "blocked"
    assert plan["symbol"] == "AAPL"
    assert plan["contract_count"] == 1
    assert plan["reason"] == "no option contracts matched the covered-call policy"
    assert plan["candidate"] is None


def test_build_live_covered_call_plan_stays_clean_when_position_is_not_eligible():
    class ShouldNotBeCalledClient:
        def get_live_option_chain(self, *args, **kwargs):  # pragma: no cover - defensive guard
            raise AssertionError("live option chain should not be fetched for ineligible positions")

    plan = build_live_covered_call_plan(
        {"symbol": "SPY", "qty": 2.0, "current_price": 525.0},
        alpaca_client=ShouldNotBeCalledClient(),
        as_of=date(2026, 4, 13),
    )

    assert plan["status"] == "blocked"
    assert plan["chain_fetch_status"] == "skipped"
    assert plan["candidate"] is None
    assert plan["reason"] == "position is not eligible for a covered call yet; requires at least 100 long shares"


def test_build_live_covered_call_plan_uses_live_chain_to_select_candidate():
    class FakeAlpacaClient:
        def __init__(self):
            self.calls = []

        def get_live_option_chain(self, symbol: str, *, policy, as_of):
            self.calls.append({"symbol": symbol, "policy": policy, "as_of": as_of})
            return {
                "status": "ok",
                "source": "alpaca_option_chain",
                "feed": "indicative",
                "contracts": [
                    {
                        "symbol": "AAPL260515C00158000",
                        "expiration_date": "2026-05-15",
                        "strike_price": 158.0,
                        "bid_price": 1.30,
                        "ask_price": 1.50,
                        "open_interest": 1200,
                        "source": "alpaca_option_chain",
                    },
                    {
                        "symbol": "AAPL260424C00154000",
                        "expiration_date": "2026-04-24",
                        "strike_price": 154.0,
                        "bid_price": 0.12,
                        "ask_price": 0.18,
                        "open_interest": 800,
                        "source": "alpaca_option_chain",
                    },
                ],
            }

    client = FakeAlpacaClient()
    plan = build_live_covered_call_plan(
        {"symbol": "AAPL", "qty": 250.0, "current_price": 150.0},
        alpaca_client=client,
        as_of=date(2026, 4, 13),
    )

    assert len(client.calls) == 1
    assert client.calls[0]["symbol"] == "AAPL"
    assert plan["status"] == "planned"
    assert plan["chain_fetch_status"] == "ok"
    assert plan["chain_source"] == "alpaca_option_chain"
    assert plan["chain_feed"] == "indicative"
    assert plan["candidate"]["symbol"] == "AAPL260515C00158000"
    assert plan["estimated_total_premium"] == 280.0


def test_build_live_covered_call_plan_surfaces_chain_fetch_blocker_honestly():
    class BlockedAlpacaClient:
        def get_live_option_chain(self, symbol: str, *, policy, as_of):
            return {
                "status": "blocked",
                "reason": "Alpaca options market data unavailable for this account",
                "source": "alpaca_option_chain",
            }

    plan = build_live_covered_call_plan(
        {"symbol": "AAPL", "qty": 100.0, "current_price": 150.0},
        alpaca_client=BlockedAlpacaClient(),
        as_of=date(2026, 4, 13),
    )

    assert plan["status"] == "blocked"
    assert plan["chain_fetch_status"] == "blocked"
    assert plan["candidate"] is None
    assert plan["reason"] == "live option chain unavailable: Alpaca options market data unavailable for this account"



def test_submit_live_covered_call_order_blocks_when_plan_is_not_planned():
    class ShouldNotSubmitClient:
        def get_live_option_chain(self, *args, **kwargs):  # pragma: no cover - defensive guard
            raise AssertionError("should not fetch option chain for an ineligible position")

        def submit_covered_call_order(self, plan):  # pragma: no cover - defensive guard
            raise AssertionError("should not submit a covered call when planning is blocked")

    result = submit_live_covered_call_order(
        {"symbol": "SPY", "qty": 2.0, "current_price": 525.0},
        alpaca_client=ShouldNotSubmitClient(),
        as_of=date(2026, 4, 13),
    )

    assert result["status"] == "blocked"
    assert result["submitted"] is False
    assert result["order"] is None
    assert result["plan"]["status"] == "blocked"
    assert result["reason"] == (
        "covered-call submission blocked: position is not eligible for a covered call yet; requires at least 100 long shares"
    )



def test_submit_live_covered_call_order_returns_clean_blocker_when_client_lacks_submission_support():
    class PlanningOnlyClient:
        def get_live_option_chain(self, symbol: str, *, policy, as_of):
            return {
                "status": "ok",
                "source": "alpaca_option_chain",
                "feed": "indicative",
                "contracts": [
                    {
                        "symbol": "AAPL260515C00158000",
                        "expiration_date": "2026-05-15",
                        "strike_price": 158.0,
                        "bid_price": 1.30,
                        "ask_price": 1.50,
                        "source": "alpaca_option_chain",
                    }
                ],
            }

    result = submit_live_covered_call_order(
        {"symbol": "AAPL", "qty": 100.0, "current_price": 150.0},
        alpaca_client=PlanningOnlyClient(),
        market_regime={"label": "chop", "status": "ok"},
        as_of=date(2026, 4, 13),
    )

    assert result["status"] == "blocked"
    assert result["submitted"] is False
    assert result["plan"]["status"] == "planned"
    assert result["reason"] == (
        "covered-call submission blocked: Alpaca covered-call submission is unavailable with the current client/repo constraints"
    )



def test_submit_live_covered_call_order_submits_when_plan_is_safe():
    class SubmittingClient:
        def __init__(self):
            self.submitted_plan = None

        def get_live_option_chain(self, symbol: str, *, policy, as_of):
            return {
                "status": "ok",
                "source": "alpaca_option_chain",
                "feed": "indicative",
                "contracts": [
                    {
                        "symbol": "AAPL260515C00158000",
                        "expiration_date": "2026-05-15",
                        "strike_price": 158.0,
                        "bid_price": 1.30,
                        "ask_price": 1.50,
                        "source": "alpaca_option_chain",
                    }
                ],
            }

        def submit_covered_call_order(self, plan):
            self.submitted_plan = plan
            return {
                "id": "order-123",
                "symbol": plan["candidate"]["symbol"],
                "side": "sell",
                "qty": str(plan["contract_count"]),
                "status": "accepted",
                "type": "limit",
                "limit_price": str(plan["candidate"]["premium_per_share"]),
                "position_intent": "sell_to_open",
            }

    client = SubmittingClient()
    result = submit_live_covered_call_order(
        {"symbol": "AAPL", "qty": 250.0, "current_price": 150.0},
        alpaca_client=client,
        market_regime={"label": "chop", "status": "ok"},
        as_of=date(2026, 4, 13),
    )

    assert result["status"] == "submitted"
    assert result["policy"]["allowed"] is True
    assert result["policy"]["permission"] == "covered_call"
    assert result["submitted"] is True
    assert result["order"]["id"] == "order-123"
    assert result["plan"]["status"] == "planned"
    assert client.submitted_plan["candidate"]["symbol"] == "AAPL260515C00158000"


def test_submit_live_covered_call_order_respects_strategy_policy_when_regime_is_unknown():
    class SubmissionCapableClient:
        def __init__(self):
            self.submitted_plan = None

        def get_live_option_chain(self, symbol: str, *, policy, as_of):
            return {
                "status": "ok",
                "source": "alpaca_option_chain",
                "feed": "indicative",
                "contracts": [
                    {
                        "symbol": "AAPL260515C00158000",
                        "expiration_date": "2026-05-15",
                        "strike_price": 158.0,
                        "bid_price": 1.30,
                        "ask_price": 1.50,
                        "source": "alpaca_option_chain",
                    }
                ],
            }

        def submit_covered_call_order(self, plan):  # pragma: no cover - defensive guard
            self.submitted_plan = plan
            raise AssertionError("covered-call submission should be blocked by strategy policy")

    client = SubmissionCapableClient()
    result = submit_live_covered_call_order(
        {"symbol": "AAPL", "qty": 100.0, "current_price": 150.0},
        alpaca_client=client,
        market_regime={"label": "unknown", "status": "fallback"},
        as_of=date(2026, 4, 13),
    )

    assert result["status"] == "blocked"
    assert result["submitted"] is False
    assert result["policy"]["allowed"] is False
    assert result["policy"]["permission"] == "covered_call"
    assert result["reason"] == (
        "covered-call submission blocked by strategy policy: market regime is unavailable or unknown; covered calls stay disabled by default"
    )
