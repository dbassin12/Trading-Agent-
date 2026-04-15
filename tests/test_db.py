import sqlite3
from pathlib import Path

from trading_agent.db import TradeDB


def _create_legacy_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE trades (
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
            status TEXT NOT NULL
        );

        CREATE TABLE portfolio_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            equity REAL NOT NULL,
            cash REAL NOT NULL,
            num_positions INTEGER NOT NULL,
            daily_pnl REAL,
            weekly_pnl REAL
        );

        CREATE TABLE risk_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            event_type TEXT NOT NULL,
            details TEXT NOT NULL,
            action_taken TEXT NOT NULL
        );
        """
    )
    conn.commit()
    conn.close()


def test_trade_db_migrates_legacy_trades_table_before_creating_signal_index(tmp_path: Path):
    db_path = tmp_path / "legacy-trades.db"
    _create_legacy_db(db_path)

    db = TradeDB(db_path)
    try:
        columns = {row[1] for row in db.conn.execute("PRAGMA table_info(trades)").fetchall()}
        indexes = {row[1] for row in db.conn.execute("PRAGMA index_list(trades)").fetchall()}

        assert "signal_id" in columns
        assert "idx_trades_signal_id" in indexes

        db.log_trade(
            symbol="GOOGL",
            side="buy",
            status="accepted",
            signal_id="premarket-20260414T101148-GOOGL-BUY-23b7d7e8",
        )
        signal_id = db.conn.execute("SELECT signal_id FROM trades ORDER BY id DESC LIMIT 1").fetchone()[0]
        assert signal_id == "premarket-20260414T101148-GOOGL-BUY-23b7d7e8"
    finally:
        db.close()
