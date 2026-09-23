"""From evidence to a verdict, and nothing else.

Pure: a dict in, a dict out. No store read, no provider call, no clock beyond
the one the caller passes. That is not tidiness -- it is what lets the same
stored evidence be replayed through a later version of this file and the two
answers compared. A decision that can only be reproduced by re-running the
internet cannot be audited, and an engine whose reasoning cannot be audited is
an engine nobody should let send a message.

Five axes, carried separately all the way to the return value:

    INTEREST        is this worth somebody's attention
    RISK            is there a reason to refuse
    EVIDENCE        how many INDEPENDENT kinds agree
    ACTIONABILITY   is there anything to act on if we were right
    CONFIDENCE      how much of the model actually ran

They are never blended into one number. `intel/signal.py` returns None rather
than renormalise onto a single axis -- measured 2026-09-08, an unpriced buy
from an unprofiled wallet scored 90, "exceptional", off the badge already
printed at the top of its own card -- and the same refusal lives here: with
one kind of evidence the answer is INSUFFICIENT_EVIDENCE, never a confident
verdict.

The rule this module exists to keep: A MISSING AXIS IS NOT A BAD ONE. An
unknown wallet is not a bad wallet, a deployer that could not be read is not a
deployer with no history, and a market that failed to load is not a dull
market. Every guard below scores unknown as unknown and names it in `missing`,
which is also how the caller learns what is worth going back for.

This module owns no facts. Deployer quality, wallet worth, funding fan-out,
cluster level and market numbers are decided by their owners
(`services/deploy_intel.py`, `audit/worth.py`, `intel/funding.py`,
`intel/relations.py`, `services/market_state.py`) and arrive here already
computed. Re-deriving any of them would be the second implementation this
codebase keeps paying for. Addresses arrive normalised for the same reason:
`data.models.norm_address` is the one place that knows Solana is
case-sensitive and EVM is not, and a pure module that writes nothing has no
business holding a second opinion about it.
"""
from __future__ import annotations

import time

from .contract import (
    ALERT, BLOCKED, CURRENT, DATA_STATES, DECISIONS, D_INSUFFICIENT, IGNORE,
    INSUFFICIENT_DATA, INVESTIGATE, MONITOR, NOT_MEASURED, S_OBSERVED, STALE,
    UNAVAILABLE, UNKNOWN, WATCH,
)

# The states that mean a source ANSWERED. Everything else -- UNAVAILABLE,
# NOT_MEASURED, INSUFFICIENT_DATA, UNKNOWN -- means we did not learn anything,
# and must never be counted as having learnt that there was nothing to learn.
ANSWERED = (CURRENT, STALE, S_OBSERVED)

# --------------------------------------------------------------- the ladder --
ALERT_INTEREST = 70.0
WATCH_INTEREST = 50.0
INVESTIGATE_INTEREST = 35.0
MONITOR_INTEREST = 20.0

# A contribution below this floor is a read that found nothing notable, not a
# piece of supporting evidence. Without it, three dull reads would corroborate
# each other into a finding purely by being three.
SUPPORT_FLOOR = 40.0

ALERT_MIN_KINDS = 2
ALERT_MIN_ACTIONABILITY = 50.0
ALERT_MIN_CONFIDENCE = 50.0

# Risk at or above this is a refusal, and a refusal is BLOCKED rather than
# IGNORE: "we will not act on this" and "this was not interesting" are
# different answers and the engine needs to tell them apart later.
BLOCK_RISK = 70.0

# ------------------------------------------------------------- the readings --
DEPLOYER_QUALITY = {
    "bad": 10.0, "poor": 20.0, "weak": 30.0, "mixed": 45.0, "unknown": None,
    "ok": 55.0, "fair": 55.0, "good": 75.0, "strong": 88.0,
}
DEPLOYER_REPEAT = 45.0      # deployed before, no verdict on how it went
DEPLOYER_FIRST = 25.0       # looked, and there is no track record either way
DEPLOYER_RICH_USD = 100_000.0

CATEGORY_INTEREST = {"whale": 85.0, "dormant": 78.0, "rich": 65.0,
                     "freshie": 60.0}
BIG_BUY_USD = 25_000.0
EARLY_FRACTION = 0.25       # entered at a quarter of today's cap or less

