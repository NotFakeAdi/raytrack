"""Is RayTrack actually watching what it is supposed to be watching?

§28. Different question from health, and the difference is the reason this
file exists. Health asks "did the last pass work". Coverage asks "is there
a pass at all, for this chain, for this kind of thing" -- and the failure
it catches is the one nothing else does: a subsystem that is switched on,
running cleanly, erroring on nothing, and observing an empty set.

**ACTIVE may not mean that a row exists.** §28 says so explicitly and it is
the only rule here. Every state below is derived from RECENT ACTIVITY --
a cursor that moved, a row written inside a window, a pass that completed
-- and never from a table being non-empty. A watcher that produced one
event in March and nothing since is STALE, and a coverage screen that
called it ACTIVE because the table had rows would be worse than no screen.

Nothing here calls a provider. §38: measuring coverage must not cost
anything, so every answer is one bounded indexed query against data the
system already wrote.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe

from . import contract as c

# The five, and no others. `audit/chains.py` owns the registry; this names
# them so a coverage row for a chain the bot does not support cannot be
# rendered at all.
CHAINS = ("solana", "ethereum", "base", "bnb", "robinhood")

ACTIVE = "ACTIVE"
STALE = "STALE"
UNSUPPORTED = "UNSUPPORTED"

# How recently something must have happened to count as ACTIVE. Per area,
# because a chain's trade feed and a cohort pass run on completely
# different clocks and one ceiling over both would either cry wolf or say
# nothing.
FRESH_S = {
    "scans": 86400,
    "trades": 21600, "alerts": 86400,
    "wallets": 86400, "funding": 172800, "relationships": 172800,
    "performance": 172800, "clusters": 172800, "behaviour": 172800,
}


def _now() -> int:
    return int(time.time())


#: How long one `_latest` answer is reused. The freshness ceilings above
#: are 6-48 HOURS, so a reading this old says the same thing; asked fresh,
#: `MAX(ts) FROM trades WHERE chain=?` has no index that answers it (the
#: trade indexes lead with chain, wallet / token) and read for 152 s on
#: production (/health store_lock.readers.recent_slow, 2026-10-28) -- per
#: digest, per ops page, per /coverage. A failed read is never kept.
LATEST_TTL_S = 600
_latest_cache: dict = {}


def _register_latest_reset() -> None:
    """A fresh store (tests) forgets the readings, or one test would read
    another's store through this cache."""
    from data import store as _store
    if _latest_cache.clear not in _store.ON_RESET:
        _store.ON_RESET.append(_latest_cache.clear)


_register_latest_reset()


@safe(None)
def _latest(table: str, column: str, where: str = "",
            args: tuple = ()) -> int | None:
    """The newest timestamp in one table, reused for LATEST_TTL_S."""
    key = (table, column, where, tuple(args))
    hit = _latest_cache.get(key)
    if hit and time.time() - hit[0] < LATEST_TTL_S:
        return hit[1]
    sql = f"SELECT MAX({column}) AS t FROM {table}"
    if where:
        sql += f" WHERE {where}"
    row = engine.one(sql, args)
    v = (row or {}).get("t")
    got = int(v) if v else None
    if row is not None:
        _latest_cache[key] = (time.time(), got)
    return got


#: How many of the newest-inserted trades `_latest_trade` reads first.
RECENT_TRADE_ROWS = 50_000


@safe(None)
def _latest_trade(chain: str, now: int | None = None) -> int | None:
    """The newest trade time on `chain`, read from the NEWEST INSERTED rows
    first (owner, 2026-10-29: "slow"). `MAX(ts) ... WHERE chain=?` walks
    the whole chain prefix of a trades index -- every Solana trade, 174 s
    on .570's boot, holding a read connection the pages needed. A live
    trade is stored when it happens, so a chain with anything arriving has
    it among the last RECENT_TRADE_ROWS inserted (the rowid range, `|| ''`
    keeps the chain index out). Only when that answer would read STALE --
    or finds none -- is the full MAX asked, which is quick for a chain with
    few trades and, for a quiet Solana, a real finding worth the read."""
    key = ("trades:recent", chain)
    hit = _latest_cache.get(key)
    if hit and time.time() - hit[0] < LATEST_TTL_S:
        return hit[1]
    row = engine.one(
        "SELECT MAX(ts) AS t FROM trades WHERE id > "
        "(SELECT COALESCE(MAX(id), 0) FROM trades) - ? AND chain || '' = ?",
        (RECENT_TRADE_ROWS, chain))
    v = int((row or {}).get("t") or 0) or None
    fresh = FRESH_S.get("trades", 86400)
    if row is None or v is None or int(now or _now()) - v > fresh:
        return _latest("trades", "ts", "chain=?", (chain,))
    _latest_cache[key] = (time.time(), v)
    return v


