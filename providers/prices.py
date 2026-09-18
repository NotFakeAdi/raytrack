"""What the native coin cost in a given hour -- for valuing history.

The webhook values a leg with the SOL price the bot read in the last half
hour. A backfill has no such price: the trade happened in March. This module
answers "SOL at 14:00 on 3 March" from an hourly series, fetched a 30-day
chunk at a time and stored in the durable cache under `price_history`
(stable), so a second wallet that traded in March costs nothing.

Alchemy first, CoinGecko second (demo keys see 365 days back). A timestamp
with no point within two hours of it gets None, which makes the leg
UNPRICED -- a known quantity at an unknown cost -- rather than priced from a
number that describes some other hour.
"""
from __future__ import annotations

import bisect
import time

from . import alchemy, coingecko
from .core import OK

CHUNK = 30 * 86400
TOLERANCE = 2 * 3600
SYMBOL = {"solana": "SOL", "ethereum": "ETH", "base": "ETH",
          "robinhood": "ETH", "bnb": "BNB"}
MAX_CHUNKS = 14                    # ~14 months: the most one backfill may ask for

_hot: dict[tuple, list] = {}


def _cache():
    try:
        from data import cache as _c
        return _c
    except Exception:                                        # noqa: BLE001
        return None


async def _chunk(symbol: str, idx: int) -> list:
    key = (symbol, idx)
    if key in _hot:
        return _hot[key]
    start, end = idx * CHUNK, (idx + 1) * CHUNK
    now = int(time.time())
    closed = end < now - 3600
    c = _cache()
    entity = f"{symbol}:{idx}"
    if c is not None:
        got = c.get("global", "prices", "price_history", entity)
        if got:
            pts = [tuple(p) for p in got]
            _hot[key] = pts
            return pts
    pts: list = []
    for fetch in (alchemy.price_history, coingecko.price_history):
        if fetch is coingecko.price_history and \
                start < now - coingecko.MAX_AGE_DAYS * 86400:
            continue
        r = await fetch(symbol, start, min(end, now))
        if r.state == OK and r.data:
            pts = list(r.data)
            break
    if pts and c is not None:
        # A chunk still open (this month) is kept an hour, not forever: its
        # newest hours are not written yet.
        c.put("global", "prices", "price_history", entity, pts,
              ttl=None if closed else 3600)
    if pts and closed:
        _hot[key] = pts
    return pts


async def native_prices(chain: str, timestamps) -> dict[int, float | None]:
    """{ts: usd or None} for every timestamp asked about."""
    symbol = SYMBOL.get(chain)
    wanted = sorted({int(t) for t in timestamps or [] if t})
    if not symbol or not wanted:
        return {t: None for t in wanted}
    chunks = sorted({t // CHUNK for t in wanted})[-MAX_CHUNKS:]
    series: dict[int, list] = {}
    for idx in chunks:
        series[idx] = await _chunk(symbol, idx)
    out: dict[int, float | None] = {}
    for t in wanted:
        pts = series.get(t // CHUNK) or []
        out[t] = _nearest(pts, t)
    return out


def _nearest(pts: list, t: int) -> float | None:
    if not pts:
        return None
    times = [p[0] for p in pts]
    i = bisect.bisect_left(times, t)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(pts):
            d = abs(pts[j][0] - t)
            if d <= TOLERANCE and (best is None or d < best[0]):
                best = (d, pts[j][1])
    return best[1] if best else None


def reset() -> None:
    _hot.clear()
