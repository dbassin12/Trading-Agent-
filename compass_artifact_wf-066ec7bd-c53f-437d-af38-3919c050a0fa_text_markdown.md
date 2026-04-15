# Building an autonomous AI trading bot with Claude and Alpaca

**You can build a fully autonomous AI trading bot connecting Claude to Alpaca Markets today using real, production-tested open-source tools.** The most direct path is Alpaca's official MCP server (43 trading tools) combined with a multi-agent architecture pattern where Claude orchestrates specialized sub-agents for research, risk management, and execution. Several developers have already done this — most notably Jake Nesler's Claude_Prophet project, which gave Claude minimal instructions ("trade autonomously till 4:01 PM") and beat the S&P 500 on paper trading. However, a **$100 live account** faces serious constraints: Pattern Day Trading rules limit you to 3 day trades per 5 business days, the wheel strategy requires $2,000+ minimum, and wash sale rules can create tax nightmares. Start with paper trading, use swing trading or crypto strategies to dodge PDT, and treat the first $100 as tuition.

---

## The Alpaca API is purpose-built for exactly this

Alpaca Markets is an **API-first broker** explicitly designed for algorithmic trading. Unlike traditional brokerages that bolt APIs onto retail platforms, Alpaca's entire business model targets developers building automated systems. Setup takes minutes: sign up at app.alpaca.markets, generate API keys from the dashboard, and you're paper trading immediately — no identity verification needed for paper accounts.

The architecture is clean. Paper trading lives at `paper-api.alpaca.markets` while live trades go through `api.alpaca.markets`. The API spec is **identical** between environments, meaning graduating to real money requires changing exactly one URL and one set of credentials. The official Python SDK is `alpaca-py` (install via `pip install alpaca-py`), which provides typed clients for trading, market data, and options with Pydantic validation. The deprecated `alpaca-trade-api` library still appears in many tutorials but lacks options support — avoid it for new projects.

Rate limits are a non-issue for a 30-minute trading bot. Alpaca allows **200 requests per minute** on the trading API, while a typical 30-minute cycle needs only 5-8 requests (account check, market data, order submission, position verification). The free market data tier provides real-time IEX data covering roughly 2% of market volume — sufficient for most bot strategies. Full SIP data from all exchanges costs $99/month but comes free with a $30,000+ deposit.

Key capabilities available through the API include stocks, ETFs, options (single and multi-leg), and 20+ cryptocurrencies. Alpaca supports market, limit, stop, stop-limit, and trailing stop orders, plus advanced bracket orders that bundle entry with take-profit and stop-loss legs in a single submission. **Fractional shares** starting at $1 make the platform viable even for a $100 account.

---

## Real projects connecting Claude to Alpaca already exist

The landscape of LLM-powered trading bots has matured rapidly. Here are the most significant projects, ranked by relevance to autonomous Claude-based trading:

**Alpaca's official MCP server** (`alpacahq/alpaca-mcp-server`, 616+ stars) is the cleanest integration path. It exposes **43 trading tools** — order execution, market data, options chains, portfolio management, watchlists, real-time quotes — directly to Claude Desktop, Claude Code, Cursor, or any MCP-compatible client. Configuration is a single JSON block pointing to your API keys. Alpaca themselves published tutorials on building MCP-based trading workflows, including a guide combining Claude with Google Sheets for trade journaling.

**Claude_Prophet** (`JakeNesler/Claude_Prophet`, 211 stars) is the project that matches the YouTube "wealth adviser" pattern the user described. Jake Nesler gave Claude Code $100K in paper trading capital and minimal instructions. The system created a **CEO agent** that autonomously spawned sub-agents: a Consultant (risk-averse analysis), an Engineer (infrastructure improvements), and a Strategy agent (trading logic). Over 33 days of paper trading, it achieved **+7.6% returns** versus the S&P 500's +4.52%, peaking at +20.4% before a drawdown. The tech stack combines a Go backend for order execution with a JavaScript MCP server exposing 40+ tools to Claude Code. The successor project, Open Prophet, continues active development.

