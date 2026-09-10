"""Can this token actually be traded, and what is obviously wrong with it?

§2-§9. A deployment score answers "is this wallet interesting". It has never
answered "can I buy this and get back out", and the two were being read as one
number: a 98/100 printed over a token with no sell route is not a wrong score,
it is the right score for a different question.

So this module owns a SECOND result, computed and stored beside the assessment
and never folded into it. Three separate things, and the card prints all three:

    SIGNAL          how interesting the deployment is      (deploy_score)
    TRADEABILITY    whether a route exists in both ways    (here)
    RISK            what is obviously wrong                (deploy_risk)

## The one rule everything here is built around

**UNKNOWN IS NOT PASS.** Every state below distinguishes "we checked and it
failed" from "we could not check". A provider that rate-limited, a chain with
no quote path, a check nobody has written yet -- all of those are UNKNOWN, and
UNKNOWN never satisfies a requirement. The failure this prevents is the one
that makes a safety feature worse than none: a check that silently passes when
it did not run tells you a token is fine at exactly the moment it cannot tell.

## Why sellability is a WARNING and not a BLOCK

Measured against six live Solana deployments, quoting a sell of the amount the
buy leg would actually produce:

    4 of 6   sell route found, round trip 97.2-99.7%
    2 of 6   NO_ROUTES_FOUND

An earlier version of this quoted a fixed dust amount instead, and got
NO_ROUTES for 6 of 6 -- it would have hard-blocked four tokens that trade
perfectly well. A missing sell route on a pool minutes old has an innocent
explanation (the aggregator has not indexed the reverse leg yet) that one call
cannot rule out, so it is evidence, not proof. §10 reserves hard blocks for
CONFIRMED conditions; a refused BUY leg is confirmable and does block.

Nothing here says SAFE, LEGIT or NOT A RUG (§17). The vocabulary is VERIFIED /
FAILED / UNKNOWN, because that is what the evidence supports.
"""
from __future__ import annotations

import time

# ---------------------------------------------------------------- §4 states

# A route was quoted in both directions and the round trip held its value.
BUYABLE_SELLABLE_VERIFIED = "BUYABLE_SELLABLE_VERIFIED"
# Buy quoted; the sell leg was refused. Evidence of concern, NOT proof.
BUYABLE_ONLY = "BUYABLE_ONLY"
# Buy quoted, sell not attempted or inconclusive.
SELLABILITY_UNKNOWN = "SELLABILITY_UNKNOWN"
# The sell was quoted but the buy was not -- odd, and worth saying rather than
# folding into the one above.
BUYABILITY_UNKNOWN = "BUYABILITY_UNKNOWN"
# The venue itself says this cannot be traded. Confirmable, and a blocker.
NO_ACTIONABLE_ROUTE = "NO_ACTIONABLE_ROUTE"
# There is no pool at all yet. Not a fault -- the creation feed finds tokens
# before they have one, which is the point of it.
NO_POOL = "NO_POOL"
# A pool exists and is too thin for the quote to mean anything.
TOO_ILLIQUID = "TOO_ILLIQUID"
# We asked and could not get an answer. Never a pass.
PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
# This chain has no quote path in this codebase. Honest, and permanent until
# one is added -- which needs a provider, so it is a limitation not a bug.
UNSUPPORTED = "UNSUPPORTED"
# Nothing has looked yet.
NOT_CHECKED = "NOT_CHECKED"

# What each state means in one sentence, for the card and the dashboard. One
# table so the wording cannot drift between the two surfaces.
TRADEABILITY_MEANING = {
    BUYABLE_SELLABLE_VERIFIED: "a route was quoted in both directions",
    BUYABLE_ONLY: "a buy routes; the sell leg was refused",
    SELLABILITY_UNKNOWN: "a buy routes; the sell could not be established",
    BUYABILITY_UNKNOWN: "the buy leg could not be established",
    NO_ACTIONABLE_ROUTE: "the venue reports this token cannot be traded",
    NO_POOL: "no pool yet, so there is nothing to route through",
    TOO_ILLIQUID: "the pool is too thin for a quote to mean anything",
    PROVIDER_UNAVAILABLE: "the quote provider could not be reached",
    UNSUPPORTED: "no quote path exists for this chain",
    NOT_CHECKED: "not checked",
}

# The states that mean a route was PROVEN absent, as opposed to unproven.
# Only these can hard-block (§10).
CONFIRMED_UNTRADEABLE = frozenset({NO_ACTIONABLE_ROUTE})

