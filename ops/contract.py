"""The operations vocabulary: what may be said, where it may go, what may
be repaired, and what may never happen without a person.

One module so that three questions are answerable without reading a worker:

  * what KINDS of thing does this system report, and how urgent is each
  * what is it allowed to DO about a failure on its own
  * what must it refuse to do at all

Everything here is a constant or a sentence. Nothing here decides anything,
and nothing here reads the store.

Two boundaries run through the whole package and are worth stating once.

**DECISION is not DELIVERY.** "This is interesting" is produced by the
intelligence layers that already exist (`audit/watch.py`, `services/
deploy_intel.py`, `autonomous/decisions.py`). "Who hears
about it" is produced here. Merging them is how a threshold change silently
became a routing change: the deployment layer had `will_send` deciding
delivery inside the scorer, and the only way to stop a noisy room was to
make the scorer blind.

**A repair is not a retry.** A retry is what the provider layer already
does. A repair changes state, and it is not called repaired until a
separate check proves the new state. `VERIFIED` and `REPAIRED` are
different words here for that reason, and a playbook that cannot verify
is marked OBSERVE_ONLY rather than being allowed to claim a fix.
"""
from __future__ import annotations

import os

# Bumped when a playbook's action changes. A repair row carries the version
# that produced it, because "we expired stale leases" meant something
# different before the lease clock was fixed and a ledger that pooled them
# would describe neither.
REPAIR_VERSION = 1

# Bumped when the QA contract or the finding shape changes, for the same
# reason: two findings written by different rules are not the same finding.
QA_VERSION = 1


# --------------------------------------------------------------- switches --

def _flag(name: str, default: bool = False) -> bool:
    got = (os.getenv(name, "") or "").strip().lower()
    if not got:
        return default
    return got in ("1", "on", "true", "yes")


def _int_env(name: str, default: int) -> int:
    try:
        return int((os.getenv(name, "") or "").strip() or default)
    except ValueError:
        return default


def enabled() -> bool:
    """`OPS_ENABLED`. The master switch: off, nothing in here runs."""
    return _flag("OPS_ENABLED")


def supervisor_enabled() -> bool:
    """Observation. Safe on its own: it reads counters and writes rows."""
    return enabled() and _flag("OPS_SUPERVISOR_ENABLED")


def repair_enabled() -> bool:
    """Acting on what was observed. A SEPARATE switch from observing.

    Two switches rather than one because they fail differently. Watching
    costs nothing and tells an operator what is wrong; acting changes the
    running system, and somebody should be able to have the first without
    the second while they decide whether they trust it.
    """
    return supervisor_enabled() and _flag("OPS_REPAIR_ENABLED")


def qa_enabled() -> bool:
    return enabled() and _flag("OPS_QA_ENABLED")


def qa_browser_enabled() -> bool:
    """Whether a REAL browser may be driven. Never implies one exists."""
    return qa_enabled() and _flag("OPS_QA_BROWSER_ENABLED")


def routing_enabled() -> bool:
    """Whether the routing layer may DELIVER.

    Off, everything still routes and records -- the ledger fills with what
    WOULD have been sent and why -- and nothing leaves the process. That is
    the observe mode §66 asks for before any of this is switched on in
    production, and it is the default.
    """
    return enabled() and _flag("OPS_ROUTING_ENABLED")


