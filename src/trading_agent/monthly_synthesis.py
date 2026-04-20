"""Monthly performance assessment with termination criterion.

Runs every Sunday via cron. Only produces a real assessment once ≥28 days
have elapsed since the experiment start (2026-04-20). Before that, it prints
"not yet ready" and exits cleanly.

On a live assessment:
  - Pulls account state from Alpaca (equity, cash, positions).
  - Computes experiment return vs SPY return over the same window.
  - Computes win rate / avg P&L / per-thesis-type breakdown from the
    decision journal.
  - If `account_return < spy_return` → writes
    `data/state/experiment_kill_switch.json`, which `run_debate.sh` and
    `force_deploy.py` both honor by refusing to execute until the operator
    clears it manually.
  - Writes a human-readable report to `data/reports/monthly_YYYY-MM-DD.md`.
  - Notifies Discord + Telegram with the verdict.

This is the "justify itself or be terminated" gate the operator specified.
"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_EXPERIMENT_START_PATH = _PROJECT_ROOT / "data" / "state" / "experiment_start.json"
_EXPERIMENT_KILL_SWITCH_PATH = _PROJECT_ROOT / "data" / "state" / "experiment_kill_switch.json"
_REPORTS_DIR = _PROJECT_ROOT / "data" / "reports"

# First assessment is not meaningful before this much time passes. User said
# "monthly" — we use 28 days so the first fire is ~4 weeks after deployment,
# but any Sunday thereafter with ≥28 days since last assessment re-fires.
MIN_DAYS_BETWEEN_ASSESSMENTS = 28

# Default assumed experiment start if no state file exists yet. Matches the
# `2026-04-20` force-deploy day the operator agreed to.
DEFAULT_EXPERIMENT_START_DATE = "2026-04-20"


@dataclass
class AssessmentInputs:
    """Data needed to make a pass/fail call — gathered from live state."""

    experiment_start_date: date
    starting_equity: float
    current_equity: float
    spy_start_price: float | None
    spy_current_price: float | None
    decisions: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class AssessmentResult:
    """The verdict + the numbers behind it."""

    assessment_date: date
    experiment_start_date: date
    days_elapsed: int
    starting_equity: float
    current_equity: float
    account_return_pct: float
    spy_start_price: float | None
    spy_current_price: float | None
    spy_return_pct: float | None
    relative_alpha_pct: float | None
    passed: bool
    reason: str
    win_rate: float | None
    n_decisions: int
    thesis_breakdown: dict[str, dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["assessment_date"] = self.assessment_date.isoformat()
        d["experiment_start_date"] = self.experiment_start_date.isoformat()
        return d


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, default=str))


def load_or_initialize_experiment_start(
    *,
    current_equity: float,
    today: date | None = None,
    default_start: str = DEFAULT_EXPERIMENT_START_DATE,
) -> tuple[date, float]:
    """Return (start_date, starting_equity). Initializes the state file on first
    call so subsequent assessments measure against a fixed baseline.
    """
    today = today or datetime.now(timezone.utc).date()
    existing = _load_json(_EXPERIMENT_START_PATH)
    if existing:
        try:
            start_date = date.fromisoformat(existing["start_date"])
            starting_equity = float(existing["starting_equity"])
            return start_date, starting_equity
        except (KeyError, ValueError):
            logger.warning("Experiment-start state file malformed; reinitializing")

    # First run: anchor to the operator-agreed date + current equity.
    try:
        start_date = date.fromisoformat(default_start)
    except ValueError:
        start_date = today
    payload = {
        "start_date": start_date.isoformat(),
        "starting_equity": current_equity,
        "initialized_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_json(_EXPERIMENT_START_PATH, payload)
    logger.info(
        "Initialized experiment start: date=%s starting_equity=%.2f",
        start_date,
        current_equity,
    )
    return start_date, current_equity


def is_kill_switch_active() -> bool:
    data = _load_json(_EXPERIMENT_KILL_SWITCH_PATH)
    return bool(data.get("active"))


def _spy_return_pct(start_price: float | None, current_price: float | None) -> float | None:
    if start_price is None or current_price is None or start_price <= 0:
        return None
    return round(((current_price - start_price) / start_price) * 100, 4)


def _account_return_pct(starting_equity: float, current_equity: float) -> float:
    if starting_equity <= 0:
        return 0.0
    return round(((current_equity - starting_equity) / starting_equity) * 100, 4)


def _thesis_breakdown(decisions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Group realized P&L by thesis_type. Only decisions whose outcome has been
    recorded contribute to the breakdown — in-flight trades are counted in the
    'pending' row.
    """
    buckets: dict[str, dict[str, Any]] = {}
    for entry in decisions:
        thesis = str(entry.get("thesis_type") or "unknown")
        outcome = entry.get("outcome") or {}
        bucket = buckets.setdefault(
            thesis,
            {"n": 0, "wins": 0, "losses": 0, "realized_pnl": 0.0, "pending": 0},
        )
        bucket["n"] += 1
        if not outcome:
            bucket["pending"] += 1
            continue
        pnl = float(outcome.get("pnl_dollars") or 0.0)
        bucket["realized_pnl"] += pnl
        if pnl > 0:
            bucket["wins"] += 1
        elif pnl < 0:
            bucket["losses"] += 1

    for bucket in buckets.values():
        settled = bucket["wins"] + bucket["losses"]
        bucket["win_rate"] = round(bucket["wins"] / settled, 4) if settled > 0 else None
        bucket["realized_pnl"] = round(bucket["realized_pnl"], 2)
    return buckets


