from dataclasses import dataclass

WATCHLIST = ["SPY", "AAPL", "MSFT", "GOOGL", "AMZN"]


@dataclass
class TradeSignal:
    symbol: str
    side: str  # "buy" or "sell"
    notional: float  # dollar amount
    reason: str


def simple_strategy(
    positions: list[dict],
    quotes: dict[str, dict],
    equity: float,
) -> TradeSignal | None:
    """Phase 1 stub strategy: buy $5 of SPY if we have no SPY position."""
    held_symbols = {p["symbol"] for p in positions}

    if "SPY" not in held_symbols and equity > 10:
        return TradeSignal(
            symbol="SPY",
            side="buy",
            notional=5.0,
            reason="Phase 1 stub: initial SPY position",
        )

    return None
