"""How valuable a wallet has been to RayTrack's own discovery, and why.

Deliberately NOT the same number as wallet quality, and the distinction is the
whole reason this module exists rather than another axis in `scores.py`:

    Wallet Quality   how good a trader this wallet appears to be
    Discovery Value  how much this wallet has been worth to US

A wallet can be an excellent trader we have seen once — high quality, no
discovery value, because one sighting says nothing about whether following it
would have paid. And a wallet can be a mediocre trader that has turned up on
eleven of our alerts and been right on eight — worth watching, whatever a
generic trader score says about it.

Everything here is computed from rows the bot already wrote. No provider call,
no model, no probability. Every deduction names the field it read, and an
absent field is never a passing check — the rule the rest of `intel/` follows,
for the reason it follows it: a score that quietly treats missing data as good
data is a score that rates unknown wallets highest.

`MIN_OBSERVATIONS` is checked before any arithmetic. A wallet seen twice gets
None — "we cannot say" — never a low number, which reads as a finding.
"""
from dataclasses import dataclass, field

# Sightings needed before the question is answerable at all.
#
# Three is not much and is deliberately not much: this measures OUR experience
# of a wallet, and the honest floor is "more than a coincidence". What stops a
# thin sample scoring highly is the confidence band and the sample weight
# below, not a high bar that would leave the queue empty for a month.
MIN_OBSERVATIONS = 3

# ...but a verdict on OUTCOMES needs outcomes. A wallet with eleven sightings
# and no graded ones has no hit rate, and inventing one from the signal scores
# would be scoring our own opinion of it twice.
MIN_GRADED = 3

# What the score is made of, and what each part is worth.
#
# Sample and consistency are weighted above raw hit rate on purpose: the brief's
# rule is that a wallet which made $500K once must not outrank one with thirty
# consistently strong signals, and a hit-rate-led formula does exactly that —
# 1 for 1 is a 100% hit rate.
WEIGHTS = {
    "hit_rate": 30,      # of the outcomes we graded, how many went our way
    "sample": 20,        # how much of it there is
    "consistency": 20,   # spread across tokens, not one lucky contract
    "signal": 15,        # what our own scorer thought at the time
    "recency": 15,       # a wallet that stopped appearing is worth less
    # v35: the wallet's own closed, priced positions -- only where RayTrack
    # could see them (tracked or history-backfilled), and only from
    # MIN_REALISED of them. Absent, it is not measured and does not count
    # against the wallet; the score is taken over what could be measured.
    "realised": 20,
}

# Closed positions with a known result needed before realised trading counts.
MIN_REALISED = 3

# A bot that trades well is still not a discovery — copying it is not
# available to a person. Applied as a MULTIPLIER rather than a deduction, so a
# high bot score cannot be outvoted by a strong record.
BOT_PENALTY_FROM = 60


@dataclass(slots=True)
class Discovery:
    value: float | None = None
    confidence: str = "none"
    reason: str = ""
    evidence: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"score": None if self.value is None else round(self.value, 1),
                "confidence": self.confidence, "reason": self.reason,
                "evidence": self.evidence, "missing": self.missing}


def _confidence(n: int, graded: int) -> str:
    if n < MIN_OBSERVATIONS:
        return "none"
    if graded < MIN_GRADED:
        return "low"
    if n < 8:
        return "low"
    if n < 20:
        return "medium"
    return "high"


