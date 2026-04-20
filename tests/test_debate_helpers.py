import json
from pathlib import Path

import pytest

from trading_agent import debate_helpers as module


@pytest.fixture(autouse=True)
def _legacy_default_experiment_mode(monkeypatch):
    monkeypatch.setenv("EXPERIMENT_MODE", "off")
    monkeypatch.delenv("TRADING_EXPERIMENT_MODE", raising=False)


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
    assert "Minimum cash reserve: 20.0%" in context
    assert "Target invested floor: 75.0%" in context
    assert "Target cash ceiling before redeployment: 25.0%" in context
    assert "Deployment posture: UNDERINVESTED" in context
    assert "roughly a 20-25% cash reserve" in context
    assert "bonds or gold when equities are weak" in context
    assert "- SPY: 2.0 shares long" in context
    assert "- Stock buys: BLOCKED" in context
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
    assert "SPY, QQQ, VTI, DIA, and IWM are forbidden buys" in context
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


def test_build_market_research_prompt_context_surfaces_defined_risk_options_in_swing_mode(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("EXPERIMENT_MODE", "swing")
    market_dir = tmp_path / "data" / "market"
    market_dir.mkdir(parents=True)
    (market_dir / "2026-04-13.json").write_text(
        json.dumps(
            {
                "market_regime": {"label": "risk_on", "status": "ok", "summary": "Breadth expanding."},
                "market_research": {
                    "status": "ok",
                    "long_entry_strategy": {"status": "ready", "top_symbol": "NVDA", "ready_count": 1},
                    "candidates": [
                        {
                            "symbol": "NVDA",
                            "tier": "tier_1",
                            "setup_type": "breakout",
                            "setup_ready": True,
                            "deployment_bucket": "blue_chip",
                            "long_score": 9.1,
                            "entry_trigger": "Breakout continuation with volume confirmation.",
                            "summary": "20d return 18%, trading above SMA20/SMA50",
                            "signals": {"return_20d": 0.18, "volume_ratio": 1.8, "distance_from_high_20d": 0.01},
                            "trade_expression": {
                                "asset_class": "option",
                                "structure": "call_debit_spread",
                                "defined_risk": True,
                                "summary": "Defined-risk options allowed: prefer a bull call spread on NVDA instead of stock when the swing thesis is asymmetric.",
                                "execution_blocker": "options trade execution is not wired end-to-end in this pipeline yet",
                            },
                        }
                    ],
                },
            }
        )
    )

    context = module.build_market_research_prompt_context(project_root=tmp_path)

    assert "Defined-risk options are allowed in this experiment" in context
    assert "preferred expression:" in context
    assert "bull call spread" in context
    assert "execution note: options trade execution is not wired end-to-end in this pipeline yet" in context


def test_build_market_research_prompt_context_reframes_cash_as_tactical_dry_powder_in_slow_swing(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("EXPERIMENT_MODE", "slow_swing")
    market_dir = tmp_path / "data" / "market"
    market_dir.mkdir(parents=True)
    (market_dir / "2026-04-13.json").write_text(
        json.dumps(
            {
                "market_regime": {"label": "risk_on", "status": "ok", "summary": "Breadth expanding."},
                "market_research": {
                    "status": "ok",
                    "capital_deployment": {"is_underinvested": True},
                    "long_entry_strategy": {"status": "watch", "summary": "Slow swing mode allows strong multi-day deployment ideas before they become perfect breakouts."},
                    "candidates": [
                        {
                            "symbol": "JPM",
                            "tier": "tier_2",
                            "setup_type": "pullback",
                            "setup_ready": False,
                            "deployment_bucket": "blue_chip",
                            "long_score": 6.0,
                            "entry_trigger": "Buyable pullback holding trend support.",
                            "summary": "20d return 7%, above trend support, valuation rerating setup",
                            "fundamentals": {"valuation_signal": "rerating_candidate", "summary": "tPE 11.0 | view rerating_candidate"},
                            "signals": {"return_20d": 0.07, "volume_ratio": 1.0, "distance_from_high_20d": 0.03},
                            "trade_expression": {
                                "asset_class": "option",
                                "structure": "long_call",
                                "defined_risk": True,
                                "time_horizon": "multi_day_swing",
                                "same_day_timing": False,
                                "summary": "Defined-risk options allowed only for the multi-day thesis.",
                            },
                        }
                    ],
                },
            }
        )
    )

    context = module.build_market_research_prompt_context(project_root=tmp_path)

    assert "Experiment mode: slow_swing" in context
    assert "tactical dry powder" in context
    assert "not as a permanent target" in context
    assert "rerating candidates, pullback leaders, catalysts, relative strength" in context
    assert "never for same-day timing or intraday chasing" in context
    assert "do not anchor every cycle to a fixed cash target" in context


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


def test_run_debate_defaults_ladder_cascade_to_shadow_and_sources_env():
    """LADDER_CASCADE must default to `shadow` (log-only, no behavioral change)
    so that a missing or unreadable `.env` never silently promotes the feature
    to active. `.env` is sourced at bash level so operator overrides propagate
    into every export-with-default below. (Previously: default was `1`, and
    `.env` was never sourced at bash level — a known drift bug.)
    """
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    # Default must be shadow, not 1
    assert 'export LADDER_CASCADE="${LADDER_CASCADE:-shadow}"' in script

    # .env must be sourced at bash level before any env-gated defaults.
    assert 'if [ -f .env ]; then' in script
    assert 'source .env' in script
    # Sourcing must precede the LADDER_CASCADE export so the .env value wins.
    source_idx = script.find('source .env')
    ladder_idx = script.find('export LADDER_CASCADE')
    assert 0 < source_idx < ladder_idx, "LADDER_CASCADE export must come after .env sourcing"


def test_run_debate_sage_unavailable_path_stays_observable_and_non_executing():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert 'Sage (Opus) failed — activating kill switch and emitting synthetic hold consensus' in script
    assert 'activate_kill_switch "Sage (Opus) unavailable"' in script
    assert 'SAGE_MODEL="unavailable"' in script
    assert 'Skipping Scout rebuttal because Sage was unavailable — synthesizing hold rebuttal' in script
    assert '"action": "hold"' in script
    assert 'log "No trade handoff required: $ACTION"' in script


def test_build_guardrails_prompt_context_reads_repo_guardrails_file(tmp_path: Path):
    (tmp_path / "GUARDRAILS.md").write_text(
        "# Test Guardrails\n\n- Never buy passive beta.\n- Max 5% per position.\n"
    )

    context = module.build_guardrails_prompt_context(project_root=tmp_path)

    assert "## Constitutional Guardrails" in context
    assert "override any coaching brief" in context
    assert "Never buy passive beta" in context
    assert "Max 5% per position" in context


def test_build_guardrails_prompt_context_returns_empty_when_file_missing(tmp_path: Path):
    assert module.build_guardrails_prompt_context(project_root=tmp_path) == ""


def test_repo_guardrails_file_encodes_key_operator_rules():
    content = Path("/Users/davidsopenclaw/projects/Trading-Agent-/GUARDRAILS.md").read_text()
    # Operator rules that must not drift silently — these are the things
    # we've already burned hours rediscovering in handoffs. Numbers now live
    # in policy_constants.py and are auto-rendered into GUARDRAILS.md, so
    # assertions here check that the semantics survive, not specific digits.
    assert "Passive-beta symbols the bot may NEVER buy" in content
    assert all(sym in content for sym in ("SPY", "QQQ", "VTI", "IWM", "DIA"))
    assert "Baseline minimum cash reserve" in content
    assert "Target invested floor by regime" in content
    assert "No intraday / same-day options" in content
    assert "invalidation trigger" in content


def test_run_debate_injects_guardrails_context_before_policy_context():
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    assert 'GUARDRAILS_CONTEXT=$(python -m trading_agent.debate_helpers guardrails_context' in script
    # Guardrails must appear in all three prompts (Scout, Sage, rebuttal) and
    # must come BEFORE the softer "Policy constraints" block so the absolute
    # rules are anchored first.
    assert script.count('$GUARDRAILS_CONTEXT') == 3  # Scout + Sage + rebuttal prompts
    # Structural check: immediately followed by the Policy header in each prompt
    assert '$GUARDRAILS_CONTEXT\n\nPolicy constraints you must obey:\n$POLICY_CONTEXT' in script


def test_run_debate_parses_harness_status_and_degrades_gracefully():
    """Phase 3: run_debate.sh must parse the `harness` field from hermes_guard
    and honor openclaw_degraded / hermes_degraded flags. Shell-structural test:
    we assert the key tokens are present rather than executing the script.
    """
    script = Path("/Users/davidsopenclaw/projects/Trading-Agent-/scripts/run_debate.sh").read_text()

    # Harness flags get parsed from the guard JSON
    assert "OPENCLAW_DEGRADED=" in script
    assert "HERMES_DEGRADED=" in script
    assert "harness" in script and "openclaw_degraded" in script

    # When OpenClaw is degraded, operator is notified + env var is exported so
    # downstream Scout invocations can see it.
    assert 'export OPENCLAW_DEGRADED=1' in script
    assert "multi-provider compromised" in script
    assert "OpenClaw harness degraded" in script

    # When Hermes is degraded, brief injection is skipped — mirror the
    # existing hermes_kill_switch path.
    assert 'if [ "$HERMES_DEGRADED" = "1" ]; then' in script
    assert "hermes harness degraded" in script

    # The default-branch fallback JSON must include the harness keys so even
    # when hermes_guard itself crashes, the shell still gets a well-shaped
    # payload and degrades open (both flags → true).
    assert '"harness"' in script
    assert '"openclaw_degraded":true' in script
    assert '"hermes_degraded":true' in script


def test_models_json_scout_is_openclaw_only_never_anthropic():
    """Operator decision (2026-04-17): Scout must NEVER be routed to any
    Anthropic-backed provider. Anthropic blocks the OpenClaw → claude-cli
    pattern anyway, and routing Scout to claude-cli would also break the
    Scout=non-Claude / Sage=Claude provider-diversity invariant.

    Current invariant: Scout has exactly one entry (`openclaw`). If OpenClaw
    is down, the debate skips this cycle — fail fast beats fail dirty.
    """
    import json as _json
    chain = _json.loads(
        Path("/Users/davidsopenclaw/projects/Trading-Agent-/models.json").read_text()
    )
    scout = chain["scout"]
    assert len(scout) == 1, "scout chain must be a single entry (openclaw); no fallbacks"
    assert scout[0]["via"] == "openclaw", "scout primary must be openclaw"
    # Negative assertions — guard against silent regressions:
    all_vias = [entry["via"] for entry in scout]
    assert "claude-cli" not in all_vias, "Scout must NEVER be routed via claude-cli (Anthropic blocks it)"
    assert not any("gemini" in entry.get("via", "").lower() for entry in scout), \
        "Scout must NEVER be routed via gemini (operator preference)"