def _overall_win_rate(decisions: list[dict[str, Any]]) -> float | None:
    wins = losses = 0
    for entry in decisions:
        outcome = entry.get("outcome") or {}
        if not outcome:
            continue
        pnl = float(outcome.get("pnl_dollars") or 0.0)
        if pnl > 0:
            wins += 1
        elif pnl < 0:
            losses += 1
    total = wins + losses
    if total == 0:
        return None
    return round(wins / total, 4)


def evaluate(inputs: AssessmentInputs, *, today: date | None = None) -> AssessmentResult:
    """Pure, testable: given the inputs, produce the verdict."""
    today = today or datetime.now(timezone.utc).date()
    days_elapsed = (today - inputs.experiment_start_date).days

    account_ret = _account_return_pct(inputs.starting_equity, inputs.current_equity)
    spy_ret = _spy_return_pct(inputs.spy_start_price, inputs.spy_current_price)
    alpha = round(account_ret - spy_ret, 4) if spy_ret is not None else None

    if spy_ret is None:
        # Can't compare vs SPY — fall back to absolute-positive check, but
        # flag the missing benchmark so the operator knows this is a softer
        # verdict than intended.
        passed = account_ret > 0
        reason = (
            f"SPY benchmark unavailable; falling back to absolute-positive check: "
            f"account_return={account_ret:+.2f}% → {'PASS' if passed else 'FAIL'}"
        )
    else:
        passed = account_ret > spy_ret
        reason = (
            f"account_return={account_ret:+.2f}% vs SPY={spy_ret:+.2f}% "
            f"(alpha={alpha:+.2f}%) → {'PASS' if passed else 'FAIL'}"
        )

    return AssessmentResult(
        assessment_date=today,
        experiment_start_date=inputs.experiment_start_date,
        days_elapsed=days_elapsed,
        starting_equity=round(inputs.starting_equity, 2),
        current_equity=round(inputs.current_equity, 2),
        account_return_pct=account_ret,
        spy_start_price=inputs.spy_start_price,
        spy_current_price=inputs.spy_current_price,
        spy_return_pct=spy_ret,
        relative_alpha_pct=alpha,
        passed=passed,
        reason=reason,
        win_rate=_overall_win_rate(inputs.decisions),
        n_decisions=len(inputs.decisions),
        thesis_breakdown=_thesis_breakdown(inputs.decisions),
    )


