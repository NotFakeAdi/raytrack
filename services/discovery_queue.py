"""Re-scan many contracts, one at a time, without spiking a provider -- as
ONE persistent job with live progress (Rescan all).

Asked for with a screenshot of forty-one previously-scanned tokens: "I
want to scan them all at one time, or maybe add to queue do something
about it." Then (owner, 2026-10-14 master prompt, 3.3-3.4): a clearly
visible Rescan all that revisits previously scanned contracts, skips
identical work, survives navigation, reload and restart, pauses while the
Helius allowance is used up, retries what is worth retrying, and ends in
an accurate summary -- partial is never success.

A QUEUE, NOT "ALL AT ONCE", and the difference is the whole module.
Stage 1 of a discovery run reads a token's holders from a provider;
everything after it reads rows the bot already has. Forty-one holder
reads fired together is the spray this product is built to prevent, and
the rate limit it earns is not ours alone -- DexScreener and Helius are
shared with the watcher's alert path, so a burst here costs alerts
somewhere else. One at a time, with a gap, finishes all forty-one in a
few minutes and nothing else notices.

THE JOB IS ROWS, NOT A COUNTER. `discovery_jobs` holds what was asked and
skipped; each contract is a `discovery_queue` row with `job_id`, its
outcome code (`services/scan_outcome`), its attempts and its next retry.
Progress (`job_status`) is computed from those rows and the walks they
asked for on every read -- so a reload, a second tab or a restart shows
the same job, and a job whose rows have all finished can never be shown
running. A row RUNNING when the process died goes back to QUEUED at boot
(`recover`), never lost and never left looking busy.

NOTHING HERE READS A PROVIDER. This module owns the order of work; the
scan itself stays the one implementation in `wallet_discovery` that
Telegram's /scan and the dashboard button both already use.
"""
from __future__ import annotations

import asyncio
import os
import time

from data import engine
from data.models import norm_address
from data.repo import safe

#: Seconds between scans. Not a throttle on the provider -- each call has
#: its own budget -- but on the BURST: a queue that starts the next read
#: the millisecond the last one returns is forty-one back-to-back reads
#: wearing a different name.
GAP_SECONDS = 20

QUEUED, RUNNING, DONE, FAILED, CANCELLED = (
    "QUEUED", "RUNNING", "DONE", "FAILED", "CANCELLED")
LIVE = (QUEUED, RUNNING)
TERMINAL = (DONE, FAILED, CANCELLED)

#: A job's own state column: ACTIVE until its rows and walks have all
#: ended (`finalize`), or CANCELLED by a person.
JOB_ACTIVE, JOB_FINISHED, JOB_CANCELLED = "ACTIVE", "FINISHED", "CANCELLED"
#: What a job was asked for: every scanned contract, or the ticked ones.
JOB_ALL, JOB_SELECTED = "ALL", "SELECTED"

#: Bounded, provider-aware retry (3.1: "bounded exponential backoff ... NO
#: retry storms"). A retryable failure (rate limit, timeout, our own
#: error) waits BASE * 2^(attempt-1) seconds, at most MAX, and gives up
#: after MAX_ATTEMPTS with its reason. A used-up Helius allowance is NOT an
#: attempt: the row waits for the quota (`finish`), it never fails for it.
MAX_ATTEMPTS = 3
BACKOFF_BASE_S = 60
BACKOFF_MAX_S = 900
#: ETA only from OBSERVED throughput (3.3), and none until this many
#: contracts of the job have finished.
ETA_MIN_SAMPLES = 3
#: Failures named on the page; the rest are counted.
FAILURES_SHOWN = 25
#: Examples kept per skip reason.
SKIP_EXAMPLES = 5
#: A press's skip reason for a contract already in the ACTIVE job: said to
#: the person who pressed, never counted as skipped FROM the job.
IN_JOB = "already in this job"


def _now() -> int:
    return int(time.time())


def fresh_seconds() -> int:
    """`DISCOVERY_RESCAN_FRESH_S` (default 6h): a contract whose latest
    holder scan finished inside this window with a reliable complete
    result -- and whose walk, if any, finished -- is skipped by Rescan all
    as identical work. Read at call time."""
    try:
        v = int(float(os.environ.get("DISCOVERY_RESCAN_FRESH_S") or 21600))
    except (TypeError, ValueError):
        v = 21600
    return max(0, v)


# ---------------------------------------------------------------- wake --

_WAKE: asyncio.Event | None = None


def wake() -> None:
    """Start the worker's next pass now (a new job, a retry) instead of at
    its next idle tick. Safe from anywhere; a no-op off the loop."""
    ev = _WAKE
    if ev is None:
        return
    try:
        loop = ev._loop if hasattr(ev, "_loop") else None      # noqa: SLF001
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(ev.set)
        else:
            ev.set()
    except Exception:                                        # noqa: BLE001
        pass


async def wait(timeout: float) -> None:
    """The worker's idle sleep, cut short by `wake`. The event belongs to
    the loop the worker runs on; one left from another loop is replaced."""
    global _WAKE
    loop = asyncio.get_running_loop()
    if _WAKE is None or getattr(_WAKE, "_loop", None) not in (None, loop):
        _WAKE = asyncio.Event()
    try:
        await asyncio.wait_for(_WAKE.wait(), timeout)
    except asyncio.TimeoutError:
        pass
    finally:
        _WAKE.clear()


# ----------------------------------------------------------------- rows --

@safe(dict)
def enqueue(items: list, *, requested_by: str | None = None,
            job_id: int | None = None, mode: str | None = None) -> dict:
    """Add contracts to the queue. Idempotent by (chain, token).

    An entry already waiting or running is LEFT ALONE rather than reset:
    pressing "queue all" twice must not send something back to the end of
    the line. One that finished or failed is re-queued, because asking
    again for a token that failed is the normal way to retry -- with its
    attempts, outcome and retry time cleared, and the job that asked."""
    added, already = 0, 0
    added_keys: list = []
    from data import repo as _repo
    for it in items or []:
        raw = (it.get("token") or "").strip()
        # Filed by the one chain decision (`repo.filed` over
        # `audit.chains.chain_for`): an item handed in as (solana, 0x...) --
        # a stray row's chain, read back off an old list -- queued a SOLANA
        # rescan of an EVM contract (the review of the chain repair).
        chain = _repo.filed((it.get("chain") or "").strip().lower(), raw,
                            "discovery_queue.enqueue")
        token = norm_address(chain, raw)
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
            "requested_at,requested_by,job_id,attempts,mode) "
            "VALUES(?,?,?,?,?,?,?,0,?) "
            "ON CONFLICT (chain,token) DO UPDATE SET state=excluded.state, "
            "requested_at=excluded.requested_at, "
            "requested_by=excluded.requested_by, job_id=excluded.job_id, "
            # The mode is the ASK's, never kept from an older one: a row a
            # bulk "notable" press queued is rescanned as "both" later.
            "mode=excluded.mode, "
            "symbol=COALESCE(excluded.symbol, discovery_queue.symbol), "
            "started_at=NULL, finished_at=NULL, run_id=NULL, error=NULL, "
            "outcome=NULL, retryable=NULL, attempts=0, next_at=NULL, "
            "holders=NULL, holders_read=NULL",
            (chain, token, it.get("symbol"), QUEUED, _now(), requested_by,
             job_id, mode), write=True)
        added += 1
        added_keys.append((chain, token))
    # `added_keys`: which ones, so a caller can say how many of a KIND it
    # queued (`create_job`'s failed-only count) rather than how many it asked.
    return {"ok": True, "added": added, "already_queued": already,
            "added_keys": added_keys}


#: Outcomes that mean the PROVIDER refused or did not answer: a row ending
#: on one holds its whole chain back (`cooling_chains`), because the next
#: contract on that chain asks the same provider.
PROVIDER_CODES = ("PROVIDER_RATE_LIMITED", "TIMEOUT")


@safe(dict)
def cooling_chains(now: int | None = None) -> dict:
    """{chain: until} for chains a provider is cooling down on: a contract
    on it ended on a provider refusal or timeout and is waiting out its
    backoff (or gave up, with the backoff it would have waited).

    PROVIDER-AWARE COOLDOWN (the review of 2026-10-14). Only the failed
    ROW used to back off; 20s later the worker claimed the next contract
    on the same provider. Through a Base Blockscout outage (503 to every
    call for 40+ minutes) or a Helius 429 burst every contract burned its
    three attempts and ended FAILED. Bounded: no hold outlives the row's
    own `next_at` (at most BACKOFF_MAX_S)."""
    return {c: d["until"] for c, d in (cooling_detail(now) or {}).items()}


@safe(dict)
def cooling_detail(now: int | None = None) -> dict:
    """{chain: {until, outcome, error, state}}: `cooling_chains` with the
    row that holds each chain longest -- what the job's blocker says when
    the hold is all that keeps its contracts waiting (a contract that GAVE
    UP is FAILED, so no waiting row carries the reason)."""
    t = int(now or _now())
    out: dict = {}
    for r in engine.query(
            "SELECT chain, next_at, outcome, error, state FROM discovery_queue "
            "WHERE state IN (?,?) AND next_at > ? AND outcome IN ("
            + ",".join("?" * len(PROVIDER_CODES)) + ")",
            (QUEUED, FAILED, t, *PROVIDER_CODES)) or []:
        chain, until = r.get("chain"), int(r.get("next_at") or 0)
        if chain and until > int((out.get(chain) or {}).get("until") or 0):
            out[str(chain)] = {"until": until, "outcome": r.get("outcome"),
                               "error": r.get("error"),
                               "state": r.get("state")}
    return out


