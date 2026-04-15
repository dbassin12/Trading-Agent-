"""Scorekeeper — records debate predictions and scores them against actual outcomes.

This is the foundation Hermes will build on. Every debate gets logged with:
- What Scout said (action, confidence, full reasoning)
- What Sage said (action, confidence, full reasoning)
- What the consensus decided
- What actually happened (filled later when trade closes)

Hermes reads this to learn which agent is more reliable, which signal types
work, and how to calibrate confidence.
"""

import json
import logging
import sqlite3
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

_project_root = Path(__file__).resolve().parent.parent.parent

SCOREKEEPER_SCHEMA = """
CREATE TABLE IF NOT EXISTS debates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    time_slot TEXT NOT NULL,
    timestamp TEXT NOT NULL,

    -- Scout (GPT-5.4 or fallback)
    atlas_action TEXT NOT NULL,
    atlas_symbol TEXT,
    atlas_confidence REAL NOT NULL,
    atlas_reasoning TEXT,
    atlas_changed_mind INTEGER DEFAULT 0,

    -- Sage (Claude Opus)
    sage_action TEXT NOT NULL,
    sage_symbol TEXT,
    sage_confidence REAL NOT NULL,
    sage_reasoning TEXT,

    -- Consensus
    consensus_action TEXT NOT NULL,
    consensus_reason TEXT,
    convergence TEXT,
    size_multiplier REAL,

    -- Outcome (filled later by score_outcome)
    trade_executed INTEGER DEFAULT 0,
    entry_price REAL,
    exit_price REAL,
    actual_pnl REAL,
    actual_pnl_pct REAL,
    outcome TEXT,  -- "win", "loss", "breakeven", "no_trade"
    outcome_scored_at TEXT,

    -- Hermes interface
    hermes_reviewed INTEGER DEFAULT 0,
    hermes_notes TEXT
);

CREATE TABLE IF NOT EXISTS agent_accuracy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    agent TEXT NOT NULL,
    total_calls INTEGER DEFAULT 0,
    correct_calls INTEGER DEFAULT 0,
    win_rate REAL,
    avg_confidence REAL,
    confidence_calibration REAL,
    signal_type TEXT,
    notes TEXT
);

CREATE INDEX IF NOT EXISTS idx_debates_date ON debates(date);
CREATE INDEX IF NOT EXISTS idx_debates_outcome ON debates(outcome);
CREATE INDEX IF NOT EXISTS idx_agent_accuracy_agent ON agent_accuracy(agent);
"""

# Columns added in Phase 2.5 — applied via ALTER TABLE on existing DBs
_MIGRATIONS = [
    ("scout_model", "TEXT DEFAULT ''"),
    ("sage_model", "TEXT DEFAULT ''"),
    ("brief_injected", "INTEGER DEFAULT 0"),
    ("brief_version", "INTEGER DEFAULT 0"),
    ("atlas_full_reasoning", "TEXT DEFAULT ''"),
    ("sage_full_reasoning", "TEXT DEFAULT ''"),
    ("atlas_rebuttal_reasoning", "TEXT DEFAULT ''"),
    ("signal_id", "TEXT DEFAULT ''"),
]


def _migrate(conn: sqlite3.Connection) -> None:
    """Add new columns if they don't exist yet. Safe to run on every startup."""
    existing = {
        row[1] for row in conn.execute("PRAGMA table_info(debates)").fetchall()
    }
    for col_name, col_def in _MIGRATIONS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE debates ADD COLUMN {col_name} {col_def}")
            logger.info(f"Migrated: added debates.{col_name}")
    conn.commit()


