"""GMGN, for the one question the chain cannot answer cheaply.

Everything else here is scoped to the token being scanned, because a wallet's
record across every token it has ever traded is not reachable from an RPC at any
sane cost — thousands of signatures per wallet parsed and a price history per
token to value them against. GMGN has already done that work. One key, and a
holder stops being "up 90x on this token" and starts being "13% win rate over
439 tokens, down $174k this month", which is a completely different read.

Optional by design: with no GMGN_API_KEY the scan runs exactly as before.

Two endpoints, shaped differently:
    wallet_profits  POST, every address at once  — one call per scan
    wallet_stats    GET, one address per call    — one call per holder
The win rate only exists on the second, which is why it is worth the calls.
"""
import asyncio
import os
import time as _time
import time
import uuid

import httpx

HOST = "https://openapi.gmgn.ai"
TIMEOUT = 12.0

# Measured, not guessed: 1.3s earned a ban, 2s ran clean over repeated probes.
# The free tier bans an IP for repeated violations rather than just refusing the
# call, and the ban outlives the scan that caused it — the cost of being greedy
# is paid by the next scan, not this one.
MIN_INTERVAL = 2.0
MAX_BACKOFF = 20.0

_next_at = 0.0
_lock = asyncio.Lock()


def configured() -> bool:
    return bool(os.getenv("GMGN_API_KEY"))


async def _throttle():
    global _next_at
    async with _lock:
        now = time.monotonic()
        at = max(now, _next_at)
        _next_at = at + MIN_INTERVAL
    wait = at - time.monotonic()
    if wait > 0:
        await asyncio.sleep(wait)


def _auth(extra: dict | None = None) -> dict:
    # The server checks the timestamp within a few seconds and rejects replays,
    # so these cannot be hoisted out and reused across a scan.
    return {**(extra or {}), "timestamp": int(time.time()), "client_id": str(uuid.uuid4())}



# The usage meter. Imported defensively -- audit/ must not hard-depend on
# data/ -- and the path is reduced to a category so no wallet address reaches
# the usage table.
try:
    from data import usage as _usage
except Exception:                                   # pragma: no cover
    _usage = None


def _category(path: str) -> str:
    parts = [p for p in (path or "").split("/") if p and not p.startswith("0x")]
    return "/".join(parts[:3]) or "call"


def _meter(category: str, status: int, ms: int, attempt: int) -> None:
    if _usage is None:
        return
    try:
        _usage.record("gmgn", category, chain="solana", latency_ms=ms,
                      ok=200 <= status < 400, status=str(status),
                      retries=attempt, rate_limited=(status == 429))
    except Exception:
        pass


async def _call(client: httpx.AsyncClient, path: str, *, method="GET",
                query=None, body=None, attempt=0):
    await _throttle()
    headers = {
        "X-APIKEY": os.getenv("GMGN_API_KEY", ""),
        "Content-Type": "application/json",
        "User-Agent": "raytrack",
    }
    params = _auth(query)
    url = f"{HOST}{path}"

    _t0 = _time.time()
    if method == "POST":
        r = await client.post(url, params=params, json=body, headers=headers, timeout=TIMEOUT)
    else:
        r = await client.get(url, params=params, headers=headers, timeout=TIMEOUT)
    # Metered here, where the response is in hand and the path is still known.
    #
    # GMGN's free tier bans an IP for asking too often, so the rate_limited
    # count on these rows is not bookkeeping -- it is the early warning for the
    # one provider that answers an overuse by going away entirely. The path is
    # the category rather than the full URL, because the URL carries a wallet
    # address and the usage table is not a place to keep those.
    _meter(_category(path), r.status_code, int((_time.time() - _t0) * 1000),
           attempt)

    # A 429 carries reset_at, so wait for what the server actually asked for
    # rather than guessing, and give up rather than hammering a banned IP.
    if r.status_code == 429:
        if attempt >= 1:
            return None
        wait = 5.0
        try:
            reset = float((r.json() or {}).get("reset_at") or 0)
            if reset > 0:
                wait = min(MAX_BACKOFF, max(1.0, reset - time.time() + 0.5))
        except Exception:
            pass
        await asyncio.sleep(wait)
        return await _call(client, path, method=method, query=query, body=body, attempt=1)

    if r.status_code != 200:
        return None
    j = r.json() or {}
    return j.get("data") if j.get("code") == 0 else None


def _num(v):
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if n == n and abs(n) != float("inf") else None


def _sum(a, b):
    """Null unless at least one side is real. A sum where a term silently became
    zero is a wrong number that looks like a right one."""
    x, y = _num(a), _num(b)
    if x is None and y is None:
        return None
    return (x or 0) + (y or 0)


