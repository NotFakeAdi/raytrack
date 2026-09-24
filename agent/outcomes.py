"""What followed an investigation. Measured, never graded.

§6-§10. An investigation says something about a moment; this says what
happened afterwards. The two are kept apart on purpose:

  * **The decision is immutable.** An evaluation is a row in its own table,
    never an edit to the investigation. A decision that could be revised
    once the answer arrived would not be a record of what was said
    beforehand.
  * **A MATURE evaluation is immutable too.** Once a window has closed the
    answer cannot improve, and a measurement that moved afterwards would not
    be a measurement of that window.
  * **There is no RIGHT and no WRONG.** Those need a decision rule nobody
    has stated -- what return counts as vindicating a WATCH? over what
    horizon? against what baseline? -- and inventing one here would be the
    exercise answering its own question. There are distributions, with their
    samples and their denominators, and a person reads them.

Nothing is reimplemented. `learning.outcomes.evaluate` has measured eight
horizons over five families since Phase 4, and an investigation is turned
into the example-shaped dict it already takes. A second outcome engine would
disagree with the first about what a 24h return is.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe

from . import contract as c

EVALUATOR_VERSION = 1

# Bounded. An evaluation reads a stored market series and writes a handful
# of rows; the ceiling is here so a backlog is worked through over passes
# rather than in one that holds the worker.
PER_PASS = c._int_env("AGENT_EVAL_PER_PASS", 20)

# A group smaller than this is reported and never compared. The same floor
# the assessment-outcome layer uses, for the same reason: two groups of nine
# always differ.
MIN_GROUP = 20

OBSERVATIONAL = (
    "these are outcome distributions conditioned on what an investigation "
    "decided. They are not a measure of whether it was right -- that needs "
    "a decision rule nobody has stated -- and nothing here is evidence that "
    "the decision caused the outcome")

NOT_ACCURACY = (
    "no figure here is an accuracy, a hit rate or a win rate. A decision is "
    "a reading of what could be found, and what followed it is a separate "
    "fact")

# The aggregate word on the investigation row. It summarises; it never
# conceals which horizons are mature, because the rows are on the detail
# page beside it.
NOT_EVALUABLE = "NOT_EVALUABLE"


def _now() -> int:
    return int(time.time())


def _as_example(row: dict) -> dict:
    """An investigation, in the shape `learning.outcomes` already takes.

    `entity_type` and the two clocks are what that module reads. The
    subject becomes `token` or `wallet` so the right outcome families fire:
    a wallet investigation cannot be graded on a token's forward return.
    """
    from learning import contract as lc

    kind = (row.get("subject_type") or "").lower()
    ex = {
        "chain": row.get("chain"),
        "reference_ts": int(row.get("reference_ts") or 0),
        "as_of_world": lc.AS_OF_KNOWLEDGE,
        "entity_type": lc.E_WALLET if kind == "wallet" else lc.E_TOKEN,
        "entity_id": row.get("subject_id"),
        "token": None if kind == "wallet" else row.get("subject_id"),
        "wallet": row.get("subject_id") if kind == "wallet" else None,
    }
    return ex


@safe({"written": 0, "state": c.UNAVAILABLE})
def evaluate_one(inv_id: int, *, now: int | None = None) -> dict:
    """Measure what followed one investigation. Idempotent; MATURE is final."""
    from learning import contract as lc
    from learning import outcomes as lout

    now = int(now or _now())
    row = engine.one(
        "SELECT id, chain, subject_type, subject_id, reference_ts, decision, "
        "status FROM agent_investigations WHERE id=?", (int(inv_id),))
    if not row:
        return {"written": 0, "state": c.UNAVAILABLE, "why": "no such row"}
    if row.get("status") != c.COMPLETED:
        return {"written": 0, "state": c.UNAVAILABLE,
                "why": "an unfinished investigation has nothing to follow"}

    # A subject nothing could be measured about is NOT_EVALUABLE, which is
    # its own state. It is not a failure and it is not an absent outcome.
    if not row.get("reference_ts") or not row.get("subject_id"):
        _set_status(inv_id, NOT_EVALUABLE, now,
                    "the investigation has no subject or no reference time, "
                    "so there is no window to measure")
        return {"written": 0, "state": NOT_EVALUABLE}

    ex = _as_example(dict(row))
    rows = lout.evaluate(ex, now=now) or []
    if not rows:
        _set_status(inv_id, NOT_EVALUABLE, now,
                    "no outcome family applies to this subject")
        return {"written": 0, "state": NOT_EVALUABLE}

    # What is already settled. A MATURE row is never recomputed: the window
    # has closed and a later reading of it would be a reading of a different
    # window.
    settled = {(r["metric"], r["horizon"]) for r in (engine.query(
        "SELECT metric, horizon FROM agent_evaluations "
        "WHERE investigation_id=? AND maturity=?",
        (int(inv_id), lc.MATURE)) or [])}

    written = 0
    for r in rows:
        key = (r["metric"], r["horizon"])
        if key in settled:
            continue
        written += 1 if _write(inv_id, row, r, now) else 0

    overall, longest = lout.maturity_of(ex, rows)
    _set_status(inv_id, overall, now,
                f"{len([r for r in rows if r['maturity'] == lc.MATURE])} of "
                f"{len(rows)} measurements have matured",
                longest=longest, rows=rows)
    return {"written": written, "measured": len(rows), "state": overall,
            "matured_at": longest}


@safe(False)
def _write(inv_id: int, inv: dict, r: dict, now: int) -> bool:
    """One evaluation row. Upsert on identity; a MATURE row stays put.

    The guard is in the SQL as well as in the caller. A second writer
    arriving from anywhere must not be able to move a settled measurement,
    and a check that lives only in the caller is a check one caller can
    skip.
    """
    from learning import contract as lc

    meta = lc.METRICS.get(r["metric"]) or {}
    return bool(engine.execute(
        "INSERT INTO agent_evaluations(investigation_id,chain,subject_type,"
        "subject_id,decision,metric,horizon,value,reference,observed,sample,"
        "denominator,source,maturity,data_state,reference_ts,due_ts,"
        "outcome_ts,evaluated_at,evaluator_version) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (investigation_id, metric, horizon) DO UPDATE SET "
        "value=CASE WHEN agent_evaluations.maturity=? THEN "
        "agent_evaluations.value ELSE excluded.value END, "
        "observed=CASE WHEN agent_evaluations.maturity=? THEN "
        "agent_evaluations.observed ELSE excluded.observed END, "
        "maturity=CASE WHEN agent_evaluations.maturity=? THEN "
        "agent_evaluations.maturity ELSE excluded.maturity END, "
        "data_state=CASE WHEN agent_evaluations.maturity=? THEN "
        "agent_evaluations.data_state ELSE excluded.data_state END, "
        "sample=excluded.sample, outcome_ts=excluded.outcome_ts, "
        "evaluated_at=excluded.evaluated_at",
        (int(inv_id), inv.get("chain"), inv.get("subject_type"),
         inv.get("subject_id"), inv.get("decision") or c.INSUFFICIENT_EVIDENCE,
         r["metric"], r["horizon"], r.get("value"), r.get("reference"),
         r.get("observed"), int(r.get("samples") or 0),
         # The denominator travels with the number. A figure whose
         # denominator lives in a wiki is a figure nobody can check.
         (meta.get("denominator") or "not stated")[:200],
         r.get("source") or meta.get("source") or "",
         r["maturity"], r.get("data_state") or c.UNKNOWN,
         int(inv.get("reference_ts") or 0), r.get("due_ts"),
         r.get("reading_ts"), now, EVALUATOR_VERSION,
         lc.MATURE, lc.MATURE, lc.MATURE, lc.MATURE), write=True))


@safe(False)
def _set_status(inv_id: int, status: str, now: int, why: str, *,
                longest=None, rows=None) -> bool:
    """The aggregate word, and the detail behind it.

    The summary never conceals which horizons are mature -- the per-horizon
    breakdown goes in the same column, so a reader who sees PARTIAL can see
    immediately which half it is.
    """
    from learning import contract as lc

    by_horizon = {}
    for r in (rows or []):
        by_horizon.setdefault(r["horizon"], {})[r["metric"]] = r["maturity"]
    detail = {
        "why": why, "evaluated_at": now, "evaluator": EVALUATOR_VERSION,
        "matured_at": longest,
        "by_horizon": by_horizon,
        "mature": len([r for r in (rows or []) if r["maturity"] == lc.MATURE]),
        "not_mature": len([r for r in (rows or [])
                           if r["maturity"] == lc.M_NOT_MATURE]),
        "unavailable": len([r for r in (rows or [])
                            if r["maturity"] == lc.M_UNAVAILABLE]),
        "not_accuracy": NOT_ACCURACY,
    }
    # ONLY these two columns. The decision, the evidence and the self-check
    # are never touched by anything in this module.
    return bool(engine.execute(
        "UPDATE agent_investigations SET outcome_status=?, outcome=?, "
        "updated_at=? WHERE id=?",
        (status, engine.encode(detail), now, int(inv_id)), write=True))


@safe({"read": 0})
def evaluate_pass(limit: int = PER_PASS, now: int | None = None) -> dict:
    """Bounded, cursor-backed, resumable.

    Picks investigations whose outcomes are not settled -- never evaluated,
    or evaluated while still waiting. A fully MATURE investigation is not
    read again, which is what stops the pass re-measuring the same closed
    windows for ever.
    """
    from learning import contract as lc

    now = int(now or _now())
    rows = engine.query(
        "SELECT id FROM agent_investigations "
        "WHERE status=? AND reference_ts > 0 "
        "  AND (outcome_status IS NULL OR outcome_status IN (?, ?)) "
        "ORDER BY id ASC LIMIT ?",
        (c.COMPLETED, lc.M_NOT_MATURE, lc.M_PARTIAL, int(limit))) or []
    m = {"read": len(rows), "written": 0, "matured": 0, "waiting": 0,
         "not_evaluable": 0, "failed": 0}
    for r in rows:
        got = evaluate_one(int(r["id"]), now=now) or {}
        m["written"] += int(got.get("written") or 0)
        state = got.get("state")
        if state == lc.MATURE:
            m["matured"] += 1
        elif state in (lc.M_NOT_MATURE, lc.M_PARTIAL):
            m["waiting"] += 1
        elif state == NOT_EVALUABLE:
            m["not_evaluable"] += 1
        elif state == c.UNAVAILABLE:
            m["failed"] += 1
    return m


@safe([])
def for_investigation(inv_id: int) -> list:
    """The rows the detail page shows. Every one carries its denominator."""
    rows = engine.query(
        "SELECT metric, horizon, value, reference, observed, sample, "
        "denominator, source, maturity, data_state, due_ts, outcome_ts, "
        "evaluated_at FROM agent_evaluations WHERE investigation_id=? "
        "ORDER BY horizon, metric LIMIT 200", (int(inv_id),)) or []
    return [dict(r) for r in rows]


def _median(values: list):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    n = len(vals)
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2.0


@safe({})
def report(metric: str = "forward_return_pct", horizon: str = "24h",
           chain: str | None = None, days: int = 90) -> dict:
    """§10. What followed each decision -- as distributions, with samples.

    Deliberately NOT one number. "INVESTIGATE was right 64% of the time"
    would be read, repeated and acted on, and it means nothing: right about
    what, measured how, over which population, against whose threshold.
    """
    from learning import contract as lc

    since = _now() - int(days) * 86400
    where = ["metric=?", "horizon=?", "reference_ts>=?"]
    args: list = [metric, horizon, since]
    if chain:
        where.append("chain=?")
        args.append(chain)
    rows = engine.query(
        f"SELECT decision, value, maturity, data_state, chain, subject_type "
        f"FROM agent_evaluations WHERE {' AND '.join(where)} LIMIT 20000",
        tuple(args)) or []

    groups: dict = {}
    for r in rows:
        g = groups.setdefault(r["decision"], {
            "observations": 0, "measured": [], "not_mature": 0,
            "unavailable": 0, "partial": 0})
        g["observations"] += 1
        if r["maturity"] == lc.MATURE and r["value"] is not None:
            g["measured"].append(float(r["value"]))
        elif r["maturity"] == lc.M_NOT_MATURE:
            g["not_mature"] += 1
        elif r["maturity"] == lc.M_UNAVAILABLE:
            g["unavailable"] += 1
        else:
            g["partial"] += 1

    out = {}
    for name, g in groups.items():
        vals = g["measured"]
        out[name] = {
            "observations": g["observations"],
            "sample": len(vals),
            "median": _median(vals),
            "above_zero": len([v for v in vals if v > 0]) or 0,
            "positive_share": (len([v for v in vals if v > 0]) / len(vals)
                               if vals else None),
            "not_mature": g["not_mature"],
            "unavailable": g["unavailable"],
            "partial": g["partial"],
            # NOT_MATURE and UNAVAILABLE stay in the denominator. Dropping
            # them would condition every figure on the token still being
            # quotable, which correlates with the outcome.
            "denominator": (
                f"{len(vals)} measured of {g['observations']} investigations "
                f"that decided {name}. The {g['not_mature']} not yet mature "
                f"and {g['unavailable']} unquotable stay in the count"),
            "meaningful": len(vals) >= MIN_GROUP,
        }
    comparable = [k for k, v in out.items() if v["meaningful"]]
    return {
        "metric": metric, "horizon": horizon, "chain": chain or "all",
        "population": "agent investigations",
        "window_days": days,
        "by_decision": out,
        "min_group": MIN_GROUP,
        "comparison_possible": len(comparable) >= 2,
        "why_not_comparable": (
            "" if len(comparable) >= 2 else
            f"fewer than two decisions reached {MIN_GROUP} measured "
            f"outcomes, so the groups are printed and not compared"),
        "metric_definition": lc.METRICS.get(metric),
        "horizons": [h for h, _s in lc.HORIZONS],
        "metrics": sorted(lc.METRICS),
        "decisions": list(c.DECISIONS),
        "observational": OBSERVATIONAL,
        "not_accuracy": NOT_ACCURACY,
        "state": lc.AVAILABLE if rows else lc.INSUFFICIENT_DATA,
    }


@safe({})
def health() -> dict:
    """§16. Grouped counts only -- cheap enough for every poll."""
    by_status = {r["outcome_status"]: r["n"] for r in (engine.query(
        "SELECT outcome_status, COUNT(*) AS n FROM agent_investigations "
        "WHERE outcome_status IS NOT NULL GROUP BY outcome_status") or [])}
    by_maturity = {r["maturity"]: r["n"] for r in (engine.query(
        "SELECT maturity, COUNT(*) AS n FROM agent_evaluations "
        "GROUP BY maturity") or [])}
    pending = engine.scalar(
        "SELECT COUNT(*) AS n FROM agent_investigations "
        "WHERE status=? AND outcome_status IS NULL", (c.COMPLETED,),
        default=0)
    return {
        "pending": int(pending or 0),
        "by_status": by_status,
        "evaluations": by_maturity,
        "mature": by_maturity.get("MATURE", 0),
        "partial": by_status.get("PARTIAL", 0),
        "unavailable": by_status.get("UNAVAILABLE", 0),
        "not_evaluable": by_status.get(NOT_EVALUABLE, 0),
        "evaluator": EVALUATOR_VERSION,
        "not_accuracy": NOT_ACCURACY,
    }
