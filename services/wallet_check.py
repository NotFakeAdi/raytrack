"""RUN CHECK NOW, and HOW WALLETS GET CHECKED: the Good wallets page's button
and its panel (owner, 2026-10-10: "no button to run a quick check from all
the wallets we have to get more good wallets, also no writeup on the web
when is the auto check runs to find good wallets that can be potentially
watched or tracked").

`check_now()` -- one press, at most once every COOLDOWN_S (kept in
`schema_meta`, so a restart does not reopen the window):

  1. HISTORY. NOTABLE Solana wallets whose history was never read -- a
     scan's kept holder, a /watch alert's wallet, a top-30 trader
     (`NOTABLE_SOURCES`), with no `wallet_backfills` row -- are queued,
     newest sighting first, up to QUEUE_MAX and only into the room left
     under the background cap, at the REGISTRY tier (priority 4, one
     bounded pass): below every scan's own wallets, never in the scan line,
     so a press can neither jump a scan nor get a scan's wallet evicted.
     Exchanges are skipped. The hourly page allowance is untouched: a press
     moves wallets INTO the line, it never makes the line faster, and each
     is judged when its own read lands (`wallet_backfill._verdict_after`).
     Solana only, like `registry_sweep`: EVM history spends Zerion's 300
     calls a day and has no hourly allowance of its own (LIMITATION, said
     on the page).
  2. VERDICTS. One `wallet_evaluator.sweep_verdicts(by="check")` pass now,
     in a thread, which refreshes the good-wallet roster as it writes.
     Waited for up to WAIT_S; past that it finishes in the background and
     the panel's "last sweep" shows its result -- an HTTP request is never
     held for a whole ledger replay. If the clock's own sweep is running,
     the press does not start a second one (`_sweep_lock`).

`status()` -- the panel: the real constants its text names, the last sweep
(when, by whom, what it assessed), roughly when the next one is, the history
line, and the counts. Stored reads and configuration only: never a provider
call in a GET.
"""
from __future__ import annotations

import json
import threading
import time

from data import engine

#: At most one press per this many seconds -- the clock's own cadence, so a
#: press can never sweep more often than twice per clock tick.
COOLDOWN_S = 600
#: Never-read wallets queued per press, at most (and never past the scan
#: line's free room).
QUEUE_MAX = 200
#: How long a press waits for its verdict pass before answering.
WAIT_S = 40.0
#: `schema_meta` key: the last press and what it did.
CHECK_META_KEY = "wallet_check"
#: The backfill row's `reason`, so the queue says who asked.
CHECK_REASON = "check now (dashboard): an observed wallet never read"

_lock = threading.Lock()


def _now() -> int:
    return int(time.time())


def _meta(key: str) -> dict | None:
    try:
        raw = engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                            (key,), default=None)
        got = json.loads(raw) if raw else None
        return got if isinstance(got, dict) else None
    except Exception:                                        # noqa: BLE001
        return None


def _set_meta(key: str, doc: dict, t: int) -> None:
    engine.execute(
        "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at", (key, json.dumps(doc), int(t)),
        write=True)


def last_check() -> dict | None:
    return _meta(CHECK_META_KEY)


def next_allowed_at(now: int | None = None) -> int | None:
    """When the next press is allowed, or None when it is allowed now."""
    t = int(now or _now())
    at = int((last_check() or {}).get("at") or 0)
    nxt = at + COOLDOWN_S
    return nxt if at and t < nxt else None


# ------------------------------------------------------------- history --

#: The NOTABLE wallets, and only those. The owner, 2026-10-10: "dont watch
#: all 3000 wallets. see all wallets found by scans, and /watchlist alerts of
#: all /watch ca's. and all categories ... also add top traders" -- a scan's
#: kept holder (every category: whale, rich, dormant, freshie and their
#: combinations), a /watch alert's wallet, a top-30 trader. Not every
#: sighting (`discovery_count > 0` also held counterparties and the rest).
NOTABLE_SOURCES = ("WALLET_DISCOVERY", "SCAN", "WATCH_ALERT", "TOP_TRADERS")
_NOTABLE = ("EXISTS (SELECT 1 FROM wallet_observations o WHERE "
            "o.chain = w.chain AND o.wallet = w.address AND o.source IN ("
            + ",".join(f"'{s}'" for s in NOTABLE_SOURCES) + "))")

#: The chains a press queues history for. Solana only, like
#: `registry_sweep`: EVM history spends Zerion's 300 calls a day and has no
#: hourly allowance of its own. A named constant so the chain capability map
#: (`coverage.chain_features`, feature `check`) reads the code's own fact
#: rather than restating it -- the verdict pass after it is every chain's.
CHAINS = ("solana",)
_IN_CHAINS = "w.chain IN (" + ",".join(f"'{c}'" for c in CHAINS) + ")"

