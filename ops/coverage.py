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
# because a pool watcher and a learning pass run on completely different
# clocks and one ceiling over both would either cry wolf or say nothing.
FRESH_S = {
    "events": 3600, "deployments": 21600, "scans": 86400,
    "trades": 21600, "alerts": 86400, "investigations": 86400,
    "wallets": 86400, "funding": 172800, "relationships": 172800,
    "performance": 172800, "clusters": 172800, "behaviour": 172800,
}


def _now() -> int:
    return int(time.time())


@safe(None)
def _latest(table: str, column: str, where: str = "",
            args: tuple = ()) -> int | None:
    """The newest timestamp in one table. One indexed MAX, never a scan."""
    sql = f"SELECT MAX({column}) AS t FROM {table}"
    if where:
        sql += f" WHERE {where}"
    row = engine.one(sql, args)
    v = (row or {}).get("t")
    return int(v) if v else None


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

    EVM chains that are watch-and-price only (BNB, Robinhood) report
    UNSUPPORTED for the things they genuinely cannot answer rather than
    STALE -- "we are not watching deployments on BNB" and "our BNB
    deployment watcher has stopped" are different sentences and a screen
    that could not tell them apart would send somebody looking for a bug
    that is a documented limitation.
    """
    now = int(now or _now())
    out = {}
    for ch in CHAINS:
        deploy_supported = ch in ("solana", "ethereum", "base")
        out[ch] = {
            "events": _state("events",
                             _latest("autonomous_events", "observed_at",
                                     "chain=?", (ch,)), now=now),
            "deployments": _state(
                "deployments", _latest("deployments", "detected_at",
                                       "chain=?", (ch,)),
                supported=deploy_supported, now=now),
            "trades": _state("trades",
                             _latest("trades", "ts", "chain=?", (ch,)),
                             now=now),
            "alerts": _state("alerts",
                             _latest("watch_events", "ts", "chain=?", (ch,)),
                             now=now),
            "scans": _state("scans",
                            _latest("discovery_runs", "started_at",
                                    "chain=?", (ch,)), now=now),
        }
    return out


@safe({})
def by_area(now: int | None = None) -> dict:
    """The things that are not per chain: queues, cohorts, the engine."""
    now = int(now or _now())
    try:
        from agent import contract as ac
        agent_on = ac.enabled()
    except Exception:                                        # noqa: BLE001
        agent_on = False
    try:
        import os
        engine_on = (os.getenv("AUTONOMOUS_ENGINE", "") or "").strip() \
            in ("1", "on", "true", "yes")
    except Exception:                                        # noqa: BLE001
        engine_on = False
    return {
        # `event_type`, not `kind`: autonomous_events names the column
        # after what it is, and `kind` is watch_events' spelling. The two
        # were written a phase apart and a query written from memory
        # rather than from the schema returned nothing at all.
        "pool_watcher": _state(
            "events", _latest("autonomous_events", "observed_at",
                              "event_type LIKE ?", ("%POOL%",)),
            enabled=engine_on, now=now),
        "investigations": _state(
            "investigations", _latest("agent_investigations", "created_at"),
            enabled=agent_on, now=now),
        "engine_investigations": _state(
            "investigations", _latest("autonomous_investigations",
                                      "created_at"),
            enabled=engine_on, now=now),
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
        "learning": _state("investigations",
                           _latest("learning_examples", "created_at"),
                           now=now),
        "scans": _state("scans", _latest("discovery_runs", "started_at"),
                        now=now),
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
