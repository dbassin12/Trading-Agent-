# Trading Agent - Phase 1: Paper Trading Foundation



## Context



Building an autonomous AI trading bot connecting Claude to Alpaca Markets, based on the research document (`compass_artifact_wf-*.md`). The repo is empty (just a README). Phase 1 focuses on proving the plumbing: API connection, order lifecycle, risk guardrails, logging, and notifications — all on paper trading. AI-driven strategy comes in Phase 2.



The user already has notification infrastructure (Discord + Telegram via `~/.openclaw/workspace/scripts/notify.sh`), a Mission Control dashboard, and 29+ cron jobs running. We'll reuse that where possible.



---



## Project Structure



```

Trading-Agent-/

  .env.example          # Template with comments pointing to credential sources

  .env                  # Actual keys (gitignored)

  .gitignore

  pyproject.toml        # Project metadata + dev deps (pytest, ruff)

  requirements.txt      # Pinned production deps (3 total)

  README.md             # Update with setup/run instructions



  src/trading_agent/

    __init__.py

    config.py           # Loads .env, validates keys, exports typed config

    alpaca_client.py    # Thin wrapper around alpaca-py

    risk.py             # Hard-coded risk limits (Layers 1 + 2)

    strategy.py         # Simple stub strategy (Phase 1: trivial logic)

    db.py               # SQLite trade log + metrics

    notifier.py         # Discord + Telegram notifications

    main.py             # Entry point: clock check -> analyze -> decide -> execute -> notify



  scripts/

    run_cycle.sh        # Cron wrapper: activate venv, run main.py, handle errors

    setup.sh            # Create venv, install deps, validate .env



  tests/

    test_risk.py        # Risk limits edge cases (most critical tests)

    test_config.py      # Config validation tests

    conftest.py



  data/                 # gitignored, created at runtime

    trades.db

    logs/

```



## Dependencies (requirements.txt)



```

alpaca-py>=0.35.0

python-dotenv>=1.0.0

requests>=2.31.0

```



Dev deps in pyproject.toml only: `pytest>=8.0`, `ruff>=0.8.0`



---



## Implementation Steps



### Step 1: Project Scaffolding

- Create directory structure, `.gitignore`, `pyproject.toml`, `requirements.txt`

- Create `.env.example` with all required vars and where to find each value

- Set up Python venv, install deps

- Update README with setup/run instructions



### Step 2: config.py

- Load `.env` via `python-dotenv`

- Export frozen dataclass with typed fields

- Crash on missing required keys with clear error messages

- Fields: `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`, `ALPACA_BASE_URL` (default paper), `DISCORD_WEBHOOK_URL`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `MAX_POSITION_PCT` (0.10), `MAX_DAILY_LOSS_PCT` (0.03), `DB_PATH`



### Step 3: alpaca_client.py

- Thin wrapper around `alpaca-py` (`alpaca.trading.client.TradingClient`, `alpaca.data.historical.StockHistoricalDataClient`)

- Functions: `get_account()`, `is_market_open()`, `get_positions()`, `get_quote(symbol)`, `submit_order(...)`, `get_recent_orders(limit)`

- Handle common errors (market closed, insufficient funds, rate limiting)

- Use `paper=True` parameter on TradingClient



### Step 4: risk.py (MOST CRITICAL MODULE)

- **Layer 1 — Pre-trade validation:**

  - `validate_position_size(order_value, equity)` — reject if > 10% of portfolio

  - `validate_cash_reserve(order_value, cash, equity)` — keep 10% cash reserve

  - `validate_day_trade_count(count)` — block at >= 3 (PDT rule)

- **Layer 2 — Behavioral guardrails:**

  - `check_daily_drawdown(today_pnl, equity)` — kill switch at 3% daily loss

  - `check_weekly_drawdown(week_pnl, equity)` — kill switch at 7% weekly loss

  - `check_consecutive_losses(count)` — pause after 3 consecutive losses

  - `check_total_drawdown(current_equity, starting_equity)` — absolute kill at 15%

- All functions return `RiskDecision(allowed: bool, reason: str)`

- Full pytest coverage for every edge case



### Step 5: db.py

- SQLite via `sqlite3` stdlib (no ORM)

- Tables: `trades`, `portfolio_snapshots`, `risk_events`

- `CREATE TABLE IF NOT EXISTS` on first run

- File at `data/trades.db` (gitignored)



### Step 6: notifier.py

- `send_discord(message)` — POST to webhook URL

- `send_telegram(message)` — POST to Telegram bot API

- `notify(message)` — sends to both

- `format_trade_alert(trade)` — clean formatted message

- `format_daily_summary(snapshot)` — end-of-day report

- Reference existing pattern: `~/.openclaw/workspace/scripts/notify.sh`



### Step 7: strategy.py (stub)

- Phase 1: trivial logic — buy $5 of SPY if no position exists

- Watchlist: SPY, AAPL, MSFT, GOOGL, AMZN

- Returns a `TradeSignal(symbol, side, qty, reason)` or None



### Step 8: main.py

- `run_cycle()` function:

  1. Load config, init clients

  2. Check `is_market_open()` — exit if closed

  3. Take portfolio snapshot

  4. Run post-cycle risk checks — exit if kill switch triggered

  5. Run strategy to get trade signal

  6. If signal: run pre-trade risk checks, submit order if approved

  7. Log everything to SQLite

  8. Send notification



### Step 9: scripts/run_cycle.sh + setup.sh

- `run_cycle.sh`: activate venv, run `python -m trading_agent.main`, log output, notify on failure

- `setup.sh`: create venv, install deps, validate .env exists



### Step 10: Cron Setup

- Two entries for market hours (ET):

  - `30 9 * * 1-5` — 9:30 AM

  - `0,30 10-15 * * 1-5` — every 30 min, 10:00 AM - 3:30 PM

- Add via system crontab or OpenClaw `cron/jobs.json`



---



## What's Deferred



| Feature | Deferred to |

|---|---|

| Claude/Anthropic SDK for AI decisions | Phase 2 |

| APScheduler | Phase 2 (cron is fine) |

| Technical indicators (RSI, MA, etc.) | Phase 2 |

| Sub-agent architecture | Phase 3 |

| CrewAI/LangGraph | Phase 3 |

| Alpaca MCP server | Phase 3 |

| Web dashboard | Never (use Mission Control) |

| Live trading | Phase 5 |



---



## Verification



1. **Config**: Run `python -c "from trading_agent.config import config; print(config)"` — should print all loaded values

2. **Alpaca connection**: Run `python -c "from trading_agent.alpaca_client import *; print(get_account())"` — should show paper account

3. **Risk tests**: `pytest tests/test_risk.py -v` — all pass

4. **Manual cycle**: Run `python -m trading_agent.main` during market hours — should place a paper trade, log to SQLite, send Discord + Telegram notification

5. **Cron test**: Let one cron cycle fire, check `data/logs/` for output and verify notification arrived

6. **Alpaca dashboard**: Check app.alpaca.markets to confirm paper trade appears

