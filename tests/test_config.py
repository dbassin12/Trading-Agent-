from trading_agent.config import load_config


def test_load_config_defaults_max_position_pct_to_15(monkeypatch, tmp_path):
    monkeypatch.setenv("ALPACA_API_KEY", "test")
    monkeypatch.setenv("ALPACA_SECRET_KEY", "test")
    monkeypatch.setenv("DB_PATH", str(tmp_path / "trades.db"))
    monkeypatch.delenv("MAX_POSITION_PCT", raising=False)

    config = load_config()

    assert config.max_position_pct == 0.15
