"""The vocabulary of the learning layer. Nothing here queries anything.

One module owns every word this package uses, for the same reason
`autonomous/patterns/contract.py` does: a state spelled two ways is a state
nobody can count, and a threshold defined twice is a threshold that drifts.

**This layer decides nothing.** It builds training examples out of what the
bot already recorded and measures what happened afterwards. No model here may
change an alert, and no code path in this package is reachable from the
watcher. That is not a policy, it is an import boundary: `audit/` imports
nothing from here, and nothing here is called from the alert path.
"""
from __future__ import annotations

# --------------------------------------------------------------- versions --
#
# Two versions, and they are NOT the same thing.
#
# FEATURE_SCHEMA_VERSION changes when the MEANING of a feature changes -- a
# new field, a renamed one, a different denominator. An example built under
# one schema cannot be pooled with an example built under another, because
# the model would be reading two different columns as one.
#
# DATASET_VERSION changes when the POPULATION or the eligibility rules
# change. The same features over a different population is a different
# dataset, and comparing a model trained on one against a model trained on
# the other is comparing two experiments.
#
# Both are integers on the row, so a reader can always ask "was this built by
# the code that is running now?" without guessing from a timestamp.
# Bumped to 2 in Phase 5: the optional NANSEN family can now appear on an
# example. §26 -- a dataset built with outside features and one built
# without are not the same dataset, and a version that did not move would
# let the two be compared as though they were.
FEATURE_SCHEMA_VERSION = 2
DATASET_VERSION = 1

# ------------------------------------------------------------ data states --
#
# The five words this repo already uses for "what do we actually know". They
# are not interchangeable and the distinction is the whole point of the
# layer: a model trained on a store that turned UNKNOWN into 0 has learned
# the shape of this bot's coverage gaps and nothing else.
AVAILABLE = "AVAILABLE"
PARTIAL = "PARTIAL"
INSUFFICIENT = "INSUFFICIENT"
UNKNOWN = "UNKNOWN"
UNAVAILABLE = "UNAVAILABLE"

DATA_STATES = (AVAILABLE, PARTIAL, INSUFFICIENT, UNKNOWN, UNAVAILABLE)

DATA_STATE_MEANING = {
    AVAILABLE: "the data needed was there and the feature was computed",
    PARTIAL: "some of the inputs were there; the figure is built on fewer "
             "than it wanted and says so",
    INSUFFICIENT: "there was data, and not enough of it to mean anything",
    UNKNOWN: "nothing is recorded either way -- not an absence of the thing, "
             "an absence of the record",
    UNAVAILABLE: "it was looked for, it was not there, and that is itself a "
                 "fact about coverage rather than a missing row",
}

# ------------------------------------------------------------- the clocks --
#
# Nine different times an example can be stamped with, and conflating any two
# of them is how a dataset starts predicting the past.
#
# The two that matter most sit at the top. `chain_ts` is when the chain did
# it; `observed_ts` is when THIS BOT learned it. On a backfilled row they are
# months apart, and a feature measured "as of" chain time on such a row is
# lookahead wearing a timestamp -- the bot did not know it then.
T_CHAIN = "chain_ts"
T_OBSERVED = "observed_ts"
T_PROCESSED = "processed_ts"
T_INVESTIGATED = "investigated_ts"
T_DECIDED = "decided_ts"
T_ALERTED = "alerted_ts"
T_FEATURE = "feature_ts"
T_OUTCOME = "outcome_ts"
T_MATURED = "matured_ts"

CLOCKS = (T_CHAIN, T_OBSERVED, T_PROCESSED, T_INVESTIGATED, T_DECIDED,
          T_ALERTED, T_FEATURE, T_OUTCOME, T_MATURED)

CLOCK_MEANING = {
    T_CHAIN: "when the chain produced it",
    T_OBSERVED: "when RayTrack first stored it",
    T_PROCESSED: "when RayTrack handled it",
    T_INVESTIGATED: "when an investigation was opened on it",
    T_DECIDED: "when a verdict was reached",
    T_ALERTED: "when a card was sent",
    T_FEATURE: "the cutoff the features were built at -- T0",
    T_OUTCOME: "when an outcome was last measured",
    T_MATURED: "when the longest horizon closed",
}

