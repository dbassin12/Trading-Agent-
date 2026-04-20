"""Shared helper for spawning `claude -p` with a clean environment.

Why this exists:
  When a Python process is invoked from inside a Claude Code session (e.g.
  interactive debugging, a Bash-tool subprocess from the SDK), it inherits
  env vars like:
      ANTHROPIC_API_KEY   # would make claude -p use API-key auth (billable)
      CLAUDECODE=1        # signals nested-Claude-Code context
      CLAUDE_CODE_*       # session/entrypoint metadata

  With those set, `claude -p` silently switches from the user's Claude Max
  subscription OAuth path to API-key auth. Different rate limits, billable
  per-token, and (observed in this codebase on 2026-04-17) causes the CLI
  to hang on the second invocation within a session — breaking the overnight
  deploy loop.

  Under cron, these env vars are not set, so the behavior change is
  invisible. That's why the same script behaves one way from cron and a
  different way when triggered from inside Claude Code.

  This helper normalizes the environment so `claude -p` always takes the
  OAuth/subscription path regardless of where the parent process was
  launched from.

Usage:
    import subprocess
    from trading_agent._claude_cli_env import clean_env_for_claude_cli

    proc = subprocess.run(
        ["claude", "-p", "--model", "opus", "--max-turns", "1", "--tools", ""],
        input=prompt,
        env=clean_env_for_claude_cli(),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
"""

from __future__ import annotations

import os
from typing import Mapping

# Env vars that change `claude -p` auth path or behavior when set by a
# parent Claude Code session. Scrubbed before every subprocess invocation.
VARS_TO_STRIP: tuple[str, ...] = (
    "ANTHROPIC_API_KEY",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_CODE_ENABLE_SDK_FILE_CHECKPOINTING",
    "CLAUDE_CODE_SESSION_ID",
)


def clean_env_for_claude_cli(source: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a copy of the environment with auth-path-changing vars stripped.

    `source` defaults to `os.environ`. Passing an explicit mapping makes the
    function easily testable.
    """
    env = dict(source if source is not None else os.environ)
    for var in VARS_TO_STRIP:
        env.pop(var, None)
    return env
