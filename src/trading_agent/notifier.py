import json
import logging
import requests

from trading_agent.config import Config

logger = logging.getLogger(__name__)


def send_discord(message: str, webhook_url: str) -> bool:
    if not webhook_url:
        return False
    try:
        resp = requests.post(
            webhook_url,
            json={"content": message},
            timeout=10,
        )
        resp.raise_for_status()
        return True
    except Exception as e:
        logger.warning(f"Discord notification failed: {e}")
        return False


def send_telegram(message: str, bot_token: str, chat_id: str) -> bool:
    if not bot_token or not chat_id:
        return False
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": message},
            timeout=10,
        )
        resp.raise_for_status()
        return True
    except Exception as e:
        logger.warning(f"Telegram notification failed: {e}")
        return False


def notify(message: str, config: Config):
    send_discord(message, config.discord_webhook_url)
    send_telegram(message, config.telegram_bot_token, config.telegram_chat_id)


def format_trade_alert(
    side: str,
    symbol: str,
    qty: str | None,
    notional: str | None,
    reason: str,
    equity: float,
    num_positions: int,
    is_paper: bool,
) -> str:
    env = "[PAPER]" if is_paper else "[LIVE]"
    amount = f"${notional}" if notional else f"{qty} shares"
    return (
        f"{env} {side.upper()} {amount} {symbol}\n"
        f"Reason: {reason}\n"
        f"Portfolio: ${equity:.2f} equity | {num_positions} positions"
    )


def format_cycle_summary(
    equity: float,
    cash: float,
    num_positions: int,
    daily_pnl: float,
    positions: list[dict],
    is_paper: bool,
) -> str:
    env = "[PAPER]" if is_paper else "[LIVE]"
    lines = [
        f"{env} Cycle Summary",
        f"Equity: ${equity:.2f} | Cash: ${cash:.2f}",
        f"Daily P&L: ${daily_pnl:+.2f}",
        f"Positions: {num_positions}",
    ]
    for p in positions[:5]:
        lines.append(
            f"  {p['symbol']}: {p['qty']} @ ${p['avg_entry_price']:.2f} "
            f"(P&L: ${p['unrealized_pl']:+.2f})"
        )
    return "\n".join(lines)
