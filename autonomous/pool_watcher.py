"""The first real watcher: pools and creations, turned into canonical events.

It polls NOTHING. `services/deploy_feed.py` already reads GeckoTerminal's
new-pool feed on all five chains every 60s, and `services/deploy_mints.py`
already reads first mints on the three chains whose RPC will serve an
address-less log query. Both write `deployments`, which is the canonical
owner of "a token appeared". A second poller here would double the provider
spend, draw the 429 the feed's page pacing exists to avoid, and produce a
rival record of the same launches -- so this module reads what is already
STORED and nothing else.

WHAT IT EMITS
-------------
One `deployments` row becomes up to two events, because a pool and a creation
are different facts about the same token and the store merges them onto one
row:

    POOL_CREATED   the row has a pool. Somebody can buy this.
    TOKEN_CREATED  the row carries creation evidence -- a first mint, or a
                   creation the resolver proved.

A row with neither is read, counted and passed over rather than turned into a
claim: `deployments` holds rows the mint scan saw before a pool existed, and
"a token exists" with no pool and no mint tx is not an event, it is a gap.

THE CURSOR, AND WHY IT MOVES LAST
---------------------------------
`autonomous_watchers.cursor` holds `(detected_at, id)` of the last row that
was turned into events AND acknowledged by the writer. It advances after the
writes, never before, and it stops at the first row that was not acknowledged.
The asymmetry is deliberate: a cursor left behind costs a re-read, and every
event key is deterministic so the re-read collapses onto the same rows -- a
cursor moved too far loses those pools permanently, because nothing ever looks
at that window again.

`data_state` ON THESE EVENTS
----------------------------
It describes the ATTRIBUTION, which is the only claim on a pool event that
could be wrong: the pool and the token are read from a stored row and are not
in doubt. UNKNOWN means no launchpad could be named from evidence. The
strength of the creation evidence travels in `evidence` under the pipeline's
own state names (`creation_state`, `kind`) rather than being flattened into
this column, so a reader can tell "minted" from "creation proven".
"""
from __future__ import annotations
from audit.redact import redact

import time

from audit import chains
from data import engine
from data.models import norm_address
from data.repo import safe
from intel import launchpads
from services import deploy_feed, deploy_mints

from autonomous import contract, events

# One watcher row, over all five chains, because the cursor is a position in
# `deployments` ordered by detection time and that ordering is already shared.
# Per-chain watchers would buy isolation from a failing chain, and there is no
# chain to fail here: the only thing this watcher can fail at is a local
# write, which fails identically for all five.
WATCHER_ID = "pool/all"
WATCHER_NAME = "Pools and creations, from the stored deployment feed"
WATCHER_EVENTS = (contract.POOL_CREATED, contract.TOKEN_CREATED)

# Both spellings are real. `deploy_feed` writes "geckoterminal/new_pools";
# "gt_new_pools" is what the docs, the worker's own summary and the older
# stored rows call the same feed. Matching only one of them silently labelled
# half the pool events with the mint scanner's source.
POOL_SOURCES = ("geckoterminal/new_pools", "gt_new_pools")
MINT_SOURCES = (deploy_mints.SOURCE,)

# How far back a watcher with no cursor starts. `deployments` holds every
# launch this bot has ever seen -- six figures of them -- and sweeping that
# history would fill the event store with dead launches nobody can act on
# before a single live one arrived. The return dict says `cold_start` so the
# gap is reported rather than read as "there were no pools".
COLD_START_SECONDS = 3600


def _num(v):
    """A stored REAL that may be NULL. None stays None; it is not a zero."""
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------ the watcher --

@safe(False)
def ensure_watcher() -> bool:
    """Register the watcher row. Idempotent, and never resets what it holds.

    The conflict branch refreshes only the DEFINITION -- name, kind, scope,
    which events it produces. It deliberately leaves `cursor`, `status`,
    `events_seen` and `last_error` alone: a deploy that re-ran this and reset
    the cursor would re-sweep from cold, and one that reset the status would
    silently resurrect a watcher an operator had PAUSED.
    """
    now = _now()
    return engine.execute(
        "INSERT INTO autonomous_watchers(watcher_id,name,kind,scope_type,"
        "scope_id,chain,source,venue,event_types,status,config,priority,"
        "cooldown_s,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (watcher_id) DO UPDATE SET name=excluded.name, "
        "kind=excluded.kind, scope_type=excluded.scope_type, "
        "source=excluded.source, event_types=excluded.event_types, "
        "updated_at=excluded.updated_at",
        (WATCHER_ID, WATCHER_NAME, contract.POOL, contract.SCOPE_ALL,
         None, None, ",".join((*POOL_SOURCES[:1], *MINT_SOURCES)), None,
         engine.encode(list(WATCHER_EVENTS)), contract.ACTIVE,
         engine.encode({"reads": "deployments", "polls": False}),
         5, 0, now, now), write=True)


