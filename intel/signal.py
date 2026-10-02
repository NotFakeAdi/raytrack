"""Three scores that must not be collapsed into one, and the one the card leads with.

    WALLET QUALITY      how good is this wallet, historically?
    BUY SIGNIFICANCE    how meaningful is THIS buy? (intel/significance.py)
    SIGNAL SCORE        how strong is the whole event?

They are separate because they fail separately. A wonderful wallet making a
trivial buy, and an unknown wallet making an enormous one, are both interesting
and interesting for opposite reasons -- one number cannot say which happened,
and a reader given only the total cannot tell a 60 that means "good wallet,
small buy" from a 60 that means "unknown wallet, big buy".

**The signal score never suppresses an alert.** If the judge said Dormant, the
card says Dormant, whatever comes out of here. A low score is printed as LOW
SIGNAL beside an alert that still went out, because the whole point of scoring
is to find out later whether the score was right -- and a score that silently
deletes its own evidence can never be evaluated.

**It is not a probability.** 82/100 does not mean an 82% chance of anything. It
is an ordering over events built from weights somebody chose, stored beside the
outcome so the two can be compared once there is enough history to compare
them. `data/repo.py` keeps the outcomes; nothing here claims to predict one.

Nothing in this module fetches. It reads the profile the store already has and
returns None where the evidence is thin -- never a low score, which reads as a
finding about the wallet rather than as an absence of information.
"""
from __future__ import annotations

from . import significance

try:
    from data import engine
    from data import store as datastore
except Exception:                                   # pragma: no cover
    engine = datastore = None

# What the judge already decided, as a starting height. These preserve the
# existing semantics rather than re-deriving them: a dormant whale is the thing
# this bot exists to find and outranks either signal alone, which is the same
# ordering ai/tiers.py uses and is deliberately kept consistent with it.
SIGNAL_BASE = {
    frozenset({"dormant_10d", "whale"}): 90.0,
    frozenset({"dormant_7d", "whale"}): 82.0,
    frozenset({"dormant_10d", "fresh"}): 80.0,
    frozenset({"dormant_7d", "fresh"}): 76.0,
    frozenset({"fresh", "whale"}): 80.0,
    frozenset({"whale"}): 68.0,
    frozenset({"dormant_10d"}): 66.0,
    frozenset({"dormant_7d"}): 60.0,
    frozenset({"fresh"}): 55.0,
}
SIGNAL_FALLBACK = 50.0

# Weights over the three axes. Wallet quality drops out and the rest
# renormalise when nothing could be judged -- an unknown wallet must not score
# like a bad one.
W_TYPE, W_BUY, W_WALLET = 0.30, 0.42, 0.28

# Which set of weights and bands produced a score, stamped on every one.
#
# `alert_intel.feature_version` has existed since the intelligence engine
# landed and nothing ever set it, so every scored alert in the store claims
# version 1 (.200). That column is what makes calibration possible at all: it
# is the only way to ask "did scores get better after the weights changed",
# and without it every outcome ever measured sits in one undifferentiated
# pool and a weight change can never be evaluated -- which is the difference
# between a system that learns and one that merely records.
#
# BUMP THIS whenever W_TYPE/W_BUY/W_WALLET, SIGNAL_BASE or the band cuts
# change. A version that does not move when the model moves is worse than no
# version, because it claims two different models are one.
FEATURE_VERSION = 2

# Said on every score, and separately from it. 82/100 is an ordering over
# events, not an 82% chance of anything -- calibrating it into a probability
# needs outcomes this bot has not collected yet, and claiming one before then
# would be the most expensive kind of wrong number.
NOT_A_PROBABILITY = ("Signal Score orders events; it is not a probability of "
                     "profit. Outcomes are stored separately and compared "
                     "later.")

# How many closed, priced positions before a win rate is a fact rather than an
# anecdote. Mirrors intel/scores.py's own sample rule and is stated on the card.
MIN_GRADED = 8

