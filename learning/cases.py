"""The Case Lab: contracts an operator wants investigated, and what the store
already holds about them.

The point is to turn "I know these ten tokens went badly" into something a
machine can be honest about. That mostly means saying NO in three different
ways, and the three are the whole design:

**A. TRAINABLE.** A real RayTrack observation existed before the operator's
label, its features can be rebuilt as of that moment, and an outcome has
since matured. This joins the ordinary dataset.

**B. EVALUATION ONLY.** Something exists, but not before the label, or not
with enough behind it. Useful as a case study, an adversarial fixture, a test
of whether the shadow assessment says anything sensible -- and not a training
row.

**C. NOT RECONSTRUCTABLE.** The store has nothing from the right moment. The
case stays visible, because "we have never seen this" is worth knowing, and
stays out of training.

**THE ANNOTATION NEVER REACHES A FEATURE.** An operator labelling a token
FAILED_CASE today is describing what they know today. Letting that reach a
snapshot of last month would be the purest form of the leak this whole layer
exists to prevent -- and it is the most tempting one, because the label is
exactly the thing a model would find most useful. It lives on the case, with
its author and its timestamp, and the feature builders cannot see the table.

**A case type is not a finding about a person.** COORDINATION_SUSPECTED means
addresses appear connected by evidence this bot drew. It is not a claim that
anything unlawful happened and it is not a claim about who operates them.
"""
from __future__ import annotations

import hashlib
import re
import time

from data import engine
from data.models import norm_address
from data.repo import safe
from . import contract as c

# ------------------------------------------------------------ vocabulary --
#
# Neutral on purpose. "RUG" and "SCAM" are conclusions about people; these
# are descriptions of what the operator believes happened to the token.
SUCCESS = "SUCCESS_CASE"
FAILED = "FAILED_CASE"
COORDINATION = "COORDINATION_SUSPECTED"
LIQUIDITY_FAILURE = "LIQUIDITY_FAILURE"
DEPLOYER_REPEAT = "DEPLOYER_REPEAT_CASE"
UNKNOWN_CASE = "UNKNOWN_CASE"

CASE_TYPES = (SUCCESS, FAILED, COORDINATION, LIQUIDITY_FAILURE,
              DEPLOYER_REPEAT, UNKNOWN_CASE)

CASE_TYPE_MEANING = {
    SUCCESS: "the operator says this one worked out",
    FAILED: "the operator says this one did not. A description of the "
            "token's fate, not a finding about anybody",
    COORDINATION: "the operator believes the holders were connected. An "
                  "on-chain characterisation -- never a claim that anything "
                  "unlawful happened, and never a claim about who operates "
                  "an address",
    LIQUIDITY_FAILURE: "the operator says the pool stopped being tradeable",
    DEPLOYER_REPEAT: "the operator says the same deployer has done this "
                     "before",
    UNKNOWN_CASE: "imported with no claim attached. Worth investigating, "
                  "nothing asserted",
}

# What the store could do with it.
TRAINABLE = "TRAINABLE"
EVALUATION_ONLY = "EVALUATION_ONLY"
NOT_RECONSTRUCTABLE = "NOT_RECONSTRUCTABLE"
UNEXAMINED = "UNEXAMINED"

RECONSTRUCTABLE_STATES = (TRAINABLE, EVALUATION_ONLY, NOT_RECONSTRUCTABLE,
                          UNEXAMINED)

RECONSTRUCTABLE_MEANING = {
    TRAINABLE: "a real observation existed before the label, its features "
               "rebuild as of that moment, and an outcome has matured. This "
               "may enter the dataset",
    EVALUATION_ONLY: "something is on record, but not from a moment that "
                     "supports a point-in-time example. A case study and an "
                     "adversarial fixture, not a training row",
    NOT_RECONSTRUCTABLE: "the store holds nothing from the right moment. "
                         "Kept visible, because never having seen a token is "
                         "itself worth knowing",
    UNEXAMINED: "imported and not yet looked at",
}

IMPORTED = "IMPORTED"
EXAMINED = "EXAMINED"
CASE_STATUSES = (IMPORTED, EXAMINED)

# Bounds. A batch run over fifty cases must stay a batch run over fifty
# cases, and every read below is of rows this bot already wrote.
MAX_IMPORT = 200
MAX_BATCH = 50
MAX_LINKS = 200