@safe(None)
def claim_next(*, skip_chains: tuple = ()) -> dict | None:
    """The oldest waiting contract that is DUE (no retry time in the
    future, not on a chain the caller is holding back, not on a chain a
    provider is cooling down on -- `cooling_chains` -- and not of a job a
    person cancelled), marked RUNNING. None when idle.

    Claimed with a CONDITIONAL update counted by `engine.affected`: two
    workers would otherwise both see the same QUEUED row and scan it twice,
    which is the one bug a queue exists to prevent. (This counted the
    result of `execute`, a bool with no rowcount, so the guard never
    fired.)"""
    t = _now()
    where = ["state=?", "(next_at IS NULL OR next_at <= ?)",
             # A CANCELLED job's rows are never claimed, whatever put them
             # back in the line (`finish` sends them to CANCELLED too).
             "(job_id IS NULL OR job_id NOT IN (SELECT id FROM "
             "discovery_jobs WHERE state=?))"]
    args: list = [QUEUED, t, JOB_CANCELLED]
    skip = [c for c in (skip_chains or ()) if c]
    skip += [c for c in (cooling_chains(t) or {}) if c not in skip]
    if skip:
        where.append("chain NOT IN (" + ",".join("?" * len(skip)) + ")")
        args.extend(skip)
    row = engine.one(
        "SELECT * FROM discovery_queue WHERE " + " AND ".join(where)
        + " ORDER BY requested_at, id LIMIT 1", tuple(args))
    if not row:
        return None
    took = engine.affected(
        "UPDATE discovery_queue SET state=?, started_at=? "
        "WHERE id=? AND state=?",
        (RUNNING, t, int(row["id"]), QUEUED))
    if not took:
        return None                      # somebody else got it
    if row.get("job_id"):
        job = engine.one("SELECT requested_by FROM discovery_jobs WHERE id=?",
                         (int(row["job_id"]),)) or {}
        row["requested_by"] = row.get("requested_by") or job.get(
            "requested_by")
    return {**row, "state": RUNNING, "started_at": t}


@safe(None)
def finish(queue_id: int, *, run_id: int | None = None,
           error: str | None = None, outcome: dict | None = None,
           holders: int | None = None,
           holders_read: int | None = None) -> str | None:
    """Record one contract's outcome; returns the row's new state.

      * COMPLETE / EMPTY / PARTIAL -> DONE (PARTIAL keeps its code: done,
        never success);
      * a used-up Helius allowance (QUOTA_OR_KEY, retryable, Helius) ->
        back to QUEUED with NO attempt counted: the job pauses for the
        quota and resumes when it recovers (3.4), never failed for it;
      * another retryable failure -> QUEUED after a bounded exponential
        backoff, FAILED once MAX_ATTEMPTS are spent;
      * a permanent one (invalid address, unsupported chain, a missing
        key) -> FAILED at once, with its reason;
      * whatever it ended on, a row whose JOB a person cancelled while it
        was being scanned is CANCELLED, never back in the line.
    A caller with only an `error` string gets it classified. The stored why
    is REDACTED: it is served on the page (`job_status` failures), and a
    provider URL in an exception's text carries its key."""
    from services import scan_outcome as SO
    oc = outcome if isinstance(outcome, dict) and outcome.get("code") else (
        SO.classify(error=error) if error else SO.outcome(SO.COMPLETE))
    code = oc.get("code")
    why = (error or oc.get("why") or None)
    if why:
        try:
            from audit.redact import redact as _redact
            why = _redact(str(why))
        except Exception:                                    # noqa: BLE001
            why = None
    row = engine.one("SELECT attempts, job_id FROM discovery_queue WHERE id=?",
                     (int(queue_id),)) or {}
    attempts = int(row.get("attempts") or 0)
    t = _now()
    next_at = None
    backoff = None
    if code in SO.SUCCESS or code == SO.PARTIAL:
        state = DONE
    elif code == SO.QUOTA_OR_KEY and oc.get("retryable") and oc.get("helius"):
        state = QUEUED
    elif oc.get("retryable"):
        attempts += 1
        backoff = min(BACKOFF_MAX_S, BACKOFF_BASE_S * (2 ** (attempts - 1)))
        if attempts < MAX_ATTEMPTS:
            state = QUEUED
            next_at = t + backoff
        else:
            state = FAILED
            why = (f"gave up after {attempts} attempts: {why}" if why
                   else f"gave up after {attempts} attempts")
            # A provider that refused three times in a row is still cooling:
            # the chain stays held for the backoff it would have waited
            # (`cooling_chains`), so the next contract does not walk into
            # the same outage the moment this one gives up.
            if code in PROVIDER_CODES:
                next_at = t + backoff
    else:
        state = FAILED
    engine.execute(
        "UPDATE discovery_queue SET state=?, finished_at=?, run_id=?, "
        "error=?, outcome=?, retryable=?, attempts=?, next_at=?, "
        "holders=?, holders_read=?, "
        "started_at=CASE WHEN ?='QUEUED' THEN NULL ELSE started_at END "
        "WHERE id=?",
        (state, t if state in TERMINAL else None, run_id,
         (str(why)[:300] if why and code not in SO.SUCCESS else None),
         code, 1 if oc.get("retryable") else 0, attempts, next_at,
         holders, holders_read, state, int(queue_id)), write=True)
    # CANCEL STOPS THE CONTRACT IN FLIGHT TOO (the review): it finished
    # after the person pressed Cancel, so a retryable ending must not put it
    # back in the line under a panel that says "cancelled". Its outcome is
    # kept (the last try's words); Retry puts it back.
    # Decided AFTER the write, by one conditional UPDATE, never by a read
    # before it: a Cancel landing between that read and the write left the
    # row QUEUED under a cancelled job -- never claimed, never retried, and
    # "already queued" to every later press (the review). `cancel` marks the
    # job before its rows, so whichever lands second sees the other.
    if state == QUEUED and row.get("job_id"):
        if engine.affected(
                "UPDATE discovery_queue SET state=?, finished_at=?, "
                "next_at=NULL, error=? WHERE id=? AND state=? AND job_id IN "
                "(SELECT id FROM discovery_jobs WHERE state=?)",
                (CANCELLED, t, ("cancelled while it was being scanned"
                                + (f"; last try: {why}" if why else ""))[:300],
                 int(queue_id), QUEUED, JOB_CANCELLED)):
            state = CANCELLED
    return state


#: A waiting row's reason when its job is cancelled: one that was asked
#: before (it carries an outcome -- a retry backing off, a quota wait) was
#: not "cancelled before it was scanned".
_CANCELLED_WAITING = ("CASE WHEN outcome IS NULL THEN 'cancelled before it "
                      "was scanned' ELSE 'cancelled while it waited to be "
                      "asked again' END")


@safe(0)
def recover() -> int:
    """At boot: every row RUNNING when the last process died goes back to
    QUEUED (its attempt is not counted -- the restart, not the token, ended
    it). Resumable, never lost, never shown running by a dead process.

    EXCEPT a row of a job a person CANCELLED (the review): Cancel pressed
    while it was being scanned, then a deploy restarted the process before
    the scan ended. Put back to QUEUED it was never claimed (`claim_next`
    skips a cancelled job's rows), Retry did not see it (not FAILED, not
    CANCELLED) and every later press called it "already queued" -- for
    good. It is CANCELLED, like the waiting rows Cancel stopped; and any
    row an older process left QUEUED under a cancelled job is settled too.
    Returns how many went back in the line (the boot log's words)."""
    t = _now()
    in_cancelled = ("job_id IN (SELECT id FROM discovery_jobs "
                    "WHERE state=?)")
    engine.affected(
        "UPDATE discovery_queue SET state=?, finished_at=?, next_at=NULL, "
        "error='cancelled while it was being scanned; the restart ended the "
        "scan' WHERE state=? AND " + in_cancelled,
        (CANCELLED, t, RUNNING, JOB_CANCELLED))
    engine.affected(
        "UPDATE discovery_queue SET state=?, finished_at=?, next_at=NULL, "
        "error=" + _CANCELLED_WAITING + " WHERE state=? AND " + in_cancelled,
        (CANCELLED, t, QUEUED, JOB_CANCELLED))
    return engine.affected(
        "UPDATE discovery_queue SET state=?, started_at=NULL WHERE state=?",
        (QUEUED, RUNNING))


# ----------------------------------------------------------------- jobs --

def _job(job_id: int) -> dict | None:
    return engine.one("SELECT * FROM discovery_jobs WHERE id=?",
                      (int(job_id),))


def active_job(*, kinds: tuple | None = None) -> dict | None:
    """The newest job still running, of `kinds` when given. One Rescan job
    is ACTIVE at a time (a second press joins it); a BULK scan is its own
    job beside it (`enqueue_bulk_scans`), so its report covers exactly
    what was pasted."""
    if kinds:
        return engine.one(
            "SELECT * FROM discovery_jobs WHERE state=? AND kind IN ("
            + ",".join("?" * len(kinds)) + ") ORDER BY id DESC LIMIT 1",
            (JOB_ACTIVE, *kinds))
    return engine.one("SELECT * FROM discovery_jobs WHERE state=? "
                      "ORDER BY id DESC LIMIT 1", (JOB_ACTIVE,))


def latest_job() -> dict | None:
    return engine.one("SELECT * FROM discovery_jobs ORDER BY id DESC LIMIT 1")


#: Rescan all's skip reasons for a contract read recently (`_recent_reliable`).
FRESH_COMPLETE = "rescanned recently with a complete result"
WALK_OWED = "top traders still being walked"


