"""The agent's vocabulary, its ceilings, and the rules it checks itself against.

One module so that "what may this thing say" and "what may it spend" are both
answerable without reading the planner. Everything here is a constant or a
sentence; nothing here makes a decision.

The agent's whole design is a refusal to be a second opinion about things
RayTrack already answers. It plans, it budgets, it cross-checks and it writes
down what it could not see -- and for the actual weighing of evidence it calls
`autonomous.decisions.assess`, which the engine has used since Phase 3. Two
implementations of "is this wallet any good" would disagree within a month,
and the one nobody was watching would be the one in production.
"""
from __future__ import annotations

import os

# Bumped when the agent's reasoning or its record shape changes. An
# investigation carries the version that produced it, because two
# investigations written by different rules are not comparable and a report
# that pooled them would describe neither.
AGENT_VERSION = 1


# ---------------------------------------------------------------- modes ----

# DISABLED is the default and the deploy state. §38: infrastructure ships
# switched off, is verified, and is then turned on deliberately.
DISABLED = "DISABLED"
SHADOW = "SHADOW"
MANUAL = "MANUAL"
CONTROLLED = "CONTROLLED"
MODES = (DISABLED, SHADOW, MANUAL, CONTROLLED)

MODE_MEANING = {
    DISABLED: "nothing runs. No queue is read, no tool is called, and the "
              "worker returns immediately",
    SHADOW: "investigates on its own and stores the result. It cannot send "
            "an alert, cannot suppress one, and changes nothing a person "
            "would see in Telegram",
    MANUAL: "investigates only what an operator asks for, from the "
            "dashboard or an admin route",
    CONTROLLED: "may additionally produce an ALERT_CANDIDATE, which is a "
                "row waiting for the existing alert gate or a person. It is "
                "not an alert and nothing downstream sends it",
}


def mode() -> str:
    """`AGENT_MODE`, defaulting to DISABLED.

    Two env vars rather than one, matching the Nansen layer: `AGENT_ENABLED`
    is the switch and `AGENT_MODE` is what it does when on. A mode set
    without the switch does nothing, which is the safe way round -- somebody
    setting `AGENT_MODE=CONTROLLED` to read the code should not thereby
    start it.
    """
    if not enabled():
        return DISABLED
    got = (os.getenv("AGENT_MODE", "") or "").strip().upper()
    return got if got in MODES else SHADOW


def enabled() -> bool:
    return (os.getenv("AGENT_ENABLED", "") or "").strip().lower() in (
        "1", "on", "true", "yes")


def may_alert_candidate() -> bool:
    """Only CONTROLLED, and even then it is a row and not an alert."""
    return mode() == CONTROLLED


# ------------------------------------------------------------ decisions ----

# The brief's four, and they are NOT the engine's six. `autonomous.decisions`
# answers "what should the engine do next"; this answers "what did an
# investigation conclude". Mapping rather than reusing keeps the engine's
# vocabulary from acquiring a meaning it never had.
IGNORE = "IGNORE"
WATCH = "WATCH"
INVESTIGATE = "INVESTIGATE"
ALERT_CANDIDATE = "ALERT_CANDIDATE"
# Not in the brief's list, and necessary: a conclusion the self-check
# refused is not one of the four, and forcing it into IGNORE would record a
# judgement the agent did not make.
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
BLOCKED = "BLOCKED"

DECISIONS = (IGNORE, WATCH, INVESTIGATE, ALERT_CANDIDATE,
             INSUFFICIENT_EVIDENCE, BLOCKED)

DECISION_MEANING = {
    IGNORE: "the evidence that could be read gave no reason to look again",
    WATCH: "worth a later reading, on the evidence available now",
    INVESTIGATE: "there is something here and more evidence would change "
                 "the answer",
    ALERT_CANDIDATE: "enough evidence that a person should see it. NOT an "
                     "alert: a row waiting for the existing gate",
    INSUFFICIENT_EVIDENCE: "too little was readable to conclude anything "
                           "either way. Not a negative finding",
    BLOCKED: "the investigation could not honestly finish -- a self-check "
             "failed, or the subject is not one this layer can read",
}

