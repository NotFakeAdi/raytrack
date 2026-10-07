"""The vocabulary every other module in this package agrees on.

One module, imported by all the rest, because the alternative is eight modules
each spelling `WATCHING` slightly differently -- and a status nothing writes is
the bug this codebase has already shipped twice (`status='done'`, and six
readers filtering `status='ok'`). Everything here is a constant or a pure
function; nothing here reads the store or calls a provider.
"""
from __future__ import annotations

import hashlib
import os

# --------------------------------------------------------------- chains --
#
# Five, and no others. The bot's own registry (`audit/chains.py`) is the
# source of truth for what each can DO; this is only the membership test, kept
# here so this package can be reasoned about without importing audit/.
CHAINS = ("solana", "ethereum", "base", "bnb", "robinhood")


def is_chain(chain: str | None) -> bool:
    return (chain or "") in CHAINS


# ---------------------------------------------------------- event types --
#
# The names the domain already uses, so an event type and a card say the same
# word. New types go here and nowhere else.
#
# TOKEN_CREATED, DEPLOYMENT, POOL_CREATED and POOL_UPDATED ARE RETIRED and
# deliberately still here. Nothing emits them since the deployment pipeline
# was removed, but stored `autonomous_events` rows and the disabled watcher
# registry carry the words -- and a vocabulary that drops a word a stored
# row uses makes that row unreadable. The same is true of the POOL and
# DEPLOYMENT watcher kinds and the NEW_DEPLOYMENT / INTERESTING_DEPLOYER
# reasons below. `engine.PROMOTES` is where they stopped being live.
TOKEN_CREATED = "TOKEN_CREATED"
DEPLOYMENT = "DEPLOYMENT"
POOL_CREATED = "POOL_CREATED"
POOL_UPDATED = "POOL_UPDATED"
LIQUIDITY_ADDED = "LIQUIDITY_ADDED"
LIQUIDITY_REMOVED = "LIQUIDITY_REMOVED"
BUY = "BUY"
ADD = "ADD"
DCA = "DCA"
SELL = "SELL"
EXIT = "EXIT"
TRANSFER = "TRANSFER"
FUNDING = "FUNDING"
WHALE_BUY = "WHALE_BUY"
FRESHIE_BUY = "FRESHIE_BUY"
DORMANT_REENTRY = "DORMANT_REENTRY"
CLUSTER_ACTIVITY = "CLUSTER_ACTIVITY"
COORDINATED_ACTIVITY = "COORDINATED_ACTIVITY"
BEHAVIOR_CHANGE = "BEHAVIOR_CHANGE"
LARGE_HOLDER_CHANGE = "LARGE_HOLDER_CHANGE"
SMART_MONEY_LIKE_ACTIVITY = "SMART_MONEY_LIKE_ACTIVITY"
# A signal the bot has ALREADY made, whose measured outcome has moved. It is
# an observation about our own record rather than about the chain, which is
# why it is its own type: reading it as a fresh on-chain event would let a
# token re-enter the queue every time a horizon matured.
OUTCOME_CHANGE = "OUTCOME_CHANGE"

EVENT_TYPES = (
    TOKEN_CREATED, DEPLOYMENT, POOL_CREATED, POOL_UPDATED, LIQUIDITY_ADDED,
    LIQUIDITY_REMOVED, BUY, ADD, DCA, SELL, EXIT, TRANSFER, FUNDING,
    WHALE_BUY, FRESHIE_BUY, DORMANT_REENTRY, CLUSTER_ACTIVITY,
    COORDINATED_ACTIVITY, BEHAVIOR_CHANGE, LARGE_HOLDER_CHANGE,
    SMART_MONEY_LIKE_ACTIVITY, OUTCOME_CHANGE,
)

# ---------------------------------------------------------- event state --
NEW = "NEW"                     # normalised, not yet triaged
FILTERED = "FILTERED"           # cheap filter said no, with a reason
PROMOTED = "PROMOTED"           # earned an investigation
EVENT_STATES = (NEW, FILTERED, PROMOTED)

# ------------------------------------------------------- watcher states --
ACTIVE = "ACTIVE"
PAUSED = "PAUSED"
DEGRADED = "DEGRADED"           # answering, but a source is failing
ERROR = "ERROR"
DISABLED = "DISABLED"
EXPIRED = "EXPIRED"
WATCHER_STATES = (ACTIVE, PAUSED, DEGRADED, ERROR, DISABLED, EXPIRED)

# --------------------------------------------------- watcher scope/kind --
POOL = "POOL"
DEPLOYMENT_W = "DEPLOYMENT"
TOKEN = "TOKEN"
WALLET = "WALLET"
FUNDING_W = "FUNDING"
CLUSTER = "CLUSTER"
BEHAVIOR = "BEHAVIOR"
PERFORMANCE = "PERFORMANCE"
#: POOL and DEPLOYMENT_W are NOT here, and the constants above stay
#: defined on purpose: the retired rows in `autonomous_watchers` still
#: carry those words and have to render. This tuple is the LIVE
#: vocabulary, and `engine.RUNNERS` must cover every kind in it -- a
#: registered kind with nothing feeding it is the "checkbox that cannot
#: fire" rule one level up, and a test asserts the two agree.
WATCHER_KINDS = (TOKEN, WALLET, FUNDING_W, CLUSTER, BEHAVIOR, PERFORMANCE)

