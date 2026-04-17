from pathlib import Path
from datetime import date, timedelta

import pytest

from trading_agent.config import Config
from trading_agent.market_research import DEPLOYMENT_FALLBACK_SYMBOLS
from trading_agent.strategy import WATCHLIST


@pytest.fixture(autouse=True)
def _legacy_default_experiment_mode(monkeypatch):
    monkeypatch.setenv("EXPERIMENT_MODE", "off")
    monkeypatch.delenv("TRADING_EXPERIMENT_MODE", raising=False)


def make_config(tmp_path: Path) -> Config:
    return Config(
        alpaca_api_key="test",
        alpaca_secret_key="test",
        alpaca_base_url="https://paper-api.alpaca.markets",
        discord_webhook_url="",
        telegram_bot_token="",
        telegram_chat_id="",
        max_position_pct=0.10,
        max_daily_loss_pct=0.03,
        max_weekly_loss_pct=0.07,
        max_total_drawdown_pct=0.15,
        max_consecutive_losses=3,
        db_path=tmp_path / "trades.db",
    )


def make_bars(*, start: float, step: float, days: int = 60, volume: int = 1_000_000, final_volume: int | None = None):
    bars = []
    for i in range(days):
        close = round(start + (step * i), 2)
        bars.append(
            {
                "timestamp": f"2026-01-{(i % 28) + 1:02d}T00:00:00",
                "open": round(close - 0.5, 2),
                "high": round(close + 1.0, 2),
                "low": round(close - 1.0, 2),
                "close": close,
                "volume": final_volume if final_volume is not None and i == days - 1 else volume,
                "vwap": close,
            }
        )
    return bars


def make_custom_bars(closes: list[float], *, volume: int = 1_000_000, final_volume: int | None = None):
    bars = []
    for i, close in enumerate(closes):
        bars.append(
            {
                "timestamp": f"2026-02-{(i % 28) + 1:02d}T00:00:00",
                "open": round(close - 0.4, 2),
                "high": round(close + 0.9, 2),
                "low": round(close - 0.9, 2),
                "close": round(close, 2),
                "volume": final_volume if final_volume is not None and i == len(closes) - 1 else volume,
                "vwap": round(close, 2),
            }
        )
    return bars


def test_detect_market_regime_flags_risk_on_with_strong_breadth_and_sector_leadership():
    from trading_agent.market_research import detect_market_regime

    universe_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=0.4, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.2, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.1, final_volume=1_900_000),
        "AAPL": make_bars(start=180, step=1.0, final_volume=2_600_000),
        "MSFT": make_bars(start=330, step=1.1, final_volume=2_500_000),
        "NVDA": make_bars(start=100, step=2.4, final_volume=3_000_000),
        "META": make_bars(start=200, step=1.1, final_volume=1_900_000),
    }

    regime = detect_market_regime(universe_bars)

    assert regime["status"] == "ok"
    assert regime["label"] == "risk_on"
    assert regime["breadth"]["pct_above_sma20"] > 0.8
    assert regime["index_posture"]["trend"] == "bullish"
    assert regime["sector_posture"]["leader"] == "SMH"
    assert regime["volatility_proxy"]["state"] in {"calm", "normal"}
    assert "risk-on" in regime["summary"].lower()



def test_generate_market_research_ranks_strong_liquid_candidates_first():
    from trading_agent.market_research import generate_market_research

    universe_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=0.4, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.2, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.1, final_volume=1_900_000),
        "NVDA": make_bars(start=100, step=2.4, final_volume=3_000_000),
        "META": make_bars(start=200, step=1.1, final_volume=1_900_000),
        "INTC": make_bars(start=60, step=-0.4, final_volume=900_000),
    }

    research = generate_market_research(universe_bars, top_n=2)

    assert research["status"] == "ok"
    assert research["selected_symbols"] == ["NVDA", "META"]
    assert research["candidates"][0]["symbol"] == "NVDA"
    assert research["candidates"][0]["score"] > research["candidates"][1]["score"]
    assert research["candidates"][0]["signals"]["return_20d"] > 0
    assert research["candidates"][0]["signals"]["volume_ratio"] > 1
    assert research["regime"]["label"] == "risk_on"