def _recent_reliable(pairs: list) -> dict:
    """{(chain, token): skip reason} for contracts whose LATEST holder scan
    finished inside `fresh_seconds()`:

      * FRESH_COMPLETE -- its CONTRACT outcome (`scan_outcome.combine`:
        the stored holder outcome with what became of its walk) is COMPLETE,
        or an EMPTY that is an answer. Not PARTIAL (a failed walk, or one a
        refusal cut short -- `walk_links`' `stopped`), and not an EMPTY that
        says itself it is worth asking again (the EVM explorer's "returned
        no holders": `retryable`), which was counted reliable for 6h;
      * WALK_OWED -- its holders were read completely and its walk is still
        QUEUED or RUNNING: rescanning re-read the holders while the walk
        waited (every recent Solana scan, while the Helius allowance is
        used up). The walk lands on that scan; nothing to redo.

    Batched reads; a contract scanned before outcomes were stored is never
    "reliable" -- unknown is not complete -- and neither is one whose walk
    link nobody recorded."""
    from services import scan_outcome as SO
    window = fresh_seconds()
    if not pairs or window <= 0:
        return {}
    since = _now() - window
    want = {(c, t) for c, t in pairs}
    rows = engine.query(
        "SELECT id, chain, token, finished_at, stages FROM discovery_runs "
        "WHERE status='done' AND finished_at >= ? AND "
        "COALESCE(source,'DASHBOARD')<>'TOPTRADERS' ORDER BY id DESC",
        (since,)) or []
    latest: dict = {}
    for r in rows:
        k = (r["chain"], r["token"])
        if k in want and k not in latest:
            latest[k] = r
    if not latest:
        return {}
    from services import wallet_discovery as _wd
    links = _wd.walk_links([int(r["id"]) for r in latest.values()])
    out = {}
    for k, r in latest.items():
        st = engine.decode(r.get("stages")) or {}
        st = st if isinstance(st, dict) else {}
        oc = st.get("outcome") if isinstance(st.get("outcome"), dict) else {}
        if oc.get("code") not in SO.SUCCESS:
            continue
        link = links.get(int(r["id"])) or {}
        if not str(link.get("state") or ""):
            continue                   # no walk link at all: unknown
        contract = SO.combine(oc, link)
        if contract.get("pending"):
            out[k] = WALK_OWED
            continue
        if contract.get("code") not in SO.SUCCESS:
            continue
        if contract.get("code") == SO.EMPTY and contract.get("retryable"):
            continue
        out[k] = FRESH_COMPLETE
    return out


def rescan_all_items() -> tuple[list, set]:
    """Rescan all's set, and which of it is FAILED-ONLY: (items, {(chain,
    token)}). Every contract the ledger lists (`all_scanned_contracts`, the
    set the page's list counts) AND the contracts whose every scan failed
    for a reason worth asking again (`retryable_failed_contracts`) that the
    list does not hold (the review): the list is the FINISHED scans, so a
    Solana /scan refused by the used-up Helius allowance was never
    revisited -- the very contracts a rescan is for.

    ONE function for the press (`create_job`) and the count the button
    shows (`failed_only_count`): the button's number and the set behind it
    were two queries once, and drifted."""
    from services import wallet_discovery as WD
    items = list(WD.all_scanned_contracts() or [])

    def key(i):
        chain = (i.get("chain") or "").strip().lower()
        raw = (i.get("token") or "").strip()
        return (chain, norm_address(chain, raw) if chain else raw)
    listed = {key(i) for i in items}
    extra = [i for i in (WD.retryable_failed_contracts() or [])
             if key(i) not in listed]
    return items + extra, {key(i) for i in extra}


def refused_chains() -> dict:
    """{chain: outcome} for each chain whose holder scan is refused NOW by
    something that does not reset on its own -- a key nobody set
    (`scan_outcome.blocked_now`, not retryable). A job would only FAIL those
    contracts, one by one, so the press skips them and says why (the
    qa-discovery audit, H3: Rescan all counted and queued every Solana
    contract while the page greyed each one's Rescan as "HELIUS_API_KEY not
    set"). A used-up ALLOWANCE is retryable and is not here: the job takes
    those contracts and holds them until it recovers (its blocker says so).
    Reads state only, never a request; {} when it cannot be read."""
    try:
        from services import scan_outcome as SO
        return {c: b for c, b in (SO.blocked_now() or {}).items()
                if isinstance(b, dict) and not b.get("retryable")}
    except Exception:                                        # noqa: BLE001
        return {}


@safe(None)
def failed_only_count() -> int | None:
    """How many contracts Rescan all takes beyond the listed ones (their
    every scan failed for a reason worth asking again) -- before the press's
    eligibility checks, like the list's own total. None when the read
    raised. (A failed-scan read that swallowed its error counts none here
    and the press, reading the same function, takes none either.)"""
    return len(rescan_all_items()[1])


@safe(None)
def refused_counts() -> dict | None:
    """Of Rescan all's set (`rescan_all_items`, the button's own), how many
    sit on a chain the press skips NOW (`refused_chains`): {"listed": n,
    "failed_only": m, "chains": {chain: short reason}}, so the button counts
    what it will queue -- never the contracts it would refuse. None when
    the read raised (the button then says nothing about it)."""
    refused = refused_chains()
    out = {"listed": 0, "failed_only": 0,
           "chains": {c: (b.get("short") or b.get("label") or "refused now")
                      for c, b in refused.items()}}
    if not refused:
        return out
    items, failed_keys = rescan_all_items()
    for it in items:
        chain = (it.get("chain") or "").strip().lower()
        if chain not in refused:
            continue
        raw = (it.get("token") or "").strip()
        k = (chain, norm_address(chain, raw) if chain else raw)
        out["failed_only" if k in failed_keys else "listed"] += 1
    return out