# How the engine's own decision maps onto the agent's. `ALERT` becomes a
# CANDIDATE and never an alert; `MONITOR` and `WATCH` both become WATCH,
# because the difference between them is a cadence the engine owns.
FROM_ENGINE = {
    "IGNORE": IGNORE,
    "MONITOR": WATCH,
    "WATCH": WATCH,
    "INVESTIGATE": INVESTIGATE,
    "ALERT": ALERT_CANDIDATE,
    "BLOCKED": BLOCKED,
    "INSUFFICIENT_EVIDENCE": INSUFFICIENT_EVIDENCE,
}


# ------------------------------------------------------------- lifecycle ---

PENDING = "PENDING"
RUNNING = "RUNNING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
EXPIRED = "EXPIRED"
STATUSES = (PENDING, RUNNING, COMPLETED, FAILED, BLOCKED, EXPIRED)
OPEN_STATUSES = (PENDING, RUNNING)


# ------------------------------------------------------------ data states --

# The same five words the rest of the repo uses. Restated rather than
# imported so this package stays deletable, with a drift test.
AVAILABLE = "AVAILABLE"
PARTIAL = "PARTIAL"
UNKNOWN = "UNKNOWN"
UNAVAILABLE = "UNAVAILABLE"
STALE = "STALE"

DATA_STATES = (AVAILABLE, PARTIAL, UNKNOWN, UNAVAILABLE, STALE)


# ---------------------------------------------------------------- worlds ---

AS_OF_MARKET = "MARKET"
AS_OF_KNOWLEDGE = "KNOWLEDGE"
WORLDS = (AS_OF_MARKET, AS_OF_KNOWLEDGE)

WORLD_MEANING = {
    AS_OF_MARKET: "what was TRUE at the reference time, as far as the chain "
                  "can say",
    AS_OF_KNOWLEDGE: "what THIS BOT had recorded by the reference time. A "
                     "fact stored afterwards was not knowledge it held",
}


# ---------------------------------------------------------------- budget ---

def _int_env(name: str, default: int) -> int:
    try:
        v = int((os.getenv(name) or "").strip() or default)
    except ValueError:
        return default
    return v if v > 0 else default


# Deliberately small. An investigation that needs forty tool calls is an
# investigation whose planner is broken, and the ceiling is how that shows
# up as a bounded report rather than as a bill.
def budget() -> dict:
    return {
        "max_steps": _int_env("AGENT_MAX_STEPS", 7),
        "max_tool_calls": _int_env("AGENT_MAX_TOOL_CALLS", 14),
        "max_provider_calls": _int_env("AGENT_MAX_PROVIDER_CALLS", 0),
        "max_nansen_calls": _int_env("AGENT_MAX_NANSEN_CALLS", 0),
        "max_duration_s": _int_env("AGENT_MAX_DURATION", 20),
        "max_repeated_tool": _int_env("AGENT_MAX_REPEATED_TOOL", 3),
        "max_context_items": _int_env("AGENT_MAX_CONTEXT_ITEMS", 200),
        "max_funding_hops": _int_env("AGENT_MAX_FUNDING_HOPS", 1),
    }


BUDGET_MEANING = {
    "max_steps": "plan steps; the planner stops at this whatever it has",
    "max_tool_calls": "total tool calls including cache hits",
    "max_provider_calls": "OUTSIDE calls. Default 0: an investigation reads "
                          "what this bot already stored, and buying data "
                          "mid-investigation is a deliberate setting",
    "max_nansen_calls": "Nansen requests. Default 0 for the same reason, "
                        "and Nansen's own credit gate applies on top",
    "max_duration_s": "wall clock. A slow store must not hold the queue",
    "max_repeated_tool": "the same tool with the same arguments",
    "max_context_items": "facts carried into the verdict",
    "max_funding_hops": "funding lineage depth. One hop by default: two "
                        "hops through a service reaches most of the chain",
}


