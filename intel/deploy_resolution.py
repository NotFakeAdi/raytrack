"""Why a deployer is or is not known, as a state rather than a sentence.

§A6 and §B13. Before this, every failure to name a deployer collapsed into
one exclusion code -- `NO_DEPLOYER` -- carrying a raw string that might be
"HTTP 429", "history too deep to reach its funding", or "no logs in the
recent range". Those are four different conditions with four different
remedies, and the dashboard rendered all of them identically as a dismissal:

    a rate limit read as though we had judged the deployment and refused it
    a permanent chain limitation read as a transient error
    a queue delay read as a property of the token

None of that is recoverable from a free-text reason, because nothing can
group on it. These codes are the grouping key, and the raw text stays beside
them as `detail` for whoever wants it.

The distinction that matters most operationally is the last one:

    PROVIDER FAILURE is not ALERT REJECTION.

A deployment we could not read is `NOT_EVALUABLE`, and it is a gap in
coverage. A deployment we read and judged unremarkable is a decision. An
operator looking at a quiet hour has to be able to tell those apart at a
glance, which is what §B14's breakdown is for.
"""
from __future__ import annotations

# ---- resolved -------------------------------------------------------------
RESOLVED = "DEPLOYER_RESOLVED"

# ---- known-unknown, and WHY ----------------------------------------------
# The historical lookup a chain needs is no longer available for this
# candidate. Not an error: the provider answered correctly, the data has
# simply aged out of what it will serve. Measured on Ethereum at 64 blocks of
# log lookback -- 12.8 minutes -- against a queue running hours behind.
HISTORY_TOO_DEEP = "HISTORY_TOO_DEEP"

# The provider refused. Transient, and the candidate should come back.
RATE_LIMITED = "PROVIDER_RATE_LIMITED"
FORBIDDEN = "PROVIDER_FORBIDDEN"
PROVIDER_ERROR = "PROVIDER_ERROR"

# We looked everywhere this chain supports and found no creation event.
NO_CREATION_FOUND = "NO_CREATION_FOUND"

# The chain cannot answer this question at all, ever.
UNSUPPORTED = "UNSUPPORTED"

# We know who sent the transaction we saw, but not that it was a creation --
# the mint scan sees an established token minting exactly as it sees a new
# token being born, and only the mint count tells them apart. The initiator
# is real and stored; calling it a deployer would not be.
NOT_A_CREATION = "NOT_A_CREATION"

# Nothing has tried yet.
PENDING = "PENDING"

UNKNOWN = "DEPLOYER_UNKNOWN"

# Which states a later attempt could plausibly change. A permanent one is not
# retried -- §A7 says not to endlessly retry impossible lookups -- and a
# transient one is.
RETRYABLE = frozenset({RATE_LIMITED, PROVIDER_ERROR, PENDING})
PERMANENT = frozenset({HISTORY_TOO_DEEP, UNSUPPORTED, NOT_A_CREATION,
                       NO_CREATION_FOUND, FORBIDDEN})

# How each state reads to an operator, and whether it is OUR failure or a
# finding. `evaluable` False means the alert pipeline never got to judge this
# deployment, so its absence from the alert list is a coverage gap rather
# than a decision.
MEANING = {
    RESOLVED: ("Deployer resolved", True),
    HISTORY_TOO_DEEP: ("Creation is older than this chain will serve", False),
    RATE_LIMITED: ("Provider rate limited", False),
    FORBIDDEN: ("Provider refused access", False),
    PROVIDER_ERROR: ("Provider error", False),
    NO_CREATION_FOUND: ("No creation event found", False),
    UNSUPPORTED: ("This chain cannot name deployers", False),
    NOT_A_CREATION: ("An established token minting, not a launch", True),
    PENDING: ("Not yet attempted", False),
    UNKNOWN: ("Deployer unknown", False),
}


def evaluable(code: str | None) -> bool:
    """Could the alert pipeline reach a verdict on this deployment?

    False means any absence of an alert says nothing about the deployment.
    """
    return bool(MEANING.get(code or PENDING, (None, False))[1])


