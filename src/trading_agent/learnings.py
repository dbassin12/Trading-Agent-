"""Learnings interface — minimal bridge between Hermes and the debate pipeline.

Hermes writes files directly to data/hermes/:
  atlas_brief.md     — injected into Scout's prompt by run_debate.sh
  sage_brief.md      — injected into Sage's prompt by run_debate.sh
  learnings.json     — confidence_adjustments read by consensus.py

This module just provides helpers for reading those files and exporting
the scorekeeper data Hermes needs.
"""

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_project_root = Path(__file__).resolve().parent.parent.parent
HERMES_DIR = _project_root / "data" / "hermes"


def get_confidence_adjustments() -> dict:
    """Read confidence adjustments from learnings.json. Returns {"atlas": 0.0, "sage": 0.0} if none."""
    path = HERMES_DIR / "learnings.json"
    if path.exists():
        try:
            data = json.loads(path.read_text())
            return data.get("confidence_adjustments", {"atlas": 0.0, "sage": 0.0})
        except (json.JSONDecodeError, KeyError):
            pass
    return {"atlas": 0.0, "sage": 0.0}


def get_brief_version() -> int:
    """Read the current brief version from learnings.json. Returns 0 if none."""
    path = HERMES_DIR / "learnings.json"
    if path.exists():
        try:
            data = json.loads(path.read_text())
            return data.get("brief_version", 0)
        except (json.JSONDecodeError, KeyError):
            pass
    return 0


def export_track_record(scorekeeper) -> Path:
    """Export scorekeeper data for Hermes to consume."""
    HERMES_DIR.mkdir(parents=True, exist_ok=True)
    data = scorekeeper.export_for_hermes()
    path = HERMES_DIR / "track_record.json"
    path.write_text(json.dumps(data, indent=2, default=str))
    logger.info(f"Track record exported: {len(data.get('unreviewed', []))} unreviewed debates")
    return path