@safe(None)
def _watcher() -> dict | None:
    return engine.one(
        "SELECT watcher_id, status, cursor, events_seen, last_seen_at "
        "FROM autonomous_watchers WHERE watcher_id=?", (WATCHER_ID,))


def _position(row: dict | None) -> tuple[int, int, bool]:
    """Where the last sweep got to, as (detected_at, id, cold_start)."""
    got = engine.decode((row or {}).get("cursor"))
    if isinstance(got, dict) and got.get("detected_at") is not None:
        try:
            return int(got["detected_at"]), int(got.get("id") or 0), False
        except (TypeError, ValueError):
            pass
    return _now() - COLD_START_SECONDS, 0, True


@safe(False)
def _advance(detected_at: int, row_id: int, *, seen: int) -> bool:
    """Move the cursor to a row whose events are already written."""
    now = _now()
    return engine.execute(
        "UPDATE autonomous_watchers SET cursor=?, last_seen_at=?, "
        "updated_at=?, events_seen=events_seen+? WHERE watcher_id=?",
        (engine.encode({"detected_at": int(detected_at), "id": int(row_id)}),
         now, now, int(seen), WATCHER_ID), write=True)


@safe(False)
def _status(status: str, error: str | None = None) -> bool:
    """DEGRADED with a reason, or ACTIVE with the reason cleared.

    `error` is redacted on the way in. Nothing this watcher reads carries a
    credential, but the rule is that no error string anywhere reaches storage
    unredacted, and an exception text is exactly where one would arrive.
    """
    now = _now()
    return engine.execute(
        "UPDATE autonomous_watchers SET status=?, last_error=?, updated_at=? "
        "WHERE watcher_id=?",
        (status, redact(error)[:200] if error else None, now, WATCHER_ID),
        write=True)


# ------------------------------------------------------------ attribution --

def attribute(row: dict) -> dict:
    """Venue and launchpad for one deployment row, from EVIDENCE only.

    A launchpad may be claimed from the creation program, the factory, the
    pool creation instruction, the curve, launchpad metadata, or a provider
    that names it. `intel/launchpads.py` already reaches those and the result
    is stored on the row as `protocol`, `protocol_confidence` and
    `protocol_method`, so this reads that verdict rather than attributing
    anything a second time -- two attributors over one row will drift, and the
    one with fewer callers is always the one that drifts wrong.

    What it will NOT claim from, and why each one is named:

    * a token's NAME, SYMBOL or website. Anyone can call a token anything;
      `intel/launchpads.py` matches provider aliases against provider
      METADATA for this reason, never against the token's own strings.
    * a pool VENUE. Where a token trades is not where it was born, which is
      why `pool_venue` attribution is WEAK in that module's own ranking, and
      why a venue-strength verdict is reported here as a venue and not as a
      launchpad.
    * Jupiter ROUTING. A swap routed through Jupiter says nothing whatsoever
      about a token's origin, and reading it as attribution would label most
      of Solana as one launchpad. Jupiter Studio -- an actual launchpad -- is
      a different thing and is in `contract.LAUNCHPADS`; routing is not, and
      the membership test below is what keeps them apart.

    When the evidence names none, `launchpad` is None and `data_state` is
    UNKNOWN. Not a guess, and not a default: "we could not tell" and "it was
    launched nowhere" are different sentences.
    """
    venue = (row.get("venue") or "").strip().lower() or None
    method = (row.get("protocol_method") or "").strip() or None
    out = {"venue": venue, "launchpad": None, "confidence": None,
           "method": method, "data_state": contract.UNKNOWN, "why": ""}

    key = (row.get("protocol") or "").strip().lower()
    if not key:
        out["why"] = ("no creation program, factory or provider metadata "
                      "named one")
        return out
    # One spelling per platform: "launchlab" and "bonk_fun" are the same
    # place, and a stored row may carry either.
    key = launchpads.KEY_ALIASES.get(key, key)

    conf = (row.get("protocol_confidence") or "").strip().lower()
    if method == launchpads.BY_VENUE or conf in (
            "", launchpads.NONE, launchpads.WEAK):
        out["why"] = (f"venue-strength attribution only "
                      f"({conf or 'none'}); a venue is not an origin")
        return out
    if conf not in (launchpads.CONF_VERIFIED, launchpads.CONF_PROVIDER):
        out["why"] = f"attribution confidence {conf!r} is not one we read"
        return out
    # RETIRED platforms and the routing entries live in `intel/launchpads.py`
    # too, so membership in the package's own tuple is the gate rather than
    # "the row named something".
    if key not in contract.LAUNCHPADS:
        out["why"] = f"{key} is not a launchpad this package attributes to"
        return out

    out.update(launchpad=key, confidence=conf,
               data_state=contract.S_OBSERVED,
               why=f"{method or 'stored attribution'} at {conf} confidence")
    return out


