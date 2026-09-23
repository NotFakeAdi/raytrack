"""Admin routes for the learning layer. Reads only; no route fits a model.

Every document composed on the server, for the reason `.claude/rules/
dashboard.md` gives by name: six panels with six live readers is six clocks
on one page. The React side reads one path per page and renders what it is
given -- it never computes a metric, because a metric computed in two places
is a metric that disagrees with itself the first time either changes.

There is no promote route. The pattern layer has one because an operator can
switch a pattern on; nothing in this layer can be switched on, so offering a
button would be offering a lie.
"""
from __future__ import annotations

import os
from fastapi import APIRouter, Header, HTTPException, Query

from data import engine
from data.repo import safe
from learning import contract as c
from learning import dataset, models as M, training, worker
from learning.cutoff import SOURCES

router = APIRouter(prefix="/admin/api/learning", tags=["learning"])


def _auth(authorization: str | None) -> None:
    """The same gate as every other admin router. Fails closed."""
    token = (os.getenv("ADMIN_API_TOKEN") or "").strip()
    if not token:
        raise HTTPException(status_code=503,
                            detail="admin API is not configured")
    got = (authorization or "").strip()
    if got.lower().startswith("bearer "):
        got = got[7:].strip()
    if got != token:
        raise HTTPException(status_code=401, detail="unauthorised")


def _doc(note: str, **fields) -> dict:
    out = {
        "ok": True,
        "enabled": c.enabled(),
        "why_off": None if c.enabled() else (
            "LEARNING is switched off, so no new example is being built; "
            "what follows is what was recorded before it stopped"),
        "note": note,
        # On every document. It is the thing most likely to be misread about
        # this layer, and a disclaimer that appears on one page is a
        # disclaimer nobody sees on the other five.
        "shadow_note": (
            "a training example is a record of what this bot knew at one "
            "moment and what happened afterwards. No model here influences "
            "an alert, and there is no ACTIVE state for one to be put into"),
    }
    out.update(fields)
    return out


@safe(None)
def _total(sql: str, params: tuple = ()):
    return engine.scalar(sql, params, default=None)


@safe([])
def _rows(sql: str, params: tuple = ()):
    return engine.query(sql, params) or []


# ------------------------------------------------------------- the pages --

@router.get("/overview")
def overview(authorization: str | None = Header(default=None)):
    """Dataset health, maturity and the model registry in one read."""
    _auth(authorization)
    health = dataset.health()
    return _doc(
        "what the learning layer has built, and how much of it is usable",
        dataset=health,
        maturity=_maturity(),
        models=training.status(),
        worker=worker.health(),
        feature_coverage=_feature_coverage(),
        data_state_meaning=c.DATA_STATE_MEANING,
        eligibility_meaning=c.ELIGIBILITY_MEANING,
        data_state=c.AVAILABLE if health.get("examples") else
        c.INSUFFICIENT_DATA,
    )


@safe({})
def _maturity() -> dict:
    """Mature / not mature / partial / unavailable, per horizon.

    The table that says whether a number can exist yet. A horizon whose
    column is all NOT_MATURE is a horizon nothing can be trained on, and it
    is not a fault -- it is a week that has not passed.
    """
    rows = _rows(
        "SELECT horizon, maturity, COUNT(*) AS n FROM learning_outcomes "
        "GROUP BY horizon, maturity")
    by_horizon: dict = {}
    for r in rows:
        by_horizon.setdefault(r["horizon"], {})[r["maturity"]] = r["n"]
    return {
        "horizons": [h for h, _s in c.HORIZONS],
        "by_horizon": by_horizon,
        "states": c.MATURITY_STATES,
        "meaning": c.MATURITY_MEANING,
        "measured_without_a_provider_call": (
            "every figure here is measured against readings this bot already "
            "stored while doing its ordinary work. Nothing in this layer "
            "buys a market read, which is why 3d and 7d exist at all -- and "
            "why they are UNAVAILABLE wherever no reading happens to land"),
        "total": _total("SELECT COUNT(*) AS n FROM learning_outcomes"),
    }


