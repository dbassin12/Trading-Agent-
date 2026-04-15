from datetime import date

from trading_agent.market_research import review_portfolio_holdings
from trading_agent.valuation import YahooQuoteSummaryValuationProvider, normalize_fundamentals


def test_normalize_fundamentals_builds_phase1_non_bank_valuation_summary():
    fundamentals = normalize_fundamentals(
        {
            "current_price": 100.0,
            "owner_earnings_per_share": 8.0,
            "growth_scenarios": {"bear": 0.05, "base": 0.10, "bull": 0.14},
            "scenario_weights": {"bear": 0.25, "base": 0.5, "bull": 0.25},
            "discount_rate": 0.10,
            "terminal_growth_rate": 0.03,
            "projection_years": 5,
            "target_annual_return": 0.15,
            "historical_pe_average": 18.0,
            "trailing_pe": 12.0,
        },
        source="unit-test",
    )

    valuation = fundamentals["valuation_v2"]

    assert valuation["valuation_method"] == "owner_earnings_dcf"
    assert valuation["fair_value_low"] < valuation["fair_value_base"] < valuation["fair_value_high"]
    assert valuation["weighted_fair_value"] > fundamentals["current_price"]
    assert valuation["implied_return"] > 0
    assert valuation["max_buy_price_for_target_return"] < valuation["weighted_fair_value"]
    assert valuation["historical_multiple_context"]["signal"] == "below_history"
    assert valuation["confidence"] in {"medium", "high"}
    assert fundamentals["summary"] is not None
    assert "wFV" in fundamentals["summary"]
    assert "IRR" in fundamentals["summary"]
    assert "P/E 12.0x vs 18.0x avg" in fundamentals["summary"]


def test_normalize_fundamentals_builds_phase1_bank_valuation_summary():
    fundamentals = normalize_fundamentals(
        {
            "sector": "Financial Services",
            "current_price": 40.0,
            "dividend_per_share": 2.0,
            "growth_scenarios": {"bear": 0.04, "base": 0.07, "bull": 0.10},
            "scenario_weights": {"bear": 0.25, "base": 0.5, "bull": 0.25},
            "discount_rate": 0.10,
            "terminal_growth_rate": 0.04,
            "projection_years": 5,
            "target_annual_return": 0.12,
            "tangible_book_value_per_share": 30.0,
            "historical_ptbv_average": 1.6,
        },
        source="unit-test",
    )

    valuation = fundamentals["valuation_v2"]

    assert valuation["valuation_method"] == "ddm_ptbv"
    assert valuation["fair_value_low"] < valuation["fair_value_base"] < valuation["fair_value_high"]
    assert valuation["weighted_fair_value"] > fundamentals["current_price"]
    assert valuation["historical_multiple_context"]["signal"] == "below_history"
    assert valuation["historical_multiple_context"]["current_multiple"] == 40.0 / 30.0
    assert valuation["assumption_flags"] == []
    assert "P/TBV 1.3x vs 1.6x avg" in fundamentals["summary"]


def test_review_portfolio_holdings_uses_phase1_valuation_summary_for_held_names():
    positions = [
        {
            "symbol": "MSFT",
            "qty": 2.0,
            "market_value": 200.0,
            "unrealized_pl": 20.0,
            "unrealized_plpc": 0.11,
        }
    ]
    fundamentals_by_symbol = {
        "MSFT": normalize_fundamentals(
            {
                "current_price": 100.0,
                "owner_earnings_per_share": 8.0,
                "growth_scenarios": {"bear": 0.05, "base": 0.10, "bull": 0.14},
                "scenario_weights": {"bear": 0.25, "base": 0.5, "bull": 0.25},
                "discount_rate": 0.10,
                "terminal_growth_rate": 0.03,
                "projection_years": 5,
                "target_annual_return": 0.15,
                "historical_pe_average": 18.0,
                "trailing_pe": 12.0,
                "next_earnings_date": "2026-05-20",
            },
            source="unit-test",
        )
    }

    review = review_portfolio_holdings(
        positions,
        account={"portfolio_value": 1000.0},
        bars_by_symbol={"MSFT": []},
        fundamentals_by_symbol=fundamentals_by_symbol,
        as_of=date(2026, 5, 1),
    )

    holding = review["holdings"][0]
    assert holding["valuation_signal"] == "rerating_candidate"
    assert "wFV" in holding["valuation_summary"]
    assert "IRR" in holding["valuation_summary"]
    assert "P/E 12.0x vs 18.0x avg" in holding["valuation_summary"]


def test_normalize_fundamentals_derives_phase1_inputs_from_partial_live_payload():
    fundamentals = normalize_fundamentals(
        {
            "current_price": 664.65,
            "trailing_pe": 27.0,
            "revenue_growth": 0.24,
            "earnings_growth": 0.18,
            "net_income_per_share": 24.8,
            "historical_pe_average": 28.5,
            "growth_scenarios": None,
        },
        source="unit-test",
    )

    valuation = fundamentals["valuation_v2"]

    assert valuation is not None
    assert valuation["valuation_method"] == "owner_earnings_dcf"
    assert valuation["weighted_fair_value"] > fundamentals["current_price"]
    assert "derived_growth_scenarios" in valuation["assumption_flags"]
    assert fundamentals["summary"] is not None
    assert "wFV" in fundamentals["summary"]
    assert "IRR" in fundamentals["summary"]


