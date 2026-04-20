"""Unit tests for decision_journal — per-trade record written on order submit."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from trading_agent import decision_journal as dj


def _signal(**overrides):
    base = {
        "signal_id": "premarket-20260416T220958-NVDA-BUY-cbbde4ff",
        "generated_at": "2026-04-16T22:09:58.297400-04:00",
        "decision_window": "premarket",
        "symbol": "NVDA",
        "action": "buy",
        "confidence": 0.525,
        "position_sizing": {"size_multiplier": 0.5},
        "risk_summary": "Both final models agree: buy at reduced size (avg confidence 0.53)",
        "valuation_summary": "wFV $868 | IRR 34.3% | P/E 40.6x",
        "thesis_type": "rerating_candidate",
        "reasoning_refs": [
            "/Users/x/data/signals/gpt_analysis.json",
            "/Users/x/data/signals/claude_analysis.json",
        ],
        "portfolio_context": {"cash_pct": 0.63, "invested_pct": 0.37, "bias": "deploy"},
        "trade_expression": None,
    }
    base.update(overrides)
    return base


def _order(**overrides):
    base = {
        "id": "57f5afff-92d0-4d48-9f20-564c19cdaf15",
        "status": "accepted",
        "notional": 5023.64,
        "qty": None,
    }
    base.update(overrides)
    return base


class TestShortSignalId:
    def test_extracts_last_segment(self):
        assert dj._short_signal_id("premarket-20260416T220958-NVDA-BUY-cbbde4ff") == "cbbde4ff"

    def test_handles_none_and_empty(self):
        assert dj._short_signal_id(None) == "unknown"
        assert dj._short_signal_id("") == "unknown"

    def test_truncates_long_hashes(self):
        # If a signal_id somehow had a very long trailing segment, we still cap at 8.
        assert dj._short_signal_id("x-y-abcdefghij") == "abcdefgh"


class TestInferConvergence:
    def test_agreed_pattern(self):
        assert dj._infer_convergence("Both final models agree: buy at reduced size (avg 0.53)") == "agreed"

    def test_gpt_converged_pattern(self):
        assert dj._infer_convergence("GPT converged to Claude: buy at 0.5x (was hold)") == "gpt_converged"

    def test_disagreed_pattern(self):
        assert dj._infer_convergence("Disagreed: GPT=buy, Claude=sell — no trade") == "disagreed"

    def test_none_on_missing(self):
        assert dj._infer_convergence(None) is None
        assert dj._infer_convergence("") is None

    def test_none_on_unknown_phrasing(self):
        # If the risk_summary doesn't match any known marker, we return None
        # rather than guessing — weekly synthesis can still use the raw text.
        assert dj._infer_convergence("Some random summary text") is None


class TestBuildDecisionEntry:
    def test_populates_every_schema_field(self):
        entry = dj.build_decision_entry(
            payload=_signal(),
            order=_order(),
            submitted_at=datetime(2026, 4, 16, 22, 16, 34, tzinfo=timezone.utc),
        )
        assert entry["decision_id"] == "premarket-20260416T220958-NVDA-BUY-cbbde4ff"
        assert entry["decided_at"] == "2026-04-16T22:09:58.297400-04:00"
        assert entry["submitted_at"] == "2026-04-16T22:16:34+00:00"
        assert entry["mode"] == "premarket"
        assert entry["symbol"] == "NVDA"
        assert entry["action"] == "buy"
        assert entry["entry_notional"] == 5023.64
        assert entry["entry_qty"] is None
        assert entry["order_id"] == "57f5afff-92d0-4d48-9f20-564c19cdaf15"
        assert entry["confidence"] == 0.525
        assert entry["size_multiplier"] == 0.5
        assert entry["convergence"] == "agreed"
        assert "Both final models agree" in entry["risk_summary"]
        assert entry["thesis_type"] == "rerating_candidate"
        assert entry["portfolio_context"]["bias"] == "deploy"
        assert entry["outcome"] is None

    def test_handles_missing_position_sizing_gracefully(self):
        entry = dj.build_decision_entry(payload=_signal(position_sizing=None), order=_order())
        assert entry["size_multiplier"] is None

    def test_handles_missing_reasoning_refs(self):
        entry = dj.build_decision_entry(payload=_signal(reasoning_refs=None), order=_order())
        assert entry["reasoning_refs"] == []


class TestWriteDecisionEntry:
    def test_writes_file_with_expected_name_and_contents(self, tmp_path: Path):
        path = dj.write_decision_entry(
            payload=_signal(),
            order=_order(),
            project_root=tmp_path,
        )
        assert path is not None
        # Name convention: YYYY-MM-DD-SYMBOL-action-shortid.json
        assert path.name == "2026-04-16-NVDA-buy-cbbde4ff.json"
        data = json.loads(path.read_text())
        assert data["symbol"] == "NVDA"
        assert data["order_id"] == "57f5afff-92d0-4d48-9f20-564c19cdaf15"

    def test_does_not_raise_on_bad_payload(self, tmp_path: Path):
        # If signal_id or generated_at are missing, we should still attempt to
        # write (using fallback date from now) rather than crashing the submit path.
        path = dj.write_decision_entry(
            payload={"symbol": None, "action": None},
            order={},
            project_root=tmp_path,
        )
        # Either wrote with UNKNOWN filename or returned None — must NOT raise.
        if path is not None:
            assert path.exists()

    def test_returns_none_when_root_is_not_writable(self, tmp_path: Path, monkeypatch):
        # Simulate filesystem failure — journal must degrade silently.
        def _boom(*args, **kwargs):
            raise PermissionError("simulated disk full")
        monkeypatch.setattr(Path, "write_text", _boom)
        result = dj.write_decision_entry(
            payload=_signal(), order=_order(), project_root=tmp_path
        )
        assert result is None


class TestListRecentDecisions:
    def _write(self, root: Path, filename: str, content: dict):
        d = root / "data" / "decisions"
        d.mkdir(parents=True, exist_ok=True)
        (d / filename).write_text(json.dumps(content))

    def test_returns_entries_from_within_window(self, tmp_path: Path):
        self._write(tmp_path, "2026-04-16-NVDA-buy-aaa.json", {"decision_id": "a"})
        self._write(tmp_path, "2026-04-15-META-buy-bbb.json", {"decision_id": "b"})
        self._write(tmp_path, "2026-04-01-AMD-buy-ccc.json", {"decision_id": "c"})  # out of window
        today = datetime(2026, 4, 16, tzinfo=timezone.utc).date()

        entries = dj.list_recent_decisions(days=7, project_root=tmp_path, today=today)
        ids = sorted(e["decision_id"] for e in entries)
        assert ids == ["a", "b"]

    def test_empty_when_no_dir(self, tmp_path: Path):
        assert dj.list_recent_decisions(days=7, project_root=tmp_path) == []

    def test_skips_malformed_json_without_raising(self, tmp_path: Path):
        self._write(tmp_path, "2026-04-16-OK-buy-aaa.json", {"decision_id": "ok"})
        bad = tmp_path / "data" / "decisions" / "2026-04-16-BAD-buy-bbb.json"
        bad.write_text("not valid json")
        today = datetime(2026, 4, 16, tzinfo=timezone.utc).date()

        entries = dj.list_recent_decisions(days=7, project_root=tmp_path, today=today)
        assert [e["decision_id"] for e in entries] == ["ok"]


class TestUpdateDecisionOutcome:
    def test_merges_outcome_into_matching_record(self, tmp_path: Path):
        path = dj.write_decision_entry(payload=_signal(), order=_order(), project_root=tmp_path)
        assert path is not None

        ok = dj.update_decision_outcome(
            decision_id="premarket-20260416T220958-NVDA-BUY-cbbde4ff",
            outcome={"pnl_pct": 0.04, "held_days": 5, "thesis_valid": True},
            project_root=tmp_path,
        )
        assert ok is True
        data = json.loads(path.read_text())
        assert data["outcome"] == {"pnl_pct": 0.04, "held_days": 5, "thesis_valid": True}

    def test_returns_false_when_no_match(self, tmp_path: Path):
        dj.write_decision_entry(payload=_signal(), order=_order(), project_root=tmp_path)
        ok = dj.update_decision_outcome(
            decision_id="nonexistent",
            outcome={"pnl_pct": 0.10},
            project_root=tmp_path,
        )
        assert ok is False