def label(code: str | None) -> str:
    return MEANING.get(code or PENDING, ("Deployer unknown", False))[0]


def classify(reason: str | None, *, chain_supports: bool = True) -> str:
    """Map a resolver's free-text reason onto a state.

    A translation layer rather than the source of truth: `deployer.resolve`
    sets the code directly where it knows it. This exists for the reasons
    that arrive from providers as raw text, and for the rows already stored
    before the column existed -- §A7 asks whether those can be recovered, and
    recovering their STATE is the cheap half of that.
    """
    if not chain_supports:
        return UNSUPPORTED
    r = (reason or "").lower()
    if not r:
        return PENDING
    if "429" in r or "rate limit" in r or "too many requests" in r:
        return RATE_LIMITED
    if "403" in r or "forbidden" in r:
        return FORBIDDEN
    # Both of these are the window closing, not a fault. The Solana wording
    # ("history deeper than N signatures") and the EVM wording ("no logs in
    # the recent range") describe the same condition on two chain families.
    if ("no logs in the recent range" in r or "deeper than" in r
            or "too deep" in r or "creation not reached" in r):
        return HISTORY_TOO_DEEP
    if "cannot name deployers" in r or "no wallet history" in r:
        return UNSUPPORTED
    if "no signatures" in r or "no creation" in r:
        return NO_CREATION_FOUND
    if any(t in r for t in ("timeout", "connect", "error", "http")):
        return PROVIDER_ERROR
    return UNKNOWN


# ---- resolution deadline (§A5) --------------------------------------------
#
# How long after detection the chain will still serve what a resolver needs.
# Derived from the chain's own log lookback rather than guessed: the EVM
# route walks back `max_log_lookback` blocks from the head, so the window is
# exactly that many blocks of wall-clock time.
#
# Deliberately conservative -- 80% of the true window -- because a candidate
# claimed at the last moment still has to make its calls, and a deadline that
# expires mid-resolution is a deadline that did not help.
DEADLINE_SAFETY = 0.8

# Solana does not walk a block range; it pages a mint's signatures, and the
# limit is how MANY signatures exist rather than how old they are. A busy
# launch passes 4,000 signatures in minutes and a quiet one never does, so
# there is no honest wall-clock deadline to compute. This is the explicitly
# conservative configurable window §A5 permits, and it is documented as such
# rather than presented as measured.
SOLANA_ASSUMED_WINDOW = 30 * 60


def deadline_seconds(chain) -> int | None:
    """How long a deployment on this chain stays resolvable. None if unknown."""
    if chain is None:
        return None
    if getattr(chain, "family", None) == "solana":
        return SOLANA_ASSUMED_WINDOW
    # The furthest back the resolver can still find the creation: the plain
    # log walk, or the mint-filtered search where the chain serves one.
    blocks = max(getattr(chain, "max_log_lookback", None) or 0,
                 getattr(chain, "mint_search_blocks", None) or 0) or None
    secs = getattr(chain, "block_seconds", None)
    if not blocks or not secs:
        return None
    return max(60, int(blocks * secs * DEADLINE_SAFETY))


def expires_at(chain, detected_at: int | None) -> int | None:
    win = deadline_seconds(chain)
    if not win or not detected_at:
        return None
    return int(detected_at) + win


# ---------------------------------------------------------- event kinds --
#
# What the feed actually SAW, which is not the same as what happened. §A.
#
# The address-less EVM scan watches Transfer(from = 0x0) and every row it
# produced was stamped `token_creation`. Measured 2026-09-11 against the
# explorer's own `creation_transaction_hash`, on the events that scan was
# emitting at that moment:
#
#     ethereum   14 of 14 were NOT creations
#     base        7 of 14 were NOT creations, 7 unresolvable
#     confirmed creations, either chain: ZERO
#
# Because minting is something established tokens do constantly and launching
# is something a token does once, a chain-wide mint scan sees overwhelmingly
# the former. USDC on Base was in the record as a token creation.
#
# So the mint is stored as what it is -- an observation -- and only becomes a
# creation when something independent says so.
FIRST_MINT = "first_mint_observed"   # a zero-address mint. Evidence, not a verdict.
CREATION = "token_creation"          # established: this transaction made the token
POOL = "pool_created"                # a pool appeared; says nothing about creation
MULTI = "multi_source"               # both feeds have seen it

