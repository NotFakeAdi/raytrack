"""What Nansen is, in RayTrack's words -- and what it is not.

This module is the whole phase's vocabulary, and it exists because the
alternative is Nansen's response shapes leaking into business logic. A
`net_flow_24h_usd` key read directly in the scan assessor would tie the
assessor to one provider's spelling of one timeframe, and the next provider
(or the next version of this one) would then be a rewrite rather than an
adapter.

EVERYTHING IN `ENDPOINTS` WAS VERIFIED AGAINST THE LIVE DOCUMENTATION on
2026-09-24, not from memory and not from an SDK example. The verification
notes are in the report and the traps are in `.claude/rules/nansen.md`. Two
findings are worth repeating here because they are exactly the kind of thing
a plausible guess gets wrong:

  * The live prefix is `/api/v1/` and the historical prefix is
    `/api/v1beta1/`. They are different families, not a version alias.
  * The Smart Money net flow endpoint is `/smart-money/netflow` -- SINGULAR.
    Its documentation page is titled "Netflows". Nothing in the response
    would tell you the plural is wrong; the call simply 404s.

And the parameter name for a chain is `chain` on Token God Mode and Profiler
endpoints and `chains` (an array) on Smart Money endpoints. That is recorded
per endpoint rather than assumed, because assuming it is a 400 that looks
like an outage.
"""
from __future__ import annotations

import os

# Bumped when a normalized fact changes shape or meaning, so a reader can
# tell two facts written under different rules apart.
ENRICHMENT_SCHEMA_VERSION = 1

SOURCE = "NANSEN"
RAYTRACK = "RAYTRACK"

BASE_URL = "https://api.nansen.ai"

# The header name, verified. Lower-case is the documented canonical form.
# It is never logged, never printed, and never put in an error string --
# `providers.core.Provider.scrub` removes the value from anything that
# escapes, and the only place the value is read is `os.environ`.
AUTH_HEADER = "apikey"
KEY_ENV = "NANSEN_API_KEY"


# ----------------------------------------------------------------- chains --

# RayTrack chain -> Nansen chain slug. All five map one to one, which is
# luck rather than design and is therefore written down rather than assumed
# to continue. A chain missing from this map is UNSUPPORTED, not guessed at
# by lower-casing its name: `bnb` happens to match and `bsc` would not.
CHAINS = {
    "solana": "solana",
    "ethereum": "ethereum",
    "base": "base",
    "bnb": "bnb",
    "robinhood": "robinhood",
}

# The first date Nansen has data for, per chain, from its own coverage table.
# Robinhood is the one that matters: asking for a historical snapshot before
# this is not an error, it is an empty answer that would read as "nobody held
# it", which is the single most dangerous shape a missing answer can take.
COVERAGE_FROM = {
    "solana": "2020-03-17",
    "ethereum": "2015-07-30",
    "base": "2023-06-15",
    "bnb": "2020-08-29",
    "robinhood": "2026-04-30",
}


def slug(chain: str) -> str | None:
    return CHAINS.get((chain or "").strip().lower())


# ------------------------------------------------------------ data states --

# §3's vocabulary. STALE and ERROR are separate from UNKNOWN on purpose:
# "we have an old answer", "the provider broke" and "nobody knows" are three
# different facts, and a UI that renders all three as a dash has thrown away
# the only information that tells an operator what to do next.
AVAILABLE = "AVAILABLE"
PARTIAL = "PARTIAL"
UNKNOWN = "UNKNOWN"
UNAVAILABLE = "UNAVAILABLE"
STALE = "STALE"
ERROR = "ERROR"

STATES = (AVAILABLE, PARTIAL, UNKNOWN, UNAVAILABLE, STALE, ERROR)

