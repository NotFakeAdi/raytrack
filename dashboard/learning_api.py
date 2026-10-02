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


def _doc(note: str, /, **fields) -> dict:
    # POSITIONAL-ONLY, and it is load-bearing. `nansen_api`
    # carry the same marker because a route that splats a dict carrying its
    # own `note` key -- `worker.health()` does, and so does every lifecycle
    # step -- collides during ARGUMENT BINDING, before any body runs, and
    # returns a 500 that neither a typecheck nor a build can see. The Model
    # Lab routes below splat exactly such dicts.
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
            "an alert. A model may reach ACTIVE, and ACTIVE means "
            "ACTIVE_SHADOW: readable by an investigation, shown on a page, "
            "and on no alert path"),
        # On every document, because the one thing most likely to be
        # misread about this layer is now a status somebody can see.
        "no_alert_path": c.no_alert_path(),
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

# ------------------------------------------------- scans and the case lab --

@router.get("/scans")
def scans(days: int = Query(7, ge=1, le=365),
          limit: int = Query(50, ge=1, le=200),
          offset: int = Query(0, ge=0),
          assessment: str | None = Query(default=None),
          authorization: str | None = Header(default=None)):
    """Scan intelligence and the run history, in one read.

    `discovery_runs` IS the scan ledger -- Telegram and the dashboard both
    end in it. There is no separate learning-side scan table, so these
    counts are the same rows the Scans page has always shown, read through
    the assessment that was frozen beside each one.
    """
    _auth(authorization)
    import time as _t
    from learning import scan as ls

    now = int(_t.time())
    since = now - int(days) * 86400

    where, args = ["r.finished_at IS NOT NULL", "r.finished_at >= ?"], [since]
    if assessment:
        where.append("a.assessment = ?")
        args.append(assessment)
    clause = " AND ".join(where)

    rows = _rows(
        f"SELECT r.id, r.chain, r.token, r.symbol, r.source, r.status, "
        f"r.started_at, r.finished_at, r.holders_read, r.usable, r.notable, "
        f"r.provider_calls, r.duration_ms, a.assessment, a.coverage, "
        f"a.headline, e.id AS example_id, e.eligibility "
        f"FROM discovery_runs r "
        f"LEFT JOIN scan_assessments a ON a.run_id = r.id AND a.version = ? "
        f"LEFT JOIN learning_examples e ON e.origin = 'scan' "
        f"AND e.origin_id = r.id "
        f"WHERE {clause} ORDER BY r.finished_at DESC LIMIT ? OFFSET ?",
        (ls.ASSESSMENT_VERSION, *args, int(limit), int(offset)))

    by_source = {r["source"] or "UNKNOWN": r["n"] for r in _rows(
        "SELECT source, COUNT(*) AS n FROM discovery_runs "
        "WHERE finished_at >= ? GROUP BY source", (since,))}
    by_status = {r["status"]: r["n"] for r in _rows(
        "SELECT status, COUNT(*) AS n FROM discovery_runs "
        "WHERE finished_at >= ? GROUP BY status", (since,))}
    return _doc(
        "every scan somebody ran, and the shadow reading frozen beside it",
        rows=[dict(r) for r in rows],
        total=_total(f"SELECT COUNT(*) AS n FROM discovery_runs r "
                     f"LEFT JOIN scan_assessments a ON a.run_id=r.id AND "
                     f"a.version=? WHERE {clause}",
                     (ls.ASSESSMENT_VERSION, *args)),
        limit=limit, offset=offset, window_days=days,
        scans_today=_total("SELECT COUNT(*) AS n FROM discovery_runs "
                           "WHERE finished_at >= ?", (now - 86400,)),
        scans_window=_total("SELECT COUNT(*) AS n FROM discovery_runs "
                            "WHERE finished_at >= ?", (since,)),
        unique_tokens=_total(
            "SELECT COUNT(*) AS n FROM (SELECT DISTINCT chain, token FROM "
            "discovery_runs WHERE finished_at >= ?) q", (since,)),
        by_source=by_source, by_status=by_status,
        assessments=ls.distribution(since),
        # VERSION-SCOPED, like the distribution above and the table
        # below. These pooled every assessment version ever written
        # while the History rows join `a.version = ASSESSMENT_VERSION`,
        # so the tiles described a set the table could not show. A
        # changed rule gets a new version exactly so the two are kept
        # apart.
        assessed=_total("SELECT COUNT(*) AS n FROM scan_assessments "
                        "WHERE reference_ts >= ? AND version = ?",
                        (since, ls.ASSESSMENT_VERSION)),
        average_coverage=_total("SELECT AVG(coverage) AS n FROM "
                                "scan_assessments WHERE reference_ts >= ? "
                                "AND version = ?",
                                (since, ls.ASSESSMENT_VERSION)),
        assessment_version=ls.ASSESSMENT_VERSION,
        examples=_total("SELECT COUNT(*) AS n FROM learning_examples "
                        "WHERE origin='scan'"),
        by_eligibility={r["eligibility"]: r["n"] for r in _rows(
            "SELECT eligibility, COUNT(*) AS n FROM learning_examples "
            "WHERE origin='scan' GROUP BY eligibility")},
        every_scan_counts=(
            "a scan enters this record whether or not it found anything. No "
            "alert, no notable wallet, a blocked token and a boring result "
            "are all observations, and none of them is a bad outcome"),
        data_state=c.AVAILABLE,
    )