@safe(dict)
def create_job(items: list | None = None, *, all_contracts: bool = False,
               requested_by: str | None = None,
               skip_refused: bool = False) -> dict:
    """Rescan all (`all_contracts`) or the ticked contracts, as ONE job.

    ELIGIBLE = a chain Discovery can run (`wallet_discovery.
    chain_supported`), a well-formed address (`address_problem`), not
    already waiting or running (in this queue, or as a holder scan somebody
    pressed -- `running_scans`), and not rescanned inside `fresh_seconds()`
    with a reliable complete result (`_recent_reliable` -- identical work
    is skipped, and said). Everything skipped is counted by reason with a
    few examples. While a job is ACTIVE a second press JOINS it (its new
    eligible contracts are added; nothing already queued moves), so the
    job is idempotent and pressing twice never doubles the work."""
    from services import wallet_discovery as WD
    from audit import chains as _chains
    failed_keys: set = set()
    if all_contracts:
        items, failed_keys = rescan_all_items()
    seen, cand = set(), []
    for it in items or []:
        chain = (it.get("chain") or "").strip().lower()
        raw = (it.get("token") or "").strip()
        token = norm_address(chain, raw) if chain else raw
        if not token or (chain, token) in seen:
            continue
        seen.add((chain, token))
        cand.append({"chain": chain, "token": token,
                     "symbol": it.get("symbol")})
    skipped: dict = {}

    def skip(it, reason):
        s = skipped.setdefault(reason, {"count": 0, "examples": [],
                                        "items": []})
        s["count"] += 1
        s["items"].append(it)
        if len(s["examples"]) < SKIP_EXAMPLES:
            s["examples"].append({"chain": it["chain"], "token": it["token"],
                                  "symbol": it.get("symbol")})

    # A Rescan press joins the active RESCAN job, never a bulk scan's: the
    # bulk job's report is what was pasted, nothing else.
    job = active_job(kinds=(JOB_ALL, JOB_SELECTED))
    joined = job is not None
    # JOINING IS NOT RETRYING. A contract already in the ACTIVE job -- done,
    # failed, waiting -- stays as it is: re-queueing it from a second press
    # wiped its outcome inside the same job ("1 of 6 processed" after 3)
    # and ran it twice. Retry is the button for failures.
    in_job = set()
    if job:
        in_job = {(r["chain"], r["token"]) for r in engine.query(
            "SELECT chain, token FROM discovery_queue WHERE job_id=?",
            (int(job["id"]),)) or []}
    eligible = []
    live = {(r["chain"], r["token"]) for r in engine.query(
        "SELECT chain, token FROM discovery_queue WHERE state IN (?,?)",
        LIVE) or []}
    # A holder scan of it running RIGHT NOW (a person's press) is the same
    # read: asking again would read the same holders twice in a minute.
    scanning = {(s["chain"], s["token"])
                for s in (WD.running_scans(limit=200) or [])}
    # `skip_refused` (the page's two buttons): a chain refused NOW by a key
    # nobody set -- every contract on it would fail in turn (H3) -- is
    # skipped by that refusal's short words, the set `refused_counts` takes
    # off the button's number.
    refused = refused_chains() if skip_refused else {}
    for it in cand:
        k = (it["chain"], it["token"])
        if k in in_job:
            skip(it, IN_JOB)
            continue
        ok, why = WD.chain_supported(it["chain"])
        if not ok:
            skip(it, "unsupported chain")
            continue
        if it["chain"] in refused:
            b = refused[it["chain"]]
            skip(it, b.get("short") or b.get("label") or "refused now")
            continue
        ch = _chains.BY_KEY.get(it["chain"])
        if WD.address_problem(ch, it["token"]):
            skip(it, "invalid address")
            continue
        if k in live:
            skip(it, "already queued")
            continue
        if k in scanning:
            skip(it, "being scanned right now")
            continue
        eligible.append(it)
    fresh = _recent_reliable([(i["chain"], i["token"]) for i in eligible])
    todo = []
    for it in eligible:
        reason = fresh.get((it["chain"], it["token"]))
        if reason:
            skip(it, reason)
        else:
            todo.append(it)
    n_skipped = sum(s["count"] for s in skipped.values())
    if job:
        job_id = int(job["id"])
    elif not todo:
        # A PRESS WITH NOTHING TO DO OPENS NO JOB (the review). It used to
        # open one anyway, finalized at once as "completed -- 0 of 0
        # rescanned with a complete result" in green, replacing the last
        # real job's summary and its Retry button. The reasons are said to
        # the person who pressed; nothing is stored.
        return {"ok": True, "job_id": None, "joined": False,
                "requested": len(cand), "added": 0, "already_queued": 0,
                "failed_only": 0, "skipped": n_skipped,
                "skipped_by_reason": {k: v["count"]
                                      for k, v in skipped.items()}}
    else:
        job_id = engine.returning_id(
            "INSERT INTO discovery_jobs(kind,state,requested_by,created_at,"
            "asked,total,skipped,skipped_detail) VALUES(?,?,?,?,?,?,?,?)",
            (JOB_ALL if all_contracts else JOB_SELECTED, JOB_ACTIVE,
             requested_by, _now(), 0, 0, 0, engine.encode({})))
        if not job_id:
            return {"ok": False, "error": "the store would not open a job"}
    got = enqueue(todo, requested_by=requested_by, job_id=job_id) or {}
    # A CANCEL FROM ANOTHER TAB between reading the active job and the
    # enqueue left these rows QUEUED under a cancelled job: never claimed,
    # never retried, every later press "already queued" (the final review).
    # Re-read the job AFTER the rows exist and stop them as `cancel` would:
    # either cancel's row update saw them, or this sees the cancelled job.
    if (_job(job_id) or {}).get("state") != JOB_ACTIVE:
        engine.execute(
            "UPDATE discovery_queue SET state=?, finished_at=?, next_at=NULL, "
            "error=" + _CANCELLED_WAITING + " WHERE job_id=? AND state=?",
            (CANCELLED, _now(), int(job_id), QUEUED), write=True)
    added = int(got.get("added") or 0)
    # OF THE ADDED, never of the asked (the review): counted before the
    # dedup and the eligibility checks, "(incl. 3 whose every scan
    # failed...)" sat inside "1 of 9 queued" beside contracts that were
    # then skipped -- already queued, in the job, a bad address.
    failed_only = sum(1 for k in (got.get("added_keys") or [])
                      if tuple(k) in failed_keys)
    # THE JOB'S SKIPS COUNT EACH CONTRACT ONCE, whichever press skipped it
    # (`_keys`, never served): pressed twice, "10 skipped" sat beside 9
    # contracts. One added since is no longer skipped; one already in the
    # job was never skipped from it.
    cur = _job(job_id) or {}
    prev = engine.decode(cur.get("skipped_detail")) or {}
    prev = prev if isinstance(prev, dict) else {}
    keys = prev.get("_keys") if isinstance(prev.get("_keys"), dict) else {}
    for it in todo:
        keys.pop(f"{it['chain']}:{it['token']}", None)
    for reason, s in skipped.items():
        if reason == IN_JOB:
            continue
        for it in s["items"]:
            keys.setdefault(f"{it['chain']}:{it['token']}", reason)
    detail: dict = {"_keys": keys}
    for key, reason in keys.items():
        d = detail.setdefault(reason, {"count": 0, "examples": []})
        d["count"] += 1
        if len(d["examples"]) < SKIP_EXAMPLES:
            chain, _, token = key.partition(":")
            d["examples"].append({"chain": chain, "token": token})
    total = int(engine.scalar("SELECT COUNT(*) AS n FROM discovery_queue "
                              "WHERE job_id=?", (job_id,), default=0) or 0)
    engine.execute(
        "UPDATE discovery_jobs SET asked=?, total=?, skipped=?, "
        "skipped_detail=? WHERE id=?",
        (total + len(keys), total, len(keys), engine.encode(detail), job_id),
        write=True)
    wake()
    return {"ok": True, "job_id": job_id, "joined": joined,
            "requested": len(cand), "added": added,
            "already_queued": int(got.get("already_queued") or 0),
            # Of `added`: contracts with no finished scan, whose newest
            # scan failed for a reason worth asking again.
            "failed_only": failed_only,
            "skipped": n_skipped,
            "skipped_by_reason": {k: v["count"] for k, v in skipped.items()}}


# ----------------------------------------------------------- bulk scan --
#
# BULK SCAN (owner, 2026-10-17: "paste any number of contract addresses at
# once and have RayTrack scan them sequentially (one by one) in the
# background"). The same queue, worker and guards as Rescan all -- one
# contract at a time, GAP_SECONDS apart, Solana held while the Helius
# allowance is used up (`scan_outcome.helius_block`), a cooling provider's
# chain held -- as ONE job of kind BULK per paste, never joined by a Rescan
# press, so its report says what was pasted and nothing else. Each row runs
# in the pasted MODE: "both" (holders + the top-traders walk, queued behind
# every person's ask), "notable" (holders only) or "traders" (the walk
# alone, Solana only). Everything a scan finds -- notable wallets, plays,
# candidates -- is saved by the scan itself (`wallet_discovery.run_pipeline`
# / `top_traders`), exactly as a single /scan saves it.

JOB_BULK = "BULK"
#: A contract scanned this recently is fresh: the paste skips it (and says
#: so) unless forced. Shorter than Rescan all's 6h because a paste is a
#: person asking NOW.
BULK_FRESH_S = 900
#: The paste's words for a mode -> the scan's (`wallet_discovery.SCAN_MODES`).
BULK_MODES = {"both": "both", "holders": "notable", "notable": "notable",
              "traders": "traders"}
BULK_MODE_WORDS = {"both": "Holders + Top Traders", "notable": "Notable Holders",
                   "traders": "Top Traders"}
#: Per-token lines a bulk job's status carries (the Telegram card shows
#: fewer; the rest are counted).
BULK_TOKENS_SHOWN = 60
SCANNED_RECENTLY = "scanned in the last 15 minutes"
EVM_TRADERS = "top traders are Solana-only"


def bulk_chain(address: str, chain_hint: str | None = None,
               resolved: dict | None = None) -> str | None:
    """The chain a pasted address is scanned on. Base58 is Solana whatever
    the hint says; an 0x address takes what the caller RESOLVED for it (the
    index / explorers, `audit.evm.resolve_chain`), else an EVM hint, else
    the chain the store's evidence names, else the one labelled default
    (`audit.chains.chain_for`) -- never Solana."""
    from audit import chains as _chains
    a = (address or "").strip()
    if not a.lower().startswith("0x"):
        return "solana" if a else None
    hint = (chain_hint or "").strip().lower() or None
    hint = hint if hint and hint != "solana" else None
    stored = None
    try:
        from data import chain_repair as _cr
        stored = _cr.stored_chain(a)
    except Exception:                                        # noqa: BLE001
        stored = None
    got = (resolved or {}).get(a) or (resolved or {}).get(a.lower())
    return _chains.chain_for(a, got, hint, stored)


def _scanned_recently(pairs: list, window: int) -> set:
    """(chain, token) whose latest holder scan or walk FINISHED inside
    `window` -- one read."""
    if not pairs or window <= 0:
        return set()
    want = {(c, t) for c, t in pairs}
    rows = engine.query(
        "SELECT chain, token FROM discovery_runs WHERE status='done' AND "
        "finished_at >= ?", (_now() - window,)) or []
    return {(r["chain"], r["token"]) for r in rows
            if (r["chain"], r["token"]) in want}


