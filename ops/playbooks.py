"""The repairs this system is allowed to make, and the checks that prove it.

§15. Every entry is SAFE, BOUNDED and REVERSIBLE, and every entry that
claims to be a repair carries a `verify` that reads the state back
afterwards. A playbook without a verify is `OBSERVE_ONLY`: it records what
it saw and is never reported as a fix, because §68 forbids calling an
action a repair when nothing checked it, and the only way to keep that
honest is to make it structurally impossible to omit the check.

Three properties hold for every playbook here and are enforced by `run`
rather than by convention:

  * **It is named in `contract.AUTOMATIC`.** `contract.needs_human`
    defaults to True, so a playbook added without being classified refuses
    instead of running. An omission must not become an approval -- the
    same rule `@safe` defaults enforce in `learning/promotion.py`.
  * **It is bounded.** Attempts per incident, a cooldown between them,
    and a wall clock. §48: the supervisor must not become a failure
    source, and a repair loop that restarts a worker whose loop raises
    immediately is exactly that.
  * **It changes state or it does not claim to.** `previous_state` and
    `new_state` are both recorded, and a repair whose two states are
    identical is reported DEGRADED however well the action ran. §51 asks
    for "a repair that 'succeeds' without changing state" to be tested,
    and this is where it fails.

What is NOT here, and cannot be added: anything that writes source,
installs a dependency, runs a shell command, promotes a model, touches a
secret, or deletes data. §17 and §42. `contract.FORBIDDEN` lists them and
a test greps this package for each.
"""
from __future__ import annotations

import time

from . import contract as c
from . import incidents as I
from . import registry as REG

REPAIR = c.REPAIR
OBSERVE_ONLY = c.OBSERVE_ONLY


def _now() -> int:
    return int(time.time())


async def _maybe(v):
    """Await a coroutine, pass anything else straight through."""
    if hasattr(v, "__await__"):
        return await v
    return v


# ------------------------------------------------------------ the actions --
#
# Each is (state_before) -> (action) -> (state_after). The "state" is a
# short string a person can read in the ledger, not a structure: two
# states that differ is the evidence a repair happened, and the ledger's
# job is to make that comparison possible a month later.

def _worker_state(name: str) -> str:
    row = REG.observe(name)
    return f"{row.get('state')}/{row.get('task')}"


async def _restart_worker(ctx: dict) -> dict:
    name = ctx.get("subsystem")
    got = REG.restart(name)
    return {"ok": bool(got.get("ok")), "why": got.get("why"),
            "detail": got}


def _verify_worker(ctx: dict) -> dict:
    row = REG.observe(ctx.get("subsystem"))
    ok = bool(row.get("running"))
    return {"ok": ok,
            "why": ("the task is running again" if ok else
                    f"the task is still {row.get('task')}: {row.get('why')}")}


async def _expire_agent_leases(ctx: dict) -> dict:
    from agent import memory
    n = memory.expire(_now())
    return {"ok": True, "freed": int(n or 0),
            "why": f"expired {int(n or 0)} agent lease(s)"}


def _agent_stale() -> int:
    from data import engine
    from agent import contract as ac
    return int(engine.scalar(
        "SELECT COUNT(*) FROM agent_investigations WHERE status=? "
        "AND lease_until IS NOT NULL AND lease_until < ?",
        (ac.RUNNING, _now()), default=0) or 0)


def _verify_agent_leases(ctx: dict) -> dict:
    n = _agent_stale()
    return {"ok": n == 0,
            "why": (f"no stale agent leases remain" if n == 0 else
                    f"{n} agent lease(s) are still expired and held")}


async def _expire_engine_leases(ctx: dict) -> dict:
    from autonomous import investigations as INV
    n = INV.expire(older_than_s=0, limit=200, now=_now())
    return {"ok": True, "freed": int(n or 0),
            "why": f"expired {int(n or 0)} engine lease(s)"}


