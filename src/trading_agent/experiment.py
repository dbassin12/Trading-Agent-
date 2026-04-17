"""Experiment-mode helpers for explicit behavior forks."""

from __future__ import annotations

import os

PASSIVE_BETA_SYMBOLS = frozenset({"SPY", "QQQ", "VTI", "DIA", "IWM"})
_NON_SINGLE_NAME_SYMBOLS = PASSIVE_BETA_SYMBOLS | frozenset(
    {
        "SMH",
        "XLF",
        "XLE",
        "XLV",
        "TLT",
        "IEF",
        "SGOV",
        "GLD",
        "USO",
    }
)
_SLOW_SWING_EXPERIMENT_MODES = frozenset({"slow_swing", "slow-swing"})
_SWING_EXPERIMENT_MODES = frozenset({"swing", "swing_trade", "swing-trade"}) | _SLOW_SWING_EXPERIMENT_MODES
_EXPERIMENT_ENV_KEYS = ("EXPERIMENT_MODE", "TRADING_EXPERIMENT_MODE")


def get_experiment_mode() -> str:
    for key in _EXPERIMENT_ENV_KEYS:
        value = os.getenv(key, "").strip().lower()
        if value:
            return value
    return "slow_swing"


def is_swing_experiment_mode() -> bool:
    return get_experiment_mode() in _SWING_EXPERIMENT_MODES


def is_slow_swing_mode() -> bool:
    return get_experiment_mode() in _SLOW_SWING_EXPERIMENT_MODES


def allow_swing_defined_risk_options() -> bool:
    """Experiment v2: swing mode may propose defined-risk options ideas."""
    return is_swing_experiment_mode()


def is_passive_beta_symbol(symbol: str | None) -> bool:
    return str(symbol or "").upper() in PASSIVE_BETA_SYMBOLS


def is_single_name_swing_symbol(symbol: str | None) -> bool:
    normalized = str(symbol or "").upper()
    return bool(normalized) and normalized not in _NON_SINGLE_NAME_SYMBOLS
