"""The admin API for the pattern intelligence layer.

Its own module and its own router for the same reason `autonomous_api.py` is:
the layer has to be removable. Delete `autonomous/patterns/`, drop five
tables, stop including this router, and the dashboard is exactly what it was.

It inherits the same four rules, unchanged: the SAME auth (called, never
copied), stored reads only, no blank ever defaulted to zero, and one read per
page. Two more of its own:

**Every figure arrives with its sample.** A pattern seen six times and one
seen six hundred times must not render alike, so `sample`, `holdout_sample`,
`entities` and `quality` travel on every row rather than being available on a
detail page somebody may not open.

**Only an operator can switch a pattern on.** `POST .../promote` is the one
route that can make a mined correlation ACTIVE, it refuses anything that is
not VALIDATED with real evidence behind it, and nothing in the worker can
reach it.

Mounting: `router` carries the FULL `/admin/api/patterns` prefix, so it is
mounted with `app.include_router(...)` beside the admin router.
"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Query

from autonomous.patterns import anomalies, archetypes, ledger, mining
from autonomous.patterns import contract as pc
from autonomous.patterns import similarity, validation, worker
from data import engine
from data.repo import safe

router = APIRouter(prefix="/admin/api/patterns", tags=["admin"])


def _auth(authorization: str | None) -> None:
    from dashboard.api import _auth as _admin_auth
    _admin_auth(authorization)


def _doc(note: str, **fields) -> dict:
    enabled = pc.engine_enabled()
    out = {
        "ok": True,
        "enabled": enabled,
        "why_off": None if enabled else (
            "AUTONOMOUS_PATTERNS is switched off, so nothing new is being "
            "mined; what follows is what was recorded before it stopped"),
        "note": note,
        # On every document, because it is the thing most likely to be
        # misread about this whole layer. Named `shadow_note` and not
        # `shadow`: the overview passes a COUNT of shadow patterns under
        # that name, and the two silently overwrote each other -- the
        # disclaimer vanished from the one page most likely to need it.
        "shadow_note": ("a pattern is a measured association over past "
                   "observations, never a forecast; only an ACTIVE pattern "
                   "may contribute evidence to a decision, and only an "
                   "operator can make one ACTIVE"),
    }
    out.update(fields)
    return out


def _page(rows, total, limit, offset, note, **extra) -> dict:
    readable = total is not None
    doc = _doc(note, rows=rows or [], total=total, limit=limit,
               offset=offset,
               data_state=pc.COMPUTED if readable else pc.UNAVAILABLE)
    doc["ok"] = readable
    if not readable:
        doc["why"] = ("the durable store did not answer; this is an unread "
                      "result, not an empty one")
    elif not total:
        doc["why"] = ("nothing has been recorded here yet -- which on a new "
                      "install means the miner has not run, and after it has "
                      "means nothing cleared the evidence floor")
    else:
        doc["why"] = None
    doc.update(extra)
    return doc


def _one_of(value, allowed, field):
    if value in (None, "", "ALL"):
        return None
    if value not in allowed:
        raise HTTPException(400, f"{field} must be one of "
                                 f"{', '.join(sorted(allowed))}")
    return value


def _shape(row: dict) -> dict:
    """One pattern row, with everything a reader needs to judge it."""
    if not row:
        return {}
    out = dict(row)
    out["predicates"] = row.get("predicates") or []
    # Named beside every rate, every time. A reader who has not been told
    # what the comparison is will assume it is the market.
    out["baseline_is"] = "other alerts in the same window, not the market"
    out["positive_at"] = mining.POSITIVE_PCT
    return out


# ===========================================================================
# Overview
# ===========================================================================

@router.get("/overview")
def overview(authorization: str | None = Header(default=None)):
    """The whole Patterns landing page in one read.

    One document rather than six, because six panels with six live readers is
    six clocks -- the trap `.claude/rules/dashboard.md` names by name.
    """
    _auth(authorization)
    counts = ledger.counts_by_status()
    health = worker.health()
    strengthening, weakening = _movers()
    return _doc(
        "what this bot has learned from its own records",
        statuses=counts,
        counts=counts,
        active=counts.get(pc.ACTIVE, 0),
        shadow=sum(counts.get(s, 0) for s in
                   (pc.DISCOVERED, pc.CANDIDATE, pc.VALIDATING, pc.VALIDATED)),
        observations=_total("SELECT COUNT(*) AS n FROM pattern_observations"),
        measured=_total("SELECT COUNT(*) AS n FROM pattern_observations "
                        "WHERE outcome_state=?", (pc.COMPUTED,)),
        entities=_total("SELECT COUNT(*) AS n FROM (SELECT DISTINCT chain, "
                        "entity_id FROM pattern_observations) q"),
        archetypes=_total("SELECT COUNT(*) AS n FROM entity_archetypes"),
        anomalies=_total("SELECT COUNT(*) AS n FROM entity_anomalies"),
        anomaly_kinds=anomalies.counts_by_kind(),
        strengthening=strengthening,
        weakening=weakening,
        worker={"enabled": health.get("enabled"),
                "passes": health.get("passes"),
                "last_pass_ts": health.get("last_pass_ts"),
                "errors": health.get("errors"),
                "next_due": health.get("next_due"),
                "jobs": health.get("jobs")},
        best=[_shape(r) for r in (ledger.page(limit=5, order="lift") or [])],
        data_state=pc.COMPUTED,
    )


@safe(None)
def _total(sql: str, params: tuple = ()) -> int | None:
    """A count, or None when the read raised. Never 0 for a failure."""
    return int(engine.scalar(sql, params, default=0) or 0)


@safe(([], []))
def _movers(limit: int = 5):
    """Patterns whose claim has MOVED, in both directions.

    Read from the version history rather than from a stored delta: a pattern
    opens a new version whenever its lift changes materially, so the two most
    recent versions of one pattern are exactly "what we said then" and "what
    we say now". Section 25 asks for this, and it is the one question a
    stored current-value row can never answer.
    """
    up, down = [], []
    rows = engine.query(
        "SELECT pattern_key, name, version, lift, valid_from, change_why "
        "FROM patterns WHERE valid_to IS NULL AND version>1 AND lift IS NOT "
        "NULL ORDER BY valid_from DESC LIMIT 40") or []
    for row in rows:
        prior = engine.one(
            "SELECT lift FROM patterns WHERE pattern_key=? AND version=? ",
            (row["pattern_key"], int(row["version"]) - 1))
        was = (prior or {}).get("lift")
        if was is None or row.get("lift") is None:
            continue
        move = float(row["lift"]) - float(was)
        item = {"pattern_key": row["pattern_key"], "name": row["name"],
                "lift": row["lift"], "was": was, "change": round(move, 3),
                "since": row.get("valid_from"), "why": row.get("change_why")}
        (up if move > 0 else down).append(item)
    up.sort(key=lambda r: -r["change"])
    down.sort(key=lambda r: r["change"])
    return up[:limit], down[:limit]


# ===========================================================================
# The list, and one pattern
# ===========================================================================

@router.get("")
def patterns(status: str | None = None, family: str | None = None,
             chain: str | None = None, entity_type: str | None = None,
             quality: str | None = None, order: str = "lift",
             limit: int = Query(50, ge=1, le=200),
             offset: int = Query(0, ge=0),
             authorization: str | None = Header(default=None)):
    """Current versions only. Never a mix of versions on one page."""
    _auth(authorization)
    status = _one_of(status, pc.STATUSES, "status")
    family = _one_of(family, pc.FAMILIES, "family")
    entity_type = _one_of(entity_type, pc.ENTITIES, "entity_type")
    quality = _one_of(quality, pc.QUALITIES, "quality")
    rows = ledger.page(status=status, family=family, chain=chain,
                       entity_type=entity_type, quality=quality,
                       limit=limit, offset=offset, order=order)
    total = ledger.count(status=status, family=family, chain=chain,
                         entity_type=entity_type, quality=quality)
    return _page([_shape(r) for r in (rows or [])], total, limit, offset,
                 "a pattern is a combination that recurred, measured against "
                 "what happened after every other alert in the same window",
                 counts=ledger.counts_by_status(),
                 statuses=list(pc.STATUSES), families=list(pc.FAMILIES),
                 qualities=list(pc.QUALITIES),
                 entity_types=list(pc.ENTITIES))


@router.get("/candidates")
def candidates(limit: int = Query(50, ge=1, le=200),
               offset: int = Query(0, ge=0),
               authorization: str | None = Header(default=None)):
    """Newly discovered patterns waiting on evidence.

    Deliberately its own route rather than a filter somebody has to know to
    apply: what has just been found and has NOT been validated is the thing
    most likely to be misread as a finding, and it gets a page that says so.
    """
    _auth(authorization)
    rows = []
    for state in (pc.DISCOVERED, pc.CANDIDATE, pc.VALIDATING):
        rows.extend(ledger.page(status=state, limit=limit, order="sample")
                    or [])
    rows.sort(key=lambda r: (r.get("sample") or 0), reverse=True)
    total = sum(ledger.count(status=s) for s in
                (pc.DISCOVERED, pc.CANDIDATE, pc.VALIDATING))
    return _page([_shape(r) for r in rows[offset:offset + limit]], total,
                 limit, offset,
                 "found, not yet proven: none of these may influence anything "
                 "until it has held up on observations it was not discovered "
                 "from, and an operator has switched it on",
                 counts=ledger.counts_by_status())


@router.get("/detail")
def detail(pattern_key: str = Query(...),
           authorization: str | None = Header(default=None)):
    """One pattern: what it claims, on what, and the cases behind it."""
    _auth(authorization)
    row = ledger.current(pattern_key)
    if not row:
        raise HTTPException(404, "no such pattern")
    obs = ledger.observations(pattern_key, limit=200) or []
    for o in obs:
        o["features"] = engine.decode(o.get("features")) or {}
    graded = [o for o in obs if o.get("outcome_state") == pc.COMPUTED]
    return _doc(
        "everything this pattern is built from",
        pattern=_shape(row),
        versions=[_shape(v) for v in (ledger.versions(pattern_key) or [])],
        examples=sorted(obs, key=lambda o: -(o.get("as_of") or 0))[:25],
        observations=len(obs),
        graded=len(graded),
        ungraded=len(obs) - len(graded),
        splits={
            "discovery": sum(1 for o in obs if o.get("split") == "DISCOVERY"),
            "holdout": sum(1 for o in obs if o.get("split") == "HOLDOUT"),
        },
        split_note=("the holdout is split by ENTITY, so every observation of "
                    "one wallet is on one side of the wall -- a pattern has "
                    "to hold for wallets it was never fitted to"),
        data_state=pc.COMPUTED,
    )


@router.get("/versions")
def versions(pattern_key: str = Query(...),
             authorization: str | None = Header(default=None)):
    """What this pattern used to claim. The audit trail, section 20."""
    _auth(authorization)
    rows = ledger.versions(pattern_key) or []
    if not rows:
        raise HTTPException(404, "no such pattern")
    return _page([_shape(r) for r in rows], len(rows), len(rows), 0,
                 "a pattern opens a new version whenever its claim changes "
                 "materially, so what it used to say is still answerable")


# ===========================================================================
# Archetypes, anomalies, similarity
# ===========================================================================

@router.get("/archetypes")
def archetype_page(entity_type: str | None = None,
                   limit: int = Query(100, ge=1, le=200),
                   authorization: str | None = Header(default=None)):
    """Behavioural traits, with how many entities carry each."""
    _auth(authorization)
    entity_type = _one_of(entity_type, pc.ENTITIES, "entity_type")
    rows = archetypes.population(entity_type, limit) or []
    return _page(rows, len(rows), limit, 0,
                 "traits are granted to the tails of this store's own "
                 "distribution, so they move as the data does; an entity "
                 "carries every trait it qualifies for and most carry none",
                 entity_types=list(pc.ENTITIES),
                 vocabulary={k: list(v) for k, v in
                             pc.ARCHETYPES_FOR.items()},
                 min_sample=pc.MIN_ARCHETYPE_SAMPLE)


@router.get("/anomalies")
def anomaly_page(chain: str | None = None, entity_type: str | None = None,
                 kind: str | None = None,
                 limit: int = Query(100, ge=1, le=200),
                 offset: int = Query(0, ge=0),
                 authorization: str | None = Header(default=None)):
    """Things an entity did that its own record does not explain."""
    _auth(authorization)
    entity_type = _one_of(entity_type, pc.ENTITIES, "entity_type")
    kind = _one_of(kind, pc.ANOMALY_KINDS, "kind")
    rows = anomalies.recent(chain=chain, entity_type=entity_type, kind=kind,
                            limit=limit, offset=offset)
    total = anomalies.count(chain=chain, entity_type=entity_type, kind=kind)
    return _page(rows, total, limit, offset,
                 "unusual for this entity, measured against its own history "
                 "-- an anomaly is a reason to look, never a verdict",
                 counts=anomalies.counts_by_kind(),
                 kinds=list(pc.ANOMALY_KINDS),
                 min_sample=pc.MIN_BASELINE_SAMPLE,
                 sigma=pc.DEVIATION_SIGMA)


@router.get("/similar")
def similar(chain: str = Query(...), entity_id: str = Query(...),
            entity_type: str = Query("wallet"),
            limit: int = Query(10, ge=1, le=50),
            authorization: str | None = Header(default=None)):
    """Entities whose traits overlap this one's, with the overlap named."""
    _auth(authorization)
    entity_type = _one_of(entity_type, pc.ENTITIES, "entity_type") or "wallet"
    got = similarity.similar(chain, entity_type, entity_id, limit=limit)
    return _doc("similarity is trait overlap and nothing more", **got)