# `intel/relations.py` stops at these three words on purpose. `confirmed` does
# not exist there and must not be invented here.
#
# `possible` sits deliberately BELOW SUPPORT_FLOOR: it is the weakest claim
# the vocabulary can make, and it should colour a reading without corroborating
# one. Scoring it at the floor exactly once made an ALERT hinge on a
# floating-point tie, which is not a threshold anybody could reason about.
CLUSTER_LEVELS = {"possible": 35.0, "likely": 65.0, "strong": 85.0}

FUNDER_TIGHT = 4            # a funder of four wallets is a real coincidence
FUNDER_LOOSE = 12           # past this, sharing one says progressively less
# Nobody has funded five hundred wallets by hand. `intel/connections.py`
# carries the same second guard because the listed exchanges are only the ones
# somebody has already identified.
SERVICE_FAN_OUT = 500

MIN_HISTORY_SAMPLE = 8      # a rate over three attempts is not a rate

MIN_LIQUIDITY_USD = 2_000.0
THIN_LIQ_RATIO = 0.01       # liquidity under 1% of the cap it claims
GOOD_LIQUIDITY_USD = 50_000.0
OK_LIQUIDITY_USD = 10_000.0

STALE_AFTER_S = 900

# ------------------------------------------------------------- when to look --
WATCH_MIN_SECONDS = 120
WATCH_MAX_SECONDS = 6 * 3600
INVESTIGATE_SECONDS = 300
MONITOR_SECONDS = 6 * 3600
RETRY_SECONDS = 900         # we could not look; come back and look

# Travels on every verdict for the same reason `intel/relations.py` repeats its
# own note at every layer: it is the sentence most likely to be dropped on the
# way to a card.
NOT_PROOF = ("a reading of the evidence available at the time, not proof of "
             "intent, ownership or outcome")

# The ladder, for `escalation`. BLOCKED is deliberately absent: it is a
# refusal, not a rung.
_RANK = {IGNORE: 0, D_INSUFFICIENT: 1, MONITOR: 2, INVESTIGATE: 3, WATCH: 4,
         ALERT: 5}

# The kinds that make up CONFIDENCE. Fixed, because dividing by "whatever the
# caller happened to pass" makes a single lucky read look like a complete
# picture: one key in, one key read, confidence 100.
CONFIDENCE_KINDS = ("deployer", "buyers", "funding", "cluster", "market")


# ------------------------------------------------------------------ helpers --

def _num(v):
    """A float, or None. Never a guess.

    `bool` is excluded on purpose: True would arrive as 1.0 and a flag read as
    a measurement is how a yes/no becomes a dollar amount.
    """
    if v is None or isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _word(v) -> str:
    return str(v or "").strip().lower()


def _usd(v) -> str:
    n = _num(v)
    if n is None:
        return "an unknown amount"
    if n >= 1_000_000:
        return f"${n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"${n / 1_000:.0f}k"
    return f"${n:.0f}"


def _state_of(block: dict, now: int, has_numbers: bool) -> str:
    """What the source itself said about how well it was read."""
    raw = block.get("data_state") or block.get("state")
    state = raw if raw in DATA_STATES else (
        CURRENT if has_numbers else NOT_MEASURED)
    # A liquidity figure read twenty minutes ago is not a live one. Calling it
    # CURRENT is the small lie that puts a dead pool on a card as an open one.
    if state == CURRENT:
        as_of = _num(block.get("as_of"))
        if as_of is not None and now - as_of > STALE_AFTER_S:
            state = STALE
    return state


def _reading(kind: str, state: str, value, why: str, *, missing=(),
             note: str | None = None) -> dict:
    return {"kind": kind, "state": state, "value": value, "why": why,
            "missing": list(missing), "note": note}


def _absent(kind: str, why: str) -> dict:
    return _reading(kind, NOT_MEASURED, None, why, missing=[kind])


def _axis(value, state: str, why: str, **extra) -> dict:
    out = {"value": (round(value, 1) if value is not None else None),
           "state": state, "why": why}
    out.update(extra)
    return out


# ------------------------------------------------------------ the deployer --