def render_report_md(result: AssessmentResult) -> str:
    lines = [
        f"# Monthly experiment assessment — {result.assessment_date.isoformat()}",
        "",
        f"**Verdict:** {'✅ PASS' if result.passed else '❌ FAIL (termination triggered)'}",
        "",
        f"_Experiment started {result.experiment_start_date.isoformat()} "
        f"({result.days_elapsed} days ago)_",
        "",
        "## Numbers",
        "",
        f"- Starting equity: ${result.starting_equity:,.2f}",
        f"- Current equity: ${result.current_equity:,.2f}",
        f"- Account return: **{result.account_return_pct:+.2f}%**",
    ]
    if result.spy_return_pct is not None:
        lines.extend(
            [
                f"- SPY return (same window): **{result.spy_return_pct:+.2f}%**",
                f"- Relative alpha: **{result.relative_alpha_pct:+.2f}%**",
            ]
        )
    else:
        lines.append("- SPY return: _unavailable_ (benchmark fetch failed)")

    lines.extend(
        [
            "",
            f"- Decisions journaled: {result.n_decisions}",
            f"- Overall win rate: "
            + (f"{result.win_rate:.1%}" if result.win_rate is not None else "_no settled trades_"),
            "",
            "## Per-thesis breakdown",
            "",
        ]
    )

    if not result.thesis_breakdown:
        lines.append("_No decisions with thesis attribution._")
    else:
        lines.extend(
            [
                "| Thesis | N | Wins | Losses | Pending | Realized P&L | Win rate |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for thesis, stats in sorted(result.thesis_breakdown.items()):
            wr = (
                f"{stats['win_rate']:.1%}"
                if stats.get("win_rate") is not None
                else "—"
            )
            lines.append(
                f"| {thesis} | {stats['n']} | {stats['wins']} | {stats['losses']} | "
                f"{stats['pending']} | ${stats['realized_pnl']:+,.2f} | {wr} |"
            )

    lines.extend(
        [
            "",
            "## Reason",
            "",
            result.reason,
            "",
        ]
    )

    if not result.passed:
        lines.extend(
            [
                "## Termination consequences",
                "",
                "- `data/state/experiment_kill_switch.json` written → blocks further "
                "experimental trades until operator manually clears.",
                "- `force_deploy` and adventurous-mode debates refuse to run while the "
                "kill switch is active.",
                "- Operator may inspect, override, or reset the experiment from here.",
                "",
            ]
        )

    return "\n".join(lines) + "\n"


def _activate_termination(result: AssessmentResult) -> None:
    payload = {
        "active": True,
        "reason": f"monthly_synthesis {result.assessment_date.isoformat()}: {result.reason}",
        "activated_at": datetime.now(timezone.utc).isoformat(),
        "assessment": result.to_dict(),
    }
    _write_json(_EXPERIMENT_KILL_SWITCH_PATH, payload)
    logger.warning("Experiment kill switch ACTIVATED: %s", result.reason)


def _fetch_spy_price(client: Any, when: date) -> float | None:
    """Best-effort SPY close price for a given date using Alpaca bars."""
    try:
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        # Pull a small window around the target date; weekends/holidays miss.
        start = datetime.combine(when - timedelta(days=5), datetime.min.time(), timezone.utc)
        end = datetime.combine(when + timedelta(days=1), datetime.min.time(), timezone.utc)
        req = StockBarsRequest(
            symbol_or_symbols="SPY",
            timeframe=TimeFrame.Day,
            start=start,
            end=end,
        )
        bars = client.data.get_stock_bars(req).df
        if bars.empty:
            return None
        # Prefer the bar on or just before `when`.
        target = when.strftime("%Y-%m-%d")
        try:
            subset = bars.xs("SPY", level="symbol")
        except KeyError:
            subset = bars
        available = [idx for idx in subset.index if str(idx.date()) <= target]
        if not available:
            return None
        return float(subset.loc[available[-1], "close"])
    except Exception as exc:  # defensive: benchmark is best-effort
        logger.warning("Could not fetch SPY price for %s: %s", when, exc)
        return None


def gather_inputs(
    *,
    client: Any,
    today: date | None = None,
) -> AssessmentInputs:
    """Assemble AssessmentInputs from live state. Requires an AlpacaClient-like
    object with `get_account()` and a `data` attribute (StockHistoricalDataClient).
    """
    from trading_agent.decision_journal import list_recent_decisions

    today = today or datetime.now(timezone.utc).date()
    account = client.get_account()
    current_equity = float(account.get("equity", 0.0))
    start_date, starting_equity = load_or_initialize_experiment_start(
        current_equity=current_equity,
        today=today,
    )

    spy_start = _fetch_spy_price(client, start_date)
    spy_current = _fetch_spy_price(client, today)

    # Pull enough days of decisions to cover the experiment window.
    days_elapsed = max((today - start_date).days, 1)
    decisions = list_recent_decisions(days=days_elapsed)

    return AssessmentInputs(
        experiment_start_date=start_date,
        starting_equity=starting_equity,
        current_equity=current_equity,
        spy_start_price=spy_start,
        spy_current_price=spy_current,
        decisions=decisions,
    )


def run_monthly_assessment(
    *,
    force: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """Top-level entry point. Safe to call every Sunday via cron; gated by
    MIN_DAYS_BETWEEN_ASSESSMENTS so it only produces a verdict monthly.
    """
    from trading_agent.alpaca_client import AlpacaClient
    from trading_agent.config import load_config
    from trading_agent.notifier import notify

    today = today or datetime.now(timezone.utc).date()
    config = load_config()
    client = AlpacaClient(config)
    inputs = gather_inputs(client=client, today=today)

    days_elapsed = (today - inputs.experiment_start_date).days
    if not force and days_elapsed < MIN_DAYS_BETWEEN_ASSESSMENTS:
        msg = (
            f"Monthly assessment skipped: only {days_elapsed} days since experiment start "
            f"(need ≥{MIN_DAYS_BETWEEN_ASSESSMENTS}). Next possible fire after "
            f"{(inputs.experiment_start_date + timedelta(days=MIN_DAYS_BETWEEN_ASSESSMENTS)).isoformat()}."
        )
        logger.info(msg)
        return {"status": "skipped", "days_elapsed": days_elapsed, "message": msg}

    result = evaluate(inputs, today=today)

    # Write the report even if passing — useful historical record.
    _REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = _REPORTS_DIR / f"monthly_{today.isoformat()}.md"
    report_path.write_text(render_report_md(result))
    logger.info("Monthly report written: %s", report_path)

    if not result.passed:
        _activate_termination(result)
        notify(
            f"🚨 MONTHLY ASSESSMENT FAILED — {result.reason}. "
            f"Experiment terminated. Report: {report_path.name}",
            config,
        )
    else:
        notify(
            f"✅ Monthly assessment passed: {result.reason}. Report: {report_path.name}",
            config,
        )

    return {
        "status": "completed",
        "passed": result.passed,
        "report_path": str(report_path),
        "result": result.to_dict(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force",
        action="store_true",
        help="Run the assessment even if MIN_DAYS_BETWEEN_ASSESSMENTS hasn't elapsed",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    outcome = run_monthly_assessment(force=args.force)
    print(json.dumps(outcome, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
