import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trading_agent.config import Config


@pytest.fixture
def config(tmp_path: Path) -> Config:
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
        db_path=tmp_path / "trades.db",
    )


def _write_signal(
    path: Path,
    *,
    decision_window: str = "premarket",
    action: str = "buy",
    symbol: str = "TSLA",
    size_multiplier: float = 0.5,
    approved_for_execution: bool = True,
    execution_status: str = "pending",
    generated_at: datetime | None = None,
    expires_at: datetime | None = None,
    trade_expression: dict | None = None,
) -> dict:
    resolved_generated_at = generated_at or datetime.now(timezone.utc)
    resolved_expires_at = expires_at or (resolved_generated_at + timedelta(minutes=50))
    payload = {
        "signal_id": f"{decision_window}-signal-123",
        "generated_at": resolved_generated_at.isoformat(),
        "expires_at": resolved_expires_at.isoformat(),
        "decision_window": decision_window,
        "environment": "paper",
        "symbol": symbol,
        "action": action,
        "thesis_type": "unknown",
        "confidence": 0.79,
        "position_sizing": {"size_multiplier": size_multiplier},
        "max_entry_price": None,
        "valuation_summary": "unavailable",
        "risk_summary": "paper-only test artifact",
        "execution_status": execution_status,
        "approved_for_execution": approved_for_execution,
        "reasoning_refs": ["data/signals/gpt_analysis.json"],
        "portfolio_context": {"cash_percent": 60.0},
        "duplicate_guard_hash": f"guard-{decision_window}-{symbol}-{action}",
        "trade_expression": trade_expression,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2))
    return payload


class FakeDB:
    def __init__(self, _path):
        self.logged: dict[str, object] = {}

    def get_today_pnl(self):
        return 0.0

    def log_snapshot(self, **kwargs):
        self.logged["snapshot"] = kwargs

    def get_starting_equity(self):
        return 1000.0

    def get_consecutive_losses(self):
        return 0

    def log_trade(self, **kwargs):
        self.logged["trade"] = kwargs

    def log_risk_event(self, *args, **kwargs):
        self.logged["risk_event"] = {"args": args, "kwargs": kwargs}

    def close(self):
        self.logged["closed"] = True


class FakeScorekeeper:
    def __init__(self):
        self.refusals = []

    def mark_refused(self, signal_id, refusal_code):
        self.refusals.append((signal_id, refusal_code))

    def close(self):
        pass


def test_execute_consensus_trade_refuses_expired_signal_and_writes_execution_artifact(monkeypatch, tmp_path: Path):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    decided_at = datetime(2026, 4, 14, 13, 0, tzinfo=timezone.utc)
    _write_signal(
        signal_path,
        decision_window="midday",
        generated_at=decided_at,
        expires_at=decided_at + timedelta(minutes=5),
    )

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="midday",
        now=decided_at + timedelta(minutes=6),
        artifact_root=tmp_path,
    )

    execution_result = json.loads((tmp_path / "data" / "execution" / "latest_execution_result.json").read_text())

    assert result["status"] == "skipped"
    assert result["refusal_code"] == "expired"
    assert execution_result["signal_id"] == "midday-signal-123"
    assert execution_result["order_submitted"] is False
    assert execution_result["block_reason"].startswith("Signal expired")


def test_execute_consensus_trade_refuses_non_approved_signal(monkeypatch, tmp_path: Path):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(signal_path, approved_for_execution=False)

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "blocked"
    assert result["refusal_code"] == "not_approved"


def test_execute_consensus_trade_refuses_already_consumed_signal(monkeypatch, tmp_path: Path):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(signal_path, execution_status="submitted")

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "skipped"
    assert result["refusal_code"] == "already_executed"


def test_execute_consensus_trade_buy_uses_canonical_signal_artifact(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(signal_path, decision_window="premarket")

    submitted = {}
    notifications = []

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0,
                "cash": 600.0,
                "buying_power": 1200.0,
                "portfolio_value": 1000.0,
                "daytrade_count": 0,
                "status": "ACTIVE",
            }

        def get_positions(self):
            return []

        def submit_market_order(self, *, symbol, notional, side):
            submitted.update({"symbol": symbol, "notional": notional, "side": side})
            return {
                "id": "order-123",
                "symbol": symbol,
                "side": side,
                "qty": None,
                "notional": str(notional),
                "status": "accepted",
                "type": "market",
            }

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: notifications.append(message))

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )
    updated_signal = json.loads(signal_path.read_text())
    execution_result = json.loads((tmp_path / "data" / "execution" / "latest_execution_result.json").read_text())

    assert result["status"] == "submitted"
    assert result["signal_id"] == "premarket-signal-123"
    assert result["mode"] == "premarket"
    assert result["policy"]["allowed"] is True
    assert result["policy"]["permission"] == "stock_buy"
    assert submitted == {"symbol": "TSLA", "side": "buy", "notional": 50.0}
    assert updated_signal["execution_status"] == "submitted"
    assert execution_result["order_submitted"] is True
    assert execution_result["broker_order_id"] == "order-123"
    assert execution_result["action"] == "buy"
    assert "TSLA" in notifications[0]


