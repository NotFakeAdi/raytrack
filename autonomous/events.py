"""One row per FACT: normalise, de-duplicate, persist, read back.

Everything the engine observes arrives here first and nothing downstream reads
anything else. The point of the module is the de-duplication: the same pool
creation is delivered by a poller, again by a retry after a restart, and a
third time by a backfill filling a gap, and all three must collapse to one row
-- otherwise one pool becomes three investigations and three alerts, and a
restart mid-burst turns an invisible hiccup into a visible product failure.

`contract.event_key` decides what identifies a fact (and deliberately leaves
`source` out of it); this module decides what a row looks like and how two
deliveries of one fact are merged.

Nothing here calls a provider. Nothing here decides anything -- triage, the
investigation queue and the alert gate are other modules' work.
"""
from __future__ import annotations

from data import engine
from data.models import norm_address
from data.repo import safe

from . import contract

# How many rows go into one executemany. Bounded because a backfill can hand
# this thousands of events at once and a single statement that large is a
# lock held for as long as it takes.
_BATCH = 200

# The most rows `recent()` will return however much a caller asks for: the
# dashboard pages, and an unbounded SELECT * on this table is the one query
# that could stall the store the alert path shares.
_MAX_ROWS = 500

# Columns a source may fill, and which a second delivery therefore MERGES
# rather than overwrites. Generated from one list so the INSERT, its
# placeholders and the ON CONFLICT clause cannot drift apart -- two lists
# spelling one fact is the drift this codebase keeps paying for.
_OPTIONAL = (
    "block_or_slot", "tx_hash", "log_index", "wallet", "counterparty",
    "token", "contract", "pool", "deployer", "action", "amount", "usd_value",
    "price_usd", "market_cap_usd", "liquidity_usd", "venue", "launchpad",
    "confidence", "data_state", "evidence",
)

# Written on insert and never merged: identity (the key and what it is built
# from), `source` (the FIRST deliverer -- the later ones are counted in
# seen_count, not renamed over it), and `state`, which belongs to triage.
_FIXED = ("event_key", "chain", "event_type", "ts", "observed_at", "source",
          "priority", "state", "last_seen_at")

_COLS = _FIXED + _OPTIONAL

_ADDRESS_COLS = ("wallet", "counterparty", "token", "contract", "pool",
                 "deployer")
_NUMERIC_COLS = ("amount", "usd_value", "price_usd", "market_cap_usd",
                 "liquidity_usd")
_INT_COLS = ("block_or_slot", "log_index")

# `filtered_why` is absent on purpose: it is written by mark_filtered() and
# cleared by mark_promoted(), and a source that could set it would be a second
# owner of the one field that says why triage said no.
_MERGE = ", ".join(
    f"{c}=COALESCE(excluded.{c}, autonomous_events.{c})" for c in _OPTIONAL)

_INSERT = (
    f"INSERT INTO autonomous_events({','.join(_COLS)}) "
    f"VALUES({','.join('?' * len(_COLS))}) "
    f"ON CONFLICT (event_key) DO UPDATE SET {_MERGE}, "
    # The fact happened no later than the earliest claim about it: a backfill
    # carrying block time and a webhook carrying arrival time disagree, and
    # LEAST picks the one that is closer to when it actually happened.
    "ts=LEAST(autonomous_events.ts, excluded.ts), "
    "observed_at=LEAST(autonomous_events.observed_at, excluded.observed_at), "
    # A thin re-delivery arrives with priority 0. GREATEST stops it demoting
    # something a richer source already said was worth looking at.
    "priority=GREATEST(autonomous_events.priority, excluded.priority), "
    "last_seen_at=GREATEST(autonomous_events.last_seen_at, "
    "excluded.last_seen_at), "
    "seen_count=autonomous_events.seen_count + 1"
)


# ------------------------------------------------------------- coercion --

def _int(value):
    """An integer, or None. None is not zero: `log_index=0` is a real log and
    a missing one is not the first log of the transaction."""
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _num(value):
    """A float, or None. An unreadable amount is UNKNOWN, never 0 -- a 0 here
    is printed downstream as "bought nothing"."""
    if value is None or value == "":
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and out not in (float("inf"), float("-inf")) \
        else None


