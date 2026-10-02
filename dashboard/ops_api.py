"""Admin routes for operations: notifications, supervision, repairs and QA.

§41. Reads, a small number of configuration writes, and three actions --
run a QA pass, retry a repair, acknowledge an incident. That is the whole
surface, and the things deliberately absent from it are the point:

  * no shell endpoint
  * no code-execution endpoint
  * no route that writes a file
  * no route that sets an environment variable
  * no route that promotes a model or places a trade

§41 and §42 both say so, and `tests.py` greps this module for each. An
operations API is exactly the surface where "just let it run one command"
looks reasonable and is not: the admin token is a single bearer string,
and the blast radius of a shell behind it is the whole machine.

The local QA runner talks to two of these routes (`/qa/jobs` to claim,
`/qa/jobs/{id}/result` to report). It needs no inbound port on the
operator's PC, which is §24's requirement, and it cannot make the server
do anything a browser could not: a result is a list of findings, and a
finding is text.
"""
from __future__ import annotations

import os

from fastapi import APIRouter, Body, Header, HTTPException, Query

from ops import contract as c
from ops import coverage as COV
from ops import delivery as DEL
from ops import destinations as D
from ops import incidents as I
from ops import playbooks as PB
from ops import producers as PROD
from ops import qa as QA
from ops import registry as REG
from ops import routing as R
from ops import supervisor as SUP

router = APIRouter(prefix="/admin/api/ops", tags=["ops"])


def _auth(authorization: str | None) -> None:
    token = (os.getenv("ADMIN_API_TOKEN") or "").strip()
    if not token:
        raise HTTPException(status_code=503,
                            detail="admin API is not configured")
    got = (authorization or "").strip()
    if got.lower().startswith("bearer "):
        got = got[7:].strip()
    if got != token:
        raise HTTPException(status_code=401, detail="unauthorised")


def _operator(header: str | None) -> str:
    """Who is doing this. A name, never the token.

    Every mutating route here records an operator, like
    `learning/promotion.py` does -- an action nobody can be named for is
    an action nobody can undo with confidence. The dashboard sends
    `X-Operator`; absent, it is "dashboard", which is honest rather than
    anonymous.
    """
    name = (header or "").strip()[:64]
    return name or "dashboard"


def _doc(note: str, /, **fields) -> dict:
    """`note` is POSITIONAL-ONLY: several health blocks carry one of
    their own, and binding theirs here 500s the route during argument
    binding -- the failure the Nansen router hit."""
    layer_note = fields.pop("note", None)
    out = {"ok": True, "enabled": c.enabled(),
           "why_off": None if c.enabled() else (
               "OPS_ENABLED is not 1. Nothing is supervised, repaired or "
               "delivered; what follows is whatever was recorded before "
               "it was switched off"),
           "switches": c.switches(), "note": note}
    out.update(fields)
    if layer_note:
        out["layer_note"] = layer_note
    return out


# ------------------------------------------------------------- overview ---

@router.get("/overview")
def overview(authorization: str | None = Header(default=None)):
    """Everything the Command Centre needs, on one clock.

    ONE request rather than six. The Command Centre used to be the page
    that made ten, and a home screen whose own load is the slowest thing
    in the product is a home screen people stop opening.
    """
    _auth(authorization)
    sup = SUP.health()
    needs = I.open_incidents(limit=20, needs_human=True)
    # SIX BLOCKS WERE BUILT HERE THAT NO PAGE READS, every 180 seconds.
    # This document was written for a consolidated home screen that was
    # then removed on request (`ops.md`: "/admin/ops owns all of it"), and
    # the keys outlived the panels. Each one still has a route and a page
    # that renders it properly, so this is not a capability removed -- it
    # is a second computation of one:
    #
    #   coverage      -> /ops/coverage
    #   producers     -> /ops/notifications (producer_health)
    #   routing       -> /ops/notifications (configured)
    #   delivery      -> /ops/notifications (health)
    #   destinations  -> /ops/notifications (destinations)
    #   qa            -> /ops/qa, which the Dashboard QA page reads
    #
    # `needs_you` stays. It is §27's own list, it is one indexed read with
    # a LIMIT, and the Ops page renders it -- which is what the others
    # were not doing.
    return _doc(
        "the operator's one-screen answer: healthy, where alpha stops, "
        "repaired, and whether anything needs a person",
        supervisor=sup,
        # WHERE ALPHA STOPS, on the screen the operator actually opens.
        # `pipeline_health` has answered this for releases and was served
        # by nothing: reachable only through `ops.worker.health()`, which
        # has no route. So the one question the operator kept asking --
        # why has nothing arrived -- had a computed answer nobody could
        # see, which is the same as not having one.
        alpha=PROD.pipeline_health(),
        needs_you=needs,
        # §27's rule, applied here rather than in the page: the list is
        # what cannot be resolved automatically, not every informational
        # health line.
        needs_you_note=("only what the system cannot safely resolve "
                        "itself. An empty list is the desired state"),
        repairs=I.recent_repairs(limit=10),
        playbooks=PB.catalogue(),
        human_boundary={"automatic": list(c.AUTOMATIC),
                        "needs_human": list(c.NEEDS_HUMAN),
                        "never": c.FORBIDDEN},
    )