def test_generate_market_research_skips_candidates_from_overweight_theme_bucket():
    from trading_agent.market_research import generate_market_research

    universe_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "AMD": make_bars(start=120, step=2.1, final_volume=2_700_000),
        "META": make_bars(start=200, step=1.1, final_volume=1_900_000),
    }

    research = generate_market_research(
        universe_bars,
        top_n=2,
        positions=[
            {"symbol": "NVDA", "qty": 10.0, "market_value": 6500.0},
            {"symbol": "MSFT", "qty": 5.0, "market_value": 3500.0},
        ],
        account={"equity": 12000.0, "cash": 2000.0, "portfolio_value": 12000.0},
    )

    assert "AMD" not in research["selected_symbols"]
    assert any(candidate["symbol"] == "META" for candidate in research["candidates"])


def test_generate_market_research_attaches_lightweight_fundamentals_via_injected_provider():
    from trading_agent.market_research import generate_market_research

    universe_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=0.4, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.2, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.1, final_volume=1_900_000),
        "NVDA": make_bars(start=100, step=2.4, final_volume=3_000_000),
        "META": make_bars(start=200, step=1.1, final_volume=1_900_000),
    }

    provider_calls = []

    def fake_fundamentals_provider(symbols: list[str]):
        provider_calls.append(tuple(symbols))
        return {
            "NVDA": {
                "trailing_pe": 44.5,
                "forward_pe": 31.2,
                "price_to_sales": 19.1,
                "ev_to_ebitda": 28.4,
                "revenue_growth": 0.22,
                "earnings_growth": 0.28,
                "next_earnings_date": "2026-05-28",
            },
            "META": {
                "trailing_pe": 23.7,
                "forward_pe": 21.1,
                "price_to_sales": 8.6,
                "ev_to_ebitda": 16.4,
                "revenue_growth": 0.14,
                "earnings_growth": 0.17,
                "next_earnings_date": "2026-05-01",
            },
        }

    research = generate_market_research(universe_bars, top_n=2, fundamentals_provider=fake_fundamentals_provider)

    assert provider_calls == [("NVDA", "META")]
    assert research["candidates"][0]["fundamentals"]["forward_pe"] == 31.2
    assert research["candidates"][0]["fundamentals"]["revenue_growth"] == 0.22
    assert research["candidates"][0]["fundamentals"]["valuation_signal"] == "growth_premium"
    assert research["candidates"][0]["fundamentals"]["next_earnings_date"] == "2026-05-28"
    assert research["candidates"][0]["fundamentals"]["valuation_v2"] is None
    assert "valuation tPE 44.5" in research["candidates"][0]["summary"]



def test_generate_market_research_attaches_phase1_valuation_when_provider_supplies_owner_earnings_inputs():
    from trading_agent.market_research import generate_market_research

    universe_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=0.4, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.2, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.1, final_volume=1_900_000),
        "MSFT": make_bars(start=100, step=1.5, final_volume=2_900_000),
    }

    research = generate_market_research(
        universe_bars,
        top_n=1,
        fundamentals_provider=lambda symbols: {
            "MSFT": {
                "current_price": 140.0,
                "owner_earnings_per_share": 8.5,
                "growth_scenarios": {"bear": 0.05, "base": 0.10, "bull": 0.14},
                "scenario_weights": {"bear": 0.25, "base": 0.5, "bull": 0.25},
                "discount_rate": 0.10,
                "terminal_growth_rate": 0.03,
                "projection_years": 5,
                "target_annual_return": 0.15,
                "trailing_pe": 12.0,
                "historical_pe_average": 18.0,
                "revenue_growth": 0.16,
                "earnings_growth": 0.18,
            }
        },
    )

    fundamentals = research["candidates"][0]["fundamentals"]
    assert fundamentals["valuation_v2"]["valuation_method"] == "owner_earnings_dcf"
    assert fundamentals["valuation_v2"]["weighted_fair_value"] > fundamentals["current_price"]
    assert "wFV" in fundamentals["summary"]
    assert "IRR" in fundamentals["summary"]
    assert "valuation wFV" in research["candidates"][0]["summary"]


