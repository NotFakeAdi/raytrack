"""Re-scan many contracts, one at a time, without spiking a provider.

Asked for with a screenshot of forty-one previously-scanned tokens: "I
want to scan them all at one time, or maybe add to queue do something
about it."

A QUEUE, NOT "ALL AT ONCE", and the difference is the whole module.
Stage 1 of a discovery run reads a token's holders from a provider;
everything after it reads rows the bot already has. Forty-one holder
reads fired together is the spray this product is built to prevent, and
the rate limit it earns is not ours alone -- DexScreener and Helius are
shared with the watcher's alert path, so a burst here costs alerts
somewhere else. One at a time, with a gap, finishes all forty-one in a
few minutes and nothing else notices.

NOTHING HERE READS A PROVIDER. This module owns the order of work; the
scan itself stays the one implementation in `wallet_discovery` that
Telegram's /scan and the dashboard button both already use.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe

#: Seconds between scans. Not a throttle on the provider -- each call has
#: its own budget -- but on the BURST: a queue that starts the next read
#: the millisecond the last one returns is forty-one back-to-back reads
#: wearing a different name.
GAP_SECONDS = 20

QUEUED, RUNNING, DONE, FAILED = "QUEUED", "RUNNING", "DONE", "FAILED"
LIVE = (QUEUED, RUNNING)


def _now() -> int:
    return int(time.time())


@safe(dict)
def enqueue(items: list, *, requested_by: str | None = None) -> dict:
    """Add contracts to the queue. Idempotent by (chain, token).

    An entry already waiting or running is LEFT ALONE rather than reset:
    pressing "queue all" twice must not send something back to the end of
    the line. One that finished or failed is re-queued, because asking
    again for a token that failed is the normal way to retry.
    """
    added, already = 0, 0
    for it in items or []:
        chain = (it.get("chain") or "").strip().lower()
        token = norm_address(chain, (it.get("token") or "").strip())
        if not chain or not token:
            continue
        row = engine.one(
            "SELECT id, state FROM discovery_queue WHERE chain=? AND token=?",
            (chain, token))
        if row and str(row.get("state")) in LIVE:
            already += 1
            continue
        engine.execute(
            "INSERT INTO discovery_queue(chain,token,symbol,state,"
            "requested_at,requested_by) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT (chain,token) DO UPDATE SET state=excluded.state, "
            "requested_at=excluded.requested_at, "
            "requested_by=excluded.requested_by, started_at=NULL, "
            "finished_at=NULL, run_id=NULL, error=NULL",
            (chain, token, it.get("symbol"), QUEUED, _now(), requested_by),
            write=True)
        added += 1
    return {"ok": True, "added": added, "already_queued": already}


@safe(None)
def claim_next() -> dict | None:
    """The oldest waiting contract, marked RUNNING. None when idle.

    Claimed with a conditional UPDATE rather than read-then-write: two
    workers would otherwise both see the same QUEUED row and scan it
    twice, which is the one bug a queue exists to prevent.
    """
    row = engine.one(
        "SELECT * FROM discovery_queue WHERE state=? "
        "ORDER BY requested_at, id LIMIT 1", (QUEUED,))
    if not row:
        return None
    took = engine.execute(
        "UPDATE discovery_queue SET state=?, started_at=? "
        "WHERE id=? AND state=?",
        (RUNNING, _now(), int(row["id"]), QUEUED), write=True)
    if took is not None and getattr(took, "rowcount", 1) == 0:
        return None                      # somebody else got it
    return {**row, "state": RUNNING}


@safe(None)
def finish(queue_id: int, *, run_id: int | None = None,
           error: str | None = None) -> None:
    """Record the outcome. A failure keeps its reason, on the row."""
    engine.execute(
        "UPDATE discovery_queue SET state=?, finished_at=?, run_id=?, "
        "error=? WHERE id=?",
        (FAILED if error else DONE, _now(), run_id, (error or None)[:300]
         if error else None, int(queue_id)), write=True)


@safe(dict)
def status(limit: int = 60, *, rows: bool = False) -> dict:
    """What is waiting, what is running, and what the last ones did.

    `rows` IS OFF BY DEFAULT. This read sixty whole queue rows on every
    poll and shipped them to a page that renders none of them -- the only
    things on screen are the counts and the ETA below. A SELECT * for a
    list nobody shows is the same waste as a panel reading a key no route
    sends, with the arrow pointing the other way.

    The parameter stays rather than the query being deleted, because the
    rows are a real answer to "which tokens are queued" and the cost is
    one SELECT whenever something asks.
    """
    counts: dict = {}
    for r in engine.query(
            "SELECT state, COUNT(*) AS n FROM discovery_queue "
            "GROUP BY state") or []:
        counts[str(r["state"])] = int(r["n"])
    waiting = counts.get(QUEUED, 0)
    out = {
        "counts": counts,
        "waiting": waiting,
        "running": counts.get(RUNNING, 0),
        # HONEST ABOUT THE WAIT. A queue that shows a count and not a
        # time leaves somebody refreshing to find out.
        "eta_seconds": waiting * GAP_SECONDS if waiting else 0,
        "gap_seconds": GAP_SECONDS,
    }
    if rows:
        out["rows"] = engine.query(
            "SELECT * FROM discovery_queue ORDER BY "
            "CASE state WHEN 'RUNNING' THEN 0 WHEN 'QUEUED' THEN 1 ELSE 2 END, "
            "requested_at, id LIMIT ?", (int(limit),)) or []
    return out


@safe(int)
def clear(state: str | None = None) -> int:
    """Drop finished entries, or everything waiting.

    A RUNNING row is never dropped: the scan is in flight and deleting
    its row would leave the worker writing an outcome nobody can read.
    """
    if state:
        engine.execute("DELETE FROM discovery_queue WHERE state=?",
                       (state,), write=True)
    else:
        engine.execute("DELETE FROM discovery_queue WHERE state IN (?,?)",
                       (DONE, FAILED), write=True)
    return int(engine.scalar("SELECT COUNT(*) AS n FROM discovery_queue",
                             default=0) or 0)