def test_yahoo_provider_falls_back_to_public_chart_and_timeseries_when_quote_summary_is_unauthorized():
    class FakeResponse:
        def __init__(self, status_code, payload):
            self.status_code = status_code
            self._payload = payload
            self.text = ""

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    class FakeSession:
        def get(self, url, params=None, headers=None, timeout=None):
            if "quoteSummary" in url:
                return FakeResponse(401, {"finance": {"error": {"code": "Unauthorized", "description": "Invalid Crumb"}}})
            if "/chart/" in url:
                return FakeResponse(
                    200,
                    {
                        "chart": {
                            "result": [
                                {
                                    "meta": {
                                        "regularMarketPrice": 664.65,
                                    }
                                }
                            ]
                        }
                    },
                )
            if "fundamentals-timeseries" in url:
                return FakeResponse(
                    200,
                    {
                        "timeseries": {
                            "result": [
                                {
                                    "meta": {"type": ["trailingPeRatio"]},
                                    "timestamp": [1717977600, 1776038400],
                                    "trailingPeRatio": [
                                        {"reportedValue": {"raw": 28.9}},
                                        {"reportedValue": {"raw": 27.0}},
                                    ],
                                },
                                {
                                    "meta": {"type": ["quarterlyRevenueGrowth"]},
                                    "timestamp": [1767139200],
                                    "quarterlyRevenueGrowth": [
                                        {"reportedValue": {"raw": 0.24}},
                                    ],
                                },
                                {
                                    "meta": {"type": ["quarterlyDilutedEPS"]},
                                    "timestamp": [1735603200, 1743379200, 1751241600, 1759190400],
                                    "quarterlyDilutedEPS": [
                                        {"reportedValue": {"raw": 5.0}},
                                        {"reportedValue": {"raw": 5.9}},
                                        {"reportedValue": {"raw": 6.4}},
                                        {"reportedValue": {"raw": 7.5}},
                                    ],
                                },
                                {
                                    "meta": {"type": ["quarterlyOperatingRevenue"]},
                                    "timestamp": [1759190400],
                                    "quarterlyOperatingRevenue": [
                                        {"reportedValue": {"raw": 59093000000.0}},
                                    ],
                                },
                                {
                                    "meta": {"type": ["quarterlyDilutedAverageShares"]},
                                    "timestamp": [1735603200, 1743379200, 1751241600, 1759190400],
                                    "quarterlyDilutedAverageShares": [
                                        {"reportedValue": {"raw": 2550000000.0}},
                                        {"reportedValue": {"raw": 2540000000.0}},
                                        {"reportedValue": {"raw": 2530000000.0}},
                                        {"reportedValue": {"raw": 2520000000.0}},
                                    ],
                                },
                                {
                                    "meta": {"type": ["annualCashDividendsPaid"]},
                                    "timestamp": [1759190400],
                                    "annualCashDividendsPaid": [
                                        {"reportedValue": {"raw": -5100000000.0}},
                                    ],
                                },
                                {
                                    "meta": {"type": ["annualDilutedAverageShares"]},
                                    "timestamp": [1759190400],
                                    "annualDilutedAverageShares": [
                                        {"reportedValue": {"raw": 2520000000.0}},
                                    ],
                                },
                                {
                                    "meta": {"type": ["quarterlyTangibleBookValue"]},
                                    "timestamp": [1759190400],
                                    "quarterlyTangibleBookValue": [
                                        {"reportedValue": {"raw": 185700000000.0}},
                                    ],
                                },
                            ]
                        }
                    },
                )
            raise AssertionError(f"Unexpected URL {url}")

    provider = YahooQuoteSummaryValuationProvider(session=FakeSession())

    fundamentals = normalize_fundamentals(provider.fetch_one("META"), source="unit-test")

    assert fundamentals["current_price"] == 664.65
    assert fundamentals["trailing_pe"] == 27.0
    assert fundamentals["revenue_growth"] == 0.24
    assert fundamentals["net_income_per_share"] == 24.8
    assert fundamentals["price_to_sales"] is not None
    assert fundamentals["historical_pe_average"] == 27.95
    assert fundamentals["valuation_v2"] is not None
    assert fundamentals["valuation_v2"]["valuation_method"] == "owner_earnings_dcf"
    assert fundamentals["summary"] is not None


def test_normalize_fundamentals_does_not_assume_bank_model_without_bank_classification():
    fundamentals = normalize_fundamentals(
        {
            "current_price": 393.44,
            "trailing_pe": 24.1,
            "price_to_sales": 9.0,
            "revenue_growth": 0.17,
            "earnings_growth": 0.60,
            "net_income_per_share": 15.99,
            "dividend_per_share": 3.23,
            "tangible_book_value_per_share": 33.64,
            "historical_pe_average": 26.0,
            "is_bank": None,
        },
        source="unit-test",
    )

    assert fundamentals["is_bank"] is False
    assert fundamentals["valuation_v2"] is not None
    assert fundamentals["valuation_v2"]["valuation_method"] == "owner_earnings_dcf"
