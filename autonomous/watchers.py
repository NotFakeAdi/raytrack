"""The system's own watchers: what the machine looks at, and when.

THIS IS NOT PERSONAL TRACKING. `personal.py` owns what a PERSON asked to
follow; this owns what the engine watches on its own initiative. Nothing here
may read or write `personal.py`, add a wallet to anybody's tracking, or enable
a user alert. They are two tables rather than one table with a flag precisely
so that this is enforceable instead of a convention -- and the enforcement is
that `personal` is not imported in this file, and nothing here writes a row
outside `autonomous_watchers`.

A watcher row is three things and nothing more: what to look at (kind, scope,
chain, source), whether it may run (status), and where it got to (cursor,
next_check, events_seen). It holds no market data, no wallet money and no
deployment record -- those have owners, and a fourth copy of a deployment
sitting in a watcher's `config` would be exactly the drift the boundary exists
to prevent.

Two lifecycle rules, each of them a bug this codebase has already paid for:

* **`ensure()` never resets running state.** Boot calls it on every start and
  Railway redeploys on every push, so a version of it that wrote
  `status='ACTIVE', cursor=NULL` would rewind every watcher to the beginning of
  time several times a day. It updates the DEFINITION and leaves status,
  cursor, events_seen, last_seen_at and created_at where the running system
  left them.
* **A watcher that keeps failing has to say so.** A source refusing every call
  while its watcher sits at ACTIVE is a failed read being read as "nothing
  happened", which is the single most repeated rule in CLAUDE.md wearing a
  scheduler's clothes. `touch()` moves a watcher to DEGRADED on a repeated
  failure and back to ACTIVE on the first pass that works.
"""
from __future__ import annotations

from audit import chains
from audit.redact import redact
from data import engine
from data.repo import norm_address, safe

from . import contract
from .contract import (ACTIVE, DEGRADED, DISABLED, ERROR, EVENT_TYPES, PAUSED,
                       SCOPE_POOL, SCOPE_TOKEN, SCOPE_TYPES, SCOPE_WALLET,
                       SUPPORTED, UNAVAILABLE, WATCHER_KINDS, WATCHER_STATES,
                       is_chain)

# Every watcher this module seeds. An id without the prefix came from
# somewhere else -- a later phase opening a watcher on one pool, say -- and
# `seed_defaults` must never assume it owns those.
SYS = "sys:"

# The deployment watcher reads the deployments the pipeline already wrote. It
# is a local read of the canonical table, never a second deployment store.
DEPLOY_SOURCE = "deploy_store"

# Priority is 1 (most urgent) to 9 (background) and `due()` orders ASC -- the
# same direction as `wallet_backfills.priority`, so the two queues cannot be
# read backwards by someone who has just looked at the other one.
MIN_PRIORITY, MAX_PRIORITY = 1, 9
DEFAULT_PRIORITY = 5

# Cadences for the seeded watchers. Deployments are read out of our own table,
# so the cadence is about how quickly a new row should be triaged rather than
# about anybody's quota. The pool feed's cadence is not here: `pool_watcher`
# owns that row and the poller upstream owns how often the feed changes.
DEPLOY_COOLDOWN_S = 120
DEPLOY_PRIORITY = 4

