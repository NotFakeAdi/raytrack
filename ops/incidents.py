"""The incident and repair ledger, and the repair packet for §17.

Two tables and one rule between them: an INCIDENT is a thing that is
wrong; a REPAIR is something that was done about it. They are separate
because one incident can be attempted several times, and because
"detected at" and "repaired at" are different clocks -- a ledger that
carried one timestamp could not answer how long anything was broken for.

**Dedup is on a FINGERPRINT, not on the text.** The same stalled watcher
observed on forty consecutive passes is ONE incident with an occurrence
count. Fingerprinting on the message would have made a counter in the
text -- "queue depth 41", then 42, then 43 -- into forty-one incidents and
forty-one messages, which is the noise §12 is about wearing an ops hat.

**REPAIRED and VERIFIED are different columns.** A playbook that ran is
not a playbook that worked. §68 forbids claiming self-healing for an
action that merely retried, and the only way to make that checkable is to
store the check's result separately from the action's.
"""
from __future__ import annotations

import hashlib
import json
import time

from data import engine
from data.repo import safe

from . import contract as c


def _now() -> int:
    return int(time.time())


def _json(v):
    if v is None:
        return None
    try:
        return json.dumps(v, separators=(",", ":"), default=str)[:8000]
    except Exception:                                        # noqa: BLE001
        return None


def _load(v):
    if not v:
        return None
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except Exception:                                        # noqa: BLE001
        return None


def fingerprint(subsystem: str, kind: str, subject: str = "") -> str:
    """Identity of the PROBLEM, deliberately coarse.

    Subsystem plus kind plus an optional subject, and nothing else -- no
    counts, no timestamps, no error text. Two observations of the same
    broken thing must land on the same fingerprint even when the numbers
    inside them have moved on.
    """
    raw = f"{subsystem}|{kind}|{subject}".lower()
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


# ------------------------------------------------------------- incidents --

@safe(None)
def raise_incident(subsystem: str, kind: str, title: str, *,
                   severity: str = c.SEV_MEDIUM, subject: str = "",
                   detail: dict | None = None,
                   packet: dict | None = None,
                   needs_human: bool = False,
                   now: int | None = None) -> dict | None:
    """Record that something is wrong. Idempotent on the fingerprint.

    Returns the row plus `first`, which is what the notifier reads: a
    repeat occurrence inside the cooldown is recorded and NOT re-sent.
    Without that, one broken provider is one message a minute for ever.
    """
    now = int(now or _now())
    fp = fingerprint(subsystem, kind, subject)
    engine.execute(
        "INSERT INTO ops_incidents(fingerprint,subsystem,kind,severity,"
        "title,detail,repair_packet,needs_human,state,occurrences,"
        "detected_at,last_seen_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (fingerprint) DO UPDATE SET "
        "occurrences = ops_incidents.occurrences + 1, "
        "last_seen_at = excluded.last_seen_at, "
        "updated_at = excluded.updated_at, "
        "severity = excluded.severity, "
        "title = excluded.title, "
        "detail = COALESCE(excluded.detail, ops_incidents.detail), "
        "repair_packet = COALESCE(excluded.repair_packet, "
        "                         ops_incidents.repair_packet), "
        # A resolved incident that happens again is DETECTED again. It is
        # not reopened as ACKNOWLEDGED: somebody acknowledged the previous
        # occurrence, not this one.
        "state = CASE WHEN ops_incidents.state IN ('RESOLVED') "
        "             THEN 'DETECTED' ELSE ops_incidents.state END",
        (fp, subsystem, kind, severity, str(title)[:300], _json(detail),
         _json(packet), 1 if needs_human else 0, c.DETECTED, 1, now, now,
         now), write=True)
    row = by_fingerprint(fp)
    if not row:
        return None
    row["first"] = int(row.get("occurrences") or 1) == 1
    row["should_notify"] = _should_notify(row, now)
    return row


def _should_notify(row: dict, now: int) -> bool:
    """§18's dedup: do not spam repeated failures.

    First occurrence always. After that only once per cooldown, and a P0
    never goes quiet for longer than the cooldown either -- silence is not
    a safe default for a data-integrity problem.
    """
    last = row.get("reported_at")
    if not last:
        return True
    return (now - int(last)) >= c.incident_cooldown_s()


@safe(None)
def mark_reported(incident_id: int, now: int | None = None) -> None:
    engine.execute("UPDATE ops_incidents SET reported_at=?, updated_at=? "
                   "WHERE id=?", (int(now or _now()), int(now or _now()),
                                  int(incident_id)), write=True)


@safe(None)
def by_fingerprint(fp: str) -> dict | None:
    row = engine.one("SELECT * FROM ops_incidents WHERE fingerprint=?", (fp,))
    if row:
        row["detail"] = _load(row.get("detail"))
        row["repair_packet"] = _load(row.get("repair_packet"))
    return row


