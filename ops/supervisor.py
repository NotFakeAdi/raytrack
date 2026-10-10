"""OBSERVE -> CLASSIFY -> REPAIR -> VERIFY -> RECORD -> NOTIFY -> WATCH.

§48. The loop is deliberately boring and completely deterministic: it
reads counters that other layers already keep, compares them with
thresholds written down here, and either raises an incident or resolves
one. There is no model in this file and there is no judgement call in it,
which is the §42 boundary -- the engine reasons about evidence, the
supervisor does not reason at all.

**Observation costs nothing.** §38: the operations layer must not create
provider calls to measure its own health. Every check below reads an
in-process counter, a registered health function, or one bounded indexed
query. Nothing here calls Helius, DexScreener, GeckoTerminal or Nansen,
and a test asserts that this module imports none of them.

**An incident is raised before anything is attempted, and resolved only
when the thing it was about reads healthy again.** A repair never closes
its own incident: a fix marking its own homework is how "self-healing"
becomes a word for a retry, and the ledger exists to make that
distinction checkable.

**Not everything observed is repaired.** `OBSERVE_ONLY` playbooks record
and report. A P0 is never repaired automatically at all -- §49's first
rule is stop, preserve, tell somebody, and a data-integrity problem is the
last thing that should be met with an automatic action.
"""
from __future__ import annotations

import time

from data.repo import safe

from . import contract as c
from . import delivery as DEL
from . import destinations as D
from . import incidents as I
from . import playbooks as PB
from . import registry as REG
from . import routing as R

# What the process installs for the playbooks that need a callable
# (republishing commands, resyncing the webhook, closing scans). Empty in
# a test process, and every playbook that needs one says so rather than
# pretending it ran.
CTX: dict = {}

_STATE = {"passes": 0, "started_at": 0, "errors": 0, "last_error": None,
          "last_pass": {}, "last_pass_ts": None, "last_pass_ms": None}

# A queue this deep is a backlog rather than a busy moment.
QUEUE_BACKLOG_AT = 500


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------- observers --
#
# Each returns a list of findings. A finding is
# (kind, subsystem, severity, title, subject, playbook, detail) and
# nothing else: classification is the mapping from a finding to a
# playbook, and keeping it in the finding means the decision is visible in
# the ledger rather than buried in an if-statement.

def _find(kind, subsystem, severity, title, *, subject="", playbook=None,
          detail=None, needs_human=False, packet=None) -> dict:
    return {"kind": kind, "subsystem": subsystem, "severity": severity,
            "title": title, "subject": subject, "playbook": playbook,
            "detail": detail or {}, "needs_human": needs_human,
            "packet": packet}


@safe([])
def _observe_workers() -> list:
    out = []
    snap = REG.snapshot()
    for w in snap.get("workers") or []:
        if w["state"] == c.BLOCKED:
            out.append(_find(
                "WORKER_DEAD", w["name"],
                c.SEV_HIGH if w["critical"] else c.SEV_MEDIUM,
                f"{w['name']} is not running ({w.get('task')})",
                playbook="restart_worker",
                detail={"task": w.get("task"), "why": w.get("why"),
                        "restarts": w.get("restarts")}))
        elif w["state"] == c.DEGRADED:
            # Running but not advancing. §51's "worker that returns but
            # stops advancing its cursor" -- the failure a liveness check
            # alone cannot see, which is why this reads last_pass_ts and
            # not task.done().
            out.append(_find(
                "WORKER_STALLED", w["name"], c.SEV_MEDIUM,
                f"{w['name']} is running but has not completed a pass "
                f"recently",
                playbook="restart_worker",
                detail={"last_pass_ts": w.get("last_pass_ts"),
                        "errors": w.get("errors"),
                        "last_error": w.get("last_error")}))
        depth = w.get("queue_depth")
        if isinstance(depth, int) and depth >= QUEUE_BACKLOG_AT:
            out.append(_find(
                "QUEUE_BACKLOG", w["name"], c.SEV_MEDIUM,
                f"{w['name']} has {depth} item(s) queued",
                detail={"depth": depth}))
    return out


