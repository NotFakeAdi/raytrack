"""One place that knows what is supposed to be running.

§14. Before this there were eight `asyncio.Task` handles in `app.py`'s
lifespan and nothing that looked at them. A worker whose coroutine raised
out of its own loop simply stopped: the task object still existed, the
health block still reported the counters from its last pass, and the only
symptom was that the numbers stopped moving. There was no question anybody
could ask that would answer "the follow-up worker died forty minutes ago".

A registration is a NAME, a way to see the task, a way to make a new one,
and the subsystem's own health function. The restart callable is supplied
by `app.py` -- it is source code, registered at boot, not something
assembled from a database row -- which is what keeps §17's boundary
intact: this package can restart a worker it was told about and cannot
start anything it was not.

**`running` is a fact about the task, `enabled` is a fact about the
switch, and they are separate columns.** Every optional subsystem in this
repo creates its task unconditionally and returns immediately from the
loop while its switch is off, precisely so that "is it running" and "is it
switched on" stay two different questions. A registry that collapsed them
would report the Nansen worker as broken on every deploy that has not paid
for Nansen.
"""
from __future__ import annotations

import time

from . import contract as c

# name -> registration. Populated by app.py at boot; empty in a test
# process, which is why every reader here handles an empty registry as a
# real state (NOT_CONFIGURED) rather than as an error.
WORKERS: dict = {}

# Restarts, per worker, this process. Bounded and never reset by a
# restart, because "it has been restarted nine times" is the finding.
_RESTARTS: dict = {}
_LAST_RESTART: dict = {}


def _now() -> int:
    return int(time.time())


def register(name: str, *, task=None, restart=None, health=None,
             enabled=None, queue=None, cursor=None,
             critical: bool = False) -> None:
    """Record a worker. Idempotent: re-registering replaces the entry.

    `task` is a CALLABLE returning the current task, not the task itself.
    A restart makes a new task object, and a registry holding the old one
    would report the corpse for ever -- which is the exact failure this
    file exists to catch, reproduced inside the thing catching it.
    """
    if name not in c.SUBSYSTEMS:
        # A worker nobody declared is a worker nobody watches. Refusing
        # here rather than accepting it keeps SUBSYSTEMS honest: the
        # contract lists what is supervised, and a test compares the two.
        raise ValueError(f"{name} is not in contract.SUBSYSTEMS")
    WORKERS[name] = {
        "name": name, "task": task, "restart": restart, "health": health,
        "enabled": enabled, "queue": queue, "cursor": cursor,
        "critical": bool(critical), "registered_at": _now(),
    }


def registered() -> list[str]:
    return sorted(WORKERS)


def _call(fn, default=None):
    if fn is None:
        return default
    try:
        return fn()
    except Exception as e:                                   # noqa: BLE001
        return {"error": f"{type(e).__name__}: {str(e)[:100]}"}


def _count(v):
    """A number, or None. A collection becomes its length, not itself.

    `errors` is a counter in eight of the nine health blocks and a dict of
    reasons in the ninth, so "how many" is still answerable -- and what
    reaches the row is always something a table cell can print.
    """
    if v is None or isinstance(v, bool):
        return None if v is None else int(v)
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, (list, tuple, set, dict)):
        return len(v)
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _text(v):
    """A short string, or None. Never a structure."""
    if v is None:
        return None
    if isinstance(v, (str, int, float)):
        return str(v)[:200]
    return f"{type(v).__name__} with {len(v) if hasattr(v, '__len__') else '?'} item(s)"


def _task_state(w: dict) -> dict:
    """What the event loop says about this worker's task."""
    t = _call(w.get("task"))
    if t is None:
        return {"running": False, "task": "NOT REGISTERED",
                "why": "no task handle was registered for this worker"}
    if isinstance(t, dict) and "error" in t:
        return {"running": False, "task": "UNKNOWN", "why": t["error"]}
    try:
        done = t.done()
    except Exception as e:                                   # noqa: BLE001
        return {"running": False, "task": "UNKNOWN",
                "why": f"{type(e).__name__}"}
    if not done:
        return {"running": True, "task": "RUNNING"}
    # A finished task is the interesting case, and its exception is the
    # whole diagnosis. `.exception()` on a cancelled task RAISES
    # CancelledError rather than returning it, which would have turned the
    # health read into the outage.
    try:
        if t.cancelled():
            return {"running": False, "task": "CANCELLED",
                    "why": "the task was cancelled (a shutdown, normally)"}
        exc = t.exception()
    except Exception as e:                                   # noqa: BLE001
        return {"running": False, "task": "DONE",
                "why": f"could not read the task's outcome: "
                       f"{type(e).__name__}"}
    if exc is not None:
        return {"running": False, "task": "CRASHED",
                "why": f"{type(exc).__name__}: {str(exc)[:160]}"}
    return {"running": False, "task": "RETURNED",
            "why": "the loop returned without an error, which a worker "
                   "loop should never do"}


