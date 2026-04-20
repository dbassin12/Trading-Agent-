"""Market research, regime detection, candidate generation, and deterministic portfolio review."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timezone
from statistics import mean
from typing import Any

from trading_agent.experiment import (
    allow_swing_defined_risk_options,
    is_single_name_swing_symbol,
    is_slow_swing_mode,
    is_swing_experiment_mode,
)
from trading_agent.deployment_buckets import (
    deployment_bucket_for_symbol,
    long_position_theme_exposure,
    theme_bucket_for_symbol,
)
from trading_agent.policy_constants import THEME_CONCENTRATION_LIMIT_PCT
from trading_agent.policy import CapitalDeploymentAssessment, CapitalDeploymentPolicy
from trading_agent.strategy import WATCHLIST
from trading_agent.technical import compute_indicators
from trading_agent.valuation import fetch_fundamentals

SCAN_UNIVERSE = [
    "SPY",
    "QQQ",
    "IWM",
    "SMH",
    "XLF",
    "XLE",
    "XLV",
    "AAPL",
    "MSFT",
    "NVDA",
    "AMD",
    "AMZN",
    "META",
    "GOOGL",
    "TSLA",
    "JPM",
    "XOM",
    "UNH",
    "COST",
    "CRM",
    "DIA",
    "VTI",
    "TLT",
    "IEF",
    "SGOV",
    "GLD",
    "USO",
    "JNJ",
    "PG",
    "CVX",
]

DEPLOYMENT_FALLBACK_SYMBOLS = [
    "TLT",
    "IEF",
    "SGOV",
    "GLD",
    "USO",
    "SPY",
    "DIA",
    "VTI",
    "AAPL",
    "MSFT",
    "JPM",
    "XOM",
    "JNJ",
]

_INDEX_SYMBOLS = ("SPY", "QQQ", "IWM")
_SECTOR_SYMBOLS = ("SMH", "XLF", "XLE", "XLV")
_REGIME_ONLY_SYMBOLS = set(_INDEX_SYMBOLS + _SECTOR_SYMBOLS)
_MIN_PRICE = 20.0
_MIN_AVG_VOLUME = 500_000
_MIN_DOLLAR_VOLUME = 25_000_000
_PORTFOLIO_REVIEW_MAX_WEIGHT = 0.20
_PORTFOLIO_REVIEW_ADD_WEIGHT = 0.08
_PORTFOLIO_EARNINGS_CAUTION_DAYS = 14


def _coerce_float(value: Any) -> float | None:
    try:
        if value in (None, "", "None"):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _portfolio_value(account: dict[str, Any] | None, positions: list[dict[str, Any]]) -> float | None:
    for key in ("portfolio_value", "equity"):
        resolved = _coerce_float((account or {}).get(key))
        if resolved and resolved > 0:
            return resolved

    market_value_total = 0.0
    found_value = False
    for position in positions:
        qty = _coerce_float(position.get("qty")) or 0.0
        market_value = _coerce_float(position.get("market_value"))
        if qty > 0 and market_value is not None and market_value > 0:
            market_value_total += market_value
            found_value = True
    return market_value_total if found_value else None


def _days_until(date_text: str | None, *, as_of: date) -> int | None:
    if not date_text:
        return None
    try:
        earnings_date = datetime.fromisoformat(str(date_text).replace("Z", "+00:00")).date()
    except ValueError:
        return None
    return (earnings_date - as_of).days


def _technical_review(symbol: str, bars: list[dict[str, Any]] | None) -> dict[str, Any]:
    if not bars or len(bars) < 20:
        return {
            "status": "unavailable",
            "trend": "unknown",
            "trend_score": 0,
            "strong_trend": False,
            "weak_trend": False,
            "summary": f"{symbol}: technicals unavailable",
        }

    indicators = compute_indicators(bars)
    if "error" in indicators:
        return {
            "status": "unavailable",
            "trend": "unknown",
            "trend_score": 0,
            "strong_trend": False,
            "weak_trend": False,
            "summary": f"{symbol}: technicals unavailable",
        }

    closes = [bar["close"] for bar in bars]
    latest_close = closes[-1]
    return_20d = _return_over_period(closes, periods=20)
    sma_20 = indicators.get("sma_20")
    sma_50 = indicators.get("sma_50")
    macd_histogram = indicators.get("macd_histogram") or 0.0
    rsi_14 = indicators.get("rsi_14") or 50.0
    volume_sma_20 = indicators.get("volume_sma_20")
    volume_ratio = (indicators.get("volume") or 0.0) / volume_sma_20 if volume_sma_20 else 1.0
    above_sma_20 = bool(sma_20 is not None and latest_close > sma_20)
    above_sma_50 = bool(sma_50 is not None and latest_close > sma_50)

    trend_score = 0
    trend_score += 1 if above_sma_20 else -1
    trend_score += 1 if above_sma_50 else -1
    trend_score += 1 if return_20d > 0.05 else (-1 if return_20d < -0.05 else 0)
    trend_score += 1 if macd_histogram > 0.01 else (-1 if macd_histogram < -0.01 else 0)
    trend_score += 1 if 45.0 <= rsi_14 <= 70.0 else (-1 if rsi_14 < 40.0 else 0)

    strong_trend = trend_score >= 3 and above_sma_20 and above_sma_50
    weak_trend = trend_score <= -2 and (not above_sma_20) and (not above_sma_50)
    trend = "strong" if strong_trend else "weak" if weak_trend else "mixed"

    summary_parts = [f"20d {return_20d:+.1%}"]
    summary_parts.append("above SMA20/SMA50" if above_sma_20 and above_sma_50 else "below key MAs" if weak_trend else "mixed vs moving averages")
    summary_parts.append("MACD+" if macd_histogram > 0 else "MACD-")
    summary_parts.append(f"RSI {rsi_14:.0f}")
    if volume_ratio >= 1.2:
        summary_parts.append(f"vol {volume_ratio:.1f}x")

    return {
        "status": "ok",
        "trend": trend,
        "trend_score": trend_score,
        "strong_trend": strong_trend,
        "weak_trend": weak_trend,
        "signals": {
            "return_20d": round(return_20d, 4),
            "above_sma_20": above_sma_20,
            "above_sma_50": above_sma_50,
            "macd_histogram": round(macd_histogram, 4),
            "rsi_14": round(rsi_14, 2),
            "volume_ratio": round(volume_ratio, 2),
        },
        "summary": ", ".join(summary_parts),
    }


def review_portfolio_holdings(
    positions: list[dict[str, Any]],
    *,
    account: dict[str, Any] | None = None,
    bars_by_symbol: dict[str, list[dict[str, Any]]] | None = None,
    fundamentals_by_symbol: dict[str, dict[str, Any]] | None = None,
    as_of: date | None = None,
    max_position_weight: float = _PORTFOLIO_REVIEW_MAX_WEIGHT,
    add_weight_threshold: float = _PORTFOLIO_REVIEW_ADD_WEIGHT,
    earnings_caution_days: int = _PORTFOLIO_EARNINGS_CAUTION_DAYS,
) -> dict[str, Any]:
    """Deterministically review current long holdings with hold/trim/exit/add actions."""
    long_positions = [position for position in positions if (_coerce_float(position.get("qty")) or 0.0) > 0]
    symbols = [str(position.get("symbol", "")).upper() for position in long_positions if position.get("symbol")]
    portfolio_value = _portfolio_value(account, long_positions)
    today = as_of or datetime.now(timezone.utc).date()
    bars_by_symbol = bars_by_symbol or {}
    fundamentals_by_symbol = fundamentals_by_symbol or fetch_fundamentals(symbols)

    reviews: list[dict[str, Any]] = []
    action_counts = {"hold": 0, "trim": 0, "exit": 0, "add": 0}

    for position in long_positions:
        symbol = str(position.get("symbol", "")).upper()
        qty = _coerce_float(position.get("qty")) or 0.0
        market_value = _coerce_float(position.get("market_value"))
        weight = None
        if portfolio_value and market_value is not None:
            weight = round(market_value / portfolio_value, 4)
        fundamentals = fundamentals_by_symbol.get(symbol) or {}
        technicals = _technical_review(symbol, bars_by_symbol.get(symbol))
        valuation_signal = str(fundamentals.get("valuation_signal") or "neutral")
        valuation_summary = fundamentals.get("summary") or "unavailable"
        next_earnings_date = fundamentals.get("next_earnings_date")
        days_to_earnings = _days_until(next_earnings_date, as_of=today)
        earnings_caution = days_to_earnings is not None and 0 <= days_to_earnings <= earnings_caution_days
        overconcentrated = weight is not None and weight >= max_position_weight
        underweight = weight is not None and weight <= add_weight_threshold

        action = "hold"
        reason = "Base case hold while evidence is mixed or incomplete."

        if valuation_signal == "expensive_weak_growth" and technicals["weak_trend"]:
            action = "exit"
            reason = "Expensive weak-growth profile plus weak technicals makes this an exit candidate."
        elif overconcentrated:
            action = "trim"
            reason = (
                f"Position is oversized at {weight:.1%} of portfolio"
                if weight is not None
                else "Position appears oversized versus portfolio concentration limits."
            )
        elif valuation_signal == "rerating_candidate" and technicals["strong_trend"] and underweight:
            action = "add"
            reason = "Rerating candidate with supportive trend and still underweight sizing."
        elif valuation_signal == "growth_premium" and technicals["strong_trend"]:
            action = "hold"
            reason = "Premium valuation is supported by strong trend, so hold rather than fight momentum."
        elif technicals["weak_trend"] and underweight:
            action = "hold"
            reason = "Weak tape, but position size is already small and does not force action alone."
        elif technicals["strong_trend"] and underweight:
            action = "add"
            reason = "Strong trend and modest size support adding if capital is available."

        caution_flags: list[str] = []
        if earnings_caution:
            caution_flags.append(f"earnings in {days_to_earnings}d")
            reason = f"{reason} Upcoming earnings in {days_to_earnings}d warrants caution."

        review = {
            "symbol": symbol,
            "shares": round(qty, 4),
            "market_value": round(market_value, 2) if market_value is not None else None,
            "portfolio_weight": weight,
            "unrealized_pl": _coerce_float(position.get("unrealized_pl")),
            "unrealized_plpc": _coerce_float(position.get("unrealized_plpc")),
            "technical_summary": technicals["summary"],
            "technical_state": technicals["trend"],
            "technical_signals": technicals.get("signals", {}),
            "valuation_signal": valuation_signal,
            "valuation_summary": valuation_summary,
            "next_earnings_date": next_earnings_date,
            "caution_flags": caution_flags,
            "action": action,
            "reason": reason,
        }
        reviews.append(review)
        action_counts[action] += 1

    reviews.sort(
        key=lambda item: (
            {"exit": 0, "trim": 1, "add": 2, "hold": 3}.get(item["action"], 9),
            -(item.get("portfolio_weight") or 0.0),
            item["symbol"],
        )
    )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of_date": today.isoformat(),
        "portfolio_value": round(portfolio_value, 2) if portfolio_value is not None else None,
        "heuristics": {
            "max_position_weight_for_trim": max_position_weight,
            "add_weight_threshold": add_weight_threshold,
            "earnings_caution_days": earnings_caution_days,
            "rules": [
                "oversized concentration => trim",
                "expensive_weak_growth + weak technicals => exit",
                "growth_premium + strong trend => hold unless overconcentrated",
                "rerating_candidate + good trend + underweight => add",
                "upcoming earnings => caution flag",
            ],
        },
        "holdings": reviews,
        "summary": (
            f"Reviewed {len(reviews)} long holdings: "
            f"{action_counts['hold']} hold, {action_counts['trim']} trim, "
            f"{action_counts['exit']} exit, {action_counts['add']} add."
        ),
    }


def _return_over_period(closes: list[float], periods: int = 20) -> float:
    if len(closes) <= periods:
        return 0.0
    start = closes[-(periods + 1)]
    return (closes[-1] / start) - 1 if start else 0.0


def _format_pct(value: float) -> str:
    return f"{value:.0%}"


def _distance_from_reference(latest_value: float, reference_value: float | None) -> float:
    if not reference_value:
        return 0.0
    return abs((latest_value / reference_value) - 1)


def _regime_long_threshold(regime_label: str, index_trend: str) -> int:
    if regime_label == "risk_on":
        return 7
    if regime_label == "trend" and index_trend == "bullish":
        return 7
    if regime_label == "chop":
        return 8
    return 9


def _selection_threshold(regime_label: str) -> float:
    if regime_label == "risk_on":
        return 6.5
    if regime_label == "trend":
        return 6.8
    if regime_label == "chop":
        return 7.2
    return 9.5


def _deployment_bucket(symbol: str) -> str:
    return deployment_bucket_for_symbol(symbol)


def _is_theme_concentration_available(symbol: str, positions: list[dict[str, Any]]) -> bool:
    exposures = long_position_theme_exposure(positions)
    invested_value = sum(exposures.values())
    if invested_value <= 0:
        return True
    bucket = theme_bucket_for_symbol(symbol)
    return (exposures.get(bucket, 0.0) / invested_value) < THEME_CONCENTRATION_LIMIT_PCT


def _deployment_priority(bucket: str, regime_label: str) -> float:
    if regime_label == "risk_off":
        priorities = {"bonds": 3.2, "gold": 2.7, "index": 1.3, "blue_chip": 1.1, "oil": 0.1}
    elif regime_label in {"trend", "risk_on"}:
        priorities = {"index": 2.5, "blue_chip": 2.2, "oil": 1.4, "gold": 0.8, "bonds": 0.4}
    elif regime_label == "chop":
        priorities = {"bonds": 2.0, "gold": 1.8, "index": 1.7, "blue_chip": 1.5, "oil": 0.8}
    else:
        priorities = {"bonds": 2.4, "gold": 2.0, "index": 1.8, "blue_chip": 1.6, "oil": 0.7}
    return priorities.get(bucket, 0.0)


def _deployment_threshold(regime_label: str, deployment: CapitalDeploymentAssessment | None) -> float:
    base = _selection_threshold(regime_label)
    if deployment is None or not deployment.is_underinvested:
        return base
    if deployment.bias == "deploy":
        return base - (1.4 if regime_label in {None, "unknown", "chop", "risk_off"} else 0.9)
    if deployment.bias == "nudge_deploy":
        return base - 0.45
    if deployment.bias == "watchful_deploy":
        return base - 0.65
    return base


def _tier_for_score(long_score: int) -> str:
    if long_score >= 9:
        return "tier_1"
    if long_score >= 7:
        return "tier_2"
    return "tier_3"


def _describe_entry_setup(
    *,
    latest_close: float,
    high_20d: float,
    above_sma_20: bool,
    above_sma_50: bool,
    return_5d: float,
    volume_ratio: float,
) -> tuple[str, str]:
    distance_from_high_20d = _distance_from_reference(latest_close, high_20d)
    if distance_from_high_20d <= 0.015 and return_5d >= 0.04 and volume_ratio >= 1.25:
        return "breakout", "Breakout continuation with volume confirmation."
    if above_sma_20 and above_sma_50 and 0.015 < distance_from_high_20d <= 0.06 and return_5d > 0:
        return "pullback", "Buyable pullback holding trend support."
    if above_sma_20 and above_sma_50 and volume_ratio >= 1.0:
        return "trend", "Trend continuation while price stays above moving averages."
    return "watch", "Not yet clean enough for an immediate long entry."


def _parse_iso_date(value: Any) -> date | None:
    if value in (None, "", "None"):
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _has_near_term_catalyst(fundamentals: dict[str, Any] | None, *, as_of: date | None = None) -> bool:
    next_earnings = _parse_iso_date((fundamentals or {}).get("next_earnings_date"))
    if next_earnings is None:
        return False
    today = as_of or datetime.now(timezone.utc).date()
    days_until = (next_earnings - today).days
    return 0 <= days_until <= 45


def _slow_swing_preference_score(candidate: dict[str, Any]) -> float:
    fundamentals = candidate.get("fundamentals") or {}
    signals = candidate.get("signals") or {}
    setup_type = str(candidate.get("setup_type") or "")
    tier = str(candidate.get("tier") or "")
    valuation_signal = str(fundamentals.get("valuation_signal") or "").lower()
    return_20d = float(signals.get("return_20d") or 0.0)
    distance_from_high_raw = signals.get("distance_from_high_20d")
    distance_from_high_20d = float(1.0 if distance_from_high_raw is None else distance_from_high_raw)

    boost = 0.0
    boost += {"pullback": 1.0, "breakout": 0.85, "trend": 0.45}.get(setup_type, 0.0)
    boost += {"tier_1": 0.8, "tier_2": 0.4}.get(tier, 0.0)
    if return_20d >= 0.12:
        boost += 0.8
    elif return_20d >= 0.06:
        boost += 0.45
    if distance_from_high_20d <= 0.03:
        boost += 0.35
    if valuation_signal in {"rerating_candidate", "growth_premium", "compounder"}:
        boost += 0.65
    if _has_near_term_catalyst(fundamentals):
        boost += 0.4
    return round(float(candidate.get("score", 0.0)) + boost, 2)


def _is_slow_swing_deployable_candidate(
    candidate: dict[str, Any],
    *,
    deployment: CapitalDeploymentAssessment | None,
    regime_label: str,
    index_trend: str,
    selection_threshold: float,
) -> bool:
    if candidate.get("setup_ready"):
        return True
    if deployment is None or not deployment.is_underinvested or deployment.available_deployment_pct <= 0:
        return False
    if candidate.get("tier") not in {"tier_1", "tier_2"}:
        return False
    if candidate.get("setup_type") not in {"breakout", "pullback", "trend"}:
        return False

    signals = candidate.get("signals") or {}
    if not bool(signals.get("above_sma_20")) or not bool(signals.get("above_sma_50")):
        return False
    if float(signals.get("return_20d") or 0.0) < 0.06:
        return False
    distance_from_high_raw = signals.get("distance_from_high_20d")
    distance_from_high_20d = float(1.0 if distance_from_high_raw is None else distance_from_high_raw)
    if distance_from_high_20d > 0.08:
        return False
    if int(candidate.get("long_score") or 0) < max(_regime_long_threshold(regime_label, index_trend) - 1, 6):
        return False
    return _slow_swing_preference_score(candidate) >= max(selection_threshold + 0.5, 6.5)


def _build_swing_trade_expression(
    *,
    symbol: str,
    latest_close: float,
    setup_ready: bool,
    setup_type: str,
    long_score: int,
    fundamentals: dict[str, Any] | None,
    signals: dict[str, Any],
) -> dict[str, Any] | None:
    if not allow_swing_defined_risk_options() or not setup_ready or not is_single_name_swing_symbol(symbol):
        return None

    valuation_signal = str((fundamentals or {}).get("valuation_signal") or "").lower()
    prefer_call_spread = (
        valuation_signal == "growth_premium"
        or float(signals.get("rsi_14") or 0.0) >= 67.0
        or latest_close >= 180.0
    )
    strategy = "call_debit_spread" if prefer_call_spread else "long_call"
    target_dte_days = [21, 45] if prefer_call_spread else [14, 35]
    target_delta = [0.35, 0.55] if prefer_call_spread else [0.45, 0.65]
    summary = (
        f"Defined-risk options allowed: prefer a {'bull call spread' if prefer_call_spread else 'long call'} on {symbol} "
        f"instead of stock when the swing thesis is asymmetric. Target roughly {target_dte_days[0]}-{target_dte_days[1]} DTE "
        f"and {target_delta[0]:.2f}-{target_delta[1]:.2f} delta exposure."
    )
    legs = (
        [
            f"Buy 1 near-the-money/first OTM call on {symbol}",
            "Sell 1 further OTM call in the same expiration to cap debit and max loss",
        ]
        if prefer_call_spread
        else [f"Buy 1 near-the-money/first OTM call on {symbol}"]
    )
    execution_supported = strategy == "long_call"
    execution_blocker = None
    if not execution_supported:
        execution_blocker = (
            "paper options execution currently supports only single-leg long calls; "
            "multi-leg call debit spreads remain blocked"
        )

    return {
        "asset_class": "option",
        "structure": strategy,
        "direction": "bullish",
        "defined_risk": True,
        "preferred": True,
        "rationale": "options_asymmetric_upside_vs_stock",
        "summary": summary,
        "target_dte_days": target_dte_days,
        "target_delta_range": target_delta,
        "time_horizon": "multi_day_swing",
        "same_day_timing": False,
        "min_holding_period_days": 2,
        "underlying_reference_price": round(latest_close, 2),
        "swing_holding_period_days": [5, 20],
        "entry_legs": legs,
        "research_supported": True,
        "execution_supported": execution_supported,
        "execution_blocker": execution_blocker,
        "selection_basis": {
            "setup_type": setup_type,
            "long_score": long_score,
            "valuation_signal": valuation_signal or None,
        },
    }


def _summarize_candidate(
    symbol: str,
    bars: list[dict],
    regime: dict | None = None,
    fundamentals: dict[str, Any] | None = None,
) -> dict | None:
    if len(bars) < 50:
        return None

    indicators = compute_indicators(bars)
    if "error" in indicators:
        return None

    closes = [bar["close"] for bar in bars]
    volumes = [bar["volume"] for bar in bars]
    latest_close = closes[-1]
    avg_volume_20 = mean(volumes[-20:])
    avg_dollar_volume_20 = latest_close * avg_volume_20

    if latest_close < _MIN_PRICE:
        return None
    if avg_volume_20 < _MIN_AVG_VOLUME:
        return None
    if avg_dollar_volume_20 < _MIN_DOLLAR_VOLUME:
        return None

    return_5d = _return_over_period(closes, periods=5)
    return_10d = _return_over_period(closes, periods=10)
    return_20d = _return_over_period(closes, periods=20)
    high_20d = max(closes[-20:])
    distance_from_high_20d = _distance_from_reference(latest_close, high_20d)
    volume_sma_20 = indicators["volume_sma_20"] or avg_volume_20
    volume_ratio = volumes[-1] / volume_sma_20 if volume_sma_20 else 1.0
    rsi_14 = indicators["rsi_14"] or 50.0
    macd_histogram = indicators["macd_histogram"] or 0.0
    sma_20 = indicators.get("sma_20")
    sma_50 = indicators.get("sma_50")
    above_sma_20 = bool(sma_20 is not None and latest_close > sma_20)
    above_sma_50 = bool(sma_50 is not None and latest_close > sma_50)

    if return_20d <= 0 and not above_sma_20 and macd_histogram <= 0:
        return None

    filters = {
        "trend": above_sma_20 and above_sma_50,
        "momentum_20d": return_20d >= 0.05,
        "momentum_10d": return_10d >= 0.02,
        "volume_confirmation": volume_ratio >= 1.1,
        "macd_confirmation": macd_histogram > 0,
        "rsi_supportive": 50.0 <= rsi_14 <= 72.0,
        "near_breakout_zone": distance_from_high_20d <= 0.04,
    }
    passed_filters = [name for name, passed in filters.items() if passed]
    failed_filters = [name for name, passed in filters.items() if not passed]

    regime_label = regime.get("label", "unknown") if isinstance(regime, dict) else "unknown"
    index_trend = regime.get("index_posture", {}).get("trend", "unknown") if isinstance(regime, dict) else "unknown"
    regime_tailwind = 1 if regime_label == "risk_on" else 0
    if regime_label == "trend" and index_trend == "bullish":
        regime_tailwind = 1
    elif regime_label == "risk_off":
        regime_tailwind = -1

    long_score = sum(1 for passed in filters.values() if passed) + regime_tailwind
    setup_type, entry_trigger = _describe_entry_setup(
        latest_close=latest_close,
        high_20d=high_20d,
        above_sma_20=above_sma_20,
        above_sma_50=above_sma_50,
        return_5d=return_5d,
        volume_ratio=volume_ratio,
    )
    long_score += {"breakout": 2, "pullback": 1, "trend": 1, "watch": 0}[setup_type]
    ready_threshold = _regime_long_threshold(regime_label, index_trend)
    setup_ready = long_score >= ready_threshold and setup_type != "watch"

    score = round(
        (return_20d * 100)
        + (return_10d * 40)
        + (2.0 if above_sma_20 else -1.5)
        + (2.5 if above_sma_50 else -1.0)
        + (1.5 if macd_histogram > 0 else -0.75)
        + min(volume_ratio, 3.0)
        + max(0.0, 2.0 - abs(rsi_14 - 60.0) / 10.0)
        + max(0.0, 1.5 - (distance_from_high_20d * 20))
        + long_score,
        2,
    )

    summary_parts = [f"20d return {return_20d:.1%}"]
    if above_sma_20 and above_sma_50:
        summary_parts.append("trading above SMA20/SMA50")
    elif above_sma_20:
        summary_parts.append("holding above SMA20")
    if macd_histogram > 0:
        summary_parts.append("MACD positive")
    if volume_ratio > 1.1:
        summary_parts.append(f"volume {volume_ratio:.1f}x 20d average")
    if distance_from_high_20d <= 0.04:
        summary_parts.append(f"within {distance_from_high_20d:.1%} of 20d high")
    if fundamentals and fundamentals.get("summary"):
        summary_parts.append(f"valuation {fundamentals['summary']}")

    signals = {
        "return_5d": round(return_5d, 4),
        "return_10d": round(return_10d, 4),
        "return_20d": round(return_20d, 4),
        "volume_ratio": round(volume_ratio, 2),
        "rsi_14": round(rsi_14, 2),
        "macd_histogram": round(macd_histogram, 4),
        "above_sma_20": above_sma_20,
        "above_sma_50": above_sma_50,
        "avg_dollar_volume_20": round(avg_dollar_volume_20, 2),
        "distance_from_high_20d": round(distance_from_high_20d, 4),
    }
    trade_expression = _build_swing_trade_expression(
        symbol=symbol,
        latest_close=latest_close,
        setup_ready=setup_ready,
        setup_type=setup_type,
        long_score=long_score,
        fundamentals=fundamentals,
        signals=signals,
    )
    if trade_expression is not None:
        summary_parts.append(trade_expression["summary"])

    return {
        "symbol": symbol,
        "score": score,
        "long_score": long_score,
        "deployment_bucket": _deployment_bucket(symbol),
        "tier": _tier_for_score(long_score),
        "setup_type": setup_type,
        "setup_ready": setup_ready,
        "entry_trigger": entry_trigger,
        "summary": ", ".join(summary_parts),
        "fundamentals": fundamentals,
        "trade_expression": trade_expression,
        "passed_filters": passed_filters,
        "failed_filters": failed_filters,
        "signals": signals,
    }


def detect_market_regime(universe_bars: dict[str, list[dict]]) -> dict:
    """Classify the current tape from the existing universe scan data."""
    snapshots: dict[str, dict] = {}

    for symbol, bars in universe_bars.items():
        if len(bars) < 50:
            continue
        indicators = compute_indicators(bars)
        if "error" in indicators:
            continue

        closes = [bar["close"] for bar in bars]
        latest_close = closes[-1]
        sma_20 = indicators.get("sma_20")
        sma_50 = indicators.get("sma_50")
        return_20d = _return_over_period(closes, periods=20)
        daily_returns = [
            abs((closes[idx] / closes[idx - 1]) - 1)
            for idx in range(max(1, len(closes) - 10), len(closes))
            if closes[idx - 1]
        ]
        snapshots[symbol] = {
            "close": latest_close,
            "return_20d": return_20d,
            "above_sma_20": bool(sma_20 is not None and latest_close > sma_20),
            "above_sma_50": bool(sma_50 is not None and latest_close > sma_50),
            "daily_move_abs_mean_10d": mean(daily_returns) if daily_returns else 0.0,
        }

    if not snapshots:
        return {
            "status": "fallback",
            "label": "unknown",
            "summary": "Regime unavailable: insufficient market history in the scan universe.",
            "breadth": {"eligible_count": 0, "pct_above_sma20": 0.0, "pct_above_sma50": 0.0},
            "index_posture": {"trend": "unknown", "leaders": [], "avg_return_20d": 0.0},
            "volatility_proxy": {"symbol": "SPY", "state": "unknown", "avg_abs_move_10d": 0.0},
            "sector_posture": {"leader": None, "laggard": None, "returns_20d": {}},
        }

    eligible_count = len(snapshots)
    pct_above_sma20 = sum(1 for snap in snapshots.values() if snap["above_sma_20"]) / eligible_count
    pct_above_sma50 = sum(1 for snap in snapshots.values() if snap["above_sma_50"]) / eligible_count

    index_snaps = {symbol: snapshots[symbol] for symbol in _INDEX_SYMBOLS if symbol in snapshots}
    bullish_indices = [
        symbol
        for symbol, snap in index_snaps.items()
        if snap["above_sma_20"] and snap["above_sma_50"] and snap["return_20d"] > 0
    ]
    bearish_indices = [
        symbol
        for symbol, snap in index_snaps.items()
        if (not snap["above_sma_20"]) and (not snap["above_sma_50"]) and snap["return_20d"] < 0
    ]
    avg_index_return_20d = mean(snap["return_20d"] for snap in index_snaps.values()) if index_snaps else 0.0
    if len(bullish_indices) >= 2:
        index_trend = "bullish"
    elif len(bearish_indices) >= 2:
        index_trend = "bearish"
    else:
        index_trend = "mixed"

    spy_snap = snapshots.get("SPY")
    vol_value = spy_snap["daily_move_abs_mean_10d"] if spy_snap else 0.0
    if vol_value >= 0.025:
        vol_state = "elevated"
    elif vol_value >= 0.012:
        vol_state = "normal"
    else:
        vol_state = "calm"

    sector_returns = {
        symbol: round(snapshots[symbol]["return_20d"], 4)
        for symbol in _SECTOR_SYMBOLS
        if symbol in snapshots
    }
    sector_leader = max(sector_returns, key=sector_returns.get) if sector_returns else None
    sector_laggard = min(sector_returns, key=sector_returns.get) if sector_returns else None

    if pct_above_sma20 <= 0.35 and (avg_index_return_20d <= -0.03 or len(bearish_indices) >= 2):
        label = "risk_off"
    elif pct_above_sma20 >= 0.65 and avg_index_return_20d >= 0.03 and len(bullish_indices) >= 2:
        label = "risk_on"
    elif index_trend in {"bullish", "bearish"} and abs(avg_index_return_20d) >= 0.02:
        label = "trend"
    else:
        label = "chop"

    regime_title = {
        "risk_on": "Risk-on tape",
        "risk_off": "Risk-off tape",
        "trend": f"Trend tape ({index_trend})",
        "chop": "Choppy tape",
        "unknown": "Unknown regime",
    }[label]

    summary = (
        f"{regime_title}: breadth {_format_pct(pct_above_sma20)} above SMA20, "
        f"indices {index_trend} ({', '.join(bullish_indices or bearish_indices or index_snaps.keys())}), "
        f"volatility {vol_state}, sector leader {sector_leader or 'n/a'}"
    )
    if sector_laggard and sector_laggard != sector_leader:
        summary += f", laggard {sector_laggard}"
    summary += "."

    return {
        "status": "ok",
        "label": label,
        "summary": summary,
        "breadth": {
            "eligible_count": eligible_count,
            "pct_above_sma20": round(pct_above_sma20, 3),
            "pct_above_sma50": round(pct_above_sma50, 3),
        },
        "index_posture": {
            "trend": index_trend,
            "leaders": bullish_indices,
            "laggards": bearish_indices,
            "avg_return_20d": round(avg_index_return_20d, 4),
        },
        "volatility_proxy": {
            "symbol": "SPY",
            "state": vol_state,
            "avg_abs_move_10d": round(vol_value, 4),
        },
        "sector_posture": {
            "leader": sector_leader,
            "laggard": sector_laggard,
            "returns_20d": sector_returns,
        },
    }


def _build_long_entry_strategy(candidates: list[dict], regime: dict) -> dict:
    ready_candidates = [candidate for candidate in candidates if candidate.get("setup_ready")]
    if ready_candidates:
        return {
            "status": "ready",
            "ready_count": len(ready_candidates),
            "top_symbol": ready_candidates[0]["symbol"],
            "summary": (
                f"{len(ready_candidates)} setup-ready long candidates in {regime.get('label', 'unknown')} regime; "
                f"top focus {ready_candidates[0]['symbol']}."
            ),
        }
    return {
        "status": "standby",
        "ready_count": 0,
        "top_symbol": candidates[0]["symbol"] if candidates else None,
        "summary": (
            "No setup-ready long entries yet; keep ranked names in debate context but allow hold "
            "until a clean trigger appears."
        ),
    }


def _build_deployment_fallback_candidates(
    *,
    candidates: list[dict[str, Any]],
    universe_bars: dict[str, list[dict]],
    fallback_symbols: list[str],
    regime: dict[str, Any],
    deployment: CapitalDeploymentAssessment | None,
    top_n: int,
) -> list[dict[str, Any]]:
    regime_label = regime.get("label", "unknown")
    preferred_symbols = list(dict.fromkeys(fallback_symbols + DEPLOYMENT_FALLBACK_SYMBOLS))
    candidate_map = {candidate["symbol"]: dict(candidate) for candidate in candidates}

    for symbol in preferred_symbols:
        if symbol in candidate_map:
            continue
        bars = universe_bars.get(symbol)
        if not bars:
            continue
        candidate = _summarize_candidate(symbol, bars, regime)
        if candidate is not None:
            candidate_map[symbol] = candidate

    deployment_candidates: list[dict[str, Any]] = []
    deployment_bonus = min((deployment.deployment_gap_pct * 10) if deployment is not None else 0.0, 2.0)

    for symbol in preferred_symbols:
        candidate = candidate_map.get(symbol)
        if candidate is None:
            continue
        enriched = dict(candidate)
        bucket = enriched.get("deployment_bucket", _deployment_bucket(symbol))
        enriched["deployment_bucket"] = bucket
        priority = _deployment_priority(bucket, regime_label)
        enriched["deployment_rank_score"] = round(
            float(enriched.get("score", 0.0))
            + priority
            + deployment_bonus
            + (0.4 if enriched.get("setup_ready") else 0.0),
            2,
        )
        deployment_candidates.append(enriched)

    deployment_candidates.sort(
        key=lambda item: (-item["deployment_rank_score"], -item["score"], -item["long_score"], item["symbol"])
    )
    return deployment_candidates[:top_n]


def generate_market_research(
    universe_bars: dict[str, list[dict]],
    top_n: int = 5,
    fallback_symbols: list[str] | None = None,
    account: dict[str, Any] | None = None,
    positions: list[dict[str, Any]] | None = None,
    fundamentals_provider: Callable[[list[str]], dict[str, dict[str, Any]]] | Any | None = None,
) -> dict:
    """Rank a broader universe and return debate-ready candidates plus regime context."""
    swing_experiment_mode = is_swing_experiment_mode()
    slow_swing_mode = is_slow_swing_mode()
    fallback_symbols = fallback_symbols or DEPLOYMENT_FALLBACK_SYMBOLS
    try:
        regime = detect_market_regime(universe_bars)
    except Exception as exc:  # pragma: no cover - defensive fallback
        regime = {
            "status": "fallback",
            "label": "unknown",
            "summary": f"Regime calculation failed ({exc}).",
            "breadth": {"eligible_count": 0, "pct_above_sma20": 0.0, "pct_above_sma50": 0.0},
            "index_posture": {"trend": "unknown", "leaders": [], "laggards": [], "avg_return_20d": 0.0},
            "volatility_proxy": {"symbol": "SPY", "state": "unknown", "avg_abs_move_10d": 0.0},
            "sector_posture": {"leader": None, "laggard": None, "returns_20d": {}},
        }

    research_symbols = [symbol for symbol in universe_bars if symbol not in _REGIME_ONLY_SYMBOLS]
    fundamentals_by_symbol = fetch_fundamentals(research_symbols, provider=fundamentals_provider)

    candidates = []
    for symbol, bars in universe_bars.items():
        if symbol in _REGIME_ONLY_SYMBOLS:
            continue
        candidate = _summarize_candidate(symbol, bars, regime, fundamentals=fundamentals_by_symbol.get(symbol))
        if candidate is not None:
            candidates.append(candidate)

    candidates.sort(key=lambda item: (-item["score"], -item["long_score"], item["symbol"]))
    single_name_candidates = [candidate for candidate in candidates if is_single_name_swing_symbol(candidate.get("symbol"))]
    long_entry_board = single_name_candidates if swing_experiment_mode else candidates
    long_entry_strategy = _build_long_entry_strategy(long_entry_board, regime)
    deployment = CapitalDeploymentPolicy(market_regime=regime).evaluate(
        account=account,
        positions=positions or [],
    )

    regime_label = regime.get("label", "unknown")
    index_trend = regime.get("index_posture", {}).get("trend", "unknown") if isinstance(regime, dict) else "unknown"
    selection_threshold = _deployment_threshold(regime_label, deployment)
    selected_pool = long_entry_board if swing_experiment_mode else candidates
    selected = [candidate for candidate in selected_pool if candidate["score"] >= selection_threshold][:top_n]
    if positions:
        selected = [candidate for candidate in selected if _is_theme_concentration_available(candidate["symbol"], positions)]
    if swing_experiment_mode:
        if slow_swing_mode:
            selected = [
                candidate
                for candidate in selected_pool
                if candidate["score"] >= selection_threshold
                and _is_slow_swing_deployable_candidate(
                    candidate,
                    deployment=deployment,
                    regime_label=regime_label,
                    index_trend=index_trend,
                    selection_threshold=selection_threshold,
                )
            ]
            selected.sort(
                key=lambda item: (-_slow_swing_preference_score(item), -item["score"], -item["long_score"], item["symbol"])
            )
            selected = selected[:top_n]
        else:
            selected = [candidate for candidate in selected if candidate.get("setup_ready")][:top_n]

    deployment_candidates: list[dict[str, Any]] = []
    if not swing_experiment_mode:
        deployment_candidates = _build_deployment_fallback_candidates(
            candidates=candidates,
            universe_bars=universe_bars,
            fallback_symbols=fallback_symbols,
            regime=regime,
            deployment=deployment,
            top_n=top_n,
        )
        if positions:
            deployment_candidates = [
                candidate for candidate in deployment_candidates if _is_theme_concentration_available(candidate["symbol"], positions)
            ]
    should_promote_deployment_board = (
        deployment is not None
        and deployment.is_underinvested
        and deployment.available_deployment_pct > 0
        and bool(deployment_candidates)
        and (not selected or long_entry_strategy.get("status") != "ready")
    )

    if should_promote_deployment_board:
        selected_symbols = [candidate["symbol"] for candidate in deployment_candidates]
        lead_symbol = deployment_candidates[0]["symbol"]
        return {
            "status": "deploy_fallback",
            "summary": (
                "Clean primary equity setups are not strong enough to absorb excess cash, but the portfolio is underinvested and has deployable cash. "
                f"Promoting a diversified fallback board led by {lead_symbol}. Regime: {regime['summary']}"
            ),
            "selected_symbols": selected_symbols,
            "candidates": deployment_candidates,
            "universe_size": len(universe_bars),
            "selection_count": len(selected_symbols),
            "regime": regime,
            "capital_deployment": deployment.to_dict(),
            "long_entry_strategy": {
                "status": "deploy_fallback",
                "ready_count": sum(1 for candidate in deployment_candidates if candidate.get("setup_ready")),
                "top_symbol": lead_symbol,
                "summary": (
                    f"Underinvestment bias {deployment.bias}: use fallback deployment board across bonds, gold, oil, index, and blue-chip exposures before defaulting to hold. "
                    f"Top fallback candidate {lead_symbol}."
                ),
            },
        }

    if swing_experiment_mode and not selected:
        top_watch_names = single_name_candidates[:top_n]
        mode_label = "slow_swing" if slow_swing_mode else "swing"
        no_trade_summary = (
            "Slow swing mode is active: passive-beta fallback deployment is disabled and no strong multi-day "
            "single-name swing thesis qualified for deployment. Keep any 30% reserve as tactical dry powder rather "
            "than a permanent cash target. HOLD / NO TRADE. "
            if slow_swing_mode
            else "Swing experiment mode is active: passive-beta fallback deployment is disabled and no setup-ready "
            "single-name swing trade qualified. HOLD / NO TRADE. "
        )
        strategy_summary = (
            "Slow swing mode requires a real multi-day single-name thesis with enough edge to justify deployment. "
            "Passive-beta fallback is blocked, dry powder is tactical rather than a fixed 30% cash anchor, and HOLD / NO TRADE remains correct when the board is weak."
            if slow_swing_mode
            else "Swing experiment mode requires a real single-name setup-ready trade. "
            "Passive-beta fallback is blocked, so stay in HOLD / NO TRADE until one appears."
        )
        return {
            "status": "no_trade",
            "summary": (
                f"{no_trade_summary}Regime: {regime['summary']}"
            ),
            "selected_symbols": [],
            "candidates": top_watch_names,
            "universe_size": len(universe_bars),
            "selection_count": 0,
            "regime": regime,
            "capital_deployment": deployment.to_dict() if deployment is not None else None,
            "long_entry_strategy": {
                **long_entry_strategy,
                "status": "no_trade",
                "mode": mode_label,
                "summary": strategy_summary,
            },
        }

    if not selected:
        return {
            "status": "fallback",
            "summary": (
                "No qualifying scan candidates; falling back to deployment watchlist. "
                f"Regime: {regime['summary']}"
            ),
            "selected_symbols": list(fallback_symbols),
            "candidates": [],
            "universe_size": len(universe_bars),
            "selection_count": len(fallback_symbols),
            "regime": regime,
            "capital_deployment": deployment.to_dict() if deployment is not None else None,
            "long_entry_strategy": {**long_entry_strategy, "status": "standby"},
        }

    selected_symbols = [candidate["symbol"] for candidate in selected]
    return {
        "status": "ok",
        "summary": (
            "Selected top liquid long setups from the broader scan universe. "
            f"Regime: {regime['summary']}"
        ),
        "selected_symbols": selected_symbols,
        "candidates": selected,
        "universe_size": len(universe_bars),
        "selection_count": len(selected_symbols),
        "regime": regime,
        "capital_deployment": deployment.to_dict() if deployment is not None else None,
        "long_entry_strategy": long_entry_strategy,
    }
