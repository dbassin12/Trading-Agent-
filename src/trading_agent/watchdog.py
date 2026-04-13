"""Watchdog — monitors positions for stop-loss, kill switches, and heartbeat.

Runs every 15 minutes during market hours via cron.
Checks:
  1. Stop-loss on open positions (10% loss from entry)
  2. Daily drawdown kill switch (from risk.py limits)
  3. Portfolio heartbeat (logs snapshot, sends alert if issues)
  4. Writes kill_switch.json if triggered (consensus reads this)
"""

import json
import logging
from datetime import datetime
from pathlib import Path

from trading_agent.config import Config, load_config
from trading_agent.alpaca_client import AlpacaClient
from trading_agent.risk import check_daily_drawdown, check_total_drawdown
from trading_agent.db import TradeDB
from trading_agent.notifier import notify

logger = logging.getLogger(__name__)

_project_root = Path(__file__).resolve().parent.parent.parent

STOP_LOSS_PCT = 0.10  # 10% loss from entry triggers stop-loss


def _state_dir() -> Path:
    d = _project_root / "data" / "state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def activate_kill_switch(reason: str) -> None:
    """Write kill switch file to halt all trading."""
    path = _state_dir() / "kill_switch.json"
    data = {
        "active": True,
        "reason": reason,
        "activated_at": datetime.now().isoformat(),
    }
    path.write_text(json.dumps(data, indent=2))
    logger.warning(f"KILL SWITCH ACTIVATED: {reason}")


def deactivate_kill_switch() -> None:
    """Clear the kill switch."""
    path = _state_dir() / "kill_switch.json"
    data = {"active": False, "cleared_at": datetime.now().isoformat()}
    path.write_text(json.dumps(data, indent=2))
    logger.info("Kill switch deactivated")


def check_stop_losses(client: AlpacaClient) -> list[str]:
    """Check if any positions have hit stop-loss threshold."""
    positions = client.get_positions()
    alerts = []

    for pos in positions:
        pnl_pct = pos["unrealized_plpc"]
        if pnl_pct <= -STOP_LOSS_PCT:
            msg = (
                f"STOP-LOSS: {pos['symbol']} down {abs(pnl_pct)*100:.1f}% "
                f"(entry ${pos['avg_entry_price']:.2f}, now ${pos['current_price']:.2f}, "
                f"P&L ${pos['unrealized_pl']:.2f})"
            )
            alerts.append(msg)
            logger.warning(msg)

    return alerts


def check_drawdowns(config: Config, db: TradeDB, equity: float) -> list[str]:
    """Check daily and total drawdown against limits."""
    alerts = []

    # Daily drawdown
    today_pnl = db.get_today_pnl()
    daily = check_daily_drawdown(today_pnl, equity, config.max_daily_loss_pct)
    if not daily.allowed:
        alerts.append(f"DAILY DRAWDOWN: {daily.reason}")

    # Total drawdown
    starting = db.get_starting_equity()
    if starting and starting > 0:
        total = check_total_drawdown(equity, starting, config.max_total_drawdown_pct)
        if not total.allowed:
            alerts.append(f"TOTAL DRAWDOWN: {total.reason}")

    return alerts


def write_heartbeat(equity: float, positions: int, alerts: list[str]) -> None:
    """Write a heartbeat file so external systems can check we're alive."""
    path = _state_dir() / "heartbeat.json"
    data = {
        "timestamp": datetime.now().isoformat(),
        "equity": equity,
        "open_positions": positions,
        "alerts": len(alerts),
        "status": "warning" if alerts else "ok",
    }
    path.write_text(json.dumps(data, indent=2))


def run_watchdog(config: Config | None = None) -> dict:
    """Run all watchdog checks. Returns summary dict."""
    config = config or load_config()
    client = AlpacaClient(config)
    db = TradeDB(config.db_path)

    # Check market
    if not client.is_market_open():
        logger.info("Market closed — watchdog skipping")
        return {"status": "market_closed"}

    account = client.get_account()
    equity = account["equity"]
    positions = client.get_positions()

    all_alerts = []

    # Stop-loss checks
    stop_alerts = check_stop_losses(client)
    all_alerts.extend(stop_alerts)

    # Drawdown checks
    drawdown_alerts = check_drawdowns(config, db, equity)
    all_alerts.extend(drawdown_alerts)

    # Activate kill switch if any drawdown alert
    if drawdown_alerts:
        activate_kill_switch(" | ".join(drawdown_alerts))

    # Write heartbeat
    write_heartbeat(equity, len(positions), all_alerts)

    # Notify if alerts
    if all_alerts:
        msg = f"⚠️ WATCHDOG ALERT\n\n" + "\n".join(all_alerts)
        msg += f"\n\nEquity: ${equity:,.2f} | Positions: {len(positions)}"
        try:
            notify(config, msg)
        except Exception as e:
            logger.error(f"Failed to send watchdog alert: {e}")

    summary = {
        "status": "alert" if all_alerts else "ok",
        "equity": equity,
        "positions": len(positions),
        "alerts": all_alerts,
        "timestamp": datetime.now().isoformat(),
    }

    logger.info(f"Watchdog: {summary['status']} | equity=${equity:,.2f} | {len(positions)} positions | {len(all_alerts)} alerts")
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    result = run_watchdog()
    print(json.dumps(result, indent=2))