def _text(value):
    v = str(value).strip() if value is not None else ""
    return v or None


def _addr(chain: str, value):
    """One spelling per address, per chain.

    EVM lower-cased, Solana untouched, via the one function that decides it.
    It matters more here than in most places: the key is built from these, so
    a checksummed address from Blockscout and a lower-cased one from the RPC
    must fingerprint identically or the same fact gets two rows.
    """
    v = _text(value)
    return norm_address(chain, v) if v else None


# ------------------------------------------------------------ normalise --

def normalise(**fields) -> dict | None:
    """Build one canonical event dict, or None if it is not an event.

    Fills `event_key` from `contract.event_key` over the NORMALISED addresses,
    so two providers' casings of one transaction collapse. `bucket` (seconds)
    is passed through for stateful observations with no transaction of their
    own -- repeated polling inside one bucket is one observation.
    """
    chain = str(fields.get("chain") or "").strip().lower()
    etype = str(fields.get("event_type") or "").strip().upper()
    if not contract.is_chain(chain) or etype not in contract.EVENT_TYPES:
        # A fact with no chain or no known type cannot be keyed, filtered or
        # rendered. Rejecting it is better than storing a row no reader
        # understands and every count quietly includes.
        return None

    now = engine.now()
    ts = _int(fields.get("ts")) or now
    observed_at = _int(fields.get("observed_at")) or now

    out = {"chain": chain, "event_type": etype, "ts": ts,
           "observed_at": observed_at, "last_seen_at": observed_at}

    for col in _ADDRESS_COLS:
        out[col] = _addr(chain, fields.get(col))
    for col in _INT_COLS:
        out[col] = _int(fields.get(col))
    for col in _NUMERIC_COLS:
        out[col] = _num(fields.get(col))

    out["tx_hash"] = _text(fields.get("tx_hash"))
    out["action"] = _text(fields.get("action"))
    out["venue"] = (_text(fields.get("venue")) or "").lower() or None
    out["confidence"] = _text(fields.get("confidence"))
    out["source"] = _text(fields.get("source")) or "unknown"
    out["priority"] = _num(fields.get("priority")) or 0.0

    state = (_text(fields.get("state")) or contract.NEW).upper()
    out["state"] = state if state in contract.EVENT_STATES else contract.NEW

    # OBSERVED is the weakest honest reading and therefore the right default:
    # a thin re-delivery can only ever weaken a stronger claim a richer source
    # made, and can never invent one. A field that could not be READ is
    # UNAVAILABLE and belongs in `evidence` beside the field it failed for.
    dstate = (_text(fields.get("data_state")) or contract.S_OBSERVED).upper()
    out["data_state"] = dstate if dstate in contract.DATA_STATES \
        else contract.UNKNOWN

    evidence = fields.get("evidence")
    if isinstance(evidence, list):
        evidence = {"items": evidence}      # a dict, so a claim can be added
    elif not isinstance(evidence, dict):
        evidence = None

    launchpad = (_text(fields.get("launchpad")) or "").lower() or None
    if launchpad and launchpad not in contract.LAUNCHPADS:
        # The column is read as ATTRIBUTION. A name nothing recognises is a
        # claim about where a token launched, not a finding -- most often it
        # is a router or a symbol, which is exactly the mislabelling
        # contract.LAUNCHPADS exists to prevent. Keep the claim as evidence.
        evidence = dict(evidence or {})
        evidence["launchpad_claim"] = launchpad
        launchpad = None
    out["launchpad"] = launchpad
    out["evidence"] = evidence

    out["event_key"] = _text(fields.get("event_key")) or contract.event_key(
        chain, etype, tx_hash=out["tx_hash"], log_index=out["log_index"],
        token=out["token"], pool=out["pool"], wallet=out["wallet"], ts=ts,
        bucket=_int(fields.get("bucket")) or 0, source=out["source"])
    return out


def _ready(event) -> dict | None:
    """Normalise whatever a caller hands in. Idempotent, so `record()` takes
    a raw dict and the output of `normalise()` alike."""
    if not isinstance(event, dict):
        return None
    return normalise(**event)


def _params(event: dict) -> tuple:
    return tuple(engine.encode(event.get(c)) if c == "evidence"
                 else event.get(c) for c in _COLS)


