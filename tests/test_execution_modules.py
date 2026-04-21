from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


def _signal_payload(**overrides):
    generated_at = overrides.pop("generated_at", datetime(2026, 4, 14, 13, 0, tzinfo=timezone.utc))
    expires_at = overrides.pop("expires_at", generated_at + timedelta(minutes=30))
    payload = {
        "signal_id": "signal-123",
        "generated_at": generated_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        "decision_window": "premarket",
        "environment": "paper",
        "symbol": "TSLA",
        "action": "buy",
        "thesis_type": "unknown",
        "confidence": 0.81,
        "position_sizing": {"size_multiplier": 0.5},
        "max_entry_price": None,
        "valuation_summary": "unavailable",
        "risk_summary": "test",
        "execution_status": "pending",
        "approved_for_execution": True,
        "reasoning_refs": ["data/signals/gpt_analysis.json"],
        "portfolio_context": {"cash_percent": 60.0},
        "duplicate_guard_hash": "guard-hash",
    }
    payload.update(overrides)
    return payload


def test_validate_execution_guardrails_blocks_missing_required_execution_guards():
    from trading_agent.execution.guards import validate_execution_guardrails

    payload = _signal_payload(duplicate_guard_hash=None)

    result = validate_execution_guardrails(
        payload,
        expected_mode="premarket",
        now=datetime(2026, 4, 14, 13, 15, tzinfo=timezone.utc),
        kill_switch_check=lambda: False,
    )

    assert result["ok"] is False
    assert result["status"] == "blocked"
    assert result["refusal_code"] == "missing_execution_guards"
    assert "duplicate_guard_hash" in result["reason"]


def test_signal_consumer_loads_latest_signal_artifact(tmp_path: Path):
    from trading_agent.execution.signal_consumer import load_signal_for_execution

    # Per-window routing: when expected_mode is passed without an explicit
    # signal_path, the consumer reads `latest_signal.<mode>.json` so a stale
    # sibling-window signal can't bleed in.
    signal_path = tmp_path / "data" / "signals" / "latest_signal.premarket.json"
    signal_path.parent.mkdir(parents=True, exist_ok=True)
    signal_path.write_text(json.dumps(_signal_payload(), indent=2))

    loaded = load_signal_for_execution(
        expected_mode="premarket",
        artifact_root=tmp_path,
        now=datetime(2026, 4, 14, 13, 15, tzinfo=timezone.utc),
        kill_switch_check=lambda: False,
    )

    assert loaded["ok"] is True
    assert loaded["signal"]["signal_id"] == "signal-123"
    assert loaded["signal_path"] == signal_path
    assert loaded["mode"] == "premarket"


def test_signal_consumer_returns_refusal_for_stale_signal(tmp_path: Path):
    from trading_agent.execution.signal_consumer import load_signal_for_execution

    signal_path = tmp_path / "data" / "signals" / "latest_signal.premarket.json"
    stale_generated_at = datetime(2026, 4, 13, 13, 0, tzinfo=timezone.utc)
    signal_path.parent.mkdir(parents=True, exist_ok=True)
    signal_path.write_text(json.dumps(_signal_payload(generated_at=stale_generated_at), indent=2))

    result = load_signal_for_execution(
        expected_mode="premarket",
        artifact_root=tmp_path,
        now=datetime(2026, 4, 14, 13, 15, tzinfo=timezone.utc),
        kill_switch_check=lambda: False,
    )

    assert result["ok"] is False
    assert result["refusal_code"] == "stale_date"
    assert result["signal_path"] == signal_path


def test_submit_signal_order_returns_buy_submission_request():
    from trading_agent.execution.broker_submit import submit_signal_order

    submitted = {}

    class FakeClient:
        def submit_market_order(self, **kwargs):
            submitted.update(kwargs)
            return {"id": "order-123", "status": "accepted", "qty": None, "notional": "50.0"}

    result = submit_signal_order(
        client=FakeClient(),
        signal=_signal_payload(action="buy"),
        equity=1000.0,
        positions=[],
    )

    assert submitted == {"symbol": "TSLA", "notional": 50.0, "side": "buy"}
    assert result["order"]["id"] == "order-123"
    assert result["order_description"] == "$50.00"


@pytest.mark.parametrize("held_qty,expected_qty", [(4.0, 2.0), (1.5, 0.75)])
def test_submit_signal_order_sell_uses_available_position_qty(held_qty: float, expected_qty: float):
    from trading_agent.execution.broker_submit import submit_signal_order

    submitted = {}

    class FakeClient:
        def submit_market_order(self, **kwargs):
            submitted.update(kwargs)
            return {"id": "order-456", "status": "accepted", "qty": str(kwargs["qty"]), "notional": None}

    result = submit_signal_order(
        client=FakeClient(),
        signal=_signal_payload(action="sell", symbol="MSFT"),
        equity=1000.0,
        positions=[{"symbol": "MSFT", "qty": held_qty}],
    )

    assert submitted == {"symbol": "MSFT", "qty": expected_qty, "side": "sell"}
    assert result["order_description"] == f"{expected_qty} shares"
