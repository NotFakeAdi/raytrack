"""The admin API for the autonomous intelligence subsystem.

A separate module from `dashboard/api.py` for the same reason the engine is a
separate package: the subsystem has to be removable. Delete `autonomous/`, drop
four tables, stop including this router, and the dashboard is exactly what it
was. Nothing in `dashboard/api.py` imports this.

Four rules it inherits, unchanged.

**The same auth, not a second one.** `_auth` here calls `dashboard.api._auth`.
There is one place that decides whether a bearer token is the admin token, and
a second copy of a comparison that has to be constant-time is how a security
property quietly stops holding. The import is inside the call because this
router is mounted BY the admin API and a module-level import would be a cycle.

**Stored reads only.** No route here calls a provider. The whole point of the
engine is that it spends its budget on its own schedule; a dashboard that
re-spent it on every poll -- five open tabs on a thirty-second clock -- would
be the cost failure this subsystem exists to avoid, arriving through the UI.

**No route defaults a blank to zero.** `engine.query` returns `[]` both for an
empty table and for a store that did not answer, so every list here is paired
with a `COUNT(*)`: a count of 0 means the table is empty, and NO count at all
means the store is unreadable. The first is `ok` with a reason; the second is
`ok: false` with `total: null`. They are different sentences, and a dashboard
that renders the second as "0 events" is a dashboard claiming the engine saw
nothing when in fact nobody asked it.

**One read per page.** `/autonomous/engine` composes the whole control room in
one response, because a page built from eight panels with eight `useLive`
readers is eight clocks -- the trap `.claude/rules/dashboard.md` names and the
Command Centre is pinned against. The list routes carry their own summary
counts for the same reason: the chips and the rows under them come from one
WHERE and cannot disagree.

Mounting: `router` carries the FULL `/admin/api/autonomous` prefix, so it is
mounted with `app.include_router(...)` beside the admin router. Do NOT
`include_router` it into `dashboard.api.router`, which would prefix it twice.
"""
from __future__ import annotations

import sys

from fastapi import APIRouter, Header, HTTPException, Query

from autonomous import contract
from data import engine, repo
from data.repo import safe
from services import query_service, wallet_intel

router = APIRouter(prefix="/admin/api/autonomous", tags=["admin"])

# What the engine calls a subject, and the event column that subject appears
# in. A WHITELIST, because the column name is interpolated into SQL and
# `entity_type` is a value read from a row -- anything not named here gets an
# honest "not applicable" rather than a number from the wrong column.
# `entity_type` is deliberately not part of `contract`'s vocabulary, so these
# are literals rather than imports.
_ENTITY_COLUMN = {"TOKEN": "token", "WALLET": "wallet", "POOL": "pool",
                  "DEPLOYER": "deployer", "CONTRACT": "contract"}

# A watcher's scope, and the event column it narrows. SCOPE_ALL is absent on
# purpose: a chain-wide watcher narrows nothing.
_SCOPE_COLUMN = {contract.SCOPE_TOKEN: "token", contract.SCOPE_POOL: "pool",
                 contract.SCOPE_WALLET: "wallet",
                 contract.SCOPE_LAUNCHPAD: "launchpad",
                 contract.SCOPE_VENUE: "venue"}

# The states that mean "this investigation got as far as something worth
# saying". `decision = ALERT` is included because deciding to alert and having
# been handed to the gate are two different moments.
_SIGNAL_STATES = (contract.CONFIRMED, contract.ALERTED)

# Below this many MEASURED outcomes, a median is a number with no meaning. The
# frontend reads `meaningful` and prints the reason instead of the figure; the
# alternative is a win rate of 100% over one alert, which is the most confident
# wrong claim this dashboard could make.
MIN_MEANINGFUL = 5

# How much of the filtered set a summary is allowed to read. A median over
# every signal ever recorded is an unbounded scan behind a thirty-second poll.
SUMMARY_CAP = 1000


# ----------------------------------------------------------------- plumbing --

def _auth(authorization: str | None) -> None:
    """The admin API's own check, called rather than copied.

    Imported inside the call: `dashboard/api.py` is where this router gets
    mounted, so importing it at module scope makes a cycle the first time the
    wiring is added. The cost is one `sys.modules` lookup per request.
    """
    from dashboard.api import _auth as _admin_auth
    _admin_auth(authorization)


def _cached(key, seconds: float, build):
    """The admin API's response cache, shared rather than reinvented.

    Two caches with two eviction policies is two answers to "how old is this
    number", and the status bar polls these routes as often as any other.
    """
    from dashboard.api import _cached as _shared
    return _shared(key, seconds, build)


@safe(None)
def _rows(sql: str, params: tuple = ()) -> list | None:
    """Rows, or None when the read raised. Never `[]` for a failure."""
    return engine.query(sql, params)


@safe(None)
def _total(sql: str, params: tuple = ()) -> int | None:
    """A COUNT, or None when the store did not answer.

    This is the whole availability test in this file. `engine.query` returns
    `[]` for a dead connection exactly as it does for an empty table, but a
    `COUNT(*)` always produces a row when the database answers -- so no row
    back means unreadable, and a row holding 0 means genuinely empty.
    """
    row = engine.one(sql, params)
    if not row:
        return None
    return int(next(iter(row.values()), 0) or 0)


def _agg(sql: str, params: tuple = ()) -> dict:
    """A one-row aggregate, as a dict. `{}` when it could not be read."""
    got = _rows(sql, params)
    return got[0] if got else {}


def _one_of(value: str | None, allowed, field: str) -> str | None:
    """Validate a filter, or 400.

    Rejected rather than ignored. A misspelt `state=PROMOTD` silently applied
    would return an empty list, and an empty list reads as "the engine has
    promoted nothing" -- a claim about the data made by a typo.
    """
    if value is None or value == "":
        return None
    if value not in allowed:
        raise HTTPException(400, f"{field} must be one of {sorted(allowed)}")
    return value


def _chain(chain: str | None) -> str | None:
    return _one_of(chain, contract.CHAINS, "chain")


def _empty_why() -> str:
    """Why a readable table is empty -- which is not always "nothing happened"."""
    if not contract.engine_enabled():
        return ("the autonomous engine is switched off (AUTONOMOUS_ENGINE), so "
                "nothing has been recorded; this is not an absence of activity")
    return "nothing recorded yet"


def _doc(note: str, **fields) -> dict:
    """The envelope every document from this router starts with.

    `enabled` and `why_off` travel on every response rather than on one health
    route, because "the engine is off" is the explanation for every empty panel
    on every page, and a page that has to fetch a second document to find that
    out will render the emptiness first.
    """
    enabled = contract.engine_enabled()
    out = {
        "ok": True,
        "enabled": enabled,
        "why_off": None if enabled else (
            "AUTONOMOUS_ENGINE is switched off, so nothing is being observed; "
            "what follows is what was recorded before it stopped"),
        "note": note,
    }
    out.update(fields)
    return out


def _page(rows: list | None, total: int | None, limit: int, offset: int,
          note: str, **extra) -> dict:
    """The list envelope every paginated route returns.

    `total` is what the Pager needs, and it is `null` rather than 0 when the
    store did not answer -- a pager reading "1-0 of 0" over an unreadable table
    is the blank-defaulted-to-zero bug with a number on it.
    """
    readable = total is not None
    doc = _doc(note, rows=(rows or []) if readable else [], total=total,
               limit=limit, offset=offset,
               data_state=contract.CURRENT if readable else contract.UNAVAILABLE)
    doc["ok"] = readable
    if not readable:
        doc["why"] = ("the durable store did not answer; this is an unread "
                      "result, not an empty one")
    elif not total:
        doc["why"] = _empty_why()
    else:
        doc["why"] = None
    doc.update(extra)
    return doc


def _counts(rows: list | None, field: str, vocabulary) -> dict | None:
    """A GROUP BY turned into a full vocabulary, zero-filled, or None.

    Zero-filling is honest here and only here: the rows came from a table that
    answered, so a word with no rows really does have none.

    AN UNREADABLE READ RETURNS None, not `{}`. It used to return the empty
    dict, on the reasoning that "the frontend treats a MISSING key as not
    counted" -- and the frontend does not: every page tests the MAP
    (`counts ? counts.X ?? 0 : null`), and `{}` is truthy in JavaScript, so
    a failed group-by rendered as a row of zeros on the control room.
    "Unknown is not zero" is the rule, and there was never any per-key
    nuance to preserve: this returns either every word or none of them.
    """
    if rows is None:
        return None
    out = {word: 0 for word in vocabulary}
    for r in rows:
        key = str(r.get(field) or "").strip() or contract.UNKNOWN
        out[key] = int(r.get("n") or 0)
    return out


def _unknown_words(counts: dict, vocabulary) -> list:
    """The words the STORE used that this vocabulary does not know.

    `_counts` already folds them in under their own key -- a row must never
    disappear because the frontend has not been taught a new state -- so
    the information was there and nothing published it. The three
    `Unknown` banners on the control room read `unknown_states` and
    `unknown_statuses`, which no route has ever sent, so the whole guard
    was dead: a state the engine started writing would have shown up as a
    chip nobody could explain and no banner naming it.
    """
    known = set(vocabulary or ())
    return sorted(w for w in (counts or {}) if w not in known)


def _pairs(rows: list | None, field: str) -> list:
    """A GROUP BY as an ordered [{field, n}] list, biggest first."""
    out = [{field: r.get(field), "n": int(r.get("n") or 0)}
           for r in (rows or []) if r.get(field)]
    return sorted(out, key=lambda r: -r["n"])


def _filters(pairs, *, chain_covers_all: bool = False) -> tuple[str, list]:
    """(column, value) pairs where value is not None -> a WHERE and its args.

    `chain_covers_all` makes the `chain` column mean "this chain, or
    everywhere". A watcher with `scope_type = ALL` has no chain because it
    covers all of them, and `chain = ?` hid exactly those -- so picking
    SOLANA on the Watchers page removed the chain-wide watchers that are
    the ones actually covering Solana. The same shape as a chain-agnostic
    pattern, and it needs the same answer.
    """
    clauses, args = [], []
    for column, value in pairs:
        if value is None:
            continue
        if column == "chain" and chain_covers_all:
            clauses.append("(chain = ? OR chain IS NULL)")
        else:
            clauses.append(f"{column} = ?")
        args.append(value)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", args


def _marks(n: int) -> str:
    return ",".join("?" * n)