_SOL = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_EVM = re.compile(r"^0x[0-9a-fA-F]{40}$")


def _now() -> int:
    return int(time.time())


def case_key(chain: str, token: str) -> str:
    """Chain is part of identity, here as everywhere else in this store."""
    seed = f"{(chain or '').lower()}:{norm_address(chain, token or '')}"
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:24]


def valid_address(chain: str, token: str) -> bool:
    """Shape only. A well-formed address this bot has never seen is a
    perfectly good case -- the point of importing it is to find out."""
    tok = (token or "").strip()
    if not tok:
        return False
    return bool(_EVM.match(tok) if chain != "solana" else _SOL.match(tok))


def parse(text: str) -> dict:
    """`chain,CA[,CASE_TYPE[,NOTE]]` per line. Forgiving about the rest.

    Deliberately simple: an operator with a list of contracts should not
    have to build a schema to hand it over. Blank lines and a header row are
    skipped, commas inside a note survive, and everything that could not be
    read comes back in `rejected` with the reason rather than being dropped.
    """
    from audit import chains as _chains

    rows, rejected = [], []
    for n, raw in enumerate((text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 2:
            rejected.append({"line": n, "text": line[:80],
                             "why": "expected at least chain,CA"})
            continue
        chain = parts[0].lower()
        if chain in ("chain", "network"):          # a header row
            continue
        token = parts[1]
        # Against the LIST, not `chains.get`, which falls back to Solana for
        # anything it does not know. Asked the lazy way, `bitcoin,<a Solana
        # address>` imported cleanly as a Solana case -- an unsupported
        # chain silently becoming a supported one is the worst possible
        # outcome for a validator.
        known = chain in {ch.key for ch in _chains.ALL}
        if not known:
            rejected.append({"line": n, "text": line[:80],
                             "why": f"{chain!r} is not one of the chains "
                                    f"this bot watches"})
            continue
        if not valid_address(chain, token):
            rejected.append({"line": n, "text": line[:80],
                             "why": f"{token[:16]}… is not a valid {chain} "
                                    f"address"})
            continue
        kind = (parts[2].strip().upper() if len(parts) > 2 and parts[2]
                else UNKNOWN_CASE)
        if kind not in CASE_TYPES:
            rejected.append({"line": n, "text": line[:80],
                             "why": f"{kind!r} is not a case type this lab "
                                    f"knows: {', '.join(CASE_TYPES)}"})
            continue
        rows.append({"chain": chain, "token": token, "case_type": kind,
                     "note": ",".join(parts[3:]).strip() or None})
    return {"rows": rows[:MAX_IMPORT], "rejected": rejected,
            "truncated": len(rows) > MAX_IMPORT}


@safe({"imported": 0})
def import_cases(text: str, *, author: str = "operator",
                 confidence: str | None = None,
                 annotated_at: int | None = None) -> dict:
    """Idempotent by `(chain, token)`. A second import updates, never doubles.

    An existing case keeps its identity and its findings; only the operator's
    claim is refreshed, and the refresh is stamped. Re-importing the same
    list must not turn ten cases into twenty, and it must not silently
    discard an annotation somebody has since corrected either.
    """
    got = parse(text)
    now = _now()
    out = {"imported": 0, "updated": 0, "rejected": got["rejected"],
           "read": len(got["rows"]), "truncated": got["truncated"]}
    for row in got["rows"]:
        chain, token = row["chain"], norm_address(row["chain"], row["token"])
        key = case_key(chain, token)
        seen = engine.one("SELECT id FROM learning_cases WHERE case_key=?",
                          (key,))
        if seen:
            engine.execute(
                "UPDATE learning_cases SET case_type=?, annotation=?, "
                "annotated_by=?, annotated_at=?, annotation_confidence=?, "
                "updated_at=? WHERE id=?",
                (row["case_type"], row["note"], author,
                 int(annotated_at or now), confidence, now, seen["id"]),
                write=True)
            out["updated"] += 1
            continue
        ok = engine.execute(
            "INSERT INTO learning_cases(case_key,chain,token,case_type,"
            "annotation,annotated_by,annotated_at,annotation_confidence,"
            "status,reconstructable,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (case_key) DO NOTHING",
            (key, chain, token, row["case_type"], row["note"], author,
             int(annotated_at or now), confidence, IMPORTED, UNEXAMINED,
             now, now), write=True)
        out["imported"] += 1 if ok else 0
    return out


# ------------------------------------------------------- the reconstruction --

@safe({})
def examine(case_id: int, now: int | None = None) -> dict:
    """What the store already holds about one case. Reads only; no provider.

    The question is not "what is this token worth" -- it is "did this bot
    ever see this, and if so, early enough and with enough behind it to
    learn anything". Three answers, and two of them are no.
    """
    now = now or _now()
    case = engine.one("SELECT * FROM learning_cases WHERE id=?",
                      (int(case_id),))
    if not case:
        return {}
    chain, token = case["chain"], case["token"]
    labelled_at = int(case.get("annotated_at") or now)

    scans = engine.query(
        "SELECT id, started_at, finished_at, status, source, holders_read, "
        "notable FROM discovery_runs WHERE chain=? AND token=? "
        "ORDER BY COALESCE(finished_at, started_at) ASC LIMIT ?",
        (chain, token, MAX_LINKS)) or []
    events = engine.query(
        "SELECT id, ts, observed_at, event_type, state FROM autonomous_events "
        "WHERE chain=? AND token=? ORDER BY observed_at ASC LIMIT ?",
        (chain, token, MAX_LINKS)) or []
    alerts = engine.query(
        "SELECT id, triggered_at, alert_type FROM alerts WHERE chain=? AND "
        "token=? ORDER BY triggered_at ASC LIMIT ?",
        (chain, token, MAX_LINKS)) or []
    readings = engine.scalar(
        "SELECT COUNT(*) AS n FROM token_performance_snapshots WHERE chain=? "
        "AND token=?", (chain, token), default=0) or 0
    examples = engine.query(
        "SELECT id, origin, reference_ts, eligibility FROM learning_examples "
        "WHERE chain=? AND token=? ORDER BY reference_ts ASC LIMIT ?",
        (chain, token, MAX_LINKS)) or []

    # `ls.reference_ts`, not `finished_at or started_at`. An unfinished scan
    # dated from its start time would sit on the wrong side of the label in
    # the test below, which is the one test here that decides whether an
    # observation may ever be trained on.
    from . import scan as _ls
    stamps = ([_ls.reference_ts(s) for s in scans]
              + [int(e["observed_at"] or 0) for e in events]
              + [int(a["triggered_at"] or 0) for a in alerts])
    stamps = [t for t in stamps if t]
    first, last = (min(stamps) if stamps else None,
                   max(stamps) if stamps else None)

    # THE TEST THAT DECIDES EVERYTHING. An observation is usable as training
    # only if it existed BEFORE the operator formed their view -- otherwise
    # the label is downstream of the observation and the example is a
    # description of the answer.
    before_label = [t for t in stamps if t < labelled_at]
    trainable = [e for e in examples
                 if e["eligibility"] == c.ELIGIBLE
                 and int(e["reference_ts"] or 0) < labelled_at]

    if trainable:
        state = TRAINABLE
        why = (f"{len(trainable)} eligible example(s) from before the label "
               f"was applied, with an outcome already matured")
    elif before_label:
        state = EVALUATION_ONLY
        why = (f"{len(before_label)} observation(s) predate the label, and "
               f"none has produced an eligible example yet -- too little "
               f"known at the time, or the horizons have not closed")
    elif stamps:
        state = EVALUATION_ONLY
        why = ("everything on record was seen AFTER the label was applied, "
               "so the label is downstream of it. Usable as a case study, "
               "never as a training row")
    else:
        state = NOT_RECONSTRUCTABLE
        why = ("this bot has no record of this token at all -- no scan, no "
               "event, no alert. Nothing can be reconstructed as of any "
               "moment")

    # Outcome coverage over the examples that exist, from the outcome ledger.
    matured = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_outcomes o JOIN learning_examples "
        "e ON e.id=o.example_id WHERE e.chain=? AND e.token=? AND o.maturity=?",
        (chain, token, c.MATURE), default=0) or 0
    total_out = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_outcomes o JOIN learning_examples "
        "e ON e.id=o.example_id WHERE e.chain=? AND e.token=?",
        (chain, token), default=0) or 0

    assessment = engine.one(
        "SELECT assessment, coverage, reference_ts FROM scan_assessments "
        "WHERE chain=? AND token=? ORDER BY reference_ts DESC LIMIT 1",
        (chain, token))

    _link(case_id, scans, events, alerts, examples, labelled_at, now)

    engine.execute(
        "UPDATE learning_cases SET status=?, reconstructable=?, why=?, "
        "scans=?, observations=?, first_observed=?, last_observed=?, "
        "examples=?, trainable=?, outcome_coverage=?, assessment=?, "
        "evidence=?, updated_at=? WHERE id=?",
        (EXAMINED, state, why, len(scans), len(stamps), first, last,
         len(examples), len(trainable),
         (matured / total_out) if total_out else None,
         (assessment or {}).get("assessment"),
         engine.encode({
             "scans": len(scans), "events": len(events),
             "alerts": len(alerts), "market_readings": readings,
             "observations_before_label": len(before_label),
             "labelled_at": labelled_at,
             "outcomes_matured": matured, "outcomes_total": total_out,
             "label_is_a_claim": (
                 "the case type is what an operator believes, with their "
                 "name and the time they said it. It is not ground truth "
                 "and it never reaches a feature"),
         }), now, int(case_id)), write=True)

    return {"case_id": int(case_id), "reconstructable": state, "why": why,
            "scans": len(scans), "events": len(events), "alerts": len(alerts),
            "market_readings": readings, "examples": len(examples),
            "trainable": len(trainable), "first_observed": first,
            "last_observed": last, "outcomes_matured": matured,
            "outcomes_total": total_out,
            "assessment": (assessment or {}).get("assessment")}


