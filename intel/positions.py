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

import copy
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
    def closed_ts(self) -> int | None:
        """When the bag closed, or None while it is open -- the stored
        `positions.closed_ts`, decided here once for both writers
        (`repo._rebuild_position`, `incremental.apply_trade`).

        The later of the last sale and the last transfer out. The release
        review: a buy delivered to another wallet (`_with_deliveries`) empties
        the bag by a TRANSFER, not a sale, and with only `last_exit_ts` read
        the row was qty 0 with closed_ts NULL -- every reader counting open
        positions by `closed_ts IS NULL` counted it, and the alert follow-up
        recorded the payer as 'holding' a bag it never had."""
        if self.is_open:
            return None
        done = [t for t in (self.last_exit_ts, self.last_transfer_ts) if t]
        return max(done) if done else None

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

    # How much of what is HELD right now carried a cost. The open bag is a
    # mixture -- some bought at a known price, some arrived from a buy nobody
    # could value -- and a realised figure taken over the whole quantity
    # charges a known cost against an unknown one. Tracked so a sale can be
    # split along the share that is actually accounted for.
    priced_qty: float = 0.0

    # Money that came back out of a part of the bag whose cost was never
    # known. It is proceeds, and it is deliberately NOT profit: reporting it
    # as profit is how a wallet that was handed its position outranks one that
    # paid for it.
    unbacked_proceeds_usd: float = 0.0

    # Sells that moved tokens and could not be valued. The reason a realised
    # figure can be complete-looking and still be a floor.
    unpriced_exits: int = 0

    # Tokens that LEFT by transfer, not by sale (`side="transfer_out"`). A
    # transfer is not a trade: it takes its pro-rata share of quantity and
    # cost basis out of the bag and realises nothing. Before these existed
    # the ledger never saw a transfer, so a bag sent to the wallet's own
    # second wallet stayed "open" here for ever and was marked to today's
    # price as unrealised profit on tokens it no longer had.
    transfers_out: int = 0
    transferred_out_qty: float = 0.0
    transferred_cost_usd: float = 0.0
    last_transfer_ts: int | None = None


def build(trades: list, *, chain: str = "", wallet: str = "",
          token: str = "") -> Position:
    """Fold trades into a position. Order-independent by sorting first.

    Sorting matters: realised P&L is computed against the average cost AT THE
    MOMENT OF THE SALE, so a sell processed before the buy that funded it would
    realise against a cost basis that did not exist yet. Rows come back from
    the database in whatever order the index offers, so this cannot be left to
    the caller.

    The final state of `replay()`, so the number a wallet page shows beside a
    trade and the number stored on the position row are the same arithmetic
    rather than two functions that agree today.
    """
    # No per-row copies: only the end state is returned, and the copies were
    # the bulk of a busy pair's rebuild (the .491 lesson, here on the stored
    # position's path: `repo._rebuild_position`).
    events = replay(trades, chain=chain, wallet=wallet, token=token,
                    snapshots=False)
    return events[-1]["position"] if events else Position(
        chain=chain or (_get(trades[0], "chain") if trades else ""),
        wallet=wallet, token=token)


def _with_deliveries(trades: list) -> list:
    """The rows, plus a `transfer_out` right after every BUY that carries a
    `recipient` -- a swap this wallet paid for that delivered the tokens to
    another wallet (`flows.destination_buy`, the $FTR report).

    The release review: the payer's ledger bag never closed. It was handed
    a buy of tokens it never held, and nothing took them out again, so the
    wallet page, the top-traders walk and every unrealised figure valued a
    bag the chain does not show. Decided HERE, inside the one replay, so
    every reader (the ledger, the live bag, the stored position, the walk)
    gets the same answer from the trade row alone -- and the webhook writes
    nothing more than the trade it already wrote (no second row, no second
    store write on the event loop). Like any transfer out, it takes its
    share of the cost with it and realises nothing: what the tokens did next
    is the recipient's story. `delivered_to` names where they went."""
    out = []
    for t in trades:
        out.append(t)
        to = _get(t, "recipient")
        if to and _get(t, "side") == "buy":
            out.append({"tx_hash": _get(t, "tx_hash"), "ts": _get(t, "ts"),
                        "token": _get(t, "token"), "side": "transfer_out",
                        "qty": _get(t, "qty"), "usd": None,
                        "price_usd": None, "counterparty": to,
                        "delivered_to": to, "internal": False,
                        # Its own cost leaves with it, exactly (None: the
                        # buy was unpriced, so no priced share leaves).
                        "delivered_cost_usd": _num(_get(t, "usd")),
                        "source": "delivered"})
    return out


