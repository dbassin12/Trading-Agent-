"""CLI helpers for the debate pipeline shell script.

Called from run_debate.sh to bridge Python modules with bash:
  python -m trading_agent.debate_helpers context atlas
  python -m trading_agent.debate_helpers context sage
  python -m trading_agent.debate_helpers policy_context
  python -m trading_agent.debate_helpers market_research_context
  python -m trading_agent.debate_helpers log_debate [--scout-model X] [--sage-model X] [--brief-injected 0|1] [--brief-version N]
  python -m trading_agent.debate_helpers export
"""

import json
import logging
import sys
from pathlib import Path
from typing import Any

from trading_agent.alpaca_client import AlpacaClient
from trading_agent.config import load_config
from trading_agent.experiment import is_slow_swing_mode, is_swing_experiment_mode
from trading_agent.learnings import HERMES_DIR, export_track_record, get_brief_version
from trading_agent.market_research import review_portfolio_holdings
from trading_agent.policy import StrategyPolicy, build_policy_context
from trading_agent.scorekeeper import Scorekeeper
from trading_agent.strategy import WATCHLIST
from trading_agent.valuation import summarize_valuation

logger = logging.getLogger(__name__)
_project_root = Path(__file__).resolve().parent.parent.parent


def _read_file(path: Path) -> str:
    """Read file contents, return empty string if missing."""
    if path.exists():
        return path.read_text().strip()
    return ""


def _load_latest_market_snapshot(project_root: Path | None = None) -> dict[str, Any] | None:
    root = project_root or _project_root
    market_dir = root / "data" / "market"
    if not market_dir.exists():
        return None

    snapshots = sorted(market_dir.glob("*.json"))
    for snapshot_path in reversed(snapshots):
        try:
            payload = json.loads(snapshot_path.read_text())
        except Exception:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _focus_symbols(positions: list[dict[str, Any]], market_snapshot: dict[str, Any] | None) -> list[str]:
    focus_symbols: list[str] = []

    def add_symbol(value: Any) -> None:
        symbol = str(value or "").upper().strip()
        if symbol and symbol not in focus_symbols:
            focus_symbols.append(symbol)

    for position in positions:
        qty = float(position.get("qty", 0.0) or 0.0)
        if qty > 0:
            add_symbol(position.get("symbol"))

    market_research = market_snapshot.get("market_research", {}) if isinstance(market_snapshot, dict) else {}
    for symbol in market_research.get("selected_symbols", []):
        add_symbol(symbol)

    quotes = market_snapshot.get("quotes", {}) if isinstance(market_snapshot, dict) else {}
    for symbol in quotes:
        add_symbol(symbol)

    for symbol in WATCHLIST:
        add_symbol(symbol)

    return focus_symbols[:8]


def load_live_positions() -> list[dict[str, Any]]:
    client = AlpacaClient(load_config())
    return client.get_positions()


def load_live_portfolio_state() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    client = AlpacaClient(load_config())
    account = client.get_account()
    positions = client.get_positions()
    return account, positions