# How a failed dormancy check is explained on the card, per classification.
DORMANCY_SAYS = {
    "re_entry": "a long pause, but within what this wallet does",
    "infrequent": "this pause is normal for this wallet",
    "active_rotator": "it kept trading through the supposed quiet period",
    "unknown": "its history could not be verified",
}


def _ready() -> bool:
    return bool(engine and datastore and datastore.ready())


# ------------------------------------------------------------ wallet quality --

def wallet_quality(chain: str, wallet: str, *, profile_doc: dict | None = None,
                   max_age: int = 6 * 3600) -> dict:
    """What we know about this wallet, from the store alone.

    Reads a CACHED profile and does not build one. §15: the alert path must not
    go and read a blockchain. A wallet with no profile yet returns
    `available: False` with the reason, and the card says so -- which is a true
    sentence, where a zero would not be.
    """
    out = {"available": False, "chain": chain, "wallet": wallet,
           "scores": {}, "quality": None, "reason": None}
    if profile_doc is None:
        if not _ready():
            out["reason"] = "no durable store"
            return out
        try:
            from . import profile as profile_mod
            profile_doc = profile_mod.load(chain, wallet, max_age=max_age)
        except Exception as e:                      # pragma: no cover
            out["reason"] = f"{type(e).__name__}: {str(e)[:80]}"
            return out
    if not profile_doc:
        out["reason"] = "no profile computed for this wallet yet"
        return out

    scores = profile_doc.get("scores") or {}
    trading = profile_doc.get("trading") or {}
    pnl = profile_doc.get("pnl") or {}
    quality = profile_doc.get("data_quality") or {}
    activity = profile_doc.get("activity") or {}

    # Kept as-is, Nones included. The card decides how to print "not judged";
    # dropping them here would lose the difference between a score of zero and
    # a wallet nobody could score.
    named = {}
    for kind in ("smart_money", "trader", "bot", "whale", "kol_like", "sniper",
                 "machine", "arbitrage", "investor", "market_maker"):
        s = scores.get(kind) or {}
        named[kind] = {"score": s.get("score"),
                       "confidence": s.get("confidence"),
                       "evidence": s.get("evidence") or s.get("samples")}

    graded = trading.get("graded_positions")
    win = trading.get("win_rate")
    return {
        "available": True,
        "chain": chain, "wallet": wallet,
        "scores": named,
        "trading": {
            "trade_count": trading.get("trade_count"),
            "graded_positions": graded,
            # A win rate over fewer than MIN_GRADED closed positions is not
            # reported as a rate at all. It is the number most likely to be
            # read as a fact and the one most easily produced by luck.
            "win_rate": win if (graded or 0) >= MIN_GRADED else None,
            "win_rate_withheld": (win is not None and (graded or 0) < MIN_GRADED),
            # Carried rather than imported by the card: audit/render.py must
            # not import intel/, and the threshold has to be printed beside
            # the withheld rate or "withheld" is a sentence without a number.
            "min_graded": MIN_GRADED,
            "median_hold_seconds": trading.get("median_hold_seconds"),
            "early_entry_rate": (profile_doc.get("entry") or {}).get("early_rate"),
            "early_entry_samples": (profile_doc.get("entry") or {}).get("samples"),
        },
        # priced_positions against positions is what says how much of the
        # wallet these totals describe. Without it a figure from three of forty
        # positions reads as the whole wallet's performance.
        "pnl": {"realised_usd": pnl.get("realised_usd"),
                "unrealised_usd": pnl.get("unrealised_usd"),
                "roi_pct": pnl.get("roi_pct"),
                "priced_positions": pnl.get("priced_positions"),
                "positions": pnl.get("positions")},
        "age": {"first_tx_ts": (profile_doc.get("identity") or {}).get("first_tx_ts"),
                "last_seen": activity.get("last_seen"),
                "source": activity.get("source")},
        "data_quality": quality,
        # Through the public entry point, so the card and the dashboard are
        # provably calling the same thing rather than two callers of one
        # helper that could drift apart at either call site.
        "quality": quality_from_scores(
            named, {"win_rate": trading.get("win_rate"),
                    "graded_positions": graded}),
        "reason": None,
    }