def _link(case_id: int, scans, events, alerts, examples, labelled_at: int,
          now: int) -> None:
    """Record what was found, row by row, with whether each is usable."""
    rows = []
    for kind, found, stamp in (("scan", scans, "finished_at"),
                               ("event", events, "observed_at"),
                               ("alert", alerts, "triggered_at"),
                               ("example", examples, "reference_ts")):
        for r in found[:MAX_LINKS]:
            ts = int(r.get(stamp) or 0)
            usable = (TRAINABLE if (ts and ts < labelled_at)
                      else EVALUATION_ONLY)
            rows.append((
                int(case_id), kind, int(r["id"]), ts or None,
                c.AS_OF_KNOWLEDGE, usable,
                ("predates the operator's label" if usable == TRAINABLE
                 else "recorded at or after the label, so the label is "
                      "downstream of it"),
                now))
    if rows:
        engine.executemany(
            "INSERT INTO learning_case_links(case_id,kind,ref_id,ref_ts,"
            "world,usable,why,linked_at) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT (case_id, kind, ref_id) DO UPDATE SET "
            "usable=excluded.usable, why=excluded.why, "
            "linked_at=excluded.linked_at", rows)


@safe({"examined": 0})
def run_batch(limit: int = MAX_BATCH, *, only_unexamined: bool = False,
              now: int | None = None) -> dict:
    """Examine a bounded batch of cases. Stored data only, no provider call.

    Bounded because "run the lab" over an unbounded list is how a diagnostic
    becomes the thing holding the worker up. Fifty at a time, and the count
    of what was left is returned rather than silently dropped.
    """
    now = now or _now()
    where = "WHERE reconstructable=?" if only_unexamined else ""
    args = (UNEXAMINED,) if only_unexamined else ()
    rows = engine.query(
        f"SELECT id FROM learning_cases {where} ORDER BY updated_at ASC "
        f"LIMIT ?", (*args, min(int(limit), MAX_BATCH))) or []
    out = {"examined": 0, "by_state": {}, "read": len(rows), "failed": 0}
    for row in rows:
        got = examine(row["id"], now=now)
        if not got:
            out["failed"] += 1
            continue
        out["examined"] += 1
        k = got["reconstructable"]
        out["by_state"][k] = out["by_state"].get(k, 0) + 1
    left = engine.scalar(
        f"SELECT COUNT(*) AS n FROM learning_cases {where}", args, default=0)
    out["remaining"] = max(0, int(left or 0) - out["examined"])
    out["bounded_at"] = MAX_BATCH
    out["no_provider_call"] = (
        "every figure came from rows this bot already wrote. Nothing here "
        "fetches, so a batch over fifty cases costs nothing at a provider")
    return out


