"""What an additional buy actually means.

The old top-up card was four lines of arithmetic: "Topped up $723 — 6 buys, now
7 in total". Every number in it was true and none of them answered the
question, which is whether somebody is building a position or fidgeting.

**A buy count is not conviction.** Six buys and no sells is accumulation; six
buys and five sells is a wallet trading, and the two produce the same "6" on a
card that only counts. What separates them is what happened to the POSITION,
and that is what this measures.

**Size is relative to the position, not to the wallet's ambition.** A $100 add
onto $10k is a top-up; a $5k add onto $6k nearly doubles the commitment. The
same dollar figure means opposite things at either end of that, and the card
had been printing the dollar figure.

**Price context decides which direction the conviction points.** Adding while
the position is 40% underwater is averaging down -- somebody defending a thesis.
Adding while it is up 80% is averaging up -- somebody pressing a winner. Those
are different events and neither is "topped up".

Nothing here fetches. Every input arrives on the hit, having been read once by
`watch.token_position`, so this cannot slow an alert or fail in a way that
costs a card. Where an input is missing the dimension DROPS OUT rather than
scoring zero, exactly as buy significance does -- and where too much is missing
to say anything, the classification is `unknown` and the card says so.
"""
from __future__ import annotations

# What the add did to the position, as a share of what was already there.
# A quarter is the line between topping up and materially increasing.
LIGHT_TOPUP = 0.08         # under 8% of the existing position
MEANINGFUL = 0.25          # a quarter more is a real increase
HEAVY = 0.75               # nearly doubling it

# How far the position has to be offside before adding is "averaging down"
# rather than simply adding. Wide, because a memecoin moves 15% before lunch.
UNDERWATER = -0.25
AHEAD = 0.50

# Classifications. Named for what was observed, never for a motive -- "possible
# averaging down" is what the evidence supports; "defending a thesis" is not.
NEW_POSITION = "new_position"
LIGHT = "light_topup"
DCA = "dca_add"
HEAVY_ACC = "heavy_accumulation"
AVERAGING_DOWN = "averaging_down"
AVERAGING_UP = "averaging_up"
RE_ENTRY = "re_entry"
DISTRIBUTION = "distribution"
REDUCTION = "reduction"
EXIT = "exit"
UNKNOWN = "unknown"

NAMES = {
    NEW_POSITION: ("🆕", "NEW POSITION"),
    LIGHT: ("➕", "LIGHT TOP-UP"),
    DCA: ("💰", "DCA / ADD"),
    HEAVY_ACC: ("🔥", "HEAVY ACCUMULATION"),
    AVERAGING_DOWN: ("📉", "AVERAGING DOWN"),
    AVERAGING_UP: ("📈", "AVERAGING UP"),
    RE_ENTRY: ("↩️", "POSITION RE-ENTRY"),
    DISTRIBUTION: ("📤", "DISTRIBUTION"),
    REDUCTION: ("🔻", "REDUCTION"),
    EXIT: ("🚪", "EXIT"),
    UNKNOWN: ("➕", "ADD"),
}

BANDS = ((85, "very high"), (70, "high"), (50, "moderate"), (30, "low"),
         (0, "minimal"))

# A trivial add cannot demonstrate high conviction however committed the wallet
# has been. Without this ceiling a $100 top-up onto $10k inherited the score of
# the four purchases before it and read as a conviction event, which is the
# opposite of what it is.
LIGHT_CEILING = 45.0

# Sells this close to the buy count mean the wallet is trading the token rather
# than building a position in it. A strict `sells >= buys` only catches the
# rarer case; five sells against six buys is the one that matters.
CHURN_RATIO = 0.7


def band(value: float | None) -> str | None:
    if value is None:
        return None
    for floor, name in BANDS:
        if value >= floor:
            return name
    return "minimal"


def _ratio(num, den):
    """A ratio, or None when the denominator cannot carry one.

    A zero denominator is UNKNOWN, not infinity: a position read as $0 has not
    got infinitely significant adds, it has an unreadable position.
    """
    try:
        num, den = float(num), float(den)
    except (TypeError, ValueError):
        return None
    return num / den if den > 0 else None