def test_execute_consensus_trade_blocks_naked_short_sell(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(
        signal_path,
        decision_window="preclose",
        action="sell",
        symbol="MSFT",
        size_multiplier=1.0,
    )

    notifications = []
    submit_calls = []

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0,
                "cash": 600.0,
                "buying_power": 1200.0,
                "portfolio_value": 1000.0,
                "daytrade_count": 0,
                "status": "ACTIVE",
            }

        def get_positions(self):
            return [{"symbol": "SPY", "qty": 2.0}]

        def submit_market_order(self, **kwargs):
            submit_calls.append(kwargs)
            raise AssertionError("naked short sell should be blocked before order submission")

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: notifications.append(message))

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="preclose",
        artifact_root=tmp_path,
    )

    assert result["status"] == "blocked"
    assert result["policy"]["allowed"] is False
    assert result["policy"]["permission"] == "naked_short_stock"
    assert result["reason"] == "no existing long shares are available to sell; naked short stock is disabled by policy"
    assert submit_calls == []
    assert notifications == [
        "Trade blocked by strategy policy: no existing long shares are available to sell; naked short stock is disabled by policy"
    ]


def test_execute_consensus_trade_sell_existing_long_uses_qty(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(
        signal_path,
        decision_window="eod",
        action="sell",
        symbol="MSFT",
        size_multiplier=0.5,
    )

    submitted = {}
    notifications = []

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0,
                "cash": 600.0,
                "buying_power": 1200.0,
                "portfolio_value": 1000.0,
                "daytrade_count": 0,
                "status": "ACTIVE",
            }

        def get_positions(self):
            return [{"symbol": "MSFT", "qty": 4.0}]

        def submit_market_order(self, *, symbol, qty, side):
            submitted.update({"symbol": symbol, "qty": qty, "side": side})
            return {
                "id": "order-456",
                "symbol": symbol,
                "side": side,
                "qty": str(qty),
                "notional": None,
                "status": "accepted",
                "type": "market",
            }

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: notifications.append(message))

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="eod",
        artifact_root=tmp_path,
    )

    assert result["status"] == "submitted"
    assert result["policy"]["allowed"] is True
    assert result["policy"]["permission"] == "stock_sell"
    assert submitted == {"symbol": "MSFT", "side": "sell", "qty": 2.0}
    assert result["qty"] == 2.0
    assert "2.0 shares" in notifications[0]


def test_execute_consensus_trade_option_long_call_submits_paper_limit_order(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(
        signal_path,
        symbol="NVDA",
        trade_expression={
            "asset_class": "option",
            "structure": "long_call",
            "defined_risk": True,
            "execution_supported": True,
            "target_dte_days": [14, 35],
            "target_delta_range": [0.45, 0.65],
        },
    )

    submitted = {}
    notifications = []
    expiration_date = (datetime.now(timezone.utc) + timedelta(days=21)).date().isoformat()
    monkeypatch.setattr(module, "is_swing_experiment_mode", lambda: True)

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0,
                "cash": 600.0,
                "buying_power": 1200.0,
                "portfolio_value": 1000.0,
                "daytrade_count": 0,
                "status": "ACTIVE",
            }

        def get_positions(self):
            return []

        def get_live_option_chain(self, symbol):
            assert symbol == "NVDA"
            return {
                "status": "ok",
                "source": "alpaca_option_chain",
                "contracts": [
                    {
                        "symbol": "NVDA260515C00125000",
                        "expiration_date": expiration_date,
                        "strike_price": 125.0,
                        "delta": 0.55,
                        "bid_price": 0.23,
                        "ask_price": 0.25,
                        "mark_price": 0.24,
                        "open_interest": 1200,
                        "contract_type": "call",
                        "tradable": True,
                        "source": "alpaca_option_chain",
                    }
                ],
            }

        def submit_long_call_order(self, plan):
            submitted["plan"] = plan
            return {
                "id": "option-order-123",
                "symbol": plan["candidate"]["symbol"],
                "side": "buy",
                "qty": str(plan["contract_count"]),
                "status": "accepted",
                "type": "limit",
                "limit_price": str(plan["candidate"]["limit_price"]),
                "time_in_force": "day",
                "position_intent": "buy_to_open",
            }

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: notifications.append(message))

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "submitted"
    assert result["side"] == "buy_to_open"
    assert result["policy"]["permission"] == "defined_risk_option_buy"
    assert result["options"]["plan"]["candidate"]["symbol"] == "NVDA260515C00125000"
    assert result["options"]["plan"]["estimated_total_debit"] == 50.0
    assert submitted["plan"]["contract_count"] == 2
    assert "BUY_TO_OPEN 2 contract(s) NVDA260515C00125000" in notifications[0]



