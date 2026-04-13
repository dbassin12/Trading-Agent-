import logging
from decimal import Decimal

from alpaca.trading.client import TradingClient
from alpaca.trading.requests import MarketOrderRequest, LimitOrderRequest, GetOrdersRequest
from alpaca.trading.enums import OrderSide, TimeInForce, OrderType, QueryOrderStatus
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockLatestQuoteRequest

from trading_agent.config import Config

logger = logging.getLogger(__name__)


class AlpacaClient:
    def __init__(self, config: Config):
        self.config = config
        self.trading = TradingClient(
            api_key=config.alpaca_api_key,
            secret_key=config.alpaca_secret_key,
            paper=config.is_paper,
        )
        self.data = StockHistoricalDataClient(
            api_key=config.alpaca_api_key,
            secret_key=config.alpaca_secret_key,
        )

    def get_account(self) -> dict:
        account = self.trading.get_account()
        return {
            "equity": float(account.equity),
            "cash": float(account.cash),
            "buying_power": float(account.buying_power),
            "portfolio_value": float(account.portfolio_value),
            "daytrade_count": account.daytrade_count,
            "status": account.status,
        }

    def is_market_open(self) -> bool:
        clock = self.trading.get_clock()
        return clock.is_open

    def get_positions(self) -> list[dict]:
        positions = self.trading.get_all_positions()
        return [
            {
                "symbol": p.symbol,
                "qty": float(p.qty),
                "avg_entry_price": float(p.avg_entry_price),
                "current_price": float(p.current_price),
                "market_value": float(p.market_value),
                "unrealized_pl": float(p.unrealized_pl),
                "unrealized_plpc": float(p.unrealized_plpc),
            }
            for p in positions
        ]

    def get_quote(self, symbol: str) -> dict:
        request = StockLatestQuoteRequest(symbol_or_symbols=symbol)
        quotes = self.data.get_stock_latest_quote(request)
        quote = quotes[symbol]
        return {
            "symbol": symbol,
            "ask_price": float(quote.ask_price),
            "bid_price": float(quote.bid_price),
            "ask_size": quote.ask_size,
            "bid_size": quote.bid_size,
        }

    def get_quotes(self, symbols: list[str]) -> dict[str, dict]:
        request = StockLatestQuoteRequest(symbol_or_symbols=symbols)
        quotes = self.data.get_stock_latest_quote(request)
        return {
            sym: {
                "symbol": sym,
                "ask_price": float(q.ask_price),
                "bid_price": float(q.bid_price),
            }
            for sym, q in quotes.items()
        }

    def submit_market_order(
        self,
        symbol: str,
        qty: float | None = None,
        notional: float | None = None,
        side: str = "buy",
        time_in_force: str = "day",
    ) -> dict:
        order_side = OrderSide.BUY if side == "buy" else OrderSide.SELL
        tif = TimeInForce.DAY if time_in_force == "day" else TimeInForce.GTC

        kwargs = {
            "symbol": symbol,
            "side": order_side,
            "time_in_force": tif,
            "type": OrderType.MARKET,
        }
        if notional is not None:
            kwargs["notional"] = notional
        elif qty is not None:
            kwargs["qty"] = qty
        else:
            raise ValueError("Must provide either qty or notional")

        request = MarketOrderRequest(**kwargs)
        order = self.trading.submit_order(request)
        logger.info(f"Order submitted: {side} {symbol} | order_id={order.id}")
        return {
            "id": str(order.id),
            "symbol": order.symbol,
            "side": order.side.value,
            "qty": str(order.qty) if order.qty else None,
            "notional": str(order.notional) if order.notional else None,
            "status": order.status.value,
            "type": order.type.value,
        }

    def get_recent_orders(self, limit: int = 10) -> list[dict]:
        orders = self.trading.get_orders(
            filter=GetOrdersRequest(
                status=QueryOrderStatus.ALL,
                limit=limit,
            )
        )
        return [
            {
                "id": str(o.id),
                "symbol": o.symbol,
                "side": o.side.value,
                "qty": str(o.qty) if o.qty else None,
                "filled_avg_price": str(o.filled_avg_price) if o.filled_avg_price else None,
                "status": o.status.value,
                "submitted_at": str(o.submitted_at),
            }
            for o in orders
        ]
