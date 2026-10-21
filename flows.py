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

import functools

# MIN_TRADE_SOL / FEE_CEILING_SOL: when a native side is a payment rather
# than the fee (`value_leg`, `read`). Defined in `audit.watch`, whose judge
# sizes buys by the same two numbers (`_leg_usd`); the reasons are there.
# STABLE_SYMBOLS too: ONE table, beside the STABLE_MINTS it names
# (wf/integrate-3 -- the accuracy lane kept a second copy here).
from audit.watch import (FEE_CEILING_SOL, MIN_TRADE_SOL, STABLE_MINTS,
                         STABLE_SYMBOLS, WSOL)
from config import QUOTE_MINTS


def _stable_symbol(mint: str) -> str:
    """USDC, USDT, USD1 or CASH as a card says it (`STABLE_SYMBOLS`, kept
    beside the table of stables it names)."""
    return STABLE_SYMBOLS.get(mint, "stables")


MIN_TRADE_USD = 0.50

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


# ---------------------------------------------------- bought for another --
#
# Owner's report, 2026-10-20, $FTR: a dormant wallet on the watchlist bought
# and no alert came. It signs DFlow `Swap2WithDestination` swaps, pays in
# CASH, and the token is DELIVERED TO A DIFFERENT WALLET. Both readers of a
# buy -- `audit/watch.py :: buys` for the watch alerts and `read()` below for
# tracked wallets and every history backfill -- required the payer to end up
# holding the token, so they saw a payment with no purchase and a token
# arriving with no payment, and credited nobody. `destination_buy` is the ONE
# decision both of them read: the buy is the PAYER's, the tokens are the
# recipient's, and the recipient is never a buyer because of it (a token
# transfer is not a trade).

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_INDEX = {c: i for i, c in enumerate(_B58)}
_P = 2 ** 255 - 19
_D = (-121665 * pow(121666, _P - 2, _P)) % _P