# The phase-2 watchers, each over a table the bot ALREADY writes. Their
# cadences are about how quickly a stored fact should be triaged and not about
# anybody's quota, because none of them polls anything: a funding edge is
# already in `funding_edges` before this looks, so asking more often costs a
# bounded local read and nothing else.
#
# The order of the numbers is the order of the queue. The wallet watcher is
# most urgent because a notable buy has a triage window measured in minutes;
# the performance watcher is least, because a matured horizon will still be
# matured in a quarter of an hour.
DOMAIN_WATCHERS = (
    # (id, name, kind, source, event types, priority, cooldown)
    ("wallets", "Notable wallets buying, all chains", contract.WALLET,
     "trades", (contract.WHALE_BUY, contract.FRESHIE_BUY,
                contract.DORMANT_REENTRY), 3, 60),
    ("funding", "Funding edges, all chains", contract.FUNDING_W,
     "funding_edges", (contract.FUNDING,), 5, 120),
    ("tokens", "Liquidity moves on tokens already observed", contract.TOKEN,
     "token_performance_snapshots",
     (contract.LIQUIDITY_ADDED, contract.LIQUIDITY_REMOVED), 5, 180),
    ("clusters", "Relationships and clusters, all chains", contract.CLUSTER,
     "wallet_relationships,wallet_clusters",
     (contract.CLUSTER_ACTIVITY, contract.COORDINATED_ACTIVITY), 5, 300),
    ("behaviour", "Wallets departing from their own rhythm", contract.BEHAVIOR,
     "trades", (contract.BEHAVIOR_CHANGE,), 6, 600),
    ("performance", "Outcomes moving on signals already sent",
     contract.PERFORMANCE, "alert_performance",
     (contract.OUTCOME_CHANGE,), 7, 900),
)

# A failing watcher waits before it is asked again, and waits longer when the
# previous pass failed too. Capped, because a backoff that keeps doubling
# becomes a watcher that is off without anybody having turned it off.
ERROR_BACKOFF_S = 120
MAX_BACKOFF_S = 30 * 60

# `due()` is a batch, never a drain. A worker that claimed every overdue
# watcher in one pass would spend the whole poll budget on the first chain.
DUE_LIMIT_MAX = 200

# Config keys this module reads back. `coverage` is recomputed from
# `audit/chains.py` on every boot, so it is a live fact rather than a note
# somebody left in 2026.
COVERAGE = "coverage"
CAPABILITY = "capability"

# The exact sentence `seed_defaults` disables a watcher with, kept as a
# constant because it is also the test for re-enabling one: a watcher turned
# off by an OPERATOR must stay off when the capability comes back, and only a
# watcher this module turned off may be turned back on by it.
_COVERAGE_WHY = "the chain cannot serve the deploy feed"

# The sentence the per-chain pool rows were retired with. Its own constant for
# the same reason as the one above: a watcher turned off by this module and a
# watcher turned off by an operator must stay distinguishable forever.
_SUPERSEDED_WHY = ("the pool feed is swept for all five chains by one "
                   "watcher, which is where its cursor lives")

_COLS = ("watcher_id", "name", "kind", "scope_type", "scope_id", "chain",
         "source", "venue", "event_types", "status", "config", "priority",
         "cooldown_s", "created_at", "updated_at", "last_seen_at",
         "last_error", "cursor", "next_check", "events_seen")


def _no(reason: str, **kw) -> dict:
    return {"ok": False, "reason": reason, **kw}


def _row(row: dict | None) -> dict | None:
    """One stored row, with its two JSON columns already decoded."""
    if not row:
        return None
    out = dict(row)
    out["event_types"] = engine.decode(out.get("event_types")) or []
    cfg = engine.decode(out.get("config"))
    out["config"] = cfg if isinstance(cfg, dict) else {}
    return out


def _merge_config(stored, incoming) -> dict:
    """The definition replaces `config`; the runtime's own keys survive it.

    `config` is what boot declares about a watcher, so `ensure` rewrites it.
    But a status reason lives there too, and it must not be lost on the next
    deploy. `last_error` is deliberately NOT where a status reason goes: a
    reader that finds text in `last_error` prints it as a failure, and "paused
    by an operator" is not a failure. Underscore-prefixed keys belong to the
    running system; everything else is the caller's to replace.
    """
    out = dict(incoming or {})
    if isinstance(stored, dict):
        for k, v in stored.items():
            if isinstance(k, str) and k.startswith("_"):
                out[k] = v
    return out


def _clamp(value, low: int, high: int, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, n))


# ------------------------------------------------------------- registry ---