def _median(values: list):
    """The middle value, or None. Never 0 for an empty list."""
    got = sorted(v for v in values if v is not None)
    if not got:
        return None
    mid = len(got) // 2
    if len(got) % 2:
        return round(float(got[mid]), 2)
    return round((float(got[mid - 1]) + float(got[mid])) / 2, 2)


def _name_tokens(rows: list, chain_key: str, token_key: str) -> None:
    """Put a ticker on every row that has one, in ONE batched read.

    `query_service.token_labels` is the one place that asks every table which
    records a symbol. A page that reads only its own table shows a raw address
    for a token another page names, and no provider is called to fix it.
    """
    wanted = [(r.get(chain_key), r.get(token_key)) for r in rows
              if r.get(chain_key) and r.get(token_key) and not r.get("symbol")]
    if not wanted:
        return
    try:
        labels = query_service.token_labels(wanted) or {}
    except Exception:
        return
    for r in rows:
        if r.get("symbol"):
            continue
        got = labels.get((r.get(chain_key), r.get(token_key)))
        if got:
            r["symbol"] = got.get("symbol")


# ------------------------------------------------------------------- engine --

@router.get("/engine")
def engine_summary(hours: int = Query(24, ge=1, le=720),
                   authorization: str | None = Header(default=None)):
    """The control room, composed server-side into ONE response.

    Cached for ten seconds: this is the category's landing page, every open tab
    polls it, and ten seconds is shorter than the engine's own cadence, so
    nothing on screen is meaningfully older than the last pass.
    """
    _auth(authorization)
    return _cached(("autonomous:engine", hours), 10, lambda: _engine(hours))


def _engine(hours: int) -> dict:
    since = engine.now() - hours * 3600
    now = engine.now()
    open_marks = _marks(len(contract.OPEN_STATES))

    seen = _total("SELECT COUNT(*) AS n FROM autonomous_events "
                  "WHERE observed_at >= ?", (since,))
    # All time, beside the window: "7 this hour" means nothing without "of
    # 40,000 ever", and the page prints both.
    all_time_events = _total("SELECT COUNT(*) AS n FROM autonomous_events")
    # What actually left this subsystem. An investigation carries the gate's
    # own alert id when the gate accepted it, so this counts deliveries the
    # gate acknowledged rather than decisions this engine made -- the two are
    # deliberately different numbers, and the engine never sends.
    handed = _total("SELECT COUNT(*) AS n FROM autonomous_investigations "
                    "WHERE alert_id IS NOT NULL")
    ev = _agg("SELECT COUNT(*) AS n, SUM(seen_count) AS deliveries, "
              "MAX(observed_at) AS newest_at FROM autonomous_events "
              "WHERE observed_at >= ?", (since,))
    # The dedupe's own headline: how many deliveries collapsed onto a fact
    # already recorded. `contract.event_key` exists for this number, and
    # without it on screen nobody can tell a working de-duplicator from a
    # feed that simply never repeated itself.
    # EACH BREAKDOWN ONCE, so the counts and the unknown-word list come
    # from one read rather than two. `_counts` already folds a word the
    # vocabulary does not know under its own key; `_unknown_words` is what
    # finally publishes those, for the three `Unknown` banners on the
    # control room that have been reading keys no route sent.
    event_states = _counts(
        _rows("SELECT state, COUNT(*) AS n FROM autonomous_events "
              "WHERE observed_at >= ? GROUP BY state", (since,)),
        "state", contract.EVENT_STATES)
    watcher_states = _counts(
        _rows("SELECT status, COUNT(*) AS n FROM autonomous_watchers "
              "GROUP BY status"), "status", contract.WATCHER_STATES)
    inv_states = _counts(
        _rows("SELECT status, COUNT(*) AS n FROM autonomous_investigations "
              "GROUP BY status"), "status", contract.INVESTIGATION_STATES)

    repeats = None
    if ev.get("n") is not None and ev.get("deliveries") is not None:
        repeats = max(0, int(ev["deliveries"]) - int(ev["n"]))

    watch_total = _total("SELECT COUNT(*) AS n FROM autonomous_watchers")
    overdue = _total("SELECT COUNT(*) AS n FROM autonomous_watchers "
                     "WHERE status = ? AND next_check IS NOT NULL "
                     "AND next_check <= ?", (contract.ACTIVE, now))
    next_check = _agg("SELECT MIN(next_check) AS at FROM autonomous_watchers "
                      "WHERE status = ? AND next_check IS NOT NULL",
                      (contract.ACTIVE,)).get("at")
    failing = _rows(
        "SELECT name, source, status, last_error FROM autonomous_watchers "
        f"WHERE status IN ({_marks(2)}) ORDER BY updated_at DESC LIMIT 12",
        (contract.DEGRADED, contract.ERROR))

    inv_open = _total(
        f"SELECT COUNT(*) AS n FROM autonomous_investigations "
        f"WHERE status IN ({open_marks})", contract.OPEN_STATES)
    due_now = _total(
        f"SELECT COUNT(*) AS n FROM autonomous_investigations "
        f"WHERE status IN ({open_marks}) AND next_check_at IS NOT NULL "
        f"AND next_check_at <= ?", (*contract.OPEN_STATES, now))
    oldest = _agg(f"SELECT MIN(created_at) AS at FROM "
                  f"autonomous_investigations WHERE status IN ({open_marks})",
                  contract.OPEN_STATES).get("at")

    confirmed = _total("SELECT COUNT(*) AS n FROM autonomous_investigations "
                       "WHERE status = ? AND COALESCE(decided_at, updated_at) "
                       ">= ?", (contract.CONFIRMED, since))
    alerted = _total("SELECT COUNT(*) AS n FROM autonomous_investigations "
                     "WHERE alert_id IS NOT NULL AND "
                     "COALESCE(decided_at, updated_at) >= ?", (since,))

    cost = _agg("SELECT SUM(cost_spent) AS spent, SUM(cost_budget) AS budget "
                "FROM autonomous_investigations")

    recent, _ = _signal_rows(chain=None, reason=None, decision=None,
                             since=since, limit=8, offset=0)

    doc = _doc(
        "every figure here is a stored row; no provider was called to build "
        "this page",
        window_hours=hours,
        worker=_worker(),
        events={
            "seen": seen,
            # The names the page reads. `seen` counts the WINDOW and
            # `all_time` does not, and they were being read as one number --
            # the control room showed "nothing filed yet" over nine events
            # because it asked for `in_window` and this said `seen`. Both
            # spellings ship: the page is the only consumer, and a rename
            # that silently blanks a panel is the failure being fixed.
            "in_window": seen,
            "total": all_time_events,
            "last_observed_at": ev.get("newest_at"),
            "by_state": event_states,
            "unknown_states": _unknown_words(event_states,
                                             contract.EVENT_STATES),
            "by_type": _pairs(
                _rows("SELECT event_type, COUNT(*) AS n FROM autonomous_events "
                      "WHERE observed_at >= ? GROUP BY event_type", (since,)),
                "event_type"),
            "by_chain": _pairs(
                _rows("SELECT chain, COUNT(*) AS n FROM autonomous_events "
                      "WHERE observed_at >= ? GROUP BY chain", (since,)),
                "chain"),
            "repeats_collapsed": repeats,
            "newest_at": ev.get("newest_at"),
            "filtered_top": [
                {"why": r.get("filtered_why"), "n": int(r.get("n") or 0)}
                for r in (_rows(
                    "SELECT filtered_why, COUNT(*) AS n FROM autonomous_events "
                    "WHERE state = ? AND filtered_why IS NOT NULL "
                    "AND observed_at >= ? GROUP BY filtered_why "
                    "ORDER BY n DESC LIMIT 8",
                    (contract.FILTERED, since)) or [])],
        },
        watchers={
            "total": watch_total,
            "by_status": watcher_states,
            "overdue": overdue,
            "next_check": next_check,
            "sources_failing": [
                {"name": r.get("source") or r.get("name"),
                 "why": r.get("last_error") or f"status {r.get('status')}"}
                for r in (failing or [])],
            "unknown_statuses": _unknown_words(
                watcher_states, contract.WATCHER_STATES),
        },
        investigations={
            "open": inv_open,
            # `total` because the page prints "of N ever opened" beside the
            # open count, and the route never sent one -- so that line read
            # "of — ever opened" on a panel whose whole job is to put the
            # open figure in proportion. Derived from the breakdown that is
            # already here rather than counted again.
            "total": (sum(inv_states.values()) if inv_states else None),
            "by_status": inv_states,
            "unknown_statuses": _unknown_words(
                inv_states, contract.INVESTIGATION_STATES),
            "due_now": due_now,
            "oldest_open_at": oldest,
            "decided_window": _counts(
                _rows("SELECT decision, COUNT(*) AS n FROM "
                      "autonomous_investigations WHERE decided_at >= ? "
                      "AND decision IS NOT NULL GROUP BY decision", (since,)),
                "decision", contract.DECISIONS),
        },
        signals={"confirmed": confirmed, "alerted": alerted,
                 # A countable zero is ZERO, not UNKNOWN. Nothing has reached
                 # a signal yet and that is a measurement, not an absence of
                 # one -- rendering it as UNKNOWN reads as "we could not tell",
                 # which is the opposite of what the engine knows here.
                 "reached_signal": int(confirmed or 0) + int(alerted or 0),
                 "handed_to_the_alert_gate": handed,
                 "recent": recent or []},
        queue={
            "depth": inv_open,
            # No column holds a cap or a drop count. Reporting them as 0 would
            # say the queue has never shed work, which is a claim about the
            # worker made by a table that does not know.
            "cap": None,
            "oldest_wait_s": (now - int(oldest)) if oldest else None,
            "dropped_window": None,
            "why": ("depth and wait are stored rows; the queue cap and any "
                    "dropped work are the worker's own numbers and are not "
                    "recorded"),
        },
        cost={
            "spent": cost.get("spent"),
            "budget": cost.get("budget"),
            # WHAT THE NUMBER IS. The page renders this under "Spent" and
            # it was never sent, so the one figure on the panel whose unit
            # is not obvious -- it is not dollars -- had nothing under it.
            # Said once, here, beside the thing that counts it.
            "unit": "provider calls",
            # `api_usage` is the whole bot's provider ledger and nothing in it
            # says which call an investigation made. Splitting it by provider
            # here would attribute the bot's spending to the engine.
            "by_provider": [],
            "why": ("spend is counted in provider calls per investigation; "
                    "per-provider attribution is not recorded, so this is "
                    "empty rather than estimated"),
            # The page's footnote read `signals.note`, which no route sends.
            # The sentence it wanted is this one, and it belongs to cost.
            "note": ("spend is counted in provider calls per investigation. "
                     "An investigation that reaches its budget stops calling "
                     "rather than being cut off mid-answer"),
        },
    )
    # `ok` is about the READ, not about the engine. A store that did not answer
    # must not render as a control room full of zeroes.
    doc["ok"] = seen is not None and watch_total is not None
    if not doc["ok"]:
        doc["why"] = ("the durable store did not answer; these panels are "
                      "unread, not empty")
    return doc


