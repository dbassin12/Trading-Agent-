from __future__ import annotations

from typing import Any

DEPLOYMENT_BUCKET_MAP: dict[str, str] = {
    "TLT": "bonds",
    "IEF": "bonds",
    "SGOV": "bonds",
    "GLD": "gold",
    "USO": "oil",
    "XLE": "oil",
    "XOM": "oil",
    "CVX": "oil",
    "SPY": "index",
    "QQQ": "index",
    "IWM": "index",
    "DIA": "index",
    "VTI": "index",
    "AAPL": "blue_chip",
    "MSFT": "blue_chip",
    "AMZN": "blue_chip",
    "GOOGL": "blue_chip",
    "META": "blue_chip",
    "JPM": "blue_chip",
    "JNJ": "blue_chip",
    "PG": "blue_chip",
    "COST": "blue_chip",
    "UNH": "blue_chip",
}

THEME_BUCKET_MAP: dict[str, str] = {
    "NVDA": "semis",
    "AMD": "semis",
    "INTC": "semis",
    "AVGO": "semis",
    "TSM": "semis",
    "SMH": "semis",
    "META": "internet_platform",
    "GOOGL": "internet_platform",
    "AMZN": "internet_platform",
    "CRM": "internet_platform",
    "SPY": "index",
    "QQQ": "index",
    "IWM": "index",
    "DIA": "index",
    "VTI": "index",
    "TLT": "rates",
    "IEF": "rates",
    "SGOV": "rates",
    "GLD": "commodities",
    "USO": "commodities",
    "XLE": "commodities",
    "XOM": "commodities",
    "CVX": "commodities",
    "JNJ": "defensive",
    "PG": "defensive",
    "UNH": "defensive",
    "COST": "defensive",
}

# THEME_CONCENTRATION_LIMIT_PCT lives in trading_agent.policy_constants. Callers
# should import it from there directly.


def deployment_bucket_for_symbol(symbol: str | None) -> str:
    return DEPLOYMENT_BUCKET_MAP.get(str(symbol or "").upper(), "blue_chip")


def theme_bucket_for_symbol(symbol: str | None) -> str:
    normalized = str(symbol or "").upper()
    if normalized in THEME_BUCKET_MAP:
        return THEME_BUCKET_MAP[normalized]
    return "blue_chip"


def _coerce_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def long_position_theme_exposure(positions: list[dict[str, Any]]) -> dict[str, float]:
    exposures: dict[str, float] = {}
    for position in positions:
        qty = _coerce_float(position.get("qty"))
        market_value = _coerce_float(position.get("market_value"))
        if qty <= 0 or market_value <= 0:
            continue
        bucket = theme_bucket_for_symbol(position.get("symbol"))
        exposures[bucket] = round(exposures.get(bucket, 0.0) + market_value, 2)
    return exposures
