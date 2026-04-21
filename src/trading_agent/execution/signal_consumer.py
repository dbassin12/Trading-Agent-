from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from trading_agent.artifacts.artifact_io import (
    SIGNAL_PER_WINDOW_MODES,
    load_latest_artifact,
    signal_alias_path_for_mode,
)
from trading_agent.execution.guards import validate_execution_guardrails

_project_root = Path(__file__).resolve().parent.parent.parent.parent
_DEFAULT_SIGNAL_PATH = _project_root / "data" / "signals" / "latest_signal.json"



def resolve_signal_path(
    *,
    explicit_path: Path | None = None,
    expected_mode: str | None = None,
    artifact_root: Path | None = None,
) -> Path:
    if explicit_path is not None:
        return explicit_path
    root = artifact_root or _project_root
    if expected_mode in SIGNAL_PER_WINDOW_MODES:
        return signal_alias_path_for_mode(expected_mode, root_dir=root)
    return root / "data" / "signals" / "latest_signal.json"



def load_signal_payload(signal_path: Path | None = None, *, artifact_root: Path | None = None) -> dict[str, Any]:
    if signal_path is None:
        payload = load_latest_artifact("signal", root_dir=artifact_root)
    else:
        payload = json.loads(signal_path.read_text())
    if not isinstance(payload, dict):
        raise ValueError("Signal payload must be a JSON object")
    return payload



def _no_signal_for_window_result(signal_path: Path, *, expected_mode: str | None) -> dict[str, Any]:
    return {
        "ok": False,
        "status": "skipped",
        "reason": (
            f"No signal produced for the {expected_mode} window yet "
            f"(expected at {signal_path})"
        ),
        "refusal_code": "no_signal_for_window",
        "signal": {},
        "signal_id": None,
        "signal_path": signal_path,
        "mode": expected_mode,
    }



def load_signal_for_execution(
    signal_path: Path | None = None,
    *,
    expected_mode: str | None = None,
    now=None,
    artifact_root: Path | None = None,
    kill_switch_check=None,
) -> dict[str, Any]:
    resolved_signal_path = resolve_signal_path(
        explicit_path=signal_path,
        expected_mode=expected_mode,
        artifact_root=artifact_root,
    )

    # Per-window routing: when the executor asks for its own window and the
    # window-specific signal file doesn't exist, no debate has produced a
    # signal for that window yet. Return a clean skip instead of crashing
    # on FileNotFoundError or (worse) surfacing a sibling window's signal as
    # a mode_mismatch refusal. This is the 2026-04-20 fix.
    is_per_window_alias = (
        signal_path is None
        and expected_mode in SIGNAL_PER_WINDOW_MODES
    )
    if is_per_window_alias and not resolved_signal_path.exists():
        return _no_signal_for_window_result(resolved_signal_path, expected_mode=expected_mode)

    payload = load_signal_payload(resolved_signal_path, artifact_root=artifact_root)
    guard_kwargs = {"expected_mode": expected_mode, "now": now}
    if kill_switch_check is not None:
        guard_kwargs["kill_switch_check"] = kill_switch_check
    result = validate_execution_guardrails(payload, **guard_kwargs)
    result["signal_path"] = resolved_signal_path
    return result
