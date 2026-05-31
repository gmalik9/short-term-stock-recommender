"""FastAPI sidecar for Short-Term Trader.

Run:  uvicorn api.main:app --host 0.0.0.0 --port 8503
Docker compose service `api` exposes this on host port 8503.

All endpoints are READ or trigger-scan only. **No order execution.**
"""
from __future__ import annotations

import os
import sys
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import scan_orchestrator as orch  # noqa: E402
from src.data_fetcher import (  # noqa: E402
    fetch_daily_bars,
    fetch_intraday_bars,
    fetch_news,
    fetch_quote_snapshot,
)
from src.market_clock import status_payload  # noqa: E402
from src.signals import compute_indicators  # noqa: E402
from src.universe import get_universe  # noqa: E402


app = FastAPI(
    title="Short-Term Trader API",
    version="0.1.0",
    description="Read-only access to scans, ideas, news, and market data. No order execution.",
)

_API_KEY = os.environ.get("STT_API_KEY")  # optional


def require_key(x_api_key: str | None = Header(default=None)):
    if _API_KEY and x_api_key != _API_KEY:
        raise HTTPException(status_code=401, detail="invalid api key")


class ScanRequest(BaseModel):
    mode: str = Field("intraday", pattern="^(intraday|swing)$")
    universe: str = Field("liquid", pattern="^(liquid|sp500|watchlist|all)$")
    watchlist: list[str] = Field(default_factory=list)
    enabled_scanners: list[str] | None = None


@app.on_event("startup")
def _startup() -> None:
    orch.init_db()


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.get("/market/status")
def market_status() -> dict:
    return status_payload()


@app.get("/universe/{name}")
def universe(name: str, watchlist: str = "") -> dict:
    wl = tuple(t.strip().upper() for t in watchlist.split(",") if t.strip())
    tickers = get_universe(name, watchlist=wl)
    return {"name": name, "count": len(tickers), "tickers": tickers[:2000]}


@app.get("/scan/latest", dependencies=[Depends(require_key)])
def scan_latest(universe: str | None = None, limit: int = Query(50, ge=1, le=500)) -> dict:
    df = orch.latest_aggregated(universe=universe, limit=limit)
    return {"count": len(df), "rows": df.to_dict(orient="records")}


@app.post("/scan/run", dependencies=[Depends(require_key)])
def scan_run(req: ScanRequest) -> dict:
    tickers = get_universe(req.universe, watchlist=tuple(req.watchlist))
    enabled = set(req.enabled_scanners) if req.enabled_scanners else None
    payload = orch.run_scan(
        universe_name=req.universe,
        tickers=tickers,
        mode=req.mode,
        enabled_scanners=enabled,
    )
    return {
        "ts": payload["ts"],
        "universe": payload["universe"],
        "mode": payload["mode"],
        "aggregated_count": int(len(payload["aggregated"])),
        "ideas_count": len(payload["ideas"]),
        "top_aggregated": payload["aggregated"].head(20).to_dict(orient="records"),
        "top_ideas": payload["ideas"][:10],
    }


@app.get("/ideas", dependencies=[Depends(require_key)])
def ideas(mode: str | None = None, tier: str | None = None,
          limit: int = Query(20, ge=1, le=200)) -> dict:
    rows = orch.latest_ideas(tier=tier, mode=mode, limit=limit)
    return {"count": len(rows), "rows": rows}


@app.get("/lookup/{ticker}", dependencies=[Depends(require_key)])
def lookup(ticker: str, interval: str = "5m", period: str = "5d") -> dict:
    t = ticker.upper()
    if interval == "1d":
        bars = fetch_daily_bars(t, period=period)
    else:
        bars = fetch_intraday_bars(t, interval=interval, period=period)
    if bars is None or bars.empty:
        raise HTTPException(status_code=404, detail="no bars")
    enriched = compute_indicators(bars).tail(120)
    qs = fetch_quote_snapshot([t])
    quote = qs.iloc[0].to_dict() if not qs.empty else {}
    return {
        "ticker": t,
        "quote": quote,
        "bars": enriched.to_dict(orient="records"),
    }


@app.get("/news/{ticker}", dependencies=[Depends(require_key)])
def news(ticker: str, days: int = Query(1, ge=1, le=14), limit: int = Query(30, ge=1, le=100)) -> dict:
    articles = fetch_news(ticker.upper(), days=days)
    return {"ticker": ticker.upper(), "count": len(articles), "articles": articles[:limit]}