@safe(None)
def get(watcher_id: str) -> dict | None:
    row = engine.one("SELECT * FROM autonomous_watchers WHERE watcher_id=?",
                     (str(watcher_id or ""),))
    return _row(row)


@safe([])
def all(kind: str | None = None, status: str | None = None) -> list:
    """Every watcher, or every watcher of one kind or one status.

    Unfiltered on purpose when asked that way: the registry is the answer to
    "what is this engine watching", and a listing that quietly hid DISABLED
    rows would hide exactly the rows that record a coverage gap.
    """
    where, params = [], []
    if kind:
        where.append("kind=?")
        params.append(str(kind))
    if status:
        where.append("status=?")
        params.append(str(status))
    sql = "SELECT * FROM autonomous_watchers"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY priority ASC, watcher_id ASC"
    return [_row(r) for r in (engine.query(sql, tuple(params)) or [])]


@safe([])
def due(now: int | None = None, limit: int = 20) -> list:
    """The ACTIVE watchers whose turn has come, most urgent first.

    ACTIVE only, and that is the whole of the gate: PAUSED, DEGRADED, ERROR,
    DISABLED and EXPIRED rows stay in the table and out of the worker, so a
    watcher that was turned off stays off across a redeploy instead of being
    quietly rediscovered by a scheduler that only looked at the clock.

    A NULL `next_check` is due. A watcher created a moment ago has never run,
    and making it wait a cooldown for a pass it has not had yet would delay
    every new watcher by its own cadence.
    """
    now = int(now if now is not None else engine.now())
    n = _clamp(limit, 1, DUE_LIMIT_MAX, 20)
    rows = engine.query(
        "SELECT * FROM autonomous_watchers WHERE status=? "
        "AND (next_check IS NULL OR next_check<=?) "
        "ORDER BY priority ASC, COALESCE(next_check, 0) ASC LIMIT ?",
        (ACTIVE, now, n)) or []
    return [_row(r) for r in rows]


