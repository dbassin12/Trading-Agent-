from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from trading_agent.artifacts.artifact_io import write_artifact



def build_execution_result(
    signal: dict[str, Any],
    *,
    executable: bool,
    block_reason: str | None,
    order_submitted: bool,
    broker_order_id: str | None,
    notes: list[str] | None = None,
    position_snapshot_summary: str = "not_collected",
) -> dict[str, Any]:
    return {
        "execution_id": f"exec-{uuid4().hex[:12]}",
        "signal_id": signal.get("signal_id"),
        "attempted_at": datetime.now().astimezone().isoformat(),
        "environment": signal.get("environment", "paper"),
        "symbol": signal.get("symbol"),
        "action": signal.get("action"),
        "executable": executable,
        "block_reason": block_reason,
        "order_submitted": order_submitted,
        "broker_order_id": broker_order_id,
        "position_snapshot_summary": position_snapshot_summary,
        "notes": notes or [],
    }



def record_execution_result(result_payload: dict[str, Any], *, artifact_root: Path | None = None) -> None:
    write_artifact("execution_result", result_payload, root_dir=artifact_root)



def mark_signal_executed(signal_path: Path, payload: dict[str, Any], *, status: str) -> None:
    updated_payload = dict(payload)
    updated_payload["execution_status"] = status
    signal_path.write_text(json.dumps(updated_payload, indent=2))
