"""Is this a first-ever deploy, a normal repeat, or a wallet waking up?

Three classifications, and the difference between them is the whole product.
A deployer that ships something every three weeks shipping another one is not
news. The same wallet after eighteen months of silence is.

The trap this module exists for is the one `intel/dormancy.py` already
learned about wallets, restated for deployments: **a threshold cannot tell a
deployer that STOPPED from one that is SLOW.** A wallet that has always
deployed twice a year, deploying again seven months later, has not woken up
-- that is its ordinary cadence, and calling it DORMANT is the deployment-side
version of announcing a wallet dormant eleven days into its nine-day rhythm.

So dormancy here is a comparison against the deployer's OWN history, and the
confidence falls with the evidence rather than the verdict being withheld:

    gap vs its own median   the ratio that decides the band
    gap vs its own maximum  nudges within that band, never overrides it
    how many prior gaps     under MIN_GAPS there is nothing to be unusual
                            against, so confidence is low by construction

§7's other half matters just as much. "First-ever deploy" is a claim about
everything that never happened, and we can only see what our own feed
recorded. A wallet whose earlier launches predate this table is not a
first-time deployer; it is a wallet we have no history for. Those are
`FIRST_OBSERVED` and `FIRST_VERIFIED` respectively, and the card prints
different words for them.
"""
from __future__ import annotations

import statistics
import time

# The three classifications §7-§9 name.
FIRST_VERIFIED = "first_verified"     # no prior deploy, and we can see far enough
FIRST_OBSERVED = "first_observed"     # no prior deploy in what we hold
REPEAT = "repeat"                     # deployed recently by its own standards
DORMANT = "dormant"                   # a gap unusual for THIS deployer

# Below this many prior gaps there is no rhythm to compare against, so a long
# silence is just a long silence. It still classifies -- withholding the
# verdict would drop real dormant deploys -- but it cannot claim confidence.
MIN_GAPS = 3

# The default §9 asks for, and the reason it is only a default: a six-month
# floor is right for a chain where launches are occasional and wrong for one
# where a working deployer ships weekly.
DEFAULT_DORMANT_DAYS = 180
ALLOWED_DAYS = (30, 90, 180, 365)

# How unusual the current gap has to be against the deployer's own median
# before the rhythm itself counts as evidence, independent of the absolute
# threshold. Three times its own median is the point where "slow" stops being
# a fair description.
RATIO_STRONG = 3.0
RATIO_MILD = 1.8

# ...and the floor the ratio may not go under, whatever it says.
#
# The docstring above is right that a threshold cannot tell a wallet that
# STOPPED from one that is SLOW. The converse is just as true and was not
# guarded: a RATIO cannot tell a meaningful return from a spammer pausing for
# coffee. Both are needed.
#
# Live 2026-09-11, a card went out reading "DORMANT DEPLOYER / Last deploy: 0
# days ago / Dormancy confidence: 88/100". The wallet was minting a token
# every couple of minutes -- 1-3 holders each, $26 of liquidity -- and had
# paused for ten. Ten minutes against a two-minute median is 5x, which
# cleared RATIO_STRONG exactly as eighteen months against six would have.
#
# So a wallet that deployed within the last few days is not dormant, however
# unusual the pause is for it. Well below the 180-day default, because the
# ratio path exists to catch a weekly deployer gone four months -- that is
# still caught. It only stops the ratio speaking in minutes.
MIN_DORMANT_GAP_DAYS = 7.0

# Our feed cannot see further back than it has been running, so a "first
# deploy" claim needs the wallet to have been reachable for at least this
# long before we are willing to call it verified rather than observed.
VERIFY_COVERAGE_DAYS = 90


def _gap_words(seconds: float) -> str:
    """Minutes and hours, because "0d" was what made the bad card unreadable."""
    s = max(0, int(seconds))
    if s < 5400:
        return f"{max(1, s // 60)}m"
    if s < 172800:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