# Kinds that MIGHT still turn out to be a launch, and so are worth the one
# call it takes to find out. `pool_created` is not here: a pool appearing is
# a real tradeable event in its own right and never needs confirming.
CREATION_CANDIDATES = frozenset({FIRST_MINT, CREATION})


# ---------------------------------------------- creation evidence (§A4) --
#
# "First observed mint" is not "first-ever deployment", and the difference is
# what stops a routine mint by an established token entering the deployment
# history that every first-ever and dormancy verdict is built from.
CREATION_CONFIRMED = "CREATION_CONFIRMED"    # the explorer names OUR transaction
CREATION_REFUTED = "CREATION_REFUTED"        # it names a different one
CREATION_UNKNOWN = "CREATION_UNKNOWN"        # nothing could say either way

CREATION_MEANING = {
    CREATION_CONFIRMED: "this transaction created the token",
    CREATION_REFUTED: "the token already existed; this was a later mint",
    CREATION_UNKNOWN: "no source could establish when this token was created",
}


def confirm_creation(explorer_tx: str | None, our_tx: str | None) -> str:
    """Compare what the explorer says created a contract with what we saw.

    The one decisive, one-call test available in the current provider set.
    `eth_getCode` at a historical block was ruled out by measurement -- free
    RPCs ignore the block and answer with current code -- and a receipt's
    `contractAddress` is null for every factory deploy, which is most of Base.

    A null explorer answer is UNKNOWN rather than refuted: Blockscout has no
    `creation_transaction_hash` for factory-created contracts, and those are
    exactly the launches worth finding.
    """
    if not our_tx:
        return CREATION_UNKNOWN
    if not explorer_tx:
        return CREATION_UNKNOWN
    return (CREATION_CONFIRMED if str(explorer_tx).lower() == str(our_tx).lower()
            else CREATION_REFUTED)


# ------------------------------------------------- plain language (§6A) --
#
# The dashboard rendered "NO_DEPLOYER / HTTPStatusError 429 ..." where an
# operator needed "we could not identify the wallet, because the provider
# rate-limited us". The code remains the grouping key and goes in a tooltip.
PLAIN = {
    RESOLVED: "Deployer identified",
    HISTORY_TOO_DEEP: "The chain no longer serves history that far back",
    RATE_LIMITED: "The provider rate-limited us",
    FORBIDDEN: "The provider refused access",
    PROVIDER_ERROR: "The provider failed",
    NO_CREATION_FOUND: "No creation event could be found",
    UNSUPPORTED: "This chain cannot answer that",
    NOT_A_CREATION: "An existing token minting, not a new launch",
    PENDING: "Not looked at yet",
    UNKNOWN: "Could not identify the wallet",
}

# What the operator should take from it. `evaluable` already says whether the
# pipeline reached a verdict; this says whether waiting will help.
OUTLOOK = {
    RESOLVED: "done",
    HISTORY_TOO_DEEP: "permanent for this deployment",
    RATE_LIMITED: "temporary — it will be retried",
    FORBIDDEN: "permanent unless access changes",
    PROVIDER_ERROR: "temporary — it will be retried",
    NO_CREATION_FOUND: "permanent for this deployment",
    UNSUPPORTED: "permanent on this chain",
    NOT_A_CREATION: "settled — this is not a launch",
    PENDING: "queued",
    UNKNOWN: "unknown",
}


def plain(code: str | None) -> str:
    return PLAIN.get(code or PENDING, "Could not identify the wallet")


def outlook(code: str | None) -> str:
    return OUTLOOK.get(code or PENDING, "unknown")
