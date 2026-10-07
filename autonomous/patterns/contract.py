"""The vocabulary the pattern layer agrees on, and the arithmetic of evidence.

Same reason `autonomous/contract.py` exists one directory up: eight modules
each spelling VALIDATING slightly differently is the `status='done'` bug with
a new column name. Everything here is a constant or a pure function; nothing
reads the store and nothing calls a provider.
"""
from __future__ import annotations

import hashlib
import os

# ------------------------------------------------------- pattern families --
#
# A family is WHAT KIND OF THING the pattern is about. It decides which
# feature extractor builds the observation and which entity the pattern is
# keyed on, so a new family is a new extractor rather than a new label.
F_WALLET = "WALLET_BEHAVIOR"
F_FUNDING = "FUNDING"
F_DEPLOYER = "DEPLOYER"
F_TOKEN = "TOKEN"
F_CLUSTER = "CLUSTER"
F_TEMPORAL = "TEMPORAL"
F_OUTCOME = "OUTCOME"
FAMILIES = (F_WALLET, F_FUNDING, F_DEPLOYER, F_TOKEN, F_CLUSTER, F_TEMPORAL,
            F_OUTCOME)

# ------------------------------------------------------ the entity it is on --
E_WALLET = "wallet"
E_TOKEN = "token"
#: RETIRED: no measurer or subject query produces a deployer entity since
#: the deployment pipeline was removed. Kept for the stored rows, like the
#: archetype names below.
E_DEPLOYER = "deployer"
E_CLUSTER = "cluster"
ENTITIES = (E_WALLET, E_TOKEN, E_DEPLOYER, E_CLUSTER)

# ------------------------------------------------------------- lifecycle --
#
# The order is the whole safety argument. A pattern cannot skip a state, and
# only ACTIVE may be read by anything that decides anything -- which is the
# difference between a research layer and an unreviewed signal generator.
DISCOVERED = "DISCOVERED"       # seen; no claim made yet
CANDIDATE = "CANDIDATE"         # enough recurrence to be worth measuring
VALIDATING = "VALIDATING"       # being measured on observations it did not come from
VALIDATED = "VALIDATED"         # held up on the holdout, not yet switched on
ACTIVE = "ACTIVE"               # may contribute evidence to a decision
DEGRADED = "DEGRADED"           # was good, has stopped being
RETIRED = "RETIRED"             # kept as a record, read by nothing
STATUSES = (DISCOVERED, CANDIDATE, VALIDATING, VALIDATED, ACTIVE, DEGRADED,
            RETIRED)
# The only states a decision may read. Everything else is research.
LIVE_STATUSES = (ACTIVE,)
# States that still have somewhere to go.
OPEN_STATUSES = (DISCOVERED, CANDIDATE, VALIDATING, VALIDATED, ACTIVE)

# --------------------------------------------------------- data quality --
#
# Measured, never asserted. `quality_of` below is the only thing that assigns
# these, and it assigns them from the sample and the holdout alone -- a badge
# somebody chose is a badge that drifts from what it describes.
HIGH = "HIGH"
MEDIUM = "MEDIUM"
LOW = "LOW"
INSUFFICIENT = "INSUFFICIENT"
QUALITIES = (HIGH, MEDIUM, LOW, INSUFFICIENT)

# The same words the rest of the product uses for a reading's state.
COMPUTED = "COMPUTED"
OBSERVED = "OBSERVED"
INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
NOT_COMPUTED = "NOT_COMPUTED"
UNKNOWN = "UNKNOWN"
UNAVAILABLE = "UNAVAILABLE"
NOT_APPLICABLE = "NOT_APPLICABLE"
DATA_STATES = (COMPUTED, OBSERVED, INSUFFICIENT_DATA, NOT_COMPUTED, UNKNOWN,
               UNAVAILABLE, NOT_APPLICABLE)

# ---------------------------------------------------------- the defences --
#
# Section 18 of the brief: pattern mining produces garbage by default, and
# these are the numbers that stop it. Each one is a specific way a mined
# pattern lies.