# --------------------------------------------------------------- writes --

@safe({"id": None, "new": False})
def record(event: dict) -> dict:
    """Upsert one event. A re-delivery bumps a row, it never adds one.

    The same fact reaches this function by webhook, by poll, by backfill and
    by retry-after-restart. They all produce one `event_key` (source is not
    part of it), so they all land on one row: `seen_count` goes up,
    `last_seen_at` moves, and the row keeps its original id -- which is what
    lets an investigation keep pointing at the event that triggered it.

    THE COALESCE DIRECTION IS THE WHOLE MERGE. Every mergeable column is
    written `COALESCE(excluded.x, autonomous_events.x)`: a value arriving now
    wins, and a NULL arriving now leaves what is stored alone. Backwards --
    `COALESCE(autonomous_events.x, excluded.x)` -- the first delivery would
    freeze the row and a later enrichment could never fill anything in; taken
    literally without the COALESCE at all, a thin re-delivery would blank the
    usd_value, the market cap and the deployer a richer source had already
    found. Both have shipped in this codebase, on other tables.

    `state` and `source` are not merged: triage owns one, and the other names
    who told us FIRST. `ts` and `observed_at` take the earliest claim and
    `priority` the highest, so no delivery can walk an event backwards.

    Returns {"id", "new"}. `new` is read back from `seen_count` that the
    upsert itself maintained, not from a SELECT taken before the write, so two
    workers racing on one fact cannot both be told they inserted it.
    """
    ev = _ready(event)
    if not ev:
        return {"id": None, "new": False}
    engine.execute(_INSERT, _params(ev), write=True)
    row = engine.one(
        "SELECT id, seen_count FROM autonomous_events WHERE event_key=?",
        (ev["event_key"],))
    if not row:
        return {"id": None, "new": False}
    return {"id": int(row["id"]), "new": int(row["seen_count"] or 1) == 1}


@safe({"new": 0, "repeat": 0, "rejected": 0})
def record_many(events) -> dict:
    """The same upsert for a batch, in chunks, with two statements per chunk.

    Not a loop over `record()`: a backfill hands this thousands of events and
    one provider-free write per event is still one round trip per event.
    Duplicates INSIDE the batch are collapsed before the write, because
    executemany would otherwise apply the conflict clause to a row the same
    statement is still inserting.
    """
    ready: dict[str, dict] = {}
    rejected = 0
    repeat = 0
    for raw in (events or []):
        ev = _ready(raw)
        if not ev:
            rejected += 1
            continue
        if ev["event_key"] in ready:
            repeat += 1                 # the same fact twice in one batch
            continue
        ready[ev["event_key"]] = ev

    new = 0
    keys = list(ready)
    for i in range(0, len(keys), _BATCH):
        chunk = keys[i:i + _BATCH]
        engine.executemany(_INSERT, [_params(ready[k]) for k in chunk])
        marks = ",".join("?" * len(chunk))
        # seen_count==1 means this pass inserted it. A row the read misses is
        # counted in neither: an unread row is not a known repeat.
        for row in engine.query(
                f"SELECT seen_count FROM autonomous_events "
                f"WHERE event_key IN ({marks})", tuple(chunk)) or []:
            if int(row["seen_count"] or 1) == 1:
                new += 1
            else:
                repeat += 1
    return {"new": new, "repeat": repeat, "rejected": rejected}


@safe(False)
def mark_filtered(event_id: int, why: str) -> bool:
    """Triage said no, and `why` records which rule said it.

    A filter with no reason is not recorded at all: "filtered" with an empty
    reason is indistinguishable from a row nothing ever looked at, and the
    dashboard would show a decision nobody can explain.

    A PROMOTED event is never walked back -- an investigation is already
    pointing at it, and filtering it would orphan that.
    """
    reason = _text(why)
    if not event_id or not reason:
        return False
    return engine.affected(
        "UPDATE autonomous_events SET state=?, filtered_why=? "
        "WHERE id=? AND state<>?",
        (contract.FILTERED, reason[:240], int(event_id),
         contract.PROMOTED)) > 0


