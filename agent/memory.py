"""Durable investigation memory. Not chat memory -- records with provenance.

§19. What an investigation knew, which tools it called, what it concluded,
and later what happened. Three properties are the whole design:

  * **Idempotent.** The same subject at the same reference time under the
    same agent version is the same investigation. Asking twice returns the
    first rather than writing a rival, because two records of one moment
    would both be evidence and they would disagree.
  * **Facts are rows, including the unknown ones.** An absent row and an
    unreadable fact are different findings. Storing only what was answered
    would make an investigation that read nothing indistinguishable from
    one that was never run.
  * **Reuse is bounded and stated.** A prior investigation may be reused
    only where its reference semantics still hold -- same subject, same
    reference time, not stale. `reusable()` says yes or no with a reason,
    and nothing reuses a fact by simply finding it in the table.
"""
from __future__ import annotations

import hashlib
import time

from data import engine
from data.models import norm_address
from data.repo import safe

from . import contract as c

# How long a completed investigation may stand in for a fresh one. A
# CURRENT reading goes stale; a historical one does not, because the moment
# it describes cannot change.
REUSE_CURRENT_S = 15 * 60

# A running investigation past this is not running. The lease is what makes
# a restart safe: a worker that died mid-pass leaves a row nobody would
# otherwise pick up again.
LEASE_S = 10 * 60
MAX_ATTEMPTS = 3


def _now() -> int:
    return int(time.time())


def run_key(chain: str, subject_type: str, subject_id: str,
            reference_ts: int, version: int | None = None) -> str:
    raw = "|".join((
        (chain or "").lower(), subject_type, subject_id or "",
        str(int(reference_ts or 0)),
        str(int(version if version is not None else c.AGENT_VERSION))))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


@safe(None)
def get(inv_id: int) -> dict | None:
    row = engine.one("SELECT * FROM agent_investigations WHERE id=?",
                     (int(inv_id),))
    if not row:
        return None
    out = dict(row)
    for k in ("self_check", "budget", "triage", "gaps", "summary",
              "engine_verdict", "outcome"):
        out[k] = engine.decode(out.get(k))
    return out


@safe(None)
def by_key(key: str) -> dict | None:
    row = engine.one("SELECT * FROM agent_investigations WHERE run_key=?",
                     (key,))
    return get(row["id"]) if row else None


@safe({})
def evidence(inv_id: int, limit: int = 300) -> dict:
    rows = engine.query(
        "SELECT role, fact, value_num, value_text, source, record, "
        "data_state, reference_ts, observed_at, knowledge_ts, sample, why, "
        "detail FROM agent_evidence WHERE investigation_id=? "
        "ORDER BY id ASC LIMIT ?", (int(inv_id), int(limit))) or []
    out: dict = {"supporting": [], "adverse": [], "unknown": [],
                 "context": []}
    for r in rows:
        item = dict(r)
        item["detail"] = engine.decode(item.get("detail"))
        out.setdefault(item["role"], []).append(item)
    return out


@safe([])
def tool_calls(inv_id: int, limit: int = 100) -> list:
    rows = engine.query(
        "SELECT seq, tool, state, args, facts, ms, why FROM agent_tool_calls "
        "WHERE investigation_id=? ORDER BY seq ASC LIMIT ?",
        (int(inv_id), int(limit))) or []
    out = []
    for r in rows:
        item = dict(r)
        item["args"] = engine.decode(item.get("args"))
        out.append(item)
    return out


def reusable(prior: dict | None, *, now: int | None = None) -> dict:
    """May a prior investigation stand in for one being asked for now?

    Deliberately conservative. §19: do not blindly reuse stale facts. A
    historical investigation describes a moment that cannot change and is
    reusable indefinitely; a current one goes stale in minutes, because
    "what is this token doing" has a different answer by lunchtime.
    """
    if not prior:
        return {"reuse": False, "why": "no prior investigation"}
    if prior.get("status") != c.COMPLETED:
        return {"reuse": False,
                "why": f"the prior run is {prior.get('status')}, not a "
                       f"finished reading"}
    if int(prior.get("agent_version") or 0) != c.AGENT_VERSION:
        return {"reuse": False,
                "why": "written by a different agent version, which is a "
                       "different set of rules"}
    if prior.get("is_historical"):
        return {"reuse": True,
                "why": "a historical reading describes a moment that cannot "
                       "change"}
    age = int(now or _now()) - int(prior.get("completed_at") or 0)
    if age <= REUSE_CURRENT_S:
        return {"reuse": True, "why": f"a current reading {age}s old"}
    return {"reuse": False,
            "why": f"a current reading {age}s old, past the "
                   f"{REUSE_CURRENT_S}s this layer will stand behind"}


