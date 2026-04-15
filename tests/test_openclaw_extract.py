import json
import subprocess
import sys
from pathlib import Path


SCRIPT = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/_openclaw_extract.py")


def test_openclaw_extract_recovers_json_from_noisy_raw_file(tmp_path: Path):
    raw = tmp_path / "openclaw.log"
    outfile = tmp_path / "out.txt"
    payload_text = "```json\n" + json.dumps({"action": "buy", "symbol": "GOOGL", "confidence": 0.56}) + "\n```"
    raw.write_text(
        "OpenClaw preface\n"
        '{"type":"log","message":"warming up"}\n'
        + json.dumps({"payloads": [{"text": payload_text}]})
        + "\ntrailing timeout noise\n"
    )

    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(raw), str(outfile)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert outfile.read_text() == payload_text


def test_openclaw_extract_fails_when_no_payload_json_exists(tmp_path: Path):
    raw = tmp_path / "openclaw.log"
    outfile = tmp_path / "out.txt"
    raw.write_text("timeout: sending signal TERM to command\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(raw), str(outfile)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert "no parseable JSON payload" in result.stderr
    assert not outfile.exists()
