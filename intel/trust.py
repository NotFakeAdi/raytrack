"""How much should RayTrack trust its own conclusions about a wallet?

The third axis, and the one that is easiest to confuse with the other two:

    Wallet Quality   how good a trader this wallet appears to be
    Discovery Value  how much this wallet has been worth to US
    Trust            how much any of the above should be believed

Trust is a statement about the EVIDENCE, not about the wallet. A superb trader
we have seen twice scores low here and that is not a criticism of the trader --
it says our reading of them rests on two data points. A mediocre wallet with
four hundred priced trades and complete history scores high: we are confident
about the mediocrity.

Deliberately not a probability. It does not say "there is a 91% chance this
wallet is good". It says "of the things that would let us judge this wallet,
we have 91% of them" -- which is checkable, whereas a probability drawn from
seven heuristics is a number nobody can argue with.

Two rules carried from `intel/scores.py`, for the same reasons:

**A missing input is never a passing check.** It goes in `missing`, the score
is taken over the weight that could actually be measured, and the gap travels
with the number. Scoring an unread field as zero rates the wallets we know
least about as the ones we trust least -- which is accidentally right, in a way
that hides the actual reason.

**None is not zero.** Below `MIN_MEASURABLE` there is no answer at all, and a
wallet with no answer must not sort beneath one we examined and distrusted.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# What makes a conclusion believable, and what each part is worth.
#
# Closed positions carry the most because they are the only outcomes that are
# actually finished -- an open position is an opinion about the future wearing
# a P&L. Sightings and trades are weighted below them for the same reason: a
# lot of activity we could not grade is a lot of activity.
WEIGHTS = {
    "closed": 22,        # closed, priced positions -- finished facts
    "coverage": 16,      # do we hold this wallet's history, or a slice of it
    "observations": 15,  # how many times we have seen it do something
    "trades": 15,        # how much recorded trading there is
    "tokens": 12,        # across how many contracts
    "quality": 10,       # what the profiler said about its own inputs
    "stability": 10,     # are the graded outcomes consistent or wild
}

# Below this much MEASURABLE weight the honest answer is "we cannot say how
# much to trust this", which is different from "do not trust it".
MIN_MEASURABLE = 40

# What the profiler's own data_quality strings are worth. An unrecognised
# value scores nothing and is reported, rather than being mapped to a middle
# number -- a default that silently rates unknown inputs as half-good.
QUALITY = {"exact": 1.0, "observed": 0.9, "derived": 0.7,
           "estimated": 0.5, "partial": 0.5, "stale": 0.3, "unknown": 0.0,
           # The words `intel/profile._quality` actually writes, kept beside
           # the brief's vocabulary rather than translated at a call site --
           # a mapping done where the value is read is a mapping that exists
           # in one caller and not the next.
           "ok": 0.9, "thin": 0.3, "none": 0.0,
           "high": 1.0, "medium": 0.6, "low": 0.3}

# A wallet that looks automated does not get a lower trust score -- our
# evidence about it is exactly as good -- but it gets a caution, because the
# conclusions people draw from a trust score are usually about judgement, and
# a machine has none to read.
BOT_CAUTION_FROM = 70

BANDS = ((35, "LOW"), (65, "MEDIUM"))


@dataclass(slots=True)
class Trust:
    value: float | None = None
    band: str = "NONE"
    why: list = field(default_factory=list)
    cautions: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    parts: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"score": None if self.value is None else round(self.value, 1),
                "band": self.band, "why": self.why, "cautions": self.cautions,
                "missing": self.missing,
                "parts": {k: round(v, 1) for k, v in self.parts.items()}}


def _band(v: float) -> str:
    for edge, name in BANDS:
        if v < edge:
            return name
    return "HIGH"


def _sat(have: float, full: float) -> float:
    """Saturating fraction: the first few of anything teach the most."""
    if full <= 0:
        return 0.0
    return min(1.0, max(0.0, have / full))


def score(stats: dict) -> Trust:
    """Rate the evidence behind everything else we say about this wallet.

    `stats` is what `services.wallet_intel.trust_stats` reads out of the
    durable store. Nothing here fetches: a trust score that depends on a
    provider being up is a trust score that changes when the provider is down.
    """
    parts: dict = {}
    missing: list = []
    why: list = []
    cautions: list = []

    obs = stats.get("observations")
    trades = stats.get("trades")
    closed = stats.get("closed_positions")
    open_positions = stats.get("open_positions")
    tokens = stats.get("unique_tokens")
    tx_count = stats.get("tx_count")
    tx_exact = stats.get("tx_count_exact")
    quality = stats.get("data_quality")
    spread = stats.get("outcome_spread")
    graded = stats.get("graded") or 0
    bot = stats.get("bot_score")

    # 1. Closed, priced positions. The only finished outcomes there are.
    if closed is not None:
        parts["closed"] = _sat(closed, 20) * WEIGHTS["closed"]
        why.append(f"{int(closed)} closed positions")
    else:
        missing.append("closed positions")

    # 2. History coverage. `tx_count_exact` is the difference between "this
    #    wallet has made 412 transactions" and "at least 412" -- the second is
    #    a floor from a paged read that stopped, and a conclusion drawn over a
    #    slice of history is worth less than one drawn over all of it.
    if tx_count is not None:
        base = _sat(tx_count, 200)
        parts["coverage"] = (base if tx_exact else base * 0.6) * WEIGHTS["coverage"]
        if tx_exact:
            why.append(f"complete transaction history ({int(tx_count)})")
        else:
            why.append(f"partial history (at least {int(tx_count)} txs)")
            cautions.append("transaction history is a floor, not a count - "
                            "the explorer stopped paging before the end")
    else:
        missing.append("transaction history")

    # 3. Repeat sightings. One appearance is an anecdote.
    if obs is not None:
        parts["observations"] = _sat(obs, 15) * WEIGHTS["observations"]
        why.append(f"{int(obs)} recorded observations")
    else:
        missing.append("observations")

    # 4. Recorded trades.
    if trades is not None:
        parts["trades"] = _sat(trades, 40) * WEIGHTS["trades"]
        why.append(f"{int(trades)} recorded trades")
    else:
        missing.append("trades")

    # 5. Spread across contracts. Everything on one token is one event.
    if tokens is not None:
        parts["tokens"] = _sat(tokens, 10) * WEIGHTS["tokens"]
        why.append(f"{int(tokens)} distinct tokens")
        if tokens <= 1 and (obs or 0) > 1:
            cautions.append("every sighting is on the same token - that is one "
                            "event seen repeatedly, not a track record")
    else:
        missing.append("token spread")

    # 6. What the profiler thought of its own inputs.
    if quality:
        w = QUALITY.get(str(quality).lower())
        if w is None:
            missing.append(f"data quality (unrecognised value {quality!r})")
        else:
            parts["quality"] = w * WEIGHTS["quality"]
            if w < 0.6:
                cautions.append(f"profile inputs are {quality} - some fields "
                                f"were derived rather than read")
    else:
        missing.append("data quality")

    # 7. Stability. Outcomes that swing from -90% to +900% are a real finding
    #    about the wallet AND a reason to hold any average of them loosely.
    if spread is not None and graded >= 4:
        # Normalised so a spread of 200 percentage points scores nothing and a
        # tight one scores full. Not a variance test -- there are rarely enough
        # samples for one to mean anything, and pretending otherwise is the
        # fabricated confidence this file exists to avoid.
        parts["stability"] = max(0.0, 1.0 - min(1.0, float(spread) / 200.0)) \
            * WEIGHTS["stability"]
        if spread > 150:
            cautions.append("graded outcomes vary widely - the average is not "
                            "a typical result")
    else:
        missing.append("outcome stability (needs 4 graded outcomes)")

    possible = sum(WEIGHTS[k] for k in parts)
    if possible < MIN_MEASURABLE:
        return Trust(value=None, band="NONE", why=why,
                     cautions=cautions + ["too little of the evidence could be "
                                          "read to rate our own confidence"],
                     missing=missing, parts=parts)

    value = (sum(parts.values()) / possible) * 100.0

    if open_positions:
        cautions.append(f"{int(open_positions)} positions still open - their "
                        f"outcome is not known yet")
    if bot is not None and float(bot) >= BOT_CAUTION_FROM:
        cautions.append(f"high automation score ({float(bot):.0f}) - read this "
                        f"as machinery, not judgement")
    if missing:
        cautions.append("scored over the evidence that could be read; "
                        + ", ".join(missing[:3]) + " unavailable")

    return Trust(value=max(0.0, min(100.0, value)), band=_band(value),
                 why=why, cautions=cautions, missing=missing, parts=parts)