@safe(None)
def store(inv: dict, *, now: int | None = None) -> int | None:
    """Write the whole investigation. Idempotent on `run_key`.

    The insert is DO NOTHING and the id is then read back, so two workers
    racing on the same subject produce one row and both return it.
    """
    now = int(now or _now())
    chain = (inv.get("chain") or "").lower()
    subject = norm_address(chain, inv.get("subject_id") or "")
    key = run_key(chain, inv.get("subject_type") or "", subject,
                  int(inv.get("reference_ts") or 0),
                  inv.get("agent_version"))
    facts = [f for f in (inv.get("facts") or []) if isinstance(f, dict)]
    unknown = [f for f in facts
               if f.get("data_state") in (c.UNKNOWN, c.UNAVAILABLE)]

    engine.execute(
        "INSERT INTO agent_investigations(run_key,chain,subject_type,"
        "subject_id,reference_ts,is_historical,trigger,mode,agent_version,"
        "status,decision,why,coverage,facts_total,facts_unknown,conflicts,"
        "self_check_ok,self_check,budget,triage,gaps,summary,engine_verdict,"
        "attempts,created_at,started_at,completed_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (run_key) DO UPDATE SET "
        # `is_historical` and `mode` were NOT in this list, so a row
        # enqueued while the agent was in one mode and run in another kept
        # the enqueue-time value -- and a row enqueued moments after its
        # reference time, then run a day later, was stored as current
        # while having been investigated as historical.
        "is_historical=excluded.is_historical, mode=excluded.mode, "
        "status=excluded.status, decision=excluded.decision, "
        "why=excluded.why, coverage=excluded.coverage, "
        "facts_total=excluded.facts_total, "
        "facts_unknown=excluded.facts_unknown, "
        "conflicts=excluded.conflicts, "
        "self_check_ok=excluded.self_check_ok, "
        "self_check=excluded.self_check, budget=excluded.budget, "
        "triage=excluded.triage, gaps=excluded.gaps, "
        "summary=excluded.summary, engine_verdict=excluded.engine_verdict, "
        "completed_at=excluded.completed_at, updated_at=excluded.updated_at",
        (key, chain, inv.get("subject_type"), subject,
         int(inv.get("reference_ts") or 0),
         1 if inv.get("is_historical") else 0,
         inv.get("trigger") or "MANUAL", inv.get("mode") or c.DISABLED,
         int(inv.get("agent_version") or c.AGENT_VERSION),
         inv.get("status") or c.COMPLETED, inv.get("decision"),
         (inv.get("why") or "")[:400] or None, inv.get("coverage"),
         len(facts), len(unknown), len(inv.get("conflicts") or []),
         1 if (inv.get("self_check") or {}).get("ok") else 0,
         engine.encode(inv.get("self_check")),
         engine.encode(inv.get("budget")),
         engine.encode(inv.get("triage")),
         engine.encode(inv.get("gaps")),
         engine.encode({"lines": inv.get("summary_lines"),
                        "conflicts": inv.get("conflicts"),
                        "disclaimers": inv.get("disclaimers"),
                        "candidate_withheld": inv.get("candidate_withheld")}),
         engine.encode(inv.get("engine_verdict")),
         0, now, inv.get("started_at") or now,
         inv.get("completed_at") or now, now), write=True)

    row = engine.one("SELECT id FROM agent_investigations WHERE run_key=?",
                     (key,))
    if not row:
        return None
    inv_id = int(row["id"])

    # Rewritten wholesale rather than appended to: the investigation is the
    # unit, and half of one run's evidence beside half of another's would
    # be a record of neither.
    engine.execute("DELETE FROM agent_evidence WHERE investigation_id=?",
                   (inv_id,), write=True)
    engine.execute("DELETE FROM agent_tool_calls WHERE investigation_id=?",
                   (inv_id,), write=True)

    roles = {id(f): "context" for f in facts}
    for role in ("supporting", "adverse", "unknown"):
        for f in (inv.get(role) or []):
            roles[id(f)] = role
    rows = []
    for f in facts:
        v = f.get("value")
        rows.append((
            inv_id, roles.get(id(f), "context"), str(f.get("fact"))[:80],
            float(v) if isinstance(v, (int, float)) and not isinstance(
                v, bool) else None,
            None if isinstance(v, (int, float)) and not isinstance(v, bool)
            else (str(v)[:200] if v is not None else None),
            f.get("source") or "RAYTRACK", (f.get("record") or "")[:80],
            f.get("data_state") or c.UNKNOWN, f.get("reference_ts"),
            f.get("observed_at"), f.get("knowledge_ts"), f.get("sample"),
            (f.get("why") or "")[:300] or None,
            engine.encode({k: val for k, val in f.items()
                           if k not in ("fact", "value", "source", "record",
                                        "data_state", "reference_ts",
                                        "observed_at", "knowledge_ts",
                                        "sample", "why")}) or None,
            now))
    if rows:
        engine.executemany(
            "INSERT INTO agent_evidence(investigation_id,role,fact,"
            "value_num,value_text,source,record,data_state,reference_ts,"
            "observed_at,knowledge_ts,sample,why,detail,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows, write=True)

    calls = []
    for i, entry in enumerate((inv.get("budget") or {}).get("log")
                              or inv.get("tool_log") or []):
        calls.append((inv_id, i, str(entry.get("tool"))[:60],
                      entry.get("state") or "OK",
                      engine.encode(entry.get("args")),
                      entry.get("facts"), entry.get("ms"),
                      (entry.get("why") or "")[:200] or None, now))
    if calls:
        engine.executemany(
            "INSERT INTO agent_tool_calls(investigation_id,seq,tool,state,"
            "args,facts,ms,why,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            calls, write=True)
    return inv_id


@safe({})
def recent(limit: int = 50, offset: int = 0, *, decision: str | None = None,
           chain: str | None = None, status: str | None = None) -> dict:
    where, args = ["1=1"], []
    for col, val in (("decision", decision), ("chain", chain),
                     ("status", status)):
        if val:
            where.append(f"{col}=?")
            args.append(val)
    clause = " AND ".join(where)
    rows = engine.query(
        f"SELECT id, chain, subject_type, subject_id, reference_ts, "
        f"is_historical, trigger, mode, status, decision, coverage, "
        f"facts_total, facts_unknown, conflicts, self_check_ok, "
        f"outcome_status, created_at, completed_at, budget "
        f"FROM agent_investigations WHERE {clause} "
        f"ORDER BY id DESC LIMIT ? OFFSET ?",
        (*args, int(limit), int(offset))) or []
    out = []
    for r in rows:
        item = dict(r)
        b = engine.decode(item.pop("budget", None)) or {}
        item["tool_calls"] = b.get("tool_calls")
        item["nansen_calls"] = b.get("nansen_calls")
        item["provider_calls"] = b.get("provider_calls")
        item["duration_ms"] = b.get("duration_ms")
        out.append(item)
    return {
        "rows": out,
        "by_decision": {r["decision"]: r["n"] for r in (engine.query(
            "SELECT decision, COUNT(*) AS n FROM agent_investigations "
            "WHERE decision IS NOT NULL GROUP BY decision") or [])},
        "by_status": {r["status"]: r["n"] for r in (engine.query(
            "SELECT status, COUNT(*) AS n FROM agent_investigations "
            "GROUP BY status") or [])},
    }


@safe({})
def health() -> dict:
    """Counts the health block needs. Grouped reads, never a bare COUNT(*)
    over the whole table on every poll."""
    by_status = {r["status"]: r["n"] for r in (engine.query(
        "SELECT status, COUNT(*) AS n FROM agent_investigations "
        "GROUP BY status") or [])}
    # Bounded to the finished rows, which `ix_aginv_status` serves. An
    # unfiltered MAX over a growing table on every health poll is the
    # shape that turns a diagnostic into the outage.
    last = engine.one(
        "SELECT MAX(completed_at) AS at FROM agent_investigations "
        "WHERE status=?", (c.COMPLETED,)) or {}
    return {
        "by_status": by_status,
        "queued": by_status.get(c.PENDING, 0),
        "running": by_status.get(c.RUNNING, 0),
        "completed": by_status.get(c.COMPLETED, 0),
        "failed": by_status.get(c.FAILED, 0),
        "expired": by_status.get(c.EXPIRED, 0),
        "blocked": by_status.get(c.BLOCKED, 0),
        "last_completed_at": last.get("at"),
    }


@safe(0)
def expire(now: int | None = None) -> int:
    """A stuck investigation must expire. No infinite retries.

    A row whose lease ran out goes back to PENDING until it has used its
    attempts, and then becomes EXPIRED rather than being retried for ever.
    The distinction matters: EXPIRED is a state somebody can look at, and
    a silent infinite retry is a queue that looks busy and is not.
    """
    now = int(now or _now())
    engine.execute(
        "UPDATE agent_investigations SET status=?, lease_until=NULL, "
        "updated_at=? WHERE status=? AND lease_until IS NOT NULL "
        "AND lease_until < ? AND attempts < ?",
        (c.PENDING, now, c.RUNNING, now, MAX_ATTEMPTS), write=True)
    return engine.affected(
        "UPDATE agent_investigations SET status=?, lease_until=NULL, "
        "why=?, updated_at=? WHERE status=? AND lease_until IS NOT NULL "
        "AND lease_until < ? AND attempts >= ?",
        (c.EXPIRED, "the investigation exceeded its attempts and was not "
                    "retried again", now, c.RUNNING, now, MAX_ATTEMPTS))
