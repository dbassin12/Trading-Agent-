import json
from pathlib import Path

from trading_agent import debate_helpers as module


def test_build_policy_prompt_context_summarizes_dynamic_policy_constraints(tmp_path: Path):
    market_dir = tmp_path / "data" / "market"
    market_dir.mkdir(parents=True)
    (market_dir / "2026-04-13.json").write_text(
        json.dumps(
            {
                "market_regime": {"label": "trend", "status": "ok", "summary": "Risk appetite improving."},
                "market_research": {"selected_symbols": ["MSFT", "NVDA"]},
                "quotes": {"SPY": {}, "MSFT": {}, "NVDA": {}},
            }
        )
    )

    context = module.build_policy_prompt_context(
        account={"equity": 1000.0, "cash": 780.0, "portfolio_value": 1000.0},
        positions=[{"symbol": "SPY", "qty": 2.0, "market_value": 220.0}, {"symbol": "TLT", "qty": -1.0}],
        project_root=tmp_path,
    )

    assert "## Strategy Policy Context" in context
    assert "Cash: $780.00 (78.0%)" in context
    assert "Invested: $220.00 (22.0%)" in context
    assert "Minimum cash reserve: 30.0%" in context
    assert "Target invested floor: 70.0%" in context
    assert "Target cash ceiling before redeployment: 30.0%" in context
    assert "Deployment posture: UNDERINVESTED" in context
    assert "roughly a 30% cash reserve" in context
    assert "bonds or gold when equities are weak" in context
    assert "- SPY: 2.0 shares long" in context
    assert "- Stock buys: ALLOWED" in context
    assert "- Naked short stock: BLOCKED" in context
    assert "- Uncovered options: BLOCKED" in context
    assert "- SPY: stock sell ALLOWED" in context
    assert "- SPY: covered calls BLOCKED" in context
    assert "- MSFT: stock sell BLOCKED" in context
    assert "- MSFT: covered calls BLOCKED" in context
    assert "Focus symbols checked: SPY, MSFT, NVDA" in context


def test_build_market_research_prompt_context_surfaces_ranked_long_entry_board(tmp_path: Path):
    market_dir = tmp_path / "data" / "market"
    market_dir.mkdir(parents=True)
    (market_dir / "2026-04-13.json").write_text(
        json.dumps(
            {
                "market_regime": {"label": "risk_on", "status": "ok", "summary": "Breadth expanding."},
                "market_research": {
                    "status": "ok",
                    "long_entry_strategy": {"status": "ready", "top_symbol": "NVDA", "ready_count": 2},
                    "candidates": [
                        {
                            "symbol": "NVDA",
                            "tier": "tier_1",
                            "setup_type": "breakout",
                            "setup_ready": True,
                            "long_score": 9.1,
                            "entry_trigger": "Breakout continuation with volume confirmation.",
                            "summary": "20d return 18%, trading above SMA20/SMA50",
                            "fundamentals": {
                                "trailing_pe": 52.1,
                                "forward_pe": 34.8,
                                "price_to_sales": 21.4,
                                "ev_to_ebitda": 30.2,
                                "revenue_growth": 0.24,
                                "earnings_growth": 0.29,
                                "next_earnings_date": "2026-05-28",
                                "valuation_signal": "growth_premium",
                                "summary": "wFV $245 | IRR 11.0% | max buy $122 @ 15% | P/E 52.1x vs 48.0x avg (+9%) | view growth_premium",
                            },
                            "signals": {"return_20d": 0.18, "volume_ratio": 1.8, "distance_from_high_20d": 0.01},
                        },
                        {
                            "symbol": "MSFT",
                            "tier": "tier_2",
                            "setup_type": "pullback",
                            "setup_ready": True,
                            "long_score": 7.6,
                            "entry_trigger": "Buyable pullback holding trend support.",
                            "summary": "20d return 9%, above trend support",
                            "signals": {"return_20d": 0.09, "volume_ratio": 1.2, "distance_from_high_20d": 0.03},
                        },
                    ],
                },
            }
        )
    )

    context = module.build_market_research_prompt_context(project_root=tmp_path)

    assert "## Long Entry Strategy v1" in context
    assert "Regime: risk_on" in context
    assert "Tier 1" in context
    assert "NVDA" in context
    assert "breakout" in context.lower()
    assert "setup-ready" in context.lower()
    assert "bucket" in context
    assert "valuation/fundamentals:" in context
    assert "wFV $245" in context
    assert "IRR 11.0%" in context
    assert "view growth_premium" in context
    assert "Use the valuation/fundamentals line to label each thesis explicitly" in context
    assert "Prefer long ideas from Tier 1/Tier 2 names" in context
    assert "do not default to SPY/QQQ" in context
    assert "sale / mispricing thesis" in context