# ----------------------------------------------------------- the emission --

def _sources(row: dict) -> list:
    """Every feed that has seen this row, newest writer included."""
    got = engine.decode(row.get("sources"))
    out = [s for s in got if s] if isinstance(got, list) else []
    src = row.get("source")
    if src and src not in out:
        out.append(src)
    return out


def _has_creation_evidence(row: dict, sources: list) -> bool:
    """Whether this row says anything about the token coming into existence.

    A pool is not a creation: a token can get its first pool hours after it
    was made, and on Solana and BNB the pool feed is all there is. So the test
    is for the mint scanner's own evidence, never for the presence of a row.
    """
    return bool(
        row.get("creation_tx") or row.get("first_mint_tx")
        or row.get("creation_state")
        or any(s in MINT_SOURCES for s in sources))


def _priority(row: dict) -> float:
    """Where this event sits in a bounded queue. An ORDERING, not a verdict.

    Triage decides whether anything is interesting; this only keeps a
    tradeable, freshly-detected pool ahead of a stale dust one when the queue
    is longer than the budget. Both thresholds are `deploy_feed`'s own, so
    there is one definition of "tradeable" and one of "fresh" rather than a
    second pair drifting here.

    An unknown liquidity earns nothing and is never written as a zero -- it
    simply fails a comparison against a positive floor.
    """
    p = 0.0
    liq = _num(row.get("liq_usd"))
    if liq is not None and liq >= deploy_feed.MIN_LIQ_USD:
        p += 2.0
    made, seen = row.get("deployed_at"), row.get("detected_at")
    if made and seen and (int(seen) - int(made)) <= deploy_feed.FRESH_SECONDS:
        p += 2.0
    return p