@safe(None)
def by_id(incident_id: int) -> dict | None:
    row = engine.one("SELECT * FROM ops_incidents WHERE id=?",
                     (int(incident_id),))
    if row:
        row["detail"] = _load(row.get("detail"))
        row["repair_packet"] = _load(row.get("repair_packet"))
    return row


@safe(False)
def resolve(incident_id: int, why: str, now: int | None = None) -> bool:
    """Close an incident because it is no longer observed.

    Called by the supervisor when the thing it was about now reads
    healthy -- never by a repair, because a repair that closed its own
    incident would be marking its own homework, which is precisely the
    verification gap this ledger exists to expose.
    """
    now = int(now or _now())
    return bool(engine.affected(
        "UPDATE ops_incidents SET state=?, resolved_at=?, updated_at=?, "
        "detail=COALESCE(detail,?) WHERE id=? AND state<>?",
        (c.RESOLVED, now, now, _json({"resolved_why": why}),
         int(incident_id), c.RESOLVED)))


@safe(False)
def acknowledge(incident_id: int, operator: str,
                now: int | None = None) -> bool:
    """A person has seen it. Requires a name, like every other action here."""
    if not (operator or "").strip():
        return False
    now = int(now or _now())
    return bool(engine.affected(
        "UPDATE ops_incidents SET state=?, acked_at=?, acked_by=?, "
        "updated_at=? WHERE id=?",
        (c.ACKNOWLEDGED, now, str(operator)[:64], now, int(incident_id))))


@safe([])
def open_incidents(limit: int = 50, needs_human: bool | None = None) -> list:
    q = ("SELECT * FROM ops_incidents WHERE state NOT IN (?, ?) ")
    args: tuple = (c.RESOLVED, c.ACKNOWLEDGED)
    if needs_human is not None:
        q += "AND needs_human=? "
        args += (1 if needs_human else 0,)
    rows = engine.query(
        q + "ORDER BY CASE severity WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 "
            "WHEN 'P2' THEN 2 ELSE 3 END, last_seen_at DESC LIMIT ?",
        args + (int(limit),)) or []
    for r in rows:
        r["detail"] = _load(r.get("detail"))
        r["repair_packet"] = _load(r.get("repair_packet"))
    return rows


@safe([])
def recent_incidents(limit: int = 100, state: str | None = None) -> list:
    q, args = "SELECT * FROM ops_incidents", ()
    if state:
        q, args = q + " WHERE state=?", (state,)
    rows = engine.query(q + " ORDER BY last_seen_at DESC LIMIT ?",
                        args + (int(limit),)) or []
    for r in rows:
        r["detail"] = _load(r.get("detail"))
        r["repair_packet"] = _load(r.get("repair_packet"))
    return rows


# --------------------------------------------------------------- repairs --

@safe(None)
def record_repair(playbook: str, subsystem: str, issue: str, action: str, *,
                  incident_id: int | None = None,
                  severity: str = c.SEV_MEDIUM,
                  previous_state: str | None = None,
                  new_state: str | None = None,
                  verification_result: str | None = None,
                  verified: bool = False,
                  status: str = c.REPAIRED_S,
                  attempts: int = 1, duration_ms: int | None = None,
                  detected_at: int | None = None,
                  now: int | None = None) -> dict | None:
    """Write one repair attempt. Returns the row, for the card.

    `verified` is passed separately from `status` and is never inferred
    from it. A caller that ran an action and did not check gets
    `verified=0`, and `cards.repaired` then prints "action ran;
    verification did not confirm it" rather than SELF-HEALED.
    """
    now = int(now or _now())
    # VERIFIED is a status a caller may not simply assert. It is derived
    # here from the verification flag, so a playbook cannot claim the
    # stronger word by passing it in.
    if status == c.VERIFIED and not verified:
        status = c.DEGRADED
    if verified and status == c.REPAIRED_S:
        status = c.VERIFIED
    rid = engine.returning_id(
        "INSERT INTO ops_repairs(incident_id,playbook,subsystem,issue,"
        "severity,action,previous_state,new_state,verification_result,"
        "verified,attempts,duration_ms,repair_version,status,detected_at,"
        "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (incident_id, playbook, subsystem, str(issue)[:300],
         severity, str(action)[:300], previous_state, new_state,
         (verification_result or "")[:300] or None, 1 if verified else 0,
         int(attempts), duration_ms, c.REPAIR_VERSION, status,
         detected_at, now))
    if rid is None:
        return None
    return engine.one("SELECT * FROM ops_repairs WHERE id=?", (int(rid),))


@safe([])
def recent_repairs(limit: int = 50, subsystem: str | None = None) -> list:
    q, args = "SELECT * FROM ops_repairs", ()
    if subsystem:
        q, args = q + " WHERE subsystem=?", (subsystem,)
    return engine.query(q + " ORDER BY id DESC LIMIT ?",
                        args + (int(limit),)) or []


@safe(0)
def attempts_for(incident_id: int) -> int:
    return int(engine.scalar(
        "SELECT COUNT(*) FROM ops_repairs WHERE incident_id=?",
        (int(incident_id),), default=0) or 0)


