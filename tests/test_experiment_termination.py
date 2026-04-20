"""Tests for experiment kill-switch clamp.

When `data/state/experiment_kill_switch.json` has `{"active": true}`,
`get_experiment_mode()` must downgrade adventurous_swing → slow_swing so
adventurous-only surfaces (congressional signals, CSP, force_deploy) shut
down automatically without needing to redeploy or edit `.env`.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path


def _reload_experiment():
    """experiment.py reads the kill-switch path lazily on each call but the
    `_PROJECT_ROOT` constant is set at import time. Reloading isolates each
    test's state file mutation from the others.
    """
    import trading_agent.experiment as exp_module
    return importlib.reload(exp_module)


def test_adventurous_mode_honored_without_kill_switch(monkeypatch, tmp_path):
    monkeypatch.setenv("EXPERIMENT_MODE", "adventurous_swing")
    monkeypatch.setattr(
        "trading_agent.experiment._EXPERIMENT_KILL_SWITCH_PATH",
        tmp_path / "nonexistent.json",
    )
    exp = _reload_experiment()
    monkeypatch.setattr(exp, "_EXPERIMENT_KILL_SWITCH_PATH", tmp_path / "nonexistent.json")
    assert exp.get_experiment_mode() == "adventurous_swing"
    assert exp.is_adventurous_mode() is True
    # adventurous_swing is a flavor of swing mode and slow_swing — inheritance chain
    assert exp.is_swing_experiment_mode() is True


def test_active_kill_switch_downgrades_adventurous_to_slow_swing(monkeypatch, tmp_path):
    ks_path = tmp_path / "experiment_kill_switch.json"
    ks_path.write_text(json.dumps({"active": True, "reason": "monthly SPY-beat failed"}))

    monkeypatch.setenv("EXPERIMENT_MODE", "adventurous_swing")
    exp = _reload_experiment()
    monkeypatch.setattr(exp, "_EXPERIMENT_KILL_SWITCH_PATH", ks_path)

    # Adventurous is clamped, but slow_swing behavior keeps running.
    assert exp.get_experiment_mode() == "slow_swing"
    assert exp.is_adventurous_mode() is False
    assert exp.is_slow_swing_mode() is True


def test_inactive_kill_switch_file_does_not_clamp(monkeypatch, tmp_path):
    ks_path = tmp_path / "experiment_kill_switch.json"
    ks_path.write_text(json.dumps({"active": False, "reason": "cleared by operator"}))

    monkeypatch.setenv("EXPERIMENT_MODE", "adventurous_swing")
    exp = _reload_experiment()
    monkeypatch.setattr(exp, "_EXPERIMENT_KILL_SWITCH_PATH", ks_path)

    assert exp.get_experiment_mode() == "adventurous_swing"
    assert exp.is_adventurous_mode() is True


def test_malformed_kill_switch_file_treated_as_inactive(monkeypatch, tmp_path):
    ks_path = tmp_path / "experiment_kill_switch.json"
    ks_path.write_text("{ this is not json")

    monkeypatch.setenv("EXPERIMENT_MODE", "adventurous_swing")
    exp = _reload_experiment()
    monkeypatch.setattr(exp, "_EXPERIMENT_KILL_SWITCH_PATH", ks_path)

    assert exp.get_experiment_mode() == "adventurous_swing"


def test_kill_switch_does_not_touch_non_adventurous_modes(monkeypatch, tmp_path):
    ks_path = tmp_path / "experiment_kill_switch.json"
    ks_path.write_text(json.dumps({"active": True}))

    # A slow_swing or swing user should see no change from the kill switch.
    # Only adventurous gets clamped.
    monkeypatch.setenv("EXPERIMENT_MODE", "slow_swing")
    exp = _reload_experiment()
    monkeypatch.setattr(exp, "_EXPERIMENT_KILL_SWITCH_PATH", ks_path)
    assert exp.get_experiment_mode() == "slow_swing"

    monkeypatch.setenv("EXPERIMENT_MODE", "swing")
    exp = _reload_experiment()
    monkeypatch.setattr(exp, "_EXPERIMENT_KILL_SWITCH_PATH", ks_path)
    assert exp.get_experiment_mode() == "swing"
