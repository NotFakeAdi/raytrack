"""Scan-triggered top-trader walks: requested once, walked one at a time.

Owner, .399: "/scan is finding notable wallets, I want it to also find top
traders, like top 30 ... if I add any ca to discovery, it check both top
holders and top traders, logs both wallets". So every /scan and every
dashboard Discovery run on a Solana token ALSO asks for that token's top-30
walk (`services/top_traders`). `wallet_discovery.request_top_traders` is the
one entry point both callers use; this module owns what happens to a request
the moment it cannot start at once.

ONE WALK AT A TIME, AND NOTHING DROPPED
    A walk spends up to 20 Helius calls (25 at the large pool: 100 above a
    verified $50M cap, `top_traders.walk_budget`) on the key the wallet
    webhooks run on, so `top_traders` refuses a second one while one runs (BUSY). A
    request that meets BUSY -- or that arrives off the event loop, which is
    where a Telegram /scan records itself (`asyncio.to_thread`) -- is
    written to `top_traders_requests` as QUEUED and drained:
      * when a walk finishes (`after_walk`, from `top_traders.execute`), a
        short gap later so walks do not run back to back on the shared key;
      * from the wallet-alpha loop in app.py, every pass;
      * and, from a thread, by a kick onto the loop the drain last ran on.
    The drain starts at most ONE walk and stops; requests a reused walk can
    answer (the same token walked inside REUSE_SECONDS) are settled on the
    way without a walk, and every queued request for the token a new walk
    is reading rides along with it -- one walk, many asks.

THE ROW IS THE LINK, BOTH WAYS
    `discovery_run_id` is the run that asked; `walk_run_id` the TOPTRADERS
    run that answered. The discovery run carries the same link in its stages
    (`wallet_discovery.link_top_traders`), and the walk carries its asking
    run in its token context, so a sighting it writes names the Discovery
    run it came from.

No provider is called here; the walk itself is `top_traders.execute`.
"""
from __future__ import annotations

import asyncio
import time

from data import engine
from data.models import norm_address
from data.repo import safe

QUEUED, RUNNING, DONE, FAILED = "QUEUED", "RUNNING", "DONE", "FAILED"

#: Where a request came from, as the walk records it (`asked_from`) and the
#: pages print it.
SCAN, DISCOVERY = "SCAN", "DISCOVERY"
#: A traders-only ask (`/scan <CA> traders`, Discovery's "Top traders only"):
#: a walk somebody typed through the scan door, so it is listed with its
#: scan's traders on All wallets (`wallet_discovery._discovery_traders`).
SCAN_TRADERS, DISCOVERY_TRADERS = "SCAN_TRADERS", "DISCOVERY_TRADERS"
TRADERS_ORIGINS = (SCAN_TRADERS, DISCOVERY_TRADERS)
#: The winner excavation's walk (owner, 2026-10-14: "I need more wallets"):
#: a 5x+ winner's ONE walk records its first buyers AND its top traders,
#: and those traders are found wallets like a scan's -- All wallets and the
#: scan line (`wallet_import.excavate_winner`).
WINNER = "WINNER_EXCAVATION"
#: Walks with NO request row whose traders still join All wallets
#: (`wallet_discovery._discovery_traders`). A typed /toptraders walk is not
#: one of them.
ALL_WALLETS_ORIGINS = (*TRADERS_ORIGINS, WINNER)
#: NOT a winner walk, as SQL over `discovery_runs` (one arg,
#: `not_winner_walk`). A winner walk is the alpha loop's, nobody asked for
#: it, so it stays out of default Scan History, Discovery's contract list
#: and the ops "scans" freshness check (the adversarial review of "more
#: wallets": one "Winner excavation" row per attempt, failed ones included,
#: and a scans check reading fresh with no person scanning). The TOPTRADERS
#: filter still lists it and its run page still opens by id.
NOT_WINNER_WALK_SQL = ("(COALESCE(source,'DASHBOARD')<>'TOPTRADERS' OR "
                       "COALESCE(CAST(token_context AS TEXT),'') NOT LIKE ?)")


def not_winner_walk() -> tuple[str, tuple]:
    """(where, args): `NOT_WINNER_WALK_SQL` and its argument."""
    return NOT_WINNER_WALK_SQL, (f'%"{WINNER}"%',)
