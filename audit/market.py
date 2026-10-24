"""Market context and mint date, from free keyless indexes.

DexScreener for price, liquidity and pools. Jupiter for creation time, falling
back to the earliest DexScreener pair.

Deliberately non-fatal throughout: a token with no pair yet is still worth
auditing, and none of the holder analysis depends on any of this.
"""
import asyncio
import os
import time

import httpx

from . import chains as _chains
from . import gecko as _gecko

DEX = "https://api.dexscreener.com/latest/dex/tokens/{}"
JUP = "https://lite-api.jup.ag/tokens/v2/search"
TIMEOUT = 8.0

# How many of a token's pools a watch listens on, and how thin one may be
# before it is not worth the webhook traffic. Five covers essentially all real
# volume on every token checked; the tail is dust pools with a few hundred
# dollars in them.
POOLS_WATCHED = 5
POOL_FLOOR = 1_000


# What the two indexes have been doing lately. A card came back with no price,
# no market cap and no volume for a token DexScreener lists perfectly well when
# asked from anywhere else, and there was no way to tell from outside whether
# the call had failed, been rate-limited, or been answered with nothing.
STATS = {"dex_ok": 0, "dex_fail": 0, "dex_status": {},
         "jup_ok": 0, "jup_fail": 0, "gecko_ok": 0, "gecko_fail": 0}


def health() -> str:
    d_ok, d_bad = STATS["dex_ok"], STATS["dex_fail"]
    bits = [f"dexscreener {d_ok}/{d_ok + d_bad}"]
    if STATS["dex_status"]:
        bits.append("·".join(f"{k}×{v}" for k, v in
                             sorted(STATS["dex_status"].items())))
    if STATS["jup_ok"] or STATS["jup_fail"]:
        bits.append(f"jupiter fallback {STATS['jup_ok']}/"
                    f"{STATS['jup_ok'] + STATS['jup_fail']}")
    if STATS["gecko_ok"] or STATS["gecko_fail"]:
        bits.append(f"gecko fallback {STATS['gecko_ok']}/"
                    f"{STATS['gecko_ok'] + STATS['gecko_fail']}")
    return " · ".join(bits)


# Which provider each short name in this module actually is. The names here
# predate the usage table and are not worth renaming -- this is the one place
# they are translated.
_PROVIDER = {"dex": "dexscreener", "jup": "jupiter", "gecko": "geckoterminal"}

try:
    from data import usage as _usage
except Exception:                                   # pragma: no cover
    _usage = None


def _note(where: str, ok: bool, status=None) -> None:
    STATS[f"{where}_ok" if ok else f"{where}_fail"] += 1
    if status is not None:
        key = str(status)
        STATS["dex_status"][key] = STATS["dex_status"].get(key, 0) + 1
    # The same outcome, recorded durably. Hung off _note rather than off each
    # call site so the two counts cannot drift: /health's in-process figure and
    # the usage table are now the same event counted twice, not two
    # measurements that might disagree.
    if _usage is not None:
        try:
            _usage.record(_PROVIDER.get(where, where), "market", ok=ok,
                          status=None if status is None else str(status),
                          rate_limited=str(status) == "429")
        except Exception:
            pass


def _note_cached(where: str) -> None:
    """A call this cache made unnecessary, recorded as such.

    /health reported `cache_hits: 0` against every provider -- 18,374 calls
    and not one hit -- and it was reading a column nothing outside `ai/`ever
    wrote. The caches work; the counter was measuring a different thing, so a
    page built to answer "what is costing me requests" was printing a zero it
    could not support.

    Recorded here rather than at each caller, for the same reason `_note` is:
    two counts of one event drift, and this one has to be comparable with the
    live calls it sits beside.
    """
    STATS[f"{where}_cached"] = STATS.get(f"{where}_cached", 0) + 1
    if _usage is not None:
        try:
            _usage.record(_PROVIDER.get(where, where), "market",
                          cache_hit=True, ok=True)
        except Exception:
            pass


# A token asked about twice in the same minute is the same answer. Several
# things ask independently -- the quote, the chart's scale, an alert's snapshot,
# the market-cap fallback, a scan -- and each was its own call against a free
# index shared with everyone else on this address, which is how the probe came
# back rate-limited.
_CACHE_TTL = 25.0
_cache: dict[str, tuple[float, dict | None]] = {}

# One in-flight fetch per mint, so CONCURRENT askers share a call.
#
# The TTL cache above only ever helped callers that arrived one after another.
# Measured 2026-09-09: eight simultaneous asks for one token made eight
# provider calls, because every one of them checked the cache before any of
# them had written to it. That is the normal shape here rather than a corner
# case -- an alert snapshot, the chart's scale, a watchlist row and a scan all
# reach for the same token at once, against a free index this bot shares with
# everyone else on its IP.
#
# Deliberately NOT a durable cache. A 25-second entry has expired by the time
# a redeploy finishes, so persisting it would save nothing; the loss is
# concurrency, not restarts, and this is the fix for that.
_inflight: dict[str, asyncio.Future] = {}

