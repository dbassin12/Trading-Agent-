"""Extract the first JSON object from LLM output containing required keys.

Used by run_debate.sh to recover Scout/Sage/rebuttal JSON from mixed text +
markdown fences. The previous inline regex
(`\\{[^{}]*"action"[^{}]*"confidence"[^{}]*\\}`) cannot match JSON that contains
nested objects or arrays, so once prompts start emitting structures like
`ranked_alternatives: [{...}]` it would silently fall through to a synthetic
hold payload.

Uses `json.JSONDecoder.raw_decode` — same approach as `_openclaw_extract.py`.
"""

import json
import sys
from pathlib import Path
from typing import Any

JSON_DECODER = json.JSONDecoder()

REQUIRED_KEYS = ("action", "confidence")

FALLBACK: dict[str, Any] = {
    "action": "hold",
    "symbol": "SPY",
    "confidence": 0.3,
    "reasoning": "Could not parse structured output",
}


def extract_balanced_json(raw: str) -> dict[str, Any] | None:
    """Return the first JSON object in `raw` that contains REQUIRED_KEYS.

    Scans every `{` position and attempts `raw_decode` from there. Returns the
    first successfully-parsed object that has all required top-level keys.
    Returns None if no matching object is found.
    """
    for i, ch in enumerate(raw):
        if ch != "{":
            continue
        try:
            parsed, _ = JSON_DECODER.raw_decode(raw[i:])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and all(k in parsed for k in REQUIRED_KEYS):
            return parsed
    return None


def main() -> int:
    if len(sys.argv) != 4:
        sys.stderr.write(
            "usage: _extract_json.py <raw_file> <reasoning_file> <json_file>\n"
        )
        return 2

    raw_path = Path(sys.argv[1])
    reasoning_path = Path(sys.argv[2])
    json_path = Path(sys.argv[3])

    raw = raw_path.read_text()
    reasoning_path.write_text(raw)

    extracted = extract_balanced_json(raw)
    if extracted is None:
        sys.stderr.write(
            "extract_json: no JSON with required keys found, using fallback\n"
        )
        payload = FALLBACK
    else:
        payload = extracted

    json_path.write_text(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