def test_execute_consensus_trade_option_spread_stays_blocked(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(
        signal_path,
        symbol="NVDA",
        approved_for_execution=True,
        trade_expression={
            "asset_class": "option",
            "structure": "call_debit_spread",
            "defined_risk": True,
            "execution_supported": False,
            "execution_blocker": "paper options execution currently supports only single-leg long calls; multi-leg call debit spreads remain blocked",
        },
    )

    notifications = []
    monkeypatch.setattr(module, "is_swing_experiment_mode", lambda: True)

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0,
                "cash": 600.0,
                "buying_power": 1200.0,
                "portfolio_value": 1000.0,
                "daytrade_count": 0,
                "status": "ACTIVE",
            }

        def get_positions(self):
            return []

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: notifications.append(message))

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "blocked"
    assert result["refusal_code"] == "policy_blocked"
    assert "only single-leg long calls" in result["reason"]
    assert notifications == [
        "Trade blocked by strategy policy: unsupported option structure for execution: call_debit_spread; policy currently permits only single-leg long calls"
    ]



def test_execute_consensus_trade_option_missing_live_quotes_blocks_cleanly(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(
        signal_path,
        symbol="NVDA",
        trade_expression={
            "asset_class": "option",
            "structure": "long_call",
            "defined_risk": True,
            "execution_supported": True,
            "target_dte_days": [14, 35],
            "target_delta_range": [0.45, 0.65],
        },
    )

    notifications = []
    expiration_date = (datetime.now(timezone.utc) + timedelta(days=21)).date().isoformat()
    monkeypatch.setattr(module, "is_swing_experiment_mode", lambda: True)

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0,
                "cash": 600.0,
                "buying_power": 1200.0,
                "portfolio_value": 1000.0,
                "daytrade_count": 0,
                "status": "ACTIVE",
            }

        def get_positions(self):
            return []

        def get_live_option_chain(self, _symbol):
            return {
                "status": "ok",
                "source": "alpaca_option_chain",
                "contracts": [
                    {
                        "symbol": "NVDA260515C00125000",
                        "expiration_date": expiration_date,
                        "strike_price": 125.0,
                        "delta": 0.55,
                        "bid_price": None,
                        "ask_price": 2.5,
                        "open_interest": 1200,
                        "contract_type": "call",
                        "tradable": True,
                    }
                ],
            }

        def submit_long_call_order(self, _plan):
            raise AssertionError("order submission should be blocked when live option quotes are incomplete")

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: notifications.append(message))

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "blocked"
    assert result["refusal_code"] == "options_execution_blocked"
    assert "live bid/ask quotes" in result["reason"]
    assert notifications == [f"Options trade blocked: {result['reason']}"]



