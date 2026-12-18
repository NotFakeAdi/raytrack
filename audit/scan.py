"""Scan orchestration.

Call budget for a 50-holder scan on a token with ~8k holders:
    holder pages            ~8
    batched owner lookups    1
    entry tx per holder     50
    wallet enrichment    50-150   (cached after the first time you see a wallet)
    trade history per shown holder  ~20
    parsed txs               2-3
    ------------------------------
    roughly 300 Helius calls, plus 2-3 GeckoTerminal and 1 + N GMGN.

Scans must be serialised: the GMGN throttle is per process, so two at once
double the request rate and earn an IP ban that outlives the scan causing it.
"""
import asyncio
import os
import time

import httpx

from . import store
from .activity import token_activity_many, value_activity
from .solana import resolve_funders
from .classify import (apply_trader_tags, classify_all, is_notable,
                       normalise_params)
from .funding import deployer_hops
from .gmgn import configured as gmgn_configured
from .gmgn import wallet_records
from .helius import Helius
from .market import get_creation, market_for
from .market import jupiter_holders
from .prices import entry_prices
from .rating import closed_trades, rate_holder
from .solana import SolanaAdapter

LAMPORTS = 1e9
# Seconds for Jupiter's holder count. It runs beside the holder paging, which
# takes far longer, so this costs the scan nothing unless Jupiter hangs.
JUP_COUNT_BUDGET = 6.0


async def _map_limit(items, limit, fn):
    """Bounded concurrency. Firing everything at once trips the rate limiter
    into constant backoff and finishes slower than this."""
    out = [None] * len(items)
    cursor = 0
    lock = asyncio.Lock()

    async def worker():
        nonlocal cursor
        while True:
            async with lock:
                if cursor >= len(items):
                    return
                i = cursor
                cursor += 1
            out[i] = await fn(items[i])

    await asyncio.gather(*[worker() for _ in range(min(limit, len(items)) or 1)])
    return out


