"""The investigation queue, its checkpoints, and its own follow-up.

Two things make this an engine rather than a list of jobs, and both are the
difference between noticing something and understanding it.

**An investigation ACCUMULATES.** One subject has one investigation
(`contract.investigation_key`, UNIQUE in the schema). A pool that earned a
look because of its deployer and then again because a known whale bought is
ONE investigation holding two pieces of evidence -- not two investigations
each holding half of it and neither able to reach a verdict. Every observation
appends a CHECKPOINT, so the record only ever grows: what was seen, when, what
moved since, and what it cost. Nothing here recomputes a past state, because a
past state cannot be recomputed -- liquidity, holders and prices have all moved
by the time anybody asks. `what_changed()` reads the two stored snapshots and
diffs those.

**Insufficient evidence SCHEDULES, it does not discard.** The candidates worth
the most are the ones that look like nothing yet: a pool ten minutes old with
two buyers. A queue that drops what it cannot conclude on the first pass throws
away exactly those, and the thing it was built to catch happens forty minutes
later with nobody watching. So `schedule()` is a first-class outcome beside
`settle()`, `status` becomes WATCHING, and the row comes back around.

What keeps that bounded rather than infinite: a per-investigation cost budget
that `spend()` debits atomically and refuses when it is gone, a revisit delay
clamped at both ends, a lease so a worker that dies does not strand a row in
INVESTIGATING forever, and an attempt cap so a subject nothing can read stops
occupying the head of the queue.

This module owns the `autonomous_investigations` and `autonomous_checkpoints`
tables and NOTHING else. It never reads a chain, never calls a provider, and
never decides anything -- a caller brings the evidence, `decisions.py` reads
it, `alerts.py` sends. What is stored here is the engine's own working state.
"""
from __future__ import annotations

from audit.redact import redact
from data import engine
from data.models import norm_address
from data.repo import safe

from . import contract

# --------------------------------------------------------------- the knobs --
#
# PRIORITY IS HIGHER-IS-MORE-URGENT here, which is the OPPOSITE of
# `services/wallet_backfill.py` where 1 is an operator's own investigation and
# `next_job` orders ASC. Stated out loud because the two queues sit beside each
# other in a worker, and the reader who just came from that one will otherwise
# write `ORDER BY priority ASC` and quietly serve the least interesting
# subjects first.
LEASE_S = contract._int_env("AUTONOMOUS_INV_LEASE_S", 10 * 60)
MAX_ATTEMPTS = contract._int_env("AUTONOMOUS_INV_MAX_ATTEMPTS", 5)
DEFAULT_BUDGET = contract._int_env("AUTONOMOUS_INV_BUDGET", 12)
MIN_REVISIT_S = contract._int_env("AUTONOMOUS_INV_MIN_REVISIT_S", 60)
MAX_REVISIT_S = contract._int_env("AUTONOMOUS_INV_MAX_REVISIT_S", 6 * 3600)
DUE_LIMIT = contract._int_env("AUTONOMOUS_INV_DUE_LIMIT", 10)
# How long an investigation may keep asking for another look without ever
# concluding. Deliberately much longer than the triage window: coming back to
# a candidate for a week is the follow-up behaviour this engine is FOR, and
# only past that is it a row that will never become anything.
STALE_INVESTIGATION_S = contract._int_env("AUTONOMOUS_INV_STALE_S", 7 * 86400)

# Checkpoint kinds. Free text in the column, fixed here, for the same reason
# `contract.py` exists at all: a kind nothing writes is a filter that silently
# matches nothing.
OPENED = "OPENED"
JOINED = "JOINED"
REOPENED = "REOPENED"
OBSERVATION = "OBSERVATION"
SCHEDULED = "SCHEDULED"
SETTLED = "SETTLED"

_OPEN_IN = ",".join("?" for _ in contract.OPEN_STATES)

# A diff walks a snapshot the worker wrote, so it is ours -- but a worker loop
# is still no place for an unbounded walk over a structure a provider shaped.
_MAX_DIFF_DEPTH = 2
_MAX_DIFF_FIELDS = 40
_MISSING = object()


def _now() -> int:
    return engine.now()


# ------------------------------------------------------------- reading back --

def _row(row: dict | None) -> dict | None:
    """One stored investigation, with its JSON decoded and its budget stated."""
    if not row:
        return None
    out = dict(row)
    out["evidence"] = engine.decode(out.get("evidence"))
    budget = int(out.get("cost_budget") or 0)
    spent = int(out.get("cost_spent") or 0)
    out["cost_left"] = max(0, budget - spent)
    return out


