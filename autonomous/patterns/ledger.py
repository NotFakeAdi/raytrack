"""The pattern record: what was claimed, on what evidence, and when.

One module owns `patterns`, `pattern_observations` and `pattern_cursors`, for
the same reason `data/repo.py` is the only writer of the store: a second
writer of a lifecycle is a second opinion about whether a pattern may be read
by the decision engine, and that is not a thing to have two opinions about.

Two rules shape everything here.

**A pattern may not skip a state.** DISCOVERED to ACTIVE in one step is a
mined coincidence with production consequences, so the transition table below
is enforced rather than documented -- `set_status` refuses an illegal move and
says which one it refused.

**Re-measuring is not re-writing.** More observations of the same claim is the
same claim with better evidence, and it updates the current row. A MATERIAL
change -- the claim getting materially stronger or weaker, or crossing into or
out of ACTIVE -- closes the current version and opens the next, so "what did
we believe in September" stays answerable. Overwriting is how a pattern layer
becomes unable to explain its own past.
"""
from __future__ import annotations

import hashlib
import time

from data import engine
from data.repo import norm_address, safe

from . import contract as c

# Which moves the lifecycle allows. A pattern earns each state from the one
# before it; RETIRED is terminal, because a retired pattern coming back to
# life silently is a pattern nobody reviewed.
TRANSITIONS = {
    c.DISCOVERED: (c.CANDIDATE, c.RETIRED),
    c.CANDIDATE: (c.VALIDATING, c.DEGRADED, c.RETIRED),
    # Back to CANDIDATE is legal: validation can simply find there is not
    # enough held-back evidence yet, which is not a failure.
    c.VALIDATING: (c.VALIDATED, c.CANDIDATE, c.DEGRADED, c.RETIRED),
    c.VALIDATED: (c.ACTIVE, c.DEGRADED, c.RETIRED),
    c.ACTIVE: (c.DEGRADED, c.RETIRED),
    # A degraded pattern may re-earn its place, but only through validation.
    c.DEGRADED: (c.VALIDATING, c.RETIRED),
    c.RETIRED: (),
}

# How much the strength of a claim has to move before it is a different claim
# rather than the same one measured again.
MATERIAL_LIFT_CHANGE = 0.25

_COLS = ("pattern_key", "version", "family", "entity_type", "chain", "name",
         "description", "predicates", "status", "quality", "first_seen",
         "last_seen", "observations", "sample", "positive", "negative",
         "pattern_rate", "baseline_rate", "lift", "coverage",
         "median_outcome", "baseline_median", "horizon", "holdout_sample",
         "holdout_rate", "population", "valid_from", "valid_to", "change_why",
         "status_why", "created_at", "updated_at")

_MEASURES = ("observations", "sample", "positive", "negative", "pattern_rate",
             "baseline_rate", "lift", "coverage", "median_outcome",
             "baseline_median", "horizon", "holdout_sample", "holdout_rate",
             "population", "quality", "last_seen")


def _now() -> int:
    return int(time.time())


def _row(row: dict | None) -> dict | None:
    if not row:
        return None
    out = dict(row)
    got = engine.decode(out.get("predicates"))
    out["predicates"] = got if isinstance(got, list) else []
    return out


# ------------------------------------------------------------- the reads --

@safe(None)
def current(pattern_key: str) -> dict | None:
    """The live version of one pattern. NULL `valid_to` means current."""
    return _row(engine.one(
        "SELECT * FROM patterns WHERE pattern_key=? AND valid_to IS NULL "
        "ORDER BY version DESC LIMIT 1", (str(pattern_key or ""),)))


@safe([])
def versions(pattern_key: str, limit: int = 50) -> list:
    """Every version of one pattern, newest first. The audit trail."""
    return [_row(r) for r in engine.query(
        "SELECT * FROM patterns WHERE pattern_key=? ORDER BY version DESC "
        "LIMIT ?", (str(pattern_key or ""), max(1, int(limit)))) or []]