@safe(None)
def last_attempt_at(incident_id: int) -> int | None:
    v = engine.scalar("SELECT MAX(created_at) FROM ops_repairs "
                      "WHERE incident_id=?", (int(incident_id),))
    return int(v) if v else None


# --------------------------------------------------------- repair packet --

def packet(symptom: str, *, subsystem: str, route: str | None = None,
           worker: str | None = None, facts: dict | None = None,
           trace: str | None = None, ids: dict | None = None,
           likely_module: str | None = None,
           suggested_test: str | None = None,
           unknown: list | None = None,
           last_healthy_release: str | None = None,
           now: int | None = None) -> dict:
    """§17. Everything the next session needs, and nothing it must not get.

    Evidence only. There is no field here for a patch, a command or a
    diff, because the moment this structure can carry one, something
    downstream will run it -- and "the system wrote its own fix" is the
    one capability §17 exists to withhold.

    `trace` is truncated and redacted through `data.repo.redact`, which is
    the same function every other error string in this repository passes
    through: a stack trace is the most likely place for a connection URL
    with a password in it to reach a chat room.
    """
    from data.repo import redact
    now = int(now or _now())
    out = {
        "symptom": str(symptom)[:400],
        "subsystem": subsystem,
        "detected_at": now,
        "route": route,
        "worker": worker,
        # A fact nobody read is left out, never stored as the string
        # "None": `str()` on every value printed "Last_error None" on the
        # incident card (the "Issue: None" bug the cards module documents).
        "facts": {k: str(v)[:200] for k, v in (facts or {}).items()
                  if v is not None},
        "ids": ids or {},
        "trace": (redact(trace)[:2000] if trace else None),
        "likely_module": likely_module,
        "suggested_test": suggested_test,
        "unknown": list(unknown or []),
        # The release RUNNING when this was detected -- which is all this
        # function can know. It was stored as `last_healthy_release`,
        # defaulted to the running release, and the card printed "Last
        # healthy release: <the release with the problem>". No lookup of a
        # healthy release exists, so that key is only written when a caller
        # passes one.
        "release_at_detection": _release(),
        "repair_version": c.REPAIR_VERSION,
        "note": "evidence for a person. Nothing here is executable, and "
                "nothing in ops/ may generate, modify or run source.",
    }
    if last_healthy_release:
        out["last_healthy_release"] = last_healthy_release
    return out


def _release() -> str | None:
    try:
        import changelog
        return (changelog.RELEASES[0]["version"]
                if changelog.RELEASES else None)
    except Exception:                                        # noqa: BLE001
        return None


# ---------------------------------------------------------------- health --

@safe({})
def health(window_s: int = 86400, now: int | None = None) -> dict:
    """Grouped counts over a bounded window. §40."""
    now = int(now or _now())
    since = now - int(window_s)
    inc = engine.query(
        "SELECT state, COUNT(*) AS n FROM ops_incidents "
        "WHERE last_seen_at >= ? GROUP BY state", (since,)) or []
    sev = engine.query(
        "SELECT severity, COUNT(*) AS n FROM ops_incidents "
        "WHERE last_seen_at >= ? AND state NOT IN (?, ?) GROUP BY severity",
        (since, c.RESOLVED, c.ACKNOWLEDGED)) or []
    rep = engine.query(
        "SELECT status, COUNT(*) AS n FROM ops_repairs "
        "WHERE created_at >= ? GROUP BY status", (since,)) or []
    by_status = {r["status"]: int(r["n"]) for r in rep}
    needs = int(engine.scalar(
        "SELECT COUNT(*) FROM ops_incidents WHERE needs_human=1 "
        "AND state NOT IN (?, ?)", (c.RESOLVED, c.ACKNOWLEDGED),
        default=0) or 0)
    last = engine.one("SELECT subsystem, playbook, status, verified, "
                      "created_at FROM ops_repairs ORDER BY id DESC LIMIT 1")
    open_n = sum(n for s, n in
                 ((r["state"], int(r["n"])) for r in inc)
                 if s not in (c.RESOLVED, c.ACKNOWLEDGED))
    return {
        "window_s": window_s,
        "incidents": {"by_state": {r["state"]: int(r["n"]) for r in inc},
                      "open": open_n,
                      "by_severity": {r["severity"]: int(r["n"])
                                      for r in sev}},
        "repairs": {"by_status": by_status,
                    "verified": by_status.get(c.VERIFIED, 0),
                    "failed": by_status.get(c.FAILED, 0),
                    "degraded": by_status.get(c.DEGRADED, 0)},
        "needs_human": needs,
        "last_self_heal": last,
        # UNKNOWN when there is nothing to judge, never HEALTHY. §37.
        "state": (c.BLOCKED if needs else
                  c.DEGRADED if open_n else
                  c.HEALTHY if (inc or rep) else c.UNKNOWN),
    }
