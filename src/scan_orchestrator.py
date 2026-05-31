"""Scan orchestrator: runs scanners, builds trade ideas, persists to SQLite.

Two cadences:
  - fast (60s):  Liquid universe (~300), all scanners.
  - slow (5min): All US-listed (~6000) via cheap pre-filter -> narrow -> full scan.

Background thread: started lazily on first scan request. Pruning of old rows
happens on each tick.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import threading
import time
from typing import Any

import pandas as pd

from src import signals, trade_ideas
from src.data_fetcher import (
    fetch_bars_bulk,
    fetch_earnings_calendar,
    fetch_news,
    fetch_quote_snapshot,
)
from src.market_clock import MarketStatus, now_status
from src.universe import LIQUID, get_all_us_listed, get_universe


_DB_LOCK = threading.Lock()
_THREAD: threading.Thread | None = None
_LAST_FAST = 0.0
_LAST_SLOW = 0.0
_FAST_INTERVAL = 60      # seconds
_SLOW_INTERVAL = 5 * 60  # seconds
_PRUNE_AGE = 24 * 3600   # seconds


def _data_dir() -> str:
    return os.environ.get("STT_DATA_DIR", os.path.join(os.path.dirname(__file__), "..", "data"))


def _db_path() -> str:
    d = _data_dir()
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "state.db")


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_db_path(), timeout=30, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db() -> None:
    with _DB_LOCK, _conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS scans (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          ts TEXT NOT NULL,
          universe TEXT NOT NULL,
          scanner TEXT NOT NULL,
          ticker TEXT NOT NULL,
          strength REAL NOT NULL,
          direction TEXT NOT NULL,
          details_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_scans_ts ON scans(ts);
        CREATE INDEX IF NOT EXISTS idx_scans_ticker_ts ON scans(ticker, ts);

        CREATE TABLE IF NOT EXISTS ideas (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          ts TEXT NOT NULL,
          ticker TEXT NOT NULL,
          mode TEXT NOT NULL,
          direction TEXT NOT NULL,
          entry REAL, stop REAL, target REAL,
          shares INTEGER, dollar_risk REAL, dollar_gain REAL,
          tier TEXT NOT NULL,
          heat_score REAL NOT NULL,
          signal_tags TEXT NOT NULL,
          payload_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ideas_ts ON ideas(ts);
        CREATE INDEX IF NOT EXISTS idx_ideas_ticker_ts ON ideas(ticker, ts);

        CREATE TABLE IF NOT EXISTS aggregated (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          ts TEXT NOT NULL,
          universe TEXT NOT NULL,
          mode TEXT NOT NULL,
          ticker TEXT NOT NULL,
          heat_score REAL,
          long_score REAL,
          short_score REAL,
          signal_count INTEGER,
          signal_tags TEXT,
          details_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_agg_ts ON aggregated(ts);
        """)


def _prune() -> None:
    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=_PRUNE_AGE)).isoformat()
    with _DB_LOCK, _conn() as c:
        c.execute("DELETE FROM scans WHERE ts < ?", (cutoff,))
        c.execute("DELETE FROM ideas WHERE ts < ?", (cutoff,))
        c.execute("DELETE FROM aggregated WHERE ts < ?", (cutoff,))


# ============================================================
# Core scan routine
# ============================================================