def _chain_sql(chain) -> tuple[str, list]:
    """What "on this chain" means for a pattern. ONE answer, three readers.

    A pattern with `chain IS NULL` is chain-AGNOSTIC: it applies
    everywhere, which is why `live()` -- the only function anything that
    decides may read -- asks `(chain=? OR chain IS NULL)`. `page` and
    `count` asked `chain=?`, so the dashboard's chain filter HID every
    chain-agnostic pattern from a chain they apply to, and the list a
    person reviews disagreed with the list the engine acts on.

    Two places deciding one fact, which is the first trap named in this
    project's own notes. Now there is one.
    """
    if not chain:
        return "", []
    return "(chain=? OR chain IS NULL)", [chain]


def _status_sql(status, statuses) -> tuple[str, list]:
    """One WHERE fragment for a single status or a set of them.

    `page` and `count` MUST build this the same way or the pager lies -- the
    bug this exists to prevent was a count over three statuses beside a list
    that could only ever hold `limit` rows per status, so every page past
    the third was empty under a total that said there were hundreds.
    """
    picked = [x for x in (list(statuses) if statuses else []) if x]
    if picked:
        return "status IN (" + ",".join("?" for _ in picked) + ")", picked
    if status:
        return "status=?", [status]
    return "", []


@safe([])
def page(*, status=None, family=None, chain=None, entity_type=None,
         quality=None, statuses=None, limit: int = 50, offset: int = 0,
         order: str = "lift") -> list:
    """Current versions only, filtered. Never a mix of versions.

    Ordered with NULLs last however the store spells it: a pattern with no
    measured lift is not the best pattern, and on SQLite a NULL sorts first
    under DESC unless it is asked not to.
    """
    where, args = ["valid_to IS NULL"], []
    st_sql, st_args = _status_sql(status, statuses)
    if st_sql:
        where.append(st_sql)
        args.extend(st_args)
    ch_sql, ch_args = _chain_sql(chain)
    if ch_sql:
        where.append(ch_sql)
        args.extend(ch_args)
    for col, val in (("family", family),
                     ("entity_type", entity_type), ("quality", quality)):
        if val:
            where.append(f"{col}=?")
            args.append(val)
    by = {"lift": "COALESCE(lift, -1) DESC, sample DESC",
          "sample": "sample DESC, COALESCE(lift, -1) DESC",
          "recent": "last_seen DESC",
          "observations": "observations DESC"}.get(order,
                                                   "COALESCE(lift, -1) DESC")
    return [_row(r) for r in engine.query(
        f"SELECT * FROM patterns WHERE {' AND '.join(where)} "
        f"ORDER BY {by} LIMIT ? OFFSET ?",
        (*args, max(1, min(int(limit), 500)), max(0, int(offset)))) or []]


@safe(0)
def count(*, status=None, family=None, chain=None, entity_type=None,
          quality=None, statuses=None) -> int:
    """The same filters as `page`, or the pager lies.

    `quality` was missing here while `page` accepted it, so a page filtered to
    HIGH-quality patterns showed three rows under a pager counting all four
    hundred. A count and a list that do not share a WHERE cannot agree, which
    is the same rule the autonomous router already follows.
    """
    where, args = ["valid_to IS NULL"], []
    st_sql, st_args = _status_sql(status, statuses)
    if st_sql:
        where.append(st_sql)
        args.extend(st_args)
    ch_sql, ch_args = _chain_sql(chain)
    if ch_sql:
        where.append(ch_sql)
        args.extend(ch_args)
    for col, val in (("family", family),
                     ("entity_type", entity_type), ("quality", quality)):
        if val:
            where.append(f"{col}=?")
            args.append(val)
    return int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM patterns WHERE {' AND '.join(where)}",
        tuple(args), default=0) or 0)


@safe({})
def counts_by_status() -> dict:
    """Every status in the vocabulary, including the zeros.

    A status missing from this dict would render as a blank rather than as
    none, and "no validated patterns" is a thing somebody needs to be able to
    read off the page.
    """
    got = {s: 0 for s in c.STATUSES}
    for r in engine.query("SELECT status, COUNT(*) AS n FROM patterns "
                          "WHERE valid_to IS NULL GROUP BY status") or []:
        if r.get("status") in got:
            got[r["status"]] = int(r.get("n") or 0)
    return got


