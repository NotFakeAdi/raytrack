"""§19: how much attention this deployment deserves, 0-100.

Deterministic and explainable. No model, no probability -- §19 says not to
describe it as one, and it is not: it is a weighted sum of things we checked,
and it says which ones it could not check.

The rule this shares with `intel/significance.py` is the one worth stating
loudest: **a single axis is not a score.** A deployment where the only thing
we know is that the wallet is rich should not read 90 because wealth alone
maxed out. Measured on the wallet side of the codebase, exactly that produced
a 75 "strong" from one dimension and a 90 "exceptional" from the signal type
alone -- which is the badge with a number painted on it. So `score()` needs
at least MIN_AXES contributing axes and returns None below that, and None
means "not enough to say", never zero.

Weights are deliberately not equal. The brief's own priority order (§20) is
rich+dormant first, rich+first second, rich+funded third -- so wealth carries
the most, then the novelty of the deployment, then the funding story.
"""
from __future__ import annotations

from intel import deploy_history as dh

WEIGHTS = {
    "wealth": 0.26,        # §12 -- the deployer's own money
    "novelty": 0.22,       # first-ever / dormant / repeat
    "funding": 0.18,       # §14 -- a rich non-CEX wallet stood behind it
    "track_record": 0.16,  # §13 -- did its previous launches go anywhere
    "context": 0.10,       # the token itself: liquidity against cap
    "automation": 0.08,    # §18 -- penalty, not a veto, once past the filter
}

# Below this many axes there is not enough to combine, and combining anyway is
# how one dimension becomes a verdict.
MIN_AXES = 3

BANDS = ((40, "LOW"), (60, "NOTABLE"), (75, "STRONG"),
         (88, "HIGH"), (101, "EXCEPTIONAL"))

# Wealth is scored on a log-ish ramp rather than linearly: the difference
# between $50k and $500k matters far more than between $8M and $8.5M.
WEALTH_FLOOR = 25_000.0
WEALTH_CEILING = 5_000_000.0

FUNDING_FLOOR = 10_000.0
FUNDING_CEILING = 500_000.0

# Funding that lands and is followed by a deployment within minutes is one
# sequence (§14). Past a few hours the two are separate events that happen to
# involve the same wallet, and calling that a rich-funded deploy is a claim
# the timing does not support.
FUNDING_WINDOW_S = 6 * 3600


def _ramp(value, floor, ceiling) -> float | None:
    if value is None:
        return None
    v = float(value)
    if v <= floor:
        return 0.0
    if v >= ceiling:
        return 100.0
    # Log so the interesting range (floor..10x floor) uses most of the scale.
    import math
    return round(100.0 * math.log(v / floor) / math.log(ceiling / floor), 1)