# Fewer observations than this and there is no rate, only a coincidence. Six
# is the floor to be a CANDIDATE at all; the quality bands below need more.
MIN_SAMPLE = _min = 6
# A pattern that describes almost every subject describes nothing. Past this
# share of the population it is the baseline, not a pattern.
MAX_COVERAGE = 0.60
# ...and one that almost never fires cannot be measured either.
MIN_COVERAGE = 0.005
# How much better than the baseline a pattern has to be before the difference
# is worth a word. A lift of 1.0 is "exactly average".
MIN_LIFT = 1.25
# A pattern nobody has seen for this long stops being described in the
# present tense.
STALE_AFTER_S = 30 * 86400
RETIRE_AFTER_S = 90 * 86400
# Two patterns whose observation sets overlap by more than this are the same
# pattern wearing two names, and the narrower one is kept.
MAX_OVERLAP = 0.85
# The share of observations held back from discovery, to measure on.
HOLDOUT_FRACTION = 0.30
# A holdout with fewer than this many observations cannot validate anything.
MIN_HOLDOUT = 3

# How long after the moment an outcome is read at.
#
# NOT invented here, and not the obvious guess either. `repo.HORIZONS` is the
# vocabulary (5m, 15m, 30m, 1h, 6h, 24h -- there is no 7d), and
# `repo.PASSIVE_HORIZONS` is what an ordinary alert actually SCHEDULES, which
# is only 1h and 24h; the rest are bought per token by tracking, because
# measuring all six was the largest recurring provider cost the bot had. So
# the default is the one horizon almost every alert really has, and asking
# for any other means measuring over whichever subset happened to be tracked
# -- which is a different population, not a longer view of the same one.
MEASURED_HORIZONS = ("1h", "24h")
DEFAULT_HORIZON = "24h"

# ----------------------------------------------------------- outcome states --
#
# MATURITY IS NOT A RESULT. A signal twenty minutes old cannot have a 24-hour
# outcome, and recording that as a failure would train a model that everything
# recent is bad -- which is the most confident wrong answer available, because
# recency correlates with everything.
MATURE = "MATURE"                 # the window closed and it was read
NOT_MATURE = "NOT_MATURE"         # the window has not closed yet
PARTIAL = "PARTIAL"               # the window closed; only some of it was read
OUTCOME_STATES = (MATURE, NOT_MATURE, PARTIAL, UNAVAILABLE, NOT_COMPUTED)

OUTCOME_MEANING = {
    MATURE: "the horizon elapsed and the market was read",
    NOT_MATURE: "the horizon has not elapsed yet; this is not a result",
    PARTIAL: "the horizon elapsed but only part of the reading was available",
    UNAVAILABLE: "the horizon elapsed and nothing would quote the token",
    NOT_COMPUTED: "no measurement has been attempted",
}


def horizon_seconds(name: str):
    """How long a horizon is, from the owner. None for a name it does not know."""
    try:
        from data.repo import HORIZONS as _h
        for label, secs in _h:
            if label == name:
                return int(secs)
    except Exception:                                            # noqa: BLE001
        pass
    return None


def maturity(horizon: str, reference_ts, now: int, *, attempted: bool,
             readable: bool) -> str:
    """What state an outcome is in, told apart from what it says.

    Three different things a missing number can mean, and they are not
    interchangeable:

    * NOT_MATURE -- the window has not closed. No result exists yet, and
      reading one would be inventing it.
    * UNAVAILABLE -- the window closed, a measurement WAS attempted, and
      nothing would quote the token. That is a fact about coverage, and it
      correlates with the outcome (a token nobody will quote often stopped
      being worth quoting), so it must stay visible rather than dropping out.
    * NOT_COMPUTED -- nobody has tried.

    `reference_ts` is when the clock started -- the alert's own trigger time,
    never the horizon row's due stamp, which `repo.schedule_horizons` computes
    from when it was SCHEDULED rather than from the alert.
    """
    secs = horizon_seconds(horizon)
    elapsed = (int(now) - int(reference_ts)) if reference_ts else None
    if secs is not None and elapsed is not None and elapsed < secs:
        return NOT_MATURE
    if not attempted:
        return NOT_COMPUTED
    return MATURE if readable else UNAVAILABLE


def horizons():
    """The horizon vocabulary, read from its owner rather than copied."""
    try:
        from data.repo import HORIZONS as _h
        return tuple(name for name, _secs in _h)
    except Exception:                                            # noqa: BLE001
        return MEASURED_HORIZONS