@safe([])
def _observe_leases() -> list:
    # The autonomous engine's investigation leases were watched here too,
    # with an `expire_engine_leases` playbook; both went with the engine.
    out = []
    n = PB._stale_qa()
    if n:
        out.append(_find("STALE_LEASE", "qa", c.SEV_LOW,
                         f"{n} QA job(s) claimed by a runner that never "
                         f"reported",
                         playbook="requeue_abandoned_qa", detail={"stale": n}))
    return out


@safe([])
def _observe_store() -> list:
    from data import engine
    try:
        h = engine.health() or {}
    except Exception as e:                                   # noqa: BLE001
        return [_find("DATABASE_UNREADABLE", "database", c.SEV_CRITICAL,
                      f"the store raised {type(e).__name__} when asked for "
                      f"its health",
                      playbook="reconnect_database",
                      detail={"error": type(e).__name__})]
    if not h or (h.get("ok") is False):
        return [_find("DATABASE_UNREADABLE", "database", c.SEV_CRITICAL,
                      "the store did not answer",
                      playbook="reconnect_database", detail=h)]
    return _observe_disk(h.get("disk") or {})


def _observe_disk(d: dict) -> list:
    """The volume, from the reading /health already takes (30s cache).

    THE FULL VOLUME OF 2026-09-27 REACHED NOBODY. Every write failed, each
    failure became its caller's default, and the owner read "Tracking
    could not be saved." for a day -- while /health had the number. These
    raise an incident instead, with no playbook: freeing space means
    choosing what to delete, which is a person's call (ESCALATE).

    FULL is P0 (no write can commit, a DELETE included); LOW and a runaway
    journal are P1 -- still writing, and the window to act is now.
    """
    detail = {k: d.get(k) for k in ("free_mb", "total_mb", "used_pct",
                                    "wal_mb", "wal_limit_mb",
                                    "stale_db_mb") if d.get(k) is not None}
    out = []
    state = d.get("state")
    if state == "FULL":
        out.append(_find("DISK_FULL", "database", c.SEV_CRITICAL,
                         f"the volume is full ({d.get('free_mb')} MB free): "
                         f"no write can commit", detail=detail))
    elif state == "LOW":
        out.append(_find("DISK_LOW", "database", c.SEV_HIGH,
                         f"the volume is low ({d.get('free_mb')} MB free)",
                         detail=detail))
    if d.get("wal_runaway") is True:
        out.append(_find("WAL_RUNAWAY", "database", c.SEV_HIGH,
                         f"the write-ahead log is {d.get('wal_mb')} MB, over "
                         f"its {d.get('wal_limit_mb')} MB limit",
                         detail=detail))
    return out


@safe([])
def _observe_deliveries() -> list:
    out = []
    n = PB._stranded()
    if n:
        out.append(_find("STRANDED_DELIVERY", "notification_delivery",
                         c.SEV_MEDIUM,
                         f"{n} delivery row(s) were claimed and never "
                         f"settled",
                         playbook="settle_stranded_deliveries",
                         detail={"stranded": n}))
    for dest in D.all_rows(include_unauthorized=False):
        fails = int(dest.get("consecutive_failures") or 0)
        if fails >= 3:
            # A room that keeps refusing is a real finding and there is no
            # playbook for it: Telegram 403 means the bot was removed or
            # blocked, and re-sending is the wrong answer. Reported, not
            # repaired.
            out.append(_find(
                "DELIVERY_FAILURE", "notification_delivery",
                c.SEV_HIGH if fails >= 10 else c.SEV_MEDIUM,
                f"{dest.get('name') or dest['address']} has refused "
                f"{fails} message(s) in a row",
                subject=str(dest["address"]),
                detail={"last_error": dest.get("last_error"),
                        "kind": dest.get("kind")},
                needs_human=fails >= 10))
    return out


@safe([])
def _observe_routing() -> list:
    """§55: unconfigured routing is a state to report, not to default."""
    got = R.configured()
    if got.get("configured"):
        return []
    return [_find("ROUTING_UNCONFIGURED", "notification_delivery",
                  c.SEV_MEDIUM,
                  "alert destinations are not configured",
                  detail=got, needs_human=True)]