@router.get("/scan")
def scan_detail(run_id: int = Query(...),
                authorization: str | None = Header(default=None)):
    """One scan: what was known, what was read from it, what happened after."""
    _auth(authorization)
    from learning import scan as ls

    run = ls.scan_facts(int(run_id))
    if not run:
        raise HTTPException(status_code=404, detail="no such scan")
    example = engine.one(
        "SELECT * FROM learning_examples WHERE origin='scan' AND origin_id=?",
        (int(run_id),))
    ex = dict(example) if example else None
    if ex:
        ex["provenance"] = engine.decode(ex.get("provenance"))
    return _doc(
        "one scan, and everything the learning layer made of it",
        run={k: v for k, v in run.items() if k != "wallets"},
        wallets=run.get("wallets") or [],
        assessment=ls.stored(int(run_id)),
        assessment_meaning=ls.ASSESSMENT_MEANING,
        axis_asks=ls.AXIS_ASKS,
        example=ex,
        features=dataset.features_for(ex["id"]) if ex else {},
        outcomes=[dict(r) for r in _rows(
            "SELECT * FROM learning_outcomes WHERE example_id=? "
            "ORDER BY metric, due_ts", (ex["id"],))] if ex else [],
        metric_definitions=c.METRICS,
        data_state=c.AVAILABLE,
    )


@router.get("/cases")
def case_library(limit: int = Query(100, ge=1, le=200),
                 offset: int = Query(0, ge=0),
                 case_type: str | None = Query(default=None),
                 authorization: str | None = Header(default=None)):
    """The case library, and what the store can actually do with each one."""
    _auth(authorization)
    from learning import cases as lcases

    got = lcases.library(limit=limit, offset=offset, case_type=case_type)
    return _doc(
        "contracts an operator asked about, and what this bot already holds "
        "on them",
        **got, limit=limit, offset=offset,
        import_format="chain,CA[,CASE_TYPE[,NOTE]] -- one per line",
        data_state=c.AVAILABLE if got.get("total") else c.INSUFFICIENT_DATA,
    )


@router.get("/case")
def case_detail(case_id: int = Query(...),
                authorization: str | None = Header(default=None)):
    """One case: the claim, its provenance, and every row behind it."""
    _auth(authorization)
    from learning import cases as lcases

    got = lcases.detail(int(case_id))
    if not got:
        raise HTTPException(status_code=404, detail="no such case")
    return _doc("one case, and every observation behind it",
                case=got, states=lcases.RECONSTRUCTABLE_MEANING,
                case_types=lcases.CASE_TYPE_MEANING,
                data_state=c.AVAILABLE)


@router.post("/cases/import")
def case_import(payload: dict,
                authorization: str | None = Header(default=None)):
    """Import a list. Idempotent: a second import updates, never doubles."""
    _auth(authorization)
    from learning import cases as lcases

    text = (payload or {}).get("text") or ""
    if not str(text).strip():
        raise HTTPException(status_code=400, detail="nothing to import")
    got = lcases.import_cases(
        str(text), author=str((payload or {}).get("author") or "operator"),
        confidence=(payload or {}).get("confidence"))
    return _doc("what was imported, and what could not be read", **got,
                data_state=c.AVAILABLE)


