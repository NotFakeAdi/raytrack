"""A scan on an EVM chain, producing what the Solana scan produces.

Same result shape, same classifier, same cards. What differs is where the facts
come from and, more importantly, WHICH facts exist -- and this file is mostly
about being straight about the second one.

Three Solana labels cannot be answered here and are not attempted:

  sniper   measured in slots between the deploy and the buy. An EVM block is
           twelve seconds on Ethereum and holds hundreds of transactions, so
           the same measurement does not exist to be ported.
  bundle   the same thing, one level up: same-slot grouping.
  insider  a funding graph walked backwards through Solana transactions to the
           deployer. Doable here in principle and expensive in practice -- it
           is a per-hop call against a rate-limited free explorer.

They are absent rather than reported as clean, which is the entire difference
between "we looked and found none" and "we did not look". `absent` on the
result says which, and the card prints it.

What IS answered: the holder list with pools removed, every holder's age,
activity and dormancy, real priced worth, and the entry point each dormancy
figure is measured against. Measured on PEPE: eight priced portfolios in 13.9
seconds concurrently, twelve enrichments in 2.9 -- so this costs seconds where
the Solana path costs minutes, because Blockscout answers a whole wallet in one
call where Helius needs a walk.
"""
import asyncio
import time

import httpx

from . import chains as _chains
from . import evm as _evm
from .classify import classify_all, is_notable, normalise_params
from .scan import entry_summary
from . import prices
from .market import market_for
from .rating import rate_holder

# How many wallets are read at once. Blockscout is free and rate-limited, and
# the priced-portfolio call returns megabytes for a dust-heavy wallet -- eight
# at a time measured 13.9s for eight, where firing fifty at once earns 429s and
# then answers none of them.
BATCH = 8

# Per-wallet ceiling on the priced read. A wallet holding thousands of airdrops
# returns thousands of rows; past this it falls back to the native-balance
# floor, which costs one call and is honest about being a floor.
#
# Was 45, and 45 is a batch's whole pace. Holders are read eight at a time, so
# one wallet spending the full budget holds up seven others that had already
# answered -- measured at 104 seconds for a single priced read on Base once
# retries were counted. Twenty still covers every ordinary wallet (0.8s on
# Ethereum, 1.4s on Base, 27s for the worst address on the chain) and stops one
# outlier from setting the pace for the whole scan.
PRICED_BUDGET = 20.0

# What this chain cannot answer, said once and carried on the result so the
# card can print it rather than leaving a reader to assume the checks passed.
ABSENT = {
    "sniper": "measured in slots on Solana; an EVM block holds hundreds of "
              "transactions, so there is no equivalent to port",
    "bundle": "same-slot grouping, which this chain does not have",
    "insider": "a funding graph walked back to the deployer — possible here, "
               "but a call per hop against a free explorer",
}


def _pct(part: int, whole: int) -> float:
    return (part / whole * 100) if whole else 0.0


