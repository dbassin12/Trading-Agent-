"""Post-debate Opus explanation step.

Read-only and non-authoritative: this module never decides anything. It
assembles a clean packet from the artifacts the debate already produced,
hands it to Claude Opus via `claude -p`, and persists Opus's structured
operator-facing explanation.

Pipeline integration: invoked as Stage 9 in `scripts/run_debate.sh`,
*after* execution handoff so `execution_status` is fresh. A failure here
must never block the pipeline — every code path returns a structured
result and the CLI entry exits 0 even when Opus fails.

See docs/OPUS_EXPLANATION_INPUT_SCHEMA.md for the authoritative schema.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone

from trading_agent._claude_cli_env import clean_env_for_claude_cli
from pathlib import Path
from typing import Any

from trading_agent.artifacts.artifact_io import write_artifact
from trading_agent.artifacts.explanation_schema import EXPLANATION_OPUS_FIELDS
from trading_agent.sizing import classify_sizing

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

OPUS_TIMEOUT_SECONDS = 180
OPUS_RETRY_TIMEOUT_SECONDS = 60
OPUS_MODEL = "opus"

# Health tracking: emit a Discord/Telegram ping when Opus has failed this many
# runs in a row, then reset so we don't re-ping on every subsequent failure.
EXPLANATION_HEALTH_PATH = Path("data/state/explanation_health.json")
NOTIFY_AFTER_CONSECUTIVE_FAILURES = 3
NOTIFY_SCRIPT_PATH = Path.home() / ".openclaw/workspace/scripts/notify.sh"
NOTIFY_TIMEOUT_SECONDS = 15

_SYSTEM_PROMPT = """\
You are the Explanation Agent for an autonomous trading desk. You are read-only
and non-authoritative. The trade decision has already been made and executed.
Your only job is to explain it in plain English to the desk operator.

You will receive a JSON packet describing what happened. Produce a JSON object
with exactly these fields:

- headline: one short phrase, e.g. "Reduced-size AMZN buy" or "Held cash, no qualifying setup"
- what_happened: one factual sentence
- why_this_trade: 1-2 sentences explaining why this name (or why no trade). Extract alternatives from debate.scout_thesis if relevant.
- why_now: 1-2 sentences citing market regime + timing
- why_not_bigger: 1-2 sentences explaining sizing (or "n/a" if hold). Phrase in plain English. Do NOT cite raw confidence numbers like 0.53.
- main_risks: array of 2-4 short strings drawn from sage_critique. Real risks, not boilerplate.
- operator_take: one honest sentence — the desk's read on this decision.

Hard constraints (CRITICAL — read carefully):
- Output ONLY the JSON object. The first character of your response must be `{` and the last must be `}`.
- No preamble. No commentary. No "★ Insight" blocks. No markdown code fences. No "Here is the explanation:" text. Nothing before the `{` or after the `}`.
- Do not invent facts that are not in the packet.
- Use thesis language (e.g. "confirmed breakout", "deployment gap", "overbought RSI"), not numeric phrases like "avg confidence 0.53".
- If decision.action is "hold" or "blocked", reframe: "why_this_trade" becomes why we held; "why_not_bigger" can be "n/a — no trade was placed".
"""

def _extract_json_object(raw: str) -> dict[str, Any] | None:
    """Best-effort JSON extraction.

    First try strict parse; then scan for any `{` offset and ask the JSON
    decoder to parse from that point. This is more robust than a greedy regex
    because Opus preambles can themselves contain literal `{` / `}` characters
    when describing the output contract.
    """
    cleaned = raw.strip()
    try:
        candidate = json.loads(cleaned)
        return candidate if isinstance(candidate, dict) else None
    except json.JSONDecodeError:
        pass

    decoder = json.JSONDecoder()
    for start in (idx for idx, char in enumerate(cleaned) if char == "{"):
        try:
            candidate, _end = decoder.raw_decode(cleaned[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict):
            return candidate
    return None


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _read_text_or_fallback(text_path: Path, fallback_json_path: Path, fallback_key: str) -> str:
    """Prefer the .txt reasoning file; fall back to the JSON's reasoning field."""
    if text_path.exists():
        return text_path.read_text().strip()
    if fallback_json_path.exists():
        try:
            return str(json.loads(fallback_json_path.read_text()).get(fallback_key, "")).strip()
        except (json.JSONDecodeError, AttributeError):
            return ""
    return ""