@router.post("/cases/run")
def case_run(payload: dict | None = None,
             authorization: str | None = Header(default=None)):
    """Examine a bounded batch against stored data. No provider is called."""
    _auth(authorization)
    from learning import cases as lcases

    limit = int((payload or {}).get("limit") or lcases.MAX_BATCH)
    got = lcases.run_batch(limit=limit,
                           only_unexamined=bool((payload or {})
                                                .get("only_unexamined")))
    return _doc("what the lab found, from rows this bot already wrote",
                **got, data_state=c.AVAILABLE)

# ------------------------------------------------ assessment evaluation --

@router.get("/outcomes")
def assessment_outcomes(metric: str = Query("forward_return_pct"),
                        horizon: str = Query("24h"),
                        chain: str | None = Query(default=None),
                        days: int = Query(90, ge=1, le=365),
                        version: int | None = Query(default=None),
                        authorization: str | None = Header(default=None)):
    """What each verdict was followed by. NOT an accuracy table.

    One assessment version at a time, one metric, one horizon, and every
    group carrying its own denominator -- because the interesting failure
    here is a reader taking a median over eleven observations as a finding.
    """
    _auth(authorization)
    import time as _t
    from learning import scan as ls, validate as lv

    since = int(_t.time()) - int(days) * 86400
    report = lv.verdict_report(metric=metric, horizon=horizon, chain=chain,
                               since=since, version=version)
    return _doc(
        "what followed each verdict, with the denominator attached",
        **report,
        window_days=days,
        horizons=[h for h, _s in c.HORIZONS],
        metrics=sorted(c.METRICS),
        assessments=list(ls.ASSESSMENTS),
        # SCOPED TO THIS PAGE'S VERSION AND HORIZON. It was all-time and
        # version-pooled, on a page whose own tile reads "versions are
        # never pooled" -- so "Evaluations", the maturity breakdown and
        # "over N scans" described a superset of the table underneath
        # them, and the two could not both be right.
        health=lv.health(version=report.get("assessment_version"),
                         horizon=horizon),
    )


@router.get("/axes")
def axis_validation(metric: str = Query("forward_return_pct"),
                    horizon: str = Query("24h"),
                    days: int = Query(90, ge=1, le=365),
                    version: int | None = Query(default=None),
                    authorization: str | None = Header(default=None)):
    """Each of the nine axes on its own: coverage, and what followed."""
    _auth(authorization)
    import time as _t
    from learning import validate as lv

    since = int(_t.time()) - int(days) * 86400
    return _doc(
        "each axis on its own terms, and what followed when it could see",
        **lv.axis_report(metric=metric, horizon=horizon, since=since,
                         version=version),
        window_days=days,
        horizons=[h for h, _s in c.HORIZONS],
        metrics=sorted(c.METRICS),
    )


@router.get("/coverage")
def coverage(days: int = Query(90, ge=1, le=365),
             version: int | None = Query(default=None),
             authorization: str | None = Header(default=None)):
    """Where the evidence is missing, per axis and per chain."""
    _auth(authorization)
    import time as _t
    from learning import dataset as ld, scan as ls, validate as lv

    since = int(_t.time()) - int(days) * 86400
    return _doc(
        "how much of the picture the scans could answer, and which parts "
        "they could not",
        **lv.coverage_report(since=since, version=version),
        window_days=days,
        axis_asks=ls.AXIS_ASKS,
        current_version=ls.ASSESSMENT_VERSION,
        # A retroactively recoverable gap is only actually recovered once
        # the current version has reached every stored scan, so the page
        # that promises the recovery has to show whether it has happened.
        catch_up=ld.assessment_catch_up(),
        calibrations=[dict(r) for r in _rows(
            "SELECT setting, current_value, candidate_value, affected, "
            "sample_candidate, verdict, why, applied FROM "
            "calibration_candidates ORDER BY setting, candidate_value "
            "LIMIT 60")],
        calibration_note=(
            "a candidate says what a different threshold would have SEEN. "
            "Nothing applies one: moving the line is a person editing the "
            "constant in learning/scan.py, and no route does it"),
    )


