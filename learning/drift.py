"""Has the world moved under a model? Four questions, one recommendation.

The recommendation is `RETRAIN_CANDIDATE` and there is nothing above it.
There is no `RETRAIN_NOW` in the vocabulary, for the same reason there was
no `ACTIVE` before Phase 7: the word would be the whole of the mechanism,
and somebody would wire it up. A drift row is a sentence on a page.

Four kinds, kept apart because they fail differently and a single "drift
score" over them would be the universal model score this layer refuses to
build, wearing a different hat:

- **PERFORMANCE** -- recent matured shadow predictions against the metric
  the model was measured at on its own holdout.
- **TARGET** -- has the base rate itself moved? A model can look worse
  simply because the thing it predicts got rarer, and that is a different
  problem with a different fix.
- **COVERAGE** -- are the feature families still arriving? A model fitted
  when the deployer family was 90% AVAILABLE and running when it is 20% is
  reading mostly fill values.
- **SIGNAL** -- §15. Whether HAVING a family of evidence still relates to
  the outcome the way it did. Note the claim carefully: this measures the
  presence of the evidence, not its content, and it is a relationship
  rather than a cause. Nothing here says a signal stopped working; it says
  the gap between "we had this" and "we did not" narrowed.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe
from . import contract as c
from . import datasets as D
from . import models as M

K_PERFORMANCE = "PERFORMANCE"
K_TARGET = "TARGET"
K_COVERAGE = "COVERAGE"
K_SIGNAL = "SIGNAL"
KINDS = (K_PERFORMANCE, K_TARGET, K_COVERAGE, K_SIGNAL)

# How far back "recent" reaches when nothing says otherwise.
RECENT_S = 30 * 86400

# The positive rule as SQL, from a FIXED dict. `positive_when` comes off the
# target spec and an f-string would be a comparison operator reaching the
# query from a table somebody can edit.
POSITIVE_SQL = {
    "> 0": "o.value > 0",
    "== 1": "o.value >= 0.5",
    "== 0": "o.value < 0.5",
}


def _now() -> int:
    return int(time.time())


def _pct_change(recent, reference):
    """Relative move, or None. None when there is nothing to move FROM.

    Dividing by a reference of zero would produce an infinity a reader sees
    as enormous drift, and a reference of None is a measurement that was
    never taken -- which is not a stable model, it is an unknown one.
    """
    if recent is None or reference is None:
        return None
    if not reference:
        return None
    return round(100.0 * (float(recent) - float(reference))
                 / abs(float(reference)), 2)


def _state(delta_pct, recent_sample: int) -> tuple[str, str]:
    """NONE, WATCH or RETRAIN_CANDIDATE, and the sentence behind it."""
    if recent_sample < c.DRIFT_MIN_SAMPLE:
        return c.DRIFT_WATCH, (
            f"{recent_sample} recent observations, under the "
            f"{c.DRIFT_MIN_SAMPLE} this layer will read a move from. Too "
            f"few to say anything, which is not the same as nothing moved")
    if delta_pct is None:
        return c.DRIFT_WATCH, ("there is no earlier measurement to compare "
                               "against, so the move is unknown rather than "
                               "zero")
    if abs(delta_pct) >= c.RETRAIN_DRIFT_PCT:
        return c.RETRAIN_CANDIDATE, (
            f"moved {delta_pct:+.1f}%, past the {c.RETRAIN_DRIFT_PCT}% this "
            f"layer flags. That is a SUGGESTION on a page: nothing retrains, "
            f"and an operator decides whether a new dataset is worth building")
    return c.DRIFT_NONE, f"moved {delta_pct:+.1f}%, inside the band"


@safe(None)
def _write(model: dict, kind: str, subject: str, *, recent_n: int,
           reference_n, recent, reference, delta, state: str, why: str,
           detail: dict, frm: int, to: int, now: int) -> None:
    engine.execute(
        "INSERT INTO learning_drift(model_key,model_id,kind,subject,metric,"
        "horizon,window_from,window_to,recent_sample,reference_sample,"
        "recent_value,reference_value,delta_pct,detail,state,why,observed_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (model_key, kind, subject, horizon, observed_at) "
        "DO NOTHING",
        (model["model_key"], int(model["id"]), kind, subject,
         (M.TARGETS.get(model["target"]) or {}).get("metric"),
         model.get("horizon"), frm, to, int(recent_n),
         (int(reference_n) if reference_n is not None else None),
         recent, reference, delta, engine.encode(detail), state,
         (why or "")[:400], now), write=True)


# ------------------------------------------------------------ the policy ---

@safe({})
def policy(model_key: str, now: int | None = None) -> dict:
    """Whether a RETRAIN would even be worth considering. Conservative.

    Three conditions and all three reported whether or not they pass, so
    "not yet" is a number rather than a silence. A recommendation is never
    an action: the honest output of this function most of the time is that
    nothing has changed enough to bother.
    """
    now = int(now or _now())
    model = M.load(str(model_key))
    if not model:
        return {"state": c.DRIFT_NONE, "why": f"no model {model_key!r}"}
    ds = D.get(int(model["dataset_id"])) if model.get("dataset_id") else None
    cutoff = int(model.get("training_cutoff") or 0)
    spec = M.TARGETS.get(model["target"]) or {}

    new_mature = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_examples e "
        "JOIN learning_outcomes o ON o.example_id = e.id "
        "WHERE o.metric = ? AND o.horizon = ? AND o.maturity = ? "
        "AND e.eligibility = ? AND e.reference_ts > ?",
        (spec.get("metric"), spec.get("horizon"), c.MATURE, c.ELIGIBLE,
         cutoff), default=0) or 0
    elapsed = max(0, now - int(model.get("created_at") or now))
    worst = engine.one(
        "SELECT state, kind, subject, delta_pct FROM learning_drift "
        "WHERE model_key = ? AND state = ? ORDER BY observed_at DESC LIMIT 1",
        (str(model_key), c.RETRAIN_CANDIDATE)) or {}

    reasons = {
        "new_mature_examples": {
            "measured": int(new_mature), "threshold": c.RETRAIN_MIN_NEW_MATURE,
            "passes": int(new_mature) >= c.RETRAIN_MIN_NEW_MATURE},
        "elapsed_seconds": {
            "measured": elapsed, "threshold": c.RETRAIN_MIN_ELAPSED_S,
            "passes": elapsed >= c.RETRAIN_MIN_ELAPSED_S},
        "drift_flagged": {
            "measured": ({"kind": worst.get("kind"),
                          "subject": worst.get("subject"),
                          "delta_pct": worst.get("delta_pct")}
                         if worst else None),
            "threshold": f"any {c.RETRAIN_CANDIDATE} row",
            "passes": bool(worst)},
    }
    # Data AND time, or a flagged drift. Requiring both of the first two
    # stops a busy week producing a retrain suggestion every day; allowing
    # drift alone stops a quiet one hiding a model that has stopped working.
    recommend = ((reasons["new_mature_examples"]["passes"]
                  and reasons["elapsed_seconds"]["passes"])
                 or reasons["drift_flagged"]["passes"])
    return {
        "model_key": str(model_key),
        "state": c.RETRAIN_CANDIDATE if recommend else c.DRIFT_NONE,
        "reasons": reasons,
        "dataset_id": model.get("dataset_id"),
        "dataset_population": (ds or {}).get("population"),
        "why": ("enough has changed that an operator might want to BUILD A "
                "NEW DATASET VERSION and fit a new candidate. Nothing here "
                "retrains, and nothing here promotes" if recommend
                else "not enough new matured data, not enough time, and no "
                     "flagged drift"),
        "what_happens_next": ("nothing, until a person asks for it. This is "
                              "a recommendation on a page"),
    }


# ---------------------------------------------------------- the four kinds --

@safe({})
def observe(model_key: str, *, recent_s: int = RECENT_S,
            now: int | None = None) -> dict:
    """Measure all four kinds for one model and record what was found."""
    now = int(now or _now())
    model = M.load(str(model_key))
    if not model:
        return {"ok": False, "why": f"no model {model_key!r}"}
    ds = D.get(int(model["dataset_id"])) if model.get("dataset_id") else None
    if not ds:
        return {"ok": False,
                "why": "this model has no frozen dataset, so there is no "
                       "earlier measurement for a recent one to differ from"}
    spec = M.TARGETS.get(model["target"]) or {}
    frm, to = now - int(recent_s), now
    found = [
        _performance(model, ds, spec, frm, to, now),
        _target(model, ds, spec, frm, to, now),
        _coverage(model, ds, frm, to, now),
    ] + _signal(model, ds, spec, frm, to, now)

    worst = c.DRIFT_NONE
    for f in found:
        if f.get("state") == c.RETRAIN_CANDIDATE:
            worst = c.RETRAIN_CANDIDATE
        elif f.get("state") == c.DRIFT_WATCH and worst == c.DRIFT_NONE:
            worst = c.DRIFT_WATCH
    M.record_lineage(str(model_key), drift_state=worst)
    return {"ok": True, "model_key": str(model_key), "state": worst,
            "observations": found, "window": {"from": frm, "to": to},
            "policy": policy(str(model_key), now=now),
            "why": ("drift produces a recommendation and never an action. "
                    "There is no RETRAIN_NOW in this vocabulary")}


def _performance(model: dict, ds: dict, spec: dict, frm: int, to: int,
                 now: int) -> dict:
    """Recent matured shadow predictions against the holdout measurement."""
    is_class = spec.get("kind") == c.EVAL_CLASSIFICATION
    rule = POSITIVE_SQL.get(spec.get("positive_when") or "> 0")
    rows = engine.query(
        "SELECT p.probability, p.prediction, p.outcome_value "
        "FROM learning_predictions p WHERE p.model_id = ? "
        "AND p.outcome_maturity = ? AND p.reference_ts BETWEEN ? AND ? "
        "LIMIT 4000",
        (int(model["id"]), c.MATURE, frm, to)) or []
    ref_row = engine.one(
        "SELECT metrics, sample FROM learning_evaluations "
        "WHERE model_id = ? AND split = ? LIMIT 1",
        (int(model["id"]), "HOLDOUT:COMBINED")) or {}
    ref_metrics = engine.decode(ref_row.get("metrics")) or {}

    if is_class:
        pairs = [(1.0 if _positive(r["outcome_value"], rule) else 0.0,
                  float(r["probability"] or 0.0)) for r in rows
                 if r.get("outcome_value") is not None]
        from . import evaluation as ev
        got = ev.classification([y for y, _p in pairs],
                                [p for _y, p in pairs]) if pairs else {}
        recent, reference, name = (got.get("roc_auc"),
                                   ref_metrics.get("roc_auc"), "roc_auc")
    else:
        from . import evaluation as ev
        pairs = [(float(r["outcome_value"]), float(r["prediction"] or 0.0))
                 for r in rows if r.get("outcome_value") is not None]
        got = ev.regression([a for a, _p in pairs],
                            [p for _a, p in pairs]) if pairs else {}
        recent, reference, name = (got.get("mae"), ref_metrics.get("mae"),
                                   "mae")

    delta = _pct_change(recent, reference)
    state, why = _state(delta, len(pairs))
    _write(model, K_PERFORMANCE, name, recent_n=len(pairs),
           reference_n=ref_row.get("sample"), recent=recent,
           reference=reference, delta=delta, state=state, why=why,
           detail={"metric": name, "recent": got, "holdout": ref_metrics},
           frm=frm, to=to, now=now)
    return {"kind": K_PERFORMANCE, "subject": name, "recent": recent,
            "reference": reference, "delta_pct": delta, "sample": len(pairs),
            "state": state, "why": why}


def _positive(value, rule: str) -> bool:
    if value is None:
        return False
    if rule == "o.value >= 0.5":
        return float(value) >= 0.5
    if rule == "o.value < 0.5":
        return float(value) < 0.5
    return float(value) > 0


def _target(model: dict, ds: dict, spec: dict, frm: int, to: int,
            now: int) -> dict:
    """Has the base rate itself moved?

    A model looking worse because its target got rarer is a different
    problem from a model that stopped working, and an operator handed one
    number cannot tell them apart.
    """
    rule = POSITIVE_SQL.get(spec.get("positive_when") or "> 0")
    if not rule:
        return {"kind": K_TARGET, "state": c.DRIFT_WATCH,
                "why": "the target has no positive rule this layer knows"}
    got = engine.one(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN " + rule + " THEN 1 ELSE 0 END) "
        "AS pos FROM learning_outcomes o JOIN learning_examples e "
        "ON e.id = o.example_id WHERE o.metric = ? AND o.horizon = ? "
        "AND o.maturity = ? AND e.eligibility = ? "
        "AND e.reference_ts BETWEEN ? AND ?",
        (spec.get("metric"), spec.get("horizon"), c.MATURE, c.ELIGIBLE,
         frm, to)) or {}
    n = int(got.get("n") or 0)
    recent = (float(got.get("pos") or 0) / n) if n else None
    member_n = int(ds.get("member_n") or 0)
    reference = ((float(ds.get("positives_n") or 0) / member_n)
                 if member_n else None)
    delta = _pct_change(recent, reference)
    state, why = _state(delta, n)
    _write(model, K_TARGET, "base_rate", recent_n=n, reference_n=member_n,
           recent=recent, reference=reference, delta=delta, state=state,
           why=why, detail={"recent_positives": int(got.get("pos") or 0),
                            "dataset_positives": ds.get("positives_n")},
           frm=frm, to=to, now=now)
    return {"kind": K_TARGET, "subject": "base_rate", "recent": recent,
            "reference": reference, "delta_pct": delta, "sample": n,
            "state": state, "why": why}


def _coverage(model: dict, ds: dict, frm: int, to: int, now: int) -> dict:
    """Are the feature families still arriving at the rate they were?

    One row, not one per family, because the question an operator asks is
    "is the input still the same shape" -- the per-family numbers are in
    `detail` for whoever wants them.
    """
    rows = engine.query(
        "SELECT f.family, f.data_state, COUNT(*) AS n "
        "FROM learning_features f JOIN learning_examples e "
        "ON e.id = f.example_id WHERE f.feature_version = ? "
        "AND e.reference_ts BETWEEN ? AND ? GROUP BY f.family, f.data_state",
        (c.FEATURE_SCHEMA_VERSION, frm, to)) or []
    recent_by: dict = {}
    for r in rows:
        fam = recent_by.setdefault(r["family"], {"total": 0, "available": 0})
        fam["total"] += int(r["n"] or 0)
        if r["data_state"] == c.AVAILABLE:
            fam["available"] += int(r["n"] or 0)

    was = ds.get("coverage") or {}
    detail, worst_delta, sample = {}, None, 0
    for fam, got in recent_by.items():
        now_pct = (100.0 * got["available"] / got["total"]
                   if got["total"] else None)
        then_pct = (was.get(fam) or {}).get("available_pct")
        d = _pct_change(now_pct, then_pct)
        detail[fam] = {"recent_available_pct": (round(now_pct, 1)
                                                if now_pct is not None
                                                else None),
                       "dataset_available_pct": then_pct,
                       "delta_pct": d, "sample": got["total"]}
        sample = max(sample, got["total"])
        if d is not None and (worst_delta is None or abs(d) > abs(worst_delta)):
            worst_delta = d
    state, why = _state(worst_delta, sample)
    _write(model, K_COVERAGE, "families", recent_n=sample,
           reference_n=ds.get("member_n"), recent=None, reference=None,
           delta=worst_delta, state=state, why=why, detail=detail,
           frm=frm, to=to, now=now)
    return {"kind": K_COVERAGE, "subject": "families",
            "delta_pct": worst_delta, "sample": sample, "state": state,
            "why": why, "families": detail}


def _signal(model: dict, ds: dict, spec: dict, frm: int, to: int,
            now: int) -> list:
    """§15. Does HAVING a family of evidence still relate to the outcome?

    Read the claim exactly. This compares the positive rate among examples
    where a family was AVAILABLE with the rate where it was not, over a
    recent window and over the dataset's own window, and reports how the
    gap moved. It is about the PRESENCE of the evidence rather than its
    content, and it is a relationship, not a cause: a narrowing gap says
    this bot's coverage stopped separating outcomes, which could equally be
    the market changing, the coverage improving everywhere, or the signal
    decaying. Nothing here picks between those.
    """
    rule = POSITIVE_SQL.get(spec.get("positive_when") or "> 0")
    if not rule:
        return []

    def gap(lo: int, hi: int) -> dict:
        rows = engine.query(
            "SELECT f.family, f.data_state, COUNT(*) AS n, "
            "SUM(CASE WHEN " + rule + " THEN 1 ELSE 0 END) AS pos "
            "FROM learning_features f "
            "JOIN learning_examples e ON e.id = f.example_id "
            "JOIN learning_outcomes o ON o.example_id = f.example_id "
            "AND o.metric = ? AND o.horizon = ? "
            "WHERE o.maturity = ? AND e.eligibility = ? "
            "AND f.feature_version = ? AND e.reference_ts BETWEEN ? AND ? "
            "GROUP BY f.family, f.data_state",
            (spec.get("metric"), spec.get("horizon"), c.MATURE, c.ELIGIBLE,
             c.FEATURE_SCHEMA_VERSION, lo, hi)) or []
        out: dict = {}
        for r in rows:
            fam = out.setdefault(r["family"], {"with": [0, 0],
                                               "without": [0, 0]})
            side = "with" if r["data_state"] == c.AVAILABLE else "without"
            fam[side][0] += int(r["n"] or 0)
            fam[side][1] += int(r["pos"] or 0)
        return out

    recent = gap(frm, to)
    ref_from = int(ds.get("created_at") or 0) - 365 * 86400
    reference = gap(max(0, ref_from), int(ds.get("training_cutoff") or to))

    found = []
    for fam in sorted(set(recent) | set(reference)):
        r_now = _gap_pct(recent.get(fam))
        r_then = _gap_pct(reference.get(fam))
        n_now = sum(v[0] for v in (recent.get(fam) or {"a": [0, 0]}).values())
        delta = _pct_change(r_now, r_then)
        state, why = _state(delta, n_now)
        _write(model, K_SIGNAL, fam, recent_n=n_now,
               reference_n=sum(v[0] for v in
                               (reference.get(fam) or {"a": [0, 0]}).values()),
               recent=r_now, reference=r_then, delta=delta, state=state,
               why=why,
               detail={"recent": recent.get(fam),
                       "reference": reference.get(fam),
                       "measures": "the gap in positive rate between "
                                   "examples where this family was "
                                   "AVAILABLE and examples where it was "
                                   "not. Presence, not content, and a "
                                   "relationship rather than a cause"},
               frm=frm, to=to, now=now)
        found.append({"kind": K_SIGNAL, "subject": fam, "recent": r_now,
                      "reference": r_then, "delta_pct": delta,
                      "sample": n_now, "state": state, "why": why})
    return found


def _gap_pct(sides):
    """Positive rate with the family, minus the rate without it.

    None when either side is empty. A gap measured against nothing is not a
    gap of zero -- it is a comparison that was never possible.
    """
    if not sides:
        return None
    w, wo = sides.get("with") or [0, 0], sides.get("without") or [0, 0]
    if not w[0] or not wo[0]:
        return None
    return round(100.0 * (w[1] / w[0] - wo[1] / wo[0]), 2)


# ------------------------------------------------------------- the reading --

@safe([])
def listing(model_key: str | None = None, state: str | None = None,
            limit: int = 100) -> list:
    where, args = ["1 = 1"], []
    if model_key:
        where.append("model_key = ?")
        args.append(str(model_key))
    if state:
        where.append("state = ?")
        args.append(str(state))
    rows = engine.query(
        "SELECT * FROM learning_drift WHERE " + " AND ".join(where)
        + " ORDER BY observed_at DESC LIMIT ?",
        tuple(args) + (int(limit),)) or []
    return [{**dict(r), "detail": engine.decode(r.get("detail"))}
            for r in rows]


@safe({})
def health() -> dict:
    by_state = {r["state"]: r["n"] for r in engine.query(
        "SELECT state, COUNT(*) AS n FROM learning_drift GROUP BY state")
        or []}
    return {
        "observations": sum(by_state.values()),
        "by_state": by_state,
        "retrain_candidate": int(by_state.get(c.RETRAIN_CANDIDATE) or 0),
        "newest_at": engine.scalar(
            "SELECT MAX(observed_at) AS n FROM learning_drift",
            default=None),
        "why": c.DRIFT_MEANING[c.RETRAIN_CANDIDATE],
    }