# Pure, and asked about the same pools on every delivery -- the watch path's
# received-without-paying count runs on the webhook loop -- so cached, with
# a bound: two modular exponentiations per address, paid once.
@functools.lru_cache(maxsize=4096)
def _on_curve(address) -> bool | None:
    """Whether a Solana address is an ed25519 point -- a key somebody can
    sign with -- or None when it is not a 32-byte address at all.

    A pool's vault, an AMM authority and every program-owned account are
    PROGRAM-DERIVED addresses, and a PDA is by construction a hash that is
    NOT on the curve. So this is the one test the payload itself can answer
    for "is the account that received the token a wallet or a pool?",
    without a call. Pure arithmetic: decompress y, then ask whether
    (y^2 - 1) / (d*y^2 + 1) has a square root mod p -- the same question
    `Pubkey::is_on_curve` asks curve25519-dalek.
    """
    s = str(address or "")
    if not 32 <= len(s) <= 44:
        return None
    n = 0
    for ch in s:
        if ch not in _B58_INDEX:
            return None
        n = n * 58 + _B58_INDEX[ch]
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    raw = b"\x00" * (len(s) - len(s.lstrip("1"))) + raw
    if len(raw) != 32:
        return None
    y = (int.from_bytes(raw, "little") & ((1 << 255) - 1)) % _P
    u, v = (y * y - 1) % _P, (_D * y * y + 1) % _P
    x2 = u * pow(v, _P - 2, _P) % _P
    return x2 == 0 or pow(x2, (_P - 1) // 2, _P) == 1


def _programs(tx: dict) -> set:
    """Every program the transaction invoked, inner instructions included:
    an account that IS a program received nothing as a wallet."""
    out = set()
    for ix in tx.get("instructions") or []:
        out.add(ix.get("programId"))
        for inner in ix.get("innerInstructions") or []:
            out.add(inner.get("programId"))
    out.discard(None)
    return out


# What the OTHER accounts that gained the bought token may hold between them,
# as a share of everything the transaction delivered of it: a platform fee
# taken in the output token, a route's rounding left in its own account. The
# real $FTR buy (5cuoD7..., Jupiter RouteV2 for Phantom) took its fees in
# CASH and wSOL, but an integrator that fees the OUTPUT leaves a second
# account holding ~1% of the token -- and "exactly one account gained it"
# then read as two recipients and credited nobody. Past this share it is a
# split delivery, two buys nobody can size apart, and stays unclear.
DEST_DUST_SHARE = 0.05

# How much of what the recipient received must have come from accounts that
# GAVE THE TOKEN UP AND WERE PAID FOR IT (a pool, a bonding curve, a market
# maker). A relayed transfer -- a wallet's tokens moved to another wallet, a
# third key paying the fee and the rent -- has a sender that received
# nothing; the release review's case is exactly that shape plus a tip.
DEST_SELLER_SHARE = 0.5


def _token_accounts(tx: dict) -> dict:
    """{token account: (owner, mint)} for every token account the payload
    names -- the transfers' from/to accounts and the balance changes'."""
    accts: dict = {}
    for t in tx.get("tokenTransfers") or []:
        m = t.get("mint")
        for acct, owner in ((t.get("fromTokenAccount"), t.get("fromUserAccount")),
                            (t.get("toTokenAccount"), t.get("toUserAccount"))):
            if acct and m:
                accts.setdefault(acct, (owner, m))
    for a in tx.get("accountData") or []:
        for tb in a.get("tokenBalanceChanges") or []:
            if tb.get("tokenAccount") and tb.get("mint"):
                accts.setdefault(tb["tokenAccount"],
                                 (tb.get("userAccount"), tb["mint"]))
    return accts


def _destination_payment(tx: dict, payer: str, recipient: str, sellers: set,
                         flow: dict, balances: dict, weighed: bool,
                         native: dict) -> tuple[float, float, bool, bool]:
    """(SOL, USD of stables, paid unpriceably, took value back): what the
    payer put INTO the purchase, every figure >= 0.

    The release review's two cases, both of which credited a buy that never
    happened or overcharged one that did:

    * **A relayed transfer is not a purchase at almost no cost.** The payer
      of a delivered swap always pays the rent for the recipient's new token
      account (0.00204 SOL), the fee, and often a tip -- together over the
      0.003 SOL floor. So the payer's SOL spend counts only past the fee and
      past every lamport that ended up somewhere that did not sell the
      token: a token account other than wrapped SOL (rent), an account no
      token moved through (a tip, a protocol fee, a program account's rent).
      SOL that reached wrapped-SOL accounts (on its way to a pool), the
      accounts that gave the token up (a bonding curve, a market maker) or
      a route's own accounts is the payment.
    * **What the payer sent the RECIPIENT is not the price.** SOL, wrapped
      SOL or stables handed to the recipient in the same transaction (gas
      money, a top-up) were counted as what the token cost.

    Where SOL ENDED UP, like every payment here (`_quote_side`): a figure
    can only come out lower than the payer's own net change, never higher.
    """
    sol, usd, _spent_unpriced, took_unpriced = _quote_side(
        payer, flow, balances, weighed, native.get(payer, 0.0))
    took = sol >= MIN_TRADE_SOL or usd >= MIN_TRADE_USD or took_unpriced

    accts = _token_accounts(tx)
    users = {owner for owner, _ in accts.values() if owner}
    overhead = _num(tx.get("fee")) / 1e9
    for acct, change in native.items():
        if acct == payer or change <= 0:
            continue
        owner, mint = accts.get(acct, (None, None))
        if acct == recipient or owner == recipient:
            overhead += change      # handed to the recipient, or its rent
        elif mint == WSOL:
            continue                # wrapped SOL: the payment, to a pool
        elif mint:
            overhead += change      # rent for a token account opened here
        elif acct in sellers or acct in users:
            continue                # the seller paid (a curve), or a route
        else:
            overhead += change      # a tip, a fee, a program account's rent
    wsol = balances if weighed else flow
    # Wrapped SOL handed to the recipient, unless its wrapped-SOL account's
    # lamports already showed up above (a wSOL balance IS that account's
    # lamports): taken out once, never twice -- twice understated a real
    # payment, or refused it as none.
    seen = any(owner == recipient and mint == WSOL
               and native.get(acct, 0.0) > 0
               for acct, (owner, mint) in accts.items())
    to_recipient_sol = (0.0 if seen
                        else max(0.0, wsol.get((recipient, WSOL), 0.0)))
    to_recipient_usd = sum(max(0.0, q) * STABLE_MINTS[m]
                           for (who, m), q in flow.items()
                           if who == recipient and m in STABLE_MINTS)
    # To the lamport and the stable's own six decimals: what is left after
    # taking out the overhead is otherwise float residue, never a payment.
    sol_paid = round(max(0.0, -sol - overhead - to_recipient_sol), 9)
    usd_paid = round(max(0.0, -usd - to_recipient_usd), 6)
    # A quote asset nothing here prices (mSOL, jitoSOL, JLP) is a spend only
    # past what the recipient received of that same asset.
    spent_unpriced = any(
        who == payer and q < 0 and m in QUOTE_MINTS and m != WSOL
        and m not in STABLE_MINTS
        and -q - max(0.0, flow.get((recipient, m), 0.0)) > 1e-9 * -q
        for (who, m), q in flow.items())
    return sol_paid, usd_paid, spent_unpriced, took


def destination_buy(tx: dict) -> dict | None:
    """A swap the signer PAID for that delivered the token to ONE other wallet.

    Credited to the paying signer only when all of this holds, and None --
    no buy at all, exactly as before -- for anything less clear:

    1. the fee payer put real money into it (`_destination_payment`): SOL,
       wrapped SOL or a stablecoin (USDC, USDT, CASH), read from where it
       ENDED UP, past the fee, the rent, tips and whatever it handed the
       recipient, and over the floor (`MIN_TRADE_SOL` / `MIN_TRADE_USD`); a
       payment in a quote asset nothing here prices (mSOL, jitoSOL, JLP) is
       a spend that leaves the buy UNPRICED, never a cost of zero. A payer
       that also TOOK value back is ambiguous;
    2. the payer itself gave no token, and took none but dust of the one
       delivered -- it is not sending a bag it already held;
    3. ONE other account took the bought token: every other account that
       gained it (fee accounts, route dust, the payer) holds at most
       `DEST_DUST_SHARE` of what was delivered. That recipient only gained
       -- it lost no token and no SOL -- is on the ed25519 curve (a pool
       vault, an AMM authority or any program-owned account is a PDA, off
       it), and is not a program the transaction ran;
    4. somebody SOLD it: the accounts that gave the token up and were paid
       for it -- received anything else, or are program-owned (a vault) --
       supplied at least `DEST_SELLER_SHARE` of what the recipient got. A
       wallet's tokens relayed to another wallet have a sender that was
       paid nothing;
    5. the transaction is not one Helius types as never-a-trade (a plain
       TRANSFER a relayer paid the fee for is not a purchase).

    Two tokens each landing at their own wallet on one payment is two buys
    nobody can size apart: None. Returns {payer, recipient, mint, qty, sol,
    usd_quote, quote_stable, unpriced, spent_unpriced}; `qty` is what the
    recipient received, `sol` / `usd_quote` what the payer paid for it.
    """
    if not tx or tx.get("transactionError"):
        return None
    payer = tx.get("feePayer")
    if not payer or (tx.get("type") or "").upper() in NON_TRADE_TYPES:
        return None
    flow = token_flow(tx)
    if not flow:
        return None
    balances, weighed = balances_of(tx)
    native = native_change(tx)

    # A route can hand a token through an account and back; its net is then
    # float noise, not a movement. "Nothing" is measured against how much of
    # that token the transaction moved at all.
    volume: dict = {}
    for t in tx.get("tokenTransfers") or []:
        amount = _num(t.get("tokenAmount"))
        if t.get("mint") and amount > 0:
            volume[t["mint"]] = volume.get(t["mint"], 0.0) + amount

    def _moved(q: float, mint: str) -> bool:
        return abs(q) > 1e-9 * volume.get(mint, 0.0)

    kept = {}                           # what the payer itself took, by mint
    for (who, mint), q in flow.items():
        if who != payer or mint in QUOTE_MINTS or not _moved(q, mint):
            continue
        if q < 0:
            return None                 # it gave a token: not a purchase here
        kept[mint] = q

    programs = _programs(tx)
    found = []
    for mint in sorted({m for (_, m) in flow if m not in QUOTE_MINTS}):
        gains = {who: q for (who, m), q in flow.items()
                 if m == mint and q > 0 and _moved(q, mint)}
        others = {w: q for w, q in gains.items() if w != payer}
        if not others:
            continue
        to = max(others, key=others.get)
        total = sum(gains.values())
        if total - gains[to] > DEST_DUST_SHARE * total:
            continue                    # a split delivery, not one recipient
        if any(who == to and q < 0 and _moved(q, m)
               for (who, m), q in flow.items()):
            continue                    # it paid out a token: a pool's shape
        if native.get(to, 0.0) < 0 or to in programs or _on_curve(to) is not True:
            continue
        # Who gave it up, and whether they were paid for it.
        losers = {who: -q for (who, m), q in flow.items()
                  if m == mint and q < 0 and who not in (payer, to)
                  and _moved(q, mint)}
        sold = sum(q for who, q in losers.items()
                   if native.get(who, 0.0) > 0 or _on_curve(who) is False
                   or any(w == who and m != mint and q2 > 0 and _moved(q2, m)
                          for (w, m), q2 in flow.items()))
        if sold < DEST_SELLER_SHARE * gains[to]:
            continue                    # nobody sold it: a relayed transfer
        found.append((mint, to, set(losers)))
    if len(found) != 1:
        return None
    mint, to, sellers = found[0]
    if set(kept) - {mint}:
        return None                     # it took a different token itself

    sol, usd, spent_unpriced, took = _destination_payment(
        tx, payer, to, sellers, flow, balances, weighed, native)
    paid = sol >= MIN_TRADE_SOL or usd >= MIN_TRADE_USD
    if not (paid or spent_unpriced) or took:
        return None
    stables = {_stable_symbol(m) for (who, m), q in flow.items()
               if who == payer and m in STABLE_MINTS and q}
    return {"payer": payer, "recipient": to, "mint": mint,
            "qty": flow[(to, mint)], "sol": sol, "usd_quote": usd,
            "quote_stable": next(iter(stables)) if len(stables) == 1 else None,
            "unpriced": not paid, "spent_unpriced": spent_unpriced}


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
    # A swap paid for here and delivered elsewhere (`destination_buy`, the
    # $FTR report): the payer's buy, the recipient's transfer -- the same
    # decision the watch path reads, so the two cannot drift apart.
    dest = destination_buy(tx)
    # What passed THROUGH each wallet, per token: a route via the wallet's
    # own account nets to float residue (1.16e-10 of 1,287,248 $FTR in a
    # split delivery), and residue is not a movement -- it was a buy of
    # nothing at the full price. `audit/watch.py :: buys` holds the same line.
    gross: dict = {}
    for t in tx.get("tokenTransfers") or []:
        amount = _num(t.get("tokenAmount"))
        for k in ("fromUserAccount", "toUserAccount"):
            if t.get(k) and t.get("mint") and amount > 0:
                gross[(t[k], t["mint"])] = gross.get((t[k], t["mint"]),
                                                     0.0) + amount

    legs, transfers, funding = [], [], []

    for w in sorted(mine):
        if dest and w == dest["payer"]:
            legs.append({"sig": sig, "wallet": w, "mint": dest["mint"],
                         "side": "buy", "sol": dest["sol"],
                         "usd_quote": dest["usd_quote"],
                         "quote_stable": dest["quote_stable"],
                         "qty": dest["qty"], "venue": venue, "ts": ts,
                         "slot": slot, "unpriced": dest["unpriced"],
                         "type": tx_type,
                         # Where the tokens went: the card says so, and the
                         # wallet's own balance will not show this buy.
                         "recipient": dest["recipient"]})
            continue
        sol, usd, spent_unpriced, took_unpriced = _quote_side(
            w, flow, balances, weighed, native.get(w, 0.0))
        # Both lanes' rules on the token side (wf/integrate-3): residue is
        # no movement (the $FTR route, against what passed through), and a
        # movement is what the wallet ENDED UP with (`_ended_up`, the
        # Token-2022 transfer fee).
        moved = {m: _ended_up(balances, weighed, w, m, q)
                 for (who, m), q in flow.items()
                 if who == w and m not in QUOTE_MINTS
                 and abs(q) > 1e-9 * gross.get((w, m), 0.0)}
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
                if (dest and w == dest["recipient"]
                        and mint == dest["mint"]):
                    # Still a transfer, never this wallet's buy: the money
                    # was the payer's. But its origin IS established now.
                    why = (f"bought in a swap {dest['payer']} signed and "
                           f"paid for, delivered to this wallet")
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


def usd_floor(leg: dict, basis: str | None) -> bool:
    """Is `value_leg`'s figure a FLOOR, not the buy? True where a real SOL
    side went unpriced and the stables were summed alone: "at least $X" is
    not $X. ONE rule for the follow-up's size (`app._followup_sizes`) and
    the card's size tier (`audit.cardkit.size_tier(floor=)`), so a floor
    can never be tiered as a total in one place and stored as one in the
    other.

    "A real SOL side" beside stables is `value_leg`'s own line,
    FEE_CEILING_SOL -- under it is the fee, rent and a tip, and the stables
    ARE the payment (wf/integrate-3: this read MIN_TRADE_SOL, and a $14,000
    USDC buy carrying 0.0032 SOL of rent and priority fee was a "floor" --
    compact, no follow-up size -- which the accuracy lane's second review
    had just fixed in `value_leg`). `value_leg` leaves a SOL side past it
    unpriced whole, so this holds only for a leg valued some other way."""
    return (basis == "stablecoin"
            and float((leg or {}).get("sol") or 0.0) >= FEE_CEILING_SOL)
