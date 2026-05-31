# ⚡ Short-Term Trader

🚀 **Live app:** https://short-term-stock.streamlit.app/
📦 **Repo:** https://github.com/gmalik9/short-term-stock-recommender

> ⚠️ **HIGH-RISK / EDUCATIONAL USE ONLY.** Day trading and short-term swing trading carry substantial risk of loss. Data here is delayed (~15 min via yfinance) — **not suitable for live trading**. Paper-trade first. Consult a licensed advisor before risking real money. The PDT rule restricts US cash accounts under $25k to 3 day-trades per 5 trading days.

A Streamlit dashboard + REST API + MCP server for **short-term equity trading signals** (intraday day-trading and 1–10 day swing).

> 📈 Looking for long-term value/growth picks instead? See the companion project:
> **Long-Term Stock Recommender** — repo: https://github.com/gmalik9/long-term-stock-recommender · live: https://long-term-stock.streamlit.app/

## What it does
- **11 scanners**: unusual volume, gappers, pre-market movers, RSI/MACD/Bollinger, ATR leaders, VWAP reclaim, news-sentiment spikes, earnings catalysts, options OI changes
- **Trade-idea cards** with ATR-based stops, 2R minimum targets, and 1%-risk position sizing
- **Two-cadence scanning**: Liquid universe (~300) every 60s; All US-listed (~6000) every 5 min via pre-filter
- **Agent-accessible**: read-only REST (FastAPI on `:8503`) + MCP server for Claude Desktop / VS Code agents
- **Read-only** in v1: no order execution. Signals → manual confirmation → your broker.

## Quick start (local)
```bash
./run.sh start         # builds + starts both Streamlit (:8502) and FastAPI (:8503)
./run.sh test          # run pytest
./run.sh refresh       # full rebuild after code changes
./run.sh mcp-stdio     # start MCP server for agent integration
```

Open the dashboard: <http://localhost:8502>
API docs: <http://localhost:8503/docs>

## Stack
- Python 3.11, Streamlit, FastAPI, MCP SDK
- Data: yfinance (bars), Finnhub free (news/earnings), Tradier sandbox (options), Alpha Vantage / Marketaux / NewsAPI (news), Alpaca-ready
- Indicators: pure pandas/numpy
- Storage: SQLite (scan audit log)
- Docker compose

## Project layout
```
short-term-trader/
├── app.py                  # Streamlit UI (port 8502)
├── api/main.py             # FastAPI REST (port 8503)
├── mcp_server/server.py    # MCP server (stdio)
├── src/
│   ├── data_fetcher.py     # yfinance / Finnhub / Tradier
│   ├── universe.py         # Liquid / S&P 500 / All US-listed
│   ├── signals.py          # Indicators + 11 scanners
│   ├── scan_orchestrator.py# Two-cadence scheduler + SQLite
│   ├── trade_ideas.py      # ATR-stop idea builder
│   ├── market_clock.py     # NYSE hours
│   ├── news_sources.py     # 9-source news aggregator (reused)
│   └── sentiment.py        # VADER (reused)
├── data/state.db           # SQLite (gitignored)
├── tests/                  # pytest suite
├── plan.md / design.md / tasks.md
└── README.md
```

## Configuration
Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and add keys:
- `FINNHUB_API_KEY` — required (news, earnings)
- `TRADIER_TOKEN` — optional (options chains; walkthrough below)
- `ALPHAVANTAGE_API_KEY`, `MARKETAUX_API_KEY`, `NEWSAPI_KEY` — optional (more news sources)
- `STT_API_KEY` — optional (require this header on REST endpoints)

### Tradier sandbox walkthrough (~5 min, free)
1. Go to <https://developer.tradier.com/> → **Get started**
2. Sign up for a free developer account
3. Once logged in: **Create a Sandbox app** (no real money, no funding required)
4. Copy the **Access Token** shown
5. Paste into `.streamlit/secrets.toml`:
   ```toml
   TRADIER_TOKEN = "YOUR_TOKEN_HERE"
   ```
6. Restart: `./run.sh restart`. Options tab will show enhanced chain data.

### Alpaca paper (optional, for future real-time + execution)
1. Go to <https://alpaca.markets/> → **Get started** (paper trading)
2. Generate API key + secret in the paper dashboard
3. Add to secrets:
   ```toml
   ALPACA_KEY = "PK..."
   ALPACA_SECRET = "..."
   ALPACA_BASE_URL = "https://paper-api.alpaca.markets"
   ```
4. (Future) Will unlock real-time IEX bars in Phase 11.

## Agent integration

### REST API
```bash
curl http://localhost:8503/ideas?tier=A&mode=intraday
curl http://localhost:8503/lookup/AAPL
curl http://localhost:8503/market/status
```
Interactive docs: <http://localhost:8503/docs>

### MCP server (Claude Desktop)
Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "short-term-trader": {
      "command": "docker",
      "args": ["exec", "-i", "short-term-trader", "python", "-m", "mcp_server.server"]
    }
  }
}
```
Restart Claude Desktop, then ask: *"Use short-term-trader to show me today's A-tier trade ideas."*

See [AGENTS.md](AGENTS.md) for full agent integration guide.

## Risk disclaimers
- **Not investment advice.** This software is for educational and research purposes.
- **Data is delayed** (~15 min via yfinance). Live trading on this data will produce losses.
- **PDT rule**: under-$25k margin accounts limited to 3 day-trades per 5 days.
- **Read-only API**: agents cannot place orders through this system in v1.
- **Past performance** of signal patterns does not predict future returns.

## License
MIT (TBD)
