"""What the token was worth when each holder walked in.

Helius prices what a wallet holds now. Nothing in it answers "and what was the
market cap when they bought", which is the only number that turns an entry
timestamp into a verdict — a dormant wallet that woke up at $40k and one that
woke up at $4M are not the same wallet.

GeckoTerminal's OHLCV endpoint answers it, free and keyless, up to 1000 candles
per call. So a whole scan's entry prices cost two or three calls rather than one
per holder, and none of them are Helius credits.

Never raises. A token GeckoTerminal has never indexed, a pool with no candles,
or an entry older than any pool we can see all report unknown, which the UI
renders as a dash. A confident wrong entry price would show up as a precise,
completely fictional multiple next to someone's wallet.
"""
import asyncio
from bisect import bisect_right

import httpx

from . import gecko as _gecko

# The network goes in per call. This was hardcoded to solana, so every EVM
# holder card read "Entry not priced" -- not because the candles were missing
# but because they were being asked for on the wrong chain, which returns an
# empty series that is indistinguishable from a token with no history.
#
# A PATH, not a URL (2026-10-21): `audit/gecko.get` asks the public host,
# and CoinGecko onchain with the owner's keys when it answers 429.
HOST = "/networks/{}/pools"
LIMIT = 1000
TIMEOUT = 10.0

# Resolution below which the early-entry pass is pointless: at five minutes a
# sniper and the buyer after them are already in different candles.
FINE_ENOUGH = 300

# How far back the free endpoint actually goes. Measured, not documented: the
# oldest BONK pool on DexScreener was created in December 2022 and its day
# candles still start 184 days ago, and two other pools of different ages
# stopped at the same wall. Asking for a wider range than this only buys coarser
# candles over the window that does exist.
RETENTION = 190 * 86400

# Fine to coarse. The first step whose 1000 candles span the whole range wins, so
# a token minted this morning gets minute resolution and a three-month-old one
# gets hours, both in a single call.
STEPS = [
    ("minute", 1, 60),
    ("minute", 5, 300),
    ("minute", 15, 900),
    ("hour", 1, 3600),
    ("hour", 4, 14400),
    ("hour", 12, 43200),
    ("day", 1, 86400),
]


def _pick_step(span: int):
    for step in STEPS:
        if step[2] * LIMIT >= span:
            return step
    return STEPS[-1]


async def _candles(client: httpx.AsyncClient, pool: str, step, before: int | None,
                   attempt: int = 0, net: str = "solana",
                   token: str | None = None, *, full: bool = False,
                   limit: int = LIMIT, attempts: list | None = None):
    """One page of candles, oldest first. The API returns newest first, which is
    the wrong order for a binary search.

    `full` is the stored-candle pass (`services/token_candles.py`): whole
    (ts, o, h, l, c, v) rows, and None -- not [] -- when the index REFUSED
    (a 429 that outlasted the retries, a 5xx, a timeout, a reset, a body
    that is not the JSON it documents), because an empty answer is a
    finding about the pool and a refusal is not. `attempts`, when given,
    gets one entry per HTTP request made -- its status code, or the
    transport error's name -- so a caller with a call budget counts the
    retries below as the calls they are.

    The free tier allows 30 calls a minute. A scan spends two or three, so the
    only way to meet a 429 is to land on someone else's — one short wait clears
    it, and without the retry a single unlucky moment blanks the entry columns
    for the whole scan.
    """
    tf, aggregate, _ = step
    params = {"aggregate": aggregate, "limit": max(1, min(int(limit), LIMIT)),
              "currency": "usd"}
    # WHICH SIDE OF THE POOL. Without this GeckoTerminal prices the pool's
    # BASE token, and when the token being scanned is the QUOTE the candles
    # describe the other side entirely -- silently, with a plausible-looking
    # number attached.
    #
    # Reported from a live /scan: "Entry first $449.51B MC" on a wallet
    # holding $19.8k. The wallet held 2.48% of the float, so the real cap
    # was about $798k; the candles had returned SOL's price (~$180) and
    # $180 x the supply is $450B. Every figure computed from that entry --
    # the cap, the average, "paid for what it holds", "-100% since" -- was
    # wrong in the same direction, all of it presented as fact.
    if token:
        params["token"] = token
    if before:
        params["before_timestamp"] = int(before)

    # A TRANSPORT ERROR IS A REFUSAL TOO (review, 2026-10-10). The stored
    # pass's request and JSON were unguarded: a timeout raised through
    # `_fetch` into the pass's catch-all, which recorded no FAILED state, no
    # cool-down and no usage row -- and re-queued the window to be hit again
    # on the next pass, twenty seconds later.
    #
    # `attempts` is filled by `gecko.get`, one entry per HTTP request: a
    # 429 answered by a CoinGecko key is TWO calls, and the stored pass's
    # budget counts both (a fallback call is a call).
    try:
        r, _src = await _gecko.get(client, f"{HOST.format(net)}/{pool}/ohlcv/{tf}",
                                   attempts=attempts, params=params,
                                   headers={"accept": "application/json"},
                                   timeout=TIMEOUT)
    except Exception:                                        # noqa: BLE001
        if full:
            return None
        raise
    if r.status_code in (429, 500, 502, 503) and attempt < 2:
        await asyncio.sleep(2 * (attempt + 1))
        return await _candles(client, pool, step, before, attempt + 1,
                              net, token, full=full, limit=limit,
                              attempts=attempts)
    if r.status_code != 200:
        # A 404 is the index saying it has no such pool: a finding. Anything
        # else is a refusal, which the stored pass must not record as one.
        return None if (full and r.status_code != 404) else []

    try:
        rows = (((r.json() or {}).get("data") or {}).get("attributes")
                or {}).get("ohlcv_list") or []
    except Exception:                                        # noqa: BLE001
        if full:
            return None
        raise
    if full:
        whole = []
        for c in rows:
            try:
                ts, o, hi, lo, close = (int(c[0]), float(c[1]), float(c[2]),
                                        float(c[3]), float(c[4]))
                vol = float(c[5]) if len(c) > 5 and c[5] is not None else None
            except (TypeError, ValueError, IndexError):
                continue
            if o > 0 and hi > 0 and lo > 0 and close > 0:
                whole.append((ts, o, hi, lo, close, vol))
        whole.sort()
        return whole
    out = []
    for c in rows:
        try:
            ts, o, _h, _l, close = int(c[0]), float(c[1]), c[2], c[3], float(c[4])
        except (TypeError, ValueError, IndexError):
            continue
        if o > 0 and close > 0:
            out.append((ts, o, close))
    out.sort()
    return out


