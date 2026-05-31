# AGENTS.md — Guidance for LLM agents using Short-Term Trader

This project exposes **read-only** tools for AI agents (via REST and MCP).
**No order execution. No order routing.** All "trade ideas" are suggestions only.

## Available interfaces

### REST API (host port 8503)
| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness check |
| `GET /market/status` | NYSE clock + next open |
| `GET /universe/{liquid\|sp500\|watchlist\|all}` | Ticker lists |
| `GET /scan/latest?universe=liquid` | Last aggregated scan |
| `POST /scan/run` | Trigger a fresh scan (body: mode, universe, watchlist) |
| `GET /ideas?mode=intraday&tier=A` | Ranked trade ideas |
| `GET /lookup/{ticker}?interval=5m` | Bars + indicators + quote |
| `GET /news/{ticker}?days=1` | Aggregated news (9 sources, VADER-scored) |

If `STT_API_KEY` is set, pass it as `X-API-Key` header on protected routes.

### MCP server (stdio)
Tools: `market_status`, `scan_latest`, `scan_run`, `list_ideas`, `lookup_ticker`, `get_news`.
Resource: `audit://scans/recent`.

Claude Desktop config:
```json
{
  "mcpServers": {
    "short-term-trader": {
      "command": "python",
      "args": ["-m", "mcp_server.server"],
      "cwd": "/absolute/path/to/short-term-trader"
    }
  }
}
```

## Agent workflow patterns

1. **Daily intraday brief** — call `market_status` → `scan_run({mode:"intraday"})` → format top 5 ideas.
2. **Catalyst sweep** — `get_news` for each watchlist ticker, summarize sentiment shifts.
3. **Setup confirmation** — `lookup_ticker` returns indicators; cross-check user thesis vs RSI/MACD/VWAP.

## Risk disclosures the agent must surface

- US pattern-day-trader rule: accounts < $25k → max 3 day-trades per 5 trading days.
- Position sizing assumes `risk_pct` of `account_size` per trade with a stop at `1.5 × ATR`. Slippage and gaps may exceed planned risk.
- Default universe is **liquid** (~300 names); `all` (~6000) is slower and may include illiquid tickers.
- Trade ideas are **not** financial advice. The agent must always state this when presenting them to a user.

## Behavioral guidelines

- Never claim an order was placed. There is no broker integration.
- Always include the `ts` from scan results so the user sees data freshness.
- Prefer `scan_latest` over `scan_run` when freshness < 60 seconds is acceptable (cheaper).
- When asked for a watchlist scan, pass `universe: "watchlist"` and the tickers in `watchlist`.