def test_execute_consensus_trade_hold_skips_order(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(
        signal_path,
        action="hold",
        size_multiplier=0.0,
        approved_for_execution=False,
    )

    class FakeClient:
        def __init__(self, _config):
            raise AssertionError("Client should not be constructed for non-trade signal")

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "skipped"
    assert result["reason"] == "Signal action is not executable"


def test_trail_pct_for_signal_returns_wide_for_bonds_or_gold_bucket():
    from trading_agent import execute_consensus as module
    from trading_agent.policy_constants import (
        TRAILING_STOP_PCT_DEFAULT,
        TRAILING_STOP_PCT_TIGHT,
        TRAILING_STOP_PCT_WIDE,
    )

    assert module._trail_pct_for_signal({"symbol": "TLT", "deployment_bucket": "bonds", "confidence": 0.9}) == TRAILING_STOP_PCT_WIDE
    assert module._trail_pct_for_signal({"symbol": "GLD", "deployment_bucket": "gold", "confidence": 0.5}) == TRAILING_STOP_PCT_WIDE
    assert module._trail_pct_for_signal({"symbol": "NVDA", "confidence": 0.8}) == TRAILING_STOP_PCT_TIGHT
    assert module._trail_pct_for_signal({"symbol": "AAPL", "confidence": 0.5}) == TRAILING_STOP_PCT_DEFAULT


def test_execute_consensus_trade_buy_attaches_trailing_stop_when_qty_known(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module
    from trading_agent.policy_constants import TRAILING_STOP_PCT_TIGHT

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(signal_path, decision_window="premarket")

    trailing_calls: list[dict] = []

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0,
                "cash": 600.0,
                "buying_power": 1200.0,
                "portfolio_value": 1000.0,
                "daytrade_count": 0,
                "status": "ACTIVE",
            }

        def get_positions(self):
            return []

        def submit_market_order(self, *, symbol, notional, side):
            return {
                "id": "order-7",
                "symbol": symbol,
                "side": side,
                "qty": "3.5",
                "notional": str(notional),
                "status": "filled",
                "type": "market",
            }

        def submit_trailing_stop(self, *, symbol, qty, trail_percent):
            trailing_calls.append({"symbol": symbol, "qty": qty, "trail_percent": trail_percent})
            return {"id": "trail-7", "symbol": symbol, "side": "sell", "qty": str(qty), "trail_percent": str(trail_percent), "status": "accepted"}

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: None)

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "submitted"
    assert result["trailing_stop"]["attached"] is True
    assert result["trailing_stop"]["trail_pct"] == TRAILING_STOP_PCT_TIGHT
    assert trailing_calls == [{"symbol": "TSLA", "qty": 3.5, "trail_percent": TRAILING_STOP_PCT_TIGHT}]


def test_execute_consensus_trade_buy_defers_trailing_stop_when_qty_unknown(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(signal_path, decision_window="premarket")

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0, "cash": 600.0, "buying_power": 1200.0,
                "portfolio_value": 1000.0, "daytrade_count": 0, "status": "ACTIVE",
            }

        def get_positions(self):
            return []

        def submit_market_order(self, *, symbol, notional, side):
            return {
                "id": "order-8", "symbol": symbol, "side": side,
                "qty": None, "notional": str(notional), "status": "accepted", "type": "market",
            }

        def submit_trailing_stop(self, **_kwargs):
            raise AssertionError("trailing stop should be deferred when filled qty is unknown")

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: None)

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "submitted"
    assert result["trailing_stop"]["attached"] is False
    assert result["trailing_stop"]["deferred_reason"] == "no_filled_qty_yet"


def test_execute_consensus_trade_sell_does_not_attempt_trailing_stop(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(
        signal_path,
        decision_window="eod",
        action="sell",
        symbol="MSFT",
        size_multiplier=0.5,
    )

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0, "cash": 600.0, "buying_power": 1200.0,
                "portfolio_value": 1000.0, "daytrade_count": 0, "status": "ACTIVE",
            }

        def get_positions(self):
            return [{"symbol": "MSFT", "qty": 4.0}]

        def submit_market_order(self, *, symbol, qty, side):
            return {
                "id": "order-9", "symbol": symbol, "side": side,
                "qty": str(qty), "notional": None, "status": "accepted", "type": "market",
            }

        def submit_trailing_stop(self, **_kwargs):
            raise AssertionError("trailing stop must not be attached on a sell")

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: None)

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="eod",
        artifact_root=tmp_path,
    )

    assert result["status"] == "submitted"
    assert "trailing_stop" not in result


def test_execute_consensus_trade_buy_uses_qty_when_quote_available(monkeypatch, tmp_path: Path, config: Config):
    """When a live quote is available, the buy submits as a whole-share qty
    order rather than a notional order. This produces non-fractional positions
    that can carry GTC trailing-stop orders (which Alpaca rejects on
    fractional shares).
    """
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(signal_path, decision_window="premarket", symbol="JPM", size_multiplier=0.5)

    submitted_kwargs: dict = {}

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 100000.0, "cash": 60000.0, "buying_power": 120000.0,
                "portfolio_value": 100000.0, "daytrade_count": 0, "status": "ACTIVE",
            }

        def get_positions(self):
            return []

        def get_quote(self, symbol):
            return {"symbol": symbol, "ask_price": 300.0, "bid_price": 299.5}

        def submit_market_order(self, **kwargs):
            submitted_kwargs.update(kwargs)
            return {
                "id": "order-q1",
                "symbol": kwargs["symbol"],
                "side": kwargs["side"],
                "qty": str(kwargs.get("qty")) if kwargs.get("qty") is not None else None,
                "notional": str(kwargs.get("notional")) if kwargs.get("notional") is not None else None,
                "status": "filled", "type": "market",
            }

        def submit_trailing_stop(self, **kwargs):
            return {"id": "trail-q1", "symbol": kwargs["symbol"], "side": "sell", "qty": str(kwargs["qty"]), "trail_percent": str(kwargs["trail_percent"]), "status": "accepted"}

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: None)

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    # Notional = 100000 * 0.10 * 0.5 = 5000; ask = 300; whole shares = 16
    assert submitted_kwargs.get("qty") == 16
    assert "notional" not in submitted_kwargs
    assert result["status"] == "submitted"
    assert result["trailing_stop"]["attached"] is True


