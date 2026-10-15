"""What a token was worth, kept deliberately apart from everything using it.

Separate because a price is the only fact in this engine with a shelf life.
Folded into the position row it would make "what is this worth now" and "what
did they pay" the same column, and a position would silently rewrite its own
history every time the market moved.

**There is no zero here.** A price that could not be read is an ABSENT ANSWER,
never `0.0`. That distinction is the difference between "this token is
worthless" -- a finding, and usually a rug -- and "nobody would quote it right
now", which is a statement about an index having a bad minute. Collapsing them
makes an unpriceable position look like a total loss, and a wallet holding it
look like a terrible trader.

Every reading carries four things, and callers are expected to use all of them:

    price       the number
    ts          when it was true
    source      who said so
    confidence  how much of a claim it is

    spot     read now, from a live index
    recent   read within the freshness window; still usable
    stale    older than the window. Usable ONLY when the caller says so, and
             then it must be rendered with its age
    none     nothing would quote it. Not a price of zero
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from data import engine
from data import repo as _repo

# How old a stored price may be and still count as `recent`. Deliberately
# short: this is the number a P&L is computed against, and an hour-old price on
# a token that moves 40% an hour is not a valuation, it is a guess wearing one.
FRESH_SECONDS = 300

# Past this, a stored price is `stale` and will only be handed to a caller that
# asked for stale explicitly.
STALE_SECONDS = 6 * 3600


@dataclass(slots=True)
class Price:
    """One reading. `usd` is None when nothing would quote it."""
    chain: str
    token: str
    usd: float | None
    ts: int | None = None
    source: str = ""
    confidence: str = "none"      # spot | recent | stale | none

    @property
    def known(self) -> bool:
        return self.usd is not None

    @property
    def age(self) -> int | None:
        return None if self.ts is None else max(0, int(time.time()) - self.ts)

    def usable(self, *, allow_stale: bool = False) -> bool:
        """May a caller compute money from this?

        Stale is excluded by default, and that default is the point: a P&L
        computed from a six-hour-old price is not wrong in a way anybody can
        see, which is exactly what makes it dangerous.
        """
        if not self.known:
            return False
        return self.confidence in ("spot", "recent") or (
            allow_stale and self.confidence == "stale")


def none(chain: str, token: str) -> Price:
    return Price(chain=chain, token=token, usd=None, confidence="none")


def record(chain: str, token: str, usd: float | None, source: str,
           ts: int | None = None, confidence: str = "spot") -> None:
    """Store a reading. A missing price stores NOTHING.

    Not a row with a null, and certainly not a zero: an absent row is how the
    schema says "nobody quoted this", and writing a placeholder would make the
    price history claim a measurement that was never taken.
    """
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`): an 0x token is never a Solana row.
    chain = _repo.filed(chain, token, "prices.record")
    if usd is None or usd <= 0:
        return
    engine.execute(
        "INSERT INTO prices(chain,token,ts,price_usd,source,confidence) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT (chain,token,ts,source) DO NOTHING",
        (chain, token.lower() if token.startswith("0x") else token,
         int(ts or time.time()), float(usd), source, confidence), write=True)


def latest(chain: str, token: str, *, at: int | None = None) -> Price:
    """The best stored reading, graded by age.

    `at` asks for the price AS OF a moment -- the nearest reading at or before
    it -- which is what an entry price needs. Without it the question is "what
    is it worth now", and the newest reading answers that.
    """
    tok = token.lower() if token.startswith("0x") else token
    if at is None:
        row = engine.one(
            "SELECT price_usd, ts, source FROM prices WHERE chain=? AND token=? "
            "ORDER BY ts DESC LIMIT 1", (chain, tok))
    else:
        row = engine.one(
            "SELECT price_usd, ts, source FROM prices WHERE chain=? AND token=? "
            "AND ts<=? ORDER BY ts DESC LIMIT 1", (chain, tok, int(at)))
    if not row:
        return none(chain, tok)

    age = max(0, int(at or time.time()) - int(row["ts"]))
    grade = ("recent" if age <= FRESH_SECONDS
             else "stale" if age <= STALE_SECONDS
             else "stale")
    return Price(chain=chain, token=tok, usd=float(row["price_usd"]),
                 ts=int(row["ts"]), source=row["source"] or "", confidence=grade)


def value(qty: float | None, price: Price, *, allow_stale: bool = False):
    """qty x price, or None. Never zero for a missing price.

    The one function every caller should use instead of multiplying by hand,
    because `qty * (price.usd or 0)` is the exact line that turns "unknown"
    into "worthless" -- and it reads as perfectly reasonable code.
    """
    if qty is None or not price.usable(allow_stale=allow_stale):
        return None
    return float(qty) * float(price.usd)


def from_market(chain: str, token: str, market: dict | None,
                source: str = "market") -> Price:
    """A reading taken from a market row the bot already fetched.

    Recorded on the way past, so the price history fills in from ordinary
    traffic rather than needing a collector of its own.
    """
    px = (market or {}).get("priceUsd")
    # `if not px` let a NEGATIVE price through: -5 is truthy, so a malformed or
    # hostile market row produced a Price that reported itself as known and was
    # then multiplied by a quantity. record() refuses to store one, which meant
    # the bad value never persisted and was therefore easy to miss -- it only
    # existed in the object handed straight back to the caller.
    try:
        px = float(px) if px is not None else None
    except (TypeError, ValueError):
        px = None
    if px is None or px <= 0:
        return none(chain, token)
    now = int(time.time())
    record(chain, token, px, source, ts=now, confidence="spot")
    return Price(chain=chain, token=token, usd=float(px), ts=now,
                 source=source, confidence="spot")
