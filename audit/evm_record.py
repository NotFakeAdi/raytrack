"""A wallet's trading record on an EVM chain, from its token transfers.

GMGN answers this on Solana -- win rate, realised profit, how its positions
ended -- and covers no other chain, so every Ethereum and Base wallet card read
"No cross-token record for this wallet". True, and the most useful half of the
card missing.

It is reconstructable. A swap moves two tokens in one transaction: the wallet
receives one and sends the other. Group an address's transfers by transaction,
find the pairs, and the side that is a known quote token says what the trade was
worth. Match buys against sells per token and the rest follows.

Three things it does NOT do, and says so rather than guessing:

  * A swap quoted in something that is neither a stablecoin nor the wrapped
    native is skipped. Valuing a token-for-token trade needs a price for both
    sides at that moment, and getting that wrong invents profit.
  * The wrapped-native leg is valued at TODAY's coin price, not the price on the
    day. Over thirty days that is a real error on an ETH-quoted trade, which is
    why the card calls the figure approximate. Stablecoin-quoted trades are
    exact.
  * A position still open has no realised number. It is counted as open, never
    as a loss -- the difference between a record and a scoreboard.

Thirty days, to match what the card says on its face.
"""
import time
from collections import defaultdict

WINDOW = 30 * 86400

# How many closed trades before a win rate is a rate rather than an anecdote.
# The same floor the GMGN adapter applies to the figure it reports, so "win
# rate" means one thing across the bot whichever chain produced it.
MIN_SCORED = 5

# Anything whose symbol is one of these is a dollar. Checked against the chain's
# own quote table FIRST, by address, because anyone can deploy a token called
# USDC; this is the fallback for the stables a chain row does not list.
STABLES = {"USDC", "USDT", "DAI", "BUSD", "USDBC", "FRAX", "LUSD", "USDE",
           "USD1"}     # USD1 (WLFI) trades on BNB and Ethereum as a quote


def _num(value, decimals):
    try:
        return int(value) / (10 ** int(decimals or 18))
    except (TypeError, ValueError):
        return None


def _known(addr, tok, quotes):
    """The quote symbol for this token, by address first.

    By address because anyone can deploy a token called USDC, and a record that
    trusts the symbol can be handed any valuation the owner of the wallet being
    examined would like it to have.
    """
    sym = (tok.get("symbol") or "").upper()
    return quotes.get(addr) or (sym if sym in STABLES else None)


def _is_quote(addr, tok, quotes, wrapped):
    k = _known(addr, tok, quotes)
    return bool(k) and (k.upper() in STABLES or k.lower() == wrapped)


def _quote_usd(addr, tok, qty, quotes, wrapped, native_usd):
    k = _known(addr, tok, quotes)
    if not k:
        return None
    if k.upper() in STABLES:
        return qty
    if k.lower() == wrapped:
        return qty * native_usd if native_usd else None
    return None