@router.get("/cases")
def cases(chain: str = Query(...), predicates: str = Query(...),
          entity_type: str = Query("wallet"),
          before: int | None = None, limit: int = Query(10, ge=1, le=50),
          authorization: str | None = Header(default=None)):
    """Past moments that looked like this one, and what happened next.

    `predicates` is a comma-separated list of the trait names the subject
    carries now. `before` bounds the search to cases that had already
    happened at a given moment, which is what makes it honest to ask this
    about a past decision rather than about today.
    """
    _auth(authorization)
    entity_type = _one_of(entity_type, pc.ENTITIES, "entity_type") or "wallet"
    want = [p.strip() for p in str(predicates or "").split(",") if p.strip()]
    got = similarity.similar_cases(chain, want, entity_type=entity_type,
                                   before=before, limit=limit)
    return _doc("have we seen this before", asked=want, **got)


# ===========================================================================
# The lab, and the operator's actions
# ===========================================================================

@router.get("/lab")
def lab(days: int = Query(90, ge=1, le=365), chain: str | None = None,
        horizon: str = Query(pc.DEFAULT_HORIZON),
        authorization: str | None = Header(default=None)):
    """Mine a window WITHOUT writing anything, and show the working.

    Section 34's workspace, deliberately small: it answers "what would the
    miner find over this window" and returns the refusals alongside the
    survivors. `persist=False` is the whole safety property -- exploring a
    window must not create patterns somebody later finds in the ledger and
    assumes were discovered by the scheduled pass.
    """
    _auth(authorization)
    if horizon not in pc.horizons():
        raise HTTPException(400, f"horizon must be one of "
                                 f"{', '.join(pc.horizons())}")
    import time as _t
    now = int(_t.time())
    got = mining.mine(since=now - days * 86400, chain=chain, horizon=horizon,
                      persist=False, now=now)
    return _doc("a dry run: nothing here was written to the ledger",
                window_days=days, **got)


