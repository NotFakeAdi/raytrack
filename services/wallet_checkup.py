"""RECENT CHECKUP: what one wallet did since it was last checked.

The owner's master prompt (2026-10-14), section 9: every wallet page offers
"Run Recent Checkup". It reads what is NEW on the chain since the wallet's
last checkup and says, from the one ledger: the period checked, new trades
(buys / sells), positions opened / added to / reduced / closed, the change
in realised P&L, the unrealised change when it is reliable, the recent-form
records (7D / 30D / 90D -- the Good list's own rule), the last activity,
and what could not be read and why.

HOW IT READS (no second history reader, no second Helius client):
  * the backfill's own pass, `wallet_backfill.run`, bounded to
    CHECKUP_PAGES. A finished read (COMPLETE, or a stopped PARTIAL) gets
    the tracked refresh's NEWEST-PAGES pass (`refresh=True`): it stops at
    the newest transaction an earlier read stored -- `_solana_pages` cuts
    the parse there, so a wallet with nothing new costs the signatures call
    alone -- and moves that mark only when it met it, so a gap is never
    claimed read. A read still waiting in the queue gets its own next
    bounded pass now; a wallet never read gets its first one (the BASELINE).
  * that mark (`wallet_backfills.newest_ref`) is what the next read stops
    at. The checkup's own checkpoint (`wallet_checkups`: when it read
    `read_ts`, the newest trade time, that signature, the newest trade id,
    the ledger snapshot) is what the next checkup's period and money diff
    are measured from.
  * a person pressed the button, so it runs at once (an investigation, like
    /walletcheck's inline read) -- never through the queue: ONE at a time
    across every wallet (MAX_RUNNING), one per wallet per COOLDOWN_S,
    CHECKUP_PAGES pages each, and at most CHECKUP_PAGES_PER_HOUR Helius
    pages an hour for all of them (the review: refresh pages are in neither
    the background hour nor the tracked refresh's cap, so nothing else
    bounded them).

WHAT IT NEVER DOES: add or remove Good-wallets membership. The verdict is
re-assessed over the new evidence with `refresh_verdicts(defer_roster=True)`
-- stored with no evidence mark, so the next ordinary pass still owes it
its `observe` -- and the result says "now meets the Good rule -- the roster
pass decides" or "no longer meets the Good rule -- membership unchanged".
It also never runs through the worker (whose `_verdict_after` would update
the roster).

HONEST STATES (`_fetch`, then `analyse`):
  * COMPLETE -- the read met the last read's mark, or -- starting at the
    NEWEST transaction (`last_run.from_top`) with nothing failing -- read
    back past the mark's time or past the last checkup's read (with no
    mark, to the wallet's start) AND no pass since the last checkpoint
    left an unread gap (`detail.unread_gaps`). Moves the checkpoint and
    `ok_at`. A pass that paged OLDER from the stored cursor (Etherscan /
    Alchemy before a read reached its start) read nothing new, whatever
    times it reached.
  * PARTIAL -- pages ran out, a provider failed part way, older history
    only, or a gap. A later read is promised only when one is scheduled. Keeps
    the checkpoint, except a FIRST checkup's (a BASELINE the next one is
    measured from) and one past an unread gap no later read will cover (or
    every later checkup would name the same hole for ever): both say so.
  * BLOCKED -- no provider can read the chain, the Helius allowance is
    exhausted (`audit/helius_quota`, said with its env var name and checked
    BEFORE any call so the one probe is not spent asking; also while
    another provider is usable if the mark is Helius's -- it could only
    page from the top and never meet it), or the checkups' own hour is
    spent. BUSY -- the worker is reading the wallet. FAILED -- the read
    raised. All keep the checkpoint and still summarise what the store
    already holds, under a line saying the chain was NOT read: a blocked
    checkup never reads as "nothing new".

WHAT IT REMEMBERS NOBODY READ (`wallet_checkups.stretches`, the fifth
review). A REFRESH that runs out short of the mark leaves NO gap in the
backfill row (its mark stays, so `full_history` cannot know); the checkup
that moves its checkpoint past that stretch (a BASELINE, or REBASED) said
"transactions between X and Y were not read" ONCE, and the next checkup
read back past the new checkpoint and called the history whole -- "First
bought" over a stretch nobody read. So the checkup keeps it on its own row
(`fetch["stretch"]` -> `analyse`), and every later checkup carries it: the
history line names it, `full` is False ("First buy on record"). It goes
ONLY when a checkup's OWN read covers it (`fetch["read_down_to"]`): a pass
that MET the mark read every transaction from the newest down to THAT mark
-- never its oldest time, which after the mark is older history from the
cursor (the round-4 backfill fix erased a gap that way) -- or a refresh
from the newest that never met it (a refresh never turns older) and went
back past the stretch. Inside the age bound only. Nothing else clears one:
a later worker read the checkup cannot verify leaves it named (claiming
less than was read, never more).
"""
from __future__ import annotations

import asyncio
import os
import threading
import time

from data import engine, repo
from data.models import norm_address

#: Pages (100 transactions each) one checkup may read: the dormant and
#: promising readers' pass size. `run` caps it at BACKFILL_MAX_PAGES too.
CHECKUP_PAGES = 5
#: One press per wallet per this many seconds (from the last start).
COOLDOWN_S = 60
#: Checkups reading at once, across every wallet. ONE (the review, item
#: 13): two 5-page reads beside the deliberately serial backfill worker
#: were two more Helius readers nobody had sized.
MAX_RUNNING = 1
#: Helius pages every checkup together may read in one hour (signatures
#: plus the parse of what is new; a wallet with nothing new costs the
#: signatures call, counted as a page all the same). Six full checkups.
#: CHECKUP_PAGES_PER_HOUR overrides; 0 switches their Helius reads off.
CHECKUP_PAGES_PER_HOUR = 30
#: How long a checkup waits for the backfill worker's own read of the SAME
#: wallet to finish before it says so and leaves the chain alone.
RUNNING_WAIT_S = 90.0
WAIT_STEP_S = 2.0
#: The recent-form windows it reports -- the wallet page's Windows rows.
FORM_WINDOWS = ("7d", "30d", "90d")
#: Tokens named per position kind (the rest are counted).
LIST_MAX = 6
#: Unread stretches one wallet's checkup row keeps. Past it the two oldest
#: are MERGED into one ("some transactions between"), never dropped:
#: dropping one would call a stretch nobody read whole history.
STRETCHES_KEPT = 5
#: Stretches named on the history line (the rest are counted).
STRETCHES_NAMED = 2
#: The backfill row's priority when a checkup is a wallet's first read;
#: its reason is `wallet_backfill.CHECKUP_REASON`, which words its resume.
CHECKUP_PRIORITY = 5

RUNNING, COMPLETE, PARTIAL, BLOCKED, FAILED, BUSY = (
    "RUNNING", "COMPLETE", "PARTIAL", "BLOCKED", "FAILED", "BUSY")
