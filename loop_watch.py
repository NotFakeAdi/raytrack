"""Event-loop stall watchdog: WHERE the loop was when it stopped answering.

Owner, 2026-10-21: "the web wont open" -- /health, an async route, took
248 s. Nothing on /health said the event loop was the thing stuck, let alone
on which line, so the cause had to be inferred from the code. A heartbeat
task stamps the loop every BEAT_S; a daemon thread that finds the stamp
STALL_S old samples the loop thread's stack (`sys._current_frames`) and
keeps the episode: when, how long, and the repo frames it was in. Function
names and file:line only -- never locals, arguments or anything bound.

Also kept: how many jobs waited for the default executor (`asyncio.
to_thread`) at each sample -- a loop that ticks while every executor thread
is busy stalls the same routes, and that is a different fix.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
import traceback

BEAT_S = 0.5
STALL_S = 2.0
KEEP = 12
_ROOT = os.path.dirname(os.path.abspath(__file__))

_state: dict = {"beat": None, "tid": None, "loop": None, "stalls": [],
                "count": 0, "max_s": 0.0, "since": None, "executor_max": 0}
_started = threading.Lock()


def _where(frame) -> list:
    """The stack's repo frames, innermost last, plus the innermost frame
    whatever it is (a library call the repo code is waiting in)."""
    out = []
    stack = traceback.extract_stack(frame)[-40:]
    for fs in stack:
        if fs.filename.startswith(_ROOT) and "site-packages" not in fs.filename:
            rel = os.path.relpath(fs.filename, _ROOT).replace(os.sep, "/")
            out.append(f"{rel}:{fs.lineno} {fs.name}")
    if stack and not stack[-1].filename.startswith(_ROOT):
        out.append(f"{os.path.basename(stack[-1].filename)}:{stack[-1].lineno} "
                   f"{stack[-1].name}")
    return out[-10:]


def _queued() -> int | None:
    loop = _state.get("loop")
    try:
        ex = loop._default_executor if loop is not None else None
        return ex._work_queue.qsize() if ex is not None else 0
    except Exception:                                        # noqa: BLE001
        return None


def _watch() -> None:
    episode = None
    while True:
        time.sleep(BEAT_S)
        beat, tid = _state.get("beat"), _state.get("tid")
        q = _queued()
        if q:
            _state["executor_max"] = max(_state["executor_max"], q)
        if beat is None or tid is None:
            continue
        late = time.monotonic() - beat
        if late < STALL_S:
            episode = None
            continue
        frame = sys._current_frames().get(tid)
        where = _where(frame) if frame is not None else []
        if episode is None or episode["beat"] != beat:
            episode = {"beat": beat, "at": int(time.time()), "s": 0.0,
                       "where": where, "later": None, "executor_queued": q}
            _state["count"] += 1
            _state["stalls"] = (_state["stalls"] + [episode])[-KEEP:]
        elif where and where != episode["where"] and episode["later"] is None:
            episode["later"] = where           # a long stall that moved on
        episode["s"] = round(late, 1)
        _state["max_s"] = max(_state["max_s"], episode["s"])


async def heartbeat() -> None:
    _state.update(tid=threading.get_ident(), loop=asyncio.get_running_loop(),
                  since=int(time.time()))
    while True:
        _state["beat"] = time.monotonic()
        await asyncio.sleep(BEAT_S)


def start() -> None:
    """Start the watchdog thread once; the caller schedules `heartbeat()`."""
    if _started.acquire(blocking=False):
        threading.Thread(target=_watch, name="loop-watch", daemon=True).start()


def status() -> dict:
    """/health `state.loop`: stalls of STALL_S+ since boot, the longest,
    the newest few with where the loop was."""
    beat = _state.get("beat")
    try:
        # The passes moved off the loop (`offloop.run`): which one is in a
        # thread now and for how long. In memory, like everything here.
        import offloop
        off = offloop.status()
    except Exception as e:                                   # noqa: BLE001
        off = {"error": type(e).__name__}
    return {"stall_s": STALL_S, "since": _state.get("since"),
            "offloop": off,
            "stalls": _state["count"], "max_s": _state["max_s"],
            "late_now_s": (round(time.monotonic() - beat, 1)
                           if beat is not None else None),
            "executor_queued_now": _queued(),
            "executor_queued_max": _state["executor_max"],
            "recent": [{k: v for k, v in e.items() if k != "beat"}
                       for e in _state["stalls"][-6:]][::-1]}
