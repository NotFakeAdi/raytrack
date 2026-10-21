"""Token metadata, price, holdings and trade links, via Helius."""
import asyncio
import time, httpx
from config import HELIUS_KEY

_cache: dict[str, tuple[float, dict]] = {}
TTL = 120
RPC = "https://mainnet.helius-rpc.com/?api-key={}"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Content-Type": "application/json"}

# Helius `source` values -> how a human would say it.
VENUES = {
    "PUMP_FUN": "Pump.fun", "PUMP_AMM": "PumpSwap", "JUPITER": "Jupiter",
    "RAYDIUM": "Raydium", "ORCA": "Orca", "METEORA": "Meteora",
    "PHOENIX": "Phoenix", "LIFINITY": "Lifinity", "OKX_DEX_ROUTER": "OKX",
    "DFLOW": "DFlow", "OPENBOOK": "OpenBook", "FLUXBEAM": "FluxBeam",
    "MOONSHOT": "Moonshot", "VIRTUALS": "Virtuals", "BONKSWAP": "BonkSwap",
    "RAYDIUM_CLMM": "Raydium CLMM", "UNKNOWN": "",
    # Not venues: a program Helius names when it names no exchange. The
    # tracked trade card prints "on {venue}" (owner 2026-10-14) and must
    # never say a swap happened "on System Program".
    "SYSTEM_PROGRAM": "", "SOLANA_PROGRAM_LIBRARY": "",
}


def venue(source: str | None) -> str:
    if not source:
        return ""
    return VENUES.get(source, source.replace("_", " ").title())


async def _rpc(client: httpx.AsyncClient, method: str, params):
    """One Helius RPC on the alert key, behind its quota state
    (`audit/helius_quota`): while the allowance is used up the call is
    skipped -- no request -- and raises, which every caller here already
    reads as "could not read" (None, never 0)."""
    from audit import helius_quota as HQ
    # THE KEY RING (owner, 2026-10-20): the alert key, then HELIUS_API_KEYS,
    # then the history key -- a used-up key is skipped, a "max usage" refusal
    # asks the next one. Every key used up raises as before.
    last = HQ.ALERT
    for label, key in HQ.ring(HELIUS_KEY) or [(HQ.ALERT, HELIUS_KEY)]:
        last = label
        gate = HQ.admit(label)
        if gate == HQ.SKIP:
            continue
        if gate == HQ.PROBE:
            from audit.helius import quota_probe
            try:
                await quota_probe(client, key, label)
            except HQ.QuotaExhausted:
                continue
        r = await client.post(RPC.format(key), headers=UA, timeout=20,
                              json={"jsonrpc": "2.0", "id": "1",
                                    "method": method, "params": params})
        code = getattr(r, "status_code", None)
        if isinstance(code, int) and code >= 400 and HQ.observe(
                label, getattr(r, "text", "") or "", status=code):
            continue
        j = r.json()
        err = j.get("error") if isinstance(j, dict) else None
        if err and HQ.observe(label, str((err.get("message")
                                          if isinstance(err, dict) else err))):
            continue
        return j
    raise HQ.QuotaExhausted(last)


#: A SOL price read this recently still values a trade -- the ledger's rule
#: (`app.LEG_PRICE_MAX_AGE` is this number) and, on a failed read, the card's
#: and the watch judge's. ONE number: the watchlist lane held a failure's
#: fallback to 600 s (`SOL_STALE_OK`) while the accuracy lane tied it to the
#: ledger's 1800 s; merged (wf/integrate-3) they are this one, so a card and
#: the ledger value a leg alike.
SOL_PRICE_USABLE = 1800

#: After a failed SOL price read, the next is not asked for this long: a
#: Helius outage (or a used-up allowance) must not cost every webhook leg a
#: 20-second timeout. TTL, not less: the old code cached a failure as 0.0
#: for TTL, and a shorter backoff re-asked a failing Helius four times as
#: often on the webhook path (second review of the 2026-10-20 accuracy
#: branch). The failure itself is remembered apart, `_cache["__sol_fail__"]`.
SOL_RETRY_S = TTL

