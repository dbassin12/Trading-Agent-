from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from trading_agent.artifacts.execution_result_schema import EXECUTION_RESULT_REQUIRED_FIELDS
from trading_agent.artifacts.explanation_schema import (
    EXPLANATION_INPUT_REQUIRED_FIELDS,
    EXPLANATION_REQUIRED_FIELDS,
)
from trading_agent.artifacts.portfolio_review_schema import PORTFOLIO_REVIEW_REQUIRED_FIELDS
from trading_agent.artifacts.signal_schema import SIGNAL_REQUIRED_FIELDS

_project_root = Path(__file__).resolve().parent.parent.parent.parent

# Execution windows that get a per-window `latest_signal.<mode>.json` alias.
# Scheduled executors read the alias for their own window exclusively, which
# prevents a signal generated in one window from being served to another.
# Regression fix for 2026-04-20 where a preclose NVDA-SELL signal was blocked
# at the eod executor as mode_mismatch because it had leaked through the
# shared latest_signal.json slot.
SIGNAL_PER_WINDOW_MODES: frozenset[str] = frozenset({"premarket", "midday", "preclose", "eod"})


def signal_alias_path_for_mode(mode: str, *, root_dir: Path | None = None) -> Path:
    root = root_dir or _project_root
    return root / "data" / "signals" / f"latest_signal.{mode}.json"


_ARTIFACT_PATHS = {
    "signal": (Path("data/signals/latest_signal.json"), Path("data/signals/archive"), SIGNAL_REQUIRED_FIELDS, "generated_at"),
    "portfolio_review": (
        Path("data/portfolio_review/latest_review.json"),
        Path("data/portfolio_review/archive"),
        PORTFOLIO_REVIEW_REQUIRED_FIELDS,
        "generated_at",
    ),
    "execution_result": (
        Path("data/execution/latest_execution_result.json"),
        Path("data/execution/archive"),
        EXECUTION_RESULT_REQUIRED_FIELDS,
        "attempted_at",
    ),
    "explanation_input": (
        Path("data/explanations/latest_explanation_input.json"),
        Path("data/explanations/archive/input"),
        EXPLANATION_INPUT_REQUIRED_FIELDS,
        "generated_at",
    ),
    "explanation": (
        Path("data/explanations/latest_explanation.json"),
        Path("data/explanations/archive/output"),
        EXPLANATION_REQUIRED_FIELDS,
        "generated_at",
    ),
}


def _resolve_root(root_dir: Path | None) -> Path:
    return root_dir or _project_root


def _artifact_config(kind: str) -> tuple[Path, Path, set[str], str]:
    try:
        return _ARTIFACT_PATHS[kind]
    except KeyError as exc:  # pragma: no cover - defensive
        raise ValueError(f"Unsupported artifact kind: {kind}") from exc


def validate_required_fields_exist(payload: dict[str, Any], required_fields: set[str]) -> None:
    missing = sorted(field for field in required_fields if field not in payload)
    if missing:
        raise ValueError(f"Artifact missing required fields: {', '.join(missing)}")


def _archive_name(payload: dict[str, Any], timestamp_field: str) -> str:
    timestamp = payload.get(timestamp_field)
    if not timestamp:
        raise ValueError(f"Artifact missing timestamp field: {timestamp_field}")
    parsed = datetime.fromisoformat(timestamp)
    slug = payload.get("signal_id") or payload.get("review_id") or payload.get("execution_id") or "artifact"
    safe_slug = str(slug).replace("/", "-")
    return f"{parsed.strftime('%Y%m%dT%H%M%S%z')}-{safe_slug}.json"


def write_latest_artifact(kind: str, payload: dict[str, Any], *, root_dir: Path | None = None) -> Path:
    latest_rel, _, required_fields, _ = _artifact_config(kind)
    validate_required_fields_exist(payload, required_fields)
    latest_path = _resolve_root(root_dir) / latest_rel
    latest_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, indent=2)
    latest_path.write_text(serialized)

    if kind == "signal":
        mode = payload.get("decision_window")
        if mode in SIGNAL_PER_WINDOW_MODES:
            alias_path = signal_alias_path_for_mode(mode, root_dir=root_dir)
            alias_path.parent.mkdir(parents=True, exist_ok=True)
            alias_path.write_text(serialized)

    return latest_path


def archive_artifact(kind: str, payload: dict[str, Any], *, root_dir: Path | None = None) -> Path:
    _, archive_rel, required_fields, timestamp_field = _artifact_config(kind)
    validate_required_fields_exist(payload, required_fields)
    archive_dir = _resolve_root(root_dir) / archive_rel
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = archive_dir / _archive_name(payload, timestamp_field)
    archive_path.write_text(json.dumps(payload, indent=2))
    return archive_path


def write_artifact(kind: str, payload: dict[str, Any], *, root_dir: Path | None = None) -> tuple[Path, Path]:
    latest_path = write_latest_artifact(kind, payload, root_dir=root_dir)
    archive_path = archive_artifact(kind, payload, root_dir=root_dir)
    return latest_path, archive_path


def load_latest_artifact(kind: str, *, root_dir: Path | None = None) -> dict[str, Any]:
    latest_rel, _, _, _ = _artifact_config(kind)
    latest_path = _resolve_root(root_dir) / latest_rel
    payload = json.loads(latest_path.read_text())
    if not isinstance(payload, dict):
        raise ValueError(f"Latest {kind} artifact must be a JSON object")
    return payload