# ------------------------------------------------------- shared cooldown --
#
# Singleflight already stops N callers asking for the SAME token at once. It
# does nothing about N callers asking for N different tokens, which is the
# shape that actually produces the flood: measured live 2026-09-10,
# DexScreener answered 2,712 calls with 669 refusals -- 24.7% -- and in one
# window 12 of 19.
#
# Every one of those refusals was a call we knew would fail, because the
# refusal before it had already told us. A 429 is a statement about the HOST
# for the next little while, not about the token that happened to ask.
#
# So a refusal parks the host briefly and every caller in that window skips
# straight to the fallback chain, which already exists and already works
# (jupiter 4/4, gecko 2/2 in the same window). It spends a cheaper provider
# instead of spending a refusal. Deliberately short: the ceiling is per-IP
# and clears fast, and a long cooldown would push traffic onto the fallbacks
# for tokens DexScreener would happily have answered.
DEX_COOLDOWN_SECONDS = float(os.getenv("DEX_COOLDOWN_SECONDS", "20"))
_dex_cooldown_until = 0.0
DEX_SKIPPED = {"skipped": 0, "cooldowns": 0}


def dex_cooling() -> float:
    """Seconds left on the DexScreener cooldown, 0 when it is open."""
    return max(0.0, _dex_cooldown_until - time.time())


#: Statuses that mean "stop asking for a while", not "this token is not
#: listed". 403 is what DexScreener returns when it is shedding load from an
#: address rather than when the mint is unknown, and a 5xx is the host
#: failing -- retrying either at full speed is how one refusal becomes
#: forty-eight in an hour, which is what was measured here.
PARK_STATUSES = (403, 429, 500, 502, 503, 504)


def _dex_park(status) -> None:
    """A refusal parks the host for everybody, not just this caller.

    It parked on a LITERAL 429 and on nothing else, so a 403 (shedding
    load) and a 5xx (the host is down) were retried immediately, by every
    caller, for as long as they lasted. Those are the two shapes an outage
    actually takes; 429 is the polite one.
    """
    global _dex_cooldown_until
    try:
        code = int(status)
    except (TypeError, ValueError):
        return
    if code not in PARK_STATUSES:
        return
    if dex_cooling() <= 0:
        DEX_SKIPPED["cooldowns"] += 1
    _dex_cooldown_until = time.time() + DEX_COOLDOWN_SECONDS


def dex_health() -> dict:
    return {"cooling_for": round(dex_cooling(), 1),
            "cooldown_seconds": DEX_COOLDOWN_SECONDS,
            "calls_skipped": DEX_SKIPPED["skipped"],
            "cooldowns_entered": DEX_SKIPPED["cooldowns"],
            # GeckoTerminal's route (owner, 2026-10-21): public calls and
            # 429s, CoinGecko onchain calls and 429s per key SLOT -- counts
            # and env var names only, never a key (`audit/gecko.health`).
            "geckoterminal": _gecko.health()}


async def _single(flights: dict, key: str, make):
    """Run `make()` once per key, however many callers arrive at once.

    The follower awaits the leader's future through `shield`, so a follower
    being cancelled -- a scan timing out, a request being dropped -- cannot
    cancel the fetch that the other seven are still waiting on.

    A failure is shared too, deliberately. Letting each follower retry
    separately is how one refusing index becomes eight calls to a rate limiter
    that is already saying no, which is the retry storm this exists to prevent.
    The key is released either way, so the NEXT caller starts a fresh attempt
    rather than inheriting a cached failure.
    """
    loop = asyncio.get_running_loop()
    me = asyncio.current_task()
    entry = flights.get(key)
    running, owner = entry if entry else (None, None)

    # A task must never wait on its own flight.
    #
    # `market_for` and the cards beneath it re-enter the same mint inside one
    # task -- the dormant-list card is one such path. With a naive flight the
    # task then awaits a future only it can resolve, and the whole loop stops:
    # traced 2026-09-09 as three entries, zero exits, and a test suite that
    # went from 200 seconds to never finishing. Re-entry runs the fetch
    # directly instead; the TTL cache above absorbs the repeat, and the
    # alternative is a deadlock in production rather than a duplicate call.
    if owner is not None and owner is me:
        return await make()
    # A future belongs to the loop that created it. If a previous loop was torn
    # down mid-flight -- which is every `asyncio.run` that ends while a fetch is
    # outstanding, and every test that does so -- the entry left behind can
    # never complete, and awaiting it here would hang forever on a dead loop.
    # Treated as absent rather than awaited.
    if running is not None and running.get_loop() is not loop:
        running = None
    if running is not None:
        return await asyncio.shield(running)

    fut: asyncio.Future = loop.create_future()
    flights[key] = (fut, me)
    try:
        out = await make()
    except BaseException as e:
        if not fut.done():
            fut.set_exception(e)
        # Retrieve it, or asyncio logs a never-retrieved exception when no
        # follower happened to be waiting.
        fut.exception()
        raise
    else:
        if not fut.done():
            fut.set_result(out)
        return out
    finally:
        # In a finally so the key is released even if this coroutine is
        # cancelled or its loop is closing. A key left behind is a token that
        # can never be fetched again in this process.
        held = flights.get(key)
        if held and held[0] is fut:
            del flights[key]


