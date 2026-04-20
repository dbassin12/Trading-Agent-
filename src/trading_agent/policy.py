from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from math import floor
from pathlib import Path
from typing import Any

from trading_agent.deployment_buckets import (
    long_position_theme_exposure,
    theme_bucket_for_symbol,
)
from trading_agent.policy_constants import (
    BASELINE_MIN_CASH_RESERVE_PCT,
    CASH_RESERVE_ADJUSTMENTS_BY_REGIME,
    DEFAULT_TARGET_INVESTED_FLOOR_PCT,
    TARGET_INVESTED_FLOOR_BY_REGIME,
    THEME_CONCENTRATION_LIMIT_PCT,
)


@dataclass(frozen=True)
class PolicyDecision:
    permission: str
    allowed: bool
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StrategyPolicyContext:
    positions: list[dict[str, Any]]
    market_regime: dict[str, Any] | None = None
    account: dict[str, Any] | None = None


@dataclass(frozen=True)
class CapitalDeploymentAssessment:
    equity: float
    cash: float
    invested_value: float
    cash_pct: float
    invested_pct: float
    min_cash_reserve_pct: float
    target_invested_floor_pct: float
    is_underinvested: bool
    deployment_gap_pct: float
    available_deployment_pct: float
    regime_label: str | None
    bias: str
    bias_summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class CapitalDeploymentPolicy:
    market_regime: dict[str, Any] | None = None
    baseline_min_cash_reserve_pct: float = BASELINE_MIN_CASH_RESERVE_PCT
    cash_reserve_adjustments_by_regime: dict[str, float] = field(
        default_factory=lambda: dict(CASH_RESERVE_ADJUSTMENTS_BY_REGIME)
    )
    default_target_invested_floor_pct: float = DEFAULT_TARGET_INVESTED_FLOOR_PCT
    risk_on_target_invested_floor_pct: float = TARGET_INVESTED_FLOOR_BY_REGIME["risk_on"]
    trend_target_invested_floor_pct: float = TARGET_INVESTED_FLOOR_BY_REGIME["trend"]
    risk_off_target_invested_floor_pct: float = TARGET_INVESTED_FLOOR_BY_REGIME["risk_off"]
    unknown_target_invested_floor_pct: float = TARGET_INVESTED_FLOOR_BY_REGIME["unknown"]
    chop_target_invested_floor_pct: float = TARGET_INVESTED_FLOOR_BY_REGIME["chop"]

    def evaluate(
        self,
        *,
        account: dict[str, Any] | None,
        positions: list[dict[str, Any]],
    ) -> CapitalDeploymentAssessment | None:
        equity = self._coerce_float(account, "equity")
        cash = self._coerce_float(account, "cash")
        if equity <= 0:
            return None

        if cash < 0:
            cash = 0.0

        invested_value = self._resolve_invested_value(account=account, positions=positions, equity=equity, cash=cash)
        cash_pct = round(min(max(cash / equity, 0.0), 1.0), 4)
        invested_pct = round(min(max(invested_value / equity, 0.0), 1.0), 4)
        regime_label = self._regime_label()
        min_cash_reserve_pct = self._min_cash_reserve_pct(regime_label)
        target_invested_floor_pct = self._target_invested_floor_pct(regime_label)
        is_underinvested = invested_pct < target_invested_floor_pct
        deployment_gap_pct = round(max(target_invested_floor_pct - invested_pct, 0.0), 4)
        available_deployment_pct = round(max(cash_pct - min_cash_reserve_pct, 0.0), 4)
        bias = self._bias_for(is_underinvested=is_underinvested, regime_label=regime_label, deployment_gap_pct=deployment_gap_pct)
        bias_summary = self._bias_summary(
            bias=bias,
            regime_label=regime_label,
            cash_pct=cash_pct,
            invested_pct=invested_pct,
            target_invested_floor_pct=target_invested_floor_pct,
            deployment_gap_pct=deployment_gap_pct,
        )

        return CapitalDeploymentAssessment(
            equity=round(equity, 2),
            cash=round(cash, 2),
            invested_value=round(invested_value, 2),
            cash_pct=cash_pct,
            invested_pct=invested_pct,
            min_cash_reserve_pct=min_cash_reserve_pct,
            target_invested_floor_pct=target_invested_floor_pct,
            is_underinvested=is_underinvested,
            deployment_gap_pct=deployment_gap_pct,
            available_deployment_pct=available_deployment_pct,
            regime_label=regime_label,
            bias=bias,
            bias_summary=bias_summary,
        )

    @staticmethod
    def _coerce_float(payload: dict[str, Any] | None, key: str) -> float:
        if not isinstance(payload, dict):
            return 0.0
        value = payload.get(key, 0.0)
        try:
            return float(value or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _resolve_invested_value(
        self,
        *,
        account: dict[str, Any] | None,
        positions: list[dict[str, Any]],
        equity: float,
        cash: float,
    ) -> float:
        account_invested = max(equity - cash, 0.0)
        positive_position_value = 0.0
        for position in positions:
            qty = self._coerce_float(position, "qty")
            market_value = self._coerce_float(position, "market_value")
            if qty > 0 and market_value > 0:
                positive_position_value += market_value
        return round(max(account_invested, positive_position_value), 2)

    def _regime_label(self) -> str | None:
        if not isinstance(self.market_regime, dict):
            return None
        label = self.market_regime.get("label")
        return str(label) if label is not None else None

    def _min_cash_reserve_pct(self, regime_label: str | None) -> float:
        adjustment = self.cash_reserve_adjustments_by_regime.get(regime_label or "", 0.0)
        return round(max(self.baseline_min_cash_reserve_pct + adjustment, 0.0), 4)

    def _target_invested_floor_pct(self, regime_label: str | None) -> float:
        if regime_label == "risk_on":
            return self.risk_on_target_invested_floor_pct
        if regime_label == "trend":
            return self.trend_target_invested_floor_pct
        if regime_label == "risk_off":
            return self.risk_off_target_invested_floor_pct
        if regime_label in {None, "unknown"}:
            return self.unknown_target_invested_floor_pct
        if regime_label == "chop":
            return self.chop_target_invested_floor_pct
        return self.default_target_invested_floor_pct

    @staticmethod
    def _bias_for(*, is_underinvested: bool, regime_label: str | None, deployment_gap_pct: float) -> str:
        if not is_underinvested:
            return "balanced"
        if regime_label == "risk_off":
            return "watchful_deploy"
        if deployment_gap_pct >= 0.15:
            return "deploy"
        return "nudge_deploy"

    @staticmethod
    def _bias_summary(
        *,
        bias: str,
        regime_label: str | None,
        cash_pct: float,
        invested_pct: float,
        target_invested_floor_pct: float,
        deployment_gap_pct: float,
    ) -> str:
        regime_text = regime_label or "unknown"
        if bias == "deploy":
            return (
                f"Portfolio is underinvested versus its {target_invested_floor_pct:.0%} floor in a {regime_text} regime: "
                f"cash is {cash_pct:.0%}, invested exposure is {invested_pct:.0%}, and the deployment gap is {deployment_gap_pct:.0%}. "
                "The policy target is roughly a 20-25% cash reserve in constructive tapes, not 40%+ idle cash. Do not force trades, but clean policy-compliant deployment ideas — including bonds or gold when equities are weak — deserve extra attention."
            )
        if bias == "watchful_deploy":
            return (
                f"Portfolio is modestly underinvested versus its defensive {target_invested_floor_pct:.0%} floor in a {regime_text} regime. "
                "Keep the reserve near policy levels and look first to bonds or gold before tolerating large idle cash balances."
            )
        if bias == "nudge_deploy":
            return (
                f"Portfolio is slightly below its invested floor ({invested_pct:.0%} vs {target_invested_floor_pct:.0%}). "
                "Do not force trades, but avoid treating idle cash as automatically optimal when bonds, gold, or cleaner long setups are available."
            )
        return (
            f"Portfolio exposure is at or above the current invested floor ({invested_pct:.0%} vs {target_invested_floor_pct:.0%}) "
            f"for the {regime_text} regime."
        )


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def load_latest_market_regime(project_root: Path | None = None) -> dict[str, Any] | None:
    root = project_root or _project_root()
    market_dir = root / "data" / "market"
    if not market_dir.exists():
        return None

    snapshots = sorted(market_dir.glob("*.json"))
    for snapshot_path in reversed(snapshots):
        try:
            payload = json.loads(snapshot_path.read_text())
        except Exception:
            continue
        market_regime = payload.get("market_regime")
        if isinstance(market_regime, dict):
            return market_regime
    return None


def build_policy_context(
    *,
    positions: list[dict[str, Any]],
    market_regime: dict[str, Any] | None = None,
    account: dict[str, Any] | None = None,
    project_root: Path | None = None,
) -> StrategyPolicyContext:
    resolved_regime = market_regime if market_regime is not None else load_latest_market_regime(project_root)
    return StrategyPolicyContext(positions=positions, market_regime=resolved_regime, account=account)


class StrategyPolicy:
    def __init__(
        self,
        positions: list[dict[str, Any]],
        market_regime: dict[str, Any] | None = None,
        account: dict[str, Any] | None = None,
    ):
        self.positions = positions
        self.market_regime = market_regime
        self.account = account

    @classmethod
    def from_context(cls, context: StrategyPolicyContext) -> "StrategyPolicy":
        return cls(positions=context.positions, market_regime=context.market_regime, account=context.account)

    def evaluate_capital_deployment(self) -> CapitalDeploymentAssessment | None:
        return CapitalDeploymentPolicy(market_regime=self.market_regime).evaluate(
            account=self.account,
            positions=self.positions,
        )

    def allow_stock_buy(self, symbol: str) -> PolicyDecision:
        regime_label = self._regime_label()
        concentration_guard = self._theme_concentration_guard(symbol)
        if concentration_guard is not None:
            return concentration_guard
        return PolicyDecision(
            permission="stock_buy",
            allowed=True,
            reason="stock buys are enabled by the default conservative policy",
            details={
                "symbol": symbol.upper(),
                "regime_label": regime_label,
                "regime_status": self._regime_status(),
            },
        )

    def allow_stock_sell(self, symbol: str) -> PolicyDecision:
        long_shares = self._long_shares(symbol)
        if long_shares > 0:
            return PolicyDecision(
                permission="stock_sell",
                allowed=True,
                reason="existing long shares are available to sell",
                details={"symbol": symbol.upper(), "long_shares": long_shares},
            )
        return PolicyDecision(
            permission="naked_short_stock",
            allowed=False,
            reason="no existing long shares are available to sell; naked short stock is disabled by policy",
            details={"symbol": symbol.upper(), "long_shares": long_shares},
        )

    def allow_naked_short_sell(self, symbol: str) -> PolicyDecision:
        return PolicyDecision(
            permission="naked_short_stock",
            allowed=False,
            reason="naked short stock is disabled by the default conservative policy",
            details={"symbol": symbol.upper()},
        )

    def allow_covered_call(self, symbol: str) -> PolicyDecision:
        long_shares = self._long_shares(symbol)
        eligible_contracts = floor(long_shares / 100)
        regime_label = self._regime_label()
        regime_status = self._regime_status()

        if eligible_contracts <= 0:
            return PolicyDecision(
                permission="covered_call",
                allowed=False,
                reason="covered calls require at least 100 long shares per contract",
                details={
                    "symbol": symbol.upper(),
                    "long_shares": long_shares,
                    "eligible_contracts": eligible_contracts,
                    "regime_label": regime_label,
                    "regime_status": regime_status,
                },
            )

        if regime_label in {None, "unknown"} or regime_status not in {None, "ok"}:
            return PolicyDecision(
                permission="covered_call",
                allowed=False,
                reason="market regime is unavailable or unknown; covered calls stay disabled by default",
                details={
                    "symbol": symbol.upper(),
                    "long_shares": long_shares,
                    "eligible_contracts": eligible_contracts,
                    "regime_label": regime_label,
                    "regime_status": regime_status,
                },
            )

        if regime_label == "risk_off":
            return PolicyDecision(
                permission="covered_call",
                allowed=False,
                reason="market regime is risk_off; covered calls are vetoed by policy",
                details={
                    "symbol": symbol.upper(),
                    "long_shares": long_shares,
                    "eligible_contracts": eligible_contracts,
                    "regime_label": regime_label,
                    "regime_status": regime_status,
                },
            )

        return PolicyDecision(
            permission="covered_call",
            allowed=True,
            reason="eligible covered-call inventory exists and market regime did not veto the trade",
            details={
                "symbol": symbol.upper(),
                "long_shares": long_shares,
                "eligible_contracts": eligible_contracts,
                "regime_label": regime_label,
                "regime_status": regime_status,
            },
        )

    def allow_uncovered_option(self, symbol: str) -> PolicyDecision:
        return PolicyDecision(
            permission="uncovered_option",
            allowed=False,
            reason="uncovered options are disabled by the default conservative policy",
            details={"symbol": symbol.upper()},
        )

    def allow_defined_risk_option_buy(self, symbol: str, trade_expression: dict[str, Any] | None) -> PolicyDecision:
        trade_expression = trade_expression or {}
        structure = str(trade_expression.get("structure") or "").lower()
        if str(trade_expression.get("asset_class") or "").lower() != "option":
            return PolicyDecision(
                permission="defined_risk_option_buy",
                allowed=False,
                reason="signal does not carry an option trade expression",
                details={"symbol": symbol.upper(), "structure": structure or None},
            )
        if not bool(trade_expression.get("defined_risk")):
            return PolicyDecision(
                permission="defined_risk_option_buy",
                allowed=False,
                reason="only defined-risk option buys are allowed by policy",
                details={"symbol": symbol.upper(), "structure": structure or None},
            )
        if structure != "long_call":
            return PolicyDecision(
                permission="defined_risk_option_buy",
                allowed=False,
                reason=(
                    f"unsupported option structure for execution: {structure or 'unknown'}; "
                    "policy currently permits only single-leg long calls"
                ),
                details={"symbol": symbol.upper(), "structure": structure or None},
            )
        if trade_expression.get("same_day_timing") is True:
            return PolicyDecision(
                permission="defined_risk_option_buy",
                allowed=False,
                reason="defined-risk option buys require a multi-day swing thesis; same-day timing trades are blocked",
                details={"symbol": symbol.upper(), "structure": structure, "time_horizon": trade_expression.get("time_horizon")},
            )
        if trade_expression.get("time_horizon") not in (None, "", "multi_day_swing"):
            return PolicyDecision(
                permission="defined_risk_option_buy",
                allowed=False,
                reason="defined-risk option buys require an explicit multi-day swing thesis",
                details={"symbol": symbol.upper(), "structure": structure, "time_horizon": trade_expression.get("time_horizon")},
            )
        return PolicyDecision(
            permission="defined_risk_option_buy",
            allowed=True,
            reason="defined-risk single-leg long calls are allowed in paper swing experiment mode when the thesis is multi-day",
            details={"symbol": symbol.upper(), "structure": structure, "time_horizon": trade_expression.get("time_horizon") or "multi_day_swing"},
        )

    def _long_shares(self, symbol: str) -> float:
        target = symbol.upper()
        for position in self.positions:
            if str(position.get("symbol", "")).upper() != target:
                continue
            qty = float(position.get("qty", 0.0))
            if qty > 0:
                return qty
        return 0.0

    def _regime_label(self) -> str | None:
        if not isinstance(self.market_regime, dict):
            return None
        label = self.market_regime.get("label")
        return str(label) if label is not None else None

    def _regime_status(self) -> str | None:
        if not isinstance(self.market_regime, dict):
            return None
        status = self.market_regime.get("status")
        return str(status) if status is not None else None

    def _theme_concentration_guard(self, symbol: str) -> PolicyDecision | None:
        exposures = long_position_theme_exposure(self.positions)
        invested_value = round(sum(exposures.values()), 2)
        if invested_value <= 0:
            return None

        bucket = theme_bucket_for_symbol(symbol)
        bucket_value = round(exposures.get(bucket, 0.0), 2)
        bucket_pct_of_invested = round(bucket_value / invested_value, 4)
        if bucket_pct_of_invested < THEME_CONCENTRATION_LIMIT_PCT:
            return None

        return PolicyDecision(
            permission="stock_buy",
            allowed=False,
            reason=(
                f"theme concentration guard: {bucket} already represents {bucket_pct_of_invested:.0%} "
                f"of invested capital, above the {THEME_CONCENTRATION_LIMIT_PCT:.0%} cap"
            ),
            details={
                "symbol": symbol.upper(),
                "theme_bucket": bucket,
                "theme_bucket_value": bucket_value,
                "theme_bucket_pct_of_invested": bucket_pct_of_invested,
                "max_theme_bucket_pct_of_invested": THEME_CONCENTRATION_LIMIT_PCT,
                "invested_value": invested_value,
                "theme_exposure": {name: round(value / invested_value, 4) for name, value in sorted(exposures.items())},
            },
        )