@router.get("/benchmark")
def case_benchmark(metric: str = Query("forward_return_pct"),
                   horizon: str = Query("24h"),
                   limit: int = Query(50, ge=1, le=50),
                   authorization: str | None = Header(default=None)):
    """The case library as a benchmark: what was said, and what followed."""
    _auth(authorization)
    from learning import cases as lcases

    got = lcases.benchmark_batch(limit=limit, metric=metric, horizon=horizon)
    return _doc(
        "what this bot said about each supplied case, beside what happened",
        **got,
        states=lcases.RECONSTRUCTABLE_MEANING,
        case_types=lcases.CASE_TYPE_MEANING,
        horizons=[h for h, _s in c.HORIZONS],
        metrics=sorted(c.METRICS),
    )


@router.get("/case/benchmark")
def one_case_benchmark(case_id: int = Query(...),
                       metric: str = Query("forward_return_pct"),
                       horizon: str = Query("24h"),
                       authorization: str | None = Header(default=None)):
    """One case, reading by reading, with the outcome beside each."""
    _auth(authorization)
    from learning import cases as lcases

    got = lcases.benchmark(int(case_id), metric=metric, horizon=horizon)
    if not got:
        raise HTTPException(status_code=404, detail="no such case")
    return _doc("one case, reading by reading", **got)


# ====================================================== the model lab (v37) ==
#
# Phase 7. Every route below is in THIS file rather than a `model_lab_api.py`
# of its own, and that is not filing preference:
# `test_the_learning_layer_is_additive_and_the_alert_path_cannot_reach_it`
# walks every .py whose path does not contain "learning" and fails on a
# SELECT from `learning_predictions`. A new router file would have been a
# correct-looking module that broke the isolation test, and the test is
# right -- the exemption is for this package, not for whoever adds a page.
#
# **About `operator`.** It is a name the caller supplies and it is
# authenticated by nothing except possession of the admin token. That is
# stated on the response of every action route rather than implied, because
# an approval record that reads like an identity and is a text field is
# worse than no name at all.


def _who(operator: str) -> str:
    got = (operator or "").strip()[:80]
    if not got:
        raise HTTPException(status_code=400,
                            detail="every lifecycle action records who took "
                                   "it; `operator` cannot be blank")
    return got


def _acted(got: dict, note: str) -> dict:
    """Refuse loudly, or answer with the attribution caveat attached."""
    if not got.get("ok"):
        raise HTTPException(status_code=400,
                            detail=got.get("why") or "refused")
    return _doc(note, attribution=(
        "`operator` is a name the caller supplied. It is authenticated by "
        "possession of the admin token and by nothing else"), **got)


@router.get("/lab")
def model_lab(authorization: str | None = Header(default=None)):
    """Everything the Model Lab landing page shows, in one document."""
    _auth(authorization)
    from learning import candidates as lcand, datasets as ldata
    from learning import drift as ldrift, lifecycle as llife
    from learning import promotion as lprom, replay as lreplay

    return _doc(
        "the controlled lifecycle: data, model, evaluation, promotion. A "
        "candidate can exist without being deployed and a deployed model "
        "can exist without affecting an alert",
        datasets=ldata.health(), models=lcand.health(),
        promotion=lprom.health(), drift=ldrift.health(),
        replays=lreplay.health(), lifecycle=llife.health(),
        queue=lprom.queue(limit=20), eligible=lprom.eligible(limit=20),
        recent_datasets=ldata.listing(limit=8),
        recent_drift=ldrift.listing(limit=10),
        targets={k: v.get("asks") for k, v in M.TARGETS.items()},
        populations=c.POPULATION_MEANING,
        statuses=c.MODEL_STATUS_MEANING, stages=c.STAGE_MEANING,
        gates={k: v["criterion"] for k, v in c.PROMOTION_GATES.items()},
        autotrain=c.autotrain(), promotion_enabled=c.promotion_enabled(),
        active_production=c.active_production_refusal())


