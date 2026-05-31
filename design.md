# Design: Short-Term Trader

## Overview
A Streamlit dashboard + REST API + MCP server for short-term equity trading signals (intraday day-trading and 1–10 day swing). Outputs **scanner tables** + **trade-idea cards** (entry / stop / target / R:R / position size), not portfolio allocations. Read-only — no order execution in v1.

## Architecture

```
┌──────────────────────────────────────────────────────────────┐
│                     short-term-trader                         │
│                                                               │
│  ┌────────────┐  ┌──────────────┐  ┌──────────────────────┐ │
│  │ Streamlit  │  │  FastAPI     │  │  MCP Server          │ │
│  │ UI :8502   │  │  REST :8503  │  │  (stdio, local only) │ │
│  └─────┬──────┘  └──────┬───────┘  └──────────┬───────────┘ │
│        │                │                      │             │
│        └────────────────┴──────────────────────┘             │
│                         │                                     │
│                ┌────────▼─────────┐                          │
│                │ Scan Orchestrator│   ← background thread    │
│                │  (60s + 5min)    │                          │
│                └────────┬─────────┘                          │
│                         │                                     │
│        ┌────────────────┼────────────────────┐               │
│        │                │                    │               │
│   ┌────▼─────┐   ┌──────▼──────┐    ┌───────▼────────┐      │
│   │ signals  │   │ trade_ideas │    │ data_fetcher   │      │
│   │ (11      │   │ (ATR stops, │    │ (yfinance,     │      │
│   │ scanners)│   │  1% sizing) │    │  Finnhub,      │      │
│   └────┬─────┘   └─────────────┘    │  Tradier,      │      │
│        │                            │  news pipeline)│      │
│        │                            └────────┬───────┘      │
│        └─────────────┬───────────────────────┘              │
│                      │                                       │
│              ┌───────▼────────┐                              │
│              │  SQLite        │   (scan audit log,          │
│              │  data/state.db │    used by agent endpoints) │
│              └────────────────┘                              │
└──────────────────────────────────────────────────────────────┘
        │                              ▲
   port 8502                      port 8503
   Streamlit Cloud:               Local / VPS only
   long-term-stock-style          (Streamlit Cloud doesn't
   public deploy                   expose extra ports)
```

## Stack
| Layer | Choice | Why |
|---|---|---|
| UI | Streamlit 1.58 | Reuse pattern from long-term app; fast iteration |
| Charts | Plotly | Candlesticks + VWAP overlay |
| Indicators | Pure pandas/numpy | No C-extension dependency in Docker |
| Bars/Quotes | yfinance | Free, no key; ~15min delayed |
| Options | yfinance + Tradier sandbox | Free chain + free greeks via Tradier |
| News | Finnhub + Yahoo RSS + StockTwits + SEC EDGAR + Alpha Vantage + Marketaux + NewsAPI + Tiingo + Reddit | Reused 9-source aggregator |
| Sentiment | VADER | Reused; lightweight, no model download |
| Earnings calendar | Finnhub free | Free |
| Storage | SQLite | File-based, zero ops, shared via Docker volume |
| REST API | FastAPI + uvicorn | Async, Pydantic v2 models |
| Agent surface | MCP (Anthropic SDK) | Native Claude integration |
| Container | Docker compose | Two services (app, api) on shared network |
| Tests | pytest | Reused from parent |

## Data Flow

### Manual / first load
1. User opens `http://localhost:8502`.
2. App computes market status via `market_clock.now_status()`.
3. App loads cached latest scan from SQLite (if any). If empty, kicks off a synchronous Liquid-universe scan.
4. Heat Map + Trade Ideas tabs render from the same DataFrame.

### Background auto-refresh (market hours only)
1. `streamlit-autorefresh` ticks every 60s.
2. Each tick triggers `scan_orchestrator.tick()`.
3. Fast cadence (every tick during market hours): rescans Liquid universe.
4. Slow cadence (every 5min): rescans All US-listed via two-stage filter.
5. Both write new rows to SQLite `scans` table; old rows pruned after 24h.

### Agent / REST access
1. Agent calls `GET /ideas?tier=A` or `GET /scan/latest`.
2. FastAPI reads latest scan from SQLite — never triggers a new fetch (predictable latency).
3. For ad-hoc analysis: `GET /lookup/{ticker}` bypasses cache via direct yfinance call.
4. MCP server is a thin wrapper that proxies the same REST handlers via stdio JSON-RPC.

## Indicator Formulas
- **RSI(n)**: `100 − 100 / (1 + RS)` where `RS = avg_gain(n) / avg_loss(n)`, Wilder smoothing.
- **MACD**: `EMA(12) − EMA(26)`; signal = `EMA(9)` of MACD; histogram = MACD − signal.
- **Bollinger(20, 2)**: middle = SMA(20); upper = middle + 2σ; lower = middle − 2σ; **width** = (upper − lower) / middle.
- **ATR(14)**: Wilder average of `max(high−low, |high−prev_close|, |low−prev_close|)`.
- **VWAP** (intraday): `Σ(typical_price × volume) / Σ(volume)`, reset daily; typical = (H+L+C)/3.
- **volume_z_score(20)**: `(today_vol − mean_20d_vol) / std_20d_vol`.

