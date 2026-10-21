"""What one webhook transaction did to a wallet: trades, transfers, funding.

The Helius webhook already delivers every transaction a TRACKED wallet signs or
appears in. Until now exactly one thing was read out of it -- a swap leg -- and
everything else was dropped on the floor. That is why `token_transfers` and
`funding_edges` had no writer, why an airdrop was invisible, and why "where did
this wallet's money come from" could not be answered about the wallets the bot
follows most closely.

Three outputs, deliberately separate, because collapsing any two of them is a
wrong number rather than a missing one:

    legs        a BUY or a SELL. Changes a position and a cost basis.
    transfers   tokens that moved without being bought or sold. Never PnL.
    funding     value (SOL or a stable) in or out that was not a trade.

**Sizing is the half that was wrong.** `parse()` read the wallet's native
balance change and nothing else, so a purchase paid for in USDC -- or in wrapped
SOL the wallet already held -- was sized at the transaction FEE. Measured on the
shape of the report that produced `audit/watch.py :: buys`: a $14,000 buy
arrived as sixty-six cents. The same trap, one module over, and this one fed the
COST BASIS: a position bought for $14,000 and recorded at $0.66 makes every
later sell look like a 20,000x, and nothing anywhere says so.

So payment is read the way `buys()` reads it, and for the same measured
reasons:

* from where the wallet **ended up** (`accountData[].tokenBalanceChanges`),
  never from what moved past it -- wrapping SOL inside the swap moves lamports
  into a wSOL account the wallet owns, and counting both charges it 2.00x;
* **net**, not gross -- a route that borrows 13,513 USDC and hands the same
  13,513 back has not spent any;
* and a payment in some third token is **unpriced**, never zero. An unpriced
  buy still moves the quantity; it just cannot claim a cost.

Nothing here reads a clock, a price or a database. It is a pure function of one
webhook payload, which is what makes it testable against real transactions.
"""
from __future__ import annotations

from audit.watch import STABLE_MINTS, WSOL
from config import QUOTE_MINTS


#: How a card names each of `STABLE_MINTS`. It was "USDC if the mint starts
#: EPjF, else USDT" -- right only while there were two.
STABLE_SYMBOLS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT",
    "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB": "USD1",
    "CASHx9KJUStyftLFWGvEVf59SGeG9sh5FfcnZMVPCASH": "CASH",
}


def _stable_symbol(mint: str) -> str:
    """A `STABLE_MINTS` coin as a card says it ("USDC", "USD1")."""
    return STABLE_SYMBOLS.get(mint, "USD")

# Below this, a "payment" is the network fee and the rent for an associated
# token account (0.00204 SOL), not a purchase. A claim that creates an ATA
# spends real lamports and would otherwise be recorded as a buy of whatever it
# claimed -- at a cost basis of about thirty cents, which then reads as a
# 1000x when the token is sold.
MIN_TRADE_SOL = 0.003
MIN_TRADE_USD = 0.50

# A leg paid in STABLES still carries the fee payer's own lamports: the network
# fee, the ATA rent (0.00204 SOL), a priority fee or a Jito tip, and a pump.fun
# volume account -- together up to about 0.015 SOL on a bot's "turbo" setting.
# That is not a SOL payment beside the stables. The second review of the
# 2026-10-20 accuracy branch: judged against MIN_TRADE_SOL, a $14,000 USDC
# first buy carrying 0.003244 SOL (rent + base fee + a 0.0012 priority fee)
# with no SOL price read was UNPRICED -- "USD unpriced" on the card and NO
# cost basis in the ledger, for good. Only `value_leg` reads it, and only for
# a leg that also paid in stables; a pure-SOL leg's SOL IS the payment.
FEE_CEILING_SOL = 0.02

# A funding edge is a statement about where money came from. Address-poisoning
# spam moves a millionth of a SOL; a dust transfer is not a funder.
MIN_FUNDING_SOL = 0.005
MIN_FUNDING_USD = 1.0

# Most rows one wallet may produce from one transaction. A route can touch
# dozens of accounts, and the interesting ones are the largest.
MAX_ROWS_PER_TX = 8

# One transaction handing the same token to this many different wallets is a
# distribution. It is the only airdrop evidence available from the payload
# itself, and it is reported as `likely` rather than as a fact.
AIRDROP_RECIPIENTS = 3

