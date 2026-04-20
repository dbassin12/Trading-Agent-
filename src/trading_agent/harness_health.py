"""Harness health probes — detect when the OpenClaw gateway or Hermes
data dir is unavailable, so run_debate.sh can degrade gracefully instead of
hanging the whole cycle.

Kept as pure Python with no external dependencies beyond urllib (stdlib),
because this runs at Step 0 of every debate — it must be fast and reliable
even when other parts of the system are misbehaving.

Usage:
    status = probe_harness_status()
    if status.openclaw_degraded:
        # tell run_debate.sh to try claude-cli fallback for Scout
        ...
    if status.hermes_degraded:
        # skip Hermes brief injection for this cycle
        ...
"""

from __future__ import annotations

import json
import logging
import socket
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

logger = logging.getLogger(__name__)
_project_root = Path(__file__).resolve().parent.parent.parent

OPENCLAW_HEALTH_URL = "http://localhost:18789/health"
HEALTH_TIMEOUT_SECONDS = 3.0


@dataclass(frozen=True)
class HarnessStatus:
    openclaw_healthy: bool
    openclaw_reason: str
    hermes_readable: bool
    hermes_reason: str

    @property
    def openclaw_degraded(self) -> bool:
        return not self.openclaw_healthy

    @property
    def hermes_degraded(self) -> bool:
        return not self.hermes_readable

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["openclaw_degraded"] = self.openclaw_degraded
        d["hermes_degraded"] = self.hermes_degraded
        return d


def probe_openclaw(url: str = OPENCLAW_HEALTH_URL, timeout: float = HEALTH_TIMEOUT_SECONDS) -> tuple[bool, str]:
    """Returns (healthy, reason). Never raises."""
    try:
        with urlopen(url, timeout=timeout) as resp:  # noqa: S310 — local health endpoint
            if resp.status != 200:
                return False, f"http {resp.status}"
            body = resp.read(512).decode("utf-8", errors="replace")
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                return False, f"non-json body: {body[:120]!r}"
            # OpenClaw's /health returns {"ok": true, "status": "live"} when healthy.
            if data.get("ok") is True or data.get("status") in ("live", "ok"):
                return True, "live"
            return False, f"unhealthy payload: {data!r}"[:200]
    except (URLError, socket.timeout, TimeoutError) as exc:
        # URLError wraps ConnectionRefused etc. — happens when gateway is not running
        # on port 18789. That's the most common degradation.
        reason = getattr(exc, "reason", exc)
        return False, f"unreachable: {reason}"
    except Exception as exc:  # pragma: no cover — defensive catch-all for this probe
        return False, f"unexpected: {exc}"


def probe_hermes(project_root: Path | None = None) -> tuple[bool, str]:
    """Returns (readable, reason). Never raises.

    Hermes is 'degraded' when its track_record.json is missing or unparseable —
    that's the file the coaching loop depends on. If it's gone, we skip brief
    injection for the cycle instead of potentially injecting stale/garbage
    context into Scout and Sage.
    """
    root = project_root or _project_root
    track_path = root / "data" / "hermes" / "track_record.json"
    if not track_path.exists():
        return False, "track_record.json missing"
    try:
        raw = track_path.read_text()
    except OSError as exc:
        return False, f"read failed: {exc}"
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return False, f"json parse failed: {exc}"
    if not isinstance(payload, dict) or "track_record" not in payload:
        return False, "unexpected schema (no track_record key)"
    return True, "readable"


def probe_harness_status(
    *,
    project_root: Path | None = None,
    openclaw_url: str = OPENCLAW_HEALTH_URL,
    openclaw_timeout: float = HEALTH_TIMEOUT_SECONDS,
) -> HarnessStatus:
    """Run both probes and return the combined status. Cheap and fast."""
    oc_ok, oc_reason = probe_openclaw(url=openclaw_url, timeout=openclaw_timeout)
    hm_ok, hm_reason = probe_hermes(project_root=project_root)
    return HarnessStatus(
        openclaw_healthy=oc_ok,
        openclaw_reason=oc_reason,
        hermes_readable=hm_ok,
        hermes_reason=hm_reason,
    )


if __name__ == "__main__":
    # CLI form: `python -m trading_agent.harness_health` prints JSON.
    # Useful for one-off diagnosis from the operator's shell.
    status = probe_harness_status()
    print(json.dumps(status.to_dict(), indent=2))
