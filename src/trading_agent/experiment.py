"""Experiment-mode helpers for explicit behavior forks."""

from __future__ import annotations

import json
import os
from pathlib import Path

from trading_agent.policy_constants import PASSIVE_BETA_SYMBOLS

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
_ADVENTUROUS_EXPERIMENT_MODES = frozenset({"adventurous_swing", "adventurous-swing"})
_SWING_EXPERIMENT_MODES = (
    frozenset({"swing", "swing_trade", "swing-trade"})
    | _SLOW_SWING_EXPERIMENT_MODES
    | _ADVENTUROUS_EXPERIMENT_MODES
)
_EXPERIMENT_ENV_KEYS = ("EXPERIMENT_MODE", "TRADING_EXPERIMENT_MODE")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_EXPERIMENT_KILL_SWITCH_PATH = _PROJECT_ROOT / "data" / "state" / "experiment_kill_switch.json"


def _experiment_terminated() -> bool:
    """Return True if a monthly assessment has failed and terminated the
    experimental mode. The monthly synthesis writes this file on failure.

    When active, adventurous_swing is forcibly downgraded to slow_swing and
    all experimental candidate sources (congressional, CSP, etc.) shut down.
    Normal slow_swing debates continue unaffected.
    """
    try:
        if not _EXPERIMENT_KILL_SWITCH_PATH.exists():
            return False
        data = json.loads(_EXPERIMENT_KILL_SWITCH_PATH.read_text())
        return bool(data.get("active"))
    except (OSError, json.JSONDecodeError):
        return False


def get_experiment_mode() -> str:
    requested = ""
    for key in _EXPERIMENT_ENV_KEYS:
        value = os.getenv(key, "").strip().lower()
        if value:
            requested = value
            break
    if not requested:
        requested = "slow_swing"
    # Termination clamp: adventurous → slow_swing when experiment killed.
    if requested in _ADVENTUROUS_EXPERIMENT_MODES and _experiment_terminated():
        return "slow_swing"
    return requested


def is_swing_experiment_mode() -> bool:
    return get_experiment_mode() in _SWING_EXPERIMENT_MODES


def is_slow_swing_mode() -> bool:
    return get_experiment_mode() in _SLOW_SWING_EXPERIMENT_MODES


def is_adventurous_mode() -> bool:
    """Adventurous mode enables experimental candidate sources (congressional
    copy-trade, CSP wheel, tighter trailing stops). Automatically downgrades
    to slow_swing via `get_experiment_mode` when the experiment kill switch
    is active.
    """
    return get_experiment_mode() in _ADVENTUROUS_EXPERIMENT_MODES


def allow_swing_defined_risk_options() -> bool:
    """Experiment v2: swing mode may propose defined-risk options ideas."""
    return is_swing_experiment_mode()


def is_passive_beta_symbol(symbol: str | None) -> bool:
    return str(symbol or "").upper() in PASSIVE_BETA_SYMBOLS


def is_single_name_swing_symbol(symbol: str | None) -> bool:
    normalized = str(symbol or "").upper()
    return bool(normalized) and normalized not in _NON_SINGLE_NAME_SYMBOLS
