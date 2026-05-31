# Plan: Short-Term Trader — Day-Trade & Swing Dashboard + Agent API

A sibling project to `stock-recommender` focused on **day trading + swing trading** with full **agent/algo accessibility** (MCP + REST) and read-only signal/idea APIs (no order execution in v1). Reuses only the proven infrastructure (Docker, `run.sh`, news pipeline, VADER sentiment, tests skeleton) — the app, screener, and data layer are rewritten for intraday/short-term mechanics.

---

## Target Location
`~/Documents/girik_academic_resources/personal_projects/short-term-trader/` (sibling of `stock-recommender/`).

## Stack
- **App**: Streamlit on port **8502** (so both apps coexist with the long-term recommender on 8501)
- **Data**: yfinance (bars/quotes), Finnhub free (news/earnings calendar), Tradier sandbox (options chains), Alpha Vantage / Marketaux / NewsAPI (reuse existing keys), **Alpaca paper API** (wired but optional — keys later)
- **Indicators**: pure pandas/numpy (no `pandas-ta` to avoid C-build issues in Docker)
- **Agent surface**: FastAPI REST + MCP server (both expose the same scanner/trade-idea functions)
- **Storage**: SQLite (read-only audit log of scanner runs + ideas, used by agents)
- **Tests**: pytest

---

## Phases

### Phase 0 — Bootstrap
1. Copy infra files only from parent: `Dockerfile`, `docker-compose.yml`, `run.sh`, `.gitignore`, `.streamlit/secrets.toml.example`, `src/news_sources.py`, `src/sentiment.py`, `tests/test_news_sources.py`.
2. Edit `docker-compose.yml`: container name `short-term-trader`, port mapping `8502:8501`.
3. Edit `run.sh`: project banner + health-check URL → `http://localhost:8502/_stcore/health`.
4. Fresh `git init`. New `README.md` skeleton with day-trading risk + PDT disclaimer at top.
5. Write `requirements.txt`: streamlit, yfinance, pandas, numpy, plotly, requests, vaderSentiment, praw, fastapi, uvicorn, mcp, streamlit-autorefresh, streamlit-js-eval, python-dateutil, pytest.

### Phase 1 — Data Layer (`src/data_fetcher.py`)
6. `fetch_intraday_bars(ticker, interval, period)` — yfinance bars (1m/5m/15m/1h).
7. `fetch_daily_bars(ticker, period="120d")` — for swing + ATR baseline.
8. `fetch_quote_snapshot(tickers)` — parallel last-price + prev-close + volume via yfinance `Tickers(...).fast_info`.
9. `fetch_premarket(ticker)` — yfinance `prepost=True` bars filtered to 4:00–9:30 ET.
10. `fetch_earnings_calendar(days=7)` — Finnhub `/calendar/earnings`.
11. `fetch_options_chain(ticker)` — yfinance `Ticker.option_chain` (calls/puts, all expirations).
12. `fetch_options_tradier(ticker, expiration)` — Tradier sandbox REST (free tier) for chain + greeks; falls back to yfinance if no key.
13. Cache TTLs: intraday bars 60s (market hrs) / 600s (after-hrs); daily bars 1h; earnings cal 6h; options 5min.
14. Reuse `news_sources.fetch_all_sources` as-is.
15. Universe loader `get_universe(mode)`: `"Liquid"` (~300, curated), `"S&P 500"`, `"All US-listed"` (~6000, lazily downloaded from NASDAQ/NYSE listing CSVs cached 24h), `"Watchlist"` (user-provided).