#: The ONE SOL price read in flight, per event loop: every leg that arrives
#: while it runs (up to its 20-second timeout) waits for it instead of
#: starting its own Helius RPC (the same review). Removed when it finishes.
_sol_inflight: dict = {}


def _last_sol_price(now: float | None = None) -> float | None:
    """The last GOOD SOL price while it is still usable, else None --
    unread, never a stale number passed off as today's, and never 0.0: a
    caller that multiplied by 0.0 valued a SOL-paid buy at a known $0."""
    hit = _cache.get("__sol__")
    now = time.time() if now is None else now
    if hit and (hit[1] or {}).get("p") and now - hit[0] <= SOL_PRICE_USABLE:
        return hit[1]["p"]
    return None


async def sol_price(client: httpx.AsyncClient) -> float | None:
    """SOL in dollars, or None when it could not be read.

    A failed read used to be CACHED as 0.0 for two minutes -- over a good
    price -- and every caller multiplied by it: a watched SOL-paid buy was
    then a known $0 and dropped under the size floor in silence (the
    2026-10-21 watchlist audit; a quota refusal from `_rpc` was enough),
    and a tracked card said "(USD unpriced)" while every leg
    `app._record_leg` stored for the next 15 minutes went in with no cost
    basis -- every later sale of those bags "Realised unknown" (review of
    the owner's 2026-10-20 "not accuracy in ... bought, sold").

    Now `__sol__` only ever holds a price that was READ (its timestamp is
    when, which `app._record_leg` relies on); a failure is remembered apart
    (`__sol_fail__`, SOL_RETRY_S) and answers the last good price while it
    is usable (SOL_PRICE_USABLE, the ledger's own bound), else None. Every
    caller treats a falsy price as unread. One read at a time
    (`_sol_inflight`): the legs arriving while it runs share it.
    """
    now = time.time()
    hit = _cache.get("__sol__")
    if hit and now - hit[0] < TTL and (hit[1] or {}).get("p"):
        return hit[1]["p"]
    fail = _cache.get("__sol_fail__")
    if fail and now - fail[0] < SOL_RETRY_S:
        return _last_sol_price(now)
    loop = asyncio.get_running_loop()
    task = _sol_inflight.get(loop)
    if task is None or task.done():
        task = loop.create_task(_read_sol_price(client))
        _sol_inflight[loop] = task

        def _done(t, lp=loop):
            if _sol_inflight.get(lp) is t:
                _sol_inflight.pop(lp, None)
        task.add_done_callback(_done)
    # Shielded: a caller cancelled mid-wait leaves the shared read running
    # for the others.
    return await asyncio.shield(task)


async def _read_sol_price(client: httpx.AsyncClient) -> float | None:
    """The one Helius read behind `sol_price` (single-flight there)."""
    p = None
    try:
        j = await _rpc(client, "getAsset",
                       {"id": "So11111111111111111111111111111111111111112"})
        info = (j.get("result") or {}).get("token_info") or {}
        got = (info.get("price_info") or {}).get("price_per_token")
        p = float(got) if got and float(got) > 0 else None
    except Exception:
        p = None
    if p:
        _cache["__sol__"] = (time.time(), {"p": p})
        _cache.pop("__sol_fail__", None)
        return p
    _cache["__sol_fail__"] = (time.time(), {})
    return _last_sol_price()


