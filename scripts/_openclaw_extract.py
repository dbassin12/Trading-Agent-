import json
import sys
from pathlib import Path
from typing import Any


JSON_DECODER = json.JSONDecoder()


def _extract_message(data: str) -> dict[str, Any] | None:
    stripped = data.strip()
    if not stripped:
        return None

    candidates = [stripped]
    if stripped != data:
        candidates.append(data)

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and parsed.get("payloads"):
            return parsed

    for idx, ch in enumerate(data):
        if ch != "{":
            continue
        try:
            parsed, _ = JSON_DECODER.raw_decode(data[idx:])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict) and parsed.get("payloads"):
            return parsed

    return None


def _payload_text(message: dict[str, Any]) -> str:
    payloads = message.get("payloads") or []
    return "\n".join(p.get("text", "") for p in payloads if p.get("text"))


def main() -> int:
    if len(sys.argv) not in (2, 3):
        sys.stderr.write("usage: _openclaw_extract.py [<rawfile>] <outfile>\n")
        return 2

    if len(sys.argv) == 3:
        raw = Path(sys.argv[1]).read_text()
        outfile = sys.argv[2]
    else:
        raw = sys.stdin.read()
        outfile = sys.argv[1]

    data = _extract_message(raw)
    if data is None:
        sys.stderr.write("openclaw agent produced no parseable JSON payload\n")
        return 1

    text = _payload_text(data)
    if not text.strip():
        sys.stderr.write("openclaw agent returned no text payload\n")
        return 1

    with open(outfile, "w") as f:
        f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
