from pathlib import Path

from trading_agent.config import Config


def make_config(tmp_path: Path) -> Config:
    return Config(
        alpaca_api_key="test",
        alpaca_secret_key="test",
        alpaca_base_url="https://paper-api.alpaca.markets",
        discord_webhook_url="",
        telegram_bot_token="",
        telegram_chat_id="",
        max_position_pct=0.10,
        max_daily_loss_pct=0.03,
        max_weekly_loss_pct=0.07,
        max_total_drawdown_pct=0.15,
        max_consecutive_losses=3,
        db_path=tmp_path / "trades.db",
    )


def test_sync_portfolio_posts_live_account_and_positions(monkeypatch, tmp_path: Path):
    from trading_agent import sync_portfolio as module

    posted = {}

    class FakeClient:
        def __init__(self, _config):
            pass

        def get_account(self):
            return {
                "equity": 100123.45,
                "cash": 98640.67,
                "buying_power": 197281.34,
                "portfolio_value": 100123.45,
                "daytrade_count": 0,
                "status": "ACTIVE",
            }

        def get_positions(self):
            return [
                {
                    "symbol": "SPY",
                    "qty": 2.0,
                    "avg_entry_price": 240.0,
                    "current_price": 241.5,
                    "market_value": 483.0,
                    "unrealized_pl": 3.0,
                    "unrealized_plpc": 0.00625,
                }
            ]

    class FakeResponse:
        def raise_for_status(self):
            return None

    def fake_post(url, json, timeout):
        posted.update({"url": url, "json": json, "timeout": timeout})
        return FakeResponse()

    monkeypatch.setattr(module, "load_config", lambda: make_config(tmp_path))
    monkeypatch.setattr(module, "AlpacaClient", FakeClient)
    monkeypatch.setattr(module, "_load_latest_market_snapshot", lambda: {"bars": {"SPY": []}})
    monkeypatch.setattr(
        module,
        "review_portfolio_holdings",
        lambda positions, **kwargs: {
            "summary": "Reviewed 1 long holdings: 1 hold, 0 trim, 0 exit, 0 add.",
            "holdings": [
                {
                    "symbol": "SPY",
                    "shares": 2.0,
                    "market_value": 483.0,
                    "portfolio_weight": 0.0048,
                    "unrealized_pl": 3.0,
                    "unrealized_plpc": 0.00625,
                    "technical_summary": "technicals unavailable",
                    "valuation_summary": "unavailable",
                    "next_earnings_date": None,
                    "caution_flags": [],
                    "action": "hold",
                    "reason": "Base case hold while evidence is mixed or incomplete.",
                }
            ],
        },
    )
    monkeypatch.setattr(module.requests, "post", fake_post)

    result = module.sync_portfolio("http://localhost:7777")

    assert result["status"] == "published"
    assert posted["url"] == "http://localhost:7777/api/trading/portfolio"
    assert posted["timeout"] == 10
    assert posted["json"]["cash"] == 98640.67
    assert posted["json"]["capital_deployment"]["cash_pct"] == 0.9852
    assert posted["json"]["capital_deployment"]["invested_pct"] == 0.0148
    assert posted["json"]["capital_deployment"]["is_underinvested"] is True
    assert posted["json"]["capital_deployment"]["bias"] == "deploy"
    assert posted["json"]["positions"][0]["symbol"] == "SPY"
    assert posted["json"]["positions"][0]["qty"] == 2.0
    assert posted["json"]["portfolio_review"]["summary"] == "Reviewed 1 long holdings: 1 hold, 0 trim, 0 exit, 0 add."
    assert posted["json"]["portfolio_review"]["holdings"][0]["action"] == "hold"
    assert posted["json"]["covered_calls"]["status"] == "no_eligible_positions"
    assert posted["json"]["covered_calls"]["eligible_contracts_total"] == 0
    assert posted["json"]["covered_calls"]["blocked_positions"] == [
        {
            "symbol": "SPY",
            "shares_held": 2,
            "eligible_contracts": 0,
            "uncovered_shares": 2,
            "reason": "requires at least 100 long shares per covered-call contract",
        }
    ]
    assert posted["json"]["covered_call_live_plans"]["status"] == "blocked"
    assert posted["json"]["covered_call_live_plans"]["plans"][0]["chain_fetch_status"] == "skipped"
    assert posted["json"]["covered_call_live_plans"]["plans"][0]["reason"] == (
        "position is not eligible for a covered call yet; requires at least 100 long shares"
    )
    assert "synced_at" in posted["json"]


def test_run_debate_invokes_portfolio_sync_module():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert "python -m trading_agent.sync_portfolio" in script


def test_run_execute_latest_invokes_portfolio_sync_module():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_execute_latest.sh").read_text()

    assert "python -m trading_agent.sync_portfolio" in script