def home_delivery_enabled() -> bool:
    """Whether the OWNER'S OWN ROOM may be delivered to regardless.

    DEFAULTS ON, and it is the only switch here that does. Observe mode
    above is the right default for rooms the bot was invited into -- a
    routing layer that starts broadcasting the day it ships is how a
    product loses an audience -- but it was also the reason the alert
    pipeline had delivered NOTHING, EVER. Measured on production
    2026-10-06: `detected_at` 17 hours old, `dispatched_at` 27 hours old,
    `delivered_at` null since the feature existed, every row settled
    DEFERRED with "OPS_ROUTING_ENABLED is not 1". A pipeline that detects,
    scores, persists, dispatches and then stops one line short of sending
    is indistinguishable from a broken one, and that is exactly how it
    was experienced.

    The narrow default is what makes it safe: this covers destinations
    whose provenance is `FROM_ENV` -- `TELEGRAM_CHAT_IDS` and the home
    fallback, which are the owner's own rooms and nobody else's. A room
    that redeemed an access code is NOT covered and still waits for
    `OPS_ROUTING_ENABLED`, so turning this on cannot start messaging
    somebody who never asked.

    `OPS_HOME_DELIVERY=0` turns it off, for the one case that matters: a
    second deployment reading the same chat ids.
    """
    return enabled() and _flag("OPS_HOME_DELIVERY", default=True)


# The ceilings, read at CALL time rather than at import.
#
# `dashboard/api.py` learned this about the admin token the expensive way:
# an import-time copy needs a restart to pick up a new value, so setting
# the variable correctly and still getting the old behaviour is a state
# where everything looks right and nothing works. The same is true of a
# repair ceiling somebody lowers during an incident -- the moment they
# most want it to take effect is the moment a restart is least welcome.
def qa_interval_s() -> int:
    return _int_env("OPS_QA_INTERVAL_S", 21600)               # 6h (§25)


def qa_max_routes() -> int:
    return _int_env("OPS_QA_MAX_ROUTES", 80)


def qa_max_duration_s() -> int:
    return _int_env("OPS_QA_MAX_DURATION", 300)


def repair_max_attempts() -> int:
    return _int_env("OPS_REPAIR_MAX_ATTEMPTS", 3)


def repair_cooldown_s() -> int:
    return _int_env("OPS_REPAIR_COOLDOWN_S", 900)


def incident_cooldown_s() -> int:
    return _int_env("OPS_INCIDENT_COOLDOWN_S", 3600)


def supervisor_poll_s() -> int:
    return _int_env("OPS_SUPERVISOR_POLL_S", 120)


def digest_interval_s() -> int:
    return _int_env("OPS_DIGEST_INTERVAL_S", 86400)


def switches() -> dict:
    """Every switch as a boolean, for /health and the Settings page.

    Booleans and names only. §38 and the standing rule in CLAUDE.md: an env
    var NAME may appear on a health surface, a VALUE never can.
    """
    return {
        "OPS_ENABLED": enabled(),
        "OPS_SUPERVISOR_ENABLED": supervisor_enabled(),
        "OPS_REPAIR_ENABLED": repair_enabled(),
        "OPS_ROUTING_ENABLED": routing_enabled(),
        "OPS_QA_ENABLED": qa_enabled(),
        "OPS_QA_BROWSER_ENABLED": qa_browser_enabled(),
        "OPS_QA_INTERVAL_S": qa_interval_s(),
        "OPS_QA_MAX_ROUTES": qa_max_routes(),
        "OPS_QA_MAX_DURATION": qa_max_duration_s(),
        "OPS_REPAIR_MAX_ATTEMPTS": repair_max_attempts(),
        "OPS_REPAIR_COOLDOWN_S": repair_cooldown_s(),
        "OPS_INCIDENT_COOLDOWN_S": incident_cooldown_s(),
    }


# ------------------------------------------------------------- categories --

# §9 asks for every intended signal to have a routeable category, and
# services.md says a checkbox that cannot fire must not exist. Both are
# true at once here: the category exists, and `category_producer()` below
# says whether anything can actually emit it. A DECLARED category is
# configurable and visibly says "no producer yet" on the screen, which is
# the honest version of a switch that would otherwise do nothing.

WHALE_BUY = "WHALE_BUY"
FRESHIE_BUY = "FRESHIE_BUY"
DORMANT_REENTRY = "DORMANT_REENTRY"
LARGE_SELL = "LARGE_SELL"
CONVICTION = "CONVICTION"

