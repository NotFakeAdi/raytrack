"""What is obviously wrong with this token, and does it stop the alert?

§9 and §10. Separate from the signal on purpose: the signal says how
interesting the DEPLOYER is, this says what is wrong with the TOKEN, and a
wallet can be extremely interesting while the thing it launched cannot be sold.
Folding them into one number is what produced "SIGNAL 98 / EXCEPTIONAL" over a
token with no exit.

## Blockers, warnings and unknowns are three things

    BLOCKER   a CONFIRMED catastrophic condition. Stops the actionable alert.
    WARNING   real evidence of risk, or a check that could not conclude.
    UNKNOWN   a check that did not run at all.

The distinction that matters is between the first two. §10 says hard-block
only "verified catastrophic conditions", and almost nothing here is verifiable
to that standard from free providers. So the blocker list is deliberately
SHORT -- three conditions -- and everything else warns.

A long blocker list built on unconfirmable evidence does not make the feed
safer. It makes it silent, and a silent feed gets turned off, at which point
the risk gate protects nobody.

## The intelligence is never blocked

A blocked alert still stores the deployment, the deployer, the score, the
history and this risk result. §16 and the closing line of the brief are both
explicit: the intelligence record and the actionable alert are separate
products, and only the second one is gated.
"""
from __future__ import annotations

from intel import token_validation as tv

# ---------------------------------------------------------------- §9 flags

# §2. Two different findings, and conflating them was the bug.
#
# SELLABILITY_UNVERIFIED  the buy routed and the sell leg did not answer.
#                         `token_check` says exactly this and nothing more.
# SELL_CHECK_FAILED_CONFIRMED  a sell was actually established as failing.
#                         Nothing in this build can produce it yet -- it is
#                         defined so the unverified case can never quietly
#                         occupy its meaning, which is what happened when
#                         BUYABLE_ONLY mapped to "the sell leg was refused".
SELLABILITY_UNVERIFIED = "SELLABILITY_UNVERIFIED"
SELL_CHECK_FAILED_CONFIRMED = "SELL_CHECK_FAILED_CONFIRMED"
SELLABILITY_UNKNOWN = "SELLABILITY_UNKNOWN"
BUYABILITY_UNKNOWN = "BUYABILITY_UNKNOWN"
NO_ACTIONABLE_ROUTE = "NO_ACTIONABLE_ROUTE"
NO_POOL = "NO_POOL"
VERY_LOW_LIQUIDITY = "VERY_LOW_LIQUIDITY"
LP_UNLOCKED = "LP_UNLOCKED"
LP_UNKNOWN = "LP_UNKNOWN"
MINT_AUTHORITY_ACTIVE = "MINT_AUTHORITY_ACTIVE"
FREEZE_AUTHORITY_ACTIVE = "FREEZE_AUTHORITY_ACTIVE"
HIGH_HOLDER_CONCENTRATION = "HIGH_HOLDER_CONCENTRATION"
CREATOR_HIGH_CONCENTRATION = "CREATOR_HIGH_CONCENTRATION"
CONTRACT_UNVERIFIED = "CONTRACT_UNVERIFIED"
PROXY_CONTRACT = "PROXY_CONTRACT"
TRANSFER_RESTRICTION = "TRANSFER_RESTRICTION"
BLACKLIST_MECHANISM = "BLACKLIST_MECHANISM"
TRADING_NOT_ENABLED = "TRADING_NOT_ENABLED"
PROVIDER_CHECK_FAILED = "PROVIDER_CHECK_FAILED"
SECURITY_NOT_MEASURED = "SECURITY_NOT_MEASURED"

FLAG_WORDS = {
    SELLABILITY_UNVERIFIED: ("a buy routes; the sell leg did not answer, "
                             "which is not a confirmed failure"),
    SELL_CHECK_FAILED_CONFIRMED: "a sell was established as failing",
    SELLABILITY_UNKNOWN: "sellability could not be established",
    BUYABILITY_UNKNOWN: "the buy leg could not be established",
    NO_ACTIONABLE_ROUTE: "the venue reports this cannot be traded",
    NO_POOL: "no pool exists yet",
    VERY_LOW_LIQUIDITY: "the pool is very thin",
    LP_UNLOCKED: "LP tokens sit in a wallet that can withdraw them",
    LP_UNKNOWN: "LP lock status is unknown",
    MINT_AUTHORITY_ACTIVE: "the mint authority is still active",
    FREEZE_AUTHORITY_ACTIVE: "the freeze authority is still active",
    HIGH_HOLDER_CONCENTRATION: "a few wallets hold most of the supply",
    CREATOR_HIGH_CONCENTRATION: "the creator holds a large share",
    CONTRACT_UNVERIFIED: "the contract source is not published",
    PROXY_CONTRACT: "the contract sits behind a proxy",
    TRANSFER_RESTRICTION: "transfers are restricted",
    BLACKLIST_MECHANISM: "a blacklist mechanism is present",
    TRADING_NOT_ENABLED: "trading is not enabled on the contract",
    PROVIDER_CHECK_FAILED: "a provider could not complete a check",
    SECURITY_NOT_MEASURED: "security checks could not run on this chain",
}