@router.get("/datasets")
def dataset_versions(target: str | None = Query(default=None),
                     population: str | None = Query(default=None),
                     limit: int = Query(default=50, ge=1, le=200),
                     authorization: str | None = Header(default=None)):
    """Every frozen dataset version, newest first."""
    _auth(authorization)
    from learning import datasets as ldata

    return _doc(
        "a dataset version is frozen: its rows are a table rather than a "
        "query, so the same version returns the same examples for ever",
        datasets=ldata.listing(limit=limit, target=target,
                               population=population),
        populations=c.POPULATION_MEANING, targets=sorted(M.TARGETS),
        versions={"feature_schema": c.FEATURE_SCHEMA_VERSION,
                  "dataset": c.DATASET_VERSION,
                  "outcome_contract": c.OUTCOME_CONTRACT_VERSION})


@router.get("/dataset")
def one_dataset(dataset_id: int = Query(...),
                authorization: str | None = Header(default=None)):
    """One dataset version: definition, counts, coverage, and its proof."""
    _auth(authorization)
    from learning import datasets as ldata

    row = ldata.get(int(dataset_id))
    if not row:
        raise HTTPException(status_code=404, detail="no such dataset")
    models = _rows(
        "SELECT model_key, name, kind, status, stage, version, train_n, "
        "holdout_n, created_at FROM learning_models WHERE dataset_id=? "
        "ORDER BY created_at DESC LIMIT 25", (int(dataset_id),))
    return _doc(
        "the definition, what it excluded, and whether its rows still hash "
        "to what it claims",
        dataset=row, verification=ldata.verify(int(dataset_id)),
        models=models,
        sample=ldata.members(int(dataset_id), limit=40),
        eligibility=c.ELIGIBILITY_MEANING)


@router.get("/lab/readiness")
def dataset_readiness(target: str = Query(...),
                      population: str = Query(default=c.P_EVENT),
                      authorization: str | None = Header(default=None)):
    """Would a dataset built now be READY, and if not exactly why? §32."""
    _auth(authorization)
    from learning import lifecycle as llife

    return _doc("NOT_READY is a result rather than a failure",
                **llife.readiness(target, population))


@router.get("/lab/candidates")
def candidate_models(target: str = Query(...),
                     horizon: str | None = Query(default=None),
                     population: str | None = Query(default=None),
                     authorization: str | None = Header(default=None)):
    """Every shadow-or-later model for one target, side by side."""
    _auth(authorization)
    from learning import candidates as lcand

    return _doc("comparable on target, horizon and population or not "
                "comparable at all. There is no combined score",
                **lcand.compare(target, horizon=horizon,
                                population=population))


@router.get("/lab/model")
def model_detail(model_key: str = Query(...),
                 authorization: str | None = Header(default=None)):
    """MODEL to DATASET to FEATURES to SPLITS to EVALUATIONS to OUTCOMES."""
    _auth(authorization)
    from learning import promotion as lprom

    got = lprom.lineage(model_key)
    if not got.get("ok"):
        raise HTTPException(status_code=404,
                            detail=got.get("why") or "no such model")
    return _doc("why this model exists, end to end",
                gates=lprom.gate(model_key), **got)


@router.get("/lab/gates")
def gate_report(model_key: str = Query(...),
                authorization: str | None = Header(default=None)):
    """Criterion, measured value and verdict, one row per gate. §33."""
    _auth(authorization)
    from learning import promotion as lprom

    from learning import candidates as lcand

    return _doc("the gates check that the evidence EXISTS and is big enough "
                "to read. Whether it is persuasive is the operator's "
                "judgement",
                shadow=lcand.oos_summary(model_key), **lprom.gate(model_key))


@router.get("/lab/replays")
def replay_list(model_key: str | None = Query(default=None),
                limit: int = Query(default=30, ge=1, le=100),
                authorization: str | None = Header(default=None)):
    """Controlled historical replays, newest first."""
    _auth(authorization)
    from learning import replay as lreplay

    return _doc("a replay walks history in order over moments after the "
                "model's training cutoff, reading only features frozen at "
                "each T0",
                replays=lreplay.listing(model_key, limit=limit),
                grouped_by=lreplay.GROUPS, bounded_to=lreplay.MAX_REPLAY)


