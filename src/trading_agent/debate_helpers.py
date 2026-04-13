"""CLI helpers for the debate pipeline shell script.

Called from run_debate.sh to bridge Python modules with bash:
  python -m trading_agent.debate_helpers context atlas
  python -m trading_agent.debate_helpers context sage
  python -m trading_agent.debate_helpers log_debate [--scout-model X] [--sage-model X] [--brief-injected 0|1] [--brief-version N]
  python -m trading_agent.debate_helpers export
"""

import json
import sys
import logging
from pathlib import Path

from trading_agent.learnings import export_track_record, get_brief_version, HERMES_DIR
from trading_agent.scorekeeper import Scorekeeper

logger = logging.getLogger(__name__)
_project_root = Path(__file__).resolve().parent.parent.parent


def _read_file(path: Path) -> str:
    """Read file contents, return empty string if missing."""
    if path.exists():
        return path.read_text().strip()
    return ""


def cmd_context(agent: str) -> None:
    """Print the learnings context for an agent's prompt.

    Reads the brief from data/hermes/{agent}_brief.md directly.
    run_debate.sh decides whether to inject it (A/B, kill-switch).
    """
    if agent == "atlas":
        brief = _read_file(HERMES_DIR / "atlas_brief.md")
    elif agent == "sage":
        brief = _read_file(HERMES_DIR / "sage_brief.md")
    else:
        print(f"Unknown agent: {agent}", file=sys.stderr)
        sys.exit(1)

    if brief:
        print(f"## Historical Performance Notes (from Hermes)\n\n{brief}")


def cmd_log_debate(args: list[str]) -> None:
    """Read debate JSONs + reasoning files and log to scorekeeper."""
    signals_dir = _project_root / "data" / "signals"

    gpt_analysis = json.loads((signals_dir / "gpt_analysis.json").read_text())
    claude_analysis = json.loads((signals_dir / "claude_analysis.json").read_text())
    gpt_rebuttal = json.loads((signals_dir / "gpt_rebuttal.json").read_text())
    consensus = json.loads((signals_dir / "consensus.json").read_text())

    # Parse CLI flags
    scout_model = ""
    sage_model = ""
    brief_injected = 0
    brief_version = get_brief_version()

    i = 0
    while i < len(args):
        if args[i] == "--scout-model" and i + 1 < len(args):
            scout_model = args[i + 1]
            i += 2
        elif args[i] == "--sage-model" and i + 1 < len(args):
            sage_model = args[i + 1]
            i += 2
        elif args[i] == "--brief-injected" and i + 1 < len(args):
            brief_injected = int(args[i + 1])
            i += 2
        elif args[i] == "--brief-version" and i + 1 < len(args):
            brief_version = int(args[i + 1])
            i += 2
        else:
            i += 1

    # Read full reasoning transcripts (saved by run_debate.sh)
    atlas_full = _read_file(signals_dir / "atlas_full_reasoning.txt")
    sage_full = _read_file(signals_dir / "sage_full_reasoning.txt")
    atlas_rebuttal_full = _read_file(signals_dir / "atlas_rebuttal_reasoning.txt")

    sk = Scorekeeper()
    debate_id = sk.log_debate(
        gpt_analysis, claude_analysis, gpt_rebuttal, consensus,
        scout_model=scout_model,
        sage_model=sage_model,
        brief_injected=brief_injected,
        brief_version=brief_version,
        atlas_full_reasoning=atlas_full,
        sage_full_reasoning=sage_full,
        atlas_rebuttal_reasoning=atlas_rebuttal_full,
    )

    # If consensus was hold/blocked, mark it immediately
    decision = consensus.get("decision", consensus)
    if decision.get("action") in ("hold", "blocked"):
        sk.mark_no_trade(debate_id)

    sk.close()
    print(json.dumps({"debate_id": debate_id}))


def cmd_export() -> None:
    """Export track record for Hermes."""
    sk = Scorekeeper()
    path = export_track_record(sk)
    sk.close()
    print(f"Exported to {path}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    if len(sys.argv) < 2:
        print("Usage: python -m trading_agent.debate_helpers <context|log_debate|export>", file=sys.stderr)
        sys.exit(1)

    cmd = sys.argv[1]
    if cmd == "context":
        if len(sys.argv) < 3:
            print("Usage: python -m trading_agent.debate_helpers context <atlas|sage>", file=sys.stderr)
            sys.exit(1)
        cmd_context(sys.argv[2])
    elif cmd == "log_debate":
        cmd_log_debate(sys.argv[2:])
    elif cmd == "export":
        cmd_export()
    else:
        print(f"Unknown command: {cmd}", file=sys.stderr)
        sys.exit(1)