# Types Helius names that are NEVER a purchase, whatever value moved. Kept
# short and unambiguous on purpose: anything not listed falls through to the
# value test, because a pump.fun buy arrives as UNKNOWN about as often as it
# arrives as SWAP, and a list that guesses would silence real trades.
NON_TRADE_TYPES = {
    "TRANSFER", "TOKEN_MINT", "NFT_MINT", "COMPRESSED_NFT_MINT",
    "CLAIM_REWARDS", "STAKE_SOL", "UNSTAKE_SOL", "BURN", "BURN_NFT",
}

# Bridges, so a token that arrived from another chain is not called a transfer
# from an unknown wallet.
BRIDGES = {"WORMHOLE", "DEBRIDGE", "ALLBRIDGE", "MAYAN", "PORTAL", "CCTP"}

# The vocabulary. Served to the dashboard rather than restated there, the same
# way tracking serves its intervals: a filter chip that does not match the word
# the writer used is a filter that silently matches nothing.
KINDS: dict[str, str] = {
    "buy": "bought on a market",
    "sell": "sold on a market",
    "transfer_in": "tokens arrived — origin not established",
    "transfer_out": "tokens sent out",
    "airdrop": "one transaction distributed this token to several wallets",
    "claim": "claimed from a program",
    "mint": "minted to this wallet",
    "bridge": "arrived through a bridge",
    "stake": "staking or unstaking",
    "lp": "liquidity added or withdrawn",
    "burn": "burned",
    "funding_in": "value received that was not a trade",
    "funding_out": "value sent that was not a trade",
    "other": "not classified",
}

# Kinds that put an asset into a wallet at no cost to it. Counted and valued
# SEPARATELY from trading, never folded into PnL: a wallet airdropped a bag it
# later sold has not made a trading profit, and counting it as one is how a
# farmer outranks a trader.
FREE_KINDS = ("airdrop", "claim", "mint")


def _num(v) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return f if f == f and abs(f) != float("inf") else 0.0


def balances_of(tx: dict) -> tuple[dict, bool]:
    """Net token balance change per (owner, mint) -- where a wallet ended up.

    `weighed` is False when the payload carries no balance changes at all (an
    older or trimmed delivery). The caller then falls back to summing
    transfers, which is what shipped before and is wrong only for wrapped SOL.
    """
    out: dict[tuple, float] = {}
    for a in tx.get("accountData") or []:
        for tb in a.get("tokenBalanceChanges") or []:
            owner, mint = tb.get("userAccount"), tb.get("mint")
            raw = tb.get("rawTokenAmount") or {}
            if not owner or not mint:
                continue
            try:
                amt = int(raw.get("tokenAmount") or 0) / (
                    10 ** int(raw.get("decimals") or 0))
            except (TypeError, ValueError):
                continue
            out[(owner, mint)] = out.get((owner, mint), 0.0) + amt
    return out, bool(out)


def token_flow(tx: dict) -> dict:
    """Net token movement per (wallet, mint), from the transfer list."""
    flow: dict[tuple, float] = {}
    for t in tx.get("tokenTransfers") or []:
        mint = t.get("mint")
        amount = _num(t.get("tokenAmount"))
        if not mint or amount <= 0:
            continue
        if t.get("toUserAccount"):
            flow[(t["toUserAccount"], mint)] = \
                flow.get((t["toUserAccount"], mint), 0.0) + amount
        if t.get("fromUserAccount"):
            flow[(t["fromUserAccount"], mint)] = \
                flow.get((t["fromUserAccount"], mint), 0.0) - amount
    return flow


def native_change(tx: dict) -> dict:
    return {a.get("account"): _num(a.get("nativeBalanceChange")) / 1e9
            for a in (tx.get("accountData") or []) if a.get("account")}


def involved(tx: dict, wallets) -> set:
    """Which of `wallets` this transaction actually touches."""
    known = set(wallets or ())
    if not known:
        return set()
    hit = {a["account"] for a in (tx.get("accountData") or [])
           if a.get("account") in known}
    for t in (tx.get("tokenTransfers") or []) + (tx.get("nativeTransfers") or []):
        for k in ("fromUserAccount", "toUserAccount"):
            if t.get(k) in known:
                hit.add(t[k])
    return hit


def _ended_up(balances: dict, weighed: bool, wallet: str, mint: str,
              moved: float) -> float:
    """How much of `mint` the wallet ended up with (+) or without (-) in
    this transaction: its NET balance change when the payload weighed it
    and agrees on the direction, else what the transfer list moved.

    Reported (review of the 2026-10-20 accuracy branch): a token's quantity
    was the GROSS transfer amount. A Token-2022 mint with a transfer fee
    withholds the fee in the RECIPIENT's account, so a buyer's balance rises
    by the amount less the fee while the transfer still says the amount:
    the buy recorded more tokens than the wallet got -- a fill price, and an
    entry MC, under the real ones, and a ledger bag the chain never held.
    The payment is already read where the wallet ended up (`_quote_side`);
    now the token is too."""
    if not weighed:
        return moved
    net = balances.get((wallet, mint))
    if net and (net > 0) == (moved > 0):
        return net
    return moved