@safe(dict)
def enqueue_bulk_scans(addresses: list, chain_hint: str | None = None,
                       scan_mode: str = "both", requested_by: str = "owner",
                       *, force: bool = False, resolved: dict | None = None,
                       meta: dict | None = None) -> dict:
    """Queue every pasted address as ONE BULK job, scanned one by one.

    Order is the paste's (duplicates already dropped by the parser, again
    here by (chain, token)). Skipped, by reason and never silently: an
    unsupported chain, an invalid address, a walk asked for an EVM
    contract, one already queued or being scanned right now, and -- unless
    `force` -- one scanned in the last BULK_FRESH_S ("already fresh"). A
    paste with nothing to do opens no job. Returns the job id as
    `batch_id`."""
    from services import wallet_discovery as WD
    from audit import chains as _chains
    mode = BULK_MODES.get((scan_mode or "both").strip().lower())
    if not mode:
        return {"ok": False, "error": f"unknown scan mode {scan_mode!r}"}
    seen, cand = set(), []
    for a in addresses or []:
        a = (a or "").strip()
        chain = bulk_chain(a, chain_hint, resolved)
        token = norm_address(chain, a) if chain else a
        if not token or (chain, token) in seen:
            continue
        seen.add((chain, token))
        cand.append({"chain": chain or "", "token": token, "address": a})
    skipped: dict = {}

    def skip(it, reason):
        s = skipped.setdefault(reason, {"count": 0, "examples": []})
        s["count"] += 1
        if len(s["examples"]) < SKIP_EXAMPLES:
            s["examples"].append({"chain": it["chain"], "token": it["token"]})
        it["skipped"] = reason

    live = {(r["chain"], r["token"]) for r in engine.query(
        "SELECT chain, token FROM discovery_queue WHERE state IN (?,?)",
        LIVE) or []}
    scanning = {(x["chain"], x["token"])
                for x in (WD.running_scans(limit=200) or [])}
    eligible = []
    for it in cand:
        k = (it["chain"], it["token"])
        ok, _why = WD.chain_supported(it["chain"]) if it["chain"] else (False, None)
        if not ok:
            skip(it, "unsupported chain")
            continue
        if WD.address_problem(_chains.BY_KEY.get(it["chain"]), it["token"]):
            skip(it, "invalid address")
            continue
        if mode == "traders" and it["chain"] != "solana":
            skip(it, EVM_TRADERS)
            continue
        if k in live:
            skip(it, "already queued")
            continue
        if k in scanning:
            skip(it, "being scanned right now")
            continue
        eligible.append(it)
    fresh = set() if force else _scanned_recently(
        [(i["chain"], i["token"]) for i in eligible], BULK_FRESH_S)
    todo = []
    for it in eligible:
        if (it["chain"], it["token"]) in fresh:
            skip(it, SCANNED_RECENTLY)
        else:
            todo.append(it)
    n_skipped = sum(v["count"] for v in skipped.values())
    out = {"ok": True, "batch_id": None, "mode": mode,
           "mode_words": BULK_MODE_WORDS[mode], "requested": len(cand),
           "queued_count": 0, "skipped_count": n_skipped,
           "skipped_by_reason": {k: v["count"] for k, v in skipped.items()},
           "addresses": [{"chain": i["chain"], "token": i["token"],
                          "skipped": i.get("skipped")} for i in cand]}
    if not todo:
        return out
    job_id = engine.returning_id(
        "INSERT INTO discovery_jobs(kind,state,requested_by,created_at,asked,"
        "total,skipped,skipped_detail,mode,meta) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (JOB_BULK, JOB_ACTIVE, requested_by, _now(), len(cand), 0, n_skipped,
         engine.encode({k: v for k, v in skipped.items()}), mode,
         engine.encode({**(meta or {}), "force": bool(force),
                        "chain_hint": chain_hint})))
    if not job_id:
        return {**out, "ok": False, "error": "the store would not open a job"}
    got = enqueue(todo, requested_by=requested_by, job_id=job_id,
                  mode=None if mode == "both" else mode) or {}
    total = int(engine.scalar("SELECT COUNT(*) AS n FROM discovery_queue "
                              "WHERE job_id=?", (job_id,), default=0) or 0)
    engine.execute("UPDATE discovery_jobs SET total=? WHERE id=?",
                   (total, job_id), write=True)
    wake()
    return {**out, "batch_id": int(job_id),
            "queued_count": int(got.get("added") or 0),
            "already_queued": int(got.get("already_queued") or 0)}


def set_job_meta(job_id: int, **fields) -> None:
    """Merge `fields` into a job's `meta` (the Telegram status message, the
    last progress edit, when it was reported)."""
    row = engine.one("SELECT meta FROM discovery_jobs WHERE id=?", (int(job_id),))
    cur = engine.decode((row or {}).get("meta")) or {}
    cur = cur if isinstance(cur, dict) else {}
    cur.update(fields)
    engine.execute("UPDATE discovery_jobs SET meta=? WHERE id=?",
                   (engine.encode(cur), int(job_id)), write=True)


@safe(None)
def requeue_later(queue_id: int, seconds: int, why: str) -> bool:
    """A RUNNING row back to QUEUED for `seconds`, NOT an attempt: a
    traders-only row whose walk could not start because another walk runs
    (one at a time) waits its turn."""
    return bool(engine.affected(
        "UPDATE discovery_queue SET state=?, started_at=NULL, next_at=?, "
        "error=? WHERE id=? AND state=?",
        (QUEUED, _now() + int(seconds), why, int(queue_id), RUNNING)))


@safe(None)
def bulk_report(job_id: int) -> dict | None:
    """What a bulk job's card says: progress, the figures, and one line per
    token -- from `job_status` and the rows (never a stored counter). The
    candidates figure is wallet_candidates CREATED since the job opened,
    every source (said so): a candidate is not stamped with the scan that
    found it."""
    job = _job(job_id)
    if not job:
        return None
    st = job_status(job) or {}
    rows = engine.query(
        "SELECT q.chain, q.token, q.symbol, q.state, q.holders, q.run_id, "
        "q.outcome, q.mode, r.symbol AS run_symbol FROM discovery_queue q "
        "LEFT JOIN discovery_runs r ON r.id = q.run_id WHERE q.job_id=? "
        "ORDER BY q.id", (int(job_id),)) or []
    cands = engine.scalar(
        "SELECT COUNT(*) AS n FROM wallet_candidates WHERE created_at >= ?",
        (int(job["created_at"]),), default=None)
    meta = engine.decode(job.get("meta")) or {}
    return {**{k: st.get(k) for k in (
        "id", "state", "total", "processed", "remaining", "succeeded",
        "partial", "failed", "cancelled", "skipped", "skipped_by_reason",
        "holders", "traders", "walks_pending", "current", "blocker")},
        "mode": job.get("mode") or "both",
        "mode_words": BULK_MODE_WORDS.get(job.get("mode") or "both"),
        "candidates": None if cands is None else int(cands),
        "meta": meta if isinstance(meta, dict) else {},
        "created_at": job.get("created_at"),
        "tokens": [{"chain": r["chain"], "token": r["token"],
                    "symbol": r.get("symbol") or r.get("run_symbol"),
                    "state": r["state"], "notable": r.get("holders"),
                    "run_id": r.get("run_id"), "outcome": r.get("outcome"),
                    "mode": r.get("mode") or "both"}
                   for r in rows[:BULK_TOKENS_SHOWN]],
        "tokens_more": max(0, len(rows) - BULK_TOKENS_SHOWN)}


@safe(list)
def bulk_jobs_to_report(now: int | None = None, every: int = 60) -> list:
    """Bulk jobs with a Telegram status message that is owed an edit: a
    FINISHED (or cancelled) job not yet reported, or an ACTIVE one whose
    last progress edit is older than `every` seconds and whose processed
    count moved. [(job_id, final)]."""
    t = int(now or _now())
    out = []
    for j in engine.query(
            "SELECT id, state, meta FROM discovery_jobs WHERE kind=? AND "
            "created_at >= ?", (JOB_BULK, t - 7 * 86400)) or []:
        meta = engine.decode(j.get("meta")) or {}
        if not isinstance(meta, dict) or not meta.get("chat_id") \
                or not meta.get("message_id") or meta.get("reported_at"):
            continue
        final = j["state"] in (JOB_FINISHED, JOB_CANCELLED)
        if final or t - int(meta.get("progress_at") or 0) >= every:
            out.append((int(j["id"]), final))
    return out


def _public_detail(raw) -> dict:
    """A job's skips as served: {reason: {count, examples}}, never the
    per-contract `_keys` it dedups with."""
    d = engine.decode(raw) if not isinstance(raw, dict) else raw
    if not isinstance(d, dict):
        return {}
    return {k: v for k, v in d.items()
            if not k.startswith("_") and isinstance(v, dict)}


@safe(dict)
def cancel(job_id: int) -> dict:
    """Stop a job: its WAITING contracts are CANCELLED (kept, with the
    reason), the one in flight finishes and is recorded. Walks already
    queued for finished contracts still run -- they are other people's
    queue rows by then, and a walk half asked is not undone."""
    job = _job(job_id)
    if not job:
        return {"ok": False, "error": "no such job"}
    t = _now()
    # THE JOB FIRST, THEN ITS ROWS. `finish` settles a row it put back in
    # the line only if the job already reads CANCELLED; with the rows first,
    # a finish landing between the two statements saw an ACTIVE job, wrote
    # QUEUED, and the job turned CANCELLED behind it -- a row nothing would
    # ever claim. This order leaves no gap: either `finish` sees the
    # cancelled job, or the row is QUEUED by the time the rows are stopped.
    engine.execute("UPDATE discovery_jobs SET state=?, cancelled_at=? "
                   "WHERE id=? AND state=?",
                   (JOB_CANCELLED, t, int(job_id), JOB_ACTIVE), write=True)
    n = engine.affected(
        "UPDATE discovery_queue SET state=?, finished_at=?, next_at=NULL, "
        "error=" + _CANCELLED_WAITING + " WHERE job_id=? AND state=?",
        (CANCELLED, t, int(job_id), QUEUED))
    return {"ok": True, "cancelled": n}


#: Names a ping lists per kind before "and N more".
ALPHA_NAMES = 3


