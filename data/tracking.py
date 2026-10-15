"""Tracking subscriptions: the rows behind "I asked to be told about this".

This is persistence only. What an interval means, which events exist and what
counts as meaningful all live in `services/tracking_service.py` -- one place,
because a vocabulary written down twice is a vocabulary that drifts.

The table exists because an ALERT and a SUBSCRIPTION were the same thing here
and should never have been. Every alert used to schedule six market reads and
up to six Telegram replies whether or not a human wanted them, which is both
the noise people mute and the provider bill nobody chose. Detection is
untouched; only the recurring work behind it now needs asking for.

Everything is best-effort in the same way the rest of `data/` is: a store that
will not answer must never stop an alert going out, so every reader has a
default and every writer is wrapped.
"""
from __future__ import annotations

import time

from . import engine
from data import repo as _repo
from .repo import norm_address, safe

# The states a subscription can be in, and the two that cost anything.
#
# `paused` and `stopped` are kept apart on purpose: pausing is "not now" and
# keeps the configuration, stopping is "done" and is what the row is read back
# as afterwards. Both cost exactly nothing per worker pass, which is the point
# -- see LIVE, which is the only status the scheduler ever looks at.
ACTIVE, PAUSED, EXPIRED, STOPPED = "active", "paused", "expired", "stopped"
LIVE = (ACTIVE,)


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------------ read --
#
# ONE select, used by every reader.
#
# `due()` joined `tokens` to fill in a missing symbol and the other three
# accessors did not, so the same subscription had a name on one card and a
# bare contract address on another: a tracking update read "$world" while the
# panel you reach by pressing Stop read "Track this token" over the same mint.
# Reported twice, from two different screenshots, which is what two accessors
# deciding one fact looks like from outside.
#
# The join is cheap -- `tokens` is unique on (chain, address) and every reader
# here is bounded -- and it is the same one `due()` was already paying for.
_SELECT = ("SELECT t.*, tk.symbol AS token_symbol FROM tracking t "
           "LEFT JOIN tokens tk ON tk.chain = t.chain "
           "AND tk.address = t.token")


def _named(row) -> dict | None:
    """A decoded subscription with its symbol resolved, or None.

    Precedence is the subscription's own first: it is what somebody typed or
    what a market read taught it, and the `tokens` row is a fallback for a
    subscription saved before either was known. Aliased to `token_symbol` in
    the SQL rather than to `symbol`, because `t.*` already yields a column of
    that name and two columns of one name collapse into whichever the driver
    kept -- which was the NULL.
    """
    sub = _decode(row)
    if not sub:
        return None
    if not sub.get("symbol"):
        sub["symbol"] = sub.pop("token_symbol", None)
    else:
        sub.pop("token_symbol", None)
    return sub


@safe(None)
def get(chat_id: int, chain: str, token: str) -> dict | None:
    """The one subscription this room has for this token, whatever its state.

    Returns the row even when expired or stopped, because "TRACKING: OFF" and
    "you tracked this until Tuesday" are different things to show somebody.

    NORMALISED, LIKE THE WRITER. `upsert` stores an EVM address
    lower-cased and this read did not, so a token whose address has any
    capital in it was written and then never found again: pressing
    "Track this token" on an 0x address started a real subscription and
    the panel that re-rendered a line later still said TRACKING: OFF,
    for ever. Reported as "tracking of token isn't working" against
    0x75E2Fc69...  Solana addresses are case-sensitive and `norm_address`
    leaves them alone, which is why this never showed up there.
    """
    return _named(engine.one(
        f"{_SELECT} WHERE t.chat_id=? AND t.chain=? AND t.token=?",
        (chat_id, chain, norm_address(chain, token))))


@safe(None)
def by_id(tracking_id: int) -> dict | None:
    return _named(engine.one(f"{_SELECT} WHERE t.id=?", (tracking_id,)))