async def run_scan_evm(ca: str, chain=None, raw_params: dict | None = None,
                       on_progress=None) -> dict:
    """Scan a token on Ethereum or Base.

    `chain` may be omitted, in which case the price index is asked which chain
    this contract trades on -- an 0x address cannot say, and guessing Base for
    an Ethereum token reads the wrong explorer and reports a token that is not
    there.
    """
    params = normalise_params(raw_params)
    started = time.time()
    progress = on_progress or (lambda **_: None)
    top_n = int(params["topN"])

    async with httpx.AsyncClient(
            timeout=httpx.Timeout(60.0, connect=10.0),
            transport=httpx.AsyncHTTPTransport(retries=2)) as web:

        progress(stage="Finding which chain it trades on")
        market = await market_for(web, ca) or {}
        chain = chain or await _evm.resolve_chain(web, ca, market)
        if not chain or not chain.is_evm:
            raise ValueError(
                "No index will say which chain that contract trades on, so "
                "there is nothing to scan it against yet.")
        # Known chain, known limitation. A scan reads the holder list and then
        # every holder's history, and neither exists for free on a chain with
        # no explorer -- so this says which chain and what is missing, rather
        # than starting work that cannot finish.
        if not chain.can(_chains.HOLDERS):
            raise ValueError(
                f"That token is on {chain.name}, which this bot can watch and "
                "price but cannot scan: reading holders and wallet histories "
                "needs an indexed explorer, and there is no free one for that "
                f"chain. <code>/price</code> works on {chain.name}.")

        x = _evm.EvmChain(web, chain)

        progress(stage=f"Reading the token on {chain.name}")
        token = await x.get_token(ca)
        dec = int(token.get("decimals") or 18)

        progress(stage="Reading the holder list")
        # Its own progress, forwarded. This step is the flakiest read in the
        # scan and it was the one with no feedback at all: a Base retry sat at
        # 0% under one unchanging line for minutes and read as a hang.
        page = await x.get_holders(ca, top_n=top_n,
                                   on_progress=lambda msg: progress(stage=msg))
        if not page.holders:
            raise ValueError(
                "The explorer returned no holders for that contract. That is "
                "either a token nobody holds or an explorer having a bad "
                "minute — it is worth asking again.")

        supply = max(1, int(token.get("supply") or 0))
        circulating = max(1, supply - page.excluded_amount)
        # Read here rather than after the loop: every holder's worth is
        # corrected against it, so it has to exist before the first one runs.
        spot = market.get("priceUsd")

        total = len(page.holders)
        progress(stage=f"Reading {total} wallets", total=total, done=0)
        done = 0

        async def one_holder(hd):
            nonlocal done
            # History and worth together: independent reads, and the slower of
            # the two sets the pace either way.
            w, priced = await asyncio.gather(
                x.enrich(hd.owner), _priced(x, hd.owner),
                return_exceptions=True)
            w = w if isinstance(w, dict) else {}
            priced = priced if isinstance(priced, dict) else {}
            priced = _reprice(priced, ca, spot)

            # The entry point costs up to three explorer calls, and it is worth
            # exactly nothing without a history to measure against: dormancy is
            # a gap between prior activity and the buy, and freshness is the
            # wallet's age at the buy. A wallet whose history did not read has
            # neither, so asking for its entry spends three calls to fill a
            # field no rule will look at. On a fifty-holder scan that is most
            # of a hundred calls against a free explorer.
            entry = None
            if w.get("recentTs") or w.get("firstTxTs"):
                try:
                    entry = await x.token_entry(ca, hd.owner)
                except Exception:
                    entry = None
            entry = entry if isinstance(entry, int) else None

            done += 1
            progress(stage=f"Reading {total} wallets", total=total, done=done)

            return {
                "owner": hd.owner,
                "amount": hd.amount,
                "pctSupply": _pct(hd.amount, supply),
                "pctCirculating": _pct(hd.amount, circulating),
                # No lamports here. The native balance is in the priced read as
                # dollars; this field is Solana's raw unit and stays zero
                # rather than carrying a number in the wrong denomination.
                "nativeSol": 0.0,
                "nAccounts": 1,
                # Slots do not exist here. Zero, and the sniper and bundle
                # rules read it as "no evidence" rather than "entered late".
                "entrySlot": 0,
                # Zero when it could not be seen, which is what every reader
                # of this field already treats as "unknown": dormancy_gap
                # returns None on a falsy entry rather than measuring a gap
                # against 1970, the fresh rule skips it, and one() reports it
                # as entryUnknown. Said explicitly because the obvious reading
                # of a 0 timestamp is a date, not an absence.
                "entryTs": entry or 0,
                "sigs": None,
                "activity": None,
                "firstTxTs": w.get("firstTxTs") or 0,
                "lastTxTs": w.get("lastTxTs") or 0,
                "txCount": w.get("txCount") or 0,
                "txCountExact": w.get("txCountExact") is not False,
                "funder": None,
                "historyUnknown": bool(w.get("historyUnknown")),
                "usdKnown": bool(priced.get("usdKnown")),
                "usdTotal": float(priced.get("usdTotal") or 0),
                # Nothing reads a stablecoin split out of Blockscout yet, and a
                # zero here only suppresses one clause of one reason line.
                "stableUsd": 0.0,
                "positionCount": int(priced.get("positionCount") or 0),
                "positions": priced.get("positions") or [],
                "unpricedCount": int(priced.get("unpricedCount") or 0),
                "solOnlyUsd": priced.get("solOnlyUsd"),
                "nativeSymbol": chain.native,
                "labels": [],
                "reasons": [],
            }

        holders: list[dict] = []
        for i in range(0, len(page.holders), BATCH):
            holders += await asyncio.gather(
                *(one_holder(h) for h in page.holders[i:i + BATCH]))

        # What the token cost when each of them walked in.
        #
        # Every EVM holder card read "Entry not priced", which reads as a
        # failure and was really an omission: the same GeckoTerminal candles
        # the Solana scan uses cover these chains too, and nothing was asking
        # for them. An entry timestamp with no price is half a fact -- a wallet
        # that woke up at $40k and one that woke up at $4M are not the same
        # wallet, and that is the entire reason the entry is on the card.
        progress(stage="Pricing their entries")
        stamps = [h["entryTs"] for h in holders if h.get("entryTs")]
        index = None
        if stamps:
            try:
                index = await prices.entry_prices(
                    web, market, stamps, net=chain.gecko,
                    # Same reason as the Solana path: name the token, or the
                    # pool's base is priced instead of this one. `ca` is the
                    # contract this scan is about -- `token` here is the read
                    # object, not an address, and `contract` is a name this
                    # function was never handed.
                    token=ca)
            except Exception as e:
                print(f"[{chain.key} entries]", type(e).__name__, str(e)[:80])
        basis = None
        if market.get("marketCap") and market.get("priceUsd"):
            basis = market["marketCap"] / market["priceUsd"]
        for h in holders:
            got = index.price_at(h["entryTs"]) if (index and h.get("entryTs")) else None
            if got:
                h["entryPriceUsd"] = got
                h["entryMcap"] = got * basis if basis else None
                # How far the token has moved since they walked in. Not their
                # P&L -- we know when they bought, never at what -- which is
                # why the card says "since" rather than anything about profit.
                if spot:
                    h["pnlPct"] = (float(spot) / got - 1) * 100
            elif h.get("entryTs"):
                # Which KIND of no-price. GeckoTerminal keeps about 190 days of
                # candles whatever the pool, so a holder who bought a year ago
                # has no price to look up and never will -- a fact about the
                # data rather than something that broke.
                covered = (index.meta.get("coveredFrom") or 0) if index else 0
                h["entryPriceMiss"] = ("older than price history"
                                       if covered and h["entryTs"] < covered
                                       else "no candles cover that moment")
            else:
                h["entryPriceMiss"] = "entry point could not be read"

        progress(stage="Working out who they are")
        # The deployer, so the team label can fire. insider_hops is deliberately
        # not passed: the funding graph is not walked here, and an empty map
        # means the rule finds nothing rather than claiming nobody is linked.
        for_classify = {
            "launchTs": token.get("launchTs") or 0,
            "launchSlot": 0,
            "deployer": token.get("deployer"),
        }
        classify_all(holders, for_classify, params)

        elapsed = round(time.time() - started, 1)
        notable = [h for h in holders if is_notable(h, params)]

        def one(h, rank):
            ui_amount = h["amount"] / (10 ** dec)
            return {
                "rank": rank,
                "owner": h["owner"],
                "uiAmount": ui_amount,
                "pct": round(h["pctCirculating"], 3),
                "pctSupply": round(h["pctSupply"], 3),
                "label": h.get("primaryLabel"),
                "labels": h["labels"],
                "reasons": h["reasons"],
                "txCount": h["txCount"],
                "txExact": h["txCountExact"],
                "nativeSol": 0,
                "funder": None,
                "firstTxTs": h.get("firstTxTs"),
                "lastTxTs": h.get("lastTxTs"),
                "entryTs": h.get("entryTs"),
                "entrySlot": None,
                "dormantGapDays": h.get("dormantGapDays"),
                "dormantGapSec": h.get("dormantGapSec"),
                "lastActiveBeforeTs": h.get("lastActiveBeforeTs"),
                "firstEverAction": (h.get("dormantGapSec") is None
                                    and (h.get("firstTxTs") or 0) > 0
                                    and (h.get("entryTs") or 0) > 0
                                    and h["firstTxTs"] >= h["entryTs"]),
                "usdKnown": h["usdKnown"],
                "usdTotal": round(h["usdTotal"]),
                "stableUsd": 0,
                "positionCount": h["positionCount"],
                "positions": [{"symbol": p["symbol"], "usd": round(p["usd"])}
                              for p in h["positions"][:8]],
                # What this holding is worth at the price this scan ran at.
                # It was passed to the rating and never put on the row, so the
                # card printed "Holds -- no market price for this token" three
                # lines above "HOLDINGS / ASTEROID -- $846k". One scan, one
                # token, two answers, and the reader cannot tell which is the
                # broken one.
                "positionUsd": round(ui_amount * spot) if spot else None,
                "entryPriceUsd": h.get("entryPriceUsd"),
                "entryMcap": round(h["entryMcap"]) if h.get("entryMcap") else None,
                "entryPriceMiss": h.get("entryPriceMiss"),
                "pnlPct": round(h["pnlPct"], 1) if h.get("pnlPct") is not None else None,
                "notable": is_notable(h, params),
                "wokeSec": h.get("wokeSec"),
                # Carried per holder because it is per holder: a full first page
                # of transfers means this wallet's entry could not be seen, and
                # every figure measured against that entry is missing for it
                # alone rather than for the scan.
                "entryUnknown": not h.get("entryTs"),
                "historyUnknown": h.get("historyUnknown"),
                "chain": chain.key,
                "rating": rate_holder(
                    {**h, "positionUsd": round(ui_amount * spot) if spot else None,
                     "buys": 0},
                    record=None, params=params, gmgn=None),
            }

        return {
            "scannedAt": int(time.time() * 1000),
            "params": params,
            "chain": chain.key,
            "token": {
                "mint": ca, "name": token.get("name"),
                "symbol": token.get("symbol"),
                "decimals": dec, "supply": str(supply),
                "uiSupply": token.get("uiSupply"),
                # No mintAuthority or freezeAuthority keys at all. Empty ones
                # read as "revoked" on the cards, which is a safety claim this
                # chain cannot support -- see EvmChain.get_token.
                "authorityModel": "erc20",
                "verified": token.get("verified"),
                "proxy": token.get("proxy"),
                "deployer": token.get("deployer"),
                "launchTs": token.get("launchTs"),
                "holderCount": token.get("holderCount"),
            },
            "market": market,
            # Same helper the Solana scan uses, deliberately. Two functions
            # computing "average entry" would drift, and this one already
            # carries the rules that make the number honest -- weighted by
            # holding, and stated against how many holders it could cover.
            "entry": entry_summary(notable, spot=spot, basis=basis),
            "absent": ABSENT,
            "stats": {
                "uniqueOwners": token.get("holderCount") or page.unique_owners,
                # No explorer count means the fallback is the rows listed
                # (a few pages, contracts included): a floor, said as one.
                "ownersCapped": not token.get("holderCount"),
                "totalTokenAccounts": page.total_accounts,
                "pooledPct": _pct(page.excluded_amount, supply),
                "circulating": str(circulating),
                "topNPct": round(sum(h["pctCirculating"] for h in holders), 2),
                "flaggedPct": 0.0,
                "counts": _counts(holders),
                "scanned": len(holders),
                "notable": len(notable),
                "notablePct": round(sum(h["pctCirculating"] for h in notable), 2),
                "entryUnknown": sum(1 for h in holders if not h.get("entryTs")),
                "apiCalls": x.calls,
                "elapsed": elapsed,
                # A holder list a later page's refusal or the clock cut
                # short (`HolderPage.partial_why`): Discovery records the
                # scan PARTIAL, never complete. No card reads it.
                **({"holdersPartial": page.partial_why}
                   if page.partial_why else {}),
            },
            "excluded": [{"owner": e["owner"], "kind": e["kind"],
                          "pct": round(_pct(e["amount"], supply), 2)}
                         for e in page.excluded],
            "holders": [one(h, i + 1) for i, h in enumerate(holders)],
        }


