"""Tests for monthly_synthesis.evaluate + rendering.

The broker-facing `run_monthly_assessment` is glue code tested manually; the
important logic is the pure `evaluate()` that turns inputs into a verdict.
"""

from __future__ import annotations

from datetime import date

from trading_agent.monthly_synthesis import (
    AssessmentInputs,
    evaluate,
    render_report_md,
)


def _base_inputs(**overrides) -> AssessmentInputs:
    defaults = dict(
        experiment_start_date=date(2026, 4, 20),
        starting_equity=100_000.0,
        current_equity=105_000.0,
        spy_start_price=500.0,
        spy_current_price=510.0,
        decisions=[],
    )
    defaults.update(overrides)
    return AssessmentInputs(**defaults)


# ---------------------------------------------------------------------------
# Pass / fail relative to SPY
# ---------------------------------------------------------------------------


def test_pass_when_account_beats_spy():
    # account +5%, SPY +2% → account beats SPY → PASS
    result = evaluate(
        _base_inputs(current_equity=105_000.0, spy_current_price=510.0),
        today=date(2026, 5, 17),
    )
    assert result.passed is True
    assert result.account_return_pct == 5.0
    assert result.spy_return_pct == 2.0
    assert result.relative_alpha_pct == 3.0
    assert "PASS" in result.reason


def test_fail_when_account_trails_spy():
    # account +1%, SPY +3% → fail
    result = evaluate(
        _base_inputs(current_equity=101_000.0, spy_current_price=515.0),
        today=date(2026, 5, 17),
    )
    assert result.passed is False
    assert result.relative_alpha_pct == -2.0
    assert "FAIL" in result.reason


def test_fail_when_account_loses_money_even_if_spy_also_loses():
    # account -5%, SPY -3% → account still trails → FAIL
    result = evaluate(
        _base_inputs(current_equity=95_000.0, spy_current_price=485.0),
        today=date(2026, 5, 17),
    )
    assert result.passed is False
    assert result.account_return_pct == -5.0
    assert result.spy_return_pct == -3.0


def test_pass_when_account_loses_less_than_spy():
    # account -1%, SPY -3% → account beats SPY on the downside → PASS
    result = evaluate(
        _base_inputs(current_equity=99_000.0, spy_current_price=485.0),
        today=date(2026, 5, 17),
    )
    assert result.passed is True


# ---------------------------------------------------------------------------
# SPY benchmark unavailable: falls back to absolute positive
# ---------------------------------------------------------------------------


def test_missing_spy_falls_back_to_absolute_positive_pass():
    result = evaluate(
        _base_inputs(
            current_equity=105_000.0,
            spy_start_price=None,
            spy_current_price=None,
        ),
        today=date(2026, 5, 17),
    )
    assert result.passed is True
    assert result.spy_return_pct is None
    assert "SPY benchmark unavailable" in result.reason


def test_missing_spy_fails_when_account_negative():
    result = evaluate(
        _base_inputs(
            current_equity=95_000.0,
            spy_start_price=None,
            spy_current_price=None,
        ),
        today=date(2026, 5, 17),
    )
    assert result.passed is False


# ---------------------------------------------------------------------------
# Win rate / breakdown
# ---------------------------------------------------------------------------


def test_thesis_breakdown_groups_by_thesis_type_and_counts_outcomes():
    decisions = [
        {"thesis_type": "momentum", "outcome": {"pnl_dollars": 300.0}},
        {"thesis_type": "momentum", "outcome": {"pnl_dollars": -100.0}},
        {"thesis_type": "forced_deployment", "outcome": {"pnl_dollars": 200.0}},
        {"thesis_type": "forced_deployment", "outcome": None},  # still open
        {"thesis_type": "rerating", "outcome": {"pnl_dollars": 0.0}},  # scratch
    ]
    result = evaluate(_base_inputs(decisions=decisions), today=date(2026, 5, 17))
    assert result.n_decisions == 5
    # 2 wins, 1 loss = 2/3. 0 scratch (pnl=0) counts as neither win nor loss;
    # 1 pending (outcome=None) is excluded from the denominator.
    assert result.win_rate == round(2 / 3, 4)

    by_thesis = result.thesis_breakdown
    assert by_thesis["momentum"] == {
        "n": 2,
        "wins": 1,
        "losses": 1,
        "realized_pnl": 200.0,
        "pending": 0,
        "win_rate": 0.5,
    }
    assert by_thesis["forced_deployment"]["n"] == 2
    assert by_thesis["forced_deployment"]["pending"] == 1
    assert by_thesis["forced_deployment"]["realized_pnl"] == 200.0


def test_empty_decisions_produces_no_breakdown_no_win_rate():
    result = evaluate(_base_inputs(decisions=[]), today=date(2026, 5, 17))
    assert result.thesis_breakdown == {}
    assert result.win_rate is None
    assert result.n_decisions == 0


# ---------------------------------------------------------------------------
# Days elapsed
# ---------------------------------------------------------------------------


def test_days_elapsed_computed_from_experiment_start():
    result = evaluate(_base_inputs(), today=date(2026, 5, 18))
    assert result.days_elapsed == 28


# ---------------------------------------------------------------------------
# Markdown rendering — lightweight sanity checks
# ---------------------------------------------------------------------------


def test_render_report_md_includes_verdict_and_numbers():
    result = evaluate(_base_inputs(), today=date(2026, 5, 17))
    md = render_report_md(result)
    assert "✅ PASS" in md
    assert "100,000.00" in md
    assert "105,000.00" in md
    assert "+5.00%" in md
    assert "SPY return" in md


def test_render_report_md_shows_termination_section_on_fail():
    result = evaluate(
        _base_inputs(current_equity=95_000.0, spy_current_price=510.0),
        today=date(2026, 5, 17),
    )
    md = render_report_md(result)
    assert "FAIL" in md
    assert "Termination consequences" in md
    assert "experiment_kill_switch.json" in md