async def run_scan(mint: str, raw_params: dict | None = None, on_progress=None,
                   api_key: str | None = None) -> dict:
    params = normalise_params(raw_params)
    started = time.time()
    progress = on_progress or (lambda **_: None)
    cache_hits = 0

    # `api_key`: the queue's holder scans pass the HISTORY key so a bulk
    # paste never spends the webhook's key (live alerts are billed to it).
    async with Helius(api_key or os.getenv("HELIUS_API_KEY", "")) as h, httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=8.0),
            transport=httpx.AsyncHTTPTransport(retries=2)) as web:
        sol = SolanaAdapter(h)

        progress(stage="Reading the mint account")
        token = await sol.get_token(mint)

        # The deploy transaction, the holder list and the market are three
        # independent questions about the same token, and asking them one after
        # another spent six seconds where four will do. Only the mint date
        # depends on any of them.
        progress(stage="Finding the deploy transaction")
        launch, page, market, jup = await asyncio.gather(
            sol.get_launch(mint),
            sol.get_holders(mint, top_n=int(params["topN"])),
            # `market_for`, NOT `get_market`. `get_market` is
            # DexScreener alone; `market_for` is the full chain --
            # DexScreener, then Jupiter for Solana, then
            # GeckoTerminal. `market-data.md` says anything
            # user-visible uses the full chain, and /scan is about as
            # user-visible as this bot gets: a DexScreener blip meant
            # a scan card with no market at all, while two other
            # indexes could have answered. `scan_evm` has used the
            # full chain all along.
            market_for(web, mint),
            # The exact holder count, free and in one call -- what /price and
            # /holders already print. The paging above stops at 30,000
            # accounts, so on a large token its owner count is a floor;
            # without this the two commands disagreed about one fact.
            asyncio.wait_for(jupiter_holders(web, mint), JUP_COUNT_BUDGET),
            return_exceptions=True)
        # A FAILED READ IS NOT A FINDING (master prompt 2026-10-14, 3.1).
        # A refused holder page -- Helius' allowance used up, a 429 after
        # retries, a timeout -- was replaced by "No holders found. Check
        # the mint address.", a claim about the token made from our own
        # failed read; Discovery then filed it as an empty scan. The
        # refusal is raised as itself (its type and words carry the cause:
        # "Helius quota exhausted (HELIUS_API_KEY)"); only a list that
        # ANSWERED empty says no holders.
        if isinstance(page, BaseException):
            raise page
        if not getattr(page, "holders", None):
            raise ValueError("No holders found. Check the mint address.")
        # Raised rather than swallowed, as it was before these three were run
        # together: the deployer is what the insider pass traces back to, and a
        # scan that quietly loses it reports "no insiders" about a token it
        # never checked.
        if isinstance(launch, BaseException):
            raise launch
        token.update(launch or {})
        market = market if isinstance(market, dict) else None

        circulating = max(1, token["supply"] - page.excluded_amount)

        # Creation needs market for its fallback, so it runs after market_for.
        progress(stage="Resolving the mint date")
        token.update(await get_creation(web, mint, market))

        progress(stage=f"Enriching {len(page.holders)} wallets", total=len(page.holders), done=0)
        done = 0

        async def build(hd):
            nonlocal done, cache_hits
            # Entry first: enrichment needs entryTs to measure the dormancy gap.
            entry = await sol.entry_tx(hd.token_account)

            w = store.get_wallet(hd.owner)
            if w:
                cache_hits += 1
            else:
                # Without the funder lookup: that is one parsed
                # transaction per wallet, and fifty of them is a
                # call each where the whole set fits in one.
                # resolve_funders does it below, batched.
                w = await sol.enrich(hd.owner, want_funder=False)
                store.put_wallet(w)
            if "usdKnown" not in w:
                w.update(await sol.portfolio(hd.owner))
                store.put_wallet(w)

            done += 1
            if done % 5 == 0 or done == len(page.holders):
                progress(stage=f"Enriching {len(page.holders)} wallets",
                         total=len(page.holders), done=done)

            return {
                "owner": hd.owner,
                "amount": hd.amount,
                "pctSupply": _pct(hd.amount, max(1, token["supply"])),
                "pctCirculating": _pct(hd.amount, circulating),
                "nativeSol": hd.native_balance / LAMPORTS,
                "nAccounts": hd.n_accounts,
                "entrySlot": entry.get("entrySlot") or 0,
                "entryTs": entry.get("entryTs") or 0,
                # Kept for the activity pass, which runs after classification so
                # it only pays for the holders that will be shown.
                "sigs": entry.get("sigs"),
                "activity": None,
                "firstTxTs": w.get("firstTxTs") or 0,
                "lastTxTs": w.get("lastTxTs") or 0,
                "txCount": w.get("txCount") or 0,
                "txCountExact": w.get("txCountExact") is not False,
                "funder": w.get("funder"),
                # Carried so the batched funder pass can find it.
                "firstSig": w.get("firstSig"),
                "recentTs": w.get("recentTs") or [],
                "usdKnown": w.get("usdKnown") is True,
                "usdTotal": w.get("usdTotal") or 0,
                "stableUsd": w.get("stableUsd") or 0,
                "positions": w.get("positions") or [],
                "positionCount": w.get("positionCount") or 0,
                "labels": [],
                "reasons": [],
            }

        # Twelve, not five. The Helius client throttles itself to a fixed
        # request rate, so the worker count decides only whether that ceiling
        # is reached -- and at five it was not: fifty wallets moved at five
        # calls a second against a limit of eight. The throttle, not this
        # number, is what keeps the key inside its allowance.
        built = await _map_limit(page.holders, 12, build)

        progress(stage="Tracing funding graph")
        # One call for every wallet's funder, instead of one call each. Helius
        # parses a hundred signatures per request, so fifty wallets is a single
        # round trip -- measured at 50 of the 126 calls this endpoint took on
        # one scan, for a field the insider trace reads and nothing else.
        await resolve_funders(h, built)
        funder_map = {x["owner"]: x["funder"] for x in built}
        hops = (deployer_hops(token["deployer"], funder_map, int(params["insiderMaxHops"]))
                if token.get("deployer") else {})

        progress(stage="Classifying")
        classify_all(built, token, params, hops)

        # Trade history costs a call per holder, so it runs after classification
        # and only for the holders the report will show — twenty rather than
        # fifty on a typical token.
        shown = [x for x in built if is_notable(x, params)]
        progress(stage=f"Reading trades for {len(shown)} notable wallets of {len(built)} scanned",
                 total=len(shown), done=0)
        # All of them in one pass rather than a call each. The signatures are
        # pooled across holders and deduplicated -- wallets that bought in the
        # same bundle share transactions, which is precisely the pattern a scan
        # is hunting, so the tokens most worth scanning save the most here.
        await token_activity_many(h, shown, mint)
        progress(stage=f"Reading trades for {len(shown)} notable wallets"
                       f" of {len(built)} scanned", total=len(shown), done=len(shown))

        gmgn_status = None if gmgn_configured() else "no key"
        if gmgn_configured():
            missing = []
            for x in shown:
                hit = store.get_gmgn(x["owner"])
                if hit:
                    x["gmgn"] = hit
                else:
                    missing.append(x)
            if missing:
                # The batch profits call covers everyone free; the per-wallet
                # win-rate spend goes to the biggest holders first.
                stats_for = {x["owner"] for x in sorted(
                    missing, key=lambda x: x.get("usdTotal") or 0, reverse=True
                )[: int(params["gmgnStatsTop"])]}
                label = f"Looking up trader records for {len(missing)} wallets"
                progress(stage=label, total=len(missing), done=0)
                try:
                    records, gmgn_status = await wallet_records(
                        web, [x["owner"] for x in missing], stats_for=stats_for,
                        on_each=lambda i, n: progress(stage=label, total=n, done=i))
                    for x in missing:
                        rec = records.get(x["owner"])
                        x["gmgn"] = rec
                        if rec:
                            store.put_gmgn(x["owner"], rec)
                except Exception:
                    gmgn_status = "unreachable"

        # Identity labels, now that the records have landed.
        apply_trader_tags(shown)

        progress(stage="Pricing entries")
        pricing = await _price_entries(web, built, token, market)

        built.sort(key=lambda x: x["amount"], reverse=True)

        return _serialise(token=token, market=market, holders=built, page=page,
                          circulating=circulating, params=params, pricing=pricing,
                          gmgn_status=gmgn_status, api_calls=h.calls,
                          cache_hits=cache_hits, elapsed=round(time.time() - started),
                          holder_count=(jup.get("now") if isinstance(jup, dict)
                                        else None))