def _emit(row: dict, attr: dict, event_type: str, sources: list) -> bool:
    """One row -> one canonical event. True when the writer acknowledged it."""
    chain = row.get("chain")
    pool_src = next((s for s in sources if s in POOL_SOURCES), None)
    mint_src = next((s for s in sources if s in MINT_SOURCES), None)

    if event_type == contract.POOL_CREATED:
        # The feed that saw the POOL, not whichever feed touched the row
        # last: an event's source has to name the claim it came from, and a
        # merged row's `source` column is simply the most recent writer.
        source = pool_src or row.get("source")
        # Never `time.time()`. The key for an event with no transaction is
        # built from the subject and this stamp, so a clock reading here
        # would mint a new key on every sweep and the dedupe the whole
        # package rests on would silently do nothing.
        ts = row.get("deployed_at") or row.get("detected_at")
        tx, block = None, None
    else:
        source = mint_src or row.get("source")
        ts = (row.get("first_mint_at") or row.get("deployed_at")
              or row.get("detected_at"))
        tx = (row.get("creation_tx") or row.get("first_mint_tx")
              or row.get("deploy_tx"))
        block = row.get("deploy_block") or row.get("first_mint_block")

    evidence = {
        "deployment_id": row.get("id"),
        "watcher": WATCHER_ID,
        "kind": row.get("kind"),
        "sources": sources,
        "first_source": row.get("first_source"),
        # The pipeline's own words for how sure it is the token was created
        # in that transaction. Carried verbatim: a first mint is evidence,
        # not a verdict, and flattening the two into one boolean here is how
        # "minted" would start reading as "created".
        "creation_state": row.get("creation_state"),
        "factory": row.get("factory") or None,
        "protocol_evidence": row.get("protocol_evidence") or None,
        # A LABEL, for a human reading the row. Never attribution evidence --
        # see `attribute`.
        "symbol": row.get("symbol") or None,
        # Fully diluted valuation, which is not a market cap. It is kept here
        # under its own name instead of being written to `market_cap_usd`,
        # where a card would read it as one.
        "fdv_usd": _num(row.get("fdv_usd")),
        "attribution": {k: attr[k] for k in
                        ("launchpad", "confidence", "method", "why")},
    }

    # normalise() builds and keys the canonical event; record() persists one
    # dict. Calling record(chain, type, **fields) was a signature this module
    # assumed and `events` never offered -- the whole sweep failed silently
    # into a @safe wrapper, so the watcher reported rows read and stored none.
    ev = events.normalise(
        chain=chain, event_type=event_type,
        ts=int(ts) if ts else None,
        observed_at=int(row.get("detected_at") or ts or _now()),
        token=norm_address(chain, row.get("token")) or None,
        # Pool addresses arrive from the feed as the provider spelled them
        # and `deployments` stores them unfolded, so the fold happens here.
        # EVM only: norm_address leaves base58 alone, and folding a Solana
        # address would be a different pool.
        pool=norm_address(chain, row.get("pool")) or None,
        deployer=row.get("deployer") or None,
        tx_hash=tx or None,
        block_or_slot=int(block) if block else None,
        venue=attr["venue"],
        launchpad=attr["launchpad"],
        liquidity_usd=_num(row.get("liq_usd")),
        source=source or "deployments",
        confidence=attr["confidence"],
        data_state=attr["data_state"],
        priority=_priority(row),
        evidence=evidence,
    )
    if not ev:
        return False
    got = events.record(ev)
    return bool(got and got.get("id"))


def _emit_row(row: dict, out: dict) -> bool:
    """Every event this row owes. False when a write was not acknowledged."""
    attr = attribute(row)
    sources = _sources(row)

    if row.get("pool"):
        if not _emit(row, attr, contract.POOL_CREATED, sources):
            return False
        out["pool_created"] += 1
        out["emitted"] += 1
    if _has_creation_evidence(row, sources):
        if not _emit(row, attr, contract.TOKEN_CREATED, sources):
            return False
        out["token_created"] += 1
        out["emitted"] += 1
    return True


# ---------------------------------------------------------------- the pass --

_COLUMNS = (
    "id, chain, token, pool, symbol, deployer, deployed_at, detected_at, "
    "source, first_source, sources, kind, deploy_tx, deploy_block, "
    "first_mint_tx, first_mint_block, first_mint_at, creation_tx, "
    "creation_state, protocol, protocol_confidence, protocol_method, "
    "protocol_evidence, venue, factory, fdv_usd, liq_usd"
)


def _batch(after_ts: int, after_id: int, limit: int) -> list[dict]:
    """The next rows after the cursor, oldest first.

    The columns are named rather than `SELECT *` because this is a read of
    another module's table: a column added there arrives here with a meaning
    this module has not been taught, and a watcher that quietly starts
    carrying it into an event is a claim nobody wrote.

    `id` breaks the tie on `detected_at`. Without it two rows stored in the
    same second are not separable by the cursor, and the pass either re-reads
    one forever or steps over the other.
    """
    return engine.query(
        f"SELECT {_COLUMNS} FROM deployments "
        "WHERE detected_at > ? OR (detected_at = ? AND id > ?) "
        "ORDER BY detected_at ASC, id ASC LIMIT ?",
        (int(after_ts), int(after_ts), int(after_id), int(limit)))