@safe([])
def _observe_home_config() -> list:
    """Owner section 46: invalid home configuration fails LOUDLY.

    A malformed TELEGRAM_CHAT_IDS token used to be dropped without a word,
    and an empty one quietly sent every alert to the fallback group. Both
    are a person's to fix -- no playbook may edit the environment -- so
    this is an incident for the admin DM (SYSTEM, which the home room has
    OFF). Counts only: the ids themselves are never written to a ledger.
    """
    import config
    try:
        errors = int(config.config_errors())
    except Exception:                                        # noqa: BLE001
        errors = 0
    fallback = any(d.get("fallback") for d in D.discovered()
                   if d.get("provenance") == c.FROM_ENV)
    if not errors and not fallback:
        return []
    bits = []
    if errors:
        bits.append(f"{errors} malformed id(s) in TELEGRAM_CHAT_IDS / "
                    f"TELEGRAM_ADMIN_IDS were ignored")
    if fallback:
        bits.append("TELEGRAM_CHAT_IDS names no room, so home alerts go to "
                    "the fallback group")
    return [_find("HOME_CONFIG_INVALID", "notification_delivery",
                  c.SEV_MEDIUM, "; ".join(bits),
                  detail={"config_errors": errors, "fallback": fallback},
                  needs_human=True)]


@safe([])
def _observe_scans() -> list:
    n = PB._stuck_scans()
    if not n:
        return []
    return [_find("STUCK_SCAN", "dashboard", c.SEV_LOW,
                  f"{n} scan(s) have been open for over an hour",
                  playbook="recover_stuck_scans", detail={"stuck": n})]


@safe([])
def _observe_providers() -> list:
    """Reads the provider layer's OWN counters. Calls nothing."""
    try:
        from providers import registry as PR
        st = PR.status() or {}
    except Exception:                                        # noqa: BLE001
        return []
    # `providers` is a LIST of rows, each naming itself. Read as a dict it
    # raised on `.items()` and the whole observer was swallowed by @safe,
    # so provider cooldowns were invisible while looking healthy -- the
    # exact shape of failure this package exists to catch, in the package.
    cooling = [r.get("provider") for r in (st.get("providers") or [])
               if isinstance(r, dict) and (r.get("cooldown_s") or
                                           r.get("state") == "rate_limited")]
    cooling = [k for k in cooling if k]
    if not cooling:
        return []
    return [_find("PROVIDER_COOLDOWN", "providers", c.SEV_MEDIUM,
                  f"{len(cooling)} provider(s) are cooling down",
                  subject=",".join(sorted(cooling))[:80],
                  playbook="observe_provider_cooldown",
                  detail={"cooling": cooling})]


OBSERVERS = (_observe_store, _observe_workers, _observe_leases,
             _observe_scans, _observe_deliveries, _observe_routing,
             _observe_home_config, _observe_providers)


def observe() -> list:
    """Every finding, this moment. Pure reads; no provider call."""
    out = []
    for fn in OBSERVERS:
        try:
            out.extend(fn() or [])
        except Exception as e:                               # noqa: BLE001
            _STATE["errors"] += 1
            _STATE["last_error"] = f"{fn.__name__}: {type(e).__name__}"
    return out


# --------------------------------------------------------------- classify --

def classify(finding: dict) -> dict:
    """What, if anything, may be done about this.

    Three outcomes and they are not the same: REPAIR (a playbook exists
    and may run), OBSERVE (a playbook exists that only records), and
    ESCALATE (no safe playbook, so this becomes an incident with a repair
    packet and a person is told).

    A P0 is never REPAIR. §49: a possible data-integrity or security
    problem is met by stopping and preserving, not by an automatic action
    whose own failure mode nobody has thought about at three in the
    morning.
    """
    key = finding.get("playbook")
    pb = PB.PLAYBOOKS.get(key) if key else None
    if finding.get("needs_human"):
        return {"action": "ESCALATE",
                "why": "this is on the list of things a person must do"}
    if pb is None:
        return {"action": "ESCALATE",
                "why": "no safe repair playbook covers this"}
    if finding.get("severity") == c.SEV_CRITICAL and key != \
            "reconnect_database":
        return {"action": "ESCALATE",
                "why": "P0 problems are preserved and reported, never "
                       "repaired automatically"}
    if pb["kind"] == c.OBSERVE_ONLY:
        return {"action": "OBSERVE", "playbook": key,
                "why": "there is nothing to repair; this is recorded"}
    return {"action": "REPAIR", "playbook": key,
            "why": f"{pb['action']}, then verify"}


