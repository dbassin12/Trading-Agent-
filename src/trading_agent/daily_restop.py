"""Daily auto-restop for protective stop orders.

Runs each weekday morning right after market open. For every long position:

- Cancels any open SELL stop / trailing-stop orders for that symbol (so we
  don't stack duplicates).
- For whole-share positions: places a GTC trailing-stop SELL.
- For fractional positions: places a DAY fixed-price stop SELL at trail_pct
  below the current price (Alpaca rejects trailing-stop on fractional shares
  with "fractional orders must be market, limit, stop, or stop_limit").

DAY-tif stops auto-cancel at close, so they need re-attachment each morning
until the position is converted to whole shares (or sold). New buys go through
`broker_submit.notional_to_whole_shares` which rounds down to whole shares
when capacity allows — fractional positions should be a long-tail case.

Skips passive-beta symbols (SPY, QQQ, etc.) — those are operator-managed and
the bot must never place protective orders on them.
"""

from __future__ import annotations

import argparse
import json
import logging
from typing import Any

from trading_agent.alpaca_client import AlpacaClient
from trading_agent.config import load_config
from trading_agent.deployment_buckets import deployment_bucket_for_symbol
from trading_agent.experiment import is_passive_beta_symbol
from trading_agent.notifier import notify
from trading_agent.policy_constants import (
    TRAILING_STOP_PCT_DEFAULT,
    TRAILING_STOP_PCT_WIDE,
)

logger = logging.getLogger(__name__)

_WIDE_TRAIL_BUCKETS = frozenset({"bonds", "gold"})

# Tolerance for treating a near-whole quantity as whole. Alpaca's notional buys
# leave tiny float artifacts after a "sell the dust" cleanup (e.g., 48.000121
# JPM after selling 0.046). Anything within this tolerance of an integer is
# treated as whole for trailing-stop purposes.
_WHOLE_SHARE_TOLERANCE = 0.001


def _trail_pct_for_symbol(symbol: str) -> float:
    bucket = deployment_bucket_for_symbol(symbol)
    if bucket in _WIDE_TRAIL_BUCKETS:
        return TRAILING_STOP_PCT_WIDE
    return TRAILING_STOP_PCT_DEFAULT


def _is_whole_shares(qty: float) -> bool:
    return abs(qty - round(qty)) < _WHOLE_SHARE_TOLERANCE


def _is_protective_sell(order: dict[str, Any]) -> bool:
    return (
        order.get("side") == "sell"
        and order.get("type") in ("stop", "trailing_stop")
    )


def restop_position(
    client: Any,
    position: dict[str, Any],
    open_orders_for_symbol: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Restop a single position. Returns a record describing what happened.

    Pure-ish: takes the position + (optionally) pre-fetched open orders.
    Calls cancel_order/submit_*_stop on `client`. Never raises — wraps every
    submit in try/except so one bad symbol doesn't kill the whole run.
    """
    symbol = position["symbol"]
    qty = float(position["qty"])
    current_price = float(position.get("current_price") or 0)
    trail_pct = _trail_pct_for_symbol(symbol)

    if open_orders_for_symbol is None:
        open_orders_for_symbol = client.get_open_orders(symbols=[symbol])

    cancelled: list[str] = []
    for order in open_orders_for_symbol:
        if not _is_protective_sell(order):
            continue
        try:
            client.cancel_order(order["id"])
            cancelled.append(order["id"])
        except Exception as exc:
            logger.warning("Could not cancel order %s on %s: %s", order["id"], symbol, exc)

    if _is_whole_shares(qty):
        # Floor to ensure we never request more shares than we own (Alpaca's
        # notional dust can leave us at 54.999759 — int(round(...)) = 55 would
        # be rejected as exceeding position size).
        whole_qty = int(qty)
        try:
            stop = client.submit_trailing_stop(
                symbol=symbol,
                qty=whole_qty,
                trail_percent=trail_pct,
                time_in_force="gtc",
            )
            return {
                "symbol": symbol,
                "type": "trailing_gtc",
                "qty": whole_qty,
                "trail_pct": trail_pct,
                "stop": stop,
                "cancelled": cancelled,
            }
        except Exception as exc:
            logger.exception("Trailing stop attach failed on %s: %s", symbol, exc)
            return {
                "symbol": symbol,
                "type": "trailing_failed",
                "qty": whole_qty,
                "trail_pct": trail_pct,
                "error": str(exc),
                "cancelled": cancelled,
            }

    if current_price <= 0:
        return {
            "symbol": symbol,
            "type": "skipped_no_price",
            "qty": qty,
            "cancelled": cancelled,
        }

    stop_price = round(current_price * (1 - trail_pct), 2)
    try:
        stop = client.submit_stop_order(
            symbol=symbol,
            qty=qty,
            stop_price=stop_price,
            time_in_force="day",
        )
        return {
            "symbol": symbol,
            "type": "stop_day",
            "qty": qty,
            "trail_pct": trail_pct,
            "stop_price": stop_price,
            "stop": stop,
            "cancelled": cancelled,
        }
    except Exception as exc:
        logger.exception("Fixed stop attach failed on %s: %s", symbol, exc)
        return {
            "symbol": symbol,
            "type": "stop_failed",
            "qty": qty,
            "stop_price": stop_price,
            "error": str(exc),
            "cancelled": cancelled,
        }


def run_daily_restop(client: Any | None = None, *, send_notification: bool = True) -> dict[str, Any]:
    """Iterate all positions and restop each. Returns a summary dict."""
    config = None
    if client is None:
        config = load_config()
        client = AlpacaClient(config)

    positions = client.get_positions()
    all_open = client.get_open_orders()
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for o in all_open:
        by_symbol.setdefault(o["symbol"], []).append(o)

    summary: dict[str, Any] = {"protected": [], "skipped": [], "errors": []}
    for pos in positions:
        symbol = pos["symbol"]
        if is_passive_beta_symbol(symbol):
            summary["skipped"].append({"symbol": symbol, "reason": "passive_beta_operator_managed"})
            continue
        result = restop_position(client, pos, open_orders_for_symbol=by_symbol.get(symbol, []))
        if result["type"] in ("trailing_failed", "stop_failed"):
            summary["errors"].append(result)
        elif result["type"].startswith("skipped"):
            summary["skipped"].append(result)
        else:
            summary["protected"].append(result)

    trailing_count = sum(1 for p in summary["protected"] if p["type"] == "trailing_gtc")
    fixed_count = sum(1 for p in summary["protected"] if p["type"] == "stop_day")
    summary["counts"] = {
        "trailing_gtc": trailing_count,
        "stop_day": fixed_count,
        "skipped": len(summary["skipped"]),
        "errors": len(summary["errors"]),
    }

    if send_notification and config is not None:
        msg = (
            f"Daily restop: {len(summary['protected'])} protected "
            f"({trailing_count} trailing GTC, {fixed_count} fixed DAY), "
            f"{len(summary['skipped'])} skipped, {len(summary['errors'])} errors"
        )
        logger.info(msg)
        notify(msg, config)

    return summary


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="Skip the telegram/discord summary notification (useful for ad-hoc runs).",
    )
    args = parser.parse_args()
    summary = run_daily_restop(send_notification=not args.no_notify)
    print(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