#: Read-time only: the stored row says RUNNING and no checkup of this
#: process is -- a restart cut it off.
INTERRUPTED = "INTERRUPTED"
NEVER = "NEVER"

#: The fetch's own states.
F_OK, F_PARTIAL, F_BLOCKED, F_FAILED, F_BUSY = (
    "OK", "PARTIAL", "BLOCKED", "FAILED", "BUSY")

#: Tests capture the coroutine here instead of scheduling it.
SPAWN = None
_TASKS: set = set()
_RUNNING: dict = {}          # (chain, wallet) -> started_at
_PAGES: list = []            # (ts, Helius pages) a checkup read, last hour
_lock = threading.Lock()


def _now() -> int:
    return int(time.time())


def _ident(chain: str, wallet: str) -> tuple[str, str]:
    ch = (chain or "").strip().lower()
    return ch, norm_address(ch, (wallet or "").strip())


def _utc(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(int(ts)))
    except (TypeError, ValueError, OverflowError):
        return "an unknown time"


def reset_for_tests() -> None:
    with _lock:
        _RUNNING.clear()
        _PAGES.clear()


def pages_per_hour() -> int:
    try:
        return max(0, int(os.environ.get("CHECKUP_PAGES_PER_HOUR")
                          or CHECKUP_PAGES_PER_HOUR))
    except ValueError:
        return CHECKUP_PAGES_PER_HOUR


def _pages_room(now: int | None = None) -> tuple[int, int, int | None]:
    """(pages left this hour, pages used, when the oldest use leaves it)."""
    t = int(now or _now())
    with _lock:
        _PAGES[:] = [(ts, n) for ts, n in _PAGES if t - ts < 3600]
        used = sum(n for _, n in _PAGES)
        free_at = min((ts for ts, _ in _PAGES), default=None)
    return (max(0, pages_per_hour() - used), used,
            None if free_at is None else int(free_at) + 3600)


def _cap_why(used: int, free_at: int | None) -> str:
    cap = pages_per_hour()
    return (f"checkups read {used} Helius page{'s' if used != 1 else ''} in "
            f"the last hour (at most {cap}, CHECKUP_PAGES_PER_HOUR)"
            + (f"; the next is allowed from {_utc(free_at)}" if free_at
               else ""))


def rules() -> dict:
    """The constants the page's words name -- never typed in the TSX."""
    return {"pages": CHECKUP_PAGES, "cooldown_s": COOLDOWN_S,
            "max_running": MAX_RUNNING, "pages_per_hour": pages_per_hour(),
            "windows": list(FORM_WINDOWS)}


# ------------------------------------------------------------------ store --

def _stored(chain: str, wallet: str) -> dict | None:
    row = engine.one("SELECT * FROM wallet_checkups WHERE chain=? AND "
                     "wallet=?", (chain, wallet))
    if not row:
        return None
    out = dict(row)
    out["result"] = engine.decode(row.get("result"))
    out["snapshot"] = engine.decode(row.get("snapshot"))
    out["stretches"] = [s for s in (engine.decode(row.get("stretches"))
                                    or []) if isinstance(s, dict)]
    return out


def status(chain: str, wallet: str, now: int | None = None) -> dict:
    """The page's read: the latest checkup (whatever its state), where a
    running one is, when the last COMPLETE one was and where the next one
    starts (`checkpoint_at`). Stored reads only."""
    ch, addr = _ident(chain, wallet)
    t = int(now or _now())
    with _lock:
        running = (ch, addr) in _RUNNING
    try:
        row = _stored(ch, addr)
    except Exception as e:                                   # noqa: BLE001
        return {"ok": False, "chain": ch, "wallet": addr, "running": running,
                "why": f"the checkup record could not be read "
                       f"({type(e).__name__})", "rules": rules()}
    if not row:
        return {"ok": True, "chain": ch, "wallet": addr, "state": NEVER,
                "running": running, "stage": None, "result": None,
                "last_ok_at": None, "checkpoint_at": None,
                "next_allowed_at": None, "rules": rules()}
    state = row.get("state")
    why = None
    if state == RUNNING and not running:
        state = INTERRUPTED
        why = ("the checkup was cut off before it finished (the process "
               "restarted); its checkpoint is unchanged -- run it again")
    started = int(row.get("started_at") or 0)
    nxt = started + COOLDOWN_S
    return {"ok": True, "chain": ch, "wallet": addr, "state": state,
            "why": why, "running": running,
            "stage": row.get("stage") if running else None,
            "started_at": started or None,
            "finished_at": row.get("finished_at"),
            "last_ok_at": row.get("ok_at"),
            "checkpoint_at": row.get("read_ts"), "runs": row.get("runs"),
            "result": row.get("result"),
            "next_allowed_at": nxt if started and t < nxt else None,
            "rules": rules()}


# ------------------------------------------------------------------ start --

def start(chain: str, wallet: str, now: int | None = None) -> dict:
    """One press. Answers at once; the checkup runs in the background.
    {"ok": False, "code": 400 | 409 | 429, "why"} when it cannot start."""
    from services import wallet_backfill as bf
    ch, addr = _ident(chain, wallet)
    if ch not in bf.CHAINS:
        return {"ok": False, "code": 400,
                "why": f"{chain or 'that'} is not a supported chain"}
    if not addr:
        return {"ok": False, "code": 400, "why": "no wallet address"}
    t = int(now or _now())
    key = (ch, addr)
    # Solana's reads are Helius pages: the checkups' own hour. Read before
    # the lock (`_pages_room` takes it), decided after "already running".
    room, used, free_at = _pages_room(t) if ch == "solana" else (1, 0, None)
    with _lock:
        if key in _RUNNING:
            return {"ok": True, "state": RUNNING, "already": True,
                    "chain": ch, "wallet": addr, "started_at": _RUNNING[key]}
        # 0 switches only the Helius READS off (the constant): the press
        # still runs and summarises the store, BLOCKED with that why.
        if room <= 0 and pages_per_hour():
            return {"ok": False, "code": 429, "state": "HOURLY_CAP",
                    "next_allowed_at": free_at,
                    "why": _cap_why(used, free_at)}
        if len(_RUNNING) >= MAX_RUNNING:
            return {"ok": False, "code": 409, "state": "BUSY",
                    "why": (f"another wallet's checkup is reading (at most "
                            f"{MAX_RUNNING} at once); try again when it "
                            "finishes")}
        row = _stored(ch, addr)
        started = int((row or {}).get("started_at") or 0)
        if started and t - started < COOLDOWN_S:
            left = started + COOLDOWN_S - t
            return {"ok": False, "code": 429, "state": "COOLDOWN",
                    "next_allowed_at": started + COOLDOWN_S,
                    "why": (f"this wallet was checked {t - started}s ago; "
                            f"the next checkup is allowed in {left}s (one "
                            f"per {COOLDOWN_S}s)")}
        _RUNNING[key] = t
    try:
        if not repo.checkup_begin(ch, addr, t):
            raise RuntimeError("the store would not record the checkup")
        spawn(_work(ch, addr, t))
    except Exception:
        with _lock:
            _RUNNING.pop(key, None)
        raise
    return {"ok": True, "state": RUNNING, "chain": ch, "wallet": addr,
            "started_at": t, "stage": "starting"}