def _reprice(priced: dict, ca: str, spot) -> dict:
    """Value the scanned token at the market price, not the explorer's.

    The card shows this one holding twice -- "Holds $X" from the market price,
    and a HOLDINGS row from the priced portfolio -- and they disagreed by 4.5x
    on the first token this was pointed at:

        ASTEROID   market  $0.00002091   (8.8M cap / 420.69B supply, checks out)
                   explorer $0.00009349

    Blockscout carries its own exchange_rate per token and it is not the market
    price. For a liquid token they agree; for a thin one the explorer's number
    can be stale by multiples, and it feeds net worth, which feeds the whale
    and rich labels. The same holding read $846k on one line and $189k on
    another, and nothing on the card said which to believe.

    So the token being scanned -- the only one here with a market read to check
    against -- is valued at the market price in both places, and the total is
    adjusted by the difference. Every OTHER holding still carries the
    explorer's rate, because there is nothing free to check those against; that
    is a real limit on how precise a net worth on this chain can be, and it is
    why the total is a figure rather than a guarantee.
    """
    if not spot or not priced.get("usdKnown"):
        return priced
    out = dict(priced)
    rows, delta = [], 0.0
    for p in (out.get("positions") or []):
        if (p.get("address") or "").lower() == (ca or "").lower() and p.get("qty"):
            fixed = p["qty"] * float(spot)
            delta += fixed - (p.get("usd") or 0)
            p = {**p, "usd": fixed}
        rows.append(p)
    rows.sort(key=lambda p: -(p.get("usd") or 0))
    out["positions"] = rows
    out["usdTotal"] = max(0.0, float(out.get("usdTotal") or 0) + delta)
    return out


async def _priced(x, owner: str) -> dict:
    """A holder's worth, priced if it can be, a floor if it cannot.

    Bounded because the priced read scales with how spammed a wallet is rather
    than with what it holds -- and one wallet with nine thousand airdrops must
    not hold up the other forty-nine. Falling back to the floor costs one call
    and is a state the cards already know how to say.

    The bound and the fallback both live in EvmChain.worth now. They were
    written twice, once here and once for the alert path, and the two copies
    had already drifted to different budgets -- which is exactly the situation
    CLAUDE.md keeps a note about. One function decides; this passes the budget
    a scan can afford, which is longer than an alert's because a scan is
    allowed to take minutes and somebody is watching a progress bar.
    """
    try:
        return await x.worth(owner, budget=PRICED_BUDGET)
    except Exception:
        return {}


def _counts(holders: list[dict]) -> dict:
    out: dict[str, int] = {}
    for h in holders:
        for l in h.get("labels") or []:
            out[l] = out.get(l, 0) + 1
    return out
