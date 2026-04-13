"""Tests for technical indicators — pure math, no API calls."""

import pytest
from trading_agent.technical import sma, ema, rsi, macd, compute_indicators


class TestSMA:
    def test_basic(self):
        closes = [1.0, 2.0, 3.0, 4.0, 5.0]
        result = sma(closes, 3)
        assert result[0] is None
        assert result[1] is None
        assert result[2] == 2.0
        assert result[3] == 3.0
        assert result[4] == 4.0

    def test_period_equals_length(self):
        closes = [10.0, 20.0, 30.0]
        result = sma(closes, 3)
        assert result[-1] == 20.0

    def test_period_1(self):
        closes = [5.0, 10.0, 15.0]
        result = sma(closes, 1)
        assert result == [5.0, 10.0, 15.0]

    def test_insufficient_data(self):
        result = sma([1.0, 2.0], 5)
        assert result == [None, None]


class TestEMA:
    def test_basic(self):
        closes = [22.0, 22.5, 23.0, 22.8, 23.5, 24.0, 23.8, 24.2, 24.5, 25.0]
        result = ema(closes, 5)
        assert result[0] is None
        assert result[3] is None
        assert result[4] is not None  # First EMA value (SMA seed)
        assert all(v is not None for v in result[4:])

    def test_insufficient_data(self):
        result = ema([1.0, 2.0], 5)
        assert result == [None, None]

    def test_seed_is_sma(self):
        closes = [2.0, 4.0, 6.0, 8.0, 10.0]
        result = ema(closes, 5)
        assert result[4] == 6.0  # SMA of [2,4,6,8,10] = 6


class TestRSI:
    def test_all_gains(self):
        closes = [float(i) for i in range(20)]  # 0,1,2,...,19
        result = rsi(closes, 14)
        assert result[-1] == 100.0

    def test_all_losses(self):
        closes = [float(20 - i) for i in range(20)]  # 20,19,...,1
        result = rsi(closes, 14)
        assert result[-1] == 0.0

    def test_range(self):
        # Mixed data should produce RSI between 0 and 100
        closes = [44.0, 44.34, 44.09, 43.61, 44.33, 44.83, 45.10, 45.42,
                  45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03]
        result = rsi(closes, 14)
        latest = result[-1]
        assert latest is not None
        assert 0 <= latest <= 100

    def test_insufficient_data(self):
        result = rsi([1.0, 2.0, 3.0], 14)
        assert all(v is None for v in result)


class TestMACD:
    def test_structure(self):
        # Need at least 26+ bars for slow EMA
        closes = [float(100 + i * 0.5) for i in range(40)]
        result = macd(closes)
        assert "macd_line" in result
        assert "signal_line" in result
        assert "histogram" in result
        assert len(result["macd_line"]) == 40

    def test_trending_up(self):
        closes = [float(100 + i) for i in range(50)]
        result = macd(closes)
        # In a strong uptrend, MACD line should be positive
        non_none = [v for v in result["macd_line"] if v is not None]
        assert non_none[-1] > 0

    def test_insufficient_data(self):
        closes = [1.0, 2.0, 3.0]
        result = macd(closes)
        assert all(v is None for v in result["macd_line"])


class TestComputeIndicators:
    def _make_bars(self, n: int, base: float = 100.0, trend: float = 0.5):
        return [
            {
                "close": base + i * trend,
                "high": base + i * trend + 1,
                "low": base + i * trend - 1,
                "volume": 1000000 + i * 10000,
            }
            for i in range(n)
        ]

    def test_full_indicators(self):
        bars = self._make_bars(60)
        result = compute_indicators(bars)
        assert "close" in result
        assert "sma_10" in result
        assert "rsi_14" in result
        assert "signals" in result
        assert isinstance(result["signals"], list)
        assert result["sma_50"] is not None  # 60 bars > 50

    def test_minimal_data(self):
        bars = self._make_bars(5)
        result = compute_indicators(bars)
        assert result["sma_10"] is None  # Not enough data
        assert result["close"] == bars[-1]["close"]

    def test_insufficient_data(self):
        result = compute_indicators([{"close": 1, "high": 2, "low": 0, "volume": 100}])
        assert "error" in result

    def test_signals_bullish_trend(self):
        bars = self._make_bars(60, base=100, trend=1.0)
        result = compute_indicators(bars)
        signal_text = " ".join(result["signals"])
        assert "bullish" in signal_text.lower() or "uptrend" in signal_text.lower()