def bulk_alpha_hit(job_id: int, run_id: int | None) -> dict | None:
    """THE INSTANT PING (owner, 2026-10-25): a token a bulk paste just
    scanned that a Good-wallet member or a tracked wallet HOLDS, said the
    moment its scan lands rather than in the end-of-batch summary.

    Holding = among the holders THIS run read (`discovery_wallets`, kept or
    not). Good = on the roster and meeting the rule today (`lapsed_at IS
    NULL`: a card says what a wallet is now); tracked = somebody tracks it
    (`personal.tracked_addresses`). None when neither, when the job is not a
    bulk paste, when the store did not answer, or when this token was
    already pinged for this job (a retried row says it once). Records the
    ping in the job's meta before returning, so a crash after it can only
    under-say, never repeat."""
    if not run_id:
        return None
    job = _job(int(job_id))
    if not job or job.get("kind") != JOB_BULK:
        return None
    run = engine.one("SELECT chain, token, symbol FROM discovery_runs WHERE id=?",
                     (int(run_id),))
    if not run:
        return None
    chain, token = run["chain"], run["token"]
    meta = engine.decode(job.get("meta")) or {}
    said = set(meta.get("alpha_pinged") or [])
    if f"{chain}:{token}" in said:
        return None
    holders = {r["wallet"] for r in engine.query(
        "SELECT wallet FROM discovery_wallets WHERE run_id=?", (int(run_id),)) or []}
    if not holders:
        return None
    marks = ",".join("?" for _ in holders)
    good = engine.query(
        f"SELECT wallet, label FROM wallet_roster WHERE chain=? AND "
        f"lapsed_at IS NULL AND wallet IN ({marks})", (chain, *holders)) or []
    try:
        import personal
        tracked = sorted(holders & set(personal.tracked_addresses(chain) or ()))
    except Exception:                                        # noqa: BLE001
        tracked = []
    if not good and not tracked:
        return None
    set_job_meta(int(job_id), alpha_pinged=sorted(said | {f"{chain}:{token}"}))
    try:
        from services import tracked_feed
        names = tracked_feed.names([g["wallet"] for g in good] + tracked) or {}
    except Exception:                                        # noqa: BLE001
        names = {}
    return {"batch_id": int(job_id), "chain": chain, "token": token,
            "symbol": run.get("symbol"),
            "good": [{"wallet": g["wallet"], "name": names.get(g["wallet"]),
                      "label": g.get("label")} for g in good],
            "tracked": [{"wallet": w, "name": names.get(w)} for w in tracked],
            "chat_id": meta.get("chat_id")}


def cancel_batch(job_id: int | None = None) -> dict:
    """CANCEL A BULK SCAN (owner, 2026-10-25: a Cancel Batch button and
    /cancelscan). `job_id` names it; none = the newest bulk job still
    running. Only a BULK job -- Rescan all has its own Cancel on its card
    and is not stopped by a paste's control. The same `cancel` underneath:
    waiting contracts are CANCELLED (kept, with the reason), the one being
    scanned finishes and is recorded."""
    if job_id is not None:
        job = _job(int(job_id))
        if not job or job.get("kind") != JOB_BULK:
            return {"ok": False, "error": "no such bulk scan"}
    else:
        job = active_job(kinds=(JOB_BULK,))
        if not job:
            return {"ok": False, "error": "no bulk scan is running"}
    if job.get("state") != JOB_ACTIVE:
        return {"ok": False, "error": "that bulk scan has already ended",
                "batch_id": int(job["id"])}
    out = cancel(int(job["id"]))
    return {**out, "batch_id": int(job["id"])}


def _partition_partial(rows: list) -> tuple[list, list]:
    """The job's DONE rows that are PARTIAL, split by WHAT is missing:
    (holder rows -- the holder read itself was partial: read the holders
    again; walk rows -- holders read, the walk failed or a refusal cut it
    short: ask the walk again, never re-read the holders). Decided per row
    from the holder outcome combined with its walk (`scan_outcome.combine`),
    over EVERY row, not the page's first FAILURES_SHOWN."""
    from services import scan_outcome as SO
    from services import wallet_discovery as _wd
    walks = _wd.walk_links([r["run_id"] for r in rows if r.get("run_id")])
    holder_rows, walk_rows = [], []
    for r in rows:
        own = _row_outcome(r) or {}
        if own.get("code") == SO.PARTIAL:
            holder_rows.append(r)
            continue
        w = walks.get(int(r["run_id"])) if r.get("run_id") else None
        if SO.combine(own, w).get("code") == SO.PARTIAL:
            walk_rows.append(r)
    return holder_rows, walk_rows


def _retryable_sql() -> str:
    """The FAILED rows Retry puts back: a permanent failure (invalid
    address, unsupported chain, a key nobody set -- `retryable` 0) is not
    one of them. A row from before the column has NULL: unknown, retried."""
    return "(state=? AND COALESCE(retryable,1)=1)"


@safe(dict)
def retry(job_id: int, *, skip_refused: bool = False) -> dict:
    """Resume a job: its retryable FAILED contracts and its CANCELLED ones go
    back in the line with their attempts cleared; a PARTIAL one gets back
    only what it is missing -- its walk asked again when the holders were
    read (`top_traders_queue.reask`), its holders read again when that read
    was the partial half. The job is ACTIVE again until they end, and its
    elapsed time and throughput restart (`resumed_at`).

    The review's rules: a permanent failure stays FAILED (a re-run spent
    Helius calls on mints that do not exist); retrying a PARTIAL contract
    re-read its holders when only the walk had failed; and a job is
    resumed only while no other is running -- a resumed row of a job left
    CANCELLED would never be claimed."""
    job = _job(job_id)
    if not job:
        return {"ok": False, "error": "no such job", "status": 404}
    other = active_job()
    if other is not None and int(other["id"]) != int(job_id):
        return {"ok": False, "status": 409,
                "error": f"rescan job #{other['id']} is running; retry this "
                         f"one when it has ended"}
    from services import top_traders_queue as _ttq
    # `skip_refused` (the page's Retry): a chain refused NOW by a key nobody
    # set stays as it is -- every row on it would fail again (the
    # qa-discovery audit, M1); `job_status.retry_held` counts them, and the
    # button's N leaves them out.
    refused = sorted(refused_chains()) if skip_refused else []
    done = [r for r in engine.query("SELECT * FROM discovery_queue WHERE "
                                    "job_id=? AND state=?",
                                    (int(job_id), DONE)) or []
            if r.get("chain") not in refused]
    holder_partial, walk_partial = _partition_partial(done)
    t = _now()
    held_sql = (" AND chain NOT IN (" + ",".join("?" * len(refused)) + ")"
                if refused else "")
    n = engine.affected(
        "UPDATE discovery_queue SET state=?, requested_at=?, attempts=0, "
        "next_at=NULL, started_at=NULL, finished_at=NULL, error=NULL "
        "WHERE job_id=? AND (" + _retryable_sql() + " OR state=?)" + held_sql,
        (QUEUED, t, int(job_id), FAILED, CANCELLED, *refused))
    for r in holder_partial:
        n += engine.affected(
            "UPDATE discovery_queue SET state=?, requested_at=?, attempts=0, "
            "next_at=NULL, started_at=NULL, finished_at=NULL, error=NULL, "
            "run_id=NULL WHERE id=? AND state=?",
            (QUEUED, t, int(r["id"]), DONE))
    walks = 0
    for r in walk_partial:
        # The holders WERE read: the row stays DONE on its run, and the
        # walk is asked again for that same run. The job reads "walks
        # still to finish" until it lands (`job_status`).
        if _ttq.reask(int(r["run_id"]), r["chain"], r["token"],
                      origin=_ttq.RESCAN):
            walks += 1
    if n or walks:
        engine.execute(
            "UPDATE discovery_jobs SET state=?, finished_at=NULL, "
            "cancelled_at=NULL, summary=NULL, resumed_at=? WHERE id=?",
            (JOB_ACTIVE, t, int(job_id)), write=True)
        wake()
        if walks:
            _ttq.kick()
    return {"ok": True, "requeued": n + walks, "rescans": n, "walks": walks}


def _span_words(sec: float) -> str:
    """A span in a few characters for a sentence: 45s, 3m, 2h 05m."""
    s = max(0, int(round(sec)))
    if s < 90:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    return f"{s // 3600}h {(s % 3600) // 60:02d}m"


def _row_outcome(r: dict) -> dict | None:
    from services import scan_outcome as SO
    code = r.get("outcome")
    if not code:
        if r.get("state") == DONE:
            return SO.outcome(SO.COMPLETE)
        return None
    return SO.outcome(code, r.get("error"),
                      retryable=bool(r.get("retryable")),
                      helius=code == SO.QUOTA_OR_KEY
                      and "helius" in str(r.get("error") or "").lower())


def _explain(failures: list, blocker: dict | None = None, *,
             live: bool = False) -> None:
    """Each failure -- and the blocker -- in ONE sentence (Track D,
    2026-10-14: what happened, what was preserved, the action), the job's
    own retry named. "Preserved" is said only for a contract with a saved
    result (`wallet_discovery.good_scans_of`, one batched read); a failed
    read of it says neither. The raw why stays on the row, for the page's
    collapsed technical details. `live`: the job is still running, so its
    Retry is not offered yet (`retry` answers 409 while it is ACTIVE) --
    the sentence sends a person to the row's own Rescan, and to Retry once
    the job has finished (the Track D review: "press Retry" pointed at a
    button the page does not draw while the job runs)."""
    from services import scan_outcome as SO
    try:
        from services import wallet_discovery as _wd
        kept = _wd.good_scans_of([(f.get("chain"), f.get("token"))
                                  for f in failures]) if failures else {}
    except Exception:                                        # noqa: BLE001
        kept = None
    for f in failures:
        oc = SO.outcome(f.get("code") or SO.INTERNAL_ERROR, f.get("why"),
                        retryable=bool(f.get("retryable")),
                        helius=bool(f.get("helius")))
        gid = (kept or {}).get((f.get("chain"), f.get("token")))
        # Every listed row has ENDED (FAILED, or a partial that is done):
        # the job's Retry asks again, never the job by itself.
        ctx = dict(in_job=True, gave_up=True, job_live=live,
                   preserved=(None if kept is None else bool(gid)))
        f["sentence"] = SO.sentence(oc, **ctx)
        # The line without its action: the page says the action itself on
        # a chain refused NOW ("Rescan it here" beside a greyed Rescan).
        f["fact"] = SO.sentence(oc, act=False, **ctx)
        f["severity"] = SO.severity(oc)
        f["preserved_run_id"] = gid
    if isinstance(blocker, dict) and blocker.get("code"):
        blocker["sentence"] = SO.sentence(blocker, in_job=True)
        blocker["severity"] = SO.severity(blocker)