def test_generate_market_research_keeps_unknown_fundamentals_clean_when_provider_has_gaps():
    from trading_agent.market_research import generate_market_research

    universe_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=0.4, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.2, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.1, final_volume=1_900_000),
        "NVDA": make_bars(start=100, step=2.4, final_volume=3_000_000),
    }

    research = generate_market_research(
        universe_bars,
        top_n=1,
        fundamentals_provider=lambda symbols: {"NVDA": {"forward_pe": None, "revenue_growth": ""}},
    )

    fundamentals = research["candidates"][0]["fundamentals"]
    assert fundamentals["trailing_pe"] is None
    assert fundamentals["forward_pe"] is None
    assert fundamentals["revenue_growth"] is None
    assert fundamentals["summary"] is None



def test_generate_market_research_adds_actionable_long_entry_setups():
    from trading_agent.market_research import generate_market_research

    breakout = [100 + (i * 0.9) for i in range(56)] + [151.0, 154.0, 157.0, 161.0]
    pullback = [70 + (i * 0.7) for i in range(52)] + [114.5, 113.1, 111.9, 110.8, 111.6, 112.2, 113.1, 113.4]

    universe_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=0.4, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.2, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.1, final_volume=1_900_000),
        "NVDA": make_custom_bars(breakout, volume=3_000_000, final_volume=5_700_000),
        "MSFT": make_custom_bars(pullback, volume=2_200_000, final_volume=3_200_000),
    }

    research = generate_market_research(universe_bars, top_n=2)

    assert research["status"] == "ok"
    assert research["selected_symbols"] == ["NVDA", "MSFT"]
    assert research["long_entry_strategy"]["status"] == "ready"
    assert research["long_entry_strategy"]["top_symbol"] == "NVDA"
    assert research["candidates"][0]["setup_ready"] is True
    assert research["candidates"][0]["setup_type"] == "breakout"
    assert research["candidates"][0]["long_score"] >= 8
    assert "volume confirmation" in research["candidates"][0]["entry_trigger"].lower()
    assert research["candidates"][1]["setup_type"] in {"pullback", "trend"}
    assert research["candidates"][1]["tier"] in {"tier_1", "tier_2"}
    assert research["candidates"][1]["signals"]["distance_from_high_20d"] < 0.08



def test_generate_market_research_falls_back_when_universe_has_no_qualifying_candidates():
    from trading_agent.market_research import generate_market_research

    universe_bars = {
        "SPY": make_bars(start=500, step=-2.4, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=-2.8, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=-1.5, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=-2.2, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=-0.3, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=-0.5, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=-0.2, final_volume=1_900_000),
        "PENNY": make_bars(start=4, step=0.01, volume=20_000, final_volume=25_000),
        "FLAT": make_bars(start=30, step=0.0, volume=100_000, final_volume=90_000),
    }

    research = generate_market_research(universe_bars, top_n=3, fallback_symbols=DEPLOYMENT_FALLBACK_SYMBOLS)

    assert research["status"] == "fallback"
    assert research["selected_symbols"] == DEPLOYMENT_FALLBACK_SYMBOLS
    assert research["candidates"] == []
    assert "No qualifying" in research["summary"]
    assert research["long_entry_strategy"]["status"] == "standby"
    assert research["regime"]["label"] == "risk_off"
    assert "Regime:" in research["summary"]


