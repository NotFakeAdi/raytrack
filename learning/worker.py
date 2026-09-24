"""One bounded pass over the learning layer. Nothing here can block anything.

The same shape as `autonomous/patterns/worker.py`, for the same reasons: jobs
on their own cadences, a wall-clock budget rather than a count, cursors that
only move when a write landed, and a switch that stops this without stopping
the engine.

**Training is not on a cadence.** Building examples and measuring outcomes
run every pass because they are cheap and incremental; fitting a model is
neither, and a model refitted every few minutes is a model whose numbers
nobody can quote. It runs daily at most, and only when the dataset has grown.
"""
from __future__ import annotations

import asyncio
import time

from data.repo import safe
from . import contract as c
from . import dataset
from . import training


def _ledger():
    """The shared cursor store, imported at CALL time rather than at import.

    `pattern_cursors` is a generic `(job, cursor_ts, cursor_id)` table and
    this layer namespaces its jobs under `learning:`. Reusing it keeps ONE
    implementation of the upsert; importing it at module level would make
    this package load-bearing for that one, which the isolation tests forbid
    and which the architecture guarantee exists to prevent. `app.py` and
    `services/wallet_intel.py` reach it the same way for the same reason.
    """
    from autonomous.patterns import ledger
    return ledger

# Seconds between runs of each job. The two cheap ones are frequent; fitting
# is daily because nothing downstream reads a model, so there is no hurry and
# a great deal to lose by refitting on a moving population.
CADENCE = {
    "build:event": 120,
    "build:alert": 300,
    # Scans arrive when somebody types a contract, so this is frequent and
    # cheap; the assessment reads rows the scan already wrote.
    "build:scan": 120,
    "assess": 180,
    # Evaluation trails the outcomes it reads, so it runs less often than
    # they do: nothing downstream waits on it, and a pass that found no
    # newly-matured outcome did nothing but read.
    "evaluate": 600,
    "calibrate": 21600,
    "cases": 3600,
    "outcomes": 180,
    "split": 1800,
    "train": 86400,
    "predict": 3600,
    "settle": 900,
    # Phase 7. ONE lifecycle step per run, and six hours apart, because a
    # dataset version per day would be a registry nobody can read and a
    # hundred models nobody fitted on purpose. It does nothing at all
    # unless LEARNING_AUTOTRAIN is set.
    "lifecycle": 21600,
}

# The whole pass. If the jobs cannot finish inside it they stop where they
# are and the next pass picks up -- which is why every one of them is
# resumable.
PASS_BUDGET_S = 8.0

_STATE = {"passes": 0, "started_at": 0, "errors": 0, "last_error": None,
          "last_pass": {}, "last_pass_ts": None, "last_pass_ms": None}


def _now() -> int:
    return int(time.time())


def _due(job: str, now: int) -> bool:
    got = _ledger().cursor(f"learning:{job}") or {}
    last = int(got.get("cursor_ts") or 0)
    return (now - last) >= CADENCE.get(job, 600)


def _touch(job: str, now: int, state=None) -> None:
    _ledger().advance(f"learning:{job}", ts=now, state=state)


async def pass_once(now: int | None = None) -> dict:
    """Run whatever is due, inside the budget. Returns what it did."""
    if not c.enabled():
        return {"state": "OFF", "why": "LEARNING is switched off"}
    started = time.perf_counter()
    now = now or _now()
    if not _STATE["started_at"]:
        _STATE["started_at"] = now
    m: dict = {"state": "RAN", "jobs": {}}

    def left() -> float:
        return PASS_BUDGET_S - (time.perf_counter() - started)

    for job, run in (
            ("build:event", _build_events),
            ("build:alert", _build_alerts),
            ("build:scan", _build_scans),
            ("assess", _assess),
            ("evaluate", _evaluate),
            ("outcomes", _outcomes),
            ("split", _split),
            ("settle", _settle),
            ("train", _train),
            ("predict", _predict),
            ("cases", _cases),
            ("calibrate", _calibrate),
            ("lifecycle", _lifecycle),
    ):
        if left() <= 0:
            m["out_of_time"] = m.get("out_of_time", 0) + 1
            continue
        if not _due(job, now):
            continue
        try:
            got = run(now) or {}
            m["jobs"][job] = got
            _touch(job, now, state=got if len(str(got)) < 900 else None)
        except Exception as e:                               # noqa: BLE001
            _STATE["errors"] += 1
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            m["jobs"][job] = {"error": _STATE["last_error"]}
            # The cursor still moves. A job that raises every pass would
            # otherwise be retried on every pass for ever, and the budget
            # would go to the one thing that cannot work.
            _touch(job, now)
        # Let the loop breathe between jobs, the same way the engine does.
        await asyncio.sleep(0)

    _STATE["passes"] += 1
    _STATE["last_pass"] = m
    _STATE["last_pass_ts"] = now
    _STATE["last_pass_ms"] = round((time.perf_counter() - started) * 1000, 1)
    m["ms"] = _STATE["last_pass_ms"]
    return m


