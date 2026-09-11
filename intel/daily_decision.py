"""Add, hold, reduce or wait -- from one token's 24h wallet evidence. §8, §9, §13

Deterministic and explainable. Nothing here fetches, nothing here is a model,
and the same input always produces the same verdict and the same sentences.

Three rules shape all of it, and each is a failure this module exists to avoid.

**Counts are not evidence; weighted counts are.** §13. Ten freshies adding $100
between them is not the signal three whales adding $40k is, and a module that
adds up wallets reports the first as the louder event. Every positive dimension
is scored against the MONEY and the CLASS behind it, so one dominant wallet can
outweigh a crowd of dust -- which is the whole asymmetry §13 names.

**Unknown is not negative.** §8, and it is the rule most easily broken by
accident. A dimension nobody could read DROPS OUT of the weighting and is named
in `missing`; it never scores zero. Scoring an unread exit check as "no exits"
would manufacture a buy signal out of ignorance, and scoring it as "exits" would
manufacture a sell signal -- both are claims about a thing nobody looked at. The
only thing missing data may do is lower CONFIDENCE.

**A verdict may be refused.** `NO_SIGNAL` is a real output and is returned
whenever the evidence is too thin or too evenly split to say anything. A decision
layer that always decides is a decision layer whose output carries no
information, and §8 asks for this by name.

This module is deliberately ignorant of where the numbers came from. It is given
a tally and returns a verdict, so it can be tested exhaustively without a store,
a chain or a chat -- and so the collection side can change without the decision
vocabulary moving underneath the people reading it.
"""
from __future__ import annotations

# The verdicts, with the emoji the card leads each one with. Ordered from most
# positive to most negative; `ORDER` is what a leaderboard sorts on so the
# ranking and the wording can never disagree about which is stronger.
ADD = "add_conviction"
ACCUMULATE = "hold_accumulation"
WATCH = "hold_watch"
CAUTION = "caution"
REDUCE = "reduce"
NO_SIGNAL = "no_signal"

NAMES = {
    ADD:        ("🟢", "ADD WITH CONVICTION"),
    ACCUMULATE: ("🟢", "HOLD / ACCUMULATION"),
    WATCH:      ("🟡", "HOLD / WATCH"),
    CAUTION:    ("🟠", "CAUTION"),
    REDUCE:     ("🔴", "REDUCE / TAKE SOME OFF"),
    NO_SIGNAL:  ("⚪", "NO CLEAR SIGNAL"),
}

ORDER = (ADD, ACCUMULATE, WATCH, CAUTION, REDUCE, NO_SIGNAL)

HIGH, MEDIUM, LOW = "HIGH", "MEDIUM", "LOW"

# What a class of wallet is worth relative to an ordinary buyer, for the
# weighted count §13 asks for. Not a claim that a whale is four ordinary people
# -- it is a claim that a whale entering is four times as much EVIDENCE, which
# is what the report ranks on. Taken from the label vocabulary in
# audit/render.py's TIER map; nothing here invents a category.
CLASS_WEIGHT = {
    "whale": 4.0,
    "smart_money": 3.5,
    "kol": 3.0,
    "dormant": 2.5,
    "fresh": 1.0,
    "other": 1.0,
}

# Dollars of fresh-wallet money that count as one unit of evidence. The point is
# that value and headcount are both scored, so $100 spread over ten wallets
# cannot outrank $40k from three. Calibrated against the size floors the judge
# already uses -- WATCH_MIN_BUY_USD is $250, so $2.5k is ten ordinary entries.
VALUE_UNIT = 2500.0

# Below this much weighted evidence there is nothing to say, whichever side it
# is on. A single ordinary wallet buying once is not a finding about a token.
#
# Four, not two, and the difference is what makes the report worth opening.
# Measured against a ten-token run shaped like production: at 2.0, seven of the
# ten came back HOLD / ACCUMULATION, including one with two fresh wallets and
# $482 between them -- the same verdict as a token with fourteen wallets and
# $71k. A column of identical verdicts carries no information, and the reader
# learns to skip it.
#
# Four is roughly one whale, or four ordinary wallets, or $10k of adds. Below
# that the honest answer is NO CLEAR SIGNAL, which §8 asks for by name and which
# the quiet list at the end of the report is there to hold.
MIN_EVIDENCE = 4.0