def quality_from_scores(scores: dict | None,
                        trading: dict | None = None) -> dict:
    """THE definition of "wallet quality", for any caller that has the parts.

    It existed twice. The Telegram card printed "Wallet quality N/100" from
    the composite below -- smart money and trader together, lifted by a
    measured win rate, pulled down by automation. The dashboard printed a
    column with the same heading straight out of
    `wallet_scores WHERE kind='smart_money'`, which is ONE of the four
    numbers that go into it. Two places deciding one fact, so the same
    wallet could read 61 on a card and 74 on the page beside it.

    `scores` is {kind: {"score": ...}} as the profile document and
    `wallet_scores` both shape it; `trading` carries `win_rate` and
    `graded_positions` where they are known. Everything is optional, and a
    wallet with neither smart money nor trader comes back None WITH A
    REASON -- an unjudgeable wallet is not a bad one, and a zero there would
    be a claim nothing supports.
    """
    named = {k: (v or {}) for k, v in (scores or {}).items()}
    t = trading or {}
    return _composite(named, t, t.get("graded_positions"))


def _composite(named: dict, trading: dict, graded: int | None) -> dict:
    """One 0-100 for "how good is this wallet", or None when unjudgeable.

    Built from smart money and trader, lifted by a real win rate, and pulled
    down by automation -- a machine wallet is not a bad wallet, it is a wallet
    whose buy tells a reader much less, and that belongs in this number rather
    than in a separate warning nobody reads.
    """
    sm = (named.get("smart_money") or {}).get("score")
    tr = (named.get("trader") or {}).get("score")
    bot = (named.get("bot") or {}).get("score")
    mach = (named.get("machine") or {}).get("score")

    have = [v for v in (sm, tr) if v is not None]
    if not have:
        return {"score": None, "confidence": "none",
                "reason": "not enough graded history to judge this wallet"}

    # Smart money leads when both exist: it is the score built from outcomes,
    # where `trader` is built from behaviour.
    value = sm if sm is not None else tr
    if sm is not None and tr is not None:
        value = 0.65 * sm + 0.35 * tr

    win = trading.get("win_rate")
    if win is not None and (graded or 0) >= MIN_GRADED:
        # A measured win rate is worth a nudge, not a rewrite.
        value += (win - 50) * 0.12

    penalty = 0.0
    for auto in (bot, mach):
        if auto is not None and auto >= 70:
            penalty = max(penalty, (auto - 70) / 30 * 22.0)
    value -= penalty

    value = max(0.0, min(100.0, value))
    conf = "high" if (graded or 0) >= 20 else ("medium" if (graded or 0) >= MIN_GRADED
                                               else "low")
    return {"score": round(value, 1), "confidence": conf,
            "graded_positions": graded,
            "automation_penalty": round(penalty, 1) or None,
            "reason": None}


# --------------------------------------------------------------- the signal --