def build_policy_prompt_context(
    *,
    positions: list[dict[str, Any]],
    account: dict[str, Any] | None = None,
    project_root: Path | None = None,
    market_snapshot: dict[str, Any] | None = None,
) -> str:
    snapshot = market_snapshot if market_snapshot is not None else _load_latest_market_snapshot(project_root)
    market_regime = snapshot.get("market_regime") if isinstance(snapshot, dict) else None
    context = build_policy_context(
        positions=positions,
        market_regime=market_regime,
        account=account,
        project_root=project_root,
    )
    policy = StrategyPolicy.from_context(context)
    deployment = policy.evaluate_capital_deployment()
    focus_symbols = _focus_symbols(context.positions, snapshot)

    long_positions = []
    for position in context.positions:
        qty = float(position.get("qty", 0.0) or 0.0)
        if qty > 0:
            long_positions.append(f"- {str(position.get('symbol', '')).upper()}: {qty:.1f} shares long")

    if not long_positions:
        long_positions.append("- none")

    regime_line = "unknown"
    if isinstance(market_regime, dict):
        label = market_regime.get("label", "unknown")
        status = market_regime.get("status", "unknown")
        summary = market_regime.get("summary")
        regime_line = f"{label} (status={status})"
        if summary:
            regime_line += f" — {summary}"

    anchor_symbol = focus_symbols[0] if focus_symbols else "SPY"
    stock_buy = policy.allow_stock_buy(anchor_symbol)
    naked_short = policy.allow_naked_short_sell(anchor_symbol)
    uncovered_option = policy.allow_uncovered_option(anchor_symbol)

    lines = [
        "## Strategy Policy Context",
        "",
        f"Market regime seen by policy: {regime_line}",
    ]

    if deployment is not None:
        lines.extend(
            [
                "",
                "Capital deployment posture:",
                f"- Equity: ${deployment.equity:,.2f}",
                f"- Cash: ${deployment.cash:,.2f} ({deployment.cash_pct:.1%})",
                f"- Invested: ${deployment.invested_value:,.2f} ({deployment.invested_pct:.1%})",
                f"- Minimum cash reserve: {deployment.min_cash_reserve_pct:.1%}",
                f"- Target invested floor: {deployment.target_invested_floor_pct:.1%}",
                f"- Target cash ceiling before redeployment: {1.0 - deployment.target_invested_floor_pct:.1%}",
                f"- Deployment posture: {'UNDERINVESTED' if deployment.is_underinvested else 'ON TARGET'}",
                f"- Deployment bias: {deployment.bias} — {deployment.bias_summary}",
            ]
        )

    lines.extend(
        [
            "",
            "Long shares currently held:",
            *long_positions,
            "",
            "Portfolio-level permissions:",
            f"- Stock buys: {'ALLOWED' if stock_buy.allowed else 'BLOCKED'} — {stock_buy.reason}",
            f"- Naked short stock: {'ALLOWED' if naked_short.allowed else 'BLOCKED'} — {naked_short.reason}",
            f"- Uncovered options: {'ALLOWED' if uncovered_option.allowed else 'BLOCKED'} — {uncovered_option.reason}",
        ]
    )

    if focus_symbols:
        lines.extend(
            [
                "",
                f"Focus symbols checked: {', '.join(focus_symbols)}",
                "Per-symbol constraints:",
            ]
        )
        for symbol in focus_symbols:
            stock_sell = policy.allow_stock_sell(symbol)
            covered_call = policy.allow_covered_call(symbol)
            lines.append(
                f"- {symbol}: stock sell {'ALLOWED' if stock_sell.allowed else 'BLOCKED'} — {stock_sell.reason}"
            )
            lines.append(
                f"- {symbol}: covered calls {'ALLOWED' if covered_call.allowed else 'BLOCKED'} — {covered_call.reason}"
            )

    lines.extend(
        [
            "",
            "Do not recommend trades that violate these constraints. If a thesis requires a blocked trade, respond with hold or a policy-compliant alternative.",
        ]
    )
    return "\n".join(lines)


def cmd_context(agent: str) -> None:
    """Print the learnings context for an agent's prompt.

    Reads the brief from data/hermes/{agent}_brief.md directly.
    run_debate.sh decides whether to inject it (A/B, kill-switch).
    """
    if agent == "atlas":
        brief = _read_file(HERMES_DIR / "atlas_brief.md")
    elif agent == "sage":
        brief = _read_file(HERMES_DIR / "sage_brief.md")
    else:
        print(f"Unknown agent: {agent}", file=sys.stderr)
        sys.exit(1)

    if brief:
        print(f"## Historical Performance Notes (from Hermes)\n\n{brief}")