# How far the two sides have to differ before the stronger one wins outright.
# Inside this band the answer is WATCH -- genuinely mixed, and §19's "Mixed"
# case asks for exactly that rather than for whichever side was 3% ahead.
DECISIVE = 1.6


def _weighted(counts: dict, value_usd: float | None) -> float:
    """One side's evidence: who moved, weighted by class, plus what it was worth.

    Value is added rather than multiplied so a token whose adds could not be
    priced still scores on its participants -- an unpriced add is not a
    worthless add, and multiplying would silently delete it.
    """
    score = sum(CLASS_WEIGHT.get(k, 1.0) * float(n or 0)
                for k, n in (counts or {}).items())
    if value_usd:
        score += float(value_usd) / VALUE_UNIT
    return round(score, 2)


def assess(tally: dict) -> dict:
    """The verdict for one token, from its 24h tally.

    `tally` is what services/daily_report.py built:

        adds        {class: unique wallets} that increased exposure
        reductions  {class: unique wallets} that decreased it
        add_usd     dollars added, or None when nothing would price it
        sold_usd    dollars taken out, or None
        full_exits  wallets that went to zero
        exits_known whether reductions could be OBSERVED at all on this chain
        net_usd     add_usd - sold_usd when both are known, else None

    `exits_known` is the important one and it is why this cannot be inferred
    from the counts. On a chain where no sell is ever recorded, zero reductions
    and zero observed reductions are the same number and opposite facts.
    """
    # The weighting reads `adds_primary` -- one class per wallet -- and the
    # SENTENCES read `adds`, which overlaps. A fresh whale scored as 4.0 + 1.0
    # would be worth more than a whale for the crime of being new, which is not
    # a thing anybody decided; but "8 freshies, 2 of them whales" is what a
    # reader means, so the displayed counts overlap and the weighted ones do not.
    weigh = tally.get("adds_primary") or tally.get("adds") or {}
    adds = tally.get("adds") or {}
    cuts = tally.get("reductions") or {}
    exits_known = bool(tally.get("exits_known"))
    full_exits = int(tally.get("full_exits") or 0)

    pos = _weighted(weigh, tally.get("add_usd"))
    neg = _weighted(cuts, tally.get("sold_usd")) if exits_known else 0.0
    # A wallet leaving entirely is an event in itself, not merely a reduction.
    if exits_known and full_exits:
        neg += 2.0 * full_exits

    missing, reasons = [], []
    if not exits_known:
        missing.append("reductions")
    if tally.get("add_usd") is None and adds:
        missing.append("add value")

    def say(text):
        reasons.append(text)

    # --- the sentences, built from the same numbers the verdict is ----------
    # Unique wallets, from the non-overlapping map, so "14 wallets added" cannot
    # exceed the number of wallets that actually bought.
    n_add = sum(int(v or 0) for v in weigh.values())
    n_cut = sum(int(v or 0) for v in cuts.values())
    if n_add:
        # The breakdown comes from the non-overlapping map so the sentence adds
        # up. Read from `adds` it said "4 wallets added — 1 whale, 4 fresh",
        # which is five wallets in a sentence that opens by saying four: both
        # halves were true of different questions and the sentence was not.
        # The overlapping counts are on their own lines above, where a class
        # total is what the reader is asking for.
        bits = [f"{v} {_word(k)}" for k, v in sorted(
            weigh.items(), key=lambda kv: -CLASS_WEIGHT.get(kv[0], 1.0)) if v]
        say(f"{n_add} wallet{'' if n_add == 1 else 's'} added — "
            + ", ".join(bits[:4]))
    if tally.get("add_usd"):
        say(f"${tally['add_usd']:,.0f} of adds recorded")
    if exits_known and n_cut:
        bits = [f"{v} {_word(k)}" for k, v in sorted(
            cuts.items(), key=lambda kv: -CLASS_WEIGHT.get(kv[0], 1.0)) if v]
        say(f"{n_cut} reduced — " + ", ".join(bits[:4]))
    if exits_known and full_exits:
        say(f"{full_exits} full exit{'' if full_exits == 1 else 's'}")
    if exits_known and not n_cut:
        say("no reductions observed")

    # --- the verdict -------------------------------------------------------
    verdict = _pick(pos, neg, exits_known, full_exits)
    confidence = _confidence(pos, neg, missing, exits_known, verdict)

    if not exits_known:
        say("reductions cannot be observed on this chain, so this reads the "
            "buying side only")

    return {
        "decision": verdict,
        "icon": NAMES[verdict][0],
        "label": NAMES[verdict][1],
        "confidence": confidence,
        "positive": pos,
        "negative": neg,
        "net": round(pos - neg, 2),
        "reasons": reasons,
        "missing": missing,
        "wallets_added": n_add,
        "wallets_reduced": n_cut,
    }


