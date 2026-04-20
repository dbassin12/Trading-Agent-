"""Unit tests for weekly_synthesis.

The real claude CLI invocation is injected as a dependency (`claude_invoker`)
so tests never touch the network. Each test exercises one branch of the
degrade-gracefully behavior.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from trading_agent import weekly_synthesis as ws


def _decision(symbol: str = "NVDA", confidence: float = 0.55, convergence: str = "agreed"):
    return {
        "decision_id": f"midday-20260413T{int(confidence*1000):06d}-{symbol}-BUY-deadbeef",
        "decided_at": "2026-04-13T12:42:51.186202-04:00",
        "submitted_at": "2026-04-13T12:43:01.000000+00:00",
        "mode": "midday",
        "symbol": symbol,
        "action": "buy",
        "entry_notional": 5000.0,
        "entry_qty": None,
        "order_id": "abc",
        "confidence": confidence,
        "size_multiplier": 0.5,
        "convergence": convergence,
        "risk_summary": "Both final models agree: buy at reduced size",
        "valuation_summary": f"wFV $x | IRR y% | P/E z",
        "thesis_type": "rerating_candidate",
        "reasoning_refs": [],
        "trade_expression": None,
        "portfolio_context": {"cash_pct": 0.60, "invested_pct": 0.40, "bias": "deploy"},
        "outcome": None,
    }


def _seed_decisions(root: Path, count: int, *, dates=None):
    """Seed N decision records into tmp root's data/decisions/."""
    decisions_dir = root / "data" / "decisions"
    decisions_dir.mkdir(parents=True, exist_ok=True)
    default_date = "2026-04-13"
    for i in range(count):
        d = _decision(symbol=f"SYM{i}")
        if dates is not None and i < len(dates):
            d["decided_at"] = dates[i] + "T12:00:00-04:00"
            date_str = dates[i]
        else:
            date_str = default_date
        (decisions_dir / f"{date_str}-SYM{i}-buy-hash{i:03d}.json").write_text(
            json.dumps(d)
        )


class TestIsoWeekLabel:
    def test_matches_python_isocalendar(self):
        label = ws._iso_week_label(today=date(2026, 4, 13))
        # 2026-04-13 is a Monday in ISO week 16 per 2026 calendar.
        year, week, _ = date(2026, 4, 13).isocalendar()
        assert label == f"{year}-W{week:02d}"


class TestComposeSynthesisPrompt:
    def test_contains_guardrails_reminder_and_decision_list(self):
        prompt = ws.compose_synthesis_prompt(
            decisions=[_decision("NVDA", confidence=0.55), _decision("META", confidence=0.52)],
            track_record={"atlas": {"win_rate": 0.5}},
            atlas_brief="coaching brief content",
            sage_brief="sage brief content",
            week_label="2026-W16",
        )
        assert "2026-W16" in prompt
        assert "GUARDRAILS.md" in prompt
        assert "NVDA" in prompt
        assert "META" in prompt
        assert "coaching brief content" in prompt
        assert "sage brief content" in prompt
        # The response template must be present so the model knows how to reply.
        assert '"brief_changes"' in prompt
        assert "atlas_brief_new" in prompt

    def test_truncates_track_record_so_prompt_stays_bounded(self):
        # A very large track_record should not blow up the prompt.
        huge_track = {"big": "x" * 20000}
        prompt = ws.compose_synthesis_prompt(
            decisions=[],
            track_record=huge_track,
            atlas_brief="",
            sage_brief="",
            week_label="2026-W16",
        )
        assert len(prompt) < 10000  # bounded even with 20KB of track data