def analyse(*, add_usd: float | None, position: dict | None,
            wallet_worth: float | None = None,
            worth_kind: str | None = None,
            price_now: float | None = None,
            liquidity: float | None = None,
            mcap: float | None = None,
            volume24h: float | None = None,
            now: int | None = None) -> dict:
    """Classify one additional buy and score the conviction behind it.

    `position` is what watch.token_position returned -- read AFTER the add, so
    the position before it is derived rather than measured. Said in `basis`,
    because a derived figure and a read one are different claims.
    """
    import time
    now = int(now or time.time())
    p = position or {}

    out = {
        "classification": UNKNOWN,
        "score": None,
        "band": None,
        "metrics": {},
        "reasons": [],
        "basis": None,
    }

    def say(text: str, sign: str = "·"):
        out["reasons"].append({"sign": sign, "text": text})

    buys = p.get("buys")
    sells = p.get("sells")
    if not p or buys is None:
        out["reason_missing"] = (
            "this wallet's history with the token could not be read, so the "
            "add cannot be put against a position")
        say(out["reason_missing"], "?")
        return out

    open_usd = p.get("openUsd")
    bought = p.get("boughtUsd")
    sold = p.get("soldUsd")

    # The position BEFORE this add. Derived by subtraction, and labelled as
    # derived -- token_position is read after the buy lands, so "previous" is
    # arithmetic rather than an observation.
    prior = None
    if open_usd is not None and add_usd:
        prior = max(0.0, float(open_usd) - float(add_usd))
    out["basis"] = ("the position before this add is the current one minus the "
                    "add, not a separate reading")

    share = _ratio(add_usd, prior) if prior else None
    m = {
        "add_usd": add_usd,
        "previous_position_usd": prior,
        "position_usd": open_usd,
        "position_change_pct": round(share * 100, 1) if share is not None else None,
        "buys": buys,
        "sells": sells,
        "invested_usd": bought,
        "sold_usd": sold,
        "net_invested_usd": (bought - sold) if (bought is not None and sold is not None) else None,
        "realised_usd": p.get("realisedUsd"),
        "unrealised_usd": p.get("unrealisedUsd"),
        "cost_usd": p.get("openCostUsd"),
        "avg_entry_usd": p.get("avgEntryUsd"),
        "first_price_usd": p.get("firstPriceUsd"),
        "price_now": price_now,
        "buy_over_liquidity": _ratio(add_usd, liquidity),
        "buy_over_mcap": _ratio(add_usd, mcap),
        "buy_over_volume": _ratio(add_usd, volume24h),
        "buy_over_wallet": _ratio(add_usd, wallet_worth),
        "partial_history": bool(p.get("partial")),
    }
    # Position ROI, from the wallet's own money rather than from the chart.
    if bought:
        realised = p.get("realisedUsd") or 0.0
        unreal = p.get("unrealisedUsd")
        if unreal is not None:
            m["position_roi_pct"] = round(100.0 * (realised + unreal) / bought, 1)
    if p.get("firstTs"):
        m["held_for_sec"] = max(0, now - int(p["firstTs"]))
    if p.get("lastBuyTs"):
        m["since_last_buy_sec"] = max(0, now - int(p["lastBuyTs"]))
    if p.get("lastSellTs"):
        m["since_last_sell_sec"] = max(0, now - int(p["lastSellTs"]))

    # Where the position stands against the entry. `first_price` is what the
    # wallet paid on its first buy; the average entry is what it has paid
    # overall, and they answer different questions.
    move = None
    if price_now and p.get("firstPriceUsd"):
        move = price_now / float(p["firstPriceUsd"]) - 1.0
        m["move_since_first_entry_pct"] = round(move * 100, 1)
    elif price_now and p.get("avgEntryUsd"):
        move = price_now / float(p["avgEntryUsd"]) - 1.0
        m["move_since_avg_entry_pct"] = round(move * 100, 1)
    out["metrics"] = m

    # ---- classification -------------------------------------------------
    #
    # Price context first, because it changes what the same add MEANS. Then
    # size relative to the position. A count never decides anything on its own.
    if buys <= 1 and not sells:
        cls = NEW_POSITION
    elif sells and sells >= buys:
        # More exits than entries: whatever this add is, the wallet has been
        # distributing, and calling it accumulation would be reading half the
        # record.
        cls = DISTRIBUTION
    elif move is not None and move <= UNDERWATER:
        cls = AVERAGING_DOWN
    elif move is not None and move >= AHEAD:
        cls = AVERAGING_UP
    elif p.get("lastSellTs") and p.get("lastBuyTs") and \
            int(p["lastSellTs"]) > int(p["lastBuyTs"]):
        cls = RE_ENTRY
    elif share is not None and share >= HEAVY:
        cls = HEAVY_ACC
    elif share is not None and share < LIGHT_TOPUP:
        cls = LIGHT
    elif share is not None:
        cls = DCA
    else:
        cls = DCA if buys > 1 else UNKNOWN
    out["classification"] = cls
    icon, name = NAMES.get(cls, NAMES[UNKNOWN])
    out["headline"] = f"{icon} {name}"

    # ---- conviction ------------------------------------------------------
    #
    # Weighted over the dimensions that were readable, renormalised over those.
    # A missing input must not drag the score down: an unreadable liquidity
    # makes an add unmeasurable against the market, not insignificant.
    parts: dict[str, float] = {}

    if share is not None:
        # How much more of itself the position just became.
        if share >= HEAVY:
            parts["size"] = 95.0
            say(f"the add is {share * 100:.0f}% of what was already held — it "
                f"nearly {'doubled' if share < 1.2 else 'multiplied'} the "
                f"position", "+")
        elif share >= MEANINGFUL:
            parts["size"] = 72.0
            say(f"the add increased the position by {share * 100:.0f}%", "+")
        elif share >= LIGHT_TOPUP:
            parts["size"] = 45.0
            say(f"the add increased the position by {share * 100:.0f}%", "·")
        else:
            parts["size"] = 18.0
            say(f"the add is only {share * 100:.1f}% of the position — a "
                f"top-up rather than a commitment", "−")

    # Buying without ever selling is the accumulation signal. Selling as much
    # as buying is trading, and the count is identical in both.
    if buys is not None and sells is not None:
        if sells == 0 and buys >= 4:
            parts["pattern"] = 92.0
            say(f"{buys} buys and no sells since first entry", "+")
        elif sells == 0 and buys >= 2:
            parts["pattern"] = 74.0
            say(f"{buys} buys and no sells", "+")
        elif sells and buys and sells / buys >= CHURN_RATIO:
            # Nearly as many exits as entries is churning, not building.
            #
            # This was `sells >= buys`, which five sells against six buys does
            # not satisfy -- so the brief's own example of "active trading, not
            # accumulation" fell through to a neutral "6 buys, 5 sells" that
            # said nothing. A ratio is the right test; a strict inequality only
            # catches the case where the wallet has sold MORE times than it
            # bought, which is rarer than the one that matters.
            parts["pattern"] = 15.0
            say(f"{buys} buys and {sells} sells — this wallet is trading the "
                f"token, not accumulating it", "−")
        elif sells and buys > sells * 2:
            parts["pattern"] = 60.0
            say(f"{buys} buys against {sells} sell"
                f"{'' if sells == 1 else 's'} — still net accumulating", "·")
        else:
            parts["pattern"] = 40.0
            say(f"{buys} buys and {sells} sells — a mixed record", "·")

    # Adding while offside is a stronger statement than adding into strength.
    if move is not None:
        if move <= UNDERWATER:
            parts["conviction_context"] = 85.0
            say(f"adding while {abs(move) * 100:.0f}% below its first entry", "+")
        elif move >= AHEAD:
            parts["conviction_context"] = 68.0
            say(f"adding while {move * 100:.0f}% above its first entry", "+")
        else:
            parts["conviction_context"] = 50.0

    # Committing a real share of the wallet.
    wallet_share = m.get("buy_over_wallet")
    if wallet_share is not None:
        if worth_kind not in ("exact", "priced"):
            # A floor understates the wallet and so overstates this share.
            parts["commitment"] = min(60.0, 100.0 * min(1.0, wallet_share * 8))
        else:
            parts["commitment"] = min(100.0, 100.0 * min(1.0, wallet_share * 8))
        if wallet_share >= 0.05:
            say(f"the add is {wallet_share * 100:.1f}% of everything the "
                f"wallet holds", "+")

    if not parts:
        out["reason_missing"] = ("nothing about the position or the wallet "
                                 "could be measured, so the add cannot be "
                                 "scored")
        say(out["reason_missing"], "?")
        return out

    # A first position has no accumulation history to be judged against, so
    # there is no conviction to measure yet -- and a low number here would read
    # as "this wallet is not committed" about a wallet that has just arrived.
    # The buy significance score is what describes a first entry.
    if cls == NEW_POSITION:
        out["reason_missing"] = ("this is a first position, so there is no "
                                 "accumulation pattern to measure conviction "
                                 "against yet")
        say(out["reason_missing"], "?")
        return out

    WEIGHTS = {"size": 0.34, "pattern": 0.30, "conviction_context": 0.20,
               "commitment": 0.16}
    total = sum(WEIGHTS[k] for k in parts)
    score = sum(parts[k] * WEIGHTS[k] for k in parts) / total
    if cls == LIGHT:
        score = min(score, LIGHT_CEILING)
    out["score"] = round(score, 1)
    out["band"] = band(score)
    out["parts"] = {k: round(v, 1) for k, v in parts.items()}
    out["inputs_missing"] = sorted(set(WEIGHTS) - set(parts))

    # A history that hit the paging ceiling has not seen the first buy, so
    # every "since first entry" figure is a floor. Said rather than implied.
    if p.get("partial"):
        say("the position history is longer than could be read, so the counts "
            "and the entry price are floors", "?")
    return out


