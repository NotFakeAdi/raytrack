"""One fast look at a token: what /scan opens with, without the two minutes.

A scan reads every holder's first transaction, which is where its time goes and
also where its value is. Most of the time the question is smaller than that --
what is this, what is it worth, is anyone trading it -- and that question is
answerable in about a second from indexes that are already wired up.

So this is the cheap front door. DexScreener for price and flow, the mint
account for what can still be done to the supply, and the token accounts for
how concentrated it is. Three reads, run together, none of them fatal: a token
with no pool yet still has a mint, and a mint that will not load still has a
price.

The holder pass is capped hard. Paging every account of a forty-thousand-holder
token is a scan's job, not a quote's, so it stops early and says the count is a
floor rather than quietly reporting a wrong number.
"""
import asyncio
import os
import time

import httpx

from .helius import Helius
from .market import get_market
from .solana import SolanaAdapter, exclusion_kind

COUNT_PAGES = 3        # 3,000 token accounts, purely to count holders
COUNT_BUDGET = 4.0     # seconds; a bigger token just reports a floor
CHAIN_BUDGET = 12.0    # seconds; past this the card ships without the chain half
TOP_N = 10             # the concentration line everyone reads first


async def _concentration(h, sol, mint: str, supply: int) -> dict | None:
    """The biggest holders, by balance, with the pools taken out.

    Three calls: the twenty largest token accounts, who owns them, and whether
    those owners are programs. The last one matters more than it sounds -- on
    most tokens the largest account by a distance is the liquidity pool, and a
    concentration line that counts it is describing the DEX rather than anybody
    holding the token.
    """
    try:
        largest = await h.largest_accounts(mint)
    except Exception:
        return None
    if not largest or not supply:
        return None

    accounts = [a["address"] for a in largest if a.get("address")]
    infos = await h.get_multiple_accounts(accounts)
    owners: dict[str, str] = {}
    for addr in accounts:
        parsed = (((infos.get(addr) or {}).get("data") or {})
                  .get("parsed", {}).get("info", {}) or {})
        if parsed.get("owner"):
            owners[addr] = parsed["owner"]

    owner_infos = await h.get_multiple_accounts(sorted(set(owners.values())))
    wallets: list[float] = []
    pooled = 0.0
    for a in largest:
        amount = int(a.get("amount") or 0)
        if not amount:
            continue
        share = amount / supply * 100
        owner = owners.get(a["address"])
        # No owner resolved means the account did not parse; treating it as a
        # wallet would inflate the number, so it is counted as neither.
        if not owner:
            continue
        if exclusion_kind(owner, owner_infos.get(owner)):
            pooled += share
            continue
        wallets.append(share)

    return {"top": wallets[:TOP_N], "top10Pct": sum(wallets[:TOP_N]),
            "pooledPct": pooled, "ofSupply": True}

async def _chain(mint: str) -> dict:
    """The mint account and the holder spread, or as much of either as loads."""
    out: dict = {}
    async with Helius(os.getenv("HELIUS_API_KEY", "")) as h:
        sol = SolanaAdapter(h)
        try:
            out["token"] = await sol.get_token(mint)
        except Exception:
            out["token"] = None
        supply = (out.get("token") or {}).get("supply") or 0

        # The holder COUNT and the concentration answer different questions and
        # neither waits on the other. Counting means paging, a call per
        # thousand holders, capped hard and reported as a floor: knowing there
        # are "4,000+" is worth a second, knowing the exact number of a hundred
        # thousand is not.
        async def count():
            try:
                page = await asyncio.wait_for(
                    sol.get_holders(mint, top_n=1, max_pages=COUNT_PAGES),
                    COUNT_BUDGET)
            except Exception:
                # Running out of budget IS an answer -- it takes a lot of
                # holders to page for four seconds. The card drops the number
                # rather than the whole line, which still has the
                # concentration in it.
                return None, True
            return page.unique_owners, page.total_accounts >= COUNT_PAGES * 1000

        conc, counted = await asyncio.gather(
            _concentration(h, sol, mint, supply), count(),
            return_exceptions=True)
        if isinstance(conc, BaseException):
            conc = None
        owners, capped = counted if isinstance(counted, tuple) else (None, None)

        if conc or owners is not None or capped:
            out["holders"] = {"owners": owners, "capped": capped, **(conc or {})}
    return out


async def quote(client: httpx.AsyncClient, mint: str) -> dict:
    """Everything the card needs. Never raises: missing halves are said so."""
    started = time.time()
    # Bounded rather than merely awaited: a token with a million accounts pages
    # forever, and a quote that takes twenty seconds is not a quote. The market
    # half is what people came for, so it ships with or without the other one.
    market, chain = await asyncio.gather(
        get_market(client, mint),
        asyncio.wait_for(_chain(mint), CHAIN_BUDGET),
        return_exceptions=True,
    )
    if isinstance(market, BaseException):
        market = None
    if isinstance(chain, BaseException):
        chain = {}

    token = (chain or {}).get("token") or {}
    m = market or {}
    age = None
    if m.get("pairCreatedAt"):
        age = max(0, int(time.time() - m["pairCreatedAt"] / 1000))

    liq, mcap = m.get("liquidityUsd"), m.get("marketCap") or m.get("fdv")
    return {
        "mint": mint,
        "found": bool(market or token),
        "name": m.get("name") or token.get("name"),
        "symbol": m.get("symbol") or token.get("symbol"),
        "market": m,
        "token": token,
        "holders": (chain or {}).get("holders"),
        "ageSeconds": age,
        # Liquidity against market cap: the multiple every card prints, and the
        # one number that says how much of the price is real.
        "liqRatio": (mcap / liq) if (liq and mcap) else None,
        "tookMs": int((time.time() - started) * 1000),
    }
