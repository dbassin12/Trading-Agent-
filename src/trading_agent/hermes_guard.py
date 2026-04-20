"""Hermes Guard — tiered coaching kill-switch (pure Python, no LLM).

Runs as Step 0 of run_debate.sh, BEFORE brief injection.

Logic:
  - Rolling 20-debate window: compare briefed vs control win rates
  - 5% degradation (briefed < control - 0.05): WARNING + notify
  - 10% degradation (briefed < control - 0.10 OR < baseline - 0.10): DISABLE coaching
  - Insufficient data (< 20 briefed or < 10 control): exit silently
  - Recovery: kill switch active + new brief exists + 20 debates since activation → auto-clear
"""

import json
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from trading_agent.scorekeeper import Scorekeeper

logger = logging.getLogger(__name__)

_project_root = Path(__file__).resolve().parent.parent.parent
HERMES_DIR = _project_root / "data" / "hermes"
KILL_SWITCH_PATH = HERMES_DIR / "hermes_kill_switch.json"
BASELINE_PATH = HERMES_DIR / "baseline.json"
NOTIFY_SCRIPT = Path.home() / ".openclaw" / "workspace" / "scripts" / "notify.sh"


def _notify(msg: str) -> None:
    """Fire notification via notify.sh (best effort)."""
    if NOTIFY_SCRIPT.exists():
        try:
            subprocess.run(["bash", str(NOTIFY_SCRIPT), msg], timeout=10, capture_output=True)
        except Exception:
            pass
    logger.warning(msg)


def _read_json(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, KeyError):
            pass
    return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))


def is_kill_switch_active() -> bool:
    data = _read_json(KILL_SWITCH_PATH)
    return data.get("active", False)


def run_guard() -> str:
    """Run the hermes guard check. Returns status: "ok", "warning", "disabled", "insufficient_data", "recovered"."""
    HERMES_DIR.mkdir(parents=True, exist_ok=True)
    sk = Scorekeeper()

    # Check for recovery first
    if is_kill_switch_active():
        ks_data = _read_json(KILL_SWITCH_PATH)
        activated_at_id = ks_data.get("activated_at_debate_id", 0)

        # Recovery conditions: kill switch active + new brief exists + 20 debates since activation
        atlas_brief = HERMES_DIR / "atlas_brief.md"
        has_new_brief = atlas_brief.exists() and not (HERMES_DIR / "atlas_brief.md.disabled").exists()

        if has_new_brief and activated_at_id > 0:
            # Count debates since kill switch
            row = sk.conn.execute(
                "SELECT COUNT(*) as cnt FROM debates WHERE id > ?", (activated_at_id,)
            ).fetchone()
            if row["cnt"] >= 20:
                # Auto-recover
                KILL_SWITCH_PATH.unlink(missing_ok=True)
                _notify("Hermes coaching auto-recovered after 20 debates with new briefs")
                sk.close()
                return "recovered"

        sk.close()
        return "disabled"  # Still disabled, no recovery yet

    # Get briefed vs control stats (rolling 20 debates)
    briefed = sk.get_agent_stats("atlas", brief_injected=1, last_n=20)
    control = sk.get_agent_stats("atlas", brief_injected=0, last_n=20)

    # Insufficient data check
    briefed_n = briefed.get("total_scored", 0)
    control_n = control.get("total_scored", 0)

    if briefed_n < 20 or control_n < 10:
        sk.close()
        return "insufficient_data"

    briefed_wr = briefed.get("win_rate", 0)
    control_wr = control.get("win_rate", 0)

    # Check baseline
    baseline = _read_json(BASELINE_PATH)
    baseline_wr = baseline.get("win_rate", None)

    # 10% degradation → DISABLE
    degradation = control_wr - briefed_wr
    baseline_degradation = (baseline_wr - briefed_wr) if baseline_wr is not None else 0

    if degradation >= 0.10 or baseline_degradation >= 0.10:
        # Disable coaching
        # Get latest debate ID for recovery tracking
        latest = sk.conn.execute("SELECT MAX(id) as mid FROM debates").fetchone()
        latest_id = latest["mid"] if latest else 0

        _write_json(KILL_SWITCH_PATH, {
            "active": True,
            "reason": f"Coaching underperforming: briefed={briefed_wr:.1%} vs control={control_wr:.1%}",
            "activated_at": datetime.now().isoformat(),
            "activated_at_debate_id": latest_id,
            "briefed_win_rate": briefed_wr,
            "control_win_rate": control_wr,
        })

        # Rename briefs to .disabled
        for name in ("atlas_brief.md", "sage_brief.md"):
            src = HERMES_DIR / name
            if src.exists():
                src.rename(HERMES_DIR / f"{name}.disabled")

        _notify(
            f"Hermes coaching DISABLED: briefed win rate {briefed_wr:.0%} "
            f"vs control {control_wr:.0%} (>{10}% degradation)"
        )
        sk.close()
        return "disabled"

    # 5% degradation → WARNING
    if degradation >= 0.05:
        _notify(
            f"Hermes coaching WARNING: briefed win rate {briefed_wr:.0%} "
            f"vs control {control_wr:.0%} (>{5}% degradation)"
        )
        sk.close()
        return "warning"

    sk.close()
    return "ok"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    status = run_guard()
    # Attach harness-health probes so run_debate.sh can degrade gracefully
    # when OpenClaw or Hermes is down without touching run_guard's existing
    # coaching-status contract (tests already pin that string).
    try:
        from trading_agent.harness_health import probe_harness_status
        harness = probe_harness_status().to_dict()
    except Exception as exc:  # defensive — probes must never crash the guard
        harness = {
            "openclaw_healthy": False,
            "openclaw_reason": f"probe failed: {exc}",
            "hermes_readable": False,
            "hermes_reason": f"probe failed: {exc}",
            "openclaw_degraded": True,
            "hermes_degraded": True,
        }
    print(json.dumps({"status": status, "harness": harness}))
    # Exit 0 always — the guard informs, run_debate.sh reads the kill switch file
    sys.exit(0)
