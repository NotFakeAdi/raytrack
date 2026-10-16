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
    verified $50M cap, `top_traders.walk_budget`; plus up to 20 signature
    calls looking for the launch; a "Read the full history" walk up to 50 +
    120, its cost said before the press) on the key the wallet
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
from data import repo as _repo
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
#: A Rescan-all job's walk (owner, 2026-10-14 master prompt 3.4: "for each:
#: refresh holders, walk top traders with the pool rule"). Bulk work nobody
#: is waiting on this minute: its asks are claimed AFTER every person's
#: (`claim_next`), a person's ask never queues behind one (`waiting`), and
#: its traders join the backfill's line behind every person's scan
#: (`top_traders.adopt`, as a winner walk's do).
RESCAN = "RESCAN"
#: "Read the full history", pressed on a PARTIAL walk (the 2026-10-15 Cali
#: report): a person's ask, so it is claimed like one, but its row's
#: `discovery_run_id` is the partial WALK (one ask per walk) and nothing is
#: linked into that walk's stages -- the row is the link (`_link`). When
#: its deeper walk lands, every scan the partial walk answered is relinked
#: to it (`_relink_deepened`), so their panels say "complete".
FULL_HISTORY = "FULL_HISTORY"
#: Origins whose asks yield to a person's.
BULK_ORIGINS = (RESCAN,)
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
                 WINNER: "Winner excavation", RESCAN: "Rescan all",
                 FULL_HISTORY: "Read the full history",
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
            pool: dict | None = None,
            depth: str | None = None) -> dict | None:
    """One QUEUED request for this discovery run (idempotent on the run).
    Returns the stored row, or None when the store would not take it.
    `pool` is the asking scan's decision (`top_traders.pool_for`); `depth`
    'full' a "Read the full history" ask (`FULL_HISTORY`)."""
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`): an 0x token is never a Solana row.
    chain = _repo.filed(chain, token, "top_traders_queue.enqueue")
    engine.execute(
        "INSERT INTO top_traders_requests(discovery_run_id,chain,token,origin,"
        "identity,state,requested_at,pool,depth) VALUES(?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, discovery_run_id) DO NOTHING",
        (int(discovery_run_id), chain, norm_address(chain, token), origin,
         engine.encode(identity) if identity else None, QUEUED, _now(),
         engine.encode(pool) if pool else None, depth),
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
def reask(discovery_run_id: int, chain: str, token: str, *,
          origin: str = RESCAN, pool: dict | None = None) -> dict | None:
    """Ask AGAIN for the walk of a scan whose holders were read but whose
    walk failed or was cut short by a refusal -- the walk only, never the
    holder read (Rescan all's Retry on a PARTIAL contract, the review of
    2026-10-14: it re-read every holder to redo a walk). The scan's own
    request row goes back to QUEUED (one row per run: `enqueue` is
    idempotent on it), or one is written when the run never had one; the
    run's link says QUEUED. Already owed (QUEUED / RUNNING): left alone.
    Returns the row, or None when the store would not take it."""
    row = for_run(int(discovery_run_id))
    t = _now()
    if row and row.get("state") in (QUEUED, RUNNING):
        return row
    if row:
        engine.execute(
            "UPDATE top_traders_requests SET state=?, requested_at=?, "
            "started_at=NULL, finished_at=NULL, walk_run_id=NULL, reused=0, "
            "error=NULL WHERE id=?", (QUEUED, t, int(row["id"])), write=True)
    else:
        row = enqueue(int(discovery_run_id), chain, token, origin=origin,
                      pool=pool)
        if not row:
            return None
    _link(row, state="QUEUED", run_id=None, reused=False, why=None,
          queued_at=t)
    return for_run(int(discovery_run_id))


@safe(None)
def for_run(discovery_run_id: int) -> dict | None:
    return engine.one("SELECT * FROM top_traders_requests "
                      "WHERE discovery_run_id=?", (int(discovery_run_id),))


@safe(0)
def position(row: dict) -> int:
    """1-based place of a QUEUED request in the line -- in `claim_next`'s
    order: every person's ask before every bulk (Rescan) one, then by time.
    Counted by time alone, a person's walk queued behind forty Rescan asks
    read "#41 in line" while it was the next to run (the review)."""
    bulk = (row.get("origin") or "") in BULK_ORIGINS
    ahead_by_time = ("(requested_at < ? OR (requested_at = ? AND id <= ?))")
    args = (row["requested_at"], row["requested_at"], row["id"])
    if bulk:
        # Behind every person's ask, whenever it came, and the bulk asks
        # older than it.
        return int(engine.scalar(
            "SELECT COUNT(*) AS n FROM top_traders_requests WHERE state=? "
            "AND (COALESCE(origin,'')<>? OR " + ahead_by_time + ")",
            (QUEUED, RESCAN, *args), default=0) or 0)
    return int(engine.scalar(
        "SELECT COUNT(*) AS n FROM top_traders_requests WHERE state=? AND "
        "COALESCE(origin,'')<>? AND " + ahead_by_time,
        (QUEUED, RESCAN, *args), default=0) or 0)


def bulk_room(row: dict) -> bool:
    """Can a BULK (Rescan-all) walk start without its traders pushing other
    unread wallets out of the history-read line? Owner, 2026-10-16: "make
    sure it goes through the top traders as well to find good wallets" --
    68 contracts x 30 traders went into a line of 300, and each walk's
    traders evicted the last walk's before any was read, so most were never
    judged. A bulk walk now waits until the line has room for its whole
    pool (`wallet_backfill.scan_line_max`); the job takes longer, and every
    trader it walks is read. A read that fails says yes: a walk is never
    held back on our own error."""
    try:
        from services import top_traders as TT
        from services import wallet_backfill as bf
        p = row.get("pool")
        p = engine.decode(p) if p is not None and not isinstance(p, dict) else p
        need = TT.pool_size(p if isinstance(p, dict) else None)
        return bf.scan_line_waiting() + need <= bf.scan_line_max()
    except Exception:                                        # noqa: BLE001
        return True


@safe(None)
def claim_next() -> dict | None:
    """The oldest QUEUED request, marked RUNNING by a CONDITIONAL update:
    two drains reading the same row cannot both take it. A person's ask
    goes before every bulk one (`BULK_ORIGINS`): forty-one Rescan-all
    walks queued at noon must not hold a /scan made at five past."""
    row = engine.one("SELECT * FROM top_traders_requests WHERE state=? "
                     "ORDER BY CASE WHEN COALESCE(origin,'')=? THEN 1 "
                     "ELSE 0 END, requested_at, id LIMIT 1",
                     (QUEUED, RESCAN))
    if not row:
        return None
    if (row.get("origin") or "") in BULK_ORIGINS and not bulk_room(row):
        # Every person's ask sorts first, so nothing is waiting behind it;
        # the next drain (a walk ending, the alpha loop, a kick) asks again.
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
    # A FULL_HISTORY ask's run is the partial WALK: writing the scan-side
    # link into it would overwrite the walk's own `stages.top_traders` (its
    # result). The row is that ask's link.
    if (row.get("origin") or "") == FULL_HISTORY:
        return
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
                if _quota_refused(err):
                    _requeue_for_quota(r, err)
                else:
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
            n = engine.affected(
                "UPDATE top_traders_requests SET state=?, finished_at=? "
                "WHERE walk_run_id=? AND state=?",
                (DONE, t, int(walk_run_id), RUNNING))
            _relink_deepened(int(walk_run_id))
            return n
        if _quota_refused(err):
            # Refused by the allowance, not by the token: every ask this
            # walk carried waits for the quota instead of failing.
            rows = engine.query(
                "SELECT * FROM top_traders_requests WHERE walk_run_id=? "
                "AND state=?", (int(walk_run_id), RUNNING)) or []
            for r in rows:
                _requeue_for_quota(r, err)
            return len(rows)
        return engine.affected(
            "UPDATE top_traders_requests SET state=?, finished_at=?, error=? "
            "WHERE walk_run_id=? AND state=?",
            (FAILED, t, (err or "the walk failed")[:300], int(walk_run_id),
             RUNNING))
    except Exception as e:                                   # noqa: BLE001
        print("[toptraders queue] finish", type(e).__name__, str(e)[:100])
        return 0


@safe(0)
def _relink_deepened(walk_run_id: int) -> int:
    """A "Read the full history" walk has landed: every scan the PARTIAL
    walk answered now points at the deeper one (its request row and its
    `stages.top_traders` link), so its panel, counts and outcome read the
    deeper ranking -- "complete" when it read everything (the Cali report:
    "When it lands, the ranking says complete"). Only a walk that finished
    and was not cut short by a refusal: a refused full read never takes a
    scan off the partial walk it had. Returns the scans relinked."""
    from services import top_traders as TT
    r = engine.one("SELECT status, stages FROM discovery_runs WHERE id=?",
                   (int(walk_run_id),)) or {}
    if r.get("status") != "done" or TT._cut_short(r.get("stages")):
        return 0
    partials = [int(q["discovery_run_id"]) for q in engine.query(
        "SELECT discovery_run_id FROM top_traders_requests WHERE "
        "walk_run_id=? AND origin=? AND state=?",
        (int(walk_run_id), FULL_HISTORY, DONE)) or []]
    n = 0
    for pid in partials:
        for q in engine.query(
                "SELECT * FROM top_traders_requests WHERE walk_run_id=? AND "
                "COALESCE(origin,'')<>?", (pid, FULL_HISTORY)) or []:
            _set(q["id"], walk_run_id=int(walk_run_id), reused=0)
            _link(q, run_id=int(walk_run_id), state="DONE", reused=False,
                  deepened_from=pid)
            n += 1
    return n


@safe(0)
def waiting(ahead_of: str | None = None) -> int:
    """QUEUED requests -- or, with `ahead_of` a person's origin, only the
    ones that would be claimed before it (bulk asks never are)."""
    if ahead_of and ahead_of not in BULK_ORIGINS:
        return int(engine.scalar(
            "SELECT COUNT(*) AS n FROM top_traders_requests WHERE state=? "
            "AND COALESCE(origin,'')<>?", (QUEUED, RESCAN), default=0) or 0)
    return int(engine.scalar("SELECT COUNT(*) AS n FROM top_traders_requests "
                             "WHERE state=?", (QUEUED,), default=0) or 0)


def _quota_refused(err) -> bool:
    """A walk that ended on a used-up Helius allowance (`helius_quota.
    REASON` in its why). Its asks are NOT failed for it (3.4: "do not mark
    contracts failed for it"): they go back in the line and walk when the
    quota recovers."""
    try:
        from audit import helius_quota as HQ
        return HQ.REASON.lower() in str(err or "").lower()
    except Exception:                                        # noqa: BLE001
        return False


def _requeue_for_quota(r: dict, err) -> None:
    _set(r["id"], state=QUEUED, started_at=None, finished_at=None,
         walk_run_id=None, error=str(err or "")[:300])
    _link(r, state="QUEUED", run_id=None,
          why=f"waiting for the Helius allowance: {err}")


def _walk_context(walk_run_id: int) -> dict:
    """A walk's token context ({} when unreadable)."""
    try:
        return engine.decode((engine.one(
            "SELECT token_context FROM discovery_runs WHERE id=?",
            (int(walk_run_id),)) or {}).get("token_context")) or {}
    except Exception:                                        # noqa: BLE001
        return {}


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
    # THE DEEPEST ASK WINS, like the widest pool: a "Read the full history"
    # riding behind a scan's ask (or the other way round) gets its full
    # read -- one walk answers both.
    depth = (TT.FULL if any((r.get("depth") or "") == TT.FULL
                            for r in [row, *riders]) else None)
    context = {"discovery_run_id": int(row["discovery_run_id"])}
    source = row.get("origin") or SCAN
    if source == FULL_HISTORY:
        # The run on the row is the partial WALK: the deeper walk is asked
        # from that walk's own door (so who asked, All wallets and Scan
        # History treat it as they treat the walk) and names the scan that
        # walk was for, if any.
        wctx = _walk_context(int(row["discovery_run_id"]))
        context = {"deepens": int(row["discovery_run_id"])}
        if wctx.get("discovery_run_id"):
            context["discovery_run_id"] = wctx["discovery_run_id"]
        source = str(wctx.get("asked_from") or "DASHBOARD")
    # A bulk (Rescan) ask never takes back a walk a refusal cut short: that
    # walk is the PARTIAL it is there to redo (`recent_run(complete_only)`).
    st = TT.start(row["chain"], row["token"], source=source,
                  identity=identity, pool=pool, context=context,
                  complete_only=(row.get("origin") or "") in BULK_ORIGINS,
                  depth=depth)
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
        # A full-history ask answered by a recent COMPLETE walk
        # (`recent_run(full_only)`): its partial walk's scans move to it now.
        _relink_deepened(wid)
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
        # PAUSED WHILE THE ALLOWANCE IS USED UP (3.4). Starting a walk now
        # would spend nothing but would FAIL every ask it carried (the walk
        # is refused before its first call), so the asks stay QUEUED and
        # the drain says why. `helius_block` reads the state only; once
        # the cooldown runs out it answers None and the next walk's first
        # call is the one probe.
        try:
            from services import scan_outcome as _so
            blocked = _so.helius_block("walk") if waiting() else None
        except Exception:                                    # noqa: BLE001
            blocked = None
        if blocked:
            out["paused"] = blocked.get("why")
            out["waiting"] = waiting()
            return out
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