def sell_analysis(*, sold_usd: float | None, position: dict | None,
                  price_now: float | None = None) -> dict:
    """The same treatment for a reduction. §48.

    A sell card that says "sold $2.4k" leaves every question unanswered: what
    share of the position, what is left, was it profitable, is this the first
    time they have reduced.
    """
    p = position or {}
    out = {"classification": UNKNOWN, "metrics": {}, "reasons": [],
           "headline": NAMES[UNKNOWN][1]}

    def say(text, sign="·"):
        out["reasons"].append({"sign": sign, "text": text})

    if not p or p.get("buys") is None:
        out["reason_missing"] = ("the wallet's history with this token could "
                                 "not be read, so what it sold out of is "
                                 "unknown")
        say(out["reason_missing"], "?")
        return out

    held = p.get("heldTokens") or 0
    open_usd = p.get("openUsd")
    before = None
    if open_usd is not None and sold_usd:
        before = float(open_usd) + float(sold_usd)
    share = _ratio(sold_usd, before) if before else None

    full_exit = held <= 0
    cls = EXIT if full_exit else (
        DISTRIBUTION if (share is not None and share >= 0.5) else REDUCTION)
    out["classification"] = cls
    icon, name = NAMES[cls]
    out["headline"] = f"{icon} {name}"

    out["metrics"] = {
        "sold_usd": sold_usd,
        "position_before_usd": before,
        "position_after_usd": open_usd,
        "sold_share_pct": round(share * 100, 1) if share is not None else None,
        "realised_usd": p.get("realisedUsd"),
        "buys": p.get("buys"), "sells": p.get("sells"),
        "invested_usd": p.get("boughtUsd"),
        "full_exit": full_exit,
        "first_reduction": (p.get("sells") or 0) <= 1,
        "partial_history": bool(p.get("partial")),
    }

    if share is not None:
        say(f"sold {share * 100:.0f}% of what it held", "·")
    if full_exit:
        say("nothing left — a full exit", "−")
    elif open_usd is not None:
        say(f"still holding about ${open_usd:,.0f}", "·")
    if (p.get("sells") or 0) <= 1:
        say("its first reduction in this token", "+")
    realised = p.get("realisedUsd")
    if realised is not None:
        say(f"realised {'+' if realised >= 0 else ''}${realised:,.0f} "
            f"{'in profit' if realised >= 0 else 'at a loss'}",
            "+" if realised >= 0 else "−")
    if p.get("partial"):
        say("the position history is longer than could be read, so these are "
            "floors", "?")
    return out
