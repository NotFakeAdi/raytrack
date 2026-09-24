"""Admin routes for the investigation agent. Reads, plus one enqueue.

Every GET is free and reads stored rows. The one POST queues an
investigation -- it does not run one inline, because a dashboard request
that ran a full investigation would put the tool budget on the web thread
and a slow store would time out the page rather than the pass.

`POST /investigate` is idempotent: the same subject at the same reference
time returns the investigation that already exists. Pressing the button
twice is one reading, not two rival ones.
"""
from __future__ import annotations

import os
from fastapi import APIRouter, Header, HTTPException, Query

from agent import contract as c
from agent import memory, outcomes, reason, tools as T, worker

router = APIRouter(prefix="/admin/api/agent", tags=["agent"])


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


def _doc(note: str, /, **fields) -> dict:
    """`note` is POSITIONAL-ONLY, the same fix the Nansen router needed.

    `worker.health()` carries a `note` of its own. Without the marker
    Python binds it here as well and the route 500s during argument
    binding, before any body could pop it -- a failure neither the
    typecheck nor the build can see.
    """
    layer_note = fields.pop("note", None)
    out = {
        "ok": True,
        "enabled": c.enabled(),
        "mode": c.mode(),
        "why_off": None if c.enabled() else (
            "AGENT_ENABLED is not 1. Nothing is investigated, and what "
            "follows is whatever was recorded before it was switched off"),
        "note": note,
        # On every document. These are the four claims this layer must
        # never be read as making.
        "disclaimers": list(c.DISCLAIMERS),
    }
    out.update(fields)
    if layer_note:
        out["layer_note"] = layer_note
    return out


@router.get("/health")
def health(authorization: str | None = Header(default=None)):
    """Is it on, in what mode, what is queued, and what did it cost."""
    _auth(authorization)
    return _doc(
        "the agent's own state. No key, and no investigation is run here",
        **worker.health(),
        modes=c.MODE_MEANING,
        decisions=c.DECISION_MEANING,
        checks=c.CHECKS,
    )


@router.get("/investigations")
def investigations(limit: int = Query(50, ge=1, le=200),
                   offset: int = Query(0, ge=0),
                   decision: str | None = Query(default=None),
                   chain: str | None = Query(default=None),
                   status: str | None = Query(default=None),
                   authorization: str | None = Header(default=None)):
    """The history list. One read, composed on the server."""
    _auth(authorization)
    return _doc(
        "what has been investigated, what was decided, and what it cost",
        **memory.recent(limit=limit, offset=offset, decision=decision,
                        chain=chain, status=status),
        decisions=c.DECISION_MEANING,
        statuses=list(c.STATUSES),
    )


@router.get("/investigation")
def investigation(id: int = Query(...),
                  authorization: str | None = Header(default=None)):
    """One investigation, with its evidence and every tool call it made."""
    _auth(authorization)
    got = memory.get(int(id))
    if not got:
        raise HTTPException(status_code=404, detail="no such investigation")
    ev = memory.evidence(int(id))
    return _doc(
        "one investigation: what it read, what it could not, and why",
        investigation=got,
        evidence=ev,
        # What FOLLOWED, kept separate from what was read. An outcome is
        # measured after the decision and is never evidence for it.
        outcomes=outcomes.for_investigation(int(id)),
        outcome_note=outcomes.NOT_ACCURACY,
        tool_calls=memory.tool_calls(int(id)),
        counts={k: len(v) for k, v in ev.items()},
        decisions=c.DECISION_MEANING,
        checks=c.CHECKS,
        conflict_meaning=c.CONFLICT_MEANING,
        world_meaning=c.WORLD_MEANING,
    )


@router.get("/tools")
def tools(authorization: str | None = Header(default=None)):
    """The registry. It is the authorisation boundary, so it is visible."""
    _auth(authorization)
    listed = T.describe()
    return _doc(
        "every tool the agent may call, and what each one costs",
        tools=listed,
        total=len(listed),
        provider_tools=[t["name"] for t in listed if t["provider"]],
        nansen_tools=[t["name"] for t in listed if t["nansen"]],
        current_only=[t["name"] for t in listed if not t["point_in_time"]],
        budget=c.budget(),
        budget_means=c.BUDGET_MEANING,
        reasoning=reason.mode(),
        llm_configured=reason.available(),
    )


@router.get("/outcomes")
def outcome_report(metric: str = Query("forward_return_pct"),
                   horizon: str = Query("24h"),
                   chain: str | None = Query(default=None),
                   days: int = Query(90, ge=1, le=365),
                   authorization: str | None = Header(default=None)):
    """What followed each decision. NOT an accuracy table.

    Distributions with their samples and denominators, broken by decision,
    metric and horizon. There is deliberately no single number: "INVESTIGATE
    was right 64% of the time" would be read, repeated and acted on, and it
    means nothing without a decision rule nobody has stated.
    """
    _auth(authorization)
    return _doc(
        "what followed each decision, with the denominator attached",
        **outcomes.report(metric=metric, horizon=horizon, chain=chain,
                          days=days),
        health=outcomes.health(),
    )


@router.post("/investigate")
def investigate(subject_type: str = Query(...), subject_id: str = Query(...),
                chain: str = Query(...),
                reference_ts: int | None = Query(default=None),
                authorization: str | None = Header(default=None)):
    """Queue an investigation. Idempotent; runs nothing inline.

    Returns the existing investigation when one already covers this
    subject at this reference time, with whether it is still usable.
    """
    _auth(authorization)
    # Only what the planner actually plans for. It offered `deployer` and
    # `pool`, which fall through to the token path and produce an
    # investigation of the wrong thing -- an accepted request answered
    # incorrectly is worse than a refused one.
    if subject_type not in ("token", "wallet"):
        raise HTTPException(status_code=400,
                            detail="subject_type must be token or wallet. "
                                   "The planner has no plan for anything "
                                   "else, and answering with the token "
                                   "path would investigate the wrong "
                                   "subject")
    got = worker.enqueue(subject_type, subject_id, chain,
                         reference_ts=reference_ts, trigger="OPERATOR")
    if not got:
        raise HTTPException(status_code=503,
                            detail="the queue could not be written")
    return _doc(
        "queued, or the investigation that already covers this moment",
        **got,
        queued_only=("the agent is not enabled, so this will sit in the "
                     "queue until it is" if not c.enabled() else None),
    )