def build_market_research_prompt_context(
    *,
    project_root: Path | None = None,
    market_snapshot: dict[str, Any] | None = None,
) -> str:
    snapshot = market_snapshot if market_snapshot is not None else _load_latest_market_snapshot(project_root)
    market_research = snapshot.get("market_research", {}) if isinstance(snapshot, dict) else {}
    market_regime = snapshot.get("market_regime") if isinstance(snapshot, dict) else None

    if not market_research:
        return (
            "## Long Entry Strategy v1\n\n"
            "No market research snapshot found. Do not invent a trade, but do not default to hold out of habit either — if another prompt section surfaces a specific, policy-compliant high-expected-return thesis, compare it against holding cash and against the next-ranked ladder candidate before deciding. (Passive beta is not a valid hurdle — the bot is forbidden from buying it.)"
        )

    regime_label = "unknown"
    regime_summary = ""
    if isinstance(market_regime, dict):
        regime_label = str(market_regime.get("label", "unknown"))
        regime_summary = str(market_regime.get("summary", "")).strip()

    long_entry = market_research.get("long_entry_strategy", {})
    deployment = market_research.get("capital_deployment", {})
    candidates = market_research.get("candidates", [])[:5]
    lines = [
        "## Long Entry Strategy v1",
        "",
        f"Regime: {regime_label}",
    ]
    if regime_summary:
        lines.append(f"Regime detail: {regime_summary}")

    lines.append(
        f"Strategy status: {long_entry.get('status', market_research.get('status', 'unknown'))}"
    )
    if long_entry.get("summary"):
        lines.append(f"Strategy summary: {long_entry['summary']}")
    if is_swing_experiment_mode():
        if is_slow_swing_mode():
            lines.append(
                "Experiment mode: slow_swing. Focus on multi-day swing entries only; passive-beta fallback buys are disabled. Be more willing to deploy underutilized capital into strong single-name ideas, but HOLD / NO TRADE when the board lacks a clean edge."
            )
            lines.append(
                "Treat the 30% cash reserve as tactical dry powder for fire sales and exceptional dislocations, not as a permanent target to optimize toward on every cycle."
            )
            lines.append(
                "Prefer rerating candidates, pullback leaders, catalysts, relative strength, and other clean setups. Options are allowed only for explicit multi-day theses and never for same-day timing or intraday chasing."
            )
        else:
            lines.append(
                "Experiment mode: swing. Prefer real single-name swing trades only; passive-beta fallback buys are disabled. If no clean single-name setup is ready, return HOLD / NO TRADE."
            )
            lines.append(
                "Defined-risk options are allowed in this experiment. When the asymmetric swing expression is better than common stock, prefer the option structure the board gives you rather than defaulting to shares."
            )

    if not candidates:
        lines.extend(
            [
                "",
                "No ranked candidates are currently setup-ready.",
            ]
        )
        if deployment.get("is_underinvested"):
            lines.append(
                "Portfolio is still underinvested, so do not stop at cash by default — explicitly evaluate policy-compliant higher-expected-return deployment ideas, including discounted blue chips with a concrete mispricing thesis, before choosing hold."
            )
        else:
            lines.append("Hold is acceptable only if fresh evidence elsewhere still fails to produce a policy-compliant buy with better expected return than cash AND than the next-ranked ladder candidate. (Passive beta is not a valid hurdle — the bot is forbidden from buying it.)")
        return "\n".join(lines)

    lines.extend(["", "Ranked candidate board:"])
    for candidate in candidates:
        tier = str(candidate.get("tier", "tier_3")).replace("_", " ").title()
        setup_type = candidate.get("setup_type", "watch")
        setup_state = "setup-ready" if candidate.get("setup_ready") else "watch-only"
        signals = candidate.get("signals", {})
        fundamentals = candidate.get("fundamentals") or {}
        valuation_line = summarize_valuation(fundamentals)
        lines.append(
            "- "
            f"{tier} {candidate.get('symbol', 'n/a')} | {setup_type} | {setup_state} | "
            f"bucket {candidate.get('deployment_bucket', 'n/a')} | "
            f"long_score {candidate.get('long_score', 'n/a')} | "
            f"20d {signals.get('return_20d', 0.0):.1%} | "
            f"vol {signals.get('volume_ratio', 0.0):.1f}x | "
            f"dist to 20d high {signals.get('distance_from_high_20d', 0.0):.1%}"
        )
        if candidate.get("entry_trigger"):
            lines.append(f"  trigger: {candidate['entry_trigger']}")
        if valuation_line:
            lines.append(f"  valuation/fundamentals: {valuation_line}")
        else:
            lines.append("  valuation/fundamentals: unavailable")
        if candidate.get("summary"):
            lines.append(f"  notes: {candidate['summary']}")
        trade_expression = candidate.get("trade_expression") or {}
        if trade_expression:
            lines.append(f"  preferred expression: {trade_expression.get('summary', 'defined-risk options idea available')}")
            blocker = trade_expression.get("execution_blocker")
            if blocker:
                lines.append(f"  execution note: {blocker}")

    lines.extend(
        [
            "",
            "Prefer long ideas from Tier 1/Tier 2 names when action is buy, but treat this board as a starting point rather than permission to stop searching.",
            (
                "In slow_swing mode, keep some dry powder for fire sales, but do not anchor every cycle to a fixed cash target; deploy proactively when a strong multi-day edge is present. See GUARDRAILS.md for the current cash-reserve policy."
                if is_slow_swing_mode()
                else "If the portfolio is underinvested (see GUARDRAILS.md for the current target invested floor), do not tolerate large idle cash balances; compare the best ranked names against hold and against the next-ranked ladder candidate."
            ),
            "When clean equity setups are weak, bonds and gold are acceptable deployment vehicles. SPY, QQQ, VTI, DIA, and IWM are forbidden buys (operator-managed dry powder) — rotate into single-name blue chips or bucket fallbacks instead.",
            "Blue-chip buys are valid when you can state a concrete sale / mispricing thesis rather than generic quality arguments.",
            "Use the valuation/fundamentals line to label each thesis explicitly: momentum, valuation rerating, both, or neither.",
            "If no candidate is marked setup-ready, still decide whether one ranked name is buyable now on expected-return grounds; choose hold only when every plausible thesis is genuinely weaker than holding cash AND than the next-ranked ladder candidate. (Passive beta is not a valid hurdle.)",
        ]
    )
    return "\n".join(lines)