# ---------------------------------------------------------------- reading --

@safe({})
def library(limit: int = 100, offset: int = 0,
            case_type: str | None = None) -> dict:
    where, args = ["1=1"], []
    if case_type:
        where.append("case_type=?")
        args.append(case_type)
    clause = " AND ".join(where)
    rows = engine.query(
        f"SELECT * FROM learning_cases WHERE {clause} "
        f"ORDER BY updated_at DESC LIMIT ? OFFSET ?",
        (*args, int(limit), int(offset))) or []
    out = []
    for r in rows:
        row = dict(r)
        row["evidence"] = engine.decode(row.get("evidence"))
        out.append(row)
    return {
        "rows": out,
        "total": engine.scalar(f"SELECT COUNT(*) AS n FROM learning_cases "
                               f"WHERE {clause}", tuple(args), default=None),
        "by_state": {r["reconstructable"]: r["n"] for r in (engine.query(
            "SELECT reconstructable, COUNT(*) AS n FROM learning_cases "
            "GROUP BY reconstructable") or [])},
        "by_type": {r["case_type"]: r["n"] for r in (engine.query(
            "SELECT case_type, COUNT(*) AS n FROM learning_cases "
            "GROUP BY case_type") or [])},
        "case_types": CASE_TYPE_MEANING,
        "states": RECONSTRUCTABLE_MEANING,
        "annotation_is_not_truth": (
            "a case type is what an operator believes, recorded with their "
            "name and the moment they said it. It is never inserted into a "
            "feature, and a count of FAILED_CASE rows is a count of "
            "opinions, not of failures"),
    }