def _worker() -> dict:
    """The worker's own heartbeat, if the worker reports one.

    Nothing in the four tables is a heartbeat. The newest event's age is a
    property of the CHAINS, not of the worker, so reading it as "the worker is
    alive" reports a quiet hour as a crash and a wedged pass as healthy. The
    already-imported engine module is asked for its own state, and when it has
    none the fields say UNKNOWN rather than guessing from the rows.

    `sys.modules` rather than an import: a dashboard GET must not be the thing
    that first loads the worker.
    """
    worker = sys.modules.get("autonomous.engine")
    fn = getattr(worker, "health", None) if worker is not None else None
    got = None
    if callable(fn):
        try:
            got = fn()
        except Exception:
            got = None
    if not isinstance(got, dict):
        return {"status": contract.UNKNOWN, "last_pass_at": None,
                "last_pass_ms": None, "passes_window": None,
                "last_error": None,
                "why": ("the worker is not reporting a heartbeat in this "
                        "process, and stored rows cannot tell a quiet chain "
                        "apart from a stopped pass")}

    def pick(*names):
        for n in names:
            if got.get(n) is not None:
                return got[n]
        return None

    return {"status": str(pick("status", "state") or contract.UNKNOWN),
            # A TIMESTAMP, not the pass. `last_pass` is the metrics dict the
            # worker returns and `last_pass_ts` is when it ran -- picking the
            # dict first rendered an object where the page prints a time.
            "last_pass_at": pick("last_pass_ts", "last_pass_at", "last_run_at"),
            "last_pass_ms": pick("last_pass_ms", "pass_ms", "duration_ms"),
            "passes_window": pick("passes_window", "passes", "runs"),
            "last_error": pick("last_error", "error"),
            "why": "reported by the worker in this process"}


# ----------------------------------------------------------------- overview --

@router.get("/overview")
def overview(hours: int = Query(24, ge=1, le=720),
             authorization: str | None = Header(default=None)):
    """The headline counts, without the control room's panels.

    Kept beside `/engine` for anything that wants the numbers and not the
    page -- both are built from the same queries, so they cannot disagree.
    """
    _auth(authorization)
    full = _cached(("autonomous:engine", hours), 10, lambda: _engine(hours))
    return _doc(
        "headline counts only; /autonomous/engine carries the full page",
        window_hours=hours,
        engine={"enabled": full.get("enabled"),
                "env": "AUTONOMOUS_ENGINE",
                "note": ("off is a supported state: every command, watch and "
                         "card works with the engine switched off")},
        events=full.get("events"),
        watchers=full.get("watchers"),
        investigations=full.get("investigations"),
        # The WHOLE signals block, not two keys of it. The control room reads
        # this route and was picking out `reached_signal` and
        # `handed_to_the_alert_gate`, which this hand-copied projection
        # dropped -- so two panels showed UNKNOWN over a countable zero. A
        # projection that lists fields by hand is a projection that goes stale
        # the first time the source grows one.
        signals=full.get("signals"),
        cost=full.get("cost"),
        ok=full.get("ok", True),
        # DERIVED, not asserted. This said CURRENT unconditionally, so the
        # control room's "Part of this overview could not be read" banner
        # -- written for exactly this -- could never fire, and a store that
        # answered nothing rendered as an engine with nothing to report.
        #
        # `_counts` returns {} for an unreadable group-by and a dict of
        # zeros for a readable empty one, which is the distinction the
        # banner turns on, so an empty breakdown where the vocabulary says
        # there should be keys IS the unread case.
        **_overview_state(full),
    )


def _overview_state(full: dict) -> dict:
    """CURRENT, or UNAVAILABLE with the reason, from what was actually read.

    Three breakdowns on this page come from `_counts`, which returns `{}`
    when the group-by could not be run and `{word: 0, ...}` when it ran and
    found nothing. An empty dict against a non-empty vocabulary is the
    unread case, and it is the only one the banner should fire on.
    """
    unread = []
    for block, key, vocab in (
            ("events", "by_state", contract.EVENT_STATES),
            ("watchers", "by_status", contract.WATCHER_STATES),
            ("investigations", "by_status", contract.INVESTIGATION_STATES)):
        got = (full.get(block) or {}).get(key)
        if vocab and isinstance(got, dict) and not got:
            unread.append(block)
    if not unread:
        return {"data_state": contract.CURRENT}
    return {"data_state": contract.UNAVAILABLE,
            "why": ("the durable store did not answer for "
                    + ", ".join(unread)
                    + " -- those figures are unread, not zero")}


# ----------------------------------------------------------------- watchers --

_WATCHER_COLUMNS = (
    "watcher_id, name, kind, scope_type, scope_id, chain, source, venue, "
    "event_types, status, priority, cooldown_s, created_at, updated_at, "
    "last_seen_at, last_error, next_check, events_seen")


@router.get("/watchers")
def watchers(kind: str | None = None, status: str | None = None,
             chain: str | None = None, limit: int = Query(100, ge=1, le=200),
             offset: int = Query(0, ge=0),
             authorization: str | None = Header(default=None)):
    """The system's own watchers. NOT anybody's personal tracking.

    `by_status` ignores the status filter on purpose, so a chip showing its own
    count as the only non-zero one is not a chip that cannot be clicked back.
    """
    _auth(authorization)
    kind = _one_of(kind, contract.WATCHER_KINDS, "kind")
    status = _one_of(status, contract.WATCHER_STATES, "status")
    chain = _chain(chain)

    # A chain-wide watcher (scope_type ALL) has no chain, because it covers
    # every one. Filtering `chain = ?` hid precisely the watchers that DO
    # cover the chain somebody picked.
    where, args = _filters((("kind", kind), ("status", status),
                            ("chain", chain)), chain_covers_all=True)
    rows = _rows(f"SELECT {_WATCHER_COLUMNS} FROM autonomous_watchers{where} "
                 "ORDER BY priority DESC, updated_at DESC LIMIT ? OFFSET ?",
                 (*args, limit, offset))
    total = _total(f"SELECT COUNT(*) AS n FROM autonomous_watchers{where}",
                   tuple(args))
    for r in rows or []:
        r["event_types"] = engine.decode(r.get("event_types")) or []

    cwhere, cargs = _filters((("kind", kind), ("chain", chain)),
                             chain_covers_all=True)
    by_status = _counts(
        _rows(f"SELECT status, COUNT(*) AS n FROM autonomous_watchers{cwhere} "
              "GROUP BY status", tuple(cargs)), "status",
        contract.WATCHER_STATES)
    overdue = _total(
        f"SELECT COUNT(*) AS n FROM autonomous_watchers{cwhere}"
        f"{' AND' if cwhere else ' WHERE'} status = ? AND next_check "
        f"IS NOT NULL AND next_check <= ?",
        (*cargs, contract.ACTIVE, engine.now()))

    return _page(rows, total, limit, offset,
                 "a system watcher is what the machine looks at on its own; "
                 "nobody is subscribed to anything by it",
                 by_status=by_status, counts=by_status, overdue=overdue,
                 kinds=list(contract.WATCHER_KINDS),
                 statuses=list(contract.WATCHER_STATES),
                 # Which kinds actually have something feeding them, and what
                 # each chain's pool and creation coverage really is. Both are
                 # computed live rather than stored: the five per-chain pool
                 # rows that used to carry coverage were a note written at
                 # boot, and `pool_watcher.coverage()` reads the capability
                 # set and the mint scanner's measured numbers instead.
                 **_watcher_capability())


def _watcher_capability() -> dict:
    """Runners and per-chain coverage, or a stated blank. Never a 500.

    This page is how somebody finds out a watcher is not watching, so it must
    not be the page that fails when part of the subsystem cannot be read.
    """
    # `coverage` was the pool feed's per-chain reading and went with the
    # deployment pipeline. UNAVAILABLE with a reason rather than an empty
    # dict: "nothing to report" and "this is no longer measured" are
    # different sentences, and a blank one reads as the first.
    out = {"runners": [], "coverage": {},
           "coverage_state": contract.UNAVAILABLE,
           "coverage_why": "the launch feed was retired, so per-chain "
                           "detection coverage is no longer measured"}
    try:
        from autonomous import engine as auto
        out["runners"] = sorted(auto.RUNNERS)
    except Exception as e:                                   # noqa: BLE001
        out["coverage_why"] = f"could not be read: {type(e).__name__}"
    return out


@router.get("/watchers/{watcher_id}")
def watcher_detail(watcher_id: str, limit: int = Query(50, ge=1, le=200),
                   authorization: str | None = Header(default=None)):
    """One watcher, and the events it can be shown to account for.

    There is no `watcher_id` on an event, and deliberately not: an event is a
    FACT and the same fact can arrive through two watchers, which is precisely
    what `contract.event_key` collapses. So the events here are matched by what
    the watcher itself declares -- its chain, its source, its event types and
    its scope -- and `events_basis` says which of those were available. A
    watcher declaring none of them gets an empty list and a reason, never the
    chain's whole feed presented as its own work.
    """
    _auth(authorization)
    row = _watcher_or_404(watcher_id)
    row["event_types"] = engine.decode(row.get("event_types")) or []
    # `config` holds thresholds and cadences. Provider keys are environment
    # variables and are never written into it, which is why it is safe to hand
    # to a browser guarded by a token the standing constraints call weak.
    row["config"] = engine.decode(row.get("config"))

    clauses, args, basis = [], [], []
    if row.get("chain"):
        clauses.append("chain = ?")
        args.append(row["chain"])
        basis.append("chain")
    if row.get("source"):
        clauses.append("source = ?")
        args.append(row["source"])
        basis.append("source")
    types = [t for t in (row.get("event_types") or [])
             if t in contract.EVENT_TYPES]
    if types:
        clauses.append(f"event_type IN ({_marks(len(types))})")
        args.extend(types)
        basis.append("event types")
    column = _SCOPE_COLUMN.get(str(row.get("scope_type") or ""))
    if column and row.get("scope_id"):
        # `column` comes from the whitelist above, never from the row.
        clauses.append(f"{column} = ?")
        args.append(row["scope_id"])
        basis.append(f"scope ({column})")

    if not clauses:
        events, events_state = [], contract.NOT_APPLICABLE
        why = ("this watcher declares no chain, source, event types or scope, "
               "so no event can be attributed to it")
    else:
        where = " WHERE " + " AND ".join(clauses)
        got = _rows(
            f"SELECT {_EVENT_COLUMNS} FROM autonomous_events{where} "
            f"ORDER BY observed_at DESC, id DESC LIMIT ?", (*args, limit))
        events_state = (contract.UNAVAILABLE if got is None
                        else contract.CURRENT)
        events = got or []
        _name_tokens(events, "chain", "token")
        why = None

    return _doc("matched by what the watcher declares; an event carries no "
                "watcher id",
                watcher=row, events=events,
                events_basis=(", ".join(basis) if basis else None),
                events_state=events_state, why=why,
                data_state=contract.CURRENT)