_OBSERVED_NEVER_READ = (
    "FROM wallets w LEFT JOIN wallet_backfills b "
    "ON b.chain = w.chain AND b.wallet = w.address "
    f"WHERE {_IN_CHAINS} AND {_NOTABLE} AND b.wallet IS NULL")


def queue_never_read(limit: int = QUEUE_MAX) -> dict:
    """Queue up to `limit` never-read NOTABLE Solana wallets, newest
    sighting first, into the room left under the background cap. Counts,
    never a guess: `already_queued` is notable wallets already waiting."""
    from services import wallet_backfill as bf
    try:
        from audit.known_services import is_service as _svc
    except Exception:                                        # noqa: BLE001
        _svc = None
    never = int(engine.scalar(f"SELECT COUNT(*) AS n {_OBSERVED_NEVER_READ}",
                              default=0) or 0)
    waiting = int(engine.scalar(
        "SELECT COUNT(*) AS n FROM wallets w JOIN wallet_backfills b "
        "ON b.chain = w.chain AND b.wallet = w.address "
        f"WHERE {_IN_CHAINS} AND {_NOTABLE} "
        "AND b.state IN ('QUEUED', 'RUNNING', 'RATE_LIMITED')",
        default=0) or 0)
    # The registry sweep's tier (priority 4, one bounded pass), never the
    # SCAN line, and only the room left under the background cap. Review
    # (2026-10-10): queued as the newest scan, a press's weeks-old
    # sightings were read before every wallet a real /scan had queued, the
    # next scan then evicted THOSE, and 200 rows held the background cap
    # shut for half a day -- stalling the reads of alerted EVM wallets.
    room = max(0, bf.background_queue_cap() - bf.queued_background())
    take = max(0, min(int(limit), room))
    queued = refused = services = 0
    if take:
        # A wider window than we take: services are skipped without a row.
        rows = engine.query(
            f"SELECT w.chain AS chain, w.address AS address "
            f"{_OBSERVED_NEVER_READ} "
            "ORDER BY COALESCE(w.last_observed_ts, w.last_seen, 0) DESC, "
            "w.address LIMIT ?", (take * 3,)) or []
        for r in rows:
            if queued >= take:
                break
            addr = r.get("address")
            chain = r.get("chain") or CHAINS[0]
            if not addr:
                continue
            if _svc and _svc(chain, addr):
                services += 1
                continue
            got = bf.request(chain, addr, priority=bf.REGISTRY_PRIORITY,
                             reason=CHECK_REASON, requested_by="registry")
            if got.get("state") in (bf.QUEUED, bf.RUNNING):
                queued += 1
            elif got.get("state") == bf.NOT_QUEUED:
                refused += 1
                break
    return {"queued": queued, "already_queued": waiting,
            "never_read": never, "left_unqueued": max(0, never - queued),
            "skipped_services": services, "refused": refused,
            "line_room": room, "line_max": bf.background_queue_cap(),
            "limit": int(limit)}


# --------------------------------------------------------------- verdicts --

def _verdict_pass(wait: float) -> dict:
    """One verdict sweep in a thread, waited for up to `wait` seconds."""
    from services import wallet_evaluator as we
    box: dict = {}

    def run():
        try:
            box["out"] = we.sweep_verdicts(by="check")
        except Exception as e:                               # noqa: BLE001
            box["error"] = f"{type(e).__name__}: {str(e)[:120]}"

    th = threading.Thread(target=run, name="wallet-check-sweep", daemon=True)
    th.start()
    th.join(max(0.0, float(wait)))
    if th.is_alive():
        return {"state": "RUNNING",
                "why": ("still running; the panel's last sweep shows what it "
                        "assessed when it finishes")}
    if "error" in box:
        return {"state": "FAILED", "why": box["error"]}
    out = box.get("out") or {}
    if out.get("busy"):
        return {"state": "BUSY", "why": ("the clock's own sweep was already "
                                         "running; the panel shows its result")}
    return {"state": "DONE", "assessed": out.get("assessed"),
            "candidates": out.get("candidates"), "fresh": out.get("fresh"),
            "deferred": out.get("deferred"), "roster": out.get("roster") or {}}


def _worth_watching() -> int | None:
    from services import wallet_overview as wo
    got = wo.members(wo.WATCH, limit=1) or {}
    return None if got.get("error") else got.get("total")


