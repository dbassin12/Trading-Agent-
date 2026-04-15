import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trading_agent.artifacts.artifact_io import (
    archive_artifact,
    load_latest_artifact,
    validate_required_fields_exist,
    write_latest_artifact,
)
from trading_agent.artifacts.signal_schema import (
    has_signal_already_been_executed,
    is_signal_approved_for_execution,
    is_signal_expired,
    missing_required_execution_guards,
)


REQUIRED_SIGNAL_FIELDS = {
    "signal_id",
    "generated_at",
    "expires_at",
    "decision_window",
    "environment",
    "symbol",
    "action",
    "thesis_type",
    "confidence",
    "position_sizing",
    "max_entry_price",
    "valuation_summary",
    "risk_summary",
    "execution_status",
    "approved_for_execution",
    "reasoning_refs",
    "portfolio_context",
    "duplicate_guard_hash",
}


def _signal(*, signal_id: str = "sig-123", expires_at: datetime | None = None, approved: bool = True, status: str = "pending") -> dict:
    now = datetime(2026, 4, 14, 13, 0, tzinfo=timezone.utc)
    return {
        "signal_id": signal_id,
        "generated_at": now.isoformat(),
        "expires_at": (expires_at or (now + timedelta(minutes=15))).isoformat(),
        "decision_window": "midday",
        "environment": "paper",
        "symbol": "TSLA",
        "action": "buy",
        "thesis_type": "unknown",
        "confidence": 0.71,
        "position_sizing": {"size_multiplier": 0.5},
        "max_entry_price": None,
        "valuation_summary": "unavailable",
        "risk_summary": "paper-only test artifact",
        "execution_status": status,
        "approved_for_execution": approved,
        "reasoning_refs": ["data/signals/gpt_analysis.json"],
        "portfolio_context": {"cash_percent": 40.0},
        "duplicate_guard_hash": "dup-hash-123",
    }


def test_write_latest_artifact_writes_latest_and_archive(tmp_path: Path):
    payload = _signal()

    latest_path = write_latest_artifact("signal", payload, root_dir=tmp_path)
    archived_path = archive_artifact("signal", payload, root_dir=tmp_path)
    loaded = load_latest_artifact("signal", root_dir=tmp_path)

    assert latest_path == tmp_path / "data" / "signals" / "latest_signal.json"
    assert latest_path.exists()
    assert archived_path.exists()
    assert loaded == payload
    assert json.loads(latest_path.read_text()) == payload


def test_validate_required_fields_exist_rejects_missing_fields():
    payload = _signal()
    payload.pop("duplicate_guard_hash")

    with pytest.raises(ValueError, match="duplicate_guard_hash"):
        validate_required_fields_exist(payload, REQUIRED_SIGNAL_FIELDS)


def test_signal_guard_helpers_cover_expired_approval_execution_and_missing_guards():
    now = datetime(2026, 4, 14, 13, 0, tzinfo=timezone.utc)
    expired = _signal(expires_at=now - timedelta(minutes=1))
    not_approved = _signal(approved=False)
    executed = _signal(status="submitted")
    missing_guards = _signal()
    missing_guards["duplicate_guard_hash"] = ""
    missing_guards["position_sizing"] = {}

    assert is_signal_expired(expired, now=now) is True
    assert is_signal_approved_for_execution(not_approved) is False
    assert has_signal_already_been_executed(executed) is True
    assert missing_required_execution_guards(missing_guards) == ["duplicate_guard_hash", "position_sizing"]
