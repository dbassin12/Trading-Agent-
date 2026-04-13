from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from alpaca.trading.enums import OrderSide, QueryOrderStatus
from alpaca.trading.requests import GetOrdersRequest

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