STATE_MEANING = {
    AVAILABLE: "the provider answered and the answer is usable",
    PARTIAL: "the provider answered about some of what was asked",
    UNKNOWN: "the provider answered and had nothing on this subject. That "
             "is not a negative finding -- an unlabelled wallet is a wallet "
             "Nansen has not labelled, not a wallet that is known to be "
             "ordinary",
    UNAVAILABLE: "no answer was obtained: the layer is off, not configured, "
                 "over budget, cooling down, or this chain is not served",
    STALE: "the only answer is a cached one past its freshness window, "
           "shown with its age rather than refreshed",
    ERROR: "the provider failed. This is a fact about the provider and "
           "never a fact about the subject",
}

# The distinction §3 is built around, kept as one predicate so nobody has to
# re-derive it. An empty Nansen response means Nansen knows nothing, and a
# reader who turns that into "clean wallet" has invented a finding.
NOTHING_FOUND_IS_NOT_A_FINDING = (
    "an empty Nansen response is UNKNOWN, never a negative finding"
)


# ---------------------------------------------------------------- clocks ---

# Three clocks, and conflating any two of them is how a point-in-time layer
# quietly starts leaking. §13 exists entirely because of the third one.
PROVIDER_REFERENCE_TS = "provider_reference_ts"   # what Nansen says it is about
RETRIEVED_AT = "retrieved_at"                     # when RayTrack asked
KNOWLEDGE_TS = "knowledge_ts"                     # when RayTrack could first know

POINT_IN_TIME = "POINT_IN_TIME"     # the endpoint reconstructs a past state
CURRENT_ONLY = "CURRENT_ONLY"       # the endpoint answers about now, only

PIT_MEANING = {
    POINT_IN_TIME: "the endpoint takes an as-of date and reconstructs the "
                   "state at it, with labels and prices resolved as of that "
                   "date",
    CURRENT_ONLY: "the endpoint answers about now. Retrieving it today tells "
                  "you nothing about what was true, or knowable, before",
}

# THE RULE THAT KEEPS PHASE 4 INTACT.
#
# Nansen's historical endpoints are genuinely point-in-time -- they say so,
# and they resolve labels as of the requested date rather than today. But
# their granularity is a DAY, and RayTrack's T0 is a second. Asking for
# `as_of_date` = T0's own calendar day returns a state computed at the end
# of that day, which for a T0 at 09:00 UTC includes fifteen hours of the
# future. That is not a rounding error, it is look-ahead, and it would be
# invisible: the numbers would simply be a little too good.
#
# So a historical Nansen fact is anchored to the day STRICTLY BEFORE T0's
# UTC day, and the gap between the two is recorded on the fact. A reader can
# then see that the answer is up to 48 hours stale rather than assuming it
# is exact -- which is the honest cost of a day-granular provider feeding a
# second-granular dataset.
PIT_DAY_GRANULARITY_NOTE = (
    "Nansen's as-of is a calendar day and RayTrack's T0 is a second, so a "
    "historical fact is anchored to the day BEFORE T0's UTC day and carries "
    "the resulting staleness. Anchoring to T0's own day would include the "
    "rest of that day, which is look-ahead"
)


# -------------------------------------------------------------- endpoints --

class Endpoint(dict):
    """One verified endpoint. The registry is the only place a path lives."""

    @classmethod
    def make(cls, key: str, path: str, *, chain_param: str | None,
             pit: str, subject: str, gives: str, timeframes=(),
             cost: str = "one request"):
        return cls({
            "key": key, "path": path, "chain_param": chain_param,
            "point_in_time": pit, "subject": subject, "gives": gives,
            "timeframes": tuple(timeframes), "cost": cost,
            "url": BASE_URL + path,
        })


V1 = "/api/v1"
V1BETA1 = "/api/v1beta1"        # the historical family, NOT a version alias