@safe([])
def live(chain: str | None = None, entity_type: str | None = None) -> list:
    """The ONLY patterns anything that decides may read.

    ACTIVE and nothing else. A CANDIDATE reaching a decision is the failure
    this whole lifecycle exists to make impossible, so the filter lives here
    rather than in each caller.
    """
    where, args = ["valid_to IS NULL", "status=?"], [c.ACTIVE]
    ch_sql, ch_args = _chain_sql(chain)
    if ch_sql:
        where.append(ch_sql)
        args.extend(ch_args)
    if entity_type:
        where.append("entity_type=?")
        args.append(entity_type)
    return [_row(r) for r in engine.query(
        f"SELECT * FROM patterns WHERE {' AND '.join(where)} "
        f"ORDER BY COALESCE(lift, 0) DESC LIMIT 200", tuple(args)) or []]


# ------------------------------------------------------------ the writes --

@safe(None)
def declare(*, family: str, entity_type: str, chain: str | None,
            predicates, name: str, description: str = "",
            now: int | None = None) -> dict | None:
    """Record that a combination exists. Idempotent; never promotes anything.

    A newly declared pattern is DISCOVERED and stays there until something
    measures it. This function deliberately cannot set a status: creating a
    pattern and deciding it is worth acting on are different acts, and a
    discovery routine that could do both would be one line away from mining
    straight into production.
    """
    if not c.is_family(family) or not c.is_entity(entity_type):
        return None
    preds = sorted({str(p) for p in (predicates or []) if p})
    if not preds:
        return None
    key = c.pattern_key(family, entity_type, chain, preds)
    now = int(now or _now())
    row = current(key)
    if row:
        engine.execute("UPDATE patterns SET last_seen=?, updated_at=? "
                       "WHERE pattern_key=? AND version=?",
                       (now, now, key, row["version"]), write=True)
        return current(key)
    engine.execute(
        "INSERT INTO patterns(pattern_key,version,family,entity_type,chain,"
        "name,description,predicates,status,first_seen,last_seen,valid_from,"
        "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (pattern_key, version) DO NOTHING",
        (key, 1, family, entity_type, chain, str(name)[:200],
         str(description or "")[:600], engine.encode(preds), c.DISCOVERED,
         now, now, now, now, now), write=True)
    return current(key)


def _material(before: dict, after: dict) -> str | None:
    """Whether a re-measurement is a different claim. The reason, or None."""
    old, new = before.get("lift"), after.get("lift")
    if (old is None) != (new is None):
        return ("it now has a measurable lift" if old is None else
                "its lift can no longer be measured")
    if old is not None and new is not None:
        base = max(abs(float(old)), 0.01)
        if abs(float(new) - float(old)) / base >= MATERIAL_LIFT_CHANGE:
            return (f"lift moved from {float(old):.2f} to {float(new):.2f}")
    return None


@safe(None)
def restate(pattern_key: str, measures: dict, *, why: str = "",
            now: int | None = None) -> dict | None:
    """Write new measurements onto a pattern.

    The same claim measured again updates the current row. A claim that has
    MATERIALLY changed gets a new version, with the old one closed and
    labelled -- so the page can show that a pattern used to be worth +18% and
    is now worth +3%, which is a more useful thing to know than either number
    on its own.
    """
    row = current(pattern_key)
    if not row:
        return None
    now = int(now or _now())
    clean = {k: measures[k] for k in _MEASURES if k in measures}
    changed = _material(row, {**row, **clean}) if "lift" in clean else None

    if changed:
        engine.execute("UPDATE patterns SET valid_to=?, change_why=?, "
                       "updated_at=? WHERE pattern_key=? AND version=?",
                       (now, str(changed)[:300], now, pattern_key,
                        row["version"]), write=True)
        nxt = dict(row)
        nxt.update(clean)
        nxt["version"] = int(row["version"]) + 1
        nxt["valid_from"] = now
        nxt["valid_to"] = None
        nxt["change_why"] = str(why or changed)[:300]
        nxt["updated_at"] = now
        nxt["predicates"] = engine.encode(row.get("predicates") or [])
        engine.execute(
            f"INSERT INTO patterns({','.join(_COLS)}) "
            f"VALUES({','.join('?' * len(_COLS))})",
            tuple(nxt.get(col) for col in _COLS), write=True)
        return current(pattern_key)

    if not clean:
        return row
    sets = ", ".join(f"{k}=?" for k in clean)
    engine.execute(
        f"UPDATE patterns SET {sets}, updated_at=? "
        f"WHERE pattern_key=? AND version=?",
        (*clean.values(), now, pattern_key, row["version"]), write=True)
    return current(pattern_key)


