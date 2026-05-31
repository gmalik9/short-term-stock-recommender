"""Short-Term Trader — Streamlit dashboard.

Run locally:  streamlit run app.py --server.port 8502
Docker:       ./run.sh up (host 8502 -> container 8501)
"""
from __future__ import annotations

import datetime as dt
import os
import sys

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# Make `src` importable regardless of cwd
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src import scan_orchestrator as orch  # noqa: E402
from src.data_fetcher import (  # noqa: E402
    fetch_daily_bars,
    fetch_intraday_bars,
    fetch_news,
    fetch_options_tradier,
    fetch_quote_snapshot,
)
from src.market_clock import MarketStatus, now_status, seconds_until_next_open  # noqa: E402
from src.signals import compute_indicators  # noqa: E402

try:
    from streamlit_autorefresh import st_autorefresh
except Exception:  # pragma: no cover
    def st_autorefresh(*_args, **_kwargs):  # type: ignore
        return 0


# ============================================================
# Page setup
# ============================================================
st.set_page_config(
    page_title="Short-Term Trader",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Initialize DB on first load
orch.init_db()


# ============================================================
# Helpers
# ============================================================

def _status_badge() -> str:
    s = now_status()
    colors = {
        MarketStatus.OPEN: ":green[● OPEN]",
        MarketStatus.PRE_MARKET: ":orange[● PRE-MARKET]",
        MarketStatus.AFTER_HOURS: ":orange[● AFTER-HOURS]",
        MarketStatus.CLOSED: ":red[● CLOSED]",
    }
    return colors.get(s, str(s))


def _direction_emoji(d: str) -> str:
    return {"long": "🟢", "short": "🔴", "neutral": "⚪"}.get(d, "")


def _tier_color(tier: str) -> str:
    return {"A": "🟩 A", "B": "🟨 B", "C": "🟧 C"}.get(tier, tier)


# ============================================================
# Sidebar
# ============================================================
st.sidebar.title("⚡ Short-Term Trader")
st.sidebar.caption("Day-trading & swing scanner")

mode = st.sidebar.radio("Mode", ["intraday", "swing"], horizontal=True, index=0)
universe_choice = st.sidebar.selectbox(
    "Universe", ["liquid", "sp500", "watchlist", "all"], index=0,
    help="`liquid` ≈ 300 active names. `all` ≈ 6000 US-listed (slower).",
)

account_size = st.sidebar.number_input("Account size ($)", min_value=500, value=25_000, step=500)
risk_pct = st.sidebar.slider("Risk per trade (%)", 0.1, 5.0, 1.0, 0.1)

st.sidebar.markdown("**Scanners**")
all_scanners = [
    "unusual_volume", "gappers", "premarket_movers", "rsi_extremes",
    "macd_cross", "bollinger_squeeze", "atr_leaders", "vwap_reclaim",
    "news_spike", "earnings_soon",
]
enabled = set()
for s in all_scanners:
    if st.sidebar.checkbox(s, value=True, key=f"sc_{s}"):
        enabled.add(s)

st.sidebar.markdown("---")
refresh_interval = st.sidebar.slider("Auto-refresh (sec)", 0, 300, 60, 15)
watchlist_raw = st.sidebar.text_area(
    "Watchlist (comma or newline-separated)",
    value=st.session_state.get("watchlist", "AAPL, TSLA, NVDA, SPY, QQQ"),
    height=100,
)
st.session_state["watchlist"] = watchlist_raw
watchlist = [t.strip().upper() for t in watchlist_raw.replace("\n", ",").split(",") if t.strip()]


# ============================================================
# Header
# ============================================================
c1, c2, c3, c4 = st.columns([2, 2, 2, 1])
with c1:
    st.markdown(f"### Market: {_status_badge()}")
with c2:
    secs = seconds_until_next_open()
    st.caption(f"Next open in: {dt.timedelta(seconds=int(secs))}" if secs else "Market open")
with c3:
    if refresh_interval > 0:
        st_autorefresh(interval=refresh_interval * 1000, key="auto_refresh")
        st.caption(f"Auto-refresh every {refresh_interval}s")
with c4:
    if st.button("🔄 Refresh now", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

# PDT banner
if not st.session_state.get("pdt_dismissed"):
    pdt = st.warning(
        "⚠️ **PDT Rule**: US accounts < $25,000 are limited to 3 day-trades per 5 trading days. "
        "This tool is for **educational** use only — no orders are placed. Not financial advice.",
        icon="⚠️",
    )
    if st.button("Got it, dismiss", key="dismiss_pdt"):
        st.session_state["pdt_dismissed"] = True
        st.rerun()


# ============================================================
# Run / read scans
# ============================================================
def _resolve_universe() -> list[str]:
    from src.universe import get_universe
    return get_universe(universe_choice, watchlist=tuple(watchlist))


@st.cache_data(ttl=45, show_spinner=False)
def _cached_scan(_mode: str, _universe: str, _watchlist: tuple[str, ...], _enabled: tuple[str, ...]):
    tickers = _resolve_universe()
    return orch.run_scan(
        universe_name=_universe,
        tickers=tickers,
        mode=_mode,
        enabled_scanners=set(_enabled),
    )


# Trigger a scan (cached). Fall back to last persisted scan on error.
scan_payload = None
scan_error = None
try:
    scan_payload = _cached_scan(mode, universe_choice, tuple(watchlist), tuple(sorted(enabled)))
except Exception as e:  # noqa: BLE001
    scan_error = str(e)

# ============================================================
# Tabs
# ============================================================
tabs = st.tabs([
    "🔥 Heat Map", "💡 Trade Ideas", "📊 Scanners", "📰 News Pulse",
    "📅 Catalysts", "🧪 Options", "🔍 Lookup", "🤖 API / Agents",
])

# ----------------- Heat Map -----------------
with tabs[0]:
    st.subheader("Top by Heat Score")
    if scan_error:
        st.error(f"Scan failed: {scan_error}")
    agg = scan_payload["aggregated"] if scan_payload else orch.latest_aggregated(universe=universe_choice)
    if agg is None or agg.empty:
        st.info("No signals yet. Wait for the next tick or click Refresh.")
    else:
        top = agg.head(40).copy()
        top["dir"] = top.apply(
            lambda r: "🟢 long" if r["long_score"] >= r["short_score"] else "🔴 short", axis=1
        )
        st.dataframe(
            top[["ticker", "heat_score", "long_score", "short_score",
                 "signal_count", "signal_tags", "dir"]],
            use_container_width=True, hide_index=True,
            column_config={
                "heat_score": st.column_config.ProgressColumn("Heat", min_value=0, max_value=100),
                "long_score": st.column_config.NumberColumn("Long", format="%.0f"),
                "short_score": st.column_config.NumberColumn("Short", format="%.0f"),
            },
        )

# ----------------- Trade Ideas -----------------
with tabs[1]:
    st.subheader("Ranked trade ideas")
    ideas = scan_payload["ideas"] if scan_payload else orch.latest_ideas(mode=mode)
    if not ideas:
        st.info("No qualifying ideas yet.")
    else:
        cols = st.columns(2)
        for i, idea in enumerate(ideas[:20]):
            with cols[i % 2]:
                with st.container(border=True):
                    st.markdown(
                        f"### {_direction_emoji(idea['direction'])} **{idea['ticker']}** "
                        f"· {_tier_color(idea['tier'])} · Heat {idea['heat_score']:.0f}"
                    )
                    m1, m2, m3 = st.columns(3)
                    m1.metric("Entry", f"${idea['entry']:.2f}")
                    m2.metric("Stop", f"${idea['stop']:.2f}",
                              f"{(idea['stop']/idea['entry']-1)*100:+.2f}%")
                    m3.metric("Target", f"${idea['target']:.2f}",
                              f"{(idea['target']/idea['entry']-1)*100:+.2f}%")
                    n1, n2, n3 = st.columns(3)
                    n1.metric("Shares", idea["shares"])
                    n2.metric("Risk $", f"${idea['dollar_risk']:.0f}")
                    n3.metric("Gain $", f"${idea['dollar_gain']:.0f}")
                    st.caption(f"Tags: {idea['signal_tags']}  ·  R:R = 1:{idea['rr']:.1f}  ·  ATR {idea['atr']:.2f}")

# ----------------- Scanners -----------------
with tabs[2]:
    st.subheader("Individual scanner hits")
    scanner_choice = st.selectbox("Scanner", sorted(all_scanners))
    if scan_payload and scanner_choice in scan_payload["scanner_outputs"]:
        df = scan_payload["scanner_outputs"][scanner_choice]
    else:
        df = orch.latest_scanner_hits(scanner_choice)
    if df is None or df.empty:
        st.info("No hits.")
    else:
        st.dataframe(df, use_container_width=True, hide_index=True)

# ----------------- News Pulse -----------------
with tabs[3]:
    st.subheader("News by ticker")
    nt = st.text_input("Ticker", value=(watchlist[0] if watchlist else "AAPL")).upper()
    days = st.slider("Lookback (days)", 1, 7, 1)
    if nt:
        articles = fetch_news(nt, days=days)
        if not articles:
            st.info("No news.")
        else:
            for a in articles[:30]:
                st.markdown(f"- **{a.get('source', '?')}** · [{a.get('headline', '(no title)')}]({a.get('url', '#')})")
                if a.get("summary"):
                    st.caption(a["summary"][:240])

# ----------------- Catalysts -----------------
with tabs[4]:
    st.subheader("Upcoming earnings (next 7 days)")
    from src.data_fetcher import fetch_earnings_calendar
    ec = fetch_earnings_calendar(days=7)
    if ec is None or ec.empty:
        st.info("No earnings data (set FINNHUB_API_KEY).")
    else:
        keep_cols = [c for c in ["symbol", "date", "hour", "epsEstimate", "revenueEstimate"] if c in ec.columns]
        if watchlist:
            f = st.checkbox("Filter to watchlist", value=False)
            if f:
                ec = ec[ec["symbol"].isin(watchlist)]
        st.dataframe(ec[keep_cols], use_container_width=True, hide_index=True)

# ----------------- Options -----------------
with tabs[5]:
    st.subheader("Options chain")
    ot = st.text_input("Ticker", value=(watchlist[0] if watchlist else "SPY"), key="opt_ticker").upper()
    if ot:
        chain = fetch_options_tradier(ot)
        exps = chain.get("expirations", [])
        if exps:
            chosen = st.selectbox("Expiration", exps)
            chain = fetch_options_tradier(ot, chosen)
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Calls**")
            st.dataframe(chain["calls"], use_container_width=True, hide_index=True, height=400)
        with c2:
            st.markdown("**Puts**")
            st.dataframe(chain["puts"], use_container_width=True, hide_index=True, height=400)

# ----------------- Lookup -----------------
with tabs[6]:
    st.subheader("Ticker deep-dive")
    lt = st.text_input("Ticker", value=(watchlist[0] if watchlist else "AAPL"), key="lk_ticker").upper()
    if lt:
        interval = st.selectbox("Interval", ["1m", "5m", "15m", "1h", "1d"], index=1)
        period = {"1m": "2d", "5m": "5d", "15m": "10d", "1h": "30d", "1d": "120d"}[interval]
        if interval == "1d":
            bars = fetch_daily_bars(lt, period=period)
        else:
            bars = fetch_intraday_bars(lt, interval=interval, period=period)
        if bars is None or bars.empty:
            st.warning("No bars.")
        else:
            bars = compute_indicators(bars)
            fig = go.Figure()
            fig.add_trace(go.Candlestick(
                x=bars["ts"], open=bars["open"], high=bars["high"],
                low=bars["low"], close=bars["close"], name="Price",
            ))
            if "vwap" in bars.columns:
                fig.add_trace(go.Scatter(x=bars["ts"], y=bars["vwap"], name="VWAP", line=dict(width=1)))
            if "bb_upper" in bars.columns:
                fig.add_trace(go.Scatter(x=bars["ts"], y=bars["bb_upper"], name="BB upper",
                                          line=dict(width=1, dash="dot")))
                fig.add_trace(go.Scatter(x=bars["ts"], y=bars["bb_lower"], name="BB lower",
                                          line=dict(width=1, dash="dot")))
            fig.update_layout(height=500, xaxis_rangeslider_visible=False)
            st.plotly_chart(fig, use_container_width=True)
            tail = bars.tail(1).iloc[0]
            m = st.columns(5)
            m[0].metric("Close", f"${tail['close']:.2f}")
            m[1].metric("RSI", f"{tail.get('rsi', float('nan')):.1f}")
            m[2].metric("ATR", f"{tail.get('atr', float('nan')):.2f}")
            m[3].metric("BB width", f"{tail.get('bb_width', float('nan')):.4f}")
            m[4].metric("Vol z", f"{tail.get('vol_z', float('nan')):.2f}")

# ----------------- API / Agents -----------------
with tabs[7]:
    st.subheader("Programmatic access")
    st.markdown("""
**REST (FastAPI sidecar)** — host port `8503`:

```
GET  /market/status
GET  /scan/latest?universe=liquid
POST /scan/run        body: {"mode": "intraday", "universe": "liquid"}
GET  /ideas?mode=intraday&tier=A
GET  /lookup/{ticker}
GET  /news/{ticker}?days=1
GET  /universe/{liquid|sp500|all}
```

**MCP (read-only)** — for Claude Desktop / agent runtimes:

```json
{
  "mcpServers": {
    "short-term-trader": {
      "command": "python",
      "args": ["-m", "mcp_server.server"],
      "cwd": "/path/to/short-term-trader"
    }
  }
}
```

Tools exposed: `scan_latest`, `scan_run`, `list_ideas`, `lookup_ticker`,
`get_news`, `market_status`. All tools are **read-only** — this server does
not place orders.
""")
    st.caption(f"DB: `{os.path.relpath(orch._db_path())}` · last scan ts: "
               f"{scan_payload['ts'] if scan_payload else '—'}")