def _deployer(ev: dict, now: int) -> dict:
    d = ev.get("deployer")
    if not isinstance(d, dict) or not d:
        return _absent("deployer", "no deployer was supplied")

    prior = _num(d.get("prior_deploys"))
    worth = _num(d.get("worth_usd"))
    raw_q = d.get("quality")
    state = _state_of(d, now, prior is not None or worth is not None
                      or raw_q is not None)

    # A deployer that could not be read is not a deployer with no history.
    # This is the failure the repo has written down more times than any other,
    # and it is worst here: an engine that reads a provider failure as an
    # absence quietly concludes that every deployer is unremarkable.
    if state not in ANSWERED:
        return _reading("deployer", state, None,
                        "the deployer could not be read, which is not the "
                        "same as a deployer with nothing behind it",
                        missing=["deployer"])

    quality = None
    if isinstance(raw_q, str):
        if _word(raw_q) in DEPLOYER_QUALITY:
            quality = DEPLOYER_QUALITY[_word(raw_q)]
        else:
            # An unrecognised word is not a grade. Scoring it would launder a
            # typo into a verdict about somebody's deployments.
            quality = None
    else:
        q = _num(raw_q)
        quality = max(0.0, min(100.0, q)) if q is not None else None

    missing = []
    if quality is None:
        missing.append("deployer.quality")
    if prior is None:
        missing.append("deployer.prior_deploys")

    if quality is not None:
        value, why = quality, (
            f"the deployer's record grades {quality:.0f}/100")
    elif prior is not None and prior > 0:
        value, why = DEPLOYER_REPEAT, (
            f"the deployer has {int(prior)} prior deployment"
            f"{'s' if prior != 1 else ''}, with no verdict yet on how they went")
    elif prior is not None:
        value, why = DEPLOYER_FIRST, (
            "no prior deployments on record, so there is no track record "
            "either way")
    else:
        return _reading("deployer", INSUFFICIENT_DATA, None,
                        "a deployer was supplied but nothing about it was "
                        "known", missing=["deployer.quality",
                                          "deployer.prior_deploys"])

    if worth is not None and worth >= DEPLOYER_RICH_USD and value is not None:
        value = min(100.0, value + 8.0)
        why += f", and it holds {_usd(worth)}"
    elif worth is None:
        missing.append("deployer.worth_usd")

    return _reading("deployer", state, value, why, missing=missing)


# -------------------------------------------------------------- the buyers --

def _buyers(ev: dict, now: int) -> dict:
    rows = ev.get("buyers")
    if not isinstance(rows, list) or not rows:
        return _absent("buyers", "no buyers were supplied")

    market = ev.get("market") if isinstance(ev.get("market"), dict) else {}
    mcap = _num(market.get("mcap_usd"))

    # DISTINCT wallets, not rows. One wallet adding five times is one flagged
    # buyer repeating itself, and counting the rows is how a single busy
    # address becomes "five whales".
    wallets, cats, total, early = set(), {}, 0.0, False
    for row in rows:
        if not isinstance(row, dict):
            continue
        cat = _word(row.get("category"))
        if cat in CATEGORY_INTEREST:
            cats[cat] = cats.get(cat, 0) + 1
            w = row.get("wallet")
            wallets.add(w if w else id(row))
        usd = _num(row.get("usd"))
        if usd is not None and usd > 0:
            total += usd
        entry = _num(row.get("entry_mcap"))
        if entry is not None and entry > 0 and mcap is not None and mcap > 0:
            early = early or entry <= mcap * EARLY_FRACTION

    if not cats:
        # A category this module does not know is not a flagged wallet. The
        # honest answer is that the buyers told us nothing, not that they were
        # ordinary.
        return _reading("buyers", INSUFFICIENT_DATA, None,
                        "buyers were supplied but none carried a category "
                        "this module recognises",
                        missing=["buyers.category"])

    value = max(CATEGORY_INTEREST[c] for c in cats)
    named = ", ".join(sorted(cats))
    why = (f"{len(wallets)} flagged buyer{'s' if len(wallets) != 1 else ''} "
           f"({named})")

    # More than one KIND of flagged buyer is a better observation than the
    # same kind twice -- but it is still one kind of EVIDENCE. The ALERT gate
    # below counts `buyers` once however many categories appear in it.
    if len(cats) > 1:
        value = min(100.0, value + 5.0 * min(2, len(cats) - 1))
    if total >= BIG_BUY_USD:
        value = min(100.0, value + 5.0)
        why += f" putting in {_usd(total)}"
    if early:
        value = min(100.0, value + 5.0)
        why += ", at a fraction of today's cap"

    missing = [] if total > 0 else ["buyers.usd"]
    if mcap is None:
        missing.append("market.mcap_usd")
    return _reading("buyers", S_OBSERVED, value, why, missing=missing)


