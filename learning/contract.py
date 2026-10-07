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
FEATURE_SCHEMA_VERSION = 3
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
# There is no DEPLOYER family. Every metric in it was read from the
# `deployments` table, which went with the deployment-tracking subsystem;
# a family that can no longer be computed is removed rather than left
# reporting UNAVAILABLE for ever.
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

FEATURE_FAMILIES = (F_WALLET, F_TOKEN, F_FUNDING, F_CLUSTER,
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
# Eight states, and the safety property is no longer "the word ACTIVE does
# not exist".
#
# It was, for three releases, and that was the right answer while there was
# no lifecycle to put a model through. The trouble with a safety property
# made of an absent word is that it cannot survive the feature that needs
# the word: the only way to add a promotion gate was to delete the guard,
# and a guard deleted to ship a feature protects nothing.
#
# So the property moved down a level and got harder. ACTIVE exists, and
# reaching it requires an OPERATOR -- not a worker, not a route, not a
# model, not a drift detector. And ACTIVE alone still changes nothing about
# an alert, because ACTIVE is qualified by a STAGE and the only stage this
# phase can reach is ACTIVE_SHADOW. `no_alert_path()` is what a test asserts
# now, and unlike a missing constant it keeps being true as the vocabulary
# grows.
CANDIDATE = "CANDIDATE"
VALIDATING = "VALIDATING"
SHADOW = "SHADOW"
VALIDATED = "VALIDATED"
PROMOTION_PENDING = "PROMOTION_PENDING"
ACTIVE = "ACTIVE"
RETIRED = "RETIRED"
REJECTED = "REJECTED"
MODEL_STATUSES = (CANDIDATE, VALIDATING, SHADOW, VALIDATED,
                  PROMOTION_PENDING, ACTIVE, RETIRED, REJECTED)

MODEL_STATUS_MEANING = {
    CANDIDATE: "fitted, not yet evaluated out of sample",
    VALIDATING: "being measured on the three holdouts. Not yet a result",
    SHADOW: "predicting into a log nothing reads. Influences nothing",
    VALIDATED: "held up on a holdout it was never fitted to. Still "
               "influences nothing",
    PROMOTION_PENDING: "every gate passed and it is waiting for a person. "
                       "Waiting is not approval and it expires into nothing",
    ACTIVE: "approved by an operator, at a STAGE. In this phase the only "
            "reachable stage is ACTIVE_SHADOW, which no alert reads",
    RETIRED: "kept as a record. Its predictions stay attributed to it",
    REJECTED: "a person said no. It does not come back by being retrained; "
              "a new candidate is a new model",
}

# Terminal in the sense that the lifecycle will not move them on its own. An
# operator can still retire an ACTIVE model, but nothing automatic may take
# a REJECTED one anywhere at all.
TERMINAL_STATUSES = frozenset({REJECTED, RETIRED})

# Which moves are legal, copying `autonomous/patterns/ledger.TRANSITIONS`
# because that design has already been through a phase of use.
#
# A permissive setter is a promotion gate with a door beside it. Before this
# table existed the only thing stopping a caller writing ACTIVE was that the
# word was missing from a tuple, and the moment Phase 7 needed the word that
# protection evaporated -- so the table is the replacement, and it says what
# may follow what rather than which words exist.
#
# Note what CANNOT be reached from anywhere: PROMOTION_PENDING and ACTIVE
# appear as destinations here, and `models.set_status` refuses both
# regardless. They are written only by `learning/promotion.py`, which
# demands an operator's name to be called at all. The table describes the
# lifecycle; the refusal decides who may drive it.
MODEL_TRANSITIONS = {
    CANDIDATE: (VALIDATING, SHADOW, REJECTED, RETIRED),
    VALIDATING: (SHADOW, VALIDATED, CANDIDATE, REJECTED, RETIRED),
    # Back to SHADOW is legal from VALIDATING for the same reason the
    # pattern ledger allows CANDIDATE back: validation finding too little
    # held-back evidence is a wait, not a failure.
    SHADOW: (VALIDATING, VALIDATED, REJECTED, RETIRED),
    # VALIDATING again is legal: a model is re-measured when a newer
    # dataset version exists, and a re-measurement that found less is a
    # result rather than a reason to refuse the move.
    VALIDATED: (PROMOTION_PENDING, VALIDATING, SHADOW, REJECTED, RETIRED),
    # Waiting is not approval, and it expires back to where it came from
    # rather than forward. A pending request that quietly became an approval
    # because nobody looked would be the worst failure available here.
    PROMOTION_PENDING: (ACTIVE, VALIDATED, REJECTED, RETIRED),
    ACTIVE: (RETIRED, REJECTED),
    RETIRED: (),
    # A rejected model does not come back by being retrained. A new
    # candidate is a new model, with its own version and its own lineage.
    REJECTED: (),
}

# ------------------------------------------------------------ the stages ---
#
# The second wall, and the one that actually matters.
#
# ACTIVE_SHADOW and ACTIVE_PRODUCTION are not two degrees of the same thing.
# The first says a model may be READ -- by a page
# showing evidence -- and the second says it may CHANGE WHAT THE BOT SENDS.
# Collapsing them would mean the operator's one approval carried both
# decisions, and the second one is the one that costs somebody a phone
# buzzing at 3am about a token a logistic regression liked.
#
# ACTIVE_PRODUCTION is unreachable in this phase. Not "off by default":
# `promote()` refuses the stage outright, and the refusal is a test.
ACTIVE_SHADOW = "ACTIVE_SHADOW"
ACTIVE_PRODUCTION = "ACTIVE_PRODUCTION"
STAGES = (ACTIVE_SHADOW, ACTIVE_PRODUCTION)

STAGE_MEANING = {
    ACTIVE_SHADOW: "the system may read this model: a page "
                   "may cite it as attributed evidence, a page may show what "
                   "it said. No alert threshold moves, no card changes, no "
                   "message is sent because of it",
    ACTIVE_PRODUCTION: "the model would be allowed to change what the bot "
                       "sends. NOT REACHABLE IN THIS PHASE -- it needs a "
                       "separate authorisation and its own regression pass, "
                       "and neither exists yet",
}

# What it would take before any of this could be believed, written down now
# rather than argued about later. The list did not get shorter when the
# lifecycle arrived; it got enforced.
PROMOTION_RULE = (
    "No model in this layer may influence an alert. A model reaches ACTIVE "
    "only through an explicit operator approval -- no worker, no route and "
    "no model may promote one -- and an ACTIVE model is ACTIVE_SHADOW, "
    "which nothing on the alert path reads. Before ACTIVE_PRODUCTION could "
    "ever be reached a model would need: a holdout split by ENTITY and by "
    "TIME, a sample large enough to matter on both sides, calibration "
    "measured rather than assumed, and a population that is not the alert "
    "ledger alone -- because the alert ledger contains only buys a judge "
    "already passed, and a model fitted to it has learned that judge, not "
    "the market."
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

# =========================================================== the lifecycle ==
#
# Phase 7. Four things kept apart on purpose: DATA, MODEL, EVALUATION,
# PROMOTION. A candidate may exist without being deployed; a deployed model
# may exist without affecting an alert; and an approved model still has to
# pass a stage gate. Every arrow between them is a separate row somebody can
# read afterwards.

# ------------------------------------------------- the outcome contract ----
#
# The third version integer, and it is not the other two.
#
# FEATURE_SCHEMA_VERSION moves when a feature's MEANING changes.
# DATASET_VERSION moves when the POPULATION or eligibility rules change.
# OUTCOME_CONTRACT_VERSION moves when what an OUTCOME means changes -- a
# different maturity rule, a respecified horizon, a new denominator. All
# three are on the dataset row, because "was this built by the code running
# now" has three different answers and a reader given one of them will
# assume the other two.
OUTCOME_CONTRACT_VERSION = 1

# ---------------------------------------------------------- populations ----
#
# Four, never mixed. Each is a different SELECTION, and pooling them hides
# all four at once: an alert is a buy a judge already passed, an event is
# something the engine noticed on its own, a scan is a contract a person
# chose to type, and a case is a row an operator annotated. A model fitted
# across the four has learned the union of four biases and can say which of
# them it is reading about exactly as well as it can say nothing.
P_ALERT = "ALERT"
P_EVENT = "EVENT"
P_SCAN = "SCAN"
P_CASE = "CASE"
POPULATIONS = (P_ALERT, P_EVENT, P_SCAN, P_CASE)

# The `learning_examples.origin` each one selects on. CASE is the odd one:
# there is no `case` origin, because a case is an annotation ABOUT an
# example rather than a way one was created, so it selects through
# `learning_case_links` instead.
POPULATION_ORIGIN = {P_ALERT: "alert", P_EVENT: "event", P_SCAN: "scan"}

POPULATION_MEANING = {
    P_ALERT: "examples built from the alert ledger. Every row is a buy a "
             "judge already passed, so the population is this bot's own "
             "taste, not the market",
    P_EVENT: "examples built from what the autonomous engine noticed by "
             "itself. The least selected of the four and still not the "
             "market",
    P_SCAN: "examples built from contracts a PERSON typed. Selected by "
            "human attention, which is its own strong bias",
    P_CASE: "examples an operator annotated in the Case Lab. The smallest "
            "and the most selected. A case label is an attributed operator "
            "claim, never a measured outcome",
}

# ----------------------------------------------------- dataset readiness ---
READY = "READY"
NOT_READY = "NOT_READY"

# --------------------------------------------------- the promotion gates ---
#
# Configurable, with visible definitions, because §33 is right: a universal
# threshold invented here would be a number with no evidence behind it
# wearing the authority of a constant. What is NOT configurable is that each
# gate states its criterion, its measured value and its verdict -- a gate
# that reports PASS without saying what it measured is the "check that
# cannot fail" this repo has been bitten by twice.
#
# `operator_review` is in the list and can never pass automatically. That is
# deliberate: it means "all gates pass" is never true without a person, so
# there is no arrangement of data that promotes a model by itself.
GATE_PASS = "PASS"
GATE_FAIL = "FAIL"
GATE_NOT_MEASURED = "NOT_MEASURED"

PROMOTION_GATES = {
    "mature_holdout_sample": {
        "criterion": f"at least {MINIMUM_HOLDOUT} examples with a MATURE "
                     f"outcome in the COMBINED holdout",
        "threshold": MINIMUM_HOLDOUT,
        "why": "a metric over forty rows looks exactly like a metric over "
               "forty thousand",
    },
    "time_holdout": {
        "criterion": "the TIME holdout was evaluated and reported a sample",
        "threshold": MINIMUM_HOLDOUT,
        "why": "a model never tested on a later period has not been tested "
               "on the only period it would ever run in",
    },
    "entity_holdout": {
        "criterion": "the ENTITY holdout was evaluated and reported a sample",
        "threshold": MINIMUM_HOLDOUT,
        "why": "without it, a good score may be recognition of wallets "
               "rather than behaviour",
    },
    "combined_holdout": {
        "criterion": "the COMBINED holdout was evaluated and reported a "
                     "sample, with the purge applied",
        "threshold": MINIMUM_HOLDOUT,
        "why": "the only one of the three whose number is evidence about "
               "unseen wallets in an unseen period",
    },
    "no_entity_bleed": {
        "criterion": "no entity appears on both sides of the COMBINED wall",
        "threshold": 0,
        "why": "one entity straddling it is one more than the number that "
               "makes a holdout meaningless",
    },
    "reproducible": {
        "criterion": "the dataset's row hash still matches its frozen "
                     "members, and the fit is deterministic",
        "threshold": None,
        "why": "a model nobody can rebuild is a model nobody can check",
    },
    "baseline_documented": {
        "criterion": "a comparator was fitted on the SAME dataset, target, "
                     "horizon and split, and its holdout metrics are stored",
        "threshold": None,
        "why": "a number with nothing to be better than is not a result. "
               "Note the gate asks that the comparison EXISTS, not that the "
               "candidate won -- whether it won is the operator's reading",
    },
    "calibration_measured": {
        "criterion": "for a probability output, calibration was measured on "
                     "the holdout rather than assumed",
        "threshold": None,
        "why": "an uncalibrated probability is a ranking, and calling it a "
               "likelihood is the single most common way a model lies",
    },
    "shadow_evaluated": {
        "criterion": "at least one MATURED prediction that is genuinely "
                     "OUT OF SAMPLE: a frozen member of this model's own "
                     "dataset, observed strictly after the model's training "
                     "cutoff, whose frozen split is neither TRAIN nor "
                     "VALIDATION, with a matured outcome and a value",
        "threshold": 1,
        "why": "a holdout figure is measured on rows a hash and a date "
               "chose; a shadow figure is a prediction WRITTEN BEFORE the "
               "outcome existed. Until Phase 7.1 this gate counted any "
               "matured prediction, TRAIN rows included -- so it passed for "
               "a model scored on its own training set and read as evidence "
               "of generalisation",
    },
    "coverage_acceptable": {
        "criterion": "the dataset's feature coverage was recorded and no "
                     "family is entirely missing",
        "threshold": None,
        "why": "a model fitted where a whole family was UNKNOWN has learned "
               "the shape of a coverage gap",
    },
    "no_leakage_findings": {
        "criterion": "no critical point-in-time finding is recorded against "
                     "the dataset",
        "threshold": 0,
        "why": "a leak found after promotion is a result that was never a "
               "result",
    },
    "operator_review": {
        "criterion": "a person read the evidence and approved it, by name "
                     "and at a time",
        "threshold": None,
        "why": "THIS GATE CANNOT PASS AUTOMATICALLY. It is the reason no "
               "arrangement of data promotes a model by itself",
    },
}

# ------------------------------------------------- in sample, or not ------
#
# Phase 7.1. The one question a "shadow" figure has to be able to answer:
# WAS THIS ROW USED TO FIT THE MODEL?
#
# It could not, before. `training.shadow_predict` predicts over whatever
# `assemble` returns -- every eligible, matured example with a split, TRAIN
# rows included -- so "shadow evaluated" meant "predictions exist and some
# matured", which is true of a model scored on its own training set. The
# gate read as evidence of generalisation and was evidence of arithmetic.
#
# Five states, and only one of them is evidence. A row is OOS when it is a
# frozen member of THIS model's dataset, its reference time is strictly
# after the moment the model last saw, and its frozen split is neither
# TRAIN nor VALIDATION. Everything else is named rather than dropped,
# because a prediction that cannot count still happened and deleting it
# would lose the record of what the layer used to do.
OOS = "OOS"
IN_SAMPLE = "IN_SAMPLE"
TRAINING = "TRAINING"
OOS_VALIDATION = "VALIDATION"
NOT_ELIGIBLE = "NOT_ELIGIBLE"
OOS_STATES = (OOS, IN_SAMPLE, TRAINING, OOS_VALIDATION, NOT_ELIGIBLE)

OOS_STATE_MEANING = {
    OOS: "a frozen member of this model's dataset, observed strictly after "
         "the last moment the model saw, whose frozen split is neither "
         "TRAIN nor VALIDATION. The only state that is evidence about a "
         "model's behaviour on data it did not fit",
    IN_SAMPLE: "observed at or before the moment the model last saw. Not "
               "necessarily fitted on -- contemporaneous with the fit, "
               "which is close enough to be worthless as evidence",
    TRAINING: "its frozen split is TRAIN. The model was fitted on this row; "
              "scoring it measures memory",
    OOS_VALIDATION: "its frozen split is VALIDATION. Not fitted on, and "
                    "used to choose between fits -- so it is not untouched "
                    "either, and this layer does not call it shadow",
    NOT_ELIGIBLE: "not a frozen member of this model's dataset, or its "
                  "target, horizon or dataset does not match. Nothing can "
                  "be concluded from it about this model",
}

# What the promotion gate counts. One matured OOS prediction is not much and
# the number is deliberately NOT raised here: the threshold was 1 before
# this fix and raising it while fixing the semantics would hide which change
# made a model stop qualifying. It is reported beside the figure instead.
MIN_OOS_SHADOW = 1

NO_OOS = "NO QUALIFYING OUT-OF-SAMPLE SHADOW DATA"


# ---------------------------------------------------------------- drift ----
#
# Drift produces a RECOMMENDATION and never an action. There is no
# RETRAIN_NOW in this vocabulary for the same reason there was no ACTIVE:
# the word would be the whole of the mechanism, and somebody would wire it
# up.
DRIFT_NONE = "NONE"
DRIFT_WATCH = "WATCH"
RETRAIN_CANDIDATE = "RETRAIN_CANDIDATE"
DRIFT_STATES = (DRIFT_NONE, DRIFT_WATCH, RETRAIN_CANDIDATE)

DRIFT_MEANING = {
    DRIFT_NONE: "recent mature outcomes look like the ones it was measured "
                "on",
    DRIFT_WATCH: "something moved and the sample is too small to say what",
    RETRAIN_CANDIDATE: "enough moved, for long enough, that a person might "
                       "want to build a new dataset. It is a suggestion on a "
                       "page. Nothing retrains",
}

# The retraining policy. Conservative on purpose: the cost of retraining too
# late is a stale model nobody is reading anyway, and the cost of retraining
# too eagerly is a registry full of models fitted to noise.
RETRAIN_MIN_NEW_MATURE = 200
RETRAIN_MIN_ELAPSED_S = 7 * 86400
RETRAIN_DRIFT_PCT = 25.0
DRIFT_MIN_SAMPLE = 30

# ------------------------------------------------------- outside features --
#
# Where a Nansen-derived feature stands relative to a knowledge world. The
# third one is the trap: Nansen's current endpoints answer about TODAY, and
# today's answer cannot enter a March example however carefully it is
# labelled. A dataset records which of the three it was built with, and two
# datasets built with different ones are not pooled.
NANSEN_USED = "NANSEN_USED"
NANSEN_NOT_AVAILABLE = "NANSEN_NOT_AVAILABLE"
NANSEN_CURRENT_ONLY = "NANSEN_CURRENT_ONLY"
NANSEN_STATES = (NANSEN_USED, NANSEN_NOT_AVAILABLE, NANSEN_CURRENT_ONLY)

NANSEN_STATE_MEANING = {
    NANSEN_USED: "outside evidence was present and its reference time was "
                 "valid for the example's T0",
    NANSEN_NOT_AVAILABLE: "the layer was off, unconfigured or had nothing "
                          "for this subject. An absence of a record",
    NANSEN_CURRENT_ONLY: "what exists describes TODAY and cannot enter an "
                         "example about an earlier moment. Excluded, and "
                         "counted so the exclusion is visible",
}

# ------------------------------------------------------------ the switch ---
#
# Off by default is wrong here and on by default is wrong too. The engine
# flag is the precedent: the layer runs, and one environment variable stops
# it without stopping anything else.
import os                                                         # noqa: E402


def enabled() -> bool:
    """`LEARNING=0` stops the worker without stopping the engine."""
    # DEFAULT OFF since 2026-09-30. `learning_outcomes` grew 267,232
    # rows and `learning_features` 76,874 in one afternoon, and it is
    # the largest table in the database by a wide margin. Nothing reads
    # a model: ACTIVE means ACTIVE_SHADOW and no alert consults one.
    #
    # Set LEARNING=1 to bring it back deliberately.
    return (os.getenv("LEARNING", "0") or "0").strip().lower() not in (
        "0", "off", "false", "no")


def _on(name: str) -> bool:
    return (os.getenv(name, "") or "").strip().lower() in (
        "1", "on", "true", "yes")


def autotrain() -> bool:
    """Whether the worker may fit a model without being asked. OFF.

    This turns off the DAILY BASELINE FIT TOO, which has been running since
    Phase 4. That is deliberate rather than incidental: a flag named
    LEARNING_AUTOTRAIN that leaves a trainer running is a flag that lies,
    and an operator reading `autotrain: false` on /health would reasonably
    conclude nothing is fitting. Everything already fitted stays exactly
    where it is; only new fits stop.
    """
    return _on("LEARNING_AUTOTRAIN")


def promotion_enabled() -> bool:
    """Whether the promotion ROUTES will answer at all. OFF.

    Note what this flag is not. It does not promote anything, and turning it
    on does not make promotion automatic -- it makes the operator's button
    reachable. With it off the gate still runs and still reports, because
    knowing a model would pass is not the same as promoting it and an
    operator needs the first to decide about the second.
    """
    return _on("MODEL_PROMOTION")


def active_production_enabled() -> bool:
    """Reachability of ACTIVE_PRODUCTION. Always False in this phase.

    Deliberately NOT just a flag read. The environment variable is checked
    so an operator who sets it gets a specific refusal rather than silence,
    and then the answer is False anyway, because the stage needs a
    separate authorisation path and an alert regression suite that do not
    exist yet. Making it a flag would mean one `railway variables set` away
    from a model changing what the bot sends.
    """
    return False


def active_production_refusal() -> str:
    asked = _on("ACTIVE_PRODUCTION")
    if asked:
        return ("ACTIVE_PRODUCTION is set in the environment and is refused "
                "anyway. The stage needs a separate authorisation path and "
                "an alert regression suite, and Phase 7 shipped neither. "
                "Unset it so the variable does not read as a capability")
    return ("ACTIVE_PRODUCTION is not reachable in this phase. An approved "
            "model is ACTIVE_SHADOW: readable, cited, and on no alert path")


def no_alert_path() -> dict:
    """The safety property, as something that can be READ rather than said.

    The old version of this guarantee was "the word ACTIVE is not in the
    vocabulary", which a test asserted by checking a tuple. It was a good
    guard and it had one fatal shape: the only way to build a promotion gate
    was to delete it. A property whose enforcement is the absence of a
    feature cannot survive the feature.

    So this returns the three things that are actually true and stay true as
    the vocabulary grows, and the Phase 7 tests assert THEM:

    - the highest stage a model can reach is ACTIVE_SHADOW, and
      ACTIVE_PRODUCTION is refused by `promote` rather than merely unset
    - reaching ACTIVE at all requires an operator's name; no worker, route
      or model can do it, because the one generic status setter refuses the
      word outright
    - nothing on the alert path reads a model. `audit/` imports nothing from
      this package, and the only reader of a prediction anywhere in the
      repository was the agent's evidence tool (deleted), and nothing
      reads one now
      feeds it to a decision
    """
    return {
        "highest_reachable_stage": ACTIVE_SHADOW,
        "active_production_reachable": active_production_enabled(),
        "active_production_why": active_production_refusal(),
        "promotion_requires_operator": True,
        "machine_writable_statuses": tuple(
            st for st in MODEL_STATUSES
            if st not in (PROMOTION_PENDING, ACTIVE)),
        # The investigation agent was the only reader outside this
        # package and has been deleted. Nothing reads a prediction now,
        # which is a STRONGER statement of the same rule, not a gap.
        "readers_of_a_prediction": (),
        "alert_path_imports_this_package": False,
        "why": (
            "an ACTIVE model in this phase is ACTIVE_SHADOW: it may be read "
            "and shown on a page, and no alert "
            "threshold, card or message changes because of it. "
            "ACTIVE_PRODUCTION would be the decision that costs somebody a "
            "notification, and it is refused here rather than switched off"),
    }


NOTE = (
    "a training example is a record of what this bot knew at one moment and "
    "what happened afterwards. It is not a prediction, nothing here changes "
    "an alert, and no model in this layer has an ACTIVE state to be put into"
)