@safe(None)
def ensure(watcher_id: str, *, name: str, kind: str, scope_type: str,
           scope_id: str | None = None, chain: str | None = None,
           source: str | None = None, venue: str | None = None,
           event_types=None, config: dict | None = None,
           priority: int = DEFAULT_PRIORITY, cooldown_s: int = 0) -> dict:
    """Declare a watcher. Idempotent, and safe to call on every boot.

    The DEFINITION is updated -- name, kind, scope, source, event types,
    config, priority, cadence -- and the RUNNING STATE is not touched. status,
    cursor, events_seen, last_seen_at, last_error and created_at are absent
    from the conflict clause on purpose: boot runs this every start, and the
    obvious spelling of it (`status='ACTIVE', cursor=NULL`) would reset every
    watcher to the beginning of its feed on each deploy and replay whatever it
    had already accounted for.

    Optional columns are COALESCEd the way the rest of the store does it, so a
    caller that omits a chain cannot blank a stored one.
    """
    wid = str(watcher_id or "").strip()
    if not wid:
        return _no("a watcher needs an id")
    if not (name or "").strip():
        return _no("a watcher needs a name", watcher_id=wid)
    if kind not in WATCHER_KINDS:
        return _no(f"unknown watcher kind: {kind}", watcher_id=wid)
    if scope_type not in SCOPE_TYPES:
        return _no(f"unknown scope type: {scope_type}", watcher_id=wid)
    if chain is not None and not is_chain(chain):
        return _no(f"not a chain this bot watches: {chain}", watcher_id=wid)

    # An event type nobody writes is a watcher that matches nothing forever,
    # which is the `status='done'` failure with a different column name. It is
    # refused here rather than stored and puzzled over later.
    types = [str(t) for t in (event_types or [])]
    unknown = [t for t in types if t not in EVENT_TYPES]
    if unknown:
        return _no(f"unknown event types: {', '.join(sorted(set(unknown)))}",
                   watcher_id=wid)

    sid = (scope_id or "").strip() or None
    if scope_type in (SCOPE_POOL, SCOPE_TOKEN, SCOPE_WALLET) and sid:
        # Chain is part of identity. An address with no chain is not one
        # subject, it is the same string on five chains, and storing it that
        # way is how the store got corrupted once already.
        if not chain:
            return _no(f"a {scope_type} scope needs a chain", watcher_id=wid)
        sid = norm_address(chain, sid)

    prior = get(wid)
    cfg = _merge_config((prior or {}).get("config"), config)
    now = engine.now()
    params = (
        wid, str(name).strip(), kind, scope_type, sid, chain, source, venue,
        engine.encode(types) if types else None, ACTIVE, engine.encode(cfg),
        _clamp(priority, MIN_PRIORITY, MAX_PRIORITY, DEFAULT_PRIORITY),
        max(0, _clamp(cooldown_s, 0, 86400, 0)), now, now)
    ok = engine.execute(
        "INSERT INTO autonomous_watchers(watcher_id,name,kind,scope_type,"
        "scope_id,chain,source,venue,event_types,status,config,priority,"
        "cooldown_s,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (watcher_id) DO UPDATE SET "
        "name=excluded.name, kind=excluded.kind, "
        "scope_type=excluded.scope_type, "
        "scope_id=COALESCE(excluded.scope_id, autonomous_watchers.scope_id), "
        "chain=COALESCE(excluded.chain, autonomous_watchers.chain), "
        "source=COALESCE(excluded.source, autonomous_watchers.source), "
        "venue=COALESCE(excluded.venue, autonomous_watchers.venue), "
        "event_types=COALESCE(excluded.event_types, "
        "autonomous_watchers.event_types), "
        "config=excluded.config, priority=excluded.priority, "
        "cooldown_s=excluded.cooldown_s, updated_at=excluded.updated_at",
        params, write=True)
    if not ok:
        # The store being down is not a watcher that does not exist. Said
        # plainly so a caller does not go on to create a second one.
        return _no("the store did not accept the watcher", watcher_id=wid)
    row = get(wid)
    if not row:
        return _no("the watcher did not read back", watcher_id=wid)
    return {**row, "ok": True, "created": prior is None}


# ------------------------------------------------------------ lifecycle ---

@safe(None)
def set_status(watcher_id: str, status: str, why: str | None = None) -> dict:
    """Move a watcher between the states in `contract.WATCHER_STATES`.

    `why` is recorded in `config` under `_status_why`, not in `last_error`.
    The two say different things: `last_error` is the last thing that FAILED,
    and a dashboard that prints it as a failure would be right to. It is set
    only for the states that are failures, and cleared when a watcher goes
    back to ACTIVE, so a resumed watcher does not carry a week-old refusal
    that a reader would take for a current one.
    """
    wid = str(watcher_id or "").strip()
    if status not in WATCHER_STATES:
        return _no(f"unknown watcher status: {status}", watcher_id=wid)
    row = get(wid)
    if not row:
        return _no("no such watcher", watcher_id=wid)

    cfg = dict(row.get("config") or {})
    # A watcher may not be switched on for a source that cannot serve it. This
    # is the "a checkbox that cannot fire must not exist" rule: an ACTIVE
    # watcher on a chain with no feed would be polled, would find nothing, and
    # its silence would be indistinguishable from a quiet chain.
    if status == ACTIVE and cfg.get(COVERAGE) == UNAVAILABLE:
        return _no(
            "that source cannot be read on this chain"
            + (f" ({cfg.get(CAPABILITY)})" if cfg.get(CAPABILITY) else ""),
            watcher_id=wid, coverage=UNAVAILABLE)

    now = engine.now()
    if why:
        cfg["_status_why"] = redact(why)[:200]
        cfg["_status_at"] = now
    if status == ACTIVE:
        last_error = None
    elif status in (ERROR, DEGRADED):
        last_error = redact(why)[:200] if why else row.get("last_error")
    else:
        last_error = row.get("last_error")

    if not engine.execute(
            "UPDATE autonomous_watchers SET status=?, config=?, last_error=?, "
            "updated_at=? WHERE watcher_id=?",
            (status, engine.encode(cfg), last_error, now, wid), write=True):
        return _no("the store did not accept the change", watcher_id=wid)
    return {**(get(wid) or row), "ok": True}


