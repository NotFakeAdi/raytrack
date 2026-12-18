"""Closed-trade accounting on the scanned token, and a read on how much weight
a holder deserves.

SCOPE, because the number is worthless read as something it is not: closed_trades
is about THIS TOKEN only. The cross-token record — the number people actually
want — comes from audit/gmgn.py, and rate_holder prefers it when present.
"""
from .classify import FLAGGED

DAY = 86400
WINDOW = 30 * DAY


def closed_trades(activity: dict | None, price_at, now: int | None = None) -> dict | None:
    """Realised profit per sell, on a moving average cost basis.

    Average cost rather than FIFO because a memecoin position is not a tax
    return: the question is whether a sell was above or below what the position
    had cost by that point, and averaging answers it without pretending to know
    which particular tokens went out the door.
    """
    if not activity or activity.get("partial") or not price_at:
        return None
    import time as _t
    now = now or int(_t.time())

    held_amt = held_cost = 0.0
    closes = []

    for e in activity["events"]:
        px = price_at(e["ts"])
        if not px:
            continue
        if e["amount"] > 0:
            held_amt += e["amount"]
            held_cost += e["amount"] * px
            continue
        # Cannot sell what we never saw them acquire. A wallet whose first priced
        # event is a sell was given the tokens somewhere we could not read, and
        # counting that as pure profit would invent a win.
        out = min(-e["amount"], held_amt)
        if out <= 0 or held_amt <= 0:
            continue
        avg = held_cost / held_amt
        basis = out * avg
        closes.append({"ts": e["ts"], "pnl": out * px - basis, "basis": basis})
        held_amt -= out
        held_cost -= basis

    if not closes:
        return {"closes": 0, "wins": 0, "winRate": None, "realisedUsd": 0.0, "recent": None}

    wins = sum(1 for c in closes if c["pnl"] > 0)
    recent = [c for c in closes if c["ts"] >= now - WINDOW]
    recent_wins = sum(1 for c in recent if c["pnl"] > 0)

    return {
        "closes": len(closes),
        "wins": wins,
        "winRate": wins / len(closes) * 100,
        "realisedUsd": sum(c["pnl"] for c in closes),
        "recent": {
            "closes": len(recent),
            "wins": recent_wins,
            "winRate": recent_wins / len(recent) * 100,
            "realisedUsd": sum(c["pnl"] for c in recent),
        } if recent else None,
    }


BANDS = {"solid": "Worth weighing", "mixed": "Read with care", "thin": "Do not lean on it"}