# ------------------------------------------------------------- the funding --

def _funding(ev: dict, now: int) -> dict:
    f = ev.get("funding")
    if not isinstance(f, dict) or not f:
        return _absent("funding", "no funding was supplied")

    src = f.get("shared_funder")
    fan = _num(f.get("fan_out"))
    hops = _num(f.get("hops"))
    state = _state_of(f, now, src is not None or fan is not None)
    if state not in ANSWERED:
        return _reading("funding", state, None,
                        "the funding graph could not be read, which is not "
                        "the same as wallets that share no funder",
                        missing=["funding"])

    # A KNOWN SERVICE FUNDER IS REFUSED, NOT SCORED LOW.
    #
    # Binance funds millions of wallets. A small positive score for sharing it
    # reads as a little evidence when the truth is none at all, and a little
    # evidence from five sources adds up to a finding. So the whole kind is
    # dropped: it answered, it counts toward confidence, and it supports
    # nothing. `audit/known_services.py` owns the list -- the caller passes the
    # flag through so this module stays pure -- and the fan-out check catches
    # the services nobody has listed yet.
    if f.get("is_service") or (fan is not None and fan > SERVICE_FAN_OUT):
        detail = (f"it has funded {int(fan)} wallets" if fan is not None
                  else "it is a known service")
        return _reading(
            "funding", state, None,
            f"the shared funder is refused rather than scored: {detail}, so "
            f"sharing it is not evidence of anything",
            note="shared funder refused as a service")

    if not src:
        return _reading("funding", state, None,
                        "no shared funder was found", missing=[])

    if fan is None:
        # Without the fan-out, "they share a funder" could mean two wallets or
        # four thousand. That is not a claim worth making.
        return _reading("funding", INSUFFICIENT_DATA, None,
                        "a shared funder was found but its fan-out is "
                        "unknown, so how unusual it is cannot be said",
                        missing=["funding.fan_out"])

    if fan <= FUNDER_TIGHT:
        value = 85.0
    elif fan <= FUNDER_LOOSE:
        value = 60.0
    else:
        # Wide but not a service: a read that found nothing remarkable.
        value = 25.0
    why = (f"a shared funder that has funded {int(fan)} wallet"
           f"{'s' if fan != 1 else ''}")
    if hops is not None and hops <= 2 and value >= SUPPORT_FLOOR:
        value = min(100.0, value + 5.0)
        why += f", {int(hops)} hop{'s' if hops != 1 else ''} away"
    return _reading("funding", state, value, why,
                    missing=[] if hops is not None else ["funding.hops"])


# ------------------------------------------------------------- the cluster --

def _cluster(ev: dict, now: int) -> dict:
    c = ev.get("cluster")
    if not isinstance(c, dict) or not c:
        return _absent("cluster", "no cluster was supplied")

    level = _word(c.get("level"))
    size = _num(c.get("size"))
    members = c.get("members")
    if size is None and isinstance(members, (list, tuple, set)):
        size = float(len(members))
    state = _state_of(c, now, bool(level) or size is not None)
    if state not in ANSWERED:
        return _reading("cluster", state, None,
                        "the cluster could not be read, which is not the "
                        "same as wallets that are unrelated",
                        missing=["cluster"])

    # The vocabulary stops at possible / likely / strong. A level outside it --
    # `confirmed`, `verified`, anything an upstream caller invented -- is
    # refused rather than clamped down to `strong`, because clamping would
    # launder the invented word into a claim this package is not allowed to
    # make. Nothing here ever asserts common ownership.
    if level not in CLUSTER_LEVELS:
        return _reading("cluster", INSUFFICIENT_DATA, None,
                        "the cluster level is not one this module recognises, "
                        "and an unrecognised level is not a stronger one",
                        missing=["cluster.level"])

    # The size is reported, never re-scored. `relations.py` already derived
    # this level from the fan-out and the tightness, so grading the size again
    # here would be a second place deciding one fact -- and the two would
    # drift the first time either curve is tuned.
    value = CLUSTER_LEVELS[level]
    why = f"a {level} cluster"
    if size is not None:
        why += f" of {int(size)} wallets"
    return _reading("cluster", state, value, why,
                    missing=[] if size is not None else ["cluster.size"],
                    note="behavioural association, not evidence of common "
                         "ownership")


