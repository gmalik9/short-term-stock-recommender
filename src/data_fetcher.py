"""Data fetchers for short-term trader.

All functions are cache-friendly. Streamlit-aware caching is applied in
`src/scan_orchestrator.py` and `app.py`; these primitives are also callable
from FastAPI/MCP without any Streamlit dependency.
"""
from __future__ import annotations

import datetime as dt
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from typing import Any, Sequence

import pandas as pd
import requests
import yfinance as yf

from src.news_sources import fetch_all_sources

# News fetching is fully delegated to the reused 9-source aggregator.
fetch_news = fetch_all_sources


# ---------- Secrets helper (Streamlit-aware, env fallback) ----------

def _get_secret(key: str, default: str | None = None) -> str | None:
    try:
        import streamlit as st  # noqa: WPS433
        if hasattr(st, "secrets") and key in st.secrets:
            return str(st.secrets[key])
    except Exception:
        pass
    return os.environ.get(key, default)


# ---------- Bars / quotes ----------

def fetch_intraday_bars(
    ticker: str,
    interval: str = "5m",
    period: str = "5d",
    prepost: bool = True,
) -> pd.DataFrame:
    """OHLCV intraday bars via yfinance.

    interval: "1m" | "2m" | "5m" | "15m" | "30m" | "60m" | "90m"
    period:   max history for that interval. Use "5d" for 5m; "60d" for 15m+; "7d" for 1m.
    """
    try:
        df = yf.Ticker(ticker).history(
            period=period, interval=interval, prepost=prepost, auto_adjust=False,
        )
    except Exception:
        return pd.DataFrame()
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.reset_index()
    df.columns = [str(c).lower() for c in df.columns]
    if "datetime" in df.columns:
        df = df.rename(columns={"datetime": "ts"})
    elif "date" in df.columns:
        df = df.rename(columns={"date": "ts"})
    return df


def fetch_daily_bars(ticker: str, period: str = "120d") -> pd.DataFrame:
    """Daily OHLCV bars (used for swing signals + ATR baseline)."""
    try:
        df = yf.Ticker(ticker).history(period=period, interval="1d", auto_adjust=False)
    except Exception:
        return pd.DataFrame()
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.reset_index()
    df.columns = [str(c).lower() for c in df.columns]
    if "date" in df.columns:
        df = df.rename(columns={"date": "ts"})
    elif "datetime" in df.columns:
        df = df.rename(columns={"datetime": "ts"})
    return df


def fetch_quote_snapshot(tickers: Sequence[str], max_workers: int = 20) -> pd.DataFrame:
    """Last price + prev close + day volume for many tickers in parallel.

    Uses yfinance `fast_info` for speed. Returns DataFrame with columns:
      ticker, price, prev_close, change_pct, day_volume, avg_volume_10d
    """
    if not tickers:
        return pd.DataFrame()

    def _one(t: str) -> dict | None:
        try:
            fi = yf.Ticker(t).fast_info
            price = float(fi.get("lastPrice") or fi.get("last_price") or 0) or None
            prev = float(fi.get("previousClose") or fi.get("regular_market_previous_close") or 0) or None
            vol = int(fi.get("lastVolume") or fi.get("last_volume") or 0) or None
            avgv = int(fi.get("tenDayAverageVolume") or fi.get("ten_day_average_volume") or 0) or None
            change_pct = ((price - prev) / prev * 100) if (price and prev) else None
            return {
                "ticker": t, "price": price, "prev_close": prev,
                "change_pct": change_pct, "day_volume": vol, "avg_volume_10d": avgv,
            }
        except Exception:
            return None

    rows: list[dict] = []
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        for fut in as_completed([ex.submit(_one, t) for t in tickers]):
            r = fut.result()
            if r:
                rows.append(r)
    return pd.DataFrame(rows)


def fetch_premarket(ticker: str) -> pd.DataFrame:
    """1-minute bars filtered to 04:00–09:30 ET on the most recent trading day."""
    df = fetch_intraday_bars(ticker, interval="1m", period="2d", prepost=True)
    if df.empty:
        return df
    df["ts"] = pd.to_datetime(df["ts"], utc=True).dt.tz_convert("America/New_York")
    today_or_prev = df["ts"].dt.date.max()
    mask = (
        (df["ts"].dt.date == today_or_prev)
        & (df["ts"].dt.time >= dt.time(4, 0))
        & (df["ts"].dt.time < dt.time(9, 30))
    )
    return df[mask].reset_index(drop=True)