# ------------------------------------------------------------ self-check ---

# §27, as data. Each entry is a question the investigation must be able to
# answer about itself, and whether failing it is fatal. A fatal failure
# degrades the decision rather than being logged and ignored -- a checklist
# nobody acts on is a checklist that makes things worse, because it reads
# as assurance.
CHECKS = {
    "future_information": {
        "asks": "did any fact carry a knowledge time after the reference "
                "time",
        "fatal": True,
    },
    "unknown_as_negative": {
        "asks": "was an unreadable axis counted as adverse evidence",
        "fatal": True,
    },
    "current_for_historical": {
        "asks": "was a mutable current reading used for a past moment",
        "fatal": True,
    },
    "unattributed_provider_claim": {
        "asks": "does any evidence line rest on a provider without naming it",
        "fatal": True,
    },
    "cex_destination_as_source": {
        "asks": "was a wallet cashing OUT to a service read as funded BY one",
        "fatal": True,
    },
    "infrastructure_as_coordination": {
        "asks": "was a high fan-out service counted as a relationship",
        "fatal": True,
    },
    "overstated_model": {
        "asks": "was a shadow probability stated as a chance of anything",
        "fatal": True,
    },
    "budget_exceeded": {
        "asks": "did the investigation stop inside its ceilings",
        "fatal": False,
    },
    "duplicate_evidence": {
        "asks": "is the same fact counted more than once",
        "fatal": False,
    },
    "unresolved_contradiction": {
        "asks": "do two sources disagree with no resolution",
        "fatal": False,
    },
    "sample_too_small": {
        "asks": "does the language claim more than the sample supports",
        "fatal": False,
    },
    "outcome_not_mature": {
        "asks": "is an outcome being read before it has matured",
        "fatal": False,
    },
}

FATAL_CHECKS = tuple(k for k, v in CHECKS.items() if v["fatal"])


# ----------------------------------------------------------- contradiction -

CONFLICT_UNRESOLVED = "UNRESOLVED"
CONFLICT_WEIGHTED = "WEIGHTED"
CONFLICT_NOT_COMPARABLE = "NOT_COMPARABLE"

CONFLICT_MEANING = {
    CONFLICT_UNRESOLVED: "two sources disagree and nothing here decides "
                         "between them. It is carried on the investigation "
                         "rather than dropped",
    CONFLICT_WEIGHTED: "one source is preferred for a STATED reason -- "
                       "recency, or that it is the canonical owner of this "
                       "fact -- and the other is kept beside it",
    CONFLICT_NOT_COMPARABLE: "the two answer different questions and the "
                             "difference is not a disagreement",
}


# ---------------------------------------------------------------- claims ---

# What this layer may never say, kept as sentences so the disclaimer that
# travels with a record is the same one a test scans for.
NOT_PREDICTIVE = (
    "an investigation is a reading of the evidence that could be found at "
    "one moment. It is not a forecast, it is not advice, and nothing here "
    "has been shown to predict anything")

NOT_CRIMINALITY = (
    "coordination evidence describes addresses moving together on a chain. "
    "It is not a claim about people, intent, or anything unlawful")

NOT_IDENTITY = (
    "this layer describes on-chain behaviour. It never asserts who controls "
    "an address")

NO_INVENTION = (
    "every statement here came from a tool that read a stored record. "
    "Missing evidence is UNKNOWN or UNAVAILABLE and is never filled in")

DISCLAIMERS = (NOT_PREDICTIVE, NOT_CRIMINALITY, NOT_IDENTITY, NO_INVENTION)

NOTE = (
    "the investigation agent reads what this bot already recorded, weighs it "
    "with the same assessor the engine uses, and writes down what it could "
    "not see. It cannot send an alert, activate a model or a pattern, or "
    "execute anything")
