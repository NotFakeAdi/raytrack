"""Assemble, fit, evaluate, and log what the model said. Shadow only.

The order is the argument. Examples are built and frozen; outcomes fill in as
horizons close; the split is fixed by a hash decided before any outcome was
known; and only then is anything fitted. Nothing in this file can reach back
and change an example, and nothing downstream of it can reach an alert.

**A refusal is an outcome of this module, not an error.** Most of the time
there is not enough matured, eligible data to fit anything, and the right
result is a registry row saying so with the numbers attached. A layer that
silently skipped would look identical to one that was never run.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe
from . import contract as c
from . import dataset
from . import evaluation as ev
from . import models as M


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------ assembling ---


@safe({"rows": []})
def assemble(target: str, *, version: int | None = None,
             limit: int = 20000) -> dict:
    """Every eligible example with a MATURED outcome for this target.

    Three filters, and each one is a population decision worth naming:
    ELIGIBLE (describable at T0), a split assigned, and an outcome whose
    maturity is MATURE. The third is the one that bites: an example whose
    24h outcome is UNAVAILABLE is real data about coverage and cannot be a
    training row, because there is no label to fit to.
    """
    spec = M.TARGETS.get(target)
    if not spec:
        return {"rows": [], "why": f"{target!r} is not a target this layer defines"}
    v = int(version or c.DATASET_VERSION)

    rows = engine.query(
        "SELECT e.id, e.chain, e.entity_id, e.entity_type, e.reference_ts, "
        "e.split, e.origin, e.data_state, o.value AS outcome, "
        "o.maturity, o.data_state AS outcome_state, o.samples "
        "FROM learning_examples e JOIN learning_outcomes o "
        "ON o.example_id = e.id AND o.metric = ? AND o.horizon = ? "
        "WHERE e.dataset_version = ? AND e.eligibility = ? "
        "AND e.split IS NOT NULL AND o.maturity = ? AND o.value IS NOT NULL "
        "ORDER BY e.reference_ts ASC LIMIT ?",
        (spec["metric"], spec["horizon"], v, c.ELIGIBLE, c.MATURE,
         int(limit))) or []

    # What the filters removed, so "we have 40 rows" can be read against
    # "out of how many". A dataset that reports only its survivors is a
    # dataset whose coverage nobody can question.
    total = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_examples WHERE dataset_version=?",
        (v,), default=0) or 0
    eligible = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_examples WHERE dataset_version=? "
        "AND eligibility=?", (v, c.ELIGIBLE), default=0) or 0
    by_maturity = {r["maturity"]: r["n"] for r in engine.query(
        "SELECT o.maturity, COUNT(*) AS n FROM learning_outcomes o "
        "JOIN learning_examples e ON e.id=o.example_id "
        "WHERE o.metric=? AND o.horizon=? AND e.dataset_version=? "
        "GROUP BY o.maturity",
        (spec["metric"], spec["horizon"], v)) or []}

    built = []
    for r in rows:
        fams = dataset.features_for(r["id"])
        vals, flags = M.vector(fams)
        built.append({
            "id": r["id"], "chain": r["chain"], "entity_id": r["entity_id"],
            "reference_ts": r["reference_ts"], "split": r["split"],
            "origin": r["origin"], "outcome": float(r["outcome"]),
            "vec": (vals, flags),
        })
    return {
        "rows": built, "target": target, "spec": spec,
        "population": {
            "examples_in_dataset": total, "eligible": eligible,
            "with_a_matured_outcome": len(built),
            "outcome_maturity": by_maturity,
            "why_fewer": (
                "an example is usable only when it was describable at T0, "
                "has a split assigned, and its horizon actually closed with "
                "a reading. The rest are coverage, not failures"),
        },
    }


def label_of(spec: dict, value: float) -> float:
    """The target, from the outcome. One place, so two callers cannot differ."""
    rule = spec.get("positive_when") or "> 0"
    if rule == "== 1":
        return 1.0 if value >= 0.5 else 0.0
    if rule == "== 0":
        return 1.0 if value < 0.5 else 0.0
    return 1.0 if value > 0 else 0.0


# ---------------------------------------------------------------- fitting --

@safe({})
def train(target: str, *, kind: str = "logistic",
          method: str = c.SPLIT_COMBINED, version: int = 1,
          now: int | None = None) -> dict:
    """Fit one baseline, or record why it was refused. Never both.

    Always registers a row. A model that could not be fitted for want of
    data is the most likely outcome in this layer's first months, and it has
    to be visible on the page rather than inferred from an absence.
    """
    now = now or _now()
    got = assemble(target, version=version)
    spec = got.get("spec") or {}
    rows = got.get("rows") or []
    if not spec:
        return {"state": c.INSUFFICIENT_DATA, "why": got.get("why")}

    is_class = spec["kind"] == c.EVAL_CLASSIFICATION
    train_rows = [r for r in rows if r["split"] == c.TRAIN]
    val_rows = [r for r in rows if r["split"] == c.VALIDATION]
    hold_rows = [r for r in rows if r["split"] == c.HOLDOUT]

    ys = [label_of(spec, r["outcome"]) if is_class else r["outcome"]
          for r in train_rows]
    positives = sum(1 for y in ys if is_class and y >= 0.5)
    base_rate = (sum(ys) / len(ys)) if (ys and is_class) else None

    ok, why = c.enough_to_train(len(train_rows), len(val_rows),
                                len(hold_rows),
                                positives if is_class else c.MINIMUM_POSITIVE)
    if not ok:
        row = M.register(
            name=kind, kind=kind, target=target, horizon=spec["horizon"],
            split_method=method, train_n=len(train_rows),
            validation_n=len(val_rows), holdout_n=len(hold_rows),
            positive_n=positives, base_rate=base_rate,
            features_used=M.feature_names(), params={},
            refused_why=why, status=c.CANDIDATE, training_cutoff=now,
            version=version)
        return {"state": c.INSUFFICIENT_DATA, "why": why,
                "model_key": (row or {}).get("model_key"),
                "population": got["population"],
                "train_n": len(train_rows), "validation_n": len(val_rows),
                "holdout_n": len(hold_rows), "positives": positives}

    fills = M.fills_from([r["vec"] for r in train_rows])
    raw_train = [M.interleave(r["vec"][0], r["vec"][1], fills)
                 for r in train_rows]
    std = M.Standardiser(raw_train)
    X = [std.apply(r) for r in raw_train]

    if kind == "base_rate":
        params = {"rate": base_rate if is_class
                  else (sum(ys) / len(ys) if ys else 0.0)}
    elif is_class:
        params = M.fit_logistic(X, ys)
    else:
        params = M.fit_linear(X, ys)
    params["fills"] = fills
    params["standardiser"] = std.as_dict()

    row = M.register(
        name=kind, kind=kind, target=target, horizon=spec["horizon"],
        split_method=method, train_n=len(train_rows),
        validation_n=len(val_rows), holdout_n=len(hold_rows),
        positive_n=positives, base_rate=base_rate,
        features_used=M.feature_names(), params=params,
        status=c.SHADOW, training_cutoff=max(
            (r["reference_ts"] for r in train_rows), default=now),
        version=version)
    if not row:
        return {"state": c.UNAVAILABLE, "why": "the registry refused the write"}

    out = {"state": c.AVAILABLE, "model_key": row["model_key"],
           "model_id": row["id"], "train_n": len(train_rows),
           "validation_n": len(val_rows), "holdout_n": len(hold_rows),
           "positives": positives, "base_rate": base_rate,
           "population": got["population"], "evaluations": {}}

    for split_name, subset in ((c.TRAIN, train_rows), (c.VALIDATION, val_rows),
                               (c.HOLDOUT, hold_rows)):
        got_eval = evaluate(row, spec, subset, split_name, method, now)
        out["evaluations"][split_name] = {
            k: v for k, v in (got_eval or {}).items()
            if k in ("sample", "positives", "base_rate", "roc_auc", "pr_auc",
                     "f1", "precision", "recall", "mae", "rmse", "r2",
                     "spearman", "state")}
    return out

def _predict_all(model_row: dict, spec: dict, subset: list) -> list:
    params = engine.decode(model_row.get("params")) if isinstance(
        model_row.get("params"), str) else (model_row.get("params") or {})
    fills = params.get("fills") or []
    stats = params.get("standardiser") or {}
    mean, sd = stats.get("mean") or [], stats.get("sd") or []
    _fit, predict = M.KINDS.get(model_row.get("kind") or "logistic",
                                (None, M.predict_rate))
    out = []
    for r in subset:
        raw = M.interleave(r["vec"][0], r["vec"][1], fills)
        row = [(x - m) / s for x, m, s in zip(raw, mean, sd)] if mean else raw
        out.append(predict(params, row))
    return out

@safe({})
def evaluate(model_row: dict, spec: dict, subset: list, split_name: str,
             method: str, now: int) -> dict:
    """Measure one model on one split, and store the metrics with the sample."""
    is_class = spec["kind"] == c.EVAL_CLASSIFICATION
    if not subset:
        got = {"sample": 0, "state": c.INSUFFICIENT_DATA,
               "why": f"no example landed in {split_name}"}
    else:
        preds = _predict_all(model_row, spec, subset)
        if is_class:
            labels = [label_of(spec, r["outcome"]) for r in subset]
            got = ev.classification(labels, preds)
        else:
            got = ev.regression([r["outcome"] for r in subset], preds)

    entity_isolated = method != c.SPLIT_TIME
    ctx = ev.context(
        horizon=spec["horizon"],
        population=("examples this bot chose to observe, not the market"),
        split_method=method, entity_isolated=entity_isolated,
        maturity=c.MATURE,
        coverage={"origins": sorted({r["origin"] for r in subset}),
                  "entities": len({(r["chain"], r["entity_id"])
                                   for r in subset})})
    engine.execute(
        "INSERT INTO learning_evaluations(model_id,model_key,split,horizon,"
        "target_kind,sample,positives,excluded,metrics,coverage,split_method,"
        "entity_split,evaluated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (model_id, split, horizon) DO UPDATE SET "
        "sample=excluded.sample, positives=excluded.positives, "
        "metrics=excluded.metrics, coverage=excluded.coverage, "
        "evaluated_at=excluded.evaluated_at",
        (model_row["id"], model_row["model_key"], split_name, spec["horizon"],
         spec["kind"], int(got.get("sample") or 0),
         int(got.get("positives") or 0), int(got.get("excluded") or 0),
         engine.encode(got), engine.encode(ctx), method,
         1 if entity_isolated else 0, now), write=True)
    return got

# ------------------------------------------------------ shadow predictions --

@safe({"written": 0})
def shadow_predict(model_key: str, *, limit: int = 500,
                   now: int | None = None) -> dict:
    """Write what the model says, into a table nothing reads back.

    One row per (model, example), enforced by a unique key, so a second run
    over the same examples writes nothing new rather than inflating the log.
    The prediction is stored WITHOUT its outcome; the outcome is stamped on
    later by `settle()`, from the outcome table. Writing both at once would
    let a model be scored against a number fetched in the same breath as the
    prediction, which is the shape of every accidentally-perfect backtest.
    """
    now = now or _now()
    model = M.load(model_key)
    if not model:
        return {"written": 0, "why": f"no model called {model_key!r}"}
    if model.get("status") not in (c.SHADOW, c.VALIDATED):
        return {"written": 0,
                "why": f"a {model.get('status')} model does not predict; "
                       f"only one that was actually fitted does"}
    # A REFUSED model is registered too -- with its numbers and no
    # parameters -- so that "we did not have enough data" is visible rather
    # than inferred from an absence. Asking one to predict raised a KeyError
    # deep in the arithmetic, which is the wrong shape of failure for a
    # perfectly ordinary state.
    if model.get("refused_why") or not (model.get("params") or {}):
        return {"written": 0,
                "why": model.get("refused_why")
                or "this model has no fitted parameters"}
    spec = M.TARGETS.get(model["target"]) or {}
    if not spec:
        return {"written": 0, "why": "the model names an unknown target"}

    # Phase 7.1: this path predicts over whatever `assemble` returns --
    # every eligible, matured example with a split, TRAIN ROWS INCLUDED. It
    # is left alone, because it is the phase 4 behaviour and a log of what a
    # model says about rows it knows is not harmful. What changed is that
    # every row it writes is now LABELLED, so "shadow evaluated" can no
    # longer be satisfied by a model scored on its own training set.
    # `replay.shadow_pass` is the pass that writes genuine OOS rows.
    from . import candidates as _cand

    idx = _cand.oos_index(model_key) or {}
    got = assemble(model["target"], version=model.get("dataset_version"))
    # Already predicted, read once. `engine.execute` returns True for a
    # statement that RAN, and an ON CONFLICT DO NOTHING runs perfectly while
    # writing nothing -- so counting successful statements reported a second
    # pass as having written five hundred rows it did not write. The same
    # trap as the refused event write in phase 2, in a different table.
    done = {r["example_id"] for r in (engine.query(
        "SELECT example_id FROM learning_predictions WHERE model_id=?",
        (model["id"],)) or [])}
    subset = [r for r in (got.get("rows") or []) if r["id"] not in done]
    subset = subset[:int(limit)]
    if not subset:
        return {"written": 0, "already": len(done),
                "why": "nothing eligible and matured left to predict"}
    preds = _predict_all(model, spec, subset)

    n = 0
    for r, p in zip(subset, preds):
        prob = p if spec["kind"] == c.EVAL_CLASSIFICATION else None
        state = _cand.classify_one(
            (idx.get("members") or {}).get(int(r["id"])),
            int(r["reference_ts"] or 0), idx.get("cutoff") or 0,
            idx.get("method") or c.SPLIT_COMBINED)
        ok = engine.execute(
            "INSERT INTO learning_predictions(model_id,example_id,model_key,"
            "target,horizon,reference_ts,prediction,probability,band,"
            "feature_version,dataset_version,split,predicted_at,evaluation,"
            "oos_state,dataset_id,training_cutoff) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (model_id, example_id) DO NOTHING",
            (model["id"], r["id"], model["model_key"], model["target"],
             spec["horizon"], r["reference_ts"], p, prob, _band(prob),
             model["feature_version"], model["dataset_version"], r["split"],
             now, "PENDING", state, idx.get("dataset_id"),
             idx.get("cutoff") or None), write=True)
        n += 1 if ok else 0
    return {"written": n, "model_key": model_key, "considered": len(subset),
            "already": len(done)}

def _band(prob):
    """A word for a probability, so a page never has to invent one."""
    if prob is None:
        return None
    if prob >= 0.75:
        return "HIGH"
    if prob >= 0.5:
        return "ABOVE_EVEN"
    if prob >= 0.25:
        return "BELOW_EVEN"
    return "LOW"

@safe({"settled": 0})
def settle(limit: int = 500, now: int | None = None) -> dict:
    """Join each pending prediction to the outcome that eventually arrived.

    Separate pass, separate row, separate timestamp. A prediction whose
    outcome was written in the same statement could not be told apart from a
    prediction made after the fact.
    """
    now = now or _now()
    rows = engine.query(
        "SELECT p.id, p.example_id, p.target, p.horizon, p.probability, "
        "p.prediction, o.value, o.maturity FROM learning_predictions p "
        "JOIN learning_models m ON m.id = p.model_id "
        "LEFT JOIN learning_outcomes o ON o.example_id = p.example_id "
        "AND o.horizon = p.horizon "
        "WHERE p.evaluation = ? ORDER BY p.id ASC LIMIT ?",
        ("PENDING", int(limit))) or []
    m = {"settled": 0, "waiting": 0, "unmeasurable": 0, "read": len(rows)}
    for r in rows:
        maturity = r.get("maturity")
        if maturity == c.M_NOT_MATURE or maturity is None:
            m["waiting"] += 1
            continue
        if r.get("value") is None:
            engine.execute(
                "UPDATE learning_predictions SET outcome_maturity=?, "
                "evaluated_at=?, evaluation=? WHERE id=?",
                (maturity, now, "UNMEASURABLE", r["id"]), write=True)
            m["unmeasurable"] += 1
            continue
        engine.execute(
            "UPDATE learning_predictions SET outcome_value=?, "
            "outcome_maturity=?, evaluated_at=?, evaluation=? WHERE id=?",
            (r["value"], maturity, now, "MEASURED", r["id"]), write=True)
        m["settled"] += 1
    return m

@safe({})
def status() -> dict:
    """What the models and the prediction log look like, for the page."""
    by_status = {r["status"]: r["n"] for r in engine.query(
        "SELECT status, COUNT(*) AS n FROM learning_models GROUP BY status")
        or []}
    by_eval = {r["evaluation"]: r["n"] for r in engine.query(
        "SELECT evaluation, COUNT(*) AS n FROM learning_predictions "
        "GROUP BY evaluation") or []}
    return {
        "models": by_status,
        "active": 0,
        # WHAT ACTIVE MEANS HERE, rather than a claim that it does not
        # exist. It does: `ModelDetail` carries a button that promotes a
        # model, and the confirmation beside it reads "the model becomes
        # ACTIVE at the ACTIVE_SHADOW stage". So the page was printing
        # "there is no ACTIVE status in this layer" a few hundred pixels
        # from a control that produces one. The true and useful sentence
        # is the one about what an ACTIVE model does -- which is nothing
        # to any alert, and that is the reassurance this note is for.
        "no_active_state": (
            "ACTIVE here means ACTIVE_SHADOW: a person approved the model "
            "and it runs beside the live path without changing it. No "
            "alert reads a prediction from this layer"),
        "promotion_rule": c.PROMOTION_RULE,
        "predictions": by_eval,
        "targets": {k: v["asks"] for k, v in M.TARGETS.items()},
        "state": c.AVAILABLE if by_status else c.INSUFFICIENT_DATA,
    }
