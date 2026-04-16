"""Tests for the post-debate Opus explanation step.

No real `claude -p` invocations: every test mocks `subprocess.run`.
Phase 0 of the explanation feature plan
(see ~/.claude/plans/partitioned-twirling-nygaard.md).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from trading_agent import explanation_builder
from trading_agent.artifacts.artifact_io import load_latest_artifact
from trading_agent.sizing import (
    DEPLOYMENT_SIZE_DEPLOY,
    FULL_SIZE_AVG_CONFIDENCE,
    MIN_ACTIONABLE_CONFIDENCE,
    REDUCED_SIZE_AVG_CONFIDENCE,
    SIZE_FULL,
    SIZE_HALF,
    classify_sizing,
)


# ----- Fixtures (match the real artifact shapes from data/signals + data/market) -----


def _signal_fixture(*, action: str = "buy", size_multiplier: float = 0.5) -> dict:
    return {
        "signal_id": "preclose-20260414T154735-AMZN-BUY-test",
        "generated_at": "2026-04-14T15:47:35-04:00",
        "expires_at": "2026-04-14T15:57:35-04:00",
        "decision_window": "preclose",
        "environment": "paper",
        "symbol": "AMZN",
        "action": action,
        "thesis_type": "unknown",
        "confidence": 0.525,
        "position_sizing": {"size_multiplier": size_multiplier},
        "max_entry_price": None,
        "valuation_summary": "wFV $138 | view neutral",
        "risk_summary": "Both final models agree: buy at reduced size",
        "execution_status": "pending",
        "approved_for_execution": action == "buy",
        "reasoning_refs": [],
        "portfolio_context": {
            "equity": 100258.72,
            "cash": 83637.89,
            "cash_pct": 0.8342,
            "invested_pct": 0.1658,
            "is_underinvested": True,
            "target_invested_floor_pct": 0.6,
            "deployment_gap_pct": 0.4342,
            "available_deployment_pct": 0.5342,
            "regime_label": "risk_on",
            "bias": "deploy",
            "bias_summary": "Portfolio is underinvested.",
        },
        "duplicate_guard_hash": "h",
    }


def _consensus_fixture(*, action: str = "trade", size_multiplier: float = 0.5) -> dict:
    return {
        "date": "2026-04-14",
        "signal_id": "preclose-20260414T154735-AMZN-BUY-test",
        "mode": "preclose",
        "decided_at": "2026-04-14T15:47:35-04:00",
        "expires_at": "2026-04-14T15:57:35-04:00",
        "market_snapshot_path": "data/market/2026-04-14.json",
        "decision": {
            "action": action,
            "symbol": "AMZN" if action == "trade" else None,
            "side": "buy" if action == "trade" else None,
            "size_multiplier": size_multiplier,
            "reason": "Both final models agree: buy at reduced size (avg confidence 0.53)",
            "gpt_action": "buy",
            "claude_action": "buy" if action == "trade" else "hold",
            "gpt_confidence": 0.53,
            "claude_confidence": 0.52,
            "convergence": "agreed",
        },
    }


def _market_fixture() -> dict:
    return {
        "market_regime": {
            "label": "risk_on",
            "summary": "Risk-on tape: breadth 73% above SMA20.",
            "volatility_proxy": {"state": "calm"},
            "sector_posture": {"leader": "SMH", "laggard": "XLE"},
        }
    }


def _gpt_analysis_fixture() -> dict:
    return {"action": "buy", "symbol": "AMZN", "confidence": 0.61, "reasoning": "Initial scout reasoning."}


def _gpt_rebuttal_fixture(*, confidence: float = 0.53) -> dict:
    return {"action": "buy", "symbol": "AMZN", "confidence": confidence, "reasoning": "Rebuttal reasoning."}


def _claude_fixture() -> dict:
    return {"action": "buy", "symbol": "AMZN", "confidence": 0.52, "reasoning": "Sage critique."}


def _build_packet(**overrides) -> dict:
    base = dict(
        signal=_signal_fixture(),
        consensus=_consensus_fixture(),
        market=_market_fixture(),
        gpt_analysis=_gpt_analysis_fixture(),
        gpt_rebuttal=_gpt_rebuttal_fixture(),
        claude_analysis=_claude_fixture(),
        scout_text="Scout long-form thesis text.",
        sage_text="Sage long-form critique text.",
        rebuttal_text="Rebuttal long-form text.",
        artifact_paths={
            "signal_path": "data/signals/latest_signal.json",
            "consensus_path": "data/signals/consensus.json",
            "market_snapshot_path": "data/market/2026-04-14.json",
            "scout_reasoning_path": "data/signals/atlas_full_reasoning.txt",
            "sage_reasoning_path": "data/signals/sage_full_reasoning.txt",
            "rebuttal_reasoning_path": "data/signals/atlas_rebuttal_reasoning.txt",
        },
        generated_at="2026-04-14T15:48:00-04:00",
    )
    base.update(overrides)
    return explanation_builder.build_packet_from_data(**base)


# ----- classify_sizing tests -----


def test_classify_sizing_reduced():
    out = classify_sizing(size_multiplier=SIZE_HALF, gpt_confidence=0.53, claude_confidence=0.52)
    assert out["label"] == "reduced"
    assert out["size_multiplier"] == SIZE_HALF
    assert out["avg_confidence"] == pytest.approx(0.525)
    assert out["thresholds"]["min_actionable"] == MIN_ACTIONABLE_CONFIDENCE
    assert out["thresholds"]["reduced"] == REDUCED_SIZE_AVG_CONFIDENCE
    assert out["thresholds"]["full"] == FULL_SIZE_AVG_CONFIDENCE
    assert out["deployment_override"] is False


def test_classify_sizing_full():
    out = classify_sizing(size_multiplier=SIZE_FULL, gpt_confidence=0.7, claude_confidence=0.7)
    assert out["label"] == "full"
    assert out["deployment_override"] is False


def test_classify_sizing_deployment_override():
    out = classify_sizing(size_multiplier=DEPLOYMENT_SIZE_DEPLOY, gpt_confidence=0.6, claude_confidence=0.4)
    assert out["label"] == "deployment_starter"
    assert out["deployment_override"] is True


def test_classify_sizing_hold():
    out = classify_sizing(size_multiplier=0.0, gpt_confidence=0.3, claude_confidence=0.3)
    assert out["label"] == "hold"
    assert out["deployment_override"] is False


# ----- build_packet_from_data tests -----


def test_build_packet_full_trade_decision():
    packet = _build_packet()
    assert packet["signal_id"] == "preclose-20260414T154735-AMZN-BUY-test"
    assert packet["mode"] == "preclose"
    assert packet["generated_at"] == "2026-04-14T15:48:00-04:00"

    decision = packet["decision"]
    assert decision["action"] == "trade"
    assert decision["symbol"] == "AMZN"
    assert decision["side"] == "buy"
    assert decision["size_multiplier"] == 0.5
    assert decision["convergence"] == "agreed"
    assert decision["approved_for_execution"] is True
    assert decision["execution_status"] == "pending"

    assert packet["regime"]["label"] == "risk_on"
    assert packet["regime"]["volatility_state"] == "calm"
    assert packet["regime"]["sector_leader"] == "SMH"
    assert packet["regime"]["deployment_bias"] == "deploy"

    assert packet["portfolio"]["cash_pct"] == 0.8342
    assert packet["portfolio"]["deployment_context"]["is_underinvested"] is True
    assert packet["portfolio"]["deployment_context"]["target_invested_floor_pct"] == 0.6

    assert packet["sizing_context"]["label"] == "reduced"
    assert packet["sizing_context"]["avg_confidence"] == pytest.approx(0.525)
    assert packet["sizing_context"]["valuation_summary"].startswith("wFV $138")

    assert packet["debate"]["scout_thesis"] == "Scout long-form thesis text."
    assert packet["debate"]["sage_critique"] == "Sage long-form critique text."
    assert packet["debate"]["rebuttal"] == "Rebuttal long-form text."
    assert "convergence" in packet["debate"]["what_changed"].lower() or "agreed" in packet["debate"]["what_changed"]

    assert packet["artifacts"]["signal_path"] == "data/signals/latest_signal.json"
    assert packet["artifacts"]["scout_reasoning_path"].endswith("atlas_full_reasoning.txt")


def test_build_packet_hold_decision():
    packet = _build_packet(
        signal=_signal_fixture(action="hold", size_multiplier=0.0),
        consensus=_consensus_fixture(action="hold", size_multiplier=0.0),
    )
    assert packet["decision"]["action"] == "hold"
    assert packet["decision"]["approved_for_execution"] is False
    assert packet["sizing_context"]["label"] == "hold"
    assert packet["debate"]["scout_thesis"]


def test_build_packet_what_changed_detects_reversal():
    packet = _build_packet(
        gpt_analysis={"action": "buy", "symbol": "AMZN", "confidence": 0.6, "reasoning": "x"},
        gpt_rebuttal={"action": "hold", "symbol": "AMZN", "confidence": 0.5, "reasoning": "y"},
    )
    assert "reversed" in packet["debate"]["what_changed"]


def test_build_packet_what_changed_detects_lower_conviction():
    packet = _build_packet(
        gpt_analysis={"action": "buy", "symbol": "AMZN", "confidence": 0.7, "reasoning": "x"},
        gpt_rebuttal={"action": "buy", "symbol": "AMZN", "confidence": 0.5, "reasoning": "y"},
    )
    assert "tightened" in packet["debate"]["what_changed"].lower()


# ----- build_packet_from_disk tests -----


def _seed_minimal_disk_inputs(root: Path, *, include_text_files: bool = True) -> None:
    signals = root / "data" / "signals"
    market = root / "data" / "market"
    signals.mkdir(parents=True, exist_ok=True)
    market.mkdir(parents=True, exist_ok=True)
    (signals / "latest_signal.json").write_text(json.dumps(_signal_fixture()))
    consensus = _consensus_fixture()
    consensus["market_snapshot_path"] = str(market / "2026-04-14.json")
    (signals / "consensus.json").write_text(json.dumps(consensus))
    (signals / "gpt_analysis.json").write_text(json.dumps(_gpt_analysis_fixture()))
    (signals / "gpt_rebuttal.json").write_text(json.dumps(_gpt_rebuttal_fixture()))
    (signals / "claude_analysis.json").write_text(json.dumps(_claude_fixture()))
    (market / "2026-04-14.json").write_text(json.dumps(_market_fixture()))
    if include_text_files:
        (signals / "atlas_full_reasoning.txt").write_text("scout text from .txt")
        (signals / "sage_full_reasoning.txt").write_text("sage text from .txt")
        (signals / "atlas_rebuttal_reasoning.txt").write_text("rebuttal text from .txt")


def test_build_packet_from_disk_prefers_text_files(tmp_path: Path):
    _seed_minimal_disk_inputs(tmp_path, include_text_files=True)
    packet = explanation_builder.build_packet_from_disk(root_dir=tmp_path)
    assert packet["debate"]["scout_thesis"] == "scout text from .txt"
    assert packet["debate"]["sage_critique"] == "sage text from .txt"
    assert packet["debate"]["rebuttal"] == "rebuttal text from .txt"


def test_build_packet_from_disk_falls_back_to_json_reasoning(tmp_path: Path):
    _seed_minimal_disk_inputs(tmp_path, include_text_files=False)
    packet = explanation_builder.build_packet_from_disk(root_dir=tmp_path)
    assert packet["debate"]["scout_thesis"] == "Initial scout reasoning."
    assert packet["debate"]["sage_critique"] == "Sage critique."
    assert packet["debate"]["rebuttal"] == "Rebuttal reasoning."


# ----- run_explanation tests (mocked subprocess) -----


def _completed(stdout: str, returncode: int = 0, stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["claude"], returncode=returncode, stdout=stdout, stderr=stderr)


def test_run_explanation_success(monkeypatch):
    packet = _build_packet()
    opus_output = {
        "headline": "Reduced-size AMZN buy",
        "what_happened": "Desk approved a modest AMZN long.",
        "why_this_trade": "Confirmed breakout vs alternatives.",
        "why_now": "Risk-on regime, calm volatility.",
        "why_not_bigger": "Conviction was solid but not dominant.",
        "main_risks": ["Overbought RSI", "Overnight gap risk"],
        "operator_take": "Measured deployment, not a high-conviction swing.",
    }

    def fake_invoke(prompt, timeout):
        return _completed(json.dumps(opus_output))

    monkeypatch.setattr(explanation_builder, "_invoke_claude", fake_invoke)
    out = explanation_builder.run_explanation(packet)
    assert out["status"] == "ok"
    assert out["headline"] == "Reduced-size AMZN buy"
    assert out["main_risks"] == ["Overbought RSI", "Overnight gap risk"]
    assert out["signal_id"] == packet["signal_id"]


def test_run_explanation_timeout_then_fails(monkeypatch):
    packet = _build_packet()
    call_count = {"n": 0}

    def fake_invoke(prompt, timeout):
        call_count["n"] += 1
        raise subprocess.TimeoutExpired(cmd="claude", timeout=timeout)

    monkeypatch.setattr(explanation_builder, "_invoke_claude", fake_invoke)
    out = explanation_builder.run_explanation(packet, timeout=5, retry_timeout=2)
    assert call_count["n"] == 2  # initial + 1 retry
    assert out["status"] == "failed"
    assert "timed out" in out["error"]
    assert out["signal_id"] == packet["signal_id"]


def test_run_explanation_malformed_json(monkeypatch):
    packet = _build_packet()

    def fake_invoke(prompt, timeout):
        return _completed("Here is your explanation: it was a good trade.")

    monkeypatch.setattr(explanation_builder, "_invoke_claude", fake_invoke)
    out = explanation_builder.run_explanation(packet)
    assert out["status"] == "failed"
    assert "JSON" in out["error"]
    assert "good trade" in out["raw_output"]


def test_run_explanation_extracts_json_from_preamble(monkeypatch):
    """Opus sometimes prepends a `★ Insight` block before the JSON.
    The extractor should recover the JSON object regardless.
    """
    packet = _build_packet()
    opus_output = {
        "headline": "Reduced-size AMZN buy",
        "what_happened": "x",
        "why_this_trade": "x",
        "why_now": "x",
        "why_not_bigger": "x",
        "main_risks": ["x"],
        "operator_take": "x",
    }
    preamble = "`\u2605 Insight \u2500\u2500\u2500\u2500`\n- a point\n`\u2500\u2500\u2500\u2500`\n\n"
    raw = preamble + json.dumps(opus_output)

    monkeypatch.setattr(explanation_builder, "_invoke_claude", lambda p, t: _completed(raw))
    out = explanation_builder.run_explanation(packet)
    assert out["status"] == "ok"
    assert out["headline"] == "Reduced-size AMZN buy"


def test_run_explanation_extracts_json_when_preamble_mentions_literal_braces(monkeypatch):
    """Regression: prose like `first char `{`, last char `}`` should not confuse extraction."""
    packet = _build_packet()
    opus_output = {
        "headline": "Reduced-size MSFT buy",
        "what_happened": "x",
        "why_this_trade": "x",
        "why_now": "x",
        "why_not_bigger": "x",
        "main_risks": ["x"],
        "operator_take": "x",
    }
    preamble = (
        "This is an explanation-agent invocation with a hard constraint: "
        "output must be pure JSON, first char `{`, last char `}`.\n\n"
    )
    raw = preamble + json.dumps(opus_output)

    monkeypatch.setattr(explanation_builder, "_invoke_claude", lambda p, t: _completed(raw))
    out = explanation_builder.run_explanation(packet)
    assert out["status"] == "ok"
    assert out["headline"] == "Reduced-size MSFT buy"


def test_run_explanation_nonzero_exit(monkeypatch):
    packet = _build_packet()

    def fake_invoke(prompt, timeout):
        return _completed("", returncode=1, stderr="auth failure")

    monkeypatch.setattr(explanation_builder, "_invoke_claude", fake_invoke)
    out = explanation_builder.run_explanation(packet)
    assert out["status"] == "failed"
    assert "exited 1" in out["error"]
    assert "auth failure" in out["error"]


def test_run_explanation_claude_not_installed(monkeypatch):
    packet = _build_packet()

    def fake_invoke(prompt, timeout):
        raise FileNotFoundError("claude")

    monkeypatch.setattr(explanation_builder, "_invoke_claude", fake_invoke)
    out = explanation_builder.run_explanation(packet)
    assert out["status"] == "failed"
    assert "claude CLI not found" in out["error"]


# ----- main() integration test (mocked subprocess, real disk under tmp_path) -----


def test_main_writes_both_artifacts(monkeypatch, tmp_path: Path):
    _seed_minimal_disk_inputs(tmp_path, include_text_files=True)

    opus_output = {
        "headline": "Reduced-size AMZN buy",
        "what_happened": "Approved a modest long.",
        "why_this_trade": "Cleanest breakout.",
        "why_now": "Risk-on tape.",
        "why_not_bigger": "Solid but not dominant.",
        "main_risks": ["Overbought", "Gap risk"],
        "operator_take": "Measured deployment.",
    }

    monkeypatch.setattr(
        explanation_builder,
        "_invoke_claude",
        lambda prompt, timeout: _completed(json.dumps(opus_output)),
    )

    result = explanation_builder.main(root_dir=tmp_path)

    assert result["status"] == "ok"
    assert (tmp_path / "data/explanations/latest_explanation_input.json").exists()
    assert (tmp_path / "data/explanations/latest_explanation.json").exists()

    loaded_input = load_latest_artifact("explanation_input", root_dir=tmp_path)
    loaded_output = load_latest_artifact("explanation", root_dir=tmp_path)
    assert loaded_input["signal_id"] == "preclose-20260414T154735-AMZN-BUY-test"
    assert loaded_output["headline"] == "Reduced-size AMZN buy"

    archive_inputs = list((tmp_path / "data/explanations/archive/input").glob("*.json"))
    archive_outputs = list((tmp_path / "data/explanations/archive/output").glob("*.json"))
    assert len(archive_inputs) == 1
    assert len(archive_outputs) == 1


# ----- Health tracking tests -----


def _seed_health(tmp_path: Path, state: dict) -> Path:
    health_path = tmp_path / explanation_builder.EXPLANATION_HEALTH_PATH
    health_path.parent.mkdir(parents=True, exist_ok=True)
    health_path.write_text(json.dumps(state))
    return health_path


def test_health_tracking_increments_on_failure(monkeypatch, tmp_path: Path):
    calls: list[str] = []
    monkeypatch.setattr(explanation_builder, "_fire_notify", lambda msg: calls.append(msg))

    explanation_builder._update_health(tmp_path, {"status": "failed", "error": "boom"})

    state = json.loads((tmp_path / explanation_builder.EXPLANATION_HEALTH_PATH).read_text())
    assert state["consecutive_failures"] == 1
    assert state["last_failure_at"] is not None
    assert state["last_success_at"] is None
    assert state["last_error"] == "boom"
    assert calls == []  # no notify until threshold


def test_health_tracking_resets_on_success(monkeypatch, tmp_path: Path):
    _seed_health(tmp_path, {
        "consecutive_failures": 2,
        "last_success_at": None,
        "last_failure_at": "earlier",
        "last_error": "prior",
    })
    calls: list[str] = []
    monkeypatch.setattr(explanation_builder, "_fire_notify", lambda msg: calls.append(msg))

    explanation_builder._update_health(tmp_path, {"status": "ok"})

    state = json.loads((tmp_path / explanation_builder.EXPLANATION_HEALTH_PATH).read_text())
    assert state["consecutive_failures"] == 0
    assert state["last_success_at"] is not None
    assert calls == []


def test_health_tracking_triggers_notify_at_three(monkeypatch, tmp_path: Path):
    _seed_health(tmp_path, {
        "consecutive_failures": 2,
        "last_success_at": None,
        "last_failure_at": "earlier",
        "last_error": "prior",
    })
    calls: list[str] = []
    monkeypatch.setattr(explanation_builder, "_fire_notify", lambda msg: calls.append(msg))

    explanation_builder._update_health(tmp_path, {"status": "failed", "error": "timeout"})

    state = json.loads((tmp_path / explanation_builder.EXPLANATION_HEALTH_PATH).read_text())
    assert len(calls) == 1
    assert "3x" in calls[0]
    # Counter resets after firing to prevent re-ping spam.
    assert state["consecutive_failures"] == 0
    assert state["last_error"] == "timeout"


def test_health_tracking_survives_corrupt_state_file(monkeypatch, tmp_path: Path):
    health_path = tmp_path / explanation_builder.EXPLANATION_HEALTH_PATH
    health_path.parent.mkdir(parents=True, exist_ok=True)
    health_path.write_text("not valid json {{{")
    monkeypatch.setattr(explanation_builder, "_fire_notify", lambda msg: None)

    # Should not raise; treats corrupt file as fresh state.
    explanation_builder._update_health(tmp_path, {"status": "failed", "error": "x"})
    state = json.loads(health_path.read_text())
    assert state["consecutive_failures"] == 1


def test_main_failure_writes_stub_and_does_not_raise(monkeypatch, tmp_path: Path):
    _seed_minimal_disk_inputs(tmp_path, include_text_files=True)

    def fake_invoke(prompt, timeout):
        raise FileNotFoundError("claude")

    monkeypatch.setattr(explanation_builder, "_invoke_claude", fake_invoke)
    result = explanation_builder.main(root_dir=tmp_path)

    assert result["status"] == "failed"
    loaded = load_latest_artifact("explanation", root_dir=tmp_path)
    assert loaded["status"] == "failed"
    assert "claude CLI not found" in loaded["error"]
