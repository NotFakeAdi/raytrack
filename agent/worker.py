"""The queue, the pass, and the health block. Bounded and restart-safe.

§33. An investigation is a row before it is a result: it is enqueued
PENDING, leased while it RUNS, and either COMPLETED, FAILED or EXPIRED.
That shape is what makes a restart safe -- a worker that died mid-pass
leaves a lease that runs out, and the row goes back to the queue rather
than being lost or retried for ever.

The pass is small on purpose. `AGENT_MAX_PER_PASS` investigations, each
inside its own tool and time budget, and the whole thing returns in well
under a second on a store this size. An agent that can occupy the worker
loop is an agent that can starve the parts of this bot that matter.

DISABLED is the default and the deploy state (§38). With the switch off
the pass returns immediately, reads nothing and writes nothing.
"""
from __future__ import annotations

import asyncio
import time

from data import engine
from data.models import norm_address
from data.repo import safe

from . import contract as c
from . import memory, outcomes, plan, reason

# Installed by app.py, called with the stored investigation once one has
# COMPLETED. A hook rather than an import, so `agent/` stays deletable.
ON_COMPLETE = None

MAX_PER_PASS = c._int_env("AGENT_MAX_PER_PASS", 3)
POLL_S = 60.0
OFF_POLL_S = 300.0

_STATE = {"passes": 0, "started_at": 0, "errors": 0, "last_error": None,
          "last_pass": {}, "last_pass_ts": None, "last_pass_ms": None,
          "latency_ms": []}


def _now() -> int:
    return int(time.time())


@safe(None)
def enqueue(subject_type: str, subject_id: str, chain: str, *,
            reference_ts: int | None = None, trigger: str = "MANUAL",
            now: int | None = None) -> dict | None:
    """Put an investigation in the queue, or return the one already there.

    Idempotent on the run key, which is what makes "Investigate" safe to
    press twice: the second press finds the first rather than starting a
    rival reading of the same moment.
    """
    now = int(now or _now())
    chain = (chain or "").strip().lower()
    subject_id = norm_address(chain, subject_id or "")
    t0 = int(reference_ts or now)
    # A reference time in the FUTURE is not a moment anything can be known
    # about. Left alone it produced an investigation with `is_historical`
    # false, every tool bounded on a time that has not happened, and a
    # confident-looking record of nothing.
    if t0 > now:
        return {"id": None, "status": None, "existing": False,
                "refused": "FUTURE_REFERENCE",
                "why": f"the reference time is {t0 - now}s in the future, "
                       f"and nothing can be known about a moment that has "
                       f"not happened"}
    key = memory.run_key(chain, subject_type, subject_id, t0)

    prior = memory.by_key(key)
    if prior:
        can = memory.reusable(prior, now=now)
        # A FAILED or EXPIRED row is not an answer. Returning it as one
        # meant a transient failure could never be retried from the
        # dashboard: the button found the corpse and reported it as the
        # investigation.
        if prior.get("status") in (c.FAILED, c.EXPIRED):
            engine.execute(
                "UPDATE agent_investigations SET status=?, attempts=0, "
                "lease_until=NULL, why=NULL, updated_at=? WHERE id=?",
                (c.PENDING, now, int(prior["id"])), write=True)
            return {"id": prior["id"], "status": c.PENDING, "existing": True,
                    "requeued": True,
                    "why": f"the previous attempt was {prior['status']}, so "
                           f"it has been queued again"}
        return {"id": prior["id"], "status": prior["status"],
                "existing": True, "reusable": can["reuse"], "why": can["why"]}

    engine.execute(
        "INSERT INTO agent_investigations(run_key,chain,subject_type,"
        "subject_id,reference_ts,is_historical,trigger,mode,agent_version,"
        "status,attempts,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (run_key) DO NOTHING",
        (key, chain, subject_type, subject_id, t0,
         1 if (now - t0) > 300 else 0, trigger, c.mode(), c.AGENT_VERSION,
         c.PENDING, 0, now, now), write=True)
    row = engine.one("SELECT id, status FROM agent_investigations "
                     "WHERE run_key=?", (key,))
    if not row:
        return None
    return {"id": int(row["id"]), "status": row["status"], "existing": False,
            "why": "queued"}


@safe([])
def _claim(limit: int, now: int) -> list:
    """Lease the next PENDING rows. The lease IS the restart safety."""
    rows = engine.query(
        "SELECT id FROM agent_investigations WHERE status=? "
        "ORDER BY id ASC LIMIT ?", (c.PENDING, int(limit))) or []
    got = []
    for r in rows:
        # Conditional on the status so two workers cannot both take it.
        n = engine.affected(
            "UPDATE agent_investigations SET status=?, lease_until=?, "
            "attempts=attempts+1, started_at=COALESCE(started_at,?), "
            "updated_at=? WHERE id=? AND status=?",
            (c.RUNNING, now + memory.LEASE_S, now, now, int(r["id"]),
             c.PENDING))
        if n:
            got.append(int(r["id"]))
    return got