# ------------------------------------------------------------- the history --

def _history(ev: dict, now: int) -> dict:
    h = ev.get("history")
    if not isinstance(h, dict) or not h:
        return _absent("history", "no historical comparison was supplied")

    matches = _num(h.get("matches"))
    sample = _num(h.get("sample"))
    state = _state_of(h, now, matches is not None)
    if state not in ANSWERED:
        return _reading("history", state, None,
                        "the historical comparison could not be run",
                        missing=["history"])
    if matches is None or sample is None:
        return _reading("history", INSUFFICIENT_DATA, None,
                        "a historical comparison was supplied without both "
                        "its numerator and its denominator",
                        missing=["history.matches", "history.sample"])

    # A rate over three past cases is not a rate. `intel/` checks MIN_SAMPLES
    # before any arithmetic for exactly this reason: a thin sample returns
    # "we cannot say", never a low number, which reads as a finding.
    if sample < MIN_HISTORY_SAMPLE:
        return _reading("history", INSUFFICIENT_DATA, None,
                        f"only {int(sample)} past cases to compare against, "
                        f"below the {MIN_HISTORY_SAMPLE} this needs",
                        missing=["history.sample"])
    if matches <= 0:
        return _reading("history", state, None,
                        f"nothing like this in {int(sample)} past cases")

    rate = max(0.0, min(1.0, matches / sample))
    return _reading("history", state, min(100.0, 30.0 + 60.0 * rate),
                    f"{int(matches)} of {int(sample)} past cases look like "
                    f"this, which is a resemblance and not a forecast")


# ------------------------------------------- the market: actionability, risk --

def _market(ev: dict, now: int) -> dict:
    """The market read, which answers two different questions.

    ACTIONABILITY -- if we were right, is there anything to act on -- and
    RISK, which is about liquidity that is not there. It is deliberately not
    an INTEREST contribution: a pool existing says nothing about whether
    anybody should look at it.
    """
    m = ev.get("market") if isinstance(ev.get("market"), dict) else {}
    liq = _num(m.get("liquidity_usd"))
    mcap = _num(m.get("mcap_usd"))
    vol = _num(m.get("volume_usd"))
    state = _state_of(m, now, liq is not None or mcap is not None)

    missing = [k for k, v in (("market.liquidity_usd", liq),
                              ("market.mcap_usd", mcap),
                              ("market.volume_usd", vol)) if v is None]

    if state not in ANSWERED or liq is None:
        # "We could not look" and "we looked and it was dull" are different
        # answers, and only one of them is allowed to end in IGNORE.
        why = ("the market could not be read" if state not in ANSWERED
               else "no liquidity figure came back")
        return {"state": state if state not in ANSWERED else INSUFFICIENT_DATA,
                "actionability": None, "risk": None, "why": why,
                "risk_why": "risk could not be assessed without a liquidity "
                            "figure, and an unknown risk is not a safe one",
                "missing": missing or ["market"]}

    if liq >= GOOD_LIQUIDITY_USD:
        act, act_why = 90.0, f"{_usd(liq)} of liquidity to act into"
    elif liq >= OK_LIQUIDITY_USD:
        act, act_why = 70.0, f"{_usd(liq)} of liquidity"
    elif liq >= MIN_LIQUIDITY_USD:
        act, act_why = 50.0, f"only {_usd(liq)} of liquidity"
    else:
        act, act_why = 15.0, f"{_usd(liq)} of liquidity, which nobody can exit"
    if vol is not None and vol > 0 and liq > 0 and vol >= liq:
        act = min(100.0, act + 5.0)

    risk, risk_why = 10.0, "liquidity is present and the pool is exitable"
    if liq < MIN_LIQUIDITY_USD:
        risk = 75.0
        risk_why = (f"{_usd(liq)} of liquidity is below the "
                    f"{_usd(MIN_LIQUIDITY_USD)} floor: a position cannot be "
                    f"got out of")
    if mcap is not None and mcap > 0 and liq / mcap < THIN_LIQ_RATIO:
        risk = max(risk, 80.0)
        risk_why = (f"{_usd(liq)} of liquidity behind a {_usd(mcap)} cap is "
                    f"under {THIN_LIQ_RATIO:.0%} of what it claims to be worth")

    return {"state": state, "actionability": act, "risk": risk,
            "why": act_why, "risk_why": risk_why, "missing": missing}


