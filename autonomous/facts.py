"""What the store already knows, read once per pass and shared.

Every watcher in this package answers the same few questions -- how much is
this wallet worth, how long was it quiet, has this deployer shipped before --
and a pool investigation, a wallet event and a token event arriving from the
same launch would otherwise each ask them separately. Section 25 of the brief
calls that out by name, so the answers live here behind one coalescing cache
that the engine clears at the top of every pass.

Two rules this module exists to keep:

* **One canonical owner.** The category bands (whale $100K, rich $20K,
  crossed with dormant and freshie) belong to `services/wallet_discovery.py`
  and are NOT restated here. This module only translates stored rows into the
  shape `category_of` reads, exactly as `wallet_intel.categorise` does for
  /walletcheck. A second copy of the bands is the drift the repo keeps
  writing rules about.
* **Unknown is not zero.** Every reading returned from here carries its own
  data state. A wallet with no stored worth is UNKNOWN and never $0, a wallet
  with no last activity makes no dormancy claim at all, and a wallet whose
  history was not fully read is never called fresh -- an unread past is not a
  short one.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import norm_address, safe

from . import contract as c

# The cache is per PASS, not per process: the engine calls `new_pass()` before
# it runs any watcher, so nothing here can answer with a fact from a minute
# ago. Capped as well as cleared, because a pass that sweeps a launch burst
# can touch thousands of wallets and an uncapped memo is the unbounded memory
# growth section 41 asks about.
_CACHE: dict = {}
_CAP = 4000


def new_pass() -> None:
    """Forget everything. Called once per engine pass, before any watcher."""
    _CACHE.clear()


def _memo(key, build):
    if key in _CACHE:
        return _CACHE[key]
    got = build()
    if len(_CACHE) < _CAP:
        _CACHE[key] = got
    return got


def cache_size() -> int:
    return len(_CACHE)


# ------------------------------------------------------------- cursors ---
#
# Every watcher advances through a table the bot already writes, so they all
# keep the same two numbers: the timestamp it reached and the row id it
# reached within that second. The id half is what stops a row sharing its
# second with the cursor from being read twice -- or, worse, skipped.

def since(watcher: dict | None) -> tuple[int, int]:
    """(ts, id) the given watcher last reached. (0, 0) for a cold start."""
    got = engine.decode((watcher or {}).get("cursor"))
    if isinstance(got, dict):
        try:
            return int(got.get("ts") or 0), int(got.get("id") or 0)
        except (TypeError, ValueError):
            pass
    return 0, 0


def at(ts, row_id) -> str:
    """The cursor value to store. Encoded here so every watcher spells it the
    same way and `watchers.touch` can store it without knowing the shape."""
    return engine.encode({"ts": int(ts or 0), "id": int(row_id or 0)})


def cold_start(watcher: dict | None, window_s: int, now: int) -> tuple[int, int]:
    """Where to begin when a watcher has never run.

    A watcher created a moment ago must not read its table from the beginning
    of time: on a live store that is every trade the bot has ever recorded
    arriving as "new" in one pass. It starts a bounded window back, which is
    the same choice `pool_watcher` makes and for the same reason.
    """
    ts, row_id = since(watcher)
    if ts or row_id:
        return ts, row_id
    return max(0, int(now) - int(window_s)), 0


@safe((0, 0))
def cold_start_id(watcher: dict | None, table: str, now: int,
                  window: int = 24 * 3600) -> tuple[int, int]:
    """Where to begin in a table whose timestamp column is NULLABLE.

    `funding_edges.ts` may be NULL, and a cursor comparing on the timestamp
    would put every one of those rows permanently behind it -- read once on
    the first pass and never again, or never read at all. The row id is
    monotonic on insert and is not nullable, so it is the honest cursor for
    such a table. A cold start begins at the CURRENT maximum: a watcher that
    has never run is here to see what happens next, not to replay the archive.
    """
    ts, row_id = since(watcher)
    if ts or row_id:
        return ts, row_id
    # The same bounded window every other watcher cold-starts with, expressed
    # in ids: the lowest id whose stamp is inside it. Falling back to the
    # CURRENT maximum rather than to zero, because a table whose stamps are
    # all NULL would otherwise be replayed from the beginning on first boot --
    # which for a mature store is every edge it has ever recorded arriving as
    # new in one pass.
    floor = engine.scalar(
        f"SELECT MIN(id) AS n FROM {table} WHERE COALESCE(ts,0)>=?",
        (max(0, int(now) - int(window)),))
    if floor:
        return 0, max(0, int(floor) - 1)
    top = engine.scalar(f"SELECT MAX(id) AS n FROM {table}", default=0) or 0
    return 0, int(top)


def page(sql: str, params: tuple, limit: int) -> list:
    """One bounded page. Never an unbounded read of another module's table."""
    return engine.query(sql + " LIMIT ?", (*params, max(1, int(limit)))) or []


# ------------------------------------------------------- wallet identity ---

_WALLET_COLS = ("first_tx_ts, last_tx_ts, tx_count, tx_count_exact, "
                "worth_usd, worth_kind, funder")