# Deliberately small. §14 says prefer a few high-value features to a hundred
# speculative columns, and the same argument applies to endpoints: every one
# listed here is one somebody has to keep verified, and one more way to
# spend credits by accident.
#: The endpoints something in this codebase actually CALLS.
#:
#: The page listed all thirteen under "Endpoints in use", and seven of them
#: are wrapped, TTL'd and budgeted with no invocation anywhere -- only a
#: cache rule in `gate.py`, which is a policy, not a caller. "In use" is a
#: claim about behaviour, and on a paid provider it is the claim that
#: decides whether somebody believes a credit was spent on their behalf.
#:
#: Registered and wired are different facts and the page says both now. A
#: test greps for the call site, so adding a wrapper without a caller shows
#: up here rather than as a row on a dashboard.
WIRED = frozenset({
    "labels_wallet",            # nansen/enrich.py, nansen/facts.py
    "counterparties",           # services/wallet_terminal.py
    "token_holders",            # nansen/enrich.py
    "token_flow",               # flows.py, nansen/enrich.py
    "smart_money_netflow",      # nansen/enrich.py
    # NOT `historical_top_holders`: its caller in nansen/enrich.py went with
    # 281fbc54 (dead-code cleanup) and this line stayed, so the page called
    # it in use. The source-grep test only passed in the main checkout
    # because a stale scratch copy under .claude/worktrees/ still had the
    # call; every clean worktree failed it. Registered, budgeted, unwired.
})


ENDPOINTS: dict[str, Endpoint] = {
    # --- wallet -----------------------------------------------------------
    "labels_wallet": Endpoint.make(
        "labels_wallet", f"{V1}/profiler/address/labels",
        chain_param="chain", pit=CURRENT_ONLY, subject="address",
        gives="the labels Nansen currently attaches to one address"),
    "profile_wallet": Endpoint.make(
        "profile_wallet", f"{V1}/profiler/address/pnl-summary",
        chain_param="chain", pit=CURRENT_ONLY, subject="address",
        gives="Nansen's own trade summary for an address. NOT a replacement "
              "for RayTrack's ledger -- a second opinion beside it"),
    "related_wallets": Endpoint.make(
        "related_wallets", f"{V1}/profiler/address/related-wallets",
        chain_param="chain", pit=CURRENT_ONLY, subject="address",
        gives="addresses Nansen connects to this one"),
    "counterparties": Endpoint.make(
        "counterparties", f"{V1}/profiler/address/counterparties",
        chain_param="chain", pit=CURRENT_ONLY, subject="address",
        gives="the addresses this one transacts with most"),

    # --- token ------------------------------------------------------------
    "token_holders": Endpoint.make(
        "token_holders", f"{V1}/tgm/holders",
        chain_param="chain", pit=CURRENT_ONLY, subject="token",
        gives="top holders now, with Nansen's label on each"),
    "token_flow": Endpoint.make(
        "token_flow", f"{V1}/tgm/flow-intelligence",
        chain_param="chain", pit=CURRENT_ONLY, subject="token",
        gives="flow by wallet category over one timeframe",
        timeframes=("5m", "1h", "6h", "12h", "1d", "7d")),
    "who_bought_sold": Endpoint.make(
        "who_bought_sold", f"{V1}/tgm/who-bought-sold",
        chain_param="chain", pit=CURRENT_ONLY, subject="token",
        gives="buyers or sellers over an explicit date range"),
    "token_screen": Endpoint.make(
        "token_screen", f"{V1}/tgm/token-screener",
        chain_param="chain", pit=CURRENT_ONLY, subject="token",
        gives="Nansen's own screen of a token"),

    # --- smart money ------------------------------------------------------
    # SINGULAR. The docs page is "Netflows"; the path is `netflow`.
    "smart_money_netflow": Endpoint.make(
        "smart_money_netflow", f"{V1}/smart-money/netflow",
        chain_param="chains", pit=CURRENT_ONLY, subject="token",
        gives="net flow by Smart Money over four ROLLING windows, all four "
              "returned on one record",
        timeframes=("1h", "24h", "7d", "30d")),
    "smart_money_dex_trades": Endpoint.make(
        "smart_money_dex_trades", f"{V1}/smart-money/dex-trades",
        chain_param="chains", pit=CURRENT_ONLY, subject="token",
        gives="DEX trades by Smart Money in the last 24h"),

    # --- historical (the v1beta1 family) ----------------------------------
    "historical_top_holders": Endpoint.make(
        "historical_top_holders", f"{V1BETA1}/tgm/historical-top-holders",
        chain_param="chain", pit=POINT_IN_TIME, subject="token",
        gives="top holders as of a calendar day, with labels and USD values "
              "resolved AS OF that day rather than today"),
    "historical_token_flow": Endpoint.make(
        "historical_token_flow",
        f"{V1BETA1}/tgm/historical-token-flow-summary",
        chain_param="chain", pit=POINT_IN_TIME, subject="token",
        gives="token flow evaluated at a past cutoff"),
    "historical_balances": Endpoint.make(
        "historical_balances",
        f"{V1BETA1}/profiler/address/historical-token-balances",
        chain_param="chain", pit=POINT_IN_TIME, subject="address",
        gives="what an address held as of a calendar day"),
}

