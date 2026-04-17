import importlib

from trading_agent import experiment as experiment_module


def test_get_experiment_mode_defaults_to_slow_swing(monkeypatch):
    monkeypatch.delenv("EXPERIMENT_MODE", raising=False)
    monkeypatch.delenv("TRADING_EXPERIMENT_MODE", raising=False)

    module = importlib.reload(experiment_module)

    assert module.get_experiment_mode() == "slow_swing"
    assert module.is_swing_experiment_mode() is True
    assert module.is_slow_swing_mode() is True