def pause(watcher_id: str, why: str | None = None) -> dict:
    return set_status(watcher_id, PAUSED, why)


def resume(watcher_id: str, why: str | None = None) -> dict:
    return set_status(watcher_id, ACTIVE, why)


def disable(watcher_id: str, why: str | None = None) -> dict:
    return set_status(watcher_id, DISABLED, why)


@safe(None)
def touch(watcher_id: str, *, seen: int = 0, cursor: str | None = None,
          next_check: int | None = None, error=None) -> dict:
    """Record one pass of a watcher: what it saw, where it got to, what broke.

    The health rule lives here. A single failure is a blip -- Base's Blockscout
    refuses about one call in six on a good day -- so the first one only stores
    its text. A failure arriving when the previous pass also failed moves the
    watcher to DEGRADED, because by then the source is not having a bad minute
    and something reading this registry needs to be able to tell "watching and
    finding nothing" apart from "not watching". The first pass that works puts
    it back to ACTIVE and clears the error; a state nothing clears only ever
    accumulates.

    Only DEGRADED is entered and left automatically. PAUSED, DISABLED, ERROR
    and EXPIRED are decisions somebody made, and a scheduler must not undo a
    decision.
    """
    wid = str(watcher_id or "").strip()
    row = get(wid)
    if not row:
        return _no("no such watcher", watcher_id=wid)

    now = engine.now()
    status = row.get("status") or ACTIVE
    cooldown = max(0, int(row.get("cooldown_s") or 0))
    repeated = bool(row.get("last_error"))
    msg = None
    if error:
        # Redacted before it is stored: a provider error carries the request
        # URL, and Helius puts its key in the query string.
        msg = redact(error)[:200]
        if status == ACTIVE and repeated:
            status = DEGRADED
    elif status == DEGRADED:
        status = ACTIVE

    if next_check is not None:
        nxt = int(next_check)
    elif error:
        nxt = now + min(max(cooldown, ERROR_BACKOFF_S) * (2 if repeated else 1),
                        MAX_BACKOFF_S)
    else:
        # Recomputed from the cadence on every pass rather than carried
        # forward, so changing a watcher's cooldown takes effect on its next
        # pass instead of sitting behind a timestamp written under the old one.
        nxt = (now + cooldown) if cooldown else None

    # `seen` is a count and only ever goes up. COALESCE on the cursor because a
    # pass that read nothing must not lose the place the last one reached --
    # that is a feed re-read from the beginning, which is every event in it
    # arriving a second time.
    if not engine.execute(
            "UPDATE autonomous_watchers SET events_seen=events_seen+?, "
            "last_seen_at=?, cursor=COALESCE(?, cursor), next_check=?, "
            "last_error=?, status=?, updated_at=? WHERE watcher_id=?",
            (max(0, _clamp(seen, 0, 1_000_000, 0)), now,
             str(cursor) if cursor is not None else None, nxt, msg, status,
             now, wid), write=True):
        return _no("the store did not accept the pass", watcher_id=wid)
    return {**(get(wid) or row), "ok": True}


# --------------------------------------------------------------- seeding ---

def _apply_coverage(row: dict, served: bool) -> None:
    """Keep a watcher's status honest about what its source can serve.

    A chain whose feed cannot be read gets a DISABLED row that says so rather
    than no row at all. A missing row reads as "nobody has got to this chain
    yet"; a DISABLED one with `coverage: UNAVAILABLE` reads as "this was
    looked at and it cannot be answered", and those are different sentences.
    `due()` is ACTIVE-only, so the row is a record and never a control.
    """
    wid = row.get("watcher_id")
    status = row.get("status")
    if not served:
        if status != DISABLED:
            disable(wid, _COVERAGE_WHY)
    elif status == DISABLED and (
            (row.get("config") or {}).get("_status_why") == _COVERAGE_WHY):
        # Only a watcher THIS turned off is turned back on. One an operator
        # disabled stays disabled, which is why the reason is compared exactly
        # rather than the status alone.
        resume(wid, "the chain serves the feed again")