# --------------------------------------------------- the two as-of worlds --
#
# "What existed on chain at T0" and "what RayTrack knew at T0" are different
# questions with different answers, and the gap between them is every row
# that arrived by backfill. A dataset that collapses them trains on knowledge
# the bot did not have.
#
# MARKET is honest about the chain and dishonest about the bot. KNOWLEDGE is
# the one a model meant to run live must be trained on. Every snapshot names
# which it used, and the two are never pooled.
AS_OF_MARKET = "MARKET"
AS_OF_KNOWLEDGE = "KNOWLEDGE"
AS_OF_WORLDS = (AS_OF_MARKET, AS_OF_KNOWLEDGE)

AS_OF_MEANING = {
    AS_OF_MARKET: "bounded by chain time: what had happened on chain by T0, "
                  "whether or not this bot had seen it",
    AS_OF_KNOWLEDGE: "bounded by observation time: only what this bot had "
                     "actually stored by T0. The one a live model could have "
                     "read",
}

DEFAULT_WORLD = AS_OF_KNOWLEDGE

# ------------------------------------------------------------- eligibility --
#
# Why an example is or is not usable for training. NONE OF THESE IS AN
# OUTCOME. An excluded wallet did not do badly; a filtered observation did not
# lose money; an immature horizon has not failed. Treating an exclusion
# reason as a negative label is the most attractive mistake available in this
# whole package, so the reasons live apart from the outcomes and a test
# asserts that no eligibility word appears in the outcome vocabulary.
ELIGIBLE = "ELIGIBLE"
INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
INSUFFICIENT_OUTCOME = "INSUFFICIENT_OUTCOME"
NOT_MATURE = "NOT_MATURE"
DATA_CONFLICT = "DATA_CONFLICT"
ELIG_UNAVAILABLE = "UNAVAILABLE"
EXCLUDED_SERVICE = "EXCLUDED_SERVICE"
EXCLUDED_BOT = "EXCLUDED_BOT"
EXCLUDED_INFRA = "EXCLUDED_INFRA"
DUPLICATE = "DUPLICATE"
INVALID_REFERENCE = "INVALID_REFERENCE"

ELIGIBILITY = (ELIGIBLE, INSUFFICIENT_HISTORY, INSUFFICIENT_OUTCOME,
               NOT_MATURE, DATA_CONFLICT, ELIG_UNAVAILABLE, EXCLUDED_SERVICE,
               EXCLUDED_BOT, EXCLUDED_INFRA, DUPLICATE, INVALID_REFERENCE)

ELIGIBILITY_MEANING = {
    ELIGIBLE: "usable as a training example",
    INSUFFICIENT_HISTORY: "too little was known at T0 to describe it",
    INSUFFICIENT_OUTCOME: "the horizons elapsed and nothing could be measured",
    NOT_MATURE: "the horizons have not elapsed yet. Not a failure -- a wait",
    DATA_CONFLICT: "two sources disagreed about the same fact",
    ELIG_UNAVAILABLE: "the reference row could not be read",
    EXCLUDED_SERVICE: "the subject is an exchange or a named service, which "
                      "is not a trader and must not be scored as one",
    EXCLUDED_BOT: "the subject behaves like software, measured -- not a "
                  "verdict about the person behind it",
    EXCLUDED_INFRA: "the subject is a router, a pool or a program",
    DUPLICATE: "the same moment is already in the dataset",
    INVALID_REFERENCE: "the timestamps do not form a usable ordering",
}

# Exclusions are a SET, so the one question that matters -- "is this row's
# state an exclusion rather than a result?" -- is answered in one place.
EXCLUSIONS = frozenset({EXCLUDED_SERVICE, EXCLUDED_BOT, EXCLUDED_INFRA})
NOT_YET = frozenset({NOT_MATURE})

