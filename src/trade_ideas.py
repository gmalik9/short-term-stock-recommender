"""Trade idea generator.

Inputs:
  - ticker
  - bars (DataFrame with indicators; must include `atr` and `close`)
  - aggregated signals row (from `signals.aggregate_signals`)
  - account_size, risk_pct
  - mode: "intraday" | "swing"

Output:
  TradeIdea dict with entry, stop, target, shares, dollar risk/gain, R:R, tier.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any

import pandas as pd


DEFAULT_ATR_MULT = 1.5
DEFAULT_RR = 2.0


def _tier(signal_count: int) -> str:
    if signal_count >= 3:
        return "A"
    if signal_count >= 2:
        return "B"
    return "C"


def _direction(agg_row: dict) -> str:
    long_s = float(agg_row.get("long_score", 0) or 0)
    short_s = float(agg_row.get("short_score", 0) or 0)
    if long_s >= short_s:
        return "long"
    return "short"


def build_trade_idea(
    ticker: str,
    bars: pd.DataFrame,
    agg_row: dict,
    account_size: float = 25_000.0,
    risk_pct: float = 1.0,
    mode: str = "intraday",
    atr_mult: float = DEFAULT_ATR_MULT,
    rr: float = DEFAULT_RR,
) -> dict[str, Any] | None:
    """Build a single trade idea. Returns None if data is insufficient."""
    if bars is None or bars.empty:
        return None
    if "atr" not in bars.columns or "close" not in bars.columns:
        return None
    last = bars.iloc[-1]
    entry = float(last["close"])
    a = last["atr"]
    if pd.isna(a) or a <= 0 or entry <= 0:
        return None
    a = float(a)
    direction = _direction(agg_row)

    if direction == "long":
        stop = entry - atr_mult * a
        risk_per_share = entry - stop
        target = entry + rr * risk_per_share
    else:
        stop = entry + atr_mult * a
        risk_per_share = stop - entry
        target = entry - rr * risk_per_share

    if risk_per_share <= 0:
        return None

    dollar_risk_budget = account_size * (risk_pct / 100.0)
    shares = int(math.floor(dollar_risk_budget / risk_per_share))
    if shares <= 0:
        shares = 0

    dollar_risk = round(shares * risk_per_share, 2)
    dollar_gain = round(shares * rr * risk_per_share, 2)
    notional = round(shares * entry, 2)

    return {
        "ticker": ticker,
        "mode": mode,
        "direction": direction,
        "entry": round(entry, 4),
        "stop": round(stop, 4),
        "target": round(target, 4),
        "atr": round(a, 4),
        "atr_mult": atr_mult,
        "risk_per_share": round(risk_per_share, 4),
        "shares": shares,
        "notional": notional,
        "dollar_risk": dollar_risk,
        "dollar_gain": dollar_gain,
        "rr": rr,
        "tier": _tier(int(agg_row.get("signal_count", 0))),
        "heat_score": float(agg_row.get("heat_score", 0) or 0),
        "signal_tags": agg_row.get("signal_tags", ""),
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


def rank_ideas(ideas: list[dict], top_n: int | None = None) -> list[dict]:
    """Rank by heat_score × tier weight. Optionally truncate."""
    tier_w = {"A": 1.0, "B": 0.7, "C": 0.4}
    ranked = sorted(
        [i for i in ideas if i is not None],
        key=lambda x: x["heat_score"] * tier_w.get(x["tier"], 0.4),
        reverse=True,
    )
    return ranked[:top_n] if top_n else ranked