@safe({})
def detail(case_id: int) -> dict:
    case = engine.one("SELECT * FROM learning_cases WHERE id=?",
                      (int(case_id),))
    if not case:
        return {}
    out = dict(case)
    out["evidence"] = engine.decode(out.get("evidence"))
    out["links"] = [dict(r) for r in (engine.query(
        "SELECT * FROM learning_case_links WHERE case_id=? "
        "ORDER BY kind, ref_ts DESC LIMIT ?",
        (int(case_id), MAX_LINKS)) or [])]
    out["assessments"] = [dict(r) for r in (engine.query(
        "SELECT run_id, assessment, coverage, reference_ts, headline "
        "FROM scan_assessments WHERE chain=? AND token=? "
        "ORDER BY reference_ts DESC LIMIT 20",
        (case["chain"], case["token"])) or [])]
    return out


# ------------------------------------------------------------- benchmark --

def benchmark(case_id: int, *, metric: str = "forward_return_pct",
              horizon: str = "24h") -> dict:
    """What the intelligence said about this token, beside what happened.

    Two columns and no score. For each assessment this bot made of the
    token, the reading it gave and the outcome that followed -- and the
    operator's claim sitting beside both, clearly marked as a claim.

    **There is no benchmark "result" in the sense of a pass or a fail.** The
    operator says the token failed; the bot said CAUTION on three scans and
    INSUFFICIENT_EVIDENCE on a fourth; the 24h returns were what they were.
    Whether that counts as the intelligence having been right depends on a
    decision rule nobody has written down, and inventing one here to produce
    a tick or a cross would be the whole exercise answering its own question.
    """
    from . import scan as ls

    case = engine.one("SELECT * FROM learning_cases WHERE id=?",
                      (int(case_id),))
    if not case:
        return {}
    chain, token = case["chain"], case["token"]
    labelled_at = int(case.get("annotated_at") or _now())

    rows = engine.query(
        "SELECT a.run_id, a.version, a.assessment, a.coverage, a.headline, "
        "a.reference_ts, a.axes, r.source, r.holders_read "
        "FROM scan_assessments a "
        "LEFT JOIN discovery_runs r ON r.id = a.run_id "
        "WHERE a.chain=? AND a.token=? ORDER BY a.reference_ts ASC LIMIT ?",
        (chain, token, MAX_LINKS)) or []

    readings = []
    for r in rows:
        row = dict(r)
        axes = engine.decode(row.pop("axes", None)) or []
        row["axes"] = {a.get("axis"): a.get("state") for a in axes
                       if isinstance(a, dict)}
        row["before_label"] = int(row["reference_ts"] or 0) < labelled_at
        # The outcome that actually followed THAT reading.
        got = engine.one(
            "SELECT value, maturity, data_state, due_ts, source "
            "FROM assessment_evaluations WHERE chain=? AND run_id=? "
            "AND version=? AND metric=? AND horizon=?",
            (chain, row["run_id"], row["version"], metric, horizon)) or {}
        row["outcome"] = dict(got) if got else None
        readings.append(row)

    measured = [r for r in readings
                if (r.get("outcome") or {}).get("maturity") == c.MATURE
                and (r["outcome"] or {}).get("value") is not None]
    before = [r for r in readings if r["before_label"]]

    return {
        "case_id": int(case_id), "chain": chain, "token": token,
        "annotation": {
            "case_type": case["case_type"], "note": case.get("annotation"),
            "by": case.get("annotated_by"), "at": case.get("annotated_at"),
            "confidence": case.get("annotation_confidence"),
            "is_a_claim": (
                "what an operator believes, recorded with their name and the "
                "moment they said it. Not ground truth, never a feature, and "
                "not treated as the answer this benchmark is scored against"),
        },
        "reconstructable": case.get("reconstructable"),
        "why": case.get("why"),
        "metric": metric, "horizon": horizon,
        "metric_definition": c.METRICS.get(metric, {}),
        "readings": readings,
        "readings_total": len(readings),
        "readings_before_label": len(before),
        "readings_with_a_measured_outcome": len(measured),
        "assessment_distribution": _distribution(readings),
        "assessment_distribution_before_label": _distribution(before),
        "verdict_meaning": ls.ASSESSMENT_MEANING,
        "no_score": (
            "there is no pass or fail here. Whether these readings count as "
            "the intelligence having been right needs a decision rule -- what "
            "a CAUTION should have meant to somebody -- and nobody has "
            "written one down. Inventing one to produce a tick would be the "
            "exercise answering its own question"),
        "state": (c.AVAILABLE if measured else
                  c.INSUFFICIENT_DATA if readings else c.UNAVAILABLE),
    }