CLUSTER_FORMING = "CLUSTER_FORMING"
STRONG_COORDINATION = "STRONG_COORDINATION"
BUNDLE_LIKE = "BUNDLE_LIKE"
VERIFIED_BUNDLE = "VERIFIED_BUNDLE"

NEW_DEPLOYMENT = "NEW_DEPLOYMENT"
HIGH_VALUE_DEPLOYER = "HIGH_VALUE_DEPLOYER"
DEPLOYER_REPETITION = "DEPLOYER_REPETITION"
DEPLOYMENT_RISK = "DEPLOYMENT_RISK"

UNUSUAL_FUNDING = "UNUSUAL_FUNDING"
FUNDING_LINEAGE = "FUNDING_LINEAGE"

LIQUIDITY_ANOMALY = "LIQUIDITY_ANOMALY"
TRADEABILITY_CHANGE = "TRADEABILITY_CHANGE"
RISK_CHANGE = "RISK_CHANGE"

ALPHA_CANDIDATE = "ALPHA_CANDIDATE"
FAVORABLE_EVIDENCE = "FAVORABLE_EVIDENCE"
HIGH_INTEREST_SIGNAL = "HIGH_INTEREST_SIGNAL"
BEHAVIOUR_CHANGE = "BEHAVIOUR_CHANGE"
SMART_MONEY_LIKE = "SMART_MONEY_LIKE_ACTIVITY"

#: THE RADAR PROMOTED A TOKEN TO A WATCH. A genuinely new event rather
#: than a second name for an existing one: no other producer fires when
#: the launch funnel decides a candidate has earned attention, which is
#: why the radar ended at a row in a table and nothing was ever sent.
#: ALPHA_CANDIDATE could not be reused -- `producers.NOT_WIRED` records
#: that it is a filtered READ of events other producers already emit, so
#: wiring it would deliver the same whale buys twice under another name.
RADAR_PROMOTION = "RADAR_PROMOTION"

# RayTrack 2.0 (section 29). The wallet-first categories.
#
# DELIBERATELY DISTINCT FROM WHALE_BUY / FRESHIE_BUY / DORMANT_REENTRY,
# which already exist and are already delivered by the legacy wallet-alert
# path. Those describe what a JUDGE saw in any buyer; these describe what a
# wallet the operator chose to TRACK did. Same token, different question,
# different audience -- and section 31 forbids a second route delivering an
# alert the first one already sends, so the line between them is drawn here
# rather than left to whoever wires the producer.
#
# docs/ALERT_OWNERSHIP.md is the table.
TRACKED_WALLET_BUY = "TRACKED_WALLET_BUY"
MULTIPLE_WALLET_BUY = "MULTIPLE_WALLET_BUY"
TOKEN_MILESTONE = "TOKEN_MILESTONE"
#: §16E. Volume that is genuinely accelerating, which is a different
#: event from volume that spiked -- `intel/volume_regime.py` owns the
#: distinction and every threshold behind it.
VOLUME_SURGE = "VOLUME_SURGE"
WINNER_DISCOVERED = "WINNER_DISCOVERED"
EARLY_BUYER_DISCOVERED = "EARLY_BUYER_DISCOVERED"
NEW_WALLET_CANDIDATE = "NEW_WALLET_CANDIDATE"
WALLET_PROMOTED = "WALLET_PROMOTED"
WALLET_RETIRED = "WALLET_RETIRED"
MID_TERM_SIGNAL = "MID_TERM_SIGNAL"
LONG_TERM_SIGNAL = "LONG_TERM_SIGNAL"

# INVESTIGATION_RESULT and ALERT_CANDIDATE lived here. The investigation
# agent was the only thing that could emit either, and a category nothing
# can emit is the "checkbox that cannot fire" the notes forbid -- so they
# went with it rather than being left routeable and permanently silent.
OUTCOME_UPDATE = "OUTCOME_UPDATE"