def _watcher_or_404(watcher_id: str) -> dict:
    """Read one watcher, telling "missing" apart from "could not read".

    A 404 for an unreadable store would say the watcher does not exist, which
    is a claim about the data made by an outage.
    """
    n = _total("SELECT COUNT(*) AS n FROM autonomous_watchers "
               "WHERE watcher_id = ?", (watcher_id,))
    if n is None:
        raise HTTPException(503, "the durable store did not answer, so this "
                                 "watcher's state is unknown")
    if not n:
        raise HTTPException(404, "no such watcher")
    rows = _rows(f"SELECT {_WATCHER_COLUMNS}, config, cursor "
                 "FROM autonomous_watchers WHERE watcher_id = ?", (watcher_id,))
    if not rows:
        raise HTTPException(503, "the watcher exists but could not be read")
    return rows[0]


# Which statuses each control may move a watcher OUT of. DISABLED and EXPIRED
# are absent from both on purpose: DISABLED is an operator's standing decision
# and EXPIRED means the watcher's subject is gone, so a Resume that quietly
# revived either would restart work nobody asked for.
_PAUSE_FROM = (contract.ACTIVE, contract.DEGRADED, contract.ERROR)
_RESUME_FROM = (contract.PAUSED, contract.DEGRADED, contract.ERROR)


@router.post("/watchers/{watcher_id}/pause")
def watcher_pause(watcher_id: str,
                  authorization: str | None = Header(default=None)):
    """Stop this watcher looking. Reversible, so it asks nothing first."""
    _auth(authorization)
    return _set_watcher_status(watcher_id, contract.PAUSED, _PAUSE_FROM)


@router.post("/watchers/{watcher_id}/resume")
def watcher_resume(watcher_id: str,
                   authorization: str | None = Header(default=None)):
    _auth(authorization)
    return _set_watcher_status(watcher_id, contract.ACTIVE, _RESUME_FROM)


def _set_watcher_status(watcher_id: str, target: str, allowed_from) -> dict:
    """Move one watcher's status, idempotently.

    The guard is in the UPDATE as well as in the check above it. Two dashboard
    tabs pressing Pause is the ordinary case, not the exotic one, and a second
    press that reports "paused" having changed nothing is the honest answer --
    `changed` says which happened.
    """
    row = _watcher_or_404(watcher_id)
    was = str(row.get("status") or "")
    if was == target:
        return {"ok": True, "watcher_id": watcher_id, "status": target,
                "was": was, "changed": False,
                "note": f"already {target.lower()}"}
    if was not in allowed_from:
        raise HTTPException(
            400, f"a watcher in {was or contract.UNKNOWN} cannot be moved to "
                 f"{target} from here (only {sorted(allowed_from)} can)")

    changed = engine.affected(
        f"UPDATE autonomous_watchers SET status = ?, updated_at = ? "
        f"WHERE watcher_id = ? AND status IN ({_marks(len(allowed_from))})",
        (target, engine.now(), watcher_id, *allowed_from))
    after = _watcher_or_404(watcher_id)
    return {"ok": True, "watcher_id": watcher_id,
            "status": after.get("status"), "was": was,
            "changed": bool(changed),
            "note": None if changed else ("nothing changed; the watcher moved "
                                          "between the read and the write")}


# ------------------------------------------------------------------- events --

_EVENT_COLUMNS = (
    "id, event_key, chain, event_type, ts, observed_at, block_or_slot, "
    "tx_hash, log_index, wallet, counterparty, token, contract, pool, "
    "deployer, action, amount, usd_value, price_usd, market_cap_usd, "
    "liquidity_usd, venue, launchpad, source, confidence, data_state, "
    "priority, state, filtered_why, seen_count, last_seen_at")


@router.get("/events")
def events(chain: str | None = None, type: str | None = None,
           state: str | None = None, source: str | None = None,
           hours: int | None = Query(None, ge=1, le=8760),
           limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0),
           include_evidence: int = 0,
           authorization: str | None = Header(default=None)):
    """Everything the engine has normalised, newest first.

    `include_evidence` is off by default. Evidence is a per-event dict and a
    list route shipping two hundred of them is the response size that
    `record_latency` measures in kilobytes; the detail page shows it.

    Each row carries the engine's OWN `data_state` for that event beside the
    document's. An event whose market could not be read is UNAVAILABLE there
    and must never be rendered as a zero price.
    """
    _auth(authorization)
    chain = _chain(chain)
    type = _one_of(type, contract.EVENT_TYPES, "type")
    state = _one_of(state, contract.EVENT_STATES, "state")

    where, args = _filters((("chain", chain), ("event_type", type),
                            ("state", state), ("source", source)))
    # THE CHIPS COUNT WITHOUT THEIR OWN FILTER, which is the only way they
    # can be used to navigate. Counted WITH it, picking DELIVERED showed
    # "delivered 412, held 0, dropped 0" -- so the chips that exist to say
    # where the rest of the events went were zeroed by looking at one of
    # them. Same shape as a filter dropdown built from its own filtered
    # rows: the breakdown describes what is SHOWN, and these describe what
    # is there.
    chip_where, chip_args = _filters((("chain", chain), ("event_type", type),
                                      ("source", source)))
    if hours:
        joiner = " AND" if where else " WHERE"
        where += f"{joiner} observed_at >= ?"
        args = [*args, engine.now() - hours * 3600]
        cjoin = " AND" if chip_where else " WHERE"
        chip_where += f"{cjoin} observed_at >= ?"
        chip_args = [*chip_args, engine.now() - hours * 3600]

    columns = _EVENT_COLUMNS + (", evidence" if include_evidence else "")
    rows = _rows(f"SELECT {columns} FROM autonomous_events{where} "
                 "ORDER BY observed_at DESC, id DESC LIMIT ? OFFSET ?",
                 (*args, limit, offset))
    total = _total(f"SELECT COUNT(*) AS n FROM autonomous_events{where}",
                   tuple(args))
    if include_evidence:
        for r in rows or []:
            r["evidence"] = engine.decode(r.get("evidence"))
    _name_tokens(rows or [], "chain", "token")
    _attach_investigation_ids(rows or [])

    agg = _agg(f"SELECT COUNT(*) AS n, SUM(seen_count) AS deliveries "
               f"FROM autonomous_events{where}", tuple(args))
    repeats = None
    if agg.get("n") is not None and agg.get("deliveries") is not None:
        repeats = max(0, int(agg["deliveries"]) - int(agg["n"]))

    by_state = _counts(
        _rows(f"SELECT state, COUNT(*) AS n FROM "
              f"autonomous_events{chip_where} GROUP BY state",
              tuple(chip_args)), "state", contract.EVENT_STATES)

    return _page(rows, total, limit, offset,
                 "one row per FACT: the same event delivered twice is one row "
                 "with a higher seen count, never two",
                 window_hours=hours,
                 # `counts` is the name every page reads; `by_state` is kept
                 # because it says WHICH group-by this is, and a reader of the
                 # raw route should not have to guess.
                 # ONE read for the state breakdown, not two. `counts`
                 # and `by_state` are the same group-by under two names --
                 # the second kept because it says WHICH group-by it is --
                 # and it was being executed twice per request.
                 counts=by_state,
                 by_state=by_state,
                 by_type=_counts(
                     _rows(f"SELECT event_type, COUNT(*) AS n FROM "
                           f"autonomous_events{chip_where} GROUP BY event_type",
                           tuple(chip_args)), "event_type",
                     contract.EVENT_TYPES),
                 repeats_collapsed=repeats,
                 types=list(contract.EVENT_TYPES),
                 states=list(contract.EVENT_STATES))


def _attach_investigation_ids(rows: list) -> None:
    """Which investigation each event opened, in one query for the page."""
    ids = sorted({int(r["id"]) for r in rows if r.get("id")})
    if not ids:
        return
    got = _rows("SELECT id, trigger_event_id FROM autonomous_investigations "
                f"WHERE trigger_event_id IN ({_marks(len(ids))})", tuple(ids))
    if got is None:
        return
    by_event = {int(g["trigger_event_id"]): int(g["id"]) for g in got
                if g.get("trigger_event_id")}
    for r in rows:
        r["investigation_id"] = by_event.get(int(r["id"])) if r.get("id") else None


# ----------------------------------------------------------- investigations --

_INVESTIGATION_COLUMNS = (
    "id, investigation_key, trigger_event_id, entity_type, entity_id, chain, "
    "reason, status, priority, cost_budget, cost_spent, created_at, "
    "started_at, updated_at, next_check_at, attempt_count, observations, "
    "decision, decision_why, decided_at, alert_id, error")


