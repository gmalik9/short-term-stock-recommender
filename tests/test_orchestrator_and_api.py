"""Smoke tests for market clock + orchestrator persistence + API."""
from __future__ import annotations

import datetime as dt
import os
import tempfile

import pandas as pd
import pytest

from src import market_clock as mc
from src import scan_orchestrator as orch
from src import signals


# ---------- market_clock ----------

def test_status_payload_keys():
    p = mc.status_payload()
    for k in ["status", "now_et", "is_trading_day", "next_open_et", "seconds_until_next_open"]:
        assert k in p


def test_status_at_open_window():
    # Pick a known weekday (Tue 2025-04-08) at 10:00 ET
    d = dt.datetime(2025, 4, 8, 10, 0, tzinfo=mc.ET)
    assert mc.status_at(d) == mc.MarketStatus.OPEN


def test_holiday_is_closed():
    d = dt.datetime(2025, 7, 4, 12, 0, tzinfo=mc.ET)
    assert mc.status_at(d) == mc.MarketStatus.CLOSED


# ---------- orchestrator persistence ----------

def test_orchestrator_persist_and_read(tmp_path, monkeypatch):
    monkeypatch.setenv("STT_DATA_DIR", str(tmp_path))
    orch.init_db()

    # Fabricate a scan result
    s1 = pd.DataFrame([signals._hit("AAA", "unusual_volume", 0.9, "long", {"x": 1})])
    s2 = pd.DataFrame([signals._hit("AAA", "macd_bull_cross", 1.0, "long", {})])
    agg = signals.aggregate_signals([s1, s2])
    payload = {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        "universe": "test",
        "mode": "intraday",
        "aggregated": agg,
        "ideas": [{
            "ticker": "AAA", "mode": "intraday", "direction": "long",
            "entry": 100.0, "stop": 97.0, "target": 106.0,
            "shares": 80, "dollar_risk": 240.0, "dollar_gain": 480.0,
            "tier": "A", "heat_score": float(agg.iloc[0]["heat_score"]),
            "signal_tags": agg.iloc[0]["signal_tags"], "atr": 2.0, "rr": 2.0,
            "atr_mult": 1.5, "risk_per_share": 3.0, "notional": 8000.0,
            "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
        }],
        "scanner_outputs": {"unusual_volume": s1, "macd_cross": s2},
    }
    orch._persist(payload)

    agg_read = orch.latest_aggregated(universe="test")
    assert not agg_read.empty
    assert agg_read.iloc[0]["ticker"] == "AAA"

    ideas = orch.latest_ideas(mode="intraday")
    assert ideas and ideas[0]["ticker"] == "AAA"

    hits = orch.latest_scanner_hits("unusual_volume")
    assert not hits.empty


# ---------- API smoke ----------

def test_api_health_and_status(monkeypatch, tmp_path):
    monkeypatch.setenv("STT_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient
    from api.main import app
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["ok"] is True
    r = client.get("/market/status")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] in {"open", "pre-market", "after-hours", "closed"}


def test_api_universe_endpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("STT_DATA_DIR", str(tmp_path))
    from fastapi.testclient import TestClient
    from api.main import app
    client = TestClient(app)
    r = client.get("/universe/liquid")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] > 50
    assert "AAPL" in body["tickers"]