def spawn(coro):
    """Run the checkup on the loop. Held until done: the loop keeps only a
    weak reference, and a checkup collected half way reads RUNNING for
    ever (the page would then say INTERRUPTED)."""
    if SPAWN is not None:
        return SPAWN(coro)
    task = asyncio.ensure_future(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


def _err(e: BaseException, cap: int = 160) -> str:
    """An exception as the page may print it: redacted, like every other
    service's (`watch_service`, `query_service`) -- a provider error can
    carry a key in a URL."""
    from audit.redact import redact
    return f"{type(e).__name__}: {redact(e)[:cap]}"


async def _work(chain: str, wallet: str, t: int) -> None:
    try:
        await _checkup(chain, wallet, t)
    except Exception as e:                                   # noqa: BLE001
        print("[checkup]", _err(e))
        now = _now()
        await asyncio.to_thread(
            repo.checkup_finish, chain, wallet, FAILED, now,
            {"state": FAILED, "started_at": t, "finished_at": now,
             "why": f"the checkup stopped: {_err(e)}",
             "checkpoint": "kept", "checkpoint_kept": True})
    finally:
        with _lock:
            _RUNNING.pop((chain, wallet), None)


# ------------------------------------------------------------------ fetch --

def _gap_line(g: dict) -> str:
    from services import wallet_backfill as bf
    return bf.gap_line(g)


def _gap_key(g: dict) -> list:
    return [int(g.get("after_ts") or 0), int(g.get("before_ts") or 0),
            int(g.get("at") or 0)]


def _bounded(stretches: list) -> list:
    """The checkup's unread stretches, oldest first, at most
    STRETCHES_KEPT: past it the two oldest become ONE spanning both
    (`merged`) -- a span that says less was read than was, never more."""
    out = sorted((dict(s) for s in stretches if isinstance(s, dict)),
                 key=lambda s: int(s.get("after_ts") or 0))
    while len(out) > STRETCHES_KEPT:
        a, b = out[0], out[1]
        out[:2] = [{**b, "after_ts": int(a.get("after_ts") or 0),
                    "before_ts": max(int(a.get("before_ts") or 0),
                                     int(b.get("before_ts") or 0)),
                    "merged": True, "cut_by": None}]
    return out


def _stretch_span(s: dict) -> str:
    return (("some transactions" if s.get("merged") else "transactions")
            + f" between {_utc(s.get('after_ts'))} and "
            f"{_utc(s.get('before_ts'))}")


def _stretches_said(why: str | None, stretches: list) -> str:
    """The history line naming the checkups' own unread stretches (the
    describer already COUNTS them: they ride its gaps)."""
    if not stretches:
        return why or ""
    named = "; ".join(_stretch_span(s) for s in stretches[:STRETCHES_NAMED])
    more = len(stretches) - STRETCHES_NAMED
    return ((why or "history") + "; a checkup's read did not reach " + named
            + (f" (and {more} more)" if more > 0 else ""))


def _off_why() -> str:
    return ("checkups' Helius reads are switched off "
            "(CHECKUP_PAGES_PER_HOUR=0), so the chain was not read")


async def _fetch(chain: str, wallet: str, t: int,
                 read_point: int | None = None,
                 had_checkup: bool = False,
                 gaps_seen: list | None = None) -> dict:
    """Read what is new on the chain through the backfill's own pass.
    `read_point` is when the last checkpoint read the chain (None: none);
    `had_checkup` whether an earlier checkup left one; `gaps_seen` the
    unread gaps that checkpoint's checkup already weighed (`_gap_key`).
    Never raises: every way it can stop is a state with its why."""
    from audit import helius_quota as HQ
    from providers import registry
    from services import wallet_backfill as bf
    out = {"state": None, "mode": None, "provider": None, "pages": 0,
           "seen": 0, "trades": 0, "caught_up": None, "first_read": False,
           "why": None, "quota": False, "retry_at": None, "failures": [],
           "gaps": [], "rebase": False, "read_from_ts": None,
           "read_to_ts": None, "full": False, "reached_start": False,
           "newest_ref": None, "newest_ts": None, "gaps_seen": [],
           "budget": None, "capped": False, "from_top": None,
           "read_down_to": None, "stretch": None}
    try:
        plan = registry.plan(chain, "history") or []
    except Exception as e:                                   # noqa: BLE001
        return {**out, "state": F_FAILED,
                "why": f"the provider plan could not be read "
                       f"({type(e).__name__})"}
    usable = [p for p in plan if p.get("usable")]
    if not usable:
        names = "; ".join(f"{p.get('provider')}: "
                          f"{p.get('why') or 'unavailable'}"
                          for p in plan) or "none configured"
        return {**out, "state": F_BLOCKED,
                "why": f"no provider can read {chain}'s history on this "
                       f"plan ({names})"}
    row = bf.get(chain, wallet)
    budget = CHECKUP_PAGES
    hkey = HQ.BACKFILL if HQ.dedicated() else HQ.ALERT
    if any(p.get("provider") == "helius" for p in usable):
        # Asked BEFORE any call, and without using up the one probe: a key
        # whose allowance is spent is skipped without a request anyway, so
        # starting a read would only print "nothing new".
        others = [p.get("provider") for p in usable
                  if p.get("provider") != "helius"]
        # The mark is Helius's: another provider pages from the top without
        # it and never catches up -- up to five of Zerion's 300 calls a day
        # per press, always PARTIAL, and no retry time shown (the review,
        # item 12). So it waits for Helius like the backfill does.
        mine = (engine.decode((row or {}).get("detail")) or {}).get(
            "provider")
        helius_mark = bool(row and row.get("newest_ref") and mine == "helius")
        # The whole RING, never the one key (2026-10-24: the dedicated key
        # spent, three HELIUS_API_KEYS answering, and every checkup came
        # back BLOCKED without asking -- `scan_outcome.helius_block`'s
        # pool rule, which this sibling missed).
        from providers import solana_history as SH
        if HQ.all_blocked(SH._key()) and (not others or helius_mark):
            why = HQ.reason(hkey)
            if others:
                why += (f"; {', '.join(others)} cannot read on from the "
                        "mark Helius stored, so the checkup waits for it")
            return {**out, "state": F_BLOCKED, "quota": True, "why": why,
                    "retry_at": HQ.next_probe_at(hkey)}
        room, used, free_at = _pages_room()
        if room <= 0:
            if not pages_per_hour():
                # Switched off: the checkup still runs, from the store
                # alone (`start` lets it through), and says so.
                return {**out, "state": F_BLOCKED, "why": _off_why()}
            return {**out, "state": F_BLOCKED, "why": _cap_why(used, free_at),
                    "retry_at": free_at}
        budget = min(budget, room)
    # Cut by the hour's cap, not by the wallet: a read that stops there must
    # never be worded as "more happened since than one checkup reads".
    out.update(budget=budget, capped=budget < CHECKUP_PAGES)

    waited = 0.0
    while (row and row.get("state") == bf.RUNNING
           and int(row.get("started_ts") or 0) > bf._now() - bf.STALE_RUNNING
           and waited < RUNNING_WAIT_S):
        await asyncio.sleep(WAIT_STEP_S)
        waited += WAIT_STEP_S
        row = bf.get(chain, wallet)
    if (row and row.get("state") == bf.RUNNING
            and int(row.get("started_ts") or 0) > bf._now() - bf.STALE_RUNNING):
        return {**out, "state": F_BUSY,
                "why": ("the backfill worker is reading this wallet's "
                        "history right now; the checkup did not read it a "
                        "second time -- run it again when that read lands")}

    first = not row or not row.get("newest_ref")
    stopped = bool(row) and (
        row.get("state") == bf.COMPLETE
        or (row.get("state") == bf.PARTIAL and not row.get("next_run_ts")))
    # The newest-pages pass needs a mark to stop at. An EVM read that never
    # reached its start pages from the stored cursor instead (Etherscan /
    # Alchemy read "new" only after a complete read), so it gets the
    # ordinary bounded pass.
    refresh = bool(row and row.get("newest_ref") and stopped
                   and (chain == "solana" or row.get("reached_start")))
    out.update(mode="refresh" if refresh else "first_read" if first
               else "next_pass", first_read=first)
    # The mark this pass must meet, and whose it is: a provider compares
    # only against its own (`run` hands another's mark to nobody).
    mark_ts = (row or {}).get("newest_ts")
    mark_by = (engine.decode((row or {}).get("detail")) or {}).get(
        "provider")
    t_run = bf._now()
    try:
        if not row:
            bf.request(chain, wallet, priority=CHECKUP_PRIORITY,
                       reason=bf.CHECKUP_REASON, force=True)
        elif row.get("state") == bf.COMPLETE:
            # `run` claims only a row with work to do; the tracked refresh
            # re-queues a finished one the same way. Its own priority, no
            # reason and no requester: the row keeps what it had (`request`
            # only ever lowers a priority, so asking higher would promote
            # the wallet for good). No await between this and `run`'s claim,
            # so the worker cannot take it in between.
            bf.request(chain, wallet, priority=int(row.get("priority") or 5),
                       force=True)
        st = await bf.run(chain, wallet, pages=budget, refresh=refresh)
    except Exception as e:                                   # noqa: BLE001
        # `_claim` set RUNNING: put it back, the way the worker does (the
        # review, item 11), or the wallet reads "being read" for 15 min.
        await asyncio.to_thread(bf.crashed, chain, wallet, e, refresh=refresh)
        return {**out, "state": F_FAILED,
                "why": f"the history read stopped: {_err(e, 120)}"}
    detail = st.get("detail") or {}
    r = (detail.get("refresh") if refresh else detail.get("last_run")) or {}
    if st.get("state") == bf.RUNNING or int(r.get("at") or 0) < t_run:
        # `run` did not claim the row (another read holds it) and answered
        # with the row as it was: the PREVIOUS pass's figures, which must
        # never be read as this checkup's (the review, item 10).
        return {**out, "state": F_BUSY,
                "why": ("another read of this wallet's history claimed it "
                        "first; the checkup did not read it a second time "
                        "-- run it again when that read lands")}
    tried = detail.get("tried") or []
    out["failures"] = [{"provider": x.get("provider"), "state": x.get("state"),
                        "why": x.get("why")} for x in tried
                       if x.get("state") not in ("ok", "skipped",
                                                 "unavailable")][:5]
    failures = out["failures"]
    # Whatever failed in THIS pass, refresh or not (the review, item 5: a
    # normal pass named its error only when the whole read FAILED, so a
    # read cut after page 1 was worded as a fact about the wallet).
    err = (r.get("error") if refresh else None) or (
        (st.get("error") or failures[0].get("why")) if failures else None)
    pages = int(r.get("pages") or 0)
    out.update(provider=st.get("provider"), pages=pages,
               seen=int(r.get("seen") or 0), trades=int(r.get("trades") or 0),
               caught_up=bool(r.get("caught_up")),
               read_from_ts=r.get("oldest_ts"), read_to_ts=r.get("newest_ts"),
               full=bf.full_history(st),
               reached_start=bool(st.get("reached_start")),
               newest_ref=st.get("newest_ref"), newest_ts=st.get("newest_ts"),
               from_top=bool(r.get("from_top")))
    if pages and st.get("provider") == "helius":
        with _lock:
            _PAGES.append((_now(), pages))
    # A quota trip part way through is named too, with when the key is
    # asked again -- not only when no page was read.
    if HQ.REASON in str(err or "") or any(
            HQ.REASON in str(x.get("why") or "") for x in tried):
        out.update(quota=True, retry_at=HQ.next_probe_at(hkey))
    if err and not pages:
        if out["quota"]:
            return {**out, "state": F_BLOCKED, "why": HQ.reason(hkey)}
        return {**out, "state": F_FAILED, "why": str(err)[:200]}
    if st.get("state") not in (bf.COMPLETE, bf.PARTIAL) and not pages:
        return {**out, "state": F_FAILED,
                "why": str(st.get("why") or st.get("error")
                           or "the history read did not run")[:200]}
    # Gaps a pass left SINCE the last checkpoint (this checkup's own
    # included): a stretch nothing will ever read -- the next pass meets the
    # moved mark and turns to older history (the review, item 2). Never one
    # the checkpoint's checkup already weighed: its OWN pass's gap is
    # stamped after that checkup's start (`read_ts`), so a time filter
    # alone kept it inside the next period and the next checkup over a
    # whole period named the same hole again (the second review). Told
    # apart by identity, not by a second's clock.
    since = int(read_point or t)
    every = bf.unread_gaps({"detail": detail})
    seen = {tuple(k) for k in (gaps_seen or []) if isinstance(k, list)}
    gaps = [g for g in every if int(g.get("at") or 0) >= since
            and tuple(_gap_key(g)) not in seen]
    out["gaps"] = gaps
    # Every gap this checkup weighed: the checkpoint keeps them.
    out["gaps_seen"] = [_gap_key(g) for g in every]
    frm = out["read_from_ts"]
    # ONLY A READ FROM THE TOP SAYS WHAT IS NEW (the third review). A pass
    # that started at the newest transaction and read on, page after page,
    # with nothing failing, has read every transaction back to its oldest
    # one. Etherscan and Alchemy page OLDER from the stored cursor until a
    # read reached its start: that pass's oldest time is always before the
    # mark, and "read back past the mark" made an Ethereum checkup COMPLETE
    # over two new trades it never read -- moving the checkpoint past them.
    clean = bool(out["from_top"] and frm and not failures)
    # Read back past where the last checkpoint read the chain: the whole
    # period since it, whatever the mark says. A mark another provider
    # wrote is never met (`run` compares a provider only against its own)
    # and a Helius refresh never moves it, so comparing with that frozen
    # time alone kept EVERY later checkup PARTIAL once the wallet had more
    # since the mark than one checkup's pages (the third review).
    reached_back = bool(clean and had_checkup and read_point
                        and int(frm) <= read_point)
    # Read back to the mark's own time: every transaction since it was
    # read, met or not (the second review: another provider's mark).
    reached_mark = bool(clean and not first and mark_ts
                        and int(frm) <= int(mark_ts))
    met = bool(out["caught_up"] or reached_mark)
    if first:
        # No mark. With no earlier checkup it covers "the whole record" only
        # by reading from the top to the wallet's start with nothing
        # failing; after one (`reopen_dormant` cleared the mark), only by
        # reaching back past where that checkup read -- the old `first or
        # caught_up` called it COMPLETE either way.
        covered = reached_back or bool(
            out["from_top"] and not failures and out["reached_start"])
    else:
        # Met the mark. After a re-walk began since the last checkpoint,
        # the mark is the RE-WALK's top: what lies below it down to that
        # checkpoint is read only once the walk (or this pass, continuing
        # from its cursor) has got there.
        reopened = int((detail.get("reopened") or {}).get("at") or 0)
        walk_done = st.get("state") == bf.COMPLETE or (
            st.get("state") == bf.PARTIAL and not st.get("next_run_ts"))
        covered = reached_back or (met and (
            not (had_checkup and read_point and reopened >= read_point)
            or walk_done))
    # Where a whole period would have been: the newer of the mark and the
    # last checkpoint's read.
    edge = max([int(x) for x in (mark_ts, read_point if had_checkup else None)
                if x] or [0]) or None
    # WHAT THIS PASS READ WITHOUT A BREAK FROM THE NEWEST TRANSACTION DOWN:
    # the one evidence that clears a stretch the checkups recorded (the
    # module docstring). A pass that MET the mark read down to THAT mark --
    # never to its oldest time: after meeting it a resume turns to OLDER
    # history from the cursor in the same pass, and the round-4 backfill
    # fix, clearing by the oldest time, erased a gap nothing read (the
    # fifth review). A refresh never turns older (`run` stops it at the
    # mark), so one that did not meet it read down to its oldest. Nothing
    # failing, and never below the age bound (`run` drops what is older).
    down = None
    if out["from_top"] and pages and not failures and not err:
        if out["caught_up"] and mark_ts:
            down = int(mark_ts)
        elif refresh and frm:
            down = int(frm)
        bound = bf._bound_for(row, bf._now())
        if down is not None and bound is not None:
            down = max(down, int(bound))
    out["read_down_to"] = down
    # THE STRETCH A REFRESH SHORT OF THE MARK DID NOT READ (the fourth
    # review's medium, fixed here in the fifth). `run` puts the mark back
    # and records nothing, so unless the checkup keeps it (`analyse`, when
    # its checkpoint moves past it) the next checkup reads back past the
    # new checkpoint and calls the history whole: "First bought" over
    # transactions nobody read. Up to its oldest time, or -- nothing read
    # from the newest -- up to this checkup's start.
    stretch = None
    if refresh and not met and edge:
        lo = int(frm) if (out["from_top"] and frm) else int(t)
        if lo > edge:
            from audit.redact import redact
            stretch = {"after_ts": int(edge), "before_ts": lo, "at": int(t),
                       "provider": st.get("provider") or mark_by,
                       "cut_by": redact(str(err))[:120] if err else None}
    out["stretch"] = stretch
    stretch_said = (f"; {_stretch_span(stretch)} were not read" if stretch
                    else "")
    if gaps:
        return {**out, "state": F_PARTIAL, "rebase": True,
                "why": _gap_line(gaps[0]) + stretch_said}
    if covered:
        return {**out, "state": F_OK}
    n_pages = f"{pages} page{'s' if pages != 1 else ''}"
    # The hour's cap cut the read (`budget` under CHECKUP_PAGES) and it used
    # all of it: the cap stopped it, not how much the wallet did.
    cut = bool(out["capped"] and pages >= int(budget))
    cap_words = (f"the checkups' hourly Helius allowance "
                 f"(CHECKUP_PAGES_PER_HOUR, {pages_per_hour()}) cut it to "
                 f"{n_pages}")
    read_by = st.get("provider")
    # A later read is promised only when one is SCHEDULED (the row resumes).
    # A checkup's refresh leaves a finished read finished, and the next
    # checkup starts from the newest transaction again: "the rest is left
    # for the next read" was a read nothing would ever make (the third
    # review).
    later = bool(st.get("next_run_ts"))
    unread = ("; the rest is left for the next read" if later else
              (f"; transactions between {_utc(edge)} and {_utc(frm)} were not "
               "read" if edge and frm else "; the rest was not read"))
    if err:
        why = str(err)[:200] + stretch_said
    elif not out["from_top"] and pages:
        why = (f"{read_by or 'the provider'} continued this wallet's older "
               "history from where its last read stopped"
               + (f" (back to {_utc(frm)})" if frm else "")
               + " instead of reading from the newest transaction"
               + (" -- it reads what is new only once the history read has "
                  "reached the wallet's first transaction"
                  if chain != "solana" else "")
               + (f", so nothing after {_utc(mark_ts)} was read" if mark_ts
                  else ", so nothing new was read"))
    elif had_checkup and (first or met):
        why = ("read back to " + _utc(out["read_from_ts"]) + " only; the "
               "stretch from there to the last checkup's read "
               + ("is left for the next read" if later else "was not read")
               + (f" ({cap_words})" if cut else ""))
    elif first and not out["seen"]:
        why = ("the provider returned no transactions, so the wallet's "
               "first transaction is not confirmed")
    elif first:
        why = (f"read {n_pages} ({out['seen']} transactions) without "
               "reaching its first transaction"
               + (f" ({cap_words})" if cut else "")
               + ("; older history is left for the next read" if later
                  else "; older history was not read"))
    else:
        short_of = ("the newest transaction the last read stored"
                    + (f" or the last checkup's read ({_utc(read_point)})"
                       if had_checkup and read_point else ""))
        if mark_by and read_by and mark_by != read_by:
            why = (f"the newest transaction the last read stored "
                   f"({_utc(mark_ts)}) was read by {mark_by}, and {read_by} "
                   "cannot read on from another provider's mark; this read "
                   f"went back to {_utc(frm)} ({n_pages}) without reaching "
                   "that time"
                   + (f" or the last checkup's read ({_utc(read_point)})"
                      if had_checkup and read_point else "")
                   + (f" ({cap_words})" if cut else ""))
        elif cut:
            why = (f"read {n_pages} ({out['seen']} transactions) without "
                   f"reaching {short_of}: {cap_words}")
        else:
            why = (f"read {n_pages} ({out['seen']} transactions) without "
                   f"reaching {short_of}: more happened since than one "
                   "checkup reads")
        why += unread
    return {**out, "state": F_PARTIAL, "why": why}


# --------------------------------------------------------------- analysis --

def _rec(r: dict | None) -> dict:
    r = r or {}
    return {"state": r.get("state"), "win_rate": r.get("win_rate"),
            "graded": r.get("graded"), "winning": r.get("winning"),
            "realised_usd": r.get("realised_usd"),
            "why": str(r.get("why") or "")[:160]}


def snapshot(chain: str, wallet: str) -> tuple[dict, dict]:
    """(compact figures, book) from the ONE ledger, read the way the wallet
    page reads it (`book_for`, `coverage_for`, `horizons`, `records_from`)
    so a checkup never prints a number the page would not. Raises when the
    ledger could not be read: a failed read is not an empty wallet."""
    from services import (wallet_ledger as wl, wallet_overview as wo,
                          wallet_quality as wq, wallet_terminal as wt)
    book, port = wt.book_for(chain, wallet)
    if not book:
        raise RuntimeError("its ledger could not be read")
    cov = (wq.coverage_for(chain, [wallet], {wallet: book}) or {}).get(
        wallet) or {}
    hz = wl.horizons(book, wanted=(*FORM_WINDOWS, "all"),
                     observed_from=cov.get("observed_from"),
                     history_complete=bool(cov.get("history_complete")))
    recs = wo.records_from(hz, windows=FORM_WINDOWS)
    t = book.get("totals") or {}
    mode = cov.get("coverage_mode")
    top = engine.scalar("SELECT MAX(id) AS m FROM trades WHERE chain=? AND "
                        "wallet=?", (chain, wallet), default=None)
    life = recs.get("lifetime") or {}
    snap = {
        "at": _now(),
        "trades": t.get("trades"), "buys": t.get("buys"),
        "sells": t.get("sells"), "priced_trades": t.get("priced_trades"),
        "realised_usd": t.get("realised_usd"),
        "unrealised_usd": t.get("unrealised_usd"),
        "valued_positions": t.get("valued_positions"),
        "unvalued_positions": t.get("unvalued_positions"),
        "open_positions": t.get("open_positions"),
        "closed_positions": t.get("closed_positions"),
        "tokens": t.get("tokens"),
        "last_trade_ts": t.get("last_trade_ts"),
        "coverage_mode": mode,
        "holding_verified": bool(wt._holding_verified(mode, port)),
        "max_trade_id": None if top is None else int(top),
        "records": {**{h: _rec(recs.get(h)) for h in FORM_WINDOWS},
                    "lifetime": {"state": life.get("state"),
                                 "profit_factor": life.get("profit_factor"),
                                 "graded": life.get("graded"),
                                 "why": str(life.get("why") or "")[:160]}},
    }
    return snap, book


def _pos_item(b: dict) -> dict:
    return {"token": b.get("token"), "symbol": b.get("symbol"),
            "open": bool(b.get("open")), "realised_usd": b.get("realised_usd"),
            "realised_state": b.get("realised_state"),
            "value_usd": b.get("value_usd"),
            "last_event_ts": b.get("last_event_ts")}


def position_changes(book: dict, since: int | None) -> dict:
    """Positions the period touched, read off the ledger's own books: FIRST
    bought in it (no earlier buy ON RECORD -- the page says "first buy on
    record" unless the whole history was read), bought more, reduced (still
    open), closed (by a sale, or emptied by a transfer). A token can be
    both first bought and closed in one period. No arithmetic: dates only."""
    def inside(ts) -> bool:
        return ts is not None and (since is None or int(ts) >= since)
    rows: dict = {"opened": [], "added": [], "reduced": [], "closed": []}
    for b in (book.get("books") or {}).values():
        item = _pos_item(b)
        if inside(b.get("first_buy_ts")):
            rows["opened"].append(item)
        elif inside(b.get("last_buy_ts")):
            rows["added"].append(item)
        if b.get("open"):
            if inside(b.get("last_sell_ts")):
                rows["reduced"].append(item)
        elif inside(b.get("last_event_ts")) and (
                inside(b.get("last_sell_ts"))
                or b.get("closed_by") == "transfer"):
            rows["closed"].append(item)
    counts = {k: len(v) for k, v in rows.items()}
    for k, v in rows.items():
        v.sort(key=lambda x: -(x.get("last_event_ts") or 0))
        rows[k] = v[:LIST_MAX]
    return {**rows, "counts": counts}


def _recorded(chain: str, wallet: str, after_id, through_ts) -> dict:
    """Trades newly RECORDED since the checkpoint (by row id), and how many
    of them are older than the period -- history read further back, not new
    activity. Counts only."""
    row = engine.one(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN ts <= ? THEN 1 ELSE 0 END) "
        "AS older FROM trades WHERE chain=? AND wallet=? AND id > ?",
        (int(through_ts or 0), chain, wallet, int(after_id or 0))) or {}
    return {"new": int(row.get("n") or 0), "older": int(row.get("older") or 0)}


