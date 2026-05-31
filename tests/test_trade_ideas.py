"""Tests for trade idea construction and ranking."""
from __future__ import annotations

import numpy as np
import pandas as pd

from src import trade_ideas


def _bars_with_atr(close: float = 100.0, atr_val: float = 2.0) -> pd.DataFrame:
    return pd.DataFrame({
        "ts": pd.date_range("2025-01-02 09:30", periods=2, freq="5min", tz="America/New_York"),
        "open": [close, close], "high": [close + 1, close + 1],
        "low": [close - 1, close - 1], "close": [close, close],
        "volume": [100_000, 100_000], "atr": [atr_val, atr_val],
    })


def test_long_idea_math():
    bars = _bars_with_atr(close=100, atr_val=2)
    agg = {"long_score": 70, "short_score": 10, "signal_count": 3,
           "signal_tags": "a,b,c", "heat_score": 80}
    idea = trade_ideas.build_trade_idea("X", bars, agg, account_size=25_000, risk_pct=1.0)
    assert idea is not None
    assert idea["direction"] == "long"
    # stop = 100 - 1.5*2 = 97 ; target = 100 + 2*3 = 106
    assert idea["stop"] == 97.0
    assert idea["target"] == 106.0
    # shares = floor(250 / 3) = 83
    assert idea["shares"] == 83
    assert idea["tier"] == "A"
    assert idea["dollar_risk"] <= 25_000 * 0.01 + 0.01


def test_short_idea_math():
    bars = _bars_with_atr(close=50, atr_val=1)
    agg = {"long_score": 5, "short_score": 60, "signal_count": 2,
           "signal_tags": "x,y", "heat_score": 65}
    idea = trade_ideas.build_trade_idea("Y", bars, agg)
    assert idea["direction"] == "short"
    # stop = 50 + 1.5*1 = 51.5 ; target = 50 - 2*1.5 = 47
    assert idea["stop"] == 51.5
    assert idea["target"] == 47.0
    assert idea["tier"] == "B"


def test_zero_atr_returns_none():
    bars = _bars_with_atr(atr_val=0)
    agg = {"long_score": 10, "short_score": 5, "signal_count": 1, "signal_tags": "a", "heat_score": 15}
    assert trade_ideas.build_trade_idea("X", bars, agg) is None


def test_rank_ideas_prefers_tier_a_with_higher_heat():
    a = {"ticker": "A", "tier": "A", "heat_score": 80}
    b = {"ticker": "B", "tier": "B", "heat_score": 90}
    c = {"ticker": "C", "tier": "C", "heat_score": 100}
    ranked = trade_ideas.rank_ideas([c, b, a])
    assert [r["ticker"] for r in ranked][0] == "A"  # 80*1.0 = 80 > 90*0.7 = 63 > 100*0.4 = 40