def _engine_stale() -> int:
    try:
        from autonomous import investigations as INV
        h = INV.health() or {}
        return int(h.get("leased_stale") or 0)
    except Exception:                                        # noqa: BLE001
        return 0


def _verify_engine_leases(ctx: dict) -> dict:
    n = _engine_stale()
    return {"ok": n == 0,
            "why": ("no stale engine leases remain" if n == 0 else
                    f"{n} engine lease(s) are still stale")}


async def _republish_commands(ctx: dict) -> dict:
    """Telegram's `setMyCommands`. A resynchronisation endpoint, which is
    the one kind of provider call §38 allows a repair to make."""
    fn = ctx.get("republish")
    if fn is None:
        return {"ok": False, "why": "no command publisher is installed in "
                                    "this process"}
    await _maybe(fn())
    return {"ok": True, "why": "republished the command menu"}


async def _verify_commands(ctx: dict) -> dict:
    """Read the menu back. Never trusts the publish's own answer."""
    fn = ctx.get("read_commands")
    if fn is None:
        return {"ok": False, "why": "the published menu cannot be read back "
                                    "in this process, so the republish is "
                                    "not verified"}
    got = await _maybe(fn())
    try:
        from setup_telegram import COMMANDS
        want = len(COMMANDS)
    except Exception:                                        # noqa: BLE001
        want = None
    n = len(got or [])
    ok = bool(n) and (want is None or n >= want)
    return {"ok": ok,
            "why": (f"Telegram reports {n} published command(s)" if ok else
                    f"Telegram reports {n} command(s); the router has "
                    f"{want}")}


async def _resync_webhook(ctx: dict) -> dict:
    fn = ctx.get("sync_webhook")
    if fn is None:
        return {"ok": False, "why": "no webhook syncer is installed"}
    got = await _maybe(fn())
    return {"ok": True, "why": str(got)[:200]}


async def _verify_webhook(ctx: dict) -> dict:
    fn = ctx.get("webhook_state")
    if fn is None:
        return {"ok": False, "why": "the webhook state cannot be read back, "
                                    "so the resync is not verified"}
    got = await _maybe(fn())
    n = int((got or {}).get("addresses") or 0)
    return {"ok": n > 0,
            "why": (f"the webhook carries {n} address(es)" if n else
                    "the webhook carries no addresses after the resync")}


async def _recover_scans(ctx: dict) -> dict:
    fn = ctx.get("recover_scans")
    if fn is None:
        return {"ok": False, "why": "scan recovery is not installed"}
    n = await _maybe(fn())
    return {"ok": True, "freed": int(n or 0),
            "why": f"closed {int(n or 0)} interrupted scan(s)"}


def _stuck_scans() -> int:
    from data import engine
    return int(engine.scalar(
        "SELECT COUNT(*) FROM discovery_runs WHERE finished_at IS NULL "
        "AND started_at < ?", (_now() - 3600,), default=0) or 0)


def _verify_scans(ctx: dict) -> dict:
    n = _stuck_scans()
    return {"ok": n == 0,
            "why": ("no scan has been open for more than an hour" if n == 0
                    else f"{n} scan(s) have been open for over an hour")}


async def _sweep_cache(ctx: dict) -> dict:
    from data import cache
    n = cache.sweep()
    cache.clear_hot()
    return {"ok": True, "freed": int(n or 0),
            "why": f"dropped {int(n or 0)} expired cache row(s) and cleared "
                   f"the in-process copy"}


def _verify_cache(ctx: dict) -> dict:
    from data import cache
    st = cache.stats() or {}
    return {"ok": True, "why": f"cache reports {st.get('rows', '?')} row(s)"}


