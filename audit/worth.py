"""What one wallet is worth, decided in one place.

This has been fixed four times and come back three, so it is worth saying why.
The card makes two statements about money: a badge at the top (WHALE) and a
line in the body (worth $92k / could not be priced). They were decided in
separate places from separate dicts, so they could disagree -- and when they
disagreed the reader had no way to tell which one was the lie. Now both read
this, and a disagreement is not expressible.

The other half of the bug was treating the question as yes-or-no. A wallet is
not either priced or unpriceable. The price index can refuse while the chain
still answers, and a card that already knows the wallet holds $57k of the token
it is reporting on has no business printing "could not be priced" three lines
above it. Four states, in order of how much they are worth trusting:

  exact    the index priced everything it holds
  empty    the index answered and it holds nothing -- a finding, not a failure
  floor    the index would not answer, but something definite says AT LEAST this
  unknown  nothing definite. Only now is "could not be priced" honest.
"""


# The least a floor may be and still be worth stating. money() renders
# anything under fifty cents as "$0", so a floor below this is a claim about
# money that cannot show the money.
FLOOR_MIN_USD = 1.0


def reading(w: dict, position: dict | None = None, symbol: str | None = None) -> dict:
    """The best-supported statement about this wallet's worth.

    `w` is the enriched wallet (or the alert payload -- they carry the same
    field names on purpose). `position` is this wallet's history with the token
    being reported on, when the card has one: tokens it is still holding are
    money it definitely has, whatever the index says.
    """
    if w.get("usdKnown"):
        total = float(w.get("usdTotal") or 0)
        if total > 0:
            return {"kind": "exact", "usd": total,
                    "positions": int(w.get("positionCount") or 0)}
        # A wallet holding six tokens nobody will price is not an empty wallet.
        #
        # Measured on a live Base address: 0 priced holdings, 6 unpriced, and
        # the card read "Wallet is empty — nothing priced in it right now".
        # The second half was true and the first half was a finding the data
        # does not support — the explorer answered, it simply has no rate for
        # anything this wallet holds, and "empty" is the one word that tells
        # the reader to stop looking.
        unpriced = int(w.get("unpricedCount") or 0)
        if unpriced:
            return {"kind": "unpriced", "usd": None, "positions": 0,
                    "unpriced": unpriced}
        return {"kind": "empty", "usd": 0.0, "positions": 0}

    # The index refused. Add up what is known anyway, from sources that cannot
    # refuse: the chain's own SOL balance, and the open value of the position
    # this very card is about.
    parts, usd = [], 0.0
    native = w.get("solOnlyUsd")
    if isinstance(native, (int, float)) and native > 0:
        usd += float(native)
        # Whatever the chain's own coin is called. It was the literal "SOL",
        # which on a Base card is a statement about the wrong chain.
        parts.append(w.get("nativeSymbol") or "SOL")
    # The token side of an EVM portfolio when the native side would not read.
    # Definite money, from a source that answered, and without it the reading
    # falls all the way back to "could not be priced" for a wallet whose
    # holdings are sitting right there in `positions`.
    held = w.get("pricedTokensUsd")
    if isinstance(held, (int, float)) and held > 0:
        usd += float(held)
        parts.append("its priced tokens")

    open_usd = (position or {}).get("openUsd")
    if isinstance(open_usd, (int, float)) and open_usd > 0:
        usd += float(open_usd)
        parts.append(symbol.strip().upper() if symbol else "this token")

    # A floor has to be a number worth printing.
    #
    # This was `usd > 0`, and a real Ethereum alert went out reading "Wallet
    # holds at least $0 -- ETH alone; the price index would not value the
    # rest". True, and useless: the wallet held a fraction of a dollar of gas,
    # money() rounds that to $0, and the reader is left with a sentence that
    # claims money and then shows none. That is the same rule the whale badge
    # follows -- if a card claims money it must be able to show the money --
    # applied at the bottom of the range instead of the top.
    #
    # Below a dollar there is nothing to say, so it says nothing rather than
    # saying zero. "Could not be priced" is the honest reading of a wallet
    # whose only known holding rounds away.
    if usd >= FLOOR_MIN_USD:
        return {"kind": "floor", "usd": usd, "parts": parts,
                "error": w.get("priceError")}
    return {"kind": "unknown", "usd": None, "error": w.get("priceError")}


def at_least(w: dict, position: dict | None = None) -> float:
    """The largest figure the card can stand behind. Zero when there is none.

    Used for the size decision, which is a claim about money and so may only be
    made from money that is known. A floor is a fine basis for it: a wallet
    holding a definite $92k is a whale whether or not an index will confirm the
    rest.
    """
    return reading(w, position).get("usd") or 0.0


def is_whale(w: dict, position: dict | None = None) -> bool:
    """May this card wear the size badge?

    The badge is a claim that the wallet is big. Two things have to hold: the
    card can show a number, and the number is big. Checking only the first is
    how a wallet with $2.3k of SOL and a failed index lookup kept a WHALE badge
    -- the money was showable and nobody asked whether it was whale money.
    """
    from .classify import DEFAULTS
    return at_least(w, position) >= DEFAULTS["whaleUsd"]
