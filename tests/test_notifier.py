from __future__ import annotations

from trading_agent.notifier import format_hermes_explanation_summary



def _ok_explanation() -> dict:
    return {
        "signal_id": "preclose-20260414T225939-SPY-BUY-e019a4ee",
        "generated_at": "2026-04-14T22:59:53-04:00",
        "status": "ok",
        "headline": "Full-size SPY buy to close deployment gap",
        "why_this_trade": "SPY best expresses the risk-on tape without single-name overnight gap risk.",
        "why_now": "The desk is underinvested in a calm risk-on regime, so cash drag matters.",
        "why_not_bigger": "Participation is light and the tape is extended, so this is not a hero trade.",
        "main_risks": [
            "Thin preclose participation",
            "Index entered after a strong run",
        ],
        "operator_take": "Policy-driven deployment with moderate conviction.",
    }



def _signal() -> dict:
    return {
        "environment": "paper",
        "symbol": "SPY",
        "action": "buy",
    }



def test_format_hermes_explanation_summary_success():
    rendered = format_hermes_explanation_summary(
        _ok_explanation(),
        signal=_signal(),
        health={"consecutive_failures": 0},
    )

    assert rendered == (
        "[HERMES][PAPER] SPY BUY — Full-size SPY buy to close deployment gap\n"
        "Operator take: Policy-driven deployment with moderate conviction.\n"
        "Why now: The desk is underinvested in a calm risk-on regime, so cash drag matters.\n"
        "Why this trade: SPY best expresses the risk-on tape without single-name overnight gap risk.\n"
        "Sizing / why not bigger: Participation is light and the tape is extended, so this is not a hero trade.\n"
        "Risks:\n"
        "- Thin preclose participation\n"
        "- Index entered after a strong run\n"
        "Context: preclose-20260414T225939-SPY-BUY-e019a4ee | 2026-04-14T22:59:53-04:00"
    )



def test_format_hermes_explanation_summary_includes_failure_streak_when_present():
    rendered = format_hermes_explanation_summary(
        _ok_explanation(),
        signal=_signal(),
        health={"consecutive_failures": 2},
    )

    assert "Health: explanation failure streak = 2" in rendered



def test_format_hermes_explanation_summary_failure():
    rendered = format_hermes_explanation_summary(
        {
            "signal_id": "sig-123",
            "generated_at": "2026-04-14T23:00:00-04:00",
            "status": "failed",
            "error": "opus output did not contain a parseable JSON object",
        },
        health={"consecutive_failures": 3},
    )

    assert rendered == (
        "[HERMES] Explanation failed for sig-123\n"
        "Error: opus output did not contain a parseable JSON object\n"
        "Context: generated_at=2026-04-14T23:00:00-04:00\n"
        "Health: explanation failure streak = 3"
    )



def test_format_hermes_explanation_summary_handles_missing_optional_fields():
    rendered = format_hermes_explanation_summary(
        {
            "signal_id": "sig-456",
            "generated_at": "2026-04-14T23:05:00-04:00",
            "status": "ok",
            "headline": "Held cash",
            "operator_take": "No qualifying setup.",
            "why_now": "n/a",
            "why_this_trade": "We held.",
            "why_not_bigger": None,
        },
        signal={},
    )

    assert rendered == (
        "[HERMES][UNKNOWN] ? ? — Held cash\n"
        "Operator take: No qualifying setup.\n"
        "Why now: n/a\n"
        "Why this trade: We held.\n"
        "Sizing / why not bigger: n/a\n"
        "Context: sig-456 | 2026-04-14T23:05:00-04:00"
    )