def _money(before: dict, after: dict, k: str) -> dict:
    b, a = before.get(k), after.get(k)
    out = {"before": b, "after": a, "change": None, "why": None}
    if a is not None and b is not None:
        out["change"] = round(float(a) - float(b), 2)
    elif a is None and b is None:
        out["why"] = "no figure on either side"
    else:
        out["why"] = ("no figure before" if b is None
                      else "no figure now")
    return out


def money_change(before: dict, after: dict) -> dict:
    """The ledger diff between two snapshots. Realised: the change in the
    ledger's realised total. Unrealised only when RELIABLE -- both sides
    measured and every open bag priced on both (an unpriced bag is no part
    of either total, so a change over the priced ones would not be the
    wallet's); otherwise the level is shown and the change left out with
    why. `if_still_held` when a side's holdings were not verified."""
    realised = _money(before, after, "realised_usd")
    unreal = _money(before, after, "unrealised_usd")
    gaps = max(int(before.get("unvalued_positions") or 0),
               int(after.get("unvalued_positions") or 0))
    reliable = unreal["change"] is not None and not gaps
    if unreal["change"] is not None and not reliable:
        unreal.update(change=None, why=(
            f"{gaps} open position{'s' if gaps != 1 else ''} without a price "
            "under 24h old; a change over the priced ones only would not be "
            "the wallet's"))
    unreal["reliable"] = reliable
    unreal["if_still_held"] = not (before.get("holding_verified")
                                   and after.get("holding_verified"))
    return {"realised": realised, "unrealised": unreal,
            "open_positions": {"before": before.get("open_positions"),
                               "after": after.get("open_positions")},
            "trades": {"before": before.get("trades"),
                       "after": after.get("trades")}}


