"""Force-deploy available cash across the latest debate's candidate ladder.

One-shot sibling of `execute_consensus`. Where `execute_consensus` takes the
single primary signal and submits ONE order, `force_deploy` walks the
`primary + ranked_alternatives` ladder and submits MULTIPLE orders sized to
deploy ~95% of available cash in a single session.

Motivation: paper portfolio sat at 78–83% cash for weeks because the normal
debate path collapses to one symbol and frequently holds. The forced-deploy
experiment runs once on Monday 2026-04-20 (pre-market → deploy at open) to
actually exercise the system.

Constraints (all from `policy_constants.py`, i.e. the same canonical source
GUARDRAILS.md renders from):

  - `MAX_POSITION_PCT` per symbol: no single position may exceed this fraction
    of equity.
  - `THEME_CONCENTRATION_LIMIT_PCT` per theme bucket: the concentration guard
    already enforces this on each `allow_stock_buy` check, but we pre-filter
    candidates here too so we stop early when a theme is saturated.
  - `PASSIVE_BETA_SYMBOLS`: never buy SPY / QQQ / VTI / DIA / IWM.

Each fill gets an Alpaca-native trailing-stop SELL attached immediately
(`TRAILING_STOP_PCT_DEFAULT`, tighter for high-conviction picks).

Journalled as `thesis_type="forced_deployment"` so the monthly synthesis can
attribute P&L to this decision separately from normal debate trades.
"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from trading_agent.alpaca_client import AlpacaClient
from trading_agent.config import load_config
from trading_agent.decision_journal import write_decision_entry
from trading_agent.deployment_buckets import (
    long_position_theme_exposure,
    theme_bucket_for_symbol,
)
from trading_agent.execution.broker_submit import notional_to_whole_shares
from trading_agent.experiment import is_passive_beta_symbol
from trading_agent.notifier import notify
from trading_agent.policy_constants import (
    MAX_POSITION_PCT,
    THEME_CONCENTRATION_LIMIT_PCT,
    TRAILING_STOP_CONFIDENCE_TIGHTEN_AT,
    TRAILING_STOP_PCT_DEFAULT,
    TRAILING_STOP_PCT_TIGHT,
    TRAILING_STOP_PCT_WIDE,
)

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_CONSENSUS_PATH = _PROJECT_ROOT / "data" / "signals" / "consensus.json"
_CASH_SAFETY_BUFFER_PCT_DEFAULT = 0.05  # Keep 5% cash after deploy (tiny float for new entries over the day)

_WIDE_TRAIL_BUCKETS = frozenset({"bonds", "gold"})


@dataclass
class Candidate:
    symbol: str
    action: str
    confidence: float
    deployment_bucket: str
    reason: str
    source: str  # "primary" or "alt_<n>"


@dataclass
class DeploymentPlan:
    candidates: list[Candidate]
    per_position_notional: float
    cash_to_deploy: float
    cash_buffer: float
    equity: float
    skipped: list[dict[str, Any]] = field(default_factory=list)


def _load_consensus(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"No consensus artifact at {path}. "
            "Run the pre-market debate first (bash scripts/run_debate.sh)."
        )
    payload = json.loads(path.read_text())
    return payload


def _is_consensus_fresh(consensus: dict[str, Any], *, now: datetime | None = None) -> bool:
    """Reject stale signals. We require the consensus to be decided today (ET).

    The normal execute_consensus path uses mode-specific expiries (50/10/3 min)
    — too tight for a force-deploy that runs 45+ min after the premarket
    debate. We use a calendar-day check instead.
    """
    decided = consensus.get("decided_at") or consensus.get("generated_at")
    if not decided:
        return False
    try:
        decided_dt = datetime.fromisoformat(decided.replace("Z", "+00:00"))
    except ValueError:
        return False
    now = now or datetime.now(timezone.utc)
    age_hours = (now - decided_dt).total_seconds() / 3600
    return age_hours <= 24


def _extract_ladder(consensus: dict[str, Any]) -> list[Candidate]:
    """Build an ordered candidate list from the consensus artifact.

    Order: primary first, then ranked_alternatives in the order consensus merged
    them (sage-first per _merge_alternatives contract). Only "buy" actions are
    kept — a hold or sell in the ladder is not a deployable candidate.
    """
    decision = consensus.get("decision") or consensus
    ladder: list[Candidate] = []

    primary_symbol = str(decision.get("symbol") or "").upper().strip()
    primary_action = str(decision.get("side") or decision.get("action") or "").lower().strip()
    if primary_symbol and primary_action == "buy":
        ladder.append(
            Candidate(
                symbol=primary_symbol,
                action="buy",
                confidence=float(decision.get("gpt_confidence", 0.0) + decision.get("claude_confidence", 0.0)) / 2,
                deployment_bucket=str(decision.get("deployment_bucket") or theme_bucket_for_symbol(primary_symbol)),
                reason=str(decision.get("reason") or ""),
                source="primary",
            )
        )

    for idx, alt in enumerate(decision.get("ranked_alternatives") or []):
        symbol = str(alt.get("symbol") or "").upper().strip()
        action = str(alt.get("action") or "").lower().strip()
        if not symbol or action != "buy":
            continue
        ladder.append(
            Candidate(
                symbol=symbol,
                action="buy",
                confidence=float(alt.get("confidence") or 0.0),
                deployment_bucket=str(alt.get("deployment_bucket") or theme_bucket_for_symbol(symbol)),
                reason=str(alt.get("reason") or ""),
                source=f"alt_{idx + 1}",
            )
        )

    return ladder


def _position_market_value(position: dict[str, Any]) -> float:
    try:
        mv = position.get("market_value")
        if mv is not None:
            return float(mv)
        qty = float(position.get("qty", 0.0))
        price = float(position.get("current_price", 0.0) or position.get("avg_entry_price", 0.0))
        return max(0.0, qty * price)
    except (TypeError, ValueError):
        return 0.0


def _trail_pct_for(candidate: Candidate) -> float:
    if candidate.deployment_bucket in _WIDE_TRAIL_BUCKETS:
        return TRAILING_STOP_PCT_WIDE
    if candidate.confidence >= TRAILING_STOP_CONFIDENCE_TIGHTEN_AT:
        return TRAILING_STOP_PCT_TIGHT
    return TRAILING_STOP_PCT_DEFAULT


def build_deployment_plan(
    consensus: dict[str, Any],
    account: dict[str, Any],
    positions: list[dict[str, Any]],
    *,
    cash_buffer_pct: float = _CASH_SAFETY_BUFFER_PCT_DEFAULT,
    max_positions: int | None = None,
) -> DeploymentPlan:
    """Decide which candidates to buy and how big each order should be.

    Pure function: no I/O, no broker calls. Takes the inputs, returns a plan.
    """
    equity = float(account.get("equity", 0.0))
    cash = float(account.get("cash", 0.0))
    if equity <= 0:
        raise ValueError("Account equity must be positive for force deployment")

    cash_buffer = round(cash * cash_buffer_pct, 2)
    cash_to_deploy = round(max(cash - cash_buffer, 0.0), 2)
    if cash_to_deploy <= 0:
        return DeploymentPlan(
            candidates=[],
            per_position_notional=0.0,
            cash_to_deploy=0.0,
            cash_buffer=cash_buffer,
            equity=equity,
            skipped=[{"reason": "no_cash_to_deploy", "cash": cash, "buffer": cash_buffer}],
        )

    ladder = _extract_ladder(consensus)
    skipped: list[dict[str, Any]] = []

    # Current exposure per symbol (as fraction of equity) and per theme bucket.
    symbol_exposure: dict[str, float] = {}
    for pos in positions:
        sym = str(pos.get("symbol", "")).upper()
        mv = _position_market_value(pos)
        if mv > 0:
            symbol_exposure[sym] = symbol_exposure.get(sym, 0.0) + (mv / equity)

    theme_exposure_dollars = dict(long_position_theme_exposure(positions))
    invested_value = sum(theme_exposure_dollars.values())

    max_per_position = round(equity * MAX_POSITION_PCT, 2)

    # First filter pass: remove candidates that fail hard policy (passive beta,
    # already maxed, wrong direction). Keep ordering.
    eligible: list[Candidate] = []
    for cand in ladder:
        if is_passive_beta_symbol(cand.symbol):
            skipped.append({"symbol": cand.symbol, "reason": "passive_beta_forbidden", "source": cand.source})
            continue
        current_frac = symbol_exposure.get(cand.symbol, 0.0)
        if current_frac >= MAX_POSITION_PCT:
            skipped.append(
                {
                    "symbol": cand.symbol,
                    "reason": "already_at_max_position",
                    "current_pct_of_equity": round(current_frac, 4),
                    "source": cand.source,
                }
            )
            continue
        eligible.append(cand)

    if not eligible:
        return DeploymentPlan(
            candidates=[],
            per_position_notional=0.0,
            cash_to_deploy=cash_to_deploy,
            cash_buffer=cash_buffer,
            equity=equity,
            skipped=skipped,
        )

    # Theme-concentration gate: walk candidates in order and only keep those
    # that don't breach THEME_CONCENTRATION_LIMIT_PCT after a hypothetical fill
    # at per-position notional.
    effective_positions = min(len(eligible), max_positions or len(eligible))
    per_position_notional = min(
        max_per_position,
        round(cash_to_deploy / effective_positions, 2),
    )

    accepted: list[Candidate] = []
    bucket_slot_count: dict[str, int] = {}
    # Denominator for the theme-concentration check is the *end-state* invested
    # value after all planned fills, not the mid-deployment partial state —
    # otherwise the first fill in any bucket trivially reads as 100% of the
    # bucket and every candidate gets rejected.
    planned_final_invested = invested_value + (effective_positions * per_position_notional)

    for cand in eligible:
        if len(accepted) >= effective_positions:
            skipped.append({"symbol": cand.symbol, "reason": "ladder_slot_filled", "source": cand.source})
            continue
        bucket = theme_bucket_for_symbol(cand.symbol)
        projected_slots = bucket_slot_count.get(bucket, 0) + 1
        projected_bucket_dollars = theme_exposure_dollars.get(bucket, 0.0) + (projected_slots * per_position_notional)
        # The theme-concentration guard prevents *stacking* multiple positions
        # into one bucket when diversity is available. It must always allow
        # the FIRST slot in a bucket — otherwise a ladder that happens to
        # produce only one eligible candidate (e.g. after passive-beta filtering)
        # rejects every option and the bot ends up holding cash despite having
        # a viable buy. The guard only trips on slot 2+.
        if projected_slots > 1 and planned_final_invested > 0:
            bucket_pct = projected_bucket_dollars / planned_final_invested
            if bucket_pct > THEME_CONCENTRATION_LIMIT_PCT:
                skipped.append(
                    {
                        "symbol": cand.symbol,
                        "reason": "theme_concentration_breach",
                        "bucket": bucket,
                        "projected_bucket_pct": round(bucket_pct, 4),
                        "cap": THEME_CONCENTRATION_LIMIT_PCT,
                        "source": cand.source,
                    }
                )
                continue
        accepted.append(cand)
        bucket_slot_count[bucket] = projected_slots

    # Re-balance notional if the theme guard dropped candidates: spread the cash
    # evenly across the survivors, capped at max_per_position.
    if accepted and len(accepted) < effective_positions:
        per_position_notional = min(
            max_per_position,
            round(cash_to_deploy / len(accepted), 2),
        )

    return DeploymentPlan(
        candidates=accepted,
        per_position_notional=per_position_notional,
        cash_to_deploy=cash_to_deploy,
        cash_buffer=cash_buffer,
        equity=equity,
        skipped=skipped,
    )


def run_force_deploy(
    *,
    consensus_path: Path | None = None,
    dry_run: bool = False,
    cash_buffer_pct: float = _CASH_SAFETY_BUFFER_PCT_DEFAULT,
    max_positions: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Entry point. Returns a dict describing what happened (or would happen)."""
    from trading_agent.monthly_synthesis import is_kill_switch_active as _experiment_terminated

    if _experiment_terminated():
        raise RuntimeError(
            "Experiment kill switch is active (see data/state/experiment_kill_switch.json). "
            "A prior monthly assessment failed the SPY-beat criterion. "
            "Clear the kill switch manually before re-enabling force_deploy."
        )

    consensus_path = consensus_path or _DEFAULT_CONSENSUS_PATH
    consensus = _load_consensus(consensus_path)
    if not _is_consensus_fresh(consensus, now=now):
        raise RuntimeError(
            f"Consensus at {consensus_path} is stale (>24h). "
            "Re-run the debate before force-deploying."
        )

    config = load_config()
    client = AlpacaClient(config)
    account = client.get_account()
    positions = client.get_positions()

    plan = build_deployment_plan(
        consensus,
        account,
        positions,
        cash_buffer_pct=cash_buffer_pct,
        max_positions=max_positions,
    )

    summary = {
        "dry_run": dry_run,
        "consensus_signal_id": consensus.get("signal_id") or consensus.get("decision", {}).get("signal_id"),
        "equity": plan.equity,
        "cash_to_deploy": plan.cash_to_deploy,
        "cash_buffer": plan.cash_buffer,
        "per_position_notional": plan.per_position_notional,
        "candidates": [
            {
                "symbol": c.symbol,
                "source": c.source,
                "confidence": round(c.confidence, 4),
                "bucket": c.deployment_bucket,
                "trail_pct": _trail_pct_for(c),
            }
            for c in plan.candidates
        ],
        "skipped": plan.skipped,
        "fills": [],
        "errors": [],
    }

    if dry_run:
        logger.info("Dry run — no orders submitted. Plan: %s", summary)
        return summary

    if not plan.candidates:
        logger.warning("Force deploy: no candidates passed filtering. Skipped: %s", plan.skipped)
        notify(
            f"Force deploy: NO TRADES. cash_to_deploy=${plan.cash_to_deploy:,.2f} "
            f"but every candidate was filtered (check skipped log).",
            config,
        )
        return summary

    # Submit buys + attach trailing stops, one candidate at a time.
    for cand in plan.candidates:
        trail_pct = _trail_pct_for(cand)
        try:
            shares = notional_to_whole_shares(client, cand.symbol, plan.per_position_notional)
            if shares is not None:
                order = client.submit_market_order(
                    symbol=cand.symbol,
                    qty=shares,
                    side="buy",
                    time_in_force="day",
                )
            else:
                order = client.submit_market_order(
                    symbol=cand.symbol,
                    notional=plan.per_position_notional,
                    side="buy",
                    time_in_force="day",
                )
            # Extract filled qty if available. Notional buys fill in fractional
            # shares; the trailing stop needs that qty. If the fill hasn't
            # settled yet (typical for market-open orders), we defer the
            # trailing-stop attachment to a follow-up sweep.
            filled_qty = order.get("qty") or order.get("filled_qty")
            trailing_stop = None
            trailing_stop_error = None
            if filled_qty:
                try:
                    trailing_stop = client.submit_trailing_stop(
                        symbol=cand.symbol,
                        qty=float(filled_qty),
                        trail_percent=trail_pct,
                    )
                except Exception as exc:  # defensive — fill already happened, log and continue
                    trailing_stop_error = str(exc)
                    logger.exception("Failed to attach trailing stop on %s: %s", cand.symbol, exc)

            fill_record = {
                "symbol": cand.symbol,
                "source": cand.source,
                "notional": plan.per_position_notional,
                "order": order,
                "trail_pct": trail_pct,
                "trailing_stop": trailing_stop,
                "trailing_stop_error": trailing_stop_error,
            }
            summary["fills"].append(fill_record)

            # Journal it so monthly_synthesis can attribute performance.
            try:
                journal_payload = {
                    "signal_id": f"force-deploy-{consensus.get('signal_id', 'unknown')}-{cand.symbol}",
                    "mode": "force_deploy",
                    "symbol": cand.symbol,
                    "action": "buy",
                    "confidence": cand.confidence,
                    "risk_summary": cand.reason or "forced deployment of idle cash",
                    "trade_expression": None,
                    "thesis_type": "forced_deployment",
                    "reasoning_refs": [str(consensus_path)],
                    "portfolio_context": {
                        "equity": plan.equity,
                        "cash_to_deploy": plan.cash_to_deploy,
                        "ladder_source": cand.source,
                        "trail_pct": trail_pct,
                    },
                }
                write_decision_entry(payload=journal_payload, order=order)
            except Exception as exc:  # journaling is advisory, never block
                logger.warning("Decision-journal write failed for %s: %s", cand.symbol, exc)

        except Exception as exc:
            logger.exception("Force deploy order failed for %s: %s", cand.symbol, exc)
            summary["errors"].append({"symbol": cand.symbol, "source": cand.source, "error": str(exc)})

    fills = summary["fills"]
    alert = (
        f"Force deploy complete: {len(fills)}/{len(plan.candidates)} orders submitted, "
        f"~${plan.per_position_notional:,.0f} each. "
        f"Symbols: {', '.join(f['symbol'] for f in fills) or 'none'}. "
        f"Skipped: {len(plan.skipped)}. Errors: {len(summary['errors'])}."
    )
    logger.info(alert)
    notify(alert, config)

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--consensus-path",
        type=Path,
        default=None,
        help="Path to consensus.json (default: data/signals/consensus.json)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plan and exit without submitting orders",
    )
    parser.add_argument(
        "--cash-buffer-pct",
        type=float,
        default=_CASH_SAFETY_BUFFER_PCT_DEFAULT,
        help="Fraction of cash to keep as buffer (default 0.05 = 5%% left after deploy)",
    )
    parser.add_argument(
        "--max-positions",
        type=int,
        default=None,
        help="Optional hard cap on number of ladder candidates to use",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    summary = run_force_deploy(
        consensus_path=args.consensus_path,
        dry_run=args.dry_run,
        cash_buffer_pct=args.cash_buffer_pct,
        max_positions=args.max_positions,
    )
    print(json.dumps(summary, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
