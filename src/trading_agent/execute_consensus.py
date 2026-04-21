import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from trading_agent.alpaca_client import AlpacaClient
from trading_agent.config import load_config
from trading_agent.db import TradeDB
from trading_agent.decision_journal import write_decision_entry
from trading_agent.deployment_buckets import theme_bucket_for_symbol
from trading_agent.execution.broker_submit import (
    resolve_order_notional,
    resolve_sell_qty as _resolve_sell_qty,
    submit_covered_call_signal,
    submit_option_signal,
    submit_signal_order,
)
from trading_agent.execution.guards import (
    ensure_buy_risk_allowed,
    ensure_cycle_risk_allowed,
    ensure_market_open,
    ensure_policy_allows_action,
    validate_execution_guardrails,
)
from trading_agent.execution.result_writer import (
    build_execution_result,
    mark_signal_executed,
    record_execution_result,
)
from trading_agent.execution.signal_consumer import (
    load_signal_for_execution,
    load_signal_payload,
    resolve_signal_path,
)
from trading_agent.experiment import is_swing_experiment_mode
from trading_agent.notifier import format_trade_alert, notify
from trading_agent.policy import StrategyPolicy, build_policy_context
from trading_agent.policy_constants import (
    TRAILING_STOP_CONFIDENCE_TIGHTEN_AT,
    TRAILING_STOP_PCT_DEFAULT,
    TRAILING_STOP_PCT_TIGHT,
    TRAILING_STOP_PCT_WIDE,
)
from trading_agent.risk import pre_trade_check, post_cycle_check
from trading_agent.scorekeeper import Scorekeeper

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


_WIDE_TRAIL_BUCKETS = frozenset({"bonds", "gold"})


def _trail_pct_for_signal(payload: dict[str, Any]) -> float:
    """Pick the trailing-stop width for a BUY fill from the normal debate path.

    Mirrors `force_deploy._trail_pct_for` so both deployment paths use the
    same widths. Wide for low-vol deployment assets, tight for high-conviction
    picks, default otherwise.
    """
    symbol = str(payload.get("symbol") or "").upper()
    bucket = str(payload.get("deployment_bucket") or theme_bucket_for_symbol(symbol) or "")
    if bucket in _WIDE_TRAIL_BUCKETS:
        return TRAILING_STOP_PCT_WIDE
    confidence = float(payload.get("confidence") or 0.0)
    if confidence >= TRAILING_STOP_CONFIDENCE_TIGHTEN_AT:
        return TRAILING_STOP_PCT_TIGHT
    return TRAILING_STOP_PCT_DEFAULT


def _attach_trailing_stop_after_buy(
    *,
    client: Any,
    payload: dict[str, Any],
    order: dict[str, Any],
) -> dict[str, Any]:
    """Best-effort trailing-stop attachment after a successful BUY.

    Never raises. The buy already happened; failing to attach a stop must not
    surface as an execution error. Defers when the broker response doesn't
    carry filled qty yet (typical for fractional notional buys at submit time).
    """
    trail_pct = _trail_pct_for_signal(payload)
    filled_qty = order.get("qty") or order.get("filled_qty")
    if not filled_qty:
        logger.info(
            "Trailing stop deferred for %s: filled qty unknown at submit time",
            payload.get("symbol"),
        )
        return {
            "attached": False,
            "deferred_reason": "no_filled_qty_yet",
            "trail_pct": trail_pct,
        }
    try:
        trailing_stop = client.submit_trailing_stop(
            symbol=payload["symbol"],
            qty=float(filled_qty),
            trail_percent=trail_pct,
        )
        return {
            "attached": True,
            "trail_pct": trail_pct,
            "trailing_stop": trailing_stop,
        }
    except Exception as exc:
        logger.exception(
            "Failed to attach trailing stop for %s after buy fill: %s",
            payload.get("symbol"),
            exc,
        )
        return {
            "attached": False,
            "trail_pct": trail_pct,
            "error": str(exc),
        }


def _log_refusal_to_scorekeeper(signal_id: str | None, refusal_code: str | None) -> None:
    """Best-effort refusal write. Never raises — scorekeeper availability must
    not block the execute path, which is itself a safety gate.
    """
    if not signal_id or not refusal_code:
        return
    try:
        scorekeeper = Scorekeeper()
        try:
            scorekeeper.mark_refused(signal_id, refusal_code)
        finally:
            scorekeeper.close()
    except Exception as exc:
        logger.warning("Could not log refusal to scorekeeper: %s", exc)



