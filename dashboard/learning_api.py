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
        assessed=_total("SELECT COUNT(*) AS n FROM scan_assessments "
                        "WHERE reference_ts >= ?", (since,)),
        average_coverage=_total("SELECT AVG(coverage) AS n FROM "
                                "scan_assessments WHERE reference_ts >= ?",
                                (since,)),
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
        health=lv.health(),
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
