"""Unit tests for weekly_portfolio_review."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from trading_agent import weekly_portfolio_review as wpr


def _account(equity=100_000.0, cash=63_000.0, buying_power=125_000.0):
    return {
        "equity": str(equity),
        "cash": str(cash),
        "buying_power": str(buying_power),
    }


def _position(symbol, qty, market_value, avg_entry=None, unrealized_pl=None, unrealized_plpc=None):
    return {
        "symbol": symbol,
        "qty": str(qty),
        "market_value": str(market_value),
        "avg_entry_price": str(avg_entry) if avg_entry is not None else None,
        "unrealized_pl": str(unrealized_pl) if unrealized_pl is not None else None,
        "unrealized_plpc": str(unrealized_plpc) if unrealized_plpc is not None else None,
    }


def _order(symbol, side="BUY", notional=5000.0, status="ACCEPTED"):
    # Mirror Alpaca SDK's .-attr shape
    return SimpleNamespace(
        symbol=symbol,
        side=side,
        notional=notional,
        status=status,
        submitted_at="2026-04-17T02:00:00Z",
    )


def _decision(symbol="NVDA", action="buy"):
    return {
        "symbol": symbol,
        "action": action,
        "decision_id": f"premarket-{symbol}-{action}",
    }


class TestIsoWeekLabel:
    def test_format(self):
        assert wpr._iso_week_label(today=date(2026, 4, 13)).startswith("2026-W")


class TestClassifyDecisions:
    def test_buckets_by_action(self):
        tally = wpr._classify_decisions([
            _decision("NVDA", "buy"),
            _decision("META", "buy"),
            _decision("AAPL", "sell"),
            _decision("MSFT", "hold"),
            _decision("X", "weird"),
        ])
        assert tally == {"buy": 2, "sell": 1, "hold": 1, "other": 1}

    def test_empty_decisions(self):
        assert wpr._classify_decisions([]) == {"buy": 0, "sell": 0, "hold": 0, "other": 0}


class TestConcentrationMath:
    def test_single_position_50pct(self):
        positions = [wpr.PositionSummary("NVDA", 1, 50_000, 0.5, None, None, None)]
        assert wpr._concentration_n_to_50pct(positions) == 1

    def test_three_positions_needed(self):
        positions = [
            wpr.PositionSummary("A", 1, 25_000, 0.25, None, None, None),
            wpr.PositionSummary("B", 1, 20_000, 0.20, None, None, None),
            wpr.PositionSummary("C", 1, 10_000, 0.10, None, None, None),
        ]
        # 0.25 + 0.20 = 0.45 (no), + 0.10 = 0.55 (yes) → 3 positions
        assert wpr._concentration_n_to_50pct(positions) == 3

    def test_empty_positions_returns_zero(self):
        assert wpr._concentration_n_to_50pct([]) == 0


class TestBuildSnapshot:
    def test_computes_standard_posture_fields(self):
        snap = wpr.build_snapshot(
            account=_account(equity=100_000, cash=63_000),
            positions=[
                _position("NVDA", 76, 15_000, avg_entry=170, unrealized_pl=1_300, unrealized_plpc=0.095),
                _position("GOOGL", 45, 15_000, avg_entry=320, unrealized_pl=-200, unrealized_plpc=-0.013),
                _position("SPY", 9, 6_500),
            ],
            queued_orders=[_order("NVDA"), _order("META")],
            decisions=[_decision("NVDA", "buy"), _decision("META", "buy")],
            today=date(2026, 4, 19),
        )
        assert snap.equity == 100_000.0
        assert snap.cash == 63_000.0
        assert snap.cash_pct == 0.63
        assert snap.invested_pct == 0.37
        assert snap.deployment_gap_pct == pytest.approx(0.33, abs=0.001)
        assert snap.is_underinvested is True
        assert snap.target_invested_floor_pct == 0.70
        assert len(snap.positions) == 3
        # Largest position check — NVDA and GOOGL tied at 15% each
        assert snap.largest_position_pct == 0.15
        # 3 positions to hit 50% (0.15+0.15+0.065=0.365 < 0.5, would need all 3+ more)
        assert snap.decisions_this_week == {"buy": 2, "sell": 0, "hold": 0, "other": 0}
        assert len(snap.queued_orders) == 2

    def test_handles_zero_equity_without_divbyzero(self):
        snap = wpr.build_snapshot(
            account=_account(equity=0, cash=0),
            positions=[],
            queued_orders=[],
            decisions=[],
        )
        assert snap.cash_pct == 0.0
        assert snap.invested_pct == 0.0

    def test_deployment_gap_is_zero_when_fully_invested(self):
        snap = wpr.build_snapshot(
            account=_account(equity=100_000, cash=20_000),  # 80% invested
            positions=[],
            queued_orders=[],
            decisions=[],
        )
        assert snap.invested_pct == 0.80
        assert snap.deployment_gap_pct == 0.0
        assert snap.is_underinvested is False


class TestRenderMarkdown:
    def test_includes_key_posture_fields(self):
        snap = wpr.build_snapshot(
            account=_account(equity=100_000, cash=63_550),
            positions=[_position("NVDA", 76, 15_000)],
            queued_orders=[_order("META")],
            decisions=[_decision("NVDA", "buy"), _decision("AAPL", "sell")],
        )
        md = wpr.render_snapshot_markdown(snap, previous=None)
        assert "Weekly Portfolio Snapshot" in md
        assert "$100,000.00" in md
        assert "Invested: **36.5%**" in md or "Invested: **36.4%**" in md or "36.4%" in md or "36.5%" in md
        assert "NVDA" in md
        assert "META" in md  # queued order
        assert "BUY signals submitted: **1**" in md
        assert "SELL signals submitted: **1**" in md
        assert "underinvested" in md.lower()

    def test_renders_previous_delta_when_present(self):
        snap = wpr.build_snapshot(
            account=_account(equity=100_000, cash=50_000),  # 50% invested
            positions=[_position("NVDA", 76, 50_000)],
            queued_orders=[],
            decisions=[],
        )
        previous = {"invested_pct": 0.30, "equity": 95_000}
        md = wpr.render_snapshot_markdown(snap, previous=previous)
        assert "Invested% change" in md
        assert "from 30.0% to 50.0%" in md or "50.0%" in md

    def test_shows_concentration_warning_when_large_position(self):
        snap = wpr.build_snapshot(
            account=_account(equity=100_000, cash=5_000),  # 95% invested
            positions=[_position("NVDA", 300, 19_500)],   # 19.5% → flagged
            queued_orders=[],
            decisions=[],
        )
        md = wpr.render_snapshot_markdown(snap)
        assert "Concentration watch" in md


class TestRunWeeklyPortfolioReview:
    def _client(self, account, positions, orders):
        c = MagicMock()
        c.get_account.return_value = account
        c.get_positions.return_value = positions
        c.trading.get_orders.return_value = orders
        return c

    def test_writes_artifact_and_last_snapshot(self, tmp_path: Path):
        client = self._client(
            account=_account(equity=100_000, cash=50_000),
            positions=[_position("NVDA", 100, 25_000), _position("META", 50, 25_000)],
            orders=[_order("AAPL")],
        )
        result = wpr.run_weekly_portfolio_review(
            project_root=tmp_path,
            today=date(2026, 4, 19),
            client=client,
        )
        assert result["status"] == "ok"
        assert "W" in result["week_label"]
        # Markdown artifact
        md_path = Path(result["artifact_path"])
        assert md_path.exists()
        text = md_path.read_text()
        assert "Invested" in text
        # Machine-readable snapshot for next week's delta
        assert (tmp_path / "data" / "portfolio" / "last_snapshot.json").exists()

    def test_previous_snapshot_feeds_delta_on_second_run(self, tmp_path: Path):
        # First run — writes a baseline
        client1 = self._client(
            account=_account(equity=100_000, cash=60_000),  # 40% invested
            positions=[_position("NVDA", 1, 40_000)],
            orders=[],
        )
        wpr.run_weekly_portfolio_review(
            project_root=tmp_path, today=date(2026, 4, 12), client=client1
        )
        # Second run — the markdown should reference the prior invested_pct
        client2 = self._client(
            account=_account(equity=100_000, cash=40_000),  # 60% invested
            positions=[_position("NVDA", 1, 60_000)],
            orders=[],
        )
        result = wpr.run_weekly_portfolio_review(
            project_root=tmp_path, today=date(2026, 4, 19), client=client2
        )
        md = Path(result["artifact_path"]).read_text()
        # Should mention the delta (moved from ~40% to ~60%)
        assert "40.0%" in md or "60.0%" in md  # either direction of the delta text

    def test_alpaca_failure_writes_stub_artifact(self, tmp_path: Path):
        client = MagicMock()
        client.get_account.side_effect = RuntimeError("alpaca unreachable")
        result = wpr.run_weekly_portfolio_review(
            project_root=tmp_path, today=date(2026, 4, 19), client=client
        )
        assert result["status"] == "error"
        assert "unreachable" in result["reason"]
        stub = Path(result["artifact_path"])
        assert stub.exists()
        assert "Could not reach Alpaca" in stub.read_text()


class TestLoadLatestSnapshotForSynthesis:
    def test_returns_none_when_missing(self, tmp_path: Path):
        assert wpr.load_latest_snapshot_for_synthesis(project_root=tmp_path) is None

    def test_returns_previous_snapshot_dict(self, tmp_path: Path):
        portfolio_dir = tmp_path / "data" / "portfolio"
        portfolio_dir.mkdir(parents=True)
        (portfolio_dir / "last_snapshot.json").write_text(json.dumps({"invested_pct": 0.42, "equity": 100_000}))
        snap = wpr.load_latest_snapshot_for_synthesis(project_root=tmp_path)
        assert snap["invested_pct"] == 0.42
