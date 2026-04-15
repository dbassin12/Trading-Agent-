from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime
from math import floor
from typing import Any

from trading_agent.policy import StrategyPolicy, build_policy_context


@dataclass(frozen=True)
class CoveredCallPolicy:
    min_shares_per_contract: int = 100
    target_dte_min: int = 7
    target_dte_max: int = 45
    target_dte_days: int = 21
    min_otm_pct: float = 0.02
    target_otm_pct: float = 0.05
    max_otm_pct: float = 0.10
    min_premium_per_share: float = 0.25


def _position_share_count(position: dict[str, Any]) -> int:
    return max(0, int(float(position.get("qty", 0.0))))


def _extract_underlying_price(position: dict[str, Any]) -> float:
    current_price = position.get("current_price")
    if current_price is not None:
        return float(current_price)
    avg_entry_price = position.get("avg_entry_price")
    if avg_entry_price is not None:
        return float(avg_entry_price)
    raise ValueError(f"Position {position.get('symbol', '<unknown>')} is missing a usable stock price")


def summarize_covered_call_readiness(
    positions: list[dict[str, Any]],
    policy: CoveredCallPolicy | None = None,
) -> dict[str, Any]:
    policy = policy or CoveredCallPolicy()
    eligible_positions: list[dict[str, Any]] = []
    blocked_positions: list[dict[str, Any]] = []

    for position in positions:
        shares_held = _position_share_count(position)
        eligible_contracts = shares_held // policy.min_shares_per_contract
        payload = {
            "symbol": position.get("symbol"),
            "shares_held": shares_held,
            "eligible_contracts": eligible_contracts,
            "uncovered_shares": shares_held - (eligible_contracts * policy.min_shares_per_contract),
        }
        if eligible_contracts > 0:
            eligible_positions.append(payload)
        else:
            blocked_positions.append(
                {
                    **payload,
                    "reason": "requires at least 100 long shares per covered-call contract",
                }
            )

    return {
        "status": "eligible" if eligible_positions else "no_eligible_positions",
        "eligible_positions": eligible_positions,
        "blocked_positions": blocked_positions,
        "eligible_contracts_total": sum(item["eligible_contracts"] for item in eligible_positions),
        "policy": asdict(policy),
    }


def _coerce_date(raw_value: Any) -> date | None:
    if raw_value is None:
        return None
    if isinstance(raw_value, date) and not isinstance(raw_value, datetime):
        return raw_value
    if isinstance(raw_value, datetime):
        return raw_value.date()
    if isinstance(raw_value, str):
        return date.fromisoformat(raw_value)
    raise ValueError(f"Unsupported date value: {raw_value!r}")


def _premium_per_share(contract: dict[str, Any]) -> float | None:
    for key in ("premium_per_share", "mark_price", "mid_price"):
        value = contract.get(key)
        if value is not None:
            return round(float(value), 4)

    bid = contract.get("bid_price")
    ask = contract.get("ask_price")
    if bid is not None and ask is not None:
        return round((float(bid) + float(ask)) / 2.0, 4)
    if bid is not None:
        return round(float(bid), 4)
    if ask is not None:
        return round(float(ask), 4)
    return None


def _score_candidate(
    days_to_expiry: int,
    otm_pct: float,
    premium_per_share: float,
    policy: CoveredCallPolicy,
) -> tuple[float, float, float]:
    return (
        abs(days_to_expiry - policy.target_dte_days),
        abs(otm_pct - policy.target_otm_pct),
        -premium_per_share,
    )


def select_covered_call_candidate(
    position: dict[str, Any],
    option_chain: list[dict[str, Any]],
    policy: CoveredCallPolicy | None = None,
    as_of: date | None = None,
) -> dict[str, Any] | None:
    policy = policy or CoveredCallPolicy()
    as_of = as_of or date.today()
    underlying_price = _extract_underlying_price(position)

    best_candidate: dict[str, Any] | None = None
    best_score: tuple[float, float, float] | None = None

    for contract in option_chain:
        expiration_date = _coerce_date(contract.get("expiration_date"))
        if expiration_date is None:
            continue

        days_to_expiry = (expiration_date - as_of).days
        strike_price = float(contract["strike_price"])
        premium_per_share = _premium_per_share(contract)
        if premium_per_share is None:
            continue

        otm_pct = (strike_price - underlying_price) / underlying_price
        if days_to_expiry < policy.target_dte_min or days_to_expiry > policy.target_dte_max:
            continue
        if strike_price <= underlying_price:
            continue
        if otm_pct < policy.min_otm_pct or otm_pct > policy.max_otm_pct:
            continue
        if premium_per_share < policy.min_premium_per_share:
            continue

        normalized = {
            **contract,
            "expiration_date": expiration_date.isoformat(),
            "days_to_expiry": days_to_expiry,
            "strike_price": round(strike_price, 4),
            "premium_per_share": round(premium_per_share, 4),
            "otm_pct": round(otm_pct, 4),
            "source": contract.get("source", "unspecified"),
        }
        score = _score_candidate(days_to_expiry, otm_pct, premium_per_share, policy)
        if best_score is None or score < best_score:
            best_candidate = normalized
            best_score = score

    return best_candidate