ORIGIN_LABELS = {SCAN: "/scan", DISCOVERY: "Discovery",
                 SCAN_TRADERS: "/scan traders",
                 DISCOVERY_TRADERS: "Discovery (traders)",
                 WINNER: "Winner excavation",
                 "TELEGRAM": "/toptraders", "DASHBOARD": "Top Traders page"}

#: Seconds between one walk finishing and the next queued one starting: the
#: same burst rule as the re-scan queue, on the key the alerts use.
GAP_SECONDS = 10
#: Requests settled per drain without a walk (reused or refused) before it
#: stops; a bound, so a long backlog of repeats never holds the loop.
SETTLE_PER_DRAIN = 50

# The loop the drain last ran on, so a request recorded in a thread can
# start the drain there instead of waiting for the next pass.
_LOOP = None
_TASKS: set = set()


def _now() -> int:
    return int(time.time())


def origin_label(origin: str | None) -> str | None:
    return ORIGIN_LABELS.get((origin or "").upper()) if origin else None


# ------------------------------------------------------------- the rows --

@safe(None)
def enqueue(discovery_run_id: int, chain: str, token: str, *, origin: str,
            identity: dict | None = None,
            pool: dict | None = None) -> dict | None:
    """One QUEUED request for this discovery run (idempotent on the run).
    Returns the stored row, or None when the store would not take it.
    `pool` is the asking scan's decision (`top_traders.pool_for`)."""
    engine.execute(
        "INSERT INTO top_traders_requests(discovery_run_id,chain,token,origin,"
        "identity,state,requested_at,pool) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, discovery_run_id) DO NOTHING",
        (int(discovery_run_id), chain, norm_address(chain, token), origin,
         engine.encode(identity) if identity else None, QUEUED, _now(),
         engine.encode(pool) if pool else None),
        write=True)
    return engine.one("SELECT * FROM top_traders_requests "
                      "WHERE discovery_run_id=?", (int(discovery_run_id),))


@safe(None)
def record_started(discovery_run_id: int, chain: str, token: str, *,
                   origin: str, walk_run_id: int, reused: bool,
                   identity: dict | None = None,
                   pool: dict | None = None) -> dict | None:
    """A request answered at once (a walk started, or a recent one reused):
    still a row, because the row is the link the Discovery list reads."""
    t = _now()
    engine.execute(
        "INSERT INTO top_traders_requests(discovery_run_id,chain,token,origin,"
        "identity,state,requested_at,started_at,finished_at,walk_run_id,"
        "reused,pool) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, discovery_run_id) DO NOTHING",
        (int(discovery_run_id), chain, norm_address(chain, token), origin,
         engine.encode(identity) if identity else None,
         DONE if reused else RUNNING, t, t, t if reused else None,
         int(walk_run_id), 1 if reused else 0,
         engine.encode(pool) if pool else None), write=True)
    return engine.one("SELECT * FROM top_traders_requests "
                      "WHERE discovery_run_id=?", (int(discovery_run_id),))


@safe(None)
def for_run(discovery_run_id: int) -> dict | None:
    return engine.one("SELECT * FROM top_traders_requests "
                      "WHERE discovery_run_id=?", (int(discovery_run_id),))


@safe(0)
def position(row: dict) -> int:
    """1-based place of a QUEUED request in the line."""
    return int(engine.scalar(
        "SELECT COUNT(*) AS n FROM top_traders_requests WHERE state=? AND "
        "(requested_at < ? OR (requested_at = ? AND id <= ?))",
        (QUEUED, row["requested_at"], row["requested_at"], row["id"]),
        default=0) or 0)


@safe(None)
def claim_next() -> dict | None:
    """The oldest QUEUED request, marked RUNNING by a CONDITIONAL update:
    two drains reading the same row cannot both take it."""
    row = engine.one("SELECT * FROM top_traders_requests WHERE state=? "
                     "ORDER BY requested_at, id LIMIT 1", (QUEUED,))
    if not row:
        return None
    took = engine.affected(
        "UPDATE top_traders_requests SET state=?, started_at=? "
        "WHERE id=? AND state=?", (RUNNING, _now(), int(row["id"]), QUEUED))
    if not took:
        return None
    return {**row, "state": RUNNING}


def _set(row_id: int, **cols) -> None:
    keys = list(cols)
    engine.execute(
        f"UPDATE top_traders_requests SET {', '.join(k + '=?' for k in keys)} "
        f"WHERE id=?", (*[cols[k] for k in keys], int(row_id)), write=True)


