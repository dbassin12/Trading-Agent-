import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts")
SCRIPT = SCRIPTS_DIR / "_extract_json.py"

sys.path.insert(0, str(SCRIPTS_DIR))
from _extract_json import FALLBACK, extract_balanced_json  # noqa: E402


# ─── Pure function tests ─────────────────────────────────────────────────────


def test_flat_json_with_required_keys_extracts():
    raw = '{"action": "buy", "symbol": "META", "confidence": 0.72}'
    assert extract_balanced_json(raw) == {
        "action": "buy",
        "symbol": "META",
        "confidence": 0.72,
    }


def test_json_inside_markdown_fence_extracts():
    payload = {"action": "buy", "symbol": "NVDA", "confidence": 0.61}
    raw = "Here is my decision:\n```json\n" + json.dumps(payload) + "\n```\n"
    assert extract_balanced_json(raw) == payload


def test_json_with_nested_array_extracts():
    # This is the case the old regex could not handle. ranked_alternatives
    # contains nested objects inside an array — braces-only regex bails out.
    payload = {
        "action": "buy",
        "symbol": "META",
        "confidence": 0.55,
        "reasoning": "momentum + regime tailwind",
        "ranked_alternatives": [
            {"symbol": "NVDA", "action": "buy", "confidence": 0.48,
             "deployment_bucket": "blue_chip", "reason": "..."},
            {"symbol": "TLT", "action": "buy", "confidence": 0.41,
             "deployment_bucket": "bonds", "reason": "..."},
        ],
    }
    raw = "preamble\n" + json.dumps(payload) + "\ntrailing"
    assert extract_balanced_json(raw) == payload


def test_json_with_nested_object_extracts():
    payload = {
        "action": "sell",
        "symbol": "AAPL",
        "confidence": 0.5,
        "context": {"regime": "risk_off", "breadth": {"adv": 180, "dec": 320}},
    }
    raw = "```json\n" + json.dumps(payload) + "\n```"
    assert extract_balanced_json(raw) == payload


def test_escaped_quotes_in_strings_handled():
    payload = {
        "action": "hold",
        "symbol": "SPY",
        "confidence": 0.4,
        "reasoning": 'Sage said "too stretched" but tape is fine',
    }
    raw = json.dumps(payload)
    assert extract_balanced_json(raw) == payload


def test_multiple_objects_picks_first_with_required_keys():
    noise_obj = {"type": "log", "message": "warming up"}
    real = {"action": "buy", "symbol": "GOOGL", "confidence": 0.58}
    raw = json.dumps(noise_obj) + "\n" + json.dumps(real)
    assert extract_balanced_json(raw) == real


def test_missing_action_returns_none():
    raw = '{"symbol": "SPY", "confidence": 0.4}'
    assert extract_balanced_json(raw) is None


def test_missing_confidence_returns_none():
    raw = '{"action": "buy", "symbol": "SPY"}'
    assert extract_balanced_json(raw) is None


def test_malformed_json_returns_none():
    raw = '{"action": "buy", "confidence": 0.5'  # unclosed
    assert extract_balanced_json(raw) is None


def test_empty_input_returns_none():
    assert extract_balanced_json("") is None


def test_no_json_at_all_returns_none():
    assert extract_balanced_json("Sage analysis timed out with no output.") is None


def test_dict_inside_array_is_recovered():
    # If an LLM wraps the decision in an array ([{...}]), the scanner finds
    # the inner dict that satisfies required-keys. Useful resilience since
    # some models occasionally emit `candidates: [{...}]`-shaped output.
    payload = {"action": "buy", "confidence": 0.5}
    raw = json.dumps([payload])
    assert extract_balanced_json(raw) == payload


# ─── CLI contract tests (match _openclaw_extract.py pattern) ─────────────────


def test_cli_writes_reasoning_copy_and_extracted_json(tmp_path: Path):
    payload = {
        "action": "buy",
        "symbol": "NVDA",
        "confidence": 0.62,
        "ranked_alternatives": [
            {"symbol": "TLT", "action": "buy", "confidence": 0.48},
        ],
    }
    raw_text = "Scout output:\n```json\n" + json.dumps(payload) + "\n```\n"
    raw_file = tmp_path / "raw.txt"
    reasoning_file = tmp_path / "reasoning.txt"
    json_file = tmp_path / "out.json"
    raw_file.write_text(raw_text)

    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(raw_file),
         str(reasoning_file), str(json_file)],
        capture_output=True, text=True, check=False,
    )

    assert result.returncode == 0, result.stderr
    assert reasoning_file.read_text() == raw_text
    assert json.loads(json_file.read_text()) == payload


def test_cli_writes_fallback_when_no_parseable_json(tmp_path: Path):
    raw_file = tmp_path / "raw.txt"
    reasoning_file = tmp_path / "reasoning.txt"
    json_file = tmp_path / "out.json"
    raw_file.write_text("Sage timed out before producing any output.")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(raw_file),
         str(reasoning_file), str(json_file)],
        capture_output=True, text=True, check=False,
    )

    # Exit code stays 0 — callers in run_debate.sh treat the fallback JSON as
    # the error signal, not a non-zero exit. Preserves pre-existing contract.
    assert result.returncode == 0, result.stderr
    assert "using fallback" in result.stderr
    assert reasoning_file.read_text() == "Sage timed out before producing any output."
    assert json.loads(json_file.read_text()) == FALLBACK


def test_cli_errors_on_wrong_arg_count(tmp_path: Path):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "only_one_arg"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2
    assert "usage:" in result.stderr