async def _external_price(client: httpx.AsyncClient, mint: str) -> dict:
    """Price and market cap from an index, when Helius has neither.

    getAsset carries price_info for established tokens and not for the rest, so
    a token minted this morning -- which is most of what gets alerted on --
    comes back priced at zero. The follow-up an hour later then had nothing to
    compare against and said "price unavailable now", which reads as a fault
    rather than as the gap it is.

    Jupiter first because it covers launchpad tokens best and answers with the
    market cap already worked out -- its row for THIS mint only, by id.
    DexScreener second, and independently: when one is rate-limiting the
    other usually is not -- pools where this mint is the BASE only.
    """
    try:
        r = await client.get("https://lite-api.jup.ag/tokens/v2/search",
                             params={"query": mint}, timeout=8)
        if r.status_code == 200:
            data = r.json()
            # The row whose id IS this mint, never the first row: a search
            # for a token that is the QUOTE of pump.fun children answers the
            # children first, and $Dacity's tracked BUY took a child's price
            # and cap as "MC at entry" and the follow-up's baseline (owner,
            # 2026-10-21; `market._jupiter_token` makes the same check).
            items = (data if isinstance(data, list) else
                     (data.get("tokens") or [data]) if isinstance(data, dict)
                     else [])
            t = next((x for x in items
                      if isinstance(x, dict) and x.get("id") == mint), None) or {}
            if px := t.get("usdPrice"):
                return {"price_usd": float(px), "mcap": float(t.get("mcap") or 0),
                        "symbol": t.get("symbol") or ""}
    except Exception:
        pass

    try:
        r = await client.get(
            f"https://api.dexscreener.com/latest/dex/tokens/{mint}", timeout=8)
        if r.status_code == 200:
            # Only pools where the token is the BASE: DexScreener's price and
            # market cap describe the base, and $BORDR's deepest pool was
            # JupUSD/BORDR -- its $0.97 and $62.7M were read as BORDR's.
            pairs = [p for p in ((r.json() or {}).get("pairs") or [])
                     if (p.get("baseToken") or {}).get("address") == mint
                     or ((p.get("baseToken") or {}).get("address") or "").lower()
                     == mint.lower() and mint.lower().startswith("0x")]
            if pairs:
                best = max(pairs, key=lambda p: (p.get("liquidity") or {}).get("usd") or 0)
                if px := best.get("priceUsd"):
                    out = {"price_usd": float(px),
                           "mcap": float(best.get("marketCap") or best.get("fdv") or 0),
                           "symbol": (best.get("baseToken") or {}).get("symbol") or ""}
                    # The pool this reading was taken from, kept: it was read
                    # only to pick the deepest pool and then dropped, so every
                    # tracked BUY printed a bare "MC at entry" while the
                    # gallery showed "Liq $38.0k". Absent stays absent.
                    liq = (best.get("liquidity") or {}).get("usd")
                    if liq:
                        out["liquidity"] = float(liq)
                    return out
    except Exception:
        pass
    return {}


async def token(client: httpx.AsyncClient, mint: str, fresh: bool = False) -> dict:
    """symbol, name, price_usd, mcap, supply -- best effort, never raises.

    `symbol` is "" when no source named the token -- never the address's
    first six characters, which every tracked card printed as a ticker
    ("$BoCCa7"): a claim the data does not support. The cards degrade
    honestly from "" ("$?", "N tokens"; the CA line names the mint).
    `liquidity` is present only when the index reading carried one."""
    hit = _cache.get(mint)
    if hit and not fresh and time.time() - hit[0] < TTL:
        return hit[1]
    out = {"mint": mint, "symbol": "", "name": "", "price_usd": 0.0,
           "mcap": 0.0, "supply": 0.0, "decimals": None}
    try:
        j = await _rpc(client, "getAsset", {"id": mint})
        res = j.get("result") or {}
        ti = res.get("token_info") or {}
        meta = (res.get("content") or {}).get("metadata") or {}
        out["symbol"] = ti.get("symbol") or meta.get("symbol") or ""
        out["name"] = meta.get("name") or ""
        out["price_usd"] = (ti.get("price_info") or {}).get("price_per_token") or 0.0
        supply, dec = ti.get("supply"), ti.get("decimals")
        if supply is not None and dec is not None:
            out["decimals"] = dec
            out["supply"] = supply / (10 ** dec)
            if out["price_usd"]:
                out["mcap"] = out["price_usd"] * out["supply"]
    except Exception:
        pass

    if not out["price_usd"]:
        alt = await _external_price(client, mint)
        if alt.get("price_usd"):
            out["price_usd"] = alt["price_usd"]
            out["mcap"] = alt.get("mcap") or (out["price_usd"] * out["supply"]
                                              if out["supply"] else 0.0)
            if alt.get("symbol") and not out["symbol"]:
                out["symbol"] = alt["symbol"]
            if alt.get("liquidity"):
                out["liquidity"] = alt["liquidity"]

    # An unpriced result is not cached. Holding it for two minutes means the
    # follow-up that fires straight after inherits the same blank instead of
    # trying again.
    if out["price_usd"]:
        _cache[mint] = (time.time(), out)
        # Bounded. One entry per mint ever seen, held for the life of the
        # process, is a slow leak in something that runs for weeks -- and the
        # entries are stale long before they are many.
        if len(_cache) > 500:
            for old in sorted(_cache, key=lambda k: _cache[k][0])[:250]:
                if old != "__sol__":
                    del _cache[old]
    return out