def _riders(chain: str, token: str, but: int) -> list:
    """Every other QUEUED request for the same token: one walk answers all."""
    return engine.query(
        "SELECT * FROM top_traders_requests WHERE state=? AND chain=? AND "
        "token=? AND id<>?", (QUEUED, chain, token, int(but))) or []


def _link(row: dict, **link) -> None:
    try:
        from services import wallet_discovery as _wd
        _wd.link_top_traders(int(row["discovery_run_id"]), link)
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders queue] link", type(e).__name__, str(e)[:100])


# ------------------------------------------------------------ the drain --

def _walk_state(walk_run_id: int) -> tuple[str | None, str | None]:
    """(status, error) of a walk's run row, or (None, None)."""
    r = engine.one("SELECT status, error, started_at FROM discovery_runs "
                   "WHERE id=?", (int(walk_run_id),)) or {}
    return r.get("status"), r.get("error")


@safe(0)
def settle(now: int | None = None) -> int:
    """RUNNING requests whose walk has ended (or died with the process that
    ran it) are closed with the walk's own outcome. A restart leaves the
    walk row 'running' forever; past STALE_RUNNING with nothing holding the
    token in this process, it is FAILED with that reason -- never left
    looking busy."""
    from services import top_traders as TT
    t = int(now or _now())
    n = 0
    for r in engine.query("SELECT * FROM top_traders_requests WHERE state=?",
                          (RUNNING,)) or []:
        wid = r.get("walk_run_id")
        if wid:
            status, err = _walk_state(wid)
            if status == "done":
                _set(r["id"], state=DONE, finished_at=t)
                n += 1
                continue
            if status == "failed":
                _set(r["id"], state=FAILED, finished_at=t,
                     error=(err or "the walk failed")[:300])
                n += 1
                continue
        alive = (r["chain"], r["token"]) in TT._ACTIVE
        if not alive and (r.get("started_at") or 0) < t - TT.STALE_RUNNING:
            _set(r["id"], state=FAILED, finished_at=t,
                 error="the walk stopped without finishing (the process "
                       "restarted); ask again to walk it")
            n += 1
    return n


def walk_finished(walk_run_id: int) -> int:
    """Close every request this walk answered, with the walk's outcome."""
    try:
        status, err = _walk_state(walk_run_id)
        if status not in ("done", "failed"):
            return 0
        t = _now()
        if status == "done":
            return engine.affected(
                "UPDATE top_traders_requests SET state=?, finished_at=? "
                "WHERE walk_run_id=? AND state=?",
                (DONE, t, int(walk_run_id), RUNNING))
        return engine.affected(
            "UPDATE top_traders_requests SET state=?, finished_at=?, error=? "
            "WHERE walk_run_id=? AND state=?",
            (FAILED, t, (err or "the walk failed")[:300], int(walk_run_id),
             RUNNING))
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders queue] finish", type(e).__name__, str(e)[:100])
        return 0


@safe(0)
def waiting() -> int:
    return int(engine.scalar("SELECT COUNT(*) AS n FROM top_traders_requests "
                             "WHERE state=?", (QUEUED,), default=0) or 0)


def widest_pool(rows: list) -> dict | None:
    """The largest pool any of these requests asked for (a request stored
    before the rule asked 30): the one walk that answers them all is walked
    that wide, so a large cap's ask riding behind a 30 ask still gets 100."""
    from services import top_traders as TT
    best = None
    for r in rows:
        p = r.get("pool")
        p = engine.decode(p) if not isinstance(p, dict) else p
        if isinstance(p, dict) and (best is None
                                    or TT.pool_size(p) > TT.pool_size(best)):
            best = p
    return best