**TradingAgents** (`TauricResearch/TradingAgents`) is the academic gold standard — a peer-reviewed multi-agent framework presented at the AAAI 2025 workshop. It mirrors a real trading firm with seven specialized agent roles: Fundamental Analyst, Sentiment Analyst, News Analyst, Technical Analyst, Bull/Bear Researchers who literally debate each other, a Trader, a Risk Manager, and a Fund Manager. Built on LangGraph, it supports Claude, GPT, Gemini, and local models via Ollama. In backtesting, it achieved **26.62% cumulative returns** on AAPL versus -5.23% for buy-and-hold.

**AlpacaTradingAgent** (`huygiatrng/AlpacaTradingAgent`) forks TradingAgents specifically for Alpaca, adding live/paper trading execution, crypto support, and a Gradio web dashboard at localhost:7860. This is arguably the most turnkey multi-agent + Alpaca solution available. Other notable repos include `llm_trader` (TypeScript, runs every 30 minutes with multi-model support), `ai-options-trading-bot` (uses GitHub Actions as a free scheduler), and `gr8monk3ys/trading-bot` (Python async architecture with 98.67% test coverage on its circuit breaker).

---

## OpenClaw and Hermes Agent: two viable orchestration layers

### OpenClaw

OpenClaw (formerly Clawdbot) is a **self-hosted personal AI agent framework** created by Peter Steinberger that exploded to **287,000+ GitHub stars** within months of its November 2025 launch. It's important to understand what it is and isn't: OpenClaw is not a multi-agent orchestration framework like CrewAI or LangGraph. It's an entire "AI assistant operating system" — a ready-to-run agent platform with a five-component architecture comprising Gateway (WebSocket server), Brain (ReAct reasoning loop), Memory (local Markdown files), Skills (plug-in capabilities), and Heartbeat (scheduled autonomous actions).

The Heartbeat feature is directly relevant to trading. It wakes the agent every **30 minutes by default**, reads a checklist from a HEARTBEAT.md file, and takes autonomous action. You define the agent's identity via a SOUL.md file — essentially the system prompt. For trading, you'd write instructions like "you are a portfolio manager monitoring positions and executing the wheel strategy" and install trading skills from ClawHub, OpenClaw's marketplace of 13,729+ community skills.

OpenClaw's trading ecosystem already includes **BankrBot** (token trading, leverage, Polymarket integration), an Alpaca skill for US equities, and **Qlib integration** for institutional-grade backtesting. Multi-agent orchestration is possible through ecosystem extensions: **ClawTeam** coordinates agent swarms, **SwarmClaw** runs autonomous fleets across multiple gateways, and **Claworc** provides a single dashboard for managing isolated OpenClaw instances — perfect for running multiple simultaneous trading experiments with different strategies.

A critical security warning: in February 2026, researchers discovered **1,184+ malicious skills** on ClawHub (the "ClawHavoc" attack), with 20% of all skills compromised at peak. Always audit skill source code before installation, especially anything touching financial APIs or wallet credentials.

### Hermes Agent (the stronger candidate for this project)

Hermes Agent is a **self-improving AI agent framework** built by Nous Research (the lab behind the Hermes, Nomos, and Psyche model families). Launched in February 2026, it reached **23,000+ GitHub stars** and 242 contributors within weeks. MIT-licensed, no telemetry, no cloud lock-in. Where OpenClaw treats the agent as a system to be orchestrated, Hermes pushes capability into the agent itself through a **closed learning loop**: when the agent solves a task, it writes a reusable Markdown skill file, stores the outcome in persistent memory, and adjusts its approach next time -- all without manual configuration. Memory uses SQLite full-text search with LLM summarization for cross-session recall.

**Why Hermes is the stronger fit for an autonomous trading bot:**