def _quote_side(wallet: str, flow: dict, balances: dict, weighed: bool,
                native: float) -> tuple[float, float, bool, bool]:
    """(SOL moved, USD of stables moved, paid unpriceably, received unpriceably).

    Signs follow the wallet: negative is out. SOL folds the native change and
    the wrapped-SOL balance delta together, which is the only correct way to
    read a wrap -- see the module docstring. mSOL, jitoSOL and JLP are real
    payment this bot holds no price for: they make the leg UNPRICED, which is
    a state the ledger has, rather than a cost of nothing.
    """
    sol = native
    if weighed:
        sol += balances.get((wallet, WSOL), 0.0)
    else:
        sol += flow.get((wallet, WSOL), 0.0)

    usd = 0.0
    spent_unpriced = took_unpriced = False
    for (who, mint), net in flow.items():
        if who != wallet or mint == WSOL or not net:
            continue
        if mint in STABLE_MINTS:
            usd += net * STABLE_MINTS[mint]
        elif mint in QUOTE_MINTS:
            if net < 0:
                spent_unpriced = True
            else:
                took_unpriced = True
    return sol, usd, spent_unpriced, took_unpriced


def _tx_kind(tx_type: str, source: str, inbound: bool) -> tuple[str, str]:
    """(kind, why) for a movement that was not a trade."""
    t = (tx_type or "").upper()
    src = (source or "").upper()
    if src in BRIDGES:
        return "bridge", f"the transaction ran through {source}"
    if "CLAIM" in t:
        return "claim", f"Helius reports this transaction as {t}"
    if "STAKE" in t:
        return "stake", f"Helius reports this transaction as {t}"
    if "LIQUIDITY" in t or "POOL" in t:
        return "lp", f"Helius reports this transaction as {t}"
    if "MINT" in t and inbound:
        return "mint", f"Helius reports this transaction as {t}"
    if "BURN" in t:
        return "burn", f"Helius reports this transaction as {t}"
    return ("transfer_in" if inbound else "transfer_out"), ""


def _distribution(tx: dict, mint: str, sender: str | None) -> int:
    """How many distinct wallets this transaction handed `mint` to."""
    if not sender:
        return 0
    return len({t.get("toUserAccount") for t in (tx.get("tokenTransfers") or [])
                if t.get("mint") == mint and t.get("fromUserAccount") == sender
                and t.get("toUserAccount")})


