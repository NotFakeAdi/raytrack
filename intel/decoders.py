"""Reading a swap out of a transaction, rather than guessing one from a transfer.

**A token transfer is not a trade.** That is the whole reason this file exists.
One ordinary purchase on an EVM chain produces, routinely:

    wallet -> router        (the input token, or a WETH deposit)
    router -> pool          (the input)
    pool   -> router        (the output)
    router -> wallet        (the output)
    pool   -> feeRecipient  (protocol fee)

Five transfers, two of them of the same token in the same direction. Counted as
trades that is five trades, three of them imaginary, and the wallet appears to
have bought twice as much as it did. Aggregators make it worse by splitting one
order across three pools, which looks like three separate purchases seconds
apart -- and "three buys in one block" is a pattern the bot classifies on.

So the rule is: a trade is reconstructed from the POOL's own event, which is
the only record of what the pool actually exchanged, and the wallet is
attributed from the transaction, not from the transfer list.

Every decoder returns a `RawSwap` with a `confidence`, and the confidence is
part of the answer rather than decoration:

    high    a pool event was decoded, both legs are known, and the recipient
            or sender resolves to a wallet
    medium  a pool event was decoded but the wallet had to be taken from the
            transaction signer, which is right for a direct swap and wrong for
            a contract that batches for other people
    low     no pool event; the shape was inferred from transfers alone

`trades.py` refuses to emit a Trade below its threshold. "We could not tell"
is an answer, and a bad trade poisons a position, an average entry, a win rate
and a smart-money score in that order.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# ---------------------------------------------------------------- topics ---
#
# keccak256 of the event signature. These are the four that cover very nearly
# every EVM swap this bot will see; anything else falls through to the
# transfer-shape heuristic and is marked low confidence rather than dropped.

# Swap(address,uint256,uint256,uint256,uint256,address)  -- Uniswap V2 and
# every fork of it, which is most of what trades on Base and BNB.
V2_SWAP = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"

# Swap(address,address,int256,int256,uint160,uint128,int24) -- Uniswap V3.
# Amounts are SIGNED: negative is the pool paying out.
V3_SWAP = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"

# Swap(bytes32,address,int128,int128,uint128,uint160,uint24) -- Uniswap V4,
# where pools are ids inside one singleton contract rather than addresses.
V4_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"

# Transfer(address,address,uint256) -- ERC-20. Not a swap; used to attribute
# one, and to build the funding graph.
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

ZERO = "0x0000000000000000000000000000000000000000"


@dataclass(slots=True)
class RawSwap:
    """One exchange, as the pool recorded it. Pre-pricing, pre-attribution."""
    chain: str
    tx_hash: str
    log_index: int
    pool: str
    token_in: str | None = None
    token_out: str | None = None
    amount_in_raw: int | None = None
    amount_out_raw: int | None = None
    wallet: str | None = None
    venue: str | None = None
    confidence: str = "low"
    evidence: dict = field(default_factory=dict)


def _word(data: str, i: int) -> int:
    """The i-th 32-byte word of a log's data field, unsigned."""
    body = (data or "0x")[2:]
    chunk = body[i * 64:(i + 1) * 64]
    return int(chunk, 16) if len(chunk) == 64 else 0


def _signed(data: str, i: int) -> int:
    """The i-th word as a two's-complement signed integer.

    Uniswap V3 and V4 report both legs on one axis and use the SIGN to say
    which way each went: negative is the pool paying out. Read unsigned, a
    -1000 output becomes 1.15e77, which is not a number anyone notices being
    wrong -- it is a number that makes a position meaningless and a P&L
    astronomical.
    """
    v = _word(data, i)
    return v - (1 << 256) if v >= (1 << 255) else v


def _addr(topic: str) -> str:
    """The address packed into a 32-byte topic."""
    t = (topic or "").lower()
    return "0x" + t[-40:] if len(t) >= 40 else t