INCIDENT = "INCIDENT"
PROVIDER_FAILURE = "PROVIDER_FAILURE"
DATABASE_DEGRADED = "DATABASE_DEGRADED"
QUEUE_BACKLOG = "QUEUE_BACKLOG"
WATCHER_STALLED = "WATCHER_STALLED"
DELIVERY_FAILURE = "DELIVERY_FAILURE"

REPAIRED = "REPAIRED"
REPAIR_FAILED = "REPAIR_FAILED"
REPAIR_DEGRADED = "REPAIR_DEGRADED"

MODEL_READY = "MODEL_READY"
MODEL_SHADOW = "MODEL_SHADOW"
DRIFT = "DRIFT"
DATASET_READY = "DATASET_READY"

QA_FAILED = "QA_FAILED"

# The families a person configures. The operator picks a family and a
# destination; the individual categories are the Advanced view (§8: "do not
# make the operator configure 20 individual variables").
WALLET = "WALLET"
CLUSTER = "CLUSTER"
DEPLOYMENT = "DEPLOYMENT"
FUNDING = "FUNDING"
MARKET = "TOKEN_MARKET"
INTELLIGENCE = "INTELLIGENCE"
AUTONOMOUS = "AUTONOMOUS"
SYSTEM = "SYSTEM"
SELF_HEAL = "SELF_HEAL"
LEARNING = "LEARNING"
QA = "QA"

FAMILIES = (WALLET, CLUSTER, DEPLOYMENT, FUNDING, MARKET, INTELLIGENCE,
            AUTONOMOUS, SYSTEM, SELF_HEAL, LEARNING, QA)

FAMILY_OF = {
    WHALE_BUY: WALLET, FRESHIE_BUY: WALLET, DORMANT_REENTRY: WALLET,
    LARGE_SELL: WALLET, CONVICTION: WALLET,
    CLUSTER_FORMING: CLUSTER, STRONG_COORDINATION: CLUSTER,
    BUNDLE_LIKE: CLUSTER, VERIFIED_BUNDLE: CLUSTER,
    NEW_DEPLOYMENT: DEPLOYMENT, HIGH_VALUE_DEPLOYER: DEPLOYMENT,
    DEPLOYER_REPETITION: DEPLOYMENT, DEPLOYMENT_RISK: DEPLOYMENT,
    UNUSUAL_FUNDING: FUNDING, FUNDING_LINEAGE: FUNDING,
    LIQUIDITY_ANOMALY: MARKET, TRADEABILITY_CHANGE: MARKET,
    RISK_CHANGE: MARKET,
    ALPHA_CANDIDATE: INTELLIGENCE, FAVORABLE_EVIDENCE: INTELLIGENCE,
    HIGH_INTEREST_SIGNAL: INTELLIGENCE, BEHAVIOUR_CHANGE: INTELLIGENCE,
    SMART_MONEY_LIKE: INTELLIGENCE, RADAR_PROMOTION: INTELLIGENCE,
    # Wallet-first. The buy categories are WALLET because that is the
    # family an operator already routes wallet activity with; the discovery
    # and lifecycle ones are INTELLIGENCE, because "we found a wallet" is
    # not the same interruption as "a wallet you track just bought".
    TRACKED_WALLET_BUY: WALLET, MULTIPLE_WALLET_BUY: WALLET,
    TOKEN_MILESTONE: MARKET, WINNER_DISCOVERED: MARKET,
    VOLUME_SURGE: MARKET,
    EARLY_BUYER_DISCOVERED: INTELLIGENCE,
    NEW_WALLET_CANDIDATE: INTELLIGENCE,
    WALLET_PROMOTED: INTELLIGENCE, WALLET_RETIRED: INTELLIGENCE,
    MID_TERM_SIGNAL: INTELLIGENCE, LONG_TERM_SIGNAL: INTELLIGENCE,
    OUTCOME_UPDATE: AUTONOMOUS,
    INCIDENT: SYSTEM, PROVIDER_FAILURE: SYSTEM, DATABASE_DEGRADED: SYSTEM,
    QUEUE_BACKLOG: SYSTEM, WATCHER_STALLED: SYSTEM, DELIVERY_FAILURE: SYSTEM,
    REPAIRED: SELF_HEAL, REPAIR_FAILED: SELF_HEAL, REPAIR_DEGRADED: SELF_HEAL,
    MODEL_READY: LEARNING, MODEL_SHADOW: LEARNING, DRIFT: LEARNING,
    DATASET_READY: LEARNING,
    QA_FAILED: QA,
}

