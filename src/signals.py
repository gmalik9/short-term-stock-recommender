"""Technical indicators + 11 scanners for short-term signal generation.

All functions are pure (no I/O). Pass in bars DataFrames from `data_fetcher`.
Scanner outputs have a uniform schema:
    DataFrame[ticker, signal_type, strength, direction, details, ts]

`strength` is normalized 0–1. `direction` is "long" | "short" | "neutral".
`details` is a free-form dict (JSON-serializable) with raw values.
"""
from __future__ import annotations

import datetime as dt
from typing import Iterable

import numpy as np
import pandas as pd

from src.market_clock import ET


# ============================================================
# Indicators (pure pandas/numpy)
# ============================================================

def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def macd(close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9) -> pd.DataFrame:
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    macd_line = ema_fast - ema_slow
    signal_line = macd_line.ewm(span=signal, adjust=False).mean()
    hist = macd_line - signal_line
    return pd.DataFrame({"macd": macd_line, "signal": signal_line, "hist": hist})


def bollinger(close: pd.Series, period: int = 20, num_std: float = 2.0) -> pd.DataFrame:
    middle = close.rolling(period).mean()
    std = close.rolling(period).std()
    upper = middle + num_std * std
    lower = middle - num_std * std
    width = (upper - lower) / middle
    return pd.DataFrame({"bb_mid": middle, "bb_upper": upper, "bb_lower": lower, "bb_width": width})


def atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low),
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False).mean()


def vwap(bars: pd.DataFrame) -> pd.Series:
    """Session VWAP. Resets each trading day. Requires `ts` column."""
    typical = (bars["high"] + bars["low"] + bars["close"]) / 3
    tpv = typical * bars["volume"]
    if "ts" not in bars.columns:
        cum_tpv = tpv.cumsum()
        cum_vol = bars["volume"].cumsum()
        return cum_tpv / cum_vol.replace(0, np.nan)
    ts = pd.to_datetime(bars["ts"], utc=True, errors="coerce").dt.tz_convert(ET)
    day = ts.dt.date
    cum_tpv = tpv.groupby(day).cumsum()
    cum_vol = bars["volume"].groupby(day).cumsum()
    return cum_tpv / cum_vol.replace(0, np.nan)


def volume_z(volume: pd.Series, window: int = 20) -> pd.Series:
    mean = volume.rolling(window).mean()
    std = volume.rolling(window).std()
    return (volume - mean) / std.replace(0, np.nan)


def compute_indicators(bars: pd.DataFrame) -> pd.DataFrame:
    """Add RSI/MACD/BB/ATR/VWAP/SMAs/vol_z columns to a bars DataFrame.

    Requires columns: ts, open, high, low, close, volume.
    """
    if bars is None or bars.empty:
        return bars
    out = bars.copy()
    close = out["close"]
    out["rsi"] = rsi(close)
    out = pd.concat([out, macd(close)], axis=1)
    out = pd.concat([out, bollinger(close)], axis=1)
    out["atr"] = atr(out["high"], out["low"], close)
    out["atr_pct"] = out["atr"] / close
    out["vwap"] = vwap(out)
    out["sma_20"] = close.rolling(20).mean()
    out["sma_50"] = close.rolling(50).mean()
    out["sma_200"] = close.rolling(200).mean()
    out["vol_z"] = volume_z(out["volume"])
    return out


# ============================================================
# Scanner helpers
# ============================================================

def _empty() -> pd.DataFrame:
    return pd.DataFrame(
        columns=["ticker", "signal_type", "strength", "direction", "details", "ts"]
    )