# Raydium's SOL/USDC pool: SOL's own price at any hour, for pricing a buy from
# the SOL it paid (GeckoTerminal indexes it; its base token is SOL).
SOL_USDC_POOL = "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2"

#: How far the candle index and the wallet's own buy may differ before the
#: index is treated as describing something else. Generous on purpose: real
#: tokens move violently inside an hour and a 50x candle-vs-fill gap is
#: believable on a launch. A 100x one is not a price, it is a different
#: token -- the live case was off by 560,000x.
DISAGREE = 100.0


async def _price_entries(web, holders, token, market):
    """Entry price and the market cap it implies, onto every holder.

    The supply the market cap multiplies by is whatever DexScreener itself
    divided by to reach the market cap it reports. Using total supply instead
    would quietly switch to FDV, so "entry at $2M" would not be comparable to the
    $2M market cap shown elsewhere in the same report.
    """
    # The MINT is passed so the candles price THIS token rather than
    # whichever side the pool calls its base. Without it a token on the
    # quote side gets the other one's price, and every figure derived from
    # the entry is wrong by whatever that token happens to be worth.
    index = await entry_prices(web, market, [x["entryTs"] for x in holders],
                               token=(token or {}).get("mint"))
    candle = index.price_at if index else (lambda ts: None)

    # Every buy the candles cannot price is priced from its own transaction
    # (.189): the SOL it paid at SOL's price that hour, plus any stables, over
    # the tokens it got. Reported with a screenshot of freshies reading "no
    # entry priced": they bought on the launch curve, before the pool the
    # index covers existed, so no candle covered the moment -- but the buy
    # itself says exactly what was paid. One more GeckoTerminal read for
    # SOL's own price, only when a buy needs it.
    need = [e for x in holders for e in ((x.get("activity") or {}).get("events") or [])
            if e.get("sol") and not candle(e["ts"])]
    sol_at = lambda ts: None
    if need:
        sol_index = await entry_prices(web, {"pairAddress": SOL_USDC_POOL},
                                       [e["ts"] for e in need])
        if sol_index:
            sol_at = sol_index.price_at
    own: dict = {}
    for x in holders:
        for e in (x.get("activity") or {}).get("events") or []:
            if e.get("how") != "trade" or not e.get("amount"):
                continue
            sol_px = sol_at(e["ts"]) if e.get("sol") else None
            if e.get("sol") and not sol_px:
                continue
            usd = (e.get("sol") or 0.0) * (sol_px or 0.0) + (e.get("usd_quote") or 0.0)
            if usd > 0:
                e["pxUsd"] = usd / abs(e["amount"])
                own.setdefault(e["ts"], e["pxUsd"])

    def price_at(ts):
        return candle(ts) or own.get(ts)

    if not index and not own:
        for x in holders:
            x["entryPriceMiss"] = "no indexed pool for this token"
        return None

    mc, price = (market or {}).get("marketCap"), (market or {}).get("priceUsd")
    basis = (mc / price) if (mc and price) else (token.get("uiSupply") or None)
    spot = price if price and price > 0 else None
    decimals = token.get("decimals") or 0
    priced = 0

    for x in holders:
        balance = x["amount"] / (10 ** decimals)
        x["pnl"] = value_activity(x.get("activity"), price_at,
                                  balance=balance, spot=spot)
        x["record"] = closed_trades(x.get("activity"), price_at)
        x["trades"] = [{
            "ts": e["ts"], "amount": e["amount"],
            "mcap": (price_at(e["ts"]) * basis) if (price_at(e["ts"]) and basis) else None,
            "usd": (abs(e["amount"]) * price_at(e["ts"])) if price_at(e["ts"]) else None,
        } for e in ((x.get("activity") or {}).get("events") or [])]

        # How the wallet came to hold it: its FIRST acquisition. An airdrop or
        # a transfer is not a buy and has no entry price -- said as what it
        # was, never as a price that failed to load.
        first = next((e for e in ((x.get("activity") or {}).get("events") or [])
                      if e["amount"] > 0), None)
        if first and first.get("how") in ("airdrop", "transfer"):
            x["entryHow"] = first["how"]
            x["entryFrom"] = first.get("from")
        elif first and first.get("how") == "trade":
            x["entryHow"] = "buy"
        entry = candle(x["entryTs"])
        entry_basis = "candles" if entry else None
        paid = first.get("pxUsd") if first else None
        # TWO SOURCES, AND THE TRANSACTION WINS A REAL DISAGREEMENT.
        #
        # The candle is an index's opinion of the price that hour; `pxUsd` is
        # what this wallet actually handed over, worked out from the SOL and
        # stables in its own buy. They should agree closely. When they differ
        # by orders of magnitude the index is describing something else --
        # a pool's other side, a renamed pair, a wrong market -- and the
        # transaction is the one that cannot be wrong about what was paid.
        #
        # Reported live: a card read "Entry first $449.51B MC" for a wallet
        # holding $19.8k of a token whose whole float was about $798k. Every
        # number downstream inherited it. The upstream cause is fixed (the
        # candles now name which side of the pool to price), and this stands
        # behind that fix, because the next bad index will not announce
        # itself either.
        if entry and paid and paid > 0:
            ratio = entry / paid
            if ratio > DISAGREE or ratio < 1 / DISAGREE:
                entry, entry_basis = paid, "the buy"
                x["entryPriceNote"] = "priced from the buy; the index disagreed"
        if not entry and paid:
            entry, entry_basis = paid, "the buy"
        if not entry:
            if x.get("entryHow") in ("airdrop", "transfer"):
                x["entryPriceMiss"] = ("airdropped, not bought" if x["entryHow"] == "airdrop"
                                       else "received by transfer, not bought")
                continue
            # Say which kind of "no price" this is. The usual cause is age:
            # GeckoTerminal keeps roughly 190 days of candles whatever the pool,
            # so a holder who bought a year ago has no price to look up and
            # never will. That is a fact about the data, not a failure, and
            # "not priced" on its own reads like something broke.
            covered = (index.meta.get("coveredFrom") or 0) if index else 0
            x["entryPriceMiss"] = ("no indexed pool for this token" if not index
                                   else "older than price history"
                                   if x["entryTs"] and covered and x["entryTs"] < covered
                                   else "no candles cover that moment")
            continue
        priced += 1
        x["entryPriceUsd"] = entry
        x["entryPriceBasis"] = entry_basis
        x["entryMcap"] = entry * basis if basis else None
        # Change in the token's price since they walked in. Not their realised
        # P&L: we cannot see what they bought at, only when.
        x["pnlPct"] = (spot / entry - 1) * 100 if spot else None

    return {**(index.meta if index else {}), "priced": priced,
            "fromTransactions": sum(1 for x in holders if x.get("entryPriceBasis") == "the buy"),
            "basis": "marketcap" if (mc and price) else "supply"}