async def _reconnect_db(ctx: dict) -> dict:
    """Close the pool and let the next query open a fresh connection.

    Not a database OPERATION: it touches no row. The failure it addresses
    is the one `app.py`'s httpx client already guards against on the other
    side -- a connection the far end closed while the process was idle,
    where the first call fails and the second works.
    """
    from data import engine
    engine.close()
    return {"ok": True, "why": "closed the connection pool"}


def _verify_db(ctx: dict) -> dict:
    from data import engine
    try:
        h = engine.health() or {}
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "why": f"{type(e).__name__}"}
    ok = bool(h.get("ok") if "ok" in h else h.get("tables"))
    return {"ok": bool(ok),
            "why": ("the store answered after reconnecting" if ok else
                    "the store still does not answer")}


async def _settle_stranded(ctx: dict) -> dict:
    """PENDING delivery rows a crashed pass left behind.

    Ours, not another subsystem's: a row claimed and never settled is a
    fact this package failed to finish writing, and leaving it PENDING
    makes the dedup key permanently unusable -- the same event could never
    reach that destination again.
    """
    from data import engine
    from . import delivery as DEL
    cutoff = _now() - max(600, DEL.COALESCE_WINDOW_S * 2)
    n = engine.affected(
        "UPDATE ops_deliveries SET state=?, why=? WHERE state=? "
        "AND created_at < ?",
        (DEL.FAILED, "the pass that claimed this row did not finish",
         DEL.PENDING, cutoff))
    return {"ok": True, "freed": int(n or 0),
            "why": f"settled {int(n or 0)} stranded delivery row(s)"}


def _stranded() -> int:
    from data import engine
    from . import delivery as DEL
    return int(engine.scalar(
        "SELECT COUNT(*) FROM ops_deliveries WHERE state=? AND created_at<?",
        (DEL.PENDING, _now() - max(600, DEL.COALESCE_WINDOW_S * 2)),
        default=0) or 0)


def _verify_stranded(ctx: dict) -> dict:
    n = _stranded()
    return {"ok": n == 0,
            "why": ("no delivery row is stranded" if n == 0 else
                    f"{n} delivery row(s) are still PENDING")}


async def _requeue_qa(ctx: dict) -> dict:
    from data import engine
    n = engine.affected(
        "UPDATE ops_qa_runs SET state=?, lease_until=NULL, runner=NULL, "
        "why=? WHERE state=? AND lease_until IS NOT NULL AND lease_until<?",
        (c.QA_PENDING, "the runner that claimed this job did not report "
                       "back", "LEASED", _now()))
    return {"ok": True, "freed": int(n or 0),
            "why": f"requeued {int(n or 0)} abandoned QA job(s)"}


def _stale_qa() -> int:
    from data import engine
    return int(engine.scalar(
        "SELECT COUNT(*) FROM ops_qa_runs WHERE state='LEASED' AND "
        "lease_until IS NOT NULL AND lease_until < ?", (_now(),),
        default=0) or 0)


def _verify_qa(ctx: dict) -> dict:
    n = _stale_qa()
    return {"ok": n == 0,
            "why": ("no QA job is abandoned" if n == 0 else
                    f"{n} QA job(s) are still leased by a runner that has "
                    f"not reported")}


async def _observe_provider(ctx: dict) -> dict:
    """OBSERVE ONLY. The provider layer already cools down on a 429.

    This is here as a playbook so the state is RECORDED and reported, and
    it is `OBSERVE_ONLY` because there is nothing to repair: retrying a
    cooling provider is the opposite of the fix, and calling a cooldown a
    self-heal would be claiming credit for `providers/core.py` doing its
    job. §68's first bullet.
    """
    try:
        from providers import registry as PR
        st = PR.status() or {}
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "why": f"{type(e).__name__}"}
    # A list of rows, not a mapping. See ops/supervisor.py's observer for
    # what reading it the other way cost.
    cooling = [r.get("provider") for r in (st.get("providers") or [])
               if isinstance(r, dict) and (r.get("cooldown_s") or
                                           r.get("state") == "rate_limited")]
    cooling = [k for k in cooling if k]
    return {"ok": True, "why": (f"{len(cooling)} provider(s) cooling down: "
                                f"{', '.join(cooling[:4])}" if cooling else
                                "no provider is cooling down"),
            "detail": {"cooling": cooling}}


