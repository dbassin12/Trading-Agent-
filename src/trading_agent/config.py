import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from trading_agent.policy_constants import (
    MAX_CONSECUTIVE_LOSSES,
    MAX_DAILY_LOSS_PCT,
    MAX_POSITION_PCT,
    MAX_TOTAL_DRAWDOWN_PCT,
    MAX_WEEKLY_LOSS_PCT,
)

# Load .env from project root
_project_root = Path(__file__).resolve().parent.parent.parent
load_dotenv(_project_root / ".env")


def _require(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise RuntimeError(f"Missing required environment variable: {key}. See .env.example.")
    return val


def _optional(key: str, default: str = "") -> str:
    return os.getenv(key, default)


def _float(key: str, default: float) -> float:
    return float(os.getenv(key, str(default)))


@dataclass(frozen=True)
class Config:
    # Alpaca
    alpaca_api_key: str
    alpaca_secret_key: str
    alpaca_base_url: str

    # Notifications
    discord_webhook_url: str
    telegram_bot_token: str
    telegram_chat_id: str

    # Risk parameters
    max_position_pct: float
    max_daily_loss_pct: float
    max_weekly_loss_pct: float
    max_total_drawdown_pct: float
    max_consecutive_losses: int

    # Database
    db_path: Path

    @property
    def is_paper(self) -> bool:
        return "paper" in self.alpaca_base_url


def load_config() -> Config:
    db_path_str = _optional("DB_PATH", "data/trades.db")
    db_path = Path(db_path_str)
    if not db_path.is_absolute():
        db_path = _project_root / db_path

    return Config(
        alpaca_api_key=_require("ALPACA_API_KEY"),
        alpaca_secret_key=_require("ALPACA_SECRET_KEY"),
        alpaca_base_url=_optional("ALPACA_BASE_URL", "https://paper-api.alpaca.markets"),
        discord_webhook_url=_optional("DISCORD_WEBHOOK_URL"),
        telegram_bot_token=_optional("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=_optional("TELEGRAM_CHAT_ID"),
        max_position_pct=_float("MAX_POSITION_PCT", MAX_POSITION_PCT),
        max_daily_loss_pct=_float("MAX_DAILY_LOSS_PCT", MAX_DAILY_LOSS_PCT),
        max_weekly_loss_pct=_float("MAX_WEEKLY_LOSS_PCT", MAX_WEEKLY_LOSS_PCT),
        max_total_drawdown_pct=_float("MAX_TOTAL_DRAWDOWN_PCT", MAX_TOTAL_DRAWDOWN_PCT),
        max_consecutive_losses=int(_float("MAX_CONSECUTIVE_LOSSES", MAX_CONSECUTIVE_LOSSES)),
        db_path=db_path,
    )