def read(tx: dict, wallets) -> dict:
    """Everything one transaction did to the wallets we follow.

    Returns {"legs": [...], "transfers": [...], "funding": [...]}. A failed
    transaction produces nothing at all: it moved no value, and recording its
    intent as an event would put trades that never happened into the ledger.
    """
    empty: dict = {"legs": [], "transfers": [], "funding": []}
    if not tx or tx.get("transactionError"):
        return empty
    mine = involved(tx, wallets)
    if not mine:
        return empty

    sig = tx.get("signature")
    ts = int(tx.get("timestamp") or 0)
    venue = tx.get("source")
    tx_type = (tx.get("type") or "").upper()
    signer = tx.get("feePayer")
    slot = tx.get("slot")

    flow = token_flow(tx)
    balances, weighed = balances_of(tx)
    native = native_change(tx)

    legs, transfers, funding = [], [], []

    for w in sorted(mine):
        sol, usd, spent_unpriced, took_unpriced = _quote_side(
            w, flow, balances, weighed, native.get(w, 0.0))
        moved = {m: _ended_up(balances, weighed, w, m, q)
                 for (who, m), q in flow.items()
                 if who == w and m not in QUOTE_MINTS and q}
        got = {m: q for m, q in moved.items() if q > 0}
        gave = {m: -q for m, q in moved.items() if q < 0}
        # Which stablecoin paid (or was paid), so the tracked card can say
        # "1.4k USDC" rather than a dollar figure of unknown denomination.
        # Both at once is None: the card then says "in stables".
        stables = {_stable_symbol(m) for (who, m), q in flow.items()
                   if who == w and m in STABLE_MINTS and q}

        traded = tx_type not in NON_TRADE_TYPES
        paid = sol <= -MIN_TRADE_SOL or usd <= -MIN_TRADE_USD
        took = sol >= MIN_TRADE_SOL or usd >= MIN_TRADE_USD

        def _leg(mint, side, qty, unpriced):
            return {"sig": sig, "wallet": w, "mint": mint, "side": side,
                    "sol": max(0.0, -sol if side == "buy" else sol),
                    "usd_quote": max(0.0, -usd if side == "buy" else usd),
                    "quote_stable": (next(iter(stables))
                                     if len(stables) == 1 else None),
                    "qty": qty, "venue": venue, "ts": ts, "slot": slot,
                    "unpriced": unpriced, "type": tx_type}

        if traded and got and (paid or spent_unpriced):
            mint = max(got, key=got.get)
            legs.append(_leg(mint, "buy", got[mint], not paid))
            # The token the trade was about is accounted for by the leg. Other
            # tokens that moved in the same transaction are route dust, not
            # events -- recording them would put a phantom transfer beside
            # every routed order.
            continue
        if traded and gave and (took or took_unpriced):
            mint = max(gave, key=gave.get)
            legs.append(_leg(mint, "sell", gave[mint], not took))
            continue
        if traded and got and gave:
            # Token for token, with nothing this bot prices on either side.
            # Both halves are real and both are unpriced -- the quantities are
            # exact and the cost is unknown, which is a state the ledger has.
            bought = max(got, key=got.get)
            sold = max(gave, key=gave.get)
            legs.append({"sig": sig, "wallet": w, "mint": bought, "side": "buy",
                         "sol": 0.0, "usd_quote": 0.0, "qty": got[bought],
                         "venue": venue, "ts": ts, "slot": slot,
                         "unpriced": True, "type": tx_type})
            legs.append({"sig": sig, "wallet": w, "mint": sold, "side": "sell",
                         "sol": 0.0, "usd_quote": 0.0, "qty": gave[sold],
                         "venue": venue, "ts": ts, "slot": slot,
                         "unpriced": True, "type": tx_type})
            # The token the trade was about is accounted for by the leg. Other
            # tokens that moved in the same transaction are route dust, not
            # events -- recording them would put a phantom transfer beside
            # every routed order.
            continue

        # Not a trade for this wallet: whatever moved, moved for another
        # reason, and that reason is what the rest of this loop records.
        for mint, qty in sorted(moved.items(), key=lambda kv: -abs(kv[1]))[:MAX_ROWS_PER_TX]:
            inbound = qty > 0
            counterparty = None
            for t in tx.get("tokenTransfers") or []:
                if t.get("mint") != mint:
                    continue
                if inbound and t.get("toUserAccount") == w:
                    counterparty = t.get("fromUserAccount")
                elif not inbound and t.get("fromUserAccount") == w:
                    counterparty = t.get("toUserAccount")
                if counterparty:
                    break
            kind, why = _tx_kind(tx_type, venue, inbound)
            recipients = 0
            if inbound and kind == "transfer_in":
                recipients = _distribution(tx, mint, counterparty)
                if recipients >= AIRDROP_RECIPIENTS and counterparty != w:
                    kind = "airdrop"
                    why = (f"one transaction handed this token to "
                           f"{recipients} wallets")
                else:
                    why = ("origin unknown — not classified as an airdrop"
                           if counterparty != w else
                           "the wallet signed this transfer itself")
            transfers.append({
                "sig": sig, "ts": ts, "wallet": w, "token": mint,
                "direction": "in" if inbound else "out",
                "counterparty": counterparty, "qty": abs(qty), "kind": kind,
                "why": why, "tx_type": tx_type, "source": venue,
                "signer": signer, "recipients": recipients or None,
                "confidence": "likely" if kind == "airdrop" else "high",
            })

        # And the value side of the same non-trade: SOL and stables in or out.
        # Tokens are transfers (above); money is a funding edge, because
        # "somebody sent this wallet $4,500" is the question a funding table
        # answers and a token transfer table does not.
        funding.extend(_native_edges(tx, w))
        for (who, mint), net in flow.items():
            if who != w or mint not in STABLE_MINTS or not net:
                continue
            value = abs(net) * STABLE_MINTS[mint]
            if value < MIN_FUNDING_USD:
                continue
            other = _counterparty(tx, mint, w, net > 0)
            funding.append({
                "sig": sig, "ts": ts,
                "src": other if net > 0 else w,
                "dst": w if net > 0 else other,
                "asset": _stable_symbol(mint),
                "amount": abs(net), "usd": value,
                "kind": "funding_in" if net > 0 else "funding_out",
                "signer": signer, "tx_type": tx_type, "source": venue,
            })

    return {"legs": legs, "transfers": transfers, "funding": funding}


