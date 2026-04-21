"""Consensus module — code-enforced decision logic for the GPT vs Claude debate.

Reads the three debate JSONs (gpt_analysis, claude_analysis, gpt_rebuttal)
and makes a deterministic trading decision. NO prompt-enforcement here.

Decision matrix:
  - Final buy/sell agreement + avg confidence > 0.6 → TRADE at full size
  - Final buy/sell agreement + avg confidence >= 0.5 → TRADE at 0.5x size
  - Final hold agreement → HOLD
  - Buy-vs-hold may qualify for deployment override
  - Any confidence < 0.4 or weaker agreement → HOLD
  - Kill switch active → BLOCKED
"""

import argparse
import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from trading_agent.artifacts.artifact_io import write_artifact
from trading_agent.sizing import DebateView, decide_size
from trading_agent.valuation import summarize_valuation

CONSENSUS_VERSION = "v3"

logger = logging.getLogger(__name__)

_project_root = Path(__file__).resolve().parent.parent.parent
_MODE_ALIASES = {
    "morning": "premarket",
    "premarket": "premarket",
    "midday": "midday",
    "preclose": "preclose",
    "eod": "eod",
    "end_of_day": "eod",
    "end-of-day": "eod",
}
_MODE_EXPIRY_MINUTES = {
    "premarket": 50,
    "midday": 30,
    "preclose": 30,
    "eod": 30,
}


@dataclass
class DebatePosition:
    """Parsed position from an AI analysis."""
    action: str  # "buy", "sell", "hold"
    symbol: str
    confidence: float  # 0.0 to 1.0
    reasoning: str
    model: str  # "gpt-5.4" or "claude-opus"
    alternatives: list[dict] = field(default_factory=list)


@dataclass
class ConsensusDecision:
    """Final trading decision from the debate."""
    action: str  # "trade", "hold", "blocked"
    symbol: str | None
    side: str | None  # "buy" or "sell"
    size_multiplier: float  # 1.0 = full, 0.5 = half, 0.0 = no trade
    reason: str
    gpt_action: str
    claude_action: str
    gpt_confidence: float
    claude_confidence: float
    convergence: str  # "agreed", "gpt_converged", "disagreed"
    ranked_alternatives: list[dict] = field(default_factory=list)
    ladder_trace: list[str] = field(default_factory=list)


def parse_analysis(data: dict, model: str) -> DebatePosition:
    """Parse an AI analysis JSON into a DebatePosition."""
    symbol = data.get("symbol", "SPY")
    raw_alts = data.get("ranked_alternatives") or []
    alternatives = []
    for alt in raw_alts:
        alt_symbol = (alt.get("symbol") or "").upper().strip()
        if not alt_symbol or alt_symbol == symbol.upper():
            continue
        alternatives.append({
            "symbol": alt_symbol,
            "action": (alt.get("action") or "hold").lower(),
            "confidence": max(0.0, min(1.0, float(alt.get("confidence", 0.0)))),
            "deployment_bucket": alt.get("deployment_bucket") or "other",
            "reason": alt.get("reason") or "",
        })
    return DebatePosition(
        action=data.get("action", "hold").lower(),
        symbol=symbol,
        confidence=float(data.get("confidence", 0.0)),
        reasoning=data.get("reasoning", ""),
        model=model,
        alternatives=alternatives,
    )


def determine_convergence(gpt_initial: DebatePosition, gpt_rebuttal: DebatePosition, claude: DebatePosition) -> str:
    """Determine if the models converged during debate.

    Kept as a thin wrapper around `sizing.determine_convergence` for callers that
    pass the richer `DebatePosition` dataclass. New code should prefer importing
    from `sizing` directly.
    """
    from trading_agent.sizing import determine_convergence as _determine
    return _determine(
        DebateView(action=gpt_initial.action, symbol=gpt_initial.symbol, confidence=gpt_initial.confidence),
        DebateView(action=gpt_rebuttal.action, symbol=gpt_rebuttal.symbol, confidence=gpt_rebuttal.confidence),
        DebateView(action=claude.action, symbol=claude.symbol, confidence=claude.confidence),
    )


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def _to_view(position: DebatePosition) -> DebateView:
    return DebateView(action=position.action, symbol=position.symbol, confidence=position.confidence)