@safe([])
def for_chat(chat_id: int, status: str | None = None,
             limit: int = 100) -> list[dict]:
    if status:
        rows = engine.query(
            f"{_SELECT} WHERE t.chat_id=? AND t.status=? "
            f"ORDER BY t.expires_at DESC LIMIT ?", (chat_id, status, limit))
    else:
        rows = engine.query(
            f"{_SELECT} WHERE t.chat_id=? "
            f"ORDER BY t.status, t.expires_at DESC LIMIT ?", (chat_id, limit))
    return [_named(r) for r in rows]


@safe([])
def for_token(chain: str, token: str, status: str | None = ACTIVE) -> list[dict]:
    """Every room tracking this token. Used by the notification gate.

    THE SAME NORMALISATION BUG as `get`, and worse here: this is what
    decides who gets told. An EVM token tracked through any path that
    passes a checksummed address matched no rows, so the gate found
    nobody subscribed and the checks it had been paying for went
    nowhere. Half a fix is the dangerous kind -- `get` is the half
    somebody notices.
    """
    token = norm_address(chain, token)
    if status:
        rows = engine.query(
            "SELECT * FROM tracking WHERE chain=? AND token=? AND status=?",
            (chain, token, status))
    else:
        rows = engine.query(
            "SELECT * FROM tracking WHERE chain=? AND token=?", (chain, token))
    return [_decode(r) for r in rows]


@safe(0)
def active_count(chat_id: int | None = None) -> int:
    """How many subscriptions are actually costing anything."""
    now = _now()
    if chat_id is None:
        return engine.scalar(
            "SELECT COUNT(*) n FROM tracking WHERE status=? AND expires_at>?",
            (ACTIVE, now), default=0) or 0
    return engine.scalar(
        "SELECT COUNT(*) n FROM tracking WHERE chat_id=? AND status=? "
        "AND expires_at>?", (chat_id, ACTIVE, now), default=0) or 0


@safe([])
def due(limit: int = 25) -> list[dict]:
    """Subscriptions whose next check has come round.

    The whole cost model is this query. A bot with no subscriptions reads no
    rows; a bot with a hundred that are not due yet reads no rows either,
    because `next_check_ts` is indexed alongside the status. Nothing sweeps
    every token on every pass -- that is the pattern this replaces.

    Expired rows are excluded here as well as being expired by the sweep, so a
    subscription cannot be checked one last time in the window between its
    expiry passing and the sweep noticing.
    """
    now = _now()
    # `_SELECT` and `_named`, the same two every other reader uses. This
    # function had its own copy of both, which is how the panel and the update
    # card came to disagree about whether a token had a name.
    rows = engine.query(
        f"{_SELECT} WHERE t.status=? AND t.expires_at>? "
        f"AND t.next_check_ts IS NOT NULL AND t.next_check_ts<=? "
        f"ORDER BY t.next_check_ts LIMIT ?", (ACTIVE, now, now, limit))
    return [s for s in (_named(r) for r in rows) if s]


# ----------------------------------------------------------------- write --