# ------------------------------------------------------------ archetypes --
#
# Behavioural traits, not identities. A wallet may carry several and most
# carry none: the point of a trait is that it distinguishes, and a label
# everything has does not. Every one of these is assigned from a measured
# threshold against the population, never from a name or a provider's word.
A_EARLY_BUYER = "EARLY_BUYER"
A_PROFIT_TAKER = "PROFIT_TAKER"
A_REACTIVATOR = "DORMANT_REACTIVATOR"
A_ACCUMULATOR = "LARGE_ACCUMULATOR"
A_MOMENTUM = "MOMENTUM_CHASER"
A_FAST_EXIT = "FAST_EXITER"
A_LONG_HOLD = "LONG_HOLDER"
A_FOLLOWER = "FOLLOWER"
A_LEADER = "LEADER"
A_BOT_LIKE = "BOT_LIKE"
A_MM_LIKE = "MARKET_MAKER_LIKE"
WALLET_ARCHETYPES = (A_EARLY_BUYER, A_PROFIT_TAKER, A_REACTIVATOR,
                     A_ACCUMULATOR, A_MOMENTUM, A_FAST_EXIT, A_LONG_HOLD,
                     A_FOLLOWER, A_LEADER, A_BOT_LIKE, A_MM_LIKE)

T_FAST_LAUNCH = "FAST_LAUNCH"
T_SLOW_ACCUMULATION = "SLOW_ACCUMULATION"
T_EARLY_WHALE = "EARLY_WHALE"
T_EARLY_FRESHIE = "EARLY_FRESHIE"
T_CLUSTER_DRIVEN = "CLUSTER_DRIVEN"
T_LIQUIDITY_GROWING = "LIQUIDITY_GROWING"
T_LIQUIDITY_UNSTABLE = "LIQUIDITY_UNSTABLE"
TOKEN_ARCHETYPES = (T_FAST_LAUNCH, T_SLOW_ACCUMULATION, T_EARLY_WHALE,
                    T_EARLY_FRESHIE, T_CLUSTER_DRIVEN, T_LIQUIDITY_GROWING,
                    T_LIQUIDITY_UNSTABLE)

#: RETIRED with the deployment pipeline: no measurer produces these and
#: `archetypes` no longer grants them. Kept because `entity_archetypes`
#: rows already carry the words, and a vocabulary that drops one makes a
#: stored row unreadable.
D_FREQUENT = "FREQUENT_DEPLOYER"
D_REACTIVATED = "REACTIVATED_DEPLOYER"
D_SERIAL_FUNDER = "REPEATED_FUNDING_TOPOLOGY"
D_WALLET_REUSE = "WALLET_REUSE"
D_STEADY_CADENCE = "STEADY_CADENCE"
DEPLOYER_ARCHETYPES = (D_FREQUENT, D_REACTIVATED, D_SERIAL_FUNDER,
                       D_WALLET_REUSE, D_STEADY_CADENCE)

ARCHETYPES = WALLET_ARCHETYPES + TOKEN_ARCHETYPES + DEPLOYER_ARCHETYPES
ARCHETYPES_FOR = {
    E_WALLET: WALLET_ARCHETYPES,
    E_TOKEN: TOKEN_ARCHETYPES,
    E_DEPLOYER: DEPLOYER_ARCHETYPES,
}

# An archetype needs this much of the entity's own record before it is a
# trait rather than a first impression.
MIN_ARCHETYPE_SAMPLE = 8


# ------------------------------------------------------------- anomalies --
#
# UNUSUAL, and nothing more. An anomaly is not a finding and never a verdict:
# the brief is explicit that anomaly means unusual and the investigation
# decides why. The kinds are named after what deviated, not after what it
# might mean.
AN_SIZE = "POSITION_SIZE"
AN_TIMING = "ENTRY_TIMING"
AN_CADENCE = "ACTIVITY_CADENCE"
AN_HOLD = "HOLDING_PERIOD"
AN_SYNCHRONY = "SYNCHRONISED_ENTRY"
ANOMALY_KINDS = (AN_SIZE, AN_TIMING, AN_CADENCE, AN_HOLD, AN_SYNCHRONY)