@safe({"ok": False})
def set_status(pattern_key: str, status: str, why: str,
               now: int | None = None) -> dict:
    """Move a pattern along its lifecycle, or refuse and say why.

    The refusal is the point. Mining code that tried to publish straight to
    ACTIVE would be silently ignored by a permissive version of this, and the
    pattern would sit at DISCOVERED while its author believed otherwise.
    """
    row = current(pattern_key)
    if not row:
        return {"ok": False, "why": "no such pattern"}
    was = row.get("status") or c.DISCOVERED
    if status not in c.STATUSES:
        return {"ok": False, "why": f"{status} is not a pattern status"}
    if status == was:
        return {"ok": True, "status": was, "why": "already there"}
    if status not in TRANSITIONS.get(was, ()):
        return {"ok": False, "status": was,
                "why": f"a pattern cannot go from {was} to {status}"}
    now = int(now or _now())
    # Crossing into or out of ACTIVE is a new version: what a pattern is
    # allowed to influence is part of the claim, not a detail of it.
    if c.ACTIVE in (was, status):
        engine.execute("UPDATE patterns SET valid_to=?, change_why=?, "
                       "updated_at=? WHERE pattern_key=? AND version=?",
                       (now, f"{was} -> {status}", now, pattern_key,
                        row["version"]), write=True)
        nxt = dict(row)
        nxt.update({"version": int(row["version"]) + 1, "status": status,
                    "status_why": str(why)[:300], "valid_from": now,
                    "valid_to": None, "change_why": f"{was} -> {status}",
                    "updated_at": now,
                    "predicates": engine.encode(row.get("predicates") or [])})
        engine.execute(
            f"INSERT INTO patterns({','.join(_COLS)}) "
            f"VALUES({','.join('?' * len(_COLS))})",
            tuple(nxt.get(col) for col in _COLS), write=True)
    else:
        engine.execute(
            "UPDATE patterns SET status=?, status_why=?, updated_at=? "
            "WHERE pattern_key=? AND version=?",
            (status, str(why)[:300], now, pattern_key, row["version"]),
            write=True)
    return {"ok": True, "status": status, "was": was}


# ------------------------------------------------------- the observations --

@safe({"new": 0, "seen": 0})
def record(observations) -> dict:
    """Store observations. One row per pattern, entity and moment.

    The split is NOT chosen here and NOT chosen at random: `split_of` derives
    it from the observation's own key, so the same observation lands in the
    same half on every run and on every machine. A split drawn from a random
    number generator would make a holdout that moves every time it is
    measured, which validates nothing.
    """
    rows, keys = [], []
    now = _now()
    for o in observations or []:
        # Normalised HERE rather than trusted from the caller. An EVM address
        # in two casings is two entity ids, two observation keys and two
        # halves of one wallet's history -- and `norm_address` leaves Solana
        # base58 alone, which is the other half of the same rule.
        chain = o.get("chain")
        entity = norm_address(chain, o.get("entity_id") or "") or None
        key = o.get("observation_key") or c.observation_key(
            o.get("pattern_key") or "", entity or "", o.get("as_of") or 0)
        keys.append(key)
        rows.append((
            key, o.get("pattern_key"), chain, o.get("entity_type"),
            entity, int(o.get("as_of") or 0), split_for(chain, entity),
            engine.encode(o.get("features") or {}), o.get("outcome_pct"),
            o.get("outcome_basis"), o.get("outcome_horizon"),
            o.get("outcome_at"),
            o.get("outcome_state") or c.NOT_COMPUTED, o.get("alert_id"), now))
    if not rows:
        return {"new": 0, "seen": 0}
    before = _existing(keys)
    engine.executemany(
        "INSERT INTO pattern_observations(observation_key,pattern_key,chain,"
        "entity_type,entity_id,as_of,split,features,outcome_pct,"
        "outcome_basis,outcome_horizon,outcome_at,outcome_state,alert_id,"
        "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (observation_key) DO NOTHING", rows)
    after = _existing(keys)
    return {"new": max(0, after - before), "seen": len(rows)}