# The states that mean we did not get an answer. None of these may satisfy a
# "require tradeable" setting -- that is the whole point of separating them.
INCONCLUSIVE = frozenset({SELLABILITY_UNKNOWN, BUYABILITY_UNKNOWN,
                          PROVIDER_UNAVAILABLE, UNSUPPORTED, NOT_CHECKED})

# The only state that satisfies "both routes verified".
FULLY_VERIFIED = frozenset({BUYABLE_SELLABLE_VERIFIED})


# ------------------------------------------------------------------ §7 LP

LP_LOCKED = "LOCKED"
LP_BURNED = "BURNED"
LP_UNLOCKED = "UNLOCKED"
LP_PARTIAL = "PARTIALLY_LOCKED"
LP_UNKNOWN = "UNKNOWN"
LP_NOT_APPLICABLE = "NOT_APPLICABLE"

LP_MEANING = {
    LP_LOCKED: "LP tokens are held in a lock contract",
    LP_BURNED: "LP tokens were sent to a burn address",
    LP_UNLOCKED: "LP tokens are held in a wallet that can withdraw them",
    LP_PARTIAL: "some of the LP is locked and some is not",
    LP_UNKNOWN: "LP ownership could not be established",
    LP_NOT_APPLICABLE: "this venue has no transferable LP token",
}

# §7 is explicit and this is the enforcement: NOTHING in this codebase can
# currently establish an LP lock. There is no lock-registry provider, and
# reading an LP mint's authority does not distinguish burned from
# never-existed. So `lp_status` returns UNKNOWN and the UI must render
# "LP status unknown" -- which is a different sentence from "LP is unlocked",
# and conflating them is how a rug gets a green tick.
LP_ESTABLISHABLE = False


# --------------------------------------------------------- authority model

AUTH_REVOKED = "REVOKED"
AUTH_ACTIVE = "ACTIVE"
AUTH_UNKNOWN = "UNKNOWN"
AUTH_NOT_APPLICABLE = "NOT_APPLICABLE"


def authority_state(value, *, readable: bool = True) -> str:
    """A Solana mint/freeze authority field as a state.

    `None` from a mint account that PARSED means revoked -- that is what the
    empty field means on Solana. `None` because the account could not be read
    means unknown, and the two are the same Python value, so the caller has to
    say which it had. Getting this backwards prints "authority revoked" over a
    token nobody could read, which is the exact overpromise §17 forbids.
    """
    if not readable:
        return AUTH_UNKNOWN
    return AUTH_REVOKED if value in (None, "") else AUTH_ACTIVE


# ------------------------------------------------------------ the result

def empty(chain: str | None = None, reason: str = NOT_CHECKED) -> dict:
    """A validation result that asserts nothing.

    Every field is an explicit unknown rather than a falsy default, so a caller
    that forgets to check `checked` still cannot read a pass out of it.
    """
    return {
        "tradeability": {
            "state": reason,
            "buy_route": None,          # True / False / None(unknown)
            "sell_route": None,
            "round_trip_pct": None,
            "price_impact_pct": None,
            "venue": None,
            "quote_error": None,
        },
        "liquidity": {"usd": None, "pool": None, "pool_count": None,
                      "fdv_usd": None, "liq_to_mc": None},
        "security": {
            "authority_model": None,     # "spl" | "erc20" | None
            "mint_authority": AUTH_UNKNOWN,
            "freeze_authority": AUTH_UNKNOWN,
            "verified": None,
            "proxy": None,
            "creator": None,
            "lp_status": LP_UNKNOWN,
            "top10_pct": None,
            "pooled_pct": None,
            "holder_count": None,
        },
        "venue": {"dex": None, "pair": None, "pair_created_at": None},
        # Every check by name, with its own state. This is what makes "what was
        # NOT checked" printable (§12) rather than inferred from absent keys.
        "checks": {},
        "chain": chain,
        "checked_at": None,
        "sources": [],
    }


# What a check can say. Deliberately three-valued.
PASS = "PASS"
FAIL = "FAIL"
UNKNOWN = "UNKNOWN"
NOT_APPLICABLE = "NOT_APPLICABLE"

# The human name of every check this system knows how to attempt, so the card
# can list what was not checked without a caller enumerating strings.
CHECK_NAMES = {
    "buy_route": "buy route",
    "sell_route": "sell route",
    "liquidity": "liquidity",
    "mint_authority": "mint authority",
    "freeze_authority": "freeze authority",
    "lp_status": "LP lock status",
    "holder_concentration": "holder concentration",
    "contract_verified": "contract verification",
    "proxy": "proxy contract",
}


def record(v: dict, key: str, state: str, detail: str = "") -> None:
    """Note one check's outcome on the result. Mutates in place."""
    v.setdefault("checks", {})[key] = {
        "state": state, "detail": detail,
        "name": CHECK_NAMES.get(key, key)}