def _counterparty(tx: dict, mint: str, wallet: str, inbound: bool) -> str | None:
    for t in tx.get("tokenTransfers") or []:
        if t.get("mint") != mint:
            continue
        if inbound and t.get("toUserAccount") == wallet:
            return t.get("fromUserAccount")
        if not inbound and t.get("fromUserAccount") == wallet:
            return t.get("toUserAccount")
    return None


def _native_edges(tx: dict, wallet: str) -> list[dict]:
    """SOL in or out of one wallet, from the transaction's own transfer list.

    Read from `nativeTransfers` rather than from the balance change, because a
    funding edge names a COUNTERPARTY and a balance delta has none. Dust is
    dropped: address poisoning moves a millionth of a SOL and a funder is not
    somebody who sent a wallet nothing.
    """
    out = []
    for t in tx.get("nativeTransfers") or []:
        amount = _num(t.get("amount")) / 1e9
        if amount < MIN_FUNDING_SOL:
            continue
        frm, to = t.get("fromUserAccount"), t.get("toUserAccount")
        if to == wallet and frm and frm != wallet:
            out.append({"sig": tx.get("signature"),
                        "ts": int(tx.get("timestamp") or 0),
                        "src": frm, "dst": wallet, "asset": "SOL",
                        "amount": amount, "usd": None, "kind": "funding_in",
                        "signer": tx.get("feePayer"),
                        "tx_type": (tx.get("type") or "").upper(),
                        "source": tx.get("source")})
        elif frm == wallet and to and to != wallet:
            out.append({"sig": tx.get("signature"),
                        "ts": int(tx.get("timestamp") or 0),
                        "src": wallet, "dst": to, "asset": "SOL",
                        "amount": amount, "usd": None, "kind": "funding_out",
                        "signer": tx.get("feePayer"),
                        "tx_type": (tx.get("type") or "").upper(),
                        "source": tx.get("source")})
    return out[:MAX_ROWS_PER_TX]


def legs(tx: dict, wallets) -> list[dict]:
    """Just the trades. What the webhook handler's `parse` has always returned."""
    return read(tx, wallets)["legs"]


def value_leg(leg: dict, native_usd: float | None) -> tuple[float | None, str | None]:
    """(usd, basis) for one leg, given the native coin's price AT THE TRADE.

    The webhook passes the price the bot read in the last half hour; the
    backfill passes the hourly price from when the trade happened. Both ask
    this function, so a leg is valued by one rule whichever door it came in
    by -- two copies of "stables at a dollar, SOL at its price, a third token
    unpriced" is how the tracked-wallet parser drifted from the alert parser
    once already. A price that is missing makes the leg UNPRICED
    (`native_price_unknown`), never zero: the quantity is kept and the cost
    is unknown, which the position engine counts as exactly that.

    A leg that already carries `usd` (a provider that valued the transfer at
    the time, like Zerion) keeps it, under the basis it came with.

    **Never a floor as the whole.** A leg paid in SOL AND stables whose SOL
    side is a real payment (FEE_CEILING_SOL or more) and has no price is
    UNPRICED: its stables alone were returned as "stablecoin", and every
    consumer took that floor for the buy -- the card's "2 SOL + 500 USDC
    ($500)" and its fill price (an entry MC a fraction of the real one), the
    ledger's COST BASIS (every later sale of the bag a phantom profit), the
    follow-up's base. Only `app._followup_sizes` refused it (review of the
    2026-10-20 accuracy branch: the follow-up's own base took the floor). A
    native side under FEE_CEILING_SOL beside stables is the fee, the rent
    and the tip: the stables ARE the payment then (the second review: at
    MIN_TRADE_SOL a USDC buy with a priority fee lost its cost basis).
    """
    if leg.get("usd") is not None:
        return float(leg["usd"]), leg.get("usd_basis") or "provider_value"
    if leg.get("unpriced"):
        return None, "unpriced_payment"
    stable = float(leg.get("usd_quote") or 0.0)
    native = float(leg.get("sol") or 0.0)
    native_value = (native * float(native_usd)
                    if native and native_usd and native_usd > 0 else None)
    if native_value is None and stable > 0 and native >= FEE_CEILING_SOL:
        return None, "native_price_unknown"      # quantity kept, cost unknown
    if native_value is not None or stable > 0:
        basis = ("stablecoin" if native_value is None else
                 "sol_price" if not stable else "sol_price+stablecoin")
        return round((native_value or 0.0) + stable, 2), basis
    if native:
        return None, "native_price_unknown"      # quantity kept, cost unknown
    return None, None