def decode_v2(log: dict, chain: str, token0: str, token1: str) -> RawSwap | None:
    """Uniswap V2 and its forks.

    data is (amount0In, amount1In, amount0Out, amount1Out). Exactly one side is
    in and the other out; a pool reporting both or neither is a flash swap or a
    malformed log, and is refused rather than halved.
    """
    topics = log.get("topics") or []
    if not topics or topics[0].lower() != V2_SWAP:
        return None
    d = log.get("data") or "0x"
    a0in, a1in, a0out, a1out = (_word(d, 0), _word(d, 1), _word(d, 2), _word(d, 3))

    if a0in and not a1in and a1out and not a0out:
        tin, tout, amt_in, amt_out = token0, token1, a0in, a1out
    elif a1in and not a0in and a0out and not a1out:
        tin, tout, amt_in, amt_out = token1, token0, a1in, a0out
    else:
        return None            # both sides in, or neither: not a plain swap

    return RawSwap(
        chain=chain, tx_hash=log.get("transactionHash") or "",
        log_index=int(log.get("logIndex") or 0),
        pool=(log.get("address") or "").lower(),
        token_in=tin, token_out=tout,
        amount_in_raw=amt_in, amount_out_raw=amt_out,
        # topics[2] is `to`, the address the output was sent to. It is the
        # buyer on a direct swap and the ROUTER on a routed one, which is why
        # this is a candidate rather than the answer -- see attribute().
        wallet=_addr(topics[2]) if len(topics) > 2 else None,
        venue="v2", confidence="high",
        evidence={"event": "v2.Swap", "to": _addr(topics[2]) if len(topics) > 2 else None})


def decode_v3(log: dict, chain: str, token0: str, token1: str) -> RawSwap | None:
    """Uniswap V3. Signed amounts on one axis each."""
    topics = log.get("topics") or []
    if not topics or topics[0].lower() != V3_SWAP:
        return None
    d = log.get("data") or "0x"
    a0, a1 = _signed(d, 0), _signed(d, 1)
    if a0 == 0 or a1 == 0 or (a0 > 0) == (a1 > 0):
        return None            # one in, one out, or it is not a swap
    # Whichever side is positive was paid IN; the negative side is what the
    # pool paid out, so its magnitude is the output.
    if a0 > 0:
        tin, tout, amt_in, amt_out = token0, token1, a0, -a1
    else:
        tin, tout, amt_in, amt_out = token1, token0, a1, -a0

    return RawSwap(
        chain=chain, tx_hash=log.get("transactionHash") or "",
        log_index=int(log.get("logIndex") or 0),
        pool=(log.get("address") or "").lower(),
        token_in=tin, token_out=tout,
        amount_in_raw=amt_in, amount_out_raw=amt_out,
        wallet=_addr(topics[2]) if len(topics) > 2 else None,
        venue="v3", confidence="high",
        evidence={"event": "v3.Swap",
                  "recipient": _addr(topics[2]) if len(topics) > 2 else None})


def decode_v4(log: dict, chain: str, token0: str, token1: str) -> RawSwap | None:
    """Uniswap V4.

    Pools live inside one singleton, so `address` is the PoolManager and the
    pool itself is topics[1], a bytes32 id. Amounts are signed int128s packed
    into the first two words, and their sign convention is the opposite of V3's:
    here negative is what the SWAPPER paid in.

    Robinhood Chain's liquidity is v4, which is the reason this is here rather
    than deferred.
    """
    topics = log.get("topics") or []
    if not topics or topics[0].lower() != V4_SWAP:
        return None
    d = log.get("data") or "0x"
    a0, a1 = _signed(d, 0), _signed(d, 1)
    if a0 == 0 or a1 == 0 or (a0 > 0) == (a1 > 0):
        return None
    if a0 < 0:
        tin, tout, amt_in, amt_out = token0, token1, -a0, a1
    else:
        tin, tout, amt_in, amt_out = token1, token0, -a1, a0

    return RawSwap(
        chain=chain, tx_hash=log.get("transactionHash") or "",
        log_index=int(log.get("logIndex") or 0),
        # The pool id, not the manager. Keyed by the id so two pools inside one
        # singleton are two pools -- the manager's address is the same for
        # every v4 market on the chain and would merge all of them.
        pool=(topics[1] or "").lower() if len(topics) > 1 else (log.get("address") or "").lower(),
        token_in=tin, token_out=tout,
        amount_in_raw=amt_in, amount_out_raw=amt_out,
        wallet=_addr(topics[2]) if len(topics) > 2 else None,
        venue="v4", confidence="high",
        evidence={"event": "v4.Swap", "manager": (log.get("address") or "").lower()})