def build_portfolio_review_prompt_context(
    *,
    positions: list[dict[str, Any]],
    account: dict[str, Any] | None = None,
    project_root: Path | None = None,
    market_snapshot: dict[str, Any] | None = None,
) -> str:
    snapshot = market_snapshot if market_snapshot is not None else _load_latest_market_snapshot(project_root)
    bars_by_symbol = snapshot.get("bars", {}) if isinstance(snapshot, dict) else {}
    review = review_portfolio_holdings(
        positions,
        account=account,
        bars_by_symbol=bars_by_symbol if isinstance(bars_by_symbol, dict) else None,
    )

    lines = [
        "## Portfolio Review Context v1",
        "",
        review.get("summary", "No portfolio review available."),
        "",
        "Deterministic review heuristics:",
    ]
    for rule in review.get("heuristics", {}).get("rules", []):
        lines.append(f"- {rule}")

    holdings = review.get("holdings", [])
    if not holdings:
        lines.extend(["", "Current long holdings:", "- none"])
        return "\n".join(lines)

    lines.extend(["", "Current long holdings review:"])
    for holding in holdings:
        market_value = holding.get("market_value")
        weight = holding.get("portfolio_weight")
        unrealized_pl = holding.get("unrealized_pl")
        plpc = holding.get("unrealized_plpc")
        details = [f"shares {holding.get('shares', 0):.4g}"]
        if market_value is not None:
            details.append(f"mv ${market_value:,.2f}")
        if weight is not None:
            details.append(f"wt {weight:.1%}")
        if unrealized_pl is not None:
            pl_line = f"P/L ${unrealized_pl:+,.2f}"
            if plpc is not None:
                pl_line += f" ({plpc:+.1%})"
            details.append(pl_line)

        lines.append(f"- {holding['symbol']} | action {holding['action'].upper()} | {' | '.join(details)}")
        lines.append(f"  technicals: {holding.get('technical_summary', 'unavailable')}")
        lines.append(f"  valuation/fundamentals: {holding.get('valuation_summary', 'unavailable')}")
        if holding.get("next_earnings_date"):
            lines.append(f"  next earnings: {holding['next_earnings_date']}")
        if holding.get("caution_flags"):
            lines.append(f"  caution: {', '.join(holding['caution_flags'])}")
        lines.append(f"  reason: {holding.get('reason', '')}")

    lines.extend(
        [
            "",
            "Use this section to evaluate current holdings alongside new buys. If you recommend buy/hold/sell elsewhere, reconcile that with these deterministic hold/trim/exit/add signals rather than ignoring existing positions.",
        ]
    )
    return "\n".join(lines)


def cmd_policy_context() -> None:
    try:
        account, positions = load_live_portfolio_state()
        print(build_policy_prompt_context(account=account, positions=positions))
    except Exception as exc:
        logger.warning("Could not build live policy context: %s", exc)
        print(build_policy_prompt_context(account=None, positions=[]))