@router.get("/lab/drift")
def drift_list(model_key: str | None = Query(default=None),
               state: str | None = Query(default=None),
               limit: int = Query(default=60, ge=1, le=200),
               authorization: str | None = Header(default=None)):
    """Drift observations. A recommendation at most. §14, §15."""
    _auth(authorization)
    from learning import drift as ldrift

    return _doc("drift creates RETRAIN_CANDIDATE and nothing above it. "
                "Nothing retrains and nothing promotes",
                observations=ldrift.listing(model_key, state=state,
                                            limit=limit),
                states=c.DRIFT_MEANING, kinds=ldrift.KINDS,
                policy=(ldrift.policy(model_key) if model_key else None),
                thresholds={"drift_pct": c.RETRAIN_DRIFT_PCT,
                            "min_sample": c.DRIFT_MIN_SAMPLE,
                            "min_new_mature": c.RETRAIN_MIN_NEW_MATURE,
                            "min_elapsed_s": c.RETRAIN_MIN_ELAPSED_S})


@router.get("/lab/promotions")
def promotion_log(model_key: str | None = Query(default=None),
                  limit: int = Query(default=60, ge=1, le=200),
                  authorization: str | None = Header(default=None)):
    """Every lifecycle action a person took, and what they were looking at."""
    _auth(authorization)
    from learning import promotion as lprom

    return _doc("append-only. An approval that could be edited afterwards "
                "is a record of the last person to touch the row",
                history=lprom.history(model_key, limit=limit),
                queue=lprom.queue(limit=25), eligible=lprom.eligible(limit=25),
                actions=lprom.ACTIONS,
                # The targets, from the module that defines them. The page
                # kept a hand-written copy of all five -- which is a list
                # that stops matching the day a target is added or renamed,
                # and then silently offers a comparison nobody can run.
                targets=sorted(_targets()),
                **lprom.health())


def _targets() -> list:
    try:
        from learning import models as _m
        return list(_m.TARGETS)
    except Exception:                                        # noqa: BLE001
        return []


# ------------------------------------------------- the operator's actions --

@router.post("/lab/build-dataset")
def build_dataset(target: str = Query(...),
                  population: str = Query(default=c.P_EVENT),
                  authorization: str | None = Header(default=None)):
    """Freeze a dataset version. Idempotent by definition hash."""
    _auth(authorization)
    from learning import datasets as ldata

    got = ldata.build(target, population)
    if not got.get("dataset"):
        raise HTTPException(status_code=400,
                            detail=str(got.get("why") or "could not build"))
    return _doc("frozen. The same definition returns this same dataset "
                "rather than building a second one", **got)


@router.post("/lab/train")
def train_candidate(dataset_id: int = Query(...),
                    authorization: str | None = Header(default=None)):
    """Fit one candidate from one frozen dataset, with its comparator."""
    _auth(authorization)
    from learning import candidates as lcand

    got = lcand.train_candidate(int(dataset_id))
    if got.get("state") == c.UNAVAILABLE:
        raise HTTPException(status_code=400,
                            detail=str(got.get("why") or "could not train"))
    return _doc("a fitted candidate is CANDIDATE and influences nothing. "
                "INSUFFICIENT_DATA is the usual and honest result", **got)


@router.post("/lab/validate")
def run_validation(model_key: str = Query(...),
                   authorization: str | None = Header(default=None)):
    """Measure a candidate on the TIME, ENTITY and COMBINED holdouts."""
    _auth(authorization)
    from learning import candidates as lcand

    got = lcand.validate(model_key)
    if got.get("state") == c.UNAVAILABLE:
        raise HTTPException(status_code=400,
                            detail=str(got.get("why") or "could not measure"))
    return _doc("VALIDATED says the walls held and the samples were big "
                "enough to quote. It does not say the model is any good",
                **got)


@router.post("/lab/replay")
def run_replay(model_key: str = Query(...),
               window_from: int | None = Query(default=None),
               window_to: int | None = Query(default=None),
               grouped_by: str | None = Query(default=None),
               authorization: str | None = Header(default=None)):
    """Replay a model over a window of its own dataset."""
    _auth(authorization)
    from learning import replay as lreplay

    got = lreplay.replay(model_key, window_from=window_from,
                         window_to=window_to, grouped_by=grouped_by)
    if got.get("state") == c.UNAVAILABLE:
        raise HTTPException(status_code=400,
                            detail=str(got.get("why") or "could not replay"))
    return _doc("bounded, and it opens no socket", **got)


