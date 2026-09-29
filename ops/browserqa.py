"""The browser-QA job queue, and what a runner is allowed to report.

§24. Two execution modes, one queue. A server that can import Playwright
runs the job itself; otherwise the job sits PENDING until a runner on
somebody's PC claims it. The operator's machine needs no inbound port --
it polls -- which is the requirement, and it is also the security
property: there is nothing to expose.

**The PC being off is a state, not a pass.** §54. A queued job is
PENDING; the QA health block reports it as PENDING; the browser half of
`/qa` reads `BROWSER_QA_UNAVAILABLE`. It never becomes PASS by nobody
having looked.

**A result is data.** `accept` takes a list of findings -- route, width,
a kind from a fixed vocabulary, a sentence, and an optional screenshot
reference -- and writes rows. It does not evaluate anything the runner
sent, does not import anything it names, and does not store a screenshot
BLOB: the reference is a short string, and §23's bound on storage is
kept by storing nothing binary at all.

**The lease is the restart safety**, the same shape the engine's queue
has: a runner that dies mid-job leaves a lease that expires, and
`playbooks.requeue_abandoned_qa` returns the row to the queue rather than
leaving it held for ever.
"""
from __future__ import annotations

import json
import time

from data import engine
from data.repo import safe

from . import contract as c
from . import qa as QA

LEASE_S = 900
LEASED = "LEASED"

# What a runner may say about a page. Anything else is recorded as UI, so
# a runner with a newer check cannot invent a class the dashboard has no
# column for -- and cannot smuggle text into one either.
KINDS = set(c.QA_CLASSES)
SEVERITIES = {c.SEV_CRITICAL, c.SEV_HIGH, c.SEV_MEDIUM, c.SEV_LOW}

# §23: bounded storage. A screenshot is referenced by a short id the
# runner keeps locally, never uploaded as bytes -- the database is not an
# image store and an unbounded one is how a volume fills up silently.
MAX_FINDINGS = 400
MAX_SCREENSHOT_REF = 200


def _now() -> int:
    return int(time.time())


@safe([])
def pending(limit: int = 20) -> list:
    return engine.query(
        "SELECT id, run_key, kind, release, trigger, state, created_at, "
        "lease_until, runner FROM ops_qa_runs WHERE state IN (?, ?) "
        "ORDER BY id ASC LIMIT ?", (c.QA_PENDING, LEASED, int(limit))) or []


@safe(None)
def claim(runner: str, now: int | None = None) -> dict | None:
    """Lease the oldest pending browser job, or None.

    Conditional on the state, so two runners polling at the same moment
    cannot both take it. A SELECT-then-UPDATE here would hand one job to
    two machines and produce two sets of findings for one release.
    """
    now = int(now or _now())
    rows = engine.query(
        "SELECT id FROM ops_qa_runs WHERE kind=? AND state=? "
        "ORDER BY id ASC LIMIT 5", (c.BROWSER, c.QA_PENDING)) or []
    for r in rows:
        n = engine.affected(
            "UPDATE ops_qa_runs SET state=?, runner=?, lease_until=?, "
            "started_at=COALESCE(started_at,?) WHERE id=? AND state=?",
            (LEASED, str(runner)[:64], now + LEASE_S, now, int(r["id"]),
             c.QA_PENDING))
        if n:
            return engine.one("SELECT * FROM ops_qa_runs WHERE id=?",
                              (int(r["id"]),))
    return None