def test_execute_consensus_trade_buy_falls_back_to_notional_when_quote_fails(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(signal_path, decision_window="premarket", size_multiplier=0.5)

    submitted_kwargs: dict = {}

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0, "cash": 600.0, "buying_power": 1200.0,
                "portfolio_value": 1000.0, "daytrade_count": 0, "status": "ACTIVE",
            }

        def get_positions(self):
            return []

        def get_quote(self, symbol):
            raise RuntimeError("alpaca data API down")

        def submit_market_order(self, **kwargs):
            submitted_kwargs.update(kwargs)
            return {
                "id": "order-q2",
                "symbol": kwargs["symbol"],
                "side": kwargs["side"],
                "qty": None,
                "notional": str(kwargs.get("notional")),
                "status": "accepted", "type": "market",
            }

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: None)

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert "notional" in submitted_kwargs
    assert submitted_kwargs.get("qty") is None
    assert result["status"] == "submitted"


def test_execute_consensus_trade_buy_continues_when_trailing_stop_attach_fails(monkeypatch, tmp_path: Path, config: Config):
    from trading_agent import execute_consensus as module

    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(signal_path, decision_window="premarket")

    class FakeClient:
        def __init__(self, _config):
            pass

        def is_market_open(self):
            return True

        def get_account(self):
            return {
                "equity": 1000.0, "cash": 600.0, "buying_power": 1200.0,
                "portfolio_value": 1000.0, "daytrade_count": 0, "status": "ACTIVE",
            }

        def get_positions(self):
            return []

        def submit_market_order(self, *, symbol, notional, side):
            return {
                "id": "order-10", "symbol": symbol, "side": side,
                "qty": "2.0", "notional": str(notional), "status": "filled", "type": "market",
            }

        def submit_trailing_stop(self, **_kwargs):
            raise RuntimeError("alpaca rejected trailing stop")

    monkeypatch.setattr(module, "load_config", lambda: config)
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "TradeDB", FakeDB)
    monkeypatch.setattr(module, "notify", lambda message, _config: None)

    result = module.execute_consensus_trade(
        signal_path,
        expected_mode="premarket",
        artifact_root=tmp_path,
    )

    assert result["status"] == "submitted"
    assert result["trailing_stop"]["attached"] is False
    assert "alpaca rejected trailing stop" in result["trailing_stop"]["error"]


def test_execute_consensus_cli_serializes_refusal_results_without_crashing(tmp_path: Path):
    signal_path = tmp_path / "data" / "signals" / "latest_signal.json"
    _write_signal(
        signal_path,
        action="hold",
        size_multiplier=0.0,
        approved_for_execution=False,
    )

    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "trading_agent.execute_consensus",
            "--mode",
            "premarket",
            str(signal_path),
        ],
        cwd="/Users/davidsopenclaw/projects/Trading-Agent-",
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    payload = json.loads(completed.stdout)
    assert payload["status"] == "skipped"
    assert payload["refusal_code"] == "hold_signal"
    assert payload["signal_path"] == str(signal_path)


def test_stage_8_executes_canonical_latest_signal_script_not_main_stub():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()
    execute_script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_execute_latest.sh").read_text()

    assert 'python -m trading_agent.execute_consensus --mode "$DEBATE_MODE" "$SIGNALS_DIR/latest_signal.json"' in script
    assert "RUN_EXECUTION=\"${RUN_EXECUTION:-0}\"" in script
    # Execute-only path no longer passes an explicit signal path — the consumer
    # auto-resolves to the per-window file (latest_signal.<mode>.json) so a
    # signal written for one window can't be consumed by another.
    assert 'python -m trading_agent.execute_consensus --mode "$EXECUTION_MODE"' in execute_script
    assert '"$SIGNALS_DIR/latest_signal.json"' not in execute_script
    assert "python -m trading_agent.main" not in script