@safe(None)
def get(inv_id: int) -> dict | None:
    return _row(engine.one(
        "SELECT * FROM autonomous_investigations WHERE id=?", (inv_id,)))


@safe(None)
def find(entity_type: str, entity_id: str, chain: str) -> dict | None:
    """The investigation for a subject, open or settled, or None."""
    key = contract.investigation_key(
        entity_type, norm_address(chain, entity_id or ""), chain)
    return _row(_by_key(key))


def _by_key(key: str) -> dict | None:
    return engine.one(
        "SELECT * FROM autonomous_investigations WHERE investigation_key=?",
        (key,))


# ------------------------------------------------------------------ opening --

@safe({"id": None, "new": False, "state": contract.UNAVAILABLE,
       "why": "the store would not take the investigation"})
def open_for(entity_type: str, entity_id: str, chain: str, *, reason: str,
             trigger_event_id: int | None = None, priority: float = 0,
             cost_budget: int = DEFAULT_BUDGET) -> dict:
    """Open an investigation into a subject, or JOIN the one already open.

    Joining rather than opening a rival is the whole point: the key is the
    subject, never the trigger. A second event raises the priority if it is a
    stronger reason to look, pulls a scheduled revisit forward if it is, adds
    an observation and appends a checkpoint naming the new reason -- and leaves
    `reason` alone, because the FIRST reason is the label this row was opened
    under, and a column that quietly became whatever happened most recently
    would make "why does the engine look at things" unanswerable from the
    store. Every later reason is on the timeline instead.
    """
    chain = (chain or "").strip().lower()
    if not contract.is_chain(chain):
        return {"id": None, "new": False, "state": contract.NOT_APPLICABLE,
                "why": f"{chain or 'no chain'} is not a supported chain"}
    if reason not in contract.REASONS:
        return {"id": None, "new": False, "state": contract.NOT_APPLICABLE,
                "why": f"{reason} is not a known reason"}
    # Safe for every subject type: `norm_address` folds an EVM address and
    # leaves base58 alone, and a cluster or launchpad id is neither.
    subject = norm_address(chain, entity_id or "")
    if not subject or not entity_type:
        return {"id": None, "new": False, "state": contract.NOT_APPLICABLE,
                "why": "no subject to investigate"}

    key = contract.investigation_key(entity_type, subject, chain)
    now = _now()
    budget = max(0, int(cost_budget or 0))
    # `affected`, not `execute`: the whole question here is whether this
    # statement INSERTED or hit the conflict, and `execute` answers only "did
    # it run". Timestamps cannot answer it either -- a second event about the
    # same pool in the same second is the normal case in a launch burst, and
    # reading "created just now" as "I created it" opened a rival OPENED
    # checkpoint and dropped the join that should have raised the priority.
    inserted = engine.affected(
        "INSERT INTO autonomous_investigations(investigation_key,"
        "trigger_event_id,entity_type,entity_id,chain,reason,status,priority,"
        "cost_budget,cost_spent,created_at,updated_at,next_check_at,"
        "attempt_count,observations) VALUES(?,?,?,?,?,?,?,?,?,0,?,?,?,0,1) "
        "ON CONFLICT (investigation_key) DO NOTHING",
        (key, trigger_event_id, entity_type, subject, chain, reason,
         contract.QUEUED, float(priority), budget, now, now, now)) > 0
    row = _by_key(key)
    if not row:
        return {"id": None, "new": False, "state": contract.UNAVAILABLE,
                "why": "the store would not take the investigation"}

    inv_id = int(row["id"])
    if inserted:
        # The INSERT already counted the trigger as the first observation, so
        # the note is appended WITHOUT bumping it again.
        _append(inv_id, OPENED,
                f"opened by {_note(reason, trigger_event_id)}",
                changed={"reason": reason, "event": trigger_event_id})
        return {"id": inv_id, "new": True, "status": contract.QUEUED,
                "priority": float(row.get("priority") or 0)}

    if row.get("status") not in contract.OPEN_STATES:
        return _reopen(row, reason, trigger_event_id, float(priority), budget,
                       now)
    return _join(row, reason, trigger_event_id, float(priority), budget, now)


def _note(reason: str, event_id: int | None) -> str:
    return f"{reason} (event {event_id})" if event_id else reason


