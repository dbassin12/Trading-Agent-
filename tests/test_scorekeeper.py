"""Tests for scorekeeper — debate logging, scoring, and Hermes interface."""

import pytest
import tempfile
from pathlib import Path
from trading_agent.scorekeeper import Scorekeeper


@pytest.fixture
def sk(tmp_path):
    db = tmp_path / "test_scorekeeper.db"
    return Scorekeeper(db_path=db)


def _analysis(action="buy", symbol="SPY", confidence=0.7, reasoning="test"):
    return {"action": action, "symbol": symbol, "confidence": confidence, "reasoning": reasoning}


def _consensus(action="trade", reason="test", convergence="agreed", size=1.0):
    return {
        "decision": {
            "action": action,
            "reason": reason,
            "convergence": convergence,
            "size_multiplier": size,
            "gpt_action": "buy",
            "claude_action": "buy",
            "gpt_confidence": 0.7,
            "claude_confidence": 0.7,
        }
    }


class TestLogDebate:
    def test_logs_and_returns_id(self, sk):
        debate_id = sk.log_debate(
            _analysis("buy"), _analysis("sell"), _analysis("buy"), _consensus()
        )
        assert debate_id > 0

    def test_sequential_ids(self, sk):
        id1 = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        id2 = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        assert id2 == id1 + 1

    def test_tracks_changed_mind(self, sk):
        # Atlas initial: buy, rebuttal: sell → changed mind
        sk.log_debate(
            _analysis("buy"), _analysis("sell"), _analysis("sell"), _consensus()
        )
        rows = sk.conn.execute("SELECT atlas_changed_mind FROM debates").fetchall()
        assert rows[0]["atlas_changed_mind"] == 1

    def test_no_change_of_mind(self, sk):
        sk.log_debate(
            _analysis("buy"), _analysis("sell"), _analysis("buy"), _consensus()
        )
        rows = sk.conn.execute("SELECT atlas_changed_mind FROM debates").fetchall()
        assert rows[0]["atlas_changed_mind"] == 0