def test_build_market_research_prompt_context_pushes_deployment_fallback_when_underinvested(tmp_path: Path):
    market_dir = tmp_path / "data" / "market"
    market_dir.mkdir(parents=True)
    (market_dir / "2026-04-13.json").write_text(
        json.dumps(
            {
                "market_regime": {"label": "unknown", "status": "fallback", "summary": "Insufficient breadth."},
                "market_research": {
                    "status": "deploy_fallback",
                    "capital_deployment": {"is_underinvested": True},
                    "long_entry_strategy": {"status": "deploy_fallback", "summary": "Use fallback deployment board."},
                    "candidates": [
                        {
                            "symbol": "TLT",
                            "tier": "tier_2",
                            "setup_type": "trend",
                            "setup_ready": False,
                            "deployment_bucket": "bonds",
                            "long_score": 6.0,
                            "entry_trigger": "Trend continuation while price stays above moving averages.",
                            "summary": "20d return 4%, trading above SMA20/SMA50",
                            "signals": {"return_20d": 0.04, "volume_ratio": 1.1, "distance_from_high_20d": 0.02},
                        }
                    ],
                },
            }
        )
    )

    context = module.build_market_research_prompt_context(project_root=tmp_path)

    assert "TLT" in context
    assert "bonds" in context
    assert "deploy_fallback" in context
    assert "bonds and gold are acceptable deployment vehicles" in context
    assert "sale / mispricing thesis" in context


def test_build_portfolio_review_prompt_context_surfaces_hold_trim_exit_add_recommendations(tmp_path: Path):
    market_dir = tmp_path / "data" / "market"
    market_dir.mkdir(parents=True)
    (market_dir / "2026-05-01.json").write_text(
        json.dumps(
            {
                "bars": {
                    "CRWD": [{"timestamp": f"2026-01-{(i % 28) + 1:02d}T00:00:00", "open": 100 + i, "high": 101 + i, "low": 99 + i, "close": 100 + (i * 2.0), "volume": 1000000, "vwap": 100 + (i * 2.0)} for i in range(60)],
                    "SNOW": [{"timestamp": f"2026-01-{(i % 28) + 1:02d}T00:00:00", "open": 200 - i, "high": 201 - i, "low": 199 - i, "close": 200 - (i * 2.0), "volume": 1000000, "vwap": 200 - (i * 2.0)} for i in range(60)],
                    "JPM": [{"timestamp": f"2026-01-{(i % 28) + 1:02d}T00:00:00", "open": 150 + i, "high": 151 + i, "low": 149 + i, "close": 150 + (i * 0.8), "volume": 1000000, "vwap": 150 + (i * 0.8)} for i in range(60)],
                }
            }
        )
    )

    original_review = module.review_portfolio_holdings

    def fake_review(positions, **kwargs):
        return {
            "summary": "Reviewed 3 long holdings: 1 hold, 1 trim, 1 exit, 0 add.",
            "heuristics": {"rules": ["oversized concentration => trim", "upcoming earnings => caution flag"]},
            "holdings": [
                {
                    "symbol": "SNOW",
                    "shares": 20.0,
                    "market_value": 2500.0,
                    "portfolio_weight": 0.25,
                    "unrealized_pl": -600.0,
                    "unrealized_plpc": -0.19,
                    "technical_summary": "20d -12.0%, below key MAs, MACD-, RSI 34",
                    "valuation_summary": "tPE 90.0 | rev -3% | EPS -12% | view expensive_weak_growth",
                    "next_earnings_date": "2026-05-18",
                    "caution_flags": [],
                    "action": "exit",
                    "reason": "Expensive weak-growth profile plus weak technicals makes this an exit candidate.",
                },
                {
                    "symbol": "CRWD",
                    "shares": 10.0,
                    "market_value": 3500.0,
                    "portfolio_weight": 0.35,
                    "unrealized_pl": 450.0,
                    "unrealized_plpc": 0.15,
                    "technical_summary": "20d +18.0%, above SMA20/SMA50, MACD+, RSI 66",
                    "valuation_summary": "tPE 70.0 | rev +25% | EPS +28% | view growth_premium",
                    "next_earnings_date": "2026-05-20",
                    "caution_flags": [],
                    "action": "trim",
                    "reason": "Position is oversized at 35.0% of portfolio",
                },
                {
                    "symbol": "MSFT",
                    "shares": 2.0,
                    "market_value": 350.0,
                    "portfolio_weight": 0.035,
                    "unrealized_pl": 40.0,
                    "unrealized_plpc": 0.13,
                    "technical_summary": "20d +6.0%, above SMA20/SMA50, MACD+, RSI 61",
                    "valuation_summary": "tPE 38.0 | rev +14% | EPS +15% | next ER 2026-05-05 | view growth_premium",
                    "next_earnings_date": "2026-05-05",
                    "caution_flags": ["earnings in 4d"],
                    "action": "hold",
                    "reason": "Premium valuation is supported by strong trend, so hold rather than fight momentum. Upcoming earnings in 4d warrants caution.",
                },
            ],
        }

    module.review_portfolio_holdings = fake_review
    try:
        context = module.build_portfolio_review_prompt_context(
            account={"portfolio_value": 10000.0},
            positions=[{"symbol": "CRWD", "qty": 10.0}, {"symbol": "SNOW", "qty": 20.0}, {"symbol": "MSFT", "qty": 2.0}],
            project_root=tmp_path,
        )
    finally:
        module.review_portfolio_holdings = original_review

    assert "## Portfolio Review Context v1" in context
    assert "Reviewed 3 long holdings" in context
    assert "action EXIT" in context
    assert "action TRIM" in context
    assert "action HOLD" in context
    assert "caution: earnings in 4d" in context
    assert "evaluate current holdings alongside new buys" in context



