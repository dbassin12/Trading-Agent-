from __future__ import annotations

from datetime import datetime
from typing import Any

from trading_agent.artifacts.signal_schema import (
    has_signal_already_been_executed,
    is_signal_approved_for_execution,
    is_signal_expired,
    missing_required_execution_guards,
)
from trading_agent.consensus import check_kill_switch, normalize_signal_mode

_EXECUTABLE_ACTIONS = ("buy", "sell", "covered_call")


def _guard_result(
    *,
    ok: bool,
    status: str,
    reason: str,
    payload: dict[str, Any],
    refusal_code: str | None = None,
    extras: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = {
        "ok": ok,
        "status": status,
        "reason": reason,
        "signal": payload,
        "signal_id": payload.get("signal_id"),
    }
    if refusal_code is not None:
        result["refusal_code"] = refusal_code
    if extras:
        result.update(extras)
    return result



def _parse_iso8601(value: str | None, field_name: str) -> datetime:
    if not value:
        raise ValueError(f"Consensus payload missing required field: {field_name}")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Consensus field {field_name} is not a valid ISO timestamp: {value}") from exc



def validate_execution_guardrails(
    payload: dict[str, Any],
    *,
    expected_mode: str | None = None,
    now: datetime | None = None,
    kill_switch_check=check_kill_switch,
) -> dict[str, Any]:
    action = payload.get("action")
    if action not in _EXECUTABLE_ACTIONS:
        return _guard_result(
            ok=False,
            status="skipped",
            reason="Signal action is not executable",
            refusal_code="hold_signal",
            payload=payload,
        )

    if kill_switch_check():
        return _guard_result(
            ok=False,
            status="skipped",
            reason="Kill switch active at execution time — refusing to place order",
            refusal_code="kill_switch",
            payload=payload,
        )

    if not payload.get("decision_window"):
        raise ValueError("Signal payload missing required field: decision_window")
    signal_mode = normalize_signal_mode(payload.get("decision_window"))
    expected_mode_normalized = normalize_signal_mode(expected_mode) if expected_mode is not None else None
    if expected_mode_normalized is not None and signal_mode != expected_mode_normalized:
        return _guard_result(
            ok=False,
            status="skipped",
            reason=f"Signal mode mismatch: signal is {signal_mode}, execution window is {expected_mode_normalized}",
            refusal_code="mode_mismatch",
            payload=payload,
        )

    generated_at = _parse_iso8601(payload.get("generated_at"), "generated_at")
    expires_at = _parse_iso8601(payload.get("expires_at"), "expires_at")
    if expires_at < generated_at:
        raise ValueError("Signal payload is invalid: expires_at is earlier than generated_at")

    current_time = now.astimezone(generated_at.tzinfo) if now is not None else datetime.now(generated_at.tzinfo)
    if generated_at.date() != current_time.date():
        return _guard_result(
            ok=False,
            status="skipped",
            reason=(
                f"Signal is from {generated_at.date().isoformat()}, "
                f"execution is on {current_time.date().isoformat()}"
            ),
            refusal_code="stale_date",
            payload=payload,
        )
    if is_signal_expired(payload, now=current_time):
        return _guard_result(
            ok=False,
            status="skipped",
            reason=f"Signal expired at {expires_at.isoformat()}",
            refusal_code="expired",
            payload=payload,
        )

    if not is_signal_approved_for_execution(payload):
        return _guard_result(
            ok=False,
            status="blocked",
            reason="Signal is not approved for execution",
            refusal_code="not_approved",
            payload=payload,
        )

    if has_signal_already_been_executed(payload):
        return _guard_result(
            ok=False,
            status="skipped",
            reason=f"Signal already consumed with status {payload.get('execution_status')}",
            refusal_code="already_executed",
            payload=payload,
        )

    missing_guards = missing_required_execution_guards(payload)
    if missing_guards:
        return _guard_result(
            ok=False,
            status="blocked",
            reason=f"Signal missing required execution guards: {', '.join(missing_guards)}",
            refusal_code="missing_execution_guards",
            payload=payload,
        )

    return _guard_result(
        ok=True,
        status="ready",
        reason="Signal artifact is valid for execution",
        payload=payload,
        extras={"mode": signal_mode},
    )



def ensure_market_open(client: Any, payload: dict[str, Any]) -> dict[str, Any] | None:
    if client.is_market_open():
        return None
    return _guard_result(
        ok=False,
        status="skipped",
        reason="Signal trade skipped: market is closed",
        refusal_code="market_closed",
        payload=payload,
    )



def ensure_cycle_risk_allowed(cycle_risk: Any, payload: dict[str, Any]) -> dict[str, Any] | None:
    if cycle_risk.allowed:
        return None
    return _guard_result(
        ok=False,
        status="blocked",
        reason=cycle_risk.reason,
        refusal_code="risk_kill_switch",
        payload=payload,
    )



def ensure_policy_allows_action(policy_decision: Any, payload: dict[str, Any]) -> dict[str, Any] | None:
    if policy_decision.allowed:
        return None
    return _guard_result(
        ok=False,
        status="blocked",
        reason=policy_decision.reason,
        refusal_code="policy_blocked",
        payload=payload,
        extras={"policy": policy_decision.to_dict()},
    )



def ensure_buy_risk_allowed(pre_check: Any, payload: dict[str, Any], policy_decision: Any) -> dict[str, Any] | None:
    if pre_check.allowed:
        return None
    return _guard_result(
        ok=False,
        status="blocked",
        reason=pre_check.reason,
        refusal_code="risk_blocked",
        payload=payload,
        extras={"policy": policy_decision.to_dict()},
    )