def _already_noted(inv_id: int, event_id: int | None) -> bool:
    """Has this exact trigger already been recorded against this row?

    Idempotency needs an IDENTITY, and the trigger event is the only one there
    is: a redelivered webhook, a retry after a restart and a backfill filling a
    gap all arrive as the same `autonomous_events` row, and joining three times
    would inflate `observations` -- the number a later phase reads as "how much
    have we seen". With no event id there is no identity, so nothing is
    de-duplicated and the observation is counted, which is the honest reading:
    inventing a key out of the reason alone would silently discard real repeat
    observations.

    The wildcard is in the PARAMETER, never in the SQL, so `to_pyformat` has no
    literal `%` to double; the scan is over one investigation's own handful of
    checkpoints.
    """
    if not event_id:
        return False
    return bool(engine.scalar(
        "SELECT 1 FROM autonomous_checkpoints WHERE investigation_id=? AND "
        "summary LIKE ? LIMIT 1", (inv_id, f"%(event {int(event_id)})%")))


def _join(row: dict, reason: str, event_id: int | None, priority: float,
          budget: int, now: int) -> dict:
    inv_id = int(row["id"])
    out = {"id": inv_id, "new": False, "status": row.get("status"),
           "priority": max(float(row.get("priority") or 0), priority)}
    if _already_noted(inv_id, event_id):
        out["joined"] = False
        return out
    # GREATEST/LEAST, never SQLite's two-argument MAX/MIN, which Postgres does
    # not have. The CASE reads the OLD priority on both backends, so "stronger
    # than what is stored" means what it says.
    engine.execute(
        "UPDATE autonomous_investigations SET priority=GREATEST(priority,?), "
        "cost_budget=GREATEST(cost_budget,?), observations=observations+1, "
        "next_check_at=CASE WHEN ?>priority THEN "
        "LEAST(COALESCE(next_check_at,?),?) ELSE next_check_at END, "
        "updated_at=? WHERE id=?",
        (priority, budget, priority, now, now, now, inv_id), write=True)
    _append(inv_id, JOINED, f"joined by {_note(reason, event_id)}",
            changed={"reason": reason, "event": event_id,
                     "priority": out["priority"]})
    out["joined"] = True
    return out


def _reopen(row: dict, reason: str, event_id: int | None, priority: float,
            budget: int, now: int) -> dict:
    """A settled subject came back. One row, re-opened, history intact.

    The key is UNIQUE, so there is no second row to open -- and that is the
    better shape anyway: the checkpoints already attached to this subject are
    exactly the context the new round wants. The settled verdict is snapshotted
    into a checkpoint before it is cleared, because leaving a decision on a row
    that is now QUEUED would have the dashboard print a conclusion the engine
    has not reached yet.

    Unlike a join, this DOES take the new reason as the row's label: the round
    that just started is the one the row now describes. The previous label goes
    into the checkpoint with the rest of the settled state, so "why did we look
    at this the first time" survives being looked at a second time.
    """
    inv_id = int(row["id"])
    if _already_noted(inv_id, event_id):
        return {"id": inv_id, "new": False, "status": row.get("status"),
                "joined": False}
    _append(inv_id, REOPENED, f"reopened by {_note(reason, event_id)}",
            changed={"reason": reason, "event": event_id},
            snapshot=None, keep_snapshot=False,
            prior={"status": row.get("status"),
                   "reason": row.get("reason"),
                   "priority": row.get("priority"),
                   "decision": row.get("decision"),
                   "decision_why": row.get("decision_why"),
                   "alert_id": row.get("alert_id")})
    engine.execute(
        "UPDATE autonomous_investigations SET status=?, reason=?, "
        "priority=GREATEST(priority,?), cost_budget=?, cost_spent=0, "
        "attempt_count=0, observations=observations+1, next_check_at=?, "
        "decision=NULL, decision_why=NULL, decided_at=NULL, alert_id=NULL, "
        "error=NULL, updated_at=? WHERE id=?",
        (contract.QUEUED, reason, priority, budget, now, now, inv_id),
        write=True)
    return {"id": inv_id, "new": False, "status": contract.QUEUED,
            "reopened": True, "joined": True}


# -------------------------------------------------------------- the queue --