@safe({})
def _feature_coverage() -> dict:
    """Which feature families actually have data, family by family."""
    rows = _rows(
        "SELECT family, data_state, COUNT(*) AS n, AVG(coverage) AS cov, "
        "AVG(sample) AS avg_sample FROM learning_features "
        "GROUP BY family, data_state")
    out: dict = {}
    for r in rows:
        fam = out.setdefault(r["family"], {"by_state": {}, "coverage": None,
                                           "avg_sample": None})
        fam["by_state"][r["data_state"]] = r["n"]
        if r["data_state"] == c.AVAILABLE:
            fam["coverage"] = r["cov"]
            fam["avg_sample"] = r["avg_sample"]
    return {"families": out,
            "why": ("a family's state is per EXAMPLE, not per dataset: a "
                    "token with complete market history and an unknown "
                    "deployer is one example with two different answers")}


@safe({})
def _leakage_guard() -> dict:
    """The tables this layer may read as-of, and the ones it refuses.

    Published rather than documented, so the rule is inspectable from the
    page instead of from a comment somebody has to go and find.
    """
    allowed, refused = [], []
    for name, s in sorted(SOURCES.items()):
        if s.refuse:
            refused.append({"table": name, "why": s.refuse})
        else:
            allowed.append({
                "table": name, "chain_col": s.chain_col,
                "knowledge_col": s.knowledge_col,
                "mutable": s.mutable,
                "nullable_knowledge": s.knowledge_nullable,
                "note": s.note or None,
            })
    return {
        "readable": allowed, "refused": refused,
        "how": ("a feature builder never writes its own time clause. It asks "
                "the cutoff, which owns the bound and refuses any table with "
                "no honest answer to 'what did this say at T0?'"),
    }


@router.get("/models")
def model_list(status: str | None = Query(default=None),
               target: str | None = Query(default=None),
               authorization: str | None = Header(default=None)):
    """Every model, with the numbers that say whether to believe it."""
    _auth(authorization)
    rows = M.registry(status=status, target=target)
    for r in rows:
        r["evaluations"] = [
            {**dict(e), "metrics": engine.decode(e["metrics"]),
             "coverage": engine.decode(e["coverage"])}
            for e in _rows(
                "SELECT * FROM learning_evaluations WHERE model_id=? "
                "ORDER BY CASE split WHEN 'TRAIN' THEN 0 WHEN 'VALIDATION' "
                "THEN 1 ELSE 2 END", (r["id"],))]
    return _doc(
        "every baseline fitted or refused, and what each was measured on",
        rows=rows, total=len(rows),
        statuses=c.MODEL_STATUSES,
        status_meaning=c.MODEL_STATUS_MEANING,
        targets={k: v for k, v in M.TARGETS.items()},
        promotion_rule=c.PROMOTION_RULE,
        minimums={"train": c.MINIMUM_TRAIN, "validation": c.MINIMUM_VALIDATION,
                  "holdout": c.MINIMUM_HOLDOUT,
                  "positives": c.MINIMUM_POSITIVE},
        data_state=c.AVAILABLE if rows else c.INSUFFICIENT_DATA,
    )


