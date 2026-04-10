# Trading Agent

Autonomous AI trading bot connecting Claude to Alpaca Markets. Paper trading first, live later.

## Setup

```bash
# 1. Run setup script
bash scripts/setup.sh

# 2. Copy and fill in your API keys
cp .env.example .env
# Edit .env with your Alpaca paper trading keys from https://app.alpaca.markets

# 3. Activate and run
source .venv/bin/activate
python -m trading_agent.main
```

## Architecture

```
src/trading_agent/
  config.py        — Environment config loader
  alpaca_client.py — Thin wrapper around alpaca-py
  risk.py          — Code-enforced risk guardrails (position limits, drawdown kill switches, PDT)
  strategy.py      — Trading strategy (Phase 1: stub)
  db.py            — SQLite trade/snapshot logging
  notifier.py      — Discord + Telegram alerts
  main.py          — 30-min trading cycle orchestrator
```

## Risk Management (code-enforced, not prompt-enforced)

- Max position size: 10% of portfolio
- Daily drawdown kill switch: 3%
- Weekly drawdown kill switch: 7%
- Total drawdown absolute kill: 15%
- PDT protection: max 3 day trades per 5 business days
- Consecutive loss pause: 3 losses

## Tests

```bash
source .venv/bin/activate
pytest tests/ -v
```

## Cron (market hours, ET)

```
30 9 * * 1-5      scripts/run_cycle.sh
0,30 10-15 * * 1-5  scripts/run_cycle.sh
```