def _packet_for(finding: dict) -> dict:
    return I.packet(
        finding["title"], subsystem=finding["subsystem"],
        worker=(finding["subsystem"] if finding["subsystem"]
                in REG.WORKERS else None),
        facts=_facts(finding["kind"], finding.get("detail") or {}),
        likely_module=_LIKELY.get(finding["kind"]),
        suggested_test=_SUGGESTED.get(finding["kind"]),
        unknown=["whether this is the cause or a symptom: the supervisor "
                 "observes counters and does not read stack traces"])


# ------------------------------------------------------------ the facts --
#
# The packet's facts are what the incident card prints, so they are named
# and given units HERE, where the finding is made -- `cards.py` renders and
# decides nothing. They were the raw detail dict, str()'d by the packet:
# the card read "Last_error None", "Free_mb 412", "Fallback True",
# "Families_unrouted ['WALLET']". The raw detail still goes to the
# incident row's `detail` column for the dashboard; only the card's copy
# is worded.

def _mb(v) -> str:
    return f"{float(v):,.0f} MB"


def _pct(v) -> str:
    return f"{float(v):.1f}%"


def _count(v) -> str:
    return f"{int(v):,}"


def _yes(v) -> str:
    return "yes" if v else "no"


def _words(v) -> str | None:
    items = [str(x) for x in (v or []) if x not in (None, "")]
    return ", ".join(items) or None


def _clock(v) -> str:
    return time.strftime("%H:%M UTC", time.gmtime(int(v)))


def _kind_word(v) -> str:
    return str(v).replace("_", " ").lower()


#: detail key -> (label, how its value is written).
_FACT_WORDS = {
    "free_mb": ("Free", _mb), "total_mb": ("Total", _mb),
    "used_pct": ("Used", _pct), "wal_mb": ("Write-ahead log", _mb),
    "wal_limit_mb": ("Log limit", _mb),
    "stale_db_mb": ("Stale database files", _mb),
    "task": ("Task", _kind_word), "why": ("Why", str),
    "restarts": ("Restarts", _count), "last_pass_ts": ("Last pass", _clock),
    "errors": ("Errors", _count), "last_error": ("Last error", str),
    "depth": ("Queued", lambda v: f"{int(v):,} items"),
    "stale": ("Abandoned QA jobs", _count),
    "stranded": ("Stranded rows", _count), "stuck": ("Stuck scans", _count),
    "kind": ("Room kind", _kind_word),
    "config_errors": ("Malformed ids", _count),
    "fallback": ("Fallback group in use", _yes),
    "destinations": ("Destinations", _count),
    "families_routed": ("Families routed", _words),
    "families_unrouted": ("Families unrouted", _words),
    "cooling": ("Cooling down", _words), "error": ("Error", str),
}

#: Keys a kind's title already says, or that another fact carries.
_FACT_SKIP = {
    # "alert destinations are not configured" IS configured=False and its
    # `why`; `rules` rides in "Live rules 0 of 0".
    "ROUTING_UNCONFIGURED": {"configured", "why", "rules"},
}


def _generic(v) -> str | None:
    """An unmapped value, written without a repr: a bool is yes/no, a list
    is joined, a nested dict is left to the dashboard's detail column."""
    if isinstance(v, bool):
        return _yes(v)
    if isinstance(v, (list, tuple, set)):
        return _words(v)
    if isinstance(v, dict):
        return None
    return str(v)


def _facts(kind: str, detail: dict) -> dict:
    """The finding's detail as labelled, unit-carrying facts, in order.
    A value nobody read (None) is left out, never written as "None"; an
    unmapped key keeps its own name (the card capitalises it)."""
    out: dict = {}
    skip = _FACT_SKIP.get(kind, set())
    for k, v in (detail or {}).items():
        if v is None or k in skip:
            continue
        if k == "live_rules" and kind == "ROUTING_UNCONFIGURED":
            rules = detail.get("rules")
            out["Live rules"] = (f"{int(v)} of {int(rules)}"
                                 if rules is not None else _count(v))
            continue
        label, fmt = _FACT_WORDS.get(k, (k, _generic))
        try:
            text = fmt(v)
        except (TypeError, ValueError):
            text = _generic(v)
        if text not in (None, ""):
            out[label] = text
    return out


