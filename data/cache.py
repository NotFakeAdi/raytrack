"""A cache that knows how stale it is allowed to be, and survives a redeploy.

Two layers, one interface. A hot in-process dict answers first; the database
answers second and is what makes the whole thing worth building. Phase 1
measured the reason: every cache in this bot is a six-hour in-process dict and
Railway redeploys on every push, so the first alert after a deploy re-pays a
full wallet enrichment, a portfolio read and a GMGN record -- for wallets it
already knew about an hour ago. That is the single largest API saving available
here and it needs no change to any caller's logic.

**TTL is a property of the DATA, not of the caller.** A token's decimals cannot
change; its price changes every block. One global TTL has to be short enough
for the price, which means the decimals are re-fetched thousands of times for
nothing. So the policy is a table, keyed by what the thing IS:

    stable      contract metadata, verification, deployer, token decimals
    semi        wallet profiles, holder lists, classifications
    volatile    balances, prices, liquidity
    realtime    watch events

**Failure never overwrites success.** This is the rule audit/store.py learned
as a bug -- a rate-limited lookup erasing a good reading another task had
already paid for, so the next card said "could not be priced" about a wallet
priced correctly a minute earlier. Here it is enforced in one place: `put` with
status "error" will not displace a stored "ok", and `put` with an empty payload
will not displace a non-empty one.

**Four states, not two.** A cache entry is fresh, stale, missing, or failed,
and callers get told which. `get` returns only fresh; `get_stale` will hand
back an expired row for the caller that would rather print an old number with a
timestamp than nothing at all -- which is what the cards already do elsewhere.
"""
from __future__ import annotations

import time

from . import engine

# What each class of data is allowed to be, in seconds. Deliberately generous
# at the stable end: a token's decimals have never changed in the history of
# this bot, and the one time a supply moves, a scan re-reads it anyway.
POLICY: dict[str, int] = {
    "stable": 30 * 86400,
    "semi": 6 * 3600,
    "volatile": 60,
    "realtime": 10,
}

# Which policy each kind of cached thing falls under. `kind` is the vocabulary
# the rest of the bot uses when it asks, so adding a cached read means adding a
# row here rather than inventing a number at the call site.
KINDS: dict[str, str] = {
    # stable
    "token_meta": "stable",
    "token_decimals": "stable",
    "contract_flags": "stable",
    "deployer": "stable",
    "token_chain": "stable",       # which chain a contract is on: immutable
    # A native coin's hourly prices for a window that has closed. The past
    # does not change, so a backfill that needs June's SOL price asks once.
    "price_history": "stable",
    # semi
    "wallet_profile": "semi",
    "wallet_record": "semi",       # GMGN and its EVM equivalent
    "holders": "semi",
    "classification": "semi",
    "portfolio": "semi",
    # volatile
    "market": "volatile",
    "price": "volatile",
    "balance": "volatile",
    "liquidity": "volatile",
    "coin_price": "volatile",
    # realtime
    "watch_event": "realtime",
}

DEFAULT_KIND = "semi"

# The hot layer. Keyed exactly as the durable layer is, so a hit in one is a
# hit in the other and there is no shape to get wrong between them.
_hot: dict[tuple, dict] = {}
MAX_HOT = 20_000

STATS = {"hit_hot": 0, "hit_db": 0, "miss": 0, "stale": 0, "writes": 0,
         "refused": 0}


def ttl_for(kind: str) -> int:
    return POLICY.get(KINDS.get(kind, DEFAULT_KIND), POLICY["semi"])


def _k(chain: str, source: str, kind: str, entity: str) -> tuple:
    # Chain first, always. The same forty hex digits are a different wallet on
    # every EVM chain, and a key that omits the chain lets one answer for
    # another -- which is exactly the bug audit/store.py._key exists to stop.
    return ((chain or "").lower(), source, kind, entity)