def test_run_debate_wraps_openclaw_output_before_extracting_json():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert 'rawfile=$(mktemp "${TMPDIR:-/tmp}/openclaw.${model}.XXXXXX")' in script
    assert 'openclaw agent --agent "$model" --message "$prompt" --local --json > "$rawfile" 2>&1' in script
    assert 'python "$PROJECT_DIR/scripts/_openclaw_extract.py" "$rawfile" "$outfile"' in script
    assert "sed -n '/^{$/,$p'" not in script


def test_run_debate_injects_policy_context_into_all_debate_prompts():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert 'POLICY_CONTEXT=$(python -m trading_agent.debate_helpers policy_context' in script
    assert 'Policy constraints you must obey:' in script
    assert '$POLICY_CONTEXT' in script
    assert 'LONG_ENTRY_CONTEXT=$(python -m trading_agent.debate_helpers market_research_context' in script
    assert 'Long-entry candidate board:' in script
    assert '$LONG_ENTRY_CONTEXT' in script
    assert 'PORTFOLIO_REVIEW_CONTEXT=$(python -m trading_agent.debate_helpers portfolio_review_context' in script
    assert 'Current portfolio review:' in script
    assert '$PORTFOLIO_REVIEW_CONTEXT' in script
    assert 'Your objective is highest expected return subject to policy compliance' in script
    assert "If you reject Scout's preferred buy, propose the next-best higher-expected-return compliant buy" in script
    assert 'Do not retreat to SPY/QQQ/hold without proving it beats the named alternatives on expected return.' in script


def test_run_debate_defines_data_dir_for_summary_and_explanation_lookup():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert 'DATA_DIR="$PROJECT_DIR/data"' in script
    assert 'LOG_DIR="$DATA_DIR/logs"' in script
    assert 'explanation_path = Path("$DATA_DIR/explanations/latest_explanation.json")' in script


def test_run_debate_sage_unavailable_path_stays_observable_and_non_executing():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert 'Sage (Opus) failed — activating kill switch and emitting synthetic hold consensus' in script
    assert 'activate_kill_switch "Sage (Opus) unavailable"' in script
    assert 'SAGE_MODEL="unavailable"' in script
    assert 'Skipping Scout rebuttal because Sage was unavailable — synthesizing hold rebuttal' in script
    assert '"action": "hold"' in script
    assert 'log "No trade handoff required: $ACTION"' in script
