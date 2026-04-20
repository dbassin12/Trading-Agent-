"""Decision journal — per-trade records of why we bought/sold something.

Written at order-submit time by execute_consensus. Used by weekly_synthesis
to extract patterns (winning theses, losing theses, systematic bias).

Schema (kept deliberately simple so weekly_synthesis can reason about it):
  decision_id            — signal_id (unique)
  decided_at             — ISO 8601 when the debate concluded
  submitted_at           — ISO 8601 when Alpaca accepted the order
  mode / symbol / action — what we traded and in which debate window
  entry_notional         — dollars requested at submit time
  entry_qty              — shares/contracts if notional-less
  order_id               — Alpaca order UUID (for outcome lookup later)
  confidence             — debate confidence (0.0-1.0)
  size_multiplier        — from position_sizing (0.25, 0.5, 1.0, etc.)
  convergence            — "agreed", "gpt_converged", "disagreed" or null
  risk_summary           — one-line Scout+Sage summary from signal
  valuation_summary      — valuation snapshot (wFV, IRR, P/E) from signal
  thesis_type            — swing / pullback / rerating / etc.
  reasoning_refs         — paths to Scout/Sage JSON files (for weekly review)
  trade_expression       — options metadata if applicable
  portfolio_context      — snapshot when decided
  outcome                — null at entry; filled later when position closes
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_project_root = Path(__file__).resolve().parent.parent.parent
DECISIONS_DIR = _project_root / "data" / "decisions"


def _short_signal_id(signal_id: str | None) -> str:
    """signal_id like 'premarket-20260416T220958-NVDA-BUY-cbbde4ff' → 'cbbde4ff'."""
    if not signal_id:
        return "unknown"
    return signal_id.rsplit("-", 1)[-1][:8] or "unknown"


def _filename_for(*, date_str: str, symbol: str, action: str, signal_id: str | None) -> str:
    return f"{date_str}-{symbol.upper()}-{action.lower()}-{_short_signal_id(signal_id)}.json"


def _infer_convergence(risk_summary: str | None) -> str | None:
    """Convergence label is authoritative in the consensus artifact, but the
    signal payload only carries risk_summary. Parse the convention strings the
    consensus layer emits so downstream readers (weekly synthesis) can group
    entries by agreement pattern without re-reading the full artifact.
    """
    if not risk_summary:
        return None
    s = risk_summary.lower()
    if "both final models agree" in s or "both models agree" in s:
        return "agreed"
    if "gpt converged" in s or "converged to" in s:
        return "gpt_converged"
    if "disagreed" in s:
        return "disagreed"
    return None


def build_decision_entry(
    *,
    payload: dict[str, Any],
    order: dict[str, Any],
    submitted_at: datetime | None = None,
) -> dict[str, Any]:
    submitted_at = submitted_at or datetime.now(timezone.utc)
    size_mult = None
    pos_sizing = payload.get("position_sizing")
    if isinstance(pos_sizing, dict):
        size_mult = pos_sizing.get("size_multiplier")

    def _to_float(v: Any) -> float | None:
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    return {
        "decision_id": payload.get("signal_id"),
        "decided_at": payload.get("generated_at"),
        "submitted_at": submitted_at.isoformat(),
        "mode": payload.get("decision_window"),
        "symbol": payload.get("symbol"),
        "action": payload.get("action"),
        "entry_notional": _to_float(order.get("notional")),
        "entry_qty": _to_float(order.get("qty")),
        "order_id": order.get("id"),
        "confidence": payload.get("confidence"),
        "size_multiplier": size_mult,
        "convergence": _infer_convergence(payload.get("risk_summary")),
        "risk_summary": payload.get("risk_summary"),
        "valuation_summary": payload.get("valuation_summary"),
        "thesis_type": payload.get("thesis_type"),
        "reasoning_refs": payload.get("reasoning_refs") or [],
        "trade_expression": payload.get("trade_expression"),
        "portfolio_context": payload.get("portfolio_context"),
        "outcome": None,
    }


def write_decision_entry(
    *,
    payload: dict[str, Any],
    order: dict[str, Any],
    submitted_at: datetime | None = None,
    project_root: Path | None = None,
) -> Path | None:
    """Write a decision record and return its path.

    Never raises — any failure is logged at WARNING. Trade execution must
    not fail because journaling failed. Returns None on failure.
    """
    try:
        root = project_root or _project_root
        decisions_dir = root / "data" / "decisions"
        decisions_dir.mkdir(parents=True, exist_ok=True)

        entry = build_decision_entry(payload=payload, order=order, submitted_at=submitted_at)
        decided_at = entry["decided_at"] or datetime.now(timezone.utc).isoformat()
        date_str = decided_at[:10]
        filename = _filename_for(
            date_str=date_str,
            symbol=str(entry["symbol"] or "UNKNOWN"),
            action=str(entry["action"] or "unknown"),
            signal_id=entry["decision_id"],
        )
        path = decisions_dir / filename
        path.write_text(json.dumps(entry, indent=2, default=str))
        logger.info("Decision journal entry written: %s", path.name)
        return path
    except Exception as exc:
        logger.warning("Failed to write decision journal entry: %s", exc)
        return None


def list_recent_decisions(
    *,
    days: int = 7,
    project_root: Path | None = None,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Read all decision entries from the last N days (inclusive of today)."""
    root = project_root or _project_root
    decisions_dir = root / "data" / "decisions"
    if not decisions_dir.exists():
        return []
    now_date = today or datetime.now(timezone.utc).date()
    cutoff_date = now_date - timedelta(days=days)
    entries: list[dict[str, Any]] = []
    for path in sorted(decisions_dir.glob("*.json")):
        stem = path.stem
        if len(stem) < 10:
            continue
        try:
            file_date = datetime.strptime(stem[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if file_date < cutoff_date or file_date > now_date:
            continue
        try:
            entries.append(json.loads(path.read_text()))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Skipping unreadable decision file %s: %s", path.name, exc)
    return entries


def update_decision_outcome(
    *,
    decision_id: str,
    outcome: dict[str, Any],
    project_root: Path | None = None,
) -> bool:
    """Merge outcome fields into a specific decision record by decision_id.

    Used by weekly_synthesis (or future sync_portfolio hook) to annotate
    a closed position with pnl_pct, held_days, thesis_valid, etc.
    Returns True on success, False if the decision record wasn't found.
    """
    root = project_root or _project_root
    decisions_dir = root / "data" / "decisions"
    if not decisions_dir.exists():
        return False
    for path in decisions_dir.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            continue
        if data.get("decision_id") == decision_id:
            existing_outcome = data.get("outcome") or {}
            existing_outcome.update(outcome)
            data["outcome"] = existing_outcome
            path.write_text(json.dumps(data, indent=2, default=str))
            return True
    return False
