"""Ticker universes for the short-term scanner.

Modes:
  - "Liquid"        ~300 hand-picked liquid US large/mid caps + ETFs (for 60s fast cadence)
  - "S&P 500"       full S&P 500 constituents (pulled from Wikipedia, cached)
  - "All US-listed" ~6000 common stocks + ETFs from NASDAQ/NYSE listing CSVs (cached 24h)
  - "Watchlist"     user-provided tickers
"""
from __future__ import annotations

import io
import time
from functools import lru_cache

import pandas as pd
import requests


# ---------- Liquid universe (curated for fast cadence) ----------
# Same large/mid caps that work well in the long-term recommender, biased
# toward liquid names + popular ETFs + leveraged products.
LIQUID: list[str] = sorted(set([
    # Mega-cap tech
    "AAPL", "MSFT", "NVDA", "GOOGL", "GOOG", "AMZN", "META", "TSLA", "AVGO", "ORCL",
    # Tech mid/large
    "AMD", "INTC", "QCOM", "TXN", "CRM", "ADBE", "NOW", "INTU", "PLTR", "PANW",
    "CRWD", "SNOW", "DDOG", "NET", "MDB", "TEAM", "SHOP", "MU", "LRCX", "AMAT",
    "KLAC", "ADI", "MRVL", "ON", "MCHP", "FTNT", "DOCU", "OKTA", "TWLO", "SQ",
    "PYPL", "COIN", "RBLX", "U", "PATH",
    # Comm services
    "DIS", "NFLX", "T", "VZ", "TMUS", "CMCSA", "EA", "TTWO", "WBD", "PINS",
    "SNAP", "ROKU", "SPOT", "UBER", "LYFT", "ABNB",
    # Consumer disc
    "HD", "NKE", "MCD", "LOW", "SBUX", "TGT", "BKNG", "TJX", "DPZ", "CMG",
    "MAR", "F", "GM", "RIVN", "LCID", "BBY", "LULU", "ROST", "ORLY", "AZO",
    # Consumer staples
    "PG", "KO", "COST", "WMT", "PEP", "MDLZ", "CL", "MO", "PM", "MNST",
    # Financials
    "JPM", "BAC", "V", "MA", "BRK-B", "GS", "MS", "WFC", "C", "AXP",
    "BLK", "SCHW", "SPGI", "ICE", "CME", "COF", "PYPL",
    # Health care
    "JNJ", "UNH", "LLY", "PFE", "ABBV", "MRK", "TMO", "ABT", "DHR", "ISRG",
    "AMGN", "GILD", "BMY", "VRTX", "REGN", "MRNA", "CVS",
    # Industrials
    "CAT", "HON", "UNP", "RTX", "BA", "GE", "LMT", "DE", "MMM", "FDX",
    "UPS", "CSX",
    # Energy
    "XOM", "CVX", "COP", "SLB", "EOG", "OXY", "MPC", "VLO", "HAL",
    # Materials / Utilities / REITs
    "LIN", "FCX", "NEE", "DUK", "SO", "AMT", "PLD", "O", "SPG",
    # Popular ADRs
    "TSM", "BABA", "ASML", "NVO", "TM", "SONY", "SHEL", "BP", "AZN", "SAP",
    "PDD", "JD", "NIO", "HSBC", "MELI", "SE", "STLA", "RACE",
    # Broad ETFs
    "SPY", "VOO", "IVV", "VTI", "QQQ", "QQQM", "DIA", "IWM", "IJH",
    "XLK", "XLF", "XLV", "XLE", "XLY", "XLP", "XLI", "XLU", "XLB", "XLRE", "XLC",
    "VXUS", "VEA", "VWO", "EFA", "EEM", "SMH", "SOXX", "ARKK", "SCHD", "DGRO",
    # Bonds (volatility / safe-haven trades)
    "BND", "AGG", "TLT", "IEF", "HYG", "LQD",
    # Commodities
    "GLD", "SLV", "USO", "UNG", "DBC",
    # Leveraged / inverse — heavy short-term flow
    "TQQQ", "SQQQ", "UPRO", "SPXL", "SPXU", "UDOW", "SDOW", "TNA", "TZA",
    "SOXL", "SOXS", "TECL", "TECS", "FAS", "FAZ", "LABU", "LABD",
    "ERX", "ERY", "NUGT", "DUST", "BOIL", "KOLD", "UCO", "SCO", "UVXY", "SVXY",
    "TMF", "TMV",
    # Single-stock leveraged
    "TSLL", "TSLZ", "NVDL", "NVDS", "AAPU", "AAPD", "MSFU", "MSFD",
    "AMZU", "AMZD", "METU", "BRKU", "CONL",
]))


# ---------- S&P 500 ----------

_SP500_CACHE: dict = {"ts": 0.0, "data": []}


def get_sp500() -> list[str]:
    """Fetch S&P 500 constituents from Wikipedia, cached 24h."""
    if _SP500_CACHE["data"] and (time.time() - _SP500_CACHE["ts"] < 86400):
        return _SP500_CACHE["data"]
    try:
        url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
        tables = pd.read_html(url)
        df = tables[0]
        tickers = sorted(df["Symbol"].astype(str).str.replace(".", "-", regex=False).tolist())
        _SP500_CACHE.update({"ts": time.time(), "data": tickers})
        return tickers
    except Exception:
        return LIQUID  # safe fallback


# ---------- All US-listed (NASDAQ-published listing files) ----------

_ALL_CACHE: dict = {"ts": 0.0, "data": []}

_NASDAQ_LISTED = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
_OTHER_LISTED = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"


def get_all_us_listed() -> list[str]:
    """All NASDAQ + NYSE + AMEX listed common stocks & ETFs.

    Excludes test issues, ETPs flagged as derivatives by the listing files where
    possible. Cached 24h. Returns ~6000 tickers.
    """
    if _ALL_CACHE["data"] and (time.time() - _ALL_CACHE["ts"] < 86400):
        return _ALL_CACHE["data"]

    out: set[str] = set()
    try:
        r = requests.get(_NASDAQ_LISTED, timeout=20)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text), sep="|")
        df = df[df["Test Issue"] == "N"]
        out.update(df["Symbol"].astype(str).tolist())
    except Exception:
        pass

    try:
        r = requests.get(_OTHER_LISTED, timeout=20)
        r.raise_for_status()
        df = pd.read_csv(io.StringIO(r.text), sep="|")
        df = df[df["Test Issue"] == "N"]
        out.update(df["ACT Symbol"].astype(str).tolist())
    except Exception:
        pass

    # Drop trailing file footer (e.g., "File Creation Time:...") and obvious junk
    cleaned = [
        t.replace(".", "-")  # normalize class-share separator for yfinance
        for t in out
        if t and "File Creation Time" not in t and not t.endswith("$")
    ]
    cleaned = sorted(set(cleaned))
    if not cleaned:
        cleaned = LIQUID  # fallback if listing servers down
    _ALL_CACHE.update({"ts": time.time(), "data": cleaned})
    return cleaned


# ---------- Public API ----------

@lru_cache(maxsize=8)
def get_universe(mode: str = "Liquid", watchlist: tuple[str, ...] = ()) -> list[str]:
    """Return tickers for the selected universe mode.

    Modes: "Liquid" | "S&P 500" | "All US-listed" | "Watchlist"
    For "Watchlist" mode, pass the user's tickers as a tuple.
    """
    if mode == "S&P 500":
        return get_sp500()
    if mode == "All US-listed":
        return get_all_us_listed()
    if mode == "Watchlist":
        return [t.strip().upper() for t in watchlist if t.strip()]
    return LIQUID