def _evict() -> None:
    if len(_hot) < MAX_HOT:
        return
    for k in list(_hot)[: max(1, MAX_HOT // 10)]:
        _hot.pop(k, None)


def get(chain: str, source: str, kind: str, entity: str):
    """The payload if it is FRESH, else None.

    Checks the hot dict, then the durable store, and promotes a durable hit
    back into the hot dict so the second read in a scan is free.
    """
    k = _k(chain, source, kind, entity)
    now = time.time()

    hit = _hot.get(k)
    if hit and hit["status"] == "ok" and (hit["expires_at"] or 0) > now:
        STATS["hit_hot"] += 1
        return hit["payload"]

    row = engine.one(
        "SELECT payload, status, fetched_at, expires_at FROM cache_entries "
        "WHERE chain=? AND source=? AND kind=? AND entity=?", k)
    if not row:
        STATS["miss"] += 1
        return None
    if row.get("status") != "ok":
        STATS["miss"] += 1
        return None
    if (row.get("expires_at") or 0) <= now:
        STATS["stale"] += 1
        return None

    payload = engine.decode(row.get("payload"))
    _evict()
    _hot[k] = {"payload": payload, "status": "ok",
               "fetched_at": row.get("fetched_at"),
               "expires_at": row.get("expires_at")}
    STATS["hit_db"] += 1
    return payload


def get_entry(chain: str, source: str, kind: str, entity: str) -> dict | None:
    """The whole entry, fresh or not, with everything needed to judge it:
    source, chain, entity, fetched_at, expiry, status.

    This is what a caller uses when a stale answer with a stated age beats no
    answer -- the pattern the cards already follow when they say when a reading
    was taken.
    """
    k = _k(chain, source, kind, entity)
    row = engine.one(
        "SELECT payload, status, fetched_at, expires_at FROM cache_entries "
        "WHERE chain=? AND source=? AND kind=? AND entity=?", k)
    if not row:
        hit = _hot.get(k)
        if not hit:
            return None
        row = dict(hit)
        row["payload"] = engine.encode(hit["payload"])
    now = time.time()
    return {
        "chain": chain, "source": source, "kind": kind, "entity": entity,
        "payload": engine.decode(row.get("payload")),
        "status": row.get("status") or "ok",
        "fetched_at": row.get("fetched_at"),
        "expires_at": row.get("expires_at"),
        "fresh": (row.get("expires_at") or 0) > now and row.get("status") == "ok",
        "age": int(now - (row.get("fetched_at") or now)),
    }


def get_entries(chain: str, source: str, kind: str, entities: list, *,
                chunk: int = 200) -> dict:
    """`get_entry` for many entities at once: {entity: entry}, one indexed
    read (the primary key) per `chunk`, the hot layer answering only where
    the store holds no row -- exactly `get_entry`'s order. An entity with
    no entry is absent. A read that raises propagates: the caller says
    "could not read", never "nothing stored" (the smart-money map reads
    every booked wallet's balance read this way, not two reads each)."""
    ents = list(dict.fromkeys(e for e in entities or [] if e))
    rows: dict = {}
    for i in range(0, len(ents), chunk):
        part = ents[i:i + chunk]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT entity, payload, status, fetched_at, expires_at "
                f"FROM cache_entries WHERE chain=? AND source=? AND kind=? "
                f"AND entity IN ({marks})",
                ((chain or "").lower(), source, kind, *part)) or []:
            rows[r["entity"]] = r
    now = time.time()
    out: dict = {}
    for ent in ents:
        row = rows.get(ent)
        if row:
            payload = engine.decode(row.get("payload"))
        else:
            hit = _hot.get(_k(chain, source, kind, ent))
            if not hit:
                continue
            row, payload = hit, hit["payload"]
        out[ent] = {
            "chain": chain, "source": source, "kind": kind, "entity": ent,
            "payload": payload,
            "status": row.get("status") or "ok",
            "fetched_at": row.get("fetched_at"),
            "expires_at": row.get("expires_at"),
            "fresh": ((row.get("expires_at") or 0) > now
                      and row.get("status") == "ok"),
            "age": int(now - (row.get("fetched_at") or now)),
        }
    return out


def get_stale(chain: str, source: str, kind: str, entity: str):
    """A payload even if expired, or None. The age is in get_entry."""
    e = get_entry(chain, source, kind, entity)
    if not e or e["status"] != "ok":
        return None
    return e["payload"]


def put(chain: str, source: str, kind: str, entity: str, payload,
        *, status: str = "ok", ttl: int | None = None) -> bool:
    """Store a result. Returns False when the write was REFUSED, which is a
    real outcome and not an error.

    Refused means the store already holds something better. Two cases:

      - a failure arriving over a stored success. The failure is real and worth
        knowing about, but it is not new information about the thing itself,
        and overwriting is how a rate limit turns into "this wallet is empty"
        on the next card.
      - an empty payload arriving over a non-empty one, for the same reason.
        Unknown is not zero and missing is not zero.

    A newer success always wins, including over a stored failure.
    """
    k = _k(chain, source, kind, entity)
    now = int(time.time())
    life = ttl if ttl is not None else ttl_for(kind)

    if status != "ok" or payload in (None, {}, []):
        existing = engine.one(
            "SELECT status, payload FROM cache_entries WHERE chain=? AND "
            "source=? AND kind=? AND entity=?", k)
        if existing and existing.get("status") == "ok":
            kept = engine.decode(existing.get("payload"))
            if kept not in (None, {}, []):
                STATS["refused"] += 1
                return False

    ok = engine.execute(
        "INSERT INTO cache_entries(chain,source,kind,entity,payload,status,"
        "fetched_at,expires_at) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,source,kind,entity) DO UPDATE SET "
        "payload=excluded.payload, status=excluded.status, "
        "fetched_at=excluded.fetched_at, expires_at=excluded.expires_at",
        (k[0], source, kind, entity, engine.encode(payload), status,
         now, now + life), write=True)

    # The hot layer is written whether or not the durable one answered. A store
    # that is down must not also cost the process its in-memory cache -- that
    # would turn one outage into an API storm.
    _evict()
    _hot[k] = {"payload": payload, "status": status, "fetched_at": now,
               "expires_at": now + life}
    STATS["writes"] += 1
    return bool(ok)


def sweep(limit: int = 5000) -> int:
    """Drop expired rows. Cheap, and only worth running occasionally.

    Expiry is enforced on read, so this is housekeeping rather than
    correctness -- an unswept row is never served, it just takes up space.
    """
    now = int(time.time())
    n = engine.scalar("SELECT COUNT(*) AS n FROM cache_entries WHERE "
                      "expires_at IS NOT NULL AND expires_at <= ?",
                      (now - 86400,), default=0) or 0
    if n:
        engine.execute("DELETE FROM cache_entries WHERE expires_at IS NOT NULL "
                       "AND expires_at <= ?", (now - 86400,), write=True)
    for k, v in list(_hot.items())[:limit]:
        if (v.get("expires_at") or 0) <= now - 86400:
            _hot.pop(k, None)
    return int(n)


def stats() -> dict:
    """Hit rates, for /health and the dashboard. The ratio is the whole point
    of the durable layer, so it is reported rather than inferred."""
    looks = STATS["hit_hot"] + STATS["hit_db"] + STATS["miss"] + STATS["stale"]
    out = dict(STATS)
    out["lookups"] = looks
    out["hit_rate"] = round((STATS["hit_hot"] + STATS["hit_db"]) / looks, 3) if looks else None
    out["hot_entries"] = len(_hot)
    return out


def clear_hot() -> None:
    """Tests only."""
    _hot.clear()
    for k in STATS:
        STATS[k] = 0