def _clean(f: dict) -> dict | None:
    """One finding, reduced to the fields this system has words for."""
    route = str(f.get("route") or "").strip()[:200]
    if not route:
        return None
    kind = str(f.get("kind") or "").strip().upper()
    sev = str(f.get("severity") or "").strip().upper()
    try:
        vp = int(f.get("viewport")) if f.get("viewport") is not None else None
    except (TypeError, ValueError):
        vp = None
    return {
        "route": route,
        "viewport": vp,
        "kind": kind if kind in KINDS else c.QA_UI,
        "severity": sev if sev in SEVERITIES else c.SEV_MEDIUM,
        "problem": str(f.get("problem") or "unspecified")[:300],
        "evidence": (f.get("evidence")
                     if isinstance(f.get("evidence"), dict) else {}),
        "screenshot": (str(f.get("screenshot"))[:MAX_SCREENSHOT_REF]
                       if f.get("screenshot") else None),
    }


@safe({})
def accept(run_id: int, payload: dict, now: int | None = None) -> dict:
    """Record a runner's result. Refuses a job it does not hold."""
    now = int(now or _now())
    row = engine.one("SELECT * FROM ops_qa_runs WHERE id=?", (int(run_id),))
    if not row:
        return {"ok": False, "why": "no such run"}
    if row["state"] not in (LEASED, c.QA_PENDING):
        return {"ok": False,
                "why": f"this run is {row['state']}; a result would "
                       f"overwrite one already reported"}

    raw = payload.get("findings")
    findings = [x for x in (_clean(f) for f in (raw or [])[:MAX_FINDINGS])
                if x]
    checked = int(payload.get("routes_checked") or 0)
    total = int(payload.get("routes_total") or len(QA.RT.qa_targets()))

    # The runner says what it could not do. §54: a runner that reached no
    # browser reports UNAVAILABLE, and that is recorded as UNAVAILABLE.
    if payload.get("unavailable"):
        engine.execute(
            "UPDATE ops_qa_runs SET state=?, why=?, finished_at=?, "
            "routes_total=?, routes_checked=0, runner=? WHERE id=?",
            (c.QA_UNAVAILABLE,
             str(payload.get("why") or "the runner had no browser")[:300],
             now, total, str(payload.get("runner") or "")[:64] or None,
             int(run_id)), write=True)
        return {"ok": True, "state": c.QA_UNAVAILABLE, "findings": 0}

    QA.record_findings(run_id, findings, now=now)
    resolved = QA.resolve_missing(run_id, findings, c.BROWSER, now=now)

    fails = [f for f in findings
             if f["severity"] in (c.SEV_CRITICAL, c.SEV_HIGH)]
    warns = [f for f in findings if f not in fails]
    state = (c.QA_FAIL if fails else c.QA_WARN if warns else c.QA_PASS)
    engine.execute(
        "UPDATE ops_qa_runs SET state=?, routes_total=?, routes_checked=?, "
        "passed=?, warned=?, failed=?, detail=?, finished_at=?, "
        "lease_until=NULL, runner=? WHERE id=?",
        (state, total, checked,
         max(0, checked - len({f["route"] for f in findings})),
         len(warns), len(fails),
         json.dumps({"console": payload.get("console_errors"),
                     "network": payload.get("network_errors"),
                     "viewports": payload.get("viewports"),
                     "duration_ms": payload.get("duration_ms"),
                     "resolved": resolved}, default=str)[:8000],
         now, str(payload.get("runner") or "")[:64] or None, int(run_id)),
        write=True)
    return {"ok": True, "state": state, "findings": len(findings),
            "failed": len(fails), "warned": len(warns),
            "resolved": resolved}


@safe(None)
def queue(trigger: str, now: int | None = None) -> int | None:
    """Ask for a browser audit. Idempotent while one is already waiting.

    A scheduler that queued one every six hours regardless would build a
    backlog on a deploy whose runner is never on, and the operator would
    come back to forty identical jobs.
    """
    waiting = engine.one(
        "SELECT id FROM ops_qa_runs WHERE kind=? AND state IN (?, ?) "
        "ORDER BY id ASC LIMIT 1", (c.BROWSER, c.QA_PENDING, LEASED))
    if waiting:
        return int(waiting["id"])
    return QA.start_run(c.BROWSER, trigger, state=c.QA_PENDING, now=now)