- **Self-improving skills.** The agent autonomously creates procedural skills from experience, improves them during use, and reuses them across sessions. A trading agent that learns from its own wins and losses without re-prompting is exactly the "let it figure things out" approach Nate used in the video.
- **Native cron scheduling.** Built-in natural language cron for reports, briefings, and recurring tasks running unattended through the gateway. No external scheduler needed.
- **Isolated subagents.** Hermes supports subagents with their own conversations, terminals, and Python RPC scripts at zero context cost. This enables the "spin up a team of wealth advisers" pattern directly: a research subagent, a risk management subagent, and a trading execution subagent, each with independent context windows.
- **Multi-platform gateway.** Telegram, Discord, Slack, WhatsApp, Signal, Email, CLI -- all from a single gateway process. Start a conversation on Telegram from your phone, pick it up in the terminal. This covers the monitoring stack from the video (Telegram updates, Discord tracking) without bolting anything on.
- **MCP support.** Hermes connects to any MCP server, meaning Alpaca's official MCP server (43 trading tools) plugs in directly.
- **Six deployment backends.** Local, Docker, SSH, Daytona, Singularity, Modal. Daytona and Modal offer serverless persistence where the environment hibernates when idle and wakes on demand, costing nearly nothing between trading sessions. A $5/month VPS is sufficient.
- **Built-in OpenClaw migration.** Hermes automatically detects `~/.openclaw` during setup and offers to import settings, memories, skills, and API keys. The command `hermes claw migrate` handles it interactively, with a `--dry-run` flag to preview what moves. This means you can run both side by side and migrate when ready rather than choosing upfront.

**Hermes architecture for the trading bot:**

```
┌──────────────────────────────────┐
│  SOUL.md                         │
│  "You are a portfolio manager..." │
│  Risk rules, strategy identity

---

## How to architect sub-agents that research, analyze, and trade

The sub-agent pattern for trading follows Anthropic's own "orchestrator-workers" model from their Building Effective Agents guide. A central Claude orchestrator receives high-level instructions, breaks them into tasks, delegates to specialized sub-agents, and synthesizes results into trade decisions. Here's the practical architecture:

```
┌─────────────────────────┐
│   Orchestrator (Claude)  │  ← "You are a wealth adviser"
└───────────┬─────────────┘
      ┌─────┼─────┬──────────┐
      ▼     ▼     ▼          ▼
  Research  Technical  Risk      Portfolio
  Analyst   Analyst    Manager   Manager
  (sub)     (sub)      (sub)     (sub)
      │     │          │         │
      └─────┴──────────┴─────────┘
                  ↓
         Trade Decision → Alpaca API
