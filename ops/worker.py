"""The operations loop: supervise, audit, digest. Bounded and restart-safe.

One worker rather than three. The supervisor pass is two seconds of
indexed reads, the QA pass runs every six hours, and the digest once a
day -- three tasks with those shapes would be two mostly-sleeping tasks
and a third that is the only one doing anything.

Each has its own clock, kept in this process. A restart therefore runs
each one once at boot, which is deliberate: after a deploy is exactly
when an operator wants to know whether the workers came up, whether the
dashboard still renders, and whether the release is what they think it is
(§46). A schedule persisted across restarts would skip the check the
restart is the reason for.

OFF is the default and the deploy state. With `OPS_ENABLED` unset the
pass returns immediately, reads nothing and writes nothing -- so "is it
running" and "is it switched on" stay two separate questions, the same
way they do for Nansen.
"""
from __future__ import annotations

import asyncio
import time

from data.repo import safe

from . import browserqa as BQ
from . import contract as c
from . import destinations as D
from . import qa as QA
from . import supervisor as SUP

POLL_S = float(c.supervisor_poll_s())
OFF_POLL_S = 300.0

_STATE = {"passes": 0, "started_at": 0, "errors": 0, "last_error": None,
          "last_pass": {}, "last_pass_ts": None, "last_pass_ms": None,
          "last_qa_ts": 0, "last_digest_ts": 0, "last_sync_ts": 0,
          "release_seen": None}

# How often the destination list is re-read from the rooms the bot is in.
# Cheap (a JSON file and a config list) but not free, and a room joining
# is not a per-minute event.
SYNC_EVERY_S = 900


def _now() -> int:
    return int(time.time())


def _release() -> str | None:
    try:
        import changelog
        return (changelog.RELEASES[0]["version"]
                if changelog.RELEASES else None)
    except Exception:                                        # noqa: BLE001
        return None


async def pass_once(now: int | None = None, *, notify=None) -> dict:
    """One operations pass. Never raises."""
    now = int(now or _now())
    if not c.enabled():
        return {"state": c.OFF, "why": "OPS_ENABLED is not 1"}
    started = time.monotonic()
    if not _STATE["started_at"]:
        _STATE["started_at"] = now

    m: dict = {"state": "RAN"}

    # Destinations first: the supervisor's routing check and every
    # delivery below read this table, and a room that joined an hour ago
    # should not have to wait for the next boot to be routable.
    if now - int(_STATE["last_sync_ts"] or 0) >= SYNC_EVERY_S:
        m["destinations"] = D.sync(now)
        _STATE["last_sync_ts"] = now
        # AND THE HOME ROOM GETS A ROUTING TABLE, once. Until this ran,
        # every producer fired into `decide()` and every one came back
        # NOT_CONFIGURED -- 33 live producers, nothing ever delivered,
        # and nothing anywhere saying why. It is guarded by its own
        # marker so an operator who switches a family off does not get
        # it switched back on by the next deploy.
        from . import routing as _R
        m["home_routes"] = _R.ensure_home_defaults()

    m["supervisor"] = await SUP.pass_once(now, notify=notify)

    # §46: a new release gets its own audit, immediately, rather than
    # waiting up to six hours for the schedule. The release string is the
    # trigger because it is the only thing that changes on a deploy and
    # is visible from inside the process.
    rel = _release()
    new_release = bool(rel and _STATE["release_seen"] and
                       rel != _STATE["release_seen"])
    first = _STATE["release_seen"] is None
    _STATE["release_seen"] = rel

    due = (now - int(_STATE["last_qa_ts"] or 0)) >= c.qa_interval_s()
    if c.qa_enabled() and (due or new_release or first):
        trigger = ("RELEASE" if new_release else
                   "BOOT" if first else "SCHEDULE")
        m["qa"] = await QA.run_semantic(trigger=trigger, now=now)
        _STATE["last_qa_ts"] = now
        # The browser half is QUEUED whatever is available here. A job
        # nobody claims sits PENDING and reads as PENDING; §54 forbids
        # turning "nobody looked" into a pass, and queueing regardless is
        # what makes the distinction visible instead of silent.
        if c.qa_browser_enabled():
            m["browser_job"] = BQ.queue(trigger, now=now)
        if notify is not None and (m["qa"] or {}).get("failed"):
            from . import cards
            # THIS run and ITS findings, by the run's own id. It read
            # `recent_runs(1)` -- the browser run queued just above, when
            # browser QA is on, so the card said "QA PASSED · Browser
            # audit" -- and `open_findings(5)`, the top five open findings
            # of any run, under a head counting only this run's failures.
            # The whole list goes in so "and N more" counts all of it.
            await SUP._tell(notify, c.QA_FAILED,
                            cards.qa_card(QA.run_of(m["qa"], trigger),
                                          QA.findings_of(m["qa"])),
                            {"qa": True}, m.setdefault("notify", {"notified": 0}))

    if (now - int(_STATE["last_digest_ts"] or 0)) >= c.digest_interval_s():
        from . import digest
        m["digest"] = await digest.send(now=now, notify=notify)
        _STATE["last_digest_ts"] = now

    _STATE["passes"] += 1
    _STATE["last_pass"] = m
    _STATE["last_pass_ts"] = now
    _STATE["last_pass_ms"] = round((time.monotonic() - started) * 1000, 1)
    m["ms"] = _STATE["last_pass_ms"]
    return m