def start_one(row: dict) -> str:
    """Start (or answer) one claimed request. Returns 'started', 'reused',
    'busy' or 'failed'. Synchronous from `top_traders.start` to the spawn,
    so on one event loop nothing can claim the walk slot in between.

    The riders are read BEFORE the walk starts, and the walk (or the walk
    reused) is the widest pool among them all (`widest_pool`)."""
    from services import top_traders as TT
    identity = engine.decode(row.get("identity")) or None
    riders = _riders(row["chain"], row["token"], row["id"])
    pool = widest_pool([row, *riders])
    st = TT.start(row["chain"], row["token"], source=row.get("origin") or SCAN,
                  identity=identity, pool=pool,
                  context={"discovery_run_id": int(row["discovery_run_id"])})
    t = _now()
    if st.get("state") == TT.BUSY:
        _set(row["id"], state=QUEUED, started_at=None)
        return "busy"
    if st.get("state") != TT.OK:
        why = st.get("why") or st.get("state") or "could not start"
        _set(row["id"], state=FAILED, finished_at=t, error=str(why)[:300])
        _link(row, state=str(st.get("state") or FAILED), why=why,
              run_id=None)
        return "failed"
    wid = int(st["run_id"])
    reused = bool(st.get("reused"))
    for r in [row, *riders]:
        if reused:
            _set(r["id"], state=DONE, walk_run_id=wid, reused=1,
                 started_at=r.get("started_at") or t, finished_at=t)
        else:
            _set(r["id"], state=RUNNING, walk_run_id=wid, reused=0,
                 started_at=t)
        _link(r, run_id=wid, state="REUSED" if reused else "RUNNING",
              reused=reused, started_at=t)
    if reused:
        return "reused"
    try:
        TT.spawn(wid, st["chain"], st["token"], pause_s=TT.BACKGROUND_PAUSE_S)
    except Exception as e:                                   # noqa: BLE001
        TT.release(st["chain"], st["token"])
        why = f"the walk could not be started: {type(e).__name__}"
        for r in [row, *riders]:
            _set(r["id"], state=FAILED, finished_at=t, error=why)
            _link(r, state=FAILED, why=why)
        return "failed"
    return "started"


async def drain(*, gap: float = 0.0) -> dict:
    """Settle what has ended, then start at most ONE queued walk.

    Requests a reused walk answers, and ones `top_traders` refuses, are
    settled on the way without a walk (bounded per drain). Never raises."""
    global _LOOP
    out = {"settled": 0, "started": 0, "reused": 0, "failed": 0,
           "busy": False, "waiting": 0}
    try:
        _LOOP = asyncio.get_running_loop()
        if gap:
            await asyncio.sleep(gap)
        from services import top_traders as TT
        out["settled"] = settle()
        for _ in range(SETTLE_PER_DRAIN):
            if TT.busy():
                out["busy"] = True
                break
            job = claim_next()
            if not job:
                break
            got = start_one(job)
            if got == "busy":
                out["busy"] = True
                break
            out[got] = out.get(got, 0) + 1
            if got == "started":
                break
        out["waiting"] = waiting()
    except asyncio.CancelledError:
        raise
    except Exception as e:                                   # noqa: BLE001
        out["error"] = f"{type(e).__name__}: {str(e)[:120]}"
        print("[toptraders queue] drain", out["error"])
    return out


def schedule_drain(gap: float = 0.0):
    """On the event loop: run `drain` as a task, held until done (the loop
    keeps only a weak reference to a task, and a drain collected half way
    is a request left claimed)."""
    task = asyncio.ensure_future(drain(gap=gap))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task


def after_walk(walk_run_id: int) -> None:
    """Called by `top_traders.execute` as a walk ends, on the loop: close the
    requests it answered, and drain the next one a gap later -- only when
    something is waiting, so a walk nobody queued behind schedules nothing."""
    walk_finished(walk_run_id)
    try:
        if not waiting():
            return
        schedule_drain(gap=GAP_SECONDS)
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders queue] next", type(e).__name__, str(e)[:100])


def remember_loop() -> None:
    """Called on the event loop: the loop a thread's `kick` should use."""
    global _LOOP
    try:
        _LOOP = asyncio.get_running_loop()
    except RuntimeError:
        pass


def kick() -> bool:
    """From a thread: start the drain on the loop it last ran on. False when
    there is none yet (the wallet-alpha pass drains it instead)."""
    loop = _LOOP
    if loop is None or loop.is_closed() or not loop.is_running():
        return False
    try:
        asyncio.run_coroutine_threadsafe(drain(), loop)
        return True
    except Exception:                                        # noqa: BLE001
        return False


# --------------------------------------------------------------- health --

@safe(dict)
def health() -> dict:
    """/health's block: counts only."""
    counts = {str(r["state"]): int(r["n"]) for r in engine.query(
        "SELECT state, COUNT(*) AS n FROM top_traders_requests "
        "GROUP BY state") or []}
    return {"queued": counts.get(QUEUED, 0), "running": counts.get(RUNNING, 0),
            "last_done_at": engine.scalar(
                "SELECT MAX(finished_at) AS t FROM top_traders_requests "
                "WHERE state=?", (DONE,), default=None)}