def _risk_axis(market: dict, ev: dict) -> dict:
    """The refusal gate.

    What counts as disqualifying -- an unsellable token, a live mint
    authority, liquidity that has already left -- is decided by the checkers
    that can actually read a contract, and arrives here as a flag. Rebuilding
    that judgement in a pure module would make a second risk engine, and two
    places deciding one fact drift.
    """
    flags = []
    blocking = False
    r = ev.get("risk")
    if isinstance(r, dict):
        raw = r.get("flags")
        if isinstance(raw, (list, tuple)):
            flags = [str(x) for x in raw if x]
        blocking = bool(r.get("blocking"))

    if blocking:
        return _axis(100.0, CURRENT,
                     "a risk gate refused this outright"
                     + (f" ({', '.join(flags[:3])})" if flags else ""),
                     flags=flags)

    base = market.get("risk")
    why = market.get("risk_why") or "nothing known about risk"
    if flags:
        # Named but not disqualifying: raised, and said out loud, but never
        # allowed to reach the block threshold on its own -- the caller owns
        # that call and did not make it.
        raised = max(base or 0.0, BLOCK_RISK - 10.0)
        return _axis(raised, CURRENT,
                     f"risk flags were raised ({', '.join(flags[:3])}) "
                     f"without any of them disqualifying this", flags=flags)
    if base is None:
        # An unknown risk must never block, and must never be read as a safe
        # one either.
        return _axis(None, NOT_MEASURED, why, flags=[])
    return _axis(base, market.get("state") or CURRENT, why, flags=[])


# ----------------------------------------------------------------- the call --

