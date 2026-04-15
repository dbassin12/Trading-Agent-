from __future__ import annotations

from datetime import datetime
from typing import Any

SIGNAL_REQUIRED_FIELDS = {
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

_EXECUTED_STATUSES = {"submitted", "executed", "consumed"}
_REQUIRED_EXECUTION_GUARDS = ("duplicate_guard_hash", "position_sizing")


def parse_artifact_timestamp(value: str, field_name: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except Exception as exc:  # pragma: no cover - tiny helper
        raise ValueError(f"Signal field {field_name} is not a valid ISO timestamp: {value}") from exc


def is_signal_expired(signal: dict[str, Any], *, now: datetime | None = None) -> bool:
    expires_at = parse_artifact_timestamp(signal["expires_at"], "expires_at")
    current_time = now.astimezone(expires_at.tzinfo) if now is not None else datetime.now(expires_at.tzinfo)
    return current_time > expires_at


def is_signal_approved_for_execution(signal: dict[str, Any]) -> bool:
    return bool(signal.get("approved_for_execution"))


def has_signal_already_been_executed(signal: dict[str, Any]) -> bool:
    return str(signal.get("execution_status", "")).lower() in _EXECUTED_STATUSES


def missing_required_execution_guards(signal: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    for field in _REQUIRED_EXECUTION_GUARDS:
        value = signal.get(field)
        if value in (None, "", [], {}):
            missing.append(field)
    return missing