async def worker(stop: asyncio.Event | None = None,
                 poll: float = POLL_S, *, notify=None) -> None:
    """The loop. Cancelled on shutdown like every other worker here."""
    while True:
        if stop is not None and stop.is_set():
            return
        try:
            got = await pass_once(notify=notify)
            wait = OFF_POLL_S if got.get("state") == c.OFF else poll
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
def own_health() -> dict:
    """THIS worker's counters, and nothing about any other worker.

    Separate from `health()` below, and the separation is load-bearing.
    `health()` includes the worker registry, the registry asks each
    worker for its health, and registering the deep one made
    `registry.snapshot()` call `supervisor.health()` call
    `registry.snapshot()` -- a RecursionError that `@safe` swallowed, so
    every health block on the dashboard came back empty while the process
    kept running. The registry gets this one.
    """
    return {
        "enabled": c.enabled(),
        "passes": _STATE["passes"],
        "last_pass_ts": _STATE["last_pass_ts"],
        "last_pass_ms": _STATE["last_pass_ms"],
        "errors": _STATE["errors"],
        "last_error": _STATE["last_error"],
        "last_qa_ts": _STATE["last_qa_ts"] or None,
        "last_digest_ts": _STATE["last_digest_ts"] or None,
        "release_seen": _STATE["release_seen"],
    }


