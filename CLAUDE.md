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

- Never risk more than 20% of portfolio on a single position
- Always maintain a cash reserve (minimum 30% baseline; market-condition adjustments can raise/lower it later)
- Use stop-losses on every position
- Paper trade first — never go live without explicit confirmation
- All trades must be logged with reasoning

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