def decode(log: dict, chain: str, token0: str, token1: str) -> RawSwap | None:
    """Whichever of the three this is, or None."""
    for fn in (decode_v2, decode_v3, decode_v4):
        got = fn(log, chain, token0, token1)
        if got:
            return got
    return None


def transfers_in(logs: list[dict], chain: str) -> list[dict]:
    """Every ERC-20 Transfer in a transaction, as plain rows.

    Used to attribute a swap to a wallet and to build the funding graph -- not
    to detect trades. The difference is the whole point of this module.
    """
    out = []
    for lg in logs or []:
        topics = lg.get("topics") or []
        if len(topics) < 3 or topics[0].lower() != TRANSFER:
            continue
        out.append({
            "chain": chain,
            "tx_hash": lg.get("transactionHash") or "",
            "log_index": int(lg.get("logIndex") or 0),
            "token": (lg.get("address") or "").lower(),
            "from": _addr(topics[1]),
            "to": _addr(topics[2]),
            "amount_raw": _word(lg.get("data") or "0x", 0),
        })
    return out


def attribute(swap: RawSwap, transfers: list[dict], *, signer: str | None = None,
              known_routers: set | None = None) -> RawSwap:
    """Decide WHOSE trade this was.

    The pool's own `to`/`recipient` is the buyer on a direct swap and the router
    on a routed one, and routed is the common case. So:

      1. If the recipient is not a known router and it received the output
         token in this transaction, it is the wallet. High confidence.
      2. Otherwise follow the output token to its final destination in the
         transfer list -- the address that ends up holding it and does not pass
         it on. That is the buyer behind the router. High confidence.
      3. Otherwise fall back to the transaction signer, and drop to medium.
         Right for a person swapping directly, wrong for a batching contract,
         and the confidence says so.

    Never invents a wallet. A swap it cannot attribute keeps confidence low and
    trades.py will not emit it.
    """
    routers = known_routers or set()
    out_token = (swap.token_out or "").lower()
    moves = [t for t in transfers if t["token"] == out_token]

    if swap.wallet and swap.wallet not in routers:
        got = [t for t in moves if t["to"] == swap.wallet]
        if got:
            swap.confidence = "high"
            swap.evidence["attributed"] = "pool recipient"
            return swap

    # Follow the output to whoever keeps it: received it and never sent it on.
    senders = {t["from"] for t in moves}
    holders = [t["to"] for t in moves
               if t["to"] not in senders and t["to"] != ZERO
               and t["to"] != swap.pool and t["to"] not in routers]
    if len(set(holders)) == 1:
        swap.wallet = holders[0]
        swap.confidence = "high"
        swap.evidence["attributed"] = "final recipient of the output"
        return swap

    if signer:
        swap.wallet = signer.lower()
        # Medium, and the reason is stated: a signer is the trader when a
        # person swaps for themselves, and is a contract operator when
        # something batches on behalf of others. Nothing in the logs tells the
        # two apart, so the confidence carries the doubt rather than the
        # caller having to remember it.
        swap.confidence = "medium"
        swap.evidence["attributed"] = "transaction signer"
        return swap

    swap.confidence = "low"
    swap.evidence["attributed"] = "could not attribute"
    return swap
