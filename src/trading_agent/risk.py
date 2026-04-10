from dataclasses import dataclass

from trading_agent.config import Config


@dataclass
class RiskDecision:
    allowed: bool
    reason: str


def validate_position_size(order_value: float, equity: float, max_pct: float) -> RiskDecision:
    if equity <= 0:
        return RiskDecision(False, "Account equity is zero or negative")
    pct = order_value / equity
    if pct > max_pct:
        return RiskDecision(
            False,
            f"Position size {pct:.1%} exceeds max {max_pct:.1%} "
            f"(${order_value:.2f} / ${equity:.2f})",
        )
    return RiskDecision(True, "Position size OK")


def validate_cash_reserve(
    order_value: float, cash: float, equity: float, min_reserve_pct: float = 0.10
) -> RiskDecision:
    remaining_cash = cash - order_value
    if equity <= 0:
        return RiskDecision(False, "Account equity is zero or negative")
    reserve_pct = remaining_cash / equity
    if reserve_pct < min_reserve_pct:
        return RiskDecision(
            False,
            f"Order would leave only {reserve_pct:.1%} cash reserve "
            f"(min {min_reserve_pct:.1%})",
        )
    return RiskDecision(True, "Cash reserve OK")


def validate_day_trade_count(current_count: int, max_day_trades: int = 3) -> RiskDecision:
    if current_count >= max_day_trades:
        return RiskDecision(
            False,
            f"Day trade count {current_count} >= limit {max_day_trades} (PDT rule)",
        )
    return RiskDecision(True, "Day trade count OK")


def check_daily_drawdown(
    today_pnl: float, equity: float, max_loss_pct: float
) -> RiskDecision:
    if equity <= 0:
        return RiskDecision(False, "Account equity is zero or negative")
    loss_pct = abs(today_pnl) / equity if today_pnl < 0 else 0
    if loss_pct >= max_loss_pct:
        return RiskDecision(
            False,
            f"Daily drawdown {loss_pct:.1%} >= limit {max_loss_pct:.1%} "
            f"(lost ${abs(today_pnl):.2f}). KILL SWITCH.",
        )
    return RiskDecision(True, "Daily drawdown OK")


def check_weekly_drawdown(
    week_pnl: float, equity: float, max_loss_pct: float
) -> RiskDecision:
    if equity <= 0:
        return RiskDecision(False, "Account equity is zero or negative")
    loss_pct = abs(week_pnl) / equity if week_pnl < 0 else 0
    if loss_pct >= max_loss_pct:
        return RiskDecision(
            False,
            f"Weekly drawdown {loss_pct:.1%} >= limit {max_loss_pct:.1%} "
            f"(lost ${abs(week_pnl):.2f}). KILL SWITCH.",
        )
    return RiskDecision(True, "Weekly drawdown OK")


def check_consecutive_losses(loss_count: int, max_consecutive: int) -> RiskDecision:
    if loss_count >= max_consecutive:
        return RiskDecision(
            False,
            f"Consecutive losses {loss_count} >= limit {max_consecutive}. PAUSED.",
        )
    return RiskDecision(True, "Consecutive losses OK")


def check_total_drawdown(
    current_equity: float, starting_equity: float, max_drawdown_pct: float
) -> RiskDecision:
    if starting_equity <= 0:
        return RiskDecision(False, "Starting equity is zero or negative")
    if current_equity >= starting_equity:
        return RiskDecision(True, "No drawdown from starting equity")
    drawdown_pct = (starting_equity - current_equity) / starting_equity
    if drawdown_pct >= max_drawdown_pct:
        return RiskDecision(
            False,
            f"Total drawdown {drawdown_pct:.1%} >= limit {max_drawdown_pct:.1%} "
            f"(${starting_equity:.2f} -> ${current_equity:.2f}). ABSOLUTE KILL SWITCH.",
        )
    return RiskDecision(True, "Total drawdown OK")


def pre_trade_check(
    order_value: float,
    equity: float,
    cash: float,
    day_trade_count: int,
    config: Config,
) -> RiskDecision:
    checks = [
        validate_position_size(order_value, equity, config.max_position_pct),
        validate_cash_reserve(order_value, cash, equity),
        validate_day_trade_count(day_trade_count),
    ]
    for check in checks:
        if not check.allowed:
            return check
    return RiskDecision(True, "All pre-trade checks passed")


def post_cycle_check(
    today_pnl: float,
    week_pnl: float,
    equity: float,
    starting_equity: float,
    consecutive_losses: int,
    config: Config,
) -> RiskDecision:
    checks = [
        check_daily_drawdown(today_pnl, equity, config.max_daily_loss_pct),
        check_weekly_drawdown(week_pnl, equity, config.max_weekly_loss_pct),
        check_consecutive_losses(consecutive_losses, config.max_consecutive_losses),
        check_total_drawdown(equity, starting_equity, config.max_total_drawdown_pct),
    ]
    for check in checks:
        if not check.allowed:
            return check
    return RiskDecision(True, "All post-cycle checks passed")