def signal_score(*, labels: list, buy: dict | None,
                 quality: dict | None = None,
                 dormancy: dict | None = None) -> dict:
    """The number the card leads with, and the reasons behind it.

    `buy` is what significance.score returned; `quality` is wallet_quality.
    Either may be absent, and the weights renormalise over what is there.
    """
    have = frozenset(l for l in (labels or []) if l in {
        "dormant_7d", "dormant_10d", "fresh", "whale"})
    base = SIGNAL_BASE.get(have)
    if base is None:
        # A combination not in the table -- three signals at once, or a label
        # set from a flag. Take the best single and add for each extra, rather
        # than falling through to the fallback and losing the judge's work.
        singles = [SIGNAL_BASE.get(frozenset({l}), SIGNAL_FALLBACK) for l in have]
        base = (max(singles) + 4.0 * (len(singles) - 1)) if singles else SIGNAL_FALLBACK
        base = min(base, 94.0)

    reasons: list[dict] = [{"sign": "+" if base >= 65 else "·",
                            "text": _describe(have) + " by the existing judge",
                            "weight": round(base, 1)}]

    # A dormant label the evidence does not support must not carry the score
    # it would if it did.
    #
    # The base heights above assume "dormant" means the wallet stopped. When
    # the historical comparison says the gap is ordinary for this wallet, the
    # dormancy half of the base is worth what the evidence says it is worth --
    # otherwise the label alone manufactures a 90, which is precisely the
    # false positive intel/dormancy.py exists to end. The alert still fires;
    # only the claim about its strength is corrected.
    if dormancy and (dormancy.get("confidence") is not None) and (
            have & {"dormant_7d", "dormant_10d"}):
        conf = float(dormancy["confidence"])
        floor = SIGNAL_BASE.get(have - {"dormant_7d", "dormant_10d"}) or SIGNAL_FALLBACK
        if conf < 70 and base > floor:
            # Slide from the full dormant height down toward what the other
            # labels alone would have earned.
            base = floor + (base - floor) * (conf / 70.0)
            reasons.append({
                "sign": "−",
                "text": f"dormancy confidence {conf:.0f}/100 — "
                        f"{DORMANCY_SAYS.get(dormancy.get('classification'), 'the gap is not verified')}",
                "weight": round(conf, 1)})
        else:
            reasons.append({
                "sign": "+",
                "text": f"dormancy verified at {conf:.0f}/100 against this "
                        f"wallet's own history",
                "weight": round(conf, 1)})

    parts = {"type": base}
    if buy and buy.get("score") is not None:
        parts["buy"] = float(buy["score"])
        reasons += list(buy.get("reasons") or [])
    if quality and (quality.get("quality") or {}).get("score") is not None:
        q = quality["quality"]
        parts["wallet"] = float(q["score"])
        graded = q.get("graded_positions")
        reasons.append({
            "sign": "+" if q["score"] >= 60 else ("−" if q["score"] < 40 else "·"),
            "text": f"wallet history scores {q['score']:.0f}/100"
                    + (f" over {graded} closed positions" if graded else ""),
            "weight": round(q["score"], 1)})
        if q.get("automation_penalty"):
            reasons.append({"sign": "−",
                            "text": "automated behaviour makes this less "
                                    "informative about a person's conviction",
                            "weight": round(q["automation_penalty"], 1)})
    else:
        reasons.append({"sign": "·",
                        "text": "no graded history for this wallet, so its "
                                "quality is not part of this score",
                        "weight": 0.0})

    weights = {"type": W_TYPE, "buy": W_BUY, "wallet": W_WALLET}

    # The signal type ALONE is not a signal score.
    #
    # Renormalising over one axis returns the base straight back, so an
    # unpriced buy from an unprofiled wallet came out at 90 -- "exceptional" --
    # when the only thing known about it was the label the judge had already
    # printed at the top of the card. Measured 2026-09-08. A number that just
    # restates the badge, dressed as a measurement, is worse than no number:
    # the card falls back to the badge, which was honest all along.
    if set(parts) == {"type"}:
        return {
            "score": None, "band": None, "confidence": "none",
            "parts": {k: round(v, 1) for k, v in parts.items()},
            "axes_used": ["type"],
            "axes_missing": sorted(set(weights) - set(parts)),
            "reason_missing": "neither the buy nor the wallet could be "
                              "measured, so there is nothing to score beyond "
                              "the signal the judge already reported",
            "reasons": reasons[:8],
            "not_a_probability": NOT_A_PROBABILITY,
            "feature_version": FEATURE_VERSION,
        }

    total_w = sum(weights[k] for k in parts)
    value = sum(parts[k] * weights[k] for k in parts) / total_w

    # Confidence is about how much of the model actually ran.
    axes = len(parts)
    buy_conf = (buy or {}).get("confidence")
    if axes == 3 and buy_conf == "high":
        confidence = "high"
    elif axes >= 2 and buy_conf in ("high", "medium"):
        confidence = "medium"
    else:
        confidence = "low"

    return {
        "score": round(value, 1),
        "band": significance.band(value),
        "confidence": confidence,
        "parts": {k: round(v, 1) for k, v in parts.items()},
        "axes_used": sorted(parts),
        "axes_missing": sorted(set(weights) - set(parts)),
        "reasons": reasons[:8],
        "not_a_probability": NOT_A_PROBABILITY,
        "feature_version": FEATURE_VERSION,
    }