def _merge_alternatives(primary_symbol: str, sources: list[list[dict]]) -> list[dict]:
    """Merge alternative lists from debate positions, dedupe by symbol.

    Order: sage first (contrarian), then rebuttal, then initial scout.
    First occurrence of each symbol wins. Primary symbol is excluded.
    """
    seen = {primary_symbol.upper()}
    merged: list[dict] = []
    for source in sources:
        for alt in source:
            sym = alt["symbol"].upper()
            if sym in seen:
                continue
            seen.add(sym)
            merged.append(alt)
    return merged


def normalize_signal_mode(mode: str | None) -> str:
    raw_mode = (mode or "premarket").strip().lower()
    if raw_mode not in _MODE_ALIASES:
        allowed = ", ".join(sorted(_MODE_ALIASES))
        raise ValueError(f"Unsupported signal mode '{mode}'. Expected one of: {allowed}")
    return _MODE_ALIASES[raw_mode]


def signal_expiry_for_mode(decided_at: datetime, mode: str) -> datetime:
    normalized_mode = normalize_signal_mode(mode)
    return decided_at + timedelta(minutes=_MODE_EXPIRY_MINUTES[normalized_mode])


def build_signal_metadata(*, mode: str, decided_at: datetime, decision: ConsensusDecision) -> dict[str, Any]:
    normalized_mode = normalize_signal_mode(mode)
    decided_at_iso = decided_at.isoformat()
    expires_at = signal_expiry_for_mode(decided_at, normalized_mode).isoformat()
    signal_symbol = (decision.symbol or "NONE").upper()
    signal_side = (decision.side or decision.action).upper()
    return {
        "signal_id": f"{normalized_mode}-{decided_at.strftime('%Y%m%dT%H%M%S')}-{signal_symbol}-{signal_side}-{uuid4().hex[:8]}",
        "mode": normalized_mode,
        "decided_at": decided_at_iso,
        "expires_at": expires_at,
        "executed_at": None,
        "executed_order_id": None,
    }


def _resolve_environment() -> str:
    try:
        from trading_agent.config import load_config

        return "paper" if load_config().is_paper else "live"
    except Exception:
        return "paper"


def build_signal_artifact(
    *,
    decision: ConsensusDecision,
    signal_metadata: dict[str, Any],
    environment: str,
    portfolio_context: dict[str, Any] | None = None,
    reasoning_refs: list[str] | None = None,
    valuation_summary: str | None = None,
    trade_expression: dict[str, Any] | None = None,
) -> dict[str, Any]:
    action = decision.side or decision.action
    generated_at = signal_metadata["decided_at"]
    duplicate_guard_source = "|".join(
        [
            signal_metadata["signal_id"],
            signal_metadata["mode"],
            decision.symbol or "NONE",
            action,
            generated_at,
        ]
    )
    duplicate_guard_hash = hashlib.sha256(duplicate_guard_source.encode("utf-8")).hexdigest()
    expression_asset_class = str((trade_expression or {}).get("asset_class") or "").lower()
    options_expression = expression_asset_class == "option"
    option_execution_supported = bool((trade_expression or {}).get("execution_supported"))
    risk_summary = decision.reason
    # When the consensus picked an options structure that the execution layer
    # can't handle (e.g. multi-leg call spreads on paper), fall back to a plain
    # stock buy of the same underlying. The trade thesis is the same — only the
    # preferred structure was research-tier. This keeps the bot trading instead
    # of perpetually emitting research_only signals.
    if options_expression and not option_execution_supported:
        blocker = (trade_expression or {}).get("execution_blocker", "execution not supported")
        risk_summary = (
            f"{decision.reason} | Falling back to stock {decision.side or 'buy'} of underlying: {blocker}"
        )
        trade_expression = None
        options_expression = False
    approved_for_execution = decision.action == "trade" and (
        not options_expression or option_execution_supported
    )
    return {
        "signal_id": signal_metadata["signal_id"],
        "generated_at": generated_at,
        "expires_at": signal_metadata["expires_at"],
        "decision_window": signal_metadata["mode"],
        "environment": environment,
        "symbol": decision.symbol,
        "action": action,
        "thesis_type": "options_defined_risk_swing" if options_expression else "unknown",
        "confidence": round((decision.gpt_confidence + decision.claude_confidence) / 2, 4),
        "position_sizing": {"size_multiplier": decision.size_multiplier},
        "max_entry_price": None,
        "valuation_summary": valuation_summary or "unavailable",
        "risk_summary": risk_summary,
        "execution_status": "pending" if approved_for_execution else "research_only",
        "approved_for_execution": approved_for_execution,
        "reasoning_refs": reasoning_refs or [],
        "portfolio_context": portfolio_context or {},
        "trade_expression": trade_expression,
        "duplicate_guard_hash": duplicate_guard_hash,
    }