## Scanner Definitions
| Scanner | Trigger | Strength formula |
|---|---|---|
| unusual_volume | `volume_z_score > 2` in last hour | `min(z, 5) / 5` |
| gappers | `|open − prev_close| / prev_close ≥ 2%` | `min(|gap_pct|, 10) / 10` |
| premarket_movers | top % movers 4:00–9:30 ET | percentile rank |
| rsi_extremes | RSI < 30 (oversold long) or > 70 (overbought short) | `|RSI − 50| / 50` |
| macd_cross | signal-line cross today | binary 1.0, direction tagged |
| bollinger_squeeze | BB width at 6-mo low | `1 − percentile(width)` |
| atr_leaders | top N by ATR% (ATR / price) | percentile rank |
| vwap_reclaim | price crossed VWAP today | binary, direction tagged |
| news_spike | VADER compound Δ > 0.3 over 2h vs prior 24h | `|Δ| / 1.0` |
| earnings_today | Finnhub calendar in next 2 trading days | binary |
| options_oi_change | single-strike OI Δ > 20% | `min(OI_Δ_pct, 100) / 100` |

## Scoring
- **Per-ticker heat score** (0–100): weighted sum of active scanner strengths, normalized.
  - Weights: catalysts (earnings/news) 25%, momentum (RSI/MACD/VWAP) 25%, volatility (ATR/BB/squeeze) 20%, volume (unusual vol/gap/premarket) 25%, options 5%.
- **Confidence tier** for trade ideas:
  - **A**: ≥ 3 scanners aligned in same direction (long/short bias)
  - **B**: 2 scanners aligned
  - **C**: 1 scanner only

## Trade Idea Math
```
direction  = long if Σ(bullish strengths) > Σ(bearish strengths) else short
entry      = current_price (or breakout level for BB squeeze)
atr_used   = ATR(14) on 5m bars (Intraday) or daily (Swing)
stop       = entry − 1.5 × atr_used (long), entry + 1.5 × atr_used (short)
risk_per_share = |entry − stop|
target     = entry + 2 × risk_per_share (long), entry − 2 × risk_per_share (short)
shares     = floor((account_size × risk_pct/100) / risk_per_share)
$_risk     = shares × risk_per_share
$_gain     = shares × 2 × risk_per_share
R:R        = 2.0 minimum (by construction)
```

## API Surface (REST + MCP)
| Endpoint / Tool | Args | Returns |
|---|---|---|
| `scan/latest` | universe, mode | rows from latest scan |
| `scan/run` | scanner_name | fresh single-scanner result (rate-limited) |
| `ideas` | tier, limit, mode | ranked trade-idea cards |
| `lookup/{ticker}` | — | indicators + signals + sample idea + recent news |
| `news/{ticker}` | days | headlines + per-article sentiment + composite |
| `market/status` | — | Pre / Open / After / Closed + ET time + next-open countdown |
| `universe/{mode}` | — | ticker list |

## Authentication
- REST: optional `X-API-Key` header. Set via `STT_API_KEY` secret. Open if unset (local-only default).
- MCP: stdio-only, no auth (trusted local process).

## Caching Strategy
| Data | TTL (market hrs) | TTL (after hrs) |
|---|---|---|
| Intraday bars | 60s | 600s |
| Daily bars | 1h | 6h |
| Quote snapshot | 30s | 300s |
| Earnings calendar | 6h | 12h |
| Options chain | 5min | 1h |
| Universe (All US-listed CSV) | 24h | 24h |
| News (per ticker) | 15min | 1h |

## Market Clock
`src/market_clock.py` uses NYSE schedule (9:30–16:00 ET, Mon-Fri, exchange holidays via `pandas_market_calendars` if available, hardcoded fallback otherwise). Returns one of: `pre-market` (4:00–9:30 ET), `open` (9:30–16:00), `after-hours` (16:00–20:00), `closed` (overnight, weekends, holidays).

## Storage Schema (SQLite)
```sql
CREATE TABLE scans (
  id INTEGER PRIMARY KEY,
  ts TIMESTAMP NOT NULL,
  universe TEXT NOT NULL,        -- 'liquid' | 'all'
  scanner TEXT NOT NULL,         -- 'unusual_volume' | ...
  ticker TEXT NOT NULL,
  strength REAL NOT NULL,
  details_json TEXT NOT NULL
);
CREATE INDEX idx_scans_ts ON scans(ts);
CREATE INDEX idx_scans_ticker_ts ON scans(ticker, ts);

CREATE TABLE ideas (
  id INTEGER PRIMARY KEY,
  ts TIMESTAMP NOT NULL,
  ticker TEXT NOT NULL,
  mode TEXT NOT NULL,            -- 'intraday' | 'swing'
  direction TEXT NOT NULL,       -- 'long' | 'short'
  entry REAL, stop REAL, target REAL,
  shares INTEGER, dollar_risk REAL, dollar_gain REAL,
  tier TEXT NOT NULL,            -- 'A' | 'B' | 'C'
  signal_tags TEXT NOT NULL
);
```
Pruning: rows older than 24h deleted on each orchestrator tick.

## Deployment
- **Local**: `./run.sh start` runs both `app` (8502) and `api` (8503) via Docker compose. MCP server invoked on demand via `./run.sh mcp-stdio`.
- **Streamlit Cloud**: only the `app` service deploys. REST + MCP unavailable on Cloud (port limits). README notes this; users wanting agent access run the full stack locally / on a VPS.

## Disclaimers
- **PDT rule**: US margin accounts <$25k limited to 3 day trades / 5 days. Banner at top.
- **Data delay**: yfinance is ~15min delayed. Real day-trading requires real-time feeds. Educational / paper-trading only in v1.
- **Not investment advice**: standard footer.

## Excluded
- No order execution
- No real-time streaming
- No backtesting (Phase 11)
- No alerts
- No user accounts