# The allowlist §4 asks for. An endpoint absent from this set is refused by
# the client even if some caller names it, so adding a new endpoint is a
# deliberate edit here rather than a string appearing in a call site.
def allowlist() -> frozenset:
    """`NANSEN_ENDPOINTS` narrows it; unset means every verified endpoint."""
    raw = (os.getenv("NANSEN_ENDPOINTS", "") or "").strip()
    if not raw:
        return frozenset(ENDPOINTS)
    named = {p.strip() for p in raw.split(",") if p.strip()}
    return frozenset(named & set(ENDPOINTS))


HISTORICAL = frozenset(
    k for k, e in ENDPOINTS.items() if e["point_in_time"] == POINT_IN_TIME)


# ------------------------------------------------------------- credits -----

# MEASURED against the live API on 2026-09-24, not documented anywhere and
# not guessable. The spread is the whole story: a page of labelled holders
# costs 5, and labelling ONE wallet individually costs 100. Twenty times as
# much for a twentieth of the answer.
#
# That is why `enrich` prefers `token_holders` and why the per-wallet label
# path is a last resort rather than the obvious first call it looks like.
CREDIT_COST = {
    "token_flow": 1.0,
    "token_holders": 5.0,
    "smart_money_netflow": 5.0,
    "historical_top_holders": 25.0,
    "labels_wallet": 100.0,
}

# Not yet measured. An unmeasured endpoint is treated as expensive rather
# than free: the failure mode of guessing low is spending money, and the
# failure mode of guessing high is a refusal that says why.
UNMEASURED_COST = 25.0

COST_NOTE = (
    "credit costs are MEASURED from the provider's own per-call quote, not "
    "documented. An endpoint nobody has called yet is assumed to cost "
    f"{UNMEASURED_COST:.0f} rather than nothing")


def cost_of(endpoint_key: str) -> float:
    return CREDIT_COST.get(endpoint_key, UNMEASURED_COST)


# The free tier's daily grant, measured from `x-nansen-plan-notice`. It is
# the default daily ceiling precisely because it is small: one holder call
# is half of it and one historical call is two and a half days of it, so an
# install nobody has configured must not be able to exceed the free grant
# by accident.
FREE_TIER_DAILY_CREDITS = 10

PLAN_NOTE = (
    "on the free tier this is 10 credits a day, resetting at midnight UTC. "
    "One page of labelled holders costs 5 of them")


# ------------------------------------------------------ reconciliation ------

# §12. `DISAGREE` and `CONFLICT` are deliberately separate: two sources
# giving different numbers for the same thing is normal and worth recording,
# while two sources making incompatible CLAIMS -- one says exchange, the
# other says ordinary wallet -- is a different problem and needs a person.
AGREE = "AGREE"
DISAGREE = "DISAGREE"
NANSEN_ONLY = "NANSEN_ONLY"
RAYTRACK_ONLY = "RAYTRACK_ONLY"
RECON_UNAVAILABLE = "UNAVAILABLE"
CONFLICT = "CONFLICT"