def build_guardrails_prompt_context(project_root: Path | None = None) -> str:
    """Read GUARDRAILS.md and return it wrapped as a prompt-safe block.

    Returns empty string if the file is missing — debate_helpers consumers
    handle empty context gracefully.
    """
    root = project_root or _project_root
    content = _read_file(root / "GUARDRAILS.md")
    if not content:
        return ""
    return (
        "## Constitutional Guardrails (absolute — override any coaching brief)\n\n"
        f"{content}"
    )


def cmd_guardrails_context() -> None:
    print(build_guardrails_prompt_context())



def cmd_market_research_context() -> None:
    print(build_market_research_prompt_context())


def cmd_portfolio_review_context() -> None:
    try:
        account, positions = load_live_portfolio_state()
        print(build_portfolio_review_prompt_context(account=account, positions=positions))
    except Exception as exc:
        logger.warning("Could not build live portfolio review context: %s", exc)
        print(build_portfolio_review_prompt_context(account=None, positions=[]))


def cmd_log_debate(args: list[str]) -> None:
    """Read debate JSONs + reasoning files and log to scorekeeper."""
    signals_dir = _project_root / "data" / "signals"

    gpt_analysis = json.loads((signals_dir / "gpt_analysis.json").read_text())
    claude_analysis = json.loads((signals_dir / "claude_analysis.json").read_text())
    gpt_rebuttal = json.loads((signals_dir / "gpt_rebuttal.json").read_text())
    consensus = json.loads((signals_dir / "consensus.json").read_text())

    # Parse CLI flags
    scout_model = ""
    sage_model = ""
    brief_injected = 0
    brief_version = get_brief_version()

    i = 0
    while i < len(args):
        if args[i] == "--scout-model" and i + 1 < len(args):
            scout_model = args[i + 1]
            i += 2
        elif args[i] == "--sage-model" and i + 1 < len(args):
            sage_model = args[i + 1]
            i += 2
        elif args[i] == "--brief-injected" and i + 1 < len(args):
            brief_injected = int(args[i + 1])
            i += 2
        elif args[i] == "--brief-version" and i + 1 < len(args):
            brief_version = int(args[i + 1])
            i += 2
        else:
            i += 1

    # Read full reasoning transcripts (saved by run_debate.sh)
    atlas_full = _read_file(signals_dir / "atlas_full_reasoning.txt")
    sage_full = _read_file(signals_dir / "sage_full_reasoning.txt")
    atlas_rebuttal_full = _read_file(signals_dir / "atlas_rebuttal_reasoning.txt")

    sk = Scorekeeper()
    debate_id = sk.log_debate(
        gpt_analysis,
        claude_analysis,
        gpt_rebuttal,
        consensus,
        scout_model=scout_model,
        sage_model=sage_model,
        brief_injected=brief_injected,
        brief_version=brief_version,
        atlas_full_reasoning=atlas_full,
        sage_full_reasoning=sage_full,
        atlas_rebuttal_reasoning=atlas_rebuttal_full,
    )

    # If consensus was hold/blocked, mark it immediately
    decision = consensus.get("decision", consensus)
    if decision.get("action") in ("hold", "blocked"):
        sk.mark_no_trade(debate_id)

    sk.close()
    print(json.dumps({"debate_id": debate_id}))


def cmd_export() -> None:
    """Export track record for Hermes."""
    sk = Scorekeeper()
    path = export_track_record(sk)
    sk.close()
    print(f"Exported to {path}")

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    if len(sys.argv) < 2:
        print(
            "Usage: python -m trading_agent.debate_helpers <context|policy_context|market_research_context|portfolio_review_context|log_debate|export>",
            file=sys.stderr,
        )
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "context":
        if len(sys.argv) < 3:
            print("Usage: python -m trading_agent.debate_helpers context <atlas|sage>", file=sys.stderr)
            sys.exit(1)
        cmd_context(sys.argv[2])
    elif cmd == "policy_context":
        cmd_policy_context()
    elif cmd == "guardrails_context":
        cmd_guardrails_context()
    elif cmd == "market_research_context":
        cmd_market_research_context()
    elif cmd == "portfolio_review_context":
        cmd_portfolio_review_context()
    elif cmd == "log_debate":
        cmd_log_debate(sys.argv[2:])
    elif cmd == "export":
        cmd_export()
    else:
        print(f"Unknown command: {cmd}", file=sys.stderr)
        sys.exit(1)
