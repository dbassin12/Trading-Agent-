"""Guardrails-consistency test.

Ensures that:

  1. `GUARDRAILS.md`'s auto-generated constants block is in sync with what
     `scripts/render_guardrails.py` would produce from `policy_constants.py`.

  2. Surviving root markdown docs (CLAUDE.md, README.md, PROJECT_SCOPE.md,
     STATUS.md) don't hard-code policy numbers that would drift from the
     code. Any number with a `%` sign outside the auto-block is a red flag
     unless explicitly allow-listed.

Run locally: `pytest tests/test_guardrails_consistency.py -v`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS = _PROJECT_ROOT / "scripts"
sys.path.insert(0, str(_SCRIPTS))

from render_guardrails import (  # noqa: E402
    BEGIN_MARKER,
    END_MARKER,
    GUARDRAILS_PATH,
    render_constants_block,
)


def test_guardrails_block_in_sync():
    """The block in GUARDRAILS.md must match what render_guardrails.py produces."""
    rendered = render_constants_block()
    content = GUARDRAILS_PATH.read_text()
    begin_idx = content.find(BEGIN_MARKER)
    end_idx = content.find(END_MARKER)
    assert begin_idx >= 0, f"GUARDRAILS.md missing {BEGIN_MARKER}"
    assert end_idx > begin_idx, f"GUARDRAILS.md missing {END_MARKER}"

    current = content[begin_idx + len(BEGIN_MARKER) : end_idx]
    assert current.strip() == rendered.strip(), (
        "GUARDRAILS.md auto-block is stale. Run "
        "`python scripts/render_guardrails.py --write` and commit the result."
    )


# Docs that must not hard-code policy numbers. GUARDRAILS.md is excluded
# because its auto-block legitimately contains numbers.
_NUMBER_SENSITIVE_DOCS = (
    "CLAUDE.md",
    "README.md",
    "PROJECT_SCOPE.md",
    "STATUS.md",
)

# Lines matching any of these patterns are allow-listed: they describe
# something other than a live policy number (historical note, observed
# metric, test output sample, etc.).
_ALLOWLIST_PATTERNS = (
    re.compile(r"historical", re.IGNORECASE),
    re.compile(r"observed", re.IGNORECASE),
    re.compile(r"baseline drift", re.IGNORECASE),
    # Cron-expression style lines like "0 21 * * 0" shouldn't trip the filter.
    re.compile(r"^\s*[*0-9/,-]+\s+[*0-9/,-]+\s+[*0-9/,-]+\s+[*0-9/,-]+"),
    # Markdown anchor / line references like `file.py:57-65` are not policy.
    re.compile(r":\d+[-–]\d+"),
)

# Pattern for a percent number (e.g. "30%", "70.0%", "5 %"). These are the
# ones most likely to be stale policy numbers.
_PERCENT_NUMBER = re.compile(r"\b\d+(?:\.\d+)?\s*%")


@pytest.mark.parametrize("doc_name", _NUMBER_SENSITIVE_DOCS)
def test_root_docs_dont_hardcode_policy_numbers(doc_name: str):
    """No stray '<digits>%' outside GUARDRAILS.md's auto-block.

    Rationale: once constants live in `policy_constants.py`, any markdown doc
    that restates them will drift when the constants change. Better to point
    to GUARDRAILS.md than to repeat numbers.
    """
    path = _PROJECT_ROOT / doc_name
    if not path.exists():
        pytest.skip(f"{doc_name} not present (deleted during cleanup)")

    violations: list[tuple[int, str]] = []
    for lineno, line in enumerate(path.read_text().splitlines(), start=1):
        if not _PERCENT_NUMBER.search(line):
            continue
        if any(pat.search(line) for pat in _ALLOWLIST_PATTERNS):
            continue
        violations.append((lineno, line.strip()))

    if violations:
        formatted = "\n".join(f"  {doc_name}:{ln}: {text}" for ln, text in violations)
        raise AssertionError(
            f"{doc_name} hard-codes percent numbers that belong in "
            "GUARDRAILS.md (rendered from policy_constants.py). Either remove "
            "the number or add the line to an allowlist pattern:\n" + formatted
        )
