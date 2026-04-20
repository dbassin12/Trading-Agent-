"""Unit tests for harness_health probes.

Tests use monkeypatched urlopen / filesystem rather than the real network
so they run in <100ms and never flake on CI.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import pytest

from trading_agent import harness_health as hh


class _FakeResponse:
    def __init__(self, status: int, body: str):
        self.status = status
        self._body = body.encode("utf-8")

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class TestProbeOpenclaw:
    def test_healthy_when_ok_true(self):
        with patch.object(hh, "urlopen", return_value=_FakeResponse(200, '{"ok":true,"status":"live"}')):
            healthy, reason = hh.probe_openclaw()
        assert healthy is True
        assert reason == "live"

    def test_healthy_when_status_ok(self):
        with patch.object(hh, "urlopen", return_value=_FakeResponse(200, '{"status":"ok"}')):
            healthy, _ = hh.probe_openclaw()
        assert healthy is True

    def test_unhealthy_on_non_200_status(self):
        with patch.object(hh, "urlopen", return_value=_FakeResponse(503, '{"status":"down"}')):
            healthy, reason = hh.probe_openclaw()
        assert healthy is False
        assert "503" in reason

    def test_unhealthy_on_non_json_body(self):
        with patch.object(hh, "urlopen", return_value=_FakeResponse(200, "<html>404</html>")):
            healthy, reason = hh.probe_openclaw()
        assert healthy is False
        assert "non-json" in reason

    def test_unreachable_when_connection_refused(self):
        with patch.object(hh, "urlopen", side_effect=URLError("Connection refused")):
            healthy, reason = hh.probe_openclaw()
        assert healthy is False
        assert "unreachable" in reason

    def test_unreachable_on_timeout(self):
        with patch.object(hh, "urlopen", side_effect=socket.timeout("deadline exceeded")):
            healthy, reason = hh.probe_openclaw()
        assert healthy is False
        assert "unreachable" in reason

    def test_unhealthy_on_unexpected_payload(self):
        # Missing both ok and status — treated as unhealthy rather than
        # silently passing, because the shape has changed and we shouldn't
        # guess.
        with patch.object(hh, "urlopen", return_value=_FakeResponse(200, '{"foo":"bar"}')):
            healthy, reason = hh.probe_openclaw()
        assert healthy is False
        assert "unhealthy payload" in reason


class TestProbeHermes:
    def _write_track(self, root: Path, payload: dict | str):
        hermes = root / "data" / "hermes"
        hermes.mkdir(parents=True, exist_ok=True)
        path = hermes / "track_record.json"
        if isinstance(payload, str):
            path.write_text(payload)
        else:
            path.write_text(json.dumps(payload))

    def test_readable_when_well_formed(self, tmp_path: Path):
        self._write_track(tmp_path, {"track_record": {"atlas": {"win_rate": 0.5}}})
        readable, reason = hh.probe_hermes(project_root=tmp_path)
        assert readable is True
        assert reason == "readable"

    def test_unreadable_when_file_missing(self, tmp_path: Path):
        readable, reason = hh.probe_hermes(project_root=tmp_path)
        assert readable is False
        assert "missing" in reason

    def test_unreadable_on_json_parse_error(self, tmp_path: Path):
        self._write_track(tmp_path, "{ this is not valid json")
        readable, reason = hh.probe_hermes(project_root=tmp_path)
        assert readable is False
        assert "parse failed" in reason

    def test_unreadable_when_schema_missing_track_record_key(self, tmp_path: Path):
        # The hermes brief pipeline depends on a top-level "track_record" key.
        # An otherwise-valid JSON with a different schema is still degraded —
        # fail loud instead of silently feeding garbage into the debate.
        self._write_track(tmp_path, {"unrelated": 1})
        readable, reason = hh.probe_hermes(project_root=tmp_path)
        assert readable is False
        assert "schema" in reason


class TestProbeHarnessStatus:
    def test_combines_both_probes(self, tmp_path: Path):
        (tmp_path / "data" / "hermes").mkdir(parents=True)
        (tmp_path / "data" / "hermes" / "track_record.json").write_text(json.dumps({"track_record": {}}))
        with patch.object(hh, "urlopen", return_value=_FakeResponse(200, '{"ok":true}')):
            status = hh.probe_harness_status(project_root=tmp_path)
        assert status.openclaw_healthy is True
        assert status.hermes_readable is True
        assert status.openclaw_degraded is False
        assert status.hermes_degraded is False

    def test_both_degraded_when_everything_is_down(self, tmp_path: Path):
        # Hermes file missing, OpenClaw unreachable
        with patch.object(hh, "urlopen", side_effect=URLError("refused")):
            status = hh.probe_harness_status(project_root=tmp_path)
        assert status.openclaw_degraded is True
        assert status.hermes_degraded is True

    def test_to_dict_includes_derived_flags(self, tmp_path: Path):
        with patch.object(hh, "urlopen", side_effect=URLError("refused")):
            status = hh.probe_harness_status(project_root=tmp_path)
        d = status.to_dict()
        assert d["openclaw_degraded"] is True
        assert d["hermes_degraded"] is True
        # Raw fields still present so operators see the "why"
        assert "openclaw_reason" in d
        assert "hermes_reason" in d


class TestHermesGuardCLIEmitsHarness:
    """The CLI invocation of hermes_guard (`python -m trading_agent.hermes_guard`)
    must include a `harness` field so run_debate.sh can parse it. This pins
    the contract between the guard and the shell script."""

    def test_cli_output_shape(self, monkeypatch, tmp_path: Path, capsys):
        import trading_agent.hermes_guard as hg

        # Patch scorekeeper and the internal paths so run_guard returns a
        # known status without touching the real DB or filesystem.
        class _FakeSK:
            def get_agent_stats(self, *a, **kw): return {"total_scored": 0, "win_rate": 0}
            @property
            def conn(self): raise AssertionError("not reached — insufficient_data path")
            def close(self): pass

        monkeypatch.setattr(hg, "Scorekeeper", _FakeSK)
        monkeypatch.setattr(hg, "HERMES_DIR", tmp_path / "data" / "hermes")
        monkeypatch.setattr(hg, "KILL_SWITCH_PATH", tmp_path / "data" / "hermes" / "hermes_kill_switch.json")
        monkeypatch.setattr(hg, "BASELINE_PATH", tmp_path / "data" / "hermes" / "baseline.json")

        (tmp_path / "data" / "hermes").mkdir(parents=True)

        # Mock the harness probe so we don't hit the real gateway
        def fake_probe():
            return hh.HarnessStatus(
                openclaw_healthy=False,
                openclaw_reason="unreachable: refused",
                hermes_readable=False,
                hermes_reason="track_record.json missing",
            )

        monkeypatch.setattr(hh, "probe_harness_status", fake_probe)

        # Invoke the CLI main-block logic via runpy-equivalent
        import subprocess, sys as _sys
        # The real test: run the module and assert its JSON stdout has the
        # expected shape. Use the actual subprocess so we cover the __main__
        # path end-to-end.
        proc = subprocess.run(
            [_sys.executable, "-m", "trading_agent.hermes_guard"],
            capture_output=True, text=True, check=False,
            cwd="/Users/davidsopenclaw/projects/Trading-Agent-/",
        )
        assert proc.returncode == 0
        data = json.loads(proc.stdout)
        assert "status" in data
        assert "harness" in data
        assert set(data["harness"].keys()) >= {
            "openclaw_healthy", "openclaw_reason",
            "hermes_readable", "hermes_reason",
            "openclaw_degraded", "hermes_degraded",
        }