@router.get("/investigations")
def investigations(status: str | None = None, reason: str | None = None,
                   chain: str | None = None, open: int = 0,
                   limit: int = Query(50, ge=1, le=200),
                   offset: int = Query(0, ge=0),
                   authorization: str | None = Header(default=None)):
    """What the engine is looking at, and what it concluded.

    `evidence` is not in the list. It is the whole of the detail route, and a
    leaderboard carrying every investigation's evidence gets slower as the
    engine gets better at its job.
    """
    _auth(authorization)
    status = _one_of(status, contract.INVESTIGATION_STATES, "status")
    reason = _one_of(reason, contract.REASONS, "reason")
    chain = _chain(chain)

    where, args = _filters((("status", status), ("reason", reason),
                            ("chain", chain)))
    if open:
        joiner = " AND" if where else " WHERE"
        where += f"{joiner} status IN ({_marks(len(contract.OPEN_STATES))})"
        args = [*args, *contract.OPEN_STATES]

    rows = _rows(f"SELECT {_INVESTIGATION_COLUMNS} FROM "
                 f"autonomous_investigations{where} "
                 "ORDER BY priority DESC, updated_at DESC LIMIT ? OFFSET ?",
                 (*args, limit, offset))
    total = _total("SELECT COUNT(*) AS n FROM "
                   f"autonomous_investigations{where}", tuple(args))
    _name_tokens(rows or [], "chain", "entity_id")

    cwhere, cargs = _filters((("reason", reason), ("chain", chain)))
    open_marks = _marks(len(contract.OPEN_STATES))
    return _page(rows, total, limit, offset,
                 "one investigation per subject: a second event about the same "
                 "subject joins this one rather than starting a rival",
                 by_status=_counts(
                     _rows(f"SELECT status, COUNT(*) AS n FROM "
                           f"autonomous_investigations{cwhere} GROUP BY status",
                           tuple(cargs)), "status",
                     contract.INVESTIGATION_STATES),
                 counts=_counts(
                     _rows(f"SELECT status, COUNT(*) AS n FROM "
                           f"autonomous_investigations{cwhere} GROUP BY status",
                           tuple(cargs)), "status",
                     contract.INVESTIGATION_STATES),
                 open=_total(
                     f"SELECT COUNT(*) AS n FROM autonomous_investigations"
                     f"{cwhere}{' AND' if cwhere else ' WHERE'} status IN "
                     f"({open_marks})", (*cargs, *contract.OPEN_STATES)),
                 due_now=_total(
                     f"SELECT COUNT(*) AS n FROM autonomous_investigations"
                     f"{cwhere}{' AND' if cwhere else ' WHERE'} status IN "
                     f"({open_marks}) AND next_check_at IS NOT NULL AND "
                     f"next_check_at <= ?",
                     (*cargs, *contract.OPEN_STATES, engine.now())),
                 statuses=list(contract.INVESTIGATION_STATES),
                 reasons=list(contract.REASONS))


# Why the engine looked, as a sentence. The codes are `contract.REASONS`; this
# is the only place they are spelled out for an operator, so a code with no
# entry falls back to the code itself rather than to an empty string.
_REASON_WHY = {
    contract.R_NEW_POOL: "a pool was created and nothing is known about it yet",
    contract.R_NEW_DEPLOYMENT: "a contract was deployed on a watched chain",
    contract.R_INTERESTING_DEPLOYER: "the deployer has a history worth reading",
    contract.R_KNOWN_WHALE: "a wallet RayTrack already rates bought in",
    contract.R_KNOWN_FRESHIE: "a newly funded wallet bought in",
    contract.R_DORMANT_REENTRY: "a wallet broke its own long silence",
    contract.R_UNUSUAL_FUNDING: "the funding into this wallet does not fit its pattern",
    contract.R_CLUSTER_FORMATION: "several wallets started behaving as one",
    contract.R_BEHAVIOR_CHANGE: "this wallet stopped behaving the way it used to",
    contract.R_LIQUIDITY_ANOMALY: "liquidity moved in a way the pool's history does not explain",
    contract.R_EARLY_BUYER_PATTERN: "the early buyers resemble a pattern seen before",
    contract.R_SMART_MONEY_LIKE: "the buying looks like wallets that have been right before",
    contract.R_HISTORICAL_MATCH: "this matches something recorded earlier",
}


@router.get("/investigations/{investigation_id}")
def investigation_detail(investigation_id: int,
                         checkpoints: int = Query(60, ge=1, le=200),
                         authorization: str | None = Header(default=None)):
    """One investigation, end to end: why it opened, what it found, what next.

    The timeline is the checkpoints the worker already wrote. Nothing here
    re-derives a past state -- a "what changed" answered by comparing today's
    reading against today's reading is the diff bug `services/scan_diff.py`
    records, and it renders as "no changes" every single time.

    Everything the engine did not record is a REASON, not a blank: an axis it
    never scored is NOT_COMPUTED, a market it could not read is UNAVAILABLE,
    and an outcome that has not come due is NOT_MEASURED. None of the three is
    a zero.
    """
    _auth(authorization)
    n = _total("SELECT COUNT(*) AS n FROM autonomous_investigations "
               "WHERE id = ?", (investigation_id,))
    if n is None:
        raise HTTPException(503, "the durable store did not answer")
    if not n:
        raise HTTPException(404, "no such investigation")
    rows = _rows(f"SELECT {_INVESTIGATION_COLUMNS}, evidence FROM "
                 "autonomous_investigations WHERE id = ?", (investigation_id,))
    if not rows:
        raise HTTPException(503,
                            "the investigation exists but could not be read")
    inv = rows[0]
    ev = engine.decode(inv.get("evidence"))
    ev = ev if isinstance(ev, dict) else {}
    _name_tokens([inv], "chain", "entity_id")

    trigger = None
    if inv.get("trigger_event_id"):
        got = _rows(f"SELECT {_EVENT_COLUMNS} FROM autonomous_events "
                    "WHERE id = ?", (inv["trigger_event_id"],))
        trigger = got[0] if got else None

    reason_code = str(inv.get("reason") or "")
    return _doc(
        "every figure here is a stored row or the engine's own recorded "
        "evidence; nothing was fetched to build this page",
        id=inv.get("id"),
        investigation_key=inv.get("investigation_key"),
        entity_type=inv.get("entity_type"), entity_id=inv.get("entity_id"),
        chain=inv.get("chain"), symbol=inv.get("symbol"),
        reason_code=reason_code,
        reason_why=_REASON_WHY.get(reason_code) or reason_code,
        status=inv.get("status"), priority=inv.get("priority"),
        observations=inv.get("observations"),
        attempt_count=inv.get("attempt_count"),
        cost_spent=inv.get("cost_spent"), cost_budget=inv.get("cost_budget"),
        created_at=inv.get("created_at"), started_at=inv.get("started_at"),
        updated_at=inv.get("updated_at"),
        next_check_at=inv.get("next_check_at"),
        decision=inv.get("decision"), decision_why=inv.get("decision_why"),
        decided_at=inv.get("decided_at"), alert_id=inv.get("alert_id"),
        error=inv.get("error"),
        trigger=_trigger_out(trigger),
        **_timeline(investigation_id, checkpoints),
        evidence=_evidence_out(ev),
        axes=_axes_out(ev),
        **_relationships_for(inv),
        market=_market_out(ev, trigger),
        outcome=_outcome_for(inv.get("alert_id")),
        events=_entity_events(inv),
        data_state=contract.CURRENT,
    )


def _trigger_out(trigger: dict | None) -> dict | None:
    if not trigger:
        return None
    return {"event_id": trigger.get("id"),
            "event_type": trigger.get("event_type"), "ts": trigger.get("ts"),
            "source": trigger.get("source"), "tx_hash": trigger.get("tx_hash"),
            "wallet": trigger.get("wallet"), "token": trigger.get("token"),
            "pool": trigger.get("pool"),
            "usd_value": trigger.get("usd_value"),
            "confidence": trigger.get("confidence"),
            "data_state": trigger.get("data_state")}


def _timeline(investigation_id: int, cap: int) -> dict:
    """The checkpoints, oldest first, with the newest end kept when truncated."""
    marks = _rows("SELECT id, ts, kind, summary, changed, cost FROM "
                  "autonomous_checkpoints WHERE investigation_id = ? "
                  "ORDER BY ts DESC, id DESC LIMIT ?",
                  (investigation_id, cap))
    if marks is None:
        return {"timeline": [],
                "timeline_note": "the checkpoint table could not be read",
                "timeline_truncated": False,
                "what_changed": None,
                "what_changed_state": contract.UNAVAILABLE}
    out = []
    for m in reversed(marks):
        out.append({"ts": m.get("ts"), "kind": m.get("kind"),
                    "title": m.get("summary") or m.get("kind"),
                    "detail": m.get("kind") if m.get("summary") else None,
                    "cost": m.get("cost"),
                    "changed": _changed_out(engine.decode(m.get("changed")))})
    if out:
        note = ("each entry is a diff the worker computed at the time; nothing "
                "here is re-derived from today's data")
        latest, state = out[-1].get("changed"), contract.CURRENT
    else:
        # No checkpoint is not "nothing changed". It is "this has not been
        # looked at twice yet", and the two must not render the same.
        note = ("this investigation has not been checked a second time yet, so "
                "there is nothing to compare against")
        latest, state = None, contract.NOT_MEASURED
    truncated = len(marks) >= cap
    return {"timeline": out,
            "timeline_note": note + (" (oldest shown are trimmed)"
                                     if truncated else ""),
            # The page has a panel that says which checkpoints are
            # missing and it keyed off a flag this never sent, so the
            # explanation was never shown -- a trimmed timeline read as
            # a complete one.
            "timeline_truncated": truncated,
            "what_changed": latest, "what_changed_state": state}


def _changed_out(changed) -> list | None:
    """A stored diff as [{field, from, to}], whichever way the worker wrote it."""
    if not isinstance(changed, dict) or not changed:
        return None
    out = []
    for field, value in changed.items():
        if isinstance(value, dict) and ("to" in value or "from" in value):
            before, after = value.get("from"), value.get("to")
        elif isinstance(value, (list, tuple)) and len(value) == 2:
            before, after = value[0], value[1]
        else:
            # A bare value is the NEW reading and nothing about the old one.
            # Reporting it as `from: null` says "unknown", which is true;
            # reporting it as `from: 0` would invent a starting point.
            before, after = None, value
        out.append({"field": str(field),
                    "from": None if before is None else str(before),
                    "to": None if after is None else str(after)})
    return out