def score(stats: dict) -> Discovery:
    """Rank one wallet by what it has been worth to us.

    `stats` is what `services.wallet_intel.discovery_stats` reads out of the
    durable store — sightings, distinct tokens, graded outcomes, hit rate, the
    signal scores we gave at the time, how recently it appeared, and the bot
    score if one has been computed.

    Returns None rather than a low number when there is not enough to say. A
    wallet nobody can rate must not sort below one that was rated badly: they
    are different answers and a leaderboard that collapses them is ranking on
    how much data we happen to have.
    """
    n = int(stats.get("observations") or 0)
    if n < MIN_OBSERVATIONS:
        return Discovery(reason=f"seen {n} times, need {MIN_OBSERVATIONS}",
                         evidence={"observations": n},
                         missing=["observations"])

    graded = int(stats.get("graded") or 0)
    wins = int(stats.get("wins") or 0)
    tokens = int(stats.get("unique_tokens") or 0)
    avg_signal = stats.get("avg_signal")
    days_since = stats.get("days_since_last")
    bot_score = stats.get("bot_score")

    parts: dict = {}
    missing: list = []

    # 1. Hit rate. Only from graded outcomes -- an ungraded sighting is not a
    #    loss, and counting it as one would rate every recent wallet badly for
    #    the crime of being recent.
    if graded >= MIN_GRADED:
        parts["hit_rate"] = (wins / graded) * WEIGHTS["hit_rate"]
    else:
        missing.append("graded outcomes")

    # 2. Sample. Saturating rather than linear: the difference between 3 and 12
    #    sightings is most of what there is to learn; between 40 and 60, very
    #    little.
    parts["sample"] = min(1.0, n / 20.0) * WEIGHTS["sample"]

    # 3. Consistency -- across TOKENS, not sightings. Eleven appearances on one
    #    contract is one event seen eleven times, and rating it as eleven is how
    #    a single lucky launch becomes a track record.
    #
    #    Only when the token count was actually read. Scoring an unread field
    #    as zero is a missing field passing as a measured one, in the direction
    #    that looks safe: it drags the number down as though we had checked and
    #    found nothing, and it lets a wallet with one usable dimension reach
    #    the two-dimension floor below by counting a blank as the second.
    if tokens > 0:
        parts["consistency"] = min(1.0, tokens / 8.0) * WEIGHTS["consistency"]
    else:
        missing.append("token spread")

    # 4. What our own scorer made of it at the time. Weighted low because it is
    #    our opinion rather than an outcome, and scoring our opinion highly is
    #    how a system agrees with itself.
    if avg_signal is not None:
        parts["signal"] = (max(0.0, min(100.0, float(avg_signal))) / 100.0) \
            * WEIGHTS["signal"]
    else:
        missing.append("signal scores")

    # 5. Recency. A wallet that stopped appearing six months ago may still be a
    #    fine trader and is not a live discovery. Full marks inside a month,
    #    nothing past a year.
    if days_since is not None:
        d = float(days_since)
        fresh = 1.0 if d <= 30 else max(0.0, 1.0 - (d - 30) / 335.0)
        parts["recency"] = fresh * WEIGHTS["recency"]
    else:
        missing.append("last seen")

    # 6. The wallet's own realised trading. A win rate over its closed, priced
    #    positions, weighted by how many there are -- 3 of 3 is not 30 of 30.
    closed = int(stats.get("realised_closed") or 0)
    if closed >= MIN_REALISED:
        won = int(stats.get("realised_wins") or 0)
        parts["realised"] = (won / closed) * min(1.0, closed / 10.0) \
            * WEIGHTS["realised"] + (1.0 - min(1.0, closed / 10.0)) \
            * WEIGHTS["realised"] * 0.5
    elif "realised_closed" in stats:
        missing.append("realised trades")

    # A single dimension is not a score. Two independent parts minimum, and one
    # of them has to be something other than sample size -- otherwise "we have
    # seen it a lot" scores on its own, which is a count with a number painted
    # on it.
    substantive = [k for k in parts if k not in ("sample",)]
    if len(parts) < 2 or not substantive:
        return Discovery(
            reason="only one dimension could be measured",
            evidence={"parts": {k: round(v, 1) for k, v in parts.items()},
                      "observations": n},
            missing=missing or ["a second dimension"])

    # Score over the weight that could actually be measured, so a wallet is not
    # punished for a field we failed to read. What it cannot do is hide the
    # gap: `missing` travels with the number and the card prints it.
    got = sum(parts.values())
    possible = sum(WEIGHTS[k] for k in parts)
    value = (got / possible) * 100.0 if possible else 0.0

    # Machinery last, as a multiplier. A solver with a perfect record is not a
    # discovery -- there is nothing to copy -- and a deduction could be
    # outvoted by the record itself.
    if bot_score is not None and float(bot_score) >= BOT_PENALTY_FROM:
        scale = max(0.15, 1.0 - (float(bot_score) - BOT_PENALTY_FROM) / 100.0)
        value *= scale
        parts["bot_penalty"] = round(scale, 2)
    elif bot_score is None:
        missing.append("bot score")

    bits = []
    if graded >= MIN_GRADED:
        bits.append(f"{wins}/{graded} graded went our way")
    bits.append(f"{n} sightings across {tokens} tokens")
    if closed >= MIN_REALISED:
        bits.append(f"{int(stats.get('realised_wins') or 0)}/{closed} closed "
                    f"positions in profit")
    if days_since is not None and days_since > 90:
        bits.append(f"last seen {int(days_since)}d ago")

    return Discovery(
        value=max(0.0, min(100.0, value)),
        confidence=_confidence(n, graded),
        reason=" · ".join(bits),
        evidence={"parts": {k: round(v, 1) for k, v in parts.items()},
                  "observations": n, "unique_tokens": tokens,
                  "graded": graded, "wins": wins,
                  "avg_signal": avg_signal, "days_since_last": days_since,
                  "bot_score": bot_score,
                  "realised_closed": closed,
                  "realised_wins": stats.get("realised_wins"),
                  "realised_usd": stats.get("realised_usd")},
        missing=missing)


