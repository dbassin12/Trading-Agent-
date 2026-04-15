import json
import logging
from datetime import datetime, timezone

import requests

from trading_agent.alpaca_client import AlpacaClient
from trading_agent.config import load_config
from trading_agent.covered_calls import inspect_live_covered_calls, summarize_covered_call_readiness
from trading_agent.debate_helpers import _load_latest_market_snapshot
from trading_agent.market_research import review_portfolio_holdings
from trading_agent.policy import StrategyPolicy, build_policy_context

logger = logging.getLogger(__name__)

_DEFAULT_MISSION_CONTROL_URL = "http://localhost:7777"


def build_portfolio_snapshot(client: AlpacaClient) -> dict:
    account = client.get_account()
    positions = client.get_positions()
    policy = StrategyPolicy.from_context(build_policy_context(account=account, positions=positions))
    deployment = policy.evaluate_capital_deployment()
    market_snapshot = _load_latest_market_snapshot()
    bars_by_symbol = market_snapshot.get("bars", {}) if isinstance(market_snapshot, dict) else None
    portfolio_review = review_portfolio_holdings(
        positions,
        account=account,
        bars_by_symbol=bars_by_symbol if isinstance(bars_by_symbol, dict) else None,
    )
    return {
        **account,
        "positions": positions,
        "capital_deployment": deployment.to_dict() if deployment is not None else None,
        "portfolio_review": portfolio_review,
        "covered_calls": summarize_covered_call_readiness(positions),
        "covered_call_live_plans": inspect_live_covered_calls(
            alpaca_client=client,
            positions=positions,
        ),
        "synced_at": datetime.now(timezone.utc).isoformat(),
    }


def publish_portfolio_snapshot(snapshot: dict, mission_control_url: str) -> None:
    response = requests.post(
        f"{mission_control_url.rstrip('/')}/api/trading/portfolio",
        json=snapshot,
        timeout=10,
    )
    response.raise_for_status()


def sync_portfolio(mission_control_url: str = _DEFAULT_MISSION_CONTROL_URL) -> dict:
    config = load_config()
    client = AlpacaClient(config)
    snapshot = build_portfolio_snapshot(client)
    publish_portfolio_snapshot(snapshot, mission_control_url)
    logger.info(
        "Published portfolio snapshot to %s with %s positions",
        mission_control_url,
        len(snapshot["positions"]),
    )
    return {
        "status": "published",
        "endpoint": f"{mission_control_url.rstrip('/')}/api/trading/portfolio",
        "portfolio": snapshot,
    }


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    print(json.dumps(sync_portfolio(), indent=2))
