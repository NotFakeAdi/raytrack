"""Turning raw chain data into Trades, or refusing to.

Two sources, one output shape. `audit/` keeps its own readers and is untouched;
this reads what those readers already produce and normalises it, so nothing
downstream can tell whether a Trade came from a Uniswap log or a Helius parse.

The refusal is the important half. Every path here can return nothing, and
`MIN_CONFIDENCE` is what stops a guess becoming a row: a wrong trade does not
stay wrong in one place, it poisons a position, then an average entry, then a
win rate, then a smart-money score, and by then it looks like an opinion about
a wallet rather than a parsing bug.
"""
from __future__ import annotations

import time

from data.models import Trade

from . import decoders

# What a wallet holds on each chain that is really the gas token wearing a
# contract. A swap into WETH is a swap into ETH, and treating them as different
# assets splits one position in two.
WRAPPED = {
    "ethereum": "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2",
    "base": "0x4200000000000000000000000000000000000006",
    "bnb": "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c",
    "robinhood": "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
}

# Confidence, ranked. A Trade is only emitted at `medium` or better.
RANK = {"low": 0, "medium": 1, "high": 2}
MIN_CONFIDENCE = "medium"


def good_enough(confidence: str) -> bool:
    return RANK.get(confidence, 0) >= RANK[MIN_CONFIDENCE]


def _ui(raw: int | None, decimals: int | None) -> float | None:
    """Raw integer to human units. None when decimals are unknown.

    NOT a default of 18. Guessing eighteen for a nine-decimal token is a factor
    of a billion, and CLAUDE.md records exactly that: a real $680 buy printed
    as "0 CUBE", which reads as no buy at all rather than as an error. Unknown
    decimals means an unknown quantity, and an unknown quantity is not a trade.
    """
    if raw is None or decimals is None:
        return None
    return float(raw) / (10 ** int(decimals))


def from_swap(swap: decoders.RawSwap, *, decimals: dict,
              quote_usd: dict | None = None, ts: int | None = None,
              subject: str | None = None) -> Trade | None:
    """One decoded pool event, as a Trade in ONE token.

    `subject` is the token the caller cares about. A swap has two sides and a
    Trade has one: the same event is a buy of the token that came out and a
    sell of the token that went in, and which of those is "the trade" depends
    entirely on what is being asked about. Given a subject, that side is
    returned; without one, the non-quote side is chosen, which is what a person
    means by "they bought".

    Returns None rather than a low-confidence guess.
    """
    if not swap.wallet or not good_enough(swap.confidence):
        return None
    if not swap.token_in or not swap.token_out:
        return None

    quote_usd = quote_usd or {}
    tin, tout = swap.token_in.lower(), swap.token_out.lower()

    if subject:
        want = subject.lower()
        if want == tout:
            side, token, other = "buy", tout, tin
            qty_raw, paid_raw = swap.amount_out_raw, swap.amount_in_raw
        elif want == tin:
            side, token, other = "sell", tin, tout
            qty_raw, paid_raw = swap.amount_in_raw, swap.amount_out_raw
        else:
            return None       # this swap does not touch the token asked about
    else:
        # No subject: the side that is NOT the quote asset is the interesting
        # one. A WETH/USDC swap has no such side and is not reported as a
        # purchase of anything -- it is a currency move, and calling it a buy
        # would put stablecoin rebalancing into every trader's win rate.
        if tout in quote_usd and tin in quote_usd:
            return None
        if tout not in quote_usd:
            side, token, other = "buy", tout, tin
            qty_raw, paid_raw = swap.amount_out_raw, swap.amount_in_raw
        else:
            side, token, other = "sell", tin, tout
            qty_raw, paid_raw = swap.amount_in_raw, swap.amount_out_raw

    qty = _ui(qty_raw, decimals.get(token))
    if qty is None or qty <= 0:
        return None

    # The dollar value comes from the QUOTE side, priced, and is None whenever
    # the quote side is a token nothing will value. That is a real and common
    # state -- a token-for-token swap on a pair with no stable leg -- and the
    # position engine is built to carry quantity without cost rather than to
    # invent a price for it.
    usd = None
    price_usd = None
    paid = _ui(paid_raw, decimals.get(other))
    rate = quote_usd.get(other)
    if paid is not None and rate:
        usd = paid * rate
        price_usd = usd / qty if qty else None

    return Trade(
        chain=swap.chain, tx_hash=swap.tx_hash, wallet=swap.wallet,
        token=token, side=side, qty=qty, usd=usd, price_usd=price_usd,
        quote_symbol=(quote_usd.get(other + "_symbol") if quote_usd else None),
        ts=int(ts or time.time()), venue=swap.venue,
        source=f"evm:{swap.venue}:{swap.confidence}")