@safe([])
def due(now: int | None = None, limit: int = DUE_LIMIT) -> list:
    """Open investigations whose time has come, most urgent first.

    The lease is the third clause. A row in INVESTIGATING belongs to a worker
    that claimed it; it is invisible here until `LEASE_S` has passed, after
    which it is assumed the process died mid-pass and the subject is offered
    again. Without it a Railway redeploy in the middle of a pass strands the
    investigation in INVESTIGATING forever -- the failure
    `services/wallet_backfill.py` already carries STALE_RUNNING for, in the
    same shape so the two queues behave alike.
    """
    now = now or _now()
    rows = engine.query(
        f"SELECT * FROM autonomous_investigations WHERE status IN ({_OPEN_IN})"
        " AND COALESCE(next_check_at,0)<=? AND attempt_count<? "
        "AND (status<>? OR COALESCE(started_at,0)<?) "
        "ORDER BY priority DESC, COALESCE(next_check_at,0) ASC LIMIT ?",
        (*contract.OPEN_STATES, now, MAX_ATTEMPTS, contract.INVESTIGATING,
         now - LEASE_S, max(1, int(limit))))
    return [_row(r) for r in rows or []]


@safe(False)
def claim(inv_id: int) -> bool:
    """Take an investigation, atomically. False means somebody else has it.

    The claim is the same predicate `due()` selects on, applied as the WHERE of
    the UPDATE, so two workers reading the same `due()` page cannot both
    proceed: the second one's UPDATE matches nothing and it moves on. Checking
    then writing would let both through, and both would spend the budget.
    """
    now = _now()
    return bool(engine.affected(
        "UPDATE autonomous_investigations SET status=?, started_at=?, "
        "updated_at=?, attempt_count=attempt_count+1 WHERE id=? AND status IN "
        f"({_OPEN_IN}) AND (status<>? OR COALESCE(started_at,0)<?)",
        (contract.INVESTIGATING, now, now, inv_id, *contract.OPEN_STATES,
         contract.INVESTIGATING, now - LEASE_S)))


# ------------------------------------------------------------ checkpoints --

def _append(inv_id: int, kind: str, summary: str, changed=None,
            snapshot=None, cost: int = 0, keep_snapshot: bool = True,
            prior=None) -> int | None:
    """The append-only write. Observations are bumped by `checkpoint()`, here.

    Split from `checkpoint()` because `observations` counts what the engine
    LOOKED AT, and a scheduling note or a settled verdict is not something it
    looked at. A note that inflated the count would make "seen three times"
    mean "seen once and re-scheduled twice".
    """
    if prior is not None:
        changed = dict(changed or {})
        changed["prior"] = prior
    return engine.returning_id(
        "INSERT INTO autonomous_checkpoints(investigation_id,ts,kind,summary,"
        "changed,snapshot,cost) VALUES(?,?,?,?,?,?,?)",
        (inv_id, _now(), kind, summary, engine.encode(changed),
         engine.encode(snapshot) if keep_snapshot else None, max(0, int(cost))))


@safe(None)
def checkpoint(inv_id: int, kind: str, summary: str, changed=None,
               snapshot=None, cost: int = 0) -> int | None:
    """Record one observation of a subject, and what it cost to make.

    `cost` is recorded ON the checkpoint for the timeline and is deliberately
    NOT added to `cost_spent`: `spend()` is the one place the budget is
    debited. Two writers to one counter drift, and this pair would drift in the
    expensive direction -- the budget emptying at half the work, every
    investigation stopping early, and nothing saying why.
    """
    cid = _append(inv_id, kind or OBSERVATION, summary, changed=changed,
                  snapshot=snapshot, cost=cost)
    engine.execute(
        "UPDATE autonomous_investigations SET observations=observations+1, "
        "updated_at=? WHERE id=?", (_now(), inv_id), write=True)
    return cid


@safe([])
def timeline(inv_id: int, limit: int = 200) -> list:
    """Every checkpoint, oldest first, for the detail page."""
    rows = engine.query(
        "SELECT id, ts, kind, summary, changed, snapshot, cost FROM "
        "autonomous_checkpoints WHERE investigation_id=? ORDER BY ts ASC, "
        "id ASC LIMIT ?", (inv_id, max(1, int(limit))))
    out = []
    for r in rows or []:
        row = dict(r)
        row["changed"] = engine.decode(row.get("changed"))
        row["snapshot"] = engine.decode(row.get("snapshot"))
        out.append(row)
    return out


# ------------------------------------------------------- what changed --

@safe({"state": contract.UNAVAILABLE, "changes": [], "lines": [],
       "why": "the stored checkpoints could not be read"})
