"""MCP server for Short-Term Trader (READ-ONLY).

Exposes 6 tools and 1 resource. No order execution. Run via stdio:
    python -m mcp_server.server
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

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

try:
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import Resource, TextContent, Tool
except ImportError:  # pragma: no cover
    print(
        "MCP SDK not installed. `pip install mcp` first.",
        file=sys.stderr,
    )
    raise


server = Server("short-term-trader")


# ============================================================
# Tools
# ============================================================

TOOL_DEFS: list[Tool] = [
    Tool(
        name="market_status",
        description="Current NYSE market status (pre-market / open / after-hours / closed) and next open time in ET.",
        inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
    Tool(
        name="scan_latest",
        description="Latest aggregated heat-map scan results. READ-ONLY.",
        inputSchema={
            "type": "object",
            "properties": {
                "universe": {"type": "string", "enum": ["liquid", "sp500", "all", "watchlist"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 25},
            },
        },
    ),
    Tool(
        name="scan_run",
        description="Trigger a fresh scan now and return the top results. Does NOT place orders.",
        inputSchema={
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["intraday", "swing"], "default": "intraday"},
                "universe": {"type": "string", "enum": ["liquid", "sp500", "watchlist", "all"], "default": "liquid"},
                "watchlist": {"type": "array", "items": {"type": "string"}, "default": []},
            },
        },
    ),
    Tool(
        name="list_ideas",
        description="Ranked trade ideas with entry/stop/target. Position sizing assumes $25k @ 1% risk unless overridden in scan_run. READ-ONLY.",
        inputSchema={
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["intraday", "swing"]},
                "tier": {"type": "string", "enum": ["A", "B", "C"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10},
            },
        },
    ),
    Tool(
        name="lookup_ticker",
        description="Recent bars with indicators (RSI, MACD, BB, ATR, VWAP, vol_z) for one ticker.",
        inputSchema={
            "type": "object",
            "properties": {
                "ticker": {"type": "string"},
                "interval": {"type": "string", "enum": ["1m", "5m", "15m", "1h", "1d"], "default": "5m"},
                "period": {"type": "string", "default": "5d"},
            },
            "required": ["ticker"],
        },
    ),
    Tool(
        name="get_news",
        description="Recent news articles (aggregated from 9 sources) with VADER sentiment.",
        inputSchema={
            "type": "object",
            "properties": {
                "ticker": {"type": "string"},
                "days": {"type": "integer", "minimum": 1, "maximum": 14, "default": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            },
            "required": ["ticker"],
        },
    ),
]


@server.list_tools()
async def list_tools() -> list[Tool]:
    return TOOL_DEFS


def _text(payload: object) -> list[TextContent]:
    return [TextContent(type="text", text=json.dumps(payload, default=str, indent=2))]


@server.call_tool()
async def call_tool(name: str, arguments: dict | None = None) -> list[TextContent]:
    args = arguments or {}
    orch.init_db()

    if name == "market_status":
        return _text(status_payload())

    if name == "scan_latest":
        df = orch.latest_aggregated(universe=args.get("universe"), limit=int(args.get("limit", 25)))
        return _text({"count": len(df), "rows": df.to_dict(orient="records")})

    if name == "scan_run":
        watchlist = tuple(str(x).upper() for x in args.get("watchlist") or [])
        tickers = get_universe(args.get("universe", "liquid"), watchlist=watchlist)
        result = orch.run_scan(
            universe_name=args.get("universe", "liquid"),
            tickers=tickers,
            mode=args.get("mode", "intraday"),
        )
        return _text({
            "ts": result["ts"],
            "universe": result["universe"],
            "mode": result["mode"],
            "top_aggregated": result["aggregated"].head(15).to_dict(orient="records"),
            "top_ideas": result["ideas"][:10],
        })

    if name == "list_ideas":
        rows = orch.latest_ideas(
            tier=args.get("tier"),
            mode=args.get("mode"),
            limit=int(args.get("limit", 10)),
        )
        return _text({"count": len(rows), "rows": rows})

    if name == "lookup_ticker":
        tkr = str(args["ticker"]).upper()
        interval = args.get("interval", "5m")
        period = args.get("period", "5d")
        if interval == "1d":
            bars = fetch_daily_bars(tkr, period=period)
        else:
            bars = fetch_intraday_bars(tkr, interval=interval, period=period)
        if bars is None or bars.empty:
            return _text({"error": "no bars", "ticker": tkr})
        enriched = compute_indicators(bars).tail(60)
        qs = fetch_quote_snapshot([tkr])
        return _text({
            "ticker": tkr,
            "quote": qs.iloc[0].to_dict() if not qs.empty else {},
            "bars": enriched.to_dict(orient="records"),
        })

    if name == "get_news":
        tkr = str(args["ticker"]).upper()
        days = int(args.get("days", 1))
        limit = int(args.get("limit", 20))
        articles = fetch_news(tkr, days=days)
        return _text({"ticker": tkr, "count": len(articles), "articles": articles[:limit]})

    return _text({"error": f"unknown tool: {name}"})


# ============================================================
# Resources
# ============================================================

@server.list_resources()
async def list_resources() -> list[Resource]:
    return [
        Resource(
            uri="audit://scans/recent",
            name="Recent scan audit",
            mimeType="application/json",
            description="Aggregated scan results from the last 24h (SQLite).",
        )
    ]


@server.read_resource()
async def read_resource(uri: str) -> str:
    if str(uri) != "audit://scans/recent":
        return json.dumps({"error": "unknown resource"})
    df = orch.latest_aggregated(limit=100)
    return json.dumps({"count": len(df), "rows": df.to_dict(orient="records")}, default=str)


# ============================================================
# Entrypoint
# ============================================================

async def _main() -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