def sweep(limit: int = 200, since_ts: int | None = None) -> dict:
    """Turn stored deployments into canonical events. Never raises.

    Bounded by `limit` rows per pass -- the feeds together add roughly forty
    rows a minute across all five chains, so a minute's pass at the default
    has headroom without ever reading an unbounded window.

    `since_ts` re-reads a window deliberately (a backfill, or an operator
    checking what a past hour produces). It does NOT move the cursor: a
    backfill that wrote the cursor backwards would re-emit everything after
    it, and a cursor is only allowed to go forwards. Re-reading is otherwise
    free of consequence because every event key is deterministic.
    """
    out = {"enabled": True, "status": contract.ACTIVE, "read": 0,
           "emitted": 0, "pool_created": 0, "token_created": 0, "skipped": 0,
           "advanced": False, "cold_start": False, "cursor": None,
           "error": None}

    # Off is a first-class state. Nothing else in the bot depends on this
    # pass having run, which is what keeps the subsystem beside the product.
    if not contract.engine_enabled():
        out["enabled"] = False
        out["status"] = contract.DISABLED
        return out

    ensure_watcher()
    w = _watcher() or {}
    status = w.get("status") or contract.ACTIVE
    if status in (contract.PAUSED, contract.DISABLED, contract.EXPIRED):
        out["status"] = status
        return out

    after_ts, after_id, cold = _position(w)
    if since_ts is not None:
        after_ts, after_id, cold = int(since_ts), 0, False
    out["cold_start"] = cold
    out["cursor"] = {"detected_at": after_ts, "id": after_id}

    try:
        rows = _batch(after_ts, after_id, max(1, int(limit)))
    except Exception as e:                               # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {redact(e)[:120]}"
        out["status"] = contract.DEGRADED
        _status(contract.DEGRADED, out["error"])
        return out
    out["read"] = len(rows)

    last = None
    for row in rows:
        if not contract.is_chain(row.get("chain")):
            # A chain this package does not know can never become an honest
            # event, so it is consumed rather than left to stall the cursor
            # forever -- but it is COUNTED, because a rising `skipped` is the
            # only sign that the store holds something this watcher cannot
            # read.
            out["skipped"] += 1
            last = row
            continue
        try:
            ok = _emit_row(row, out)
        except Exception as e:                           # noqa: BLE001
            out["error"] = f"{type(e).__name__}: {redact(e)[:120]}"
            break
        if not ok:
            out["error"] = "the event writer did not acknowledge a row"
            break
        # Only now. Everything this row owed is written, so the cursor may
        # pass it; the first row that failed above leaves `last` where it was
        # and the next pass starts there again.
        last = row

    if last is not None and since_ts is None:
        out["advanced"] = _advance(int(last.get("detected_at") or after_ts),
                                   int(last.get("id") or after_id),
                                   seen=out["emitted"])
        if out["advanced"]:
            out["cursor"] = {"detected_at": int(last.get("detected_at")
                                                or after_ts),
                             "id": int(last.get("id") or after_id)}

    out["status"] = contract.DEGRADED if out["error"] else contract.ACTIVE
    _status(out["status"], out["error"])
    return out


# ------------------------------------------------------------- what we see --

def coverage() -> dict:
    """Per chain, what pool and creation discovery this watcher really has.

    Read from the capability set and from the mint scanner's measured
    coverage, not written down here: a hardcoded table is a second answer to
    a question `audit/chains.py` already owns, and the two would disagree the
    first time a chain gained an endpoint.

    PARTIAL is the important verdict. Solana and BNB have a pool feed and no
    creation feed at all -- Solana's token program emits more than a hundred
    signatures a second, and no free BNB RPC will answer an address-less log
    query -- so on those two a token with no pool is invisible to this
    watcher. Reporting that as SUPPORTED would claim chain-wide creation
    coverage the data cannot support, which is the same failure as printing a
    silence as a finding.
    """
    out = {}
    for ch in chains.ALL:
        if not contract.is_chain(ch.key):
            continue
        feed = ch.can(chains.DEPLOY_FEED)
        measured = deploy_mints.COVERAGE.get(ch.key) or {}
        creation = str(measured.get("creation") or "").lower()

        pools = contract.SUPPORTED if feed else contract.UNAVAILABLE
        if not measured:
            # Not measured is not "none". A chain nobody benchmarked gets
            # UNKNOWN and says so, rather than being reported as having no
            # creation feed.
            creations, note = contract.UNKNOWN, "creation coverage not measured"
        elif creation == "full":
            creations = contract.SUPPORTED
            note = f"creations via {measured.get('via') or 'the mint scan'}"
        else:
            creations = contract.UNAVAILABLE
            note = (measured.get("note")
                    or "no chain-wide creation feed; pools only")

        if not feed:
            state = contract.UNAVAILABLE
            note = "no chain-wide pool feed on this chain"
        elif creations == contract.SUPPORTED:
            state = contract.SUPPORTED
        else:
            state = contract.PARTIAL

        out[ch.key] = {"state": state, "pools": pools, "creations": creations,
                       "via": measured.get("via"), "note": note}
    return out