def what_changed(inv_id: int) -> dict:
    """The diff between the last two stored snapshots. Nothing is recomputed.

    Recomputing "before" is impossible: liquidity, the holder list and the
    price have all moved by the time anybody asks, so a fresh read of the past
    would return the present and the diff would always be empty. The snapshots
    the worker wrote at the time are the only honest source.

    Fewer than two snapshots is INSUFFICIENT_DATA, never "nothing changed" --
    they are different sentences and only one of them is true.
    """
    rows = engine.query(
        "SELECT id, ts, snapshot FROM autonomous_checkpoints WHERE "
        "investigation_id=? AND snapshot IS NOT NULL ORDER BY ts DESC, "
        "id DESC LIMIT 2", (inv_id,))
    pair = [r for r in rows or [] if isinstance(engine.decode(r.get(
        "snapshot")), dict)]
    if len(pair) < 2:
        return {"state": contract.INSUFFICIENT_DATA, "changes": [],
                "lines": [], "observations": len(pair),
                "why": "one observation so far; nothing to compare it with"
                       if pair else "no observation has been recorded yet"}
    newer, older = pair[0], pair[1]
    after = _flatten(engine.decode(newer["snapshot"]))
    before = _flatten(engine.decode(older["snapshot"]))
    changes, unreadable = _diff(before, after)
    lines = [c["line"] for c in changes if c.get("line")]
    out = {
        "state": contract.CURRENT,
        "from_ts": older.get("ts"), "to_ts": newer.get("ts"),
        "span_s": int((newer.get("ts") or 0) - (older.get("ts") or 0)),
        "changes": changes, "lines": lines, "unreadable": unreadable,
    }
    if not changes:
        out["why"] = ("nothing measurable moved between the last two "
                      "observations")
    return out


def _num(v):
    """`v` as a number, or None when it is not one.

    A DATA_STATE string is emphatically not a number and must never become
    one. Reading a failed provider read as 0 is how a diff comes to report a
    pool losing all of its liquidity, which is the single most repeated rule in
    this codebase wearing its arithmetic hat.
    """
    if v is None or isinstance(v, bool) or isinstance(v, str):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _unreadable(v) -> bool:
    return v is None or (isinstance(v, str) and v in contract.DATA_STATES)


def _flatten(obj, prefix: str = "", depth: int = 0, out: dict | None = None
             ) -> dict:
    out = {} if out is None else out
    if not isinstance(obj, dict):
        return out
    for k, v in obj.items():
        if len(out) >= _MAX_DIFF_FIELDS:
            break
        name = f"{prefix}{k}"
        if isinstance(v, dict) and depth < _MAX_DIFF_DEPTH:
            _flatten(v, f"{name}.", depth + 1, out)
        else:
            out[name] = v
    return out


def _label(field: str) -> str:
    return field.replace(".", " ").replace("_", " ").strip()


def _fmt(n: float) -> str:
    if n == int(n) and abs(n) < 1e15:
        return f"{int(n):,}"
    return f"{n:,.2f}"


def _diff(before: dict, after: dict) -> tuple[list, list]:
    changes: list = []
    unreadable: list = []
    for field in sorted(set(before) | set(after)):
        b = before.get(field, _MISSING)
        a = after.get(field, _MISSING)
        if b is _MISSING or a is _MISSING:
            # A field only one side carries is an appearance or a
            # disappearance, never a move from zero.
            changes.append({"field": field, "kind": "value",
                            "from": None if b is _MISSING else b,
                            "to": None if a is _MISSING else a,
                            "line": f"{_label(field)} "
                                    + ("appeared" if b is _MISSING
                                       else "no longer reported")})
            continue
        if _unreadable(b) or _unreadable(a):
            if b != a:
                unreadable.append({"field": field, "from": b, "to": a})
            continue
        nb, na = _num(b), _num(a)
        if nb is not None and na is not None:
            entry = _number_change(field, nb, na)
            if entry:
                changes.append(entry)
            continue
        if isinstance(b, list) and isinstance(a, list):
            entry = _set_change(field, b, a)
            if entry:
                changes.append(entry)
            continue
        if b != a:
            changes.append({"field": field, "kind": "value", "from": b,
                            "to": a,
                            "line": f"{_label(field)} {str(b)[:40]} -> "
                                    f"{str(a)[:40]}"})
    return changes, unreadable


