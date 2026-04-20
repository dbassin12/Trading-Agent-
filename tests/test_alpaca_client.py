from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from alpaca.trading.enums import ContractType, OrderSide, PositionIntent, QueryOrderStatus, TimeInForce
from alpaca.trading.requests import GetOptionContractsRequest, GetOrdersRequest, LimitOrderRequest

from trading_agent.alpaca_client import AlpacaClient
from trading_agent.config import Config


def make_config() -> Config:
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
        db_path=Path("/tmp/test_trades.db"),
    )


def test_get_recent_orders_builds_get_orders_request_with_limit():
    client = AlpacaClient.__new__(AlpacaClient)
    client.config = make_config()

    order = SimpleNamespace(
        id="order-1",
        symbol="AAPL",
        side=OrderSide.BUY,
        qty="1",
        filled_avg_price="123.45",
        status=SimpleNamespace(value="filled"),
        submitted_at=datetime(2026, 4, 13, 14, 30, tzinfo=timezone.utc),
    )

    class SignatureEnforcingTradingClient:
        def __init__(self):
            self.seen_filter = None

        def get_orders(self, filter=None):
            self.seen_filter = filter
            return [order]

    client.trading = SignatureEnforcingTradingClient()

    result = client.get_recent_orders(limit=7)

    request = client.trading.seen_filter
    assert isinstance(request, GetOrdersRequest)
    assert request.status == QueryOrderStatus.ALL
    assert request.limit == 7
    assert result == [
        {
            "id": "order-1",
            "symbol": "AAPL",
            "side": "buy",
            "qty": "1",
            "filled_avg_price": "123.45",
            "status": "filled",
            "submitted_at": "2026-04-13 14:30:00+00:00",
        }
    ]


def test_get_live_option_chain_normalizes_contracts_and_quotes():
    client = AlpacaClient.__new__(AlpacaClient)
    client.config = make_config()

    option_contract = SimpleNamespace(
        symbol="AAPL260515C00158000",
        expiration_date="2026-05-15",
        strike_price=158.0,
        open_interest="1200",
        open_interest_date="2026-04-12",
        close_price="1.22",
        close_price_date="2026-04-12",
        tradable=True,
        type=ContractType.CALL,
        size="100",
        style=SimpleNamespace(value="american"),
    )

    class FakeTradingClient:
        def __init__(self):
            self.requests = []

        def get_option_contracts(self, request):
            self.requests.append(request)
            return SimpleNamespace(option_contracts=[option_contract], next_page_token=None)

    snapshot = SimpleNamespace(
        latest_quote=SimpleNamespace(bid_price=1.2, ask_price=1.4, bid_size=10, ask_size=12),
        latest_trade=SimpleNamespace(price=1.25, size=3, timestamp=datetime(2026, 4, 13, 14, 35, tzinfo=timezone.utc)),
        implied_volatility=0.22,
        greeks=SimpleNamespace(delta=0.31, gamma=0.05, theta=-0.08, vega=0.12, rho=0.03),
    )

    class FakeOptionDataClient:
        def __init__(self):
            self.requests = []

        def get_option_chain(self, request):
            self.requests.append(request)
            return {"AAPL260515C00158000": snapshot}

    client.trading = FakeTradingClient()
    client.option_data = FakeOptionDataClient()

    result = client.get_live_option_chain("AAPL", as_of=datetime(2026, 4, 13).date())

    assert result["status"] == "ok"
    assert result["feed"] == "indicative"
    assert result["contracts_fetched"] == 1
    request = client.trading.requests[0]
    assert isinstance(request, GetOptionContractsRequest)
    assert request.underlying_symbols == ["AAPL"]
    assert request.type == ContractType.CALL
    assert result["contracts"] == [
        {
            "symbol": "AAPL260515C00158000",
            "expiration_date": "2026-05-15",
            "strike_price": 158.0,
            "bid_price": 1.2,
            "ask_price": 1.4,
            "bid_size": 10.0,
            "ask_size": 12.0,
            "last_trade_price": 1.25,
            "last_trade_size": 3.0,
            "last_trade_at": "2026-04-13T14:35:00+00:00",
            "mark_price": 1.3,
            "open_interest": 1200,
            "open_interest_date": "2026-04-12",
            "close_price": 1.22,
            "close_price_date": "2026-04-12",
            "implied_volatility": 0.22,
            "delta": 0.31,
            "gamma": 0.05,
            "theta": -0.08,
            "vega": 0.12,
            "rho": 0.03,
            "contract_type": "call",
            "contract_size": 100,
            "style": "american",
            "tradable": True,
            "source": "alpaca_option_chain",
        }
    ]