def unchecked(v: dict) -> list[str]:
    """The human names of every check that did not produce a verdict.

    Drives §12's "WHAT WAS NOT CHECKED" block. A check that was never attempted
    is in here exactly like one that was attempted and failed to conclude,
    because to a reader deciding whether to trade, those are the same fact.
    """
    checks = v.get("checks") or {}
    out = []
    for key, name in CHECK_NAMES.items():
        got = checks.get(key)
        if not got or got.get("state") in (UNKNOWN, None):
            out.append(name)
    return out


def stamp(v: dict, source: str) -> dict:
    """Mark the result as having been produced, by whom and when."""
    v["checked_at"] = int(time.time())
    if source and source not in v["sources"]:
        v["sources"].append(source)
    return v


def is_verified_tradeable(v: dict) -> bool:
    """Both routes proven. The only state that can be ACTIONABLE."""
    return ((v.get("tradeability") or {}).get("state")
            in FULLY_VERIFIED)


def is_confirmed_untradeable(v: dict) -> bool:
    """Proven absent, not merely unproven. The only tradeability hard block."""
    return ((v.get("tradeability") or {}).get("state")
            in CONFIRMED_UNTRADEABLE)


# §3. Three words a reader can act on, mapped from ten internal states.
# VERIFIED is reserved for the one state that proved both legs.
CARD_WORD = {
    BUYABLE_SELLABLE_VERIFIED: "VERIFIED",
    BUYABLE_ONLY: "UNVERIFIED",
    SELLABILITY_UNKNOWN: "UNVERIFIED",
    BUYABILITY_UNKNOWN: "UNVERIFIED",
    NO_ACTIONABLE_ROUTE: "FAILED",
    NO_POOL: "FAILED",
    TOO_ILLIQUID: "FAILED",
    PROVIDER_UNAVAILABLE: "UNVERIFIED",
    # Not a fault and not a failure: this chain has no quote path at all.
    UNSUPPORTED: "NOT VERIFIABLE",
    NOT_CHECKED: "UNVERIFIED",
}


def _route_source(chain):
    """What the route evidence IS. §17: an aggregator's routing, not a venue."""
    try:
        from services import token_check
        return token_check.route_source(chain)
    except Exception:                                        # noqa: BLE001
        return None


def card_view(validation: dict | None, risk: dict | None) -> dict | None:
    """The validation, flattened into strings a renderer can print.

    `audit/` imports nothing from `intel/` -- that direction is what makes
    "the bot still works without the newer packages" a structural fact rather
    than a promise, and the test that enforces it caught an earlier draft of
    the card importing this module directly. So the vocabulary stays here and
    only plain data crosses the boundary.
    """
    if not validation:
        return None
    v, r = validation, risk or {}
    t = v.get("tradeability") or {}
    sec = v.get("security") or {}
    state = t.get("state")

    def leg(flag):
        return ("verified" if flag is True else
                "refused" if flag is False else "unknown")

    from intel import deploy_risk
    return {
        "state": state,
        "state_meaning": TRADEABILITY_MEANING.get(state, "not checked"),
        # §3. The word an ALERT shows. The raw state name is for the
        # dashboard; a card that reached a person saying "not checked" and
        # nothing else tells them less than saying nothing at all.
        "headline": CARD_WORD.get(state, "UNKNOWN"),
        "verified": state in FULLY_VERIFIED,
        "confirmed_untradeable": state in CONFIRMED_UNTRADEABLE,
        "buy": leg(t.get("buy_route")),
        "sell": leg(t.get("sell_route")),
        "round_trip_pct": t.get("round_trip_pct"),
        "venue": (v.get("venue") or {}).get("dex"),
        "route_source": _route_source(v.get("chain")),
        "liquidity_usd": (v.get("liquidity") or {}).get("usd"),
        "authority_model": sec.get("authority_model"),
        "mint_authority": str(sec.get("mint_authority") or "").lower(),
        "freeze_authority": str(sec.get("freeze_authority") or "").lower(),
        "verified_source": sec.get("verified"),
        "proxy": sec.get("proxy"),
        "lp_status": str(sec.get("lp_status") or LP_UNKNOWN),
        "lp_unknown": sec.get("lp_status") in (LP_UNKNOWN, None),
        "top10_pct": sec.get("top10_pct"),
        "pooled_pct": sec.get("pooled_pct"),
        "risk_level": r.get("risk_level"),
        "warnings": deploy_risk.words(r.get("warnings") or [])[:4],
        "not_checked": unchecked(v)[:5],
    }