def observe(name: str) -> dict:
    """§14's row for one worker. Reads counters; calls no provider."""
    w = WORKERS.get(name)
    if not w:
        return {"name": name, "state": c.NOT_CONFIGURED, "running": False,
                "why": "this worker is not registered in this process"}
    st = _task_state(w)
    h = _call(w.get("health"), {}) or {}
    if not isinstance(h, dict):
        h = {}
    # The health block's own answer wins, and the registered predicate is
    # only asked when it has none. Calling both meant every observation
    # ran the subsystem's health function TWICE -- and for a worker whose
    # health reads this registry, the second call was a loop.
    if "enabled" in h:
        enabled = bool(h.get("enabled"))
    else:
        enabled = _call(w.get("enabled"), True)
        if isinstance(enabled, dict):
            enabled = True

    # A subsystem's health block is a FOREIGN SHAPE. Nine of them were
    # written by nine different phases and they do not agree about what
    # `errors` is: most keep a counter, `services/deploy_worker.py` keeps
    # a dict of reasons. The registry's row says these are numbers, so it
    # is the registry's job to make them numbers -- passing a dict through
    # put an object into a `<td>` and the whole Operations page rendered
    # its error boundary instead.
    last_pass = _count(h.get("last_pass_ts") or h.get("last_pass_at"))
    row = {
        "name": name,
        "critical": w["critical"],
        "enabled": bool(enabled),
        "running": st["running"],
        "task": st["task"],
        "last_pass_ts": last_pass,
        "last_error": _text(h.get("last_error")),
        "errors": _count(h.get("errors")),
        "passes": _count(h.get("passes")),
        "queue_depth": _count(_call(w.get("queue"))),
        "cursor": _text(_call(w.get("cursor"))),
        "restarts": _RESTARTS.get(name, 0),
        "last_restart_ts": _LAST_RESTART.get(name),
        "why": st.get("why"),
    }
    row["state"] = _state(row)
    return row


# How long a worker may go without a pass before it is STALE. Generous,
# and per worker: the agent polls every 60s, the QA worker every six
# hours, and one ceiling over both would either miss the first or cry wolf
# about the second.
STALE_AFTER = {
    "followup_worker": 900, "deploy_worker": 1800, "backfill_worker": 1800,
    "autonomous_worker": 1800, "patterns_worker": 7200,
    "learning_worker": 7200, "nansen_worker": 7200, "agent_worker": 900,
    "ops_worker": 900,
}


def _state(row: dict) -> str:
    """The one word. UNKNOWN when nothing said, never HEALTHY by default."""
    if not row["enabled"]:
        # Off is a state, not a fault. The task still exists and its loop
        # still returns immediately; that is by design in every optional
        # subsystem here and must not read as broken.
        return c.OFF
    if not row["running"]:
        return c.BLOCKED
    last = row.get("last_pass_ts")
    if last is None:
        # Running, enabled, and has never completed a pass. That is not
        # healthy and it is not broken: it may have started ten seconds
        # ago. UNKNOWN is the honest word and §37 requires it not to be
        # rounded up.
        return c.UNKNOWN
    limit = STALE_AFTER.get(row["name"], 3600)
    if _now() - int(last) > limit:
        return c.DEGRADED
    if row.get("errors") and row.get("passes") and \
            int(row["errors"]) >= max(3, int(row["passes"]) // 2):
        return c.DEGRADED
    return c.HEALTHY


def snapshot() -> dict:
    """Every registered worker, plus the counts a surface wants."""
    rows = [observe(n) for n in registered()]
    by_state: dict = {}
    for r in rows:
        by_state[r["state"]] = by_state.get(r["state"], 0) + 1
    worst = c.HEALTHY
    if not rows:
        worst = c.NOT_CONFIGURED
    elif any(r["state"] == c.BLOCKED and r["critical"] for r in rows):
        worst = c.BLOCKED
    elif any(r["state"] in (c.BLOCKED, c.DEGRADED) for r in rows):
        worst = c.DEGRADED
    elif all(r["state"] in (c.OFF, c.UNKNOWN) for r in rows):
        worst = c.UNKNOWN
    # `declared` is the number of WORKERS, not of watched subsystems. The
    # supervisor also watches the database, the providers and the webhook,
    # none of which is a task anything registers -- counting them made a
    # fully-registered process read "9 / 18" on the Command Centre.
    return {"state": worst, "workers": rows, "by_state": by_state,
            "registered": len(rows),
            "declared": len(c.WORKER_SUBSYSTEMS),
            "also_watched": len(c.WATCHED_SUBSYSTEMS)}


def restart(name: str) -> dict:
    """Make a new task for a registered worker. Bounded and recorded.

    Bounded twice: by attempts in this process and by a cooldown, so a
    worker whose loop raises immediately cannot be restarted in a tight
    circle by a supervisor doing its job. §48: the supervisor must not
    become a failure source.
    """
    w = WORKERS.get(name)
    if not w:
        return {"ok": False, "why": f"{name} is not registered"}
    if w.get("restart") is None:
        return {"ok": False, "why": f"{name} registered no restart, so it "
                                    f"can be watched but not restarted"}
    n = _RESTARTS.get(name, 0)
    if n >= c.repair_max_attempts():
        return {"ok": False, "attempts": n,
                "why": f"{name} has already been restarted {n} times this "
                       f"process; the ceiling is "
                       f"{c.repair_max_attempts()}"}
    last = _LAST_RESTART.get(name)
    if last and _now() - last < c.repair_cooldown_s():
        return {"ok": False, "attempts": n,
                "why": f"{name} was restarted {_now() - last}s ago and the "
                       f"cooldown is {c.repair_cooldown_s()}s"}
    try:
        w["restart"]()
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "attempts": n,
                "why": f"{type(e).__name__}: {str(e)[:140]}"}
    _RESTARTS[name] = n + 1
    _LAST_RESTART[name] = _now()
    return {"ok": True, "attempts": n + 1}


def reset_for_tests() -> None:
    WORKERS.clear()
    _RESTARTS.clear()
    _LAST_RESTART.clear()
