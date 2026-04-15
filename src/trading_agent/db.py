import sqlite3
import logging
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    qty TEXT,
    notional TEXT,
    price TEXT,
    order_id TEXT,
    strategy TEXT,
    reasoning TEXT,
    status TEXT NOT NULL,
    signal_id TEXT
);

CREATE TABLE IF NOT EXISTS portfolio_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    equity REAL NOT NULL,
    cash REAL NOT NULL,
    num_positions INTEGER NOT NULL,
    daily_pnl REAL,
    weekly_pnl REAL
);

CREATE TABLE IF NOT EXISTS risk_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    event_type TEXT NOT NULL,
    details TEXT NOT NULL,
    action_taken TEXT NOT NULL
);
"""

_TRADES_MIGRATIONS: list[tuple[str, str]] = [
    ("signal_id", "TEXT"),
]


class TradeDB:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self):
        self.conn.executescript(SCHEMA)
        existing = {row[1] for row in self.conn.execute("PRAGMA table_info(trades)").fetchall()}
        for col_name, col_def in _TRADES_MIGRATIONS:
            if col_name not in existing:
                self.conn.execute(f"ALTER TABLE trades ADD COLUMN {col_name} {col_def}")
                logger.info(f"Migrated: added trades.{col_name}")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_trades_signal_id ON trades(signal_id)")
        self.conn.commit()

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def log_trade(
        self,
        symbol: str,
        side: str,
        qty: str | None = None,
        notional: str | None = None,
        price: str | None = None,
        order_id: str | None = None,
        strategy: str | None = None,
        reasoning: str | None = None,
        status: str = "submitted",
        signal_id: str | None = None,
    ):
        self.conn.execute(
            """INSERT INTO trades
            (timestamp, symbol, side, qty, notional, price, order_id, strategy, reasoning, status, signal_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (self._now(), symbol, side, qty, notional, price, order_id, strategy, reasoning, status, signal_id),
        )
        self.conn.commit()

    def log_snapshot(
        self,
        equity: float,
        cash: float,
        num_positions: int,
        daily_pnl: float | None = None,
        weekly_pnl: float | None = None,
    ):
        self.conn.execute(
            """INSERT INTO portfolio_snapshots
            (timestamp, equity, cash, num_positions, daily_pnl, weekly_pnl)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (self._now(), equity, cash, num_positions, daily_pnl, weekly_pnl),
        )
        self.conn.commit()

    def log_risk_event(self, event_type: str, details: str, action_taken: str):
        self.conn.execute(
            """INSERT INTO risk_events (timestamp, event_type, details, action_taken)
            VALUES (?, ?, ?, ?)""",
            (self._now(), event_type, details, action_taken),
        )
        self.conn.commit()

    def get_starting_equity(self) -> float | None:
        row = self.conn.execute(
            "SELECT equity FROM portfolio_snapshots ORDER BY id ASC LIMIT 1"
        ).fetchone()
        return row["equity"] if row else None

    def get_today_pnl(self) -> float:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        rows = self.conn.execute(
            "SELECT equity FROM portfolio_snapshots WHERE timestamp LIKE ? ORDER BY id",
            (f"{today}%",),
        ).fetchall()
        if len(rows) < 2:
            return 0.0
        return rows[-1]["equity"] - rows[0]["equity"]

    def get_consecutive_losses(self) -> int:
        rows = self.conn.execute(
            "SELECT daily_pnl FROM portfolio_snapshots WHERE daily_pnl IS NOT NULL "
            "ORDER BY id DESC LIMIT 10"
        ).fetchall()
        count = 0
        for row in rows:
            if row["daily_pnl"] < 0:
                count += 1
            else:
                break
        return count

    def close(self):
        self.conn.close()