def test_generate_market_research_promotes_deployment_fallback_board_when_underinvested():
    from trading_agent.market_research import generate_market_research

    universe_bars = {
        "SPY": make_bars(start=500, step=-0.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=-0.25, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=-0.18, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=-0.3, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=-0.05, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.12, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.02, final_volume=1_900_000),
        "TLT": make_bars(start=90, step=0.11, final_volume=3_100_000),
        "IEF": make_bars(start=95, step=0.04, final_volume=2_700_000),
        "SGOV": make_bars(start=100, step=0.01, final_volume=1_800_000),
        "GLD": make_bars(start=180, step=0.16, final_volume=2_400_000),
        "USO": make_bars(start=70, step=0.13, final_volume=2_200_000),
        "DIA": make_bars(start=380, step=0.04, final_volume=2_500_000),
        "VTI": make_bars(start=240, step=0.04, final_volume=2_300_000),
        "AAPL": make_bars(start=180, step=0.05, final_volume=2_600_000),
        "MSFT": make_bars(start=330, step=0.05, final_volume=2_500_000),
        "JPM": make_bars(start=180, step=0.04, final_volume=2_100_000),
        "XOM": make_bars(start=110, step=0.07, final_volume=2_000_000),
        "JNJ": make_bars(start=150, step=0.02, final_volume=1_700_000),
    }

    research = generate_market_research(
        universe_bars,
        top_n=5,
        fallback_symbols=DEPLOYMENT_FALLBACK_SYMBOLS,
        account={"equity": 100_000.0, "cash": 98_000.0, "portfolio_value": 100_000.0},
        positions=[{"symbol": "SPY", "qty": 2.0, "market_value": 2_000.0}],
    )

    assert research["status"] in {"ok", "deploy_fallback"}
    assert research["capital_deployment"]["is_underinvested"] is True
    assert research["capital_deployment"]["bias"] == "deploy"
    assert research["capital_deployment"]["target_invested_floor_pct"] == 0.65
    assert {"TLT", "IEF", "GLD", "USO"}.issubset(set(research["selected_symbols"]))
    assert {candidate["deployment_bucket"] for candidate in research["candidates"]} >= {"bonds", "gold", "oil"}
    assert research["long_entry_strategy"]["status"] in {"ready", "standby", "deploy_fallback"}


def test_generate_market_research_prefers_bonds_and_gold_when_no_clean_equity_setup_is_ready():
    from trading_agent.market_research import generate_market_research

    universe_bars = {
        "SPY": make_bars(start=500, step=-0.02, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=-0.03, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=-0.03, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=-0.04, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=-0.02, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.03, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.01, final_volume=1_900_000),
        "META": make_bars(start=450, step=0.02, final_volume=2_600_000),
        "MSFT": make_bars(start=330, step=0.015, final_volume=2_500_000),
        "TLT": make_bars(start=90, step=0.12, final_volume=3_100_000),
        "IEF": make_bars(start=95, step=0.05, final_volume=2_700_000),
        "GLD": make_bars(start=180, step=0.18, final_volume=2_400_000),
        "SGOV": make_bars(start=100, step=0.01, final_volume=1_800_000),
    }

    research = generate_market_research(
        universe_bars,
        top_n=4,
        fallback_symbols=["TLT", "GLD", "IEF", "SGOV"],
        account={"equity": 100_000.0, "cash": 78_000.0, "portfolio_value": 100_000.0},
        positions=[{"symbol": "SPY", "qty": 2.0, "market_value": 22_000.0}],
    )

    assert research["status"] == "deploy_fallback"
    assert research["capital_deployment"]["target_invested_floor_pct"] == 0.65
    assert {"TLT", "GLD"}.issubset(set(research["selected_symbols"]))
    assert research["long_entry_strategy"]["status"] == "deploy_fallback"
    assert "Clean primary equity setups are not strong enough" in research["summary"]


def test_generate_market_research_swing_experiment_blocks_passive_beta_fallback_and_returns_no_trade(monkeypatch):
    from trading_agent.market_research import generate_market_research

    monkeypatch.setenv("EXPERIMENT_MODE", "swing")
    universe_bars = {
        "SPY": make_bars(start=500, step=-0.02, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=-0.03, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=-0.03, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=-0.04, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=-0.02, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.03, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.01, final_volume=1_900_000),
        "META": make_bars(start=450, step=0.02, final_volume=2_600_000),
        "MSFT": make_bars(start=330, step=0.015, final_volume=2_500_000),
        "TLT": make_bars(start=90, step=0.12, final_volume=3_100_000),
        "IEF": make_bars(start=95, step=0.05, final_volume=2_700_000),
        "GLD": make_bars(start=180, step=0.18, final_volume=2_400_000),
        "SGOV": make_bars(start=100, step=0.01, final_volume=1_800_000),
    }

    research = generate_market_research(
        universe_bars,
        top_n=4,
        fallback_symbols=["SPY", "QQQ", "TLT", "GLD"],
        account={"equity": 100_000.0, "cash": 78_000.0, "portfolio_value": 100_000.0},
        positions=[{"symbol": "SPY", "qty": 2.0, "market_value": 22_000.0}],
    )

    assert research["status"] == "no_trade"
    assert research["selected_symbols"] == []
    assert research["selection_count"] == 0
    assert research["long_entry_strategy"]["status"] == "no_trade"
    assert "HOLD / NO TRADE" in research["summary"]
    assert "Passive-beta fallback is blocked" in research["long_entry_strategy"]["summary"]
    assert {candidate["symbol"] for candidate in research["candidates"]} <= {"META", "MSFT"}