class TestParseSynthesisResponse:
    def test_parses_fenced_json_block(self):
        text = (
            "Sure, here's my synthesis:\n"
            "```json\n"
            '{"winning_patterns": ["a"], "losing_patterns": [], '
            '"systematic_bias": {"atlas": "none", "sage": "none"}, '
            '"brief_changes": {"atlas_brief_new": null, "sage_brief_new": null, "rationale": "stable"}}\n'
            "```\n"
            "That's all."
        )
        result = ws.parse_synthesis_response(text)
        assert result is not None
        assert result["winning_patterns"] == ["a"]
        assert result["brief_changes"]["rationale"] == "stable"

    def test_returns_none_on_empty_or_junk(self):
        assert ws.parse_synthesis_response("") is None
        assert ws.parse_synthesis_response(None) is None
        assert ws.parse_synthesis_response("just prose, no json") is None

    def test_handles_missing_fence_with_inline_json(self):
        # If the model forgets the fence but still returns the JSON body,
        # we try a fallback regex.
        text = (
            '{"winning_patterns": [], "losing_patterns": [], '
            '"systematic_bias": {"atlas": "x", "sage": "y"}, '
            '"brief_changes": {"atlas_brief_new": null, "sage_brief_new": null, "rationale": "ok"}}'
        )
        result = ws.parse_synthesis_response(text)
        assert result is not None
        assert result["brief_changes"]["rationale"] == "ok"


class TestApplyBriefUpdates:
    def test_writes_new_briefs_and_bumps_version(self, tmp_path: Path):
        hermes = tmp_path / "data" / "hermes"
        hermes.mkdir(parents=True)
        (hermes / "learnings.json").write_text(json.dumps({"brief_version": 3}))

        synthesis = {
            "brief_changes": {
                "atlas_brief_new": "new atlas coaching text",
                "sage_brief_new": "new sage coaching text",
                "rationale": "improved signals observed",
            }
        }
        changed = ws.apply_brief_updates(synthesis=synthesis, project_root=tmp_path)

        assert changed is True
        assert (hermes / "atlas_brief.md").read_text() == "new atlas coaching text"
        assert (hermes / "sage_brief.md").read_text() == "new sage coaching text"
        assert json.loads((hermes / "learnings.json").read_text())["brief_version"] == 4

    def test_does_not_bump_version_when_nothing_changes(self, tmp_path: Path):
        hermes = tmp_path / "data" / "hermes"
        hermes.mkdir(parents=True)
        (hermes / "learnings.json").write_text(json.dumps({"brief_version": 7}))

        synthesis = {
            "brief_changes": {"atlas_brief_new": None, "sage_brief_new": None, "rationale": "stable"}
        }
        changed = ws.apply_brief_updates(synthesis=synthesis, project_root=tmp_path)

        assert changed is False
        assert json.loads((hermes / "learnings.json").read_text())["brief_version"] == 7

    def test_ignores_empty_string_brief_as_no_change(self, tmp_path: Path):
        # An empty string or whitespace is treated as "no change" — we don't
        # want a hallucinated empty brief to silently wipe coaching.
        hermes = tmp_path / "data" / "hermes"
        hermes.mkdir(parents=True)
        (hermes / "atlas_brief.md").write_text("original atlas coaching")

        synthesis = {
            "brief_changes": {"atlas_brief_new": "   ", "sage_brief_new": "", "rationale": "tried to blank"}
        }
        changed = ws.apply_brief_updates(synthesis=synthesis, project_root=tmp_path)

        assert changed is False
        assert (hermes / "atlas_brief.md").read_text() == "original atlas coaching"


class TestWriteSynthesisArtifact:
    def test_produces_readable_markdown(self, tmp_path: Path):
        synthesis = {
            "winning_patterns": ["agreed + high conf on rerating names"],
            "losing_patterns": ["disagreed + low conf on energy ETFs"],
            "systematic_bias": {"atlas": "overconfident on tech", "sage": "too cautious on banks"},
            "brief_changes": {
                "atlas_brief_new": "tweaked text",
                "sage_brief_new": None,
                "rationale": "Atlas's calibration drifted.",
            },
        }
        path = ws.write_synthesis_artifact(
            week_label="2026-W16",
            synthesis=synthesis,
            decisions_count=12,
            project_root=tmp_path,
        )
        text = path.read_text()
        assert "Weekly Synthesis — 2026-W16" in text
        assert "Decisions reviewed: 12" in text
        assert "agreed + high conf on rerating names" in text
        assert "Atlas's calibration drifted." in text
        assert "Atlas brief changed: True" in text
        assert "Sage brief changed: False" in text


