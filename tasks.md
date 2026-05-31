# Tasks: Short-Term Trader

Checkbox roadmap. Tick items as built. Phases match `plan.md`.

## Phase 0 — Bootstrap
- [ ] **T0.1** Copy infra files from `stock-recommender/` (Dockerfile, docker-compose.yml, run.sh, .gitignore, .streamlit/secrets.toml.example, src/news_sources.py, src/sentiment.py, tests/test_news_sources.py)
- [ ] **T0.2** Edit `docker-compose.yml`: container name `short-term-trader`, port `8502:8501`
- [ ] **T0.3** Edit `run.sh`: project banner + health URL → `http://localhost:8502/_stcore/health`
- [ ] **T0.4** `git init` + initial commit
- [ ] **T0.5** Write `requirements.txt` (streamlit, yfinance, pandas, numpy, plotly, requests, vaderSentiment, praw, fastapi, uvicorn, mcp, streamlit-autorefresh, streamlit-js-eval, python-dateutil, pytest)
- [ ] **T0.6** Skeleton `README.md` with PDT + risk disclaimer at top

**Acceptance**: `./run.sh start` boots an empty Streamlit page on port 8502.

## Phase 1 — Data Layer
- [ ] **T1.1** `src/market_clock.py` — NYSE hours, Pre/Open/After/Closed status
- [ ] **T1.2** `src/data_fetcher.py::fetch_intraday_bars(ticker, interval, period)`
- [ ] **T1.3** `src/data_fetcher.py::fetch_daily_bars(ticker, period="120d")`
- [ ] **T1.4** `src/data_fetcher.py::fetch_quote_snapshot(tickers)` (parallel)
- [ ] **T1.5** `src/data_fetcher.py::fetch_premarket(ticker)`
- [ ] **T1.6** `src/data_fetcher.py::fetch_earnings_calendar(days=7)` via Finnhub
- [ ] **T1.7** `src/data_fetcher.py::fetch_options_chain(ticker)` via yfinance
- [ ] **T1.8** `src/data_fetcher.py::fetch_options_tradier(ticker, expiration)` with yfinance fallback
- [ ] **T1.9** Cache TTLs differentiated by market status
- [ ] **T1.10** `src/universe.py::get_universe(mode)` — Liquid / S&P 500 / All US-listed / Watchlist
- [ ] **T1.11** All US-listed loader: pull NASDAQ + NYSE listing CSVs, cache 24h

**Acceptance**: `python -c "from src.data_fetcher import *; print(fetch_intraday_bars('AAPL').shape)"` returns non-empty.

## Phase 2 — Signal Engine
- [ ] **T2.1** `src/signals.py::compute_indicators(bars)` — RSI, MACD, BB, ATR, VWAP, SMAs, volume_z_score
- [ ] **T2.2** `scan_unusual_volume`
- [ ] **T2.3** `scan_gappers`
- [ ] **T2.4** `scan_premarket_movers`
- [ ] **T2.5** `scan_rsi_extremes`
- [ ] **T2.6** `scan_macd_cross`
- [ ] **T2.7** `scan_bollinger_squeeze`
- [ ] **T2.8** `scan_atr_leaders`
- [ ] **T2.9** `scan_vwap_reclaim`
- [ ] **T2.10** `scan_news_spike` (reuses VADER)
- [ ] **T2.11** `scan_earnings_today` (Finnhub)
- [ ] **T2.12** `scan_options_oi_change` (yfinance/Tradier)
- [ ] **T2.13** `aggregate_signals` → heat_score + signal_tags

**Acceptance**: `pytest tests/test_signals.py` passes ≥ 20 tests.

## Phase 3 — Scan Orchestrator
- [ ] **T3.1** `src/scan_orchestrator.py::tick()` — runs fast or slow cadence based on last-run timestamps
- [ ] **T3.2** Fast cadence: Liquid universe full scan
- [ ] **T3.3** Slow cadence: All US-listed pre-filter → narrow → full scan
- [ ] **T3.4** SQLite writer (scans + ideas tables), pruning > 24h
- [ ] **T3.5** Background thread launcher (started by Streamlit on first load)

**Acceptance**: After 6 ticks, SQLite contains rows from both cadences.

## Phase 4 — Trade Ideas
- [ ] **T4.1** `src/trade_ideas.py::build_trade_idea(...)` — ATR-stop math, 1%-risk sizing
- [ ] **T4.2** Direction inference from signal mix
- [ ] **T4.3** Tier assignment (A/B/C)
- [ ] **T4.4** Mode-aware ATR selection (5m intraday vs daily swing)
- [ ] **T4.5** `rank_ideas(picks)` — top N by heat × tier weight

**Acceptance**: `pytest tests/test_trade_ideas.py` passes ≥ 10 tests; manual check R:R ≥ 2.

