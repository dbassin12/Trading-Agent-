"""Weekly reflection — mines the decision journal + track_record for patterns.

Runs once a week (Sunday 22:00 via cron). Takes:
  - last 7 days of data/decisions/*.json
  - current data/hermes/track_record.json
  - current data/hermes/atlas_brief.md + sage_brief.md

Runs a single Claude Opus call (reflection, not debate). Asks for:
  - winning-pattern summary (which theses paid off)
  - losing-pattern summary (which theses broke)
  - systematic bias observed in either model
  - proposed brief updates (or "no change")

Writes:
  - data/hermes/weekly_synthesis_YYYY-Www.md (always)
  - data/hermes/atlas_brief.md   (only if synthesis proposes a change)
  - data/hermes/sage_brief.md    (only if synthesis proposes a change)
  - bumps learnings.json.brief_version if briefs changed

The synthesis degrades gracefully:
  - <5 decisions → stub result, no brief change
  - claude CLI unavailable / times out → stub result, no brief change
  - unparseable model response → stub result, no brief change

In every case the module exits 0 and writes the synthesis markdown so the
operator can see the status.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from trading_agent._claude_cli_env import clean_env_for_claude_cli
from trading_agent.decision_journal import list_recent_decisions

logger = logging.getLogger(__name__)
_project_root = Path(__file__).resolve().parent.parent.parent

# Minimum decisions required before we let the model update briefs. Below
# this, synthesis is advisory only — protects against overfitting on a
# tiny sample.
MIN_DECISIONS_FOR_BRIEF_UPDATE = 5


def _iso_week_label(today: date | None = None) -> str:
    d = today or datetime.now(timezone.utc).date()
    year, week, _ = d.isocalendar()
    return f"{year}-W{week:02d}"


def _load_track_record(project_root: Path | None = None) -> dict[str, Any]:
    root = project_root or _project_root
    path = root / "data" / "hermes" / "track_record.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def _load_briefs(project_root: Path | None = None) -> tuple[str, str]:
    root = project_root or _project_root
    hermes = root / "data" / "hermes"
    atlas_path = hermes / "atlas_brief.md"
    sage_path = hermes / "sage_brief.md"
    atlas = atlas_path.read_text() if atlas_path.exists() else ""
    sage = sage_path.read_text() if sage_path.exists() else ""
    return atlas, sage


def compose_synthesis_prompt(
    *,
    decisions: list[dict[str, Any]],
    track_record: dict[str, Any],
    atlas_brief: str,
    sage_brief: str,
    week_label: str,
    portfolio_snapshot: dict[str, Any] | None = None,
) -> str:
    """Build the reflection prompt sent to Claude Opus. Pure — no I/O."""
    lines = [
        f"# Weekly Synthesis — {week_label}",
        "",
        "You are the Hermes reviewer for an autonomous trading bot. Your job is"
        " to read the past week's decisions and track-record data, then propose"
        " COACHING updates to Scout's and Sage's briefs.",
        "",
        "Absolute rules for your output:",
        "- Coaching cannot override GUARDRAILS.md (never buy passive beta, etc.).",
        f"- If the data is thin (<{MIN_DECISIONS_FOR_BRIEF_UPDATE} decisions with outcomes), propose NO brief change.",
        "- Be concrete: name symbols, convergence modes, and confidence ranges.",
        "- Only update a brief when the evidence is clear. 'No change' is a valid answer.",
        "",
    ]

    # Portfolio-state context (from weekly_portfolio_review, if it ran first)
    if portfolio_snapshot:
        lines.extend([
            "## Current portfolio posture",
            "",
            f"- Equity: ${portfolio_snapshot.get('equity', 0):,.2f}",
            f"- Cash: {portfolio_snapshot.get('cash_pct', 0):.1%}  / Invested: {portfolio_snapshot.get('invested_pct', 0):.1%}",
            f"- Target invested floor: {portfolio_snapshot.get('target_invested_floor_pct', 0):.0%}",
            f"- Deployment gap: {portfolio_snapshot.get('deployment_gap_pct', 0):.1%}",
            f"- Largest position: {portfolio_snapshot.get('largest_position_pct', 0):.1%} of equity",
            f"- Queued orders: {len(portfolio_snapshot.get('queued_orders') or [])}",
            "",
            "Use this snapshot to judge whether last week's decisions actually moved "
            "the portfolio in a useful direction — e.g., a flurry of BUY signals "
            "that did not meaningfully change invested_pct may indicate execution "
            "problems, not signal problems.",
            "",
        ])

    lines.extend([
        "## Current track record (from scorekeeper)",
        "",
        "```json",
        json.dumps(track_record, indent=2, default=str)[:4000],
        "```",
        "",
        f"## Decisions this week ({len(decisions)} entries)",
        "",
    ])
    for d in decisions:
        lines.append(
            f"- **{d.get('symbol')}** {d.get('action')} @ conf={d.get('confidence')} "
            f"conv={d.get('convergence')} size={d.get('size_multiplier')} "
            f"notional=${d.get('entry_notional')} "
            f"thesis_type={d.get('thesis_type')} "
            f"outcome={d.get('outcome') or 'open'}"
        )
    lines.extend([
        "",
        "## Current Atlas (Scout) brief",
        "",
        atlas_brief or "(empty)",
        "",
        "## Current Sage brief",
        "",
        sage_brief or "(empty)",
        "",
        "## Your output — use this exact JSON structure inside a fenced block:",
        "",
        "```json",
        "{",
        '  "winning_patterns": ["..."],',
        '  "losing_patterns": ["..."],',
        '  "systematic_bias": {"atlas": "...", "sage": "..."},',
        '  "brief_changes": {',
        '    "atlas_brief_new": null,',
        '    "sage_brief_new": null,',
        '    "rationale": "..."',
        "  }",
        "}",
        "```",
        "",
        "Set brief_changes.atlas_brief_new / sage_brief_new to null if no change is warranted.",
        "Otherwise, provide the FULL replacement text for that brief (not a diff).",
    ])
    return "\n".join(lines)


def _invoke_claude(prompt: str, *, model: str = "opus", timeout: int = 300) -> str | None:
    """Invoke claude CLI for the reflection call. Returns stdout or None on failure.

    Uses the same invocation shape as run_debate.sh:try_model() so we inherit
    its auth and model-routing behavior. Single turn, tools disabled —
    reflection doesn't need tool use.
    """
    try:
        # Strip env vars that would force API-key auth instead of Claude Max OAuth.
        # Matters when this module is invoked from inside a Claude Code session.
        proc = subprocess.run(
            ["claude", "-p", "--model", model, "--max-turns", "1", "--tools", ""],
            input=prompt,
            env=clean_env_for_claude_cli(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            logger.warning(
                "claude CLI returned %d (stderr head): %s",
                proc.returncode,
                proc.stderr[:500] if proc.stderr else "",
            )
            return None
        return proc.stdout
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.warning("claude CLI invocation failed: %s", exc)
        return None


def parse_synthesis_response(text: str | None) -> dict[str, Any] | None:
    """Extract the structured JSON block from the model's reply."""
    if not text:
        return None
    match = re.search(r"```json\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if match is None:
        match = re.search(r"(\{[\s\S]*\"brief_changes\"[\s\S]*\})", text)
    if match is None:
        return None
    candidate = match.group(1)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None


def _stub_response(reason: str) -> dict[str, Any]:
    return {
        "winning_patterns": [],
        "losing_patterns": [],
        "systematic_bias": {"atlas": reason, "sage": reason},
        "brief_changes": {
            "atlas_brief_new": None,
            "sage_brief_new": None,
            "rationale": f"Skipped: {reason}",
        },
    }


def write_synthesis_artifact(
    *,
    week_label: str,
    synthesis: dict[str, Any],
    decisions_count: int,
    project_root: Path | None = None,
) -> Path:
    root = project_root or _project_root
    hermes = root / "data" / "hermes"
    hermes.mkdir(parents=True, exist_ok=True)
    path = hermes / f"weekly_synthesis_{week_label}.md"
    winning = synthesis.get("winning_patterns") or []
    losing = synthesis.get("losing_patterns") or []
    bias = synthesis.get("systematic_bias") or {}
    brief_changes = synthesis.get("brief_changes") or {}

    lines = [
        f"# Weekly Synthesis — {week_label}",
        "",
        f"Decisions reviewed: {decisions_count}",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        "",
        "## Winning patterns",
    ]
    lines.extend([f"- {p}" for p in winning] if winning else ["- (none)"])
    lines.extend(["", "## Losing patterns"])
    lines.extend([f"- {p}" for p in losing] if losing else ["- (none)"])
    lines.extend([
        "",
        "## Systematic bias",
        f"- Atlas (Scout): {bias.get('atlas', '-')}",
        f"- Sage (Claude): {bias.get('sage', '-')}",
        "",
        "## Brief changes",
        f"Rationale: {brief_changes.get('rationale', '-')}",
        f"Atlas brief changed: {brief_changes.get('atlas_brief_new') is not None}",
        f"Sage brief changed: {brief_changes.get('sage_brief_new') is not None}",
        "",
    ])
    path.write_text("\n".join(lines))
    return path


def apply_brief_updates(
    *,
    synthesis: dict[str, Any],
    project_root: Path | None = None,
) -> bool:
    """Write proposed brief changes and bump brief_version. Returns True if anything changed."""
    root = project_root or _project_root
    hermes = root / "data" / "hermes"
    hermes.mkdir(parents=True, exist_ok=True)
    changes = synthesis.get("brief_changes") or {}
    changed = False
    atlas_new = changes.get("atlas_brief_new")
    sage_new = changes.get("sage_brief_new")
    if isinstance(atlas_new, str) and atlas_new.strip():
        (hermes / "atlas_brief.md").write_text(atlas_new)
        changed = True
    if isinstance(sage_new, str) and sage_new.strip():
        (hermes / "sage_brief.md").write_text(sage_new)
        changed = True
    if changed:
        learnings_path = hermes / "learnings.json"
        try:
            data = json.loads(learnings_path.read_text()) if learnings_path.exists() else {}
        except (json.JSONDecodeError, OSError):
            data = {}
        data["brief_version"] = int(data.get("brief_version", 0)) + 1
        learnings_path.write_text(json.dumps(data, indent=2, default=str))
    return changed


def run_weekly_synthesis(
    *,
    project_root: Path | None = None,
    today: date | None = None,
    claude_invoker=_invoke_claude,
) -> dict[str, Any]:
    """Main entry point — called from the cron wrapper. Never raises."""
    try:
        week_label = _iso_week_label(today)
        decisions = list_recent_decisions(days=7, project_root=project_root, today=today)
        track_record = _load_track_record(project_root=project_root)
        atlas_brief, sage_brief = _load_briefs(project_root=project_root)

        # Pull the latest portfolio snapshot written by weekly_portfolio_review
        # (which runs an hour earlier). Absence is tolerated — synthesis still
        # works without it, it just can't cross-reference decisions to outcomes.
        try:
            from trading_agent.weekly_portfolio_review import load_latest_snapshot_for_synthesis
            portfolio_snapshot = load_latest_snapshot_for_synthesis(project_root=project_root)
        except Exception as exc:  # pragma: no cover — defensive
            logger.warning("synthesis: could not load portfolio snapshot: %s", exc)
            portfolio_snapshot = None

        if len(decisions) < MIN_DECISIONS_FOR_BRIEF_UPDATE:
            synthesis = _stub_response(
                f"only {len(decisions)} decisions this week, need ≥{MIN_DECISIONS_FOR_BRIEF_UPDATE} for brief changes"
            )
        else:
            prompt = compose_synthesis_prompt(
                decisions=decisions,
                track_record=track_record,
                atlas_brief=atlas_brief,
                sage_brief=sage_brief,
                week_label=week_label,
                portfolio_snapshot=portfolio_snapshot,
            )
            response_text = claude_invoker(prompt)
            parsed = parse_synthesis_response(response_text)
            if parsed is None:
                synthesis = _stub_response(
                    "claude CLI unavailable or response unparseable; manual review needed"
                )
            else:
                synthesis = parsed

        artifact_path = write_synthesis_artifact(
            week_label=week_label,
            synthesis=synthesis,
            decisions_count=len(decisions),
            project_root=project_root,
        )
        brief_changed = apply_brief_updates(synthesis=synthesis, project_root=project_root)

        return {
            "status": "ok",
            "week_label": week_label,
            "decisions_count": len(decisions),
            "synthesis": synthesis,
            "brief_changed": brief_changed,
            "artifact_path": str(artifact_path),
        }
    except Exception as exc:  # pragma: no cover — defensive
        logger.exception("weekly_synthesis failed: %s", exc)
        return {"status": "error", "reason": str(exc)}


if __name__ == "__main__":
    result = run_weekly_synthesis()
    print(json.dumps(result, indent=2, default=str))
    sys.exit(0 if result.get("status") == "ok" else 1)