# An entity needs this much of its own history before a departure from it
# means anything. Below it the answer is INSUFFICIENT_DATA, never "normal".
MIN_BASELINE_SAMPLE = 8
# How many robust deviations from its own median counts as unusual. Median
# and MAD rather than mean and standard deviation, because one $400,000 buy
# in a wallet's record moves a mean enough to hide itself.
DEVIATION_SIGMA = 4.0


def is_family(f) -> bool:
    return f in FAMILIES


def is_entity(e) -> bool:
    return e in ENTITIES


# ------------------------------------------------------------- the keys --

def _fp(*parts) -> str:
    raw = "|".join("" if p is None else str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def pattern_key(family: str, entity_type: str, chain: str | None,
                predicates) -> str:
    """A stable id for WHAT THE PATTERN SAYS, not for when it was found.

    Built from the sorted predicate set, so the same combination discovered
    again next week updates the same pattern rather than creating a rival with
    a different id. The chain is part of it because the same combination on
    two chains is two findings: Solana's launch rhythm is not Base's, and
    merging them would average away both.
    """
    names = sorted({str(p) for p in (predicates or []) if p})
    return _fp(family, entity_type, (chain or "any"), ",".join(names))


def observation_key(pattern_key_: str, entity_id: str, as_of: int) -> str:
    """One observation per pattern per entity per moment.

    `as_of` is in the key deliberately: the same wallet matching the same
    pattern on two different days is two observations, and collapsing them
    would undercount a pattern that keeps happening -- which is exactly the
    thing a pattern is supposed to measure.
    """
    return _fp(pattern_key_, entity_id, int(as_of or 0))


# ---------------------------------------------------------- the arithmetic --

def rate(positive, total):
    """A share, or None when there is nothing to take a share of.

    Zero observations is not a rate of zero. This returns None and every
    caller carries it through as unknown, because a pattern with no
    observations rendering as "0% success" reads as a measured failure.
    """
    try:
        total = int(total)
        if total <= 0:
            return None
        return max(0.0, min(1.0, float(positive) / total))
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def lift(pattern_rate, baseline_rate):
    """How many times better than the baseline, or None.

    A baseline of zero has no lift -- dividing by it would report infinity
    for a pattern that got lucky once. That is reported as unknown rather
    than as the largest number in the table.
    """
    try:
        p, b = float(pattern_rate), float(baseline_rate)
    except (TypeError, ValueError):
        return None
    if b <= 0 or p != p or b != b:
        return None
    return round(p / b, 3)


def coverage(observations, population):
    """What share of the population this pattern touches."""
    return rate(observations, population)


def quality_of(sample, holdout_sample=0, lift_value=None,
               coverage_value=None) -> str:
    """The evidence band, measured rather than asserted.

    The bands are deliberately hard to reach. Most mined patterns are
    coincidence, and a layer that calls its own output HIGH by default is a
    layer nobody can use -- the whole value of publishing a quality is that
    LOW and INSUFFICIENT are the common answers.
    """
    try:
        n = int(sample or 0)
        h = int(holdout_sample or 0)
    except (TypeError, ValueError):
        return INSUFFICIENT
    if n < MIN_SAMPLE:
        return INSUFFICIENT
    if coverage_value is not None and (coverage_value > MAX_COVERAGE
                                       or coverage_value < MIN_COVERAGE):
        # It describes nearly everything, or nearly nothing. Either way the
        # rate is not about the pattern.
        return LOW
    strong = lift_value is not None and lift_value >= MIN_LIFT
    if n >= 40 and h >= MIN_HOLDOUT and strong:
        return HIGH
    if n >= 15 and strong:
        return MEDIUM
    return LOW


def engine_enabled() -> bool:
    """Whether the pattern worker may run at all.

    Separate from `AUTONOMOUS_ENGINE`: the watchers finding events and the
    research layer mining them are different amounts of work and different
    amounts of risk, and an operator must be able to stop the second without
    stopping the first.
    """
    # DEFAULT OFF, with the engine it mines. See `autonomous/contract.py`.
    return (os.environ.get("AUTONOMOUS_PATTERNS") or "0").strip() not in (
        "0", "off", "false", "no")


def _int_env(name: str, default: int) -> int:
    try:
        v = int((os.environ.get(name) or "").strip())
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default
