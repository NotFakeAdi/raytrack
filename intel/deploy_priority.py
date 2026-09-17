"""Which deployment is worth spending a provider call on, decided for free.

§22 names the bug this replaces, and names it exactly: *"Do NOT prioritize
solely by pool liquidity. A rich dormant deployer can deploy a low-liquidity
token and still be extremely important."* The worker sorted by
`-(liq_usd or 0)`, which is precisely that — and on a measured pass of 111
detections with a budget of 12, it meant the deepest pools bought the whole
budget and a dormant whale's $1.1k launch was never looked at.

## The rule

Priority is computed from **what we already hold**, not from what we could go
and find out. Every input below is a local read or a field already on the
event, so scoring three hundred candidates costs zero provider calls. That is
what makes it usable as a triage step rather than a second expensive pass.

Liquidity is still an input. It is one of eight, capped at 15 points, and it
cannot outrank a known deployer on its own — which is the whole correction.

## Why absent inputs score zero rather than average

An unknown deployer is not a bad deployer, but it is also not evidence, and a
priority score is a spending decision rather than a verdict. Scoring the
unknown as average would spend the budget uniformly, which is the arbitrary
sample the queue exists to replace. What protects the unknown wallet is not a
generous prior — it is `claim_for_enrichment` coming back for it on the next
pass, because nothing is discarded any more.
"""
from __future__ import annotations

from dataclasses import dataclass, field

DAY = 86400

# What each signal is worth. Deliberately front-loaded onto WHO rather than
# WHAT: the whole product question is "did a high-value wallet just deploy",
# and a rich dormant deployer with no pool yet must outrank a deep pool
# launched by nobody we know.
WEIGHTS = {
    "known_rich": 30,        # we have priced this wallet and it is wealthy
    "dormant_deployer": 20,  # it has deployed before, and not for a long time
    "prior_success": 18,     # its previous launches went somewhere
    "known_wallet": 12,      # we have seen it before at all
    "funded_recently": 12,   # money arrived shortly before the deployment
    "first_deploy": 8,       # never deployed before, as far as we know
    "liquidity": 15,         # the old sole criterion, now capped
    "freshness": 10,         # detected while it is still actionable
    # Part 33 names both. What a launch IS, rather than who made it: a pool on
    # a supported launchpad's venue, or a mint the chain's own state proved
    # was a creation. Worth less than any WHO signal on purpose -- they say
    # "a real launch", not "an important one" -- but they lift a real launch
    # above an unattributed pool and an unproven mint, which is where the
    # budget went. Measured 2026-09-16: 33.6% of launchpad launches were
    # assessed before going stale.
    #
    # Raised 8 -> 16 on 2026-09-17. At 8, production's 24h value coverage
    # read 40.2% for launchpad launches (6,086 assessed, 9,035 stale of
    # 16,935) against 100% and 91.7% for the high and medium bands: a fresh
    # launchpad launch (8 + freshness 10) lost to any deep unattributed pool
    # (liquidity 15 + freshness 10). 16 puts it above a liquidity-only pool
    # and still below a known rich (30) or dormant (20 + 12 known) deployer,
    # so WHO still outranks WHAT. ~12 launchpad launches a minute against
    # ~32 enriched a minute is room for all of them.
    "launchpad": 16,         # the venue belongs to a supported launchpad
    "creation_confirmed": 8, # the mint scan proved this was a creation
}

# Wealth bands, in dollars. A wallet at the top band is the §14 case.
RICH_USD = 250_000.0
VERY_RICH_USD = 2_000_000.0

# A gap this long since the wallet's last deployment makes it interesting on
# its own. Deliberately lower than the dormant-ALERT threshold: this decides
# who to look at, and looking is cheap compared with being wrong about it.
DORMANT_DAYS = 45.0

# Funding that landed within this of the deployment is the §18 pattern.
FUNDING_WINDOW = 6 * 3600

# Liquidity that earns the full liquidity allowance. Above this adds nothing:
# a $2M pool is not twice as worth examining as a $200k one, and letting it
# scale without limit is how liquidity swallowed the budget before.
LIQ_FULL_USD = 150_000.0

# Detected within this of deploying is still actionable. §35's premise is that
# this is time-sensitive; an hour-old launch can wait behind a fresh one.
FRESH_SECONDS = 20 * 60


@dataclass(slots=True)
class Priority:
    score: float = 0.0
    parts: dict = field(default_factory=dict)
    why: list = field(default_factory=list)
    unknown: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"score": round(self.score, 1),
                "parts": {k: round(v, 1) for k, v in self.parts.items()},
                "why": self.why, "unknown": self.unknown}


