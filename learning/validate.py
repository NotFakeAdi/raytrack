"""What was said at T0, beside what happened. Evaluation only.

**The assessment is never touched.** Maturing outcomes produce rows in
`assessment_evaluations` and nothing else. An evaluation that mutated the
thing it evaluates would destroy the one property that makes any of this
evidence: that the reading existed before the outcome did.

Three rules this module is mostly made of, because the interesting failures
here are all failures of description rather than of arithmetic:

**It is not accuracy.** "Was CAUTION right?" is not a question with an answer
unless somebody first says right about what, measured how, over which
population. So the reports are outcome DISTRIBUTIONS conditioned on a
verdict, with the denominator attached, and the word accuracy appears
nowhere.

**It is not causal.** `WALLET_QUALITY=FAVORABLE` scans having a higher median
24h return is a fact about this bot's records. It is not evidence that wallet
quality moves prices, and every report carries the sentence saying so --
because a reader who is not told will supply the causal reading themselves.

**A difference is not a finding until the sample supports one.** Two groups of
nine differ by a lot, always. `MIN_GROUP` is the floor below which a
comparison is reported as insufficient rather than as a result, and the
counts are printed either way so the refusal can be checked.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe
from . import contract as c
from . import scan as ls

EVALUATOR_VERSION = 1
EVAL_JOB = "learning:evaluate"
EVAL_PER_PASS = 60

# A group smaller than this is reported, never compared. Nine observations
# of anything differ from nine of anything else.
MIN_GROUP = 20
# And a comparison needs both sides.
MIN_SIDES = 2

# The one sentence every report carries. Written once here so two pages
# cannot carry two different disclaimers.
OBSERVATIONAL = (
    "an observational relationship over this bot's own records, not a causal "
    "one and not a forecast. The population is what somebody chose to scan, "
    "so every figure is conditional on that choice"
)

NOT_ACCURACY = (
    "these are outcome distributions conditioned on what the assessment said, "
    "not an accuracy rate. There is no single number for whether a reading "
    "was right, because 'right' is not defined for a continuous forward "
    "return without first naming a threshold somebody chose"
)


def _now() -> int:
    return int(time.time())


def _median(xs):
    ordered = sorted(x for x in xs if x is not None)
    if not ordered:
        return None
    n = len(ordered)
    mid = n // 2
    return (ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2.0)


def _quartiles(xs):
    ordered = sorted(x for x in xs if x is not None)
    if len(ordered) < 4:
        return {"p25": None, "p75": None}
    return {"p25": ordered[len(ordered) // 4],
            "p75": ordered[(3 * len(ordered)) // 4]}


def summarise(values: list, *, label: str = "") -> dict:
    """A distribution with its denominator. Never a bare average.

    `positive_share` is included and deliberately not called a win rate: it
    is the share of measured outcomes above zero, which says nothing about
    what anybody would have made, and the threshold is stated rather than
    implied.
    """
    got = [v for v in values if v is not None]
    if not got:
        return {"sample": 0, "state": c.INSUFFICIENT_DATA,
                "why": f"no measured outcome in {label or 'this group'}"}
    above = sum(1 for v in got if v > 0)
    return {
        "sample": len(got),
        "median": _median(got),
        "mean": sum(got) / len(got),
        "min": min(got), "max": max(got),
        **_quartiles(got),
        "above_zero": above,
        "positive_share": above / len(got),
        "share_basis": "the share of MEASURED outcomes above zero. Not a win "
                       "rate, and not what anybody would have made",
        "state": c.AVAILABLE if len(got) >= MIN_GROUP else c.INSUFFICIENT,
    }


# ------------------------------------------------------------ the writing --

@safe({"written": 0})
def evaluate_pass(limit: int = EVAL_PER_PASS, now: int | None = None) -> dict:
    """Join matured outcomes to the assessment that preceded them.

    Bounded and resumable. A row already written for a MATURE outcome is
    never rewritten -- the pass re-reads only the assessments whose examples
    still have something that could change.
    """
    from autonomous.patterns import ledger

    now = now or _now()
    after = int((ledger.cursor(EVAL_JOB) or {}).get("cursor_id") or 0)

    # Assessments whose example has at least one outcome row that is not yet
    # recorded here as MATURE. The join is the bound: an assessment with
    # everything settled never comes back.
    rows = engine.query(
        "SELECT a.run_id, a.version, a.chain, a.token, a.assessment, a.axes, "
        "a.coverage, a.sample, a.reference_ts, e.id AS example_id "
        "FROM scan_assessments a "
        "JOIN learning_examples e ON e.origin='scan' AND e.origin_id=a.run_id "
        "WHERE a.run_id > ? AND EXISTS ("
        "  SELECT 1 FROM learning_outcomes o WHERE o.example_id = e.id "
        "  AND NOT EXISTS ("
        "    SELECT 1 FROM assessment_evaluations v WHERE v.run_id=a.run_id "
        "    AND v.version=a.version AND v.metric=o.metric "
        "    AND v.horizon=o.horizon AND v.maturity=?)) "
        "ORDER BY a.run_id ASC LIMIT ?",
        (after, c.MATURE, int(limit))) or []

    m = {"written": 0, "read": len(rows), "runs": 0, "mature": 0,
         "waiting": 0, "unavailable": 0, "failed": 0}
    reached = after
    for row in rows:
        try:
            n = _evaluate_one(dict(row), now, m)
            m["written"] += n
            m["runs"] += 1
            reached = max(reached, int(row["run_id"]))
        except Exception as e:                               # noqa: BLE001
            m["failed"] += 1
            m["last_error"] = f"{type(e).__name__}: {str(e)[:90]}"
            break
    # The cursor only moves past runs that produced no NEW mature rows; a
    # run whose 7d horizon is still open has to be revisited, so the cursor
    # deliberately trails the newest fully-settled run rather than the
    # newest run seen.
    settled = engine.scalar(
        "SELECT MAX(a.run_id) AS n FROM scan_assessments a WHERE a.run_id<=? "
        "AND NOT EXISTS (SELECT 1 FROM learning_outcomes o "
        "  JOIN learning_examples e ON e.id=o.example_id "
        "  WHERE e.origin='scan' AND e.origin_id=a.run_id AND o.maturity=?)",
        (reached, c.M_NOT_MATURE), default=after)
    if settled and int(settled) > after:
        ledger.advance(EVAL_JOB, ts=now, row_id=int(settled))
    m["cursor"] = int(settled or after)
    return m


def _evaluate_one(a: dict, now: int, m: dict) -> int:
    axes = engine.decode(a.get("axes")) or []
    sample = engine.decode(a.get("sample")) or {}
    # Frozen onto the evaluation, not re-read later: a report that fetched
    # the axes from the assessment would change when the rules did.
    axis_states = {ax.get("axis"): ax.get("state") for ax in axes
                   if isinstance(ax, dict)}
    outcomes = engine.query(
        "SELECT metric, horizon, value, reference, observed, samples, "
        "maturity, data_state, source, due_ts, measured_at "
        "FROM learning_outcomes WHERE example_id=?",
        (int(a["example_id"]),)) or []

    pending = []
    for o in outcomes:
        if o["maturity"] == c.MATURE:
            m["mature"] += 1
        elif o["maturity"] == c.M_NOT_MATURE:
            m["waiting"] += 1
        elif o["maturity"] == c.M_UNAVAILABLE:
            m["unavailable"] += 1
        pending.append((
            a["chain"], int(a["run_id"]), int(a["version"]), o["metric"],
            o["horizon"], a.get("token"), int(a["example_id"]),
            a["assessment"], engine.encode(axis_states), a.get("coverage"),
            sample.get("usable_wallets"), o["value"], o["reference"],
            o["observed"], o["samples"], o["maturity"], o["data_state"],
            o["source"], int(a["reference_ts"]), o["due_ts"],
            o["measured_at"], now, EVALUATOR_VERSION))
    if not pending:
        return 0
    # A MATURE row already here is never overwritten -- that is the whole
    # point of an evaluation record. Everything else may still move.
    ok = engine.executemany(
        "INSERT INTO assessment_evaluations(chain,run_id,version,metric,"
        "horizon,token,example_id,verdict,axes,coverage,usable_wallets,value,"
        "reference,observed,samples,maturity,data_state,source,reference_ts,"
        "due_ts,outcome_ts,evaluated_at,evaluator) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, run_id, version, metric, horizon) DO UPDATE SET "
        "value=CASE WHEN assessment_evaluations.maturity=? THEN "
        "assessment_evaluations.value ELSE excluded.value END, "
        "maturity=CASE WHEN assessment_evaluations.maturity=? THEN "
        "assessment_evaluations.maturity ELSE excluded.maturity END, "
        "observed=CASE WHEN assessment_evaluations.maturity=? THEN "
        "assessment_evaluations.observed ELSE excluded.observed END, "
        "data_state=excluded.data_state, outcome_ts=excluded.outcome_ts, "
        "evaluated_at=excluded.evaluated_at",
        [p + (c.MATURE, c.MATURE, c.MATURE) for p in pending])
    return len(pending) if ok else 0


# ------------------------------------------------------------ the reading --

@safe({})
def verdict_report(metric: str = "forward_return_pct", horizon: str = "24h",
                   chain: str | None = None, since: int = 0,
                   version: int | None = None) -> dict:
    """Outcome distribution for each verdict. NOT an accuracy table.

    Every group carries its own sample, and a group under `MIN_GROUP` is
    reported with its numbers and marked INSUFFICIENT rather than silently
    included in a comparison it cannot support.
    """
    # ONE ASSESSMENT VERSION AT A TIME. v1 and v2 are different rules, and
    # pooling them would produce a rate for a reading nothing ever made --
    # the same mistake as pooling the alert and scan populations, one layer
    # further in.
    version = int(ls.ASSESSMENT_VERSION if version is None else version)
    where, args = ["metric=?", "horizon=?", "reference_ts>=?", "version=?"], [
        metric, horizon, int(since), version]
    if chain:
        where.append("chain=?")
        args.append(chain)
    clause = " AND ".join(where)

    rows = engine.query(
        f"SELECT verdict, maturity, value, coverage, usable_wallets "
        f"FROM assessment_evaluations WHERE {clause} LIMIT 20000",
        tuple(args)) or []

    groups: dict = {}
    for r in rows:
        g = groups.setdefault(r["verdict"], {
            "measured": [], "mature": 0, "not_mature": 0, "unavailable": 0,
            "partial": 0, "not_computed": 0, "total": 0})
        g["total"] += 1
        key = {c.MATURE: "mature", c.M_NOT_MATURE: "not_mature",
               c.M_UNAVAILABLE: "unavailable", c.M_PARTIAL: "partial",
               c.NOT_COMPUTED: "not_computed"}.get(r["maturity"])
        if key:
            g[key] += 1
        if r["maturity"] == c.MATURE and r["value"] is not None:
            g["measured"].append(float(r["value"]))

    out = {}
    for verdict, g in groups.items():
        out[verdict] = {
            **summarise(g["measured"], label=verdict),
            "observations": g["total"],
            "mature": g["mature"], "not_mature": g["not_mature"],
            "unavailable": g["unavailable"], "partial": g["partial"],
            "not_computed": g["not_computed"],
            "denominator": (
                f"{len(g['measured'])} measured outcomes out of "
                f"{g['total']} observations that received this verdict. The "
                f"{g['not_mature']} not yet mature and the "
                f"{g['unavailable']} unquotable are NOT excluded from this "
                f"count -- they are why the two numbers differ"),
        }

    comparable = [v for v, s in out.items() if s.get("sample", 0) >= MIN_GROUP]
    return {
        "metric": metric, "horizon": horizon, "chain": chain or "all",
        "population": "scan", "assessment_version": version,
        "versions_are_not_pooled": (
            "every figure here is from assessment version "
            f"{version} alone. Another version is another set of rules, and "
            "a rate across both would describe a reading nothing ever made"),
        "by_verdict": out,
        "verdict_meaning": ls.ASSESSMENT_MEANING,
        "metric_definition": c.METRICS.get(metric, {}),
        "comparable_groups": comparable,
        "comparison_possible": len(comparable) >= MIN_SIDES,
        "min_group": MIN_GROUP,
        "why_not_comparable": (
            "" if len(comparable) >= MIN_SIDES else
            f"fewer than {MIN_SIDES} verdicts have {MIN_GROUP}+ measured "
            f"outcomes, so the groups are reported and not compared. Two "
            f"groups of nine always differ"),
        "not_accuracy": NOT_ACCURACY,
        "observational": OBSERVATIONAL,
        "state": c.AVAILABLE if comparable else c.INSUFFICIENT_DATA,
    }


@safe({})
def axis_report(metric: str = "forward_return_pct", horizon: str = "24h",
                since: int = 0, version: int | None = None) -> dict:
    """Each axis on its own: how often it could say anything, and what
    followed when it did.

    The states are unpacked in Python rather than stored one row per axis --
    nine axes times eight horizons times five metrics per scan is a table
    that grows faster than the thing it describes.
    """
    version = int(ls.ASSESSMENT_VERSION if version is None else version)
    rows = engine.query(
        "SELECT axes, maturity, value, coverage FROM assessment_evaluations "
        "WHERE metric=? AND horizon=? AND reference_ts>=? AND version=? "
        "LIMIT 20000", (metric, horizon, int(since), version)) or []

    axes: dict = {}
    for r in rows:
        states = engine.decode(r.get("axes")) or {}
        measured = (r["maturity"] == c.MATURE and r["value"] is not None)
        for axis, state in states.items():
            a = axes.setdefault(axis, {"by_state": {}, "observations": 0,
                                       "usable": 0, "unknown": 0})
            a["observations"] += 1
            if state == ls.AX_UNKNOWN:
                a["unknown"] += 1
            else:
                a["usable"] += 1
            g = a["by_state"].setdefault(state, {"measured": [], "total": 0})
            g["total"] += 1
            if measured:
                g["measured"].append(float(r["value"]))

    out = {}
    for axis, a in axes.items():
        states = {}
        for state, g in a["by_state"].items():
            states[state] = {
                **summarise(g["measured"], label=f"{axis}={state}"),
                "observations": g["total"],
                "denominator": (f"{len(g['measured'])} measured of "
                                f"{g['total']} observations in this state"),
            }
        comparable = [s for s, v in states.items()
                      if v.get("sample", 0) >= MIN_GROUP]
        out[axis] = {
            "asks": ls.AXIS_ASKS.get(axis, ""),
            "observations": a["observations"],
            "usable": a["usable"], "unknown": a["unknown"],
            "usable_share": (a["usable"] / a["observations"]
                             if a["observations"] else None),
            "by_state": states,
            "comparable_states": comparable,
            "comparison_possible": len(comparable) >= MIN_SIDES,
            "why_not_comparable": (
                "" if len(comparable) >= MIN_SIDES else
                f"fewer than {MIN_SIDES} states reached {MIN_GROUP} measured "
                f"outcomes"),
        }
    return {
        "metric": metric, "horizon": horizon, "population": "scan",
        "assessment_version": version,
        "by_axis": out,
        "axis_order": list(ls.AXES),
        "min_group": MIN_GROUP,
        "unknown_is_not_adverse": (
            "an axis in UNKNOWN could not see anything. It is reported as a "
            "coverage fact and never folded into an adverse group"),
        "not_accuracy": NOT_ACCURACY,
        "observational": OBSERVATIONAL,
        "state": c.AVAILABLE if out else c.INSUFFICIENT_DATA,
    }


@safe({})
def coverage_report(since: int = 0, version: int | None = None) -> dict:
    """Where the evidence is missing, per axis and per chain.

    The denominator is the AXIS COUNT and it is fixed: nine, always. A
    coverage figure whose denominator moved with the data would be
    incomparable between two scans, which is the one thing it is for.
    """
    version = int(ls.ASSESSMENT_VERSION if version is None else version)
    rows = engine.query(
        "SELECT chain, assessment, coverage, axes FROM scan_assessments "
        "WHERE reference_ts>=? AND version=? LIMIT 20000",
        (int(since), version)) or []

    per_axis: dict = {a: {"known": 0, "unknown": 0} for a in ls.AXES}
    per_chain: dict = {}
    coverages = []
    for r in rows:
        coverages.append(float(r["coverage"] or 0.0))
        ch = per_chain.setdefault(r["chain"], {"scans": 0, "coverage": []})
        ch["scans"] += 1
        ch["coverage"].append(float(r["coverage"] or 0.0))
        for ax in (engine.decode(r.get("axes")) or []):
            if not isinstance(ax, dict):
                continue
            name = ax.get("axis")
            if name not in per_axis:
                continue
            key = "unknown" if ax.get("state") == ls.AX_UNKNOWN else "known"
            per_axis[name][key] += 1

    return {
        "scans": len(rows),
        "assessment_version": version,
        "median_coverage": _median(coverages),
        "denominator": (
            f"{len(ls.AXES)} axes, fixed. Coverage is the share of them that "
            f"could be answered, and the denominator never moves with the "
            f"data -- a figure whose denominator changed would not be "
            f"comparable between two scans"),
        "axes_total": len(ls.AXES),
        "by_axis": {
            a: {**v,
                "observations": v["known"] + v["unknown"],
                "known_share": (v["known"] / (v["known"] + v["unknown"])
                                if (v["known"] + v["unknown"]) else None),
                # Whether a gap here can be closed by re-reading the scans
                # already stored, or only by observing new data. Without
                # this a reader takes one fixed axis as evidence that the
                # other two are also about to fill in.
                "recovery": ls.AXIS_RECOVERY.get(a)}
            for a, v in per_axis.items()},
        "recovery_meaning": ls.RECOVERY_MEANING,
        "recovery_note": (
            "a RETROACTIVELY_RECOVERABLE gap closes when the stored scans "
            "are re-assessed under the current version. A FUTURE_ONLY gap "
            "closes only as new rows are observed, because the evidence it "
            "reads carries no observation stamp before .212 and inventing "
            "one would be worse than the gap"),
        "unknown_by_recovery": {
            kind: {
                "unknown": sum(per_axis[a]["unknown"] for a in per_axis
                               if ls.AXIS_RECOVERY.get(a) == kind),
                "observations": sum(
                    per_axis[a]["known"] + per_axis[a]["unknown"]
                    for a in per_axis if ls.AXIS_RECOVERY.get(a) == kind),
                "axes": sorted(a for a in per_axis
                               if ls.AXIS_RECOVERY.get(a) == kind),
            }
            for kind in (ls.RECOVERY_RETROACTIVE, ls.RECOVERY_FUTURE_ONLY)},
        "by_chain": {k: {"scans": v["scans"],
                         "median_coverage": _median(v["coverage"])}
                     for k, v in per_chain.items()},
        "worst_axes": sorted(
            (a for a in per_axis if (per_axis[a]["known"]
                                     + per_axis[a]["unknown"])),
            key=lambda a: per_axis[a]["known"] / max(
                1, per_axis[a]["known"] + per_axis[a]["unknown"]))[:4],
        "state": c.AVAILABLE if rows else c.INSUFFICIENT_DATA,
    }


@safe({})
def health(version: int | None = None, horizon: str | None = None) -> dict:
    """What the evaluation layer has and has not managed to do.

    `version` and `horizon` narrow the counted set to the one the page is
    actually about. Without them these were all-time and version-POOLED on
    a page whose own tile reads "versions are never pooled" -- so the
    "Evaluations" figure, the maturity breakdown and "over N scans"
    described a superset of the table underneath them, and a reader
    comparing the two found numbers that could not both be right.

    The all-time figures are still what an unfiltered call returns, which
    is what the system-health surfaces want.
    """
    where, args = [], []
    if version is not None:
        where.append("version = ?")
        args.append(int(version))
    if horizon:
        where.append("horizon = ?")
        args.append(horizon)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    by_maturity = {r["maturity"]: r["n"] for r in (engine.query(
        f"SELECT maturity, COUNT(*) AS n FROM assessment_evaluations{w} "
        f"GROUP BY maturity", tuple(args)) or [])}
    return {
        "scope": {"version": version, "horizon": horizon},
        "evaluations": engine.scalar(
            f"SELECT COUNT(*) AS n FROM assessment_evaluations{w}",
            tuple(args), default=None),
        "runs": engine.scalar(
            f"SELECT COUNT(DISTINCT run_id) AS n FROM assessment_evaluations{w}",
            tuple(args), default=None),
        "by_maturity": by_maturity,
        "mature": by_maturity.get(c.MATURE, 0),
        "assessments": engine.scalar(
            "SELECT COUNT(*) AS n FROM scan_assessments", default=None),
        "by_version": {r["version"]: r["n"] for r in (engine.query(
            "SELECT version, COUNT(*) AS n FROM scan_assessments "
            "GROUP BY version") or [])},
        "current_version": ls.ASSESSMENT_VERSION,
        "evaluator": EVALUATOR_VERSION,
        "min_group": MIN_GROUP,
        "assessment_is_immutable": (
            "evaluations are separate rows. The assessment they evaluate is "
            "never touched, because a reading that changed after the outcome "
            "arrived would not be evidence about what was said beforehand"),
        "state": c.AVAILABLE if by_maturity else c.INSUFFICIENT_DATA,
    }


# ------------------------------------------------- candidate calibrations --

# The settings a calibration experiment may ask about. Named explicitly
# rather than discovered, because a sweep over "every constant in the module"
# would eventually find one that flatters a small sample.
SETTINGS = {
    "MIN_COVERAGE_FOR_A_VERDICT": {
        "current": ls.MIN_COVERAGE_FOR_A_VERDICT,
        "asks": "how much of the picture a scan must answer before it may "
                "return anything but CAUTION or INSUFFICIENT",
        "try": (0.40, 0.45, 0.50, 0.60, 0.65, 0.70),
    },
    "MIN_WALLETS_FOR_A_VERDICT": {
        "current": float(ls.MIN_WALLETS_FOR_A_VERDICT),
        "asks": "how many usable wallets a scan must have judged before the "
                "wallet evidence may carry a verdict",
        "try": (4.0, 6.0, 10.0, 12.0, 16.0),
    },
}


@safe({"written": 0})
def calibrate(setting: str, *, metric: str = "forward_return_pct",
              horizon: str = "24h", since: int = 0,
              now: int | None = None) -> dict:
    """What a different threshold would have SEEN. It changes nothing.

    The experiment is deliberately narrow: for each candidate value, which
    observations move across the line, and what were their outcomes. That is
    the only question this data can answer honestly -- it cannot say whether
    the new line is better, because "better" needs a loss function nobody
    here has written down.

    Nothing is applied. There is no promote route, and the production
    constant is changed by a person editing `learning/scan.py`.
    """
    now = now or _now()
    spec = SETTINGS.get(setting)
    if not spec:
        return {"written": 0,
                "why": f"{setting!r} is not a setting this layer will "
                       f"experiment on: {', '.join(SETTINGS)}"}

    rows = engine.query(
        "SELECT run_id, verdict, coverage, usable_wallets, maturity, value "
        "FROM assessment_evaluations WHERE metric=? AND horizon=? "
        "AND reference_ts>=? LIMIT 20000",
        (metric, horizon, int(since))) or []
    if not rows:
        return {"written": 0, "why": "no evaluation exists to experiment on"}

    column = ("coverage" if setting == "MIN_COVERAGE_FOR_A_VERDICT"
              else "usable_wallets")
    current = float(spec["current"])
    out = {"setting": setting, "current": current, "metric": metric,
           "horizon": horizon, "written": 0, "candidates": [],
           "population": "scan", "observations": len(rows),
           "asks": spec["asks"]}

    for value in spec["try"]:
        # Observations that sit between the two lines: the ones whose
        # treatment would change, and the only ones the experiment is about.
        moved = [r for r in rows
                 if r[column] is not None
                 and (min(current, value) <= float(r[column])
                      < max(current, value))]
        above = [r for r in rows if r[column] is not None
                 and float(r[column]) >= value]
        measured_moved = [float(r["value"]) for r in moved
                          if r["maturity"] == c.MATURE
                          and r["value"] is not None]
        measured_above = [float(r["value"]) for r in above
                          if r["maturity"] == c.MATURE
                          and r["value"] is not None]

        enough = len(measured_moved) >= MIN_GROUP
        verdict = (c.AVAILABLE if enough else c.INSUFFICIENT_DATA)
        why = ("" if enough else
               f"{len(measured_moved)} measured outcomes among the "
               f"{len(moved)} observations this change would move, under "
               f"the {MIN_GROUP} needed. Reported, not concluded")

        key = f"{setting}:{value}:{metric}:{horizon}"
        ok = engine.execute(
            "INSERT INTO calibration_candidates(candidate_key,setting,"
            "current_value,candidate_value,metric,horizon,population,"
            "affected,sample_current,sample_candidate,current_summary,"
            "candidate_summary,verdict,why,applied,computed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?) "
            "ON CONFLICT (candidate_key) DO UPDATE SET "
            "affected=excluded.affected, "
            "sample_current=excluded.sample_current, "
            "sample_candidate=excluded.sample_candidate, "
            "current_summary=excluded.current_summary, "
            "candidate_summary=excluded.candidate_summary, "
            "verdict=excluded.verdict, why=excluded.why, "
            "computed_at=excluded.computed_at",
            (key, setting, current, float(value), metric, horizon, "scan",
             len(moved), len(measured_above), len(measured_moved),
             engine.encode(summarise(measured_above, label="at or above")),
             engine.encode(summarise(measured_moved, label="moved")),
             verdict, why, now), write=True)
        out["written"] += 1 if ok else 0
        out["candidates"].append({
            "value": value, "affected": len(moved),
            "measured_in_moved_group": len(measured_moved),
            "verdict": verdict, "why": why,
            "moved": summarise(measured_moved, label="moved"),
        })

    out["applied"] = False
    out["never_applied"] = (
        "nothing here changes a threshold. A calibration row says what a "
        "different line would have seen; moving the line is a person editing "
        "the constant in learning/scan.py, and there is no route that does "
        "it automatically")
    out["cannot_say_better"] = (
        "this experiment cannot rank the candidates. Knowing which is better "
        "needs a loss function -- what a false CAUTION costs against a false "
        "FAVORABLE -- and nobody has written one down")
    return out


@safe([])
def candidates(setting: str | None = None, limit: int = 100) -> list:
    where, args = ["1=1"], []
    if setting:
        where.append("setting=?")
        args.append(setting)
    rows = engine.query(
        f"SELECT * FROM calibration_candidates WHERE {' AND '.join(where)} "
        f"ORDER BY setting, candidate_value LIMIT ?",
        (*args, int(limit))) or []
    out = []
    for r in rows:
        row = dict(r)
        for k in ("current_summary", "candidate_summary"):
            row[k] = engine.decode(row.get(k))
        out.append(row)
    return out