```

Claude Code natively supports this through the **Task tool**, which spawns sub-agents in isolated context windows. Each sub-agent gets a focused system prompt, specific tools (market data APIs, calculators, news feeds), and returns structured reports. The parent orchestrator never shares its full conversation history with children — this "context firewall" prevents token bloat and keeps each agent focused. Claude Code v2.1.32+ also offers experimental **Agent Teams** where teammates work independently with direct peer-to-peer messaging.

For framework selection, the three leading options each suit different needs. **CrewAI** is best for rapid prototyping — you define agents with roles, goals, and backstories, then let them collaborate as a "crew." **LangGraph** offers the most control through stateful directed graphs with explicit node transitions, conditional routing, and persistent checkpointing — the TradingAgents project uses it. **AutoGen** (Microsoft) treats tasks as multi-turn conversations between agents, ideal for the bull/bear debate pattern where opposing viewpoints produce balanced analysis.

The TradingAgents architecture specifically implements a **five-layer pipeline**: four concurrent analyst agents (fundamental, sentiment, news, technical) feed reports to bull and bear researchers who debate via natural language, whose synthesized view goes to a trader agent, through a risk management team that conducts N rounds of discussion, to a fund manager who makes the final call. Each prediction cycle involves **11 LLM calls and 20+ tool calls** — substantial but manageable at a 30-minute interval.

---

## Scheduling, monitoring, and the practical plumbing

Running a trading bot every 30 minutes during market hours (9:30 AM – 4:00 PM ET) requires careful scheduling. Standard cron can't express a 9:30 start cleanly, so you need two entries: `30 9 * * 1-5` for the 9:30 run, plus `0,30 10-15 * * 1-5` for every half hour from 10:00 to 3:30. The more elegant Python solution is **APScheduler**, which handles timezone-aware cron triggers natively and supports job persistence via SQLAlchemy or Redis.

Market holidays require the `pandas_market_calendars` library, which covers 50+ exchanges globally including early closes and special sessions. Alternatively, Alpaca's own clock API (`trade_client.get_clock()`) returns whether the market is currently open — a one-line check at the start of each cycle. For deployment, a **$4-6/month DigitalOcean droplet** or AWS EC2 t3.micro provides always-on hosting. A clever alternative: `ai-options-trading-bot` runs entirely on **GitHub Actions** as a free serverless cron, triggering workflows during market hours at zero cost.

Monitoring via Telegram requires just a bot token from @BotFather and a chat ID — sending alerts is a single `requests.post()` call to the Telegram API with no library needed. Discord webhooks are equally trivial: create a webhook in server settings, POST JSON with rich embeds including trade details, P&L, and timestamps. Best practice is separate channels for trade executions versus errors/warnings. A daily summary at 4:30 PM ET should include total portfolio value, day and cumulative P&L, open positions, and upcoming option expirations.

---

## The wheel strategy and copy-trading politicians both have catches

The wheel strategy — selling cash-secured puts, getting assigned, selling covered calls, repeating — is well-suited for automation. Alpaca provides an **official implementation** at `alpacahq/options-wheel` with a companion Jupyter notebook. The code handles stock filtering by buying power, ATR-based volatility assessment, option chain scanning for appropriate strikes at 0.20-0.30 delta with 30-45 DTE, and automated order placement. Expected returns run **12-30% annually** in favorable conditions.

The catch: **you cannot run the wheel strategy with $100.** Options trade in 100-share contracts. Even the cheapest wheel-eligible stocks like Ford (~$12/share) require $1,200 in cash to secure one put. Realistic minimum capital is $5,000-$10,000. With $100, you're limited to stock/ETF swing trading or crypto, where fractional shares make small positions viable.

Copy-trading politicians using Capitol Trades data faces a different constraint: Capitol Trades has **no public API**. The best programmatic sources are Quiver Quantitative (Python SDK via `pip install quiverquant`, $25/month for real-time data) and Lambda Finance (REST API, free tier available). Financial Modeling Prep also exposes `/api/v4/senate-trading` endpoints. The fundamental challenge is the **15-45 day disclosure delay** — by the time trades are public, the informational edge may have evaporated. Research suggests filtering for large trades (>$50K) by specific politicians with strong track records partially mitigates this lag.

---

## Risk management must be code-enforced, not prompt-enforced

The most important lesson from real AI trading experiments: **prompting an LLM to be careful is not risk management.** In the 2026 Alpha Arena competition, six frontier AI models (including Claude 4.5 Sonnet) each received $10,000 to trade crypto autonomously. GPT-5 lost **62.66%**, and Claude, Grok, and Gemini all lost over 60%. The winner (Qwen 3 Max, +22.87%) succeeded because it was the **most constrained**, not the smartest — it sized positions small and cut losses fast.

For a $100 account, implement a three-layer safety architecture:

- **Layer 1 — Budget/rate limits** checked before every API call: maximum $1-2 risk per trade (1-2% of capital), maximum single position of $10 (10%), spending cap per day
- **Layer 2 — Behavioral guardrails** validating every trade against rules: daily drawdown circuit breaker at 3% ($3), weekly at 7% ($7), total max drawdown kill switch at 10-15% ($10-15), consecutive loss counter stopping after 3-5 losses
- **Layer 3 — External watchdog process** running outside the agent (because you can't trust a broken agent to report it's broken): monitors heartbeats, alerts via Telegram/Discord on anomalies, stores kill switch state in Redis or a feature flag service the agent cannot modify

Common failure modes include AI hallucination/misinterpretation of market data, API connectivity failures during volatile markets, overnight gaps blowing through stop-losses, overfitting to historical patterns, and runaway retry loops (one developer's agent spent $400 on API calls retrying at 3 AM). Paper trade for a minimum of **2-4 weeks and 20-100 trades** before going live, tracking win rate, profit factor, Sharpe ratio, and maximum drawdown.

---

## Legal and tax realities for a $100 automated account

Using an AI trading bot for personal trading is **100% legal** in the United States. Alpaca is SEC-registered, FINRA-member, and SIPC-insured, and explicitly markets to algorithmic traders. No registration is required for trading your own money. You only need CTA or RIA registration if managing others' funds or selling signals.

The **Pattern Day Trading rule** is the dominant constraint for a $100 account. All Alpaca accounts open as limited-purpose margin accounts where PDT applies: 4+ day trades in 5 business days triggers a $25,000 equity requirement. Your bot is limited to **3 day trades per rolling 5-day window** on stocks and options. Three viable workarounds exist: swing trading (hold overnight, so it's not a "day trade"), crypto trading (entirely exempt from PDT), or requesting a pure cash account (PDT doesn't apply, but T+2 settlement means capital is locked for 2 days after each stock trade).

Tax implications deserve serious attention. Every trade generates a taxable event. A high-frequency bot will produce almost exclusively **short-term capital gains** taxed as ordinary income (up to 37%). The **wash sale rule** is particularly dangerous for bots: if you sell a security at a loss and repurchase it within 30 days (which bots constantly do), the loss is disallowed. This can create situations where you owe taxes exceeding your actual profits. The solution is a **Section 475(f) Mark-to-Market election**, which eliminates wash sale concerns entirely and removes the $3,000 annual loss deduction cap — but it must be filed by the tax return due date of the year before you start trading. Consult a tax professional before your first live trade.

---

## A practical implementation roadmap

For someone using Claude Code daily who wants to build this incrementally, here's the recommended sequence:

**Phase 1 — Paper trading foundation (Week 1-2).** Install `alpaca-py` and the Alpaca MCP server. Use Claude Code to build a simple script that checks the market clock, fetches quotes for 3-5 stocks, and places a paper trade. Set up Telegram or Discord alerts. Get comfortable with the Alpaca API's order lifecycle (submitted → accepted → filled/cancelled).

**Phase 2 — Single-agent autonomous trading (Week 3-4).** Build a Python script that runs on a 30-minute cron schedule (APScheduler or system cron). Give Claude a system prompt defining a simple strategy (e.g., momentum-based swing trading using RSI and moving averages). Implement all risk management in code: position sizing, stop losses, drawdown limits, kill switch. Track metrics in SQLite.

**Phase 3 — Multi-agent architecture (Week 5-8).** Add sub-agents using Claude Code's Task tool or CrewAI. Start with three agents: a Research Analyst (scans news and fundamentals), a Technical Analyst (calculates indicators), and a Risk Manager (validates proposed trades against rules). The orchestrator synthesizes their reports and makes final decisions. Consider forking AlpacaTradingAgent for a head start.

**Phase 4 — Multiple experiments (Week 9+).** Use OpenClaw or Docker containers to run parallel strategies with isolated paper accounts (Alpaca allows up to 3 simultaneous paper accounts). Compare a momentum strategy, a mean-reversion strategy, and a politician-copy strategy side by side. Add the wheel strategy once you've accumulated $2,000+ in capital.

**Phase 5 — Live with $100.** Switch to live only after paper trading produces consistent positive results over 20+ trades. Use swing trading to avoid PDT. Start with $20-30 positions, not the full $100. Monitor obsessively for the first two weeks. File your Section 475(f) election before it's too late.

## Conclusion

The tooling for AI-powered autonomous trading has reached a practical inflection point. Alpaca's MCP server, combined with Claude's sub-agent capabilities and frameworks like TradingAgents, makes it possible to build a sophisticated multi-agent trading system in Python without deep financial engineering expertise. The critical insight from every successful project — Claude_Prophet, TradingAgents, Alpha Arena — is the same: **constrain the AI aggressively in code, not in prompts.** The winning strategy isn't the smartest model; it's the most disciplined system. Build your guardrails first, your trading logic second, and your AI agents last. With $100, treat it as an education budget: the real value isn't in the returns, it's in learning how autonomous AI systems behave when real money is on the line.