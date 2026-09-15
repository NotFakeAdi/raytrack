"""One answer to "what does this wallet hold in this token", with its provenance.

Three implementations of that question exist in this repository and they do not
agree, because they cannot: they read different things.

    db.position(wallet, mint)        the `events` table -- trades seen SINCE
                                     THE PROCESS STARTED. Its own docstring
                                     says so. After a Railway restart it says
                                     a wallet has never traded.

    watch.token_position(...)        the token account's own signature
                                     history, walked back to its first
                                     transaction. Complete, Solana only, and
                                     the most expensive of the three.

    intel/positions.py               the durable `trades` table -- everything
                                     the bot has RECORDED, which is a subset
                                     of everything that happened.

None of them is wrong. They answer different questions, and the bug is a caller
picking one without knowing which question it asked. A card that says "6 buys"
from `db.position` after a restart is saying "6 buys since I woke up", and
nothing on the card says so.

**So this does not add a fourth implementation.** It picks the best available
source, returns one shape, and states which source answered and how complete it
is. A caller that needs exactness can check; a caller that does not still
cannot be misled, because the quality travels with the numbers.

    EXACT     the full on-chain history was walked
    PARTIAL   real history, but truncated (a paging ceiling)
    RECORDED  only what this bot has recorded -- a floor, never a total
    SESSION   only what this process has seen -- resets on restart
    UNKNOWN   nothing readable

Nothing here fetches. It reads what a caller already has, or the durable store.
Fetching a fresh on-chain history is `watch.token_position`, and it stays the
caller's decision because it is the expensive one.
"""
from __future__ import annotations
from audit.redact import redact

EXACT = "exact"
PARTIAL = "partial"
RECORDED = "recorded"
SESSION = "session"
UNKNOWN = "unknown"

# What each quality level means in one sentence, for a card or a dashboard.
# Kept here so every surface says the same thing about the same state.
MEANING = {
    EXACT: "the wallet's full history with this token was read",
    PARTIAL: "its history is longer than could be read, so these are floors",
    RECORDED: "only what this bot has recorded, which is a floor rather than "
              "a total",
    SESSION: "only what this process has seen since it started",
    UNKNOWN: "its history with this token could not be read",
}

# Ordered best-first. A source lower down is never preferred over one above it.
ORDER = (EXACT, PARTIAL, RECORDED, SESSION, UNKNOWN)


def _blank(quality: str, source: str | None = None) -> dict:
    return {
        "quality": quality, "source": source,
        "meaning": MEANING[quality],
        "buys": None, "sells": None,
        "bought_usd": None, "sold_usd": None,
        "held_tokens": None, "position_usd": None, "cost_usd": None,
        "realised_usd": None, "unrealised_usd": None,
        "first_ts": None, "last_buy_ts": None, "last_sell_ts": None,
        "avg_entry_usd": None, "first_price_usd": None,
        "legs": [],
        "is_open": None, "exited": None,
    }


def from_walk(position: dict | None) -> dict:
    """A `watch.token_position` result, in the canonical shape.

    This is the best source available: the token account is created by the
    first buy and touched by every trade after, so walking it is the complete
    record -- unless the walk hit its paging ceiling, which `partial` reports
    and which downgrades the quality to PARTIAL rather than being ignored.
    """
    if not position or position.get("buys") is None:
        return _blank(UNKNOWN, "token_account_walk")
    held = position.get("heldTokens") or 0
    return {
        "quality": PARTIAL if position.get("partial") else EXACT,
        "source": "token_account_walk",
        "meaning": MEANING[PARTIAL if position.get("partial") else EXACT],
        "buys": position.get("buys"), "sells": position.get("sells"),
        "bought_usd": position.get("boughtUsd"),
        "sold_usd": position.get("soldUsd"),
        "held_tokens": held,
        "position_usd": position.get("openUsd"),
        "cost_usd": position.get("openCostUsd"),
        "realised_usd": position.get("realisedUsd"),
        "unrealised_usd": position.get("unrealisedUsd"),
        "first_ts": position.get("firstTs"),
        "last_buy_ts": position.get("lastBuyTs"),
        "last_sell_ts": position.get("lastSellTs"),
        "avg_entry_usd": position.get("avgEntryUsd"),
        "first_price_usd": position.get("firstPriceUsd"),
        "legs": position.get("legs") or [],
        "is_open": held > 0,
        "exited": held <= 0 and bool(position.get("sells")),
    }


