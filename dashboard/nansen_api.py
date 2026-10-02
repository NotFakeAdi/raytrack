"""Admin routes for the optional Nansen layer. Reads only, plus one plan.

Every document is composed on the server, the same rule the learning router
follows: one read per page, and no metric computed twice.

The one route that can spend is POST `/caselab/run`, and it is a POST for
exactly that reason -- every GET here is free, so opening a page can never
cost a credit. `/caselab/plan` says what a run WOULD cost before anybody
presses anything.

No route exposes a key, a key prefix, or an Authorization header. The
provider status block prints env var NAMES only, which is the rule
`providers/core.py` already enforces.
"""
from __future__ import annotations

import os
from fastapi import APIRouter, Header, HTTPException, Query

from data.repo import safe
from nansen import contract as nc
from nansen import caselab, facts, gate, reconcile, worker

router = APIRouter(prefix="/admin/api/nansen", tags=["nansen"])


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
    """The document every route returns. `note` is POSITIONAL-ONLY.

    The `/` matters. `**worker.health()` carries a `note` key of its own,
    and without the marker Python binds it to this parameter as well --
    a TypeError raised during argument binding, before any body could pop
    it, so the route 500s and the page reads "Internal Server Error".
    Neither the typecheck nor the build can see it; it was found by opening
    the page. With `/`, an incoming `note` lands in `fields` and is kept
    under its own name instead.
    """
    layer_note = fields.pop("note", None)
    out = {
        "ok": True,
        "enabled": gate.enabled(),
        "configured": gate.configured(),
        "why_off": None if gate.enabled() else (
            "NANSEN_ENABLED is not 1. Nothing is being requested, and what "
            "follows is whatever was stored before it was switched off"),
        "note": note,
        # On every document, because these are the two things most likely
        # to be misread about this layer.
        "evidence_note": nc.LABEL_IS_NOT_A_VERDICT,
        "never_blended": nc.NEVER_BLENDED,
    }
    out.update(fields)
    if layer_note:
        out["layer_note"] = layer_note
    return out


@router.get("/health")
def health(authorization: str | None = Header(default=None)):
    """Is it on, is it configured, what has it done, what did it cost."""
    _auth(authorization)
    return _doc(
        "the enrichment layer's own state, with no key and no key prefix",
        **worker.health(),
        states=nc.STATE_MEANING,
        # `wired` per endpoint: registered is not the same as called, and
        # seven of these have no caller at all. On a paid provider that
        # distinction is what decides whether somebody believes a credit
        # was spent on their behalf.
        endpoints={k: {**{kk: v[kk] for kk in
                          ("path", "point_in_time", "subject", "gives",
                           "timeframes")},
                       "wired": k in nc.WIRED}
                   for k, v in nc.ENDPOINTS.items()},
        point_in_time_meaning=nc.PIT_MEANING,
        day_granularity=nc.PIT_DAY_GRANULARITY_NOTE,
        coverage_from=nc.COVERAGE_FROM,
    )


@router.get("/usage")
def usage(hours: int = Query(24, ge=1, le=720),
          authorization: str | None = Header(default=None)):
    """Requests, cache hits, endpoints, chains and CREDITS. No dollars."""
    _auth(authorization)
    return _doc(
        "what this layer has requested and what the provider quoted for it",
        **facts.call_summary(hours=hours),
        counters=gate.counters(),
        spent_today=gate.spend_today(),
        settings={k: gate.setting(k) for k in gate.DEFAULTS},
        refusals=gate.REFUSALS,
        ttl={k: gate.ttl_for(k) for k in nc.ENDPOINTS},
    )


@router.get("/reconciliations")
def reconciliations(state: str | None = Query(default=None),
                    limit: int = Query(100, ge=1, le=500),
                    authorization: str | None = Header(default=None)):
    """Where the two sources differ. Nothing here resolves anything."""
    _auth(authorization)
    return _doc(
        "both answers side by side, with the gap and the two timestamps",
        **reconcile.report(limit=limit, state=state),
    )


@router.get("/subject")
def subject(chain: str = Query(...), address: str = Query(...),
            authorization: str | None = Header(default=None)):
    """Everything this layer holds about one token or wallet.

    What the expandable "Sources / Evidence" panel on a detail page reads:
    the facts, their endpoints, their two clocks and their data states, so
    a number on a card can always be traced to who said it and when.
    """
    _auth(authorization)
    rows = facts.for_subject(chain, address, limit=60)
    return _doc(
        "every stored Nansen fact about this subject, with provenance",
        chain=chain, subject=address, facts=rows,
        labels=(facts.labels_for(chain, [address]) or {}),
        reconciliation=reconcile.wallet(chain, address),
        states=nc.STATE_MEANING,
        state=(nc.AVAILABLE if rows else nc.UNKNOWN),
        nothing_found=nc.NOTHING_FOUND_IS_NOT_A_FINDING,
    )


@router.get("/caselab/plan")
def caselab_plan(limit: int = Query(50, ge=1, le=50),
                 authorization: str | None = Header(default=None)):
    """What a case batch would cost. Reads only; spends nothing."""
    _auth(authorization)
    return _doc(
        "the requests a case batch would make, before any are made",
        **caselab.plan(limit=limit),
    )


@router.post("/caselab/run")
async def caselab_run(limit: int = Query(50, ge=1, le=50),
                      authorization: str | None = Header(default=None)):
    """The ONE route here that can spend a credit. Bounded by the plan."""
    _auth(authorization)
    got = await caselab.enrich_batch(limit=limit)
    return _doc(
        "what the batch actually requested, shared and failed to get",
        **got,
    )