def assess(evidence: dict, *, now=None) -> dict:
    """Weigh the evidence and name the axis that carried the answer."""
    ev = evidence if isinstance(evidence, dict) else {}
    now = int(now) if now is not None else int(time.time())

    readings = [fn(ev, now) for fn in
                (_deployer, _buyers, _funding, _cluster, _history)]
    market = _market(ev, now)

    missing = set()
    for r in readings:
        missing.update(r["missing"])
    missing.update(market["missing"])

    answered = [r for r in readings if r["state"] in ANSWERED]
    market_ok = market["state"] in ANSWERED
    read = [r["kind"] for r in answered] + (["market"] if market_ok else [])
    stale = any(r["state"] == STALE for r in answered) or (
        market["state"] == STALE)

    contributions = [{"kind": r["kind"], "value": round(r["value"], 1),
                      "why": r["why"]}
                     for r in answered if r["value"] is not None]
    notes = [r["note"] for r in readings if r.get("note")]
    notes += [r["note"] for r in [market] if r.get("note")]

    # SUPPORTING means this kind actually said something, which is not the
    # same as having been read. Three sources answering "nothing here" is
    # three reads and no evidence.
    supporting = [c for c in contributions if c["value"] >= SUPPORT_FLOOR]
    support_kinds = sorted({c["kind"] for c in supporting})

    # --- INTEREST: the strongest thing seen, lifted by INDEPENDENT agreement.
    # The same shape `intel/relations.strength` uses, and for the same reason:
    # averaging would let one weak reading drag a real finding down to
    # middling, and summing would let five weak ones invent one.
    if not read:
        interest = _axis(None, NOT_MEASURED,
                         "nothing could be read, so there is nothing to find "
                         "interesting or dull")
    elif len(read) < 2:
        # One source does not get a number, only an observation.
        #
        # `signal.py` returns score=None rather than hand back a figure that
        # restates its single input, because a number dressed as a measurement
        # is worse than no number: a caller renders `interest` beside the
        # verdict, and a 90 printed next to INSUFFICIENT_EVIDENCE is read as
        # the 90 and not as the caveat. What the one source said is still in
        # `contributions`, so nothing is lost for replay.
        interest = _axis(None, INSUFFICIENT_DATA,
                         f"only {read[0]} answered, which is an observation "
                         f"rather than something to weigh")
    elif not contributions:
        interest = _axis(5.0, CURRENT,
                         "every source that answered found nothing remarkable")
    else:
        best = max(c["value"] for c in contributions)
        lifted = min(100.0, best + 10.0 * max(0, len(support_kinds) - 1))
        lead = max(contributions, key=lambda c: c["value"])
        interest = _axis(
            lifted, STALE if stale else CURRENT,
            lead["why"] + (f", corroborated by {len(support_kinds) - 1} other "
                           f"kind of evidence" if len(support_kinds) == 2
                           else f", corroborated by {len(support_kinds) - 1} "
                                f"other kinds of evidence"
                           if len(support_kinds) > 2 else ""),
            kinds=support_kinds)

    # --- EVIDENCE: how many independent KINDS, never how loudly one repeated.
    if not read:
        evidence_axis = _axis(None, NOT_MEASURED, "nothing was read")
    elif not support_kinds:
        evidence_axis = _axis(0.0, CURRENT,
                              f"{len(read)} source(s) answered and none of "
                              f"them supported anything", kinds=[])
    else:
        n = len(support_kinds)
        evidence_axis = _axis(
            {1: 35.0, 2: 70.0, 3: 85.0}.get(n, 95.0), CURRENT,
            f"{n} independent kind{'s' if n != 1 else ''} of evidence "
            f"({', '.join(support_kinds)})", kinds=support_kinds)

    # --- ACTIONABILITY
    actionability = _axis(market["actionability"],
                          market["state"] if market_ok else market["state"],
                          market["why"])

    # --- RISK
    risk = _risk_axis(market, ev)

    # --- CONFIDENCE: how much of the model ran. Never a claim about the
    # subject -- a wallet nobody could read is not a suspicious wallet.
    ran = len([k for k in CONFIDENCE_KINDS if k in read])
    conf_value = 100.0 * ran / float(len(CONFIDENCE_KINDS))
    if stale:
        conf_value = max(0.0, conf_value - 10.0)
    band = ("high" if conf_value >= 75 else "medium" if conf_value >= 50
            else "low" if conf_value >= 25 else "none")
    confidence = _axis(conf_value, CURRENT if read else NOT_MEASURED,
                       f"{ran} of {len(CONFIDENCE_KINDS)} sources answered",
                       band=band)

    decision, why = _decide(interest, risk, evidence_axis, actionability,
                            confidence, read, support_kinds, market_ok)

    if not read:
        data_state = UNKNOWN
    elif any(r["state"] == UNAVAILABLE for r in readings) or (
            market["state"] == UNAVAILABLE):
        data_state = UNAVAILABLE
    elif len(read) < 2:
        data_state = INSUFFICIENT_DATA
    elif stale:
        data_state = STALE
    else:
        data_state = CURRENT

    return {
        "decision": decision,
        "why": why,
        "axes": {"interest": interest, "risk": risk,
                 "evidence": evidence_axis, "actionability": actionability,
                 "confidence": confidence},
        "missing": sorted(missing),
        "next_check_seconds": _next_check(decision, interest["value"]),
        "data_state": data_state,
        "kinds_read": sorted(read),
        "kinds_supporting": support_kinds,
        "contributions": contributions,
        "notes": notes,
        "assessed_at": now,
        "not_proof": NOT_PROOF,
    }


