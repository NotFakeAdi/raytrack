"""When the 24h report is owed, and whether it has actually been delivered.

Scheduling only. Nothing here knows what a report SAYS -- that is
`services/daily_report.py` -- and nothing here sends anything. This module
answers two questions and owns the answers durably:

    is a report owed to this room right now?
    has this reporting period already been delivered to it?

**The period is the idempotency key, and it is computed from the wall clock
rather than counted.** `period_start` for any instant is the most recent
REPORT_HOUR boundary before it, so two workers -- or one worker either side of
a redeploy -- derive the same integer for the same moment. The PRIMARY KEY on
(chat_id, period_start) then refuses the second insert. A counter, or a
"last sent" timestamp plus an interval, both drift: a restart at 23:59 and
another at 00:01 produce two different answers to "is it time" from the same
clock, and the second one sends a duplicate.

**Nothing is marked sent until Telegram has confirmed.** `usage.digest_due()`
is the existing once-a-day precedent and it marks the day done BEFORE the send,
so a refused message loses the digest with no trace -- the same defect the
follow-up queue was hardened against in db.py. Here the row goes
pending -> sending -> sent, a failure is recorded with its reason and a backoff,
and `recover()` returns anything a killed process left claimed.

Every function is wrapped. A store that is down must cost the report, never the
worker it runs inside.
"""
from __future__ import annotations

import time

from . import engine
from .repo import safe

PENDING, SENDING, SENT, FAILED, PERMANENT = (
    "pending", "sending", "sent", "failed", "permanent")

# How long one reporting period is. A day, and named rather than inlined so the
# tests can reason about a period without re-deriving 86400.
PERIOD_SEC = 24 * 3600

# Attempts before a period is given up on, and how long to wait between them.
# Bounded because the next period's report is more useful than the fifth
# attempt at yesterday's: a room that was unreachable for six hours wants
# today's intelligence, not a backlog.
MAX_ATTEMPTS = 4
BACKOFF_SEC = (300, 1800, 3600)

# A worker that died mid-send leaves a row claimed. Past this it is assumed dead
# and the row goes back in the queue -- long enough that a slow multi-part send
# is never stolen from itself.
STUCK_SEC = 900


def _now() -> int:
    return int(time.time())


def period_for(ts: int, hour: int) -> int:
    """The start of the reporting period containing `ts`.

    The most recent `hour:00` UTC boundary at or before `ts`. UTC, because every
    other timestamp this bot prints is UTC and a local boundary would move the
    report twice a year for reasons nobody would connect to the report.
    """
    day = ts - (ts % 86400)              # midnight UTC of ts's day
    start = day + max(0, min(23, int(hour))) * 3600
    if start > ts:
        start -= 86400                   # before today's boundary: yesterday's
    return start


def next_period(ts: int, hour: int) -> int:
    return period_for(ts, hour) + PERIOD_SEC


@safe(None)
def open_period(chat_id: int, hour: int, now: int | None = None) -> dict | None:
    """Make sure the current period exists as a row, and hand it back.

    Returns None when this period is already SENT or given up on, which is what
    makes a restart safe: the row is the memory, so a process that comes up
    thirty seconds after delivering a report finds the period closed and does
    nothing.
    """
    now = now or _now()
    start = period_for(now, hour)
    row = engine.one(
        "SELECT * FROM daily_reports WHERE chat_id=? AND period_start=?",
        (chat_id, start))
    if row:
        if row["status"] in (SENT, PERMANENT):
            return None
        return row
    engine.execute(
        "INSERT INTO daily_reports(chat_id,period_start,period_end,status,"
        "next_try_ts) VALUES(?,?,?,?,?) "
        "ON CONFLICT (chat_id, period_start) DO NOTHING",
        (chat_id, start, start + PERIOD_SEC, PENDING, now), write=True)
    return engine.one(
        "SELECT * FROM daily_reports WHERE chat_id=? AND period_start=?",
        (chat_id, start))


@safe(False)
def claim(chat_id: int, period_start: int, now: int | None = None) -> bool:
    """Take this period for sending, if nobody else holds it.

    The UPDATE carries the status it expects in its WHERE clause, so two
    workers racing produce one winner and one zero-row update rather than two
    sends. Checking and then updating would not: a report takes several seconds
    to build and both would pass the check.

    `engine.affected`, not `engine.execute` -- execute answers "did the
    statement run", which is True for an UPDATE that matched nothing, and a
    claim that cannot fail is not a claim. That distinction is the one
    `affected`'s own docstring exists for.
    """
    now = now or _now()
    return engine.affected(
        "UPDATE daily_reports SET status=?, attempts=attempts+1, "
        "last_attempt_ts=?, first_attempt_ts=COALESCE(first_attempt_ts,?) "
        "WHERE chat_id=? AND period_start=? AND status IN (?,?) "
        "AND (next_try_ts IS NULL OR next_try_ts<=?)",
        (SENDING, now, now, chat_id, period_start, PENDING, FAILED, now)) > 0


