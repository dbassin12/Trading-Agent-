from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from math import floor
from typing import Any


@dataclass(frozen=True)
class LongCallSelectionPolicy:
    min_open_interest: int = 1
    max_relative_spread: float = 0.35



def _coerce_date(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None



def _coerce_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None



def _mid_price(contract: dict[str, Any]) -> float | None:
    mark = _coerce_float(contract.get("mark_price"))
    if mark is not None and mark > 0:
        return round(mark, 4)
    bid = _coerce_float(contract.get("bid_price"))
    ask = _coerce_float(contract.get("ask_price"))
    if bid is None or ask is None or bid <= 0 or ask <= 0:
        return None
    return round((bid + ask) / 2.0, 4)



def _relative_spread(contract: dict[str, Any]) -> float | None:
    bid = _coerce_float(contract.get("bid_price"))
    ask = _coerce_float(contract.get("ask_price"))
    midpoint = _mid_price(contract)
    if bid is None or ask is None or midpoint is None or midpoint <= 0:
        return None
    return round((ask - bid) / midpoint, 4)



def _selection_score(
    contract: dict[str, Any],
    *,
    as_of: date,
    target_dte: float,
    target_delta: float,
) -> tuple[float, float, float, float]:
    expiration_date = _coerce_date(contract.get("expiration_date")) or as_of
    days_to_expiry = max((expiration_date - as_of).days, 0)
    delta = abs(_coerce_float(contract.get("delta")) or 0.0)
    spread = _relative_spread(contract)
    if spread is None:
        spread = 999.0
    open_interest = _coerce_float(contract.get("open_interest")) or 0.0
    return (
        abs(days_to_expiry - target_dte),
        abs(delta - target_delta),
        spread,
        -open_interest,
    )



def build_long_call_plan(
    *,
    signal: dict[str, Any],
    equity: float,
    option_chain: list[dict[str, Any]],
    as_of: date | None = None,
    policy: LongCallSelectionPolicy | None = None,
) -> dict[str, Any]:
    trade_expression = signal.get("trade_expression") or {}
    symbol = str(signal.get("symbol") or "").upper()
    as_of = as_of or date.today()
    policy = policy or LongCallSelectionPolicy()
    sizing = signal.get("position_sizing") or {}

    base = {
        "status": "blocked",
        "symbol": symbol,
        "structure": str(trade_expression.get("structure") or "").lower(),
        "underlying_symbol": symbol,
        "contracts_considered": len(option_chain or []),
    }

    if str(trade_expression.get("asset_class") or "").lower() != "option":
        return {**base, "reason": "signal does not carry an option trade expression"}
    if str(trade_expression.get("structure") or "").lower() != "long_call":
        structure = str(trade_expression.get("structure") or "unknown")
        return {
            **base,
            "reason": (
                f"unsupported option structure for live execution: {structure}; "
                "only single-leg long_call is wired end-to-end"
            ),
        }
    if not bool(trade_expression.get("defined_risk")):
        return {**base, "reason": "option execution requires a defined-risk trade expression"}

    dte_window = trade_expression.get("target_dte_days") or []
    delta_window = trade_expression.get("target_delta_range") or []
    if len(dte_window) != 2 or len(delta_window) != 2:
        return {
            **base,
            "reason": "trade expression is missing target_dte_days or target_delta_range guidance",
        }

    min_dte = int(dte_window[0])
    max_dte = int(dte_window[1])
    min_delta = float(delta_window[0])
    max_delta = float(delta_window[1])
    target_dte = (min_dte + max_dte) / 2.0
    target_delta = (min_delta + max_delta) / 2.0

    multiplier = float(sizing.get("size_multiplier") or 0.0)
    if multiplier <= 0:
        return {**base, "reason": "signal position_sizing.size_multiplier must be positive for option execution"}
    max_debit = round(equity * 0.10 * multiplier, 2)

    candidates: list[dict[str, Any]] = []
    for contract in option_chain or []:
        if str(contract.get("contract_type") or "").lower() != "call":
            continue
        if not bool(contract.get("tradable")):
            continue

        expiration_date = _coerce_date(contract.get("expiration_date"))
        if expiration_date is None:
            continue
        days_to_expiry = (expiration_date - as_of).days
        if days_to_expiry < min_dte or days_to_expiry > max_dte:
            continue

        bid_price = _coerce_float(contract.get("bid_price"))
        ask_price = _coerce_float(contract.get("ask_price"))
        delta = abs(_coerce_float(contract.get("delta")) or 0.0)
        open_interest = int(_coerce_float(contract.get("open_interest")) or 0)
        midpoint = _mid_price(contract)
        spread = _relative_spread(contract)

        if bid_price is None or ask_price is None or bid_price <= 0 or ask_price <= 0:
            continue
        if midpoint is None or midpoint <= 0 or spread is None:
            continue
        if delta < min_delta or delta > max_delta:
            continue
        if open_interest < policy.min_open_interest:
            continue
        if spread > policy.max_relative_spread:
            continue

        contract_cost = round(ask_price * 100.0, 2)
        if contract_cost <= 0:
            continue
        contract_count = floor(max_debit / contract_cost)
        if contract_count < 1:
            continue

        candidates.append(
            {
                **contract,
                "days_to_expiry": days_to_expiry,
                "mid_price": midpoint,
                "relative_spread": spread,
                "contract_cost": contract_cost,
                "contract_count": contract_count,
                "selection_score": _selection_score(
                    contract,
                    as_of=as_of,
                    target_dte=target_dte,
                    target_delta=target_delta,
                ),
            }
        )

    if not candidates:
        return {
            **base,
            "reason": (
                "no tradable long-call contract met the DTE/delta/liquidity requirements "
                "with live bid/ask quotes and the current debit budget"
            ),
            "max_debit": max_debit,
        }

    candidate = min(candidates, key=lambda item: item["selection_score"])
    selected = {
        "symbol": candidate["symbol"],
        "expiration_date": candidate.get("expiration_date"),
        "strike_price": float(candidate["strike_price"]),
        "delta": float(candidate["delta"]),
        "bid_price": float(candidate["bid_price"]),
        "ask_price": float(candidate["ask_price"]),
        "mid_price": float(candidate["mid_price"]),
        "relative_spread": float(candidate["relative_spread"]),
        "open_interest": int(candidate.get("open_interest") or 0),
        "days_to_expiry": int(candidate["days_to_expiry"]),
        "contract_cost": float(candidate["contract_cost"]),
        "limit_price": float(candidate["ask_price"]),
        "source": candidate.get("source") or "alpaca_option_chain",
    }
    total_debit = round(selected["contract_cost"] * candidate["contract_count"], 2)
    return {
        **base,
        "status": "planned",
        "reason": "selected a defined-risk long call contract for paper execution",
        "contract_count": int(candidate["contract_count"]),
        "max_debit": max_debit,
        "estimated_total_debit": total_debit,
        "candidate": selected,
    }



def submit_live_long_call_for_signal(*, alpaca_client: Any, signal: dict[str, Any], equity: float) -> dict[str, Any]:
    chain_result = alpaca_client.get_live_option_chain(signal["symbol"])
    if chain_result.get("status") != "ok":
        return {
            "status": "blocked",
            "reason": f"live option chain unavailable: {chain_result.get('reason', 'unknown blocker')}",
            "chain_status": chain_result.get("status"),
            "chain_source": chain_result.get("source"),
        }

    plan = build_long_call_plan(
        signal=signal,
        equity=equity,
        option_chain=chain_result.get("contracts", []),
    )
    plan["chain_status"] = chain_result.get("status")
    plan["chain_source"] = chain_result.get("source")
    if plan.get("status") != "planned":
        return plan

    order = alpaca_client.submit_long_call_order(plan)
    return {
        "status": "submitted",
        "reason": "long-call option order submitted",
        "plan": plan,
        "order": order,
    }