def build_covered_call_plan(
    position: dict[str, Any],
    option_chain: list[dict[str, Any]],
    policy: CoveredCallPolicy | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    policy = policy or CoveredCallPolicy()
    shares_held = _position_share_count(position)
    contract_count = floor(shares_held / policy.min_shares_per_contract)
    shares_reserved = contract_count * policy.min_shares_per_contract
    uncovered_shares = shares_held - shares_reserved

    base_plan = {
        "status": "blocked",
        "execution_status": "planning_only",
        "symbol": position.get("symbol"),
        "shares_held": shares_held,
        "contract_count": contract_count,
        "shares_reserved": shares_reserved,
        "uncovered_shares": uncovered_shares,
        "candidate": None,
        "estimated_total_premium": 0.0,
        "policy": asdict(policy),
    }

    if contract_count <= 0:
        return {
            **base_plan,
            "reason": "position is not eligible for a covered call yet; requires at least 100 long shares",
        }

    candidate = select_covered_call_candidate(position, option_chain, policy=policy, as_of=as_of)
    if candidate is None:
        return {
            **base_plan,
            "reason": "no option contracts matched the covered-call policy",
        }

    estimated_total_premium = round(candidate["premium_per_share"] * shares_reserved, 2)
    return {
        **base_plan,
        "status": "planned",
        "reason": "covered-call plan available",
        "candidate": candidate,
        "estimated_total_premium": estimated_total_premium,
    }


def build_live_covered_call_plan(
    position: dict[str, Any],
    *,
    alpaca_client: Any,
    policy: CoveredCallPolicy | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    policy = policy or CoveredCallPolicy()
    plan = build_covered_call_plan(position, [], policy=policy, as_of=as_of)
    plan["chain_fetch_status"] = "skipped"
    plan["chain_source"] = None
    plan["chain_feed"] = None
    plan["contracts_considered"] = 0

    if plan["contract_count"] <= 0:
        return plan

    chain_result = alpaca_client.get_live_option_chain(
        position.get("symbol"),
        policy=policy,
        as_of=as_of or date.today(),
    )
    plan["chain_fetch_status"] = chain_result.get("status", "unknown")
    plan["chain_source"] = chain_result.get("source")
    plan["chain_feed"] = chain_result.get("feed")
    plan["contracts_considered"] = len(chain_result.get("contracts", []))

    if chain_result.get("status") != "ok":
        plan["reason"] = f"live option chain unavailable: {chain_result.get('reason', 'unknown blocker')}"
        return plan

    return {
        **build_covered_call_plan(
            position,
            chain_result.get("contracts", []),
            policy=policy,
            as_of=as_of,
        ),
        "chain_fetch_status": chain_result.get("status", "ok"),
        "chain_source": chain_result.get("source"),
        "chain_feed": chain_result.get("feed"),
        "contracts_considered": len(chain_result.get("contracts", [])),
    }


def plan_live_covered_calls_for_positions(
    positions: list[dict[str, Any]],
    *,
    alpaca_client: Any,
    policy: CoveredCallPolicy | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    policy = policy or CoveredCallPolicy()
    readiness = summarize_covered_call_readiness(positions, policy=policy)
    plans = [
        build_live_covered_call_plan(
            position,
            alpaca_client=alpaca_client,
            policy=policy,
            as_of=as_of,
        )
        for position in positions
    ]
    return {
        "status": "planned" if any(plan["status"] == "planned" for plan in plans) else "blocked",
        "readiness": readiness,
        "plans": plans,
        "execution_status": "planning_only",
        "live_chain_source": "alpaca_option_chain",
    }


def submit_live_covered_call_order(
    position: dict[str, Any],
    *,
    alpaca_client: Any,
    plan: dict[str, Any] | None = None,
    policy: CoveredCallPolicy | None = None,
    market_regime: dict[str, Any] | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    submission_plan = plan or build_live_covered_call_plan(
        position,
        alpaca_client=alpaca_client,
        policy=policy,
        as_of=as_of,
    )
    result = {
        "status": "blocked",
        "symbol": position.get("symbol"),
        "submitted": False,
        "order": None,
        "plan": submission_plan,
        "policy": None,
        "broker_mode": getattr(getattr(alpaca_client, "config", None), "alpaca_base_url", None),
    }

    if submission_plan.get("status") != "planned":
        result["reason"] = (
            f"covered-call submission blocked: {submission_plan.get('reason', 'plan is not eligible for submission')}"
        )
        return result

    candidate = submission_plan.get("candidate") or {}
    contract_count = int(submission_plan.get("contract_count", 0))
    shares_held = int(submission_plan.get("shares_held", 0))
    shares_reserved = int(submission_plan.get("shares_reserved", 0))

    if contract_count <= 0 or shares_reserved <= 0 or shares_held < shares_reserved:
        result["reason"] = (
            "covered-call submission blocked: eligible long shares are insufficient for the planned contract count"
        )
        return result

    if not candidate.get("symbol"):
        result["reason"] = "covered-call submission blocked: planned candidate contract is missing"
        return result

    policy_context = build_policy_context(positions=[position], market_regime=market_regime)
    strategy_policy = StrategyPolicy.from_context(policy_context)
    policy_decision = strategy_policy.allow_covered_call(str(position.get("symbol", "")))
    result["policy"] = policy_decision.to_dict()
    if not policy_decision.allowed:
        result["reason"] = f"covered-call submission blocked by strategy policy: {policy_decision.reason}"
        return result

    submitter = getattr(alpaca_client, "submit_covered_call_order", None)
    if submitter is None:
        result["reason"] = (
            "covered-call submission blocked: Alpaca covered-call submission is unavailable with the current client/repo constraints"
        )
        return result

    order = submitter(submission_plan)
    return {
        **result,
        "status": "submitted",
        "submitted": True,
        "order": order,
        "reason": "covered-call order submitted",
    }



def submit_live_covered_call_for_symbol(
    *,
    alpaca_client: Any,
    symbol: str,
    positions: list[dict[str, Any]] | None = None,
    policy: CoveredCallPolicy | None = None,
    market_regime: dict[str, Any] | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    positions = positions if positions is not None else alpaca_client.get_positions()
    normalized_symbol = symbol.upper()
    for position in positions:
        if str(position.get("symbol", "")).upper() == normalized_symbol:
            return submit_live_covered_call_order(
                position,
                alpaca_client=alpaca_client,
                policy=policy,
                market_regime=market_regime,
                as_of=as_of,
            )

    return {
        "status": "blocked",
        "symbol": normalized_symbol,
        "submitted": False,
        "order": None,
        "plan": None,
        "reason": f"covered-call submission blocked: no open stock position found for {normalized_symbol}",
        "broker_mode": getattr(getattr(alpaca_client, "config", None), "alpaca_base_url", None),
    }



def plan_covered_calls_for_positions(
    positions: list[dict[str, Any]],
    option_chains_by_symbol: dict[str, list[dict[str, Any]]],
    policy: CoveredCallPolicy | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    policy = policy or CoveredCallPolicy()
    readiness = summarize_covered_call_readiness(positions, policy=policy)
    plans = []

    for position in positions:
        symbol = position.get("symbol")
        option_chain = option_chains_by_symbol.get(symbol, [])
        plans.append(build_covered_call_plan(position, option_chain, policy=policy, as_of=as_of))

    return {
        "status": "planned" if any(plan["status"] == "planned" for plan in plans) else "blocked",
        "readiness": readiness,
        "plans": plans,
        "execution_status": "planning_only",
    }


def inspect_live_covered_calls(
    *,
    alpaca_client: Any,
    positions: list[dict[str, Any]] | None = None,
    policy: CoveredCallPolicy | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    positions = positions if positions is not None else alpaca_client.get_positions()
    return plan_live_covered_calls_for_positions(
        positions,
        alpaca_client=alpaca_client,
        policy=policy,
        as_of=as_of,
    )


if __name__ == "__main__":
    import argparse
    import json

    from trading_agent.alpaca_client import AlpacaClient
    from trading_agent.config import load_config

    parser = argparse.ArgumentParser(description="Covered-call planning and submission")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("inspect", help="Inspect live covered-call plans")

    submit_parser = subparsers.add_parser("submit", help="Attempt covered-call submission for one symbol")
    submit_parser.add_argument("--symbol", required=True, help="Underlying stock symbol to submit against")

    args = parser.parse_args()

    client = AlpacaClient(load_config())
    if args.command == "submit":
        payload = submit_live_covered_call_for_symbol(alpaca_client=client, symbol=args.symbol)
    else:
        payload = inspect_live_covered_calls(alpaca_client=client)

    print(json.dumps(payload, indent=2))