# ---------- Earnings calendar (Finnhub) ----------

def fetch_earnings_calendar(days: int = 7) -> pd.DataFrame:
    """Finnhub earnings calendar for the next `days` days. Returns ticker/date/hour/eps."""
    key = _get_secret("FINNHUB_API_KEY")
    if not key:
        return pd.DataFrame()
    today = dt.date.today()
    end = today + dt.timedelta(days=days)
    try:
        r = requests.get(
            "https://finnhub.io/api/v1/calendar/earnings",
            params={"from": today.isoformat(), "to": end.isoformat(), "token": key},
            timeout=15,
        )
        r.raise_for_status()
        items = r.json().get("earningsCalendar") or []
    except Exception:
        return pd.DataFrame()
    return pd.DataFrame(items)


# ---------- Options ----------

def fetch_options_chain(ticker: str, expiration: str | None = None) -> dict:
    """yfinance options chain. Returns {expirations, calls, puts}.

    If `expiration` is None, picks the nearest expiry.
    """
    try:
        tk = yf.Ticker(ticker)
        exps = list(tk.options or [])
        if not exps:
            return {"expirations": [], "calls": pd.DataFrame(), "puts": pd.DataFrame()}
        exp = expiration or exps[0]
        chain = tk.option_chain(exp)
        return {
            "expirations": exps,
            "expiration": exp,
            "calls": chain.calls.rename(columns=str.lower),
            "puts": chain.puts.rename(columns=str.lower),
        }
    except Exception:
        return {"expirations": [], "calls": pd.DataFrame(), "puts": pd.DataFrame()}


def fetch_options_tradier(ticker: str, expiration: str | None = None) -> dict:
    """Tradier sandbox options chain (greeks included). Falls back to yfinance if no key."""
    token = _get_secret("TRADIER_TOKEN")
    if not token:
        return fetch_options_chain(ticker, expiration)
    base = "https://sandbox.tradier.com/v1/markets/options"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    try:
        r = requests.get(
            f"{base}/expirations",
            headers=headers,
            params={"symbol": ticker, "includeAllRoots": "true", "strikes": "false"},
            timeout=15,
        )
        r.raise_for_status()
        exps = r.json().get("expirations", {}).get("date") or []
        if isinstance(exps, str):
            exps = [exps]
        if not exps:
            return {"expirations": [], "calls": pd.DataFrame(), "puts": pd.DataFrame()}
        exp = expiration or exps[0]
        r2 = requests.get(
            f"{base}/chains",
            headers=headers,
            params={"symbol": ticker, "expiration": exp, "greeks": "true"},
            timeout=15,
        )
        r2.raise_for_status()
        opts = r2.json().get("options", {}).get("option") or []
        if not opts:
            return {"expirations": exps, "expiration": exp, "calls": pd.DataFrame(), "puts": pd.DataFrame()}
        df = pd.DataFrame(opts)
        return {
            "expirations": exps,
            "expiration": exp,
            "calls": df[df["option_type"] == "call"].reset_index(drop=True),
            "puts": df[df["option_type"] == "put"].reset_index(drop=True),
        }
    except Exception:
        return fetch_options_chain(ticker, expiration)


# ---------- Bulk helpers used by orchestrator ----------

def fetch_bars_bulk(
    tickers: Sequence[str],
    interval: str = "5m",
    period: str = "5d",
    max_workers: int = 10,
) -> dict[str, pd.DataFrame]:
    """Parallel bar fetch. Returns {ticker: df}. Empty dfs included for failures."""
    out: dict[str, pd.DataFrame] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futures = {ex.submit(fetch_intraday_bars, t, interval, period): t for t in tickers}
        for fut in as_completed(futures):
            t = futures[fut]
            try:
                out[t] = fut.result()
            except Exception:
                out[t] = pd.DataFrame()
    return out


@lru_cache(maxsize=1)
def _vader_warmup() -> None:
    """Touch the VADER analyzer once so first scan doesn't pay download latency."""
    try:
        from src.sentiment import _get_analyzer  # type: ignore
        _get_analyzer()
    except Exception:
        pass