def entry_summary(holders: list[dict], spot: float | None = None,
                  basis: float | None = None) -> dict | None:
    """What the holders on this card paid, averaged. None when nobody can say.

    Asked for as "the average entry of all the holders being watched", and the
    honest version of that answer needs three numbers rather than one:

      * The average itself, size-weighted. A plain mean lets a wallet holding
        0.02% of the float count as much as one holding 20%, which describes
        the roster rather than the money. Weighted by what each still holds,
        this is the price the visible float actually came in at -- and the
        plain mean is carried alongside, because they diverge exactly when one
        whale is dragging the number and that divergence is worth seeing.

      * How many holders it covers. Entry prices go missing for real reasons --
        no indexed pool, or a buy older than the ~190 days of candles the index
        keeps -- and on some tokens that is most of the list. An average over
        6 of 50 is a different sentence from an average over 48, and the card
        prints the count so nobody reads the first as the second.

      * Where the price is now against it. That is the question the average is
        being asked for: are the people holding this up or down.

    Returns None rather than a dict of zeros when nothing could be priced, so
    the card can leave the block out instead of printing an average of nothing.
    """
    priced = [h for h in holders
              if isinstance(h.get("entryPriceUsd"), (int, float))
              and h["entryPriceUsd"] > 0]
    if not priced:
        return None

    # Weight by what each holder still has, in whole tokens. `amount` is raw on
    # the Solana path and already scaled on the EVM one, but the weights are
    # only ever compared against each other, so the units cancel.
    def weight(h):
        w = h.get("amount") or 0
        return w if isinstance(w, (int, float)) and w > 0 else 0.0

    total_w = sum(weight(h) for h in priced)
    if total_w > 0:
        avg = sum(h["entryPriceUsd"] * weight(h) for h in priced) / total_w
    else:
        avg = sum(h["entryPriceUsd"] for h in priced) / len(priced)
    mean = sum(h["entryPriceUsd"] for h in priced) / len(priced)

    ordered = sorted(h["entryPriceUsd"] for h in priced)
    mid = len(ordered) // 2
    median = (ordered[mid] if len(ordered) % 2
              else (ordered[mid - 1] + ordered[mid]) / 2)

    out = {
        "avgPriceUsd": avg,
        "meanPriceUsd": mean,
        "medianPriceUsd": median,
        "priced": len(priced),
        "of": len(holders),
        # Market caps, because that is the unit the rest of the card speaks in
        # -- and only when the basis that made the other caps is known, so this
        # figure is comparable to them rather than an FDV in disguise.
        "avgMcap": avg * basis if basis else None,
        "medianMcap": median * basis if basis else None,
    }
    # Up or down since, from the same spot price every other line uses.
    if spot and avg > 0:
        out["sinceAvgPct"] = (spot / avg - 1) * 100
    # Why the rest are missing, counted. One reason usually dominates and it
    # explains the coverage better than the bare fraction does.
    misses: dict = {}
    for h in holders:
        if h.get("entryPriceMiss"):
            misses[h["entryPriceMiss"]] = misses.get(h["entryPriceMiss"], 0) + 1
    if misses:
        out["missReason"] = max(misses, key=misses.get)
        out["missing"] = sum(misses.values())
    return out