def _distribution(rows: list) -> dict:
    out: dict = {}
    for r in rows:
        k = r.get("assessment") or "?"
        out[k] = out.get(k, 0) + 1
    return out


@safe({})
def benchmark_batch(limit: int = MAX_BATCH, *,
                    metric: str = "forward_return_pct",
                    horizon: str = "24h") -> dict:
    """The library as a benchmark, bounded. Reads only what is stored.

    Reports the three reconstructability groups and, for the cases that have
    readings with measured outcomes, the distribution of what was said. It
    does NOT report a rate: ten to fifty operator-supplied cases is a
    sample that cannot carry one, and the count is printed so that is
    visible rather than argued about.
    """
    rows = engine.query(
        "SELECT id FROM learning_cases ORDER BY updated_at DESC LIMIT ?",
        (min(int(limit), MAX_BATCH),)) or []
    out = {
        "cases": len(rows), "bounded_at": MAX_BATCH,
        "metric": metric, "horizon": horizon,
        "by_state": {}, "assessment_distribution": {},
        "readings": 0, "readings_before_label": 0, "measured": 0,
        "cases_with_a_reading": 0, "cases_with_a_measured_outcome": 0,
    }
    for r in rows:
        got = benchmark(r["id"], metric=metric, horizon=horizon)
        if not got:
            continue
        state = got.get("reconstructable") or UNEXAMINED
        out["by_state"][state] = out["by_state"].get(state, 0) + 1
        out["readings"] += got["readings_total"]
        out["readings_before_label"] += got["readings_before_label"]
        out["measured"] += got["readings_with_a_measured_outcome"]
        if got["readings_total"]:
            out["cases_with_a_reading"] += 1
        if got["readings_with_a_measured_outcome"]:
            out["cases_with_a_measured_outcome"] += 1
        for k, n in (got["assessment_distribution"] or {}).items():
            out["assessment_distribution"][k] = (
                out["assessment_distribution"].get(k, 0) + n)

    out["no_rate"] = (
        f"{out['cases']} operator-supplied cases produced "
        f"{out['measured']} readings with a measured outcome. That is a "
        f"sample for reading case by case, not for computing a rate, and no "
        f"rate is computed")
    out["no_provider_call"] = (
        "every figure came from rows this bot already wrote")
    out["state"] = (c.AVAILABLE if out["measured"] else c.INSUFFICIENT_DATA)
    return out