@safe({})
def health() -> dict:
    """The block /health carries. Reads counters, calls nothing.

    ...which was true when it was written and was 3,235ms on production,
    measured once /health began timing its own blocks -- the whole of
    the gap between a 0.44s baseline and a 4.1s status check. So it
    times its own parts too, by the same argument: twenty counters, any
    of which can turn into a scan as a table grows, is a thing to
    measure rather than reason about.
    """
    _t: dict = {}

    def timed(name, fn):
        t0 = time.perf_counter()
        try:
            return fn()
        finally:
            ms = (time.perf_counter() - t0) * 1000
            if ms >= 25:
                _t[name] = round(ms, 1)

    # ONCE. `SUP.health()` was called here AND again for `state` below,
    # so whatever it costs was being paid twice on every status check.
    sup = timed("supervisor", SUP.health)
    out = {
        "enabled": c.enabled(),
        "passes": _STATE["passes"],
        "last_pass_ts": _STATE["last_pass_ts"],
        "last_pass_ms": _STATE["last_pass_ms"],
        "errors": _STATE["errors"],
        "last_error": _STATE["last_error"],
        "last_qa_ts": _STATE["last_qa_ts"] or None,
        "last_digest_ts": _STATE["last_digest_ts"] or None,
        "release_seen": _STATE["release_seen"],
        "supervisor": sup,
        # WHETHER ANYTHING CAN ARRIVE AT ALL, which is a different
        # question from whether the layer is enabled and was the one
        # nobody could answer. `decide()` refuses a destination with no
        # rule -- NOT_CONFIGURED is neither on nor off -- so an empty
        # routing table silently holds the whole pipeline shut, and that
        # is exactly the state production was in while every other
        # number here looked healthy.
        "routing": timed("routing", _routing_state),
        "qa": timed("qa", QA.health),
        # §20. Counts, from a table that is built by walking 40 constants
        # -- never a scan, and never a provider call.
        "notification_producers": timed("producers", _producers),
        # WHERE ALPHA STOPS. `notification_producers` says how many
        # categories COULD fire; this says whether anything did, and
        # at which of the four stages it stopped if not. The two read
        # as a contradiction without each other: 33 live, 0 emitted.
        "alpha": timed("alpha", lambda: _alpha_with_reason(sup)),
        "switches": timed("switches", c.switches),
        "state": (c.OFF if not c.enabled() else
                  c.UNKNOWN if not _STATE["last_pass_ts"] else
                  (sup or {}).get("state") or c.UNKNOWN),
    }
    if _t:
        out["timings_ms"] = dict(sorted(_t.items(), key=lambda kv: -kv[1]))
    return out


@safe({})
def _alpha_with_reason(_sup) -> dict:
    """The alpha block, with the shut gate NAMED rather than guessed.

    `producers` states the fact -- so many routed, none sent -- and may
    not look at a destination or a route to explain it; that boundary is
    enforced by a test and this overreached past it once already. Here
    the routing state is in hand, so the sentence can say WHICH gate is
    shut, and say when none of them is.

    Both gates were shut in turn: observe mode, then an empty routing
    table. While the message listed both as possibilities it was
    impossible to tell which -- or, once the first was fixed, that the
    second was still holding everything.
    """
    out = dict(_alpha() or {})
    if not (out.get("dispatched_24h") and not out.get("delivered_24h")):
        return out
    from . import destinations as D
    from . import routing as R
    home = [d for d in D.all_rows(include_unauthorized=False)
            if d.get("provenance") in (c.FROM_ENV, c.FROM_ADMIN_DM)]
    routed = [d for d in home if R.routes_for(int(d["id"]))]
    n = out.get("dispatched_24h")
    if not home:
        out["why"] = (f"{n} routed, none sent: no home room has been "
                      f"discovered, so there is nowhere to send to")
    elif not routed:
        out["why"] = (f"{n} routed, none sent: the home room has no routing "
                      f"rule, so every one is refused as NOT_CONFIGURED")
    elif not c.routing_enabled() and not c.home_delivery_enabled():
        out["why"] = (f"{n} routed, none sent: observe mode "
                      f"(OPS_ROUTING_ENABLED=0) is holding them")
    else:
        # THE GATES BEING OPEN IS NOT THE SEND WORKING. This branch said
        # "the path is open ... the next one goes out" on .392 while every
        # one of 110 home-room sends in the same day had FAILED in the
        # sender itself. A failure newer than the last delivery is the
        # answer, and it is named in its own words.
        from . import delivery as DEL
        last_fail = (DEL.recent(limit=1, state=DEL.FAILED) or [{}])[0]
        if last_fail and int(last_fail.get("created_at") or 0) > int(
                out.get("delivered_at") or 0):
            out["state"] = "BLOCKED"
            out["why"] = (f"{n} routed, none sent: the routes are open but "
                          f"the send itself is failing -- "
                          f"{last_fail.get('why') or 'no reason recorded'}")
            return out
        # NOT a failure any more. Those dispatches are from before the
        # path opened, and saying "degraded" about them for another
        # twenty-four hours is how a fixed thing keeps reading as broken.
        out["state"] = "READY"
        out["why"] = (f"the path is open ({len(routed)} home room(s) "
                      f"routed, delivery on). The {n} counted here were "
                      f"dispatched before it opened; the next one goes out")
    return out


