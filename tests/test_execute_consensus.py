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
    assert '"$SIGNALS_DIR/latest_signal.json"' in execute_script
    assert "python -m trading_agent.main" not in script