def _vword(v: dict | None) -> dict | None:
    if not v:
        return None
    return {k: v.get(k) for k in (
        "evidence_state", "trader_quality", "lifetime_quality", "recent_form",
        "activity_state", "follow_state", "assessed_at")}


def verdict(chain: str, wallet: str, now: int) -> dict:
    """Re-assess the stored verdict over the new evidence WITHOUT touching
    Good-wallets membership (`defer_roster=True`), then say where the
    wallet stands against the rule and the roster table."""
    from data import wallet_verdicts as V
    from services import wallet_evaluator as WE, wallet_roster as WR
    before = (V.for_alert(chain, [wallet]) or {}).get(wallet)
    got = WE.refresh_verdicts([(chain, wallet)], now=now, limit=1,
                              defer_roster=True) or {}
    after = (V.for_alert(chain, [wallet]) or {}).get(wallet)
    member = WR.membership(chain, wallet)
    j = WR.judge(after) if after else {"state": WR.UNKNOWN, "why": None,
                                       "label": None}
    meets = (None if j["state"] == WR.UNKNOWN
             else j["state"] == WR.GOOD)
    on = None if member is None else bool(member.get("good"))
    note = None
    if on is None:
        note = "roster membership could not be read"
    elif meets is True and not on and (member or {}).get("removed"):
        # Removed by the owner (.438): no roster pass re-adds it, so "the
        # roster pass decides" would promise a promotion that never comes.
        note = ("meets the Good rule — removed by you, so it stays off "
                "until you add it back")
    elif meets is True and not on and not (member or {}).get(
            "removed_known", True):
        # The manual-removal table did not answer (the fourth review): a
        # wallet the owner removed would read as "the roster pass decides",
        # a promotion that never comes. Said as not known, nothing promised.
        note = ("meets the Good rule — could not tell whether you removed "
                "it from Good wallets, so whether a roster pass adds it is "
                "not known")
    elif meets is True and not on:
        note = "now meets the Good rule — the roster pass decides"
    elif meets is False and on:
        note = "no longer meets the Good rule — membership unchanged"
    return {"assessed": bool(got.get("assessed")),
            "fresh": bool(got.get("fresh")),
            "before": _vword(before), "after": _vword(after),
            "roster": {"member": on,
                       "label": (member or {}).get("label"),
                       "meets_rule": meets, "rule_label": j.get("label"),
                       "rule_why": j.get("why"), "note": note,
                       "membership_changed_by_checkup": False}}


