from typing import Any

import pytest

from trading_agent.execution.broker_submit import notional_to_whole_shares


class _Quoter:
    def __init__(self, ask: float | None, raises: Exception | None = None) -> None:
        self._ask = ask
        self._raises = raises
        self.calls: list[str] = []

    def get_quote(self, symbol: str) -> dict[str, Any]:
        self.calls.append(symbol)
        if self._raises is not None:
            raise self._raises
        return {"ask_price": self._ask}


def test_notional_to_whole_shares_floors_to_integer():
    client = _Quoter(ask=300.0)
    assert notional_to_whole_shares(client, "JPM", 1000.0) == 3
    assert client.calls == ["JPM"]


def test_notional_to_whole_shares_returns_none_when_under_one_share():
    client = _Quoter(ask=500.0)
    assert notional_to_whole_shares(client, "BRK.B", 100.0) is None


def test_notional_to_whole_shares_returns_none_on_zero_or_negative_ask():
    assert notional_to_whole_shares(_Quoter(ask=0.0), "FOO", 1000.0) is None
    assert notional_to_whole_shares(_Quoter(ask=-1.0), "BAR", 1000.0) is None


def test_notional_to_whole_shares_returns_none_when_quote_raises():
    client = _Quoter(ask=None, raises=RuntimeError("alpaca down"))
    assert notional_to_whole_shares(client, "AAPL", 1000.0) is None


def test_notional_to_whole_shares_returns_none_when_ask_missing_from_quote():
    class NoAsk:
        def get_quote(self, symbol: str) -> dict[str, Any]:
            return {"bid_price": 100.0}

    assert notional_to_whole_shares(NoAsk(), "AAPL", 1000.0) is None


def test_notional_to_whole_shares_handles_string_ask_safely():
    class StringAsk:
        def get_quote(self, symbol: str) -> dict[str, Any]:
            return {"ask_price": "300.50"}

    assert notional_to_whole_shares(StringAsk(), "JPM", 1000.0) == 3