def _number_change(field: str, b: float, a: float) -> dict | None:
    d = a - b
    if d == 0:
        return None
    entry = {"field": field, "kind": "number", "from": b, "to": a, "delta": d}
    sign = "+" if d > 0 else "-"
    # A percentage of a COUNT reads as nonsense ("notable wallets +200%"), and
    # a count of dollars reads as noise. Small whole numbers are counted, the
    # rest are measured.
    if b == int(b) and a == int(a) and abs(b) <= 1000 and abs(a) <= 1000:
        entry["line"] = f"{sign}{abs(int(d))} {_label(field)}"
        return entry
    if b > 0:
        pct = d / b * 100.0
        entry["pct"] = round(pct, 1)
        entry["line"] = f"{_label(field)} {sign}{abs(pct):.0f}%"
        return entry
    # No percentage off a zero or a negative base: it is either undefined or
    # meaningless, and printing one would be a number the data does not
    # support.
    entry["line"] = f"{_label(field)} {_fmt(b)} -> {_fmt(a)}"
    return entry


def _set_change(field: str, b: list, a: list) -> dict | None:
    try:
        added = [x for x in a if x not in b]
        removed = [x for x in b if x not in a]
    except TypeError:
        return None
    if not added and not removed:
        return None
    d = len(a) - len(b)
    entry = {"field": field, "kind": "set", "added": added[:10],
             "removed": removed[:10], "delta": d}
    if d > 0:
        entry["line"] = f"+{d} {_label(field)}"
    elif d < 0:
        entry["line"] = f"-{abs(d)} {_label(field)}"
    else:
        entry["line"] = (f"{_label(field)} changed ({len(added)} in, "
                         f"{len(removed)} out)")
    return entry


# ------------------------------------------------------ revisit and settle --

@safe(False)
def schedule(inv_id: int, seconds: int, why: str) -> bool:
    """Come back to this subject later. The other half of a verdict.

    Clamped at both ends. The floor stops a worker rescheduling a subject into
    a tight loop that spends the whole budget in a minute; the ceiling stops a
    backoff walking off into next week, where a revisit is worthless because
    the thing it was watching for has already happened.

    `attempt_count` is reset, because reaching a scheduling decision IS getting
    somewhere: the cap exists to retire a subject nothing can read, not one the
    engine is deliberately revisiting.
    """
    delay = max(MIN_REVISIT_S, min(int(seconds or 0), MAX_REVISIT_S))
    now = _now()
    ok = engine.execute(
        "UPDATE autonomous_investigations SET status=?, next_check_at=?, "
        "attempt_count=0, updated_at=? WHERE id=?",
        (contract.WATCHING, now + delay, now, inv_id), write=True)
    _append(inv_id, SCHEDULED, f"revisit in {delay}s: {redact(why or '')[:160]}",
            changed={"next_check_at": now + delay, "delay_s": delay})
    return bool(ok)


@safe(False)
def settle(inv_id: int, status: str, *, decision: str | None = None,
           why: str | None = None, alert_id: int | None = None) -> bool:
    """Record where an investigation got to, and why.

    COALESCE on `decision` and `alert_id` so a later settle that does not name
    them cannot blank what an earlier one recorded -- the same rule every
    upsert in `data/` follows, for the same reason: a partial write must not
    erase a complete one.
    """
    if status not in contract.INVESTIGATION_STATES:
        return False
    if decision is not None and decision not in contract.DECISIONS:
        return False
    now = _now()
    terminal = status not in contract.OPEN_STATES
    failed = status == contract.FAILED
    err = redact(why or "")[:240] if failed else None
    ok = engine.execute(
        "UPDATE autonomous_investigations SET status=?, "
        "decision=COALESCE(?, decision), "
        "decision_why=COALESCE(?, decision_why), "
        "decided_at=CASE WHEN ?=1 THEN ? ELSE decided_at END, "
        "alert_id=COALESCE(?, alert_id), "
        "error=CASE WHEN ?=1 THEN ? ELSE NULL END, "
        "next_check_at=CASE WHEN ?=1 THEN NULL ELSE next_check_at END, "
        "attempt_count=CASE WHEN ?=1 THEN 0 ELSE attempt_count END, "
        "updated_at=? WHERE id=?",
        (status, decision, (why or None), 1 if decision else 0, now, alert_id,
         1 if failed else 0, err, 1 if terminal else 0, 0 if failed else 1,
         now, inv_id), write=True)
    summary = f"{status}"
    if decision:
        summary += f": {decision}"
    if why:
        summary += f" -- {redact(why)[:160]}"
    _append(inv_id, SETTLED, summary,
            changed={"status": status, "decision": decision,
                     "alert_id": alert_id})
    return bool(ok)


# ------------------------------------------------------------- the expiry --

