"""Tests for hermes_guard — tiered coaching kill-switch."""

import json
import pytest
from pathlib import Path
from unittest.mock import patch

from trading_agent.scorekeeper import Scorekeeper
from trading_agent.hermes_guard import run_guard, is_kill_switch_active, KILL_SWITCH_PATH, HERMES_DIR


@pytest.fixture
def sk(tmp_path):
    db = tmp_path / "test.db"
    return Scorekeeper(db_path=db)


@pytest.fixture(autouse=True)
def patch_hermes_dir(tmp_path, monkeypatch):
    """Point hermes_guard at a temp directory."""
    hermes = tmp_path / "hermes"
    hermes.mkdir()
    monkeypatch.setattr("trading_agent.hermes_guard.HERMES_DIR", hermes)
    monkeypatch.setattr("trading_agent.hermes_guard.KILL_SWITCH_PATH", hermes / "hermes_kill_switch.json")
    monkeypatch.setattr("trading_agent.hermes_guard.BASELINE_PATH", hermes / "baseline.json")
    # Disable notifications in tests
    monkeypatch.setattr("trading_agent.hermes_guard.NOTIFY_SCRIPT", tmp_path / "nonexistent.sh")


@pytest.fixture(autouse=True)
def patch_scorekeeper(tmp_path, monkeypatch):
    """Use temp DB for scorekeeper."""
    db = tmp_path / "test_sk.db"
    monkeypatch.setattr("trading_agent.hermes_guard.Scorekeeper", lambda: Scorekeeper(db_path=db))
    return db


def _analysis(action="buy", symbol="SPY", confidence=0.7, reasoning="test"):
    return {"action": action, "symbol": symbol, "confidence": confidence, "reasoning": reasoning}


def _consensus(action="trade"):
    return {
        "decision": {
            "action": action, "reason": "test", "convergence": "agreed",
            "size_multiplier": 1.0, "gpt_action": "buy", "claude_action": "buy",
            "gpt_confidence": 0.7, "claude_confidence": 0.7,
        }
    }


class TestInsufficientData:
    def test_no_debates(self):
        assert run_guard() == "insufficient_data"

    def test_too_few_briefed(self, patch_scorekeeper):
        sk = Scorekeeper(db_path=patch_scorekeeper)
        # Log 5 briefed debates (need 20)
        for _ in range(5):
            did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus(), brief_injected=1)
            sk.score_outcome(did, 100, 110, 10, 0.10)
        sk.close()
        assert run_guard() == "insufficient_data"


class TestKillSwitchCheck:
    def test_inactive_by_default(self, tmp_path):
        assert not is_kill_switch_active()

    def test_active_when_file_exists(self, tmp_path):
        ks = tmp_path / "hermes" / "hermes_kill_switch.json"
        ks.write_text(json.dumps({"active": True}))
        assert is_kill_switch_active()