def rate_holder(h: dict, *, record=None, params=None, gmgn=None) -> dict:
    """How much weight this holder's position deserves.

    Not a reputation and not a score anyone else would recognise — a summary of
    what is already on the row, so a wallet does not have to be read field by
    field to answer "is this a real holder or noise". Every point comes with the
    reason attached, so it can be argued with, which is the only way a number
    like this stays honest.

    Three bands, not a percentile: the inputs are heuristics tuned by whoever set
    the parameters, and "68 out of 100" claims a precision they cannot support.
    """
    notes = []
    score = 50
    params = params or {}

    def add(points: int, text: str):
        nonlocal score
        score += points
        notes.append({"points": points, "text": text})

    # GMGN's cross-token record first, when there is one. It outranks everything
    # below because it describes what the wallet has actually done with money
    # hundreds of times over, while the rest is inference from one token and a
    # portfolio snapshot.
    if gmgn:
        tags = [str(t).lower() for t in (gmgn.get("tags") or [])]
        if any("wash" in t for t in tags):
            add(-45, "GMGN tags it as a wash trader")
        if any(("sandwich" in t or "mev" in t) for t in tags):
            add(-30, "GMGN tags it as an MEV or sandwich bot")
        if "top_dev" in tags:
            add(-25, "GMGN tags it as a token deployer")
        if any(t in tags for t in ("smart_money", "smart_degen", "pump_smart",
                                   "renowned", "app_smart_money", "launchpad_smart")):
            add(15, "GMGN tags it as smart money")
        if "arbitrager" in tags:
            add(-18, "an arbitrageur, so the balance is inventory rather than a position")
        if "bluechip_owner" in tags:
            add(6, "holds blue chips, so it is not only in memecoins")

        # A wallet that mostly trades tokens it deployed is not a trader with a
        # record, it is a launcher marking its own homework.
        created, tokens = gmgn.get("createdTokens") or 0, gmgn.get("tokens") or 0
        if created > 0 and tokens > 0 and created > tokens / 2:
            # Worded as a count, not a ratio. createdTokens is all-time and
            # tokens is the 30-day period, so the two are not a subset of each
            # other and phrasing it as one produced "deployed 16 of the 15
            # tokens it has traded".
            add(-35, f"deployed {created} token{'' if created == 1 else 's'} of its own, "
                     f"against {tokens} traded in the last 30 days")

        # Only when the stats call actually landed. Without the guard a
        # rate-limited lookup reads as "traded nothing", which is a finding about
        # a wallet invented from our own failure to ask.
        wr = gmgn.get("winRate")
        # A win rate is a statement about closed trades. A wallet that has never
        # sold has none, and GMGN reports that as 0% -- which is indistinguishable
        # from having lost every one of them, and was being docked fourteen points
        # as though it had. "0% win rate over 7 tokens" beside "realised +$0" is
        # not a bad record, it is an absent one.
        never_closed = not gmgn.get("sells") and not (gmgn.get("realisedUsd") or 0)
        if gmgn.get("statsKnown") and tokens < 5:
            add(-10, f"only {tokens} tokens traded, too few to read")
        elif wr is not None and wr <= 0 and never_closed:
            add(-5, f"has never closed a trade across {tokens} tokens, so there is "
                    "no record to judge")
        elif wr is not None:
            if wr >= 45:
                add(18, f"{round(wr)}% win rate across {tokens} tokens")
            elif wr >= 30:
                add(6, f"{round(wr)}% win rate across {tokens} tokens")
            else:
                add(-14, f"{round(wr)}% win rate across {tokens} tokens")

        realised = gmgn.get("realisedUsd")
        if realised is not None:
            if realised > 50000:
                add(12, f"up {_short(realised)} realised this month")
            elif realised < -50000:
                add(-12, f"down {_short(-realised)} realised this month")

        graded = sum(gmgn.get(k) or 0 for k in ("rugged", "losers", "small", "good", "moon"))
        if graded >= 20 and (gmgn.get("rugged") or 0) / graded >= 0.5:
            add(-10, "half its positions went below −50%")

        public = ("kol" in tags or "top_followed" in tags
                  or any("copy" in t for t in tags)
                  or (gmgn.get("twitter") and (gmgn.get("followers") or 0) >= 10000))
        if public:
            add(-8, "a public account, so the position may be paid for and the entry is crowded")

    # Flags next, because nothing on the chain outweighs them.
    flagged = [l for l in h["labels"] if l in FLAGGED]
    if flagged:
        add(-40, "carries " + " and ".join(f.replace("_", " ") for f in flagged))
    if "fresh" in h["labels"]:
        add(-20, "wallet was created just before it bought")

    # Track record length. A wallet trading for a year through conditions it did
    # not choose is a different proposition from one made last week.
    import time as _t
    if h.get("firstTxTs"):
        age_days = (_t.time() - h["firstTxTs"]) / DAY
        if age_days >= 365:
            add(12, f"wallet is {int(age_days // 365)}y old")
        elif age_days >= 180:
            add(7, "wallet is over six months old")
        elif age_days < 30 and "fresh" not in h["labels"]                 and h.get("txCountExact") is not False:
            # Only when the whole history was actually read. The signature scan
            # stops after a fixed number of pages, and on a wallet doing
            # thousands of transactions those pages cover days rather than
            # years -- firstTxTs is then the oldest tx SEEN, not the first one
            # made. Read as a birthday it turned an 11-month-old wallet into a
            # 3-day-old one and docked it twelve points for it.
            add(-12, f"wallet is only {int(age_days)} days old")

    # Size and spread. Money that survived being spread across a portfolio has
    # been managed; a single position is a bet.
    if h.get("usdKnown"):
        if (h.get("usdTotal") or 0) >= params.get("whaleUsd", 100000):
            add(10, "carries whale-scale capital")
        if (h.get("positionCount") or 0) >= 8:
            add(8, f"holds {h['positionCount']} priced positions")
        elif (h.get("positionCount") or 0) <= 1 and not h.get("unpricedCount"):
            # Only when there is genuinely nothing else. positionCount counts
            # the holdings that could be PRICED, and on an EVM chain a wallet
            # routinely carries thousands of unpriced airdrops alongside them --
            # one real wallet came back 44 priced against 2,127 unpriced. Saying
            # "holds nothing but this token" over those is a claim about a
            # portfolio nobody could read, and it took eight points off the
            # score for it. Unknown holdings are not absent holdings.
            add(-8, "holds nothing but this token")

        pos, total = h.get("positionUsd"), h.get("usdTotal") or 0
        if pos and total and pos / total > 0.9:
            add(-10, "almost the whole wallet is in this one token")
        if (h.get("stableUsd") or 0) > total * 0.1:
            add(5, "keeps a stable reserve")

    # Only worth saying when there is no cross-token record to say it better.
    if record and not gmgn:
        # Zero costed sells can also mean that the sales had no known basis.
        if record["closes"] == 0 and h.get("sells") == 0 and (h.get("buys") or 0) > 1:
            add(10, f"added {h['buys']} times with no sells recorded")
        if record.get("winRate") is not None and record["closes"] >= 3:
            if record["winRate"] >= 60:
                add(8, f"{round(record['winRate'])}% of costed sells here were up")
            elif record["winRate"] <= 25:
                add(-6, f"only {round(record['winRate'])}% of costed sells here were up")

    if "exchange" in h["labels"]:
        add(-15, "may be a custodial wallet, so the position is not one person's")

    score = max(0, min(100, score))
    band = "solid" if score >= 65 else "mixed" if score >= 38 else "thin"
    notes.sort(key=lambda n: abs(n["points"]), reverse=True)
    return {"score": score, "band": band, "notes": notes}


def _short(n, prefix="$") -> str:
    """Compact money for a reason string, which sits inline and cannot afford
    $173,644.95935 in the middle of a sentence."""
    v = abs(float(n or 0))
    if v >= 1e6:
        return f"{prefix}{v / 1e6:.1f}M"
    if v >= 1e3:
        return f"{prefix}{v / 1e3:.0f}k"
    return f"{prefix}{round(v)}"