def _persist_refusal_artifact(signal: dict[str, Any], refusal: dict[str, Any], *, artifact_root: Path | None = None) -> None:
    execution_result = build_execution_result(
        signal,
        executable=False,
        block_reason=(
            f"Signal expired: {refusal['reason']}" if refusal.get("refusal_code") == "expired" else refusal["reason"]
        ),
        order_submitted=False,
        broker_order_id=None,
        notes=[refusal.get("refusal_code")],
    )
    record_execution_result(execution_result, artifact_root=artifact_root)



def _refuse_execution(
    payload: dict[str, Any],
    *,
    status: str,
    reason: str,
    code: str,
    artifact_root: Path | None = None,
    extras: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status": status,
        "reason": reason,
        "refusal_code": code,
        "signal_id": payload.get("signal_id"),
        "mode": payload.get("decision_window"),
    }
    if extras:
        result.update(extras)
    _log_refusal_to_scorekeeper(payload.get("signal_id"), code)
    _persist_refusal_artifact(payload, result, artifact_root=artifact_root)
    return result



def execute_consensus_trade(
    signal_path: Path | None = None,
    *,
    expected_mode: str | None = None,
    now: datetime | None = None,
    artifact_root: Path | None = None,
) -> dict:
    preflight = load_signal_for_execution(
        signal_path,
        expected_mode=expected_mode,
        now=now,
        artifact_root=artifact_root,
    )
    payload = preflight["signal"]
    resolved_signal_path = preflight["signal_path"]

    if not preflight["ok"]:
        logger.info("Signal execution skipped: %s", preflight["reason"])
        _log_refusal_to_scorekeeper(preflight.get("signal_id"), preflight.get("refusal_code"))
        _persist_refusal_artifact(payload, preflight, artifact_root=artifact_root)
        return preflight

    config = load_config()
    client = AlpacaClient(config)
    db = TradeDB(config.db_path)

    try:
        allow_market_closed = os.environ.get("TRADING_ALLOW_MARKET_CLOSED", "").strip().lower() in ("1", "true", "yes")
        if allow_market_closed:
            logger.warning(
                "TRADING_ALLOW_MARKET_CLOSED=1 — bypassing market-hours guard. "
                "Orders submitted after hours are queued by Alpaca for next open. "
                "This should never be set in live trading."
            )
        else:
            market_guard = ensure_market_open(client, payload)
            if market_guard is not None:
                logger.info(market_guard["reason"])
                return _refuse_execution(
                    payload,
                    status=market_guard["status"],
                    reason=market_guard["reason"],
                    code=market_guard["refusal_code"],
                    artifact_root=artifact_root,
                )

        account = client.get_account()
        equity = account["equity"]
        cash = account["cash"]
        positions = client.get_positions()
        position_summary = f"positions={len(positions)} cash={cash} equity={equity}"
        policy_context = build_policy_context(positions=positions)
        strategy_policy = StrategyPolicy.from_context(policy_context)

        today_pnl = db.get_today_pnl()
        db.log_snapshot(
            equity=equity,
            cash=cash,
            num_positions=len(positions),
            daily_pnl=today_pnl,
        )

        starting_equity = db.get_starting_equity() or equity
        consecutive_losses = db.get_consecutive_losses()
        cycle_risk = post_cycle_check(
            today_pnl=today_pnl,
            week_pnl=today_pnl,
            equity=equity,
            starting_equity=starting_equity,
            consecutive_losses=consecutive_losses,
            config=config,
        )
        cycle_guard = ensure_cycle_risk_allowed(cycle_risk, payload)
        if cycle_guard is not None:
            msg = f"RISK KILL SWITCH: {cycle_risk.reason}"
            logger.warning(msg)
            db.log_risk_event("kill_switch", cycle_risk.reason, "halted_trading")
            notify(msg, config)
            return _refuse_execution(
                payload,
                status=cycle_guard["status"],
                reason=cycle_guard["reason"],
                code=cycle_guard["refusal_code"],
                artifact_root=artifact_root,
            )

        symbol = payload["symbol"]
        action = payload["action"]
        trade_expression = payload.get("trade_expression") or {}
        option_expression = str(trade_expression.get("asset_class") or "").lower() == "option"

        if action == "covered_call":
            cc_result = submit_covered_call_signal(alpaca_client=client, signal=payload, positions=positions)
            if cc_result.get("status") != "submitted":
                reason = cc_result.get("reason", "covered-call submission blocked")
                logger.warning("Covered-call submission blocked: %s", reason)
                db.log_risk_event("trade_blocked", reason, "covered_call_rejected")
                notify(f"Covered-call blocked: {reason}", config)
                return _refuse_execution(
                    payload,
                    status="blocked",
                    reason=reason,
                    code="covered_call_blocked",
                    artifact_root=artifact_root,
                    extras={"covered_call": cc_result},
                )
            order = cc_result.get("order") or {}
            order_id = str(order.get("id") or order.get("order_id") or "covered_call_submitted")
            mark_signal_executed(resolved_signal_path, payload, status="submitted")
            logger.info("Covered-call order submitted for %s (id=%s)", symbol, order_id)
            notify(f"Covered-call submitted for {symbol}", config)
            execution_result = build_execution_result(
                payload,
                executable=True,
                block_reason=None,
                order_submitted=True,
                broker_order_id=order_id,
                position_snapshot_summary=position_summary,
                notes=["covered_call_submitted"],
            )
            record_execution_result(execution_result, artifact_root=artifact_root)
            return {
                "status": "submitted",
                "order_id": order_id,
                "signal_id": payload.get("signal_id"),
                "mode": payload.get("decision_window"),
                "symbol": symbol,
                "side": "covered_call",
                "covered_call": cc_result,
            }

        if option_expression:
            if not config.is_paper:
                reason = "option execution is limited to paper accounts; refusing non-paper order submission"
                logger.warning(reason)
                db.log_risk_event("trade_blocked", reason, "option_live_blocked")
                notify(f"Options trade blocked: {reason}", config)
                return _refuse_execution(
                    payload,
                    status="blocked",
                    reason=reason,
                    code="options_paper_only",
                    artifact_root=artifact_root,
                    extras={"trade_expression": trade_expression},
                )
            if not is_swing_experiment_mode():
                reason = "option execution is only enabled in swing experiment mode"
                logger.warning(reason)
                db.log_risk_event("trade_blocked", reason, "option_experiment_blocked")
                notify(f"Options trade blocked: {reason}", config)
                return _refuse_execution(
                    payload,
                    status="blocked",
                    reason=reason,
                    code="options_experiment_only",
                    artifact_root=artifact_root,
                    extras={"trade_expression": trade_expression},
                )
            if action != "buy":
                reason = f"unsupported option action for execution: {action}; only buy-to-open long calls are supported"
                logger.warning(reason)
                db.log_risk_event("trade_blocked", reason, "option_action_blocked")
                notify(f"Options trade blocked: {reason}", config)
                return _refuse_execution(
                    payload,
                    status="blocked",
                    reason=reason,
                    code="unsupported_option_action",
                    artifact_root=artifact_root,
                    extras={"trade_expression": trade_expression},
                )

            policy_decision = strategy_policy.allow_defined_risk_option_buy(symbol, trade_expression)
            policy_guard = ensure_policy_allows_action(policy_decision, payload)
            if policy_guard is not None:
                msg = f"Trade blocked by strategy policy: {policy_decision.reason}"
                logger.warning(msg)
                db.log_risk_event("trade_blocked", policy_decision.reason, "policy_rejected")
                notify(msg, config)
                return _refuse_execution(
                    payload,
                    status=policy_guard["status"],
                    reason=policy_guard["reason"],
                    code=policy_guard["refusal_code"],
                    artifact_root=artifact_root,
                    extras={"policy": policy_guard["policy"]},
                )

            option_budget = resolve_order_notional(payload, equity)
            pre_check = pre_trade_check(
                order_value=option_budget,
                equity=equity,
                cash=cash,
                day_trade_count=account["daytrade_count"],
                config=config,
            )
            buy_risk_guard = ensure_buy_risk_allowed(pre_check, payload, policy_decision)
            if buy_risk_guard is not None:
                msg = f"Trade blocked by risk check: {pre_check.reason}"
                logger.warning(msg)
                db.log_risk_event("trade_blocked", pre_check.reason, "order_rejected")
                notify(msg, config)
                return _refuse_execution(
                    payload,
                    status=buy_risk_guard["status"],
                    reason=buy_risk_guard["reason"],
                    code=buy_risk_guard["refusal_code"],
                    artifact_root=artifact_root,
                    extras={"policy": buy_risk_guard["policy"]},
                )

            option_result = submit_option_signal(client=client, signal=payload, equity=equity)
            if option_result.get("status") != "submitted":
                reason = option_result.get("reason", "option submission blocked")
                logger.warning("Options submission blocked: %s", reason)
                db.log_risk_event("trade_blocked", reason, "option_order_rejected")
                notify(f"Options trade blocked: {reason}", config)
                return _refuse_execution(
                    payload,
                    status="blocked",
                    reason=reason,
                    code="options_execution_blocked",
                    artifact_root=artifact_root,
                    extras={"policy": policy_decision.to_dict(), "options": option_result},
                )

            order = option_result.get("order") or {}
            plan = option_result.get("plan") or {}
            candidate = plan.get("candidate") or {}
            order_id = str(order.get("id") or order.get("order_id") or "option_order_submitted")
            reasoning = (
                f"{payload['risk_summary']} | long_call {candidate.get('symbol')} x{plan.get('contract_count')} "
                f"limit {candidate.get('limit_price')}"
            )
            db.log_trade(
                symbol=str(candidate.get("symbol") or symbol),
                side="buy_to_open",
                qty=order.get("qty"),
                notional=str(plan.get("estimated_total_debit")) if plan.get("estimated_total_debit") is not None else None,
                price=order.get("limit_price"),
                order_id=order_id,
                strategy="debate_consensus_options",
                reasoning=reasoning,
                status=order.get("status", "submitted"),
                signal_id=payload.get("signal_id"),
            )
            option_alert = (
                f"{'[PAPER]' if config.is_paper else '[LIVE]'} BUY_TO_OPEN {order.get('qty')} contract(s) {candidate.get('symbol')} "
                f"for {symbol} @ limit ${candidate.get('limit_price')}\n"
                f"Reason: {payload['risk_summary']}\n"
                f"Budget: ${plan.get('max_debit')} | Est. debit: ${plan.get('estimated_total_debit')} | "
                f"Portfolio: ${equity:.2f} equity | {len(positions)} positions"
            )
            notify(option_alert, config)
            mark_signal_executed(resolved_signal_path, payload, status="submitted")
            execution_result = build_execution_result(
                payload,
                executable=True,
                block_reason=None,
                order_submitted=True,
                broker_order_id=order_id,
                position_snapshot_summary=position_summary,
                notes=[order.get("status", "submitted"), "option_long_call_submitted"],
            )
            record_execution_result(execution_result, artifact_root=artifact_root)
            logger.info("Option signal order %s submitted: %s", order_id, order.get("status"))
            return {
                "status": "submitted",
                "order_id": order_id,
                "signal_id": payload.get("signal_id"),
                "mode": payload.get("decision_window"),
                "symbol": symbol,
                "side": "buy_to_open",
                "qty": float(order["qty"]) if order.get("qty") is not None else None,
                "notional": float(plan["estimated_total_debit"]) if plan.get("estimated_total_debit") is not None else None,
                "policy": policy_decision.to_dict(),
                "options": option_result,
            }

        if action == "buy":
            policy_decision = strategy_policy.allow_stock_buy(symbol)
        elif action == "sell":
            policy_decision = strategy_policy.allow_stock_sell(symbol)
        else:
            raise ValueError(f"Unsupported trade action: {action}")

        policy_guard = ensure_policy_allows_action(policy_decision, payload)
        if policy_guard is not None:
            msg = f"Trade blocked by strategy policy: {policy_decision.reason}"
            logger.warning(msg)
            db.log_risk_event("trade_blocked", policy_decision.reason, "policy_rejected")
            notify(msg, config)
            return _refuse_execution(
                payload,
                status=policy_guard["status"],
                reason=policy_guard["reason"],
                code=policy_guard["refusal_code"],
                artifact_root=artifact_root,
                extras={"policy": policy_guard["policy"]},
            )

        if action == "buy":
            notional = resolve_order_notional(payload, equity)
            pre_check = pre_trade_check(
                order_value=notional,
                equity=equity,
                cash=cash,
                day_trade_count=account["daytrade_count"],
                config=config,
            )
            buy_risk_guard = ensure_buy_risk_allowed(pre_check, payload, policy_decision)
            if buy_risk_guard is not None:
                msg = f"Trade blocked by risk check: {pre_check.reason}"
                logger.warning(msg)
                db.log_risk_event("trade_blocked", pre_check.reason, "order_rejected")
                notify(msg, config)
                return _refuse_execution(
                    payload,
                    status=buy_risk_guard["status"],
                    reason=buy_risk_guard["reason"],
                    code=buy_risk_guard["refusal_code"],
                    artifact_root=artifact_root,
                    extras={"policy": buy_risk_guard["policy"]},
                )
        elif action == "sell":
            try:
                _resolve_sell_qty(payload, positions)
            except ValueError as exc:
                reason = str(exc)
                msg = f"Trade blocked: {reason}"
                logger.warning(msg)
                db.log_risk_event("trade_blocked", reason, "order_rejected")
                notify(msg, config)
                return _refuse_execution(
                    payload,
                    status="blocked",
                    reason=reason,
                    code="no_position_to_sell",
                    artifact_root=artifact_root,
                    extras={"policy": policy_decision.to_dict()},
                )

        submitted = submit_signal_order(client=client, signal=payload, equity=equity, positions=positions)
        order = submitted["order"]
        order_description = submitted["order_description"]

        logger.info("Executing signal trade: %s %s %s", action, order_description, symbol)

        trailing_stop_outcome: dict[str, Any] | None = None
        if action == "buy":
            trailing_stop_outcome = _attach_trailing_stop_after_buy(
                client=client, payload=payload, order=order
            )

        db.log_trade(
            symbol=symbol,
            side=action,
            qty=order.get("qty"),
            notional=order.get("notional"),
            order_id=order["id"],
            strategy="debate_consensus",
            reasoning=payload["risk_summary"],
            status=order["status"],
            signal_id=payload.get("signal_id"),
        )

        alert = format_trade_alert(
            side=action,
            symbol=symbol,
            qty=order.get("qty"),
            notional=order.get("notional"),
            reason=payload["risk_summary"],
            equity=equity,
            num_positions=len(positions),
            is_paper=config.is_paper,
        )
        notify(alert, config)
        mark_signal_executed(resolved_signal_path, payload, status="submitted")
        execution_result = build_execution_result(
            payload,
            executable=True,
            block_reason=None,
            order_submitted=True,
            broker_order_id=order["id"],
            position_snapshot_summary=position_summary,
            notes=[order.get("status", "submitted")],
        )
        record_execution_result(execution_result, artifact_root=artifact_root)
        # Decision journal: record why this trade was taken so the Sunday
        # weekly_synthesis cron can mine patterns. Failure here never blocks
        # the submit path — journaling is advisory, not transactional.
        # Honor artifact_root so test runs don't leak into real data/decisions/.
        write_decision_entry(payload=payload, order=order, project_root=artifact_root)
        result = {
            "status": "submitted",
            "order_id": order["id"],
            "signal_id": payload.get("signal_id"),
            "mode": payload.get("decision_window"),
            "symbol": symbol,
            "side": action,
            "qty": float(order["qty"]) if order.get("qty") is not None else None,
            "notional": float(order["notional"]) if order.get("notional") is not None else None,
            "policy": policy_decision.to_dict(),
        }
        if trailing_stop_outcome is not None:
            result["trailing_stop"] = trailing_stop_outcome
        logger.info("Signal order %s submitted: %s", order["id"], order["status"])
        return result
    finally:
        db.close()


if __name__ == "__main__":
    try:
        args = sys.argv[1:]
        expected_mode = None
        if len(args) >= 2 and args[0] == "--mode":
            expected_mode = args[1]
            args = args[2:]
        # When no explicit path is passed, let the consumer auto-resolve the
        # per-window signal file (latest_signal.<mode>.json) based on
        # expected_mode. Explicit paths override for force-deploy and tests.
        path: Path | None = Path(args[0]) if args else None
        print(json.dumps(execute_consensus_trade(path, expected_mode=expected_mode), indent=2, default=str))
    except Exception as exc:
        logger.exception("Consensus execution failed: %s", exc)
        sys.exit(1)