# ------------------------------------------------------------- candidates

# What a wallet has to clear before the system will SUGGEST it. Suggesting is
# all it does: nothing here promotes anything, and §41 of the brief is explicit
# that the system recommends and a person approves.
CANDIDATE_MIN_VALUE = 65.0
CANDIDATE_MIN_OBSERVATIONS = 5
CANDIDATE_MIN_TOKENS = 3
CANDIDATE_MAX_BOT = 60.0


def recommend(stats: dict, disc: Discovery | None = None) -> dict:
    """Should a person look at this wallet, and what would they be looking at?

    Returns the recommendation AND the evidence for it, always — a suggestion
    whose reasoning is not on screen is a suggestion nobody can disagree with,
    and disagreeing with these is the entire point of the review queue.
    """
    d = disc or score(stats)
    n = int(stats.get("observations") or 0)
    tokens = int(stats.get("unique_tokens") or 0)
    bot_score = stats.get("bot_score")

    fails = []
    if d.value is None:
        fails.append(d.reason or "not enough evidence")
    else:
        if d.value < CANDIDATE_MIN_VALUE:
            fails.append(f"discovery value {d.value:.0f} < {CANDIDATE_MIN_VALUE:.0f}")
        if n < CANDIDATE_MIN_OBSERVATIONS:
            fails.append(f"{n} sightings < {CANDIDATE_MIN_OBSERVATIONS}")
        if tokens < CANDIDATE_MIN_TOKENS:
            fails.append(f"{tokens} tokens < {CANDIDATE_MIN_TOKENS}")
        if bot_score is not None and float(bot_score) > CANDIDATE_MAX_BOT:
            fails.append(f"bot score {float(bot_score):.0f} > {CANDIDATE_MAX_BOT:.0f}")
        if d.confidence == "low" and n < CANDIDATE_MIN_OBSERVATIONS * 2:
            fails.append("low confidence on a thin sample")

    ev = d.evidence or {}
    lines = []
    if ev.get("graded"):
        lines.append(f"{ev.get('wins', 0)} of {ev['graded']} outcomes positive")
    if n:
        lines.append(f"{n} observed signals")
    if tokens:
        lines.append(f"{tokens} distinct tokens")
    if ev.get("avg_signal") is not None:
        lines.append(f"average signal {float(ev['avg_signal']):.0f}")
    if (ev.get("realised_closed") or 0) >= MIN_REALISED:
        lines.append(f"{ev.get('realised_wins') or 0} of {ev['realised_closed']} "
                     f"closed positions in profit")
    if bot_score is not None:
        lines.append(f"bot score {float(bot_score):.0f}")

    return {
        "recommended": not fails,
        "discovery_value": None if d.value is None else round(d.value, 1),
        "confidence": d.confidence,
        "evidence": lines,
        "blockers": fails,
        "missing": d.missing,
        # Named so the dashboard shows the SAME thresholds the decision used,
        # rather than a second copy in TypeScript that drifts within a month.
        "thresholds": {"min_value": CANDIDATE_MIN_VALUE,
                       "min_observations": CANDIDATE_MIN_OBSERVATIONS,
                       "min_tokens": CANDIDATE_MIN_TOKENS,
                       "max_bot": CANDIDATE_MAX_BOT},
    }
