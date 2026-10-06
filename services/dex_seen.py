"""Tokens that are ON the dex, not only ones we watched arrive.

THE GAP THIS CLOSES, and it is the one that made the radar look broken.
`deploy_feed` reads `new_pools`, which by its own measurement covers
about thirty seconds of Solana per page -- fifty-five thousand new pools
a day against three pages a minute, with 9% of those calls rate-limited
in production. A pool missed in a gap is missed FOR EVER, because
`new_pools` never shows it again. Reported with a contract that had
$233k of FDV, $22k of liquidity and $149k of daily volume and was simply
not there: "this should be up there but its not and countless ca's like
this".

`pools` (top by volume) and `trending_pools` answer the other question:
not "what was just made" but "what is being traded". Measured on Solana,
one page of `pools` spans ages from 0 to 1,187 days -- which is what a
DEX RADAR is supposed to see, and what a launch feed structurally cannot.

AND THEY ARRIVE PRICED. The pool payload carries fdv, reserve, 24h
volume, the venue and the pool's own age, so a token from here needs no
follow-up call to be judged -- unlike the paid feed, which reports who
spent and nothing about the market.

NOT a chain-wide scan. These are two bounded lists per chain, a handful
of pages each, on the ten-minute pass rather than the one-minute one --
GeckoTerminal's free tier 429s past roughly thirty calls a minute and
`deploy_feed` already spends eight of them.
"""
from __future__ import annotations

import asyncio
import time

from audit import chains as _chains
from data import engine
from data.models import norm_address
from data.repo import safe

GT = "https://api.geckoterminal.com/api/v2"

#: Pages per list, per chain. Solana carries most of the volume and most
#: of the misses, so it takes the lot; the rest move less between passes.
#:
#: TEN IS THE WALL, not a choice: page 11 returns HTTP 401 "your request
#: exceeds the allowed range", measured. So the deepest this source can
#: ever see is 200 pools per list per chain, and saying that plainly
#: matters more than the number -- it is a bounded sample of what is
#: traded, not the exchange.
PAGES = {"solana": 6}
DEFAULT_PAGES = 1

#: As deep as the free tier will go, for the same reason.
MAX_PAGES = 10

#: The two questions, and they are different: what is traded most, and
#: what is moving. A token can be in one and not the other.
LISTS = (("top", "pools"), ("trending", "trending_pools"))

_HTTP_TIMEOUT = 15

#: Seconds between calls, and it is not optional.
#:
#: Sixteen calls fired back to back took 1.5 seconds and GeckoTerminal
#: 429'd everything after the sixth -- every chain but Solana got
#: nothing, measured. Its free tier allows roughly thirty calls a minute
#: and `deploy_feed` already spends eight of them every minute, so this
#: paces itself to about twenty a minute and runs on the ten-minute pass
#: where that is a rounding error.
PAGE_PAUSE = 3.0


def _token_of(rel: dict, net: str) -> str | None:
    """The base token's address out of a pool relationship.

    GeckoTerminal ids are `<network>_<address>`, and the network prefix
    is ITS name for the chain, not ours -- so it is stripped by length
    rather than by splitting on the underscore, which a Solana base58
    address can itself contain.
    """
    got = ((rel.get("base_token") or {}).get("data") or {}).get("id")
    if not got:
        return None
    got = str(got)
    pre = f"{net}_"
    return got[len(pre):] if got.startswith(pre) else got


def shape(chain: str, net: str, kind: str, row: dict) -> dict | None:
    """One pool as a universe row, or None if it is not usable."""
    if not isinstance(row, dict):
        return None
    a = row.get("attributes") or {}
    raw = _token_of(row.get("relationships") or {}, net)
    if not raw:
        return None
    token = norm_address(chain, raw)
    if not token:
        return None
    # The pool is named "BASE / QUOTE"; the base symbol is the token's.
    name = str(a.get("name") or "")
    symbol = name.split("/")[0].strip() or None
    return {
        "chain": chain,
        "token": token,
        "symbol": symbol[:32] if symbol else None,
        "venue": ((row.get("relationships") or {}).get("dex") or {}
                  ).get("data", {}).get("id"),
        **numbers(a),
        "kind": kind,
    }


