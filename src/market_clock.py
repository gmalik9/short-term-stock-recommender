"""NYSE market clock — Pre / Open / After-hrs / Closed status in ET."""
from __future__ import annotations

import datetime as dt
from enum import Enum
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


class MarketStatus(str, Enum):
    PRE_MARKET = "pre-market"      # 04:00–09:30 ET, weekdays
    OPEN = "open"                  # 09:30–16:00 ET, weekdays
    AFTER_HOURS = "after-hours"    # 16:00–20:00 ET, weekdays
    CLOSED = "closed"              # everything else


# Hardcoded US market holidays (covers 2025-2027 minimum)
_HOLIDAYS = {
    dt.date(2025, 1, 1), dt.date(2025, 1, 20), dt.date(2025, 2, 17),
    dt.date(2025, 4, 18), dt.date(2025, 5, 26), dt.date(2025, 6, 19),
    dt.date(2025, 7, 4), dt.date(2025, 9, 1), dt.date(2025, 11, 27),
    dt.date(2025, 12, 25),
    dt.date(2026, 1, 1), dt.date(2026, 1, 19), dt.date(2026, 2, 16),
    dt.date(2026, 4, 3), dt.date(2026, 5, 25), dt.date(2026, 6, 19),
    dt.date(2026, 7, 3), dt.date(2026, 9, 7), dt.date(2026, 11, 26),
    dt.date(2026, 12, 25),
    dt.date(2027, 1, 1), dt.date(2027, 1, 18), dt.date(2027, 2, 15),
    dt.date(2027, 3, 26), dt.date(2027, 5, 31), dt.date(2027, 6, 18),
    dt.date(2027, 7, 5), dt.date(2027, 9, 6), dt.date(2027, 11, 25),
    dt.date(2027, 12, 24),
}


def _now_et() -> dt.datetime:
    return dt.datetime.now(ET)


def is_trading_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in _HOLIDAYS


def status_at(now: dt.datetime) -> MarketStatus:
    """Compute market status for a given ET-aware datetime."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=ET)
    else:
        now = now.astimezone(ET)

    if not is_trading_day(now.date()):
        return MarketStatus.CLOSED

    t = now.time()
    if dt.time(4, 0) <= t < dt.time(9, 30):
        return MarketStatus.PRE_MARKET
    if dt.time(9, 30) <= t < dt.time(16, 0):
        return MarketStatus.OPEN
    if dt.time(16, 0) <= t < dt.time(20, 0):
        return MarketStatus.AFTER_HOURS
    return MarketStatus.CLOSED


def now_status() -> MarketStatus:
    return status_at(_now_et())


def next_open(now: dt.datetime | None = None) -> dt.datetime:
    """Return the next 09:30 ET market open."""
    now = (now or _now_et()).astimezone(ET)
    candidate = now.replace(hour=9, minute=30, second=0, microsecond=0)
    if now >= candidate or not is_trading_day(candidate.date()):
        candidate += dt.timedelta(days=1)
    while not is_trading_day(candidate.date()):
        candidate += dt.timedelta(days=1)
    return candidate


def seconds_until_next_open(now: dt.datetime | None = None) -> int:
    now = (now or _now_et()).astimezone(ET)
    return int((next_open(now) - now).total_seconds())


def status_payload() -> dict:
    """Convenient JSON-serializable status for UI + API."""
    now = _now_et()
    st = status_at(now)
    return {
        "status": st.value,
        "now_et": now.isoformat(),
        "is_trading_day": is_trading_day(now.date()),
        "next_open_et": next_open(now).isoformat(),
        "seconds_until_next_open": seconds_until_next_open(now),
    }