@router.post("/validate")
def validate_now(pattern_key: str = Query(...),
                 authorization: str | None = Header(default=None)):
    """Measure one pattern against its holdout, now."""
    _auth(authorization)
    got = validation.validate(pattern_key)
    if not got.get("ok"):
        raise HTTPException(400, got.get("why") or "could not validate")
    return _doc("measured against observations it was not discovered from",
                **got)


@router.post("/promote")
def promote(pattern_key: str = Query(...), why: str = Query(...),
            authorization: str | None = Header(default=None)):
    """Switch a validated pattern on. THE operator's act.

    The only route in this router that changes what the bot may act on, and
    it refuses anything that has not been validated or whose evidence is
    LOW -- so switching something on is a decision a person makes about a
    measurement, rather than a button that makes the measurement true.
    """
    _auth(authorization)
    got = validation.promote(pattern_key, why)
    if not got.get("ok"):
        raise HTTPException(400, got.get("why") or "could not promote")
    return _doc("this pattern may now contribute evidence to a decision; it "
                "still cannot cause an alert by itself", **got)


@router.post("/retire")
def retire(pattern_key: str = Query(...), why: str = Query(...),
           authorization: str | None = Header(default=None)):
    """Take a pattern out of service. Always allowed."""
    _auth(authorization)
    got = validation.retire(pattern_key, why)
    if not got.get("ok"):
        raise HTTPException(400, got.get("why") or "could not retire")
    return _doc("retired, and kept: a pattern that stopped happening is a "
                "finding of its own", **got)


@router.get("/health")
def health(authorization: str | None = Header(default=None)):
    """Whether the research layer is running, and what it is holding."""
    _auth(authorization)
    got = worker.health()
    return _doc("the research layer's own state", **got,
                thresholds={
                    "min_sample": pc.MIN_SAMPLE,
                    "min_lift": pc.MIN_LIFT,
                    "max_coverage": pc.MAX_COVERAGE,
                    "holdout_fraction": pc.HOLDOUT_FRACTION,
                    "min_holdout": pc.MIN_HOLDOUT,
                    "positive_at": mining.POSITIVE_PCT,
                })