def _coverage(chain: str, wallet: str, after: dict, fetch: dict,
              stretches: list | None = None) -> dict:
    from services import wallet_backfill as bf
    st = bf.status(chain, wallet)
    trades = after.get("trades")
    priced = after.get("priced_trades")
    row = st if st.get("state") != bf.NOT_STARTED else None
    if row is not None and stretches:
        # The checkups' own unread stretches ride the describer's gaps on a
        # COPY (never written back): `full` False, the stretch counted in
        # its `why`, as any gap is -- one rule for "whole history", not a
        # second one beside it.
        detail = row.get("detail") or {}
        if isinstance(detail, str):
            detail = engine.decode(detail) or {}
        gaps = bf.unread_gaps(row) + [dict(s) for s in stretches]
        row = {**row, "unread_gaps": gaps,
               "detail": {**detail, "unread_gaps": gaps}}
    cov = bf.history_coverage(
        row, chain=chain, trades=trades,
        unpriced=(trades - priced) if trades is not None
        and priced is not None else None)
    if stretches:
        cov["full"] = False
        cov["why"] = _stretches_said(cov.get("why"), stretches)
    # The history's unread gaps (`cov["gaps"]`) are the history line's
    # business (its `why`, `full`): one inside this checkup's period is
    # named from `fetch["gaps"]` below, and one an earlier checkup already
    # named must not read as "not covered" by this one.
    old_gaps = set(cov.get("gaps") or [])
    missing: list = []
    if fetch.get("state") in (F_BLOCKED, F_FAILED, F_BUSY, F_PARTIAL) \
            and fetch.get("why"):
        missing.append(fetch["why"])
    for line in [m for m in (cov.get("missing") or [])
                 if m not in old_gaps] + [
            _gap_line(g) for g in fetch.get("gaps") or []] + [
            f"{f.get('provider')}: {f.get('why') or f.get('state')}"
            for f in fetch.get("failures") or []]:
        if line not in missing:
            missing.append(line)
    return {"history": {k: cov.get(k) for k in (
                "state", "from_ts", "to_ts", "full", "why", "pages",
                "tx_seen")},
            "missing": missing[:8]}


