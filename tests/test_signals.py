"""Tests for indicators, scanners, and aggregation."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from src import signals


def _make_bars(n: int = 100, start_price: float = 100.0, seed: int = 1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    closes = start_price + np.cumsum(rng.normal(0, 1, n))
    highs = closes + rng.uniform(0.1, 1.0, n)
    lows = closes - rng.uniform(0.1, 1.0, n)
    opens = closes + rng.normal(0, 0.3, n)
    vols = rng.integers(50_000, 500_000, n)
    ts = pd.date_range("2025-01-02 09:30", periods=n, freq="5min", tz="America/New_York")
    return pd.DataFrame({
        "ts": ts, "open": opens, "high": highs, "low": lows,
        "close": closes, "volume": vols,
    })


# ---------- Indicators ----------

def test_rsi_range():
    bars = _make_bars(200)
    r = signals.rsi(bars["close"])
    valid = r.dropna()
    assert ((valid >= 0) & (valid <= 100)).all()


def test_macd_cols():
    bars = _make_bars(100)
    m = signals.macd(bars["close"])
    assert set(m.columns) == {"macd", "signal", "hist"}


def test_bollinger_ordering():
    bars = _make_bars(60)
    b = signals.bollinger(bars["close"])
    valid = b.dropna()
    assert (valid["bb_upper"] >= valid["bb_mid"]).all()
    assert (valid["bb_lower"] <= valid["bb_mid"]).all()


def test_atr_non_negative():
    bars = _make_bars(100)
    a = signals.atr(bars["high"], bars["low"], bars["close"])
    assert (a.dropna() >= 0).all()


def test_vwap_present():
    bars = _make_bars(100)
    v = signals.vwap(bars)
    assert v.dropna().shape[0] > 0


def test_compute_indicators_columns():
    bars = _make_bars(220)
    out = signals.compute_indicators(bars)
    for col in ["rsi", "macd", "signal", "hist", "bb_upper", "bb_lower",
                "bb_width", "atr", "vwap", "sma_20", "sma_200", "vol_z"]:
        assert col in out.columns


# ---------- Scanners ----------

def test_scan_unusual_volume_triggers():
    bars = _make_bars(100)
    bars["volume"] = bars["volume"].astype("int64")
    bars.loc[bars.index[-1], "volume"] = int(bars["volume"].mean() * 20)  # spike
    enriched = signals.compute_indicators(bars)
    hits = signals.scan_unusual_volume({"TEST": enriched}, z_threshold=2.0)
    assert not hits.empty
    assert hits.iloc[0]["ticker"] == "TEST"


def test_scan_rsi_extremes_oversold():
    bars = _make_bars(100)
    # Force monotone decline so RSI saturates low
    bars["close"] = pd.Series(np.linspace(200, 50, len(bars)))
    enriched = signals.compute_indicators(bars)
    hits = signals.scan_rsi_extremes({"FALLING": enriched})
    assert not hits.empty
    assert hits.iloc[0]["direction"] == "long"


def test_scan_macd_cross_detects_flip():
    bars = _make_bars(80)
    enriched = signals.compute_indicators(bars)
    # Force last 2 hist values to a bullish cross
    enriched.loc[enriched.index[-2], "hist"] = -1.0
    enriched.loc[enriched.index[-1], "hist"] = 0.5
    hits = signals.scan_macd_cross({"X": enriched})
    assert not hits.empty
    assert hits.iloc[0]["signal_type"] == "macd_bull_cross"


def test_scan_gappers():
    qs = pd.DataFrame([
        {"ticker": "AAA", "price": 102, "prev_close": 100, "change_pct": 2.0,
         "day_volume": 1_000_000, "avg_volume_10d": 500_000},
        {"ticker": "BBB", "price": 100, "prev_close": 100, "change_pct": 0.1,
         "day_volume": 100_000, "avg_volume_10d": 100_000},
    ])
    hits = signals.scan_gappers(qs, min_gap_pct=1.5)
    assert set(hits["ticker"]) == {"AAA"}


def test_scan_atr_leaders_ranks():
    bars1 = _make_bars(100, seed=1)
    bars2 = _make_bars(100, seed=2)
    e1 = signals.compute_indicators(bars1)
    e2 = signals.compute_indicators(bars2)
    e1["atr_pct"] = 0.05
    e2["atr_pct"] = 0.10
    hits = signals.scan_atr_leaders({"A": e1, "B": e2}, top_n=2)
    assert list(hits["ticker"]) == ["B", "A"]


# ---------- Aggregation ----------

def test_aggregate_signals_combines_per_ticker():
    s1 = pd.DataFrame([signals._hit("AAA", "unusual_volume", 0.9, "long", {})])
    s2 = pd.DataFrame([signals._hit("AAA", "macd_bull_cross", 1.0, "long", {})])
    s3 = pd.DataFrame([signals._hit("BBB", "rsi_overbought", 0.8, "short", {})])
    agg = signals.aggregate_signals([s1, s2, s3])
    assert set(agg["ticker"]) == {"AAA", "BBB"}
    aaa = agg[agg["ticker"] == "AAA"].iloc[0]
    assert aaa["signal_count"] == 2
    assert aaa["heat_score"] > 0
    assert "unusual_volume" in aaa["signal_tags"]


def test_aggregate_empty_input():
    agg = signals.aggregate_signals([])
    assert agg.empty
    assert "heat_score" in agg.columns
