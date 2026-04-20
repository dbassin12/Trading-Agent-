# CLAUDE.md — Trading Agent

## Project Overview

AI-powered autonomous trading agent built with Claude. Uses Alpaca API for live stock trading, runs on cron schedules during market hours, and reports via Discord/Telegram.

## Stack

- **Language**: Python
- **Brokerage**: Alpaca Markets API (paper + live trading)
- **AI**: Claude (Anthropic SDK) for research, analysis, and trade decisions
- **Notifications**: Discord webhook + Telegram bot
- **Scheduling**: Cron jobs (every 30 min during market hours)

## Architecture

Multi-agent system inspired by the OpenClaw pattern:
- **Researcher agents**: Scan news, earnings, signals
- **Analyst agent**: Score opportunities, manage risk
- **Executor agent**: Place/manage trades via Alpaca
- **Reporter agent**: Send portfolio updates to Discord/Telegram

## Key Rules

- **All numeric thresholds** (position size caps, cash-reserve floors, drawdown kill-switches, confidence thresholds, trailing-stop widths, etc.) live in `src/trading_agent/policy_constants.py` and are auto-rendered into [GUARDRAILS.md](GUARDRAILS.md). Do not duplicate numbers into markdown — CI enforces sync via `tests/test_guardrails_consistency.py`.
- Paper trade first — never go live without explicit confirmation.
- Every BUY must carry a machine-enforced thesis, invalidation trigger, and expected holding period in days (consensus module rejects buys missing these fields).
- Every filled position gets an Alpaca-native trailing-stop attached automatically; trail width comes from `policy_constants.TRAILING_STOP_PCT_*`.
- All trades are logged with reasoning to `data/decisions/`.

## Port Rules

No web server required for core trading. If a dashboard is added, do NOT use port 3000.

## Development

```bash
cd ~/projects/Trading-Agent-
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## File Structure (planned)

```
Trading-Agent-/
  agents/           — Agent definitions (researcher, analyst, executor, reporter)
  config/           — Trading config, API keys template, strategy params
  data/             — Trade logs, portfolio snapshots
  scripts/          — Cron scripts, setup helpers
  utils/            — Alpaca client, notification helpers
  main.py           — Entry point
  requirements.txt  — Dependencies
```
