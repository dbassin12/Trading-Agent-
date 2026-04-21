"""Per-window signal routing — regression tests for the 2026-04-20 bug where
a single `latest_signal.json` was being consumed by wrong execution windows.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from trading_agent.artifacts.artifact_io import write_artifact
from trading_agent.execution.signal_consumer import (
    load_signal_for_execution,
    resolve_signal_path,
)


def _signal(
    *,
    decision_window: str = "premarket",
    signal_id: str | None = None,
    symbol: str = "TSLA",
    action: str = "buy",
    approved: bool = True,
    status: str = "pending",
    generated_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> dict:
    gen = generated_at or datetime(2026, 4, 20, 13, 0, tzinfo=timezone.utc)
    exp = expires_at or (gen + timedelta(minutes=50))
    return {
        "signal_id": signal_id or f"{decision_window}-{symbol}-{action}",
        "generated_at": gen.isoformat(),
        "expires_at": exp.isoformat(),
        "decision_window": decision_window,
        "environment": "paper",
        "symbol": symbol,
        "action": action,
        "thesis_type": "unknown",
        "confidence": 0.7,
        "position_sizing": {"size_multiplier": 0.5},
        "max_entry_price": None,
        "valuation_summary": "unavailable",
        "risk_summary": "test signal",
        "execution_status": status,
        "approved_for_execution": approved,
        "reasoning_refs": ["data/signals/gpt_analysis.json"],
        "portfolio_context": {"cash_percent": 50.0},
        "duplicate_guard_hash": f"hash-{decision_window}-{symbol}-{action}",
    }


# ── Writer side ──────────────────────────────────────────────────────────────

def test_write_artifact_signal_creates_per_window_alias(tmp_path: Path):
    """A signal tagged decision_window=preclose is written to
    data/signals/latest_signal.preclose.json alongside the global file."""
    payload = _signal(decision_window="preclose", symbol="NVDA", action="sell")

    write_artifact("signal", payload, root_dir=tmp_path)

    per_window = tmp_path / "data" / "signals" / "latest_signal.preclose.json"
    global_ = tmp_path / "data" / "signals" / "latest_signal.json"

    assert per_window.exists(), "per-window alias was not written"
    assert global_.exists(), "global latest_signal.json must still be written (backward compat)"
    assert json.loads(per_window.read_text()) == payload
    assert json.loads(global_.read_text()) == payload


def test_write_artifact_signal_per_window_alias_is_overwritten_not_appended(tmp_path: Path):
    """A second preclose signal replaces the prior preclose per-window file —
    only one 'latest' per window can exist at a time."""
    older = _signal(decision_window="preclose", signal_id="older", symbol="NVDA", action="sell")
    newer = _signal(decision_window="preclose", signal_id="newer", symbol="NVDA", action="sell")

    write_artifact("signal", older, root_dir=tmp_path)
    write_artifact("signal", newer, root_dir=tmp_path)

    per_window = tmp_path / "data" / "signals" / "latest_signal.preclose.json"
    assert json.loads(per_window.read_text())["signal_id"] == "newer"


def test_write_artifact_signal_with_unknown_mode_does_not_crash(tmp_path: Path):
    """If a signal somehow arrives with an unrecognized decision_window, the
    writer falls back to global-only and does not crash the pipeline."""
    payload = _signal(decision_window="overnight")  # not in premarket|midday|preclose|eod

    write_artifact("signal", payload, root_dir=tmp_path)

    assert (tmp_path / "data" / "signals" / "latest_signal.json").exists()
    # No `latest_signal.overnight.json` — only recognized modes get an alias
    assert not (tmp_path / "data" / "signals" / "latest_signal.overnight.json").exists()


# ── Reader side ──────────────────────────────────────────────────────────────

def test_resolve_signal_path_with_expected_mode_returns_per_window(tmp_path: Path):
    path = resolve_signal_path(expected_mode="midday", artifact_root=tmp_path)
    assert path == tmp_path / "data" / "signals" / "latest_signal.midday.json"


def test_resolve_signal_path_without_expected_mode_returns_global(tmp_path: Path):
    path = resolve_signal_path(artifact_root=tmp_path)
    assert path == tmp_path / "data" / "signals" / "latest_signal.json"


def test_resolve_signal_path_honors_explicit_path_over_mode(tmp_path: Path):
    """Explicit path always wins — needed for force-deploy and tests."""
    explicit = tmp_path / "custom" / "path.json"
    path = resolve_signal_path(explicit_path=explicit, expected_mode="eod", artifact_root=tmp_path)
    assert path == explicit


# ── Integration: today's bug regression ──────────────────────────────────────

def test_eod_executor_does_not_consume_preclose_signal(tmp_path: Path):
    """2026-04-20 regression: a preclose NVDA sell signal must NOT be served
    to an eod executor just because it's the most recent entry in the
    global latest_signal.json."""
    preclose_signal = _signal(
        decision_window="preclose",
        symbol="NVDA",
        action="sell",
        signal_id="preclose-NVDA-SELL",
        generated_at=datetime.now(timezone.utc),
    )

    write_artifact("signal", preclose_signal, root_dir=tmp_path)

    # EOD executor asks for its window. Should see NO signal, not the preclose one.
    result = load_signal_for_execution(expected_mode="eod", artifact_root=tmp_path)

    assert result["ok"] is False
    assert result["status"] == "skipped"
    assert result["refusal_code"] == "no_signal_for_window"
    # Critically, we must NOT surface the preclose signal as the culprit —
    # that was the old mode_mismatch behavior.
    assert "preclose-NVDA-SELL" not in str(result.get("signal") or {})


def test_midday_executor_sees_no_signal_when_midday_debate_did_not_run(tmp_path: Path):
    """Today's midday debate failed silently at stage 3, leaving a stale
    premarket signal in the global file. With per-window routing, the midday
    executor must cleanly no-op instead of blocking on mode_mismatch."""
    stale_premarket = _signal(
        decision_window="premarket",
        symbol="JPM",
        action="buy",
        signal_id="stale-premarket-JPM",
        generated_at=datetime.now(timezone.utc),
    )
    write_artifact("signal", stale_premarket, root_dir=tmp_path)

    result = load_signal_for_execution(expected_mode="midday", artifact_root=tmp_path)

    assert result["ok"] is False
    assert result["refusal_code"] == "no_signal_for_window"


def test_preclose_executor_consumes_its_own_preclose_signal(tmp_path: Path):
    """Positive path: when a preclose debate produces a fresh preclose signal,
    the preclose executor MUST pick it up."""
    preclose_signal = _signal(
        decision_window="preclose",
        symbol="NVDA",
        action="sell",
        signal_id="preclose-NVDA-fresh",
        generated_at=datetime.now(timezone.utc),
    )
    write_artifact("signal", preclose_signal, root_dir=tmp_path)

    result = load_signal_for_execution(expected_mode="preclose", artifact_root=tmp_path)

    assert result["ok"] is True
    assert result["signal"]["signal_id"] == "preclose-NVDA-fresh"
    assert result["signal"]["decision_window"] == "preclose"