@safe({})
def wallets(chain: str, addrs) -> dict:
    """The stored identity row for each address, keyed by address.

    One query for the whole page rather than one per row: a pass over four
    hundred trades is four hundred wallets, and a per-row lookup here is the
    difference between a pass that costs one query and one that costs four
    hundred.
    """
    want = []
    out: dict = {}
    for a in addrs or []:
        addr = norm_address(chain, a) if a else None
        if not addr:
            continue
        key = ("wallet", chain, addr)
        if key in _CACHE:
            out[addr] = _CACHE[key]
        elif addr not in want:
            want.append(addr)
    if not want:
        return out
    # Chunked: a store has a parameter ceiling and a launch burst can carry
    # more wallets than SQLite will take in one IN list.
    for i in range(0, len(want), 200):
        chunk = want[i:i + 200]
        marks = ",".join("?" for _ in chunk)
        rows = engine.query(
            f"SELECT address, {_WALLET_COLS} FROM wallets "
            f"WHERE chain=? AND address IN ({marks})", (chain, *chunk)) or []
        seen = {}
        for r in rows:
            seen[r["address"]] = dict(r)
        for addr in chunk:
            row = seen.get(addr) or {}
            out[addr] = row
            if len(_CACHE) < _CAP:
                _CACHE[("wallet", chain, addr)] = row
    return out


@safe({})
def previous_activity(chain: str, pairs) -> dict:
    """The newest trade each wallet made BEFORE the given moment.

    `pairs` is [(wallet, before_ts)]. Returns {wallet: ts or None}. This is
    the wallet's own rhythm as this bot recorded it, which is the only
    dormancy evidence available without a provider read.
    """
    out: dict = {}
    for wallet, before in pairs or []:
        addr = norm_address(chain, wallet) if wallet else None
        if not addr or not before:
            continue
        key = ("prev", chain, addr, int(before))
        out[addr] = _memo(key, lambda a=addr, b=before: engine.scalar(
            "SELECT MAX(ts) AS t FROM trades WHERE chain=? AND wallet=? "
            "AND ts<?", (chain, a, int(b))))
    return out


# --------------------------------------------------------- the category ---
#
# The bands are NOT here. `wallet_discovery` owns them, `wallet_intel`
# translates a /walletcheck report into the shape they read, and this does the
# same job for a stored row -- so the tag an autonomous event carries and the
# tag on the wallet page come from one function and cannot disagree.

# How long a silence a stored `last_tx_ts` may be trusted to describe.
# `wallets.last_tx_ts` is refreshed whenever the bot reads a wallet, so a stale
# one describes the last time we LOOKED rather than the last time it moved.
# Past this the row still says what it saw, and the dormancy claim is dropped.
LAST_SEEN_TRUST_S = 180 * 86400


def _fresh_days() -> int:
    from services.wallet_intel import FRESH_WALLET_DAYS
    return int(FRESH_WALLET_DAYS)


def category(facts: dict | None, *, position_usd=None, at_ts: int | None = None,
             previous_ts=None, now: int | None = None) -> dict:
    """The owner's category for one wallet, with the state of every input.

    Returns the category, the groups it belongs to, what its size was measured
    on, and -- importantly -- `why` for each thing it could NOT claim. A
    missing category here means "nothing stored makes this wallet notable",
    which is a different sentence from "this wallet is ordinary", and the
    caller has to be able to tell them apart.
    """
    from services import wallet_discovery as wd

    now = int(now or time.time())
    facts = facts or {}
    at_ts = int(at_ts or now)
    unknown = []

    # Dormancy: the gap from the wallet's last KNOWN activity to this moment.
    # The later of the two things the store knows, never the earlier -- a more
    # recent activity disproves a silence, and claiming the longer gap would
    # be inventing quiet the evidence does not support.
    last = None
    for candidate in (previous_ts, facts.get("last_tx_ts")):
        try:
            v = int(candidate)
        except (TypeError, ValueError):
            continue
        if v <= 0 or v > at_ts:
            continue
        if now - v > LAST_SEEN_TRUST_S:
            continue
        last = v if last is None else max(last, v)
    gap_days = ((at_ts - last) / 86400.0) if last else None
    if gap_days is None:
        unknown.append("no stored activity before this, so no dormancy claim")

    # Freshness: only from a history that was actually read to the end.
    first = facts.get("first_tx_ts")
    exact = bool(facts.get("tx_count_exact"))
    fresh = False
    if not first:
        unknown.append("no first-seen on record, so no freshness claim")
    elif not exact:
        unknown.append("its history was not read to the end, so it is not "
                       "called fresh")
    else:
        fresh = (now - int(first)) / 86400.0 <= _fresh_days()

    worth = facts.get("worth_usd")
    if worth is None and position_usd is None:
        unknown.append("nothing stored says what it is worth")

    metrics = {
        "usd": position_usd,
        "scan": {
            "worth_usd": worth,
            "position_usd": position_usd,
            "dormant_gap_days": gap_days,
            "first_ever_action": fresh,
        },
    }
    cat = wd.category_of([], metrics)
    tier = wd.size_tier(metrics)
    return {
        "category": cat,
        "groups": wd.groups_of(cat) if cat else [],
        "size_basis": tier[1] if tier else None,
        "size_usd": tier[2] if tier else None,
        # Carried, because a floor is not a total: a worth of "at least $120K"
        # proves a whale and a worth of "at least $900" proves nothing, and a
        # card must be able to say which it was given.
        "worth_kind": facts.get("worth_kind"),
        "quiet_days": round(gap_days) if gap_days is not None else None,
        "fresh": fresh,
        "data_state": c.CURRENT if cat else (
            c.UNKNOWN if unknown else c.S_OBSERVED),
        "unknowns": unknown,
    }