CATEGORIES = tuple(FAMILY_OF)

FAMILY_LABEL = {
    WALLET: "Wallet", CLUSTER: "Clusters", DEPLOYMENT: "Deployments",
    FUNDING: "Funding", MARKET: "Token & market",
    INTELLIGENCE: "Intelligence", AUTONOMOUS: "Autonomous",
    SYSTEM: "System", SELF_HEAL: "Self-heal", LEARNING: "Learning",
    QA: "Dashboard QA",
}

# LIVE means a PRODUCER EXISTS -- a function in `ops/producers.py` that
# something in this repository actually calls. DECLARED means routeable
# with nothing behind it yet, and the dashboard says so per category
# rather than offering a switch that cannot fire.
#
# This used to be a hand-written table here, and it was WRONG. Nineteen
# categories were asserted LIVE because the underlying intelligence
# existed -- but nothing outside `ops/` called `delivery.dispatch`, so
# every one of them was routeable and silent. The distinction is now
# derived from `producers.WIRED`, which cannot claim LIVE for a category
# no function can emit, and a test compares the two in both directions.
LIVE = "LIVE"
DECLARED = "DECLARED"


def category_producer() -> dict:
    """category -> (producer, LIVE|DECLARED). Derived, never asserted.

    A function rather than a constant because it reads `producers`, and a
    module-level read would make `contract` import `producers` import
    `contract`.
    """
    from . import producers
    return {cat: (v["producer"] or "", v["state"])
            for cat, v in producers.registry().items()}


# -------------------------------------------------------------- priority ---

# §11. Four levels, and the mapping is a DEFAULT rather than a rule: a room
# may raise or lower any category, which is the whole reason routing is a
# separate layer.
P0 = "P0"
P1 = "P1"
P2 = "P2"
P3 = "P3"
PRIORITIES = (P0, P1, P2, P3)

PRIORITY_MEANING = {
    P0: "a critical system problem. Delivered immediately wherever the "
        "category is enabled at all",
    P1: "high-value intelligence. Immediate if the room enabled it",
    P2: "useful routine intelligence. Immediate or digest, per room",
    P3: "telemetry. Dashboard and digest only unless a room asks",
}

DEFAULT_PRIORITY = {
    WHALE_BUY: P1, FRESHIE_BUY: P1, DORMANT_REENTRY: P1,
    LARGE_SELL: P2, CONVICTION: P2,
    CLUSTER_FORMING: P1, STRONG_COORDINATION: P1, BUNDLE_LIKE: P2,
    VERIFIED_BUNDLE: P1,
    NEW_DEPLOYMENT: P2, HIGH_VALUE_DEPLOYER: P1,
    DEPLOYER_REPETITION: P2, DEPLOYMENT_RISK: P2,
    UNUSUAL_FUNDING: P1, FUNDING_LINEAGE: P2,
    LIQUIDITY_ANOMALY: P2, TRADEABILITY_CHANGE: P2, RISK_CHANGE: P2,
    # P2, not P1. A sustained volume move is worth knowing and is not
    # worth interrupting somebody for -- §15's "signal, not spam" applied
    # to the one category most able to fire often.
    VOLUME_SURGE: P2,
    ALPHA_CANDIDATE: P1, FAVORABLE_EVIDENCE: P1,
    HIGH_INTEREST_SIGNAL: P1, BEHAVIOUR_CHANGE: P2, SMART_MONEY_LIKE: P1,
    RADAR_PROMOTION: P1,
    OUTCOME_UPDATE: P3,
    INCIDENT: P0, PROVIDER_FAILURE: P2, DATABASE_DEGRADED: P0,
    QUEUE_BACKLOG: P2, WATCHER_STALLED: P1, DELIVERY_FAILURE: P1,
    REPAIRED: P3, REPAIR_FAILED: P1, REPAIR_DEGRADED: P2,
    MODEL_READY: P2, MODEL_SHADOW: P3, DRIFT: P2, DATASET_READY: P3,
    QA_FAILED: P2,
}