def build(transfers, wallet, chain, native_usd, now=None):
    """The record, and the reason there is not one.

    Returns (record, why_not) with exactly one of the two set, so a caller never
    has to work out whether an empty record means "this wallet does not trade"
    or "the read failed". Those are different sentences and the card prints
    whichever it is given.
    """
    now = now or int(time.time())
    since = now - WINDOW
    me = (wallet or "").lower()
    if not transfers:
        return None, "the explorer returned no token transfers for this wallet"

    quotes = {a.lower(): sym for a, (sym, _d) in (chain.quotes or {}).items()}
    wrapped = "w" + (chain.native or "").lower()

    by_tx = defaultdict(list)
    in_window = 0
    for t in transfers:
        ts = t.get("_ts") or 0
        if ts and ts < since:
            continue
        in_window += 1
        by_tx[t.get("transaction_hash")].append(t)
    if not in_window:
        return None, "no token transfers in the last 30 days"

    pos = defaultdict(lambda: {"symbol": None, "inQty": 0.0, "outQty": 0.0,
                               "costUsd": 0.0, "gotUsd": 0.0, "firstBuy": 0,
                               "lastSell": 0, "buys": 0, "sells": 0})
    swaps = skipped_shape = skipped_quote = 0

    for legs in by_tx.values():
        if len(legs) < 2:
            continue

        # Netted per token and direction, NOT matched leg against leg.
        #
        # Requiring exactly one leg each way threw away most real swaps.
        # Measured on a live wallet: a single buy looks like "IN ASTEROID, OUT
        # USDC, OUT USDC", because the payment leaves in two pieces when a fee
        # is split off. That is one trade, not a shape to give up on, and
        # summing by token first makes the two-leg and three-leg cases the same
        # case.
        ins, outs, meta, ts = defaultdict(float), defaultdict(float), {}, 0
        for l in legs:
            tok = l.get("token") or {}
            addr = (tok.get("address_hash") or "").lower()
            qty = _num((l.get("total") or {}).get("value"),
                       (l.get("total") or {}).get("decimals"))
            if not addr or qty is None:
                continue
            meta[addr] = tok
            ts = l.get("_ts") or ts
            to_me = ((l.get("to") or {}).get("hash") or "").lower() == me
            from_me = ((l.get("from") or {}).get("hash") or "").lower() == me
            if to_me and not from_me:
                ins[addr] += qty
            elif from_me and not to_me:
                outs[addr] += qty

        # Anything that both arrived and left in the same transaction nets out:
        # a router handing back change is not a position.
        for addr in set(ins) & set(outs):
            net = ins[addr] - outs[addr]
            ins[addr], outs[addr] = max(0.0, net), max(0.0, -net)
        ins = {a: q for a, q in ins.items() if q > 0}
        outs = {a: q for a, q in outs.items() if q > 0}

        def split(side):
            q = {a: v for a, v in side.items()
                 if _is_quote(a, meta.get(a, {}), quotes, wrapped)}
            return q, {a: v for a, v in side.items() if a not in q}

        in_q, in_t = split(ins)
        out_q, out_t = split(outs)

        def total_usd(side):
            out = 0.0
            for a, q in side.items():
                v = _quote_usd(a, meta.get(a, {}), q, quotes, wrapped, native_usd)
                if v is None:
                    return None
                out += v
            return out

        if len(in_t) == 1 and out_q and not in_q and not out_t:
            paid = total_usd(out_q)
            if paid is None:
                skipped_quote += 1
                continue
            addr = next(iter(in_t))
            p = pos[addr]
            p["symbol"] = p["symbol"] or (meta.get(addr) or {}).get("symbol")
            p["inQty"] += in_t[addr]
            p["costUsd"] += paid
            p["buys"] += 1
            p["firstBuy"] = min(p["firstBuy"] or ts, ts) if ts else p["firstBuy"]
            swaps += 1
        elif len(out_t) == 1 and in_q and not out_q and not in_t:
            proceeds = total_usd(in_q)
            if proceeds is None:
                skipped_quote += 1
                continue
            addr = next(iter(out_t))
            p = pos[addr]
            p["symbol"] = p["symbol"] or (meta.get(addr) or {}).get("symbol")
            p["outQty"] += out_t[addr]
            p["gotUsd"] += proceeds
            p["sells"] += 1
            p["lastSell"] = max(p["lastSell"], ts)
            swaps += 1
        else:
            # Token for token, a stable shuffle, a liquidity add, or a claim
            # with no payment at all. Real transactions, and not ones this can
            # value without inventing a price for a side that has none.
            skipped_shape += 1

    if not swaps:
        if skipped_shape or skipped_quote:
            return None, (f"none of the {skipped_shape + skipped_quote} swaps "
                          "here could be valued - they were quoted in "
                          "something other than a stablecoin or the wrapped "
                          "native, or routed through more than two tokens")
        return None, "no swaps in the last 30 days"

    closed, wins, losses, realised, holds = [], 0, 0, 0.0, []
    buckets = {"moon": 0, "good": 0, "small": 0, "losers": 0, "rugged": 0}

    for p in pos.values():
        if not p["sells"] or p["costUsd"] <= 0:
            continue
        # Only the part actually sold, against what that part cost. A wallet
        # that sold a third of its bag has realised a third of its cost, and
        # comparing the whole cost against a third of the proceeds would report
        # a loss on a winning trade.
        sold_share = min(1.0, (p["outQty"] / p["inQty"]) if p["inQty"] else 1.0)
        cost = p["costUsd"] * sold_share
        if cost <= 0:
            continue
        pnl = p["gotUsd"] - cost
        closed.append(p)
        realised += pnl
        if pnl > 0:
            wins += 1
        else:
            losses += 1
        mult = p["gotUsd"] / cost
        if mult >= 5:
            buckets["moon"] += 1
        elif mult >= 2:
            buckets["good"] += 1
        elif mult >= 1:
            buckets["small"] += 1
        elif mult >= 0.5:
            buckets["losers"] += 1
        else:
            buckets["rugged"] += 1
        if p["firstBuy"] and p["lastSell"] > p["firstBuy"]:
            holds.append(p["lastSell"] - p["firstBuy"])

    if not closed:
        n = len(pos)
        return None, (f"{n} token{'' if n == 1 else 's'} bought and none sold "
                      "yet - nothing has closed, so there is no win rate")

    return {
        "source": "chain",
        "statsKnown": True,
        "tokens": len(pos),
        "closed": len(closed),
        "wins": wins,
        "losses": losses,
        # The card's field names, not this file's preferred ones.
        #
        # These were "winrate", and the card reads g["winRate"] because that is
        # what the GMGN adapter emits. A record with a perfectly good 100% in
        # it therefore rendered as "Win rate N/A -- only 2 tokens traded, too
        # few to score", on every EVM wallet card, because the key the renderer
        # looked for was never there. Nothing failed and nothing said so.
        #
        # `buys` and `sells` matter for the same reason: _winrate uses them to
        # tell "sold nothing yet" from "lost every trade", and GMGN reports
        # both as zero.
        #
        # Withheld under five closed trades, matching the rule the GMGN adapter
        # applies to its own figure. One closed trade is a 0% or a 100% and
        # neither is a record; _winrate already has the sentence for it.
        "winRate": (wins / len(closed) * 100) if len(closed) >= MIN_SCORED else None,
        "buys": sum(p["buys"] for p in pos.values()),
        "sells": sum(p["sells"] for p in pos.values()),
        "realisedUsd": realised,
        "netUsd": realised,
        "avgHoldSec": int(sum(holds) / len(holds)) if holds else None,
        "openCount": len(pos) - len(closed),
        # So the card can say what this was built from, and how much of the
        # wallet's activity it had to leave out.
        "swaps": swaps,
        "skipped": skipped_shape + skipped_quote,
        "approximate": bool(native_usd),
        **buckets,
    }, None