#: What a checkup did with the checkpoint, in the page's words' keys.
CP_COMPLETE, CP_BASELINE, CP_REBASED, CP_KEPT = (
    "complete", "baseline", "rebased", "kept")


def analyse(chain: str, wallet: str, t: int, prev: dict | None,
            before: dict, since: int | None, period_since: int | None,
            basis: str, fetch: dict, stretches: list | None = None,
            cleared: list | None = None) -> tuple[dict, dict | None]:
    """Everything after the read, from the store: the result, and the new
    checkpoint when it moves. `since` starts the TRADE window (after the
    newest trade the checkpoint held); `period_since` is the printed
    period's start -- when the last checkpoint read the chain (the review,
    item 4: the newest trade's time printed "since the last checkup (Sep 1
    -> Oct 14)" about a checkup run on Oct 10). `stretches` are the
    checkups' own unread stretches this one carries (what its read did not
    clear, `_checkup`), `cleared` the ones its read covered. Runs in a
    thread."""
    from services import wallet_ledger as wl
    after, book = snapshot(chain, wallet)
    win = wl.window(book, since)
    fs = fetch.get("state")
    # BUSY is its own state: stored as PARTIAL, the badge read "partly
    # checked" beside "Not checked." when nothing was read (item 7).
    state = {F_OK: COMPLETE, F_BLOCKED: BLOCKED, F_FAILED: FAILED,
             F_BUSY: BUSY}.get(fs, PARTIAL)
    checked = fs in (F_OK, F_PARTIAL)
    first = prev is None
    if state == COMPLETE:
        cp = CP_COMPLETE
    elif state == PARTIAL and first:
        # A first checkup that read part is the BASELINE the next one is
        # measured from; its own result says what it did not reach.
        cp = CP_BASELINE
    elif state == PARTIAL and fetch.get("rebase"):
        # Past an unread gap no later read will cover: kept, every later
        # checkup would name the same hole for ever. Named here, once.
        cp = CP_REBASED
    else:
        cp = CP_KEPT
    # A stretch this checkup's refresh did not read is KEPT on its row once
    # the checkpoint moves past it (a baseline, or past a gap): the next
    # checkup measures from here and would never read it. A kept checkpoint
    # needs none -- the next checkup reads the same period again.
    stretches = list(stretches or [])
    if fetch.get("stretch") and cp in (CP_BASELINE, CP_REBASED):
        stretches.append(dict(fetch["stretch"]))
    stretches = _bounded(stretches)
    if stretches:
        fetch["full"] = False
    now = _now()
    recorded = _recorded(chain, wallet, before.get("max_trade_id"),
                         (since - 1) if since else None)
    change = {"basis": ("since the last checkup" if not first
                        else "what this checkup's read added"),
              **money_change(before, after)}
    if first and not checked:
        # Before and after are the same unread store: a $0 change would be
        # unknown printed as zero (the review, item 6).
        for k in ("realised", "unrealised"):
            change[k] = {**change[k], "change": None, "reliable": False,
                         "why": "the chain was not read"}
    elif not first and recorded["older"]:
        # The ledger's totals also moved for OLDER history read since the
        # last checkup (the worker's resume passes, a Backfill history
        # press, this read turning to older pages): "+$400 since the last
        # checkup" was printed over a period with no trade (the second
        # review). The period's own realised is `activity.realised_usd`.
        n = recorded["older"]
        for k in ("realised", "unrealised"):
            change[k] = {**change[k], "change": None, "reliable": False,
                         "why": (f"{n} older trade{'s' if n != 1 else ''} "
                                 f"{'were' if n != 1 else 'was'} read since "
                                 "the last checkup, so the ledger's total "
                                 "moved for more than this period")}
    result = {
        "state": state,
        "why": None if state == COMPLETE else fetch.get("why"),
        "started_at": t, "finished_at": now, "elapsed_s": now - t,
        "first": first,
        # Did it read the chain at all? A blocked or busy checkup did not,
        # and the page says so above every figure.
        "checked": checked,
        "checkpoint": cp,
        "checkpoint_kept": cp == CP_KEPT,
        # Where the NEXT checkup starts: this one's read, or the last one's.
        "checkpoint_at": t if cp != CP_KEPT else (prev or {}).get("read_ts"),
        "last_ok_at": (prev or {}).get("ok_at"),
        "period": {"since_ts": period_since, "until_ts": now, "basis": basis,
                   "trades_since_ts": since},
        "fetch": fetch,
        "activity": {
            "trades": int(win.get("buys") or 0) + int(win.get("sells") or 0),
            "buys": win.get("buys"), "sells": win.get("sells"),
            "tokens": win.get("tokens"),
            "realised_usd": win.get("realised_usd"),
            "graded_sells": win.get("graded_sells"),
            "ungraded_sells": win.get("ungraded_sells"),
            "capital_usd": win.get("capital_usd"),
            "proceeds_usd": win.get("proceeds_usd")},
        "positions": position_changes(book, since),
        "recorded": recorded,
        "change": change,
        "form": {h: {"before": (before.get("records") or {}).get(h),
                     "after": (after.get("records") or {}).get(h)}
                 for h in FORM_WINDOWS},
        "verdict": verdict(chain, wallet, now),
        "coverage": _coverage(chain, wallet, after, fetch, stretches),
        "last_activity_ts": after.get("last_trade_ts"),
        # What the checkups learned nobody read and still carry (stored on
        # their row, `_checkup`), and what this one's read covered.
        "unread_stretches": stretches,
        "stretches_cleared": list(cleared or []),
    }
    if cp == CP_KEPT:
        return result, None
    return result, {"complete": cp == CP_COMPLETE, "read_ts": t,
                    "through_ts": after.get("last_trade_ts"),
                    "through_ref": fetch.get("newest_ref"),
                    "max_trade_id": after.get("max_trade_id"),
                    # The unread gaps this checkup weighed: the next one
                    # never names them again (`_fetch`'s `gaps_seen`).
                    "snapshot": {**after,
                                 "gaps_seen": fetch.get("gaps_seen") or []}}


