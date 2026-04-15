from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from trading_agent.artifacts.artifact_io import load_latest_artifact
from trading_agent.execution.guards import validate_execution_guardrails

_project_root = Path(__file__).resolve().parent.parent.parent.parent
_DEFAULT_SIGNAL_PATH = _project_root / "data" / "signals" / "latest_signal.json"



def resolve_signal_path(
    *,
    explicit_path: Path | None = None,
    artifact_root: Path | None = None,
) -> Path:
    if explicit_path is not None:
        return explicit_path
    root = artifact_root or _project_root
    return root / "data" / "signals" / "latest_signal.json"



def load_signal_payload(signal_path: Path | None = None, *, artifact_root: Path | None = None) -> dict[str, Any]:
    if signal_path is None:
        payload = load_latest_artifact("signal", root_dir=artifact_root)
    else:
        payload = json.loads(signal_path.read_text())
    if not isinstance(payload, dict):
        raise ValueError("Signal payload must be a JSON object")
    return payload



def load_signal_for_execution(
    signal_path: Path | None = None,
    *,
    expected_mode: str | None = None,
    now=None,
    artifact_root: Path | None = None,
    kill_switch_check=None,
) -> dict[str, Any]:
    resolved_signal_path = resolve_signal_path(explicit_path=signal_path, artifact_root=artifact_root)
    payload = load_signal_payload(resolved_signal_path, artifact_root=artifact_root)
    guard_kwargs = {"expected_mode": expected_mode, "now": now}
    if kill_switch_check is not None:
        guard_kwargs["kill_switch_check"] = kill_switch_check
    result = validate_execution_guardrails(payload, **guard_kwargs)
    result["signal_path"] = resolved_signal_path
    return result