def _enrich_bars(bars_map: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    return {t: signals.compute_indicators(df) for t, df in bars_map.items() if df is not None and not df.empty}


def run_scan(
    universe_name: str,
    tickers: list[str],
    mode: str = "intraday",
    bar_interval: str | None = None,
    bar_period: str | None = None,
    enabled_scanners: set[str] | None = None,
    news_lookback_days: int = 1,
    fetch_news_for_top: int = 50,
) -> dict[str, Any]:
    """Run the full scanner pipeline against a ticker list.

    Returns:
        {
          "ts": iso,
          "universe": str,
          "mode": str,
          "aggregated": DataFrame,
          "ideas": list[dict],
          "scanner_outputs": dict[name, DataFrame],
        }
    """
    if not tickers:
        return {"aggregated": pd.DataFrame(), "ideas": [], "scanner_outputs": {}}

    enabled = enabled_scanners or {
        "unusual_volume", "gappers", "premarket_movers", "rsi_extremes",
        "macd_cross", "bollinger_squeeze", "atr_leaders", "vwap_reclaim",
        "news_spike", "earnings_soon",
    }

    if bar_interval is None:
        bar_interval = "5m" if mode == "intraday" else "1d"
    if bar_period is None:
        bar_period = "5d" if mode == "intraday" else "120d"

    # 1. Quote snapshot (cheap, also drives gappers + premarket scanners)
    quotes = fetch_quote_snapshot(tickers)

    # 2. Intraday/daily bars
    bars_raw = fetch_bars_bulk(tickers, interval=bar_interval, period=bar_period, max_workers=10)
    bars_map = _enrich_bars(bars_raw)

    # 3. Run scanners
    outputs: dict[str, pd.DataFrame] = {}
    if "unusual_volume" in enabled:
        outputs["unusual_volume"] = signals.scan_unusual_volume(bars_map)
    if "gappers" in enabled:
        outputs["gappers"] = signals.scan_gappers(quotes)
    if "premarket_movers" in enabled:
        outputs["premarket_movers"] = signals.scan_premarket_movers(quotes)
    if "rsi_extremes" in enabled:
        outputs["rsi_extremes"] = signals.scan_rsi_extremes(bars_map)
    if "macd_cross" in enabled:
        outputs["macd_cross"] = signals.scan_macd_cross(bars_map)
    if "bollinger_squeeze" in enabled:
        outputs["bollinger_squeeze"] = signals.scan_bollinger_squeeze(bars_map)
    if "atr_leaders" in enabled:
        outputs["atr_leaders"] = signals.scan_atr_leaders(bars_map, top_n=min(50, len(bars_map)))
    if "vwap_reclaim" in enabled:
        outputs["vwap_reclaim"] = signals.scan_vwap_reclaim(bars_map)

    # 4. Aggregate so far (so we know which tickers to enrich with news)
    agg_initial = signals.aggregate_signals(list(outputs.values()))

    # 5. News spike (only top N tickers by heat — news fetch is expensive)
    if "news_spike" in enabled and not agg_initial.empty:
        top_tickers = agg_initial.head(fetch_news_for_top)["ticker"].tolist()
        news_map = {t: fetch_news(t, days=news_lookback_days) for t in top_tickers}
        outputs["news_spike"] = signals.scan_news_spike(news_map)

    # 6. Earnings calendar
    if "earnings_soon" in enabled:
        earnings_df = fetch_earnings_calendar(days=7)
        outputs["earnings_soon"] = signals.scan_earnings_today(earnings_df, universe=tickers)

    # 7. Final aggregation
    agg = signals.aggregate_signals(list(outputs.values()))

    # 8. Trade ideas for top hits with bars available
    ideas: list[dict] = []
    for _, row in agg.head(50).iterrows():
        tkr = row["ticker"]
        bars = bars_map.get(tkr)
        idea = trade_ideas.build_trade_idea(tkr, bars, row.to_dict(), mode=mode)
        if idea:
            ideas.append(idea)
    ideas = trade_ideas.rank_ideas(ideas)

    payload = {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "universe": universe_name,
        "mode": mode,
        "aggregated": agg,
        "ideas": ideas,
        "scanner_outputs": outputs,
    }
    _persist(payload)
    _prune()
    return payload


def _persist(scan_result: dict[str, Any]) -> None:
    ts = scan_result["ts"]
    universe = scan_result["universe"]
    mode = scan_result["mode"]
    with _DB_LOCK, _conn() as c:
        # Per-scanner rows
        for scanner_name, df in scan_result["scanner_outputs"].items():
            if df is None or df.empty:
                continue
            rows = [
                (ts, universe, scanner_name, r["ticker"], float(r["strength"]),
                 r["direction"], json.dumps(r["details"]))
                for _, r in df.iterrows()
            ]
            c.executemany(
                "INSERT INTO scans (ts, universe, scanner, ticker, strength, direction, details_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        # Aggregated
        agg = scan_result["aggregated"]
        if not agg.empty:
            rows = [
                (ts, universe, mode, r["ticker"], float(r["heat_score"]),
                 float(r["long_score"]), float(r["short_score"]),
                 int(r["signal_count"]), r["signal_tags"], json.dumps(r.get("details", []), default=str))
                for _, r in agg.iterrows()
            ]
            c.executemany(
                "INSERT INTO aggregated (ts, universe, mode, ticker, heat_score, long_score, short_score, "
                "signal_count, signal_tags, details_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        # Ideas
        for idea in scan_result["ideas"]:
            c.execute(
                "INSERT INTO ideas (ts, ticker, mode, direction, entry, stop, target, shares, "
                "dollar_risk, dollar_gain, tier, heat_score, signal_tags, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ts, idea["ticker"], idea["mode"], idea["direction"],
                 idea["entry"], idea["stop"], idea["target"],
                 idea["shares"], idea["dollar_risk"], idea["dollar_gain"],
                 idea["tier"], idea["heat_score"], idea["signal_tags"],
                 json.dumps(idea)),
            )


# ============================================================
# Read helpers (used by Streamlit + REST + MCP)
# ============================================================

def latest_aggregated(universe: str | None = None, limit: int = 100) -> pd.DataFrame:
    init_db()
    with _DB_LOCK, _conn() as c:
        q = "SELECT ticker, heat_score, long_score, short_score, signal_count, signal_tags, ts, universe, mode " \
            "FROM aggregated WHERE ts = (SELECT MAX(ts) FROM aggregated"
        params: tuple = ()
        if universe:
            q += " WHERE universe = ?)"
            params = (universe,)
        else:
            q += ")"
        q += " ORDER BY heat_score DESC LIMIT ?"
        params = (*params, limit)
        rows = c.execute(q, params).fetchall()
        cols = ["ticker", "heat_score", "long_score", "short_score", "signal_count",
                "signal_tags", "ts", "universe", "mode"]
        return pd.DataFrame(rows, columns=cols)


def latest_ideas(tier: str | None = None, mode: str | None = None, limit: int = 20) -> list[dict]:
    init_db()
    with _DB_LOCK, _conn() as c:
        q = "SELECT payload_json FROM ideas WHERE ts = (SELECT MAX(ts) FROM ideas"
        conds, params = [], []
        if mode:
            conds.append("mode = ?")
            params.append(mode)
        if tier:
            conds.append("tier = ?")
            params.append(tier)
        if conds:
            q += " WHERE " + " AND ".join(conds) + ")"
        else:
            q += ")"
        if conds:
            q += " AND " + " AND ".join(conds)
        q += " ORDER BY heat_score DESC LIMIT ?"
        params = [*params, *params, limit] if conds else [limit]
        rows = c.execute(q, params).fetchall()
        return [json.loads(r[0]) for r in rows]


def latest_scanner_hits(scanner: str, limit: int = 100) -> pd.DataFrame:
    init_db()
    with _DB_LOCK, _conn() as c:
        rows = c.execute(
            "SELECT ticker, strength, direction, details_json, ts FROM scans "
            "WHERE scanner = ? AND ts = (SELECT MAX(ts) FROM scans WHERE scanner = ?) "
            "ORDER BY strength DESC LIMIT ?",
            (scanner, scanner, limit),
        ).fetchall()
        return pd.DataFrame(rows, columns=["ticker", "strength", "direction", "details", "ts"])


# ============================================================
# Background tick loop
# ============================================================

def tick(force: bool = False, mode: str = "intraday") -> dict | None:
    """One scheduler tick. Runs fast/slow scans if their interval has elapsed.

    Returns the most recent fast-cadence scan payload (or None if neither ran).
    """
    global _LAST_FAST, _LAST_SLOW
    init_db()
    now = time.time()
    status = now_status()

    # Don't auto-run when market fully closed unless forced
    if status == MarketStatus.CLOSED and not force:
        return None

    result = None
    if force or (now - _LAST_FAST) >= _FAST_INTERVAL:
        liquid = LIQUID
        result = run_scan("liquid", liquid, mode=mode)
        _LAST_FAST = now

    if (now - _LAST_SLOW) >= _SLOW_INTERVAL:
        # Cheap pre-filter on All US-listed: quote snapshot, narrow to candidates
        all_t = get_all_us_listed()
        if all_t:
            qs = fetch_quote_snapshot(all_t[:1500])  # cap per-tick to respect rate limits
            if not qs.empty:
                candidates = qs[
                    (qs["price"].fillna(0) > 1)
                    & (qs["day_volume"].fillna(0) > 100_000)
                    & (qs["change_pct"].fillna(0).abs() >= 1.5)
                ].sort_values("day_volume", ascending=False).head(500)
                run_scan("all", candidates["ticker"].tolist(), mode=mode)
        _LAST_SLOW = now

    return result


def start_background_loop(interval: int = 60) -> None:
    """Start the background tick loop (idempotent)."""
    global _THREAD
    if _THREAD and _THREAD.is_alive():
        return

    def _loop():
        while True:
            try:
                tick()
            except Exception as e:  # noqa: BLE001
                print(f"[scan_orchestrator] tick error: {e}")
            time.sleep(interval)

    _THREAD = threading.Thread(target=_loop, name="stt-scan-loop", daemon=True)
    _THREAD.start()
