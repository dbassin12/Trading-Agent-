"""Weekly portfolio-state review — pulls Alpaca account, positions, and the
past week's decisions to produce a structured markdown summary.

Runs Sunday 21:00 ET (one hour BEFORE weekly_synthesis), so the synthesis
can pick up the latest snapshot as a context input. Keeps the two concerns
separate:
  - weekly_portfolio_review  : "where is the portfolio RIGHT NOW?"
  - weekly_synthesis         : "what patterns do we see in WHY we got here?"

Artifact layout:
  data/portfolio/
    weekly_snapshot_YYYY-Www.md   # dated, human-readable
    last_snapshot.json             # machine-readable, for next week's delta

Degrades gracefully: if Alpaca is unreachable, emits a stub snapshot and exits 0
so the synthesis job at 22:00 still runs (it reads this file but tolerates absence).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from trading_agent.alpaca_client import AlpacaClient
from trading_agent.config import load_config
from trading_agent.decision_journal import list_recent_decisions

logger = logging.getLogger(__name__)
_project_root = Path(__file__).resolve().parent.parent.parent
PORTFOLIO_DIR = _project_root / "data" / "portfolio"


def _iso_week_label(today: date | None = None) -> str:
    d = today or datetime.now(timezone.utc).date()
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


@dataclass(frozen=True)
class PositionSummary:
    symbol: str
    qty: float
    market_value: float
    pct_of_equity: float
    avg_entry_price: float | None
    unrealized_pl: float | None
    unrealized_plpc: float | None


@dataclass(frozen=True)
class PortfolioSnapshot:
    generated_at: str
    week_label: str
    equity: float
    cash: float
    buying_power: float
    cash_pct: float
    invested_pct: float
    target_invested_floor_pct: float
    deployment_gap_pct: float
    min_cash_reserve_pct: float
    is_underinvested: bool
    positions: list[PositionSummary] = field(default_factory=list)
    queued_orders: list[dict[str, Any]] = field(default_factory=list)
    decisions_this_week: dict[str, int] = field(default_factory=dict)
    largest_position_pct: float = 0.0
    concentration_n_symbols_to_50pct: int = 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


def _summarize_position(raw: dict[str, Any], equity: float) -> PositionSummary:
    def _flt(key: str) -> float | None:
        v = raw.get(key)
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    qty = _flt("qty") or 0.0
    market_value = _flt("market_value") or 0.0
    pct = market_value / equity if equity > 0 else 0.0
    return PositionSummary(
        symbol=str(raw.get("symbol") or "?"),
        qty=qty,
        market_value=round(market_value, 2),
        pct_of_equity=round(pct, 4),
        avg_entry_price=_flt("avg_entry_price"),
        unrealized_pl=_flt("unrealized_pl"),
        unrealized_plpc=_flt("unrealized_plpc"),
    )


def _concentration_n_to_50pct(positions: list[PositionSummary]) -> int:
    """How many positions, sorted largest first, does it take to reach 50% of equity?"""
    sorted_pos = sorted(positions, key=lambda p: p.pct_of_equity, reverse=True)
    running = 0.0
    for i, pos in enumerate(sorted_pos, start=1):
        running += pos.pct_of_equity
        if running >= 0.50:
            return i
    return len(sorted_pos)


def _classify_decisions(decisions: list[dict[str, Any]]) -> dict[str, int]:
    """Bucket decisions by action for a simple weekly tally."""
    tally = {"buy": 0, "sell": 0, "hold": 0, "other": 0}
    for d in decisions:
        action = str(d.get("action") or "").lower()
        tally[action if action in tally else "other"] += 1
    return tally


def _summarize_queued_orders(orders: list[Any]) -> list[dict[str, Any]]:
    """Pull a minimal, serializable view of queued Alpaca orders."""
    out: list[dict[str, Any]] = []
    for o in orders:
        try:
            notional = float(getattr(o, "notional", None) or 0.0)
        except (TypeError, ValueError):
            notional = 0.0
        side = str(getattr(o, "side", "")).split(".")[-1]
        status = str(getattr(o, "status", "")).split(".")[-1]
        out.append({
            "symbol": getattr(o, "symbol", None),
            "side": side,
            "notional": notional,
            "status": status,
            "submitted_at": str(getattr(o, "submitted_at", "")),
        })
    return out


def build_snapshot(
    *,
    account: dict[str, Any],
    positions: list[dict[str, Any]],
    queued_orders: list[Any],
    decisions: list[dict[str, Any]],
    target_invested_floor_pct: float = 0.70,
    min_cash_reserve_pct: float = 0.30,
    today: date | None = None,
) -> PortfolioSnapshot:
    def _flt(key: str) -> float:
        try:
            return float(account.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    equity = _flt("equity")
    cash = _flt("cash")
    buying_power = _flt("buying_power")
    cash_pct = round(cash / equity, 4) if equity > 0 else 0.0
    invested_pct = round(1.0 - cash_pct, 4) if equity > 0 else 0.0
    deployment_gap_pct = round(max(target_invested_floor_pct - invested_pct, 0.0), 4)
    is_underinvested = invested_pct < target_invested_floor_pct

    pos_summaries = [_summarize_position(p, equity) for p in positions]
    largest_pct = max((p.pct_of_equity for p in pos_summaries), default=0.0)

    return PortfolioSnapshot(
        generated_at=datetime.now(timezone.utc).isoformat(),
        week_label=_iso_week_label(today),
        equity=round(equity, 2),
        cash=round(cash, 2),
        buying_power=round(buying_power, 2),
        cash_pct=cash_pct,
        invested_pct=invested_pct,
        target_invested_floor_pct=target_invested_floor_pct,
        deployment_gap_pct=deployment_gap_pct,
        min_cash_reserve_pct=min_cash_reserve_pct,
        is_underinvested=is_underinvested,
        positions=pos_summaries,
        queued_orders=_summarize_queued_orders(queued_orders),
        decisions_this_week=_classify_decisions(decisions),
        largest_position_pct=round(largest_pct, 4),
        concentration_n_symbols_to_50pct=_concentration_n_to_50pct(pos_summaries),
    )


def _load_previous_snapshot(project_root: Path | None = None) -> dict[str, Any] | None:
    root = project_root or _project_root
    path = root / "data" / "portfolio" / "last_snapshot.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _format_pct_delta(current: float, previous: float | None) -> str:
    if previous is None:
        return "n/a (no prior snapshot)"
    delta = current - previous
    sign = "+" if delta >= 0 else ""
    return f"{sign}{delta:.2%} (from {previous:.1%} to {current:.1%})"


def render_snapshot_markdown(
    snapshot: PortfolioSnapshot,
    previous: dict[str, Any] | None = None,
) -> str:
    lines = [
        f"# Weekly Portfolio Snapshot — {snapshot.week_label}",
        "",
        f"Generated: {snapshot.generated_at}",
        "",
        "## Posture",
        "",
        f"- Equity: **${snapshot.equity:,.2f}**",
        f"- Cash: **${snapshot.cash:,.2f}** ({snapshot.cash_pct:.1%})",
        f"- Invested: **{snapshot.invested_pct:.1%}** (target floor {snapshot.target_invested_floor_pct:.0%})",
        f"- Deployment gap vs floor: **{snapshot.deployment_gap_pct:.1%}**",
        f"- Buying power: ${snapshot.buying_power:,.2f}",
        f"- Underinvested: **{'yes' if snapshot.is_underinvested else 'no'}**",
        "",
        "## Week-over-week",
        "",
        f"- Invested% change: {_format_pct_delta(snapshot.invested_pct, (previous or {}).get('invested_pct'))}",
        f"- Equity change: {_format_pct_delta(snapshot.equity / max((previous or {}).get('equity', snapshot.equity), 1) - 1, 0.0) if previous else 'n/a (no prior snapshot)'}",
        "",
        "## Positions",
        "",
    ]
    if snapshot.positions:
        lines.append("| Symbol | Qty | MV | %Eq | Unrlz P/L | Unrlz % |")
        lines.append("|---|---|---|---|---|---|")
        for p in sorted(snapshot.positions, key=lambda x: x.pct_of_equity, reverse=True):
            upl = f"${p.unrealized_pl:,.2f}" if p.unrealized_pl is not None else "—"
            uplpc = f"{p.unrealized_plpc:.2%}" if p.unrealized_plpc is not None else "—"
            lines.append(
                f"| {p.symbol} | {p.qty:.3f} | ${p.market_value:,.2f} | {p.pct_of_equity:.1%} | {upl} | {uplpc} |"
            )
        lines.extend([
            "",
            f"- Largest single position: **{snapshot.largest_position_pct:.1%}** of equity",
            f"- Positions needed to hit 50% of equity: **{snapshot.concentration_n_symbols_to_50pct}**",
        ])
    else:
        lines.append("- (none)")

    lines.extend(["", "## Queued orders (not yet filled)", ""])
    if snapshot.queued_orders:
        for o in snapshot.queued_orders:
            lines.append(f"- {o.get('symbol')} {o.get('side')} ${o.get('notional'):,.2f} — {o.get('status')}")
        total_queued = sum(o.get("notional", 0.0) for o in snapshot.queued_orders)
        lines.append(f"- **Total queued:** ${total_queued:,.2f}")
    else:
        lines.append("- (none)")

    lines.extend([
        "",
        "## Decisions this week",
        "",
        f"- BUY signals submitted: **{snapshot.decisions_this_week.get('buy', 0)}**",
        f"- SELL signals submitted: **{snapshot.decisions_this_week.get('sell', 0)}**",
        f"- HOLD (journaled): {snapshot.decisions_this_week.get('hold', 0)}",
        f"- Other: {snapshot.decisions_this_week.get('other', 0)}",
        "",
        "## What this means for next week",
        "",
    ])
    if snapshot.is_underinvested:
        lines.append(
            f"- Portfolio is **underinvested** ({snapshot.invested_pct:.1%} < {snapshot.target_invested_floor_pct:.0%}). "
            f"The deploy bias will continue to fire on buy-vs-hold splits and on unanimous-HOLD with viable ladder candidates."
        )
    else:
        lines.append(
            f"- Portfolio is within the target band. Deploy bias should be neutral — "
            f"no forced buys, HOLD is the default correct answer."
        )
    if snapshot.largest_position_pct >= 0.18:
        lines.append(
            f"- ⚠️ Concentration watch: largest position is {snapshot.largest_position_pct:.1%} — "
            f"approaching the 20% single-name cap. New buys in that name will be blocked by policy."
        )
    if snapshot.queued_orders:
        total_queued = sum(o.get("notional", 0.0) for o in snapshot.queued_orders)
        lines.append(
            f"- {len(snapshot.queued_orders)} order(s) queued totaling ${total_queued:,.2f}. "
            f"These will fill at next market open, changing invested_pct before Monday's premarket debate."
        )
    return "\n".join(lines) + "\n"


def run_weekly_portfolio_review(
    *,
    project_root: Path | None = None,
    today: date | None = None,
    config=None,
    client=None,
) -> dict[str, Any]:
    """Main entry point — called from the Sunday 21:00 cron wrapper. Never raises."""
    root = project_root or _project_root
    portfolio_dir = root / "data" / "portfolio"

    try:
        if client is None:
            config = config or load_config()
            client = AlpacaClient(config)
        account = client.get_account()
        positions = client.get_positions()
        queued_orders = client.trading.get_orders()
    except Exception as exc:  # pragma: no cover — defensive
        logger.exception("weekly_portfolio_review: failed to fetch Alpaca state: %s", exc)
        portfolio_dir.mkdir(parents=True, exist_ok=True)
        stub_path = portfolio_dir / f"weekly_snapshot_{_iso_week_label(today)}.md"
        stub_path.write_text(
            f"# Weekly Portfolio Snapshot — {_iso_week_label(today)}\n\n"
            f"⚠️ Could not reach Alpaca at {datetime.now(timezone.utc).isoformat()}: {exc}\n"
        )
        return {"status": "error", "reason": str(exc), "artifact_path": str(stub_path)}

    decisions = list_recent_decisions(days=7, project_root=root, today=today)
    snapshot = build_snapshot(
        account=account,
        positions=positions,
        queued_orders=queued_orders,
        decisions=decisions,
        today=today,
    )
    previous = _load_previous_snapshot(project_root=root)

    portfolio_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = portfolio_dir / f"weekly_snapshot_{snapshot.week_label}.md"
    artifact_path.write_text(render_snapshot_markdown(snapshot, previous=previous))

    # Persist a machine-readable copy so next week's run can compute deltas.
    (portfolio_dir / "last_snapshot.json").write_text(
        json.dumps(snapshot.to_dict(), indent=2, default=str)
    )

    return {
        "status": "ok",
        "week_label": snapshot.week_label,
        "artifact_path": str(artifact_path),
        "snapshot": snapshot.to_dict(),
        "had_previous_snapshot": previous is not None,
    }


def load_latest_snapshot_for_synthesis(project_root: Path | None = None) -> dict[str, Any] | None:
    """Helper for weekly_synthesis: read the latest portfolio snapshot to inject
    into the Opus reflection prompt. Returns None if no snapshot exists yet."""
    return _load_previous_snapshot(project_root=project_root)


if __name__ == "__main__":
    import sys
    result = run_weekly_portfolio_review()
    print(json.dumps(result, indent=2, default=str))
    sys.exit(0 if result.get("status") == "ok" else 1)
