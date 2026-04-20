from __future__ import annotations

from typing import Any

from trading_agent.covered_calls import submit_live_covered_call_for_symbol
from trading_agent.options_execution import submit_live_long_call_for_signal



def resolve_order_notional(signal: dict[str, Any], equity: float) -> float:
    multiplier = float(signal.get("position_sizing", {}).get("size_multiplier", 0.0))
    if multiplier <= 0:
        raise ValueError("Signal position_sizing.size_multiplier must be positive for buy execution")
    return round(equity * 0.10 * multiplier, 2)



def _find_position_qty(positions: list[dict], symbol: str) -> float:
    for position in positions:
        if position.get("symbol") == symbol:
            return float(position.get("qty", 0.0))
    return 0.0



def resolve_sell_qty(signal: dict[str, Any], positions: list[dict]) -> float:
    held_qty = _find_position_qty(positions, signal["symbol"])
    if held_qty <= 0:
        raise ValueError(
            f"Cannot sell {signal['symbol']}: no existing long position to close; refusing illegal fractional short sell"
        )

    multiplier = float(signal.get("position_sizing", {}).get("size_multiplier", 0.0))
    if multiplier <= 0:
        raise ValueError("Signal position_sizing.size_multiplier must be positive for sell execution")

    return round(min(held_qty, held_qty * multiplier), 6)



def submit_signal_order(
    *,
    client: Any,
    signal: dict[str, Any],
    equity: float,
    positions: list[dict[str, Any]],
) -> dict[str, Any]:
    symbol = signal["symbol"]
    action = signal["action"]
    if action == "buy":
        notional = resolve_order_notional(signal, equity)
        order_request: dict[str, float | str] = {"symbol": symbol, "notional": notional, "side": action}
        order_description = f"${notional:.2f}"
    elif action == "sell":
        qty = resolve_sell_qty(signal, positions)
        order_request = {"symbol": symbol, "qty": qty, "side": action}
        order_description = f"{qty} shares"
    else:
        raise ValueError(f"Unsupported trade action: {action}")

    order = client.submit_market_order(**order_request)
    return {
        "order": order,
        "order_request": order_request,
        "order_description": order_description,
    }



def submit_covered_call_signal(*, alpaca_client: Any, signal: dict[str, Any], positions: list[dict[str, Any]]) -> dict[str, Any]:
    return submit_live_covered_call_for_symbol(
        alpaca_client=alpaca_client,
        symbol=signal["symbol"],
        positions=positions,
        market_regime=None,
    )



def submit_option_signal(*, client: Any, signal: dict[str, Any], equity: float) -> dict[str, Any]:
    trade_expression = signal.get("trade_expression") or {}
    structure = str(trade_expression.get("structure") or "").lower()
    if structure != "long_call":
        return {
            "status": "blocked",
            "reason": (
                f"unsupported option structure for execution: {structure or 'unknown'}; "
                "only single-leg long_call is wired end-to-end"
            ),
        }
    return submit_live_long_call_for_signal(alpaca_client=client, signal=signal, equity=equity)