## Phase 5 — Streamlit Dashboard
- [ ] **T5.1** Header: title + market status badge + auto-refresh countdown + manual Refresh button
- [ ] **T5.2** Sidebar: mode toggle, universe selector, account size, risk %, scanner toggles, watchlist textarea, auto-refresh interval
- [ ] **T5.3** PDT disclaimer banner (dismissible via localStorage)
- [ ] **T5.4** Global ticker search at top (pattern from long-term app)
- [ ] **T5.5** Tab: 🔥 Heat Map (sortable, color-coded)
- [ ] **T5.6** Tab: 💡 Trade Ideas (A/B-tier cards with mini chart)
- [ ] **T5.7** Tab: 📊 Scanners (sub-tab per scanner)
- [ ] **T5.8** Tab: 📰 News Pulse (reuse styling from long-term app)
- [ ] **T5.9** Tab: 📅 Catalysts (earnings calendar)
- [ ] **T5.10** Tab: 🧪 Options (chain + OI-change highlights)
- [ ] **T5.11** Tab: 🔍 Lookup (intraday candlestick + VWAP + indicators)
- [ ] **T5.12** Tab: 🤖 API / Agents (docs page)
- [ ] **T5.13** `st_autorefresh` wired, only active during market hours
- [ ] **T5.14** Watchlist persisted to browser localStorage via `streamlit-js-eval`

**Acceptance**: Manual smoke-test all tabs render without errors during market hours and after-hours.

## Phase 6 — REST API
- [ ] **T6.1** `api/main.py` FastAPI scaffolding + uvicorn entry
- [ ] **T6.2** Pydantic v2 response models (ScanRow, TradeIdea, MarketStatus, etc.)
- [ ] **T6.3** `GET /scan/latest`
- [ ] **T6.4** `GET /scan/run`
- [ ] **T6.5** `GET /ideas`
- [ ] **T6.6** `GET /lookup/{ticker}`
- [ ] **T6.7** `GET /news/{ticker}`
- [ ] **T6.8** `GET /market/status`
- [ ] **T6.9** `GET /universe/{mode}`
- [ ] **T6.10** Optional `X-API-Key` auth
- [ ] **T6.11** OpenAPI docs accessible at `/docs`

**Acceptance**: `curl http://localhost:8503/ideas` returns valid JSON.

## Phase 7 — MCP Server
- [ ] **T7.1** `mcp_server/server.py` — stdio MCP server
- [ ] **T7.2** Tool: `scan_latest`
- [ ] **T7.3** Tool: `run_scanner`
- [ ] **T7.4** Tool: `get_trade_ideas`
- [ ] **T7.5** Tool: `lookup_ticker`
- [ ] **T7.6** Tool: `get_news_sentiment`
- [ ] **T7.7** Tool: `market_status`
- [ ] **T7.8** Resource: `audit://scans/recent`
- [ ] **T7.9** Each tool description explicitly states "read-only, no order execution"
- [ ] **T7.10** Setup snippets in `AGENTS.md` for Claude Desktop + VS Code

**Acceptance**: Claude Desktop can list and invoke all 6 tools.

## Phase 8 — Tests
- [ ] **T8.1** `tests/test_signals.py` (indicator math + 11 scanners with synthetic OHLCV)
- [ ] **T8.2** `tests/test_trade_ideas.py` (sizing, R:R, edge cases)
- [ ] **T8.3** `tests/test_orchestrator.py` (two-stage filter, SQLite read/write)
- [ ] **T8.4** `tests/test_api.py` (FastAPI TestClient, all endpoints, auth header)
- [ ] **T8.5** `tests/test_mcp.py` (each tool with stub backend)
- [ ] **T8.6** Reuse `tests/test_news_sources.py`

**Acceptance**: `./run.sh test` → 60+ tests passing.

## Phase 9 — Infra & Deploy
- [ ] **T9.1** `docker-compose.yml` — services `app` (8502) + `api` (8503), shared `data/` volume
- [ ] **T9.2** `run.sh` extend: `api-logs`, `mcp-stdio` commands
- [ ] **T9.3** Create GitHub repo `short-term-trader`
- [ ] **T9.4** Push initial commit
- [ ] **T9.5** Streamlit Cloud deploy (UI only)
- [ ] **T9.6** Smoke-test public URL

**Acceptance**: Public dashboard URL loads heat map.

## Phase 10 — Documentation
- [ ] **T10.1** `README.md` — disclaimer, PDT rule, quickstart, agent integration, Tradier walkthrough
- [ ] **T10.2** `design.md` — finalize after build (update any deltas)
- [ ] **T10.3** `AGENTS.md` — LLM agent guidance + MCP/REST setup
- [ ] **T10.4** `tasks.md` — keep this file ticked through

**Acceptance**: README has working local-run + agent-integration sections.

## Phase 11 — Future (deferred, NOT v1)
- [ ] **T11.1** Alpaca free-tier integration (real-time IEX bars)
- [ ] **T11.2** Backtesting engine (replay historical bars)
- [ ] **T11.3** Order execution via Alpaca paper (after backtest validation)
- [ ] **T11.4** Email / Slack alerts on A-tier signals
- [ ] **T11.5** Server-side watchlist persistence (requires user accounts)

---

**Overall acceptance**: All Phase 0–10 boxes ticked, all tests green, public URL live, agent can `scan_latest()` from Claude Desktop.