class TestRunWeeklySynthesisIntegration:
    def test_thin_data_skips_brief_update(self, tmp_path: Path):
        # 2 decisions (below MIN_DECISIONS_FOR_BRIEF_UPDATE) — stub the LLM
        # invoker so we can verify it's NOT called.
        _seed_decisions(tmp_path, count=2)
        (tmp_path / "data" / "hermes").mkdir(parents=True)

        calls = []
        def fake_invoker(prompt, **kwargs):
            calls.append(prompt)
            return None  # should not be reached

        result = ws.run_weekly_synthesis(
            project_root=tmp_path,
            today=date(2026, 4, 16),
            claude_invoker=fake_invoker,
        )

        assert result["status"] == "ok"
        assert result["decisions_count"] == 2
        assert result["brief_changed"] is False
        assert "need ≥5" in result["synthesis"]["brief_changes"]["rationale"]
        assert calls == []  # LLM never invoked for thin data

    def test_llm_unavailable_degrades_to_stub(self, tmp_path: Path):
        _seed_decisions(tmp_path, count=7)
        (tmp_path / "data" / "hermes").mkdir(parents=True)

        result = ws.run_weekly_synthesis(
            project_root=tmp_path,
            today=date(2026, 4, 16),
            claude_invoker=lambda prompt, **kw: None,  # simulate CLI missing
        )
        assert result["status"] == "ok"
        assert result["brief_changed"] is False
        rationale = result["synthesis"]["brief_changes"]["rationale"]
        assert "unavailable" in rationale or "unparseable" in rationale

    def test_happy_path_applies_brief_changes(self, tmp_path: Path):
        _seed_decisions(tmp_path, count=10)
        hermes = tmp_path / "data" / "hermes"
        hermes.mkdir(parents=True)
        (hermes / "learnings.json").write_text(json.dumps({"brief_version": 1}))

        fake_response = (
            "Here's my analysis:\n"
            "```json\n"
            '{"winning_patterns": ["agreed buys on rerating tech"],'
            '"losing_patterns": ["disagreed buys on energy"],'
            '"systematic_bias": {"atlas": "ok", "sage": "slightly cautious"},'
            '"brief_changes": {"atlas_brief_new": "Coach Scout to demand stronger valuation triggers on blue-chip buys.",'
            '"sage_brief_new": null, "rationale": "Clear pattern across 10 decisions."}}\n'
            "```\n"
        )

        result = ws.run_weekly_synthesis(
            project_root=tmp_path,
            today=date(2026, 4, 16),
            claude_invoker=lambda prompt, **kw: fake_response,
        )

        assert result["status"] == "ok"
        assert result["decisions_count"] == 10
        assert result["brief_changed"] is True
        assert "rerating tech" in result["synthesis"]["winning_patterns"][0]
        # Brief got updated
        atlas_text = (hermes / "atlas_brief.md").read_text()
        assert "stronger valuation triggers" in atlas_text
        # Version bumped
        assert json.loads((hermes / "learnings.json").read_text())["brief_version"] == 2
        # Artifact written
        assert Path(result["artifact_path"]).exists()

    def test_always_writes_artifact_even_on_stub(self, tmp_path: Path):
        # Thin data stubs, but the operator should still see a synthesis file.
        _seed_decisions(tmp_path, count=0)
        result = ws.run_weekly_synthesis(
            project_root=tmp_path,
            today=date(2026, 4, 16),
            claude_invoker=lambda p, **kw: None,
        )
        assert result["status"] == "ok"
        assert Path(result["artifact_path"]).exists()
        text = Path(result["artifact_path"]).read_text()
        assert "Weekly Synthesis" in text
        assert "Decisions reviewed: 0" in text