class Scorekeeper:
    def __init__(self, db_path: Path | None = None):
        if db_path is None:
            db_path = _project_root / "data" / "scorekeeper.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCOREKEEPER_SCHEMA)
        _migrate(self.conn)
        self.conn.commit()

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def log_debate(
        self,
        atlas_analysis: dict,
        sage_analysis: dict,
        atlas_rebuttal: dict,
        consensus: dict,
        time_slot: str = "",
        scout_model: str = "",
        sage_model: str = "",
        brief_injected: int = 0,
        brief_version: int = 0,
        atlas_full_reasoning: str = "",
        sage_full_reasoning: str = "",
        atlas_rebuttal_reasoning: str = "",
        signal_id: str = "",
    ) -> int:
        """Log a complete debate cycle. Returns the debate ID."""
        today = datetime.now().strftime("%Y-%m-%d")
        if not time_slot:
            time_slot = datetime.now().strftime("%H:%M")

        # Did Scout change mind?
        atlas_initial_action = atlas_analysis.get("action", "hold")
        atlas_final_action = atlas_rebuttal.get("action", "hold")
        changed_mind = 1 if atlas_initial_action != atlas_final_action else 0

        decision = consensus.get("decision", consensus)
        if not signal_id:
            signal_id = consensus.get("signal_id", "") if isinstance(consensus, dict) else ""

        cursor = self.conn.execute(
            """INSERT INTO debates
            (date, time_slot, timestamp,
             atlas_action, atlas_symbol, atlas_confidence, atlas_reasoning, atlas_changed_mind,
             sage_action, sage_symbol, sage_confidence, sage_reasoning,
             consensus_action, consensus_reason, convergence, size_multiplier,
             scout_model, sage_model, brief_injected, brief_version,
             atlas_full_reasoning, sage_full_reasoning, atlas_rebuttal_reasoning, signal_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                today, time_slot, self._now(),
                atlas_final_action,
                atlas_rebuttal.get("symbol"),
                atlas_rebuttal.get("confidence", 0),
                atlas_rebuttal.get("reasoning", ""),
                changed_mind,
                sage_analysis.get("action", "hold"),
                sage_analysis.get("symbol"),
                sage_analysis.get("confidence", 0),
                sage_analysis.get("reasoning", ""),
                decision.get("action", "hold"),
                decision.get("reason", ""),
                decision.get("convergence", ""),
                decision.get("size_multiplier", 0),
                scout_model,
                sage_model,
                brief_injected,
                brief_version,
                atlas_full_reasoning,
                sage_full_reasoning,
                atlas_rebuttal_reasoning,
                signal_id,
            ),
        )
        self.conn.commit()
        debate_id = cursor.lastrowid
        logger.info(f"Debate #{debate_id} logged: {decision.get('action')} ({decision.get('convergence')})")
        return debate_id

    def score_outcome(
        self,
        debate_id: int,
        entry_price: float | None,
        exit_price: float | None,
        actual_pnl: float,
        actual_pnl_pct: float,
    ) -> str:
        """Score a debate after the trade closes. Returns outcome label."""
        if actual_pnl > 0:
            outcome = "win"
        elif actual_pnl < 0:
            outcome = "loss"
        else:
            outcome = "breakeven"

        self.conn.execute(
            """UPDATE debates SET
                trade_executed = 1,
                entry_price = ?,
                exit_price = ?,
                actual_pnl = ?,
                actual_pnl_pct = ?,
                outcome = ?,
                outcome_scored_at = ?
            WHERE id = ?""",
            (entry_price, exit_price, actual_pnl, actual_pnl_pct, outcome, self._now(), debate_id),
        )
        self.conn.commit()
        logger.info(f"Debate #{debate_id} scored: {outcome} (P&L: ${actual_pnl:.2f})")
        return outcome

    def mark_no_trade(self, debate_id: int) -> None:
        """Mark a debate where consensus was hold/blocked."""
        self.conn.execute(
            "UPDATE debates SET outcome = 'no_trade', outcome_scored_at = ? WHERE id = ?",
            (self._now(), debate_id),
        )
        self.conn.commit()

    def mark_refused(self, signal_id: str, refusal_code: str) -> bool:
        """Mark the debate row for `signal_id` as refused at execution time.

        The outcome is written as `refused_<code>` so refusals and real
        trade outcomes share the same column but are trivially filterable.
        Only updates rows that have no outcome yet — a refusal must never
        overwrite a real trade result recorded later.

        Returns True if a matching debate row was updated.
        """
        if not signal_id:
            return False
        outcome = f"refused_{refusal_code}"
        cursor = self.conn.execute(
            "UPDATE debates SET outcome = ?, outcome_scored_at = ? "
            "WHERE signal_id = ? AND outcome IS NULL",
            (outcome, self._now(), signal_id),
        )
        self.conn.commit()
        return cursor.rowcount > 0

    def get_unscored_debates(self) -> list[dict]:
        """Get debates that haven't been scored yet. Hermes uses this."""
        rows = self.conn.execute(
            "SELECT * FROM debates WHERE outcome IS NULL ORDER BY date, time_slot"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_unreviewed_by_hermes(self) -> list[dict]:
        """Get scored debates Hermes hasn't reviewed yet."""
        rows = self.conn.execute(
            "SELECT * FROM debates WHERE outcome IS NOT NULL AND hermes_reviewed = 0 ORDER BY date"
        ).fetchall()
        return [dict(r) for r in rows]

    def mark_hermes_reviewed(self, debate_id: int, notes: str = "") -> None:
        """Hermes calls this after reviewing a debate."""
        self.conn.execute(
            "UPDATE debates SET hermes_reviewed = 1, hermes_notes = ? WHERE id = ?",
            (notes, debate_id),
        )
        self.conn.commit()

    def get_agent_stats(
        self,
        agent: str,
        brief_injected: int | None = None,
        min_sample: int = 0,
        last_n: int | None = None,
    ) -> dict:
        """Get accuracy stats for an agent. Hermes uses this for analysis.

        Args:
            agent: "atlas" or "sage"
            brief_injected: if set, filter to coached (1) or control (0) debates
            min_sample: return insufficient_data flag if below this threshold
            last_n: only look at the N most recent scored debates
        """
        if agent == "atlas":
            col_action = "atlas_action"
            col_confidence = "atlas_confidence"
        elif agent == "sage":
            col_action = "sage_action"
            col_confidence = "sage_confidence"
        else:
            return {"error": f"Unknown agent: {agent}"}

        query = f"""SELECT {col_action} as action, {col_confidence} as confidence,
                       outcome, actual_pnl, consensus_action
                FROM debates WHERE outcome IS NOT NULL"""
        params: list = []

        if brief_injected is not None:
            query += " AND brief_injected = ?"
            params.append(brief_injected)

        query += " ORDER BY date DESC, time_slot DESC"

        if last_n is not None:
            query += " LIMIT ?"
            params.append(last_n)

        rows = self.conn.execute(query, params).fetchall()

        if not rows:
            return {"agent": agent, "total_scored": 0, "insufficient_data": True, "message": "No scored debates yet"}

        total = len(rows)
        if total < min_sample:
            return {"agent": agent, "total_scored": total, "insufficient_data": True}

        correct = 0
        confidences = []

        for r in rows:
            confidences.append(r["confidence"])
            if r["outcome"] == "win" and r["action"] == r["consensus_action"]:
                correct += 1
            elif r["outcome"] == "loss" and r["action"] != r["consensus_action"]:
                correct += 1
            elif r["outcome"] == "no_trade" and r["action"] == "hold":
                correct += 1

        win_rate = correct / total if total > 0 else 0
        avg_confidence = sum(confidences) / len(confidences) if confidences else 0
        calibration = abs(win_rate - avg_confidence) if avg_confidence > 0 else None

        return {
            "agent": agent,
            "total_scored": total,
            "correct": correct,
            "win_rate": round(win_rate, 3),
            "avg_confidence": round(avg_confidence, 3),
            "confidence_calibration": round(calibration, 3) if calibration is not None else None,
            "insufficient_data": False,
        }

    def get_debate(self, debate_id: int) -> dict | None:
        """Get a single debate by ID. Returns full row as dict."""
        row = self.conn.execute(
            "SELECT * FROM debates WHERE id = ?", (debate_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_concession_stats(self) -> dict:
        """Stats on debates where Scout changed mind after Sage's critique."""
        conceded = self.conn.execute(
            """SELECT outcome, actual_pnl, sage_confidence
               FROM debates WHERE atlas_changed_mind = 1 AND outcome IS NOT NULL"""
        ).fetchall()

        firm = self.conn.execute(
            """SELECT outcome, actual_pnl, sage_confidence
               FROM debates WHERE atlas_changed_mind = 0 AND outcome IS NOT NULL"""
        ).fetchall()

        def _stats(rows):
            if not rows:
                return {"total": 0}
            total = len(rows)
            wins = sum(1 for r in rows if r["outcome"] == "win")
            avg_pnl = sum(r["actual_pnl"] or 0 for r in rows) / total
            avg_sage_conf = sum(r["sage_confidence"] for r in rows) / total
            return {
                "total": total,
                "wins": wins,
                "win_rate": round(wins / total, 3),
                "avg_pnl": round(avg_pnl, 2),
                "avg_sage_confidence": round(avg_sage_conf, 3),
            }

        return {"conceded": _stats(conceded), "held_firm": _stats(firm)}

    def get_full_track_record(self) -> dict:
        """Complete track record for Hermes to analyze."""
        atlas = self.get_agent_stats("atlas")
        sage = self.get_agent_stats("sage")

        # Convergence stats
        rows = self.conn.execute(
            """SELECT convergence, outcome, COUNT(*) as count
               FROM debates WHERE outcome IS NOT NULL
               GROUP BY convergence, outcome"""
        ).fetchall()

        convergence_stats = {}
        for r in rows:
            conv = r["convergence"] or "unknown"
            if conv not in convergence_stats:
                convergence_stats[conv] = {}
            convergence_stats[conv][r["outcome"]] = r["count"]

        # Changed mind stats
        changed = self.conn.execute(
            """SELECT outcome, COUNT(*) as count FROM debates
               WHERE atlas_changed_mind = 1 AND outcome IS NOT NULL
               GROUP BY outcome"""
        ).fetchall()
        changed_mind_outcomes = {r["outcome"]: r["count"] for r in changed}

        return {
            "generated_at": self._now(),
            "atlas": atlas,
            "sage": sage,
            "convergence_outcomes": convergence_stats,
            "atlas_changed_mind_outcomes": changed_mind_outcomes,
            "concession_stats": self.get_concession_stats(),
        }

    def export_for_hermes(self) -> dict:
        """Export everything Hermes needs in one call."""
        return {
            "track_record": self.get_full_track_record(),
            "unreviewed": self.get_unreviewed_by_hermes(),
            "unscored": self.get_unscored_debates(),
        }

    def close(self):
        self.conn.close()