def from_trades(chain: str, wallet: str, token: str,
                price_now: float | None = None) -> dict:
    """The durable `trades` table -- what this bot has RECORDED.

    A floor and never a total: the bot records the trades it saw, and a wallet
    that traded before it was being watched has history nobody wrote down. The
    RECORDED quality is what stops that being printed as a complete record.
    """
    try:
        from data import engine
        from data import store as datastore
        from data.models import norm_address
    except Exception:                               # pragma: no cover
        return _blank(UNKNOWN, "trades")
    if not datastore.ready():
        return _blank(UNKNOWN, "trades")

    w = norm_address(chain, wallet)
    t = norm_address(chain, token)
    try:
        rows = engine.query(
            "SELECT side, qty, usd, price_usd, ts FROM trades WHERE chain=? "
            "AND wallet=? AND token=? ORDER BY ts", (chain, w, t))
    except Exception as e:                          # pragma: no cover
        print("[position_service.from_trades]", type(e).__name__, redact(e)[:90])
        return _blank(UNKNOWN, "trades")
    if not rows:
        return _blank(UNKNOWN, "trades")

    out = _blank(RECORDED, "trades")
    held = cost = bought = sold = realised = 0.0
    buys = sells = 0
    first_price = None
    legs = []
    for r in rows:
        qty = float(r.get("qty") or 0)
        usd = float(r.get("usd") or 0)
        if r["side"] == "buy":
            buys += 1
            bought += usd
            held += qty
            cost += usd
            if first_price is None and qty:
                first_price = usd / qty
            if out["first_ts"] is None:
                out["first_ts"] = r["ts"]
            out["last_buy_ts"] = r["ts"]
        else:
            sells += 1
            sold += usd
            take = min(qty, held) or qty
            # Average cost, the same choice watch.token_position makes. Two
            # cost-basis conventions for one wallet would put two different
            # realised figures on two surfaces.
            basis = (cost / held * take) if held > 0 else 0.0
            realised += usd - basis
            held = max(0.0, held - take)
            cost = max(0.0, cost - basis)
            out["last_sell_ts"] = r["ts"]
        legs.append({"side": r["side"], "usd": round(usd, 2), "ts": r["ts"]})

    value = held * price_now if price_now else None
    out.update({
        "buys": buys, "sells": sells, "bought_usd": bought, "sold_usd": sold,
        "held_tokens": held, "position_usd": value, "cost_usd": cost,
        "realised_usd": realised,
        "unrealised_usd": (value - cost) if value is not None else None,
        "avg_entry_usd": (cost / held) if held > 0 else None,
        "first_price_usd": first_price,
        "legs": legs[-12:],
        "is_open": held > 0,
        "exited": held <= 0 and sells > 0,
    })
    return out


def best(*, walk: dict | None = None, chain: str | None = None,
         wallet: str | None = None, token: str | None = None,
         price_now: float | None = None) -> dict:
    """The best position reading available, with its provenance attached.

    Order is fixed and not negotiable per call: a walked token account beats
    recorded trades beats nothing. A caller that wants a specific source calls
    that source directly -- this is for the callers that want the best answer
    and need to know which one they got.
    """
    if walk is not None:
        view = from_walk(walk)
        if view["quality"] in (EXACT, PARTIAL):
            return view
    if chain and wallet and token:
        view = from_trades(chain, wallet, token, price_now=price_now)
        if view["quality"] != UNKNOWN:
            return view
    return _blank(UNKNOWN)


def episode(view: dict) -> dict:
    """The position as an EPISODE: entry, accumulation, exit, re-entry.

    §6. One model the cards, the dashboard, the follow-ups and the performance
    tables all read, so position arithmetic lives here rather than being
    repeated in four renderers.

    An episode ends at a full exit. A buy after that starts a new one, which is
    why `exited` and `re_entered` are separate from `is_open` -- a wallet that
    exited and came back is not the same story as one that never left.
    """
    legs = view.get("legs") or []
    re_entered = False
    seen_exit = False
    running = 0.0
    for leg in legs:
        if leg.get("side") == "buy":
            if seen_exit:
                re_entered = True
            running += 1
        elif leg.get("side") == "sell":
            running -= 1
            # A sell that took the position to nothing is an exit. The legs do
            # not carry quantities, so this is only reliable at the end -- and
            # the authoritative answer is `exited` on the view.
    return {
        "quality": view.get("quality"),
        "meaning": view.get("meaning"),
        "first_entry_ts": view.get("first_ts"),
        "buys": view.get("buys"), "sells": view.get("sells"),
        "total_bought_usd": view.get("bought_usd"),
        "total_sold_usd": view.get("sold_usd"),
        "holdings": view.get("held_tokens"),
        "position_usd": view.get("position_usd"),
        "cost_usd": view.get("cost_usd"),
        "avg_cost_usd": view.get("avg_entry_usd"),
        "realised_usd": view.get("realised_usd"),
        "unrealised_usd": view.get("unrealised_usd"),
        "is_open": view.get("is_open"),
        "exited": view.get("exited"),
        "re_entered": re_entered,
        "legs": legs,
    }