# ---------------------------------------------------------- delivery mode --

IMMEDIATE = "IMMEDIATE"
DIGEST = "DIGEST"
CRITICAL_ONLY = "CRITICAL_ONLY"
OFF = "OFF"
MODES = (IMMEDIATE, DIGEST, CRITICAL_ONLY, OFF)

MODE_MEANING = {
    IMMEDIATE: "sent as it happens",
    DIGEST: "held and sent in one periodic summary",
    CRITICAL_ONLY: "only P0, and only from this family",
    OFF: "not delivered here. Still recorded, still on the dashboard",
}


# ----------------------------------------------------------- destinations --

TELEGRAM_GROUP = "TELEGRAM_GROUP"
TELEGRAM_DM = "TELEGRAM_DM"
DISCORD_CHANNEL = "DISCORD_CHANNEL"
DESTINATION_KINDS = (TELEGRAM_GROUP, TELEGRAM_DM, DISCORD_CHANNEL)

# Health of a destination, which is NOT the same as paused.
DEST_HEALTHY = "HEALTHY"
DEST_DEGRADED = "DEGRADED"
DEST_BLOCKED = "BLOCKED"
DEST_UNKNOWN = "UNKNOWN"
DEST_PAUSED = "PAUSED"

# How a destination came to be known. §7: destinations are DISCOVERED from
# data the system already holds about rooms it is in. Nothing here accepts
# a chat id from a request body, and `routing.deliver` refuses a
# destination whose provenance is not one of these.
FROM_ENV = "ENV"                 # TELEGRAM_CHAT_IDS / DISCORD_CHANNEL_IDS
FROM_ACCESS = "ACCESS"           # a room that redeemed a code (access.chats)
FROM_ADMIN_DM = "ADMIN_DM"       # TELEGRAM_ADMIN_IDS
PROVENANCE = (FROM_ENV, FROM_ACCESS, FROM_ADMIN_DM)


# --------------------------------------------------------------- presets ---

# §8. What most operators actually want, as four choices instead of forty.
PRESETS = {
    "TRADING": {
        "label": "Trading",
        "why": "buys worth reacting to, and the clusters around them",
        "families": {WALLET: IMMEDIATE, CLUSTER: IMMEDIATE,
                     MARKET: DIGEST},
    },
    "INTELLIGENCE": {
        "label": "Intelligence",
        "why": "what the system concluded, not every event it saw",
        "families": {INTELLIGENCE: IMMEDIATE, AUTONOMOUS: DIGEST,
                     FUNDING: DIGEST, CLUSTER: DIGEST},
    },
    "DEPLOYMENTS": {
        "label": "Deployments",
        "why": "new launches and who launched them",
        "families": {DEPLOYMENT: IMMEDIATE, FUNDING: DIGEST},
    },
    "OPS": {
        "label": "System & ops",
        "why": "incidents, repairs and dashboard QA. The admin room",
        "families": {SYSTEM: IMMEDIATE, SELF_HEAL: IMMEDIATE, QA: DIGEST},
    },
    "ALL_HIGH_VALUE": {
        "label": "All high value",
        "why": "every family, immediate at P1 and above, digest below",
        "families": {f: (IMMEDIATE if f not in (LEARNING, QA, AUTONOMOUS)
                         else DIGEST) for f in FAMILIES},
    },
}

# §9, last line, and it is load-bearing: learning notifications default OFF
# unless explicitly enabled. Applying a preset never turns this family on.
DEFAULT_OFF_FAMILIES = (LEARNING,)


