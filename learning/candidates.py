"""Fit a candidate from a FROZEN dataset, and measure it three ways.

The difference between this and `learning/training.py` is one word in the
input: `training.train` takes a target and runs a query; this takes a
`dataset_id` and reads a table. Everything downstream follows from that.

- **Reproducible.** The rows are frozen, the fitters were already
  deterministic (`fit_logistic` initialises at zero, does not shuffle and
  has no seed to set), and the lineage records which dataset, which feature
  schema, which hyperparameters and which release produced the weights. The
  claim "the same dataset version reproduces the same model" is therefore
  checkable rather than hoped for, and `datasets.verify` is what checks it.
- **Measured three ways, not one.** A candidate is evaluated on the TIME
  holdout, the ENTITY holdout and the COMBINED holdout, because they answer
  three different questions and the easy one is the one a reader quotes. All
  three assignments were frozen with the dataset, so this is not three
  splits of three different populations.
- **Never alone.** A comparator is fitted on the same dataset, the same
  rows, the same splits, and measured with the same code. A number with
  nothing to be better than is not a result.

Nothing here promotes anything. A fitted candidate is CANDIDATE; a measured
one is SHADOW or VALIDATED; the two statuses a person owns are refused by
`models.set_status` and written only by `learning/promotion.py`.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe
from . import contract as c
from . import datasets as D
from . import models as M
from . import training

# The version of this trainer. Part of the lineage: the same dataset fitted
# by a different trainer is a different experiment, whatever the weights say.
CODE_VERSION = 1

# There is no randomness to seed. Recorded anyway, and recorded as the fact
# it is: a reader asking "what seed was this?" deserves an answer that says
# the question does not apply here rather than a zero that looks like a
# choice somebody made.
SEED = 0
SEED_NOTE = ("the fitters are full-batch gradient descent initialised at "
             "zero with no shuffling, so there is no stochasticity for a "
             "seed to pin. The column records that, not a choice")

# How many member ids go into one IN (...) . Chunked because a dataset can be
# twenty thousand rows and neither backend wants that many placeholders.
FEATURE_CHUNK = 400

# Which algorithm answers which kind of target, and nothing else may be
# passed in. A `kind` coming from a route and going straight into `KINDS`
# would be a caller choosing the model class.
KIND_FOR = {
    c.EVAL_CLASSIFICATION: "logistic",
    c.EVAL_REGRESSION: "linear",
}
BASELINE_KIND = "base_rate"


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------- the rows ----

@safe({})
def _features_for_many(example_ids: list) -> dict:
    """Every feature family for a list of examples, in chunked queries.

    `dataset.features_for` is one query per example, which is correct for
    the one-at-a-time paths that call it and is twenty thousand queries
    here. Capping the dataset instead would have been the other option and
    the wrong one: a model fitted to five thousand of a dataset's twenty
    thousand rows is not a model of that dataset, however clearly the cap
    is reported.
    """
    out: dict = {}
    ids = [int(i) for i in example_ids]
    for i in range(0, len(ids), FEATURE_CHUNK):
        chunk = ids[i:i + FEATURE_CHUNK]
        marks = ",".join(["?"] * len(chunk))
        rows = engine.query(
            f"SELECT example_id, family, payload, data_state, coverage, "
            f"sample FROM learning_features WHERE example_id IN ({marks}) "
            f"AND feature_version = ?",
            tuple(chunk) + (c.FEATURE_SCHEMA_VERSION,)) or []
        for r in rows:
            out.setdefault(int(r["example_id"]), {})[r["family"]] = {
                "payload": engine.decode(r.get("payload")) or {},
                "data_state": r.get("data_state"),
                "coverage": r.get("coverage"), "sample": r.get("sample"),
            }
    return out


@safe({"rows": []})
def rows_of(dataset_id: int) -> dict:
    """The frozen members, with their feature vectors and all three splits."""
    members = D.members(int(dataset_id), method=c.SPLIT_COMBINED)
    if not members:
        return {"rows": [], "why": "the dataset has no frozen members"}
    feats = _features_for_many([m["example_id"] for m in members])
    built = []
    for m in members:
        fams = feats.get(int(m["example_id"])) or {}
        vals, flags = M.vector(fams)
        built.append({
            "id": int(m["example_id"]), "chain": m["chain"],
            "entity_id": m["entity_id"], "origin": m.get("origin"),
            "reference_ts": int(m["reference_ts"] or 0),
            "outcome": float(m["outcome_value"] or 0.0),
            "label": float(m["label"] or 0.0),
            "split_time": m.get("split_time"),
            "split_entity": m.get("split_entity"),
            "split_combined": m.get("split_combined"),
            "vec": (vals, flags),
        })
    return {"rows": built,
            "families_found": sum(1 for f in feats.values() if f)}


def _subset(rows: list, method: str, split: str) -> list:
    col = {c.SPLIT_TIME: "split_time", c.SPLIT_ENTITY: "split_entity",
           c.SPLIT_COMBINED: "split_combined"}[method]
    return [r for r in rows if r.get(col) == split]


# ------------------------------------------------------------ the fitting --

def _fit(kind: str, X: list, ys: list, is_class: bool, base_rate):
    if kind == BASELINE_KIND:
        return {"rate": base_rate if is_class
                else (sum(ys) / len(ys) if ys else 0.0)}
    if is_class:
        return M.fit_logistic(X, ys)
    return M.fit_linear(X, ys)


@safe({"state": "UNAVAILABLE", "why": "the trainer raised"})
def train_candidate(dataset_id: int, *, kind: str | None = None,
                    now: int | None = None, baseline: bool = True) -> dict:
    """Fit one candidate from one frozen dataset. Always records the attempt.

    Refuses, loudly and with the numbers, when the dataset is NOT_READY or
    has stopped hashing to its own members. Both refusals are more likely
    than a fit in this layer's first months, and a refusal that left no row
    would look exactly like a model nobody tried to build.
    """
    now = int(now or _now())
    ds = D.get(int(dataset_id))
    if not ds:
        return {"state": c.UNAVAILABLE, "why": f"no dataset {dataset_id}"}
    spec = M.TARGETS.get(ds["target"]) or {}
    if not spec:
        return {"state": c.UNAVAILABLE,
                "why": f"{ds['target']!r} is not a target this layer defines"}

    proof = D.verify(int(dataset_id))
    if not proof.get("reproducible"):
        return {"state": c.INSUFFICIENT_DATA, "dataset_id": int(dataset_id),
                "why": f"the dataset is not reproducible: {proof.get('why')}",
                "verification": proof}
    if ds.get("readiness") != c.READY:
        return {"state": c.INSUFFICIENT_DATA, "dataset_id": int(dataset_id),
                "why": "the dataset is NOT_READY",
                "not_ready_why": ds.get("not_ready_why")}

    got = rows_of(int(dataset_id))
    rows = got.get("rows") or []
    if not rows:
        return {"state": c.INSUFFICIENT_DATA, "dataset_id": int(dataset_id),
                "why": got.get("why") or "no rows"}

    is_class = spec["kind"] == c.EVAL_CLASSIFICATION
    kind = kind or KIND_FOR[spec["kind"]]
    if kind not in M.KINDS:
        return {"state": c.UNAVAILABLE, "why": f"{kind!r} is not an algorithm"}

    method = ds["split_method"]
    train_rows = _subset(rows, method, c.TRAIN)
    val_rows = _subset(rows, method, c.VALIDATION)
    hold_rows = _subset(rows, method, c.HOLDOUT)
    ys = [r["label"] if is_class else r["outcome"] for r in train_rows]
    positives = sum(1 for y in ys if is_class and y >= 0.5)
    base_rate = (sum(ys) / len(ys)) if (ys and is_class) else None

    ok, why = c.enough_to_train(
        len(train_rows), len(val_rows), len(hold_rows),
        positives if is_class else c.MINIMUM_POSITIVE)
    if not ok:
        row = _register(ds, kind, spec, method, train_rows, val_rows,
                        hold_rows, rows, positives, base_rate, {},
                        refused_why=why, status=c.CANDIDATE, now=now)
        return {"state": c.INSUFFICIENT_DATA, "why": why,
                "dataset_id": int(dataset_id),
                "model_key": (row or {}).get("model_key"),
                "train_n": len(train_rows), "validation_n": len(val_rows),
                "holdout_n": len(hold_rows), "positives": positives}

    fills = M.fills_from([r["vec"] for r in train_rows])
    raw = [M.interleave(r["vec"][0], r["vec"][1], fills) for r in train_rows]
    std = M.Standardiser(raw)
    X = [std.apply(r) for r in raw]
    params = _fit(kind, X, ys, is_class, base_rate)
    params["fills"] = fills
    params["standardiser"] = std.as_dict()

    row = _register(ds, kind, spec, method, train_rows, val_rows, hold_rows,
                    rows, positives, base_rate, params,
                    status=c.CANDIDATE, now=now)
    if not row:
        return {"state": c.UNAVAILABLE, "why": "the registry refused the write"}

    out = {"state": c.AVAILABLE, "dataset_id": int(dataset_id),
           "model_key": row["model_key"], "model_id": row["id"],
           "target": ds["target"], "kind": kind,
           "train_n": len(train_rows), "validation_n": len(val_rows),
           "holdout_n": len(hold_rows), "positives": positives,
           "base_rate": base_rate, "seed": SEED, "seed_note": SEED_NOTE,
           "rows_hash": ds["rows_hash"]}

    # The comparator, on the SAME rows. Fitted here rather than looked up,
    # because a base rate borrowed from another dataset is a base rate of a
    # different population.
    if baseline and kind != BASELINE_KIND:
        got_base = train_candidate(int(dataset_id), kind=BASELINE_KIND,
                                   now=now, baseline=False)
        if got_base.get("model_key"):
            M.record_lineage(row["model_key"],
                             baseline_key=got_base["model_key"])
            out["baseline_key"] = got_base["model_key"]
    return out


def _register(ds: dict, kind: str, spec: dict, method: str, train_rows: list,
              val_rows: list, hold_rows: list, rows: list, positives: int,
              base_rate, params: dict, *, refused_why: str = "",
              status: str = c.CANDIDATE, now: int) -> dict | None:
    """Register the model AND its lineage, in that order, always both.

    A candidate whose lineage write was skipped is a model whose dataset
    nobody can name, which is the thing the whole phase exists to stop. So
    the two writes are one function and there is no path that does the first
    without the second.
    """
    version = M.next_version(kind, ds["target"])
    row = M.register(
        name=kind, kind=kind, target=ds["target"], horizon=spec.get("horizon"),
        split_method=method, train_n=len(train_rows),
        validation_n=len(val_rows), holdout_n=len(hold_rows),
        positive_n=positives, base_rate=base_rate,
        features_used=M.feature_names(), params=params,
        refused_why=refused_why, status=status,
        # The LAST MOMENT THE MODEL SAW, not the dataset's declared cutoff.
        #
        # They are different and the difference is the whole of the replay.
        # A dataset's cutoff is when it was built, so everything in it is
        # before that -- and a replay that skipped everything at or before
        # it would skip the dataset entirely, which is what the first
        # version of this did. What a model was actually fitted on is its
        # TRAIN split, so the holdout rows, which are later by construction,
        # are legitimately replayable.
        training_cutoff=max((r["reference_ts"] for r in train_rows),
                            default=int(ds["training_cutoff"])),
        version=version)
    if not row:
        return None
    hyper = {k: v for k, v in (params or {}).items()
             if k not in ("w", "b", "fills", "standardiser", "rate")}
    M.record_lineage(
        row["model_key"], dataset_id=int(ds["id"]), seed=SEED,
        algorithm=f"{kind}@{CODE_VERSION}", hyperparams=hyper,
        rows_hash=ds["rows_hash"], definition_hash=ds["definition_hash"],
        code_version=str((ds.get("source_versions") or {}).get("release")
                         or CODE_VERSION),
        entity_holdout_n=len(_subset(rows, c.SPLIT_ENTITY, c.HOLDOUT)),
        combined_holdout_n=len(_subset(rows, c.SPLIT_COMBINED, c.HOLDOUT)),
        nansen_state=ds.get("nansen_state"))
    return M.load(row["model_key"])


# ---------------------------------------------------------- the three walls --

# The split names written into `learning_evaluations`.
#
# QUALIFIED, and that is not cosmetic. The table is UNIQUE on
# (model_id, split, horizon) with `split_method` as an ordinary column, so
# writing TIME then ENTITY then COMBINED under the bare name "HOLDOUT"
# upserts each over the last and leaves one row whose method says COMBINED
# and whose numbers are whichever ran last. A gate reading it would report a
# TIME holdout that was never stored.
HOLDOUT_SPLIT = {
    c.SPLIT_TIME: "HOLDOUT:TIME",
    c.SPLIT_ENTITY: "HOLDOUT:ENTITY",
    c.SPLIT_COMBINED: "HOLDOUT:COMBINED",
}


@safe({"state": "UNAVAILABLE", "why": "validation raised"})
def validate(model_key: str, *, now: int | None = None) -> dict:
    """Measure one candidate on all three holdouts, and on its own train set.

    The train figure is reported on purpose. It is not evidence about
    anything, and its distance from the holdout figure is the only cheap
    read on how much the model memorised.
    """
    now = int(now or _now())
    model = M.load(str(model_key))
    if not model:
        return {"state": c.UNAVAILABLE, "why": f"no model {model_key!r}"}
    if not model.get("dataset_id"):
        return {"state": c.UNAVAILABLE,
                "why": "this model was fitted before there were dataset "
                       "versions, so there is no frozen population to "
                       "measure it on"}
    ds = D.get(int(model["dataset_id"]))
    spec = M.TARGETS.get(model["target"]) or {}
    if not ds or not spec:
        return {"state": c.UNAVAILABLE, "why": "the dataset is unreadable"}
    if not (model.get("params") or {}).get("w") and model["kind"] != "base_rate":
        return {"state": c.INSUFFICIENT_DATA,
                "why": "this model has no weights: it was a refusal, and a "
                       "refusal has nothing to measure"}

    got = rows_of(int(ds["id"]))
    rows = got.get("rows") or []
    if not rows:
        return {"state": c.INSUFFICIENT_DATA, "why": "the dataset has no rows"}

    # NO `why`. `set_status` writes its third argument into `refused_why`,
    # and `shadow_predict` reads a non-empty `refused_why` as "this model
    # was refused for want of data" and declines to predict. So a progress
    # note passed here -- "measuring three holdouts" -- silently disabled
    # the model, and the lifecycle's SHADOW step then looped for ever
    # finding a model with no predictions that would not make any.
    M.set_status(str(model_key), c.VALIDATING)
    method = ds["split_method"]
    out = {"state": c.AVAILABLE, "model_key": str(model_key),
           "dataset_id": int(ds["id"]), "target": model["target"],
           "horizon": model.get("horizon"), "holdouts": {}, "splits": {}}

    for name, subset, m in (
            (c.TRAIN, _subset(rows, method, c.TRAIN), method),
            (c.VALIDATION, _subset(rows, method, c.VALIDATION), method)):
        out["splits"][name] = _measure(model, spec, subset, name, m, now)

    for m in c.SPLIT_METHODS:
        subset = _subset(rows, m, c.HOLDOUT)
        out["holdouts"][m] = _measure(model, spec, subset, HOLDOUT_SPLIT[m],
                                      m, now)

    # VALIDATED means all three walls produced a sample worth the name. It
    # does not mean the model is good -- nothing here reads a metric to
    # decide a status, because "good" is the operator's judgement and a
    # threshold invented here would be a number with no evidence behind it.
    enough = all((out["holdouts"][m] or {}).get("sample", 0)
                 >= c.MINIMUM_HOLDOUT for m in c.SPLIT_METHODS)
    M.set_status(str(model_key), c.VALIDATED if enough else c.SHADOW)
    M.record_lineage(str(model_key), metrics={
        m: {k: v for k, v in (out["holdouts"][m] or {}).items()
            if k in ("sample", "positives", "base_rate", "roc_auc", "pr_auc",
                     "f1", "precision", "recall", "accuracy", "mae", "rmse",
                     "r2", "spearman", "state")}
        for m in c.SPLIT_METHODS},
        calibration=((out["holdouts"][c.SPLIT_COMBINED] or {})
                     .get("calibration") or {}))
    out["validated"] = enough
    out["why"] = (
        "measured on three holdouts. VALIDATED says the walls held and the "
        "samples were big enough to quote, not that the model is any good: "
        "no threshold here decides that, because deciding it is the "
        "operator's job" if enough else
        "at least one holdout was too small to say anything, so it stays "
        "SHADOW")
    return out


def _measure(model: dict, spec: dict, subset: list, split_name: str,
             method: str, now: int) -> dict:
    """One measurement, through the SAME evaluator the Phase 4 path uses.

    `training.evaluate` already predicts, scores, builds the context block
    and writes the row with its sample. Re-implementing any of that here
    would be a second place deciding what a model's precision is.
    """
    return training.evaluate(model, spec, subset, split_name, method, now)


# --------------------------------------------- in sample, or not (7.1) -----
#
# ONE function decides whether a prediction is evidence, and everything else
# asks it. The gate, the health block, the labeller and the page all read
# the same answer, because two places deciding one fact will drift -- and
# the fact here is the difference between "the model generalises" and "the
# model remembers".


def classify_one(member: dict | None, reference_ts: int, cutoff: int,
                 method: str) -> str:
    """Which of the five states one prediction is in, for one model.

    The order is the argument:

    - **not a frozen member** -> NOT_ELIGIBLE. Nothing about this model can
      be concluded from a row that is not in its dataset, whatever its date.
    - **frozen split TRAIN** -> TRAINING. Fitted on. Named rather than
      folded into IN_SAMPLE, because "we scored it on its training set" and
      "we scored it on a contemporaneous row" are different mistakes.
    - **frozen split VALIDATION** -> VALIDATION. Not fitted on, and used to
      choose between fits, so not untouched either. This layer does not call
      it shadow, and §6 of the brief is explicit that it must not count
      unless it is explicitly designated -- it is not.
    - **at or before the cutoff** -> IN_SAMPLE. Contemporaneous with the
      fit.
    - otherwise -> OOS.

    The FROZEN split, never `learning_examples.split`: that column carries
    one assignment from one method and is rewritten by `split_pass` as the
    population grows, so a row could change from TRAIN to HOLDOUT under a
    model that was fitted while it was TRAIN.
    """
    if not member:
        return c.NOT_ELIGIBLE
    split = member.get(D.SPLIT_COLUMN.get(method) or "split_combined")
    if split == c.TRAIN:
        return c.TRAINING
    if split == c.VALIDATION:
        return c.OOS_VALIDATION
    if int(reference_ts or 0) <= int(cutoff or 0):
        return c.IN_SAMPLE
    return c.OOS


@safe({})
def oos_index(model_key: str) -> dict:
    """Everything needed to label this model's predictions, read once.

    One query for the members rather than one per prediction: a dataset is
    twenty thousand rows and the labeller runs over a prediction log that
    grows by five hundred a pass.
    """
    model = M.load(str(model_key))
    if not model or not model.get("dataset_id"):
        return {"members": {}, "cutoff": 0, "method": c.SPLIT_COMBINED,
                "model": model, "dataset_id": None,
                "why": "this model has no frozen dataset, so no prediction "
                       "about it can be shown to be out of sample"}
    ds = D.get(int(model["dataset_id"])) or {}
    rows = engine.query(
        "SELECT example_id, chain, entity_id, reference_ts, split_time, "
        "split_entity, split_combined FROM learning_dataset_members "
        "WHERE dataset_id = ?", (int(model["dataset_id"]),)) or []
    return {
        "members": {int(r["example_id"]): dict(r) for r in rows},
        "cutoff": int(model.get("training_cutoff") or 0),
        "method": ds.get("split_method") or c.SPLIT_COMBINED,
        "model": model, "dataset_id": int(model["dataset_id"]),
    }


@safe({"labelled": 0})
def label_predictions(model_key: str | None = None, *, limit: int = 5000,
                      relabel: bool = False) -> dict:
    """Give every unlabelled prediction its state. Bounded and idempotent.

    Rows written before Phase 7.1 have NULL, and NULL is never OOS -- so
    correctness does not depend on this having run. What it buys is that an
    old in-sample prediction says IN_SAMPLE on the page rather than nothing,
    which §9 asks for: they are marked, not deleted.
    """
    where = ["1 = 1"]
    args: list = []
    if not relabel:
        where.append("p.oos_state IS NULL")
    if model_key:
        where.append("p.model_key = ?")
        args.append(str(model_key))
    rows = engine.query(
        "SELECT p.id, p.model_key, p.example_id, p.reference_ts, p.target, "
        "p.horizon FROM learning_predictions p WHERE "
        + " AND ".join(where) + " ORDER BY p.id ASC LIMIT ?",
        tuple(args) + (int(limit),)) or []
    if not rows:
        return {"labelled": 0, "read": 0,
                "why": "every prediction already carries a state"}

    out = {"labelled": 0, "read": len(rows), "by_state": {}}
    cache: dict = {}
    for r in rows:
        key = r["model_key"]
        if key not in cache:
            cache[key] = oos_index(key)
        idx = cache[key] or {}
        model = idx.get("model") or {}
        member = (idx.get("members") or {}).get(int(r["example_id"]))
        # Target and horizon are checked here as well as in the gate. A
        # prediction whose target does not match the model it names is a
        # bug somewhere else, and labelling it OOS would hide that bug
        # behind a passing gate.
        if (model.get("target") != r["target"]
                or (model.get("horizon") or None) != (r["horizon"] or None)):
            state = c.NOT_ELIGIBLE
        else:
            state = classify_one(member, int(r["reference_ts"] or 0),
                                 idx.get("cutoff") or 0,
                                 idx.get("method") or c.SPLIT_COMBINED)
        engine.execute(
            "UPDATE learning_predictions SET oos_state=?, dataset_id=?, "
            "training_cutoff=? WHERE id=?",
            (state, idx.get("dataset_id"), idx.get("cutoff") or None,
             int(r["id"])), write=True)
        out["labelled"] += 1
        out["by_state"][state] = out["by_state"].get(state, 0) + 1
    return out


# The one query that decides `shadow_evaluated`, spelled once.
#
# Every clause is re-derived rather than trusted to the label: the label
# could have been written by an older rule, and a gate that reads a stored
# verdict is a gate that cannot fail when the verdict is wrong.
_OOS_WHERE = (
    "p.model_id = ? AND p.oos_state = ? AND p.dataset_id = ? "
    "AND p.target = ? AND p.reference_ts > ? "
    "AND (p.horizon = ? OR (p.horizon IS NULL AND ? IS NULL))")


@safe({})
def oos_summary(model_key: str) -> dict:
    """In sample, out of sample, matured, and what the gate will count.

    Cheap: three counts over `ix_lpred_oos` plus one entity overlap read.
    """
    model = M.load(str(model_key))
    if not model:
        return {"state": c.UNAVAILABLE, "why": f"no model {model_key!r}"}
    mid, dsid = int(model["id"]), model.get("dataset_id")
    cutoff = int(model.get("training_cutoff") or 0)
    hz = model.get("horizon")

    by_state = {r["oos_state"] or "UNLABELLED": r["n"] for r in engine.query(
        "SELECT oos_state, COUNT(*) AS n FROM learning_predictions "
        "WHERE model_id = ? GROUP BY oos_state", (mid,)) or []}
    qualifying = 0
    matured = 0
    if dsid:
        args = (mid, c.OOS, int(dsid), model["target"], cutoff, hz, hz)
        qualifying = engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_predictions p WHERE "
            + _OOS_WHERE, args, default=0) or 0
        matured = engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_predictions p WHERE "
            + _OOS_WHERE + " AND p.outcome_maturity = ? "
            "AND p.outcome_value IS NOT NULL",
            args + (c.MATURE,), default=0) or 0

    # How much of the out-of-sample evidence is about entities the model
    # already met. Not a filter -- the ENTITY holdout is the gate that
    # answers that question -- but a number a reader should see, because a
    # PURGED row after the cutoff can belong to a training entity.
    overlap = 0
    if dsid:
        overlap = engine.scalar(
            "SELECT COUNT(DISTINCT m.entity_id) AS n "
            "FROM learning_dataset_members m "
            "JOIN learning_predictions p ON p.example_id = m.example_id "
            "AND p.model_id = ? AND p.oos_state = ? "
            "WHERE m.dataset_id = ? AND m.entity_id IN ("
            "  SELECT entity_id FROM learning_dataset_members "
            "  WHERE dataset_id = ? AND split_combined = ?)",
            (mid, c.OOS, int(dsid), int(dsid), c.TRAIN), default=0) or 0

    return {
        "state": c.AVAILABLE,
        "model_key": str(model_key), "dataset_id": dsid,
        "training_cutoff": cutoff,
        "by_state": by_state,
        "in_sample": sum(n for st, n in by_state.items() if st != c.OOS),
        "oos": int(by_state.get(c.OOS) or 0),
        "qualifying_oos": int(qualifying),
        "mature_oos": int(matured),
        "entities_also_in_training": int(overlap),
        "threshold": c.MIN_OOS_SHADOW,
        "passes": int(matured) >= c.MIN_OOS_SHADOW,
        "why": (c.NO_OOS if not matured else
                f"{matured} matured prediction(s) on rows this model was "
                f"not fitted on and did not see"),
        "state_meaning": c.OOS_STATE_MEANING,
    }


# ------------------------------------------------------------ comparison ---

@safe({})
def compare(target: str, *, horizon: str | None = None,
            population: str | None = None, limit: int = 12) -> dict:
    """Every shadow-or-later model for one target, side by side. No winner.

    Comparable only where target, horizon and population match, so the
    grouping is those three and models outside the group are not listed
    rather than listed with a caveat. A table that shows two populations
    together is a table whose rows will be read as comparable.
    """
    rows = engine.query(
        "SELECT m.*, d.population, d.member_n, d.dataset_key "
        "FROM learning_models m LEFT JOIN learning_datasets d "
        "ON d.id = m.dataset_id WHERE m.target = ? "
        "AND m.status IN (?,?,?,?,?) ORDER BY m.version DESC LIMIT ?",
        (str(target), c.SHADOW, c.VALIDATED, c.PROMOTION_PENDING, c.ACTIVE,
         c.RETIRED, int(limit))) or []
    out = []
    for r in rows:
        if horizon and r.get("horizon") != horizon:
            continue
        if population and r.get("population") != population:
            continue
        evals = engine.query(
            "SELECT split, sample, positives, metrics, split_method "
            "FROM learning_evaluations WHERE model_id = ? "
            "ORDER BY split ASC LIMIT 12", (r["id"],)) or []
        shadow = engine.one(
            "SELECT COUNT(*) AS n, SUM(CASE WHEN outcome_maturity = ? "
            "THEN 1 ELSE 0 END) AS matured FROM learning_predictions "
            "WHERE model_id = ?", (c.MATURE, r["id"])) or {}
        out.append({
            "model_key": r["model_key"], "status": r["status"],
            "stage": r.get("stage"), "kind": r["kind"],
            "version": r["version"], "horizon": r.get("horizon"),
            "population": r.get("population"), "dataset_id": r.get("dataset_id"),
            "dataset_members": r.get("member_n"),
            "train_n": r.get("train_n"), "base_rate": r.get("base_rate"),
            "nansen_state": r.get("nansen_state"),
            "is_baseline": r["kind"] == BASELINE_KIND,
            "evaluations": [{"split": e["split"],
                             "sample": e["sample"],
                             "positives": e["positives"],
                             "split_method": e["split_method"],
                             "metrics": engine.decode(e["metrics"])}
                            for e in evals],
            "shadow": {"predictions": int(shadow.get("n") or 0),
                       "matured": int(shadow.get("matured") or 0)},
        })
    return {
        "target": target, "models": out, "count": len(out),
        "compared_on": ["target", "horizon", "population"],
        "why_no_winner": (
            "there is no combined score and there will not be one. Two "
            "models are comparable on a target, a horizon and a population "
            "or they are not comparable at all, and which of the comparable "
            "ones matters depends on what the reader intends to do with it"),
    }


@safe({})
def health() -> dict:
    by_status = {r["status"]: r["n"] for r in engine.query(
        "SELECT status, COUNT(*) AS n FROM learning_models GROUP BY status")
        or []}
    return {
        "models": sum(by_status.values()),
        "by_status": by_status,
        "with_a_dataset": engine.scalar(
            "SELECT COUNT(*) AS n FROM learning_models "
            "WHERE dataset_id IS NOT NULL", default=0) or 0,
        "seed_note": SEED_NOTE,
    }