#: Kinds that exist only in rows already on the volume. `ensure` accepts
#: them so a retired row can be read back and re-declared as DISABLED;
#: nothing may create a new ACTIVE one, because no runner feeds them.
RETIRED_WATCHER_KINDS = (POOL, DEPLOYMENT_W)
KNOWN_WATCHER_KINDS = WATCHER_KINDS + RETIRED_WATCHER_KINDS

SCOPE_ALL = "ALL"
SCOPE_LAUNCHPAD = "LAUNCHPAD"
SCOPE_VENUE = "VENUE"
SCOPE_POOL = "POOL"
SCOPE_TOKEN = "TOKEN"
SCOPE_WALLET = "WALLET"
SCOPE_TYPES = (SCOPE_ALL, SCOPE_LAUNCHPAD, SCOPE_VENUE, SCOPE_POOL,
               SCOPE_TOKEN, SCOPE_WALLET)

# ------------------------------------------------- investigation states --
OBSERVED = "OBSERVED"
QUEUED = "QUEUED"
INVESTIGATING = "INVESTIGATING"
EVIDENCE_FOUND = "EVIDENCE_FOUND"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
WATCHING = "WATCHING"
CONFIRMED = "CONFIRMED"
ALERTED = "ALERTED"
OUTCOME_TRACKING = "OUTCOME_TRACKING"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
INVESTIGATION_STATES = (
    OBSERVED, QUEUED, INVESTIGATING, EVIDENCE_FOUND, INSUFFICIENT_EVIDENCE,
    WATCHING, CONFIRMED, ALERTED, OUTCOME_TRACKING, COMPLETED, FAILED,
)
# The states a new event may JOIN rather than starting a rival investigation.
OPEN_STATES = (OBSERVED, QUEUED, INVESTIGATING, EVIDENCE_FOUND,
               INSUFFICIENT_EVIDENCE, WATCHING, CONFIRMED, OUTCOME_TRACKING)

# ------------------------------------------------ investigation reasons --
#
# Persisted, because "why did we look at this" is the label half of the
# training data a later phase will need. A reason is never invented at read
# time from the evidence -- that would be the lookahead the brief forbids.
R_NEW_POOL = "NEW_POOL"
R_NEW_DEPLOYMENT = "NEW_DEPLOYMENT"
R_INTERESTING_DEPLOYER = "INTERESTING_DEPLOYER"
R_KNOWN_WHALE = "KNOWN_WHALE"
R_KNOWN_FRESHIE = "KNOWN_FRESHIE"
R_DORMANT_REENTRY = "DORMANT_REENTRY"
R_UNUSUAL_FUNDING = "UNUSUAL_FUNDING"
R_CLUSTER_FORMATION = "CLUSTER_FORMATION"
R_BEHAVIOR_CHANGE = "BEHAVIOR_CHANGE"
R_LIQUIDITY_ANOMALY = "LIQUIDITY_ANOMALY"
R_EARLY_BUYER_PATTERN = "EARLY_BUYER_PATTERN"
R_SMART_MONEY_LIKE = "SMART_MONEY_LIKE_ACTIVITY"
R_HISTORICAL_MATCH = "HISTORICAL_PATTERN_MATCH"
# A signal we already made has moved. Distinct from HISTORICAL_PATTERN_MATCH,
# which is "this looks like something we saw before": this one is "the thing
# we said is doing something", and the two answer different questions of the
# same token.
R_OUTCOME_CHANGE = "OUTCOME_CHANGE"
REASONS = (R_NEW_POOL, R_NEW_DEPLOYMENT, R_INTERESTING_DEPLOYER,
           R_KNOWN_WHALE, R_KNOWN_FRESHIE, R_DORMANT_REENTRY,
           R_UNUSUAL_FUNDING, R_CLUSTER_FORMATION, R_BEHAVIOR_CHANGE,
           R_LIQUIDITY_ANOMALY, R_EARLY_BUYER_PATTERN, R_SMART_MONEY_LIKE,
           R_HISTORICAL_MATCH, R_OUTCOME_CHANGE)

# ------------------------------------------------------------ decisions --
#
# Six outcomes, not a score. `intel/` already refuses to collapse independent
# axes into one number and this follows it: INTEREST, RISK, EVIDENCE,
# ACTIONABILITY and CONFIDENCE are carried separately on the verdict and the
# decision is a function of them, so a decision can always be explained by
# naming which axis carried it.
IGNORE = "IGNORE"
MONITOR = "MONITOR"
INVESTIGATE = "INVESTIGATE"
WATCH = "WATCH"
ALERT = "ALERT"
BLOCKED = "BLOCKED"
D_INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
DECISIONS = (IGNORE, MONITOR, INVESTIGATE, WATCH, ALERT, BLOCKED,
             D_INSUFFICIENT)