def replay(trades: list, *, chain: str = "", wallet: str = "",
           token: str = "", snapshots: bool = True) -> list[dict]:
    """Every trade in order, with the position AS IT WAS after each one.

    What a trade-by-trade reconstruction needs and a final total cannot give:
    how big the bag was before this sell, what had been invested by then, what
    was realised at that point. The running figures are the same ones `build`
    ends with, because they ARE the ones `build` ends with.

    Two rules here that the flat version got wrong, both of which move money:

    **An unpriced sell still takes its basis out of the bag.** Leaving the cost
    behind while the quantity leaves raises the average entry on every exit
    nobody could price, so a wallet that sold half its position at an
    unquotable moment then shows a higher entry than it paid -- and a smaller
    profit than it made -- for the rest of the position's life.

    **Realised P&L is taken over the PRICED share of the bag only.** A position
    half bought with a known cost and half without has a known cost for half of
    it; charging the whole sale against an average computed over the whole
    quantity divides a real cost by an inflated denominator, which understates
    the entry and overstates the profit. The priced share is tracked
    separately, the sale is split along it, and the proceeds of the unpriced
    share are reported as `unbacked_proceeds_usd` rather than as profit.

    A row with `side="transfer_out"` (the ledger passes these from
    `token_transfers`; trades never carry it) is a third kind of event: it
    reduces the bag and its cost pro rata and realises nothing -- see that
    branch below. A caller passing only trades gets exactly the old replay --
    except that a buy carrying a `recipient` (delivered to another wallet)
    is followed by its own transfer out (`_with_deliveries`).

    `snapshots=False` leaves `position` None on every event but the last
    (which is the live position either way): a caller that reads only the
    end state and the running quantities -- `wallet_ledger.fold_bag`, on
    every webhook leg -- paid a copy per row, seconds on a busy wallet's
    history, on the event loop (2026-10-21: the site stopped answering).
    """
    rows = sorted(_with_deliveries(trades),
                  key=lambda t: (_ts(t) or 0, _get(t, "tx_hash") or "",
                                 _get(t, "side") == "transfer_out"))
    # Spelled out rather than as a conditional expression: `a or b if c else d`
    # parses as `(a or b) if c else d`, which is what was meant here but is not
    # what it looks like, and the next person to change it would be reading a
    # different precedence than Python is.
    if not chain and rows:
        chain = _get(rows[0], "chain") or ""
    p = Position(chain=chain, wallet=wallet, token=token)
    out: list[dict] = []

    for t in rows:
        side = _get(t, "side")
        qty = _num(_get(t, "qty"))
        usd = _num(_get(t, "usd"))
        ts = _ts(t)
        if not qty or qty <= 0:
            continue

        before_qty, before_cost = p.qty, p.cost_basis_usd
        realised_here = None

        if side == "buy":
            p.buys += 1
            p.bought_qty += qty
            p.qty += qty
            if usd is not None:
                p.priced_buys += 1
                p.invested_usd += usd
                p.bought_qty_priced += qty
                p.cost_basis_usd += usd
                p.priced_qty += qty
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
            # The average of what was PRICED, and the share of the bag that
            # carried a cost at all.
            avg = (p.cost_basis_usd / p.priced_qty) if p.priced_qty > 0 else 0.0
            share = (p.priced_qty / p.qty) if p.qty > 0 else 0.0
            priced_out = min(p.priced_qty, sold * share)

            p.sold_qty += qty
            p.qty = max(0.0, p.qty - qty)
            p.priced_qty = max(0.0, p.priced_qty - priced_out)
            # The cost leaves the bag whether or not the sale could be valued.
            p.cost_basis_usd = max(0.0, p.cost_basis_usd - avg * priced_out)

            if usd is not None:
                p.priced_sells += 1
                p.proceeds_usd += usd
                p.sold_qty_priced += qty
                if priced_out > 0 and avg:
                    backed_usd = usd * (priced_out / qty) if qty else usd
                    realised_here = backed_usd - (avg * priced_out)
                    p.realised_usd += realised_here
                # Proceeds from the part of the bag whose cost was never
                # known. Not profit: we do not know what it cost.
                loose = usd * (1 - (priced_out / qty if qty else 0))
                if loose > 0:
                    p.unbacked_proceeds_usd += loose
            else:
                p.unpriced_exits += 1
            if unbacked:
                p.evidence.setdefault("unbacked_sells", 0)
                p.evidence["unbacked_sells"] += 1
            if ts and (p.last_exit_ts is None or ts > p.last_exit_ts):
                p.last_exit_ts = ts
        elif side == "transfer_out":
            # NOT A SALE. The tokens left, so their share of the quantity AND
            # of the cost basis leaves with them -- pro rata over the whole
            # bag, priced and unpriced parts alike, so the average entry of
            # what stays is unchanged. Nothing is realised and nothing is
            # proceeds: what the tokens fetched (if anything) happened in
            # another wallet. A transfer of more than is held only moves what
            # is held; the rest arrived in history this ledger never saw.
            moved = min(qty, p.qty) if p.qty > 0 else 0.0
            if moved <= 0:
                p.evidence.setdefault("unbacked_transfers", 0)
                p.evidence["unbacked_transfers"] += 1
                continue
            share = moved / p.qty
            if _get(t, "delivered_to"):
                # A buy delivered elsewhere (`_with_deliveries`) leaves with
                # EXACTLY what it brought -- its own quantity and its own
                # cost -- never a pro-rata slice of a bag the wallet already
                # held: averaged, a $3 delivery out of a $1 bag left the
                # wallet's own tokens costed at $2.
                cost_out = min(p.cost_basis_usd,
                               _num(_get(t, "delivered_cost_usd")) or 0.0)
                priced_out = min(p.priced_qty, moved) if (
                    _get(t, "delivered_cost_usd") is not None) else 0.0
            else:
                cost_out = p.cost_basis_usd * share
                priced_out = p.priced_qty * share
            p.transfers_out += 1
            p.transferred_out_qty += moved
            p.transferred_cost_usd += cost_out
            p.priced_qty = max(0.0, p.priced_qty - priced_out)
            p.cost_basis_usd = max(0.0, p.cost_basis_usd - cost_out)
            p.qty = max(0.0, p.qty - moved)
            if ts and (p.last_transfer_ts is None or ts > p.last_transfer_ts):
                p.last_transfer_ts = ts
            # Whatever the transfer row says it was worth is not proceeds.
            usd = None

        out.append({
            "trade": t, "ts": ts, "side": side, "qty": qty, "usd": usd,
            "price_usd": (usd / qty if usd is not None and qty else None),
            "qty_before": before_qty, "qty_after": p.qty,
            "cost_before": before_cost, "cost_after": p.cost_basis_usd,
            "invested_to_date": p.invested_usd,
            "realised_here": realised_here,
            "realised_to_date": p.realised_usd,
            "position": _snapshot(p) if snapshots else None,
        })

    if p.buys and not p.priced_buys:
        p.evidence["cost"] = "no buy carried a price"
    if out:
        out[-1]["position"] = p
    return out


def _snapshot(p: Position) -> Position:
    """A copy of the running position, so an event keeps the state it saw.

    `evidence` is copied rather than shared: it accumulates as the replay goes
    on, and a shared reference would let a later trade rewrite what an earlier
    event reported.
    """
    clone = copy.copy(p)
    clone.evidence = dict(p.evidence)
    return clone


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
