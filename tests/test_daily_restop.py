from typing import Any

from trading_agent.daily_restop import (
    _is_protective_sell,
    _is_whole_shares,
    _trail_pct_for_symbol,
    restop_position,
    run_daily_restop,
)
from trading_agent.policy_constants import (
    TRAILING_STOP_PCT_DEFAULT,
    TRAILING_STOP_PCT_WIDE,
)


# ---------- helpers ---------------------------------------------------------


class FakeRestopClient:
    """Minimal AlpacaClient stand-in for daily_restop tests."""

    def __init__(
        self,
        *,
        positions: list[dict[str, Any]] | None = None,
        open_orders: list[dict[str, Any]] | None = None,
        trailing_stop_raises: Exception | None = None,
        stop_order_raises: Exception | None = None,
    ) -> None:
        self._positions = positions or []
        self._open_orders = open_orders or []
        self._trailing_stop_raises = trailing_stop_raises
        self._stop_order_raises = stop_order_raises
        self.cancelled: list[str] = []
        self.trailing_stops: list[dict[str, Any]] = []
        self.stop_orders: list[dict[str, Any]] = []

    def get_positions(self) -> list[dict[str, Any]]:
        return self._positions

    def get_open_orders(self, symbols: list[str] | None = None) -> list[dict[str, Any]]:
        if symbols is None:
            return self._open_orders
        return [o for o in self._open_orders if o["symbol"] in symbols]

    def cancel_order(self, order_id: str) -> None:
        self.cancelled.append(order_id)

    def submit_trailing_stop(self, *, symbol: str, qty: float, trail_percent: float, time_in_force: str = "gtc") -> dict[str, Any]:
        if self._trailing_stop_raises is not None:
            raise self._trailing_stop_raises
        record = {"symbol": symbol, "qty": qty, "trail_percent": trail_percent, "tif": time_in_force, "id": f"trail-{symbol}"}
        self.trailing_stops.append(record)
        return record

    def submit_stop_order(self, *, symbol: str, qty: float, stop_price: float, time_in_force: str = "day") -> dict[str, Any]:
        if self._stop_order_raises is not None:
            raise self._stop_order_raises
        record = {"symbol": symbol, "qty": qty, "stop_price": stop_price, "tif": time_in_force, "id": f"stop-{symbol}"}
        self.stop_orders.append(record)
        return record


# ---------- pure-function helpers ------------------------------------------


def test_is_whole_shares_tolerates_alpaca_float_dust():
    assert _is_whole_shares(48.0) is True
    assert _is_whole_shares(48.000121) is True  # real Alpaca dust after a sell-the-fraction cleanup
    assert _is_whole_shares(54.999759) is True  # rounds to 55
    assert _is_whole_shares(48.05) is False
    assert _is_whole_shares(48.5) is False


def test_trail_pct_for_symbol_uses_wide_bucket_for_bonds_and_gold():
    assert _trail_pct_for_symbol("TLT") == TRAILING_STOP_PCT_WIDE  # bonds
    assert _trail_pct_for_symbol("GLD") == TRAILING_STOP_PCT_WIDE  # gold
    assert _trail_pct_for_symbol("AAPL") == TRAILING_STOP_PCT_DEFAULT
    assert _trail_pct_for_symbol("JPM") == TRAILING_STOP_PCT_DEFAULT


def test_is_protective_sell_filters_correctly():
    assert _is_protective_sell({"side": "sell", "type": "stop"}) is True
    assert _is_protective_sell({"side": "sell", "type": "trailing_stop"}) is True
    assert _is_protective_sell({"side": "sell", "type": "market"}) is False
    assert _is_protective_sell({"side": "buy", "type": "stop"}) is False
    assert _is_protective_sell({"side": "sell", "type": "limit"}) is False


# ---------- restop_position ------------------------------------------------


def test_restop_position_attaches_gtc_trailing_for_whole_shares():
    client = FakeRestopClient()
    position = {"symbol": "JPM", "qty": 48.0, "current_price": 314.0}

    result = restop_position(client, position, open_orders_for_symbol=[])

    assert result["type"] == "trailing_gtc"
    assert result["qty"] == 48
    assert result["trail_pct"] == TRAILING_STOP_PCT_DEFAULT
    assert client.trailing_stops == [
        {"symbol": "JPM", "qty": 48, "trail_percent": TRAILING_STOP_PCT_DEFAULT, "tif": "gtc", "id": "trail-JPM"}
    ]
    assert client.stop_orders == []


def test_restop_position_attaches_day_fixed_stop_for_fractional_shares():
    client = FakeRestopClient()
    position = {"symbol": "AAPL", "qty": 55.2, "current_price": 274.0}

    result = restop_position(client, position, open_orders_for_symbol=[])

    expected_stop_price = round(274.0 * (1 - TRAILING_STOP_PCT_DEFAULT), 2)
    assert result["type"] == "stop_day"
    assert result["qty"] == 55.2
    assert result["stop_price"] == expected_stop_price
    assert client.stop_orders == [
        {"symbol": "AAPL", "qty": 55.2, "stop_price": expected_stop_price, "tif": "day", "id": "stop-AAPL"}
    ]
    assert client.trailing_stops == []