def _sane(v, limit):
    """A value only if it is inside what the quantity can plausibly be."""
    n = _num(v)
    return n if n is not None and abs(n) <= limit else None


async def wallet_records(client: httpx.AsyncClient, addresses: list[str], *,
                         period: str = "30d", stats_for: set[str] | None = None,
                         on_each=None):
    """Never throws and never blocks a scan. Returns (records, error)."""
    if not configured() or not addresses:
        return {}, None

    by_profit: dict[str, dict] = {}
    error = None
    try:
        data = await _call(client, "/v1/user/wallet_profits", method="POST",
                           body={"chain": "sol", "period": period, "wallet_addresses": addresses})
        rows = (data or {}).get("list") or (data if isinstance(data, list) else [])
        by_profit = {r["wallet_address"]: r for r in rows if r.get("wallet_address")}
        if not by_profit:
            error = "rate-limited"
    except Exception:
        error = "unreachable"

    out: dict[str, dict] = {}
    # Win rate costs a call per wallet against a tier that bans on overuse, so
    # only the wallets worth the spend get one. Everyone else keeps the profit
    # numbers from the batch call above, which cost nothing extra.
    want = set(addresses) if stats_for is None else stats_for

    for i, address in enumerate(addresses, 1):
        # This is the longest opaque stretch of a scan — one throttled call per
        # wallet, two seconds apart by design — so it reports per wallet rather
        # than sitting on one line for a minute.
        if on_each:
            on_each(i, len(addresses))
        s = None
        if address in want:
            try:
                s = await _call(client, "/v1/user/wallet_stats",
                                query={"chain": "sol", "wallet_address": address, "period": period})
                if not (s or {}).get("wallet_address"):
                    s = None
            except Exception:
                s = None  # a missing record is reported as missing, never as a finding

        p = by_profit.get(address)
        if not s and not p:
            continue

        pnl = (s or {}).get("pnl_stat") or {}
        common = (s or {}).get("common") or {}
        tokens = pnl.get("token_num") or 0
        winrate = _num(pnl.get("winrate"))

        out[address] = {
            "period": period,
            # Whether the per-wallet call actually landed. Without this a
            # rate-limited lookup is indistinguishable from a wallet that has
            # genuinely traded nothing, and the rating happily printed "only 0
            # tokens traded" about a wallet it had simply failed to ask about.
            "statsKnown": bool(s),
            # Withheld under five tokens rather than shown as 0% or 100% off a
            # sample that cannot support either.
            "winRate": winrate * 100 if (tokens >= 5 and winrate is not None) else None,
            "tokens": tokens,
            # All three, because "up $65k realised" and "up $65k realised with
            # $200k still open and underwater" are different positions.
            "realisedUsd": _num((p or {}).get("realized_profit") or (s or {}).get("realized_profit")),
            "unrealisedUsd": _num((p or {}).get("unrealized_profit")),
            "costUsd": _num((p or {}).get("realized_profit_cost")),
            # Summed here rather than taken from the API's total_profit, which is
            # all-time and not the period. Printed under a "last 30 days" heading
            # it produced $232bn for an exchange wallet whose realised figure for
            # the period was $265m.
            "netUsd": _sum((p or {}).get("realized_profit"), (p or {}).get("unrealized_profit")),
            # Bounded: no individual trading record reaches ten figures, so past
            # that the number is measuring something else.
            "allTimeRealisedUsd": _sane((p or {}).get("total_realized_profit"), 1e9),
            "buys": (p or {}).get("buy") or (s or {}).get("buy"),
            "sells": (p or {}).get("sell") or (s or {}).get("sell"),
            # Distribution of outcomes across their tokens.
            "rugged": pnl.get("pnl_lt_nd5_num") or 0,
            "losers": pnl.get("pnl_nd5_0x_num") or 0,
            "small": pnl.get("pnl_0x_2x_num") or 0,
            "good": pnl.get("pnl_2x_5x_num") or 0,
            "moon": pnl.get("pnl_gt_5x_num") or 0,
            "avgHoldSec": pnl.get("avg_holding_period"),
            # Who this is, when GMGN knows. A launcher trading its own tokens and
            # a wallet tagged for wash trading are both disqualifying, and
            # neither is visible from the chain data this app fetches.
            "tags": common.get("tags") or [],
            "createdTokens": common.get("created_token_count") or 0,
            "twitter": common.get("twitter_username") or None,
            "followers": common.get("followers_count") or 0,
            "firstSeen": common.get("created_at") or None,
        }

    if not out and not error:
        error = "no record"
    return out, error
