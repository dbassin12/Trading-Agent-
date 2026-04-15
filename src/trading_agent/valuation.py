"""Valuation and fundamental helpers for debate context and portfolio review."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

import requests

_VALUATION_FIELDS = (
    "trailing_pe",
    "forward_pe",
    "price_to_sales",
    "ev_to_ebitda",
    "revenue_growth",
    "earnings_growth",
    "next_earnings_date",
    "current_price",
    "owner_earnings_per_share",
    "net_income_per_share",
    "depreciation_and_amortization_per_share",
    "maintenance_capex_per_share",
    "dividend_per_share",
    "tangible_book_value_per_share",
    "historical_pe_average",
    "historical_ptbv_average",
    "discount_rate",
    "terminal_growth_rate",
    "projection_years",
    "target_annual_return",
    "sector",
    "industry",
    "is_bank",
    "growth_scenarios",
    "scenario_weights",
    "derivation_flags",
)


def _coerce_float(value: Any) -> float | None:
    if value in (None, "", "None"):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_rate(value: Any) -> float | None:
    resolved = _coerce_float(value)
    if resolved is None:
        return None
    if abs(resolved) > 1:
        return resolved / 100.0
    return resolved


def _extract_raw(value: Any) -> Any:
    if isinstance(value, Mapping):
        if "raw" in value:
            return value.get("raw")
        if "fmt" in value:
            return value.get("fmt")
    return value


def _normalize_date(value: Any) -> str | None:
    raw = _extract_raw(value)
    if raw in (None, "", "None"):
        return None
    if isinstance(raw, (int, float)):
        return datetime.utcfromtimestamp(float(raw)).date().isoformat()
    text = str(raw).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return text


def _normalize_rate_mapping(value: Any) -> dict[str, float] | None:
    if not isinstance(value, Mapping):
        return None
    normalized: dict[str, float] = {}
    for key in ("bear", "base", "bull"):
        rate = _coerce_rate(value.get(key))
        if rate is None:
            return None
        normalized[key] = rate
    return normalized


def _normalize_weight_mapping(value: Any) -> dict[str, float] | None:
    if not isinstance(value, Mapping):
        return None
    weights: dict[str, float] = {}
    total = 0.0
    for key in ("bear", "base", "bull"):
        weight = _coerce_float(value.get(key))
        if weight is None or weight < 0:
            return None
        weights[key] = weight
        total += weight
    if total <= 0:
        return None
    return {key: weight / total for key, weight in weights.items()}


def _safe_metric(payload: Mapping[str, Any], *path: Any) -> Any:
    current: Any = payload
    for part in path:
        if isinstance(part, int):
            if not isinstance(current, list) or part >= len(current):
                return None
            current = current[part]
            continue
        if not isinstance(current, Mapping):
            return None
        current = current.get(part)
    return _extract_raw(current)


def _is_bank_like(payload: Mapping[str, Any]) -> bool:
    if payload.get("is_bank") is True:
        return True
    label = " ".join(str(payload.get(field, "")).lower() for field in ("sector", "industry"))
    return any(token in label for token in ("bank", "financial", "financial services"))


def _discounted_cash_flow(value: float, growth: float, discount_rate: float, terminal_growth: float, years: int) -> float | None:
    if value <= 0 or years <= 0 or discount_rate <= terminal_growth:
        return None
    present_value = 0.0
    projected = value
    for year in range(1, years + 1):
        projected *= 1 + growth
        present_value += projected / ((1 + discount_rate) ** year)
    terminal_value = (projected * (1 + terminal_growth)) / (discount_rate - terminal_growth)
    return present_value + (terminal_value / ((1 + discount_rate) ** years))


def _historical_multiple_context(
    *,
    multiple_label: str,
    current_multiple: float | None,
    historical_average: float | None,
) -> dict[str, Any]:
    if current_multiple is None or historical_average is None or historical_average <= 0:
        return {
            "multiple_label": multiple_label,
            "current_multiple": current_multiple,
            "historical_average": historical_average,
            "premium_discount_pct": None,
            "signal": "unavailable",
        }

    premium_discount_pct = ((current_multiple / historical_average) - 1) * 100
    if premium_discount_pct <= -10:
        signal = "below_history"
    elif premium_discount_pct >= 10:
        signal = "above_history"
    else:
        signal = "near_history"
    return {
        "multiple_label": multiple_label,
        "current_multiple": current_multiple,
        "historical_average": historical_average,
        "premium_discount_pct": round(premium_discount_pct, 2),
        "signal": signal,
    }


def _confidence_from_flags(assumption_flags: list[str]) -> str:
    if not assumption_flags:
        return "high"
    if len(assumption_flags) <= 2:
        return "medium"
    return "low"


def _derive_growth_scenarios(
    revenue_growth: float | None,
    earnings_growth: float | None,
) -> tuple[dict[str, float] | None, list[str]]:
    observed = [value for value in (revenue_growth, earnings_growth) if value is not None]
    if not observed:
        return None, []

    base = sum(observed) / len(observed)
    bear = max(base - 0.05, -0.20)
    bull = min(base + 0.05, 0.30)
    return {
        "bear": round(bear, 4),
        "base": round(base, 4),
        "bull": round(bull, 4),
    }, ["derived_growth_scenarios"]


def _latest_series_value(values: list[Any]) -> float | None:
    for item in reversed(values):
        value = _coerce_float(_safe_metric(item, "reportedValue"))
        if value is not None:
            return value
    return None


def _series_values(values: list[Any]) -> list[float]:
    resolved: list[float] = []
    for item in values:
        value = _coerce_float(_safe_metric(item, "reportedValue"))
        if value is not None:
            resolved.append(value)
    return resolved


def _annualize_quarterly_series(values: list[Any], quarters: int = 4) -> float | None:
    series = _series_values(values)
    if len(series) < quarters:
        return None
    return sum(series[-quarters:])


def _growth_from_quarterly_series(values: list[Any]) -> float | None:
    series = _series_values(values)
    if len(series) >= 5 and series[-5] != 0:
        return (series[-1] / series[-5]) - 1
    if len(series) >= 2 and series[-2] != 0:
        return (series[-1] / series[-2]) - 1
    return None


def _mean_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return sum(values) / len(values)


def _merge_prefer_first(primary: Mapping[str, Any], fallback: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(fallback)
    merged.update({key: value for key, value in primary.items() if value not in (None, "", [], {})})
    return merged


def _build_phase1_valuation(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    current_price = _coerce_float(payload.get("current_price"))
    growth_scenarios = _normalize_rate_mapping(payload.get("growth_scenarios"))
    scenario_weights = _normalize_weight_mapping(payload.get("scenario_weights")) or {
        "bear": 0.25,
        "base": 0.5,
        "bull": 0.25,
    }
    discount_rate = _coerce_rate(payload.get("discount_rate")) or 0.10
    terminal_growth_rate = _coerce_rate(payload.get("terminal_growth_rate")) or 0.03
    projection_years = int(_coerce_float(payload.get("projection_years")) or 5)
    target_annual_return = _coerce_rate(payload.get("target_annual_return")) or 0.15
    assumption_flags: list[str] = list(payload.get("derivation_flags") or [])

    if current_price is None or current_price <= 0:
        assumption_flags.append("missing_current_price")
    if growth_scenarios is None:
        assumption_flags.append("missing_growth_scenarios")
    if discount_rate <= terminal_growth_rate:
        assumption_flags.append("discount_rate_not_above_terminal_growth")

    scenario_values: dict[str, float] = {}
    historical_context: dict[str, Any]
    valuation_method: str

    if _is_bank_like(payload):
        valuation_method = "ddm_ptbv"
        dividend_per_share = _coerce_float(payload.get("dividend_per_share"))
        tangible_book_value_per_share = _coerce_float(payload.get("tangible_book_value_per_share"))
        historical_ptbv_average = _coerce_float(payload.get("historical_ptbv_average"))
        if dividend_per_share is None or dividend_per_share <= 0:
            assumption_flags.append("missing_dividend_per_share")
        if tangible_book_value_per_share is None or tangible_book_value_per_share <= 0:
            assumption_flags.append("missing_tangible_book_value_per_share")
        if historical_ptbv_average is None or historical_ptbv_average <= 0:
            assumption_flags.append("missing_historical_ptbv_average")

        if growth_scenarios is not None and dividend_per_share and discount_rate > terminal_growth_rate:
            for case, growth in growth_scenarios.items():
                ddm_value = _discounted_cash_flow(
                    dividend_per_share,
                    growth,
                    discount_rate,
                    terminal_growth_rate,
                    projection_years,
                )
                ptbv_value = None
                if tangible_book_value_per_share and historical_ptbv_average:
                    ptbv_value = tangible_book_value_per_share * historical_ptbv_average
                if ddm_value is not None and ptbv_value is not None:
                    scenario_values[case] = (ddm_value * 0.5) + (ptbv_value * 0.5)
                elif ddm_value is not None:
                    scenario_values[case] = ddm_value
                elif ptbv_value is not None:
                    scenario_values[case] = ptbv_value

        current_ptbv = None
        if current_price and tangible_book_value_per_share:
            current_ptbv = current_price / tangible_book_value_per_share
        historical_context = _historical_multiple_context(
            multiple_label="P/TBV",
            current_multiple=current_ptbv,
            historical_average=historical_ptbv_average,
        )
    else:
        valuation_method = "owner_earnings_dcf"
        owner_earnings_per_share = _coerce_float(payload.get("owner_earnings_per_share"))
        if owner_earnings_per_share is None:
            net_income = _coerce_float(payload.get("net_income_per_share"))
            depreciation = _coerce_float(payload.get("depreciation_and_amortization_per_share")) or 0.0
            maintenance_capex = _coerce_float(payload.get("maintenance_capex_per_share")) or 0.0
            if net_income is not None:
                owner_earnings_per_share = net_income + depreciation - maintenance_capex
        historical_pe_average = _coerce_float(payload.get("historical_pe_average"))
        current_pe = _coerce_float(payload.get("trailing_pe"))
        if owner_earnings_per_share is None or owner_earnings_per_share <= 0:
            assumption_flags.append("missing_owner_earnings_per_share")
        if historical_pe_average is None or historical_pe_average <= 0:
            assumption_flags.append("missing_historical_pe_average")

        if growth_scenarios is not None and owner_earnings_per_share and discount_rate > terminal_growth_rate:
            for case, growth in growth_scenarios.items():
                value = _discounted_cash_flow(
                    owner_earnings_per_share,
                    growth,
                    discount_rate,
                    terminal_growth_rate,
                    projection_years,
                )
                if value is not None:
                    scenario_values[case] = value

        historical_context = _historical_multiple_context(
            multiple_label="P/E",
            current_multiple=current_pe,
            historical_average=historical_pe_average,
        )

    if len(scenario_values) != 3 or current_price is None or current_price <= 0:
        return None

    weighted_fair_value = sum(scenario_values[case] * scenario_weights[case] for case in ("bear", "base", "bull"))
    implied_return = ((weighted_fair_value / current_price) ** (1 / projection_years) - 1) * 100 if projection_years > 0 else None
    max_buy_price = weighted_fair_value / ((1 + target_annual_return) ** projection_years) if projection_years > 0 else None

    return {
        "valuation_method": valuation_method,
        "fair_value_low": round(min(scenario_values.values()), 2),
        "fair_value_base": round(scenario_values["base"], 2),
        "fair_value_high": round(max(scenario_values.values()), 2),
        "weighted_fair_value": round(weighted_fair_value, 2),
        "implied_return": round(implied_return, 2) if implied_return is not None else None,
        "max_buy_price_for_target_return": round(max_buy_price, 2) if max_buy_price is not None else None,
        "historical_multiple_context": historical_context,
        "confidence": _confidence_from_flags(assumption_flags),
        "assumption_flags": assumption_flags,
    }


def classify_valuation(metrics: Mapping[str, Any] | None) -> str:
    metrics = metrics or {}
    valuation_v2 = metrics.get("valuation_v2") if isinstance(metrics, Mapping) else None
    trailing_pe = _coerce_float(metrics.get("trailing_pe"))
    forward_pe = _coerce_float(metrics.get("forward_pe"))
    price_to_sales = _coerce_float(metrics.get("price_to_sales"))
    ev_to_ebitda = _coerce_float(metrics.get("ev_to_ebitda"))
    revenue_growth = _coerce_float(metrics.get("revenue_growth"))
    earnings_growth = _coerce_float(metrics.get("earnings_growth"))

    cheap_signals = sum(
        1
        for value, ceiling in ((trailing_pe, 18.0), (forward_pe, 18.0), (price_to_sales, 3.0), (ev_to_ebitda, 12.0))
        if value is not None and value <= ceiling
    )
    rich_signals = sum(
        1
        for value, floor in ((trailing_pe, 35.0), (forward_pe, 30.0), (price_to_sales, 8.0), (ev_to_ebitda, 20.0))
        if value is not None and value >= floor
    )
    growth_positive = any(value is not None and value >= 0.10 for value in (revenue_growth, earnings_growth))
    growth_negative = any(value is not None and value < 0 for value in (revenue_growth, earnings_growth))

    if isinstance(valuation_v2, Mapping):
        weighted_fair_value = _coerce_float(valuation_v2.get("weighted_fair_value"))
        current_price = _coerce_float(metrics.get("current_price"))
        historical_signal = ((valuation_v2.get("historical_multiple_context") or {}).get("signal"))
        if weighted_fair_value and current_price and weighted_fair_value >= current_price * 1.10:
            if historical_signal == "below_history":
                return "rerating_candidate"
            if growth_positive:
                return "growth_premium"

    if cheap_signals >= 2 and growth_positive:
        return "rerating_candidate"
    if rich_signals >= 2 and growth_positive:
        return "growth_premium"
    if rich_signals >= 2 and growth_negative:
        return "expensive_weak_growth"
    if cheap_signals >= 2:
        return "cheap_but_unproven"
    return "neutral"


def summarize_valuation(metrics: Mapping[str, Any] | None) -> str | None:
    metrics = metrics or {}
    explicit_summary = metrics.get("summary") if isinstance(metrics, Mapping) else None
    if isinstance(explicit_summary, str) and explicit_summary.strip():
        return explicit_summary.strip()

    parts: list[str] = []
    valuation_v2 = metrics.get("valuation_v2") if isinstance(metrics, Mapping) else None
    if isinstance(valuation_v2, Mapping):
        weighted_fair_value = _coerce_float(valuation_v2.get("weighted_fair_value"))
        implied_return = _coerce_float(valuation_v2.get("implied_return"))
        max_buy = _coerce_float(valuation_v2.get("max_buy_price_for_target_return"))
        historical_context = valuation_v2.get("historical_multiple_context") or {}
        if weighted_fair_value is not None:
            parts.append(f"wFV ${weighted_fair_value:.0f}")
        if implied_return is not None:
            parts.append(f"IRR {implied_return:.1f}%")
        if max_buy is not None:
            target_return = _coerce_rate(metrics.get("target_annual_return")) or 0.15
            parts.append(f"max buy ${max_buy:.0f} @ {target_return:.0%}")
        multiple_label = historical_context.get("multiple_label")
        current_multiple = _coerce_float(historical_context.get("current_multiple"))
        historical_average = _coerce_float(historical_context.get("historical_average"))
        premium_discount_pct = _coerce_float(historical_context.get("premium_discount_pct"))
        if multiple_label and current_multiple is not None and historical_average is not None:
            parts.append(
                f"{multiple_label} {current_multiple:.1f}x vs {historical_average:.1f}x avg ({premium_discount_pct:+.0f}%)"
            )

    if metrics.get("trailing_pe") is not None:
        parts.append(f"tPE {float(metrics['trailing_pe']):.1f}")
    if metrics.get("forward_pe") is not None:
        parts.append(f"fPE {float(metrics['forward_pe']):.1f}")
    if metrics.get("price_to_sales") is not None:
        parts.append(f"P/S {float(metrics['price_to_sales']):.1f}")
    if metrics.get("ev_to_ebitda") is not None:
        parts.append(f"EV/EBITDA {float(metrics['ev_to_ebitda']):.1f}")
    if metrics.get("revenue_growth") is not None:
        parts.append(f"rev {float(metrics['revenue_growth']):+.0%}")
    if metrics.get("earnings_growth") is not None:
        parts.append(f"EPS {float(metrics['earnings_growth']):+.0%}")
    if metrics.get("next_earnings_date"):
        parts.append(f"next ER {metrics['next_earnings_date']}")
    if not parts:
        return None
    parts.append(f"view {metrics.get('valuation_signal', 'neutral')}")
    return " | ".join(parts)


def normalize_fundamentals(payload: Mapping[str, Any] | None, *, source: str = "unknown") -> dict[str, Any]:
    normalized = {field: None for field in _VALUATION_FIELDS}
    if payload:
        for field in ("trailing_pe", "forward_pe", "price_to_sales", "ev_to_ebitda", "revenue_growth", "earnings_growth"):
            normalized[field] = _coerce_float(payload.get(field))
        normalized["next_earnings_date"] = _normalize_date(payload.get("next_earnings_date"))
        normalized["current_price"] = _coerce_float(payload.get("current_price"))
        normalized["owner_earnings_per_share"] = _coerce_float(payload.get("owner_earnings_per_share"))
        normalized["net_income_per_share"] = _coerce_float(payload.get("net_income_per_share"))
        normalized["depreciation_and_amortization_per_share"] = _coerce_float(
            payload.get("depreciation_and_amortization_per_share")
        )
        normalized["maintenance_capex_per_share"] = _coerce_float(payload.get("maintenance_capex_per_share"))
        normalized["dividend_per_share"] = _coerce_float(payload.get("dividend_per_share"))
        normalized["tangible_book_value_per_share"] = _coerce_float(payload.get("tangible_book_value_per_share"))
        normalized["historical_pe_average"] = _coerce_float(payload.get("historical_pe_average"))
        normalized["historical_ptbv_average"] = _coerce_float(payload.get("historical_ptbv_average"))
        normalized["discount_rate"] = _coerce_rate(payload.get("discount_rate"))
        normalized["terminal_growth_rate"] = _coerce_rate(payload.get("terminal_growth_rate"))
        normalized["projection_years"] = int(_coerce_float(payload.get("projection_years")) or 0) or None
        normalized["target_annual_return"] = _coerce_rate(payload.get("target_annual_return"))
        normalized["sector"] = payload.get("sector")
        normalized["industry"] = payload.get("industry")
        normalized["is_bank"] = payload.get("is_bank") if payload.get("is_bank") is not None else _is_bank_like(payload)
        normalized["growth_scenarios"] = _normalize_rate_mapping(payload.get("growth_scenarios"))
        normalized["scenario_weights"] = _normalize_weight_mapping(payload.get("scenario_weights"))
        normalized["derivation_flags"] = list(payload.get("derivation_flags") or [])

    if normalized["growth_scenarios"] is None:
        normalized["growth_scenarios"], derived_flags = _derive_growth_scenarios(
            normalized["revenue_growth"],
            normalized["earnings_growth"],
        )
        normalized["derivation_flags"] = list(normalized.get("derivation_flags") or []) + derived_flags

    normalized["source"] = source
    normalized["valuation_v2"] = _build_phase1_valuation(normalized)
    normalized["valuation_signal"] = classify_valuation(normalized)
    normalized["summary"] = summarize_valuation(normalized)
    return normalized


class YahooQuoteSummaryValuationProvider:
    """Best-effort Yahoo Finance quoteSummary fetcher.

    This is intentionally lightweight and fail-closed: unavailable fields stay null.
    """

    def __init__(self, *, session: requests.Session | None = None, timeout: float = 3.0):
        self.session = session or requests.Session()
        self.timeout = timeout

    def fetch_many(self, symbols: list[str]) -> dict[str, dict[str, Any]]:
        results: dict[str, dict[str, Any]] = {}
        for symbol in symbols:
            results[symbol] = self.fetch_one(symbol)
        return results

    def fetch_one(self, symbol: str) -> dict[str, Any]:
        quote_summary = self._fetch_quote_summary(symbol)
        public_fallback = self._fetch_public_fallback(symbol)
        return _merge_prefer_first(quote_summary, public_fallback)

    def _fetch_quote_summary(self, symbol: str) -> dict[str, Any]:
        url = f"https://query2.finance.yahoo.com/v10/finance/quoteSummary/{symbol}"
        try:
            response = self.session.get(
                url,
                params={
                    "modules": "summaryDetail,defaultKeyStatistics,financialData,calendarEvents,summaryProfile",
                },
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            result = (((payload or {}).get("quoteSummary") or {}).get("result") or [None])[0] or {}
            return {
                "trailing_pe": _safe_metric(result, "summaryDetail", "trailingPE"),
                "forward_pe": _safe_metric(result, "summaryDetail", "forwardPE"),
                "price_to_sales": _safe_metric(result, "defaultKeyStatistics", "priceToSalesTrailing12Months"),
                "ev_to_ebitda": _safe_metric(result, "defaultKeyStatistics", "enterpriseToEbitda"),
                "revenue_growth": _safe_metric(result, "financialData", "revenueGrowth"),
                "earnings_growth": _safe_metric(result, "financialData", "earningsGrowth"),
                "next_earnings_date": _safe_metric(result, "calendarEvents", "earnings", "earningsDate", 0),
                "current_price": _safe_metric(result, "financialData", "currentPrice"),
                "dividend_per_share": _safe_metric(result, "summaryDetail", "dividendRate"),
                "tangible_book_value_per_share": _safe_metric(result, "defaultKeyStatistics", "bookValue"),
                "sector": _safe_metric(result, "summaryProfile", "sector"),
                "industry": _safe_metric(result, "summaryProfile", "industry"),
            }
        except Exception:
            return {}

    def _fetch_public_fallback(self, symbol: str) -> dict[str, Any]:
        chart_response = self.session.get(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
            params={"range": "1d", "interval": "1d"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=self.timeout,
        )
        chart_response.raise_for_status()
        chart_payload = chart_response.json()
        chart_meta = (((chart_payload or {}).get("chart") or {}).get("result") or [{}])[0].get("meta") or {}

        timeseries_response = self.session.get(
            f"https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}",
            params={
                "type": ",".join(
                    (
                        "trailingPeRatio",
                        "quarterlyRevenueGrowth",
                        "quarterlyDilutedEPS",
                        "quarterlyOperatingRevenue",
                        "quarterlyDilutedAverageShares",
                        "annualCashDividendsPaid",
                        "annualDilutedAverageShares",
                        "quarterlyCashDividendsPaid",
                        "quarterlyTangibleBookValue",
                    )
                ),
                "period1": "1700000000",
                "period2": "1800000000",
            },
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=self.timeout,
        )
        timeseries_response.raise_for_status()
        timeseries_payload = (timeseries_response.json() or {}).get("timeseries") or {}
        result_entries = timeseries_payload.get("result") or []
        series_by_type: dict[str, list[Any]] = {}
        for entry in result_entries:
            meta = entry.get("meta") or {}
            series_type = ((meta.get("type") or [None])[0])
            if not series_type:
                continue
            series_by_type[series_type] = entry.get(series_type) or []

        trailing_pe_history = _series_values(series_by_type.get("trailingPeRatio") or [])
        quarterly_eps = series_by_type.get("quarterlyDilutedEPS") or []
        quarterly_shares = series_by_type.get("quarterlyDilutedAverageShares") or []
        latest_shares = _latest_series_value(quarterly_shares)
        current_price = _coerce_float(chart_meta.get("regularMarketPrice"))
        net_income_per_share = _annualize_quarterly_series(quarterly_eps, quarters=4)

        dividend_per_share = None
        annual_dividends = _latest_series_value(series_by_type.get("annualCashDividendsPaid") or [])
        annual_shares = _latest_series_value(series_by_type.get("annualDilutedAverageShares") or [])
        quarterly_dividends = _latest_series_value(series_by_type.get("quarterlyCashDividendsPaid") or [])
        if annual_dividends is not None and annual_shares:
            dividend_per_share = abs(annual_dividends) / annual_shares
        elif quarterly_dividends is not None and latest_shares:
            dividend_per_share = abs(quarterly_dividends) * 4 / latest_shares

        tangible_book_value_per_share = None
        tangible_book = _latest_series_value(series_by_type.get("quarterlyTangibleBookValue") or [])
        if tangible_book is not None and latest_shares:
            tangible_book_value_per_share = tangible_book / latest_shares

        price_to_sales = None
        latest_revenue = _latest_series_value(series_by_type.get("quarterlyOperatingRevenue") or [])
        if current_price is not None and latest_revenue is not None and latest_shares:
            sales_per_share = (latest_revenue * 4) / latest_shares
            if sales_per_share > 0:
                price_to_sales = current_price / sales_per_share

        derivation_flags: list[str] = []
        if net_income_per_share is not None:
            derivation_flags.append("annualized_quarterly_eps")
        if dividend_per_share is not None:
            derivation_flags.append("derived_dividend_per_share")
        if tangible_book_value_per_share is not None:
            derivation_flags.append("derived_tangible_book_value_per_share")

        return {
            "current_price": current_price,
            "trailing_pe": trailing_pe_history[-1] if trailing_pe_history else None,
            "historical_pe_average": round(_mean_or_none(trailing_pe_history), 2) if trailing_pe_history else None,
            "revenue_growth": _latest_series_value(series_by_type.get("quarterlyRevenueGrowth") or []),
            "earnings_growth": _growth_from_quarterly_series(quarterly_eps),
            "net_income_per_share": net_income_per_share,
            "price_to_sales": price_to_sales,
            "dividend_per_share": dividend_per_share,
            "tangible_book_value_per_share": tangible_book_value_per_share,
            "derivation_flags": derivation_flags,
        }


def fetch_fundamentals(
    symbols: list[str],
    provider: Callable[[list[str]], dict[str, dict[str, Any]]] | Any | None = None,
) -> dict[str, dict[str, Any]]:
    unique_symbols = [symbol for symbol in dict.fromkeys(symbols) if symbol]
    if not unique_symbols:
        return {}

    provider = provider or YahooQuoteSummaryValuationProvider()
    try:
        if hasattr(provider, "fetch_many"):
            raw_results = provider.fetch_many(unique_symbols)
        else:
            raw_results = provider(unique_symbols)
    except Exception:
        raw_results = {}

    normalized: dict[str, dict[str, Any]] = {}
    source = provider.__class__.__name__ if hasattr(provider, "__class__") else "callable"
    for symbol in unique_symbols:
        normalized[symbol] = normalize_fundamentals(raw_results.get(symbol), source=source)
    return normalized
