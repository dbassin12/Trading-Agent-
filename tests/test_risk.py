import pytest
from trading_agent.risk import (
    validate_position_size,
    validate_cash_reserve,
    validate_day_trade_count,
    check_daily_drawdown,
    check_weekly_drawdown,
    check_consecutive_losses,
    check_total_drawdown,
    pre_trade_check,
    post_cycle_check,
)
from trading_agent.config import Config
from pathlib import Path


@pytest.fixture
def config():
    return Config(
        alpaca_api_key="test",
        alpaca_secret_key="test",
        alpaca_base_url="https://paper-api.alpaca.markets",
        discord_webhook_url="",
        telegram_bot_token="",
        telegram_chat_id="",
        max_position_pct=0.10,
        max_daily_loss_pct=0.03,
        max_weekly_loss_pct=0.07,
        max_total_drawdown_pct=0.15,
        max_consecutive_losses=3,
        db_path=Path("/tmp/test_trades.db"),
    )


# --- Position Size ---

class TestPositionSize:
    def test_within_limit(self):
        result = validate_position_size(10.0, 100.0, 0.10)
        assert result.allowed

    def test_at_exact_limit(self):
        result = validate_position_size(10.0, 100.0, 0.10)
        assert result.allowed  # exactly at limit is OK

    def test_exceeds_limit(self):
        result = validate_position_size(11.0, 100.0, 0.10)
        assert not result.allowed
        assert "exceeds" in result.reason

    def test_zero_equity(self):
        result = validate_position_size(5.0, 0.0, 0.10)
        assert not result.allowed

    def test_negative_equity(self):
        result = validate_position_size(5.0, -100.0, 0.10)
        assert not result.allowed

    def test_tiny_order_large_account(self):
        result = validate_position_size(1.0, 10000.0, 0.10)
        assert result.allowed


# --- Cash Reserve ---

class TestCashReserve:
    def test_sufficient_reserve(self):
        result = validate_cash_reserve(10.0, 50.0, 100.0)
        assert result.allowed

    def test_insufficient_reserve(self):
        result = validate_cash_reserve(45.0, 50.0, 100.0)
        assert not result.allowed

    def test_zero_equity(self):
        result = validate_cash_reserve(5.0, 50.0, 0.0)
        assert not result.allowed


# --- Day Trade Count ---

class TestDayTradeCount:
    def test_zero_trades(self):
        result = validate_day_trade_count(0)
        assert result.allowed

    def test_two_trades(self):
        result = validate_day_trade_count(2)
        assert result.allowed

    def test_at_limit(self):
        result = validate_day_trade_count(3)
        assert not result.allowed
        assert "PDT" in result.reason

    def test_over_limit(self):
        result = validate_day_trade_count(5)
        assert not result.allowed


# --- Daily Drawdown ---

class TestDailyDrawdown:
    def test_profitable_day(self):
        result = check_daily_drawdown(5.0, 100.0, 0.03)
        assert result.allowed

    def test_small_loss(self):
        result = check_daily_drawdown(-2.0, 100.0, 0.03)
        assert result.allowed

    def test_at_limit(self):
        result = check_daily_drawdown(-3.0, 100.0, 0.03)
        assert not result.allowed
        assert "KILL SWITCH" in result.reason

    def test_beyond_limit(self):
        result = check_daily_drawdown(-5.0, 100.0, 0.03)
        assert not result.allowed

    def test_zero_pnl(self):
        result = check_daily_drawdown(0.0, 100.0, 0.03)
        assert result.allowed


# --- Weekly Drawdown ---

class TestWeeklyDrawdown:
    def test_within_limit(self):
        result = check_weekly_drawdown(-5.0, 100.0, 0.07)
        assert result.allowed

    def test_at_limit(self):
        result = check_weekly_drawdown(-7.0, 100.0, 0.07)
        assert not result.allowed

    def test_profitable_week(self):
        result = check_weekly_drawdown(10.0, 100.0, 0.07)
        assert result.allowed


# --- Consecutive Losses ---

class TestConsecutiveLosses:
    def test_no_losses(self):
        result = check_consecutive_losses(0, 3)
        assert result.allowed

    def test_two_losses(self):
        result = check_consecutive_losses(2, 3)
        assert result.allowed

    def test_at_limit(self):
        result = check_consecutive_losses(3, 3)
        assert not result.allowed
        assert "PAUSED" in result.reason

    def test_many_losses(self):
        result = check_consecutive_losses(10, 3)
        assert not result.allowed


# --- Total Drawdown ---

class TestTotalDrawdown:
    def test_no_drawdown(self):
        result = check_total_drawdown(110.0, 100.0, 0.15)
        assert result.allowed

    def test_small_drawdown(self):
        result = check_total_drawdown(90.0, 100.0, 0.15)
        assert result.allowed

    def test_at_limit(self):
        result = check_total_drawdown(85.0, 100.0, 0.15)
        assert not result.allowed
        assert "ABSOLUTE KILL SWITCH" in result.reason

    def test_beyond_limit(self):
        result = check_total_drawdown(50.0, 100.0, 0.15)
        assert not result.allowed

    def test_zero_starting(self):
        result = check_total_drawdown(100.0, 0.0, 0.15)
        assert not result.allowed


# --- Composite Checks ---

class TestPreTradeCheck:
    def test_all_pass(self, config):
        result = pre_trade_check(5.0, 100.0, 50.0, 0, config)
        assert result.allowed

    def test_position_too_large(self, config):
        result = pre_trade_check(15.0, 100.0, 50.0, 0, config)
        assert not result.allowed
        assert "exceeds" in result.reason

    def test_pdt_blocked(self, config):
        result = pre_trade_check(5.0, 100.0, 50.0, 3, config)
        assert not result.allowed
        assert "PDT" in result.reason


class TestPostCycleCheck:
    def test_all_pass(self, config):
        result = post_cycle_check(0.0, 0.0, 100.0, 100.0, 0, config)
        assert result.allowed

    def test_daily_drawdown_kills(self, config):
        result = post_cycle_check(-5.0, -5.0, 100.0, 100.0, 0, config)
        assert not result.allowed

    def test_consecutive_losses_pauses(self, config):
        result = post_cycle_check(0.0, 0.0, 100.0, 100.0, 3, config)
        assert not result.allowed

    def test_total_drawdown_kills(self, config):
        result = post_cycle_check(0.0, 0.0, 80.0, 100.0, 0, config)
        assert not result.allowed