def test_get_live_option_chain_returns_blocker_when_option_data_client_is_unavailable():
    client = AlpacaClient.__new__(AlpacaClient)
    client.config = make_config()
    client.trading = SimpleNamespace()
    client.option_data = None

    result = client.get_live_option_chain("AAPL")

    assert result == {
        "status": "blocked",
        "reason": "alpaca-py option market data client is unavailable in this environment",
        "contracts": [],
        "source": "alpaca_option_chain",
    }



def test_build_covered_call_order_request_builds_limit_sell_to_open_order():
    client = AlpacaClient.__new__(AlpacaClient)
    client.config = make_config()

    plan = {
        "symbol": "AAPL",
        "status": "planned",
        "contract_count": 2,
        "shares_held": 250,
        "shares_reserved": 200,
        "candidate": {
            "symbol": "AAPL260515C00158000",
            "premium_per_share": 1.4,
        },
    }

    request = client.build_covered_call_order_request(plan)

    assert isinstance(request, LimitOrderRequest)
    assert request.symbol == "AAPL260515C00158000"
    assert request.qty == 2
    assert request.side == OrderSide.SELL
    assert request.time_in_force == TimeInForce.DAY
    assert request.position_intent == PositionIntent.SELL_TO_OPEN
    assert request.limit_price == 1.4



def test_submit_covered_call_order_submits_limit_order_and_normalizes_response():
    client = AlpacaClient.__new__(AlpacaClient)
    client.config = make_config()

    submitted_requests = []
    order = SimpleNamespace(
        id="order-789",
        symbol="AAPL260515C00158000",
        side=OrderSide.SELL,
        qty="2",
        notional=None,
        status=SimpleNamespace(value="accepted"),
        type=SimpleNamespace(value="limit"),
        limit_price="1.4",
        time_in_force=SimpleNamespace(value="day"),
        position_intent=SimpleNamespace(value="sell_to_open"),
    )

    class FakeTradingClient:
        def submit_order(self, request):
            submitted_requests.append(request)
            return order

    client.trading = FakeTradingClient()

    result = client.submit_covered_call_order(
        {
            "symbol": "AAPL",
            "status": "planned",
            "contract_count": 2,
            "shares_held": 250,
            "shares_reserved": 200,
            "candidate": {
                "symbol": "AAPL260515C00158000",
                "premium_per_share": 1.4,
            },
        }
    )

    assert len(submitted_requests) == 1
    assert isinstance(submitted_requests[0], LimitOrderRequest)
    assert result == {
        "id": "order-789",
        "symbol": "AAPL260515C00158000",
        "side": "sell",
        "qty": "2",
        "status": "accepted",
        "type": "limit",
        "limit_price": "1.4",
        "time_in_force": "day",
        "position_intent": "sell_to_open",
    }



def test_build_long_call_order_request_builds_limit_buy_to_open_order():
    client = AlpacaClient.__new__(AlpacaClient)
    client.config = make_config()

    request = client.build_long_call_order_request(
        {
            "symbol": "NVDA",
            "status": "planned",
            "contract_count": 2,
            "candidate": {
                "symbol": "NVDA260515C00125000",
                "limit_price": 2.5,
            },
        }
    )

    assert isinstance(request, LimitOrderRequest)
    assert request.symbol == "NVDA260515C00125000"
    assert request.qty == 2
    assert request.side == OrderSide.BUY
    assert request.time_in_force == TimeInForce.DAY
    assert request.position_intent == PositionIntent.BUY_TO_OPEN
    assert request.limit_price == 2.5



def test_submit_long_call_order_submits_limit_order_and_normalizes_response():
    client = AlpacaClient.__new__(AlpacaClient)
    client.config = make_config()

    submitted_requests = []
    order = SimpleNamespace(
        id="order-999",
        symbol="NVDA260515C00125000",
        side=OrderSide.BUY,
        qty="2",
        notional=None,
        status=SimpleNamespace(value="accepted"),
        type=SimpleNamespace(value="limit"),
        limit_price="2.5",
        time_in_force=SimpleNamespace(value="day"),
        position_intent=SimpleNamespace(value="buy_to_open"),
    )

    class FakeTradingClient:
        def submit_order(self, request):
            submitted_requests.append(request)
            return order

    client.trading = FakeTradingClient()

    result = client.submit_long_call_order(
        {
            "symbol": "NVDA",
            "status": "planned",
            "contract_count": 2,
            "candidate": {
                "symbol": "NVDA260515C00125000",
                "limit_price": 2.5,
            },
        }
    )

    assert len(submitted_requests) == 1
    assert isinstance(submitted_requests[0], LimitOrderRequest)
    assert result == {
        "id": "order-999",
        "symbol": "NVDA260515C00125000",
        "side": "buy",
        "qty": "2",
        "status": "accepted",
        "type": "limit",
        "limit_price": "2.5",
        "time_in_force": "day",
        "position_intent": "buy_to_open",
    }