# §10. The ONLY conditions that stop an actionable alert on their own, and
# every one of them is something a provider affirmatively stated rather than
# something we failed to establish.
BLOCKERS = frozenset({
    NO_ACTIONABLE_ROUTE,     # the venue itself says the token is not tradable
    NO_POOL,                 # nothing to act on; there is no market
    VERY_LOW_LIQUIDITY,      # a market that exists only nominally
})

# Concentration bands. A single wallet at 90% of supply is a different fact
# from ten wallets at 60%, and the pooled share is excluded from both by
# `audit/quote` before it ever reaches here (§8).
TOP10_WARN_PCT = 80.0
CREATOR_WARN_PCT = 20.0

# Below this a pool is nominal rather than real. Same floor `token_check` uses
# to decide a quote would be meaningless, kept in one place.
MIN_LIQ_USD = 500.0

LOW, MEDIUM, HIGH, CRITICAL, UNKNOWN_LEVEL = (
    "LOW", "MEDIUM", "HIGH", "CRITICAL", "UNKNOWN")

# The order a max_allowed_risk setting compares against.
LEVEL_RANK = {LOW: 0, MEDIUM: 1, HIGH: 2, UNKNOWN_LEVEL: 2, CRITICAL: 3}


def assess(validation: dict | None, *, event: dict | None = None) -> dict:
    """The risk result for one deployment. Pure -- no calls, no store reads."""
    v = validation or tv.empty()
    ev = event or {}
    t = v.get("tradeability") or {}
    s = v.get("security") or {}
    liq = (v.get("liquidity") or {}).get("usd")

    blockers: list[str] = []
    warnings: list[str] = []
    unknowns: list[str] = []

    state = t.get("state")
    if state == tv.NO_ACTIONABLE_ROUTE:
        blockers.append(NO_ACTIONABLE_ROUTE)
    elif state == tv.NO_POOL:
        blockers.append(NO_POOL)
    elif state == tv.TOO_ILLIQUID:
        blockers.append(VERY_LOW_LIQUIDITY)
    elif state == tv.BUYABLE_ONLY:
        # Evidence, not proof. See token_validation's docstring for the
        # measurement that settled this: a naive version of this check called
        # four perfectly tradeable tokens honeypots.
        warnings.append(SELLABILITY_UNVERIFIED)
    elif state == tv.SELLABILITY_UNKNOWN:
        warnings.append(SELLABILITY_UNKNOWN)
    elif state == tv.BUYABILITY_UNKNOWN:
        warnings.append(BUYABILITY_UNKNOWN)
    elif state == tv.PROVIDER_UNAVAILABLE:
        unknowns.append(PROVIDER_CHECK_FAILED)
    elif state in (tv.UNSUPPORTED, tv.NOT_CHECKED):
        unknowns.append(SECURITY_NOT_MEASURED)

    # Liquidity independently of the route, because a chain with no quote path
    # still has a liquidity figure and a $60 pool is a real finding there.
    if liq is not None and float(liq) < MIN_LIQ_USD and VERY_LOW_LIQUIDITY not in blockers:
        blockers.append(VERY_LOW_LIQUIDITY)

    # Authorities. NOT_APPLICABLE is silent -- an ERC-20 having no mint
    # authority is not a clean bill of health and must not read as one.
    if s.get("mint_authority") == tv.AUTH_ACTIVE:
        warnings.append(MINT_AUTHORITY_ACTIVE)
    elif s.get("mint_authority") == tv.AUTH_UNKNOWN:
        unknowns.append(MINT_AUTHORITY_ACTIVE)
    if s.get("freeze_authority") == tv.AUTH_ACTIVE:
        warnings.append(FREEZE_AUTHORITY_ACTIVE)
    elif s.get("freeze_authority") == tv.AUTH_UNKNOWN:
        unknowns.append(FREEZE_AUTHORITY_ACTIVE)

    # LP. Always unknown in this build, and §7 wants that said out loud rather
    # than quietly omitted or turned into "unlocked".
    lp = s.get("lp_status")
    if lp == tv.LP_UNLOCKED:
        warnings.append(LP_UNLOCKED)
    elif lp in (tv.LP_UNKNOWN, None):
        unknowns.append(LP_UNKNOWN)

    top10 = s.get("top10_pct")
    if top10 is not None and float(top10) >= TOP10_WARN_PCT:
        warnings.append(HIGH_HOLDER_CONCENTRATION)
    elif top10 is None:
        unknowns.append(HIGH_HOLDER_CONCENTRATION)

    if s.get("verified") is False:
        warnings.append(CONTRACT_UNVERIFIED)
    elif s.get("verified") is None and s.get("authority_model") == "erc20":
        unknowns.append(CONTRACT_UNVERIFIED)
    if s.get("proxy") is True:
        warnings.append(PROXY_CONTRACT)

    level = (CRITICAL if blockers else
             HIGH if len(warnings) >= 3 else
             MEDIUM if warnings else
             UNKNOWN_LEVEL if unknowns else LOW)

    return {
        "risk_level": level,
        "risk_flags": blockers + warnings,
        "blockers": blockers,
        "warnings": warnings,
        "unknown_checks": unknowns,
        "sources": list(v.get("sources") or []),
        "checked_at": v.get("checked_at"),
    }