RECONCILIATION = (AGREE, DISAGREE, NANSEN_ONLY, RAYTRACK_ONLY,
                  RECON_UNAVAILABLE, CONFLICT)

RECONCILIATION_MEANING = {
    AGREE: "both sources answered and the answers are within tolerance",
    DISAGREE: "both answered and the numbers differ. Recorded, not resolved "
              "-- neither source is promoted for being newer",
    NANSEN_ONLY: "only Nansen has an answer. That makes it the only answer, "
                 "not the right one",
    RAYTRACK_ONLY: "only RayTrack's own record has an answer",
    RECON_UNAVAILABLE: "neither source could answer",
    CONFLICT: "the two make incompatible claims about what this address IS, "
              "which is not a difference of measurement and is not averaged",
}

NEVER_BLENDED = (
    "a RayTrack figure and a Nansen figure are never merged into one number. "
    "They are stored under separate names with separate provenance, because "
    "a blend hides which source moved and by how much"
)


# ------------------------------------------------------------- features -----

# §14/§27. Small, named, and each one documented where it is defined rather
# than in a wiki nobody opens. Every one of these is COUNTABLE from a single
# verified endpoint response -- there is deliberately no `smart_money_score`,
# because a number nobody can reconstruct is a number nobody can check.
FEATURES = {
    "nansen_smart_money_holders": {
        "definition": "holders of this token that Nansen labels Smart Money",
        "endpoint": "token_holders", "unit": "count",
        "subject": "token", "missing_is": UNKNOWN,
    },
    "nansen_labeled_holder_share": {
        "definition": "share of the holders read that carry ANY Nansen label",
        "endpoint": "token_holders", "unit": "share 0-1",
        "subject": "token", "missing_is": UNKNOWN,
    },
    "nansen_label_diversity": {
        "definition": "distinct Nansen label categories across those holders",
        "endpoint": "token_holders", "unit": "count",
        "subject": "token", "missing_is": UNKNOWN,
    },
    "nansen_smart_money_netflow_usd": {
        "definition": "Smart Money net flow in USD over ONE named window",
        "endpoint": "smart_money_netflow", "unit": "usd",
        "subject": "token", "missing_is": UNKNOWN,
        "per_timeframe": True,
    },
    "nansen_wallet_label_count": {
        "definition": "how many labels Nansen attaches to this address",
        "endpoint": "labels_wallet", "unit": "count",
        "subject": "address", "missing_is": UNKNOWN,
    },
    "nansen_wallet_is_smart_money": {
        "definition": "whether any of this address's labels is a Smart Money "
                      "category. EVIDENCE, not a verdict",
        "endpoint": "labels_wallet", "unit": "0/1",
        "subject": "address", "missing_is": UNKNOWN,
    },
}

# §11: a timeframe is part of the fact's identity, never averaged away.
TIMEFRAME_IS_IDENTITY = (
    "a flow figure without its window is not a figure. 1h and 24h net flow "
    "are two facts and are never added, averaged or shown as one"
)

# §18: the label taxonomy is NOT hardcoded from old documentation. These are
# the substrings used to recognise a Smart Money category in whatever Nansen
# currently returns, and the raw label is always stored beside the
# normalized one so a taxonomy change is visible rather than silent.
SMART_MONEY_HINTS = ("smart trader", "smart money", "smart fund", "smart dex")
SERVICE_HINTS = ("exchange", "cex", "custodian", "bridge", "market maker")

LABEL_IS_NOT_A_VERDICT = (
    "a Nansen label is one piece of evidence with a source and a timestamp. "
    "It is never converted into a RayTrack truth assertion, and no label "
    "makes a wallet good"
)

NOTE = (
    "Nansen is an optional enrichment layer. It is off by default, it never "
    "replaces RayTrack's canonical record, it cannot send an alert, activate "
    "a model or a pattern, and every fact it produces carries its source, "
    "its endpoint and its two timestamps"
)