@router.post("/lab/shadow")
def run_shadow(model_key: str = Query(...),
               authorization: str | None = Header(default=None)):
    """Write OUT-OF-SAMPLE predictions for one model. §7.1.

    The only way the `shadow_evaluated` gate can come to pass by an
    operator's hand, and it produces rows strictly after the model's
    training cutoff from the features frozen at each of those moments.
    Idempotent: a second call over the same window writes nothing.
    """
    _auth(authorization)
    from learning import candidates as lcand, replay as lreplay

    got = lreplay.shadow_pass(model_key)
    if got.get("state") == c.UNAVAILABLE:
        raise HTTPException(status_code=400,
                            detail=str(got.get("why") or "could not write"))
    return _doc("a prediction is shadow evidence only when the model was "
                "not fitted on the row and had not seen it",
                shadow=lcand.oos_summary(model_key), **got)


@router.post("/lab/drift")
def run_drift(model_key: str = Query(...),
              authorization: str | None = Header(default=None)):
    """Observe drift for one model. Produces a recommendation, never an act."""
    _auth(authorization)
    from learning import drift as ldrift

    got = ldrift.observe(model_key)
    if not got.get("ok"):
        raise HTTPException(status_code=400,
                            detail=str(got.get("why") or "could not observe"))
    return _doc("RETRAIN_CANDIDATE is a suggestion on a page", **got)


@router.post("/lab/request-review")
def request_review(model_key: str = Query(...), operator: str = Query(...),
                   note: str = Query(default=""),
                   authorization: str | None = Header(default=None)):
    """Put a model in front of a person. Requires every automatic gate."""
    _auth(authorization)
    from learning import promotion as lprom

    return _acted(lprom.request_review(model_key, _who(operator), note),
                  "waiting for an operator. Waiting is not approval, and "
                  "PROMOTION_PENDING expires back to VALIDATED")


@router.post("/lab/approve")
def approve_model(model_key: str = Query(...), operator: str = Query(...),
                  note: str = Query(default=""),
                  stage: str = Query(default=c.ACTIVE_SHADOW),
                  authorization: str | None = Header(default=None)):
    """THE operator's act. The only path to ACTIVE, and only to one stage.

    `MODEL_PROMOTION` gates this route and nothing else: with the flag unset
    the gate still runs and still reports, because knowing a model would
    pass is what an operator needs in order to decide about the flag.
    """
    _auth(authorization)
    from learning import promotion as lprom

    return _acted(lprom.approve(model_key, _who(operator), note, stage=stage),
                  c.STAGE_MEANING[c.ACTIVE_SHADOW])


@router.post("/lab/reject")
def reject_model(model_key: str = Query(...), operator: str = Query(...),
                 note: str = Query(default=""),
                 authorization: str | None = Header(default=None)):
    """A person says no, and it sticks."""
    _auth(authorization)
    from learning import promotion as lprom

    return _acted(lprom.reject(model_key, _who(operator), note),
                  "a rejected model does not come back by being retrained")


@router.post("/lab/retire")
def retire_model(model_key: str = Query(...), operator: str = Query(...),
                 note: str = Query(default=""),
                 authorization: str | None = Header(default=None)):
    """Stand a model down. Nothing is deleted."""
    _auth(authorization)
    from learning import promotion as lprom

    return _acted(lprom.retire(model_key, _who(operator), note),
                  "retired and kept. Every prediction it made stays "
                  "attributed to this version")


@router.post("/lab/rollback")
def rollback_model(model_key: str = Query(...), operator: str = Query(...),
                   note: str = Query(default=""),
                   authorization: str | None = Header(default=None)):
    """Restore a PREVIOUSLY APPROVED model and retire what is active."""
    _auth(authorization)
    from learning import promotion as lprom

    return _acted(lprom.rollback(model_key, _who(operator), note),
                  "a rollback restores something a person already approved. "
                  "Restoring one that was never approved would be a "
                  "promotion with the gate skipped")


@router.post("/lab/step")
def lifecycle_step(target: str | None = Query(default=None),
                   authorization: str | None = Header(default=None)):
    """Run ONE step of the loop by hand. Steps 1 to 10 only.

    `force=True`, so an operator can drive the pipeline with
    `LEARNING_AUTOTRAIN` off: the flag governs whether the WORKER may call
    it, which is a different question from whether a person may.
    """
    _auth(authorization)
    from learning import lifecycle as llife

    return _doc("one step, and the loop stops before the person",
                **llife.advance(force=True, target=target))