# -------------------------------------------------------------- subsystems --

# §14. Everything the supervisor watches, by the name it is reported under.
# A worker that is not in this list is not watched, which is why the list
# and `ops/registry.py`'s WORKERS are checked against each other by a test.
#
# Two lists, because "9 of 18 workers registered" was wrong on the
# Command Centre: nine of these ARE asyncio tasks and the other nine are
# things the supervisor watches without running -- the database, the
# provider layer, the webhook. A denominator that counted both made a
# fully-registered process look half-registered.
WORKER_SUBSYSTEMS = (
    "followup_worker", "deploy_worker", "backfill_worker",
    "autonomous_worker", "patterns_worker", "learning_worker",
    "nansen_worker", "ops_worker",
    # RayTrack 2.0 (section 69). The wallet-first pass: token watches,
    # wallet measurement and probation. Registered with the EXISTING
    # supervisor rather than given one of its own -- a second supervisor
    # is the "no duplicate system" rule wearing different clothes.
    "wallet_alpha_worker",
)

WATCHED_SUBSYSTEMS = (
    "database", "providers", "telegram", "discord", "helius_webhook",
    "command_registry", "notification_delivery", "dashboard", "qa",
)

SUBSYSTEMS = WORKER_SUBSYSTEMS + WATCHED_SUBSYSTEMS


# ------------------------------------------------------------- incidents ---

DETECTED = "DETECTED"
REPAIRING = "REPAIRING"
REPAIRED_S = "REPAIRED"
VERIFIED = "VERIFIED"
DEGRADED = "DEGRADED"
FAILED = "FAILED"
QUARANTINED = "QUARANTINED"
ACKNOWLEDGED = "ACKNOWLEDGED"
RESOLVED = "RESOLVED"

REPAIR_STATUSES = (DETECTED, REPAIRING, REPAIRED_S, VERIFIED, DEGRADED,
                   FAILED, QUARANTINED)
INCIDENT_STATES = (DETECTED, REPAIRING, ACKNOWLEDGED, RESOLVED,
                   QUARANTINED, DEGRADED)

SEV_CRITICAL = "P0"
SEV_HIGH = "P1"
SEV_MEDIUM = "P2"
SEV_LOW = "P3"

# §49. What each level means for what the system does, not for how loud it is.
SEVERITY_ACTION = {
    SEV_CRITICAL: "stop the affected subsystem, preserve state, tell OPS. "
                  "Never repaired automatically",
    SEV_HIGH: "attempt a known repair, fall back, escalate if unresolved",
    SEV_MEDIUM: "isolate and retry. Core operation continues",
    SEV_LOW: "recorded. Fixed during QA, never sent to a trading room",
}


# ----------------------------------------------------------------- status --

# §37. The words a surface may use, and the one rule that makes them worth
# having: UNKNOWN is not PASS. A store that did not answer is UNKNOWN; a
# subsystem nobody configured is NOT_CONFIGURED; neither is HEALTHY.
HEALTHY = "HEALTHY"
BLOCKED = "BLOCKED"
NOT_CONFIGURED = "NOT_CONFIGURED"
UNKNOWN = "UNKNOWN"
STATES = (HEALTHY, DEGRADED, BLOCKED, OFF, NOT_CONFIGURED, UNKNOWN)

NEVER_PASS = (UNKNOWN, NOT_CONFIGURED, BLOCKED)


# ------------------------------------------------------------- QA states ---

QA_PASS = "PASS"
QA_WARN = "WARN"
QA_FAIL = "FAIL"
QA_PENDING = "PENDING"
QA_UNAVAILABLE = "BROWSER_QA_UNAVAILABLE"
QA_STATES = (QA_PASS, QA_WARN, QA_FAIL, QA_PENDING, QA_UNAVAILABLE)

SEMANTIC = "SEMANTIC"
BROWSER = "BROWSER"
LAYOUT = "LAYOUT"
QA_KINDS = (SEMANTIC, BROWSER, LAYOUT)

