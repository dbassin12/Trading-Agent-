"""Consensus module — code-enforced decision logic for the GPT vs Claude debate.

Reads the three debate JSONs (gpt_analysis, claude_analysis, gpt_rebuttal)
and makes a deterministic trading decision. NO prompt-enforcement here.

Decision matrix:
  - Both agree + avg confidence > 0.6 → TRADE at full size
  - GPT changed mind (converged to Claude) → TRADE at 0.5x size
  - Disagree + GPT held firm → NO TRADE
  - Any confidence < 0.4 → HOLD
  - Kill switch active → BLOCKED
"""

import json
import logging
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

_project_root = Path(__file__).resolve().parent.parent.parent


@dataclass
class DebatePosition:
    """Parsed position from an AI analysis."""
    action: str  # "buy", "sell", "hold"
    symbol: str
    confidence: float  # 0.0 to 1.0
    reasoning: str
    model: str  # "gpt-5.4" or "claude-opus"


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


def parse_analysis(data: dict, model: str) -> DebatePosition:
    """Parse an AI analysis JSON into a DebatePosition."""
    return DebatePosition(
        action=data.get("action", "hold").lower(),
        symbol=data.get("symbol", "SPY"),
        confidence=float(data.get("confidence", 0.0)),
        reasoning=data.get("reasoning", ""),
        model=model,
    )


def determine_convergence(gpt_initial: DebatePosition, gpt_rebuttal: DebatePosition, claude: DebatePosition) -> str:
    """Determine if the models converged during debate."""
    if gpt_initial.action == claude.action:
        return "agreed"
    if gpt_rebuttal.action == claude.action and gpt_initial.action != claude.action:
        return "gpt_converged"
    return "disagreed"


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


def build_consensus(
    gpt_analysis: dict,
    claude_analysis: dict,
    gpt_rebuttal: dict,
    kill_switch_active: bool = False,
    confidence_adjustments: dict | None = None,
) -> ConsensusDecision:
    """Run the consensus algorithm on debate results.

    This is pure code logic — deterministic, auditable, not prompt-enforced.
    confidence_adjustments: {"atlas": -0.15, "sage": 0.05} — scalar offsets from Hermes.
    """
    gpt_initial = parse_analysis(gpt_analysis, "gpt-5.4")
    claude = parse_analysis(claude_analysis, "claude-opus")
    gpt_final = parse_analysis(gpt_rebuttal, "gpt-5.4")

    # Apply Hermes confidence adjustments (pure arithmetic)
    if confidence_adjustments:
        atlas_adj = confidence_adjustments.get("atlas", 0.0)
        sage_adj = confidence_adjustments.get("sage", 0.0)
        gpt_final.confidence = _clamp(gpt_final.confidence + atlas_adj)
        claude.confidence = _clamp(claude.confidence + sage_adj)
        gpt_initial.confidence = _clamp(gpt_initial.confidence + atlas_adj)

    # Kill switch override
    if kill_switch_active:
        return ConsensusDecision(
            action="blocked",
            symbol=None,
            side=None,
            size_multiplier=0.0,
            reason="Kill switch active — all trading halted",
            gpt_action=gpt_final.action,
            claude_action=claude.action,
            gpt_confidence=gpt_final.confidence,
            claude_confidence=claude.confidence,
            convergence="n/a",
        )

    convergence = determine_convergence(gpt_initial, gpt_final, claude)

    # Low confidence → HOLD
    if gpt_final.confidence < 0.4 or claude.confidence < 0.4:
        return ConsensusDecision(
            action="hold",
            symbol=gpt_final.symbol,
            side=None,
            size_multiplier=0.0,
            reason=f"Low confidence: GPT={gpt_final.confidence:.2f}, Claude={claude.confidence:.2f}",
            gpt_action=gpt_final.action,
            claude_action=claude.action,
            gpt_confidence=gpt_final.confidence,
            claude_confidence=claude.confidence,
            convergence=convergence,
        )

    # Both agree + confidence > 0.6 → TRADE full size
    avg_confidence = (gpt_final.confidence + claude.confidence) / 2
    if convergence == "agreed" and avg_confidence > 0.6:
        action = gpt_final.action
        if action == "hold":
            return ConsensusDecision(
                action="hold",
                symbol=gpt_final.symbol,
                side=None,
                size_multiplier=0.0,
                reason=f"Both agree: hold (avg confidence {avg_confidence:.2f})",
                gpt_action=gpt_final.action,
                claude_action=claude.action,
                gpt_confidence=gpt_final.confidence,
                claude_confidence=claude.confidence,
                convergence=convergence,
            )
        return ConsensusDecision(
            action="trade",
            symbol=gpt_final.symbol,
            side=action,
            size_multiplier=1.0,
            reason=f"Both agree: {action} (avg confidence {avg_confidence:.2f})",
            gpt_action=gpt_final.action,
            claude_action=claude.action,
            gpt_confidence=gpt_final.confidence,
            claude_confidence=claude.confidence,
            convergence=convergence,
        )

    # GPT converged to Claude's position → TRADE at 0.5x
    if convergence == "gpt_converged":
        action = gpt_final.action
        if action == "hold":
            return ConsensusDecision(
                action="hold",
                symbol=gpt_final.symbol,
                side=None,
                size_multiplier=0.0,
                reason=f"GPT converged to hold (confidence GPT={gpt_final.confidence:.2f}, Claude={claude.confidence:.2f})",
                gpt_action=gpt_final.action,
                claude_action=claude.action,
                gpt_confidence=gpt_final.confidence,
                claude_confidence=claude.confidence,
                convergence=convergence,
            )
        return ConsensusDecision(
            action="trade",
            symbol=gpt_final.symbol,
            side=action,
            size_multiplier=0.5,
            reason=f"GPT converged to Claude: {action} at 0.5x (was {gpt_initial.action})",
            gpt_action=gpt_final.action,
            claude_action=claude.action,
            gpt_confidence=gpt_final.confidence,
            claude_confidence=claude.confidence,
            convergence=convergence,
        )

    # Disagreed → NO TRADE
    return ConsensusDecision(
        action="hold",
        symbol=gpt_final.symbol,
        side=None,
        size_multiplier=0.0,
        reason=f"Disagreed: GPT={gpt_final.action}, Claude={claude.action} — no trade",
        gpt_action=gpt_final.action,
        claude_action=claude.action,
        gpt_confidence=gpt_final.confidence,
        claude_confidence=claude.confidence,
        convergence=convergence,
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


def run_consensus() -> Path:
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

    decision = build_consensus(
        gpt_analysis, claude_analysis, gpt_rebuttal, kill_switch, confidence_adjustments
    )

    output = {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "decided_at": datetime.now().isoformat(),
        "decision": asdict(decision),
    }

    out_path = signals_dir / "consensus.json"
    out_path.write_text(json.dumps(output, indent=2))
    logger.info(f"Consensus: {decision.action} | {decision.reason}")
    return out_path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    path = run_consensus()
    print(f"Saved: {path}")