@router.get("/predictions")
def predictions(limit: int = Query(100, ge=1, le=500),
                offset: int = Query(0, ge=0),
                model_key: str | None = Query(default=None),
                authorization: str | None = Header(default=None)):
    """The shadow log: what a model said, and what happened."""
    _auth(authorization)
    where, args = ["1=1"], []
    if model_key:
        where.append("p.model_key=?")
        args.append(model_key)
    clause = " AND ".join(where)
    rows = _rows(
        "SELECT p.*, e.chain, e.entity_type, e.entity_id, e.token, e.wallet "
        "FROM learning_predictions p JOIN learning_examples e "
        f"ON e.id=p.example_id WHERE {clause} "
        "ORDER BY p.id DESC LIMIT ? OFFSET ?", (*args, int(limit),
                                                int(offset)))
    total = _total(f"SELECT COUNT(*) AS n FROM learning_predictions p "
                   f"WHERE {clause}", tuple(args))
    by_eval = {r["evaluation"]: r["n"] for r in _rows(
        "SELECT evaluation, COUNT(*) AS n FROM learning_predictions "
        "GROUP BY evaluation")}
    return _doc(
        "what each model said, written before anything was known about "
        "whether it was right",
        rows=[dict(r) for r in rows], total=total, limit=limit, offset=offset,
        by_evaluation=by_eval,
        evaluation_meaning={
            "PENDING": "the horizon has not closed, or no outcome row exists "
                       "yet. Not a wrong prediction -- an unanswered one",
            "MEASURED": "joined to a matured outcome",
            "UNMEASURABLE": "the horizon closed and nothing would quote the "
                            "token, so the prediction can never be graded",
        },
        reads_nothing=("this log has no reader inside the bot. It exists so "
                       "that a model's claims can be checked later against "
                       "outcomes it could not have seen"),
        data_state=c.AVAILABLE if total else c.INSUFFICIENT_DATA,
    )


@router.get("/examples")
def examples(limit: int = Query(50, ge=1, le=200),
             offset: int = Query(0, ge=0),
             eligibility: str | None = Query(default=None),
             authorization: str | None = Header(default=None)):
    """The examples themselves, newest first."""
    _auth(authorization)
    where, args = ["1=1"], []
    if eligibility:
        where.append("eligibility=?")
        args.append(eligibility)
    clause = " AND ".join(where)
    rows = _rows(
        f"SELECT id, example_key, chain, origin, event_type, entity_type, "
        f"entity_id, token, wallet, reference_ts, chain_ts, observed_ts, "
        f"decided_ts, alerted_ts, matured_ts, eligibility, eligibility_why, "
        f"data_state, split, as_of_world FROM learning_examples "
        f"WHERE {clause} ORDER BY reference_ts DESC LIMIT ? OFFSET ?",
        (*args, int(limit), int(offset)))
    return _doc(
        "one row per moment, with every clock it has kept apart",
        rows=[dict(r) for r in rows],
        total=_total(f"SELECT COUNT(*) AS n FROM learning_examples "
                     f"WHERE {clause}", tuple(args)),
        limit=limit, offset=offset,
        eligibility_meaning=c.ELIGIBILITY_MEANING,
        data_state=c.AVAILABLE,
    )


@router.get("/example")
def example_detail(example_id: int = Query(...),
                   authorization: str | None = Header(default=None)):
    """One example in full: its clocks, its features, its outcomes.

    The answer to "why does this feature say 0.37?" -- the payload, the
    provenance that names the tables it was built from, and the cutoff it
    was bounded at.
    """
    _auth(authorization)
    row = engine.one("SELECT * FROM learning_examples WHERE id=?",
                     (int(example_id),))
    if not row:
        raise HTTPException(status_code=404, detail="no such example")
    ex = dict(row)
    ex["provenance"] = engine.decode(ex.get("provenance"))
    return _doc(
        "everything this example is built from",
        example=ex,
        features=dataset.features_for(int(example_id)),
        outcomes=[dict(r) for r in _rows(
            "SELECT * FROM learning_outcomes WHERE example_id=? "
            "ORDER BY metric, due_ts", (int(example_id),))],
        predictions=[dict(r) for r in _rows(
            "SELECT * FROM learning_predictions WHERE example_id=?",
            (int(example_id),))],
        metric_definitions=c.METRICS,
        clocks=c.CLOCK_MEANING,
        data_state=c.AVAILABLE,
    )


