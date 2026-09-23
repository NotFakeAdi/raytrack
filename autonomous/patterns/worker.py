"""The loop that runs the research layer, and nothing else.

One job per pass, chosen by whichever is most overdue. Not six jobs in one
pass: mining reads the whole window and archetypes measure a population, and
doing both plus validation plus anomalies in one go is a pass long enough to
be felt by everything sharing the event loop. The pass that ships is small,
frequent, and always finishes.

It reuses the conventions of the worker one directory up rather than
inventing new ones: a wrapped task that cannot take the boot down, an
environment switch checked every iteration so it can be stopped on a running
process, a wall-clock budget rather than a count, and counters instead of a
row written per pass.

It cannot promote anything. Mining stops at CANDIDATE and validation stops at
VALIDATED; ACTIVE is an operator's act through an admin route. A worker that
could switch a mined correlation on is a worker one bug away from the bot
telling somebody something no human ever approved.
"""
from __future__ import annotations

import asyncio
import time

from audit.redact import redact
from data.repo import safe

from . import anomalies, archetypes, contract as c, ledger, mining, validation

# How often each job wants to run. Mining is the expensive one and the one
# whose answer changes slowest -- a pattern that needs an hourly re-mine is a
# pattern that is not a pattern.
CADENCE = {
    "outcomes": c._int_env("PATTERNS_OUTCOMES_S", 30 * 60),
    "validate": c._int_env("PATTERNS_VALIDATE_S", 3600),
    "anomalies": c._int_env("PATTERNS_ANOMALIES_S", 3600),
    "mine": c._int_env("PATTERNS_MINE_S", 6 * 3600),
    "archetypes:wallet": c._int_env("PATTERNS_ARCHETYPES_S", 12 * 3600),
    "archetypes:token": c._int_env("PATTERNS_ARCHETYPES_S", 12 * 3600),
    "archetypes:deployer": c._int_env("PATTERNS_ARCHETYPES_S", 12 * 3600),
    "decay": c._int_env("PATTERNS_DECAY_S", 24 * 3600),
}

# How far back a mining pass reads. Ninety days is the window over which this
# store holds enough graded outcomes to compare anything; shorter and the
# baseline is a handful of alerts, longer and a pattern from a market that no
# longer exists keeps being re-measured as though it were current.
MINE_WINDOW_S = c._int_env("PATTERNS_MINE_WINDOW_S", 90 * 86400)

POLL_S = float(c._int_env("PATTERNS_POLL_S", 300))
OFF_POLL_S = 120.0
ERROR_BACKOFF_S = 60.0
PASS_BUDGET_S = float(c._int_env("PATTERNS_PASS_BUDGET_S", 20))

STATE: dict = {
    "passes": 0, "last_pass_ts": None, "last_pass_ms": None, "last_pass": {},
    "errors": 0, "last_error": None, "started_at": None, "enabled": None,
    "jobs": {},
}


def _now() -> int:
    return int(time.time())


def _err(e: Exception) -> str:
    return f"{type(e).__name__}: {redact(e)[:120]}"


def due(now: int | None = None) -> str | None:
    """The most overdue job, or None when nothing is.

    Most overdue rather than round-robin: after a restart every job looks
    due at once, and running them in a fixed order would starve whichever
    one happened to be last in the list for as many passes as there are jobs.
    """
    now = int(now or _now())
    worst, name = 0, None
    for job, every in CADENCE.items():
        last = int((ledger.cursor(job) or {}).get("cursor_ts") or 0)
        overdue = now - (last + int(every))
        if overdue >= 0 and overdue >= worst:
            worst, name = overdue, job
    return name


# ===========================================================================
# The jobs
# ===========================================================================

@safe({"joined": 0, "state": c.UNAVAILABLE})
def join_outcomes(limit: int = 200, now: int | None = None) -> dict:
    """Give an outcome to observations whose horizon has since matured.

    An observation recorded while its horizon was still open has no outcome,
    and NOT_COMPUTED is the honest state for it. This is what turns that into
    a measurement later -- and it reads the same `alert_performance` rows
    every other outcome in the product is read from, so a pattern's result
    and an alert's result are the same number.
    """
    from . import features
    now = int(now or _now())
    rows = ledger.unmeasured(limit=limit,
                             before=now - 86400) or []
    ids = [r.get("alert_id") for r in rows if r.get("alert_id")]
    if not ids:
        return {"joined": 0, "looked": len(rows), "state": c.COMPUTED,
                "why": "no matured observation is waiting on an outcome"}
    got = features.outcomes(ids, c.DEFAULT_HORIZON)
    joined = 0
    for row in rows:
        out = got.get(int(row.get("alert_id") or 0)) or {}
        if out.get("state") not in (c.COMPUTED, c.UNAVAILABLE):
            continue
        joined += ledger.set_outcome(
            row["observation_key"], pct=out.get("pct"),
            basis=out.get("basis"), horizon=c.DEFAULT_HORIZON,
            at=out.get("at") or now, state=out["state"])
    return {"joined": joined, "looked": len(rows), "state": c.COMPUTED}