# ----------------------------------------------------------- data state --
#
# The same words the dashboard already uses. A provider failure is
# UNAVAILABLE and never "no activity" -- the single most repeated rule in this
# codebase, restated here because this package is where it would be easiest to
# break: an engine that treats a failed read as an absence of evidence will
# quietly conclude that every wallet is unremarkable.
CURRENT = "CURRENT"
STALE = "STALE"
S_OBSERVED = "OBSERVED"
NOT_MEASURED = "NOT_MEASURED"
NOT_COMPUTED = "NOT_COMPUTED"
INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
UNKNOWN = "UNKNOWN"
UNAVAILABLE = "UNAVAILABLE"
NOT_APPLICABLE = "NOT_APPLICABLE"
DATA_STATES = (CURRENT, STALE, S_OBSERVED, NOT_MEASURED, NOT_COMPUTED,
               INSUFFICIENT_DATA, UNKNOWN, UNAVAILABLE, NOT_APPLICABLE)

# --------------------------------------------------- capability reporting --
SUPPORTED = "SUPPORTED"
PARTIAL = "PARTIAL"
CAPABILITY_STATES = (SUPPORTED, PARTIAL, UNAVAILABLE)

# ------------------------------------------------------------- launchpads --
#
# Attributed from EVIDENCE only: the creation program, the factory, the pool
# creation instruction, the curve, or a provider that names it. Never from a
# token's name or symbol, and never from Jupiter ROUTING -- a swap routed
# through Jupiter says nothing about where the token was launched, and reading
# it as attribution would mislabel most of Solana.
LAUNCHPADS = ("pump_fun", "bonk_fun", "stonk_fun", "bags", "boop_fun",
              "meteora_dbc", "jupiter_studio")


# -------------------------------------------------------------- the keys --

def _fp(*parts) -> str:
    """A short, stable fingerprint of the parts that identify a fact."""
    raw = "|".join("" if p is None else str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def event_key(chain: str, event_type: str, *, tx_hash: str | None = None,
              log_index=None, token: str | None = None,
              pool: str | None = None, wallet: str | None = None,
              ts: int | None = None, bucket: int = 0,
              source: str | None = None) -> str:
    """A deterministic id for the FACT, not for the delivery of it.

    The same pool creation arrives from the poller, again from a retry after a
    restart, and again from a backfill filling a gap. All three must collapse
    to one row, or the engine opens three investigations and sends three
    alerts about one thing -- and a restart mid-burst becomes a visible
    product failure rather than an invisible one.

    So `source` is deliberately NOT part of the key. What identifies a fact:

    * an on-chain event: its transaction and log/instruction index. Nothing
      else is needed and nothing else may be added, because two deliveries of
      one transaction must agree.
    * a stateful observation with no transaction (a pool's liquidity as of a
      moment): the subject plus a TIME BUCKET, so repeated polling inside one
      bucket is one observation rather than one per poll. `bucket` is the
      bucket width in seconds; 0 means the timestamp itself identifies it.
    """
    if tx_hash:
        return _fp(chain, event_type, str(tx_hash).lower(), log_index)
    stamp = None
    if ts is not None:
        stamp = (int(ts) // bucket) * bucket if bucket else int(ts)
    return _fp(chain, event_type, token, pool, wallet, stamp)


def investigation_key(entity_type: str, entity_id: str, chain: str) -> str:
    """One open investigation per subject.

    The key deliberately does NOT include the trigger: a pool that is
    interesting because of its deployer and then again because a whale bought
    is ONE investigation gathering two pieces of evidence, not two
    investigations each holding half of it.
    """
    return _fp(chain, entity_type, entity_id)


# ---------------------------------------------------------- the off switch --

def engine_enabled() -> bool:
    """Whether the autonomous worker may run at all.

    Off is a first-class state, not a failure. Everything the bot does must
    keep working with this returning False, which is what proves the
    subsystem is beside the product rather than under it.
    """
    # DEFAULT OFF since 2026-09-30. It defaulted to ON, nobody had set
    # it, and in one afternoon it wrote 201,405 checkpoints, 26,755
    # events and 9,676 investigations -- into a store whose volume had
    # already hit 100% once and taken every write down with it. It can
    # send nothing: `alerts_open` is False, 0 of 70 patterns are
    # ACTIVE, no alert reads a model. Work nobody can see, at a cost
    # that took the product down.
    #
    # Set AUTONOMOUS_ENGINE=1 to bring it back deliberately.
    return (os.environ.get("AUTONOMOUS_ENGINE") or "0").strip() not in (
        "0", "off", "false", "no")


def _int_env(name: str, default: int) -> int:
    try:
        v = int((os.environ.get(name) or "").strip())
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default
