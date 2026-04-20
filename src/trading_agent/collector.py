"""Collector — fetches market data from Alpaca and research from Mission Control."""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, StockLatestQuoteRequest
from alpaca.data.timeframe import TimeFrame

from trading_agent.alpaca_client import AlpacaClient
from trading_agent.config import Config, load_config
from trading_agent.experiment import is_swing_experiment_mode
from trading_agent.market_research import DEPLOYMENT_FALLBACK_SYMBOLS, SCAN_UNIVERSE, generate_market_research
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


def save_market_data(
    bars: dict,
    quotes: dict,
    research: dict | None = None,
    market_research: dict | None = None,
    market_regime: dict | None = None,
) -> Path:
    """Save collected data to `data/market/YYYY-MM-DD-HHMMSS.json` and keep the
    date-level file (`YYYY-MM-DD.json`) as a pointer to the most recent snapshot.

    The versioned filename preserves history so a consensus signal can pin the
    exact snapshot it reasoned over. The date-level file is retained for
    backwards compatibility with any reader that still globs by date.
    """
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%Y-%m-%d-%H%M%S")
    market_dir = _project_root / "data" / "market"
    market_dir.mkdir(parents=True, exist_ok=True)

    output = {
        "date": today,
        "collected_at": now.isoformat(),
        "bars": bars,
        "quotes": quotes,
    }
    if research:
        output["research"] = research
    if market_research:
        output["market_research"] = market_research
    if market_regime:
        output["market_regime"] = market_regime

    serialized = json.dumps(output, indent=2)
    versioned_path = market_dir / f"{stamp}.json"
    versioned_path.write_text(serialized)
    # Date-level alias: a plain file copy, not a symlink, so readers that stat/read
    # the path behave identically across filesystems and restores.
    date_path = market_dir / f"{today}.json"
    date_path.write_text(serialized)
    logger.info(f"Market data saved to {versioned_path} (alias: {date_path})")
    return versioned_path


def run_collector(config: Config | None = None) -> Path:
    """Full collection pipeline: bars + quotes + research -> JSON file."""
    config = config or load_config()
    swing_experiment_mode = is_swing_experiment_mode()

    market_research = {
        "status": "no_trade" if swing_experiment_mode else "fallback",
        "summary": (
            "Swing experiment mode active: market scan not run, passive-beta fallback disabled, defaulting to HOLD / NO TRADE."
            if swing_experiment_mode
            else "Market scan not run; using deployment watchlist."
        ),
        "selected_symbols": [] if swing_experiment_mode else list(DEPLOYMENT_FALLBACK_SYMBOLS),
        "candidates": [],
        "universe_size": len(SCAN_UNIVERSE),
        "selection_count": 0 if swing_experiment_mode else len(DEPLOYMENT_FALLBACK_SYMBOLS),
        "regime": {
            "status": "fallback",
            "label": "unknown",
            "summary": "Regime unavailable: market scan not run.",
        },
    }
    market_regime = market_research["regime"]
    active_symbols = list(dict.fromkeys(WATCHLIST + DEPLOYMENT_FALLBACK_SYMBOLS))
    account = None
    positions = []

    try:
        portfolio_client = AlpacaClient(config)
        account = portfolio_client.get_account()
        positions = portfolio_client.get_positions()
    except Exception as exc:
        logger.warning(f"Could not load portfolio state for deployment-aware research: {exc}")

    try:
        logger.info(f"Scanning broader universe for candidates: {SCAN_UNIVERSE}")
        universe_bars = collect_bars(config, symbols=SCAN_UNIVERSE, days=120)
        market_research = generate_market_research(
            universe_bars,
            fallback_symbols=DEPLOYMENT_FALLBACK_SYMBOLS,
            account=account,
            positions=positions,
        )
        market_regime = market_research.get("regime", market_regime)
        active_symbols = list(dict.fromkeys(WATCHLIST + market_research["selected_symbols"]))
    except Exception as exc:
        logger.warning(f"Market scan failed, falling back to deployment watchlist: {exc}")
        market_research = {
            "status": "no_trade" if swing_experiment_mode else "fallback",
            "summary": (
                f"Swing experiment mode active: market scan failed ({exc}), passive-beta fallback disabled, defaulting to HOLD / NO TRADE."
                if swing_experiment_mode
                else f"Market scan failed ({exc}); using deployment watchlist."
            ),
            "selected_symbols": [] if swing_experiment_mode else list(DEPLOYMENT_FALLBACK_SYMBOLS),
            "candidates": [],
            "universe_size": len(SCAN_UNIVERSE),
            "selection_count": 0 if swing_experiment_mode else len(DEPLOYMENT_FALLBACK_SYMBOLS),
            "regime": {
                "status": "fallback",
                "label": "unknown",
                "summary": f"Regime unavailable because market scan failed ({exc}).",
            },
        }
        market_regime = market_research["regime"]
        active_symbols = list(dict.fromkeys(WATCHLIST + DEPLOYMENT_FALLBACK_SYMBOLS))

    logger.info(f"Collecting market data for active symbols: {active_symbols}")
    bars = collect_bars(config, symbols=active_symbols)
    quotes = collect_quotes(config, symbols=active_symbols)
    research = fetch_mc_research()

    path = save_market_data(bars, quotes, research, market_research, market_regime)
    logger.info(f"Collection complete: {sum(len(v) for v in bars.values())} bars, {len(quotes)} quotes")
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    path = run_collector()
    print(f"Saved: {path}")