def _mine(now: int) -> dict:
    return mining.mine(since=now - MINE_WINDOW_S,
                       horizon=c.DEFAULT_HORIZON, now=now)


JOBS = {
    "outcomes": lambda now: join_outcomes(now=now),
    "validate": lambda now: validation.sweep(now=now),
    "anomalies": lambda now: anomalies.sweep(now=now),
    "mine": _mine,
    "archetypes:wallet": lambda now: archetypes.refresh(c.E_WALLET, now=now),
    "archetypes:token": lambda now: archetypes.refresh(c.E_TOKEN, now=now),
    "archetypes:deployer": lambda now: archetypes.refresh(c.E_DEPLOYER,
                                                          now=now),
    "decay": lambda now: ledger.decay(now),
}


# ===========================================================================
# The pass
# ===========================================================================

async def pass_once(job: str | None = None) -> dict:
    """One bounded pass: at most one job. Never raises out of a job."""
    if not c.engine_enabled():
        STATE["enabled"] = False
        return {"state": "OFF", "why": "AUTONOMOUS_PATTERNS is switched off"}
    STATE["enabled"] = True
    if STATE["started_at"] is None:
        STATE["started_at"] = _now()
    now = _now()
    job = job or due(now)
    if not job:
        return {"state": "IDLE", "why": "no job is due yet",
                "next": _next_due(now)}

    t0 = time.perf_counter()
    out = {"state": "RAN", "job": job}
    try:
        got = JOBS[job](now) or {}
        out["result"] = {k: v for k, v in got.items()
                         if k not in ("patterns", "cutoffs")}
        ledger.advance(job, ts=now)
    except asyncio.CancelledError:
        raise
    except Exception as e:                                       # noqa: BLE001
        STATE["errors"] += 1
        STATE["last_error"] = _err(e)
        out["state"] = "FAILED"
        out["error"] = STATE["last_error"]
        # The cursor still moves. A job that throws every time would otherwise
        # be picked as "most overdue" on every pass for ever, and no other job
        # would ever run -- one broken job silently stopping the whole layer.
        ledger.advance(job, ts=now, error=STATE["last_error"])
        print("[patterns]", job, STATE["last_error"])

    out["ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    STATE["passes"] += 1
    STATE["last_pass_ts"] = _now()
    STATE["last_pass_ms"] = out["ms"]
    STATE["last_pass"] = out
    STATE["jobs"][job] = {"at": now, "ms": out["ms"],
                          "state": out["state"]}
    return out


def _next_due(now: int) -> dict:
    out = {}
    for job, every in CADENCE.items():
        last = int((ledger.cursor(job) or {}).get("cursor_ts") or 0)
        out[job] = max(0, (last + int(every)) - now)
    return out


async def worker(stop: asyncio.Event | None = None,
                 poll: float = POLL_S) -> None:
    """The long-lived loop. Idles, backs off, and never raises."""
    while not (stop and stop.is_set()):
        if not c.engine_enabled():
            if STATE["enabled"] is not False:
                print("[patterns] off (AUTONOMOUS_PATTERNS)")
            STATE["enabled"] = False
            await asyncio.sleep(OFF_POLL_S)
            continue
        try:
            got = await pass_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:                                   # noqa: BLE001
            STATE["errors"] += 1
            STATE["last_error"] = _err(e)
            print("[patterns]", STATE["last_error"])
            await asyncio.sleep(ERROR_BACKOFF_S)
            continue
        if got.get("state") == "RAN":
            print(f"[patterns] {got.get('job')} in {got.get('ms')}ms")
        # A pass that ran comes straight back, because after a restart every
        # job is overdue and waiting a full poll between them would take half
        # an hour to catch up. A pass with nothing due waits.
        await asyncio.sleep(1.0 if got.get("state") == "RAN" else poll)


@safe({"state": c.UNAVAILABLE, "why": "the pattern layer could not be read"})
def health() -> dict:
    """What /health and the dashboard say about the research layer."""
    counts = ledger.counts_by_status()
    return {
        "enabled": c.engine_enabled(),
        "passes": STATE["passes"],
        "last_pass_ts": STATE["last_pass_ts"],
        "last_pass_ms": STATE["last_pass_ms"],
        "last_pass": STATE["last_pass"],
        "errors": STATE["errors"],
        "last_error": STATE["last_error"],
        "started_at": STATE["started_at"],
        "jobs": STATE["jobs"],
        "next_due": _next_due(_now()),
        "patterns": counts,
        # Said plainly, because it is the number somebody actually wants:
        # how many mined correlations are allowed to influence anything.
        "active": counts.get(c.ACTIVE, 0),
        "shadow": sum(counts.get(s, 0) for s in
                      (c.DISCOVERED, c.CANDIDATE, c.VALIDATING, c.VALIDATED)),
        "anomalies": anomalies.counts_by_kind(),
        "promotion": "an operator switches a pattern on; nothing here can",
    }
