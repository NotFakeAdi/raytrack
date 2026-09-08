"""What a wallet holds in one token, what it paid, and what that is worth.

Deterministic and computed here, never by a model. Every number below comes
from trades already stored plus, for the unrealised half only, one price.

The rule that shapes all of it: **priced and unpriced trades are counted
separately, and the coverage is reported.** A wallet with ten buys where three
had no quotable cost has a known quantity and a partly known cost, so its
average entry is an average over seven trades -- and a card that prints that
number without saying so is claiming a completeness the data does not have.
`cost_coverage` travels with every position for exactly that reason.

Accounting is weighted average cost, not FIFO. Two reasons rather than one:
a memecoin position is bought in clips within minutes, so lot boundaries carry
almost no information; and average cost is what a trader means by "my entry".
FIFO would produce a different realised P&L on the same trades and a reader
comparing the card with their own exchange would be right to say it was wrong.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import prices


@dataclass(slots=True)
class Position:
    chain: str
    wallet: str
    token: str

    qty: float = 0.0                  # what is held now
    bought_qty: float = 0.0
    sold_qty: float = 0.0

    invested_usd: float = 0.0         # cost of the PRICED buys only
    proceeds_usd: float = 0.0         # value of the PRICED sells only
    realised_usd: float = 0.0
    cost_basis_usd: float = 0.0       # cost still sitting in the open bag

    buys: int = 0
    sells: int = 0
    priced_buys: int = 0
    priced_sells: int = 0

    first_entry_ts: int | None = None
    last_entry_ts: int | None = None
    last_exit_ts: int | None = None

    # Filled in by value_with(); left None until a price is supplied, because
    # "we have not priced it" and "it is worth nothing" are different.
    current_price: float | None = None
    current_value_usd: float | None = None
    unrealised_usd: float | None = None
    roi_pct: float | None = None
    price_confidence: str = "none"

    evidence: dict = field(default_factory=dict)

    # ---- derived, and honest about what they are averages OF --------------

    @property
    def is_open(self) -> bool:
        # A dust threshold rather than > 0. Selling "everything" routinely
        # leaves a rounding remainder, and a position of 1e-14 tokens reported
        # as open makes every closed trade look unfinished.
        return self.qty > max(1e-9, self.bought_qty * 1e-9)

    @property
    def avg_entry_usd(self) -> float | None:
        """Average price of the buys that HAD a price. None if none did."""
        if not self.priced_buys or self.bought_qty_priced <= 0:
            return None
        return self.invested_usd / self.bought_qty_priced

    @property
    def avg_exit_usd(self) -> float | None:
        if not self.priced_sells or self.sold_qty_priced <= 0:
            return None
        return self.proceeds_usd / self.sold_qty_priced

    @property
    def cost_coverage(self) -> float | None:
        """What share of the buys carried a cost. None when there are no buys.

        The number that stops avg_entry_usd being read as a fact about the
        whole position.
        """
        return (self.priced_buys / self.buys) if self.buys else None

    @property
    def holding_seconds(self) -> int | None:
        """How long the position has been held, or was held.

        Measured to the last exit for a closed position and left to the caller
        to compare against `now` for an open one -- this module does not read
        the clock, so its output is reproducible.
        """
        if self.first_entry_ts is None:
            return None
        if not self.is_open and self.last_exit_ts:
            return max(0, self.last_exit_ts - self.first_entry_ts)
        return None

    # Quantities that carried a price, tracked alongside the totals so the
    # averages above divide by the right denominator.
    bought_qty_priced: float = 0.0
    sold_qty_priced: float = 0.0


def build(trades: list, *, chain: str = "", wallet: str = "",
          token: str = "") -> Position:
    """Fold trades into a position. Order-independent by sorting first.

    Sorting matters: realised P&L is computed against the average cost AT THE
    MOMENT OF THE SALE, so a sell processed before the buy that funded it would
    realise against a cost basis that did not exist yet. Rows come back from
    the database in whatever order the index offers, so this cannot be left to
    the caller.
    """
    rows = sorted(trades, key=lambda t: (_ts(t) or 0, _get(t, "tx_hash") or ""))
    # Spelled out rather than as a conditional expression: `a or b if c else d`
    # parses as `(a or b) if c else d`, which is what was meant here but is not
    # what it looks like, and the next person to change it would be reading a
    # different precedence than Python is.
    if not chain and rows:
        chain = _get(rows[0], "chain") or ""
    p = Position(chain=chain, wallet=wallet, token=token)

    for t in rows:
        side = _get(t, "side")
        qty = _num(_get(t, "qty"))
        usd = _num(_get(t, "usd"))
        ts = _ts(t)
        if not qty or qty <= 0:
            continue

        if side == "buy":
            p.buys += 1
            p.bought_qty += qty
            p.qty += qty
            if usd is not None:
                p.priced_buys += 1
                p.invested_usd += usd
                p.bought_qty_priced += qty
                p.cost_basis_usd += usd
            if p.first_entry_ts is None or (ts and ts < p.first_entry_ts):
                p.first_entry_ts = ts
            if ts and (p.last_entry_ts is None or ts > p.last_entry_ts):
                p.last_entry_ts = ts
        elif side == "sell":
            p.sells += 1
            # A sale cannot take out more than is held. Chains disagree with
            # this bot's view of a wallet all the time -- tokens arrive by
            # airdrop, by transfer, or from before the bot was watching -- so
            # the excess is sold from a basis of nothing rather than driving
            # the quantity negative.
            sold = min(qty, p.qty) if p.qty > 0 else 0.0
            unbacked = qty - sold
            avg = (p.cost_basis_usd / p.qty) if p.qty > 0 else 0.0

            p.sold_qty += qty
            p.qty = max(0.0, p.qty - qty)
            if usd is not None:
                p.priced_sells += 1
                p.proceeds_usd += usd
                p.sold_qty_priced += qty
                # Realised only against the part that had a cost. The unbacked
                # remainder is proceeds with no basis, and counting it as pure
                # profit would flatter a wallet that was airdropped its bag.
                if sold > 0 and avg:
                    backed_usd = usd * (sold / qty) if qty else usd
                    p.realised_usd += backed_usd - (avg * sold)
                p.cost_basis_usd = max(0.0, p.cost_basis_usd - avg * sold)
            if unbacked:
                p.evidence.setdefault("unbacked_sells", 0)
                p.evidence["unbacked_sells"] += 1
            if ts and (p.last_exit_ts is None or ts > p.last_exit_ts):
                p.last_exit_ts = ts

    if p.buys and not p.priced_buys:
        p.evidence["cost"] = "no buy carried a price"
    return p


def value_with(p: Position, price: prices.Price, *,
               allow_stale: bool = False) -> Position:
    """Attach the unrealised half, or leave it unknown.

    Unrealised P&L, current value and ROI are all None unless a usable price
    exists. That is not caution for its own sake: `qty * (price or 0)` is the
    exact line that turns an unpriceable holding into a total loss, and it
    reads as perfectly ordinary code.
    """
    p.price_confidence = price.confidence
    if not price.usable(allow_stale=allow_stale):
        p.current_price = None
        p.current_value_usd = None
        p.unrealised_usd = None
        # ROI can still be honest for a CLOSED position: everything was sold,
        # so the return is entirely realised and needs no current price.
        if not p.is_open and p.invested_usd > 0:
            p.roi_pct = 100.0 * p.realised_usd / p.invested_usd
        else:
            p.roi_pct = None
        return p

    p.current_price = price.usd
    p.current_value_usd = prices.value(p.qty, price, allow_stale=allow_stale)
    p.unrealised_usd = (p.current_value_usd - p.cost_basis_usd
                        if p.current_value_usd is not None else None)
    if p.invested_usd > 0:
        total = p.realised_usd + (p.unrealised_usd or 0.0)
        p.roi_pct = 100.0 * total / p.invested_usd
    else:
        p.roi_pct = None
    return p


def summarise(p: Position) -> dict:
    """The position as a plain dict, with its own caveats attached."""
    return {
        "chain": p.chain, "wallet": p.wallet, "token": p.token,
        "qty": p.qty, "bought_qty": p.bought_qty, "sold_qty": p.sold_qty,
        "avg_entry_usd": p.avg_entry_usd, "avg_exit_usd": p.avg_exit_usd,
        "invested_usd": p.invested_usd or None,
        "proceeds_usd": p.proceeds_usd or None,
        "realised_usd": p.realised_usd if p.priced_sells else None,
        "unrealised_usd": p.unrealised_usd,
        "current_value_usd": p.current_value_usd,
        "roi_pct": p.roi_pct,
        "buys": p.buys, "sells": p.sells,
        "first_entry_ts": p.first_entry_ts, "last_entry_ts": p.last_entry_ts,
        "last_exit_ts": p.last_exit_ts,
        "open": p.is_open,
        "holding_seconds": p.holding_seconds,
        # Always present, never optional. Everything above that is an average
        # is an average over the priced trades only.
        "cost_coverage": p.cost_coverage,
        "price_confidence": p.price_confidence,
        "evidence": p.evidence or None,
    }


# ---- tolerant accessors, so this works on dataclasses AND database rows ---

def _get(t, name):
    return t.get(name) if isinstance(t, dict) else getattr(t, name, None)


def _num(v):
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _ts(t):
    v = _get(t, "ts")
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None