def _evidence_out(ev: dict) -> dict:
    """The engine's findings, and what it could not find out.

    `findings` and `missing` are passed through rather than computed: the
    engine knows which of its reads failed and this does not, and a read side
    that inferred "missing" from an absent key would turn every field the
    engine has not started recording into a reported failure.
    """
    findings = []
    for f in (ev.get("findings") or []):
        if not isinstance(f, dict):
            continue
        findings.append({
            "key": str(f.get("key") or f.get("name") or ""),
            "label": str(f.get("label") or f.get("key") or ""),
            "value": f.get("value"),
            "unit": f.get("unit"),
            "state": str(f.get("state") or (contract.CURRENT
                                            if f.get("value") is not None
                                            else contract.UNKNOWN)),
            "source": f.get("source"),
            "as_of": f.get("as_of"),
        })
    missing = [{"what": str(m.get("what") or ""), "why": str(m.get("why") or "")}
               for m in (ev.get("missing") or []) if isinstance(m, dict)]
    return {"findings": findings, "missing": missing}


# The five axes a verdict carries separately. `intel/` refuses to collapse
# independent axes into one number and `contract.py` says this engine follows
# it, so a missing axis is reported as missing rather than folded into an
# average that would hide which one was absent.
_AXES = ("INTEREST", "RISK", "EVIDENCE", "ACTIONABILITY", "CONFIDENCE")


def _axes_out(ev: dict) -> list:
    stored = ev.get("axes")
    by_name: dict = {}
    if isinstance(stored, dict):
        by_name = {str(k).upper(): v for k, v in stored.items()}
    elif isinstance(stored, list):
        for a in stored:
            if isinstance(a, dict) and a.get("name"):
                by_name[str(a["name"]).upper()] = a
    out = []
    for name in _AXES:
        got = by_name.get(name, ev.get(name.lower()))
        if isinstance(got, dict):
            out.append({"name": name, "value": got.get("value"),
                        "state": str(got.get("state") or
                                     (contract.CURRENT
                                      if got.get("value") is not None
                                      else contract.NOT_COMPUTED)),
                        "why": got.get("why")})
        elif isinstance(got, (int, float)):
            out.append({"name": name, "value": got,
                        "state": contract.CURRENT, "why": None})
        else:
            out.append({"name": name, "value": None,
                        "state": contract.NOT_COMPUTED,
                        "why": "the engine did not score this axis"})
    return out


def _market_out(ev: dict, trigger: dict | None) -> dict | None:
    """The market AT THE EVENT, never a reading taken now.

    A dashboard GET calls no provider, so the only honest market on this page
    is the one the engine stored when it saw the event. `as_of` carries its
    age, and the event's own `data_state` travels with it: a figure the engine
    could not read is UNAVAILABLE here and is not a zero price.
    """
    stored = ev.get("market")
    if isinstance(stored, dict):
        return {"price_usd": stored.get("price_usd"),
                "market_cap_usd": stored.get("market_cap_usd"),
                "liquidity_usd": stored.get("liquidity_usd"),
                "venue": stored.get("venue"),
                "launchpad": stored.get("launchpad"),
                "as_of": stored.get("as_of") or stored.get("ts"),
                "data_state": str(stored.get("data_state") or contract.S_OBSERVED),
                "source": stored.get("source")}
    if not trigger:
        return None
    if all(trigger.get(k) is None for k in
           ("price_usd", "market_cap_usd", "liquidity_usd")):
        return {"price_usd": None, "market_cap_usd": None,
                "liquidity_usd": None, "venue": trigger.get("venue"),
                "launchpad": trigger.get("launchpad"),
                "as_of": trigger.get("ts"),
                "data_state": str(trigger.get("data_state")
                                  or contract.UNAVAILABLE),
                "source": trigger.get("source")}
    return {"price_usd": trigger.get("price_usd"),
            "market_cap_usd": trigger.get("market_cap_usd"),
            "liquidity_usd": trigger.get("liquidity_usd"),
            "venue": trigger.get("venue"), "launchpad": trigger.get("launchpad"),
            "as_of": trigger.get("ts"),
            "data_state": str(trigger.get("data_state") or contract.S_OBSERVED),
            "source": trigger.get("source")}


def _relationships_for(inv: dict) -> dict:
    """Relationships from the reader that owns them, for a WALLET subject only.

    `wallet_intel.relationships` carries the §14 rule with it -- a shared
    exchange is NOT a relationship, and a read side that forgets it relates
    several million strangers. A token has no wallet relationships, and saying
    NOT_APPLICABLE beats an empty table that reads as "this wallet knows
    nobody".
    """
    if str(inv.get("entity_type") or "").upper() != "WALLET":
        return {"relationships": [],
                "relationships_state": contract.NOT_APPLICABLE}
    chain, wallet = inv.get("chain"), inv.get("entity_id")
    if not chain or not wallet:
        return {"relationships": [],
                "relationships_state": contract.INSUFFICIENT_DATA}
    got = wallet_intel.relationships(chain, wallet, limit=25) or []
    return {"relationships": [
                {"counterparty": r.get("other"), "kind": r.get("kind"),
                 "confidence": r.get("confidence"),
                 "evidence": _short_evidence(r.get("evidence")),
                 "first_seen": r.get("updated_at")} for r in got],
            "relationships_state": (contract.CURRENT if got
                                    else contract.INSUFFICIENT_DATA)}


def _short_evidence(evidence) -> str | None:
    if isinstance(evidence, dict):
        return ", ".join(f"{k}: {v}" for k, v in list(evidence.items())[:4]) or None
    return str(evidence) if evidence else None


def _entity_events(inv: dict) -> list:
    """The events this subject appears in, newest first."""
    column = _ENTITY_COLUMN.get(str(inv.get("entity_type") or "").upper())
    if not column or not inv.get("entity_id") or not inv.get("chain"):
        return []
    # `column` is a whitelist VALUE, never a caller's string.
    got = _rows(f"SELECT id, event_type, ts, state, usd_value FROM "
                f"autonomous_events WHERE chain = ? AND {column} = ? "
                f"ORDER BY ts DESC, id DESC LIMIT 25",
                (inv["chain"], inv["entity_id"]))
    return got or []


# ----------------------------------------------------------------- entities --

@router.get("/entities")
def entities(entity_type: str | None = None, chain: str | None = None,
             status: str | None = None, limit: int = Query(50, ge=1, le=200),
             offset: int = Query(0, ge=0),
             authorization: str | None = Header(default=None)):
    """The subjects the engine holds an opinion about.

    One row per subject, because `contract.investigation_key` IS the subject
    and a second event about it joins the investigation already open rather
    than starting a rival -- so this listing and the investigations listing
    count the same things from different ends.

    The event counts are fetched in one query PER COLUMN (three at most), not
    one per row. An N+1 behind a paginated admin route is the cost that only
    shows up once the table has a year in it.
    """
    _auth(authorization)
    chain = _chain(chain)
    status = _one_of(status, contract.INVESTIGATION_STATES, "status")
    if entity_type:
        entity_type = entity_type.upper()

    where, args = _filters((("entity_type", entity_type), ("chain", chain),
                            ("status", status)))
    rows = _rows(
        "SELECT entity_type, entity_id, chain, reason, status, decision, "
        "decision_why, priority, observations, attempt_count, cost_spent, "
        "created_at, updated_at, next_check_at, alert_id, id AS "
        f"investigation_id FROM autonomous_investigations{where} "
        "ORDER BY priority DESC, updated_at DESC LIMIT ? OFFSET ?",
        (*args, limit, offset))
    total = _total(
        "SELECT COUNT(*) AS n FROM (SELECT 1 FROM autonomous_investigations"
        f"{where} GROUP BY entity_type, entity_id, chain) t", tuple(args))

    _attach_event_counts(rows or [])
    _name_tokens(rows or [], "chain", "entity_id")
    return _page(rows, total, limit, offset,
                 "a subject the engine formed an opinion about, and how many "
                 "events it appears in",
                 entity_types=sorted(_ENTITY_COLUMN))


def _attach_event_counts(rows: list) -> None:
    """How many events each subject appears in, batched by column."""
    buckets: dict = {}
    for r in rows:
        column = _ENTITY_COLUMN.get(str(r.get("entity_type") or "").upper())
        if column and r.get("entity_id") and r.get("chain"):
            buckets.setdefault(column, set()).add((r["chain"], r["entity_id"]))

    seen: dict = {}
    failed = set()
    for column, pairs in buckets.items():
        chains = sorted({c for c, _ in pairs})
        ids = sorted({i for _, i in pairs})
        # `column` is a whitelist VALUE, never a caller's string.
        got = _rows(
            f"SELECT chain, {column} AS entity_id, COUNT(*) AS n "
            f"FROM autonomous_events WHERE chain IN ({_marks(len(chains))}) "
            f"AND {column} IN ({_marks(len(ids))}) GROUP BY chain, {column}",
            (*chains, *ids))
        if got is None:
            failed.add(column)
            continue
        for g in got:
            seen[(column, g.get("chain"), g.get("entity_id"))] = \
                int(g.get("n") or 0)

    for r in rows:
        column = _ENTITY_COLUMN.get(str(r.get("entity_type") or "").upper())
        if not column:
            # A subject kind this reader has no column for. Saying so beats
            # counting the wrong column, and beats printing 0.
            r["events"] = None
            r["events_state"] = contract.NOT_APPLICABLE
        elif column in failed:
            r["events"] = None
            r["events_state"] = contract.UNAVAILABLE
        else:
            r["events"] = seen.get((column, r.get("chain"), r.get("entity_id")), 0)
            r["events_state"] = contract.CURRENT


# ------------------------------------------------------------ relationships --

@router.get("/relationships")
def relationships(chain: str | None = None, wallet: str | None = None,
                  limit: int = Query(40, ge=1, le=200),
                  authorization: str | None = Header(default=None)):
    """Wallet relationships, read through the readers that already own them.

    No new SQL over `wallet_relationships` here. `wallet_intel.relationships`
    is the per-wallet reader and it carries the §14 rule with it -- a shared
    exchange is NOT a relationship, and a read side that forgets it relates
    several million strangers. `query_service.intelligence` is the existing
    recent-activity reader for the no-wallet case.

    A wallet filter needs its chain: EVM addresses fold to lower case and
    Solana's must not, so there is no safe spelling for an address whose chain
    is unknown.
    """
    _auth(authorization)
    chain = _chain(chain)
    if wallet and not chain:
        raise HTTPException(400, "a wallet filter needs its chain; an address "
                                 "cannot be normalised without knowing whether "
                                 "the chain is case-sensitive")

    if wallet:
        rows = wallet_intel.relationships(chain, wallet, limit=limit) or []
        scope, basis = "wallet", "services.wallet_intel.relationships"
    else:
        got = _cached(("autonomous:relations", limit), 30,
                      lambda: query_service.intelligence(limit=limit)) or {}
        rows = got.get("relations") or []
        scope, basis = "recent", "services.query_service.intelligence"

    # A page-sized answer is a FLOOR, not a total. Saying so stops a pager
    # claiming the set ends where the LIMIT did.
    return _doc("relationships are built by intel/relations.py and read here; "
                "this subsystem does not compute them",
                rows=rows, total=len(rows),
                total_is_floor=len(rows) >= limit, limit=limit,
                scope=scope, chain=chain, wallet=wallet, basis=basis,
                data_state=contract.CURRENT if rows
                           else contract.INSUFFICIENT_DATA,
                why=None if rows else "no relationships are stored for this scope")