def _by_day(trades):
    """Trades rolled up by day, newest first.

    A wallet that round-trips the same $35 four times in an afternoon produced
    eight near-identical rows that said nothing and buried the $58k buy three
    days earlier. A day is the unit anyone reads a position in.
    """
    days: dict[int, dict] = {}
    for t in trades:
        key = t["ts"] // 86400 * 86400
        d = days.setdefault(key, {"day": key, "boughtUsd": 0.0, "soldUsd": 0.0,
                                  "boughtAmt": 0.0, "soldAmt": 0.0, "mc": 0.0, "mcN": 0, "n": 0})
        if t["amount"] > 0:
            d["boughtUsd"] += t.get("usd") or 0
            d["boughtAmt"] += t["amount"]
        else:
            d["soldUsd"] += t.get("usd") or 0
            d["soldAmt"] += -t["amount"]
        if t.get("mcap"):
            d["mc"] += t["mcap"]
            d["mcN"] += 1
        d["n"] += 1

    out = []
    for d in sorted(days.values(), key=lambda d: d["day"], reverse=True):
        out.append({"day": d["day"], "trades": d["n"],
                    "boughtUsd": round(d["boughtUsd"]), "soldUsd": round(d["soldUsd"]),
                    "mcap": round(d["mc"] / d["mcN"]) if d["mcN"] else None})
    return out