@safe(0)
def expire(older_than_s: int, limit: int = 50, now: int | None = None) -> int:
    """Retire investigations nobody ever got to. Returns how many.

    A candidate that has sat QUEUED for longer than the window that made it
    interesting is not a candidate any more -- a pool that opened six hours
    ago is history, which is the same rule triage applies to an event, moved
    one step down the pipeline. Section 21 of the brief asks for exactly this
    ("no infinite recheck, bounded retries, expiry, cooldown") and without it
    the queue has no way to shrink: an engine that promotes faster than it
    looks accumulates a backlog which then blocks the back-pressure that was
    supposed to stop it.

    TWO passes, and the second one is the drain the queue never had.

    The first retires rows nobody ever started. The second retires rows that
    HAVE been looked at and have still not concluded after a long time -- and
    without it the queue cannot shrink at all. Every look ends in
    `schedule()` plus a non-terminal `settle()` for every decision except
    IGNORE, BLOCKED and a delivered ALERT, and `settle` resets
    `attempt_count`, so `MAX_ATTEMPTS` never fires; `claim()` stamps
    `started_at` permanently, so a never-started filter can never see the row
    again. Measured on production: ~5,000 investigations permanently due,
    every one of them immortal by construction.

    Nothing is thrown away by either pass. `settle` writes a status and a
    reason; the evidence, the checkpoints and the decision history all stay
    on the row, and the only thing that changes is that it stops asking for
    another look.
    """
    now = int(now if now is not None else _now())
    window = max(60, int(older_than_s))
    cutoff = now - window
    budget = max(1, int(limit))
    n = 0

    rows = engine.query(
        "SELECT id FROM autonomous_investigations WHERE status=? "
        "AND started_at IS NULL AND created_at<? ORDER BY created_at ASC "
        "LIMIT ?", (contract.QUEUED, cutoff, budget)) or []
    for row in rows:
        if settle(row["id"], contract.COMPLETED, decision=contract.IGNORE,
                  why=f"nobody looked at this within {window // 3600}h, so "
                      f"the window that made it worth looking at has closed"):
            n += 1

    left = budget - len(rows)
    if left <= 0:
        return n
    # The looked-at-and-never-concluded population. A much longer window than
    # the triage one: this is not "we were too slow", it is "we have looked
    # at this repeatedly and it has never become anything".
    old = now - max(window, STALE_INVESTIGATION_S)
    rows = engine.query(
        f"SELECT id, observations, created_at FROM autonomous_investigations "
        f"WHERE status IN ({_OPEN_IN}) AND started_at IS NOT NULL "
        f"AND COALESCE(updated_at, created_at)<? "
        f"ORDER BY COALESCE(updated_at, created_at) ASC LIMIT ?",
        (*contract.OPEN_STATES, old, left)) or []
    for row in rows:
        days = max(1, (now - int(row.get("created_at") or now)) // 86400)
        if settle(row["id"], contract.COMPLETED, decision=contract.IGNORE,
                  why=f"looked at {int(row.get('observations') or 0)} times "
                      f"over {days} days and never concluded; its evidence "
                      f"and checkpoints are kept"):
            n += 1
    return n


# ---------------------------------------------------------------- the money --

@safe(False)
def spend(inv_id: int, units: int) -> bool:
    """Debit the budget. False means stop -- there is nothing left to spend.

    Conditional on the row, not checked in Python, so two passes cannot both
    read "3 left" and both spend it. A caller that gets False must STOP
    enriching and settle on what it has: an investigation that keeps calling
    providers because the last one was inconclusive is exactly the unbounded
    cost this whole subsystem is built to not have.

    A budget of 0 refuses everything. That is a real state, not a broken one:
    an investigation opened with no allowance may read what is already stored
    and nothing else.
    """
    n = int(units or 0)
    if n <= 0:
        return True
    return bool(engine.affected(
        "UPDATE autonomous_investigations SET cost_spent=cost_spent+?, "
        "updated_at=? WHERE id=? AND cost_spent+?<=cost_budget",
        (n, _now(), inv_id, n)))


@safe(False)
def merge_evidence(inv_id: int, patch: dict) -> bool:
    """Fold new findings into the row's evidence, keeping what is already there.

    The append-only truth is the checkpoints; this column is the cheap current
    view, so a list page does not have to read a timeline per row. Shallow
    merge, and the caller's keys win only where it has them -- a pass that
    could not read the holders must not blank the holders the last pass read.
    """
    if not isinstance(patch, dict) or not patch:
        return False
    row = engine.one(
        "SELECT evidence FROM autonomous_investigations WHERE id=?", (inv_id,))
    if not row:
        return False
    current = engine.decode(row.get("evidence"))
    merged = dict(current) if isinstance(current, dict) else {}
    merged.update(patch)
    return bool(engine.execute(
        "UPDATE autonomous_investigations SET evidence=?, updated_at=? "
        "WHERE id=?", (engine.encode(merged), _now(), inv_id), write=True))


# ---------------------------------------------------------------- metrics --

@safe({})
def metrics(now: int | None = None) -> dict:
    """Queue health: what is open, why, how late it is, and what is stuck.

    `over_attempts` and `budget_exhausted` are reported rather than hidden.
    Both are rows `due()` will never hand out again, and a queue that silently
    drops work is a queue whose depth looks healthy while nothing moves.
    """
    now = now or _now()
    by_status = {r["status"]: r["n"] for r in engine.query(
        "SELECT status, COUNT(*) AS n FROM autonomous_investigations "
        "GROUP BY status") or []}
    by_reason = {r["reason"]: r["n"] for r in engine.query(
        "SELECT reason, COUNT(*) AS n FROM autonomous_investigations "
        f"WHERE status IN ({_OPEN_IN}) GROUP BY reason",
        contract.OPEN_STATES) or []}
    by_decision = {r["decision"]: r["n"] for r in engine.query(
        "SELECT decision, COUNT(*) AS n FROM autonomous_investigations "
        "WHERE decision IS NOT NULL GROUP BY decision") or []}
    open_n = sum(by_status.get(s, 0) for s in contract.OPEN_STATES)
    # The SAME clauses `due()` selects on, including the lease. Without the
    # lease clause this counted rows a worker is currently holding, so the
    # back-pressure gate and the queue it is protecting disagreed about how
    # much work was outstanding -- and the gate is the thing that decides
    # whether new candidates may be promoted at all.
    due_n = engine.scalar(
        f"SELECT COUNT(*) AS n FROM autonomous_investigations WHERE status IN "
        f"({_OPEN_IN}) AND COALESCE(next_check_at,0)<=? AND attempt_count<? "
        f"AND (status<>? OR COALESCE(started_at,0)<?)",
        (*contract.OPEN_STATES, now, MAX_ATTEMPTS, contract.INVESTIGATING,
         now - LEASE_S), 0)
    # A row that was never scheduled has been waiting since it was created, so
    # its lag is measured from there. MIN() would otherwise skip exactly the
    # rows that are most overdue, because theirs is the NULL.
    lag = engine.scalar(
        "SELECT MIN(COALESCE(next_check_at, created_at)) AS t FROM "
        f"autonomous_investigations WHERE status IN ({_OPEN_IN}) AND "
        "COALESCE(next_check_at, created_at)<=?",
        (*contract.OPEN_STATES, now))
    oldest = engine.scalar(
        "SELECT MIN(created_at) AS t FROM autonomous_investigations WHERE "
        f"status IN ({_OPEN_IN})", contract.OPEN_STATES)
    stale = engine.scalar(
        "SELECT COUNT(*) AS n FROM autonomous_investigations WHERE status=? "
        "AND COALESCE(started_at,0)<?",
        (contract.INVESTIGATING, now - LEASE_S), 0)
    over = engine.scalar(
        f"SELECT COUNT(*) AS n FROM autonomous_investigations WHERE status IN "
        f"({_OPEN_IN}) AND attempt_count>=?",
        (*contract.OPEN_STATES, MAX_ATTEMPTS), 0)
    broke = engine.scalar(
        f"SELECT COUNT(*) AS n FROM autonomous_investigations WHERE status IN "
        f"({_OPEN_IN}) AND cost_spent>=cost_budget",
        contract.OPEN_STATES, 0)
    spent = engine.scalar(
        "SELECT SUM(cost_spent) AS n FROM autonomous_investigations", (), 0)
    checkpoints = engine.scalar(
        "SELECT COUNT(*) AS n FROM autonomous_checkpoints", (), 0)
    return {
        "open": open_n,
        "due_now": due_n or 0,
        "by_status": by_status,
        "open_by_reason": by_reason,
        "by_decision": by_decision,
        "queue_lag_s": (now - int(lag)) if lag else 0,
        "oldest_open_s": (now - int(oldest)) if oldest else None,
        "leased_stale": stale or 0,
        "over_attempts": over or 0,
        "budget_exhausted": broke or 0,
        "cost_spent": int(spent or 0),
        "checkpoints": checkpoints or 0,
    }