# Where a person should start reading. Not a diagnosis -- a pointer, and
# §17 is explicit that the packet carries evidence rather than a fix.
_LIKELY = {
    "WORKER_DEAD": "app.py :: lifespan, and the worker's own module",
    "WORKER_STALLED": "the worker's pass function; look for a swallowed "
                      "exception inside the loop",
    "DATABASE_UNREADABLE": "data/engine.py :: connect",
    "DISK_FULL": "/health store.disk and store.biggest_mb_est; "
                 "data/retention.py :: drop_retired_tables",
    "DISK_LOW": "/health store.disk and store.biggest_mb_est; "
                "data/retention.py :: run_all",
    "WAL_RUNAWAY": "data/engine.py :: checkpoint, and the worker holding "
                   "a read transaction open",
    "DELIVERY_FAILURE": "ops/delivery.py :: dispatch, and the destination's "
                        "own state",
    "ROUTING_UNCONFIGURED": "ops/routing.py :: configured",
    "HOME_CONFIG_INVALID": "the TELEGRAM_CHAT_IDS / TELEGRAM_ADMIN_IDS "
                           "variables on the host; config.py :: _ids",
    "QUEUE_BACKLOG": "the worker's MAX_PER_PASS against its arrival rate",
}

_SUGGESTED = {
    "WORKER_DEAD": "assert the task is re-created and that a second "
                   "restart inside the cooldown is refused",
    "WORKER_STALLED": "assert last_pass_ts advances across two passes",
    "DATABASE_UNREADABLE": "assert engine.health() answers after close()",
    "DELIVERY_FAILURE": "assert a destination at 10 failures reads BLOCKED",
}


# The finding's KIND, as a notification category. The SYSTEM family has
# six categories and every escalation used to be routed as the general
# INCIDENT -- so a room that wanted only database problems could not ask
# for them, and five of the six were routeable and unreachable. The kinds
# with no category of their own stay INCIDENT, which is what that
# category is for.
_KIND_CATEGORY = {
    "WORKER_STALLED": c.WATCHER_STALLED,
    "QUEUE_BACKLOG": c.QUEUE_BACKLOG,
    "DATABASE_UNREADABLE": c.DATABASE_DEGRADED,
    "DISK_FULL": c.DATABASE_DEGRADED,
    "DISK_LOW": c.DATABASE_DEGRADED,
    "WAL_RUNAWAY": c.DATABASE_DEGRADED,
    "DELIVERY_FAILURE": c.DELIVERY_FAILURE,
    "PROVIDER_COOLDOWN": c.PROVIDER_FAILURE,
}


def category_of(kind: str) -> str:
    return _KIND_CATEGORY.get((kind or "").upper(), c.INCIDENT)


# ------------------------------------------------------------------ pass --