@safe(0)
def seed_defaults() -> int:
    """Create the system watchers the engine starts with. Returns how many
    were NEW.

    Safe on every boot: `ensure` is an upsert that leaves running state alone,
    so this re-declares the same watchers on each start without rewinding any
    of them. What it recomputes each time is COVERAGE, from
    `audit/chains.py` -- the one place that says what a chain can be asked --
    so a capability that is added or withdrawn shows up as a status change
    rather than as a watcher quietly polling something that stopped answering.
    """
    created = 0
    feed_chains = [c.key for c in chains.ALL if c.can(chains.DEPLOY_FEED)]

    # The pool watcher declares its OWN row. It sweeps all five chains from
    # one cursor over `deployments`, so one row is what it is -- and the five
    # per-chain rows this used to seed were a watcher registry that did not
    # describe the running system: nothing ran them, so they sat permanently
    # due with an empty cursor, took a slot each in every pass's due page, and
    # made `no_runner` count five watchers that were never missing a runner.
    # They are retired here rather than deleted, because a row that says why
    # it stopped is worth more than a row that vanished. Per-chain coverage is
    # not lost with them: `pool_watcher.coverage()` computes it live from
    # `audit/chains.py` and the mint scanner's measured numbers, which is a
    # better answer than a note written at boot.
    from . import pool_watcher
    pool_watcher.ensure_watcher()
    for ch in chains.ALL:
        legacy = get(f"{SYS}pool:{ch.key}")
        if legacy and legacy.get("status") != DISABLED:
            disable(f"{SYS}pool:{ch.key}", _SUPERSEDED_WHY)

    got = ensure(
        f"{SYS}deployments",
        name="New deployments, all chains",
        kind=contract.DEPLOYMENT_W,
        scope_type=contract.SCOPE_ALL,
        source=DEPLOY_SOURCE,
        event_types=[contract.DEPLOYMENT],
        priority=DEPLOY_PRIORITY,
        cooldown_s=DEPLOY_COOLDOWN_S,
        config={
            COVERAGE: SUPPORTED if feed_chains else UNAVAILABLE,
            CAPABILITY: chains.DEPLOY_FEED,
            # The chains whose deployments actually reach the table this
            # watcher reads. Named rather than assumed to be all five, so a
            # chain missing from the list is visible as a gap.
            "chains": feed_chains,
            "reads": "deployments",
        })
    if (got or {}).get("ok"):
        created += 1 if got.get("created") else 0
        _apply_coverage(got, bool(feed_chains))

    # The phase-2 domains. Every one of them reads a table this bot writes
    # itself, so coverage is not a per-chain capability question the way the
    # deploy feed is -- it is "does the pipeline that fills this table run",
    # and the honest answer is visible in the watcher's own events_seen rather
    # than in a note written here. They are declared SUPPORTED and left to
    # report what they actually find: a watcher sitting at zero events says
    # "nothing is arriving", which is the sentence somebody needs to read.
    for wid, name, kind, source, types, priority, cooldown in DOMAIN_WATCHERS:
        got = ensure(
            f"{SYS}{wid}", name=name, kind=kind,
            scope_type=contract.SCOPE_ALL, source=source,
            event_types=list(types), priority=priority, cooldown_s=cooldown,
            config={COVERAGE: SUPPORTED, "reads": source,
                    # Said plainly on the row, because "this watcher polls a
                    # provider" and "this watcher reads our own table" are
                    # different cost stories and the dashboard shows both.
                    "polls": False})
        if (got or {}).get("ok"):
            created += 1 if got.get("created") else 0
    return created