def test_generate_market_research_swing_experiment_prefers_defined_risk_options_for_ready_single_name(monkeypatch):
    from trading_agent.market_research import generate_market_research

    monkeypatch.setenv("EXPERIMENT_MODE", "swing")
    breakout = [100 + (i * 0.9) for i in range(56)] + [151.0, 154.0, 157.0, 161.0]
    universe_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=0.4, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.2, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.1, final_volume=1_900_000),
        "NVDA": make_custom_bars(breakout, volume=3_000_000, final_volume=5_700_000),
    }

    research = generate_market_research(
        universe_bars,
        top_n=1,
        fallback_symbols=["SPY", "QQQ"],
        fundamentals_provider=lambda symbols: {
            "NVDA": {
                "trailing_pe": 52.1,
                "forward_pe": 34.8,
                "revenue_growth": 0.24,
                "earnings_growth": 0.29,
                "valuation_signal": "growth_premium",
                "summary": "tPE 52.1x | rev +24% | EPS +29% | view growth_premium",
            }
        },
    )

    assert research["status"] == "ok"
    assert research["selected_symbols"] == ["NVDA"]
    candidate = research["candidates"][0]
    assert candidate["symbol"] == "NVDA"
    assert candidate["trade_expression"]["asset_class"] == "option"
    assert candidate["trade_expression"]["defined_risk"] is True
    assert candidate["trade_expression"]["preferred"] is True
    assert candidate["trade_expression"]["time_horizon"] == "multi_day_swing"
    assert candidate["trade_expression"]["same_day_timing"] is False
    assert candidate["trade_expression"]["structure"] in {"long_call", "call_debit_spread"}
    if candidate["trade_expression"]["structure"] == "long_call":
        assert candidate["trade_expression"]["execution_supported"] is True
        assert candidate["trade_expression"]["execution_blocker"] is None
    else:
        assert candidate["trade_expression"]["execution_supported"] is False
        assert "single-leg long calls" in candidate["trade_expression"]["execution_blocker"]
    assert "Defined-risk options allowed" in candidate["trade_expression"]["summary"]
    assert all(symbol not in {"SPY", "QQQ", "VTI", "DIA", "IWM"} for symbol in research["selected_symbols"])


def test_generate_market_research_slow_swing_deploys_strong_multi_day_pullback_without_static_cash_anchor(monkeypatch):
    from trading_agent.market_research import generate_market_research

    monkeypatch.setenv("EXPERIMENT_MODE", "slow_swing")
    rerating_pullback = [100 + (0.5 * i) for i in range(52)] + [124.0, 123.0, 122.0, 123.0, 124.0, 125.0, 126.0, 127.0]
    universe_bars = {
        "SPY": make_bars(start=500, step=0.05, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=0.02, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=-0.01, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=0.08, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=-0.01, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.03, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.0, final_volume=1_900_000),
        "JPM": make_custom_bars(rerating_pullback, volume=2_200_000, final_volume=3_000_000),
        "TLT": make_bars(start=90, step=0.05, final_volume=3_100_000),
        "GLD": make_bars(start=180, step=0.06, final_volume=2_400_000),
    }

    research = generate_market_research(
        universe_bars,
        top_n=2,
        fallback_symbols=["SPY", "QQQ", "TLT", "GLD"],
        account={"equity": 100_000.0, "cash": 82_000.0, "portfolio_value": 100_000.0},
        positions=[{"symbol": "TLT", "qty": 10.0, "market_value": 18_000.0}],
        fundamentals_provider=lambda symbols: {
            "JPM": {
                "trailing_pe": 11.0,
                "forward_pe": 10.5,
                "revenue_growth": 0.12,
                "earnings_growth": 0.16,
                "valuation_signal": "rerating_candidate",
                "next_earnings_date": (date.today() + timedelta(days=14)).isoformat(),
                "summary": "tPE 11.0 | fPE 10.5 | rev +12% | EPS +16% | view rerating_candidate",
            }
        },
    )

    assert research["status"] == "ok"
    assert research["selected_symbols"] == ["JPM"]
    assert research["capital_deployment"]["is_underinvested"] is True
    assert research["capital_deployment"]["available_deployment_pct"] > 0.30
    candidate = research["candidates"][0]
    assert candidate["symbol"] == "JPM"
    assert candidate["setup_type"] in {"breakout", "pullback", "trend"}
    assert candidate["setup_ready"] is False
    assert candidate["tier"] in {"tier_1", "tier_2"}
    assert candidate["fundamentals"]["valuation_signal"] == "rerating_candidate"
    assert research["long_entry_strategy"]["status"] in {"standby", "ready", "watch"}
    assert all(symbol not in {"SPY", "QQQ", "VTI", "DIA", "IWM"} for symbol in research["selected_symbols"])