def words(flags) -> list[str]:
    """Flags as sentences a person can read."""
    return [FLAG_WORDS.get(f, f) for f in (flags or [])]


# ------------------------------------------------------------------- §14 gate

def gate(risk: dict, validation: dict, settings: dict) -> tuple[bool, str, str]:
    """May this become an ACTIONABLE alert? Returns (allowed, code, why).

    Reads the chat's own policy. Everything it can refuse, it refuses with a
    named reason, because §13 wants the funnel to say which stage stopped a
    candidate and "risk" is not an answer.
    """
    s = settings or {}
    r = risk or {}
    v = validation or {}

    if r.get("blockers"):
        first = r["blockers"][0]
        return False, f"BLOCKED_{first}", FLAG_WORDS.get(first, first)

    # §1. `require_tradeable` USED to live here, and it contradicted the
    # actionability model that replaced it: with the flag on, an unverified
    # candidate came out BLOCKED, and with it off the same candidate came out
    # INTELLIGENCE_ONLY -- two settings deciding one thing, in opposite
    # directions, with no way to tell from the card which had spoken.
    #
    # Exactly one control per decision now:
    #     the RISK GATE (here)   confirmed conditions and this chat's floors
    #     ACTIONABILITY          whether a verified route is required
    #     alert_mode             whether intelligence-only reaches Telegram
    #
    # A stored `require_tradeable` from before this change is ignored rather
    # than honoured, because honouring it would reintroduce the contradiction.

    # Named for what it actually blocks: an UNVERIFIED sell, not a confirmed
    # failed one. A confirmed failure would be a blocker and never reach here.
    if s.get("block_sell_failures") and SELLABILITY_UNVERIFIED in (
            r.get("warnings") or []):
        return (False, "BLOCKED_SELLABILITY_UNVERIFIED",
                FLAG_WORDS[SELLABILITY_UNVERIFIED])

    min_liq = float(s.get("min_liquidity") or 0)
    liq = (v.get("liquidity") or {}).get("usd")
    if min_liq:
        if liq is None:
            return (False, "BLOCKED_LIQUIDITY_UNKNOWN",
                    "no liquidity figure could be read, and this chat sets a floor")
        if float(liq) < min_liq:
            return (False, "BLOCKED_BELOW_MIN_LIQUIDITY",
                    f"${float(liq):,.0f} is under the ${min_liq:,.0f} floor")

    if not s.get("allow_unknown_lp", True) and LP_UNKNOWN in (r.get("unknown_checks") or []):
        return False, "BLOCKED_LP_UNKNOWN", FLAG_WORDS[LP_UNKNOWN]

    if not s.get("allow_unknown_security", True) and r.get("unknown_checks"):
        return (False, "BLOCKED_SECURITY_UNKNOWN",
                f"{len(r['unknown_checks'])} security checks could not be completed")

    cap = (s.get("max_allowed_risk") or CRITICAL).upper()
    if LEVEL_RANK.get(r.get("risk_level"), 2) > LEVEL_RANK.get(cap, 3):
        return (False, "BLOCKED_ABOVE_MAX_RISK",
                f"risk is {r.get('risk_level')} and this chat allows at most {cap}")

    return True, "RISK_GATE_PASSED", "clears this chat's risk policy"
