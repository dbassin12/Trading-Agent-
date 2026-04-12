"""Collector — fetches market data from Alpaca and research from Mission Control."""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, StockLatestQuoteRequest
from alpaca.data.timeframe import TimeFrame

from trading_agent.config import Config, load_config
from trading_agent.strategy import WATCHLIST

logger = logging.getLogger(__name__)

_project_root = Path(__file__).resolve().parent.parent.parent


def collect_bars(config: Config, symbols: list[str] | None = None, days: int = 30) -> dict:
    """Fetch daily OHLCV bars for the watchlist over the last N days."""
    symbols = symbols or WATCHLIST
    client = StockHistoricalDataClient(
        api_key=config.alpaca_api_key,
        secret_key=config.alpaca_secret_key,
    )

    end = datetime.now()
    start = end - timedelta(days=days)

    request = StockBarsRequest(
        symbol_or_symbols=symbols,
        timeframe=TimeFrame.Day,
        start=start,
        end=end,
    )

    bars = client.get_stock_bars(request)
    result = {}
    for symbol in symbols:
        symbol_bars = bars.data.get(symbol, [])
        result[symbol] = [
            {
                "timestamp": bar.timestamp.isoformat(),
                "open": float(bar.open),
                "high": float(bar.high),
                "low": float(bar.low),
                "close": float(bar.close),
                "volume": int(bar.volume),
                "vwap": float(bar.vwap) if bar.vwap else None,
            }
            for bar in symbol_bars
        ]

    return result


def collect_quotes(config: Config, symbols: list[str] | None = None) -> dict:
    """Fetch latest quotes for the watchlist."""
    symbols = symbols or WATCHLIST
    client = StockHistoricalDataClient(
        api_key=config.alpaca_api_key,
        secret_key=config.alpaca_secret_key,
    )

    request = StockLatestQuoteRequest(symbol_or_symbols=symbols)
    quotes = client.get_stock_latest_quote(request)

    return {
        sym: {
            "symbol": sym,
            "ask_price": float(q.ask_price),
            "bid_price": float(q.bid_price),
            "mid_price": round((float(q.ask_price) + float(q.bid_price)) / 2, 2),
        }
        for sym, q in quotes.items()
    }


def fetch_mc_research(mc_url: str = "http://localhost:7777") -> dict | None:
    """Fetch latest research from Mission Control (if available)."""
    import requests
    try:
        resp = requests.get(f"{mc_url}/api/trading/research", timeout=5)
        if resp.status_code == 200:
            return resp.json()
    except Exception as e:
        logger.warning(f"Could not fetch MC research: {e}")
    return None


def save_market_data(bars: dict, quotes: dict, research: dict | None = None) -> Path:
    """Save collected data to data/market/YYYY-MM-DD.json."""
    today = datetime.now().strftime("%Y-%m-%d")
    market_dir = _project_root / "data" / "market"
    market_dir.mkdir(parents=True, exist_ok=True)

    output = {
        "date": today,
        "collected_at": datetime.now().isoformat(),
        "bars": bars,
        "quotes": quotes,
    }
    if research:
        output["research"] = research

    out_path = market_dir / f"{today}.json"
    out_path.write_text(json.dumps(output, indent=2))
    logger.info(f"Market data saved to {out_path}")
    return out_path


def run_collector(config: Config | None = None) -> Path:
    """Full collection pipeline: bars + quotes + research -> JSON file."""
    config = config or load_config()

    logger.info(f"Collecting market data for {WATCHLIST}")
    bars = collect_bars(config)
    quotes = collect_quotes(config)
    research = fetch_mc_research()

    path = save_market_data(bars, quotes, research)
    logger.info(f"Collection complete: {sum(len(v) for v in bars.values())} bars, {len(quotes)} quotes")
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    path = run_collector()
    print(f"Saved: {path}")