def test_review_portfolio_holdings_assigns_exit_trim_hold_add_actions_deterministically():
    from trading_agent.market_research import review_portfolio_holdings

    positions = [
        {"symbol": "CRWD", "qty": 10.0, "market_value": 3500.0, "unrealized_pl": 450.0, "unrealized_plpc": 0.1475},
        {"symbol": "SNOW", "qty": 20.0, "market_value": 2500.0, "unrealized_pl": -600.0, "unrealized_plpc": -0.1935},
        {"symbol": "JPM", "qty": 5.0, "market_value": 650.0, "unrealized_pl": 30.0, "unrealized_plpc": 0.048},
        {"symbol": "MSFT", "qty": 2.0, "market_value": 350.0, "unrealized_pl": 40.0, "unrealized_plpc": 0.129},
    ]
    bars_by_symbol = {
        "CRWD": make_bars(start=200, step=2.2, final_volume=1_800_000),
        "SNOW": make_bars(start=220, step=-2.0, final_volume=1_500_000),
        "JPM": make_bars(start=150, step=0.8, final_volume=1_200_000),
        "MSFT": make_bars(start=300, step=1.0, final_volume=1_700_000),
    }
    fundamentals_by_symbol = {
        "CRWD": {
            "valuation_signal": "growth_premium",
            "summary": "tPE 70.0 | rev +25% | EPS +28% | view growth_premium",
            "next_earnings_date": "2026-05-20",
        },
        "SNOW": {
            "valuation_signal": "expensive_weak_growth",
            "summary": "tPE 90.0 | rev -3% | EPS -12% | view expensive_weak_growth",
            "next_earnings_date": "2026-05-18",
        },
        "JPM": {
            "valuation_signal": "rerating_candidate",
            "summary": "tPE 11.0 | fPE 10.5 | rev +12% | EPS +16% | view rerating_candidate",
            "next_earnings_date": "2026-05-15",
        },
        "MSFT": {
            "valuation_signal": "growth_premium",
            "summary": "tPE 38.0 | rev +14% | EPS +15% | next ER 2026-05-05 | view growth_premium",
            "next_earnings_date": "2026-05-05",
        },
    }

    review = review_portfolio_holdings(
        positions,
        account={"portfolio_value": 10000.0, "equity": 10000.0, "cash": 3000.0},
        bars_by_symbol=bars_by_symbol,
        fundamentals_by_symbol=fundamentals_by_symbol,
        as_of=date(2026, 5, 1),
    )

    actions = {holding["symbol"]: holding for holding in review["holdings"]}

    assert review["summary"] == "Reviewed 4 long holdings: 1 hold, 1 trim, 1 exit, 1 add."
    assert actions["SNOW"]["action"] == "exit"
    assert actions["SNOW"]["technical_state"] == "weak"
    assert actions["SNOW"]["valuation_signal"] == "expensive_weak_growth"
    assert actions["CRWD"]["action"] == "trim"
    assert actions["CRWD"]["portfolio_weight"] == 0.35
    assert "oversized" in actions["CRWD"]["reason"].lower()
    assert actions["JPM"]["action"] == "add"
    assert actions["JPM"]["technical_state"] == "strong"
    assert actions["MSFT"]["action"] == "hold"
    assert actions["MSFT"]["caution_flags"] == ["earnings in 4d"]
    assert "Upcoming earnings in 4d warrants caution." in actions["MSFT"]["reason"]