@safe(None)
def upsert(chat_id: int, chain: str, token: str, *, symbol=None,
           starts_at: int, expires_at: int, intervals=None, events=None,
           thresholds=None, baseline=None, next_check_ts=None,
           created_by=None, status: str = ACTIVE) -> int | None:
    """Create or replace this room's subscription for this token.

    One row per (chat_id, chain, token) by database constraint rather than by
    convention. Pressing Save twice, or having the dashboard open in two tabs,
    updates one subscription instead of creating a second that doubles every
    notification -- and it is the constraint that guarantees it, not the code
    path, because there are two front ends and only one of them can be checked
    by reading this file.

    The counters are deliberately NOT reset on an edit. They are a cost ledger
    for the room's interest in this token, and zeroing them on every save would
    make the provider-call total unreadable exactly when somebody is tuning a
    noisy subscription.
    """
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`): an 0x token is never a Solana row.
    chain = _repo.filed(chain, token, "tracking.upsert")
    now = _now()
    # Normalised at the CONSTRAINT, not in the verb above it (.197): `token`
    # is half of UNIQUE (chat_id, chain, token) and the join key every check
    # reads, so an EVM address arriving checksummed from one front end and
    # lower-cased from the other is two subscriptions that both fire.
    token = norm_address(chain, token)
    engine.execute(
        "INSERT INTO tracking(chat_id,chain,token,symbol,created_at,updated_at,"
        "starts_at,expires_at,status,intervals,events,thresholds,baseline,"
        "next_check_ts,created_by) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chat_id,chain,token) DO UPDATE SET "
        "symbol=COALESCE(excluded.symbol, tracking.symbol), "
        "updated_at=excluded.updated_at, starts_at=excluded.starts_at, "
        "expires_at=excluded.expires_at, status=excluded.status, "
        "intervals=excluded.intervals, events=excluded.events, "
        "thresholds=excluded.thresholds, "
        # Every save is a new activation, so nothing from the previous one may
        # carry over. Keeping `last_check_ts` and the old baseline is what
        # replayed history: tracking re-enabled today read every event since
        # the check it last ran days ago, and measured "since tracking
        # started" from the price it started at the FIRST time.
        "baseline=excluded.baseline, last_check_ts=NULL, "
        "next_check_ts=excluded.next_check_ts, last_error=NULL",
        (chat_id, chain, token, symbol, now, now, starts_at, expires_at,
         status, engine.encode(intervals or []), engine.encode(events or []),
         engine.encode(thresholds or {}), engine.encode(baseline),
         next_check_ts, created_by), write=True)
    return engine.scalar(
        "SELECT id FROM tracking WHERE chat_id=? AND chain=? AND token=?",
        (chat_id, chain, token))


@safe(False)
def set_status(tracking_id: int, status: str,
               next_check_ts: int | None = None) -> bool:
    """Pause, resume, stop or expire.

    `next_check_ts` is cleared for every status but active. A row that keeps a
    due timestamp while paused is a row that starts spending again the moment
    somebody widens the scheduler's query, which is the kind of leak that only
    shows up on a bill.
    """
    return engine.execute(
        "UPDATE tracking SET status=?, updated_at=?, next_check_ts=? "
        "WHERE id=?",
        (status, _now(), next_check_ts if status == ACTIVE else None,
         tracking_id), write=True)


@safe(0)
def expire_due() -> int:
    """Move every subscription past its expiry out of the scheduler.

    Returns how many, so the worker can log it and a test can assert it. The
    next_check_ts is nulled in the same statement: an expired row must not be
    one widened query away from being checked again.
    """
    now = _now()
    n = engine.affected(
        "UPDATE tracking SET status=?, next_check_ts=NULL, updated_at=? "
        "WHERE status=? AND expires_at<=?", (EXPIRED, now, ACTIVE, now))
    return n or 0


@safe(False)
def record_check(tracking_id: int, *, result: str, next_check_ts: int | None,
                 provider_calls: int = 0, events=None, reason: str | None = None,
                 chat_id=None, chain=None, token=None,
                 detail: str | None = None) -> bool:
    """Write what one check did, and schedule the next one.

    Both halves in one place because they are one fact. A check that updated
    its counters but not its next due time runs again on the following pass and
    keeps running, which turns a 6h subscription into a per-minute one.
    """
    now = _now()
    engine.execute(
        "INSERT INTO tracking_checks(tracking_id,chat_id,chain,token,ts,reason,"
        "result,events,provider_calls,detail) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (tracking_id, chat_id, chain, token, now, reason, result,
         engine.encode(events or []), provider_calls,
         (detail or "")[:400] or None), write=True)

    # Counter columns are incremented in SQL rather than read-modify-written,
    # so two workers checking the same subscription cannot lose a count.
    fired = 1 if result == "event" else 0
    quiet = 1 if result == "no_change" else 0
    failed = 1 if result == "error" else 0
    return engine.execute(
        "UPDATE tracking SET checks=checks+1, no_change=no_change+?, "
        "events_fired=events_fired+?, failures=failures+?, "
        "provider_calls=provider_calls+?, last_check_ts=?, next_check_ts=?, "
        "last_error=?, updated_at=? WHERE id=?",
        (quiet, fired, failed, provider_calls, now, next_check_ts,
         (detail or None) if result == "error" else None, now, tracking_id),
        write=True)


@safe(False)
def set_baseline(tracking_id: int, baseline: dict) -> bool:
    """The market reading a threshold is measured against.

    Stored rather than recomputed so "price moved 20%" means 20% from where it
    was when tracking started, not 20% from the last check -- six 4% steps are
    not a 20% move and must not be reported as one.
    """
    return engine.execute(
        "UPDATE tracking SET baseline=?, updated_at=? WHERE id=?",
        (engine.encode(baseline), _now(), tracking_id), write=True)


@safe(False)
def learn_symbol(tracking_id: int, symbol: str) -> bool:
    """Fill in a symbol a later market read discovered. Never overwrites.

    A subscription saved from a pasted address stores no symbol, and `due()`
    fills it from the `tokens` table -- which has no row for a mint this bot
    has never audited. Both are empty for a token somebody pasted, which is
    most of them, so a card was headed by a shortened address while the market
    reading taken on the same pass knew the ticker.

    COALESCE rather than assignment, for the reason every upsert in this
    package uses it: a later read that came back empty must not blank a good
    value somebody already has.
    """
    if not symbol:
        return False
    return engine.execute(
        "UPDATE tracking SET symbol=COALESCE(symbol,?), updated_at=? "
        "WHERE id=?", (str(symbol)[:32], _now(), tracking_id), write=True)


@safe([])
def checks(tracking_id: int, limit: int = 50) -> list[dict]:
    rows = engine.query(
        "SELECT * FROM tracking_checks WHERE tracking_id=? "
        "ORDER BY ts DESC LIMIT ?", (tracking_id, limit))
    for r in rows:
        r["events"] = engine.decode(r.get("events"))
    return rows


@safe({})
def health(hours: int = 1) -> dict:
    """What /health and the dashboard report about tracking's cost.

    The question this answers is the one the whole change was made for: is the
    bot still spending money in the background? `no_change` beside `events`
    says whether the subscriptions people set are worth their calls.
    """
    now = _now()
    since = now - hours * 3600
    by_status = {r["status"]: r["n"] for r in engine.query(
        "SELECT status, COUNT(*) n FROM tracking GROUP BY status")}
    recent = engine.one(
        "SELECT COUNT(*) n, "
        "SUM(CASE WHEN result='event' THEN 1 ELSE 0 END) events, "
        "SUM(CASE WHEN result='no_change' THEN 1 ELSE 0 END) quiet, "
        "SUM(CASE WHEN result='error' THEN 1 ELSE 0 END) failed, "
        "SUM(provider_calls) calls FROM tracking_checks WHERE ts>=?",
        (since,)) or {}
    return {
        "by_status": by_status,
        "active": by_status.get(ACTIVE, 0),
        "due_now": engine.scalar(
            "SELECT COUNT(*) n FROM tracking WHERE status=? AND expires_at>? "
            "AND next_check_ts IS NOT NULL AND next_check_ts<=?",
            (ACTIVE, now, now), default=0) or 0,
        "window_hours": hours,
        "checks": recent.get("n") or 0,
        "events_triggered": recent.get("events") or 0,
        "no_change": recent.get("quiet") or 0,
        "failed": recent.get("failed") or 0,
        "provider_calls": recent.get("calls") or 0,
    }


def _decode(row: dict | None) -> dict | None:
    if not row:
        return None
    row["intervals"] = engine.decode(row.get("intervals")) or []
    row["events"] = engine.decode(row.get("events")) or []
    row["thresholds"] = engine.decode(row.get("thresholds")) or {}
    row["baseline"] = engine.decode(row.get("baseline")) or None
    return row