# ------------------------------------------------------------- maturity ----
#
# The same five words the pattern layer uses, spelled here rather than
# imported from it.
#
# Importing would be the DRY choice and it would make this package
# load-bearing for that one at process start, which the architecture
# guarantee forbids and an isolation test enforces. So they are declared
# twice and `test_the_two_maturity_vocabularies_have_not_drifted` asserts
# they are identical -- the test is the single place that decides they
# agree, which is the same shape as "one function both callers read" with
# an import boundary in the way.
MATURE = "MATURE"
M_NOT_MATURE = "NOT_MATURE"
M_PARTIAL = "PARTIAL"
M_UNAVAILABLE = "UNAVAILABLE"
NOT_COMPUTED = "NOT_COMPUTED"

MATURITY_STATES = (MATURE, M_NOT_MATURE, M_PARTIAL, M_UNAVAILABLE,
                   NOT_COMPUTED)

MATURITY_MEANING = {
    MATURE: "the horizon elapsed and the market was read",
    M_NOT_MATURE: "the horizon has not elapsed yet; this is not a result",
    M_PARTIAL: "the horizon elapsed but only part of the reading was "
               "available",
    M_UNAVAILABLE: "the horizon elapsed and nothing would quote the token",
    NOT_COMPUTED: "no measurement has been attempted",
}

# ------------------------------------------------------------- horizons ----
#
# Eight, where the alert ledger schedules two.
#
# They cost nothing, and that is the design: the outcome engine NEVER buys a
# market read. It measures against readings this bot already stored while
# doing its ordinary work, so 3d and 7d are free where a reading happens to
# exist and honestly UNAVAILABLE where one does not. Adding them to
# `repo.HORIZONS` instead would have changed what every alert schedules,
# which is a provider bill, not a dataset.
HORIZONS: tuple[tuple[str, int], ...] = (
    ("5m", 300), ("15m", 900), ("30m", 1800), ("1h", 3600),
    ("6h", 21600), ("24h", 86400), ("3d", 259200), ("7d", 604800),
)

HORIZON_SECONDS = dict(HORIZONS)


def horizon_seconds(name: str):
    """Seconds for a horizon name, or None for one nobody defined."""
    return HORIZON_SECONDS.get(str(name or ""))


def tolerance_for(horizon: str) -> int:
    """How far from the horizon a reading may land and still answer for it.

    A quarter of the window, never under five minutes. This exists because
    the stored market series is opportunistic -- readings are written when
    the bot happened to look, not on a schedule -- so demanding an exact
    stamp would make every horizon UNAVAILABLE, and accepting any reading at
    all would let a reading taken four hours early answer for 24h.
    """
    secs = horizon_seconds(horizon) or 0
    return max(300, int(secs * 0.25))


# ------------------------------------------------------ outcome families ---
#
# Several targets, never one. A single "RayTrack score" is the thing this
# layer exists NOT to build: price, liquidity, the wallet's own behaviour and
# whether a signal was corroborated are four different questions, and a model
# that answers them with one number has answered none of them.
O_PRICE = "PRICE"
O_MCAP = "MCAP"
O_LIQUIDITY = "LIQUIDITY"
O_POSITION = "POSITION"
O_SIGNAL = "SIGNAL"
O_WALLET = "WALLET"

OUTCOME_FAMILIES = (O_PRICE, O_MCAP, O_LIQUIDITY, O_POSITION, O_SIGNAL,
                    O_WALLET)