def _build_events(now: int) -> dict:
    return dataset.build_pass(limit=dataset.BUILD_PER_PASS,
                              origin=dataset.ORIGIN_EVENT, now=now)


def _build_alerts(now: int) -> dict:
    return dataset.build_pass(limit=dataset.BUILD_PER_PASS,
                              origin=dataset.ORIGIN_ALERT, now=now)


def _build_scans(now: int) -> dict:
    return dataset.build_pass(limit=dataset.BUILD_PER_PASS,
                              origin=dataset.ORIGIN_SCAN, now=now)


def _assess(now: int) -> dict:
    return dataset.assess_pass(limit=40, now=now)


def _evaluate(now: int) -> dict:
    from . import validate as lv
    return lv.evaluate_pass(limit=lv.EVAL_PER_PASS, now=now)


@safe({})
def _calibrate(now: int) -> dict:
    """Re-run the shadow calibration experiments. Six-hourly, and inert.

    Nothing reads the result to decide anything: the rows say what a
    different threshold would have SEEN, and moving the threshold is a
    person editing the constant.
    """
    from . import validate as lv

    out = {}
    for setting in lv.SETTINGS:
        got = lv.calibrate(setting, now=now)
        out[setting] = {"written": got.get("written"),
                        "observations": got.get("observations"),
                        "why": got.get("why")}
    return out


def _cases(now: int) -> dict:
    """Re-examine the case library. Hourly, because nothing waits on it.

    Every case is re-read rather than only the new ones: a case that was
    NOT_RECONSTRUCTABLE last week becomes EVALUATION_ONLY the first time the
    bot sees its token, and nothing else would notice.
    """
    from . import cases as lcases
    return lcases.run_batch(limit=lcases.MAX_BATCH, now=now)


def _outcomes(now: int) -> dict:
    return dataset.outcome_pass(limit=dataset.OUTCOME_PER_PASS, now=now)


def _split(now: int) -> dict:
    got = dataset.split_pass(limit=dataset.SPLIT_PER_PASS)
    return {k: got.get(k) for k in
            ("assigned", "counts", "purged", "entity_isolated")}


def _settle(now: int) -> dict:
    return training.settle(limit=500, now=now)


@safe({})
def _train(now: int) -> dict:
    """Refit every target, or record why each one was refused.

    All five, every time it runs. Fitting only the ones that worked last time
    would let a target that has just become trainable sit unfitted until
    somebody noticed, and the refusals are the interesting output anyway.

    GATED ON `LEARNING_AUTOTRAIN` SINCE PHASE 7, and the gate covers this
    Phase 4 pass as well as the new lifecycle. That is a deliberate change
    in behaviour: the flag is named autotrain, an operator reading
    `autotrain: false` on /health would reasonably conclude nothing is
    fitting, and a flag that leaves a trainer running is a flag that lies.
    Everything already fitted stays exactly where it is; only new fits stop.
    """
    from . import models as M

    if not c.autotrain():
        return {"state": "OFF", "fitted": 0,
                "why": "LEARNING_AUTOTRAIN is not set. Nothing is fitted "
                       "automatically, including the daily baselines. "
                       "Existing models are untouched"}
    out = {}
    for target, spec in M.TARGETS.items():
        kind = ("linear" if spec["kind"] == c.EVAL_REGRESSION else "logistic")
        got = training.train(target, kind=kind, now=now)
        out[target] = {"state": got.get("state"), "why": got.get("why"),
                       "train_n": got.get("train_n"),
                       "holdout_n": got.get("holdout_n")}
        # The comparator, fitted alongside. A model without one is a number
        # with nothing to be better than.
        training.train(target, kind="base_rate", now=now)
    return out


@safe({})
def _predict(now: int) -> dict:
    from . import models as M

    out = {"models": 0, "written": 0}
    for row in M.registry(status=c.SHADOW) or []:
        got = training.shadow_predict(row["model_key"], limit=500, now=now)
        out["models"] += 1
        out["written"] += int(got.get("written") or 0)
    return out


@safe({})
def _lifecycle(now: int) -> dict:
    """One step of the controlled self-learning loop, or nothing at all.

    `advance` refuses on its own when the flag is off, so this is not the
    only guard -- but the job is cheap enough to run and say OFF, and a
    cursor that moves either way keeps the next-due figure honest.
    """
    from . import lifecycle
    return lifecycle.advance(now=now)