def _scan_filter() -> tuple[str, tuple]:
    """Scans a person ran, as SQL over `discovery_runs`: never a WINNER
    walk, which the alpha loop runs on its own clock (the "more wallets"
    review: the "scans" check read fresh when nobody had scanned). The one
    rule is `top_traders_queue.not_winner_walk`; unreadable, no filter."""
    try:
        from services.top_traders_queue import not_winner_walk
        return not_winner_walk()
    except Exception:                                        # noqa: BLE001
        return "1=1", ()


def _state(area: str, last: int | None, *, enabled: bool = True,
           supported: bool = True, now: int | None = None) -> dict:
    now = int(now or _now())
    if not supported:
        return {"state": UNSUPPORTED,
                "why": "this chain cannot answer this question at all"}
    if not enabled:
        return {"state": c.OFF, "why": "the subsystem that fills this is "
                                       "switched off"}
    if last is None:
        # Nothing has ever been written. NOT the same as stale, and
        # certainly not active: a chain nobody has ever seen an event on
        # is a configuration question, not a freshness one.
        return {"state": c.NOT_CONFIGURED, "last": None,
                "why": "nothing has ever been recorded here"}
    age = now - last
    fresh = FRESH_S.get(area, 86400)
    if age <= fresh:
        return {"state": ACTIVE, "last": last, "age_s": age,
                "why": f"last activity {age}s ago"}
    return {"state": STALE, "last": last, "age_s": age,
            "why": f"nothing for {age // 3600}h; the ceiling for this area "
                   f"is {fresh // 3600}h"}


# ----------------------------------------------------------------- areas --

@safe({})
def by_chain(now: int | None = None) -> dict:
    """Per chain: is anything arriving, and from where?

    A chain that genuinely cannot answer a question reports UNSUPPORTED
    rather than STALE -- "we do not read this on BNB" and "our BNB reader
    has stopped" are different sentences and a screen that could not tell
    them apart would send somebody looking for a bug that is a documented
    limitation.
    """
    now = int(now or _now())
    scans, scan_args = _scan_filter()
    out = {}
    for ch in CHAINS:
        out[ch] = {
            "trades": _state("trades", _latest_trade(ch, now), now=now),
            "alerts": _state("alerts",
                             _latest("watch_events", "ts", "chain=?", (ch,)),
                             now=now),
            "scans": _state("scans",
                            _latest("discovery_runs", "started_at",
                                    f"chain=? AND {scans}",
                                    (ch, *scan_args)), now=now),
        }
    return out


@safe({})
def by_area(now: int | None = None) -> dict:
    """The things that are not per chain: cohorts, the graph, outcomes."""
    now = int(now or _now())
    scans, scan_args = _scan_filter()
    return {
        "wallet_cohorts": _state(
            "wallets", _latest("wallet_features", "computed_at"), now=now),
        "funding": _state("funding", _latest("funding_edges", "ts"),
                          now=now),
        "relationships": _state("relationships",
                                _latest("wallet_relationships",
                                        "updated_at"), now=now),
        "clusters": _state("clusters", _latest("watch_events", "ts",
                                               "kind=?", ("cluster",)),
                           now=now),
        "behaviour": _state("behaviour",
                            _latest("wallet_classifications", "last_seen"),
                            now=now),
        "performance": _state("performance",
                              _latest("alert_performance", "measured_at"),
                              now=now),
        "scans": _state("scans", _latest("discovery_runs", "started_at",
                                         scans, scan_args), now=now),
    }


@safe({})
def report(now: int | None = None) -> dict:
    """One answer for the Command Centre's coverage block."""
    now = int(now or _now())
    chains = by_chain(now)
    areas = by_area(now)
    flat = [v for row in chains.values() for v in row.values()]
    flat += list(areas.values())
    counts: dict = {}
    for v in flat:
        counts[v["state"]] = counts.get(v["state"], 0) + 1
    active = counts.get(ACTIVE, 0)
    stale = counts.get(STALE, 0)
    # BLOCKED only when nothing anywhere is arriving. One stale area on a
    # five-chain deploy is normal; nothing arriving on any of them is the
    # outage.
    state = (c.BLOCKED if active == 0 else
             c.DEGRADED if stale else c.HEALTHY)
    return {
        "state": state, "chains": chains, "areas": areas,
        "counts": counts, "active": active, "stale": stale,
        "checked_at": now,
        "why": (f"{active} area(s) active, {stale} stale, "
                f"{counts.get(c.NOT_CONFIGURED, 0)} never recorded"),
        "note": "ACTIVE means recent activity, never merely that a table "
                "has rows in it",
    }