@router.get("/validation")
def validation(authorization: str | None = Header(default=None)):
    """Point-in-time quality, the split, and the checks that back both.

    One document rather than two. "Can every example say what was knowable
    at its own moment?" and "does the holdout hold?" are the same question
    to a reader deciding whether to believe a number, and two routes behind
    one page would be two clocks -- which `.claude/rules/dashboard.md`
    forbids by name.
    """
    _auth(authorization)
    stamps = _rows(
        "SELECT as_of_world, COUNT(*) AS n, "
        "SUM(CASE WHEN observed_ts IS NULL THEN 1 ELSE 0 END) AS no_observed, "
        "SUM(CASE WHEN chain_ts IS NULL THEN 1 ELSE 0 END) AS no_chain, "
        "SUM(CASE WHEN chain_ts IS NOT NULL AND observed_ts IS NOT NULL "
        "AND observed_ts > chain_ts THEN 1 ELSE 0 END) AS learned_later "
        "FROM learning_examples GROUP BY as_of_world")
    lags = _rows(
        "SELECT observed_ts - chain_ts AS lag FROM learning_examples "
        "WHERE observed_ts IS NOT NULL AND chain_ts IS NOT NULL "
        "ORDER BY id DESC LIMIT 500")
    ordered = sorted(int(r["lag"]) for r in lags if r.get("lag") is not None)
    by_type = _rows(
        "SELECT event_type, COUNT(*) AS n FROM learning_examples "
        "GROUP BY event_type ORDER BY n DESC LIMIT 20")
    trades = _total("SELECT COUNT(*) AS n FROM trades")
    stamped = _total("SELECT COUNT(*) AS n FROM trades "
                     "WHERE observed_ts IS NOT NULL")
    counts = {r["split"] or "UNASSIGNED": r["n"] for r in _rows(
        "SELECT split, COUNT(*) AS n FROM learning_examples "
        "WHERE dataset_version=? GROUP BY split", (c.DATASET_VERSION,))}

    # The number that proves the wall. Computed here rather than trusted
    # from the split pass, because the split pass is the thing being checked.
    bleed = _total(
        "SELECT COUNT(*) AS n FROM (SELECT chain, entity_id FROM "
        "learning_examples WHERE split IN (?,?) INTERSECT SELECT chain, "
        "entity_id FROM learning_examples WHERE split=?) q",
        (c.TRAIN, c.VALIDATION, c.HOLDOUT))
    edges = _rows(
        "SELECT split, MIN(reference_ts) AS first, MAX(reference_ts) AS last, "
        "COUNT(DISTINCT entity_id) AS entities FROM learning_examples "
        "WHERE split IS NOT NULL GROUP BY split")
    return _doc(
        "whether each example can say what was knowable at its own moment, "
        "and whether the split that measures models actually holds",
        worlds=c.AS_OF_MEANING,
        clocks=c.CLOCK_MEANING,
        by_world=[dict(r) for r in stamps],
        by_event_type=[dict(r) for r in by_type],
        median_lag_s=(ordered[len(ordered) // 2] if ordered else None),
        lag_sample=len(ordered),
        knowledge_coverage={
            "trades": trades, "with_observation_time": stamped,
            "invisible_in_knowledge_world": (
                (trades - stamped) if trades is not None
                and stamped is not None else None),
            "why": ("a feature bounded on observation time can only see a "
                    "trade that has one. Rows written before the column "
                    "existed have NULL there and are excluded rather than "
                    "dated from chain time"),
        },
        counts=counts,
        entities_on_both_sides=bleed,
        entity_isolated=(bleed == 0) if bleed is not None else None,
        by_split=[dict(r) for r in edges],
        methods={
            c.SPLIT_TIME: "train earlier, test later. No entity boundary",
            c.SPLIT_ENTITY: "an entity is on one side of the wall only. No "
                            "time boundary",
            c.SPLIT_COMBINED: "both, as a purge: an example is kept only "
                              "where its entity bucket and its date agree, "
                              "and anything straddling the wall is dropped",
        },
        purged=counts.get("PURGED", 0),
        purged_why=("kept out of every bucket because its entity and its "
                    "date disagreed about where it belongs. Roughly half the "
                    "population, which is the price of a holdout that is "
                    "evidence"),
        leakage_guard=_leakage_guard(),
        refused_tables=[t for t, s in sorted(SOURCES.items()) if s.refuse],
        data_state=c.AVAILABLE if counts else c.INSUFFICIENT_DATA,
    )