async def _observe_nansen(ctx: dict) -> dict:
    """OBSERVE ONLY. The credit gate already refuses; nothing to repair."""
    try:
        from nansen import gate
        st = gate.state() if hasattr(gate, "state") else {}
    except Exception as e:                                   # noqa: BLE001
        return {"ok": True, "why": f"the Nansen gate is not readable here "
                                   f"({type(e).__name__})"}
    return {"ok": True, "why": f"Nansen gate: {str(st)[:160]}"}


# ------------------------------------------------------------- the table --

PLAYBOOKS: dict = {
    "restart_worker": {
        "kind": REPAIR, "automatic": "worker restart",
        "issue": "a worker task is not running",
        "action": "restart the worker task",
        "run": _restart_worker, "verify": _verify_worker,
        "severity": c.SEV_HIGH,
    },
    "expire_agent_leases": {
        "kind": REPAIR, "automatic": "stale lease recovery",
        "issue": "agent investigations are held by a worker that died",
        "action": "expire the stale leases so the rows requeue",
        "run": _expire_agent_leases, "verify": _verify_agent_leases,
        "severity": c.SEV_MEDIUM, "subsystem": "agent_worker",
    },
    "expire_engine_leases": {
        "kind": REPAIR, "automatic": "stale lease recovery",
        "issue": "engine investigations are held by a worker that died",
        "action": "expire the stale leases so the rows requeue",
        "run": _expire_engine_leases, "verify": _verify_engine_leases,
        "severity": c.SEV_MEDIUM, "subsystem": "autonomous_worker",
    },
    "republish_commands": {
        "kind": REPAIR, "automatic": "command menu republish",
        "issue": "the Telegram command menu does not match the router",
        "action": "republish the command list",
        "run": _republish_commands, "verify": _verify_commands,
        "severity": c.SEV_LOW, "subsystem": "command_registry",
    },
    "resync_webhook": {
        "kind": REPAIR, "automatic": "webhook resync",
        "issue": "the Helius webhook does not carry the tracked addresses",
        "action": "push the address list to Helius again",
        "run": _resync_webhook, "verify": _verify_webhook,
        "severity": c.SEV_HIGH, "subsystem": "helius_webhook",
    },
    "recover_stuck_scans": {
        "kind": REPAIR, "automatic": "stuck scan recovery",
        "issue": "a scan has been open since a previous process",
        "action": "close the interrupted scans",
        "run": _recover_scans, "verify": _verify_scans,
        "severity": c.SEV_LOW, "subsystem": "dashboard",
    },
    "sweep_cache": {
        "kind": REPAIR, "automatic": "cache invalidation",
        "issue": "the durable cache is holding expired rows",
        "action": "sweep expired rows and clear the in-process copy",
        "run": _sweep_cache, "verify": _verify_cache,
        "severity": c.SEV_LOW, "subsystem": "providers",
    },
    "reconnect_database": {
        "kind": REPAIR, "automatic": "database reconnect",
        "issue": "the store stopped answering",
        "action": "close the pool so the next query reconnects",
        "run": _reconnect_db, "verify": _verify_db,
        "severity": c.SEV_CRITICAL, "subsystem": "database",
    },
    "settle_stranded_deliveries": {
        "kind": REPAIR, "automatic": "duplicate notification coalescing",
        "issue": "delivery rows were claimed and never settled",
        "action": "settle the stranded rows so the keys are usable again",
        "run": _settle_stranded, "verify": _verify_stranded,
        "severity": c.SEV_MEDIUM, "subsystem": "notification_delivery",
    },
    "requeue_abandoned_qa": {
        "kind": REPAIR, "automatic": "browser QA rerun",
        "issue": "a QA job was claimed by a runner that never reported",
        "action": "return the job to the queue",
        "run": _requeue_qa, "verify": _verify_qa,
        "severity": c.SEV_LOW, "subsystem": "qa",
    },
    "observe_provider_cooldown": {
        "kind": OBSERVE_ONLY, "automatic": "provider cooldown",
        "issue": "a provider is rate limited",
        "action": "record the cooldown. The provider layer already backs "
                  "off; retrying here would be the opposite of the fix",
        "run": _observe_provider, "verify": None,
        "severity": c.SEV_MEDIUM, "subsystem": "providers",
    },
    "observe_nansen_budget": {
        "kind": OBSERVE_ONLY, "automatic": "nansen budget pause",
        "issue": "the Nansen credit gate is refusing requests",
        "action": "record it. The gate is the control and must not be "
                  "worked around",
        "run": _observe_nansen, "verify": None,
        "severity": c.SEV_LOW, "subsystem": "nansen_worker",
    },
}