def check_now(now: int | None = None, wait: float = WAIT_S) -> dict:
    """One press of Run check now (module docstring). Refused, with when
    the next is allowed, inside COOLDOWN_S of the last press."""
    from services import wallet_roster as wr
    t = int(now or _now())
    with _lock:
        nxt = next_allowed_at(t)
        if nxt:
            return {"ok": False, "state": "COOLDOWN", "next_allowed_at": nxt,
                    "wait_s": nxt - t,
                    "why": (f"a check ran {max(1, (t - nxt + COOLDOWN_S) // 60)} "
                            f"min ago; the next is allowed in "
                            f"{max(1, -(-(nxt - t) // 60))} min "
                            f"(one check per {COOLDOWN_S // 60} minutes)")}
        # Claimed BEFORE the work, so a second press while this one runs is
        # refused rather than starting a second sweep.
        _set_meta(CHECK_META_KEY, {"at": t, "state": "RUNNING"}, t)
    good_before = wr.good_count()
    history = queue_never_read()
    verdicts = _verdict_pass(wait)
    done = verdicts["state"] == "DONE"
    out = {"ok": True, "state": verdicts["state"], "at": t,
           "queued": history["queued"],
           "already_queued": history["already_queued"],
           "history": history,
           "assessed": verdicts.get("assessed") if done else None,
           "verdicts": verdicts,
           "good_before": good_before,
           # Only a finished pass has an "after"; a running one is unknown.
           "good_after": wr.good_count() if done else None,
           "worth_watching": _worth_watching(),
           "next_allowed_at": t + COOLDOWN_S}
    try:
        _set_meta(CHECK_META_KEY, {k: out[k] for k in (
            "at", "state", "queued", "already_queued", "assessed",
            "good_before", "good_after", "worth_watching")}, t)
    except Exception as e:                                   # noqa: BLE001
        print("[wallet check] record", type(e).__name__, str(e)[:100])
    try:
        # All wallets' list is cached 30s; the press's "refresh the lists"
        # must show the new history states and verdicts, not that copy. Made
        # DUE, never dropped (2026-10-29): the next read serves the old copy
        # while one rebuild runs, and the page's next poll gets the new one.
        from services import wallet_discovery as wd
        wd.expire_discovered()
    except Exception:                                        # noqa: BLE001
        pass
    return out


# ----------------------------------------------------------------- status --

def status(now: int | None = None) -> dict:
    """The "how wallets get checked" panel: rules from the real constants,
    the last and next sweep, the history line and the counts. Stored reads
    and configuration only."""
    from providers import solana_history as sh
    from services import (top_traders as tt, wallet_backfill as bf,
                          wallet_discovery as wd, wallet_evaluator as we,
                          wallet_roster as wr)
    from data import wallet_verdicts as V
    t = int(now or _now())
    sweep = we.last_sweep()
    clock_at = (sweep or {}).get("clock_at")
    prog = we.scoring_progress() or {}
    pages = bf.solana_background_pages_per_hour()
    per_wallet = bf.DISCOVERY_PASS_PAGES
    queued = engine.scalar(
        "SELECT COUNT(*) AS n FROM wallet_backfills WHERE state = 'QUEUED'",
        default=None)
    # Read now, not from `scoring_progress`'s 2-minute cache: right after a
    # press that cache still said "19 never read" beside "19 in the line".
    never = engine.scalar(f"SELECT COUNT(*) AS n {_OBSERVED_NEVER_READ}",
                          default=None)
    base = wr.baseline() or {}
    last = last_check()
    return {
        "ok": True, "now": t,
        "rules": {
            "holders": wd.MAX_HOLDERS, "traders": tt.CANDIDATES,
            "sweep_every_s": we.SWEEP_EVERY,
            "sweep_limit": we.SWEEP_VERDICTS,
            "sweep_window": we.SWEEP_CANDIDATES,
            "verdict_ttl_s": V.TTL_SEC,
            "pages_per_hour": pages,
            "pages_per_first_read": per_wallet,
            "first_reads_per_hour": (pages // per_wallet) if per_wallet else None,
            "dedicated_key": sh.dedicated(),
            "dedicated_pages_per_hour": bf.DEDICATED_PAGES_PER_HOUR,
            "dedicated_key_env": sh.BACKFILL_KEY_ENV,
            "registry_every_s": bf.REGISTRY_SWEEP_EVERY,
            "registry_batch": bf.REGISTRY_SWEEP_BATCH,
            "digest_min": wr.interval_s() // 60,
            "watch_floor": wr.WATCH_FLOOR,
        },
        "sweep": sweep,
        # "About": the loop sleeps SWEEP_EVERY after its whole pass, so the
        # next sweep is a little later than this, never earlier.
        "next_sweep_about": (int(clock_at) + we.SWEEP_EVERY) if clock_at else None,
        "history": {
            "queued": None if queued is None else int(queued),
            "scan_line_waiting": bf.scan_line_waiting(),
            "scan_line_max": bf.scan_line_max(),
            "observed_never_read": None if never is None else int(never),
        },
        "counts": {
            "with_trades": prog.get("with_trades"),
            "assessed": prog.get("assessed"),
            "measured_plus": prog.get("measured_plus"),
            "good": wr.good_count(),
            "worth_watching": _worth_watching(),
        },
        "roster": {"baseline": base.get("state"),
                   "last_digest_at": wr.last_digest_at()},
        "check": {"last": last, "last_at": (last or {}).get("at"),
                  "next_allowed_at": next_allowed_at(t),
                  "cooldown_s": COOLDOWN_S, "queue_max": QUEUE_MAX},
    }