@safe(0)
def _existing(keys) -> int:
    n = 0
    for i in range(0, len(keys), 200):
        chunk = keys[i:i + 200]
        marks = ",".join("?" for _ in chunk)
        n += int(engine.scalar(
            f"SELECT COUNT(*) AS n FROM pattern_observations "
            f"WHERE observation_key IN ({marks})", tuple(chunk),
            default=0) or 0)
    return n


def split_for(chain: str, entity_id: str) -> str:
    """DISCOVERY or HOLDOUT -- for the ENTITY, not for the observation.

    THIS IS THE WHOLE ANTI-OVERFITTING ARGUMENT, and splitting it the obvious
    way breaks it silently. Hashing the observation scatters one wallet's
    forty appearances across both halves, so a pattern driven by that single
    prolific wallet is "validated" on more of the same wallet -- the holdout
    agrees with the discovery half because it is the same entity, and the
    number that was supposed to be independent evidence is a restatement.

    Splitting by entity puts every observation of a wallet on one side of the
    wall. A pattern then has to hold for wallets it was never fitted to,
    which is the only version of this that means anything.

    Deterministic, and fixed before any outcome is known: the same entity
    lands in the same half on every machine and after every restart, so
    nothing can drift an observation into whichever side flatters a pattern.
    """
    seed = f"{chain or ''}:{entity_id or ''}"
    try:
        bucket = int(hashlib.sha1(seed.encode("utf-8")).hexdigest()[-4:],
                     16) % 100
    except (TypeError, ValueError):
        bucket = 0
    return "HOLDOUT" if bucket < int(c.HOLDOUT_FRACTION * 100) else "DISCOVERY"


@safe([])
def observations(pattern_key: str, *, split: str | None = None,
                 measured_only: bool = False, limit: int = 500) -> list:
    where, args = ["pattern_key=?"], [str(pattern_key or "")]
    if split:
        where.append("split=?")
        args.append(split)
    if measured_only:
        where.append("outcome_state=?")
        args.append(c.COMPUTED)
    return engine.query(
        f"SELECT * FROM pattern_observations WHERE {' AND '.join(where)} "
        f"ORDER BY as_of DESC LIMIT ?",
        (*args, max(1, min(int(limit), 2000)))) or []


@safe(dict)
def observation_counts(pattern_key: str) -> dict:
    """{total, graded, discovery, holdout} over EVERY observation.

    The detail route derived these by counting the 200 rows it had
    fetched, so a pattern with 900 observations reported a discovery and
    a holdout count that were both really "how many of the newest 200
    fell on each side" -- and the page printed them as the split. The
    page already knew the read could be truncated; it applied that only
    to the prose.

    One grouped query, so the numbers are over the set and the examples
    below them stay a page.
    """
    out = {"total": 0, "graded": 0, "discovery": 0, "holdout": 0}
    for r in engine.query(
            "SELECT split, COUNT(*) AS n, "
            "SUM(CASE WHEN outcome_state=? THEN 1 ELSE 0 END) AS graded "
            "FROM pattern_observations WHERE pattern_key=? GROUP BY split",
            (c.COMPUTED, str(pattern_key or ""))) or []:
        n = int(r.get("n") or 0)
        out["total"] += n
        out["graded"] += int(r.get("graded") or 0)
        key = str(r.get("split") or "").upper()
        if key in ("DISCOVERY", "HOLDOUT"):
            out[key.lower()] += n
    out["ungraded"] = out["total"] - out["graded"]
    return out