def from_evm_transaction(chain: str, tx_hash: str, logs: list[dict], *,
                         pool_tokens: dict, decimals: dict,
                         quote_usd: dict | None = None,
                         signer: str | None = None, ts: int | None = None,
                         routers: set | None = None,
                         subject: str | None = None) -> list[Trade]:
    """Every trade in one transaction, deduplicated across a split route.

    `pool_tokens` maps a pool (or a v4 pool id) to its (token0, token1).

    The deduplication is the part that matters. An aggregator splitting one
    order across three pools emits three Swap events, and counted naively that
    is a wallet buying three times in one block -- which is a pattern this bot
    classifies on, so the error does not stay arithmetic, it becomes a claim
    about the wallet being a bot. One transaction is one decision, so the legs
    are summed into a single Trade per (wallet, token, side).
    """
    transfers = decoders.transfers_in(logs, chain)
    found: list[Trade] = []

    for lg in logs or []:
        pool = (lg.get("address") or "").lower()
        topics = lg.get("topics") or []
        key = pool
        if topics and topics[0].lower() == decoders.V4_SWAP and len(topics) > 1:
            key = (topics[1] or "").lower()     # v4: the pool id, not the manager
        pair = pool_tokens.get(key) or pool_tokens.get(pool)
        if not pair:
            continue
        swap = decoders.decode(lg, chain, pair[0].lower(), pair[1].lower())
        if not swap:
            continue
        swap.tx_hash = swap.tx_hash or tx_hash
        swap = decoders.attribute(swap, transfers, signer=signer,
                                  known_routers=routers)
        t = from_swap(swap, decimals=decimals, quote_usd=quote_usd, ts=ts,
                      subject=subject)
        if t:
            found.append(t)

    return _merge(found)


def _merge(trades: list[Trade]) -> list[Trade]:
    """One decision, one Trade. Legs of a split route are summed.

    Quantities always add. Dollar values add ONLY across legs that were all
    priced -- a route where two legs priced and one did not has a known
    quantity and an unknown cost, and reporting the two priced legs as the
    whole cost would understate what was paid while looking complete.
    """
    by: dict[tuple, list[Trade]] = {}
    for t in trades:
        by.setdefault((t.chain, t.tx_hash, t.wallet, t.token, t.side), []).append(t)

    out = []
    for (chain, tx, wallet, token, side), group in by.items():
        if len(group) == 1:
            out.append(group[0])
            continue
        qty = sum(g.qty or 0 for g in group)
        priced = [g for g in group if g.usd is not None]
        usd = sum(g.usd for g in priced) if len(priced) == len(group) else None
        out.append(Trade(
            chain=chain, tx_hash=tx, wallet=wallet, token=token, side=side,
            qty=qty, usd=usd,
            price_usd=(usd / qty) if (usd is not None and qty) else None,
            quote_symbol=group[0].quote_symbol, ts=group[0].ts,
            venue=group[0].venue,
            source=group[0].source + f"+merged{len(group)}"))
    return out


# ------------------------------------------------------------- solana -----

def from_solana_activity(chain: str, wallet: str, mint: str,
                         events: list[dict], *,
                         sol_price: float | None = None) -> list[Trade]:
    """Solana trades from what audit/activity.py already reconstructs.

    That module nets a wallet's token movements per transaction, which is the
    same reasoning as the EVM merge above arrived at from the other direction:
    one signature is one decision however many transfers it contains.

    A leg with no SOL price becomes a Trade with a quantity and no dollar
    value, rather than being dropped or valued at zero. Dropping it would lose
    a real position; zeroing it would make it a free purchase.
    """
    out = []
    for e in events or []:
        amount = e.get("amount")
        if not amount:
            continue
        sol = e.get("sol")
        usd = (abs(sol) * sol_price) if (sol and sol_price) else None
        qty = abs(float(amount))
        out.append(Trade(
            chain=chain, tx_hash=e.get("signature") or e.get("sig") or "",
            wallet=wallet, token=mint,
            side="buy" if amount > 0 else "sell",
            qty=qty, usd=usd,
            price_usd=(usd / qty) if (usd and qty) else None,
            quote_symbol="SOL", ts=int(e.get("ts") or e.get("timestamp") or 0),
            venue=e.get("source") or "solana",
            # Helius parses the transaction itself rather than being inferred
            # from raw logs, so the reconstruction question the EVM side has to
            # answer does not arise -- but the SOURCE is still recorded, so a
            # disagreement between the two paths stays investigable.
            source="solana:helius:high"))
    return [t for t in out if t.tx_hash]