def _derive_what_changed(
    gpt_initial: dict[str, Any],
    gpt_rebuttal: dict[str, Any],
    convergence: str,
) -> str:
    initial_action = gpt_initial.get("action", "")
    rebuttal_action = gpt_rebuttal.get("action", "")
    initial_conf = float(gpt_initial.get("confidence", 0.0) or 0.0)
    rebuttal_conf = float(gpt_rebuttal.get("confidence", 0.0) or 0.0)
    if initial_action and rebuttal_action and initial_action != rebuttal_action:
        return (
            f"Scout reversed: {initial_action} → {rebuttal_action} "
            f"after Sage critique (convergence: {convergence})"
        )
    delta = rebuttal_conf - initial_conf
    if abs(delta) < 0.05:
        return f"Scout held thesis at similar conviction through rebuttal ({convergence})"
    if delta < 0:
        return (
            f"Scout held {initial_action} but tightened sizing/conviction "
            f"after accepting parts of Sage's critique ({convergence})"
        )
    return (
        f"Scout strengthened {initial_action} thesis after rebuttal ({convergence})"
    )


def build_packet_from_data(
    *,
    signal: dict[str, Any],
    consensus: dict[str, Any],
    market: dict[str, Any],
    gpt_analysis: dict[str, Any],
    gpt_rebuttal: dict[str, Any],
    claude_analysis: dict[str, Any],
    scout_text: str,
    sage_text: str,
    rebuttal_text: str,
    artifact_paths: dict[str, str],
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Pure packet construction — no I/O. Tests use this directly."""
    decision = consensus.get("decision", {})
    portfolio_context = signal.get("portfolio_context", {}) or {}
    regime = market.get("market_regime", {}) or {}
    sector_posture = regime.get("sector_posture", {}) or {}
    volatility = regime.get("volatility_proxy", {}) or {}

    sizing_facts = classify_sizing(
        size_multiplier=float(decision.get("size_multiplier", 0.0) or 0.0),
        gpt_confidence=float(decision.get("gpt_confidence", 0.0) or 0.0),
        claude_confidence=float(decision.get("claude_confidence", 0.0) or 0.0),
    )

    return {
        "generated_at": generated_at or _now_iso(),
        "signal_id": consensus.get("signal_id") or signal.get("signal_id"),
        "mode": consensus.get("mode") or signal.get("decision_window"),
        "decision": {
            "action": decision.get("action"),
            "symbol": decision.get("symbol"),
            "side": decision.get("side"),
            "size_multiplier": decision.get("size_multiplier"),
            "reason": decision.get("reason"),
            "convergence": decision.get("convergence"),
            "gpt_action": decision.get("gpt_action"),
            "claude_action": decision.get("claude_action"),
            "gpt_confidence": decision.get("gpt_confidence"),
            "claude_confidence": decision.get("claude_confidence"),
            "approved_for_execution": signal.get("approved_for_execution"),
            "execution_status": signal.get("execution_status"),
        },
        "regime": {
            "label": regime.get("label"),
            "summary": regime.get("summary"),
            "sector_leader": sector_posture.get("leader"),
            "sector_laggard": sector_posture.get("laggard"),
            "volatility_state": volatility.get("state"),
            "deployment_bias": portfolio_context.get("bias"),
        },
        "portfolio": {
            "equity": portfolio_context.get("equity"),
            "cash": portfolio_context.get("cash"),
            "cash_pct": portfolio_context.get("cash_pct"),
            "invested_pct": portfolio_context.get("invested_pct"),
            "deployment_context": {
                "is_underinvested": portfolio_context.get("is_underinvested"),
                "target_invested_floor_pct": portfolio_context.get("target_invested_floor_pct"),
                "deployment_gap_pct": portfolio_context.get("deployment_gap_pct"),
                "available_deployment_pct": portfolio_context.get("available_deployment_pct"),
                "bias_summary": portfolio_context.get("bias_summary"),
            },
        },
        "sizing_context": {
            **sizing_facts,
            "valuation_summary": signal.get("valuation_summary"),
            "risk_summary": signal.get("risk_summary"),
        },
        "debate": {
            "scout_thesis": scout_text,
            "sage_critique": sage_text,
            "rebuttal": rebuttal_text,
            "what_changed": _derive_what_changed(
                gpt_analysis, gpt_rebuttal, decision.get("convergence", "n/a")
            ),
        },
        "artifacts": artifact_paths,
    }


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text())
        return loaded if isinstance(loaded, dict) else {}
    except json.JSONDecodeError:
        return {}


def build_packet_from_disk(
    *,
    root_dir: Path | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Read every input artifact from `root_dir` and assemble the packet."""
    root = root_dir or _PROJECT_ROOT
    signals_dir = root / "data" / "signals"
    market_dir = root / "data" / "market"

    signal = _load_json(signals_dir / "latest_signal.json")
    consensus = _load_json(signals_dir / "consensus.json")
    gpt_analysis = _load_json(signals_dir / "gpt_analysis.json")
    gpt_rebuttal = _load_json(signals_dir / "gpt_rebuttal.json")
    claude_analysis = _load_json(signals_dir / "claude_analysis.json")

    market_path_str = consensus.get("market_snapshot_path")
    if market_path_str:
        market_path = Path(market_path_str)
    else:
        candidates = sorted(market_dir.glob("*.json"))
        market_path = candidates[-1] if candidates else market_dir / "missing.json"
    market = _load_json(market_path)

    scout_text = _read_text_or_fallback(
        signals_dir / "atlas_full_reasoning.txt",
        signals_dir / "gpt_analysis.json",
        "reasoning",
    )
    sage_text = _read_text_or_fallback(
        signals_dir / "sage_full_reasoning.txt",
        signals_dir / "claude_analysis.json",
        "reasoning",
    )
    rebuttal_text = _read_text_or_fallback(
        signals_dir / "atlas_rebuttal_reasoning.txt",
        signals_dir / "gpt_rebuttal.json",
        "reasoning",
    )

    artifact_paths = {
        "signal_path": str((signals_dir / "latest_signal.json").relative_to(root)),
        "consensus_path": str((signals_dir / "consensus.json").relative_to(root)),
        "market_snapshot_path": str(market_path) if market_path.is_absolute() else str(market_path),
        "scout_reasoning_path": str((signals_dir / "atlas_full_reasoning.txt").relative_to(root)),
        "sage_reasoning_path": str((signals_dir / "sage_full_reasoning.txt").relative_to(root)),
        "rebuttal_reasoning_path": str((signals_dir / "atlas_rebuttal_reasoning.txt").relative_to(root)),
    }

    return build_packet_from_data(
        signal=signal,
        consensus=consensus,
        market=market,
        gpt_analysis=gpt_analysis,
        gpt_rebuttal=gpt_rebuttal,
        claude_analysis=claude_analysis,
        scout_text=scout_text,
        sage_text=sage_text,
        rebuttal_text=rebuttal_text,
        artifact_paths=artifact_paths,
        generated_at=generated_at,
    )


def _failure_stub(packet: dict[str, Any], error: str, raw_output: str = "") -> dict[str, Any]:
    return {
        "signal_id": packet.get("signal_id"),
        "generated_at": _now_iso(),
        "status": "failed",
        "error": error,
        "raw_output": raw_output[:4000],
    }


def _success_payload(packet: dict[str, Any], opus_dict: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "signal_id": packet.get("signal_id"),
        "generated_at": _now_iso(),
        "status": "ok",
    }
    for field in EXPLANATION_OPUS_FIELDS:
        payload[field] = opus_dict.get(field)
    return payload


def _invoke_claude(prompt: str, timeout: int) -> subprocess.CompletedProcess[str]:
    # Strip env vars that would force API-key auth instead of Claude Max OAuth.
    # Matters when this module runs from inside a Claude Code session.
    return subprocess.run(
        ["claude", "-p", "--model", OPUS_MODEL, "--max-turns", "1", "--tools", ""],
        input=prompt,
        env=clean_env_for_claude_cli(),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def run_explanation(
    packet: dict[str, Any],
    *,
    timeout: int = OPUS_TIMEOUT_SECONDS,
    retry_timeout: int = OPUS_RETRY_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Invoke Opus on the packet. Always returns a dict — never raises."""
    prompt = f"{_SYSTEM_PROMPT}\n\n<PACKET>\n{json.dumps(packet, indent=2)}\n</PACKET>\n"
    last_error = ""
    raw_output = ""
    for attempt_timeout in (timeout, retry_timeout):
        try:
            result = _invoke_claude(prompt, attempt_timeout)
        except subprocess.TimeoutExpired:
            last_error = f"claude -p timed out after {attempt_timeout}s"
            continue
        except FileNotFoundError:
            return _failure_stub(packet, "claude CLI not found in PATH")
        raw_output = (result.stdout or "").strip()
        if result.returncode != 0:
            last_error = f"claude exited {result.returncode}: {(result.stderr or '').strip()[:500]}"
            continue
        opus_dict = _extract_json_object(raw_output)
        if opus_dict is None:
            last_error = "opus output did not contain a parseable JSON object"
            continue
        return _success_payload(packet, opus_dict)
    return _failure_stub(packet, last_error or "unknown failure", raw_output)


def _default_health_state() -> dict[str, Any]:
    return {
        "consecutive_failures": 0,
        "last_success_at": None,
        "last_failure_at": None,
        "last_error": None,
    }


def _load_health(root: Path) -> dict[str, Any]:
    path = root / EXPLANATION_HEALTH_PATH
    if not path.exists():
        return _default_health_state()
    try:
        loaded = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return _default_health_state()
    if not isinstance(loaded, dict):
        return _default_health_state()
    state = _default_health_state()
    state.update(loaded)
    return state


def _save_health(root: Path, state: dict[str, Any]) -> None:
    path = root / EXPLANATION_HEALTH_PATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2))
    except OSError:
        # Health tracking must never block the pipeline.
        pass


def _fire_notify(message: str) -> None:
    """Shell out to the shared notify.sh helper. Silent on every failure mode."""
    if not NOTIFY_SCRIPT_PATH.exists():
        return
    try:
        subprocess.run(
            ["bash", str(NOTIFY_SCRIPT_PATH), message],
            capture_output=True,
            timeout=NOTIFY_TIMEOUT_SECONDS,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        pass


def _update_health(root: Path, explanation: dict[str, Any]) -> dict[str, Any]:
    """Record success/failure into the health file; fire notify on N-in-a-row."""
    state = _load_health(root)
    now = _now_iso()
    if explanation.get("status") == "ok":
        state["consecutive_failures"] = 0
        state["last_success_at"] = now
    else:
        state["consecutive_failures"] = int(state.get("consecutive_failures", 0) or 0) + 1
        state["last_failure_at"] = now
        state["last_error"] = explanation.get("error", "")
        if state["consecutive_failures"] >= NOTIFY_AFTER_CONSECUTIVE_FAILURES:
            _fire_notify(
                f"🚨 Opus explanation failing {state['consecutive_failures']}x in a row"
            )
            # Reset so the next failure doesn't immediately re-ping.
            state["consecutive_failures"] = 0
    _save_health(root, state)
    return state


def main(*, root_dir: Path | None = None) -> dict[str, Any]:
    """CLI entry point. Returns the explanation dict for callers; exits 0 on failure."""
    root = root_dir or _PROJECT_ROOT
    packet = build_packet_from_disk(root_dir=root)
    write_artifact("explanation_input", packet, root_dir=root)
    explanation = run_explanation(packet)
    write_artifact("explanation", explanation, root_dir=root)
    _update_health(root, explanation)
    return explanation


if __name__ == "__main__":
    main()