@safe(False)
def mark_promoted(event_id: int) -> bool:
    """This event earned an investigation.

    `filtered_why` is cleared with it: a richer second delivery can promote
    something an earlier, thinner one filtered, and leaving the old reason on
    the row would have the card explain a decision that was reversed.

    Returns True only when THIS call changed the row. False means it was
    already promoted or does not exist -- not a failure, and not a licence to
    open a second investigation: `contract.investigation_key` owns that.
    """
    if not event_id:
        return False
    return engine.affected(
        "UPDATE autonomous_events SET state=?, filtered_why=NULL "
        "WHERE id=? AND state<>?",
        (contract.PROMOTED, int(event_id), contract.PROMOTED)) > 0


# ---------------------------------------------------------------- reads --

def _row(row: dict) -> dict:
    out = dict(row)
    out["evidence"] = engine.decode(out.get("evidence"))
    return out


@safe(None)
def get(event_id: int) -> dict | None:
    if not event_id:
        return None
    row = engine.one("SELECT * FROM autonomous_events WHERE id=?",
                     (int(event_id),))
    return _row(row) if row else None


@safe(None)
def by_key(event_key: str) -> dict | None:
    """The row for a fact, by the key the deduper computed for it."""
    key = _text(event_key)
    if not key:
        return None
    row = engine.one("SELECT * FROM autonomous_events WHERE event_key=?",
                     (key,))
    return _row(row) if row else None


@safe([])
def recent(chain=None, event_type=None, state=None, limit: int = 100,
           offset: int = 0) -> list:
    """The newest events, by when the engine SAW them."""
    where, params = [], []
    if chain:
        where.append("chain=?")
        params.append(str(chain).strip().lower())
    if event_type:
        where.append("event_type=?")
        params.append(str(event_type).strip().upper())
    if state:
        where.append("state=?")
        params.append(str(state).strip().upper())
    sql = "SELECT * FROM autonomous_events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    # id breaks the tie: two events observed in the same second would
    # otherwise page in an order the store is free to change, and a dashboard
    # paging through them would show one row twice and skip another.
    sql += " ORDER BY observed_at DESC, id DESC LIMIT ? OFFSET ?"
    params.append(max(1, min(int(limit or 100), _MAX_ROWS)))
    params.append(max(0, int(offset or 0)))
    return [_row(r) for r in engine.query(sql, tuple(params)) or []]


@safe([])
def pending(limit: int = 50, chain=None) -> list:
    """NEW events, the ones triage has not read yet.

    Highest priority first, then OLDEST first: at equal priority a burst must
    not starve the events that arrived before it, which is how a queue quietly
    stops draining its tail.
    """
    where, params = ["state=?"], [contract.NEW]
    if chain:
        where.append("chain=?")
        params.append(str(chain).strip().lower())
    params.append(max(1, min(int(limit or 50), _MAX_ROWS)))
    return [_row(r) for r in engine.query(
        "SELECT * FROM autonomous_events WHERE " + " AND ".join(where) +
        " ORDER BY priority DESC, observed_at ASC, id ASC LIMIT ?",
        tuple(params)) or []]


@safe({})
def counts(hours: int = 24) -> dict:
    """What the engine has seen lately, for the dashboard.

    Windowed on `observed_at`, not `ts`: a backfill reading a week-old block
    is work done today, and counting it under last week would show an engine
    that had gone quiet when it had not.
    """
    window = max(1, int(hours or 24))
    since = engine.now() - window * 3600

    def _group(column: str, known=()) -> dict:
        out = {k: 0 for k in known}
        for row in engine.query(
                f"SELECT {column} AS k, COUNT(*) AS n FROM autonomous_events "
                f"WHERE observed_at >= ? GROUP BY {column}", (since,)) or []:
            out[row["k"] or contract.UNKNOWN] = int(row["n"] or 0)
        return out

    # States and chains are a fixed, short list, so a zero is reported as a
    # zero rather than as a missing key the dashboard has to guess at. Types
    # are not: twenty-one keys of nothing would bury the handful that fired.
    by_state = _group("state", contract.EVENT_STATES)
    return {
        "hours": window,
        "since": since,
        "total": sum(by_state.values()),
        "by_state": by_state,
        "by_chain": _group("chain", contract.CHAINS),
        "by_type": _group("event_type"),
    }