def numbers(a: dict) -> dict:
    """A pool's market numbers from its GeckoTerminal attributes.

    Shared with the radar's venue pass, whose `tokens/multi` response
    carries the same pool objects -- it was reading the venue off them
    and throwing these away.
    """
    a = a or {}
    born = a.get("pool_created_at")
    return {
        # MARKET CAP WHERE THE FEED HAS ONE, FDV OTHERWISE, and which is
        # which is not flattened: they are different numbers and a
        # threshold set against one is being applied to the other.
        "fdv_usd": _num(a.get("fdv_usd")),
        "mcap_usd": _num(a.get("market_cap_usd")),
        "liq_usd": _num(a.get("reserve_in_usd")),
        "vol24h_usd": _num((a.get("volume_usd") or {}).get("h24")),
        "change24h_pct": _num(
            (a.get("price_change_percentage") or {}).get("h24")),
        # THE TRADE COUNTS ARE IN THIS PAYLOAD ALREADY, and were being
        # thrown away. `transactions.h24` carries buys, sells, buyers and
        # sellers for the day -- five of the radar's conditions, free, in
        # a response we were parsing anyway. Without them a token from
        # this source could not answer a buy, sell or unique-buyer bound
        # at all, and `passes` refused it for a field nobody had read.
        "buys_24h": _int((a.get("transactions") or {}).get("h24", {})
                         .get("buys")),
        "sells_24h": _int((a.get("transactions") or {}).get("h24", {})
                          .get("sells")),
        "buyers_24h": _int((a.get("transactions") or {}).get("h24", {})
                           .get("buyers")),
        "pool_created_at": _ts(born),
    }