@safe(None)
def mark_sent(chat_id: int, period_start: int, *, parts: int = 1,
              tokens: int = 0, summary: dict | None = None,
              pinned_message_id: int | None = None,
              now: int | None = None) -> None:
    """Delivered, and only callable once Telegram has confirmed every part."""
    engine.execute(
        "UPDATE daily_reports SET status=?, sent_ts=?, parts=?, tokens=?, "
        "error=NULL, next_try_ts=NULL, summary=?, pinned_message_id=? "
        "WHERE chat_id=? AND period_start=?",
        (SENT, now or _now(), int(parts), int(tokens),
         engine.encode(summary or {}), pinned_message_id, chat_id, period_start),
        write=True)


@safe(None)
def last_pinned(chat_id: int, before: int) -> int | None:
    """The message pinned by this room's previous report, if there was one.

    So today's report can unpin yesterday's rather than leaving a pin behind
    every day -- Telegram keeps them all, and a group with a month of RayTrack
    pins is a group that turns the bot off.
    """
    row = engine.one(
        "SELECT pinned_message_id AS m FROM daily_reports WHERE chat_id=? "
        "AND period_start<? AND pinned_message_id IS NOT NULL "
        "ORDER BY period_start DESC LIMIT 1", (chat_id, before))
    return (row or {}).get("m")


@safe(None)
def mark_failed(chat_id: int, period_start: int, error: str,
                now: int | None = None) -> str:
    """Record why, and when to try again.

    Returns the status it landed on, so a caller can log "retrying" and
    "given up" differently -- they are different operational facts and a single
    "failed" line hides which one happened.
    """
    now = now or _now()
    row = engine.one(
        "SELECT attempts FROM daily_reports WHERE chat_id=? AND period_start=?",
        (chat_id, period_start)) or {}
    n = int(row.get("attempts") or 1)
    if n >= MAX_ATTEMPTS:
        engine.execute(
            "UPDATE daily_reports SET status=?, error=?, next_try_ts=NULL "
            "WHERE chat_id=? AND period_start=?",
            (PERMANENT, str(error)[:500], chat_id, period_start), write=True)
        return PERMANENT
    wait = BACKOFF_SEC[min(n - 1, len(BACKOFF_SEC) - 1)]
    engine.execute(
        "UPDATE daily_reports SET status=?, error=?, next_try_ts=? "
        "WHERE chat_id=? AND period_start=?",
        (FAILED, str(error)[:500], now + wait, chat_id, period_start), write=True)
    return FAILED


@safe(0)
def recover(now: int | None = None) -> int:
    """Release anything a killed process left mid-send.

    Without this a redeploy during the send leaves the row SENDING forever and
    the room silently never gets that period -- the failure mode is identical to
    a report that was delivered, which is why it needs its own pass rather than
    being left to the next attempt.
    """
    now = now or _now()
    return engine.affected(
        "UPDATE daily_reports SET status=?, next_try_ts=? WHERE status=? "
        "AND (last_attempt_ts IS NULL OR last_attempt_ts<?)",
        (FAILED, now, SENDING, now - STUCK_SEC))


@safe([])
def history(chat_id: int, limit: int = 7) -> list[dict]:
    rows = engine.query(
        "SELECT * FROM daily_reports WHERE chat_id=? ORDER BY period_start DESC "
        "LIMIT ?", (chat_id, int(limit)))
    for r in rows:
        r["summary"] = engine.decode(r.get("summary"))
    return rows


@safe({})
def state(chat_id: int, hour: int, now: int | None = None) -> dict:
    """What /dailyreport and /health report about the schedule.

    Separate from `open_period` because asking must not create: a status command
    that opened a period would make the bot send a report because somebody
    looked at whether it would.
    """
    now = now or _now()
    start = period_for(now, hour)
    cur = engine.one(
        "SELECT * FROM daily_reports WHERE chat_id=? AND period_start=?",
        (chat_id, start))
    last = engine.one(
        "SELECT period_start, sent_ts, parts, tokens FROM daily_reports "
        "WHERE chat_id=? AND status=? ORDER BY period_start DESC LIMIT 1",
        (chat_id, SENT))
    return {
        "period_start": start,
        "period_end": start + PERIOD_SEC,
        "status": (cur or {}).get("status") or "not opened",
        "attempts": (cur or {}).get("attempts") or 0,
        "error": (cur or {}).get("error"),
        "last_attempt_ts": (cur or {}).get("last_attempt_ts"),
        "last_sent_period": (last or {}).get("period_start"),
        "last_sent_ts": (last or {}).get("sent_ts"),
        "next_due_ts": start + PERIOD_SEC,
        "delivered_this_period": bool(cur and cur["status"] == SENT),
    }


@safe({})
def health() -> dict:
    """Counts for /health, so a report nobody received is visible."""
    rows = engine.query(
        "SELECT status, COUNT(*) AS n FROM daily_reports GROUP BY status")
    by = {r["status"]: r["n"] for r in rows}
    newest = engine.one(
        "SELECT MAX(sent_ts) AS t FROM daily_reports WHERE status='sent'") or {}
    return {"by_status": by, "last_sent_ts": newest.get("t")}