def classify(prior: list[dict], now: int | None = None, *,
             dormant_days: int = DEFAULT_DORMANT_DAYS,
             coverage_from: int | None = None) -> dict:
    """Classify a deployment against this deployer's previous ones.

    `prior` is every earlier deployment we hold for the wallet, each with a
    `deployed_at`, oldest or newest first -- it is sorted here so a caller
    cannot get it wrong. `coverage_from` is the earliest timestamp our record
    could possibly know about, which is what separates §7's two first-deploy
    states.
    """
    now = int(now or time.time())
    times = sorted(int(p["deployed_at"]) for p in (prior or [])
                   if p.get("deployed_at"))

    if not times:
        verified = (coverage_from is not None
                    and now - coverage_from >= VERIFY_COVERAGE_DAYS * 86400)
        return {
            "classification": FIRST_VERIFIED if verified else FIRST_OBSERVED,
            # Deliberately different sentences. "No previous deployment" is a
            # finding; "none we can see" is the absence of one, and §7 says
            # not to print the first when we only have the second.
            "headline": ("FIRST-EVER DEPLOY" if verified
                         else "FIRST DEPLOYMENT OBSERVED"),
            "verified": verified,
            "prior_deploys": 0, "gap_days": None, "median_gap_days": None,
            "max_gap_days": None, "confidence": 60.0 if verified else 30.0,
            "why": ["no earlier deployment on record"
                    + ("" if verified else " (short history)")],
        }

    last = times[-1]
    gap = max(0, now - last)
    gap_days = gap / 86400.0
    gaps = [b - a for a, b in zip(times, times[1:])]
    median = statistics.median(gaps) if gaps else None
    longest = max(gaps) if gaps else None

    over_threshold = gap_days >= dormant_days
    ratio = (gap / median) if median else None

    why: list[str] = []
    if over_threshold:
        why.append(f"{gap_days:.0f}d since its last deploy")
    if ratio and ratio >= RATIO_STRONG:
        why.append(f"{ratio:.1f}x its own median gap")
    elif ratio and ratio >= RATIO_MILD:
        why.append(f"{ratio:.1f}x its usual gap")

    # A deployment counts as a waking either because the silence is long in
    # absolute terms OR because it is long for this wallet. Requiring both
    # would miss the weekly deployer that vanished for four months, which is
    # the most interesting shape there is.
    dormant = over_threshold or bool(ratio and ratio >= RATIO_STRONG)

    # The absolute floor. A gap measured in minutes is not dormancy at any
    # ratio -- see MIN_DORMANT_GAP_DAYS for the card this shipped on.
    if dormant and gap_days < MIN_DORMANT_GAP_DAYS:
        dormant = False
        why = [f"deployed {_gap_words(gap)} ago — too recent to be dormant, "
               f"however unusual that is for this wallet"]

    # ...but the wallet's OWN rhythm outranks the absolute threshold whenever
    # there is enough history to know the rhythm. Caught by driving the four
    # cases in §53: a wallet that had deployed every 180 days for two years,
    # deploying again at 200 days, came out DORMANT at 54 confidence purely
    # because 200 > the 180-day default. That is its Tuesday -- the exact
    # mistake intel/dormancy.py carries a comment about, restated for
    # deployments, and §11 names it outright ("a deployer that deploys every
    # 4-6 months may have a normal cycle").
    #
    # So the threshold only decides when there is no cadence to compare
    # against. With MIN_GAPS of history and a gap inside the wallet's usual
    # range, this is a repeat however long the calendar says it has been.
    if dormant and not (ratio and ratio >= RATIO_MILD) \
            and len(gaps) >= MIN_GAPS and median:
        dormant = False
        why = [f"{gap_days:.0f}d since its last deploy, but it has always "
               f"deployed about every {median / 86400.0:.0f}d"]

    if not dormant:
        return {
            "classification": REPEAT,
            "headline": "REPEAT DEPLOY",
            "verified": True,
            "prior_deploys": len(times), "gap_days": round(gap_days, 1),
            "median_gap_days": round(median / 86400.0, 1) if median else None,
            "max_gap_days": round(longest / 86400.0, 1) if longest else None,
            "confidence": 0.0,
            "why": why or [f"deployed {gap_days:.0f}d ago; normal for this wallet"],
        }

    return {
        "classification": DORMANT,
        "headline": "DORMANT DEPLOYER",
        "verified": True,
        "prior_deploys": len(times),
        "gap_days": round(gap_days, 1),
        "median_gap_days": round(median / 86400.0, 1) if median else None,
        "max_gap_days": round(longest / 86400.0, 1) if longest else None,
        "confidence": _confidence(gap, median, longest, len(gaps),
                                  over_threshold),
        "why": why or [f"{gap_days:.0f}d since its last deploy"],
    }


def _confidence(gap: int, median: float | None, longest: float | None,
                n_gaps: int, over_threshold: bool) -> float:
    """How much this wallet's own history supports calling it dormant, 0-100.

    Never certainty. §11 asks for a confidence rather than a verdict, and the
    reason is that the strongest possible evidence here -- a rigid deployer
    breaking a long rhythm -- is still a description of the past.
    """
    if not median or n_gaps < MIN_GAPS:
        # Thin history is LOW confidence, not high. A wallet with one prior
        # deployment has no rhythm, so a long gap since it means nothing about
        # whether this wallet is unusual -- it is the dormancy.py lesson, and
        # scoring it high is how a rigid deployer got announced as dormant.
        return 35.0 if over_threshold else 20.0

    ratio = gap / median
    if ratio >= 6:
        score = 92.0
    elif ratio >= RATIO_STRONG:
        score = 78.0
    elif ratio >= RATIO_MILD:
        score = 62.0
    else:
        score = 48.0

    # Beating its own record nudges WITHIN the band the ratio chose; it does
    # not set the band. A wallet that keeps perfect time has max == median, so
    # every longer gap "breaks its record" -- letting that decide would print
    # DORMANT over a metronome, which is exactly the bug dormancy.py carries a
    # comment about.
    if longest and gap > longest:
        score = min(96.0, score + 6.0)

    # More history is more to be unusual against.
    if n_gaps >= 8:
        score = min(97.0, score + 4.0)
    return round(score, 1)


def dormant_threshold(value) -> int:
    """Read a configured threshold in days, refusing nonsense.

    Returns days. Anything unparseable falls back to the default rather than
    to zero -- a threshold of zero would make every deployment dormant, which
    is the loudest possible way to be wrong.
    """
    try:
        n = int(str(value).strip().lower().rstrip("d"))
    except (TypeError, ValueError):
        return DEFAULT_DORMANT_DAYS
    return n if 1 <= n <= 3650 else DEFAULT_DORMANT_DAYS