# ------------------------------------------------------------------ signals --

@router.get("/signals")
def signals(chain: str | None = None, reason: str | None = None,
            decision: str | None = None,
            hours: int | None = Query(None, ge=1, le=8760),
            limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
            authorization: str | None = Header(default=None)):
    """Investigations that reached CONFIRMED or ALERTED, and what followed.

    `alert_id` is the hand-over and it is nullable on purpose: reaching ALERT
    is this engine's decision, while SENDING is the existing gate's. A signal
    with no alert id is one the gate has not acted on, which is a different
    fact from one it refused.

    The summary is over MEASURED outcomes only and says how many that was.
    `meaningful` is false below a handful, because a win rate over one alert
    is the most confident wrong claim this page could make.
    """
    _auth(authorization)
    chain = _chain(chain)
    reason = _one_of(reason, contract.REASONS, "reason")
    decision = _one_of(decision, contract.DECISIONS, "decision")
    since = (engine.now() - hours * 3600) if hours else None

    rows, total = _signal_rows(chain=chain, reason=reason, decision=decision,
                               since=since, limit=limit, offset=offset)
    summary, horizon = _signal_summary(chain=chain, reason=reason,
                                       decision=decision, since=since)
    # `by_reason` is gone. It was a per-reason breakdown of the same rows,
    # built on every poll and rendered by nothing -- and the page already
    # answers that question better, with a reason FILTER that re-asks the
    # whole screen rather than a second table beside it. The summary stays
    # because it is on screen; see `_signal_summary`.
    return _page(rows, total, limit, offset,
                 "outcomes come from alert_performance, which this subsystem "
                 "reads and never writes",
                 window_hours=hours, summary=summary,
                 horizon=horizon, reasons=list(contract.REASONS),
                 decisions=list(contract.DECISIONS))


def _signal_where(chain, reason, decision, since) -> tuple[str, list]:
    clauses = [f"(i.status IN ({_marks(len(_SIGNAL_STATES))}) OR i.decision = ?)"]
    args: list = [*_SIGNAL_STATES, contract.ALERT]
    if chain:
        clauses.append("i.chain = ?")
        args.append(chain)
    if reason:
        clauses.append("i.reason = ?")
        args.append(reason)
    if decision:
        clauses.append("i.decision = ?")
        args.append(decision)
    if since:
        clauses.append("COALESCE(i.decided_at, i.updated_at) >= ?")
        args.append(since)
    return " WHERE " + " AND ".join(clauses), args


def _signal_rows(*, chain, reason, decision, since, limit, offset):
    where, args = _signal_where(chain, reason, decision, since)
    rows = _rows(
        # `i.id` AS WELL AS the alias. The page links by `id` and the
        # query only aliased it, so `InvestigationLink` saw undefined
        # and rendered a dash on every row -- an "open" column where
        # nothing opened. Four more columns were declared by the page
        # and never selected, so State, Looks and Cost were blank on
        # every row of a table whose job is to show them.
        "SELECT i.id, i.id AS investigation_id, i.entity_type, i.entity_id, "
        "i.chain, i.reason, i.decision, i.decided_at, i.alert_id, "
        "i.status, i.observations, i.cost_spent, i.cost_budget, "
        "i.decision_why, "
        "i.evidence, a.peak_roi_pct, a.symbol FROM "
        f"autonomous_investigations i LEFT JOIN alerts a ON a.id = i.alert_id"
        f"{where} ORDER BY COALESCE(i.decided_at, i.updated_at) DESC, i.id "
        "DESC LIMIT ? OFFSET ?", (*args, limit, offset))
    total = _total("SELECT COUNT(*) AS n FROM autonomous_investigations i"
                   f"{where}", tuple(args))
    for r in rows or []:
        ev = engine.decode(r.pop("evidence", None))
        r["confidence"] = (ev.get("confidence") if isinstance(ev, dict)
                           else None)
    _attach_signal_outcomes(rows or [])
    _name_tokens(rows or [], "chain", "entity_id")
    return rows, total


def _horizon_order() -> dict:
    """Horizon name -> seconds, so "the longest measured" is a real question."""
    return {name: secs for name, secs in repo.HORIZONS}


def _attach_signal_outcomes(rows: list) -> None:
    """The measured move for each signal, at the longest horizon it has.

    `repo.measured_sql()` and never a status literal. `status='done'` is a
    spelling no writer produces and five readers filtered on it, so every win
    rate in the product read as ungraded for months while the bot was
    measuring each horizon perfectly.
    """
    ids = sorted({int(r["alert_id"]) for r in rows if r.get("alert_id")})
    for r in rows:
        r["roi_pct"] = None
        r["horizon"] = None
        r["outcome_state"] = (contract.NOT_APPLICABLE if not r.get("alert_id")
                              else contract.NOT_MEASURED)
    if not ids:
        return
    marks = _marks(len(ids))
    measured = _rows("SELECT alert_id, horizon, pct_change, measured_at FROM "
                     f"alert_performance WHERE alert_id IN ({marks}) AND "
                     f"{repo.measured_sql()}", tuple(ids))
    scheduled = _rows("SELECT alert_id, COUNT(*) AS n FROM alert_performance "
                      f"WHERE alert_id IN ({marks}) GROUP BY alert_id",
                      tuple(ids))
    if measured is None or scheduled is None:
        for r in rows:
            if r.get("alert_id"):
                r["outcome_state"] = contract.UNAVAILABLE
        return

    order = _horizon_order()
    best: dict = {}
    for m in measured:
        aid = int(m["alert_id"])
        rank = order.get(str(m.get("horizon")), 0)
        if aid not in best or rank >= best[aid][0]:
            best[aid] = (rank, m)
    due = {int(s["alert_id"]): int(s.get("n") or 0) for s in scheduled}

    for r in rows:
        aid = int(r["alert_id"]) if r.get("alert_id") else None
        if aid is None:
            continue
        got = best.get(aid)
        if got:
            r["roi_pct"] = got[1].get("pct_change")
            r["horizon"] = got[1].get("horizon")
            r["outcome_state"] = contract.CURRENT
        elif due.get(aid):
            r["outcome_state"] = contract.NOT_MEASURED
        else:
            r["outcome_state"] = contract.NOT_MEASURED


def _signal_summary(*, chain, reason, decision, since):
    """Counts and a median over the filtered set, bounded and honest.

    EVERY FIGURE HERE IS ON THE PAGE. It used to compute a per-reason
    breakdown as well, and the measured/positive/median numbers were
    rendered by nothing -- three queries a minute for one count. The
    breakdown is gone and the rest is now on the KPI strip, which is the
    other way of fixing "computed and invisible" and the better one when
    the number is worth seeing.

    Read over at most `SUMMARY_CAP` signals: a median over every signal ever
    recorded is an unbounded scan behind a thirty-second poll. Below
    `MIN_MEANINGFUL` measured outcomes, `meaningful` is false and the figure is
    still returned -- the frontend prints the reason instead of the number.
    """
    where, args = _signal_where(chain, reason, decision, since)
    rows = _rows(
        "SELECT i.id AS investigation_id, i.reason, i.status, i.alert_id, "
        "a.peak_roi_pct FROM autonomous_investigations i "
        f"LEFT JOIN alerts a ON a.id = i.alert_id{where} "
        "ORDER BY COALESCE(i.decided_at, i.updated_at) DESC LIMIT ?",
        (*args, SUMMARY_CAP))
    if rows is None:
        return ({"confirmed": None, "alerted": None, "measured": None,
                 "unmeasured": None, "positive": None,
                 "not_handed_over": None,
                 "median_peak_pct": None, "meaningful": False},
                None)
    _attach_signal_outcomes(rows)

    confirmed = sum(1 for r in rows if r.get("status") == contract.CONFIRMED)
    alerted = sum(1 for r in rows if r.get("alert_id"))
    # NOT HANDED OVER, from ONE set. The page computed it by subtracting
    # the `/outcomes` total from the `/signals` total -- two routes, two
    # WHERE clauses, and only one of them takes the time window -- so with
    # a window set the figure was a difference between two different
    # periods, and `/outcomes` INNER JOINs `alerts` while this counts a
    # decided investigation whether or not one was ever written.
    #
    # It is a property of these rows: decided, and no alert row. Same
    # filter, same window, same cap, so it cannot be a difference of two
    # unlike numbers.
    not_handed = sum(1 for r in rows
                     if r.get("status") == contract.CONFIRMED
                     and not r.get("alert_id"))
    graded = [r for r in rows if r.get("outcome_state") == contract.CURRENT]
    peaks = [r.get("peak_roi_pct") for r in graded
             if r.get("peak_roi_pct") is not None]
    positive = sum(1 for r in graded if (r.get("roi_pct") or 0) > 0)
    horizons = {r.get("horizon") for r in graded if r.get("horizon")}

    summary = {
        "not_handed_over": not_handed,
        "confirmed": confirmed, "alerted": alerted,
        "measured": len(graded), "unmeasured": len(rows) - len(graded),
        "positive": positive if graded else None,
        "median_peak_pct": _median(peaks),
        "meaningful": len(graded) >= MIN_MEANINGFUL,
    }

    # One horizon in the set, or none named: a median mixing a 1h move with a
    # 24h move is a number about nothing.
    horizon = horizons.pop() if len(horizons) == 1 else None
    return summary, horizon


# ----------------------------------------------------------------- outcomes --