class PriceIndex:
    """Layers of candles, finest first. Each layer answers only inside the range
    it covers, so a narrow minute layer defers to the coarse one outside it.
    """

    def __init__(self, layers, meta):
        self.layers = layers  # list of (rows, width)
        self.meta = meta

    def price_at(self, t: int | None) -> float | None:
        if not t or t <= 0:
            return None
        for rows, width in self.layers:
            p = _from_layer(rows, width, t)
            if p and p > 0:
                return p
        return None


def _from_layer(rows, width: int, t: int) -> float | None:
    if not rows or t < rows[0][0] or t > rows[-1][0] + width:
        return None
    i = bisect_right(rows, (t, float("inf"), float("inf"))) - 1
    if i < 0:
        return None
    ts, o, close = rows[i]
    dt = t - ts
    # Past the end of its own candle means nothing traded in the gap, and a price
    # with no trades behind it has not moved. The last print stands.
    if dt > width:
        return close
    # Interpolating across the candle keeps the error under half a candle either
    # way. On a launch candle that opened at $30k and closed at $900k, both
    # endpoints are wrong by 30x and the answer depends entirely on where in the
    # candle the buy landed.
    return o + (close - o) * (dt / width if width else 1)


async def entry_prices(client: httpx.AsyncClient, market: dict | None,
                       timestamps: list[int], net: str = "solana",
                       token: str | None = None) -> PriceIndex | None:
    """`net` is GeckoTerminal's name for the chain -- solana, eth, base.

    `token` is the MINT being priced. Pass it: without it the candles
    describe whichever token the pool happens to call its base, and a token
    sitting on the quote side gets the other one's price with no error
    anywhere. See `_candles`.
    """
    try:
        pools = []
        for key in ("pairAddress", "earliestPairAddress"):
            p = (market or {}).get(key)
            if p and p not in pools:
                pools.append(p)
        stamps = [t for t in timestamps if isinstance(t, (int, float)) and t > 0]
        if not pools or not stamps:
            return None

        import time as _time
        now = int(_time.time())
        oldest = int(min(stamps))
        span = min(now - oldest, RETENTION)
        step = _pick_step(span + max(3600, int(span * 0.02)))

        layers = []
        calls = 0
        base = None

        # The deepest pool first, since that is where the price actually is. A
        # migrated token's deepest pool was created at migration though, so if
        # its history starts after the earliest entry we spend one more call on
        # the pool that existed at launch.
        for pool in pools:
            rows = await _candles(client, pool, step, None, net=net,
                                  token=token)
            calls += 1
            if rows:
                layers.append((rows, step[2]))
                base = base or pool
                if rows[0][0] <= oldest:
                    break
        if not layers:
            return None

        # Early entries are where price moves fastest and a wide candle says
        # least. The window starts at the earliest entry the coarse pass could
        # reach, not the earliest asked for: an entry from before any pool we can
        # see is unanswerable at every resolution, and aiming the fine call at it
        # spends a request on empty candles.
        reachable = min(rows[0][0] for rows, _ in layers)
        start = max(oldest, reachable)
        if step[2] > FINE_ENOUGH and any(t >= reachable for t in stamps):
            fine = STEPS[0]
            rows = await _candles(client, base, fine,
                                  start + fine[2] * LIMIT, net=net,
                                  token=token)
            calls += 1
            if rows:
                layers.insert(0, (rows, fine[2]))

        return PriceIndex(layers, {
            "pool": base,
            "resolutionSec": layers[0][1],
            "coarseSec": step[2],
            "coveredFrom": layers[-1][0][0][0],
            "calls": calls,
        })
    except Exception:
        return None  # never fatal: entry pricing is context, not the audit