async def pass_once(now: int | None = None, *, notify=None) -> dict:
    """One supervision pass. Never raises.

    `notify(category, card_text, meta)` is injected. Without it the pass
    still observes, repairs and records -- it simply says nothing, which
    is the correct behaviour on a deploy with no routing configured and
    the reason §57 holds: nothing here notifies as a side effect of
    running.
    """
    now = int(now or _now())
    if not c.supervisor_enabled():
        return {"state": c.OFF, "why": "OPS_SUPERVISOR_ENABLED is not 1",
                "findings": 0}
    started = time.monotonic()
    if not _STATE["started_at"]:
        _STATE["started_at"] = now

    m = {"state": "RAN", "findings": 0, "incidents": 0, "repaired": 0,
         "verified": 0, "escalated": 0, "observed": 0, "resolved": 0,
         "notified": 0, "by_kind": {}}

    found = observe()
    m["findings"] = len(found)
    seen_fp = set()

    for f in found:
        fp = I.fingerprint(f["subsystem"], f["kind"], f.get("subject", ""))
        seen_fp.add(fp)
        m["by_kind"][f["kind"]] = m["by_kind"].get(f["kind"], 0) + 1
        verdict = classify(f)
        inc = I.raise_incident(
            f["subsystem"], f["kind"], f["title"],
            severity=f["severity"], subject=f.get("subject", ""),
            detail={**(f.get("detail") or {}), "classified": verdict},
            packet=(_packet_for(f) if verdict["action"] == "ESCALATE"
                    else None),
            needs_human=(verdict["action"] == "ESCALATE"), now=now)
        if not inc:
            continue
        m["incidents"] += 1

        if verdict["action"] == "ESCALATE":
            m["escalated"] += 1
            if inc.get("should_notify") and notify is not None:
                from . import cards
                await _tell(notify, category_of(f["kind"]),
                            cards.incident_card(inc),
                            {"incident_id": inc.get("id"),
                             "subsystem": f["subsystem"]}, m)
                I.mark_reported(int(inc["id"]), now)
            continue

        got = await PB.run(verdict["playbook"], subsystem=f["subsystem"],
                           incident=inc, ctx=CTX, now=now)
        if got.get("observed"):
            m["observed"] += 1
            continue
        if got.get("repair"):
            m["repaired"] += 1
        if got.get("verified"):
            m["verified"] += 1
        # §18: report a repair, do not report every retry. A verified
        # repair is material; a refused attempt inside the cooldown is
        # not, and a failure is reported once per incident cooldown like
        # any other incident.
        if notify is not None and got.get("repair"):
            from . import cards
            meta = {"repair_id": got["repair"].get("id"),
                    "subsystem": f["subsystem"]}
            if got.get("verified"):
                await _tell(notify, c.REPAIRED,
                            cards.repaired(got["repair"]), meta, m)
            elif got.get("status") == c.DEGRADED:
                # The action ran and the check did not confirm it. Its own
                # category, not REPAIRED: a room told "self-healed" about
                # something that was not proved healed is the exact claim
                # this ledger exists to prevent.
                await _tell(notify, c.REPAIR_DEGRADED,
                            cards.repaired(got["repair"]), meta, m)
            elif got.get("status") == c.FAILED and inc.get("should_notify"):
                await _tell(notify, c.REPAIR_FAILED,
                            cards.repair_failed(got["repair"], inc), meta, m)
                I.mark_reported(int(inc["id"]), now)

    # Anything open that was NOT observed this pass is no longer
    # happening. Resolved here and nowhere else: a repair closing its own
    # incident would make "it was fixed" and "it stopped being observed"
    # the same claim.
    for inc in I.open_incidents(limit=100):
        if inc.get("fingerprint") not in seen_fp:
            if I.resolve(int(inc["id"]),
                         "no longer observed by the supervisor", now=now):
                m["resolved"] += 1

    _STATE["passes"] += 1
    _STATE["last_pass"] = m
    _STATE["last_pass_ts"] = now
    _STATE["last_pass_ms"] = round((time.monotonic() - started) * 1000, 1)
    m["ms"] = _STATE["last_pass_ms"]
    return m


async def _tell(notify, category: str, text: str, meta: dict,
                m: dict) -> None:
    try:
        got = notify(category, text, meta)
        if hasattr(got, "__await__"):
            got = await got
        m["notified"] += 1
    except Exception as e:                                   # noqa: BLE001
        _STATE["errors"] += 1
        _STATE["last_error"] = f"notify: {type(e).__name__}"


# ---------------------------------------------------------------- health --

@safe({})
def health() -> dict:
    """§40. Reads the ledger's grouped counts, never a per-row scan."""
    last = _STATE["last_pass"] or {}
    inc = I.health()
    return {
        "enabled": c.supervisor_enabled(),
        "repairing": c.repair_enabled(),
        "passes": _STATE["passes"],
        "last_pass_ts": _STATE["last_pass_ts"],
        "last_pass_ms": _STATE["last_pass_ms"],
        "last_pass": last,
        "errors": _STATE["errors"],
        "last_error": _STATE["last_error"],
        "playbooks": len(PB.PLAYBOOKS),
        "repairable": sum(1 for v in PB.PLAYBOOKS.values()
                          if v["kind"] == c.REPAIR),
        "observe_only": sum(1 for v in PB.PLAYBOOKS.values()
                            if v["kind"] == c.OBSERVE_ONLY),
        "workers": REG.snapshot(),
        "incidents": inc,
        "delivery": DEL.health(),
        "destinations": D.health(),
        "state": (c.OFF if not c.supervisor_enabled() else
                  inc.get("state") or c.UNKNOWN),
        "note": c.NOTE,
    }


def reset_for_tests() -> None:
    _STATE.update({"passes": 0, "started_at": 0, "errors": 0,
                   "last_error": None, "last_pass": {}, "last_pass_ts": None,
                   "last_pass_ms": None})
    CTX.clear()