def test_restop_position_cancels_existing_protective_sells_before_attaching():
    client = FakeRestopClient()
    position = {"symbol": "JPM", "qty": 48.0, "current_price": 314.0}
    open_orders = [
        {"id": "stale-stop-1", "symbol": "JPM", "side": "sell", "type": "stop", "qty": "48", "stop_price": "290.00", "trail_percent": None, "status": "new"},
        {"id": "stale-trail-2", "symbol": "JPM", "side": "sell", "type": "trailing_stop", "qty": "48", "stop_price": None, "trail_percent": "7.0", "status": "new"},
        {"id": "buy-order-3", "symbol": "JPM", "side": "buy", "type": "limit", "qty": "1", "stop_price": None, "trail_percent": None, "status": "new"},
    ]

    result = restop_position(client, position, open_orders_for_symbol=open_orders)

    assert client.cancelled == ["stale-stop-1", "stale-trail-2"]  # buy order untouched
    assert result["cancelled"] == ["stale-stop-1", "stale-trail-2"]
    assert result["type"] == "trailing_gtc"


def test_restop_position_skips_when_current_price_unavailable_for_fractional():
    client = FakeRestopClient()
    position = {"symbol": "AAPL", "qty": 55.2, "current_price": 0}

    result = restop_position(client, position, open_orders_for_symbol=[])

    assert result["type"] == "skipped_no_price"
    assert client.stop_orders == []
    assert client.trailing_stops == []


def test_restop_position_does_not_raise_when_trailing_stop_submit_fails():
    client = FakeRestopClient(trailing_stop_raises=RuntimeError("alpaca rejected"))
    position = {"symbol": "JPM", "qty": 48.0, "current_price": 314.0}

    result = restop_position(client, position, open_orders_for_symbol=[])

    assert result["type"] == "trailing_failed"
    assert "alpaca rejected" in result["error"]


def test_restop_position_does_not_raise_when_stop_order_submit_fails():
    client = FakeRestopClient(stop_order_raises=RuntimeError("alpaca rejected"))
    position = {"symbol": "AAPL", "qty": 55.2, "current_price": 274.0}

    result = restop_position(client, position, open_orders_for_symbol=[])

    assert result["type"] == "stop_failed"
    assert "alpaca rejected" in result["error"]


# ---------- run_daily_restop -----------------------------------------------


def test_run_daily_restop_skips_passive_beta_symbols():
    client = FakeRestopClient(positions=[
        {"symbol": "SPY", "qty": 9.18, "current_price": 695.0},
        {"symbol": "QQQ", "qty": 5.0, "current_price": 500.0},
        {"symbol": "AAPL", "qty": 55.0, "current_price": 274.0},
    ])

    summary = run_daily_restop(client, send_notification=False)

    skipped_symbols = {s["symbol"] for s in summary["skipped"]}
    assert {"SPY", "QQQ"} <= skipped_symbols
    assert all(s["reason"] == "passive_beta_operator_managed" for s in summary["skipped"] if s["symbol"] in {"SPY", "QQQ"})
    assert any(p["symbol"] == "AAPL" for p in summary["protected"])


def test_run_daily_restop_returns_summary_counts():
    client = FakeRestopClient(positions=[
        {"symbol": "JPM", "qty": 48.000121, "current_price": 314.0},   # near-whole → trailing on 48
        {"symbol": "AAPL", "qty": 55.5, "current_price": 274.0},        # fractional → fixed stop
        {"symbol": "TLT", "qty": 100.0, "current_price": 95.0},         # whole + bonds bucket → wide trailing
        {"symbol": "SPY", "qty": 9.18, "current_price": 695.0},         # passive_beta → skipped
    ])

    summary = run_daily_restop(client, send_notification=False)

    assert summary["counts"]["trailing_gtc"] == 2  # JPM + TLT
    assert summary["counts"]["stop_day"] == 1      # AAPL
    assert summary["counts"]["skipped"] == 1       # SPY
    assert summary["counts"]["errors"] == 0

    tlt_record = next(p for p in summary["protected"] if p["symbol"] == "TLT")
    assert tlt_record["trail_pct"] == TRAILING_STOP_PCT_WIDE
    # JPM 48.000121 → floored to 48, never asks Alpaca for more than position holds
    jpm_record = next(p for p in summary["protected"] if p["symbol"] == "JPM")
    assert jpm_record["qty"] == 48


def test_restop_position_floors_near_whole_qty_to_avoid_alpaca_rejection():
    """Alpaca rejects trailing-stop qty > position qty. After 'sell the dust'
    cleanup we often end up at e.g. 54.999759 — int(round(...)) = 55 would be
    rejected. We must floor to 54."""
    client = FakeRestopClient()
    position = {"symbol": "AAPL", "qty": 54.999759, "current_price": 274.0}

    result = restop_position(client, position, open_orders_for_symbol=[])

    assert result["type"] == "trailing_gtc"
    assert result["qty"] == 54  # NOT 55
    assert client.trailing_stops[0]["qty"] == 54


def test_run_daily_restop_continues_past_individual_failures():
    client = FakeRestopClient(
        positions=[
            {"symbol": "AAPL", "qty": 55.5, "current_price": 274.0},
            {"symbol": "JPM", "qty": 48.0, "current_price": 314.0},
        ],
        stop_order_raises=RuntimeError("AAPL rejected"),
    )

    summary = run_daily_restop(client, send_notification=False)

    assert summary["counts"]["errors"] == 1
    assert summary["counts"]["trailing_gtc"] == 1  # JPM still attached
    assert summary["errors"][0]["symbol"] == "AAPL"
    assert summary["protected"][0]["symbol"] == "JPM"
