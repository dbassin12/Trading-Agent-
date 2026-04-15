import json
import logging
from typing import Any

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


def _hermes_environment_tag(signal: dict[str, Any] | None) -> str:
    environment = str((signal or {}).get("environment", "")).strip().lower()
    if environment == "paper":
        return "[PAPER]"
    if environment == "live":
        return "[LIVE]"
    return "[UNKNOWN]"


def _clean_text(value: Any, *, fallback: str = "n/a") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text or fallback


def format_hermes_explanation_summary(
    explanation: dict[str, Any],
    *,
    signal: dict[str, Any] | None = None,
    health: dict[str, Any] | None = None,
) -> str:
    """Render a short Hermes/operator-facing summary from an explanation artifact.

    Pure formatting only: no I/O, no notifications, no artifact reads.
    """
    explanation = explanation or {}
    signal = signal or {}
    health = health or {}

    signal_id = _clean_text(explanation.get("signal_id"), fallback="unknown-signal")
    generated_at = _clean_text(explanation.get("generated_at"))
    streak = int(health.get("consecutive_failures", 0) or 0)

    if explanation.get("status") == "failed":
        lines = [
            f"[HERMES] Explanation failed for {signal_id}",
            f"Error: {_clean_text(explanation.get('error'))}",
            f"Context: generated_at={generated_at}",
        ]
        if streak > 0:
            lines.append(f"Health: explanation failure streak = {streak}")
        return "\n".join(lines)

    symbol = _clean_text(signal.get("symbol"), fallback="?").upper()
    action = _clean_text(signal.get("action"), fallback="?").upper()
    headline = _clean_text(explanation.get("headline"))

    lines = [
        f"[HERMES]{_hermes_environment_tag(signal)} {symbol} {action} — {headline}",
        f"Operator take: {_clean_text(explanation.get('operator_take'))}",
        f"Why now: {_clean_text(explanation.get('why_now'))}",
        f"Why this trade: {_clean_text(explanation.get('why_this_trade'))}",
        f"Sizing / why not bigger: {_clean_text(explanation.get('why_not_bigger'))}",
    ]
    if streak > 0:
        lines.append(f"Health: explanation failure streak = {streak}")

    main_risks = explanation.get("main_risks")
    if isinstance(main_risks, list) and main_risks:
        lines.append("Risks:")
        for risk in main_risks:
            lines.append(f"- {_clean_text(risk)}")

    lines.append(f"Context: {signal_id} | {generated_at}")
    return "\n".join(lines)