def _hit(ticker: str, signal_type: str, strength: float, direction: str, details: dict) -> dict:
    return {
        "ticker": ticker,
        "signal_type": signal_type,
        "strength": float(max(0.0, min(1.0, strength))),
        "direction": direction,
        "details": details,
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


# ============================================================
# Scanners — each takes bars_map={ticker: bars_df} (with indicators)
# ============================================================

def scan_unusual_volume(bars_map: dict[str, pd.DataFrame], z_threshold: float = 2.0) -> pd.DataFrame:
    """Volume z-score on the most recent bar exceeds threshold."""
    hits = []
    for tkr, df in bars_map.items():
        if df is None or df.empty or "vol_z" not in df.columns:
            continue
        z = df["vol_z"].iloc[-1]
        if pd.notna(z) and z >= z_threshold:
            strength = min(z / 5.0, 1.0)
            direction = "long" if df["close"].iloc[-1] >= df["close"].iloc[-2] else "short"
            hits.append(_hit(tkr, "unusual_volume", strength, direction,
                             {"vol_z": float(z), "volume": int(df["volume"].iloc[-1])}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_gappers(quote_snapshot: pd.DataFrame, min_gap_pct: float = 2.0) -> pd.DataFrame:
    """Open vs prev close gap. Uses quote_snapshot from data_fetcher."""
    if quote_snapshot is None or quote_snapshot.empty:
        return _empty()
    hits = []
    for _, row in quote_snapshot.iterrows():
        cp = row.get("change_pct")
        if pd.isna(cp):
            continue
        if abs(cp) >= min_gap_pct:
            direction = "long" if cp > 0 else "short"
            strength = min(abs(cp) / 10.0, 1.0)
            hits.append(_hit(row["ticker"], "gapper", strength, direction,
                             {"gap_pct": float(cp), "price": float(row["price"] or 0)}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_premarket_movers(quote_snapshot: pd.DataFrame, top_n: int = 30) -> pd.DataFrame:
    """Top % movers (proxy via current day change pct, before/at open)."""
    if quote_snapshot is None or quote_snapshot.empty:
        return _empty()
    df = quote_snapshot.dropna(subset=["change_pct"]).copy()
    df["abs_change"] = df["change_pct"].abs()
    df = df.sort_values("abs_change", ascending=False).head(top_n)
    hits = []
    for i, (_, row) in enumerate(df.iterrows()):
        cp = float(row["change_pct"])
        direction = "long" if cp > 0 else "short"
        strength = 1.0 - (i / max(top_n, 1))
        hits.append(_hit(row["ticker"], "premarket_mover", strength, direction,
                         {"change_pct": cp, "rank": i + 1}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_rsi_extremes(bars_map: dict[str, pd.DataFrame],
                      oversold: float = 30.0, overbought: float = 70.0) -> pd.DataFrame:
    hits = []
    for tkr, df in bars_map.items():
        if df is None or df.empty or "rsi" not in df.columns:
            continue
        r = df["rsi"].iloc[-1]
        if pd.isna(r):
            continue
        if r <= oversold:
            hits.append(_hit(tkr, "rsi_oversold", min((oversold - r) / oversold, 1.0),
                             "long", {"rsi": float(r)}))
        elif r >= overbought:
            hits.append(_hit(tkr, "rsi_overbought", min((r - overbought) / (100 - overbought), 1.0),
                             "short", {"rsi": float(r)}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_macd_cross(bars_map: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Signal-line crossover on the last completed bar."""
    hits = []
    for tkr, df in bars_map.items():
        if df is None or len(df) < 3 or "hist" not in df.columns:
            continue
        h_prev, h_now = df["hist"].iloc[-2], df["hist"].iloc[-1]
        if pd.isna(h_prev) or pd.isna(h_now):
            continue
        if h_prev < 0 <= h_now:
            hits.append(_hit(tkr, "macd_bull_cross", 1.0, "long",
                             {"hist_prev": float(h_prev), "hist_now": float(h_now)}))
        elif h_prev > 0 >= h_now:
            hits.append(_hit(tkr, "macd_bear_cross", 1.0, "short",
                             {"hist_prev": float(h_prev), "hist_now": float(h_now)}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_bollinger_squeeze(bars_map: dict[str, pd.DataFrame], lookback: int = 120) -> pd.DataFrame:
    """BB width at its lowest in `lookback` bars = squeeze (breakout setup)."""
    hits = []
    for tkr, df in bars_map.items():
        if df is None or len(df) < lookback or "bb_width" not in df.columns:
            continue
        w = df["bb_width"].dropna()
        if w.empty:
            continue
        recent = w.iloc[-lookback:]
        current = recent.iloc[-1]
        rank = (recent <= current).sum() / len(recent)  # percentile (1.0 = widest)
        if rank <= 0.05:  # bottom 5% — tight squeeze
            hits.append(_hit(tkr, "bollinger_squeeze", 1.0 - rank, "neutral",
                             {"bb_width": float(current), "percentile": float(rank)}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_atr_leaders(bars_map: dict[str, pd.DataFrame], top_n: int = 50) -> pd.DataFrame:
    """Top N by ATR% (most volatile). Direction neutral — for opportunity scan."""
    rows = []
    for tkr, df in bars_map.items():
        if df is None or df.empty or "atr_pct" not in df.columns:
            continue
        a = df["atr_pct"].iloc[-1]
        if pd.notna(a):
            rows.append((tkr, float(a)))
    if not rows:
        return _empty()
    rows.sort(key=lambda x: x[1], reverse=True)
    top = rows[:top_n]
    hits = []
    for i, (tkr, a) in enumerate(top):
        strength = 1.0 - (i / max(top_n, 1))
        hits.append(_hit(tkr, "atr_leader", strength, "neutral",
                         {"atr_pct": a, "rank": i + 1}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_vwap_reclaim(bars_map: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Price crossed back above VWAP (long) or rejected below (short)."""
    hits = []
    for tkr, df in bars_map.items():
        if df is None or len(df) < 3 or "vwap" not in df.columns:
            continue
        close = df["close"]
        v = df["vwap"]
        if pd.isna(v.iloc[-1]) or pd.isna(v.iloc[-2]):
            continue
        prev_above = close.iloc[-2] > v.iloc[-2]
        now_above = close.iloc[-1] > v.iloc[-1]
        if not prev_above and now_above:
            hits.append(_hit(tkr, "vwap_reclaim", 1.0, "long",
                             {"vwap": float(v.iloc[-1]), "close": float(close.iloc[-1])}))
        elif prev_above and not now_above:
            hits.append(_hit(tkr, "vwap_reject", 1.0, "short",
                             {"vwap": float(v.iloc[-1]), "close": float(close.iloc[-1])}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_news_spike(news_map: dict[str, list[dict]], delta_threshold: float = 0.3) -> pd.DataFrame:
    """VADER sentiment shift > threshold in last 2h vs prior 24h baseline."""
    from src.sentiment import score_article  # local import to avoid hard dep at module load
    hits = []
    now = dt.datetime.now(dt.timezone.utc)
    cutoff_recent = now - dt.timedelta(hours=2)
    cutoff_old = now - dt.timedelta(hours=24)
    for tkr, articles in news_map.items():
        if not articles:
            continue
        recent_scores, old_scores = [], []
        for art in articles:
            ts_raw = art.get("datetime") or art.get("ts")
            try:
                ts = pd.to_datetime(ts_raw, utc=True).to_pydatetime() if ts_raw else now
            except Exception:
                ts = now
            s = score_article(art)["score"]
            if ts >= cutoff_recent:
                recent_scores.append(s)
            elif ts >= cutoff_old:
                old_scores.append(s)
        if not recent_scores:
            continue
        recent_avg = sum(recent_scores) / len(recent_scores)
        old_avg = sum(old_scores) / len(old_scores) if old_scores else 0.0
        delta = recent_avg - old_avg
        if abs(delta) >= delta_threshold:
            direction = "long" if delta > 0 else "short"
            hits.append(_hit(tkr, "news_spike", min(abs(delta), 1.0), direction,
                             {"delta": float(delta), "recent_avg": float(recent_avg),
                              "n_recent": len(recent_scores)}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_earnings_today(earnings_df: pd.DataFrame, universe: Iterable[str] | None = None,
                        days_ahead: int = 2) -> pd.DataFrame:
    """Tickers with earnings in next `days_ahead` trading days."""
    if earnings_df is None or earnings_df.empty:
        return _empty()
    df = earnings_df.copy()
    if "date" not in df.columns or "symbol" not in df.columns:
        return _empty()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    cutoff = pd.Timestamp(dt.date.today() + dt.timedelta(days=days_ahead))
    df = df[df["date"] <= cutoff]
    if universe is not None:
        u = set(universe)
        df = df[df["symbol"].isin(u)]
    hits = []
    for _, row in df.iterrows():
        hits.append(_hit(row["symbol"], "earnings_soon", 1.0, "neutral",
                         {"date": row["date"].date().isoformat(),
                          "hour": str(row.get("hour", "")),
                          "eps_est": row.get("epsEstimate")}))
    return pd.DataFrame(hits) if hits else _empty()


def scan_options_oi_change(options_oi_map: dict[str, list[dict]],
                           min_change_pct: float = 20.0) -> pd.DataFrame:
    """Single-strike open-interest change exceeds threshold.

    `options_oi_map[ticker]` is a list of {strike, type, oi_today, oi_prev}.
    Caller is responsible for snapshotting daily OI (lives in scan_orchestrator).
    """
    hits = []
    for tkr, rows in options_oi_map.items():
        if not rows:
            continue
        for r in rows:
            prev = r.get("oi_prev") or 0
            today = r.get("oi_today") or 0
            if prev <= 0:
                continue
            pct = (today - prev) / prev * 100
            if abs(pct) >= min_change_pct:
                direction = "long" if (r.get("type") == "call" and pct > 0) or (r.get("type") == "put" and pct < 0) else "short"
                hits.append(_hit(tkr, "options_oi_change", min(abs(pct) / 100.0, 1.0),
                                 direction,
                                 {"strike": r.get("strike"), "type": r.get("type"),
                                  "oi_today": today, "oi_prev": prev, "change_pct": float(pct)}))
    return pd.DataFrame(hits) if hits else _empty()


# ============================================================
# Aggregation
# ============================================================

# Category weights for heat score (sum to 1.0)
_CATEGORY = {
    "unusual_volume": ("volume", 0.25),
    "gapper": ("volume", 0.25),
    "premarket_mover": ("volume", 0.25),
    "rsi_oversold": ("momentum", 0.25),
    "rsi_overbought": ("momentum", 0.25),
    "macd_bull_cross": ("momentum", 0.25),
    "macd_bear_cross": ("momentum", 0.25),
    "vwap_reclaim": ("momentum", 0.25),
    "vwap_reject": ("momentum", 0.25),
    "atr_leader": ("volatility", 0.20),
    "bollinger_squeeze": ("volatility", 0.20),
    "news_spike": ("catalyst", 0.25),
    "earnings_soon": ("catalyst", 0.25),
    "options_oi_change": ("options", 0.05),
}


def aggregate_signals(scanner_outputs: list[pd.DataFrame]) -> pd.DataFrame:
    """Merge per-scanner hits into one row per ticker with heat_score and tags."""
    rows = [d for d in scanner_outputs if d is not None and not d.empty]
    if not rows:
        return pd.DataFrame(columns=[
            "ticker", "heat_score", "signal_count", "signal_tags",
            "long_score", "short_score", "details",
        ])
    df = pd.concat(rows, ignore_index=True)

    def _bucket(group: pd.DataFrame) -> pd.Series:
        long_s = 0.0
        short_s = 0.0
        tags = []
        details = []
        for _, r in group.iterrows():
            cat_weight = _CATEGORY.get(r["signal_type"], ("other", 0.05))[1]
            contribution = r["strength"] * cat_weight * 100
            if r["direction"] == "long":
                long_s += contribution
            elif r["direction"] == "short":
                short_s += contribution
            else:
                long_s += contribution / 2
                short_s += contribution / 2
            tags.append(r["signal_type"])
            details.append({k: r[k] for k in ("signal_type", "strength", "direction", "details")})
        return pd.Series({
            "long_score": min(long_s, 100.0),
            "short_score": min(short_s, 100.0),
            "heat_score": min(long_s + short_s, 100.0),
            "signal_count": len(group),
            "signal_tags": ",".join(sorted(set(tags))),
            "details": details,
        })

    agg = df.groupby("ticker", as_index=False).apply(_bucket, include_groups=False).reset_index(drop=True)
    return agg.sort_values("heat_score", ascending=False).reset_index(drop=True)