async def _checkup(chain: str, wallet: str, t: int) -> None:
    from services import wallet_backfill as bf
    prev = await asyncio.to_thread(_stored, chain, wallet)
    # `checkup_begin` wrote this wallet's row before we got here, so no row
    # means the READ failed, never "no checkup yet" (the fifth review): read
    # as a first checkup it rewrote the checkpoint and stored stretches=[]
    # over every stretch nobody read. Stop; `_work` records FAILED with the
    # checkpoint and the stretches left as they were.
    if prev is None:
        raise RuntimeError("the last checkup's record could not be read "
                           "(the store did not answer); nothing was changed")
    # Read whatever the checkpoint: a stretch outlives every checkup that
    # cannot verify it was read.
    stored = list((prev or {}).get("stretches") or [])
    if not (prev and prev.get("read_ts") and prev.get("snapshot")):
        prev = None
    row0 = await asyncio.to_thread(bf.get, chain, wallet)
    if prev:
        before = prev["snapshot"]
        read_point = int(prev["read_ts"])
        mark = prev.get("through_ts")
        period_since = read_point
        basis = "since the last checkup"
    else:
        # No checkpoint yet: the money diff is what THIS read adds, against
        # the ledger as it stood before it; the period runs from when the
        # history was last read, its trades from the newest one it saw.
        before, _ = await asyncio.to_thread(snapshot, chain, wallet)
        mark = (row0 or {}).get("newest_ts")
        read_point = None
        period_since = None
        if mark and (row0 or {}).get("finished_ts"):
            period_since = int(row0["finished_ts"])
        basis = ("since its history was last read" if mark
                 else "its whole record so far (no earlier read or checkup)")
    # The trade window starts after the newest trade the checkpoint held
    # (a delayed trade older than the last read still counts as new to
    # us); with none, at the checkpoint's read.
    since = int(mark) + 1 if mark else read_point
    await asyncio.to_thread(repo.checkup_stage, chain, wallet, "reading")
    fetch = await _fetch(chain, wallet, t, read_point,
                         had_checkup=prev is not None,
                         gaps_seen=(before.get("gaps_seen") if prev
                                    else None))
    # Only THIS checkup's own read clears a stretch: one that covered it
    # without a break from the newest transaction (`read_down_to`, at or
    # below where the stretch starts). A blocked, busy or failed checkup
    # read nothing and carries them all.
    down = fetch.get("read_down_to")
    cleared = [s for s in stored if down is not None
               and int(down) <= int(s.get("after_ts") or 0)]
    carried = [s for s in stored if s not in cleared]
    if carried:
        fetch["full"] = False
    if not prev and not mark and fetch.get("state") in (F_OK, F_PARTIAL) \
            and not fetch.get("full"):
        # "Its whole record" only when the read reached the first
        # transaction with no age bound.
        frm = fetch.get("read_from_ts")
        basis = ("its record as read so far"
                 + (f" (back to {_utc(frm)})" if frm else "")
                 + "; older history not read")
    await asyncio.to_thread(repo.checkup_stage, chain, wallet, "analysing")
    result, checkpoint = await asyncio.to_thread(
        analyse, chain, wallet, t, prev, before, since, period_since, basis,
        fetch, carried, cleared)
    await asyncio.to_thread(repo.checkup_finish, chain, wallet,
                            result["state"], result["finished_at"], result,
                            checkpoint=checkpoint,
                            stretches=result["unread_stretches"])
