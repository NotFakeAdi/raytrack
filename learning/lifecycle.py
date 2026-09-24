"""The recurring loop, one step per call, and it stops before the person.

§22 is a list of eleven steps and the only interesting thing about it is
where it ends. Steps 1-10 are arithmetic over rows this bot already has;
step 11 is a human being deciding something. This module does 1 to 10 and
then stops, and the stopping is not a TODO -- `promotion.request_review`
and `promotion.approve` both take an operator's name positionally, so there
is no call this file could make even if it wanted to.

Two more things it deliberately does not do:

- **It does not run unless asked.** `LEARNING_AUTOTRAIN` is off, and off
  means off for the Phase 4 daily baseline fit as well. A flag named
  autotrain that leaves a trainer running is a flag that lies.
- **It does one step per call.** Not a pipeline that builds, fits, validates
  and replays in one pass -- the worker has an eight second budget for
  every learning job put together, and a step that overran it would be the
  learning layer becoming the thing that holds the bot up.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe
from . import candidates as CA
from . import contract as c
from . import datasets as D
from . import drift as DR
from . import models as M
from . import promotion as PR
from . import replay as RP
from . import training

# The populations the loop builds for, in order. EVENT first because it is
# the least selected of the four; ALERT last because it is the most, and a
# dataset built from the alert ledger has learned this bot's judge.
AUTO_POPULATIONS = (c.P_EVENT, c.P_SCAN, c.P_ALERT)

# One step per call, in this order. The first one with something to do wins.
S_DATASET = "BUILD_DATASET"
S_TRAIN = "TRAIN_CANDIDATE"
S_VALIDATE = "VALIDATE"
S_SHADOW = "SHADOW"
S_REPLAY = "REPLAY"
S_DRIFT = "DRIFT"
S_REVIEW = "PROMOTION_CANDIDATE"
S_IDLE = "IDLE"
STEPS = (S_DATASET, S_TRAIN, S_VALIDATE, S_SHADOW, S_REPLAY, S_DRIFT,
         S_REVIEW)

# How stale a dataset has to be before the loop builds a newer one. A
# dataset version per day would be a registry nobody can read and a hundred
# models nobody fitted on purpose.
REBUILD_AFTER_S = 7 * 86400


def _now() -> int:
    return int(time.time())


@safe({})
def readiness(target: str, population: str = c.P_EVENT, *,
              world: str = c.DEFAULT_WORLD, now: int | None = None) -> dict:
    """Would a dataset built right now be READY, and if not exactly why?

    Cheap: counts only, no freeze. §32 asks for this before training, and an
    operator staring at NOT_READY deserves the numbers rather than the word.
    """
    now = int(now or _now())
    got = D.candidates(target, population, world=world, training_cutoff=now)
    rows = got.get("rows") or []
    spec = got.get("spec") or {}
    if not spec:
        return {"state": c.NOT_READY, "why": [f"{target!r} is not a target"]}
    members, exclusions = D._sort(rows)
    is_class = spec.get("kind") == c.EVAL_CLASSIFICATION

    from . import splits
    from .training import label_of
    prepared = [{"id": int(r["id"]), "chain": r.get("chain") or "",
                 "entity_id": r.get("entity_id") or "",
                 "reference_ts": int(r.get("reference_ts") or 0),
                 "label": (label_of(spec, float(r["outcome"]))
                           if is_class else float(r["outcome"]))}
                for r in members]
    assigned = splits.assign(prepared, method=c.SPLIT_COMBINED)
    positives = sum(1 for m in prepared if is_class and m["label"] >= 0.5)
    train_positives = sum(
        1 for m in prepared
        if is_class and assigned["assignment"].get(m["id"]) == c.TRAIN
        and m["label"] >= 0.5)
    ready = D.readiness_of(prepared, assigned, positives, train_positives,
                           is_class)
    return {
        "state": ready["state"], "why": ready["why"], "target": target,
        "population": population, "looked_at": len(rows),
        "would_contain": len(prepared), "positives": positives,
        "excluded": exclusions, "counts": assigned.get("counts"),
        "purged": assigned.get("purged"),
        "entities_on_both_sides": assigned.get("entities_on_both_sides"),
        "note": ("NOT_READY is a result, not a failure. Most of the time "
                 "there is not enough matured data and the honest answer is "
                 "to wait"),
    }


# --------------------------------------------------------------- the loop --

@safe({"state": "ERROR", "step": None, "why": "the lifecycle raised"})
def advance(*, now: int | None = None, force: bool = False,
            target: str | None = None) -> dict:
    """Do at most ONE thing, and say what it was. Stops before the operator.

    `force` is how an operator drives it by hand with the flag off: the
    lifecycle runs, and the flag governs only whether the WORKER may call
    it. The two are different questions and one switch for both would mean
    an operator could not step the pipeline without turning automation on
    for everybody.
    """
    now = int(now or _now())
    if not (force or c.autotrain()):
        return {"state": "OFF", "step": None,
                "why": "LEARNING_AUTOTRAIN is not set, so nothing trains by "
                       "itself. Every step can still be run by hand",
                "steps": STEPS}

    for fn in (_step_dataset, _step_train, _step_validate, _step_shadow,
               _step_replay, _step_drift, _step_review):
        got = fn(now, target)
        if got:
            return {"state": "RAN", **got, "autotrain": c.autotrain()}
    return {"state": "RAN", "step": S_IDLE,
            "why": "nothing was due. Every dataset is fresh, every "
                   "candidate is measured, and the queue is waiting for a "
                   "person"}


def _targets(target: str | None) -> list:
    return [target] if target else sorted(M.TARGETS)


def _step_dataset(now: int, target: str | None):
    """Build at most one dataset version, for the oldest thing that needs it."""
    for t in _targets(target):
        for pop in AUTO_POPULATIONS:
            newest = engine.scalar(
                "SELECT MAX(created_at) AS n FROM learning_datasets "
                "WHERE target=? AND population=?", (t, pop), default=0) or 0
            if newest and (now - int(newest)) < REBUILD_AFTER_S:
                continue
            look = readiness(t, pop, now=now)
            if look.get("state") != c.READY:
                continue
            got = D.build(t, pop, now=now)
            if got.get("existing"):
                continue
            return {"step": S_DATASET, "target": t, "population": pop,
                    "dataset_id": (got.get("dataset") or {}).get("id"),
                    "result": got.get("state"), "why": got.get("why")}
    return None


def _step_train(now: int, target: str | None):
    """Fit a candidate for the newest READY dataset that has none."""
    rows = engine.query(
        "SELECT d.id, d.target FROM learning_datasets d "
        "WHERE d.readiness=? AND NOT EXISTS (SELECT 1 FROM learning_models m "
        "WHERE m.dataset_id = d.id) ORDER BY d.created_at DESC LIMIT 5",
        (c.READY,)) or []
    for r in rows:
        if target and r["target"] != target:
            continue
        got = CA.train_candidate(int(r["id"]), now=now)
        return {"step": S_TRAIN, "dataset_id": int(r["id"]),
                "target": r["target"], "model_key": got.get("model_key"),
                "result": got.get("state"), "why": got.get("why")}
    return None


def _step_validate(now: int, target: str | None):
    rows = engine.query(
        "SELECT model_key, target FROM learning_models WHERE status=? "
        "AND dataset_id IS NOT NULL AND refused_why IS NULL "
        "ORDER BY created_at ASC LIMIT 5", (c.CANDIDATE,)) or []
    for r in rows:
        if target and r["target"] != target:
            continue
        got = CA.validate(r["model_key"], now=now)
        return {"step": S_VALIDATE, "model_key": r["model_key"],
                "target": r["target"], "result": got.get("state"),
                "validated": got.get("validated"), "why": got.get("why")}
    return None


def _step_shadow(now: int, target: str | None):
    """Write OUT-OF-SAMPLE predictions for a measured model that has none.

    `replay.shadow_pass` rather than `training.shadow_predict`, since Phase
    7.1: the phase 4 writer predicts over every eligible matured example
    with a split, TRAIN rows included, so the rows it produces cannot be
    evidence about generalisation. The OOS pass reuses replay's own
    post-cutoff selection and its T0-frozen vectors, so there is one
    definition of "rows this model was not fitted on" and the loop and the
    backtest share it.

    Both writers keep the model's version on every row, which is what "old
    model predictions remain attributable" means.
    """
    rows = engine.query(
        "SELECT m.model_key, m.target FROM learning_models m "
        "WHERE m.status IN (?,?) AND m.dataset_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM learning_predictions p "
        "WHERE p.model_id = m.id AND p.oos_state = ?) "
        "ORDER BY m.created_at ASC LIMIT 5",
        (c.SHADOW, c.VALIDATED, c.OOS)) or []
    for r in rows:
        if target and r["target"] != target:
            continue
        got = RP.shadow_pass(r["model_key"], limit=300, now=now)
        if not int(got.get("written") or 0):
            # Nothing written means this step has nothing to do for this
            # model, and CLAIMING the step would stall the loop on it for
            # ever -- every later step would be starved while a model that
            # cannot predict was asked to, six hours apart, indefinitely.
            continue
        return {"step": S_SHADOW, "model_key": r["model_key"],
                "target": r["target"], "written": got.get("written"),
                "oos_rows": got.get("oos_rows"), "why": got.get("why")}
    # Nothing to write. Label whatever is unlabelled instead, so an old
    # in-sample prediction says IN_SAMPLE on the page rather than nothing --
    # the gate never depended on this, because NULL is not OOS.
    got = CA.label_predictions(limit=2000)
    if int(got.get("labelled") or 0):
        return {"step": S_SHADOW, "labelled": got["labelled"],
                "by_state": got.get("by_state"),
                "why": "no new out-of-sample row to write; named the ones "
                       "that were written before the distinction existed"}
    return None


def _step_replay(now: int, target: str | None):
    rows = engine.query(
        "SELECT m.model_key, m.target FROM learning_models m "
        "WHERE m.status IN (?,?) AND m.dataset_id IS NOT NULL "
        "AND NOT EXISTS (SELECT 1 FROM learning_replays r "
        "WHERE r.model_id = m.id) ORDER BY m.created_at ASC LIMIT 5",
        (c.SHADOW, c.VALIDATED)) or []
    for r in rows:
        if target and r["target"] != target:
            continue
        got = RP.replay(r["model_key"], now=now)
        return {"step": S_REPLAY, "model_key": r["model_key"],
                "target": r["target"], "result": got.get("state"),
                "sample": got.get("sample"), "why": got.get("why")}
    return None


def _step_drift(now: int, target: str | None):
    """Observe drift for the model whose last observation is oldest."""
    rows = engine.query(
        "SELECT m.model_key, m.target, COALESCE(MAX(d.observed_at), 0) AS last "
        "FROM learning_models m LEFT JOIN learning_drift d "
        "ON d.model_id = m.id WHERE m.status IN (?,?,?) "
        "AND m.dataset_id IS NOT NULL GROUP BY m.model_key, m.target "
        "ORDER BY last ASC LIMIT 5",
        (c.SHADOW, c.VALIDATED, c.ACTIVE)) or []
    for r in rows:
        if target and r["target"] != target:
            continue
        if int(r["last"] or 0) and (now - int(r["last"])) < 86400:
            continue
        got = DR.observe(r["model_key"], now=now)
        return {"step": S_DRIFT, "model_key": r["model_key"],
                "target": r["target"], "result": got.get("state"),
                "why": got.get("why")}
    return None


def _step_review(now: int, target: str | None):
    """Step 10, and it does NOT move a status.

    §22 says a promotion candidate may be generated automatically and step
    11 may not follow from it. This goes further and leaves the model at
    VALIDATED: `promotion.eligible()` reads the gate on demand, so a
    gate-passing model appears in the queue as ELIGIBLE without anything
    having written PROMOTION_PENDING. The distinction matters because
    PROMOTION_PENDING is a request somebody made, and nobody made this one.
    """
    ready = PR.eligible(limit=5)
    if not ready:
        return None
    first = ready[0]
    if target and first.get("target") != target:
        return None
    return {"step": S_REVIEW, "model_key": first.get("model_key"),
            "target": first.get("target"), "result": "ELIGIBLE",
            "eligible": len(ready),
            "why": ("every automatic gate passes. It is NOT pending: a "
                    "person has to ask for the review and a different "
                    "person -- or the same one, knowingly -- has to "
                    "approve it")}


@safe({})
def health() -> dict:
    return {
        "autotrain": c.autotrain(),
        "steps": STEPS,
        "populations": AUTO_POPULATIONS,
        "rebuild_after_s": REBUILD_AFTER_S,
        "why": ("the loop runs steps 1 to 10 and stops. Step 11 is a person, "
                "and the two functions that could take it both require an "
                "operator's name to be called at all"),
    }