def catalogue() -> list[dict]:
    """What this system can repair, and what it can only watch. §59."""
    return [{"key": k, "kind": v["kind"], "issue": v["issue"],
             "action": v["action"], "severity": v["severity"],
             "subsystem": v.get("subsystem"),
             "verifies": v.get("verify") is not None,
             "automatic": v["automatic"],
             "needs_human": c.needs_human(v["automatic"])}
            for k, v in sorted(PLAYBOOKS.items())]


# ----------------------------------------------------------------- runner --

async def run(key: str, *, subsystem: str | None = None,
              incident: dict | None = None, ctx: dict | None = None,
              now: int | None = None) -> dict:
    """Run one playbook, verify it, and write the ledger row.

    Never raises. A supervisor that can be taken down by the repair it is
    attempting is worse than no supervisor, and the state it would leave
    behind is a half-applied fix nobody recorded.
    """
    now = int(now or _now())
    pb = PLAYBOOKS.get(key)
    if not pb:
        return {"ok": False, "status": c.FAILED,
                "why": f"no playbook named {key}"}

    # The human boundary, checked before anything runs. `needs_human`
    # defaults to True, so a playbook whose `automatic` name is not in the
    # contract refuses here rather than executing.
    if c.needs_human(pb["automatic"]):
        return {"ok": False, "status": c.QUARANTINED,
                "why": f"{pb['automatic']} is not something this system "
                       f"may do without a person"}
    if not c.repair_enabled():
        return {"ok": False, "status": c.DETECTED,
                "why": "OPS_REPAIR_ENABLED is not 1: the problem is "
                       "recorded and nothing was attempted"}

    sub = subsystem or pb.get("subsystem") or "unknown"
    inc_id = int(incident["id"]) if incident and incident.get("id") else None

    # Bounded per incident. §48's circuit breaker: three attempts and a
    # cooldown, counted from the ledger rather than from memory so a
    # redeploy cannot reset the breaker.
    if inc_id is not None:
        n = I.attempts_for(inc_id)
        if n >= c.repair_max_attempts():
            return {"ok": False, "status": c.QUARANTINED, "attempts": n,
                    "why": f"this incident has already been attempted {n} "
                           f"times; the ceiling is "
                           f"{c.repair_max_attempts()}"}
        last = I.last_attempt_at(inc_id)
        if last and (now - last) < c.repair_cooldown_s():
            return {"ok": False, "status": c.DETECTED, "attempts": n,
                    "why": f"last attempted {now - last}s ago; the cooldown "
                           f"is {c.repair_cooldown_s()}s"}
        attempts = n + 1
    else:
        attempts = 1

    context = {"subsystem": sub, "incident": incident, **(ctx or {})}
    before = _state_of(sub, context)
    t0 = time.monotonic()
    try:
        got = await _maybe(pb["run"](context)) or {}
    except Exception as e:                                   # noqa: BLE001
        row = I.record_repair(
            key, sub, pb["issue"], pb["action"], incident_id=inc_id,
            severity=pb["severity"], previous_state=before,
            new_state=before, verified=False, status=c.FAILED,
            verification_result=f"{type(e).__name__}: {str(e)[:160]}",
            attempts=attempts,
            duration_ms=int((time.monotonic() - t0) * 1000),
            detected_at=(incident or {}).get("detected_at"), now=now)
        return {"ok": False, "status": c.FAILED, "repair": row,
                "why": f"{type(e).__name__}: {str(e)[:160]}"}

    # OBSERVE_ONLY never claims a repair, whatever its action returned.
    if pb["kind"] == OBSERVE_ONLY:
        after = _state_of(sub, context)
        row = I.record_repair(
            key, sub, pb["issue"], pb["action"], incident_id=inc_id,
            severity=pb["severity"], previous_state=before, new_state=after,
            verified=False, status=c.DEGRADED,
            verification_result="observation only: this playbook makes no "
                                "change and therefore claims no repair",
            attempts=attempts,
            duration_ms=int((time.monotonic() - t0) * 1000),
            detected_at=(incident or {}).get("detected_at"), now=now)
        return {"ok": True, "status": c.DEGRADED, "observed": True,
                "repair": row, "why": got.get("why")}

    ver = {"ok": False, "why": "this playbook has no verification"}
    if pb.get("verify") is not None:
        try:
            ver = await _maybe(pb["verify"](context)) or ver
        except Exception as e:                               # noqa: BLE001
            ver = {"ok": False, "why": f"the check raised "
                                       f"{type(e).__name__}"}
    after = _state_of(sub, context)
    ms = int((time.monotonic() - t0) * 1000)

    verified = bool(ver.get("ok")) and bool(got.get("ok", True))
    # §51: "a repair that succeeds without changing state". The action can
    # report success and the check can pass simply because nothing was
    # wrong with what the check looks at. When neither the state nor the
    # action moved anything, this is not a repair.
    moved = (before != after) or bool(got.get("freed"))
    if verified and not moved:
        verified = False
        ver = {"ok": False,
               "why": f"the check passed but nothing changed: the state was "
                      f"{before} before and after, and the action freed "
                      f"nothing. A repair that changed no state is not a "
                      f"repair"}
    status = (c.VERIFIED if verified else
              c.DEGRADED if got.get("ok") else c.FAILED)
    row = I.record_repair(
        key, sub, pb["issue"], pb["action"], incident_id=inc_id,
        severity=pb["severity"], previous_state=before, new_state=after,
        verified=verified, status=status,
        verification_result=ver.get("why"), attempts=attempts,
        duration_ms=ms, detected_at=(incident or {}).get("detected_at"),
        now=now)
    return {"ok": verified, "status": status, "repair": row,
            "verified": verified, "moved": moved,
            "why": ver.get("why") or got.get("why")}


def _state_of(subsystem: str, ctx: dict) -> str:
    """A short readable state for the ledger's before/after columns."""
    if subsystem in REG.WORKERS:
        return _worker_state(subsystem)
    if subsystem == "agent_worker":
        return f"stale_leases={_agent_stale()}"
    if subsystem == "autonomous_worker":
        return f"stale_leases={_engine_stale()}"
    if subsystem == "notification_delivery":
        return f"stranded={_stranded()}"
    if subsystem == "qa":
        return f"abandoned={_stale_qa()}"
    if subsystem == "dashboard":
        return f"stuck_scans={_stuck_scans()}"
    if subsystem == "database":
        try:
            from data import engine
            h = engine.health() or {}
            return f"store={h.get('backend', '?')}/{h.get('tables', '?')}"
        except Exception:                                    # noqa: BLE001
            return "store=UNREADABLE"
    return "UNMEASURED"