@safe({})
def run_one(inv_id: int, *, now: int | None = None) -> dict:
    """Investigate one queued row. Never raises out of here."""
    now = int(now or _now())
    row = engine.one(
        "SELECT id, chain, subject_type, subject_id, reference_ts, trigger "
        "FROM agent_investigations WHERE id=?", (int(inv_id),))
    if not row:
        return {"state": "MISSING"}
    t0 = time.monotonic()
    try:
        inv = plan.investigate(
            row["subject_type"], row["subject_id"], row["chain"],
            reference_ts=row["reference_ts"], trigger=row["trigger"] or
            "QUEUE", now=now)
        inv["reasoning"] = reason.summarise(inv)
        memory.store(inv, now=now)
    except Exception as e:                                   # noqa: BLE001
        _STATE["errors"] += 1
        _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        engine.execute(
            "UPDATE agent_investigations SET status=?, why=?, "
            "lease_until=NULL, completed_at=?, updated_at=? WHERE id=?",
            (c.FAILED, _STATE["last_error"], now, now, int(inv_id)),
            write=True)
        return {"state": c.FAILED, "why": _STATE["last_error"]}
    ms = int((time.monotonic() - t0) * 1000)
    _STATE["latency_ms"].append(ms)
    del _STATE["latency_ms"][:-50]
    engine.execute(
        "UPDATE agent_investigations SET lease_until=NULL, updated_at=? "
        "WHERE id=?", (now, int(inv_id)), write=True)
    # The notification layer reads the DECISION this investigation
    # reached; it does not get a vote on it. `ops/producers.py` routes
    # only WATCH, INVESTIGATE and ALERT_CANDIDATE, because IGNORE and
    # INSUFFICIENT_EVIDENCE are readings rather than findings.
    if ON_COMPLETE is not None:
        try:
            ON_COMPLETE({**inv, "id": int(inv_id)})
        except Exception as e:                               # noqa: BLE001
            from audit.redact import redact
            print("[agent.on_complete]", type(e).__name__, redact(e)[:120])
    return {"state": inv.get("status"), "decision": inv.get("decision"),
            "ms": ms, "facts": len(inv.get("facts") or []),
            "tool_calls": (inv.get("budget") or {}).get("tool_calls")}


async def pass_once(now: int | None = None) -> dict:
    """Run whatever is queued, inside the ceiling."""
    if not c.enabled():
        return {"state": "OFF", "why": "AGENT_ENABLED is not 1",
                "mode": c.DISABLED, "investigations": 0}
    started = time.monotonic()
    now = int(now or _now())
    if not _STATE["started_at"]:
        _STATE["started_at"] = now

    m: dict = {"state": "RAN", "mode": c.mode(), "investigations": 0,
               "by_decision": {}, "failed": 0}
    m["expired"] = memory.expire(now)

    # What followed the investigations already finished. Bounded, and it
    # runs whatever the mode is: measuring an outcome is a read of stored
    # market rows and cannot reach anything.
    m["outcomes"] = outcomes.evaluate_pass(now=now)

    for inv_id in _claim(MAX_PER_PASS, now):
        got = run_one(inv_id, now=now)
        m["investigations"] += 1
        if got.get("state") == c.FAILED:
            m["failed"] += 1
        d = got.get("decision")
        if d:
            m["by_decision"][d] = m["by_decision"].get(d, 0) + 1
        await asyncio.sleep(0)

    _STATE["passes"] += 1
    _STATE["last_pass"] = m
    _STATE["last_pass_ts"] = now
    _STATE["last_pass_ms"] = round((time.monotonic() - started) * 1000, 1)
    m["ms"] = _STATE["last_pass_ms"]
    return m


async def worker(stop: asyncio.Event | None = None,
                 poll: float = POLL_S) -> None:
    while True:
        if stop is not None and stop.is_set():
            return
        try:
            got = await pass_once()
            wait = OFF_POLL_S if got.get("state") == "OFF" else poll
        except asyncio.CancelledError:
            raise
        except Exception as e:                               # noqa: BLE001
            _STATE["errors"] += 1
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            wait = OFF_POLL_S
        if stop is not None:
            try:
                await asyncio.wait_for(stop.wait(), timeout=wait)
                return
            except asyncio.TimeoutError:
                continue
        await asyncio.sleep(wait)


@safe({})
def health() -> dict:
    """§36. Grouped counts, never a bare COUNT(*) per poll."""
    from . import tools as T

    lat = _STATE["latency_ms"]
    last = _STATE["last_pass"] or {}
    budget = c.budget()
    return {
        "enabled": c.enabled(),
        "mode": c.mode(),
        "mode_means": c.MODE_MEANING.get(c.mode()),
        "agent_version": c.AGENT_VERSION,
        "reasoning": reason.mode(),
        "llm_configured": reason.available(),
        "passes": _STATE["passes"],
        "last_pass_ts": _STATE["last_pass_ts"],
        "last_pass_ms": _STATE["last_pass_ms"],
        "last_pass": last,
        "errors": _STATE["errors"],
        "last_error": _STATE["last_error"],
        "average_latency_ms": (round(sum(lat) / len(lat), 1) if lat else None),
        "tool_calls": last.get("tool_calls"),
        "tools": len(T.REGISTRY),
        # The ceilings, on the health block, because "why did it stop" is
        # the first question and the answer is usually one of these.
        "budget": budget,
        "budget_means": c.BUDGET_MEANING,
        "per_pass": MAX_PER_PASS,
        **memory.health(),
        "outcomes": outcomes.health(),
        "note": c.NOTE,
    }


def reset_for_tests() -> None:
    _STATE.update({"passes": 0, "started_at": 0, "errors": 0,
                   "last_error": None, "last_pass": {}, "last_pass_ts": None,
                   "last_pass_ms": None, "latency_ms": []})