def _word(key: str) -> str:
    """A class name as a card says it, singular-agnostic."""
    return {"whale": "whale", "smart_money": "smart money", "kol": "KOL",
            "dormant": "dormant", "fresh": "fresh", "other": "other"}.get(
                key, key.replace("_", " "))


def _pick(pos: float, neg: float, exits_known: bool, full_exits: int) -> str:
    """Which verdict the two scores support.

    Refuses before it decides. The thin-evidence check comes first because a
    token with one small buy and nothing else is not a CAUTION or an
    ACCUMULATE -- it is a token nothing happened in, and saying anything else
    about it spends the reader's attention on noise.
    """
    if pos < MIN_EVIDENCE and neg < MIN_EVIDENCE:
        return NO_SIGNAL

    # Selling side clearly ahead.
    if neg >= MIN_EVIDENCE and neg >= pos * DECISIVE:
        return REDUCE if (full_exits or neg >= pos * 2.5) else CAUTION

    # Buying side clearly ahead.
    if pos >= MIN_EVIDENCE and pos >= neg * DECISIVE:
        # ADD needs the exit side to have actually been CHECKED. Without that
        # the strongest verdict in the vocabulary would rest on an absence
        # nobody verified, which is the §8 rule applied to its loudest output.
        if exits_known and neg == 0 and pos >= MIN_EVIDENCE * 3:
            return ADD
        return ACCUMULATE

    return WATCH


def _confidence(pos: float, neg: float, missing: list,
                exits_known: bool, verdict: str) -> str:
    """How much to believe the verdict -- never what the verdict is.

    Missing inputs land here and nowhere else. That separation is the whole of
    §8: a gap in the data changes how loudly a thing is said, not which thing.
    """
    if verdict == NO_SIGNAL:
        return LOW
    strength = max(pos, neg)
    level = HIGH if strength >= MIN_EVIDENCE * 4 else (
        MEDIUM if strength >= MIN_EVIDENCE * 2 else LOW)
    # One step down per missing input, floored at LOW.
    #
    # `missing` already holds "reductions" when the sell side is unreadable, so
    # an extra step for `exits_known` would charge the same gap twice -- which
    # it did: a token with eleven freshies, three whales and $80k of adds came
    # out LOW on the strength of one absent input counted two ways, and a
    # report whose every verdict reads LOW is a report nobody calibrates against.
    for _ in range(len(missing)):
        level = {HIGH: MEDIUM, MEDIUM: LOW, LOW: LOW}[level]
    return level


def rank(verdict: dict) -> tuple:
    """Sort key for the conviction leaderboard: strongest positive first.

    A tuple over the decision's ORDER index and then the net score, so two
    tokens with the same verdict are separated by how much evidence produced it
    rather than by dictionary order.
    """
    try:
        idx = ORDER.index(verdict.get("decision"))
    except ValueError:
        idx = len(ORDER)
    return (idx, -float(verdict.get("net") or 0))