def _resolve_signal_valuation_summary(decision: ConsensusDecision, market_snapshot: dict[str, Any] | None) -> str | None:
    symbol = str(decision.symbol or "").upper().strip()
    if not symbol or not isinstance(market_snapshot, dict):
        return None

    market_research = market_snapshot.get("market_research") or {}
    for candidate in market_research.get("candidates", []) or []:
        if str(candidate.get("symbol") or "").upper() != symbol:
            continue
        fundamentals = candidate.get("fundamentals") or {}
        summary = summarize_valuation(fundamentals)
        if summary:
            return summary
    return None


def _resolve_signal_trade_expression(decision: ConsensusDecision, market_snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    symbol = str(decision.symbol or "").upper().strip()
    if not symbol or not isinstance(market_snapshot, dict):
        return None

    market_research = market_snapshot.get("market_research") or {}
    for candidate in market_research.get("candidates", []) or []:
        if str(candidate.get("symbol") or "").upper() != symbol:
            continue
        trade_expression = candidate.get("trade_expression")
        if isinstance(trade_expression, dict) and trade_expression:
            return trade_expression
    return None


def build_consensus(
    gpt_analysis: dict,
    claude_analysis: dict,
    gpt_rebuttal: dict,
    kill_switch_active: bool = False,
    confidence_adjustments: dict | None = None,
    capital_deployment: dict[str, Any] | None = None,
    deployment_candidates: list[str] | None = None,
) -> ConsensusDecision:
    """Run the consensus algorithm on debate results.

    Orchestrates: parse JSON → apply Hermes confidence adjustments → delegate
    the sizing decision to `sizing.decide_size`. All thresholds and multipliers
    live in `sizing.py`; this function only handles I/O-adjacent glue.

    confidence_adjustments: {"atlas": -0.15, "sage": 0.05} — scalar offsets from Hermes.
    """
    gpt_initial = parse_analysis(gpt_analysis, "gpt-5.4")
    claude = parse_analysis(claude_analysis, "claude-opus")
    gpt_final = parse_analysis(gpt_rebuttal, "gpt-5.4")

    if confidence_adjustments:
        atlas_adj = confidence_adjustments.get("atlas", 0.0)
        sage_adj = confidence_adjustments.get("sage", 0.0)
        gpt_final.confidence = _clamp(gpt_final.confidence + atlas_adj)
        claude.confidence = _clamp(claude.confidence + sage_adj)
        gpt_initial.confidence = _clamp(gpt_initial.confidence + atlas_adj)

    candidate_ladder = _merge_alternatives(
        primary_symbol=gpt_final.symbol,
        sources=[claude.alternatives, gpt_final.alternatives, gpt_initial.alternatives],
    )

    outcome = decide_size(
        gpt_initial=_to_view(gpt_initial),
        gpt_final=_to_view(gpt_final),
        claude=_to_view(claude),
        kill_switch_active=kill_switch_active,
        capital_deployment=capital_deployment,
        deployment_candidates=deployment_candidates,
        candidate_ladder=candidate_ladder,
    )

    return ConsensusDecision(
        action=outcome.action,
        symbol=outcome.symbol,
        side=outcome.side,
        size_multiplier=outcome.size_multiplier,
        reason=outcome.reason,
        gpt_action=gpt_final.action,
        claude_action=claude.action,
        gpt_confidence=gpt_final.confidence,
        claude_confidence=claude.confidence,
        convergence=outcome.convergence,
        ranked_alternatives=candidate_ladder,
        ladder_trace=list(outcome.ladder_trace),
    )


def check_kill_switch() -> bool:
    """Check if kill switch file exists and is active."""
    kill_path = _project_root / "data" / "state" / "kill_switch.json"
    if kill_path.exists():
        try:
            data = json.loads(kill_path.read_text())
            return data.get("active", False)
        except (json.JSONDecodeError, KeyError):
            pass
    return False


def _load_latest_market_snapshot() -> dict[str, Any] | None:
    snapshot = _load_latest_market_snapshot_with_path()
    return snapshot[0] if snapshot else None


def _load_latest_market_snapshot_with_path() -> tuple[dict[str, Any], Path] | None:
    """Return the most recent valid snapshot payload along with its source path.

    Prefers versioned `YYYY-MM-DD-HHMMSS.json` files over the date-level alias
    when both are present, so the recorded snapshot path refers to an artifact
    that won't be overwritten by a later run.
    """
    market_dir = _project_root / "data" / "market"
    if not market_dir.exists():
        return None
    snapshots = sorted(market_dir.glob("*.json"))
    # Prefer versioned (longer stem) files over the date alias when they share
    # the same modification time ordering — the versioned copy is the canonical
    # record of that run.
    versioned = [p for p in snapshots if len(p.stem) > len("YYYY-MM-DD")]
    candidates = versioned + [p for p in snapshots if p not in versioned]
    for snapshot_path in reversed(candidates):
        try:
            payload = json.loads(snapshot_path.read_text())
        except Exception:
            continue
        if isinstance(payload, dict):
            return payload, snapshot_path
    return None


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_live_capital_deployment(snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    try:
        from trading_agent.alpaca_client import AlpacaClient
        from trading_agent.config import load_config
        from trading_agent.policy import StrategyPolicy, build_policy_context

        market_regime = snapshot.get("market_regime") if isinstance(snapshot, dict) else None
        client = AlpacaClient(load_config())
        account = client.get_account()
        positions = client.get_positions()
        policy = StrategyPolicy.from_context(
            build_policy_context(account=account, positions=positions, market_regime=market_regime)
        )
        deployment = policy.evaluate_capital_deployment()
        return deployment.to_dict() if deployment is not None else None
    except Exception as exc:
        logger.warning("Could not load live capital deployment for consensus: %s", exc)
        return None


def run_consensus(
    *,
    mode: str = "premarket",
    decided_at: datetime | None = None,
    output_path: Path | None = None,
) -> Path:
    """Load debate JSONs, run consensus, save result."""
    signals_dir = _project_root / "data" / "signals"

    gpt_path = signals_dir / "gpt_analysis.json"
    claude_path = signals_dir / "claude_analysis.json"
    rebuttal_path = signals_dir / "gpt_rebuttal.json"

    for p in [gpt_path, claude_path, rebuttal_path]:
        if not p.exists():
            raise FileNotFoundError(f"Missing debate file: {p}. Run debate pipeline first.")

    gpt_analysis = json.loads(gpt_path.read_text())
    claude_analysis = json.loads(claude_path.read_text())
    gpt_rebuttal = json.loads(rebuttal_path.read_text())

    kill_switch = check_kill_switch()

    # Load Hermes confidence adjustments (if any)
    confidence_adjustments = None
    learnings_path = _project_root / "data" / "hermes" / "learnings.json"
    if learnings_path.exists():
        try:
            learnings = json.loads(learnings_path.read_text())
            adj = learnings.get("confidence_adjustments", {})
            if any(v != 0 for v in adj.values()):
                confidence_adjustments = adj
                logger.info(f"Applying confidence adjustments: {adj}")
        except (json.JSONDecodeError, KeyError):
            pass

    snapshot_with_path = _load_latest_market_snapshot_with_path()
    market_snapshot = snapshot_with_path[0] if snapshot_with_path else None
    market_snapshot_path = snapshot_with_path[1] if snapshot_with_path else None
    market_snapshot_hash = _hash_file(market_snapshot_path) if market_snapshot_path else None
    capital_deployment = _load_live_capital_deployment(market_snapshot)
    market_research = market_snapshot.get("market_research", {}) if isinstance(market_snapshot, dict) else {}
    deployment_candidates = market_research.get("selected_symbols", []) if isinstance(market_research, dict) else []

    decision = build_consensus(
        gpt_analysis,
        claude_analysis,
        gpt_rebuttal,
        kill_switch,
        confidence_adjustments,
        capital_deployment,
        deployment_candidates,
    )

    resolved_decided_at = decided_at or datetime.now().astimezone()
    signal_metadata = build_signal_metadata(mode=mode, decided_at=resolved_decided_at, decision=decision)
    output = {
        "date": resolved_decided_at.strftime("%Y-%m-%d"),
        "consensus_version": CONSENSUS_VERSION,
        **signal_metadata,
        "market_snapshot_path": str(market_snapshot_path) if market_snapshot_path else None,
        "market_snapshot_hash": market_snapshot_hash,
        "decision": asdict(decision),
    }

    serialized = json.dumps(output, indent=2)
    signal_artifact = build_signal_artifact(
        decision=decision,
        signal_metadata=signal_metadata,
        environment=_resolve_environment(),
        portfolio_context=capital_deployment,
        reasoning_refs=[str(gpt_path), str(claude_path), str(rebuttal_path)],
        valuation_summary=_resolve_signal_valuation_summary(decision, market_snapshot),
        trade_expression=_resolve_signal_trade_expression(decision, market_snapshot),
    )
    write_artifact("signal", signal_artifact)
    if output_path is not None:
        output_path.write_text(serialized)
        logger.info(f"Consensus: {decision.action} | {decision.reason}")
        return output_path

    # Default path: write a per-window artifact so historical signals are never
    # clobbered by later debates, plus keep `consensus.json` as a pointer to the
    # most recent signal for any reader that still expects the stable filename.
    normalized_mode = signal_metadata["mode"]
    date_str = resolved_decided_at.strftime("%Y-%m-%d")
    per_window_path = signals_dir / f"consensus-{date_str}-{normalized_mode}.json"
    per_window_path.write_text(serialized)
    latest_path = signals_dir / "consensus.json"
    latest_path.write_text(serialized)
    logger.info(
        f"Consensus: {decision.action} | {decision.reason} | artifact: {per_window_path}"
    )
    return per_window_path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    parser = argparse.ArgumentParser(description="Build a consensus trading signal from debate artifacts")
    parser.add_argument("--mode", default="premarket", help="Signal mode: premarket, midday, preclose, or eod")
    parser.add_argument("--decided-at", dest="decided_at", help="ISO timestamp override for the signal decision time")
    parser.add_argument("--output", type=Path, dest="output_path", help="Optional output path for consensus JSON")
    args = parser.parse_args()

    decided_at = datetime.fromisoformat(args.decided_at) if args.decided_at else None
    path = run_consensus(mode=args.mode, decided_at=decided_at, output_path=args.output_path)
    print(f"Saved: {path}")