def _int(v):
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _num(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _ts(v):
    if not v:
        return None
    try:
        import datetime as dt
        return int(dt.datetime.fromisoformat(
            str(v).replace("Z", "+00:00")).timestamp())
    except Exception:                                        # noqa: BLE001
        return None


@safe(dict)
def record(rows: list) -> dict:
    """Store a pass. Idempotent by (chain, token), newest reading wins.

    `first_seen_at` is write-once like every other first-seen here, and
    `pool_created_at` is kept from whichever read knew it -- a later page
    that omits the date must not erase the age.

    `market_at` is stamped only when the row carries a number, because it
    is what the radar reads to decide whether liquidity is today's.
    """
    from data.repo import graduated_venue_sql
    t = int(time.time())
    out = {"seen": len(rows or []), "written": 0}
    for r in rows or []:
        priced = any(r.get(k) is not None for k in
                     ("fdv_usd", "mcap_usd", "liq_usd", "vol24h_usd"))
        engine.execute(
            "INSERT INTO dex_pools(chain,token,symbol,venue,fdv_usd,"
            "mcap_usd,liq_usd,vol24h_usd,change24h_pct,buys_24h,"
            "sells_24h,buyers_24h,pool_created_at,"
            "kind,first_seen_at,last_seen_at,market_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,token) DO UPDATE SET "
            "symbol=COALESCE(excluded.symbol, dex_pools.symbol), "
            f"venue={graduated_venue_sql()}, "
            "market_at=COALESCE(excluded.market_at, dex_pools.market_at), "
            "fdv_usd=COALESCE(excluded.fdv_usd, dex_pools.fdv_usd), "
            "mcap_usd=COALESCE(excluded.mcap_usd, dex_pools.mcap_usd), "
            "liq_usd=COALESCE(excluded.liq_usd, dex_pools.liq_usd), "
            "vol24h_usd=COALESCE(excluded.vol24h_usd, "
            "dex_pools.vol24h_usd), "
            "change24h_pct=COALESCE(excluded.change24h_pct, "
            "dex_pools.change24h_pct), "
            "buys_24h=COALESCE(excluded.buys_24h, dex_pools.buys_24h), "
            "sells_24h=COALESCE(excluded.sells_24h, dex_pools.sells_24h), "
            "buyers_24h=COALESCE(excluded.buyers_24h, "
            "dex_pools.buyers_24h), "
            "pool_created_at=COALESCE(dex_pools.pool_created_at, "
            "excluded.pool_created_at), "
            "kind=excluded.kind, last_seen_at=excluded.last_seen_at",
            (r["chain"], r["token"], r.get("symbol"), r.get("venue"),
             r.get("fdv_usd"), r.get("mcap_usd"), r.get("liq_usd"),
             r.get("vol24h_usd"), r.get("change24h_pct"),
             r.get("buys_24h"), r.get("sells_24h"), r.get("buyers_24h"),
             r.get("pool_created_at"), r.get("kind"), t, t,
             t if priced else None), write=True)
        out["written"] += 1
    return out


async def poll(client, chains_on: set | None = None) -> dict:
    """Read both lists for every enabled chain. Never raises.

    A refused page ends THAT list for THAT chain and the rest still run:
    losing one page is a smaller loss than losing the pass, and
    GeckoTerminal refuses often enough that treating it as fatal would
    mean never finishing one.
    """
    out = {"calls": 0, "seen": 0, "written": 0, "failed": []}
    rows: list = []
    for ch in _chains.ALL:
        if chains_on is not None and ch.key not in chains_on:
            continue
        net = getattr(ch, "gecko", None)
        if not net:
            continue
        for kind, path in LISTS:
            depth = min(PAGES.get(ch.key, DEFAULT_PAGES), MAX_PAGES)
            for page in range(1, depth + 1):
                try:
                    if out["calls"]:
                        await asyncio.sleep(PAGE_PAUSE)
                    res = await client.get(
                        f"{GT}/networks/{net}/{path}",
                        params={"page": page}, timeout=_HTTP_TIMEOUT)
                    out["calls"] += 1
                    if res.status_code == 429:
                        # COOL OFF, DO NOT GIVE UP ON THE CHAIN. A 429 is
                        # the shared budget being spent elsewhere, not a
                        # refusal of this list.
                        out["failed"].append(f"{ch.key}/{kind}p{page}: 429")
                        await asyncio.sleep(PAGE_PAUSE * 3)
                        break
                    if res.status_code != 200:
                        out["failed"].append(
                            f"{ch.key}/{kind}p{page}: {res.status_code}")
                        break
                    got = (res.json() or {}).get("data") or []
                    if not got:
                        break
                    for raw in got:
                        shaped = shape(ch.key, net, kind, raw)
                        if shaped:
                            rows.append(shaped)
                except Exception as e:                       # noqa: BLE001
                    out["failed"].append(
                        f"{ch.key}/{kind}p{page}: {type(e).__name__}")
                    break
    # One row per token before the write: the two lists overlap heavily
    # and a token in both is one token, not two writes on the single
    # connection everything else queues behind.
    best: dict = {}
    for r in rows:
        best[(r["chain"], r["token"])] = r
    done = record(list(best.values())) or {}
    out["seen"] = done.get("seen", 0)
    out["written"] = done.get("written", 0)
    return out


@safe(list)
def universe(limit: int = 1000, chain: str | None = None,
             since: int | None = None) -> list[dict]:
    """What is on the dex, shaped like a radar universe row.

    Ordered by what is actually being traded rather than by when it was
    found: these are not launches and "newest" is not the useful order
    for them.
    """
    where, args = ["1=1"], []
    if chain:
        where.append("chain = ?")
        args.append(chain)
    if since:
        where.append("COALESCE(pool_created_at, first_seen_at) >= ?")
        args.append(int(since))
    # READ TODAY FIRST. Ordered by volume alone, a pool whose $2M day was
    # three weeks ago outranked one trading now, and the 600-row page
    # filled with numbers nobody had looked at since.
    return engine.query(
        f"SELECT * FROM dex_pools WHERE {' AND '.join(where)} "
        f"ORDER BY CASE WHEN COALESCE(market_at, 0) >= ? THEN 0 ELSE 1 END, "
        f"COALESCE(vol24h_usd, 0) DESC LIMIT ?",
        (*args, int(time.time()) - 86400, int(limit))) or []