@router.get("/outcomes")
def outcomes(chain: str | None = None, limit: int = Query(50, ge=1, le=200),
             offset: int = Query(0, ge=0),
             authorization: str | None = Header(default=None)):
    """What happened after the signals this engine handed over.

    Outcomes live in `alert_performance` and are joined on `alert_id`. The
    measured filter is `repo.measured_sql()` and never a status literal.

    A horizon that is scheduled but not yet measured is reported as scheduled.
    It is not a 0% move.
    """
    _auth(authorization)
    chain = _chain(chain)

    clauses, args = ["i.alert_id IS NOT NULL"], []
    if chain:
        clauses.append("i.chain = ?")
        args.append(chain)
    where = " WHERE " + " AND ".join(clauses)

    rows = _rows(
        "SELECT i.id, i.investigation_key, i.chain, i.entity_type, "
        "i.entity_id, i.reason, i.status, i.decision, i.decision_why, "
        "i.decided_at, i.alert_id, a.token, a.symbol, a.alert_type, "
        "a.triggered_at, a.trigger_price, a.trigger_mcap, a.peak_roi_pct, "
        "a.max_drawdown_pct FROM autonomous_investigations i "
        f"JOIN alerts a ON a.id = i.alert_id{where} "
        "ORDER BY a.triggered_at DESC, i.id DESC LIMIT ? OFFSET ?",
        (*args, limit, offset))
    total = _total("SELECT COUNT(*) AS n FROM autonomous_investigations i "
                   f"JOIN alerts a ON a.id = i.alert_id{where}", tuple(args))

    _attach_outcomes(rows or [])
    return _page(rows, total, limit, offset,
                 "outcomes come from alert_performance, which this subsystem "
                 "reads and never writes",
                 measured_by=repo.measured_sql())


def _attach_outcomes(rows: list) -> None:
    """Two queries for the whole page: what was measured, and what is due."""
    ids = sorted({int(r["alert_id"]) for r in rows if r.get("alert_id")})
    if not ids:
        return
    marks = _marks(len(ids))
    measured = _rows(
        "SELECT alert_id, horizon, pct_change, price_usd, mcap_usd, "
        "liquidity_usd, measured_at, status FROM alert_performance "
        f"WHERE alert_id IN ({marks}) AND {repo.measured_sql()}", tuple(ids))
    scheduled = _rows(
        "SELECT alert_id, COUNT(*) AS n FROM alert_performance "
        f"WHERE alert_id IN ({marks}) GROUP BY alert_id", tuple(ids))

    if measured is None or scheduled is None:
        for r in rows:
            r["horizons"] = None
            r["outcome_state"] = contract.UNAVAILABLE
            r["outcome_why"] = "the outcome table could not be read"
        return

    by_alert: dict = {}
    for m in measured:
        by_alert.setdefault(int(m["alert_id"]), {})[str(m.get("horizon"))] = {
            "pct_change": m.get("pct_change"), "price_usd": m.get("price_usd"),
            "mcap_usd": m.get("mcap_usd"),
            "liquidity_usd": m.get("liquidity_usd"),
            "measured_at": m.get("measured_at"), "status": m.get("status")}
    due = {int(s["alert_id"]): int(s.get("n") or 0) for s in scheduled}

    for r in rows:
        alert_id = int(r["alert_id"]) if r.get("alert_id") else None
        horizons = by_alert.get(alert_id) or {}
        r["horizons"] = horizons
        r["horizons_measured"] = len(horizons)
        r["horizons_scheduled"] = due.get(alert_id, 0)
        if horizons:
            r["outcome_state"] = contract.CURRENT
            r["outcome_why"] = None
        elif due.get(alert_id):
            r["outcome_state"] = contract.NOT_MEASURED
            r["outcome_why"] = ("the horizons are scheduled and have not come "
                                "due; this is not a flat result")
        else:
            r["outcome_state"] = contract.NOT_MEASURED
            r["outcome_why"] = "no horizon was scheduled for this alert"


def _outcome_for(alert_id) -> dict | None:
    """One alert's measured horizons, for the investigation detail page."""
    if not alert_id:
        return None
    rows = [{"alert_id": int(alert_id)}]
    _attach_outcomes(rows)
    row = rows[0]
    horizons = row.get("horizons") or {}
    order = _horizon_order()
    longest = max(horizons, key=lambda h: order.get(h, 0)) if horizons else None
    extra = _agg("SELECT peak_roi_pct, max_drawdown_pct FROM alerts "
                 "WHERE id = ?", (int(alert_id),))
    return {
        "state": row.get("outcome_state") or contract.NOT_MEASURED,
        "horizons": [{"horizon": h, "roi_pct": v.get("pct_change")}
                     for h, v in sorted(horizons.items(),
                                        key=lambda kv: order.get(kv[0], 0))],
        "peak_roi_pct": extra.get("peak_roi_pct"),
        "max_drawdown_pct": extra.get("max_drawdown_pct"),
        "measured_at": (horizons[longest].get("measured_at")
                        if longest else None),
        "why": row.get("outcome_why") or
               f"measured where {repo.measured_sql()}",
    }


# ------------------------------------------------------------------- health --

@router.get("/health")
def health(authorization: str | None = Header(default=None)):
    """Is the engine working, what is it queued on, and what has it spent.

    Provider state is the existing registry's answer -- env var NAMES, quota
    and last error, read from this process and never from the network. A health
    route that proved a provider was up by calling it would be spending the
    budget this page exists to report on.
    """
    _auth(authorization)
    return _cached(("autonomous:health",), 10, _health)


def _health() -> dict:
    from providers import registry as provider_registry

    now = engine.now()
    open_marks = _marks(len(contract.OPEN_STATES))

    queue_open = _total(
        f"SELECT COUNT(*) AS n FROM autonomous_investigations "
        f"WHERE status IN ({open_marks})", contract.OPEN_STATES)
    queue_due = _total(
        f"SELECT COUNT(*) AS n FROM autonomous_investigations "
        f"WHERE status IN ({open_marks}) AND next_check_at IS NOT NULL "
        f"AND next_check_at <= ?", (*contract.OPEN_STATES, now))
    oldest = _agg(f"SELECT MIN(created_at) AS at FROM "
                  f"autonomous_investigations WHERE status IN ({open_marks})",
                  contract.OPEN_STATES).get("at")
    failed = _total("SELECT COUNT(*) AS n FROM autonomous_investigations "
                    "WHERE status = ?", (contract.FAILED,))

    cost = _agg("SELECT SUM(cost_spent) AS spent, SUM(cost_budget) AS budget "
                "FROM autonomous_investigations")
    over = _total("SELECT COUNT(*) AS n FROM autonomous_investigations "
                  "WHERE cost_budget > 0 AND cost_spent > cost_budget")
    checkpoint_cost = _agg("SELECT SUM(cost) AS spent FROM "
                           "autonomous_checkpoints").get("spent")

    last_at = _agg("SELECT MAX(observed_at) AS at FROM "
                   "autonomous_events").get("at")
    by_source = _rows("SELECT source, COUNT(*) AS n FROM autonomous_events "
                      "WHERE observed_at >= ? GROUP BY source ORDER BY n DESC",
                      (now - 3600,))

    unhealthy = _rows(
        "SELECT watcher_id, name, kind, chain, status, last_error, "
        "last_seen_at, next_check FROM autonomous_watchers "
        f"WHERE status IN ({_marks(3)}) ORDER BY updated_at DESC LIMIT 50",
        (contract.DEGRADED, contract.ERROR, contract.EXPIRED))
    watcher_states = _counts(
        _rows("SELECT status, COUNT(*) AS n FROM autonomous_watchers "
              "GROUP BY status"), "status", contract.WATCHER_STATES)

    readable = queue_open is not None
    doc = _doc(
        "provider state is configuration and quota read in-process; no "
        "provider is called to build this page",
        worker=_worker(),
        # The page opens with the on/off banner, and read `engine` here --
        # which this route did not send, so the whole page rendered as an
        # error boundary. The same block /overview carries, for the same
        # reason: off is a state worth stating on every surface.
        # `state` AND `why`, because the page reads them. Without a
        # state the health card fell through every ok/warn/muted branch
        # and landed on "bad", so a perfectly healthy engine rendered
        # as a red FAILED card with a dash for its reason.
        engine={"enabled": contract.engine_enabled(),
                "env": "AUTONOMOUS_ENGINE",
                "state": (contract.CURRENT if contract.engine_enabled()
                          else contract.NOT_APPLICABLE),
                "why": ("running" if contract.engine_enabled()
                        else "AUTONOMOUS_ENGINE is not set"),
                "note": ("off is a supported state: every command, watch and "
                         "card works with the engine switched off")},
        store={"readable": readable, "backend": engine.backend(),
               "data_state": contract.CURRENT if readable
                             else contract.UNAVAILABLE},
        queue={"open": queue_open, "due_now": queue_due, "failed": failed,
               "oldest_created_at": oldest,
               "oldest_wait_s": (now - int(oldest)) if oldest else None,
               "data_state": contract.CURRENT if readable
                             else contract.UNAVAILABLE},
        cost={"spent": cost.get("spent"), "budget": cost.get("budget"),
              "checkpoint_spend": checkpoint_cost, "over_budget": over,
              "unit": "provider calls",
              "data_state": contract.CURRENT if readable
                            else contract.UNAVAILABLE},
        events={
            "last_observed_at": last_at,
            "age_seconds": (now - int(last_at)) if last_at else None,
            # `or []` TURNED A REFUSAL INTO A QUIET HOUR. `_rows` returns
            # None when the read failed and a list when it worked, and the
            # page has a branch for each -- which could never fire, because
            # this collapsed them into one empty list. So the panel printed
            # "No event arrived in the last hour" about a table that had
            # not answered.
            "by_source_last_hour": by_source,
            # Silence here is ambiguous by nature: a quiet hour and a stopped
            # worker look identical from the store. The age is the number that
            # tells them apart, so it is reported rather than judged.
            "data_state": contract.CURRENT if last_at else
                          (contract.NOT_MEASURED if readable
                           else contract.UNAVAILABLE),
            "why": None if last_at else _empty_why(),
        },
        # Same again: `unhealthy or []` made a failed read look like a
        # clean one, and the page's test was `by_status == null` while
        # `_counts` returns `{}` for an unreadable group-by -- so Engine
        # Health reported "Every watcher is in a working state" about a
        # table that had said nothing. `data_state` is the key that
        # already knows, and the page reads it now.
        watchers={"by_status": watcher_states, "unhealthy": unhealthy,
                  "data_state": contract.CURRENT if watcher_states
                                else contract.UNAVAILABLE},
        providers={**(provider_registry.status() or {}),
                   "data_state": contract.S_OBSERVED},
        data_state=contract.CURRENT if readable else contract.UNAVAILABLE,
    )
    doc["ok"] = readable
    return doc
