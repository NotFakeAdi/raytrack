"""Synchronous store passes OFF the event loop: one at a time each, on a
small pool of their own.

Owner, 2026-10-21: the site stopped answering because synchronous store
work ran on the event loop (the loop watchdog, `loop_watch.py`). The
workers' heavy passes -- the legacy prune, retention, discovery rescoring,
co-trading, the funding reconcile, the follow-up sweep, forward returns --
were each called bare inside an `async def`, so the loop that answers the
webhook, /health and the dashboard waited out every one of them.

`run(name, fn)` runs `fn` in a thread and awaits it. Two bounds, both by
construction rather than by hoping the callers behave:

* **One at a time per name.** A pass still running -- a worker's await
  cancelled by `asyncio.wait_for` leaves its thread going -- answers the
  next call with `busy` instead of starting a second copy beside it. Two
  copies of a cursor pass would measure the same rows twice.
* **At most `MAX_THREADS` threads**, a pool of their own: a burst can only
  queue, never spawn, and it never takes the default executor's threads
  that `/scan` and the dashboard's `to_thread` calls wait on.

A thread does not make a long statement short: the store has ONE
connection under ONE lock (`data.engine._lock`, `db._lock`), and the loop
waits for that lock whoever holds it. What a thread buys is that the loop
runs between statements, so each pass moved here is made of short ones
(or is stepped: `db.prune`, `repo._pair_trades`).

LOCK ORDER (`test_owner_the_store_locks_never_wait_on_each_other`):
`engine._lock` and `db._lock` are LEAVES -- nothing is acquired while
either is held -- so a pass in a thread can only ever wait on them, never
hold one while waiting on a lock the loop holds. The gates here are taken
without blocking.
"""
from __future__ import annotations

import asyncio
import contextvars
import threading
import time
from concurrent.futures import ThreadPoolExecutor

#: Threads for the passes. Two workers call in sequence, so two run at once
#: in normal operation; the rest is room for a pass a timeout orphaned.
MAX_THREADS = 4

_pool: ThreadPoolExecutor | None = None
_guard = threading.Lock()
_gates: dict = {}
_running: dict = {}
_stats: dict = {}


def _pool_now() -> ThreadPoolExecutor:
    global _pool
    with _guard:
        if _pool is None:
            _pool = ThreadPoolExecutor(max_workers=MAX_THREADS,
                                       thread_name_prefix="offloop")
        return _pool


def _gate(name: str) -> threading.Lock:
    with _guard:
        return _gates.setdefault(name, threading.Lock())


def _stat(name: str) -> dict:
    return _stats.setdefault(name, {"runs": 0, "busy": 0, "last_s": None,
                                    "max_s": 0.0, "errors": 0})


async def run(name: str, fn, *args, busy=None, **kw):
    """`fn(*args, **kw)` in a pool thread, awaited; `busy` (returned, never
    raised) when the pass called `name` is still running."""
    gate = _gate(name)
    if not gate.acquire(blocking=False):
        _stat(name)["busy"] += 1
        return busy
    ctx = contextvars.copy_context()

    def job():
        t0 = time.monotonic()
        _running[name] = time.time()
        try:
            return ctx.run(fn, *args, **kw)
        except BaseException:
            _stat(name)["errors"] += 1
            raise
        finally:
            took = round(time.monotonic() - t0, 3)
            s = _stat(name)
            s["runs"] += 1
            s["last_s"] = took
            s["max_s"] = max(s["max_s"], took)
            _running.pop(name, None)
            gate.release()

    try:
        cfut = _pool_now().submit(job)
    except BaseException:
        gate.release()
        raise
    # Cancelled before a thread picked it up (the awaiting pass was
    # cancelled while the pool was full): `job` never runs, so its
    # `finally` never lets the gate go -- this does, or the name would
    # answer `busy` for the life of the process.
    cfut.add_done_callback(lambda f: gate.release() if f.cancelled() else None)
    return await asyncio.wrap_future(cfut)


def status() -> dict:
    """/health `state.loop.offloop`: what is running now and for how long,
    and per pass its runs, the calls it answered `busy`, its last and
    longest time. In memory only -- nothing here reads the store."""
    now = time.time()
    return {"threads": MAX_THREADS,
            "running": {k: round(now - v, 1) for k, v in list(_running.items())},
            "passes": {k: dict(v) for k, v in list(_stats.items())}}