@safe(None)
def job_status(job: dict | None) -> dict | None:
    """One job's live progress, from its rows and their walks (never a
    stored counter). States: queued / running / paused / completed /
    partial / failed / cancelled -- a job with nothing left to do is never
    running; partial is never completed."""
    from services import scan_outcome as SO
    if not job:
        return None
    t = _now()
    rows = engine.query("SELECT * FROM discovery_queue WHERE job_id=? "
                        "ORDER BY id", (int(job["id"]),)) or []
    from services import wallet_discovery as _wd
    walks = _wd.walk_links([r.get("run_id") for r in rows
                            if r.get("run_id")])
    counts = {QUEUED: 0, RUNNING: 0, DONE: 0, FAILED: 0, CANCELLED: 0}
    by_outcome: dict = {}
    succeeded = partial = failed = pending_walks = 0
    # What Retry would put back (`retry`): retryable failures, partials and
    # cancelled rows -- never a permanent failure (the button counted them).
    # `retry_held`: how many of them sit on a chain refused NOW by a key
    # nobody set (`refused_chains`, the qa-discovery audit M1: "Retry 2" over
    # a Solana row whose own Rescan was greyed). The page's Retry asks to
    # skip those (`retry(skip_refused=True)`) and counts N without them.
    retryable_n = 0
    retry_held = 0
    refused = refused_chains()
    holders = holders_read = 0
    traders_by_walk: dict = {}
    failures: list = []
    current = None
    waiting_retry: list = []
    queued_solana = 0
    # When each finished walk the job's contracts asked for ended: a job
    # waits for its walks, so it ends when the last of them does -- and a
    # Retry that only asked walks again ends on those, never on its rows'
    # original finish (it read "took 0s", ending before it resumed).
    walk_ends: list = []
    for r in rows:
        st = str(r.get("state") or "")
        counts[st] = counts.get(st, 0) + 1
        if st == CANCELLED or (st == FAILED and (
                r.get("retryable") is None or int(r["retryable"]))):
            retryable_n += 1
            if r.get("chain") in refused:
                retry_held += 1
        if st == RUNNING:
            current = {"chain": r["chain"], "token": r["token"],
                       "symbol": r.get("symbol"),
                       "started_at": r.get("started_at"),
                       "stage": "reading holders"}
        if st == QUEUED:
            if r.get("chain") == "solana":
                queued_solana += 1
            if r.get("next_at") and int(r["next_at"]) > t:
                waiting_retry.append(r)
        if st not in (DONE, FAILED):
            continue
        holders += int(r.get("holders") or 0)
        holders_read += int(r.get("holders_read") or 0)
        w = walks.get(int(r["run_id"])) if r.get("run_id") else None
        if w and w.get("traders") is not None and w.get("walk_run_id"):
            traders_by_walk[int(w["walk_run_id"])] = int(w["traders"])
        if w and w.get("finished_at") and str(w.get("state") or "").upper() \
                not in ("QUEUED", "RUNNING"):
            walk_ends.append(int(w["finished_at"]))
        if st == FAILED:
            oc = _row_outcome(r) or SO.outcome(SO.INTERNAL_ERROR, r.get("error"))
        else:
            oc = SO.combine(_row_outcome(r), w)
        code = oc.get("code")
        by_outcome[code] = by_outcome.get(code, 0) + 1
        if oc.get("pending"):
            pending_walks += 1
            if w and str(w.get("state")).upper() == "RUNNING" and not current:
                current = {"chain": r["chain"], "token": r["token"],
                           "symbol": r.get("symbol"),
                           "started_at": None,
                           "stage": "walking its top traders"}
        if st == FAILED:
            failed += 1
        elif code == SO.PARTIAL:
            partial += 1
            retryable_n += 1
            if r.get("chain") in refused:
                retry_held += 1
        elif code in SO.SUCCESS:
            succeeded += 1
        if (st == FAILED or code == SO.PARTIAL) and len(failures) < FAILURES_SHOWN:
            failures.append({"id": r["id"], "chain": r["chain"],
                             "token": r["token"], "symbol": r.get("symbol"),
                             "code": code, "label": oc.get("label"),
                             "why": oc.get("why"),
                             "retryable": bool(oc.get("retryable")),
                             "helius": bool(oc.get("helius")),
                             "attempts": int(r.get("attempts") or 0),
                             "run_id": r.get("run_id")})
    total = len(rows)
    processed = counts[DONE] + counts[FAILED]
    live = counts[QUEUED] + counts[RUNNING]
    # THE BLOCKER (3.3: "the most useful current blocker"). The Helius
    # quota first -- it is what holds every Solana row and every walk --
    # then a row waiting out a backoff, then a chain held by a provider's
    # cooldown.
    blocker = None
    hb = SO.helius_block("queue") if queued_solana else None
    wb = SO.helius_block("walk") if pending_walks else None
    # The contracts held behind a cooling provider (`cooling_chains`): they
    # wait on the same refusal as a row backing off -- or on a contract
    # that GAVE UP, which is FAILED and so is no waiting row at all (the
    # review: "running", no blocker, nothing able to run for 4 minutes).
    cool = (cooling_detail(t) or {}) if counts[QUEUED] else {}
    backing = {int(r["id"]) for r in waiting_retry}
    held = [r for r in rows if r.get("state") == QUEUED
            and r.get("chain") in cool and int(r["id"]) not in backing]
    if hb or wb:
        blocker = dict(hb or wb)
    elif waiting_retry:
        first = min(waiting_retry, key=lambda r: int(r["next_at"]))
        code = first.get("outcome") or SO.PROVIDER_RATE_LIMITED
        blocker = {**SO.outcome(code, f"{len(waiting_retry)} contract(s) "
                                      f"waiting to retry after: "
                                      f"{first.get('error') or SO.LABELS.get(code, code)}"
                                      + (f"; {len(held)} more held on "
                                         f"{', '.join(sorted({str(r['chain']) for r in held}))} until "
                                         f"the provider has cooled down"
                                         if held else "")),
                   "retry_at": int(first["next_at"])}
    elif held:
        chains = sorted({str(r["chain"]) for r in held})
        src = min((cool[c] for c in chains), key=lambda d: int(d["until"]))
        code = src.get("outcome") or SO.PROVIDER_RATE_LIMITED
        blocker = {**SO.outcome(code, f"{len(held)} contract(s) held on "
                                      f"{', '.join(chains)} until the "
                                      f"provider has cooled down; the last "
                                      f"contract asked there ended: "
                                      f"{src.get('error') or SO.LABELS.get(code, code)}"),
                   "retry_at": int(src["until"])}
    starts = [int(r["started_at"]) for r in rows if r.get("started_at")]
    ends = [int(r["finished_at"]) for r in rows
            if r.get("finished_at") and r.get("state") in (DONE, FAILED)]
    started_at = min(starts + ends) if (starts or ends) else None
    # A RESUMED job (`retry` stamps `resumed_at`) is timed from the resume:
    # elapsed and throughput over the original run's rows put "1d elapsed"
    # and a day-long ETA span on a retry made the next morning. Only rows
    # that finished after it measure the speed.
    resumed = int(job.get("resumed_at") or 0) or None
    if resumed:
        ends_now = [e for e in ends if e >= resumed]
        starts_now = [s for s in starts if s >= resumed]
        began_now = min(starts_now + ends_now + [resumed])
    else:
        ends_now, began_now = ends, None
    # STATE, from what is left -- never a stored "running".
    if job.get("state") == JOB_CANCELLED and not counts[RUNNING]:
        state = "cancelled"
    elif live:
        if counts[RUNNING]:
            state = "running"
        elif hb and queued_solana == counts[QUEUED]:
            state = "paused"
        elif not processed:
            state = "queued"
        else:
            state = "running"
    elif pending_walks:
        state = "paused" if wb else "running"
    elif total == 0:
        state = "completed"
    elif failed and not succeeded and not partial:
        state = "failed"
    elif failed or partial:
        state = "partial"
    else:
        state = "completed"
    final = state in ("completed", "partial", "failed", "cancelled")
    finished_at = None
    if final:
        # The last thing the job waited for: a row, or a walk it asked. A
        # resumed job ends on what ended after the resume; if nothing it
        # knows of did, its end is unknown (None, no "took"), never the
        # original run's finish -- earlier than the resume itself.
        last = [e for e in ends + walk_ends if not resumed or e >= resumed]
        finished_at = (job.get("finished_at") or job.get("cancelled_at")
                       or (max(last) if last else None)
                       or (None if resumed else int(job["created_at"])))
    began = began_now or started_at or int(job["created_at"])
    elapsed = (None if final and finished_at is None
               else max(0, int((finished_at or t) - began)))
    # ETA FROM OBSERVED THROUGHPUT ONLY (3.3): contracts finished per second
    # since the first one started (since the resume, for a resumed job),
    # once ETA_MIN_SAMPLES have finished -- never a constant times the
    # queue, and none while paused.
    eta = None
    measured = len(ends_now)
    span = (max(ends_now) - began) if ends_now else 0
    eta_state = None
    on_hold = None
    if state == "running" and live and measured >= ETA_MIN_SAMPLES \
            and span > 0:
        # THE CONTRACT IN FLIGHT COUNTS (the Track D review, D9): the
        # estimate was waiting x the observed time per contract, and never
        # grew while the current one overran it -- "ETA about 2s" beside a
        # contract reading for 2m with 4 waiting. Each waiting contract
        # takes the observed time; the one being read takes what is left
        # of it. One running far past what a contract has taken puts the
        # estimate ON HOLD, with why -- a figure the job's own rows
        # contradict is not shown.
        per = span / measured
        flying = [max(0, t - int(r["started_at"])) if r.get("started_at")
                  else 0 for r in rows if r.get("state") == RUNNING]
        # Past twice the observed time AND ten seconds over it (so a
        # contract of a few seconds does not flap the estimate).
        over = [e for e in flying if e > max(2 * per, per + 10)]
        if over:
            eta_state = "on_hold"
            # In words a person reads (the qa-discovery audit, L2: "past
            # the 1s a contract has taken so far" read as an odd figure).
            on_hold = (f"on hold: the contract being read has run "
                       f"{_span_words(max(over))}; the ones before it took "
                       f"about {_span_words(per)} each")
        else:
            eta_state = "measured"
            eta = int(counts[QUEUED] * per
                      + sum(max(0.0, per - e) for e in flying))
    elif state in ("running", "queued"):
        eta_state = "warming"
    detail = _public_detail(job.get("skipped_detail"))
    _explain(failures, blocker,
             live=state in ("queued", "running", "paused"))
    return {
        "id": int(job["id"]), "kind": job.get("kind"), "state": state,
        # A bulk scan's mode (None = both, every Rescan job).
        "mode": job.get("mode"),
        "created_at": job.get("created_at"), "started_at": started_at,
        # Set once Retry resumed the job: elapsed and the ETA count from it.
        "resumed_at": resumed, "timed_from": began,
        "finished_at": finished_at, "elapsed_s": elapsed,
        "requested_by": job.get("requested_by"),
        "asked": job.get("asked"), "total": total,
        "processed": processed, "remaining": live,
        "succeeded": succeeded, "partial": partial, "failed": failed,
        "cancelled": counts[CANCELLED],
        "skipped": int(job.get("skipped") or 0),
        "skipped_by_reason": {k: v.get("count") for k, v in detail.items()},
        "skipped_detail": detail,
        "counts": counts, "by_outcome": by_outcome,
        "holders": holders, "holders_read": holders_read,
        # Traders the job's walks RANKED, each walk once (two contracts a
        # reused walk answered are one walk's traders, not two).
        "traders": sum(traders_by_walk.values()),
        "walks_pending": pending_walks,
        "retryable": retryable_n,
        "retry_held": ({"count": retry_held, "chains": {
            c: (b.get("short") or b.get("label") or "refused now")
            for c, b in refused.items()}} if retry_held else None),
        "eta_s": eta, "eta_state": eta_state, "eta_basis": (
            f"observed: {measured} contracts in {span}s"
            + (" since it was resumed" if resumed else "")
            if eta is not None else on_hold if on_hold else
            (f"not enough measurements yet (needs {ETA_MIN_SAMPLES} "
             f"finished)" if state in ("running", "queued") else None)),
        "current": current, "blocker": blocker,
        "failures": failures,
        "failures_more": max(0, failed + partial - len(failures)),
        "gap_seconds": GAP_SECONDS, "max_attempts": MAX_ATTEMPTS,
        "fresh_seconds": fresh_seconds(),
    }