# Every metric names its formula, its denominator and where the numbers come
# from. "Why does this say 0.37?" has to have an answer, and an answer that
# lives in a docstring somebody has to find is not one.
METRICS = {
    "forward_return_pct": {
        "family": O_PRICE,
        "formula": "100 * (price_at_horizon / price_at_reference - 1)",
        "denominator": "the reference price recorded AT T0 -- the event "
                       "row's own stored price, or the alert's trigger "
                       "price. Never a price looked up later",
        "source": "prices / token_performance_snapshots / alert_performance",
    },
    "max_favorable_pct": {
        "family": O_PRICE,
        "formula": "100 * (max price strictly after T0 and within the "
                   "horizon / reference price - 1)",
        "denominator": "the reference price at T0",
        "source": "prices / token_performance_snapshots",
    },
    "max_adverse_pct": {
        "family": O_PRICE,
        "formula": "100 * (min price strictly after T0 and within the "
                   "horizon / reference price - 1)",
        "denominator": "the reference price at T0",
        "source": "prices / token_performance_snapshots",
    },
    "forward_mcap_pct": {
        "family": O_MCAP,
        "formula": "100 * (mcap_at_horizon / mcap_at_reference - 1)",
        "denominator": "the market cap recorded at T0",
        "source": "token_performance_snapshots",
    },
    "forward_liquidity_pct": {
        "family": O_LIQUIDITY,
        "formula": "100 * (liquidity_at_horizon / liquidity_at_reference - 1)",
        "denominator": "the liquidity recorded at T0",
        "source": "token_performance_snapshots",
    },
    "liquidity_survived": {
        "family": O_LIQUIDITY,
        "formula": "1 when liquidity at the horizon is at least half of the "
                   "reference, 0 when it is not",
        "denominator": "the liquidity recorded at T0",
        "source": "token_performance_snapshots",
    },
    "position_continued": {
        "family": O_POSITION,
        "formula": "1 when the wallet bought more of this token strictly "
                   "after T0 and within the horizon without selling first",
        "denominator": "trades by this wallet on this token in the window",
        "source": "trades",
    },
    "position_exited": {
        "family": O_POSITION,
        "formula": "1 when the wallet sold this token strictly after T0 and "
                   "within the horizon",
        "denominator": "trades by this wallet on this token in the window",
        "source": "trades",
    },
    "signal_corroborated": {
        "family": O_SIGNAL,
        "formula": "1 when at least one OTHER wallet the bot tracks bought "
                   "the same token strictly after T0 and within the horizon",
        "denominator": "distinct other wallets with a recorded buy in the "
                       "window",
        "source": "trades",
    },
    "wallet_realised_usd": {
        "family": O_WALLET,
        "formula": "realised profit and loss booked by this wallet on this "
                   "token, from sells strictly after T0 and within the "
                   "horizon, against the average cost at the moment of each "
                   "sale",
        "denominator": "priced sells only; an unpriced sell removes its "
                       "basis from the bag and is reported, never counted "
                       "as profit",
        "source": "trades, replayed by intel/positions.py",
    },
}


def metric_names(family: str | None = None) -> tuple:
    if not family:
        return tuple(METRICS)
    return tuple(k for k, v in METRICS.items() if v["family"] == family)


# --------------------------------------------------------- feature families --
F_WALLET = "WALLET"
F_TOKEN = "TOKEN"
F_DEPLOYER = "DEPLOYER"
F_FUNDING = "FUNDING"
F_CLUSTER = "CLUSTER"
F_SIGNAL = "SIGNAL"
# OPTIONAL and from OUTSIDE (Phase 5). Kept as its own family rather than
# folded into TOKEN or WALLET so a reader can always answer "was this
# example built with outside data" by looking at one key -- and so a model
# fitted with it and one fitted without it are visibly different datasets.
# With the layer off, the family is present and UNAVAILABLE, never absent:
# an absent family looks like a family nobody asked for.
F_NANSEN = "NANSEN"

FEATURE_FAMILIES = (F_WALLET, F_TOKEN, F_DEPLOYER, F_FUNDING, F_CLUSTER,
                    F_SIGNAL, F_NANSEN)

# ---------------------------------------------------------- entity types ---
E_WALLET = "wallet"
E_TOKEN = "token"
E_DEPLOYER = "deployer"
E_CLUSTER = "cluster"
ENTITY_TYPES = (E_WALLET, E_TOKEN, E_DEPLOYER, E_CLUSTER)

# ------------------------------------------------------------- the splits --
TRAIN = "TRAIN"
VALIDATION = "VALIDATION"
HOLDOUT = "HOLDOUT"
SPLITS = (TRAIN, VALIDATION, HOLDOUT)

SPLIT_TIME = "TIME"
SPLIT_ENTITY = "ENTITY"
SPLIT_COMBINED = "COMBINED"
SPLIT_METHODS = (SPLIT_TIME, SPLIT_ENTITY, SPLIT_COMBINED)

# A third of entities are held out, and the last fifth of TIME is held out.
# Fixed constants rather than arguments with defaults, because a split whose
# shape moves between two runs is not a split.
ENTITY_HOLDOUT_PCT = 30
ENTITY_VALIDATION_PCT = 15
TIME_HOLDOUT_FRACTION = 0.20
TIME_VALIDATION_FRACTION = 0.15

