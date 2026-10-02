"""The gate, the operator's hand on it, and the way back. No automation.

This is the file the whole phase is built around, so its rules are stated
once here and enforced in one place each:

1. **`operator` is a required positional argument on every action.** Not a
   keyword with a default, not a field on a dict that might be absent. A
   function that can be called without naming a person is a function a
   worker can call, and the difference between "an operator promoted this"
   and "something promoted this" is the only thing standing between a
   logistic regression and somebody's phone.

2. **`@safe` defaults say NO.** Every wrapper here returns
   `{"ok": False, ...}`, so a crash inside a gate reads as a refusal. The
   opposite arrangement -- an empty dict a caller checks for failures in --
   would turn an exception into an approval, and that is the single worst
   bug this file could contain.

3. **The gate report is copied, not joined.** `learning_promotions.gates`
   holds the evidence as it stood at the moment of the action. Joining would
   mean the record of what somebody approved changed every time the data
   underneath it did, and then nobody approved anything.

4. **ACTIVE_PRODUCTION is refused here, not switched off elsewhere.** There
   is no arrangement of environment variables that reaches it.

What this file does NOT contain is a threshold deciding a model is good
enough. The gates check that the evidence EXISTS and is big enough to read;
whether the evidence is persuasive is the operator's judgement, and a
number invented in this module would be an opinion wearing a constant's
authority.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe
from . import candidates as CA
from . import contract as c
from . import datasets as D
from . import models as M

# Actions recorded in `learning_promotions`. REQUEST is not an approval and
# is kept as its own word for that reason: "who asked" and "who agreed" are
# different questions and a single APPROVE row would answer neither.
A_REQUEST = "REQUEST"
A_APPROVE = "APPROVE"
A_REJECT = "REJECT"
A_RETIRE = "RETIRE"
A_ROLLBACK = "ROLLBACK"
ACTIONS = (A_REQUEST, A_APPROVE, A_REJECT, A_RETIRE, A_ROLLBACK)

NO = {"ok": False, "why": "the promotion layer refused"}


def _now() -> int:
    return int(time.time())


def _operator(name) -> str:
    """A name, or the empty string. The empty string refuses everywhere."""
    return str(name or "").strip()[:80]


# ------------------------------------------------------------- the gates ---

def _evaluations(model_id: int) -> dict:
    rows = engine.query(
        "SELECT split, sample, positives, metrics, split_method "
        "FROM learning_evaluations WHERE model_id = ? LIMIT 20",
        (int(model_id),)) or []
    return {r["split"]: {**dict(r), "metrics": engine.decode(r["metrics"])}
            for r in rows}


def _verdict(passed: bool, measured, name: str) -> dict:
    spec = c.PROMOTION_GATES[name]
    return {"gate": name, "criterion": spec["criterion"],
            "threshold": spec["threshold"], "why": spec["why"],
            "measured": measured,
            "verdict": c.GATE_PASS if passed else c.GATE_FAIL}


# THE SAME SHAPE THE SUCCESS PATH RETURNS, or the page that dereferences
# it blanks. `ModelDetail` reads `failed`, `promotion_enabled` and
# `active_production` off this dict, and the fallback omitted all three --
# so a gate runner that raised did not degrade the gate panel, it took the
# whole page down to an error boundary. A `@safe` default is a contract
# with every caller, not a placeholder.
@safe({"ok": False, "why": "the gate runner raised", "gates": [],
       "passed": 0, "total": 0, "ready_for_review": False,
       "failed": [], "model_key": None, "status": None, "stage": None,
       "dataset_id": None, "promotion_enabled": False,
       "active_production": None})
def gate(model_key: str) -> dict:
    """Run every gate and report criterion, measured value and verdict.

    Iterates `c.PROMOTION_GATES` rather than a list written here, so a gate
    added to the vocabulary cannot be silently skipped by the runner -- the
    failure mode would be a promotion report that looks complete and is
    not, which is the "check that cannot fail" shape wearing a rosette.

    Runs whether or not `MODEL_PROMOTION` is set. Knowing a model WOULD pass
    is not promoting it, and an operator deciding whether to turn the flag
    on needs exactly that.
    """
    model = M.load(str(model_key))
    if not model:
        return {**NO, "why": f"no model {model_key!r}", "gates": [],
                "passed": 0, "total": 0, "ready_for_review": False,
                "failed": [], "model_key": str(model_key), "status": None,
                "stage": None, "dataset_id": None,
                "promotion_enabled": c.promotion_enabled(),
                "active_production": c.active_production_refusal()}
    ds = D.get(int(model["dataset_id"])) if model.get("dataset_id") else None
    evals = _evaluations(int(model["id"]))
    is_class = model.get("target_kind") == c.EVAL_CLASSIFICATION
    out = []

    combined = evals.get(CA.HOLDOUT_SPLIT[c.SPLIT_COMBINED]) or {}
    n_comb = int(combined.get("sample") or 0)
    out.append(_verdict(n_comb >= c.MINIMUM_HOLDOUT, n_comb,
                        "mature_holdout_sample"))
    for method, name in ((c.SPLIT_TIME, "time_holdout"),
                         (c.SPLIT_ENTITY, "entity_holdout"),
                         (c.SPLIT_COMBINED, "combined_holdout")):
        got = evals.get(CA.HOLDOUT_SPLIT[method]) or {}
        n = int(got.get("sample") or 0)
        out.append(_verdict(n >= c.MINIMUM_HOLDOUT,
                            {"sample": n, "state": (got.get("metrics") or {})
                             .get("state")}, name))

    bleed = int((ds or {}).get("entities_both_sides") or 0)
    out.append(_verdict(ds is not None and bleed == 0,
                        bleed if ds else None, "no_entity_bleed"))

    proof = D.verify(int(ds["id"])) if ds else {}
    out.append(_verdict(bool(proof.get("reproducible")),
                        {"rows_match": proof.get("rows_match"),
                         "definition_match": proof.get("definition_match"),
                         "members": proof.get("members_now")},
                        "reproducible"))

    base_key = model.get("baseline_key")
    base = M.load(base_key) if base_key else None
    base_evals = _evaluations(int(base["id"])) if base else {}
    base_ok = bool(base and (base_evals.get(
        CA.HOLDOUT_SPLIT[c.SPLIT_COMBINED]) or {}).get("sample"))
    out.append(_verdict(base_ok, {
        "baseline_key": base_key,
        "baseline_holdout": (base_evals.get(
            CA.HOLDOUT_SPLIT[c.SPLIT_COMBINED]) or {}).get("sample"),
        "same_dataset": bool(base and base.get("dataset_id")
                             == model.get("dataset_id")),
    }, "baseline_documented"))

    # A regression model has no probability to calibrate, so the gate is a
    # PASS with the reason attached rather than a FAIL for a question that
    # does not apply -- and never a silent skip, which would leave the
    # report one gate shorter than the vocabulary.
    cal = ((combined.get("metrics") or {}).get("calibration") or {})
    filled = sum(1 for b in (cal.get("bins") or []) if int(b.get("n") or 0))
    out.append(_verdict(
        (not is_class) or filled > 0,
        {"applies": is_class, "bins_with_rows": filled} if is_class
        else {"applies": False,
              "why": "a regression output has no probability to calibrate"},
        "calibration_measured"))

    # Phase 7.1. This used to count ANY matured prediction for the model,
    # which a model scored on its own training set satisfies -- so the gate
    # read as evidence of generalisation and was evidence of arithmetic.
    # `oos_summary` re-derives every clause rather than trusting the stored
    # label, because a gate that reads a stored verdict cannot fail when the
    # verdict is wrong.
    oos = CA.oos_summary(str(model_key)) or {}
    out.append(_verdict(
        bool(oos.get("passes")),
        {"mature_oos": oos.get("mature_oos", 0),
         "qualifying_oos": oos.get("qualifying_oos", 0),
         "in_sample": oos.get("in_sample", 0),
         "by_state": oos.get("by_state", {}),
         "entities_also_in_training": oos.get("entities_also_in_training"),
         "why": oos.get("why")},
        "shadow_evaluated"))

    coverage = (ds or {}).get("coverage") or {}
    # The NANSEN family is optional and absent by design, so its absence is
    # not a coverage failure. Every other family is one.
    empty = sorted(f for f, v in coverage.items()
                   if f != c.F_NANSEN and not (v or {}).get("total"))
    out.append(_verdict(bool(coverage) and not empty,
                        {"families_absent": empty,
                         "families_seen": len(coverage)},
                        "coverage_acceptable"))

    findings = (ds or {}).get("leakage_findings") or []
    out.append(_verdict(ds is not None and not findings,
                        findings if ds else None, "no_leakage_findings"))

    # Last, always, and never PASS. `approve()` is the only thing that
    # records a person, and it records one on its own row rather than by
    # flipping this.
    spec = c.PROMOTION_GATES["operator_review"]
    out.append({"gate": "operator_review", "criterion": spec["criterion"],
                "threshold": None, "why": spec["why"],
                "measured": {"approved_by": model.get("promoted_by"),
                             "approved_at": model.get("promoted_at")},
                "verdict": (c.GATE_PASS if model.get("promoted_by")
                            else c.GATE_NOT_MEASURED)})

    automatic = [g for g in out if g["gate"] != "operator_review"]
    passed = sum(1 for g in automatic if g["verdict"] == c.GATE_PASS)
    return {
        "ok": True, "model_key": str(model_key), "status": model.get("status"),
        "stage": model.get("stage"), "dataset_id": model.get("dataset_id"),
        "gates": out, "passed": passed, "total": len(automatic),
        "ready_for_review": passed == len(automatic),
        "failed": [g["gate"] for g in automatic
                   if g["verdict"] != c.GATE_PASS],
        "why": ("every automatic gate passed; the model is eligible to be "
                "PUT IN FRONT OF a person, which is not the same as being "
                "approved" if passed == len(automatic)
                else "at least one gate did not pass"),
        "promotion_enabled": c.promotion_enabled(),
        "active_production": c.active_production_refusal(),
    }


# --------------------------------------------------------- the transitions --

def _record(model: dict, action: str, operator: str, note: str,
            to_status: str | None, stage: str | None, report: dict,
            restored: str | None, now: int) -> None:
    engine.execute(
        "INSERT INTO learning_promotions(model_id,model_key,dataset_id,"
        "action,from_status,to_status,stage,operator,note,gates,"
        "gates_passed,gates_total,restored_key,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (int(model["id"]), model["model_key"], model.get("dataset_id"),
         action, model.get("status"), to_status, stage, operator,
         (note or "")[:400], engine.encode(report.get("gates") or []),
         int(report.get("passed") or 0), int(report.get("total") or 0),
         restored, now), write=True)


def _move(model_key: str, to_status: str, *, stage=None, operator: str,
          now: int, promoted: bool = False) -> bool:
    """The ONE write that can set PROMOTION_PENDING or ACTIVE.

    `models.set_status` refuses both words, so this is the only path, and it
    cannot be reached without an operator because every caller above takes
    one positionally and returns before here when it is blank.
    """
    sets = ["status=?", "stage=?", "updated_at=?"]
    args = [to_status, stage, now]
    if promoted:
        sets += ["promoted_at=?", "promoted_by=?"]
        args += [now, operator]
    if to_status == c.RETIRED:
        sets.append("retired_at=?")
        args.append(now)
    args.append(str(model_key))
    engine.execute("UPDATE learning_models SET " + ", ".join(sets)
                   + " WHERE model_key=?", tuple(args), write=True)
    return (engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_models WHERE model_key=? "
        "AND status=?", (str(model_key), to_status), default=0) or 0) > 0


def _legal(was: str, to: str) -> bool:
    return to in c.MODEL_TRANSITIONS.get(was or c.CANDIDATE, ())


@safe({"ok": False, "why": "the review request raised"})
def request_review(model_key: str, operator: str, note: str = "",
                   now: int | None = None) -> dict:
    """Put a model in front of a person. Requires every automatic gate.

    Note what this does NOT do: it does not promote, and PROMOTION_PENDING
    expires back to VALIDATED rather than forward. A queue that ages into an
    approval is a queue nobody has to read.
    """
    now = int(now or _now())
    who = _operator(operator)
    if not who:
        return {**NO, "why": "a review request records who asked, and no "
                             "name was given"}
    model = M.load(str(model_key))
    if not model:
        return {**NO, "why": f"no model {model_key!r}"}
    report = gate(str(model_key))
    if not report.get("ready_for_review"):
        return {**NO, "model_key": str(model_key), "gates": report,
                "why": f"{len(report.get('failed') or [])} gate(s) did not "
                       f"pass: {', '.join(report.get('failed') or [])}"}
    if not _legal(model.get("status"), c.PROMOTION_PENDING):
        return {**NO, "why": f"a model cannot go from {model.get('status')} "
                             f"to {c.PROMOTION_PENDING}"}
    ok = _move(str(model_key), c.PROMOTION_PENDING, operator=who, now=now)
    _record(model, A_REQUEST, who, note, c.PROMOTION_PENDING, None, report,
            None, now)
    return {"ok": ok, "model_key": str(model_key),
            "status": c.PROMOTION_PENDING, "operator": who, "gates": report,
            "why": "waiting for an operator. Waiting is not approval"}


@safe({"ok": False, "why": "the approval raised"})
def approve(model_key: str, operator: str, note: str = "",
            stage: str = c.ACTIVE_SHADOW, now: int | None = None) -> dict:
    """An operator approves a model to ACTIVE, at a stage. The only path.

    Idempotent: approving an already-ACTIVE model at the same stage records
    nothing new and reports the original approval, so a double-clicked
    button does not rewrite who approved what.
    """
    now = int(now or _now())
    who = _operator(operator)
    if not who:
        return {**NO, "why": "an approval records a person, and no name was "
                             "given"}
    if not c.promotion_enabled():
        return {**NO, "why": "MODEL_PROMOTION is not set, so the promotion "
                             "action is closed. The gate still runs and "
                             "still reports; nothing can be approved"}
    if stage != c.ACTIVE_SHADOW:
        return {**NO, "why": c.active_production_refusal(),
                "requested_stage": stage,
                "highest_reachable_stage": c.ACTIVE_SHADOW}
    model = M.load(str(model_key))
    if not model:
        return {**NO, "why": f"no model {model_key!r}"}
    if model.get("status") == c.ACTIVE and model.get("stage") == stage:
        return {"ok": True, "model_key": str(model_key), "status": c.ACTIVE,
                "stage": stage, "already": True,
                "operator": model.get("promoted_by"),
                "approved_at": model.get("promoted_at"),
                "why": "already approved; the original approval stands"}
    report = gate(str(model_key))
    if not report.get("ready_for_review"):
        return {**NO, "model_key": str(model_key), "gates": report,
                "why": f"gate(s) did not pass: "
                       f"{', '.join(report.get('failed') or [])}"}
    if not _legal(model.get("status"), c.ACTIVE):
        return {**NO, "why": f"a model cannot go from {model.get('status')} "
                             f"to {c.ACTIVE}. It must be put in front of a "
                             f"person first"}
    ok = _move(str(model_key), c.ACTIVE, stage=stage, operator=who, now=now,
               promoted=True)
    _record(model, A_APPROVE, who, note, c.ACTIVE, stage, report, None, now)
    return {"ok": ok, "model_key": str(model_key), "status": c.ACTIVE,
            "stage": stage, "operator": who, "approved_at": now,
            "gates": report, "note": (note or "")[:400],
            "why": c.STAGE_MEANING[c.ACTIVE_SHADOW]}


@safe({"ok": False, "why": "the rejection raised"})
def reject(model_key: str, operator: str, note: str = "",
           now: int | None = None) -> dict:
    """A person says no, and it sticks. REJECTED leads nowhere."""
    now = int(now or _now())
    who = _operator(operator)
    if not who:
        return {**NO, "why": "a rejection records a person, and no name was "
                             "given"}
    model = M.load(str(model_key))
    if not model:
        return {**NO, "why": f"no model {model_key!r}"}
    if model.get("status") == c.REJECTED:
        return {"ok": True, "model_key": str(model_key),
                "status": c.REJECTED, "already": True,
                "why": "already rejected, and a rejection does not expire"}
    if not _legal(model.get("status"), c.REJECTED):
        return {**NO, "why": f"a model cannot go from {model.get('status')} "
                             f"to {c.REJECTED}"}
    ok = _move(str(model_key), c.REJECTED, operator=who, now=now)
    _record(model, A_REJECT, who, note, c.REJECTED, None, {}, None, now)
    return {"ok": ok, "model_key": str(model_key), "status": c.REJECTED,
            "operator": who,
            "why": "a rejected model does not come back by being retrained. "
                   "A new candidate is a new model with its own lineage"}


@safe({"ok": False, "why": "the retirement raised"})
def retire(model_key: str, operator: str, note: str = "",
           now: int | None = None) -> dict:
    """Stand a model down. Its predictions stay attributed to it for ever."""
    now = int(now or _now())
    who = _operator(operator)
    if not who:
        return {**NO, "why": "a retirement records a person, and no name "
                             "was given"}
    model = M.load(str(model_key))
    if not model:
        return {**NO, "why": f"no model {model_key!r}"}
    if model.get("status") == c.RETIRED:
        return {"ok": True, "model_key": str(model_key), "status": c.RETIRED,
                "already": True, "why": "already retired"}
    if not _legal(model.get("status"), c.RETIRED):
        return {**NO, "why": f"a model cannot go from {model.get('status')} "
                             f"to {c.RETIRED}"}
    ok = _move(str(model_key), c.RETIRED, operator=who, now=now)
    _record(model, A_RETIRE, who, note, c.RETIRED, None, {}, None, now)
    return {"ok": ok, "model_key": str(model_key), "status": c.RETIRED,
            "operator": who,
            "why": "retired and kept. Nothing is deleted, and every "
                   "prediction it made stays attributed to this version"}


@safe({"ok": False, "why": "the rollback raised"})
def rollback(to_model_key: str, operator: str, note: str = "",
             now: int | None = None) -> dict:
    """Retire whatever is ACTIVE and put a previously approved model back.

    `to_model_key` must have been approved before. Restoring a model that
    was never approved would not be a rollback, it would be a promotion
    with the gate skipped -- which is the failure this whole file exists to
    make impossible, arriving through the door marked "emergency".
    """
    now = int(now or _now())
    who = _operator(operator)
    if not who:
        return {**NO, "why": "a rollback records a person, and no name was "
                             "given"}
    target = M.load(str(to_model_key))
    if not target:
        return {**NO, "why": f"no model {to_model_key!r}"}
    approved_before = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_promotions WHERE model_key=? "
        "AND action=?", (str(to_model_key), A_APPROVE), default=0) or 0
    if not approved_before:
        return {**NO, "why": "that model has never been approved, so "
                             "restoring it would be a promotion with the "
                             "gate skipped rather than a rollback"}

    retired = []
    for row in M.at_stage():
        if row["model_key"] == str(to_model_key):
            continue
        if row.get("target") != target.get("target"):
            continue
        _move(row["model_key"], c.RETIRED, operator=who, now=now)
        _record(row, A_RETIRE, who, f"rolled back to {to_model_key}",
                c.RETIRED, None, {}, str(to_model_key), now)
        retired.append(row["model_key"])

    ok = True
    if target.get("status") != c.ACTIVE:
        # RETIRED leads nowhere in the transition table, deliberately, so a
        # restore is its own write rather than a status move -- and it is
        # legal here only because this model already carries an approval.
        ok = _move(str(to_model_key), c.ACTIVE, stage=c.ACTIVE_SHADOW,
                   operator=who, now=now, promoted=True)
    _record(target, A_ROLLBACK, who, note, c.ACTIVE, c.ACTIVE_SHADOW, {},
            str(to_model_key), now)
    return {"ok": ok, "restored": str(to_model_key), "retired": retired,
            "operator": who, "stage": c.ACTIVE_SHADOW,
            "why": "every version is preserved and every prediction stays "
                   "attributed to the model that made it"}


# ---------------------------------------------------------- reading it all --

@safe([])
def queue(limit: int = 50) -> list:
    rows = engine.query(
        "SELECT m.*, d.population, d.member_n FROM learning_models m "
        "LEFT JOIN learning_datasets d ON d.id = m.dataset_id "
        "WHERE m.status = ? ORDER BY m.updated_at DESC LIMIT ?",
        (c.PROMOTION_PENDING, int(limit))) or []
    return [{k: v for k, v in dict(r).items()
             if k not in ("params", "features_used")} for r in rows]


@safe([])
def eligible(limit: int = 25) -> list:
    """VALIDATED models whose every automatic gate passes. NOT pending.

    The distinction is the whole of §22's step 10. A model can be eligible
    without anybody having asked for it to be reviewed, and PROMOTION_PENDING
    means somebody asked. Writing the status automatically would collapse
    "the numbers are good" into "a person wants this", and the queue would
    fill with requests nobody made.

    Computed on demand rather than stored, so a model that stops passing --
    because its dataset stopped hashing, say -- stops being listed the
    moment it stops, rather than when something remembers to recheck.
    """
    rows = engine.query(
        "SELECT model_key, target, horizon, version, kind, dataset_id, "
        "stage, status FROM learning_models WHERE status = ? "
        "AND dataset_id IS NOT NULL ORDER BY updated_at DESC LIMIT ?",
        (c.VALIDATED, int(limit) * 4)) or []
    # ONE VERIFICATION PER DATASET, for the length of this call.
    #
    # `gate()` reads and hashes every member row of the model's dataset,
    # and this runs it for up to `limit * 4` candidates on two routes that
    # poll every sixty seconds. Candidates share datasets, so most of that
    # hashing was the same work repeated inside one request.
    #
    # Scoped to the call and NOT to a TTL: a cache that outlives the
    # request would make `verify` blind to a member table changing under a
    # frozen dataset, which is the one thing it exists to notice. Within a
    # single request there is nothing for it to miss.
    seen: dict = {}
    real_verify = D.verify

    def once(dataset_id):
        key = int(dataset_id)
        if key not in seen:
            seen[key] = real_verify(key)
        return dict(seen[key])

    D.verify = once
    try:
        return _eligible_rows(rows, limit)
    finally:
        D.verify = real_verify


def _eligible_rows(rows: list, limit: int) -> list:
    out = []
    for r in rows:
        if len(out) >= int(limit):
            break
        report = gate(r["model_key"])
        if not report.get("ready_for_review"):
            continue
        out.append({**dict(r), "gates_passed": report.get("passed"),
                    "gates_total": report.get("total"),
                    "eligible": True,
                    "why": "every automatic gate passes. Nothing has been "
                           "requested and nothing has been approved"})
    return out


@safe([])
def history(model_key: str | None = None, limit: int = 100) -> list:
    # `id DESC` after the timestamp, and it is not decoration. A rollback
    # writes the RETIRE of the outgoing model and its own ROLLBACK row in
    # the same second, so ordering on `created_at` alone leaves the two in
    # whatever order the backend feels like -- and "what happened last" is
    # the question this table exists to answer.
    if model_key:
        rows = engine.query(
            "SELECT * FROM learning_promotions WHERE model_key = ? "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (str(model_key), int(limit))) or []
    else:
        rows = engine.query(
            "SELECT * FROM learning_promotions ORDER BY created_at DESC, "
            "id DESC LIMIT ?", (int(limit),)) or []
    return [{**dict(r), "gates": engine.decode(r.get("gates"))} for r in rows]


@safe({})
def lineage(model_key: str) -> dict:
    """MODEL to DATASET to FEATURES to SPLITS to EVALUATIONS to OUTCOMES.

    One document answering "why does this model exist". Assembled rather
    than joined into a single row because each link has its own sample, and
    a flattened row would carry one denominator for six numbers.
    """
    model = M.load(str(model_key))
    if not model:
        return {"ok": False, "why": f"no model {model_key!r}"}
    ds = D.get(int(model["dataset_id"])) if model.get("dataset_id") else None
    evals = _evaluations(int(model["id"]))
    preds = engine.one(
        "SELECT COUNT(*) AS n, MIN(reference_ts) AS first_ts, "
        "MAX(reference_ts) AS last_ts, SUM(CASE WHEN outcome_maturity = ? "
        "THEN 1 ELSE 0 END) AS matured FROM learning_predictions "
        "WHERE model_id = ?", (c.MATURE, int(model["id"]))) or {}
    replays = engine.query(
        "SELECT replay_key, grouped_by, window_from, window_to, sample, "
        "matured, skipped_trained, state "
        "FROM learning_replays WHERE model_key = ? ORDER BY created_at DESC "
        "LIMIT 10", (str(model_key),)) or []
    drift = engine.query(
        "SELECT kind, subject, state, delta_pct, recent_sample, observed_at "
        "FROM learning_drift WHERE model_key = ? ORDER BY observed_at DESC "
        "LIMIT 10", (str(model_key),)) or []
    return {
        "ok": True,
        "model": {k: v for k, v in model.items()
                  if k not in ("params", "features_used")},
        "feature_schema_version": model.get("feature_version"),
        "features": len(model.get("features_used") or []),
        "algorithm": model.get("algorithm"),
        "seed": model.get("seed"), "seed_note": CA.SEED_NOTE,
        "hyperparams": engine.decode(model.get("hyperparams")),
        "dataset": ds,
        "dataset_verified": D.verify(int(ds["id"])) if ds else None,
        "baseline_key": model.get("baseline_key"),
        "evaluations": evals,
        "shadow": {"predictions": int(preds.get("n") or 0),
                   "matured": int(preds.get("matured") or 0),
                   "from": preds.get("first_ts"), "to": preds.get("last_ts"),
                   **{k: v for k, v in (CA.oos_summary(str(model_key)) or {})
                      .items()
                      if k in ("in_sample", "oos", "qualifying_oos",
                               "mature_oos", "by_state", "passes",
                               "entities_also_in_training", "why",
                               "state_meaning")}},
        "replays": [dict(r) for r in replays],
        "drift": [dict(r) for r in drift],
        "promotions": history(str(model_key), limit=20),
        "stage_meaning": c.STAGE_MEANING,
        "no_alert_path": c.no_alert_path(),
    }


@safe({})
def shadow_health() -> dict:
    """§13. Four counts, each one served by `ix_lpred_oos`.

    `promotion_eligible_oos` is the only one that decides anything, and it
    is the number of MODELS with qualifying evidence rather than the number
    of rows -- a thousand matured predictions about one model is one model
    that could be reviewed.
    """
    by_state = {r["oos_state"] or "UNLABELLED": int(r["n"]) for r in
                engine.query("SELECT oos_state, COUNT(*) AS n FROM "
                             "learning_predictions GROUP BY oos_state") or []}
    eligible = engine.scalar(
        "SELECT COUNT(DISTINCT p.model_id) AS n FROM learning_predictions p "
        "JOIN learning_models m ON m.id = p.model_id "
        "WHERE p.oos_state = ? AND p.outcome_maturity = ? "
        "AND p.outcome_value IS NOT NULL AND p.dataset_id = m.dataset_id "
        "AND p.reference_ts > m.training_cutoff",
        (c.OOS, c.MATURE), default=0) or 0
    mature_oos = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_predictions WHERE oos_state = ? "
        "AND outcome_maturity = ? AND outcome_value IS NOT NULL",
        (c.OOS, c.MATURE), default=0) or 0
    return {
        "in_sample": sum(n for st, n in by_state.items() if st != c.OOS),
        "oos": int(by_state.get(c.OOS) or 0),
        "mature_oos": int(mature_oos),
        "promotion_eligible_oos": int(eligible),
        "by_state": by_state,
        "why": ("a prediction counts as shadow evidence only when the model "
                "was not fitted on it and had not seen it. Unlabelled rows "
                "were written before that could be established and are "
                "never counted"),
    }


@safe({})
def health() -> dict:
    by_stage = {r["stage"]: r["n"] for r in engine.query(
        "SELECT stage, COUNT(*) AS n FROM learning_models WHERE status = ? "
        "GROUP BY stage", (c.ACTIVE,)) or []}
    return {
        "promotion_enabled": c.promotion_enabled(),
        "promotion_pending": engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_models WHERE status = ?",
            (c.PROMOTION_PENDING,), default=0) or 0,
        "active_shadow": int(by_stage.get(c.ACTIVE_SHADOW) or 0),
        "active_production": int(by_stage.get(c.ACTIVE_PRODUCTION) or 0),
        "approvals": engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_promotions WHERE action = ?",
            (A_APPROVE,), default=0) or 0,
        "active_production_reachable": c.active_production_enabled(),
        "shadow": shadow_health(),
        "why": c.active_production_refusal(),
    }