### Phase 2 — Signal Engine (`src/signals.py`)
16. `compute_indicators(bars)` — RSI(14), MACD(12,26,9), Bollinger(20,2), ATR(14), VWAP, SMA(20/50/200), volume_z_score(20). All pure pandas/numpy.
17. **11 scanners** — each takes `universe` + cached bars, returns `DataFrame(ticker, signal_type, strength, details, ts)`:
    - `scan_unusual_volume` (volume_z_score > 2 in last hr)
    - `scan_gappers` (open vs prev close, |gap| ≥ 2%)
    - `scan_premarket_movers` (top % movers 4:00–9:30 ET)
    - `scan_rsi_extremes` (RSI < 30 oversold / > 70 overbought)
    - `scan_macd_cross` (signal-line crossover today)
    - `scan_bollinger_squeeze` (BB width at 6-mo low)
    - `scan_atr_leaders` (top N by ATR%)
    - `scan_vwap_reclaim` (price crossed back above/below VWAP)
    - `scan_news_spike` (VADER compound swing >0.3 in last 2h)
    - `scan_earnings_today` (Finnhub calendar within next 2 trading days)
    - `scan_options_oi_change` (yfinance/Tradier: open-interest delta > 20% on a single strike — poor-man's "unusual options activity")
18. `aggregate_signals(scanners_out)` — merge by ticker, compute `signal_count`, `signal_tags`, **heat score 0–100** = weighted sum normalized by category.

### Phase 3 — Two-Cadence Scan Orchestrator (`src/scan_orchestrator.py`)
19. **Fast cadence (60s)**: scans `Liquid` universe (~300). Runs all scanners. Used by Streamlit auto-refresh and agent default endpoint.
20. **Slow cadence (5min)**: scans `All US-listed` (~6000). Runs cheap pre-filter first (price > $1, avg vol > 100k, |today gap| ≥ 1.5% or volume_z > 1.5) → narrows to ≤500 candidates → full indicator pass on those.
21. Background thread (started by Streamlit) writes both scan results to SQLite (`scans` table). Agent endpoints read the latest scan rows.

### Phase 4 — Trade Idea Generator (`src/trade_ideas.py`)
22. `build_trade_idea(ticker, bars, signals, account_size, risk_pct=1.0, mode)`:
    - Direction inferred from signal mix (long-bias / short-bias)
    - Entry = current price (or breakout level for squeeze)
    - Stop = `entry ∓ 1.5 × ATR`
    - Target = `entry ± 2 × (entry − stop)` (2R floor)
    - Position size = `floor((account_size × risk_pct/100) / |entry − stop|)`
    - Confidence tier: A (≥3 signals aligned), B (2), C (1)
    - Mode-aware: Intraday uses 5m ATR; Swing uses daily ATR + multi-day target
23. `rank_ideas(picks)` → top N by `heat_score × confidence_weight`.

### Phase 5 — Streamlit Dashboard (`app.py`)
24. Header: title `⚡ Short-Term Trader`, **market status badge** (Pre / Open / After-hrs / Closed in ET), auto-refresh countdown, **Manual Refresh button** (always works).
25. Sidebar: Mode toggle (Intraday/Swing), Universe selector, Account size $ (default $25,000 — PDT-safe), Risk per trade % (default 1%), Scanner toggles, Watchlist textarea (saved to **browser localStorage** via `streamlit-js-eval`), Auto-refresh interval (Off / 30s / 60s / 5min).
26. **Top of page**: PDT disclaimer banner (collapsible, dismissed via localStorage).
27. Global ticker search (reuse pattern from current app).
28. **Tabs**: 🔥 Heat Map · 💡 Trade Ideas · 📊 Scanners · 📰 News Pulse · 📅 Catalysts · 🧪 Options · 🔍 Lookup · 🤖 API / Agents
29. Auto-refresh via `st_autorefresh`, only when market is Pre/Open/After-hrs, never when Closed.
30. Plotly candlestick + volume + VWAP overlay for the Lookup chart and trade-idea cards.

### Phase 6 — REST API (`api/main.py`)
31. FastAPI app, started by `uvicorn` on port **8503** (sidecar container in compose).
32. **Read-only endpoints**: `/scan/latest`, `/scan/run`, `/ideas`, `/lookup/{ticker}`, `/news/{ticker}`, `/market/status`, `/universe/{mode}`.
33. Auth: optional `X-API-Key` header (set via secrets). Open if no key configured.
34. Response models: Pydantic v2; all timestamps ISO-8601 UTC.

### Phase 7 — MCP Server (`mcp_server/server.py`)
35. Use official `mcp` Python SDK. Server name `short-term-trader`.
36. Tools (same shape as REST): `scan_latest`, `run_scanner`, `get_trade_ideas`, `lookup_ticker`, `get_news_sentiment`, `market_status`.
37. **Read-only** — no `place_order`, no `cancel_order`. Document this in tool descriptions.
38. Resource: `audit://scans/recent` exposes last 100 scan runs from SQLite.
39. Setup docs: how to add to `claude_desktop_config.json` / VS Code `settings.json`.

### Phase 8 — Tests (`tests/`)
40. `test_signals.py` — synthetic OHLCV fixtures, verify each indicator + each scanner.
41. `test_trade_ideas.py` — risk math: position sizing, R:R, stop placement, edge cases.
42. `test_orchestrator.py` — two-stage filter narrows correctly; SQLite write/read.
43. `test_api.py` — TestClient hits all REST endpoints with stubbed scanners; auth header.
44. `test_mcp.py` — invoke each MCP tool with a stub backend.
45. Reuse `test_news_sources.py` from parent. Target: 60+ tests.

### Phase 9 — Infrastructure & Deploy
46. `docker-compose.yml` — services: `app` (Streamlit 8502), `api` (FastAPI 8503). Shared `data/` volume for SQLite.
47. `run.sh` — extend with `api-logs`, `mcp-stdio` commands.
48. New GitHub repo `short-term-trader`. Push.
49. Streamlit Cloud deploy (UI only — REST/MCP run locally or on user's VPS).

### Phase 10 — Documentation
50. `README.md` — prominent risk disclaimer, PDT rule, paper-trade-first guidance, local-run via `./run.sh start`, Streamlit Cloud URL, **agent integration quickstart** (REST curl + MCP config snippet), Tradier walkthrough.
51. `design.md` — already drafted; refine as built.
52. `tasks.md` — already drafted; tick checkboxes as built.
53. `AGENTS.md` — guidance for LLM agents (rate limits, recommended workflow: scan → lookup → idea → manual confirm).

### Phase 11 — Future (post-v1, not in initial scope)
- **Alpaca integration**: wire `src/data_fetcher.py` with Alpaca bulk-snapshot + real-time IEX bars when user provides keys.
- **Backtesting engine**: replay historical bars through scanners + idea generator.
- **Order execution** via Alpaca paper account — *only* after backtesting validates a strategy.
- **Email/Slack alerts** on A-tier signals.

---

## Relevant Files

### Reused (copied as-is or with minor edits)
- `Dockerfile`, `docker-compose.yml`, `run.sh`, `.gitignore`
- `src/news_sources.py`, `src/sentiment.py`
- `tests/test_news_sources.py`
- `.streamlit/secrets.toml.example`

### New
- `src/data_fetcher.py` (rewritten for intraday + options + earnings)
- `src/universe.py` (Liquid / S&P 500 / All US-listed loader)
- `src/signals.py` (indicators + 11 scanners)
- `src/scan_orchestrator.py` (two-cadence scheduler + SQLite writer)
- `src/trade_ideas.py` (ATR-stop idea builder)
- `src/market_clock.py` (NYSE hours / Pre/Open/After/Closed status)
- `app.py` (rewritten Streamlit UI)
- `api/main.py` (FastAPI REST)
- `mcp_server/server.py` (MCP tools)
- `tests/test_signals.py`, `test_trade_ideas.py`, `test_orchestrator.py`, `test_api.py`, `test_mcp.py`
- `README.md`, `design.md`, `tasks.md`, `AGENTS.md`

---

## Verification
1. `./run.sh refresh` — both containers (Streamlit + FastAPI) healthy on 8502/8503.
2. `./run.sh test` — 60+ tests pass.
3. During market hours: Heat Map populates within 30s on Liquid universe; auto-refresh ticks every 60s; manual Refresh button always works.
4. Lookup `AAPL` — intraday candlestick + VWAP + indicators render; sample trade idea shows entry/stop/target/size with R:R ≥ 2.
5. Switch to All US-listed mode — slow scan completes within 5 min; ≤500 candidates flagged.
6. `curl http://localhost:8503/ideas?tier=A&mode=intraday` returns JSON list.
7. Add MCP server to Claude Desktop, run `scan_latest()` from chat — returns scan rows.
8. Toggle Swing mode — daily ATR drives stops; ideas show multi-day horizon.
9. After market close: auto-refresh disabled, badge shows "Closed", cached data still visible, manual Refresh still works.
10. Tradier free-tier options chain loads for AAPL (after user adds key); falls back to yfinance if key missing.

---

## Decisions (locked)
| Topic | Choice |
|---|---|
| Horizon | Both intraday + swing (toggle) |
| Data | yfinance (free) + Finnhub free + Tradier sandbox (options) + Alpha Vantage / Marketaux / NewsAPI (reused) + Alpaca-ready (later) |
| Signals | All 9 scanners + earnings catalysts + options OI-change (yfinance/Tradier) = 11 total |
| Universe | All US-listed (~6000) with **two-cadence**: Liquid 60s, All 5min |
| Output | Scanner tables + trade-idea cards |
| Refresh | 60s auto during market hours + always-available manual button |
| Reuse | Infra only (Docker, run.sh, tests skeleton, news pipeline); rewrite app/data/screener |
| Port | 8502 (Streamlit), 8503 (FastAPI sidecar) |
| Extras | PDT banner, watchlist in browser localStorage, backtesting deferred to Phase 11 |
| Agent access | **Both** MCP server + REST API |
| Order execution | **Read-only** in v1 (no order placement) |
| Options data | yfinance default + Tradier sandbox enhanced (walkthrough in README) |

---

## Excluded Scope (v1)
- No order execution / broker integration (even paper)
- No real-time websocket feeds
- No backtesting engine
- No alerts (email/Slack/SMS)
- No user accounts / server-side watchlist (browser localStorage only)
- No Level 2 / order book
- No options strategy builder (just chain + OI changes)

---

## Further Considerations
1. **Algo-trading legal/compliance**: Read-only API is low-risk. If you later enable order execution, add explicit confirmation step + paper-mode default + per-day order cap.
2. **yfinance ToS**: Heavy scraping of 6000 tickers risks rate-limiting/IP blocks. The two-stage pre-filter mitigates this; if it still hits limits, fallback to Alpaca snapshot API.
3. **Hosting agent endpoints**: Streamlit Community Cloud only exposes the Streamlit port. The FastAPI sidecar + MCP server must run **locally** (Docker) or on a user-owned VPS. README will make this explicit.
