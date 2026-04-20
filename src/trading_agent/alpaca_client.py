import logging
from datetime import date, timedelta
from typing import Any

from alpaca.data.enums import OptionsFeed
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.historical.option import OptionHistoricalDataClient
from alpaca.data.requests import OptionChainRequest, StockLatestQuoteRequest
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import (
    ContractType,
    OrderSide,
    OrderType,
    PositionIntent,
    QueryOrderStatus,
    TimeInForce,
)
from alpaca.trading.requests import (
    GetOptionContractsRequest,
    GetOrdersRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    StopOrderRequest,
    TrailingStopOrderRequest,
)

from trading_agent.config import Config
from trading_agent.covered_calls import CoveredCallPolicy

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
        self.option_data = OptionHistoricalDataClient(
            api_key=config.alpaca_api_key,
            secret_key=config.alpaca_secret_key,
        )

    @staticmethod
    def _as_iso_date(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            return value
        if hasattr(value, "isoformat"):
            return value.isoformat()
        return str(value)

    @staticmethod
    def _as_float(value: Any) -> float | None:
        if value is None:
            return None
        return float(value)

    @staticmethod
    def _as_int(value: Any) -> int | None:
        if value is None:
            return None
        return int(float(value))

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

    def _get_option_contracts(self, request: GetOptionContractsRequest) -> list[Any]:
        contracts = []
        page_token = None
        while True:
            current_request = request.model_copy(update={"page_token": page_token})
            response = self.trading.get_option_contracts(current_request)
            contracts.extend(response.option_contracts or [])
            page_token = response.next_page_token
            if not page_token:
                return contracts

    def get_live_option_chain(
        self,
        symbol: str,
        *,
        policy: CoveredCallPolicy | None = None,
        as_of: date | None = None,
    ) -> dict[str, Any]:
        if getattr(self, "option_data", None) is None:
            return {
                "status": "blocked",
                "reason": "alpaca-py option market data client is unavailable in this environment",
                "contracts": [],
                "source": "alpaca_option_chain",
            }

        policy = policy or CoveredCallPolicy()
        as_of = as_of or date.today()
        expiration_date_gte = as_of + timedelta(days=policy.target_dte_min)
        expiration_date_lte = as_of + timedelta(days=policy.target_dte_max)

        contracts_request = GetOptionContractsRequest(
            underlying_symbols=[symbol],
            type=ContractType.CALL,
            expiration_date_gte=expiration_date_gte,
            expiration_date_lte=expiration_date_lte,
            limit=100,
        )

        try:
            option_contracts = self._get_option_contracts(contracts_request)
        except Exception as exc:
            logger.warning("Failed to fetch Alpaca option contracts for %s: %s", symbol, exc)
            return {
                "status": "blocked",
                "reason": f"failed to fetch Alpaca option contracts: {exc}",
                "contracts": [],
                "source": "alpaca_option_chain",
            }

        if not option_contracts:
            return {
                "status": "ok",
                "reason": "no call contracts returned by Alpaca for the requested policy window",
                "contracts": [],
                "contracts_fetched": 0,
                "source": "alpaca_option_chain",
                "feed": OptionsFeed.INDICATIVE.value,
            }

        snapshot_request = OptionChainRequest(
            underlying_symbol=symbol,
            feed=OptionsFeed.INDICATIVE,
            type=ContractType.CALL,
            expiration_date_gte=expiration_date_gte,
            expiration_date_lte=expiration_date_lte,
        )

        try:
            snapshots = self.option_data.get_option_chain(snapshot_request)
        except Exception as exc:
            logger.warning("Failed to fetch Alpaca option snapshots for %s: %s", symbol, exc)
            return {
                "status": "blocked",
                "reason": f"failed to fetch Alpaca option chain snapshots: {exc}",
                "contracts": [],
                "source": "alpaca_option_chain",
            }

        normalized_contracts = []
        for contract in option_contracts:
            snapshot = snapshots.get(contract.symbol)
            latest_quote = getattr(snapshot, "latest_quote", None)
            latest_trade = getattr(snapshot, "latest_trade", None)
            greeks = getattr(snapshot, "greeks", None)
            bid_price = self._as_float(getattr(latest_quote, "bid_price", None))
            ask_price = self._as_float(getattr(latest_quote, "ask_price", None))
            mark_price = None
            if bid_price is not None and ask_price is not None:
                mark_price = round((bid_price + ask_price) / 2.0, 4)

            normalized_contracts.append(
                {
                    "symbol": contract.symbol,
                    "expiration_date": self._as_iso_date(contract.expiration_date),
                    "strike_price": float(contract.strike_price),
                    "bid_price": bid_price,
                    "ask_price": ask_price,
                    "bid_size": self._as_float(getattr(latest_quote, "bid_size", None)),
                    "ask_size": self._as_float(getattr(latest_quote, "ask_size", None)),
                    "last_trade_price": self._as_float(getattr(latest_trade, "price", None)),
                    "last_trade_size": self._as_float(getattr(latest_trade, "size", None)),
                    "last_trade_at": getattr(
                        getattr(latest_trade, "timestamp", None), "isoformat", lambda: None
                    )(),
                    "mark_price": mark_price,
                    "open_interest": self._as_int(getattr(contract, "open_interest", None)),
                    "open_interest_date": self._as_iso_date(
                        getattr(contract, "open_interest_date", None)
                    ),
                    "close_price": self._as_float(getattr(contract, "close_price", None)),
                    "close_price_date": self._as_iso_date(
                        getattr(contract, "close_price_date", None)
                    ),
                    "implied_volatility": self._as_float(
                        getattr(snapshot, "implied_volatility", None)
                    ),
                    "delta": self._as_float(getattr(greeks, "delta", None)),
                    "gamma": self._as_float(getattr(greeks, "gamma", None)),
                    "theta": self._as_float(getattr(greeks, "theta", None)),
                    "vega": self._as_float(getattr(greeks, "vega", None)),
                    "rho": self._as_float(getattr(greeks, "rho", None)),
                    "contract_type": getattr(
                        getattr(contract, "type", None),
                        "value",
                        str(getattr(contract, "type", "")),
                    ).lower(),
                    "contract_size": self._as_int(getattr(contract, "size", None)),
                    "style": getattr(
                        getattr(contract, "style", None),
                        "value",
                        str(getattr(contract, "style", "")),
                    ).lower(),
                    "tradable": bool(getattr(contract, "tradable", False)),
                    "source": "alpaca_option_chain",
                }
            )

        return {
            "status": "ok",
            "contracts": normalized_contracts,
            "contracts_fetched": len(normalized_contracts),
            "source": "alpaca_option_chain",
            "feed": OptionsFeed.INDICATIVE.value,
        }

    @staticmethod
    def _normalize_submitted_limit_order(order: Any) -> dict[str, Any]:
        return {
            "id": str(order.id),
            "symbol": order.symbol,
            "side": order.side.value,
            "qty": str(order.qty) if order.qty else None,
            "status": order.status.value,
            "type": order.type.value,
            "limit_price": str(order.limit_price) if getattr(order, "limit_price", None) else None,
            "time_in_force": getattr(order.time_in_force, "value", str(order.time_in_force)),
            "position_intent": getattr(
                getattr(order, "position_intent", None),
                "value",
                str(getattr(order, "position_intent", "")),
            )
            or None,
        }

    def build_covered_call_order_request(self, plan: dict[str, Any]) -> LimitOrderRequest:
        candidate = plan.get("candidate") or {}
        contract_symbol = candidate.get("symbol")
        contract_count = int(plan.get("contract_count", 0))
        limit_price = candidate.get("premium_per_share")

        if not contract_symbol:
            raise ValueError("Covered-call plan is missing a candidate option symbol")
        if contract_count <= 0:
            raise ValueError("Covered-call plan must include at least one contract")
        if limit_price is None:
            raise ValueError("Covered-call plan is missing a premium_per_share limit price")

        return LimitOrderRequest(
            symbol=contract_symbol,
            qty=contract_count,
            side=OrderSide.SELL,
            time_in_force=TimeInForce.DAY,
            limit_price=float(limit_price),
            position_intent=PositionIntent.SELL_TO_OPEN,
        )

    def build_long_call_order_request(self, plan: dict[str, Any]) -> LimitOrderRequest:
        candidate = plan.get("candidate") or {}
        contract_symbol = candidate.get("symbol")
        contract_count = int(plan.get("contract_count", 0))
        limit_price = candidate.get("limit_price") or candidate.get("ask_price")

        if not contract_symbol:
            raise ValueError("Long-call plan is missing a candidate option symbol")
        if contract_count <= 0:
            raise ValueError("Long-call plan must include at least one contract")
        if limit_price is None:
            raise ValueError("Long-call plan is missing a limit price")

        return LimitOrderRequest(
            symbol=contract_symbol,
            qty=contract_count,
            side=OrderSide.BUY,
            time_in_force=TimeInForce.DAY,
            limit_price=float(limit_price),
            position_intent=PositionIntent.BUY_TO_OPEN,
        )

    def submit_covered_call_order(self, plan: dict[str, Any]) -> dict[str, Any]:
        request = self.build_covered_call_order_request(plan)
        order = self.trading.submit_order(request)
        logger.info(
            "Covered-call order submitted: %s x%s | order_id=%s",
            request.symbol,
            request.qty,
            order.id,
        )
        return self._normalize_submitted_limit_order(order)

    def submit_long_call_order(self, plan: dict[str, Any]) -> dict[str, Any]:
        request = self.build_long_call_order_request(plan)
        order = self.trading.submit_order(request)
        logger.info(
            "Long-call order submitted: %s x%s @ %s | order_id=%s",
            request.symbol,
            request.qty,
            request.limit_price,
            order.id,
        )
        return self._normalize_submitted_limit_order(order)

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

    def submit_trailing_stop(
        self,
        symbol: str,
        qty: float,
        trail_percent: float,
        time_in_force: str = "gtc",
    ) -> dict:
        """Attach a server-side trailing-stop SELL order to an existing long position.

        `trail_percent` is a fraction (0.07 = 7%). Alpaca ratchets the stop
        price up as the underlying rises, then triggers a market sell when the
        underlying falls by `trail_percent` from the high-water mark. The
        broker manages it entirely; we don't need a polling cron.

        Use `time_in_force="gtc"` by default so the stop survives across
        market sessions. Alpaca converts GTC to Day for market-closed periods
        and restores GTC at next open.
        """
        tif = TimeInForce.DAY if time_in_force == "day" else TimeInForce.GTC
        request = TrailingStopOrderRequest(
            symbol=symbol,
            qty=qty,
            side=OrderSide.SELL,
            time_in_force=tif,
            trail_percent=round(trail_percent * 100, 4),  # Alpaca expects the percent value (e.g. 7.0 for 7%)
        )
        order = self.trading.submit_order(request)
        logger.info(
            "Trailing stop attached: %s qty=%s trail=%.2f%% | order_id=%s",
            symbol,
            qty,
            trail_percent * 100,
            order.id,
        )
        return {
            "id": str(order.id),
            "symbol": order.symbol,
            "side": order.side.value,
            "qty": str(order.qty) if order.qty else None,
            "trail_percent": str(order.trail_percent) if order.trail_percent is not None else None,
            "status": order.status.value,
            "type": order.type.value,
        }

    def submit_stop_order(
        self,
        symbol: str,
        qty: float,
        stop_price: float,
        time_in_force: str = "day",
    ) -> dict:
        """Submit a fixed-price stop SELL. Used for fractional positions where
        Alpaca rejects trailing-stop orders. DAY tif means the stop expires at
        close — caller (the daily restop cron) re-attaches the next morning.
        """
        tif = TimeInForce.DAY if time_in_force == "day" else TimeInForce.GTC
        request = StopOrderRequest(
            symbol=symbol,
            qty=qty,
            side=OrderSide.SELL,
            time_in_force=tif,
            stop_price=round(stop_price, 2),
        )
        order = self.trading.submit_order(request)
        logger.info(
            "Stop attached: %s qty=%s stop=$%.2f tif=%s | order_id=%s",
            symbol,
            qty,
            stop_price,
            time_in_force,
            order.id,
        )
        return {
            "id": str(order.id),
            "symbol": order.symbol,
            "side": order.side.value,
            "qty": str(order.qty) if order.qty else None,
            "stop_price": str(order.stop_price) if order.stop_price is not None else None,
            "status": order.status.value,
            "type": order.type.value,
        }

    def get_open_orders(self, symbols: list[str] | None = None) -> list[dict]:
        """Return all open orders, optionally filtered by symbol list. Used by
        the daily restop cron to find existing protective stops to cancel
        before re-attaching fresh ones.
        """
        request = GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=symbols)
        orders = self.trading.get_orders(filter=request)
        result = []
        for o in orders:
            result.append({
                "id": str(o.id),
                "symbol": o.symbol,
                "side": o.side.value,
                "qty": str(o.qty) if o.qty else None,
                "type": o.type.value,
                "status": o.status.value,
                "stop_price": str(o.stop_price) if o.stop_price is not None else None,
                "trail_percent": str(o.trail_percent) if o.trail_percent is not None else None,
            })
        return result

    def cancel_order(self, order_id: str) -> None:
        """Cancel an open order by id. No return — Alpaca returns 204 on success."""
        self.trading.cancel_order_by_id(order_id)
        logger.info("Order cancelled: %s", order_id)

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