@router.get("/workers")
def workers(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return _doc("every registered worker: running, enabled, last pass. "
                "Running and enabled are separate columns on purpose",
                **REG.snapshot(), stale_after=REG.STALE_AFTER)


@router.get("/coverage")
def coverage(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return _doc("is the bot watching what it is supposed to watch. "
                "ACTIVE means recent activity, never that a table has rows",
                **COV.report())


# ------------------------------------------------------------ incidents ---

@router.get("/incidents")
def incidents(authorization: str | None = Header(default=None),
              state: str | None = Query(default=None),
              scope: str | None = Query(default=None),
              limit: int = Query(default=100, ge=1, le=500)):
    """`scope=all` is every state, which is what "include acknowledged"
    means.

    The page's toggle sent `?state=DETECTED` for that, which NARROWS to
    detected -- the exact opposite of its own label, and it hid the
    acknowledged rows it offered to show. There was no way to ask for
    everything: no `state` means `open_incidents`, which excludes RESOLVED
    and ACKNOWLEDGED on purpose, and any `state` is one state.
    """
    _auth(authorization)
    if (scope or "").lower() == "all":
        rows = I.recent_incidents(limit)
    elif state:
        rows = I.recent_incidents(limit, state)
    else:
        rows = I.open_incidents(limit)
    return _doc("what is wrong, deduplicated on a fingerprint so one "
                "broken thing is one row",
                incidents=rows,
                scope=(scope or "open"),
                all_states=list(c.INCIDENT_STATES),
                health=I.health())


@router.post("/incidents/ack")
def ack(authorization: str | None = Header(default=None),
        x_operator: str | None = Header(default=None),
        body: dict = Body(default={})):
    _auth(authorization)
    iid = body.get("id")
    if not iid:
        raise HTTPException(400, "which incident?")
    who = _operator(x_operator)
    if not I.acknowledge(int(iid), who):
        raise HTTPException(404, "no such incident, or it is already "
                                 "acknowledged")
    return _doc("acknowledged", id=int(iid), by=who)


@router.get("/repairs")
def repairs(authorization: str | None = Header(default=None),
            subsystem: str | None = Query(default=None),
            limit: int = Query(default=50, ge=1, le=500)):
    _auth(authorization)
    return _doc("what was attempted and whether a separate check proved "
                "it. REPAIRED and VERIFIED are different words here",
                repairs=I.recent_repairs(limit, subsystem),
                playbooks=PB.catalogue(),
                statuses=list(c.REPAIR_STATUSES))


@router.post("/repairs/retry")
async def retry(authorization: str | None = Header(default=None),
                x_operator: str | None = Header(default=None),
                body: dict = Body(default={})):
    """Run one playbook against one incident, by hand.

    The same bounds as the automatic path: the ceiling, the cooldown and
    the verification all still apply. An operator pressing Retry is
    asking for the attempt to happen now, not for the safety rails to be
    lifted -- and a route that lifted them would be the way round them.
    """
    _auth(authorization)
    key = (body.get("playbook") or "").strip()
    if key not in PB.PLAYBOOKS:
        raise HTTPException(400, f"no playbook named {key!r}")
    inc = I.by_id(int(body["id"])) if body.get("id") else None
    got = await PB.run(key, subsystem=body.get("subsystem"), incident=inc,
                       ctx=SUP.CTX)
    return _doc("one repair attempt, under the same ceiling and cooldown "
                "as the automatic path", by=_operator(x_operator), **got)


# -------------------------------------------------------- notifications ---

@router.get("/notifications")
def notifications(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return _doc("where each family of signal is delivered, and the state "
                "of every destination",
                configured=R.configured(),
                destinations=[{**row, "state": D.state_of(row),
                               "routes": R.routes_for(int(row["id"]))}
                              for row in D.all_rows()],
                discovered=D.discovered(),
                health=DEL.health(),
                vocabulary=R.vocabulary(),
                # LIVE means a function in ops/producers.py can emit it
                # and something calls that function. The page shows "no
                # producer yet" for the rest rather than a dead switch.
                producers=PROD.registry(),
                producer_health=PROD.health())


@router.get("/notifications/deliveries")
def deliveries(authorization: str | None = Header(default=None),
               state: str | None = Query(default=None),
               category: str | None = Query(default=None),
               limit: int = Query(default=100, ge=1, le=500)):
    _auth(authorization)
    return _doc("the ledger: what was routed, where it went, and why it "
                "did or did not",
                deliveries=DEL.recent(limit, state, category),
                states=list(DEL.STATES), health=DEL.health())


@router.post("/notifications/sync")
def sync(authorization: str | None = Header(default=None)):
    """Re-read the rooms the bot is in. Discovers, never invents."""
    _auth(authorization)
    n = D.sync()
    return _doc("destinations re-read from the rooms the bot is "
                "authorised for. Nothing here accepts a chat id",
                found=n, destinations=D.all_rows())


@router.post("/notifications/routes")
def set_route(authorization: str | None = Header(default=None),
              x_operator: str | None = Header(default=None),
              body: dict = Body(default={})):
    _auth(authorization)
    who = _operator(x_operator)
    dest = body.get("destination_id")
    family = (body.get("family") or "").strip().upper()
    mode = (body.get("mode") or "").strip().upper()
    if dest is None:
        raise HTTPException(400, "which destination?")
    # "NOT CONFIGURED" IS A CHOICE THE PAGE OFFERS AND NOTHING SERVED.
    # The select's first option posts an empty mode, `set_route` refuses
    # anything outside `c.MODES`, and so picking it always came back 400
    # -- a control that could only ever fail. It is not a mode: it is the
    # ABSENCE of a rule, which `ops.md` describes as "neither on nor off,
    # the family rule applies instead". `routing.clear_route` was written
    # for exactly this and had no caller at all.
    if not mode:
        if not R.clear_route(int(dest), family, who,
                             category=(body.get("category") or None)):
            # Already absent is the state being asked for, not an error.
            # Only a refusal to even try -- no operator -- is.
            if not who:
                raise HTTPException(400, "refused: no operator named")
        return _doc("route cleared — this family falls back to the rule "
                    "above it, or to nothing",
                    by=who, routes=R.routes_for(int(dest)))
    ok = R.set_route(int(dest), family, mode, who,
                     category=(body.get("category") or None),
                     min_priority=(body.get("min_priority") or None),
                     cooldown_s=body.get("cooldown_s"))
    if not ok:
        # The refusal carries its reason. A 400 saying "bad request"
        # against a screen with four dropdowns tells nobody which one.
        raise HTTPException(
            400, f"refused: family must be one of {list(c.FAMILIES)}, mode "
                 f"one of {list(c.MODES)}, the category must belong to the "
                 f"family, and the destination must be one the bot is "
                 f"currently authorised for")
    return _doc("route set", by=who,
                routes=R.routes_for(int(dest)))


@router.post("/notifications/preset")
def preset(authorization: str | None = Header(default=None),
           x_operator: str | None = Header(default=None),
           body: dict = Body(default={})):
    _auth(authorization)
    dest = body.get("destination_id")
    if dest is None:
        raise HTTPException(400, "which destination?")
    got = R.apply_preset(int(dest), body.get("preset") or "",
                         _operator(x_operator))
    if not got.get("ok"):
        raise HTTPException(400, got.get("why") or "refused")
    return _doc("preset applied. Learning is never switched on by one",
                **got, routes=R.routes_for(int(dest)))


@router.post("/notifications/destinations/pause")
def pause(authorization: str | None = Header(default=None),
          x_operator: str | None = Header(default=None),
          body: dict = Body(default={})):
    _auth(authorization)
    dest = body.get("destination_id")
    if dest is None:
        raise HTTPException(400, "which destination?")
    on = bool(body.get("paused"))
    if not D.pause(int(dest), on, _operator(x_operator)):
        raise HTTPException(404, "no such destination")
    return _doc("paused" if on else "resumed", id=int(dest))


@router.get("/notifications/preview")
def preview(authorization: str | None = Header(default=None),
            category: str | None = Query(default=None),
            priority: str | None = Query(default=None)):
    """Where would this category go right now, and why not where it would not.

    The point of the screen. "Why did the trading group not get that
    whale buy" used to be answerable only by reading the code; it is now
    a question with an answer that names the rule.
    """
    # `category` is optional in the SIGNATURE and required in the BODY.
    # FastAPI validates query parameters before the handler runs, so a
    # `Query(...)` here answered an unauthenticated caller with a 422
    # describing the API's own shape -- a small leak, and a route that
    # behaves differently from every other one on the surface.
    _auth(authorization)
    if category not in c.CATEGORIES:
        raise HTTPException(400, f"no category named {category!r}")
    return _doc("what would happen to this category right now. Nothing "
                "is sent by asking",
                category=category, targets=R.targets(category, priority))


# ------------------------------------------------------------------- QA ---

@router.get("/qa")
def qa_state(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return _doc("the dashboard's audit of itself. Semantic and browser "
                "are reported separately, and unavailable is never PASS",
                **QA.health(),
                runs=QA.recent_runs(20),
                findings=QA.open_findings(100),
                consistency=QA.RT.consistency(),
                classes=list(c.QA_CLASSES))


@router.post("/qa/run")
async def qa_run(authorization: str | None = Header(default=None),
                 x_operator: str | None = Header(default=None),
                 body: dict = Body(default={})):
    """Run the semantic pass now, and queue a browser pass if asked.

    The browser half is QUEUED, not run: this is a web request, and a
    Playwright pass over fifty routes at three widths is minutes of work
    that would hold the connection open and time out the page.
    """
    _auth(authorization)
    if not c.qa_enabled():
        raise HTTPException(409, "OPS_QA_ENABLED is not 1")
    who = _operator(x_operator)
    got = await QA.run_semantic(trigger=f"MANUAL:{who}")
    queued = None
    if body.get("browser"):
        queued = QA.start_run(c.BROWSER, f"MANUAL:{who}",
                              state=c.QA_PENDING)
    return _doc("semantic audit run; a browser audit is queued for "
                "whichever runner claims it",
                semantic=got, browser_job=queued,
                browser=QA.browser_state(), by=who)


@router.get("/qa/jobs")
def qa_jobs(authorization: str | None = Header(default=None),
            runner: str = Query(default="local"),
            claim: bool = Query(default=False)):
    """What a browser runner should do. §24's outbound-only companion."""
    _auth(authorization)
    from ops import browserqa as BQ
    if claim:
        job = BQ.claim(runner)
        if not job:
            return _doc("nothing queued", job=None)
        return _doc("claimed. The lease expires, so a runner that dies "
                    "returns the job to the queue rather than holding it",
                    job=job, targets=QA.browser_targets(),
                    viewports=list(c.VIEWPORTS))
    return _doc("pending browser jobs", jobs=BQ.pending(),
                targets=QA.browser_targets(), viewports=list(c.VIEWPORTS))


@router.post("/qa/jobs/result")
def qa_result(authorization: str | None = Header(default=None),
              body: dict = Body(default={})):
    """A runner reporting back. Findings are text; nothing is executed."""
    _auth(authorization)
    from ops import browserqa as BQ
    rid = body.get("run_id")
    if not rid:
        raise HTTPException(400, "which run?")
    got = BQ.accept(int(rid), body)
    if not got.get("ok"):
        raise HTTPException(409, got.get("why") or "refused")
    return _doc("recorded", **got)