async def holdings(client: httpx.AsyncClient, wallet: str, mint: str,
                   slot: int | None = None) -> float | None:
    """The on-chain balance of `mint` held by `wallet` AFTER the transaction
    the caller is about, or None when it could not be read.

    Two findings from the release review, both about a number a card
    stands behind:

    * A failed read was 0.0 -- a timeout, a non-JSON body, and a JSON-RPC
      error (a 429 has no `result`, so the loop ran zero times). The sell
      card read that 0.0 as "the chain holds none" and printed FULL EXIT for
      a wallet still holding its pre-tracking bag. Unknown is not zero:
      None, and 0.0 only when the chain answered with no balance.
    * No commitment was passed, so the RPC answered at `finalized`, ~13s
      behind the `confirmed` transaction Helius had just delivered: the
      read right after a transfer returned the balance from BEFORE it, a
      full move printed "50% of the bag" and a whole-bag sale was never an
      exit. Read at `confirmed`, and no older than the transaction's own
      `slot` when it is known (`minContextSlot`) -- a node that has not
      reached it answers with an error (asked once more, a second later),
      which is None, never a stale number.
    """
    import asyncio
    cfg: dict = {"encoding": "jsonParsed", "commitment": "confirmed"}
    if slot:
        try:
            cfg["minContextSlot"] = int(slot)
        except (TypeError, ValueError):
            pass
    try:
        for attempt in (0, 1):
            j = await _rpc(client, "getTokenAccountsByOwner",
                           [wallet, {"mint": mint}, cfg])
            err = j.get("error") if isinstance(j, dict) else None
            if (attempt == 0 and isinstance(err, dict)
                    and err.get("code") == MIN_CONTEXT_SLOT_NOT_REACHED):
                await asyncio.sleep(1.0)
                continue
            break
        if (not isinstance(j, dict) or j.get("error") is not None
                or not isinstance(j.get("result"), dict)):
            return None
        total = 0.0
        for acc in j["result"].get("value") or []:
            amt = acc["account"]["data"]["parsed"]["info"]["tokenAmount"]
            total += float(amt.get("uiAmount") or 0)
        return total
    except Exception:                                        # noqa: BLE001
        return None


#: Solana JSON-RPC: the node has not reached the `minContextSlot` asked for.
MIN_CONTEXT_SLOT_NOT_REACHED = -32016


def links(mint: str) -> list[list[dict]]:
    """Inline keyboard: one-tap to trade or chart. You approve every trade."""
    return [
        [{"text": "⚡ Jupiter", "url": f"https://jup.ag/swap/SOL-{mint}"},
         {"text": "🔫 Photon", "url": f"https://photon-sol.tinyastro.io/en/lp/{mint}"}],
        [{"text": "🐂 BullX", "url": f"https://bullx.io/terminal?chainId=1399811149&address={mint}"},
         {"text": "📈 Chart", "url": f"https://dexscreener.com/solana/{mint}"}],
    ]