@safe({})
def health() -> dict:
    """What `/health` and the dashboard both read."""
    now = _now()
    return {
        "enabled": c.enabled(),
        "passes": _STATE["passes"],
        "started_at": _STATE["started_at"] or None,
        "last_pass_ts": _STATE["last_pass_ts"],
        "last_pass_ms": _STATE["last_pass_ms"],
        "last_pass": _STATE["last_pass"],
        "errors": _STATE["errors"],
        "last_error": _STATE["last_error"],
        "next_due": {job: max(0, CADENCE[job] - (now - int(
            (_ledger().cursor(f"learning:{job}") or {})
            .get("cursor_ts") or 0)))
            for job in CADENCE},
        "budget_s": PASS_BUDGET_S,
        # Operational, not analytical: whether the current assessment
        # version has reached every stored scan. `.213` made the cursor
        # version-aware and there was then no way to tell from outside
        # whether the backfill had run, because a finished catch-up and a
        # query matching nothing both report zero.
        "scan_assessment": {
            **(dataset.assessment_catch_up() or {}),
            "last_pass": (_STATE["last_pass"].get("jobs") or {}).get("assess"),
            "errors": _STATE["errors"],
        },
        # Phase 7. Every figure here is a COUNT over an indexed column --
        # `/health` is polled and a block that walked a table would turn the
        # one window into the bot into the reason it is slow.
        "lifecycle": _lifecycle_health(),
        "note": c.NOTE,
    }


@safe({"error": "unavailable"})
def _lifecycle_health() -> dict:
    """The model lifecycle, cheap. §29.

    Wrapped separately from `health()` so a fault in the newest block costs
    the older ones nothing: `health()` is itself `@safe({})`, and an
    exception raised inside it would empty the WHOLE learning block rather
    than this corner of it.
    """
    from . import candidates, datasets, drift, lifecycle, promotion, replay

    ds = datasets.health() or {}
    mods = candidates.health() or {}
    promo = promotion.health() or {}
    dr = drift.health() or {}
    by = mods.get("by_status") or {}
    return {
        "autotrain": c.autotrain(),
        "dataset_versions": ds.get("datasets", 0),
        "datasets_ready": ds.get("ready", 0),
        "candidate_models": int(by.get(c.CANDIDATE) or 0),
        "shadow_models": int(by.get(c.SHADOW) or 0),
        "validated_models": int(by.get(c.VALIDATED) or 0),
        "promotion_pending": promo.get("promotion_pending", 0),
        "active_shadow": promo.get("active_shadow", 0),
        "active_production": promo.get("active_production", 0),
        "promotion_enabled": promo.get("promotion_enabled", False),
        "rejected": int(by.get(c.REJECTED) or 0),
        "retired": int(by.get(c.RETIRED) or 0),
        # §13. Four counts over `ix_lpred_oos`, so an operator can see
        # whether "shadow evaluated" has anything real behind it without
        # opening a page.
        "shadow": promo.get("shadow") or {},
        "retrain_candidate": dr.get("retrain_candidate", 0),
        "drift": dr.get("by_state") or {},
        "replays": (replay.health() or {}).get("replays", 0),
        "steps": lifecycle.STEPS,
        "no_alert_path": c.no_alert_path(),
    }


def reset_for_tests() -> None:
    _STATE.update({"passes": 0, "started_at": 0, "errors": 0,
                   "last_error": None, "last_pass": {}, "last_pass_ts": None,
                   "last_pass_ms": None})


POLL_S = 45.0
OFF_POLL_S = 300.0
ERROR_BACKOFF_S = 120.0


async def worker(stop: asyncio.Event | None = None,
                 poll: float = POLL_S) -> None:
    """The long-lived loop. Idles, backs off, and never raises.

    Nothing downstream is waiting on it, so it polls slowly and yields the
    moment its budget is spent. A learning layer that made the webhook wait
    would be a learning layer somebody switches off.
    """
    while not (stop and stop.is_set()):
        if not c.enabled():
            await asyncio.sleep(OFF_POLL_S)
            continue
        try:
            got = await pass_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:                               # noqa: BLE001
            _STATE["errors"] += 1
            _STATE["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
            print("[learning]", _STATE["last_error"])
            await asyncio.sleep(ERROR_BACKOFF_S)
            continue
        if got.get("jobs"):
            print(f"[learning] {', '.join(got['jobs'])} in {got.get('ms')}ms")
        await asyncio.sleep(poll)
