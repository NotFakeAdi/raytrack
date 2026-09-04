"""Market context and mint date, from free keyless indexes.

DexScreener for price, liquidity and pools. Jupiter for creation time, falling
back to the earliest DexScreener pair.

Deliberately non-fatal throughout: a token with no pair yet is still worth
auditing, and none of the holder analysis depends on any of this.
"""
import httpx

DEX = "https://api.dexscreener.com/latest/dex/tokens/{}"
JUP = "https://lite-api.jup.ag/tokens/v2/search"
TIMEOUT = 8.0


async def get_market(client: httpx.AsyncClient, mint: str) -> dict | None:
    try:
        r = await client.get(DEX.format(mint), timeout=TIMEOUT)
        if r.status_code != 200:
            return None
        pairs = (r.json() or {}).get("pairs") or []
        if not pairs:
            return None

        # Deepest pool is the one that matters; the rest are usually dust forks.
        best = max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)

        # The earliest pool across every pair, which is a different pair from the
        # deepest one on any token that has migrated. It is the fallback estimate
        # of creation time, and the only pool that existed when the earliest
        # holders bought — so audit/prices.py falls back to it when the deepest
        # pool's candle history starts after the first entry.
        dated = [p for p in pairs if p.get("pairCreatedAt")]
        earliest = min(dated, key=lambda p: p["pairCreatedAt"]) if dated else None

        liq = (best.get("liquidity") or {}).get("usd")
        # Kept because they arrive in the same response and cost nothing extra:
        # the short windows are what tells you whether a 24h number is still
        # happening, and the buy/sell split is the cheapest read on pressure.
        txns = best.get("txns") or {}
        vol = best.get("volume") or {}
        chg = best.get("priceChange") or {}
        info = best.get("info") or {}
        socials = {s.get("type", "").lower(): s.get("url")
                   for s in (info.get("socials") or []) if s.get("url")}
        base = best.get("baseToken") or {}
        return {
            "name": base.get("name"),
            "symbol": base.get("symbol"),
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
            "earliestPairCreatedAt": earliest.get("pairCreatedAt") if earliest else None,
            "earliestPairAddress": earliest.get("pairAddress") if earliest else None,
            "dex": best.get("dexId"),
            "pairAddress": best.get("pairAddress"),
            "priceUsd": float(best["priceUsd"]) if best.get("priceUsd") else None,
            "liquidityUsd": liq,
            "fdv": best.get("fdv"),
            "marketCap": best.get("marketCap"),
            "volume24h": ((best.get("volume") or {}).get("h24")),
            "change24h": ((best.get("priceChange") or {}).get("h24")),
            "pairCreatedAt": best.get("pairCreatedAt"),
            "url": best.get("url"),
            "pairCount": len(pairs),
        }
    except Exception:
        return None


async def _from_jupiter(client: httpx.AsyncClient, mint: str) -> dict | None:
    """Jupiter reports firstPool.createdAt, which for a launchpad token is the
    mint transaction itself. Also hands back the dev wallet and launchpad free.
    """
    r = await client.get(JUP, params={"query": mint}, timeout=TIMEOUT)
    if r.status_code != 200:
        return None
    body = r.json()
    items = body if isinstance(body, list) else (body.get("tokens") or [body])
    t = next((x for x in items if x and x.get("id") == mint), items[0] if items else None)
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