# ------------------------------------------------------------ the models ---
#
# Four states and no ACTIVE. That is not an oversight: there is nothing in
# this repository that reads a model's output to decide anything, and this
# phase does not add one. A model here is a measurement of the dataset, not
# a participant in the bot.
CANDIDATE = "CANDIDATE"
SHADOW = "SHADOW"
VALIDATED = "VALIDATED"
RETIRED = "RETIRED"
MODEL_STATUSES = (CANDIDATE, SHADOW, VALIDATED, RETIRED)

MODEL_STATUS_MEANING = {
    CANDIDATE: "fitted, not yet evaluated out of sample",
    SHADOW: "predicting into a log nothing reads. Influences nothing",
    VALIDATED: "held up on a holdout it was never fitted to. Still "
               "influences nothing",
    RETIRED: "kept as a record",
}

# What it would take before any of this could be believed, written down now
# rather than argued about later.
PROMOTION_RULE = (
    "No model in this layer may influence an alert. There is no ACTIVE "
    "state and nothing reads a prediction. Before that could change a model "
    "would need: a holdout split by ENTITY and by TIME, a sample large "
    "enough to matter on both sides, calibration measured rather than "
    "assumed, and a population that is not the alert ledger alone -- because "
    "the alert ledger contains only buys a judge already passed, and a model "
    "fitted to it has learned that judge, not the market."
)

MINIMUM_TRAIN = 200
MINIMUM_VALIDATION = 50
MINIMUM_HOLDOUT = 50
MINIMUM_POSITIVE = 20

INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


def enough_to_train(train: int, validation: int, holdout: int,
                    positives: int) -> tuple[bool, str]:
    """Whether a fit is worth attempting, and the sentence saying why not.

    Refusing loudly is the point. A model fitted to forty examples produces
    a number that looks exactly like a model fitted to forty thousand, and
    the only thing that tells them apart is a rule that declined to fit the
    first one.
    """
    if int(train) < MINIMUM_TRAIN:
        return False, (f"{train} training examples, under the {MINIMUM_TRAIN} "
                       f"this layer will fit on")
    if int(positives) < MINIMUM_POSITIVE:
        return False, (f"{positives} positive examples, under the "
                       f"{MINIMUM_POSITIVE} needed for a rate to mean "
                       f"anything")
    # BOTH classes, and this guard was added because its absence produced a
    # model with an F1 of 1.00. Every example of `wallet_holds_24h` was
    # positive -- the fixture's wallets never sold inside a day -- so the fit
    # succeeded, scored perfectly on all three splits, and had learned the
    # word "yes". ROC-AUC was correctly None, which is the only thing that
    # gave it away, and a reader looking at F1 first would not have noticed.
    negatives = int(train) - int(positives)
    if negatives < MINIMUM_POSITIVE:
        return False, (f"{negatives} negative examples against "
                       f"{positives} positive, under the {MINIMUM_POSITIVE} "
                       f"needed. A target with one class is not a target: "
                       f"predicting the constant scores perfectly and means "
                       f"nothing")
    if int(validation) < MINIMUM_VALIDATION:
        return False, (f"{validation} validation examples, under "
                       f"{MINIMUM_VALIDATION}")
    if int(holdout) < MINIMUM_HOLDOUT:
        return False, (f"{holdout} holdout examples, under {MINIMUM_HOLDOUT}")
    return True, ""


# ------------------------------------------------------------ evaluation ---
EVAL_CLASSIFICATION = "CLASSIFICATION"
EVAL_REGRESSION = "REGRESSION"

# ------------------------------------------------------------ the switch ---
#
# Off by default is wrong here and on by default is wrong too. The engine
# flag is the precedent: the layer runs, and one environment variable stops
# it without stopping anything else.
import os                                                         # noqa: E402


def enabled() -> bool:
    """`LEARNING=0` stops the worker without stopping the engine."""
    return (os.getenv("LEARNING", "") or "").strip().lower() not in (
        "0", "off", "false", "no")


NOTE = (
    "a training example is a record of what this bot knew at one moment and "
    "what happened afterwards. It is not a prediction, nothing here changes "
    "an alert, and no model in this layer has an ACTIVE state to be put into"
)