def score(stats: dict) -> Priority:
    """Rank one raw deployment for enrichment. Pure arithmetic, no I/O.

    `stats` is what `services.deploy_intel.priority_stats` reads out of the
    local store plus what the feed already put on the event.
    """
    p = Priority()

    worth = stats.get("deployer_worth")
    prior_n = stats.get("prior_deploys")
    gap_days = stats.get("days_since_last_deploy")
    best_roi = stats.get("best_prior_roi")
    funded_gap = stats.get("funding_gap_seconds")
    funding_usd = stats.get("funding_usd")
    liq = stats.get("liq_usd")
    age = stats.get("age_seconds")
    known = stats.get("deployer_known")

    # 1. Wealth. The single strongest reason to look.
    if worth is not None:
        if worth >= VERY_RICH_USD:
            p.parts["known_rich"] = WEIGHTS["known_rich"]
            p.why.append(f"deployer is worth ${worth / 1e6:.1f}M")
        elif worth >= RICH_USD:
            p.parts["known_rich"] = WEIGHTS["known_rich"] * 0.6
            p.why.append(f"deployer is worth ${worth / 1e3:.0f}k")
    else:
        p.unknown.append("deployer worth")

    # 2. Dormancy, from OUR deployment history rather than a chain read.
    if prior_n:
        if gap_days is not None and gap_days >= DORMANT_DAYS:
            p.parts["dormant_deployer"] = WEIGHTS["dormant_deployer"]
            p.why.append(f"has not deployed for {gap_days:.0f} days")
        p.parts["known_wallet"] = WEIGHTS["known_wallet"]
        p.why.append(f"{int(prior_n)} prior deployment(s) on record")
    elif prior_n == 0 and known:
        # Known to us, never deployed. §14's "first deploy by a wallet we
        # already care about" -- worth less than a dormant repeat, not zero.
        p.parts["first_deploy"] = WEIGHTS["first_deploy"]
        p.why.append("first deployment we have seen from a known wallet")
    else:
        p.unknown.append("deployment history")

    # 3. Did its previous launches go anywhere.
    if best_roi is not None:
        if best_roi >= 100:
            p.parts["prior_success"] = WEIGHTS["prior_success"]
            p.why.append(f"a previous launch peaked at {best_roi:+.0f}%")
        elif best_roi > 0:
            p.parts["prior_success"] = WEIGHTS["prior_success"] * 0.4
    else:
        p.unknown.append("prior launch outcomes")

    # 4. Funding that arrived just before. The §14 sequence.
    if funded_gap is not None and funded_gap <= FUNDING_WINDOW:
        share = 1.0 if (funding_usd or 0) >= 10_000 else 0.5
        p.parts["funded_recently"] = WEIGHTS["funded_recently"] * share
        mins = funded_gap / 60.0
        p.why.append(f"funded {mins:.0f}m before deploying")

    # 5. Liquidity: capped, and cannot carry a candidate by itself.
    if liq:
        p.parts["liquidity"] = min(1.0, liq / LIQ_FULL_USD) * WEIGHTS["liquidity"]
    elif liq is None:
        # A token with no pool YET is the case §1 exists for. Its liquidity is
        # unknown rather than zero, and it must not be ranked below a $50 pool
        # for the crime of being detected earlier.
        p.unknown.append("liquidity (no pool yet)")

    # 6. What kind of launch. Venue attribution is the WEAKEST launchpad
    #    evidence -- a token can trade somewhere it was not born -- so it
    #    earns a triage slot, never a label; the label is decided at
    #    enrichment from the program or a provider.
    lp = stats.get("launchpad")
    if lp:
        p.parts["launchpad"] = WEIGHTS["launchpad"]
        p.why.append(f"trades on a {lp} venue")
    if stats.get("creation_state") == "CREATION_CONFIRMED":
        p.parts["creation_confirmed"] = WEIGHTS["creation_confirmed"]
        p.why.append("creation proven from the chain")

    # 7. Freshness. A stale detection is worth less however good the wallet.
    if age is not None:
        p.parts["freshness"] = (WEIGHTS["freshness"] if age <= FRESH_SECONDS
                                else max(0.0, WEIGHTS["freshness"]
                                         * (1 - (age - FRESH_SECONDS) / 3600.0)))

    p.score = max(0.0, min(100.0, sum(p.parts.values())))
    return p


# Below this, a candidate is not worth a provider call while anything above it
# is waiting. It is a ranking floor, not a verdict: the row stays QUEUED and
# is reconsidered on the next pass, when the queue may be emptier.
WORTH_ENRICHING = 8.0