def _decide(interest, risk, evidence_axis, actionability, confidence,
            read, support_kinds, market_ok) -> tuple:
    """The ladder, guard by guard, each one able to say which axis it was."""

    # GUARD 1 -- the risk gate. Distinct from IGNORE: this is a refusal to act
    # on something that may well be interesting, and the engine needs to be
    # able to tell the two apart when it reviews its own decisions later.
    if risk["value"] is not None and risk["value"] >= BLOCK_RISK:
        return BLOCKED, f"risk carried this: {risk['why']}."

    # GUARD 2 -- one kind is not a verdict.
    #
    # Note what is NOT counted here: `interest` and `evidence` are both built
    # out of the same readings, so treating them as two known axes would be
    # counting one fact twice -- which is the exact collapse this guard exists
    # to prevent. The count is of independent SOURCES. `missing` tells the
    # caller what to go and resolve, which is the useful half of this answer.
    if len(read) < 2:
        only = f" only {read[0]} answered" if read else " nothing answered"
        return D_INSUFFICIENT, (
            f"evidence carried this:{only}, and one source is not enough to "
            f"be confident about anything.")

    i = interest["value"]
    if i is None:
        return D_INSUFFICIENT, ("evidence carried this: nothing readable "
                                "produced a finding either way.")

    if i >= ALERT_INTEREST:
        decision = ALERT
    elif i >= WATCH_INTEREST:
        decision = WATCH
    elif i >= INVESTIGATE_INTEREST:
        decision = INVESTIGATE
    elif i >= MONITOR_INTEREST:
        decision = MONITOR
    else:
        decision = IGNORE
    why = f"interest carried this: {interest['why']}."

    # GUARD 3 -- ALERT needs two independent KINDS, never one repeated.
    #
    # Five wallets sniping the same launch co-enter constantly without being
    # related; that is a pattern in the token, not in the wallets. One kind,
    # however loudly it repeats, caps here.
    if decision == ALERT and len(support_kinds) < ALERT_MIN_KINDS:
        return WATCH, (
            f"evidence carried this: {support_kinds[0] if support_kinds else 'one source'} "
            f"is the only kind of evidence, and one kind repeated is still "
            f"one observation, so this is watched rather than announced.")

    # GUARD 4 -- an alert nobody can act on is noise with a notification.
    if decision == ALERT and (
            actionability["value"] is None
            or actionability["value"] < ALERT_MIN_ACTIONABILITY):
        return WATCH, (f"actionability carried this: {actionability['why']}, "
                       f"so it is watched rather than announced.")

    # GUARD 5 -- confidence is about how much of the model ran, and half a
    # model is not a reason to send a message.
    if decision == ALERT and confidence["value"] is not None and (
            confidence["value"] < ALERT_MIN_CONFIDENCE):
        return WATCH, (f"confidence carried this: {confidence['why']}, which "
                       f"is too little of the picture to announce.")

    # GUARD 6 -- INVESTIGATE means there is something left to find out.
    if decision == INVESTIGATE and not _resolvable(read):
        return MONITOR, (f"interest carried this: {interest['why']}, and "
                         f"every source has already answered, so there is "
                         f"nothing left to investigate.")

    # GUARD 7 -- we could not look. "We could not look" and "we looked and it
    # was dull" are different answers, and a failed market read must never
    # come out as the second one.
    if not market_ok and decision in (IGNORE, MONITOR):
        return D_INSUFFICIENT, (
            "actionability carried this: the market could not be read, so "
            "this is unresolved rather than uninteresting.")

    return decision, why


def _resolvable(read) -> bool:
    """Is any source still unanswered and therefore worth spending on?"""
    return any(k not in read for k in CONFIDENCE_KINDS)


def _next_check(decision: str, interest) -> int | None:
    """When to come back, or None when there is nothing to come back for."""
    if decision == WATCH:
        # The more interesting it is, the sooner. Clamped at both ends so a
        # runaway number cannot schedule a poll every second or in a week.
        i = max(0.0, min(100.0, interest if interest is not None else 50.0))
        span = WATCH_MAX_SECONDS - WATCH_MIN_SECONDS
        return int(WATCH_MAX_SECONDS - span * (i / 100.0))
    if decision == INVESTIGATE:
        return INVESTIGATE_SECONDS
    if decision == MONITOR:
        return MONITOR_SECONDS
    if decision == D_INSUFFICIENT:
        return RETRY_SECONDS
    # IGNORE is finished, ALERT has been acted on, BLOCKED was refused.
    return None


# ------------------------------------------------------------- escalation ---

def escalation(prev_decision, new_decision) -> bool:
    """Did the verdict STRENGTHEN, as opposed to being re-confirmed?

    The engine re-assesses the same investigation repeatedly, and most passes
    reach the same conclusion as the last one. Acting on every pass is how a
    watcher becomes a notification every ninety seconds about a thing that has
    not changed, so only a strengthening counts as news.
    """
    # Nothing to compare against. A first verdict is news only when it asks
    # for something to be done.
    if prev_decision is None:
        return new_decision in (INVESTIGATE, WATCH, ALERT, BLOCKED)

    # An unrecognised decision cannot be ranked, and "we cannot say" must
    # never come out as "yes" -- that is how an unknown becomes an alert.
    if prev_decision not in DECISIONS or new_decision not in DECISIONS:
        return False
    if prev_decision == new_decision:
        return False

    # BLOCKED is off the ladder. A gate that has newly fired is a change worth
    # acting on; a gate lifting is a relaxation, which is a different event
    # and is not this function's answer to give.
    if new_decision == BLOCKED:
        return True
    if prev_decision == BLOCKED:
        return False

    return _RANK[new_decision] > _RANK[prev_decision]