def _same_token(a, b) -> bool:
    """One address, compared the way its chain spells it: EVM is
    case-insensitive, Solana's base58 never is."""
    a, b = (a or "").strip(), (b or "").strip()
    if not a or not b:
        return False
    if a.lower().startswith("0x") and b.lower().startswith("0x"):
        return a.lower() == b.lower()
    return a == b


def _num(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def known_chain(mint: str) -> str | None:
    """The chain a market row ALREADY IN HAND names for this token, or None.

    No call: the in-process cache only, at any age -- a price goes stale in
    25 seconds, the chain a token trades on does not. It is a reading for
    `chains.chain_for`, so a writer that has no market row of its own (the
    top-up note, a failed scan) can still file an Ethereum token as
    Ethereum instead of taking the Base default.
    """
    hit = _cache.get(mint or "")
    on = _chains.from_index(((hit[1] if hit else None) or {}).get("chainId"))
    return on.key if on else None


async def get_market(client: httpx.AsyncClient, mint: str, attempt: int = 0) -> dict | None:
    hit = _cache.get(mint)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        _note_cached("dex")
        return hit[1]

    row = await _single(_inflight, mint,
                        lambda: _fetch_market(client, mint, attempt))

    # Only a real answer is cached. Caching a failure would turn one rate limit
    # into twenty-five seconds of pretending the token does not exist.
    if row:
        _cache[mint] = (time.time(), row)
        if len(_cache) > 200:
            for old in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                del _cache[old]
    return row


async def _fetch_market(client: httpx.AsyncClient, mint: str, attempt: int = 0) -> dict | None:
    # Parked. Returning None sends this caller down the fallback chain it
    # would have reached anyway after a refusal -- without spending the
    # refusal. This is not a cache: nothing is answered from it, the call is
    # simply not made.
    if dex_cooling() > 0:
        DEX_SKIPPED["skipped"] += 1
        return None
    try:
        r = await client.get(DEX.format(mint), timeout=TIMEOUT)
        if r.status_code != 200:
            _note("dex", False, r.status_code)
            _dex_park(r.status_code)
            # One retry, briefly. A 429 from a shared address clears in well
            # under a second, and returning None on the first refusal is how an
            # empty card reached somebody for a token with four live pools.
            if attempt < 1:
                await asyncio.sleep(0.7)
                return await _fetch_market(client, mint, attempt + 1)
            return None
        pairs = (r.json() or {}).get("pairs") or []
        if not pairs:
            _note("dex", False, "empty")
            return None
        _note("dex", True)

        # Deepest pool is the one that matters; the rest are usually dust forks.
        #
        # BUT ONLY A POOL WHERE THE TOKEN IS THE BASE. DexScreener lists every
        # pair the token is in, either side, and its priceUsd / marketCap / fdv
        # always describe the pair's BASE token. $BORDR's deepest pool was
        # JupUSD/BORDR, so a Discovery run printed JupUSD's $0.97 price and
        # $62.7M market cap as BORDR's (real: $0.0016, $1.6M), valued every
        # holder ~600x high -- a $124M "position" in a $1.6M token -- and
        # filed all 50 as whales. gecko_market learned this on a $1,079 price
        # long ago; this, the source that answers first, never had.
        ours = [p for p in pairs if _same_token(
            (p.get("baseToken") or {}).get("address"), mint)]
        quoted = not ours
        best = max(ours or pairs,
                   key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)

        # The earliest pool across every pair, which is a different pair from the
        # deepest one on any token that has migrated. It is the fallback estimate
        # of creation time, and the only pool that existed when the earliest
        # holders bought — so audit/prices.py falls back to it when the deepest
        # pool's candle history starts after the first entry.
        dated = [p for p in pairs if p.get("pairCreatedAt")]
        earliest = min(dated, key=lambda p: p["pairCreatedAt"]) if dated else None

        liq = (best.get("liquidity") or {}).get("usd")

        # Every pool worth listening to, deepest first. A token trades
        # across more than one -- 23 for one in a report, where the deepest
        # carried 79% of the volume and the rest carried 21% -- and a watch
        # registered on one pool is deaf to that other fifth of the buys.
        by_liq = sorted(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0,
                        reverse=True)
        deep = [p["pairAddress"] for p in by_liq[:POOLS_WATCHED]
                if p.get("pairAddress")
                and ((p.get("liquidity") or {}).get("usd") or 0) >= POOL_FLOOR]
        # Kept because they arrive in the same response and cost nothing extra:
        # the short windows are what tells you whether a 24h number is still
        # happening, and the buy/sell split is the cheapest read on pressure.
        txns = best.get("txns") or {}
        vol = best.get("volume") or {}
        chg = best.get("priceChange") or {}
        info = best.get("info") or {}
        socials = {s.get("type", "").lower(): s.get("url")
                   for s in (info.get("socials") or []) if s.get("url")}
        # `us` is our token's side of the pair, `other` the side it trades
        # against. Only when no pool has it as the base is it the quote: then
        # its price is the base's USD price over the base's price in quote
        # units (priceNative), and the pair's market cap and fdv -- the
        # base's -- are not ours to print.
        base = best.get("baseToken") or {}
        us = base if not quoted else (best.get("quoteToken") or {})
        other = (best.get("quoteToken") or {}) if not quoted else base
        price = _num(best.get("priceUsd"))
        if quoted:
            native = _num(best.get("priceNative"))
            price = price / native if price and native else None
        return {
            "name": us.get("name"),
            "symbol": us.get("symbol"),
            "volume1h": vol.get("h1"),
            "volume6h": vol.get("h6"),
            "change5m": chg.get("m5"),
            "change1h": chg.get("h1"),
            "change6h": chg.get("h6"),
            "buys1h": (txns.get("h1") or {}).get("buys"),
            "sells1h": (txns.get("h1") or {}).get("sells"),
            "buys24h": (txns.get("h24") or {}).get("buys"),
            "sells24h": (txns.get("h24") or {}).get("sells"),
            "website": next((w.get("url") for w in (info.get("websites") or [])
                             if w.get("url")), None),
            "twitter": socials.get("twitter"),
            "telegram": socials.get("telegram"),
            "pools": deep,
            "earliestPairCreatedAt": earliest.get("pairCreatedAt") if earliest else None,
            "earliestPairAddress": earliest.get("pairAddress") if earliest else None,
            "dex": best.get("dexId"),
            "chainId": best.get("chainId"),
            # WHICH INDEX ANSWERED. `gecko_market` and `jupiter_market`
            # have always set this and DexScreener -- the one that answers
            # first, so the one behind most readings -- never did, so
            # every caller storing `source` wrote the honest-but-useless
            # "market index" for the majority of them and provenance
            # stopped at "somebody said so".
            "source": "dexscreener",
            # The other side of the pair, which an EVM watch needs to read a
            # swap log: which of the two amounts was paid, and in what.
            "quoteAddress": other.get("address"),
            "quoteSymbol": other.get("symbol"),
            "pairAddress": best.get("pairAddress"),
            "priceUsd": price,
            "liquidityUsd": liq,
            "fdv": None if quoted else best.get("fdv"),
            "marketCap": None if quoted else best.get("marketCap"),
            # True when no pool has the token as its base and the price was
            # inverted from the pair; the valuation fields are then absent.
            "quoteSide": quoted or None,
            "volume24h": ((best.get("volume") or {}).get("h24")),
            "change24h": ((best.get("priceChange") or {}).get("h24")),
            "pairCreatedAt": best.get("pairCreatedAt"),
            "url": best.get("url"),
            "pairCount": len(pairs),
        }
    except Exception as e:
        _note("dex", False, type(e).__name__)
        if attempt < 1:
            await asyncio.sleep(0.7)
            return await get_market(client, mint, attempt + 1)
        return None


async def jupiter_holders(client: httpx.AsyncClient, mint: str) -> dict | None:
    """The holder count and how it has moved, from the one index that tracks it.

    Jupiter reports the count now and the percentage change over its own fixed
    windows. The absolute counts those imply are worked out here rather than in
    the card, and the windows it did not report are simply absent -- a token an
    hour old has no six-hour number, and inventing one from the day figure
    would be inventing a fact.
    """
    t = await _jupiter_token(client, mint)
    if not t or not t.get("holderCount"):
        return None

    now = int(t["holderCount"])
    windows = []
    for key, label in (("stats1h", "1h"), ("stats6h", "6h"), ("stats24h", "24h")):
        pct = (t.get(key) or {}).get("holderChange")
        if pct is None or pct <= -100:
            continue
        windows.append({"label": label, "then": now / (1 + pct / 100), "pct": pct})
    return {"now": now, "symbol": t.get("symbol"), "name": t.get("name"),
            "windows": windows}


async def market_for(client: httpx.AsyncClient, mint: str) -> dict | None:
    """The best market data available for this token, from either index.

    DexScreener first because it is the deeper of the two and carries every
    pool. Jupiter second because it is the only one that has a launchpad token
    before its curve migrates, which is when most of these get pasted.

    **Deliberately NOT single-flighted as a whole**, though the duplication is
    real: when DexScreener refuses, concurrent callers each fall through to
    Jupiter and GeckoTerminal, so eight askers become sixteen fallback calls.

    Wrapping the whole chain fixes that and deadlocks. `market_for` is re-entered
    for the SAME mint from inside its own call tree -- the dormant-list card is
    one such path -- and with a flight held on the outer function that task ends
    up awaiting a future only it can resolve. Traced 2026-09-09: three entries,
    zero exits, and the suite went from 200 seconds to never finishing.

    So the flight lives on `get_market` alone, which is a leaf and cannot
    re-enter itself. That collapses the common case -- eight concurrent asks,
    one DexScreener call -- and leaves the refused-path duplication as a known
    cost rather than trading a real deadlock for it.
    """
    m = await get_market(client, mint)
    if (m or {}).get("priceUsd"):
        return m
    # Jupiter knows Solana and nothing else, so there is no point asking it
    # about a Base contract -- and a watch that failed here used to fail with
    # DexScreener's wording, which named the wrong culprit.
    if not _is_evm(mint):
        j = await jupiter_market(client, mint)
        _note("jup", bool(j))
        if j:
            return j
    g = await gecko_market(client, mint)
    _note("gecko", bool(g))
    return g or m


# A PATH, not a URL: `audit/gecko.get` asks the public host and, on its
# 429, CoinGecko onchain with the owner's keys (2026-10-21).
GECKO = "/networks/{}/tokens/{}/pools"


def _is_evm(address: str) -> bool:
    a = (address or "").strip()
    return len(a) == 42 and a[:2] == "0x"


async def gecko_market(client: httpx.AsyncClient, mint: str, chain=None) -> dict | None:
    """The same market shape again, from a third index that answers both chains.

    Two sources was one too few. DexScreener rate-limits by IP and this bot
    runs from one address -- measured at 48 refusals out of 49 calls in an
    hour -- and the only fallback behind it, Jupiter, covers Solana alone. So a
    Base watch had nothing behind DexScreener at all and failed outright, while
    Solana watches were riding on a fallback that was itself returning nothing
    fifteen times out of fifteen.

    GeckoTerminal is free, needs no key, and knows both networks. It is asked
    last because its pool list is shallower than DexScreener's, which matters
    for a card and does not matter at all for the one thing a watch needs: an
    address to listen to.
    """
    # Every EVM network, not just Base.
    #
    # This read "base" for anything starting 0x, so GeckoTerminal -- the LAST
    # index, the one reached only because DexScreener already refused -- was
    # asked about the Base network for Ethereum tokens and answered nothing.
    # The fallback that exists for exactly the rate-limited case was broken on
    # one of the two chains it was added to cover, and silently: no answer from
    # the last index is indistinguishable from a token nobody lists.
    #
    # Two calls at worst, on a path that only runs when the first index has
    # already failed. Caller passes `chain` when it knows, and then it is one.
    nets = ([chain.gecko] if chain is not None
            else ([c.gecko for c in _chains.EVM_CHAINS] if _is_evm(mint)
                  else ["solana"]))
    rows = []
    src = _gecko.SOURCE
    for net in nets:
        try:
            r, src = await _gecko.get(client, GECKO.format(net, mint),
                                      timeout=TIMEOUT)
            if r.status_code != 200:
                continue
            rows = (r.json() or {}).get("data") or []
            if rows:
                break
        except Exception:
            continue
    if not rows:
        return None

    # `net` is the one that answered, and the row below reports it as chainId
    # so the caller learns which chain this token is on rather than being told
    # the one that was guessed.
    def liq(p):
        try:
            return float((p.get("attributes") or {}).get("reserve_in_usd") or 0)
        except (TypeError, ValueError):
            return 0.0

    best = max(rows, key=liq)
    a = best.get("attributes") or {}
    rel = best.get("relationships") or {}

    def token_of(side):
        # Ids come back as "base_0x42..." or "solana_<mint>"; the address is
        # whatever follows the network name, which itself contains no
        # underscore on either of the two networks asked for here.
        raw = ((rel.get(side) or {}).get("data") or {}).get("id") or ""
        return raw.split("_", 1)[1] if "_" in raw else None

    def num(v):
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    # Which side of the pair the token we asked about is on.
    #
    # Not always the base side, and assuming so is not a small error: for one
    # Solana pool it returned the OTHER token's symbol and the OTHER token's
    # price -- $1,079 for a token worth a fraction of a cent -- and on Base it
    # would have handed the swap parser the wrong quote address, mispricing
    # every buy on the token.
    ours_is_base = (token_of("base_token") or "").lower() == mint.lower()
    name = a.get("name") or ""
    halves = [h.strip() for h in name.split("/")]
    out = {
        "symbol": (halves[0] if ours_is_base else
                   (halves[1] if len(halves) > 1 else halves[0])) or None,
        "name": name,
        "chainId": net,
        "dex": ((rel.get("dex") or {}).get("data") or {}).get("id"),
        "pairAddress": a.get("address"),
        "quoteAddress": token_of("quote_token" if ours_is_base else "base_token"),
        "priceUsd": num(a.get("base_token_price_usd" if ours_is_base
                              else "quote_token_price_usd")),
        "liquidityUsd": num(a.get("reserve_in_usd")),
        # Both of these describe the pool's base token, so they only belong to
        # us when we are it. Better absent than another token's valuation.
        "marketCap": (num(a.get("market_cap_usd")) or num(a.get("fdv_usd"))
                      if ours_is_base else None),
        "fdv": num(a.get("fdv_usd")) if ours_is_base else None,
        "volume24h": num((a.get("volume_usd") or {}).get("h24")),
        "change24h": num((a.get("price_change_percentage") or {}).get("h24")),
        "buys1h": ((a.get("transactions") or {}).get("h1") or {}).get("buys"),
        "sells1h": ((a.get("transactions") or {}).get("h1") or {}).get("sells"),
        "pools": [p.get("attributes", {}).get("address") for p in rows[:POOLS_WATCHED]
                  if liq(p) >= POOL_FLOOR and p.get("attributes", {}).get("address")],
        "pairCreatedAt": None,
        # "coingecko onchain" when the keyed fallback answered: the same
        # index on another host (`gecko.index_of` treats them as one).
        "source": src,
    }
    # Say when "marketCap" is the FDV standing in for a cap GeckoTerminal
    # did not report: a card labels it FDV, and a tracking baseline is not
    # compared against a real cap as if the two were one measurement.
    if ours_is_base and not num(a.get("market_cap_usd")) \
            and num(a.get("fdv_usd")):
        out["capIsFdv"] = True
    return out


# One entry per token, up to thirty, per network.
GECKO_MULTI = "/networks/{}/tokens/multi/{}"      # a path: `gecko.get`
GECKO_MULTI_MAX = 30


async def gecko_caps(client: httpx.AsyncClient, mints: list, on: dict | None = None) -> dict:
    """Market cap for many tokens, in one call per network. Caps, not rows.

    Deliberately not a market row, and not a pool list. This endpoint answers
    with token attributes and no pools at all, so it cannot fill the shape
    _fetch_market produces -- and a half-filled row is how a watch ends up
    registered against pools that came from nowhere. It returns {mint: cap} so
    it cannot be mistaken for the full read.

    It exists because the obvious version of this does not work. DexScreener's
    endpoint also takes a comma-separated list, but caps the response at thirty
    PAIRS across every address, so each token comes back with an arbitrary
    subset of its pools -- and the deepest pool, which every number on a card
    is read from, is often not in it. Measured on BONK: $330k deepest when
    asked alone, $155k when asked alongside two other tokens, and a third token
    dropped entirely. GeckoTerminal's is a real batch: one entry per token, no
    pair budget, and it agreed with DexScreener on BONK to within 0.05%.

    Only what came back is in the result, so a caller can still tell a token
    this could not price from one it priced at nothing.
    """
    rows = await gecko_batch(client, mints, on)
    # Market cap first, FDV only in its absence -- the same order and the
    # same preference as the single-token read, so the two cannot report
    # different valuations for one token.
    out: dict[str, float] = {}
    for m, r in rows.items():
        cap = r.get("marketCap") or r.get("fdv")
        if cap:
            out[m] = cap
    return out


async def gecko_batch(client: httpx.AsyncClient, mints: list,
                      on: dict | None = None) -> dict:
    """{mint: {marketCap, fdv, liquidityUsd, priceUsd, volume24h, source}} from
    GeckoTerminal's `tokens/multi` -- the one real batch (30 per call).

    The same call `gecko_caps` makes, keeping the fields that call already
    returned and threw away: the watch snapshot pass needs liquidity and
    volume beside the cap, and a second parser of the same response would
    be two places deciding one valuation. Still NOT a market row (no pools),
    and only tokens that came back are in the result.
    """
    out: dict[str, dict] = {}
    want = [m for m in dict.fromkeys(mints) if m]
    if not want:
        return out

    # Grouped by the chain the CALLER knows, because this cannot be derived.
    # It read "base" for every 0x address, so an Ethereum token in a watchlist
    # was priced against Gecko's Base network and came back with nothing --
    # rendering as a row with no market cap, which is what this whole fallback
    # exists to prevent. `on` maps mint -> chain key; anything missing from it
    # falls back to probing both EVM networks rather than assuming one.
    on = on or {}
    by_net: dict[str, list] = {}
    for m in want:
        named = _chains.get(on.get(m)) if on.get(m) else None
        if named is not None:
            by_net.setdefault(named.gecko, []).append(m)
        elif _is_evm(m):
            for c in _chains.EVM_CHAINS:
                by_net.setdefault(c.gecko, []).append(m)
        else:
            by_net.setdefault("solana", []).append(m)

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    for net, group in by_net.items():
        for i in range(0, len(group), GECKO_MULTI_MAX):
            chunk = group[i:i + GECKO_MULTI_MAX]
            # Keyed by lowercase: EVM addresses come back checksummed, and the
            # result is keyed the way the caller spelled it.
            asked = {m.lower(): m for m in chunk}
            try:
                r, src = await _gecko.get(
                    client, GECKO_MULTI.format(net, ",".join(chunk)),
                    timeout=TIMEOUT)
                if r.status_code != 200:
                    _note("gecko", False)
                    continue
                rows = (r.json() or {}).get("data") or []
            except Exception:
                _note("gecko", False)
                continue

            _note("gecko", bool(rows))
            for t in rows:
                a = t.get("attributes") or {}
                addr = (a.get("address") or "").lower()
                if addr not in asked:
                    continue
                # Cap and FDV kept APART here, so a writer can store which
                # one it holds (`repo.cap_of`); `gecko_caps` applies the
                # market-cap-first order every other reader uses.
                row = {"marketCap": num(a.get("market_cap_usd")) or None,
                       "fdv": num(a.get("fdv_usd")) or None,
                       "liquidityUsd": num(a.get("total_reserve_in_usd")),
                       "priceUsd": num(a.get("price_usd")),
                       "volume24h": num((a.get("volume_usd") or {}).get("h24")),
                       "source": src}
                if any(row[k] is not None for k in
                       ("marketCap", "fdv", "liquidityUsd", "priceUsd")):
                    out[asked[addr]] = row
    return out



# ---------------------------------------------------------------------------
# ONE JUPITER SEARCH PER MINT, cached briefly and recorded.
#
# Three functions asked the SAME URL for the SAME mint and parsed three
# different fields out of the one answer: `jupiter_market` (price, cap,
# liquidity), `jupiter_holders` (the holder count) and `_from_jupiter`
# (creation time, dev, launchpad). A /scan ran all three, so one card cost
# three identical requests -- and two of them recorded nothing, so API
# Usage reported a third of what Jupiter was actually being asked for.
#
# The cache is short on purpose. It exists to collapse the calls ONE page
# build makes, not to serve a stale price: ten seconds is longer than a
# scan's own fan-out and shorter than anything a reader would notice.
_JUP_TOKEN_TTL = 10.0
_jup_tokens: dict = {}
_jup_flights: dict = {}


async def _jupiter_token(client: httpx.AsyncClient, mint: str) -> dict | None:
    """Jupiter's row for one mint: cached, single-flighted and recorded."""
    hit = _jup_tokens.get(mint)
    if hit and time.time() - hit[0] < _JUP_TOKEN_TTL:
        _note_cached("jup")
        return hit[1]

    async def fetch():
        try:
            r = await client.get(JUP, params={"query": mint}, timeout=TIMEOUT)
            if r.status_code != 200:
                _note("jup", False, r.status_code)
                return None
            body = r.json()
            items = (body if isinstance(body, list)
                     else (body.get("tokens") or [body]))
            t = next((x for x in items if x and x.get("id") == mint), None)
        except Exception:                                    # noqa: BLE001
            _note("jup", False)
            return None
        _note("jup", bool(t))
        return t

    t = await _single(_jup_flights, mint, fetch)
    # Only a real answer is cached, for the same reason `get_market` only
    # caches one: a cached failure turns one refusal into ten seconds of
    # pretending the token does not exist.
    if t:
        _jup_tokens[mint] = (time.time(), t)
        if len(_jup_tokens) > 200:
            for old in sorted(_jup_tokens,
                              key=lambda k: _jup_tokens[k][0])[:100]:
                del _jup_tokens[old]
    return t


async def jupiter_market(client: httpx.AsyncClient, mint: str) -> dict | None:
    """The same market shape, from Jupiter instead of DexScreener.

    Used when DexScreener has nothing, which for a launchpad token is most of
    its first hours: the pair only appears there once the curve migrates, and
    until then a card built from DexScreener alone has no price, no market cap,
    no liquidity and no volume -- which is exactly what somebody was shown for
    a token Jupiter had priced all along.

    Jupiter indexes the bonding curve from the first trade, and hands back
    rather more than the price: the holder count, both authorities and the
    creation time come free in the same call.
    """
    return _jup_row(await _jupiter_token(client, mint), mint)


# How many mints one Jupiter search may carry.
#
# MEASURED, not assumed -- 2026-09-11, against the live endpoint: 2 mints
# returned 2 rows, 4 returned 4, and 8 returned 8, with the market caps
# agreeing with the single-token reads to 0.013% and 0.000%.
#
# That measurement is the whole point. CLAUDE.md records DexScreener's
# multi-address endpoint looking exactly like a batch and NOT being one: it
# caps at 30 pairs across all addresses, so tokens come back with an
# arbitrary subset of their pools and some come back missing entirely. The
# only way to tell the two apart is to compare a batch read against single
# reads on live data, which is what was done here.
#
# Eight because eight is what was verified. `watch.MAX_PER_CHAT` is 10, so a
# full watchlist is two calls rather than ten -- and relying on a ceiling
# nobody measured to save one more call would be the DexScreener mistake
# again.
JUP_BATCH = 8


async def jupiter_markets(client: httpx.AsyncClient, mints: list) -> dict:
    """Market rows for many mints at once. Returns {mint: row}.

    A mint Jupiter does not know is simply absent, which the caller renders as
    unknown rather than as a token with no market.
    """
    want = [m for m in (mints or []) if m]
    out: dict = {}
    for i in range(0, len(want), JUP_BATCH):
        chunk = want[i:i + JUP_BATCH]
        try:
            r = await client.get(JUP, params={"query": ",".join(chunk)},
                                 timeout=TIMEOUT)
            if r.status_code != 200:
                _note("jup", False, r.status_code)
                continue
            body = r.json()
            items = body if isinstance(body, list) else (body.get("tokens") or [])
        except Exception:                                    # noqa: BLE001
            _note("jup", False)
            continue
        by_id = {t.get("id"): t for t in items if isinstance(t, dict)}
        found = 0
        for m in chunk:
            row = _jup_row(by_id.get(m), m)
            if row:
                out[m] = row
                found += 1
        _note("jup", bool(found))
    return out


def _jup_row(t: dict | None, mint: str) -> dict | None:
    """One Jupiter token object as the market shape every card reads.

    Split out so the single read and the batch cannot describe one token
    differently -- the drift `audit/worth.py` exists to make inexpressible,
    one layer further out.
    """
    if not t or not t.get("usdPrice"):
        return None

    d24, d1 = t.get("stats24h") or {}, t.get("stats1h") or {}
    audit = t.get("audit") or {}
    created = _iso_to_unix((t.get("firstPool") or {}).get("createdAt"))

    def _vol(stats):
        buy, sell = stats.get("buyVolume"), stats.get("sellVolume")
        return (buy or 0) + (sell or 0) if (buy or sell) else None

    return {
        "source": "jupiter",
        "mint": mint,
        "name": t.get("name"),
        "symbol": t.get("symbol"),
        "priceUsd": t.get("usdPrice"),
        "marketCap": t.get("mcap"),
        "fdv": t.get("fdv"),
        # Jupiter's liquidity is the pool's total value, the same figure
        # DexScreener reports, so the ratio on the card means the same thing.
        "liquidityUsd": t.get("liquidity"),
        "volume24h": _vol(d24),
        "volume1h": _vol(d1),
        "change24h": d24.get("priceChange"),
        "change1h": d1.get("priceChange"),
        "buys1h": d1.get("numBuys"),
        "sells1h": d1.get("numSells"),
        "buys24h": d24.get("numBuys"),
        "sells24h": d24.get("numSells"),
        "pairAddress": (t.get("firstPool") or {}).get("id"),
        # Jupiter knows one pool; the deeper list comes from DexScreener once
        # the curve migrates and it is listed there.
        "pools": [x for x in [(t.get("firstPool") or {}).get("id")] if x],
        "pairCreatedAt": created * 1000 if created else None,
        "dex": t.get("launchpad") or "launchpad",
        # The provider's launchpad field, RAW and None when absent. `dex`
        # above falls back to the literal word "launchpad", which is fine for
        # a card and useless as evidence -- attribution needs to know when
        # Jupiter said nothing.
        "launchpad": t.get("launchpad"),
        "pairCount": 1,
        "holderCount": t.get("holderCount"),
        # Both are stated as "disabled", which is the same fact the mint
        # account carries -- kept so a card built from Jupiter alone can still
        # answer the first question anybody asks about a new token.
        "mintAuthorityDisabled": audit.get("mintAuthorityDisabled"),
        "freezeAuthorityDisabled": audit.get("freezeAuthorityDisabled"),
        "website": t.get("website"),
        "twitter": t.get("twitter"),
        "telegram": t.get("telegram"),
    }


async def _from_jupiter(client: httpx.AsyncClient, mint: str) -> dict | None:
    """Jupiter reports firstPool.createdAt, which for a launchpad token is the
    mint transaction itself. Also hands back the dev wallet and launchpad free.
    """
    t = await _jupiter_token(client, mint)
    if not t:
        return None

    iso = (t.get("firstPool") or {}).get("createdAt") or t.get("createdAt")
    ts = _iso_to_unix(iso)
    if not ts:
        return None
    return {
        "mintedTs": ts,
        "mintedSource": "jupiter",
        "dev": t.get("dev"),
        "launchpad": t.get("launchpad"),
    }


async def get_creation(client: httpx.AsyncClient, mint: str, market: dict | None) -> dict:
    """When was this mint actually created?

    The obvious answer — walk getSignaturesForAddress back to the oldest
    signature on the mint — does not work on anything that trades. Every
    Token-2022 transferChecked and every swap puts the mint in the account keys,
    so an active memecoin accumulates hundreds of thousands of signatures.
    Paging back half a million on one token still did not reach the start.

    Both sources below are indexes, not the chain, so treat the result as "first
    observed" rather than proof. Never raises: an unknown creation time is
    reported as unknown, because a wrong one that looks precise is worse.
    """
    try:
        jup = await _from_jupiter(client, mint)
        if jup:
            return jup
    except Exception:
        pass  # fall through to the market fallback

    # The oldest pool DexScreener knows about. Later than the mint by however
    # long the deployer waited to add liquidity, so it is an upper bound. Must be
    # the earliest pair, not the deepest — a migrated token's biggest pool was
    # created at migration, which on one token was 23 days after the mint.
    ts = (market or {}).get("earliestPairCreatedAt")
    if isinstance(ts, (int, float)) and ts > 0:
        return {"mintedTs": int(ts // 1000), "mintedSource": "dexscreener-pair"}
    return {"mintedTs": None, "mintedSource": None}


def _iso_to_unix(iso: str | None) -> int | None:
    if not iso:
        return None
    from datetime import datetime
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except Exception:
        return None
