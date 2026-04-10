import logging
import sys
from pathlib import Path

from trading_agent.config import load_config
from trading_agent.alpaca_client import AlpacaClient
from trading_agent.risk import pre_trade_check, post_cycle_check, RiskDecision
from trading_agent.db import TradeDB
from trading_agent.notifier import (
    notify,
    format_trade_alert,
    format_cycle_summary,
)
from trading_agent.strategy import simple_strategy, WATCHLIST

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def run_cycle():
    config = load_config()
    client = AlpacaClient(config)
    db = TradeDB(config.db_path)

    try:
        # 1. Check market
        if not client.is_market_open():
            logger.info("Market is closed. Skipping cycle.")
            return

        # 2. Get account state
        account = client.get_account()
        equity = account["equity"]
        cash = account["cash"]
        positions = client.get_positions()

        logger.info(
            f"Account: equity=${equity:.2f} cash=${cash:.2f} "
            f"positions={len(positions)} daytrades={account['daytrade_count']}"
        )

        # 3. Log snapshot
        today_pnl = db.get_today_pnl()
        db.log_snapshot(
            equity=equity,
            cash=cash,
            num_positions=len(positions),
            daily_pnl=today_pnl,
        )

        # 4. Post-cycle risk check
        starting_equity = db.get_starting_equity() or equity
        consecutive_losses = db.get_consecutive_losses()
        risk_check = post_cycle_check(
            today_pnl=today_pnl,
            week_pnl=today_pnl,  # TODO: track weekly P&L properly
            equity=equity,
            starting_equity=starting_equity,
            consecutive_losses=consecutive_losses,
            config=config,
        )
        if not risk_check.allowed:
            msg = f"RISK KILL SWITCH: {risk_check.reason}"
            logger.warning(msg)
            db.log_risk_event("kill_switch", risk_check.reason, "halted_trading")
            notify(msg, config)
            return

        # 5. Get quotes and run strategy
        quotes = client.get_quotes(WATCHLIST)
        signal = simple_strategy(positions, quotes, equity)

        if signal is None:
            logger.info("No trade signal this cycle.")
            summary = format_cycle_summary(
                equity, cash, len(positions), today_pnl, positions, config.is_paper
            )
            notify(summary, config)
            return

        # 6. Pre-trade risk check
        pre_check = pre_trade_check(
            order_value=signal.notional,
            equity=equity,
            cash=cash,
            day_trade_count=account["daytrade_count"],
            config=config,
        )
        if not pre_check.allowed:
            msg = f"Trade blocked by risk check: {pre_check.reason}"
            logger.warning(msg)
            db.log_risk_event("trade_blocked", pre_check.reason, "order_rejected")
            notify(msg, config)
            return

        # 7. Execute trade
        logger.info(f"Executing: {signal.side} ${signal.notional} {signal.symbol}")
        order = client.submit_market_order(
            symbol=signal.symbol,
            notional=signal.notional,
            side=signal.side,
        )

        # 8. Log and notify
        db.log_trade(
            symbol=signal.symbol,
            side=signal.side,
            notional=str(signal.notional),
            order_id=order["id"],
            strategy="simple_stub",
            reasoning=signal.reason,
            status=order["status"],
        )

        alert = format_trade_alert(
            side=signal.side,
            symbol=signal.symbol,
            qty=None,
            notional=str(signal.notional),
            reason=signal.reason,
            equity=equity,
            num_positions=len(positions),
            is_paper=config.is_paper,
        )
        notify(alert, config)
        logger.info(f"Order {order['id']} submitted: {order['status']}")

    except Exception as e:
        logger.exception(f"Cycle failed: {e}")
        try:
            notify(f"TRADING BOT ERROR: {e}", config)
        except Exception:
            pass
        sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    run_cycle()