VIEWPORTS = (375, 768, 1280)

# §26. What a QA finding is ABOUT, so a repeated layout problem and a
# repeated auth problem are not the same fingerprint.
QA_DATA = "DATA"
QA_API = "API"
QA_ROUTING = "ROUTING"
QA_UI = "UI"
QA_LAYOUT = "LAYOUT"
QA_PROVIDER = "PROVIDER"
QA_AUTH = "AUTH"
QA_CLASSES = (QA_DATA, QA_API, QA_ROUTING, QA_UI, QA_LAYOUT, QA_PROVIDER,
              QA_AUTH)


# ------------------------------------------------------- the human boundary --

# §32, and the most important list in this package. The left column is what
# the system may do on its own; the right is what it may never do without a
# person, whatever an operator, a config value or a model asks.
#
# `needs_human()` is checked by `playbooks.run`, so adding a playbook whose
# name is on the right-hand list makes the repair refuse rather than run.

AUTOMATIC = (
    "worker restart",
    "stale lease recovery",
    "stuck scan recovery",
    # Reconnecting is not a database OPERATION. It touches no row, and it
    # is listed here separately from "destructive database operation" on
    # the other side so the distinction is in the contract rather than in
    # whoever reads the playbook next.
    "database reconnect",
    "provider cooldown",
    "command menu republish",
    "webhook resync",
    "queue cleanup",
    "cache invalidation",
    "nansen budget pause",
    "browser QA rerun",
    "duplicate notification coalescing",
    "low-value backlog deferral",
)

NEEDS_HUMAN = (
    "missing credentials",
    "unknown source-code defect",
    "destructive database operation",
    "model promotion",
    "active production ML",
    "trade execution",
    "security compromise",
    "ambiguous provider contract migration",
)

# What this package will not do at all, at any switch setting. §17 and §42.
# A test greps the package for each of these and fails if one appears.
FORBIDDEN = {
    "generated code execution": "no eval, no exec, no compile of anything "
                                "a model or a database row produced",
    "arbitrary shell": "no subprocess driven by stored or model output",
    "source mutation": "nothing here writes a .py or .tsx file",
    "dependency install": "no pip, no npm, at any severity",
    "git": "no commit, no push, no checkout",
    "secret mutation": "no writes to os.environ for a credential",
    "model promotion": "learning/promotion.py requires an operator and this "
                       "package never supplies one",
    "trade execution": "there is no trade path in this repository and this "
                       "package does not add one",
}


def needs_human(what: str) -> bool:
    """Is this one of the things a person must do? Defaults to YES.

    The default matters. An unrecognised repair name is treated as needing
    a person, so a playbook added without being classified refuses instead
    of running -- the same shape as `@safe` defaulting to NO in
    learning/promotion.py, and for the same reason: an omission must not
    become an approval.
    """
    w = (what or "").strip().lower()
    if not w:
        return True
    # BOTH sides lowered. Lowering only the argument meant "browser QA
    # rerun" -- the one entry in the list with a capital letter in it --
    # never matched, so `requeue_abandoned_qa` was QUARANTINED on every
    # call and abandoned QA jobs were never returned to the queue. It
    # failed in the safe direction, which is why nothing noticed.
    return w not in {a.lower() for a in AUTOMATIC}


# ------------------------------------------------------------- playbooks ---

# §15. Each playbook is an ACTION plus the check that proves it worked.
# A playbook with no check is OBSERVE_ONLY: it records what it saw and
# never claims a repair, because "repaired" without verification is the
# claim this codebase exists to refuse.
REPAIR = "REPAIR"
OBSERVE_ONLY = "OBSERVE_ONLY"

NOTE = ("Nothing in ops/ sends an alert the existing gate would not have "
        "sent, promotes a model, executes a trade, or modifies source. "
        "Routing decides WHERE a signal goes; the signal itself is still "
        "produced by the layer that always produced it.")