def _serialise(*, token, market, holders, page, circulating, params, pricing,
               gmgn_status, api_calls, cache_hits, elapsed,
               holder_count=None) -> dict:
    dec = token.get("decimals") or 0
    # The holder count: Jupiter's exact one when it answered, else the owners
    # the paging saw -- a floor when the paging hit its cap, and flagged so
    # the card prints "N+" and the scan diff never subtracts two floors.
    if holder_count:
        owners, owners_capped = int(holder_count), False
    else:
        owners = page.unique_owners
        owners_capped = bool(getattr(page, "capped", False))
    spot = (market or {}).get("priceUsd")
    spot = spot if spot and spot > 0 else None
    mc, price = (market or {}).get("marketCap"), (market or {}).get("priceUsd")
    basis = (mc / price) if (mc and price) else (token.get("uiSupply") or None)

    counts: dict[str, int] = {}
    for x in holders:
        counts[x["primaryLabel"]] = counts.get(x["primaryLabel"], 0) + 1

    flagged_pct = sum(x["pctCirculating"] for x in holders
                      if x["primaryLabel"] in {"team", "bundle", "sniper", "insider_linked"})
    notable = [x for x in holders if is_notable(x, params)]

    def one(x, rank):
        ui_amount = x["amount"] / (10 ** dec)
        pnl = x.get("pnl")
        rec = x.get("record")
        return {
            "rank": rank,
            "owner": x["owner"],
            "uiAmount": ui_amount,
            "pct": round(x["pctCirculating"], 3),
            "pctSupply": round(x["pctSupply"], 3),
            "label": x["primaryLabel"],
            "labels": x["labels"],
            "reasons": x["reasons"],
            "txCount": x["txCount"],
            "txExact": x["txCountExact"],
            "nativeSol": round(x["nativeSol"], 3),
            "funder": x.get("funder"),
            "fundedSol": x.get("fundedSol"),
            "fundedTs": x.get("fundedTs"),
            "firstTxTs": x.get("firstTxTs"),
            "lastTxTs": x.get("lastTxTs"),
            "entryTs": x.get("entryTs"),
            "entrySlot": x.get("entrySlot"),
            "dormantGapDays": x.get("dormantGapDays"),
            "dormantGapSec": x.get("dormantGapSec"),
            "lastActiveBeforeTs": x.get("lastActiveBeforeTs"),
            # Distinct from an unknown gap: one says "brand new", the other says
            # "we could not see far enough back", and they must not read alike.
            "firstEverAction": (x.get("dormantGapSec") is None
                                and (x.get("firstTxTs") or 0) > 0
                                and (x.get("entryTs") or 0) > 0
                                and x["firstTxTs"] >= x["entryTs"]),
            "usdKnown": x["usdKnown"],
            "usdTotal": round(x["usdTotal"]),
            "stableUsd": round(x["stableUsd"]),
            "positionCount": x["positionCount"],
            "positions": [{"symbol": p["symbol"], "usd": round(p["usd"])} for p in x["positions"]],
            "notable": is_notable(x, params),
            "entryPriceUsd": x.get("entryPriceUsd"),
            "entryMcap": round(x["entryMcap"]) if x.get("entryMcap") else None,
            "entryPriceMiss": x.get("entryPriceMiss"),
            "entryPriceBasis": x.get("entryPriceBasis"),
            "entryHow": x.get("entryHow"),
            "entryFrom": x.get("entryFrom"),
            "wokeSec": x.get("wokeSec"),
            "pnlPct": round(x["pnlPct"], 1) if x.get("pnlPct") is not None else None,
            "positionUsd": round(ui_amount * spot) if spot else None,
            "buys": (x.get("activity") or {}).get("buyCount"),
            "sells": (x.get("activity") or {}).get("sellCount"),
            "historyPartial": (x.get("activity") or {}).get("partial", False),
            "pnl": {
                "costUsd": round(pnl["costUsd"]),
                "openCostUsd": round(pnl["openCostUsd"]),
                "floatingUsd": round(pnl["floatingUsd"]),
                "floatingPct": round(pnl["floatingPct"], 1) if pnl["floatingPct"] is not None else None,
                "realisedUsd": round(pnl["realisedUsd"]),
                "holdingUsd": round(pnl["holdingUsd"]),
                "netUsd": round(pnl["netUsd"]),
                "netPct": round(pnl["netPct"], 1),
                "avgMcap": round(pnl["avgPrice"] * basis) if basis else None,
                "hasSold": pnl["hasSold"],
            } if pnl else None,
            "record": {
                "closes": rec["closes"], "wins": rec["wins"],
                "winRate": round(rec["winRate"], 2) if rec["winRate"] is not None else None,
                "realisedUsd": round(rec["realisedUsd"]),
            } if rec else None,
            "tradeDays": _by_day(x.get("trades") or [])[:6],
            # Cross-token and time-boxed: the wallet's record across everything
            # it traded in the period, nothing to do with the scanned token.
            "gmgn": x.get("gmgn"),
            "rating": rate_holder({**x, "positionUsd": round(ui_amount * spot) if spot else None,
                                   "buys": (x.get("activity") or {}).get("buyCount"),
                                   "sells": (x.get("activity") or {}).get("sellCount")},
                                  record=rec, params=params, gmgn=x.get("gmgn")),
        }

    return {
        "scannedAt": int(time.time() * 1000),
        "params": params,
        "token": {
            "mint": token["mint"], "name": token.get("name"), "symbol": token.get("symbol"),
            "decimals": dec, "supply": str(token["supply"]), "uiSupply": token.get("uiSupply"),
            "mintAuthority": token.get("mintAuthority"), "freezeAuthority": token.get("freezeAuthority"),
            "deployer": token.get("deployer"), "launchTs": token.get("launchTs"),
            "launchSlot": token.get("launchSlot"), "mintedTs": token.get("mintedTs"),
            "mintedSource": token.get("mintedSource"), "launchpad": token.get("launchpad"),
        },
        "market": market,
        "pricing": pricing,
        "gmgnStatus": gmgn_status,
        "stats": {
            "uniqueOwners": owners,
            "ownersCapped": owners_capped,
            "totalTokenAccounts": page.total_accounts,
            "pooledPct": _pct(page.excluded_amount, max(1, token["supply"])),
            "circulating": str(circulating),
            "topNPct": round(sum(x["pctCirculating"] for x in holders), 2),
            "flaggedPct": round(flagged_pct, 2),
            "counts": counts,
            "scanned": len(holders),
            "notable": len(notable),
            "notablePct": round(sum(x["pctCirculating"] for x in notable), 2),
            "apiCalls": api_calls,
            "cacheHits": cache_hits,
            "cacheSize": store.cache_size(),
            "elapsed": elapsed,
        },
        # What the notable holders paid, averaged. The notable ones rather than
        # all fifty, because those are the wallets the card is about and the
        # ones a reader is deciding on -- an average that included every dust
        # account would answer a question nobody asked.
        "entry": entry_summary(
            notable,
            spot=(market or {}).get("priceUsd"),
            basis=(((market or {}).get("marketCap") / (market or {}).get("priceUsd"))
                   if ((market or {}).get("marketCap") and (market or {}).get("priceUsd"))
                   else (token.get("uiSupply") or None))),
        "excluded": [{"owner": e["owner"], "kind": e["kind"],
                      "pct": round(_pct(e["amount"], max(1, token["supply"])), 2)}
                     for e in page.excluded],
        "holders": [one(x, i + 1) for i, x in enumerate(holders)],
    }


def _pct(amount: int, total: int) -> float:
    """Integer ratio to a float percentage, via basis points so nothing loses
    precision on a u64."""
    return (amount * 1_000_000 // total) / 10_000