def _describe(have: frozenset) -> str:
    bits = []
    if "dormant_10d" in have:
        bits.append("long-dormant")
    elif "dormant_7d" in have:
        bits.append("dormant")
    if "fresh" in have:
        bits.append("fresh")
    if "whale" in have:
        bits.append("whale")
    return (" + ".join(bits) or "flagged") + " buyer"


# ------------------------------------------------------------- many wallets --

def aggregate(events: list[dict]) -> dict:
    """One event score over several wallets that bought the same token.

    §11: every contributing wallet is scored, not just the largest, and a
    wallet nobody could score is COUNTED rather than dropped. "Smart money 84,
    over 2 of 3 wallets" and "smart money 84" are different claims, and only
    the first one is true.

    §12: a cluster of wallets that funded each other is not three independent
    opinions. `related` carries how many of the pairs the store already links,
    so a card can say so instead of presenting a cluster as consensus.
    """
    scored = [e for e in events
              if (e.get("signal") or {}).get("score") is not None]
    if not scored:
        return {"score": None, "wallets": len(events), "scored": 0,
                "reason": "no wallet in this event could be scored"}

    values = sorted((e["signal"]["score"] for e in scored), reverse=True)
    strongest = values[0]
    mean = sum(values) / len(values)
    # The strongest wallet leads, because one excellent buyer among three is
    # the news; the mean stops one good wallet carrying a crowd of nothing.
    value = 0.6 * strongest + 0.4 * mean

    qualities = [(e.get("quality") or {}).get("quality", {}).get("score")
                 for e in events]
    qualities = [q for q in qualities if q is not None]

    return {
        "score": round(value, 1),
        "band": significance.band(value),
        "wallets": len(events),
        "scored": len(scored),
        # Said explicitly. len(events) - len(scored) wallets contributed to the
        # alert and to nothing in this number.
        "unscored": len(events) - len(scored),
        "strongest": round(strongest, 1),
        "mean": round(mean, 1),
        "total_buy_usd": round(sum(e.get("buy_usd") or 0 for e in events), 2) or None,
        "wallet_quality_mean": round(sum(qualities) / len(qualities), 1)
                               if qualities else None,
        "wallet_quality_scored": f"{len(qualities)}/{len(events)}",
        "evidence": f"{len(scored)}/{len(events)} wallets scored",
    }


def relatedness(chain: str, wallets: list[str]) -> dict:
    """How many of these wallets the store already links to each other.

    Never a claim of common ownership -- intel/relations.py refuses that and so
    does this. It answers "are these independent opinions or one", which is the
    difference between three smart wallets agreeing and one person with three
    keys.
    """
    uniq = sorted({w for w in wallets if w})
    if len(uniq) < 2 or not _ready():
        return {"pairs": 0, "linked": 0, "note": None}
    marks = ",".join("?" for _ in uniq)
    try:
        rows = engine.query(
            f"SELECT wallet_a, wallet_b, kind, confidence FROM "
            f"wallet_relationships WHERE chain=? AND wallet_a IN ({marks}) "
            f"AND wallet_b IN ({marks})", (chain, *uniq, *uniq))
    except Exception:                               # pragma: no cover
        return {"pairs": 0, "linked": 0, "note": None}
    pairs = len(uniq) * (len(uniq) - 1) // 2
    linked = len({(r["wallet_a"], r["wallet_b"]) for r in rows})
    return {
        "pairs": pairs, "linked": linked,
        "kinds": sorted({r["kind"] for r in rows}),
        "confidence": sorted({r["confidence"] for r in rows}),
        "note": (f"{linked} of {pairs} wallet pairs here are already linked — "
                 "treat these as fewer independent opinions than wallets")
                if linked else None,
    }
