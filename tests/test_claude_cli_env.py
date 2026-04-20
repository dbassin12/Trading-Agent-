"""Unit tests for the claude-cli env-scrub helper.

Every `claude -p` invocation in this repo must route through this scrub so
OAuth/Claude-Max auth is used (not API-key auth inherited from a parent
Claude Code session). Tests below also include tripwires on the shell
scripts to catch silent regressions if someone later removes the `env -u`
prefix.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from trading_agent._claude_cli_env import (
    VARS_TO_STRIP,
    clean_env_for_claude_cli,
)


REQUIRED_STRIPS = {
    "ANTHROPIC_API_KEY",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING",
    "CLAUDE_CODE_SESSION_ID",
}


class TestVarsToStripContract:
    """The tuple is a load-bearing contract — if it's ever silently shortened,
    the bug we diagnosed on 2026-04-17 comes back."""

    def test_includes_anthropic_api_key(self):
        assert "ANTHROPIC_API_KEY" in VARS_TO_STRIP, (
            "ANTHROPIC_API_KEY MUST be stripped — it's the var that silently "
            "switches claude -p from Claude Max OAuth to billable API-key auth."
        )

    def test_includes_claudecode_marker(self):
        assert "CLAUDECODE" in VARS_TO_STRIP, (
            "CLAUDECODE=1 tells the nested claude CLI it's inside Claude Code; "
            "combined with ANTHROPIC_API_KEY this was observed to hang the CLI."
        )

    def test_includes_all_known_session_vars(self):
        assert REQUIRED_STRIPS <= set(VARS_TO_STRIP)


class TestCleanEnvForClaudeCLI:
    def test_strips_all_required_vars_from_dirty_source(self):
        dirty = {
            "ANTHROPIC_API_KEY": "sk-ant-leak-test",
            "CLAUDECODE": "1",
            "CLAUDE_CODE_ENTRYPOINT": "claude-vscode",
            "CLAUDE_CODE_EXECPATH": "/path/to/claude",
            "CLAUDE_AGENT_SDK_VERSION": "0.2.112",
            "CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING": "true",
            "CLAUDE_CODE_SESSION_ID": "abc-def-ghi",
            # Unrelated — must be preserved
            "PATH": "/usr/bin:/bin",
            "HOME": "/Users/test",
            "TERM": "xterm-256color",
            "LANG": "en_US.UTF-8",
        }
        clean = clean_env_for_claude_cli(dirty)

        for var in REQUIRED_STRIPS:
            assert var not in clean, f"{var} must be stripped"

        # Unrelated env vars must survive — we do NOT want env -i semantics
        assert clean["PATH"] == "/usr/bin:/bin"
        assert clean["HOME"] == "/Users/test"
        assert clean["TERM"] == "xterm-256color"
        assert clean["LANG"] == "en_US.UTF-8"

    def test_no_ops_when_source_is_already_clean(self):
        clean_source = {"PATH": "/usr/bin", "HOME": "/Users/test"}
        result = clean_env_for_claude_cli(clean_source)
        assert result == clean_source
        # Returns a copy, not the same object — mutating one must not affect the other
        assert result is not clean_source

    def test_returns_copy_not_reference(self):
        src = {"ANTHROPIC_API_KEY": "x", "PATH": "/bin"}
        cleaned = clean_env_for_claude_cli(src)
        cleaned["EXTRA"] = "added-after"
        assert "EXTRA" not in src

    def test_defaults_to_os_environ_when_no_source_given(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
        monkeypatch.setenv("TRADING_AGENT_TEST_MARKER", "preserved")
        cleaned = clean_env_for_claude_cli()
        assert "ANTHROPIC_API_KEY" not in cleaned
        assert cleaned.get("TRADING_AGENT_TEST_MARKER") == "preserved"


class TestRunDebateShellTripwires:
    """If anyone later removes the `env -u` scrub from run_debate.sh, this fails."""

    RUN_DEBATE = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh")

    def test_run_debate_defines_oauth_scrub_array(self):
        script = self.RUN_DEBATE.read_text()
        assert "CLAUDE_OAUTH_SCRUB=(" in script
        # Each required strip must appear inside the array
        for var in REQUIRED_STRIPS:
            assert f"-u {var}" in script, f"CLAUDE_OAUTH_SCRUB missing -u {var}"

    def test_sage_call_uses_scrub(self):
        """The Sage/Opus invocation (try_model claude-cli branch) must route
        through the scrub array so nested Claude Code invocations never force
        API-key auth."""
        script = self.RUN_DEBATE.read_text()
        sage_line = next(
            (line for line in script.splitlines() if "--max-turns \"$MAX_TURNS\"" in line),
            None,
        )
        assert sage_line is not None, "could not find sage invocation line"
        assert '"${CLAUDE_OAUTH_SCRUB[@]}"' in sage_line, (
            "Sage's claude -p call must be wrapped in the OAUTH scrub. "
            "See _claude_cli_env.py for the 2026-04-17 root-cause story."
        )

    def test_kill_switch_recovery_probe_uses_scrub(self):
        """The kill-switch recovery probe also invokes claude -p and must be
        scrubbed for the same reason."""
        script = self.RUN_DEBATE.read_text()
        probe_line = next(
            (line for line in script.splitlines() if '"Reply with OK"' in line),
            None,
        )
        assert probe_line is not None, "could not find recovery probe line"
        assert '"${CLAUDE_OAUTH_SCRUB[@]}"' in probe_line


class TestPythonSubprocessSites:
    """All Python subprocess.run calls to claude must pass env=clean_env_for_claude_cli()."""

    def test_explanation_builder_passes_clean_env(self):
        text = Path("/Users/davidsopenclaw/projects/Trading-Agent-/src/trading_agent/explanation_builder.py").read_text()
        assert "from trading_agent._claude_cli_env import clean_env_for_claude_cli" in text
        # The _invoke_claude subprocess.run must include env=clean_env_for_claude_cli()
        # Match any whitespace variation that keeps the kwarg intact
        assert "env=clean_env_for_claude_cli()" in text, (
            "explanation_builder._invoke_claude must pass env=clean_env_for_claude_cli() "
            "so Opus narration runs under Claude Max OAuth, not API-key auth."
        )

    def test_weekly_synthesis_passes_clean_env(self):
        text = Path("/Users/davidsopenclaw/projects/Trading-Agent-/src/trading_agent/weekly_synthesis.py").read_text()
        assert "from trading_agent._claude_cli_env import clean_env_for_claude_cli" in text
        assert "env=clean_env_for_claude_cli()" in text, (
            "weekly_synthesis._invoke_claude must pass env=clean_env_for_claude_cli()."
        )