# ------------------------------------------------------------- deployers ---

@safe({})
def deployer_histories(chain: str, addrs) -> dict:
    """Every deployer on a page in ONE grouped read, warmed into the cache.

    `deployer_history` below answers per address and memoises, which on a
    page of two hundred deployments is still two queries per distinct
    deployer. Measured on production, the first pass after a boot read 1,123
    rows across eight sources and took 17.7 seconds -- on a store whose
    volume is over a network, the query COUNT is the cost. One statement for
    the page makes the per-row call a cache hit.
    """
    want = []
    for a in addrs or []:
        addr = norm_address(chain, a) if a else None
        if addr and ("deployer", chain, addr) not in _CACHE and addr not in want:
            want.append(addr)
    for i in range(0, len(want), 200):
        chunk = want[i:i + 200]
        marks = ",".join("?" for _ in chunk)
        rows = {r["deployer"]: r for r in engine.query(
            f"SELECT deployer, COUNT(*) AS n, "
            f"MIN(COALESCE(deployed_at, detected_at)) AS first_seen "
            f"FROM deployments WHERE chain=? AND deployer IN ({marks}) "
            f"GROUP BY deployer", (chain, *chunk)) or []}
        for addr in chunk:
            r = rows.get(addr) or {}
            if len(_CACHE) < _CAP:
                _CACHE[("deployer", chain, addr)] = {
                    "prior": max(0, int(r.get("n") or 0) - 1),
                    "first_seen": int(r["first_seen"]) if r.get("first_seen")
                    else None,
                    "state": c.S_OBSERVED,
                    "why": "counted from the deployments this bot has "
                           "recorded, which is a floor on what they have "
                           "shipped",
                }
    return {}


@safe({})
def deployer_history(chain: str, deployer: str) -> dict:
    """What this bot has recorded about a deployer's past, cheaply.

    The count comes from `deployments`, which is the canonical record of what
    was deployed -- never a second deployment store, and never a provider
    call. `prior` of 0 means "nothing else of theirs is in our table", which is
    not the same as "this is their first ever token", and `state` says so.
    """
    addr = norm_address(chain, deployer) if deployer else None
    if not addr:
        return {"state": c.UNKNOWN, "why": "the deployment names no deployer"}

    def build():
        n = engine.scalar(
            "SELECT COUNT(*) AS n FROM deployments WHERE chain=? AND deployer=?",
            (chain, addr), default=0) or 0
        first = engine.scalar(
            "SELECT MIN(COALESCE(deployed_at, detected_at)) AS t FROM "
            "deployments WHERE chain=? AND deployer=?", (chain, addr))
        return {
            # Everything but the one being reported on.
            "prior": max(0, int(n) - 1),
            "first_seen": int(first) if first else None,
            "state": c.S_OBSERVED,
            "why": "counted from the deployments this bot has recorded, which "
                   "is a floor on what they have shipped",
        }

    return _memo(("deployer", chain, addr), build)


# ------------------------------------------------------------- services ---

@safe(False)
def is_known_service(chain: str, addr: str) -> bool:
    """Whether an address is a named exchange, bridge or router.

    Used to keep an exchange out of a relationship: half of Binance's users
    share a funder, and reading that as coordination would make every wallet
    on the chain a cluster member. Only a NAMED service counts -- an unknown
    address with a large fan-out is a large fan-out and is reported as one,
    never as an exchange.
    """
    if not addr:
        return False
    # `audit/known_services.py` owns the list AND the folding rule (EVM case
    # folded, Solana's base58 never). Asked rather than re-implemented: a
    # second copy of the comparison is how a Solana address would end up
    # lower-cased into a different address.
    from audit.known_services import is_service
    return _memo(("service", chain, addr), lambda: bool(is_service(chain, addr)))


@safe(0)
def fan_out(chain: str, src: str) -> int:
    """How many distinct wallets this address has funded, as stored."""
    addr = norm_address(chain, src) if src else None
    if not addr:
        return 0
    return _memo(("fanout", chain, addr), lambda: int(engine.scalar(
        "SELECT COUNT(DISTINCT dst) AS n FROM funding_edges "
        "WHERE chain=? AND src=?", (chain, addr), default=0) or 0))