def score(*, worth_usd=None, history=None, funding=None, track_record=None,
          token=None, automation=None) -> dict:
    """Combine what we know. Returns value, band, axes and what was missing.

    Every argument is optional because on BNB and Robinhood most of them are
    permanently unavailable -- those chains can name a deployer but cannot
    read its wallet -- and the score has to degrade honestly rather than
    pretend the missing axes were zero.
    """
    axes: dict[str, float] = {}
    why: list[str] = []
    missing: list[str] = []

    # --- wealth -----------------------------------------------------------
    #
    # Whose money is behind this deployment, which is NOT always the
    # deployer's. §14's headline pattern is a rich wallet funding a fresh one
    # that deploys minutes later -- there the deployer is worth nothing and
    # the thing that makes it interesting is the eight-figure wallet standing
    # behind it. Scoring only the deployer put §53's Case C at 54 against the
    # 92 the brief's own example prints, because the $8.4M was in the funder.
    #
    # Credible non-CEX funding inside the window only. A CEX route is not a
    # relationship (§17), so an exchange's balance never becomes a deployer's
    # wealth -- which would make every Binance withdrawal look like a whale.
    backer = None
    if funding and not funding.get("is_exchange"):
        gap = funding.get("gap_seconds")
        if gap is not None and gap <= FUNDING_WINDOW_S:
            backer = funding.get("funder_worth")

    effective = max([v for v in (worth_usd, backer) if v] or [None]) \
        if (worth_usd or backer) else None
    w = _ramp(effective, WEALTH_FLOOR, WEALTH_CEILING)
    if w is None:
        missing.append("wallet worth")
    else:
        axes["wealth"] = w
        own = float(worth_usd or 0)
        via_backer = backer and float(backer) > own
        who = "backer" if via_backer else "deployer"
        amount = float(backer if via_backer else own)
        if amount >= 1_000_000:
            why.append(f"${amount / 1e6:.1f}M {who}")
        elif amount >= WEALTH_FLOOR:
            why.append(f"${amount / 1e3:.0f}K {who}")

    # --- novelty ----------------------------------------------------------
    if history:
        kind = history.get("classification")
        conf = float(history.get("confidence") or 0)
        if kind == dh.DORMANT:
            # A dormant deploy is worth the most, but only as far as the
            # wallet's own history supports it -- a 35-confidence dormancy on
            # one prior deployment must not score like a 92 on nine.
            axes["novelty"] = round(55.0 + 0.45 * conf, 1)
            gap = history.get("gap_days")
            why.append(f"{gap / 30:.0f}mo since its last deploy" if gap
                       and gap >= 60 else f"{gap:.0f}d deployment gap")
        elif kind == dh.FIRST_VERIFIED:
            axes["novelty"] = 82.0
            why.append("first-ever deploy, verified")
        elif kind == dh.FIRST_OBSERVED:
            # Lower than verified on purpose. §7 forbids claiming first-ever
            # on partial history, and the score must not claim it either.
            axes["novelty"] = 58.0
            why.append("first deployment we have seen")
        else:
            axes["novelty"] = 12.0
    else:
        missing.append("deployment history")

    # --- funding ----------------------------------------------------------
    #
    # A trace that could not RUN contributes nothing and is reported as
    # missing; a trace that ran and found no backer contributes zero, which is
    # a real reading. Measured before this split existed, on one dormant
    # candidate: trace never attempted 96, explorer refused 75, chain cannot
    # trace 75, genuinely unfunded 75. So a provider having a bad minute cost
    # 21 points and was indistinguishable from a finding -- and on BNB and
    # Robinhood, where the trace can never succeed, every candidate carried
    # that penalty permanently for a capability the chain does not have.
    #
    # `searched` comes from `deploy_funding.trace`. A funding dict from
    # anywhere else without the key is treated as searched, because every
    # pre-existing caller passed one only when it had a real answer.
    if funding and not funding.get("searched", True):
        # Set to None so the block below reports it once. Appending here AND
        # falling into the `else: missing.append(...)` below printed
        # "Not checked: funding trace, funding trace" on a live card.
        funding = None
    if funding:
        usd = funding.get("usd")
        gap = funding.get("gap_seconds")
        if funding.get("is_exchange"):
            # §17: a CEX route is not a relationship. It scores nothing at
            # all rather than a little -- a low score reads as weak evidence
            # where the honest answer is none.
            axes["funding"] = 0.0
            why.append("funded from an exchange — not a relationship")
        else:
            base = _ramp(usd, FUNDING_FLOOR, FUNDING_CEILING) or 0.0
            # `usd` is None whenever nothing would price the transferred
            # asset, which is the common case on a chain with no price feed
            # for its native token. Unknown is not zero: the timing is still
            # real evidence and still scores, but the sentence must not put a
            # dollar figure on a transfer we could not value. Crashed the
            # whole pass the first time this ran against live Solana.
            amount = f"${usd / 1e3:.0f}K" if usd else "unpriced"
            if gap is not None and gap <= FUNDING_WINDOW_S:
                base = min(100.0, base + 15.0)
                mins = gap / 60.0
                why.append(f"{amount} non-CEX funding, deployed "
                           + (f"{mins:.0f}m later" if mins < 90
                              else f"{gap / 3600:.0f}h later"))
            elif usd:
                why.append(f"{amount} non-CEX funding")
            axes["funding"] = base
            fw = funding.get("funder_worth")
            if fw and fw >= 1_000_000:
                why.append(f"funder worth ${fw / 1e6:.1f}M")
    else:
        missing.append("funding trace")

    # --- track record -----------------------------------------------------
    if track_record and track_record.get("graded"):
        graded = int(track_record["graded"])
        good = int(track_record.get("profitable") or 0)
        rate = good / graded if graded else 0.0
        axes["track_record"] = round(100.0 * rate, 1)
        why.append(f"{good}/{graded} previous deploys went somewhere")
    else:
        missing.append("previous deployment outcomes")

    # --- token context ----------------------------------------------------
    if token:
        liq, fdv = token.get("liq_usd"), token.get("fdv_usd")
        if liq and fdv and fdv > 0:
            # Liquidity as a share of cap. A token whose pool is a rounding
            # error against its own valuation is not a launch anybody can
            # trade out of.
            ratio = min(1.0, float(liq) / float(fdv))
            axes["context"] = round(min(100.0, ratio * 400.0), 1)
        elif liq:
            axes["context"] = 50.0
        else:
            missing.append("token context")
    else:
        missing.append("token context")

    # --- automation risk --------------------------------------------------
    if automation is not None:
        # Inverted: a high bot score is a low contribution. Anything that
        # would veto has already been excluded upstream, so this only shades
        # the survivors.
        axes["automation"] = round(max(0.0, 100.0 - float(automation)), 1)
    else:
        missing.append("automation score")

    if len(axes) < MIN_AXES:
        return {"value": None, "band": None, "axes": axes, "why": why,
                "missing": missing,
                "reason": f"only {len(axes)} axis/axes could be measured"}

    # Renormalise over the axes we actually have, so a missing axis neither
    # counts as zero nor silently reweights the rest by accident.
    total_w = sum(WEIGHTS[k] for k in axes)
    value = sum(axes[k] * WEIGHTS[k] for k in axes) / total_w
    value = float(round(value))
    return {"value": value, "band": band(value), "axes": axes,
            "why": why[:5], "missing": missing,
            "reason": None}


def band(value) -> str | None:
    if value is None:
        return None
    for ceiling, name in BANDS:
        if value < ceiling:
            return name
    return BANDS[-1][1]