def test_run_collector_uses_market_research_candidates_and_degrades_gracefully(monkeypatch, tmp_path: Path):
    from trading_agent import collector as module

    config = make_config(tmp_path)
    saved = {}
    bar_requests = []
    quote_requests = []

    scan_bars = {
        "SPY": make_bars(start=500, step=2.2, final_volume=7_000_000),
        "QQQ": make_bars(start=400, step=2.6, final_volume=6_500_000),
        "IWM": make_bars(start=200, step=1.1, final_volume=4_000_000),
        "SMH": make_bars(start=220, step=2.7, final_volume=3_800_000),
        "XLF": make_bars(start=40, step=0.4, final_volume=2_300_000),
        "XLE": make_bars(start=80, step=0.2, final_volume=2_100_000),
        "XLV": make_bars(start=130, step=0.1, final_volume=1_900_000),
        "NVDA": make_bars(start=100, step=2.0, final_volume=2_800_000),
        "META": make_bars(start=200, step=1.0, final_volume=1_800_000),
    }

    def fake_collect_bars(_config, symbols=None, days=30):
        bar_requests.append((tuple(symbols) if symbols else None, days))
        requested = list(symbols or [])
        if days == 120:
            return {
                symbol: scan_bars.get(symbol, make_bars(start=50 + idx, step=0.8, days=days, volume=100_000))
                for idx, symbol in enumerate(requested)
            }
        return {symbol: make_bars(start=100 + idx, step=0.5, days=days) for idx, symbol in enumerate(requested)}

    def fake_collect_quotes(_config, symbols=None):
        quote_requests.append(tuple(symbols) if symbols else None)
        return {symbol: {"symbol": symbol, "ask_price": 101.0, "bid_price": 100.0, "mid_price": 100.5} for symbol in symbols}

    def fake_save_market_data(bars, quotes, research=None, market_research=None, market_regime=None):
        saved.update({
            "bars": bars,
            "quotes": quotes,
            "research": research,
            "market_research": market_research,
            "market_regime": market_regime,
        })
        return tmp_path / "market.json"

    class FakePortfolioClient:
        def __init__(self, _config):
            pass

        def get_account(self):
            return {"equity": 1000.0, "cash": 900.0, "portfolio_value": 1000.0}

        def get_positions(self):
            return [{"symbol": "SPY", "qty": 1.0, "market_value": 100.0}]

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakePortfolioClient)
    monkeypatch.setattr(module, "collect_bars", fake_collect_bars)
    monkeypatch.setattr(module, "collect_quotes", fake_collect_quotes)
    monkeypatch.setattr(module, "fetch_mc_research", lambda: {"headline": "macro"})
    monkeypatch.setattr(module, "save_market_data", fake_save_market_data)

    result = module.run_collector(config)

    assert result == tmp_path / "market.json"
    assert bar_requests[0][1] == 120
    assert set(saved["bars"].keys()) == set(WATCHLIST + ["NVDA", "META"])
    assert saved["market_research"]["selected_symbols"] == ["NVDA", "META"]
    assert saved["market_regime"]["label"] == "risk_on"
    assert quote_requests[0] == tuple(WATCHLIST + ["NVDA", "META"])

    def exploding_collect_bars(_config, symbols=None, days=30):
        if days == 120:
            raise RuntimeError("scan unavailable")
        return {symbol: make_bars(start=100, step=0.2, days=days) for symbol in symbols}

    bar_requests.clear()
    quote_requests.clear()
    monkeypatch.setattr(module, "collect_bars", exploding_collect_bars)

    result = module.run_collector(config)

    assert result == tmp_path / "market.json"
    assert set(saved["bars"].keys()) == set(WATCHLIST + DEPLOYMENT_FALLBACK_SYMBOLS)
    assert saved["market_research"]["status"] == "fallback"
    assert saved["market_research"]["selected_symbols"] == DEPLOYMENT_FALLBACK_SYMBOLS
    assert saved["market_regime"]["label"] == "unknown"


def test_run_debate_prompt_mentions_research_candidates_section():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert "Research candidates:" in script
    assert "market_research" in script
    assert "Market regime:" in script
    assert "market_regime" in script


def test_run_debate_script_defaults_alpaca_paper_when_unset():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert '${ALPACA_PAPER:-1}' in script
