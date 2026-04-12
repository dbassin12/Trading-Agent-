"""Technical indicators — pure Python, no numpy/pandas required."""

import json
import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_project_root = Path(__file__).resolve().parent.parent.parent


def sma(closes: list[float], period: int) -> list[float | None]:
    """Simple Moving Average. Returns list same length as closes, None for insufficient data."""
    result = []
    for i in range(len(closes)):
        if i < period - 1:
            result.append(None)
        else:
            window = closes[i - period + 1 : i + 1]
            result.append(round(sum(window) / period, 4))
    return result


def ema(closes: list[float], period: int) -> list[float | None]:
    """Exponential Moving Average."""
    if len(closes) < period:
        return [None] * len(closes)

    result: list[float | None] = [None] * (period - 1)
    # Seed with SMA of first `period` values
    seed = sum(closes[:period]) / period
    result.append(round(seed, 4))

    multiplier = 2 / (period + 1)
    for i in range(period, len(closes)):
        prev = result[-1]
        val = (closes[i] - prev) * multiplier + prev
        result.append(round(val, 4))
    return result


def rsi(closes: list[float], period: int = 14) -> list[float | None]:
    """Relative Strength Index (Wilder's smoothing)."""
    if len(closes) < period + 1:
        return [None] * len(closes)

    result: list[float | None] = [None] * period

    # Calculate initial average gain/loss
    gains = []
    losses = []
    for i in range(1, period + 1):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0))
        losses.append(max(-delta, 0))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    if avg_loss == 0:
        result.append(100.0)
    else:
        rs = avg_gain / avg_loss
        result.append(round(100 - 100 / (1 + rs), 2))

    # Wilder's smoothing for subsequent values
    for i in range(period + 1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gain = max(delta, 0)
        loss = max(-delta, 0)

        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period

        if avg_loss == 0:
            result.append(100.0)
        else:
            rs = avg_gain / avg_loss
            result.append(round(100 - 100 / (1 + rs), 2))

    return result


def macd(
    closes: list[float],
    fast: int = 12,
    slow: int = 26,
    signal_period: int = 9,
) -> dict[str, list[float | None]]:
    """MACD (Moving Average Convergence Divergence).

    Returns dict with keys: macd_line, signal_line, histogram.
    """
    fast_ema = ema(closes, fast)
    slow_ema = ema(closes, slow)

    # MACD line = fast EMA - slow EMA
    macd_line = []
    for f, s in zip(fast_ema, slow_ema):
        if f is not None and s is not None:
            macd_line.append(round(f - s, 4))
        else:
            macd_line.append(None)

    # Signal line = EMA of MACD line (only non-None values)
    macd_values = [v for v in macd_line if v is not None]
    if len(macd_values) >= signal_period:
        signal_ema = ema(macd_values, signal_period)
        # Pad signal back to full length
        pad = len(macd_line) - len(macd_values)
        signal_line = [None] * pad + signal_ema
    else:
        signal_line = [None] * len(macd_line)

    # Histogram = MACD - Signal
    histogram = []
    for m, s in zip(macd_line, signal_line):
        if m is not None and s is not None:
            histogram.append(round(m - s, 4))
        else:
            histogram.append(None)

    return {
        "macd_line": macd_line,
        "signal_line": signal_line,
        "histogram": histogram,
    }


def compute_indicators(bars: list[dict]) -> dict:
    """Compute all indicators for a single symbol's bar data.

    Args:
        bars: List of bar dicts with 'close', 'high', 'low', 'volume' keys.

    Returns:
        Dict with latest indicator values and trend signals.
    """
    if len(bars) < 2:
        return {"error": "insufficient data", "bar_count": len(bars)}

    closes = [b["close"] for b in bars]
    highs = [b["high"] for b in bars]
    lows = [b["low"] for b in bars]
    volumes = [b["volume"] for b in bars]

    latest_close = closes[-1]

    # SMAs
    sma_10 = sma(closes, 10)
    sma_20 = sma(closes, 20)
    sma_50 = sma(closes, 50) if len(closes) >= 50 else [None] * len(closes)

    # RSI
    rsi_14 = rsi(closes, 14)

    # MACD
    macd_data = macd(closes)

    # Volume average (20-day)
    vol_sma = sma(volumes, 20)

    # Derive signals
    signals = []

    # SMA crossover
    if sma_10[-1] is not None and sma_20[-1] is not None:
        if sma_10[-1] > sma_20[-1]:
            signals.append("SMA10 > SMA20 (bullish)")
        else:
            signals.append("SMA10 < SMA20 (bearish)")

    # RSI
    if rsi_14[-1] is not None:
        if rsi_14[-1] > 70:
            signals.append(f"RSI {rsi_14[-1]} (overbought)")
        elif rsi_14[-1] < 30:
            signals.append(f"RSI {rsi_14[-1]} (oversold)")
        else:
            signals.append(f"RSI {rsi_14[-1]} (neutral)")

    # MACD crossover
    if macd_data["histogram"][-1] is not None:
        hist = macd_data["histogram"][-1]
        if hist > 0:
            signals.append("MACD histogram positive (bullish)")
        else:
            signals.append("MACD histogram negative (bearish)")

    # Volume spike
    if vol_sma[-1] is not None and vol_sma[-1] > 0:
        vol_ratio = volumes[-1] / vol_sma[-1]
        if vol_ratio > 1.5:
            signals.append(f"Volume spike {vol_ratio:.1f}x average")

    # Price vs SMA50
    if sma_50[-1] is not None:
        if latest_close > sma_50[-1]:
            signals.append("Price above SMA50 (uptrend)")
        else:
            signals.append("Price below SMA50 (downtrend)")

    return {
        "close": latest_close,
        "sma_10": sma_10[-1],
        "sma_20": sma_20[-1],
        "sma_50": sma_50[-1],
        "rsi_14": rsi_14[-1],
        "macd_line": macd_data["macd_line"][-1],
        "macd_signal": macd_data["signal_line"][-1],
        "macd_histogram": macd_data["histogram"][-1],
        "volume": volumes[-1],
        "volume_sma_20": vol_sma[-1],
        "signals": signals,
    }


def run_technical(market_data_path: Path | None = None) -> Path:
    """Load today's market data, compute indicators for all symbols, save results."""
    if market_data_path is None:
        today = datetime.now().strftime("%Y-%m-%d")
        market_data_path = _project_root / "data" / "market" / f"{today}.json"

    if not market_data_path.exists():
        raise FileNotFoundError(f"No market data at {market_data_path}. Run collector first.")

    market_data = json.loads(market_data_path.read_text())
    bars_by_symbol = market_data["bars"]

    results = {}
    for symbol, bars in bars_by_symbol.items():
        results[symbol] = compute_indicators(bars)
        logger.info(f"{symbol}: {len(bars)} bars -> {len(results[symbol].get('signals', []))} signals")

    output = {
        "date": market_data["date"],
        "computed_at": datetime.now().isoformat(),
        "indicators": results,
    }

    signals_dir = _project_root / "data" / "signals"
    signals_dir.mkdir(parents=True, exist_ok=True)
    out_path = signals_dir / "technical.json"
    out_path.write_text(json.dumps(output, indent=2))
    logger.info(f"Technical indicators saved to {out_path}")
    return out_path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    path = run_technical()
    print(f"Saved: {path}")