@safe({})
def _routing_state() -> dict:
    """Is there a route at all, and for the home room specifically."""
    from . import destinations as D
    from . import routing as R
    got = dict(R.configured() or {})
    home = [d for d in D.all_rows(include_unauthorized=False)
            if d.get("provenance") in (c.FROM_ENV, c.FROM_ADMIN_DM)]
    got["home_rooms"] = len(home)
    got["home_rooms_routed"] = sum(
        1 for d in home if R.routes_for(int(d["id"])))
    # The sentence a reader needs when nothing is arriving.
    if not home:
        got["why"] = "no home room discovered yet"
    elif not got.get("home_rooms_routed"):
        got["why"] = ("the home room has no routing rule, so every signal "
                      "is refused as NOT_CONFIGURED")
    ha = home_alerts() or {}
    got["home_alerts"] = ha.get("sentence")
    got["home_source"] = ha.get("home_source")
    got["config_errors"] = ha.get("config_errors")
    return got


@safe({})
def home_alerts() -> dict:
    """Owner section 46 in one sentence: do qualifying wallet signals reach
    the home group right now, and if not, WHY. /health prints it top-level
    as `alerts_home`. Counts only -- never a chat id.

    The blocking reasons in the order they would stop a card -- the master
    switch, the home-room exception, no room, no route -- then the two that
    do not block but are wrong: the fallback group standing in for
    TELEGRAM_CHAT_IDS, and ids the configuration refused. Before this,
    `ops.enabled=false` was the only trace of "nothing reaches home", and a
    typo in TELEGRAM_CHAT_IDS left no trace at all.
    """
    import config
    from . import routing as R
    errors = 0
    try:
        errors = int(config.config_errors())
    except Exception:                                        # noqa: BLE001
        errors = 0
    found = [d for d in D.discovered() if d.get("provenance") == c.FROM_ENV]
    fallback = any(d.get("fallback") for d in found)
    source = "fallback" if fallback else ("env" if found else "none")
    warn = []
    if fallback:
        warn.append("fallback group in use (TELEGRAM_CHAT_IDS is empty or "
                    "invalid)")
    if errors:
        warn.append(f"{errors} malformed chat/admin id(s) ignored")
    rooms = 0
    if not c.enabled():
        state, why = c.OFF, "OPS_ENABLED is not 1"
    elif not c.home_delivery_enabled():
        state, why = c.OFF, "OPS_HOME_DELIVERY is 0"
    else:
        homes = [d for d in D.all_rows(include_unauthorized=False)
                 if d.get("provenance") == c.FROM_ENV]
        rooms = sum(1 for d in homes if R.routes_for(int(d["id"])))
        if not homes:
            state, why = c.NOT_CONFIGURED, "no home room discovered yet"
        elif not rooms:
            state, why = (c.NOT_CONFIGURED,
                          "the home room has no routing rule yet (the next "
                          "operations pass seeds one)")
        else:
            state, why = "ON", f"to {rooms} room(s)"
    sentence = f"ON {why}" if state == "ON" else f"{state}: {why}"
    if warn:
        sentence += " — " + "; ".join(warn)
    return {"state": state, "sentence": sentence, "home_source": source,
            "config_errors": errors, "rooms": rooms}


@safe({})
def _alpha() -> dict:
    """§9. Four stages, separately, so a gap names its own cause."""
    try:
        from . import producers as _P
        return _P.pipeline_health()
    except Exception as e:                               # noqa: BLE001
        return {"state": "UNKNOWN", "why": type(e).__name__}


def _producers() -> dict:
    from . import producers
    return producers.health()


def reset_for_tests() -> None:
    _STATE.update({"passes": 0, "started_at": 0, "errors": 0,
                   "last_error": None, "last_pass": {}, "last_pass_ts": None,
                   "last_pass_ms": None, "last_qa_ts": 0,
                   "last_digest_ts": 0, "last_sync_ts": 0,
                   "release_seen": None})
    SUP.reset_for_tests()