class TestScoreOutcome:
    def test_win(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        outcome = sk.score_outcome(did, 100.0, 110.0, 10.0, 0.10)
        assert outcome == "win"

    def test_loss(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        outcome = sk.score_outcome(did, 100.0, 90.0, -10.0, -0.10)
        assert outcome == "loss"

    def test_breakeven(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        outcome = sk.score_outcome(did, 100.0, 100.0, 0.0, 0.0)
        assert outcome == "breakeven"

    def test_mark_no_trade(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus("hold"))
        sk.mark_no_trade(did)
        row = sk.conn.execute("SELECT outcome FROM debates WHERE id = ?", (did,)).fetchone()
        assert row["outcome"] == "no_trade"


class TestMarkRefused:
    def test_marks_matching_debate_row(self, sk):
        signal_id = "premarket-20260413T084500-SPY-BUY-abcd1234"
        sk.log_debate(
            _analysis(), _analysis(), _analysis(), _consensus(), signal_id=signal_id
        )
        updated = sk.mark_refused(signal_id, "kill_switch")
        assert updated is True
        row = sk.conn.execute(
            "SELECT outcome FROM debates WHERE signal_id = ?", (signal_id,)
        ).fetchone()
        assert row["outcome"] == "refused_kill_switch"

    def test_returns_false_when_no_row_matches(self, sk):
        assert sk.mark_refused("no-such-signal", "expired") is False

    def test_empty_signal_id_is_noop(self, sk):
        assert sk.mark_refused("", "expired") is False

    def test_does_not_overwrite_existing_outcome(self, sk):
        signal_id = "midday-20260413T123000-QQQ-SELL-cafebabe"
        did = sk.log_debate(
            _analysis(), _analysis(), _analysis(), _consensus(), signal_id=signal_id
        )
        sk.score_outcome(did, 100.0, 110.0, 10.0, 0.10)
        # The debate already has an outcome of "win" — a refusal must not clobber it.
        updated = sk.mark_refused(signal_id, "already_executed")
        assert updated is False
        row = sk.conn.execute(
            "SELECT outcome FROM debates WHERE id = ?", (did,)
        ).fetchone()
        assert row["outcome"] == "win"


class TestHermesInterface:
    def test_unscored_debates(self, sk):
        sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        unscored = sk.get_unscored_debates()
        assert len(unscored) == 2

    def test_unreviewed_by_hermes(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        sk.score_outcome(did, 100.0, 110.0, 10.0, 0.10)
        unreviewed = sk.get_unreviewed_by_hermes()
        assert len(unreviewed) == 1

    def test_mark_hermes_reviewed(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        sk.score_outcome(did, 100.0, 110.0, 10.0, 0.10)
        sk.mark_hermes_reviewed(did, "Atlas was right about momentum")
        unreviewed = sk.get_unreviewed_by_hermes()
        assert len(unreviewed) == 0

    def test_export_for_hermes(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        sk.score_outcome(did, 100.0, 110.0, 10.0, 0.10)
        export = sk.export_for_hermes()
        assert "track_record" in export
        assert "unreviewed" in export
        assert "unscored" in export


class TestAgentStats:
    def test_no_data(self, sk):
        stats = sk.get_agent_stats("atlas")
        assert stats["total_scored"] == 0
        assert stats["insufficient_data"] is True

    def test_with_scored_debates(self, sk):
        did = sk.log_debate(
            _analysis("buy", confidence=0.8),
            _analysis("buy", confidence=0.7),
            _analysis("buy", confidence=0.8),
            _consensus("trade"),
        )
        sk.score_outcome(did, 100.0, 110.0, 10.0, 0.10)
        stats = sk.get_agent_stats("atlas")
        assert stats["total_scored"] == 1

    def test_full_track_record(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        sk.score_outcome(did, 100.0, 110.0, 10.0, 0.10)
        record = sk.get_full_track_record()
        assert "atlas" in record
        assert "sage" in record
        assert "convergence_outcomes" in record
        assert "concession_stats" in record


class TestNewColumns:
    def test_model_tracking(self, sk):
        did = sk.log_debate(
            _analysis(), _analysis(), _analysis(), _consensus(),
            scout_model="gpt-5.4", sage_model="opus",
        )
        row = sk.conn.execute("SELECT scout_model, sage_model FROM debates WHERE id = ?", (did,)).fetchone()
        assert row["scout_model"] == "gpt-5.4"
        assert row["sage_model"] == "opus"

    def test_brief_tracking(self, sk):
        did = sk.log_debate(
            _analysis(), _analysis(), _analysis(), _consensus(),
            brief_injected=1, brief_version=3,
        )
        row = sk.conn.execute("SELECT brief_injected, brief_version FROM debates WHERE id = ?", (did,)).fetchone()
        assert row["brief_injected"] == 1
        assert row["brief_version"] == 3

    def test_reasoning_archive(self, sk):
        did = sk.log_debate(
            _analysis(), _analysis(), _analysis(), _consensus(),
            atlas_full_reasoning="Scout thought deeply...",
            sage_full_reasoning="Sage was skeptical...",
            atlas_rebuttal_reasoning="Scout defended position...",
        )
        row = sk.conn.execute(
            "SELECT atlas_full_reasoning, sage_full_reasoning, atlas_rebuttal_reasoning FROM debates WHERE id = ?",
            (did,),
        ).fetchone()
        assert row["atlas_full_reasoning"] == "Scout thought deeply..."
        assert row["sage_full_reasoning"] == "Sage was skeptical..."
        assert row["atlas_rebuttal_reasoning"] == "Scout defended position..."

    def test_migration_idempotent(self, tmp_path):
        """Migration should be safe to run multiple times."""
        db = tmp_path / "test_migrate.db"
        sk1 = Scorekeeper(db_path=db)
        sk1.close()
        # Second init on same DB should not fail
        sk2 = Scorekeeper(db_path=db)
        sk2.close()


class TestGetDebate:
    def test_get_existing(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        row = sk.get_debate(did)
        assert row is not None
        assert row["id"] == did

    def test_get_missing(self, sk):
        assert sk.get_debate(999) is None


class TestConcessionStats:
    def test_no_data(self, sk):
        stats = sk.get_concession_stats()
        assert stats["conceded"]["total"] == 0
        assert stats["held_firm"]["total"] == 0

    def test_with_concession(self, sk):
        # Scout changes mind: buy → sell (concedes to Sage)
        did = sk.log_debate(
            _analysis("buy"), _analysis("sell"), _analysis("sell"), _consensus()
        )
        sk.score_outcome(did, 100, 110, 10, 0.10)
        stats = sk.get_concession_stats()
        assert stats["conceded"]["total"] == 1
        assert stats["conceded"]["wins"] == 1


class TestBriefInjectedFilter:
    def test_filter_briefed(self, sk):
        # Log briefed debate
        did1 = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus(), brief_injected=1)
        sk.score_outcome(did1, 100, 110, 10, 0.10)
        # Log control debate
        did2 = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus(), brief_injected=0)
        sk.score_outcome(did2, 100, 90, -10, -0.10)

        briefed = sk.get_agent_stats("atlas", brief_injected=1)
        assert briefed["total_scored"] == 1

        control = sk.get_agent_stats("atlas", brief_injected=0)
        assert control["total_scored"] == 1

    def test_last_n(self, sk):
        for i in range(5):
            did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
            sk.score_outcome(did, 100, 110, 10, 0.10)

        stats = sk.get_agent_stats("atlas", last_n=3)
        assert stats["total_scored"] == 3

    def test_min_sample_insufficient(self, sk):
        did = sk.log_debate(_analysis(), _analysis(), _analysis(), _consensus())
        sk.score_outcome(did, 100, 110, 10, 0.10)
        stats = sk.get_agent_stats("atlas", min_sample=10)
        assert stats["insufficient_data"] is True