@safe(None)
def finalize() -> dict | None:
    """Close the ACTIVE job once its contracts and the walks they asked
    for have all ended: state FINISHED, the time, and the summary frozen
    (a later job reusing a contract's row cannot rewrite this one).
    Called from the worker's idle tick -- never from a read. EVERY active
    job is looked at (a bulk scan runs beside a Rescan job); the summary
    returned is the last one closed, None when none closed."""
    closed = None
    for job in engine.query("SELECT * FROM discovery_jobs WHERE state=? "
                            "ORDER BY id", (JOB_ACTIVE,)) or []:
        closed = _finalize_one(job) or closed
    return closed


def _finalize_one(job: dict) -> dict | None:
    st = job_status(job) or {}
    if st.get("state") not in ("completed", "partial", "failed"):
        return None
    summary = {k: st.get(k) for k in (
        "state", "total", "processed", "succeeded", "partial", "failed",
        "cancelled", "skipped", "skipped_by_reason", "holders",
        "holders_read", "traders", "by_outcome", "started_at",
        "resumed_at", "timed_from", "retryable")}
    summary["failures"] = (st.get("failures") or [])[:FAILURES_SHOWN]
    engine.execute(
        "UPDATE discovery_jobs SET state=?, finished_at=?, summary=? "
        "WHERE id=? AND state=?",
        (JOB_FINISHED, st.get("finished_at") or _now(),
         engine.encode(summary), int(job["id"]), JOB_ACTIVE), write=True)
    return summary


def _frozen(job: dict) -> dict | None:
    """A FINISHED job's frozen summary, in `job_status`'s shape."""
    s = engine.decode(job.get("summary")) or None
    if not isinstance(s, dict):
        return None
    began = (s.get("timed_from") or s.get("started_at")
             or job.get("created_at"))
    end = job.get("finished_at") or job.get("cancelled_at")
    detail = _public_detail(job.get("skipped_detail"))
    # Frozen before sentences existed, or since: said on the read, so a
    # wording change reaches yesterday's summary too.
    _explain([f for f in (s.get("failures") or []) if isinstance(f, dict)])
    # What a chain refused NOW holds out of Retry is a PRESENT fact (M1),
    # so it is read from the rows while one is -- only then, and only for
    # the job the page shows (`status` -> latest). The frozen N stays.
    if s.get("retryable") and refused_chains():
        live = job_status(job) or {}
        s = {**s, "retry_held": live.get("retry_held")}
    return {**s, "id": int(job["id"]), "kind": job.get("kind"),
            "created_at": job.get("created_at"), "finished_at": end,
            "elapsed_s": max(0, int((end or _now()) - (began or 0))),
            "remaining": 0, "current": None, "blocker": None, "eta_s": None,
            "skipped_detail": detail,
            "failures_more": max(0, int(s.get("failed") or 0)
                                 + int(s.get("partial") or 0)
                                 - len(s.get("failures") or [])),
            "gap_seconds": GAP_SECONDS, "max_attempts": MAX_ATTEMPTS,
            "fresh_seconds": fresh_seconds(), "frozen": True}


@safe(dict)
def status(limit: int = 60, *, rows: bool = False) -> dict:
    """What is waiting, what is running, what the last ones did -- and the
    current (or latest) JOB's live progress, on the one read the Discovery
    page already polls (dashboard.md: a new poll is a new clock).

    `rows` IS OFF BY DEFAULT. This read sixty whole queue rows on every
    poll and shipped them to a page that renders none of them. The
    parameter stays because the rows are a real answer to "which tokens
    are queued" and the cost is one SELECT whenever something asks.

    `eta_seconds` comes from OBSERVED throughput only (the job's), None
    until enough contracts have finished -- it used to be waiting x the
    gap, a guess that ignored how long a scan takes."""
    counts: dict = {}
    for r in engine.query(
            "SELECT state, COUNT(*) AS n FROM discovery_queue "
            "GROUP BY state") or []:
        counts[str(r["state"])] = int(r["n"])
    waiting = counts.get(QUEUED, 0)
    job = latest_job()
    js = None
    if job:
        js = (_frozen(job) if job.get("state") == JOB_FINISHED else None) \
            or job_status(job)
    try:
        from services import wallet_discovery as _wd
        scans = _wd.running_scans()
    except Exception:                                        # noqa: BLE001
        scans = None
    out = {
        "counts": counts,
        "waiting": waiting,
        "running": counts.get(RUNNING, 0),
        "eta_seconds": (js or {}).get("eta_s") if waiting else 0,
        "gap_seconds": GAP_SECONDS,
        # The window Rescan all skips a complete rescan inside (the
        # button's words read it; the page types no number).
        "fresh_seconds": fresh_seconds(),
        "job": js,
        # Holder scans running now, whoever pressed (a single "Run holder
        # scan" survives a reload this way); None when unread, never [].
        "scans_running": scans,
        "server_time": _now(),
    }
    # BULK SCAN (owner, 2026-10-17): the contract being scanned now, and the
    # newest bulk batch's report (`bulk_report`, without its Telegram meta).
    out["current"] = engine.one(
        "SELECT chain, token, symbol, job_id, started_at, mode FROM "
        "discovery_queue WHERE state=? ORDER BY started_at DESC LIMIT 1",
        (RUNNING,))
    bj = engine.one("SELECT id FROM discovery_jobs WHERE kind=? "
                    "ORDER BY id DESC LIMIT 1", (JOB_BULK,))
    rep = bulk_report(int(bj["id"])) if bj else None
    out["bulk"] = ({k: v for k, v in rep.items() if k != "meta"}
                   if rep else None)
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

    Nor is a row of the ACTIVE job: its progress is computed from its rows,
    so deleting them would shrink "12 of 41" to "12 of 12" and call the job
    complete. "Stop" on a job's waiting rows CANCELS them (kept, with the
    reason -- `cancel`); everything else goes as before.
    """
    job = active_job()
    if job and state == QUEUED:
        cancel(int(job["id"]))
    # 0 matches no job (ids start at 1) and never a job-less row's -1.
    keep_job = int(job["id"]) if job else 0
    if state == RUNNING:
        pass
    elif state:
        engine.execute("DELETE FROM discovery_queue WHERE state=? AND "
                       "COALESCE(job_id,-1)<>?", (state, keep_job),
                       write=True)
    else:
        engine.execute("DELETE FROM discovery_queue WHERE state IN (?,?,?) "
                       "AND COALESCE(job_id,-1)<>?",
                       (DONE, FAILED, CANCELLED, keep_job), write=True)
    return int(engine.scalar("SELECT COUNT(*) AS n FROM discovery_queue",
                             default=0) or 0)