@safe([])
def unmeasured(limit: int = 200, before: int | None = None) -> list:
    """Observations old enough to have an outcome, that have not been joined.

    `before` is the clock the outcome window has to have closed by. An
    observation from ten minutes ago has no 24-hour outcome, and asking for
    one would either block or invent it.
    """
    return engine.query(
        "SELECT * FROM pattern_observations WHERE outcome_state=? "
        "AND as_of<=? ORDER BY as_of ASC LIMIT ?",
        (c.NOT_COMPUTED, int(before or _now()), max(1, int(limit)))) or []


@safe(0)
def set_outcome(observation_key: str, *, pct, basis: str, horizon: str,
                at: int, state: str, alert_id=None) -> int:
    return engine.affected(
        "UPDATE pattern_observations SET outcome_pct=?, outcome_basis=?, "
        "outcome_horizon=?, outcome_at=?, outcome_state=?, "
        "alert_id=COALESCE(?, alert_id) WHERE observation_key=?",
        (pct, basis, horizon, int(at), state, alert_id,
         str(observation_key or "")))


# ------------------------------------------------------------- the cursor --

@safe({"cursor_ts": 0, "cursor_id": 0})
def cursor(job: str, chain: str = "") -> dict:
    return engine.one("SELECT * FROM pattern_cursors WHERE job=? AND chain=?",
                      (str(job), str(chain or ""))) or {"cursor_ts": 0,
                                                        "cursor_id": 0}


@safe(False)
def advance(job: str, chain: str = "", *, ts: int = 0, row_id: int = 0,
            state=None, error: str | None = None) -> bool:
    now = _now()
    return engine.execute(
        "INSERT INTO pattern_cursors(job,chain,cursor_ts,cursor_id,state,"
        "runs,last_error,updated_at) VALUES(?,?,?,?,?,1,?,?) "
        "ON CONFLICT (job, chain) DO UPDATE SET "
        "cursor_ts=GREATEST(excluded.cursor_ts, pattern_cursors.cursor_ts), "
        "cursor_id=CASE WHEN excluded.cursor_ts>=pattern_cursors.cursor_ts "
        "THEN excluded.cursor_id ELSE pattern_cursors.cursor_id END, "
        "state=COALESCE(excluded.state, pattern_cursors.state), "
        "runs=pattern_cursors.runs+1, last_error=excluded.last_error, "
        "updated_at=excluded.updated_at",
        (str(job), str(chain or ""), int(ts), int(row_id),
         engine.encode(state) if state is not None else None,
         str(error)[:200] if error else None, now), write=True)


# --------------------------------------------------------------- the decay --

@safe({"degraded": 0, "retired": 0})
def decay(now: int | None = None, limit: int = 100) -> dict:
    """Age patterns nobody has seen lately out of the present tense.

    Not deleted. A pattern that stopped happening is a finding of its own --
    "the funding structure we kept seeing in August has not appeared since" is
    worth more than a missing row -- so it is moved down the lifecycle with a
    reason and kept.
    """
    now = int(now or _now())
    out = {"degraded": 0, "retired": 0}
    stale = engine.query(
        "SELECT pattern_key, status, last_seen FROM patterns "
        "WHERE valid_to IS NULL AND last_seen<? AND status IN (?,?,?,?) "
        "ORDER BY last_seen ASC LIMIT ?",
        (now - c.STALE_AFTER_S, c.CANDIDATE, c.VALIDATING, c.VALIDATED,
         c.ACTIVE, max(1, int(limit)))) or []
    for row in stale:
        days = max(1, (now - int(row.get("last_seen") or now)) // 86400)
        if set_status(row["pattern_key"], c.DEGRADED,
                      f"not observed for {days} days").get("ok"):
            out["degraded"] += 1

    gone = engine.query(
        "SELECT pattern_key, last_seen FROM patterns WHERE valid_to IS NULL "
        "AND last_seen<? AND status IN (?,?) ORDER BY last_seen ASC LIMIT ?",
        (now - c.RETIRE_AFTER_S, c.DEGRADED, c.DISCOVERED,
         max(1, int(limit)))) or []
    for row in gone:
        days = max(1, (now - int(row.get("last_seen") or now)) // 86400)
        if set_status(row["pattern_key"], c.RETIRED,
                      f"not observed for {days} days").get("ok"):
            out["retired"] += 1
    return out
