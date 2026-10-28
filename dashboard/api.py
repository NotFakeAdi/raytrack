"""The admin API. Read-mostly, authenticated, and fail-closed.

Three rules that shape the whole file.

**Fail closed.** With no `ADMIN_API_TOKEN` set, every route here returns 503 and
the dashboard simply does not exist. An admin surface that defaults to open
because somebody has not configured it yet is the sort of default that ends up
in a postmortem, and this bot has a `/lockdown` command precisely because
access has mattered before.

**The browser never touches Postgres.** It talks to these routes; these routes
talk to `services/`. That is the boundary the brief asks for, and it is also
what keeps the credentials in one process.

**No business logic here.** Every mutating route calls the same service
function Telegram calls -- `/watch CA` and a [Watch] button both end in
`watch_service.start`. A second implementation behind a button is the drift
`services/` exists to prevent, arriving through the back door.
"""
from __future__ import annotations

import hmac
import os
import threading
import time

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response

from data import registry
from services import (coverage, dormant, ordering, query_service,
                      tracking_service, wallet_discovery, wallet_export,
                      wallet_intel, wallet_ledger, wallet_perf, wallet_terminal,
                      wallet_tracking, watch_service)

router = APIRouter(prefix="/admin/api", tags=["admin"])

# Read at REQUEST time, not at import.
#
# The import-time version needed a restart to pick up a new value, which meant
# setting the variable correctly and still getting 503 -- a state where
# everything looks right and nothing works, and the only clue is a number that
# also means "you did not set it". Railway does normally restart on a variable
# change, but depending on that made a configuration mistake and a deployment
# timing question produce the identical symptom.
def _token() -> str:
    return (os.getenv("ADMIN_API_TOKEN") or "").strip()


# Destructive things need saying twice. The confirm flag is checked server
# side, not just guarded by a modal, because a modal is a suggestion and a
# 400 is a rule.
NEEDS_CONFIRM = {"stop_all", "delete_watch", "reset"}


def _auth(authorization: str | None) -> None:
    """Bearer token, compared in constant time.

    `compare_digest` rather than `==` so a timing difference cannot leak the
    token a character at a time. Cheap, and the alternative is the kind of
    thing that is obvious only after somebody has exploited it.
    """
    # The live environment, on every request, and nothing else. There used to
    # be an import-time copy (`ADMIN_TOKEN`) that WON over the environment
    # whenever it was set -- so after the token was rotated in Railway the
    # process kept accepting the old one and refusing the new one until it
    # restarted, and the browser showed a dashboard full of "unauthorised"
    # for a token that was, by then, correct. One source, read now.
    secret = _token()
    if not secret:
        raise HTTPException(status_code=503,
                            detail="admin dashboard is not configured "
                                   "(ADMIN_API_TOKEN unset on the web service)")
    got = (authorization or "").removeprefix("Bearer ").strip()
    if not got or not hmac.compare_digest(got, secret):
        raise HTTPException(status_code=401, detail="unauthorised")


@router.get("/auth/check")
def auth_check(authorization: str | None = Header(default=None)):
    """Is this bearer token the admin token? Yes, or the request fails.

    The login gate calls this BEFORE it mounts the dashboard, so a wrong or
    stale token is refused on the gate with one clear message instead of
    being let in to fail on every panel. 200 carries nothing but `ok`; 401
    and 503 come from `_auth` exactly as on every other route, so the check
    cannot disagree with the routes it guards. Never echoes the token.
    """
    _auth(authorization)
    return Response(content='{"ok":true}', media_type="application/json",
                    headers={"Cache-Control": "no-store"})


# Part 58: how long each dashboard route takes, measured by app.py's
# middleware. Keyed by the route TEMPLATE (`/tokens/{chain}/{token}`), so an
# address in a path is never a key -- and bounded, so it cannot grow.
_LATENCY: dict = {}
_LATENCY_SAMPLES = 200


def record_latency(route: str, ms: float, status: int, *, queries: int | None = None,
                   db_ms: float | None = None, nbytes: int | None = None) -> None:
    b = _LATENCY.setdefault(route, {"n": 0, "errors": 0, "samples": [],
                                    "queries": [], "db_ms": [], "bytes": []})
    b["n"] += 1
    if status >= 500:
        b["errors"] += 1
    b["samples"].append(ms)
    del b["samples"][:-_LATENCY_SAMPLES]
    # What each call cost the database and the wire. A route whose query
    # count climbs with the data is an N+1; one whose bytes climb is
    # sending more than the page reads.
    for key, v in (("queries", queries), ("db_ms", db_ms), ("bytes", nbytes)):
        if v is not None:
            b.setdefault(key, []).append(v)
            del b[key][:-_LATENCY_SAMPLES]


def latency_snapshot(top: int = 15) -> list:
    out = []
    for route, b in _LATENCY.items():
        s = sorted(b["samples"])
        if not s:
            continue
        q = sorted(b.get("queries") or [])
        by = b.get("bytes") or []
        dbm = b.get("db_ms") or []
        out.append({"route": route, "calls": b["n"], "errors": b["errors"],
                    "p50_ms": round(s[len(s) // 2], 1),
                    "p95_ms": round(s[min(len(s) - 1, int(len(s) * 0.95))], 1),
                    "max_ms": round(s[-1], 1),
                    "queries_p50": q[len(q) // 2] if q else None,
                    "queries_max": q[-1] if q else None,
                    "db_ms_avg": round(sum(dbm) / len(dbm), 1) if dbm else None,
                    "kb_avg": round(sum(by) / len(by) / 1024, 1) if by else None})
    return sorted(out, key=lambda r: -r["p95_ms"])[:top]


# ------------------------------------------------------------- read-only --

@router.get("/overview")
def overview(hours: int = Query(24, ge=1, le=720),
             authorization: str | None = Header(default=None)):
    _auth(authorization)
    from data import store as datastore

    from ai import claude
    from audit import chains, evm, market
    out = query_service.overview(hours=hours)
    out["providers"] = {
        "explorers": evm.explorer_health(),
        "market": market.health(),
    }
    out["store"] = datastore.health()
    out["claude"] = claude.health()
    out["chains"] = [
        {"key": c.key, "name": c.name, "family": c.family,
         "capabilities": sorted(c.capabilities),
         "missing_signals": c.missing_signals()}
        for c in chains.ALL]
    out["uptime_seconds"] = int(time.time() - _BOOTED)
    return out


_BOOTED = time.time()


# Part 42. The two heaviest dashboard responses are kept for a few seconds
# per argument set, so five open tabs on a thirty-second poll cost one read
# rather than five. Short enough that nothing on screen is meaningfully old;
# the page's own "updated" stamp is when the browser received it.
_RESPONSE_CACHE: dict = {}
# SINGLE-FLIGHT, per key. The cache answered a fresh hit and nothing else,
# so two requests for one cold key both built it: two browser tabs, React's
# double mount, or the wallet page's 10s backfill poll crossing the 15s TTL
# each replayed a whole ledger twice at once. The second request now waits
# for the first build and reads its answer. Sync routes run in FastAPI's
# thread pool, so a thread lock is the right primitive.
_CACHE_GUARD = threading.Lock()
_CACHE_BUILDS: dict = {}


#: Past its TTL and under this age, a cached answer is SERVED and rebuilt in
#: a thread (owner, 2026-10-28: "anything I open I gotta refresh the browser
#: 2 times"): an expired key made the next reader wait for the whole build --
#: a wallet document 45-107 s on production -- and the page's 45 s client
#: timeout gave up first. Only a key never built (or evicted by a mutation,
#: which every write route does) is built while the reader waits.
STALE_SERVE_S = 300
#: Background rebuilds at once, over every key: past it the stale answer is
#: served and the next reader tries again.
_STALE_BUILDS = threading.BoundedSemaphore(3)


def _rebuild_later(key, build) -> None:
    if not _STALE_BUILDS.acquire(blocking=False):
        return
    with _CACHE_GUARD:
        if key in _CACHE_BUILDS:            # a build is already running
            _STALE_BUILDS.release()
            return
        lock = _CACHE_BUILDS.setdefault(key, threading.Lock())

    def run():
        try:
            with lock:
                _RESPONSE_CACHE[key] = (time.time(), build())
        except Exception as e:                               # noqa: BLE001
            # The stale answer stays; the next reader past STALE_SERVE_S
            # builds it while waiting and sees the failure itself.
            print("[api] background rebuild failed", type(e).__name__)
        finally:
            with _CACHE_GUARD:
                if _CACHE_BUILDS.get(key) is lock:
                    _CACHE_BUILDS.pop(key, None)
            _STALE_BUILDS.release()
    try:
        threading.Thread(target=run, name="stale-rebuild", daemon=True).start()
    except Exception:                                        # noqa: BLE001
        with _CACHE_GUARD:
            if _CACHE_BUILDS.get(key) is lock:
                _CACHE_BUILDS.pop(key, None)
        _STALE_BUILDS.release()


def _cached(key, seconds: float, build, *, stale: bool = True):
    """`stale=False` for a value whose age is the point (the wallet ledger's
    5 s replay the backfill poll watches fill in): never served past TTL."""
    hit = _RESPONSE_CACHE.get(key)
    if hit and time.time() - hit[0] < seconds:
        return hit[1]
    if stale and hit and time.time() - hit[0] < seconds + STALE_SERVE_S:
        _rebuild_later(key, build)
        return hit[1]
    with _CACHE_GUARD:
        lock = _CACHE_BUILDS.setdefault(key, threading.Lock())
    with lock:
        # The second look: whoever held the lock may have built it already.
        hit = _RESPONSE_CACHE.get(key)
        if hit and time.time() - hit[0] < seconds:
            return hit[1]
        try:
            value = build()
            _RESPONSE_CACHE[key] = (time.time(), value)
        finally:
            # Only in-flight builds hold a lock, so this map stays small. A
            # waiter still holding the old lock reads the cache on its
            # second look; a later arrival finds the fresh hit first.
            with _CACHE_GUARD:
                if _CACHE_BUILDS.get(key) is lock:
                    _CACHE_BUILDS.pop(key, None)
    if len(_RESPONSE_CACHE) > 64:
        # From a snapshot, under the guard: with builds now concurrent, a
        # sort over the live dict could see it change size mid-iteration.
        with _CACHE_GUARD:
            snap = list(_RESPONSE_CACHE.items())
            for k, _ in sorted(snap, key=lambda kv: kv[1][0])[:32]:
                _RESPONSE_CACHE.pop(k, None)
    return value


def _pipeline_state(worker_state, providers=None) -> dict:
    """The inputs `coverage.pipelines` judges. ONE assembly, two routes.

    /health built it with seven keys and the Command Centre with five,
    and the two missing ones are not decoration: `coverage.pipelines`
    opens with `api = state.get("api") or {}` and decides the
    Market-data row from DexScreener's failure rate, so with no `api`
    key that row is ALWAYS healthy. The Command Centre could therefore
    print HEALTHY while the status bar on the same screen said
    DEGRADED, from the same counters, a few pixels apart.

    Anything that can be read is read; a part that fails is simply
    absent, which `coverage.pipelines` already treats as unknown
    rather than as healthy.
    """
    from audit import evm, market
    from data import store as datastore
    state: dict = {}
    for key, read in (
            ("store", datastore.health),
            ("market", market.health),
            ("explorers", evm.explorer_health),
            ("market_cooldown", market.dex_health)):
        try:
            state[key] = read()
        except Exception:                                    # noqa: BLE001
            pass
    if providers is not None:
        state["api"] = providers
    # The watch pipeline (the 2026-10-21 watchlist audit: no surface could
    # show a deaf watch). IN MEMORY only: the main webhook's last push, what
    # it should carry now, and the watch funnel's counters -- no store read.
    try:
        state["watch_alerts"] = _watch_alerts_state()
    except Exception:                                        # noqa: BLE001
        pass
    return state


def _watch_alerts_state() -> dict:
    """`coverage.pipelines`' input for its "Watch alerts" row: the main
    webhook block /health carries (`transfer_feed.state()["main_webhook"]`
    plus `commands.main_webhook_expected()`) and the watch funnel
    (`watch.funnel_health()`). Memory only."""
    import commands as _cmd
    import transfer_feed as _tf
    from audit import watch as _watch
    main = {**((_tf.state() or {}).get("main_webhook") or {}),
            **_cmd.main_webhook_expected()}
    return {"main_webhook": main, "funnel": _watch.funnel_health(),
            "watched": len(_watch.mints())}


@router.get("/command")
def command_centre(hours: int = Query(24, ge=1, le=720),
                   authorization: str | None = Header(default=None)):
    _auth(authorization)
    return _cached(("command", hours), 15, lambda: _command_centre(hours))


def _command_centre(hours: int):
    """Everything the Command Centre shows, in ONE response.

    §3 and §20-§21. The page was six independent polling loops on six clocks
    -- overview 30s, watches 15s, counts 60s, alpha 45s, candidates 120s,
    signals 180s, plus three ranking panels and the always-on status bar.
    Measured: **790 requests an hour from one open tab**, on the page that is
    the default route and therefore the one most likely to be left open.

    It is one request now, and one clock. Not merely fewer: a page assembled
    from six reads taken up to three minutes apart was describing six
    different moments and presenting them as one picture.

    Everything here is a stored read. Nothing on this route calls a provider
    -- §23's rule that the browser must not be able to drive the rate limit.
    """
    # ONLY WHAT THIS PAGE RENDERS. `overview()` runs a COUNT per field and
    # the Command Centre read five of them -- so every thirty seconds this
    # route counted every row in `trades`, every token, every user and
    # every command in the window, for numbers no widget displays. The
    # page's own shape (`Cmd` in Overview.tsx) is the list.
    #
    # `watches` is deliberately absent here: it was fetched by `overview`
    # and then fetched AGAIN on the next line, so the one figure the page
    # does use was the one costing two reads.
    out = query_service.overview(
        hours=hours, fields=("alerts_total", "alerts_window"))
    out["counts"] = wallet_intel.counts()
    out["watches"] = watch_service.counts()
    out["alpha"] = wallet_intel.alpha(limit=8)
    out["candidates"] = wallet_intel.candidates(limit=5,
                                                include_recommended_only=True)

    # §3's SYSTEM WARNINGS. Derived from the same pipeline states /health
    # reads, so the home page cannot say healthy while Health says blocked.
    worker_state: dict = {}
    # Recent activity rides here too: a widget with its own poll is a new
    # clock on the page most likely to be left open all day.
    try:
        out["activity"] = (query_service.live_activity(limit=12) or {}).get("events") or []
    except Exception:                                        # noqa: BLE001
        out["activity"] = None
    # Bound BEFORE the try. It is read again below, and a name defined
    # only inside a `try` is a NameError in the handler that follows --
    # which is the exact failure the comment under the next block was
    # written about.
    srcs: dict = {}
    try:
        from data import usage as _usage
        srcs = (_usage.summary(hours=1) or {}).get("sources") or {}
        out["providers"] = {name: {"calls": v.get("calls"),
                                   "failures": v.get("failures"),
                                   "rate_limited": v.get("rate_limited"),
                                   "avg_ms": v.get("avg_ms")}
                            for name, v in srcs.items() if isinstance(v, dict)}
    except Exception:                                        # noqa: BLE001
        out["providers"] = None
    try:
        # THE SAME STATE /health BUILDS. `srcs` is the provider usage
        # this route already computed for its own widget, so the key
        # that was missing costs nothing to supply.
        pipelines = coverage.pipelines(
            _pipeline_state(worker_state, providers=srcs or None))
    except Exception as e:                                   # noqa: BLE001
        # Imported here like the two handlers below: the name was never
        # imported, so the fallback for a failed pipeline check raised
        # NameError itself and the route errored instead of saying DEGRADED.
        from audit.redact import redact
        pipelines = [{"name": "Health check", "status": "DEGRADED",
                      "why": f"{type(e).__name__}: {redact(e)[:80]}"}]
    out["warnings"] = [p for p in pipelines
                       if p.get("status") in ("DEGRADED", "BLOCKED")]
    out["overall"] = ("BLOCKED" if any(p["status"] == "BLOCKED"
                                       for p in pipelines)
                      else "DEGRADED" if out["warnings"] else "HEALTHY")
    out["tracking"] = tracking_service.health(hours=hours)
    out["uptime_seconds"] = int(time.time() - _BOOTED)
    out["hours"] = hours
    try:
        out["trends"] = _command_trends(hours)
    except Exception:                                        # noqa: BLE001
        out["trends"] = None
    return out


def _command_trends(hours: int, now: int | None = None) -> dict:
    """This window against the one before it, plus a bucketed series.

    Part 14: a hero number with no direction cannot say whether 75 new
    alerts is a busy day or a dead one. Every read is a range on an
    indexed timestamp -- `ix_alerts_ts`, `ix_obs_recent` -- so the whole
    block is a handful of index scans on a response that is cached for
    fifteen seconds.

    A count that could not be read is None, never 0: a trend computed
    against a failed read is a fabricated collapse.
    """
    from data import engine as _engine
    now = int(now or time.time())
    span = hours * 3600
    cur0, prev0 = now - span, now - 2 * span
    buckets = 24 if hours <= 48 else 30
    width = max(60, span // buckets)

    def pair(sql: str) -> dict:
        cur = _engine.scalar(sql, (cur0, now), default=None)
        prev = _engine.scalar(sql, (prev0, cur0), default=None)
        return {"current": cur, "previous": prev}

    def series(table: str, col: str) -> list | None:
        rows = _engine.query(
            f"SELECT ({col} - ?) / ? AS b, COUNT(*) AS n FROM {table} "
            f"WHERE {col}>=? AND {col}<? GROUP BY ({col} - ?) / ?",
            (cur0, width, cur0, now, cur0, width))
        if rows is None:
            return None
        out = [0] * buckets
        for r in rows:
            b = int(r.get("b") or 0)
            if 0 <= b < buckets:
                out[b] += int(r.get("n") or 0)
        return out

    return {
        "hours": hours,
        "bucket_seconds": width,
        "alerts": {**pair("SELECT COUNT(*) AS n FROM alerts "
                          "WHERE triggered_at>=? AND triggered_at<?"),
                   "series": series("alerts", "triggered_at")},
        "wallets_seen": pair("SELECT COUNT(DISTINCT wallet) AS n FROM "
                             "wallet_observations WHERE observed_at>=? "
                             "AND observed_at<?"),
    }


@router.get("/users")
def users(days: int = Query(30, ge=1, le=365), limit: int = Query(100, le=500),
          authorization: str | None = Header(default=None)):
    _auth(authorization)
    out = query_service.users(limit=limit, days=days)
    out.update(query_service.commands(limit=limit, days=min(days, 30)))
    return out


@router.get("/watches")
def watches(scope: str = Query("active"), chain: str | None = None,
            authorization: str | None = Header(default=None)):
    _auth(authorization)
    if scope != "active":
        return watch_service.history(chain=chain)
    # BOTH RECORDS. `listing()` is the registry alone, so a token the
    # radar escalated -- which lands in `token_watches` and nowhere else
    # -- was invisible on the page whose whole job is to list watches.
    out = watch_service.everything(chain=chain)

    # §10 wants the watchboard to read like a trading screen -- current cap,
    # liquidity, price -- and §23 forbids the browser causing a provider call
    # to get them. Both hold, because these are readings a sweep already took
    # and stored. One query for the whole board, and every row carries the
    # AGE of its reading: a stored price shown without one is a stale number
    # wearing a current label.
    from audit import market as _market
    from data import repo as _repo
    from data.models import norm_address
    from services import market_state as _ms
    rows = out.get("watches") or []
    snaps = _repo.latest_snapshots([(w["chain"], w["mint"]) for w in rows])
    now_ts = int(time.time())
    for w in rows:
        # `norm_address`, not a lower() here. EVM addresses are folded and
        # Solana's are not -- base58 is case-sensitive and folding it
        # corrupts every mint -- and a second copy of that rule is a second
        # chance to get it backwards on one chain only.
        s = snaps.get((w["chain"], norm_address(w["chain"], w["mint"])))
        # A token nobody has snapshotted stays absent rather than acquiring a
        # row of zeros, which is what the page needs in order to say NOT
        # MEASURED instead of drawing a chart of nothing.
        w["market"] = ({"ts": s["ts"], "price_usd": s["price_usd"],
                        "mcap_usd": s["mcap_usd"],
                        "liquidity_usd": s["liquidity_usd"],
                        "volume24h": s["volume24h"],
                        "source": "stored snapshot"} if s else None)
        at = w.get("mcap_at_watch")
        now_mc = (s or {}).get("mcap_usd")
        # Part 22: price and the 5m/1h/24h moves. Read from the market
        # reading the BOT last took for this token -- the in-process cache its
        # own sweeps fill -- never fetched for the page. Newer than the stored
        # snapshot, it wins; either way the reading carries its own time.
        hit = _market._cache.get(w["mint"])
        row = hit[1] if hit and isinstance(hit[1], dict) else None
        if row and (not w["market"] or hit[0] >= (w["market"] or {}).get("ts", 0)):
            w["market"] = {
                "ts": int(hit[0]), "price_usd": row.get("priceUsd"),
                "mcap_usd": row.get("marketCap") or row.get("fdv"),
                "liquidity_usd": row.get("liquidityUsd"),
                "volume24h": row.get("volume24h"),
                "source": row.get("source") or "market index"}
            now_mc = w["market"]["mcap_usd"]
        # From whichever reading won, the stored one included. It was only
        # set in the cache branch, so a card with MC now $386.9k and MC at
        # watch $474.5k said Change NOT MEASURED beside the two numbers.
        w["mcap_change_pct"] = (round((now_mc - at) / at * 100.0, 1)
                                if at and now_mc and at > 0 else None)
        w["change"] = ({"m5": row.get("change5m"), "h1": row.get("change1h"),
                        "h24": row.get("change24h")} if row else None)
        # LIVE while the reading is younger than the tracking cadence, STALE
        # after, NOT_MEASURED with none. A price with no age is how a stale
        # number passes for a current one.
        # Watch state (active, time left) and MARKET state are separate:
        # `market_state` says whether the numbers on the card are current,
        # partial, stale or absent, from the one rule every surface uses.
        st = _ms.describe(w["market"], now=now_ts,
                          live_seconds=WATCH_LIVE_SECONDS)
        w["market_state"] = st
        w["watch_state"] = "ACTIVE" if (w.get("seconds_left") or 0) > 0 else "ENDED"
        w["freshness"] = _ms.legacy(st["state"])
        w["reading_age"] = st["age_s"]
    return out


# A watch's market reading counts as LIVE for this long. The tracking sweep
# re-reads watched tokens every few minutes; past ten, the number on the card
# is history and says so.
WATCH_LIVE_SECONDS = 600


@router.get("/alerts")
def alerts(limit: int = Query(50, le=200), chain: str | None = None,
           alert_type: str | None = None, token: str | None = None,
           days: int | None = Query(None, ge=1, le=3650),
           hours: int | None = Query(None, ge=1, le=87600),
           outcome: str | None = None,
           horizon: str | None = None,
           offset: int = Query(0, ge=0),
           kind: str | None = None,
           scope: str = Query("wallet"),
           authorization: str | None = Header(default=None)):
    """`horizon` makes the outcome filter mean the column on screen.

    Without it "positive" means the PEAK was positive, which is a
    different question from "it was up at 24h" and gave a different
    set of rows.
    """
    _auth(authorization)
    out = query_service.alerts(limit=limit, chain=chain,
                               alert_type=alert_type, token=token,
                               days=days, hours=hours, outcome=outcome,
                               horizon=horizon,
                               offset=offset, kind=kind, scope=scope)
    query_service.fill_symbols((out or {}).get("alerts") or [])
    return out


@router.get("/alerts/types")
def alert_types(authorization: str | None = Header(default=None)):
    """The alert types the store actually holds, for the type filter."""
    _auth(authorization)
    return query_service.alert_types()


@router.get("/alerts/series")
def alerts_series(days: int = Query(14, ge=1, le=365),
                  chain: str | None = None,
                  authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.alerts_over_time(days=days, chain=chain)


@router.get("/alerts/{alert_id}")
def alert_detail(alert_id: int, authorization: str | None = Header(default=None)):
    """The alert, the token around it, and the calls either side of it."""
    _auth(authorization)
    return query_service.alert_context(alert_id)


@router.get("/signals")
def signals(horizon: str = Query("24h"), chain: str | None = None,
            authorization: str | None = Header(default=None)):
    """`chain` because the pages that show this have a chain tab, and two
    panels on one page describing different chains is the drift every other
    filter here is careful about."""
    _auth(authorization)
    return query_service.signal_performance(horizon=horizon, chain=chain)


@router.get("/performance")
def performance(days: int = Query(90, ge=1, le=3650),
                chain: str | None = None,
                authorization: str | None = Header(default=None)):
    """Every signal at every horizon, in one query rather than six."""
    _auth(authorization)
    return query_service.performance_matrix(days=days, chain=chain)


@router.get("/performance/score")
def score_performance(horizon: str = Query("24h"),
                      days: int = Query(90, ge=1, le=3650),
                      chain: str | None = None, alert_type: str | None = None,
                      authorization: str | None = Header(default=None)):
    """Whether a high Signal Score actually performed better. Measured."""
    _auth(authorization)
    return query_service.score_vs_outcome(horizon=horizon, days=days,
                                          chain=chain, alert_type=alert_type)


@router.get("/intelligence")
def intelligence(limit: int = Query(15, ge=1, le=50),
                 authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.intelligence(limit=limit)


@router.get("/activity")
def activity(limit: int = Query(40, ge=1, le=150),
             since: int | None = None,
             hours: int | None = Query(None, ge=1, le=168),
             chain: str | None = None, kinds: str | None = None,
             provider: str | None = None, severity: str | None = None,
             authorization: str | None = Header(default=None)):
    _auth(authorization)
    if hours and not since:
        since = int(time.time()) - int(hours) * 3600
    out = query_service.live_activity(limit=limit, since=since, chain=chain,
                                      kinds=kinds, provider=provider,
                                      severity=severity)
    # §18. Repeated provider refusals collapsed into one line each, so a
    # rate-limited hour does not bury everything an operator needs to see
    # under forty identical rows.
    #
    # THE PAGE'S OWN WINDOW AND PROVIDER, not a fixed global day. This was
    # `failure_digest(hours=24)` whatever the filters said -- so Time 1H
    # showed a day, and picking a Provider left a table of every provider's
    # refusals sitting under a chip naming one. A panel that ignores the
    # filters above it is a panel that answers a question nobody asked.
    #
    # Held for 30 seconds PER FILTER SET. The feed polls every few seconds
    # so new events arrive promptly, and the digest is a GROUP BY over
    # api_usage -- regrouping the same window every six seconds, per open
    # tab, changes nothing an operator can see.
    digest_hours = int(hours or 24)
    key = (digest_hours, provider or "")
    now = time.time()
    hit = _FAILURE_DIGEST.get(key)
    if not hit or now - hit[0] > 30:
        try:
            from data import usage as _usage
            value = _usage.failure_digest(hours=digest_hours,
                                          source=provider or None)
        except Exception:                                    # noqa: BLE001
            value = []
        _FAILURE_DIGEST[key] = (now, value)
        # Bounded: the key set is small (a handful of windows times a
        # handful of providers) but it is reachable from a query string.
        if len(_FAILURE_DIGEST) > 64:
            for old in sorted(_FAILURE_DIGEST,
                              key=lambda k: _FAILURE_DIGEST[k][0])[:32]:
                _FAILURE_DIGEST.pop(old, None)
    out["provider_failures"] = _FAILURE_DIGEST[key][1]
    out["provider_failures_hours"] = digest_hours
    return out


_FAILURE_DIGEST: dict = {}


@router.get("/search")
def search(q: str = Query(""), limit: int = Query(12, ge=1, le=40),
           authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.search(q, limit=limit)


@router.get("/tokens")
def tokens(limit: int = Query(50, le=200), chain: str | None = None,
           alert_type: str | None = None, order_by: str = Query("latest"),
           min_alerts: int = Query(1, ge=1), days: int | None = None,
           q: str | None = None, offset: int = Query(0, ge=0),
           watch: str | None = None, activity: str | None = None,
           authorization: str | None = Header(default=None)):
    _auth(authorization)
    # Part 42, per argument set. `_token_summary` runs four aggregates
    # over `alerts` -- two of them a GROUP BY with no time bound -- and
    # this page polls every 45 seconds. They are index-served
    # (`ix_alerts_token` leads with chain, token, so the grouping is an
    # index scan) and so are not the catastrophe the raw shape suggests,
    # but they are also unchanged between two reads fifteen seconds
    # apart, and several tabs on one dashboard were each paying for
    # them. Shorter than the poll, so nothing on screen is older than
    # its own clock.
    key = ("tokens", limit, chain, alert_type, order_by, min_alerts, days,
           q, offset, watch, activity)
    return _cached(key, 15, lambda: query_service.token_performance(
        limit=limit, chain=chain, alert_type=alert_type, order_by=order_by,
        min_alerts=min_alerts, days=days, q=q, offset=offset,
        watch=watch, activity=activity))


@router.get("/tokens/{chain}/{token}")
def token_detail(chain: str, token: str,
                 authorization: str | None = Header(default=None)):
    """One call for the whole token page. §36: no N+1 from the browser."""
    _auth(authorization)
    return query_service.token_detail(chain, token)


@router.post("/tokens/{chain}/{token}/read")
async def token_read_now(chain: str, token: str, force: int = 0,
                         authorization: str | None = Header(default=None)):
    """Read this token's market NOW. One call, stored, on request.

    Reported as: opening a token off the DEX Radar showed an empty page,
    because nothing had ever sampled it -- and the only way to get a
    reading was to start watching it, which is a provider call every
    sweep for as long as the watch lives.

    A POST because it spends, exactly like `holdings/refresh` above: the
    GETs stay stored reads (§40 -- the page refreshes on a thirty-second
    clock, so a GET that fetched would poll a provider for ever), and
    only a person asking may spend. `services.token_read` owns the
    cooldown and the provenance; this route owns the cache eviction.

    The eviction is defensive today and deliberately kept: `token_detail`
    is NOT in `_RESPONSE_CACHE`, so the page's next GET already rebuilds
    from the store and sees the reading. The day somebody puts it behind
    `_cached` -- as `/command` and the wallet ledger already are -- a
    press would otherwise answer from the copy taken before the reading
    existed, and the button would look broken for the length of the TTL.
    """
    _auth(authorization)
    from data.models import norm_address as _norm
    from services import token_read
    out = await token_read.read_now(chain, token, force=bool(force))
    if out.get("ok"):
        addr = out.get("token") or _norm(chain, token)
        for k in [k for k in _RESPONSE_CACHE if addr and addr in str(k)]:
            _RESPONSE_CACHE.pop(k, None)
        # AND THE LIST THIS TOKEN IS A ROW OF. `/tokens` is behind
        # `_cached` now, and its key is the filter set -- which does not
        # name the token -- so the address sweep above cannot reach it.
        # The row shows the new reading; without this it would show the
        # old one for the length of the TTL, right after somebody
        # pressed a button to take it, which is the "looks broken" this
        # docstring already warns about.
        for k in [k for k in _RESPONSE_CACHE if str(k).startswith("('tokens'")]:
            _RESPONSE_CACHE.pop(k, None)
    return out


@router.get("/wallets")
def wallets(limit: int = Query(50, le=200), chain: str | None = None,
            order_by: str = Query("worth"),
            authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.wallets(limit=limit, chain=chain, order_by=order_by)


# Registered BEFORE `/wallets/{chain}/{address}`: routes match in order, and
# that one takes "/wallets/roster/funnel" as chain="roster", address="funnel"
# (it did, in the first test run).
@router.get("/wallets/roster/funnel")
def wallets_roster_funnel(authorization: str | None = Header(default=None)):
    """Why the good-wallet roster is the size it is (owner, 2026-10-14:
    "only 2 wallets out of those 2k"): the same counts /health carries as
    `state.roster_funnel` -- the funnel, each condition's failures, vetoes,
    history, dormancy and the counterfactuals. Read from memory (or the
    stored previous pass); never a replay on this request."""
    _auth(authorization)
    from services import roster_funnel as _rf
    return _rf.report()


@router.get("/wallets/{chain}/{address}")
def wallet_detail(chain: str, address: str, explain: int = 0,
                  authorization: str | None = Header(default=None)):
    """The wallet page. Deterministic by default; Claude only if asked.

    `explain=1` adds the model's prose, and only when a key is configured.
    Leaving it off the default keeps an auto-refreshing page from spending
    tokens every ten seconds, which is §26 of Phase 5 rather than a nicety.
    """
    _auth(authorization)
    out = query_service.wallet_detail(chain, address)
    if explain:
        from ai import enrich
        out["enrichment"] = enrich.for_wallet(chain, address)
    return out


# ---------------------------------------------------------------------------
# The wallet intelligence terminal (v33).
#
# ONE route builds the page. The alternative -- a request per panel -- is the
# polling storm §23 forbids and the thing `test_the_command_centre_is_one_
# request` pins one page over: eighteen sections on a ninety-second refresh is
# eighteen clocks, and every one of them re-reads the same ledger.
#
# The paged readers below exist for the tables an operator drives (trades,
# tokens, activity, the replay). They share the ledger through the response
# cache, so paging a trade table does not recompute the accounting.
# ---------------------------------------------------------------------------


def _book(chain: str, address: str):
    """The ledger for one wallet, kept for a few seconds.

    Every paged reader below needs the same replay, and a table being sorted
    is several requests in a row. Short enough that nothing on screen is
    meaningfully old.
    """
    return _book_pair(chain, address)[0]


def _book_pair(chain: str, address: str, max_age: float = 15):
    """(book, portfolio) for one wallet: THE one ledger replay per page.

    The page route replayed the ledger itself while every paged table read
    this cache, so opening a wallet and paging its trades replayed it twice.
    Both read here now, and `intelligence` is handed the pair.
    """
    from data.models import norm_address as _norm
    addr = _norm(chain, address)
    # Through `book_for`, so the paged tables value a bag the wallet no longer
    # holds the same way the page does -- one reconciliation, not two.
    return _cached(("wallet-ledger", chain, addr), max_age,
                   lambda: wallet_terminal.book_for(chain, addr), stale=False)


@router.get("/wallets/{chain}/{address}/intelligence")
def wallet_intelligence(chain: str, address: str,
                        source: str | None = Query(None, alias="from"),
                        sections: str | None = None,
                        view: str | None = None,
                        replay: str | None = None,
                        trades_limit: int = Query(50, ge=1, le=500),
                        activity_limit: int = Query(60, ge=1, le=500),
                        outcome_order: str = Query("pnl"),
                        authorization: str | None = Header(default=None)):
    """Everything the wallet page shows, in one call.

    `from` carries the investigation context -- `alert:91`, `token:<ca>`,
    `dormant`, `discovery:12` -- and is RESOLVED against the record rather than
    rendered from the query string, so the caption cannot claim something the
    store does not hold.
    """
    _auth(authorization)
    if view == "quick":
        return wallet_terminal.quick(chain, address, source)
    want = [s.strip() for s in (sections or "").split(",") if s.strip()]
    bad = [s for s in want if s not in wallet_terminal.SECTIONS]
    if bad:
        raise HTTPException(400, f"unknown section(s) {bad}; available "
                                 f"{list(wallet_terminal.SECTIONS)}")
    def build():
        try:
            # A replay at most 5s old: the page and its tables open in the
            # same second and share it, while the document (itself cached
            # 15s) never stacks a second 15s of age on top -- the backfill
            # poll watches this page fill in.
            book, port = _book_pair(chain, address, max_age=5)
        except Exception:                                    # noqa: BLE001
            # `intelligence` is @safe: let a failed replay fail inside it,
            # as a document saying so, rather than as a 500 from here.
            book = port = None
        return wallet_terminal.intelligence(
            chain, address, source=source, sections=want or None,
            trades_limit=trades_limit, activity_limit=activity_limit,
            replay_token=replay, outcome_order=outcome_order,
            book=book, port=port)
    return _cached(
        ("wallet-intel", chain, address, source, tuple(want), replay,
         trades_limit, activity_limit, outcome_order), 15, build)


@router.get("/wallets/{chain}/{address}/pnl")
def wallet_pnl_window(chain: str, address: str, since: int | None = None,
                      until: int | None = None,
                      authorization: str | None = Header(default=None)):
    """P&L over a custom window, from the cached ledger (stored reads only)."""
    _auth(authorization)
    from services import wallet_ledger as _wl
    return _wl.window(_book(chain, address), since, until)


@router.get("/wallets/{chain}/{address}/outcomes")
def wallet_outcomes(chain: str, address: str, order: str = "pnl",
                    limit: int = Query(10, ge=1, le=50),
                    since: int | None = None, min_capital: float | None = None,
                    authorization: str | None = Header(default=None)):
    """Wins and losses with a custom query: since a date, a capital floor,
    how many, and the order. Filters over the one ledger."""
    _auth(authorization)
    return wallet_terminal.outcomes_for(
        chain, address, _book(chain, address), order_by=order, limit=limit,
        since=since, min_capital=min_capital)


# ---- metrics ----
@router.get("/wallets/{chain}/{address}/entries")
def wallet_entries(chain: str, address: str,
                   limit: int = Query(50, ge=1, le=200),
                   offset: int = Query(0, ge=0),
                   authorization: str | None = Header(default=None)):
    """Entry quality per buy (section 14): the market and the token's age
    at the buy, where in the move it landed, MFE/MAE, time to peak, the
    exit, capture, exit efficiency and persistence -- newest first, paged.
    STORED reads only (`forward_returns.buy_rows`): a dashboard GET never
    measures and never asks a provider."""
    _auth(authorization)
    from services import forward_returns as _fr
    return _fr.buy_rows(chain, address, limit=limit, offset=offset)


@router.post("/wallets/{chain}/{address}/holdings/refresh")
async def wallet_holdings_refresh(chain: str, address: str,
                                  authorization: str | None = Header(default=None)):
    """Read the CURRENT market for this wallet's top-5 holdings, on request.

    A POST because it costs provider calls and only a button press may do
    that (the GETs stay stored reads). Bounded to five tokens, through the
    market reader's own cache, and stored as snapshots so every later read of
    the page -- price, MC now, the entry MC derived from the implied supply --
    uses it.
    """
    _auth(authorization)
    import asyncio as _asyncio
    import httpx as _httpx
    from data.models import norm_address as _norm
    from services import token_read
    from services import wallet_ledger as _wl
    addr = _norm(chain, address)

    def top_tokens():
        book, port = wallet_terminal.book_for(chain, addr)
        canon = _wl.holdings(book, limit=5, **wallet_terminal.balances_of(port))
        return [r["token"] for r in canon.get("rows") or []
                if r.get("token") and not r.get("native")
                and r.get("cost_state") != "not_applicable"]

    tokens = await _asyncio.to_thread(top_tokens)
    # THROUGH `token_read`, which is the single implementation of "read
    # one token's market and store it". This route had its own copy --
    # its own idea of a useful answer, no cooldown, and `stored` counted
    # by assumption -- so the two drifted the moment either was fixed,
    # and the FDV-vs-market-cap bug had to be fixed twice. One reader,
    # five tokens, its own cooldown honoured.
    async with _httpx.AsyncClient(timeout=15) as client:
        got = await _asyncio.gather(
            *(token_read.read_now(chain, t, client=client, force=True)
              for t in tokens), return_exceptions=True)
    stored, failed = 0, []
    for t, r in zip(tokens, got):
        if not isinstance(r, dict) or not r.get("ok"):
            failed.append(t)
            continue
        if r.get("stored"):
            stored += 1
    for k in [k for k in _RESPONSE_CACHE if addr in str(k)]:
        _RESPONSE_CACHE.pop(k, None)
    return {"ok": True, "tokens": len(tokens), "refreshed": stored,
            "failed": failed, "at": int(time.time())}


@router.get("/wallets/{chain}/{address}/intelligence/trades")
def wallet_intelligence_trades(chain: str, address: str,
                               side: str | None = None,
                               token: str | None = None,
                               q: str | None = None,
                               since: int | None = None,
                               until: int | None = None,
                               order_by: str = Query("ts"),
                               order_dir: str = Query("desc"),
                               limit: int = Query(50, ge=1, le=500),
                               offset: int = Query(0, ge=0),
                               authorization: str | None = Header(default=None)):
    """The trade ledger, sorted and filtered by the DATABASE's own replay.

    `sortable` travels with the rows for the same reason the wallet list serves
    its keys: a column header that sorts the fetched page while claiming to
    sort the set is the bug that parameter exists to remove.
    """
    _auth(authorization)
    if order_by not in wallet_ledger.TRADE_SORTS:
        raise HTTPException(400, f"order_by must be one of "
                                 f"{list(wallet_ledger.TRADE_SORTS)}")
    return wallet_ledger.trade_rows(
        _book(chain, address), side=side, token=token, q=q, since=since,
        until=until, order_by=order_by, order_dir=order_dir, limit=limit,
        offset=offset)


@router.get("/wallets/{chain}/{address}/intelligence/tokens")
def wallet_intelligence_tokens(chain: str, address: str,
                               status: str | None = None,
                               order_by: str = Query("total"),
                               order_dir: str = Query("desc"),
                               limit: int = Query(50, ge=1, le=500),
                               offset: int = Query(0, ge=0),
                               authorization: str | None = Header(default=None)):
    """Token-by-token performance for one wallet."""
    _auth(authorization)
    if order_by not in wallet_ledger.TOKEN_SORTS:
        raise HTTPException(400, f"order_by must be one of "
                                 f"{list(wallet_ledger.TOKEN_SORTS)}")
    return wallet_ledger.token_rows(
        _book(chain, address), status=status, order_by=order_by,
        order_dir=order_dir, limit=limit, offset=offset)


@router.get("/wallets/{chain}/{address}/intelligence/activity")
def wallet_intelligence_activity(chain: str, address: str,
                                 kinds: str | None = None,
                                 since: int | None = None,
                                 limit: int = Query(60, ge=1, le=500),
                                 offset: int = Query(0, ge=0),
                                 authorization: str | None = Header(default=None)):
    """Trades, transfers, funding and alerts on one clock."""
    _auth(authorization)
    want = [k.strip().upper() for k in (kinds or "").split(",") if k.strip()]
    bad = [k for k in want if k not in wallet_terminal.ACTIVITY_KINDS]
    if bad:
        raise HTTPException(400, f"unknown kind(s) {bad}; available "
                                 f"{list(wallet_terminal.ACTIVITY_KINDS)}")
    return wallet_terminal.activity(chain, address, _book(chain, address),
                                    kinds=want or None, since=since,
                                    limit=limit, offset=offset)


@router.get("/wallets/{chain}/{address}/intelligence/replay")
def wallet_intelligence_replay(chain: str, address: str, token: str,
                               authorization: str | None = Header(default=None)):
    """How this wallet traded ONE token: first buy, adds, peak, exits."""
    _auth(authorization)
    return wallet_ledger.replay_for(_book(chain, address), token)


@router.get("/wallets/{chain}/{address}/intelligence/outcomes")
def wallet_intelligence_outcomes(chain: str, address: str,
                                 order_by: str = Query("pnl"),
                                 limit: int = Query(10, ge=1, le=100),
                                 authorization: str | None = Header(default=None)):
    """Top wins and top losses, from realised results only."""
    _auth(authorization)
    if order_by not in ("pnl", "roi", "capital"):
        raise HTTPException(400, "order_by must be pnl, roi or capital")
    return wallet_terminal.outcomes_for(chain, address, _book(chain, address),
                                        order_by=order_by, limit=limit)


@router.post("/wallets/{chain}/{address}/backfill")
def wallet_backfill_request(chain: str, address: str, force: bool = False,
                            authorization: str | None = Header(default=None)):
    """An operator's explicit investigation: read this wallet's past.

    Queues a BOUNDED backfill at priority 1 and returns at once; the worker
    in app.py runs it. This POST is the only dashboard route that can cause
    provider calls, and only because a person pressed the button -- the GETs
    stay stored-reads-only. Pressing it twice is one job.
    """
    _auth(authorization)
    from services import wallet_backfill
    got = wallet_backfill.request(chain, address, priority=1,
                                  reason="dashboard investigation",
                                  requested_by="dashboard", force=force)
    if got.get("state") == "FAILED" and not got.get("wallet"):
        raise HTTPException(400, got.get("why") or "cannot backfill")
    for k in [k for k in _RESPONSE_CACHE if "wallet" in str(k[0])]:
        _RESPONSE_CACHE.pop(k, None)
    return got


@router.get("/wallets/{chain}/{address}/backfill")
def wallet_backfill_status(chain: str, address: str,
                           authorization: str | None = Header(default=None)):
    """Where this wallet's backfill stands. Stored read only."""
    _auth(authorization)
    from services import wallet_backfill
    return wallet_backfill.status(chain, address)


@router.post("/wallets/{chain}/{address}/checkup")
async def wallet_checkup_start(chain: str, address: str,
                               authorization: str | None = Header(default=None)):
    """Run recent checkup (owner, 2026-10-14 section 9): read what is new
    on the chain since this wallet's last checkup and summarise it from
    the ledger. A person pressed it, so it may cause provider calls -- at
    most `wallet_checkup.CHECKUP_PAGES` pages -- and it answers at once:
    the checkup runs on the loop (`wallet_checkup.spawn`), never inside
    this request. 400 a bad chain, 409 too many running, 429 the
    per-wallet cooldown, each with its why. It never changes Good-wallets
    membership."""
    _auth(authorization)
    from services import wallet_checkup
    got = wallet_checkup.start(chain, address)
    if not got.get("ok"):
        raise HTTPException(int(got.get("code") or 409),
                            got.get("why") or "the checkup could not start")
    return got


@router.get("/wallets/{chain}/{address}/checkup")
def wallet_checkup_status(chain: str, address: str,
                          authorization: str | None = Header(default=None)):
    """The latest checkup of this wallet (any state), where a running one
    is, and when the last complete one was. Stored read only."""
    _auth(authorization)
    from services import wallet_checkup
    got = wallet_checkup.status(chain, address)
    fin = got.get("finished_at")
    if (not got.get("running") and fin
            and time.time() - float(fin) < 30):
        # A checkup that just landed wrote new trades and a new verdict:
        # the page re-reads the wallet document next, and a cached copy of
        # it from before the checkup would show the old figures.
        # From a snapshot: sync routes build the cache concurrently.
        addr = got.get("wallet") or address
        for k in [k for k in list(_RESPONSE_CACHE) if addr and addr in str(k)]:
            _RESPONSE_CACHE.pop(k, None)
    return got


@router.get("/providers")
def providers_status(authorization: str | None = Header(default=None)):
    """Every data provider: configured or not, quota, last error, the plan.

    Env var NAMES only. A key's value, or any prefix of it, never leaves the
    process -- the admin token that guards this route is itself weak.
    """
    _auth(authorization)
    from providers import registry
    from services import wallet_backfill
    return {**registry.status(), "backfill_queue": wallet_backfill.metrics()}


@router.get("/signals/recent")
def recent_signals(chain: str, wallet: str | None = None,
                   token: str | None = None, limit: int = Query(5, ge=1, le=25),
                   authorization: str | None = Header(default=None)):
    """The last few alerts about one wallet or token, with outcomes."""
    _auth(authorization)
    return query_service.signals_for(chain, wallet=wallet, token=token,
                                     limit=limit)


@router.get("/alerts/{alert_id}/outcome")
def alert_outcome(alert_id: int,
                  authorization: str | None = Header(default=None)):
    """What the market did AND what the wallet did, kept apart."""
    _auth(authorization)
    return query_service.alert_outcome(alert_id)


@router.get("/scans/history")
def scan_history(chat_id: str, chain: str, token: str,
                 limit: int = Query(10, ge=1, le=50),
                 authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.scan_history(chat_id, chain, token, limit=limit)


@router.get("/scans/detail")
def scan_detail(chat_id: str, chain: str, token: str,
                authorization: str | None = Header(default=None)):
    """The latest scan, the one before it, and the diff the room was shown."""
    _auth(authorization)
    return query_service.scan_detail(chat_id, chain, token)


@router.get("/scans")
def scans(days: int = Query(30, ge=1, le=365), limit: int = Query(50, le=200),
          offset: int = Query(0, ge=0),
          chain: str | None = None, telegram_id: int | None = None,
          ok: bool | None = None, source: str | None = None,
          order: str = "asc",
          authorization: str | None = Header(default=None)):
    """Scan History: the same ledger Discovery reads -- #1, #2, #3 by
    default, `order=desc` for newest first. It read a `scans` table nothing
    wrote, so it said "no scan recorded" while scans ran every day."""
    _auth(authorization)
    return query_service.scans(limit=limit, offset=offset, days=days,
                               chain=chain, telegram_id=telegram_id, ok=ok,
                               source=source, order=order)


@router.get("/users/{telegram_id}")
def user_detail(telegram_id: int, days: int = Query(90, ge=1, le=3650),
                authorization: str | None = Header(default=None)):
    _auth(authorization)
    out = query_service.user_detail(telegram_id, days=days)
    for key in ("scans", "watches", "alerts"):
        if isinstance((out or {}).get(key), list):
            query_service.fill_symbols(out[key])
    return out


@router.get("/api-usage")
def api_usage(hours: int = Query(24, ge=1, le=720),
              authorization: str | None = Header(default=None)):
    _auth(authorization)
    return _cached(("api-usage", hours), 60, lambda: _api_usage(hours))


def _api_usage(hours: int):
    from data import cache as datacache
    from data import usage as datausage
    # One grouped read feeds all three breakdowns.
    parts = datausage.breakdown(hours=hours)
    return {"ok": True, "summary": datausage.summary(hours=hours),
            "busiest": datausage.busiest(hours=hours),
            # §20. "DexScreener 8,132" says a cost exists and nothing about
            # what to do. This says where the calls went.
            "by_category": parts["by_category"],
            # Part 32: by feature and by chain.
            "by_feature": parts["by_feature"],
            "by_chain": parts["by_chain"],
            "failures": datausage.failure_digest(hours=hours),
            "cache": datacache.stats(),
            "series": query_service.usage_series(hours=hours).get("series", [])}


def _release() -> str | None:
    try:
        import changelog
        return changelog.VERSION
    except Exception:                                        # noqa: BLE001
        return None


def _build_info() -> dict | None:
    try:
        from dashboard import build_info
        return build_info.status(_release())
    except Exception:                                        # noqa: BLE001
        return None


@router.get("/health")
def health(authorization: str | None = Header(default=None)):
    _auth(authorization)
    from ai import claude
    from audit import chains, evm, market
    from data import store as datastore
    from data import usage as datausage

    # Round trip to the database, measured rather than assumed. "connected"
    # answers whether a handle exists; this answers whether it responds, and
    # they come apart exactly when something is wrong.
    db_ms, db_error = None, None
    try:
        from data import engine
        t0 = time.time()
        engine.scalar("SELECT 1 AS n", default=None)
        db_ms = round((time.time() - t0) * 1000, 1)
    except Exception as e:
        # Redacted: a driver error can carry the connection URL, and this
        # response is the one an operator screenshots.
        from audit.redact import redact
        db_error = f"{type(e).__name__}: {redact(e)[:120]}"

    # Provider latency and failures over the last hour, from calls already
    # made. Nothing here probes anything -- a health page that fires a dozen
    # requests every time it refreshes is its own outage.
    providers = {}
    try:
        for name, u in datausage.summary(hours=1)["sources"].items():
            providers[name] = {"calls": u["calls"], "live": u["live"],
                               "failures": u["failures"],
                               "rate_limited": u["rate_limited"],
                               "avg_ms": u["avg_ms"]}
    except Exception as e:
        from audit.redact import redact
        providers = {"error": f"{type(e).__name__}: {redact(e)[:80]}"}

    counts = watch_service.counts()

    # §19. The numbers above answer "what are the counters"; this answers
    # "is anything wrong", which is the question the page is opened for.
    # Derived from the same counters, so it cannot disagree with them.
    try:
        pipelines = coverage.pipelines(
            _pipeline_state({}, providers=providers))
    except Exception as e:
        from audit.redact import redact
        pipelines = [{"name": "Health check", "status": "DEGRADED",
                      "why": f"{type(e).__name__}: {redact(e)[:80]}"}]

    try:
        from data import engine as _engine
        db_queries = _engine.query_stats()
    except Exception:                                        # noqa: BLE001
        db_queries = None
    return {
        "ok": True,
        # Part 48: the conditions the notification bell rings for, beyond a
        # degraded pipeline. Cached, because the bell polls this route.
        "events": _cached(("health-events",), 60, lambda: _operator_events(providers)),
        # Part 58: the store's load and this API's own latency, per route.
        "db_queries": db_queries,
        "api_latency": latency_snapshot(),
        "pipelines": pipelines,
        "overall": ("BLOCKED" if any(p["status"] == "BLOCKED"
                                     for p in pipelines)
                    else "DEGRADED" if any(p["status"] == "DEGRADED"
                                           for p in pipelines)
                    else "HEALTHY"),
        "store": datastore.health(),
        # The running release, so an open dashboard can see it is older than
        # the server: a tab kept open across a deploy runs the old bundle
        # until reloaded, and looked like the new release had not shipped.
        "release": _release(),
        # What is SERVED: the bundle's own build record against the source
        # deployed beside it, the commit and the process start
        # (`dashboard/build_info`; hashed once per process).
        "build": _build_info(),
        "db_latency_ms": db_ms,
        "db_error": db_error,
        "explorers": evm.explorer_health(),
        "market": market.health(),
        "claude": claude.health(),
        "watches": counts,
        "providers_1h": providers,
        # The Helius allowance (`audit/helius_quota`), the same block as
        # /health providers.helius_quota: the Health page's banner. Names,
        # never a key value. In memory -- no call, no query.
        "providers": {"helius_quota": _helius_quota()},
        "chains": [
            {"key": c.key, "name": c.name, "family": c.family,
             "capabilities": sorted(c.capabilities),
             "missing_signals": c.missing_signals(),
             "watching": counts["by_chain"].get(c.key, 0)}
            for c in chains.ALL],
        "uptime_seconds": int(time.time() - _BOOTED),
        "server_time": int(time.time()),
    }


def _helius_quota() -> dict:
    try:
        from audit import helius_quota as HQ
        return HQ.status()
    except Exception as e:                                   # noqa: BLE001
        return {"state": "UNKNOWN", "error": type(e).__name__}


def _operator_events(providers: dict | None) -> list[dict]:
    """Things an operator should hear about, each with a stable id.

    Deliberately few, and each a CONDITION rather than a stream:
    Telegram refusing sends. One 429 is weather; these are not.
    """
    out: list[dict] = []
    tg = (providers or {}).get("telegram") if isinstance(providers, dict) else None
    if isinstance(tg, dict) and (tg.get("calls") or 0) >= 5:
        failed = tg.get("failures") or 0
        if failed / max(1, tg["calls"]) > 0.2:
            out.append({"id": "telegram:failing", "tone": "bad",
                        "title": "Telegram refusing sends",
                        "why": f"{failed} of {tg['calls']} calls failed in the last hour",
                        "to": "/admin/api"})
    return out


@router.get("/export/intelligence.md")
def export_intelligence(authorization: str | None = Header(default=None)):
    """The accumulated intelligence, as markdown, for keeping.

    READ-ONLY and authorised like every other admin route. It exists for
    one situation: the volume is full, SQLite cannot write, and data has to
    be removed from OUTSIDE the database -- so what is worth keeping needs
    to exist somewhere else first.

    Served as a download rather than JSON because the point is a file
    somebody can read in a year, not a payload for a screen.
    """
    _auth(authorization)
    from services import intel_export
    body = intel_export.export_markdown()
    return Response(
        content=body, media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition":
                 'attachment; filename="raytrack-intelligence.md"'})


@router.get("/database")
def database(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.database_stats()


# ------------------------------------------------------------- controls --

@router.get("/rooms")
def rooms(authorization: str | None = Header(default=None)):
    """The group rooms the bot serves, for actions that need one.

    The dashboard has no chat of its own, and `/watches/start` needs one --
    so a Watch button either picks a real room or cannot work. Offered from
    the access list and the configured alert rooms rather than typed: a chat
    id keyed in wrongly is somebody else's group getting the alerts. Direct
    messages are left out; a watch is a room's.
    """
    _auth(authorization)
    import access
    import config as _cfg
    # EVERY GROUP, NAMED, NEVER A DM (owner, 2026-10-15: "doesnt show all
    # groups properly"). The list read the access file plus CHAT_IDS only:
    # the Godfather home group (in CHAT_IDS, no stored title) showed as
    # "room -1004402212651", the TRACKING_GROUP_IDS group was missing, and
    # a positive id in CHAT_IDS -- a person's DM -- was offered as a room.
    # Now: the access file's groups, then every configured room (home,
    # Godfather, tracking groups) with its role as the name when Telegram's
    # title was never stored; DMs left out by `config.is_group`.
    titles: dict = {}
    seen_at: dict = {}
    try:
        chats = list(access.chats())
    except Exception:                                        # noqa: BLE001
        chats = []
    for r in chats:
        cid = str(r.get("id"))
        if r.get("type") == "private" or not _cfg.is_group(cid):
            continue
        titles[cid] = r.get("title") or r.get("name") or None
        seen_at[cid] = r.get("lastSeen")

    def _title(cid: str):
        # A group upgraded to a supergroup keeps its old id in the access
        # file (-4402212651) while the configured id is the new one
        # (-1004402212651): read the name across the upgrade.
        if titles.get(cid):
            return titles[cid]
        if cid.startswith("-100") and titles.get("-" + cid[4:]):
            return titles["-" + cid[4:]]
        return None

    roles: dict = {}
    for c in list(getattr(_cfg, "CHAT_IDS", None) or [])[:1]:
        roles.setdefault(str(c), "Home alert room")
    gf = getattr(_cfg, "GODFATHER_CHAT_ID", None)
    if gf:
        roles[str(gf)] = ("Godfather group (home)" if roles.get(str(gf))
                          else "Godfather group")
    for c in list(getattr(_cfg, "CHAT_IDS", None) or [])[1:]:
        roles.setdefault(str(c), "Alert room")
    for c in getattr(_cfg, "TRACKING_GROUP_IDS", None) or []:
        roles.setdefault(str(c), "Tracking group")
    out: dict = {}
    for cid, role in roles.items():
        if not _cfg.is_group(cid):
            continue
        out[cid] = {"id": cid, "title": _title(cid) or role, "role": role,
                    "configured": True, "last_seen": seen_at.get(cid)}
    for cid in titles:
        old_of = "-100" + cid[1:] if cid.startswith("-") and not cid.startswith("-100") else None
        if cid in out or (old_of and old_of in out):
            continue                       # the upgraded group, already listed
        out[cid] = {"id": cid, "title": _title(cid), "role": None,
                    "configured": False, "last_seen": seen_at.get(cid)}
    rows = sorted(out.values(), key=lambda r: (not r["configured"],
                                               -(r.get("last_seen") or 0)))
    return {"rooms": rows, "count": len(rows)}


@router.post("/watches/start")
async def start_watch(request: Request,
                      authorization: str | None = Header(default=None)):
    """Exactly what `/watch` does, through exactly the same function."""
    _auth(authorization)
    body = await request.json()
    mint = (body.get("mint") or "").strip()
    chat_id = body.get("chat_id")
    if not mint or chat_id is None:
        raise HTTPException(400, "mint and chat_id are required")
    from app import client as http_client
    # The webhook sync after a new Solana watch is `watch_service`'s own (its
    # registered hook, every caller): one place decides it -- a second copy
    # here (the 2026-10-21 lanes) PUT twice and overwrote the answer.
    return await watch_service.start(http_client, mint, chat_id,
                                     user_id=body.get("user_id"),
                                     seconds=body.get("seconds"))


@router.post("/watches/stop")
async def stop_watch(request: Request,
                     authorization: str | None = Header(default=None)):
    """Stop one watch: in one room, or in every room that holds it.

    The dashboard has no chat to speak for. It lists the whole registry, so it
    sent `chat_id: null` and got a 400 -- the Stop button did nothing and
    looked like it had worked, which is worse than a button that is visibly
    missing. `scope: "all"` is the admin form of the same operation and still
    goes through watch_service, which still goes through audit.watch.remove.

    Stopping every room affects rooms the operator is not in and cannot be
    undone from here, so it is confirmed server side rather than only by a
    modal -- a modal is a suggestion and a 400 is a rule.
    """
    _auth(authorization)
    body = await request.json()
    mint, chat_id = (body.get("mint") or "").strip(), body.get("chat_id")
    if not mint:
        raise HTTPException(400, "mint is required")
    if body.get("scope") == "all" or chat_id is None:
        if not body.get("confirm"):
            raise HTTPException(400, "stopping a watch in every room needs "
                                     "{\"confirm\": true}, or pass a chat_id "
                                     "to stop one room")
        return await watch_service.stop_everywhere(mint)
    # One room is reversible -- start it again -- so it needs no confirmation.
    return await watch_service.stop(mint, chat_id)


@router.get("/watches/{mint}")
def watch_detail(mint: str, authorization: str | None = Header(default=None)):
    _auth(authorization)
    return watch_service.one(mint)


@router.post("/watches/stop-all")
async def stop_all(request: Request,
                   authorization: str | None = Header(default=None)):
    _auth(authorization)
    body = await request.json()
    if not body.get("confirm"):
        raise HTTPException(400, "this clears every watch in the chat and "
                                 "needs {\"confirm\": true}")
    chat_id = body.get("chat_id")
    if chat_id is None:
        raise HTTPException(400, "chat_id is required")
    return await watch_service.stop_all(chat_id)


@router.post("/jobs/refresh-profile")
async def refresh_profile(request: Request,
                          authorization: str | None = Header(default=None)):
    """Recompute one wallet's profile. Safe: reads the database, writes a
    document, touches no provider."""
    _auth(authorization)
    body = await request.json()
    chain, wallet = body.get("chain"), body.get("wallet")
    if not chain or not wallet:
        raise HTTPException(400, "chain and wallet are required")
    from intel import incremental
    doc = incremental.refresh(chain, wallet, force=True)
    return {"ok": bool(doc), "quality": (doc or {}).get("data_quality")}


# ------------------------------------------------------------- tracking --
#
# Every route here calls tracking_service and holds no policy of its own --
# the same rule the watch routes follow, and it matters more here because the
# other front end is an inline keyboard on a phone. Two implementations of
# "what does saving this form mean" would be two different subscriptions from
# two buttons that say the same thing.
#
# `chat_id` is required on the mutating routes and is not inferred. A
# subscription belongs to a room, and a dashboard that guessed which room would
# quietly send somebody else's follow-ups to the home group.


@router.get("/tracking/vocabulary")
def tracking_vocabulary(authorization: str | None = Header(default=None)):
    """The intervals, events, thresholds and defaults the form is built from.

    Served rather than duplicated in the frontend. A React file with its own
    copy of the event list is a checkbox that exists in the browser and not in
    the worker -- the user selects it, saves, and is never told anything.
    """
    _auth(authorization)
    return {
        "intervals": [{"name": n, "seconds": s}
                      for n, s in tracking_service.INTERVALS.items()
                      if s >= tracking_service.MIN_INTERVAL_SEC],
        "durations": [{"name": n, "seconds": s}
                      for n, s in tracking_service.DURATIONS.items()],
        "events": {
            "wallet": _events_out(tracking_service.WALLET_EVENTS),
            "token": _events_out(tracking_service.TOKEN_EVENTS),
            "position": _events_out(tracking_service.POSITION_EVENTS),
        },
        "thresholds": tracking_service.THRESHOLDS,
        "defaults": tracking_service.DEFAULTS,
        "limits": {"max_active_per_chat": tracking_service.MAX_ACTIVE_PER_CHAT,
                   "min_interval_seconds": tracking_service.MIN_INTERVAL_SEC},
    }


def _events_out(group: dict) -> list[dict]:
    """Each event with the one field the form actually needs to warn about:
    whether choosing it will cost provider calls."""
    return [{"key": k, "label": v["label"],
             "costs_lookups": v.get("needs") == "market",
             "threshold": v.get("threshold")} for k, v in group.items()]


@router.get("/tracking")
def tracking_list(chat_id: int | None = None, status: str | None = None,
                  limit: int = Query(100, le=500),
                  authorization: str | None = Header(default=None)):
    """Every subscription, or one chat's. The watchlist page reads this.

    ONE shape from both branches. They returned two: `tracking_all` already
    wraps its rows as {"ok", "tracking"}, so the all-branch was
    {"tracking": {"ok": ..., "tracking": [...]}} while the per-chat branch was
    {"tracking": [...]}. The page calls `.map()` on it, so the unfiltered view
    -- the default, and the one the Watches tab opens on -- would have thrown
    on a list that renders perfectly when a chat is named.

    Caught by a smoke test whose `len()` read 2 where one subscription existed;
    it was counting the keys of a dict it should never have been handed.
    """
    _auth(authorization)
    if chat_id is not None:
        return {"ok": True,
                "tracking": tracking_service.for_chat(chat_id, status=status,
                                                      limit=limit)}
    return query_service.tracking_all(status=status, limit=limit)


@router.get("/tokens/{chain}/{token}/tracking")
def tracking_get(chain: str, token: str, chat_id: int,
                 authorization: str | None = Header(default=None)):
    _auth(authorization)
    return tracking_service.get(chat_id, chain, token)


@router.post("/tokens/{chain}/{token}/tracking")
async def tracking_create(chain: str, token: str, request: Request,
                          authorization: str | None = Header(default=None)):
    """Turn tracking on, or replace what is there.

    POST and PATCH both land on `enable`, which upserts. That is deliberate:
    the table has one row per (chat, chain, token) and pressing Save twice, or
    from two tabs, must not become two subscriptions that each send every
    update (SS15). Idempotency is the constraint's job, not the verb's.
    """
    _auth(authorization)
    body = await request.json()
    chat_id = body.get("chat_id")
    if chat_id is None:
        raise HTTPException(400, "chat_id is required")
    res = tracking_service.enable(
        int(chat_id), chain, token, symbol=body.get("symbol"),
        duration=body.get("duration"), intervals=body.get("intervals"),
        events=body.get("events"), thresholds=body.get("thresholds"),
        created_by=body.get("created_by"))
    if not res.get("ok"):
        raise HTTPException(400, res.get("detail") or res.get("error")
                            or "could not save tracking")
    return res


@router.patch("/tokens/{chain}/{token}/tracking")
async def tracking_update_route(chain: str, token: str, request: Request,
                                authorization: str | None = Header(default=None)):
    """Edit a running subscription. The old schedule is replaced, not added to.

    `enable` recomputes `next_check_ts` from the new intervals, so an edit
    cannot leave the previous cadence running alongside the new one -- which
    would be a subscription checking twice as often as its card says.
    """
    _auth(authorization)
    return await tracking_create(chain, token, request, authorization)


@router.delete("/tokens/{chain}/{token}/tracking")
async def tracking_delete(chain: str, token: str, request: Request,
                          authorization: str | None = Header(default=None)):
    _auth(authorization)
    body = await request.json()
    chat_id = body.get("chat_id")
    if chat_id is None:
        raise HTTPException(400, "chat_id is required")
    res = tracking_service.stop_for(int(chat_id), chain, token)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error") or "not tracked")
    return res


@router.post("/tracking/{tracking_id}/pause")
def tracking_pause(tracking_id: int,
                   authorization: str | None = Header(default=None)):
    _auth(authorization)
    res = tracking_service.pause(tracking_id)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error") or "not found")
    return res


@router.post("/tracking/{tracking_id}/resume")
def tracking_resume(tracking_id: int,
                    authorization: str | None = Header(default=None)):
    _auth(authorization)
    res = tracking_service.resume(tracking_id)
    if not res.get("ok"):
        raise HTTPException(400, res.get("detail") or res.get("error")
                            or "could not resume")
    return res


@router.post("/tracking/{tracking_id}/stop")
def tracking_stop(tracking_id: int,
                  authorization: str | None = Header(default=None)):
    _auth(authorization)
    res = tracking_service.stop(tracking_id)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error") or "not found")
    return res


@router.post("/tracking/{tracking_id}/test")
def tracking_test(tracking_id: int,
                  authorization: str | None = Header(default=None)):
    """Evaluate a subscription NOW and report what it would have said.

    Deliberately reads no market and sends no message: it answers "what do the
    rows the bot already has say about this subscription", which is the
    question somebody tuning a form actually has. A test button that spent a
    provider call every press would be the behaviour this whole change removes,
    in miniature.
    """
    _auth(authorization)
    sub = tracking_service.by_id(tracking_id)
    if not sub:
        raise HTTPException(404, "not found")
    verdict = tracking_service.evaluate(sub, market=None)
    return {"ok": True, "result": verdict["result"],
            "events": verdict["events"], "sent": False,
            "note": "evaluated against stored rows only; no market was read "
                    "and nothing was sent"}


@router.get("/tracking/{tracking_id}/checks")
def tracking_checks(tracking_id: int, limit: int = Query(50, le=200),
                    authorization: str | None = Header(default=None)):
    """The cost ledger for one subscription: every check, and what it spent."""
    _auth(authorization)
    return {"checks": tracking_service.checks(tracking_id, limit=limit)}


@router.get("/tracking/health")
def tracking_health(hours: int = Query(1, ge=1, le=168),
                    authorization: str | None = Header(default=None)):
    """SS27: is tracking still burning credits?

    The pair that answers it is `no_change` beside `events_triggered`. A
    subscription generating a hundred quiet checks per event is one whose
    thresholds are set too tight, and the number is the only way to see that
    from outside.
    """
    _auth(authorization)
    return tracking_service.health(hours=hours)


# ---------------------------------------------------------------------------
# WALLET INTELLIGENCE
#
# The permanent record, reachable. Every route below reads or writes through
# `services/`, so the dashboard and Telegram cannot disagree about what a
# promotion does or which thresholds a recommendation used.
#
# Exports sit behind the same `_auth` as everything else (§38): this data is
# every wallet the bot has ever found interesting, and an unauthenticated
# download of it is the whole intelligence database.
# ---------------------------------------------------------------------------


@router.get("/intel/wallets")
def intel_wallets(limit: int = Query(50, le=200), offset: int = 0,
                  chain: str | None = None, status: str | None = None,
                  order_by: str = Query("discovery"),
                  order_dir: str = Query("desc"),
                  min_observations: int | None = None,
                  min_tokens: int | None = None,
                  min_signal: float | None = None,
                  min_discovery: float | None = None,
                  max_bot: float | None = None,
                  exclude_bots: int = 1,
                  since_ts: int | None = None,
                  until_ts: int | None = None,
                  quality: str | None = None,
                  source: str | None = None, search: str | None = None,
                  min_worth: float | None = None, tracked: int = 0,
                  authorization: str | None = Header(default=None)):
    """The wallet leaderboard, filtered.

    One query plus one count however many rows come back -- the N+1 §35
    forbids is prevented in the service, not here, because a second front end
    would otherwise have to remember it too.

    `exclude_bots` defaults to ON (§7). It is a query parameter rather than a
    server-side constant so the SHOW BOTS toggle is one request away and the
    bot wallets are never deleted to achieve the same effect.

    Every filter here is passed straight to the service and applied in SQL, so
    the export at `/intel/export` -- which takes the identical set -- returns
    exactly the wallets this route counted. That is §25 and it holds because
    they are the same call, not because two functions agree today.
    """
    _auth(authorization)
    if order_by not in wallet_intel.ORDERS:
        raise HTTPException(400, f"order_by must be one of "
                                 f"{sorted(wallet_intel.ORDERS)}")
    out = wallet_intel.leaderboard(
        limit=limit, offset=offset, chain=chain, status=status,
        order_by=order_by, order_dir=ordering.direction(order_dir),
        min_observations=min_observations,
        min_tokens=min_tokens, min_signal=min_signal,
        min_discovery=min_discovery, max_bot=max_bot,
        exclude_bots=bool(exclude_bots), since_ts=since_ts, until_ts=until_ts,
        quality=quality, source=source, search=search,
        min_worth=min_worth, tracked=bool(tracked))
    # Which columns the DATABASE can order by, travelling with the rows.
    # Without it the table has to keep its own copy of this list, and a column
    # whose arrow sorts the fetched page while claiming to sort the set is the
    # bug this whole parameter exists to remove.
    out["sortable"] = ordering.keys(wallet_intel.ORDERS)
    out["order_by"] = order_by
    out["order_dir"] = ordering.direction(order_dir)
    return out


@router.get("/intel/wallets/{chain}/{address}")
def intel_wallet_detail(chain: str, address: str,
                        authorization: str | None = Header(default=None)):
    """The dossier: registry, status, discovery score, trail, observations."""
    _auth(authorization)
    return wallet_intel.dossier(chain, address)


@router.get("/intel/wallets/{chain}/{address}/observations")
def intel_wallet_observations(chain: str, address: str,
                              limit: int = Query(100, le=500), offset: int = 0,
                              authorization: str | None = Header(default=None)):
    _auth(authorization)
    return {"rows": registry.observations(chain, address, limit=limit,
                                          offset=offset)}


@router.get("/intel/wallets/{chain}/{address}/discovery")
def intel_wallet_discovery(chain: str, address: str,
                           authorization: str | None = Header(default=None)):
    """Why RayTrack knows this wallet: one row per token that taught us."""
    _auth(authorization)
    return {"trail": registry.discovery_trail(chain, address),
            "stats": wallet_intel.discovery_stats(chain, address)}


@router.get("/intel/candidates")
def intel_candidates(limit: int = Query(50, le=200), all: int = 0,
                     tab: str | None = None, chain: str | None = None,
                     authorization: str | None = Header(default=None)):
    """Wallets the system suggests looking at, with the evidence on each.

    A suggestion only. Nothing here promotes anything -- the system
    recommends and a person approves, which is §41 and is also why the
    blockers travel with every row that did not make it.

    Part 19: `tab` picks a lifecycle stage, and `counts` are the same stage
    definitions counted -- the numbers on the tabs and the rows under them
    cannot disagree.
    """
    _auth(authorization)
    return {"rows": wallet_intel.candidates(
                limit=limit, include_recommended_only=not all, tab=tab,
                chain=chain),
            "counts": wallet_intel.candidate_counts(chain=chain),
            "tabs": list(wallet_intel.CANDIDATE_TABS)}


# --------------------------------------------------- the candidate inbox --
#
# `wallet_candidates`: wallets the winner excavation and Discovery proposed.
# Triaged HERE and never in Telegram (.396) -- the end-of-pass announcer
# posted a card per pending candidate and the home group read it as spam.
# Stored reads only on GET; nothing reaches a provider.

@router.get("/candidates")
def candidate_inbox(status: str = "qualified", chain: str | None = None,
                    limit: int = Query(200, le=500),
                    authorization: str | None = Header(default=None)):
    """Qualified (undecided), tracked or rejected candidates, with counts."""
    _auth(authorization)
    from services import wallet_import as _wi
    return {"ok": True, **_wi.inbox(status, chain=chain, limit=limit)}


def _owner_scope(room=None) -> tuple:
    """Whose list a dashboard Track lands in: the owner's, in a TRACKING
    room -- the home room unless the Track modal chose the Godfather group.

    The dashboard holds one admin token and no Telegram identity, so the
    configured owner (`TELEGRAM_ADMIN_IDS`, first) is the person, and the
    room is where its alerts go -- the same entry the owner's own /add in
    that room writes. Never a typed chat: `tracked_wallets.owner_scope`
    answers (None, None) for any room that is not a tracking room.
    """
    from services import tracked_wallets as _tw
    return _tw.owner_scope(room)


async def _track_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:                                        # noqa: BLE001
        body = None
    return body if isinstance(body, dict) else {}


def _track_room_or_400(body: dict) -> tuple:
    """(scope, owner) for a Track request, or a 400 that says why."""
    from services import tracked_wallets as _tw
    if _tw.owner_id() is None:
        raise HTTPException(400, "no owner is configured (TELEGRAM_ADMIN_IDS)")
    room = body.get("room")
    scope, owner = _owner_scope(room)
    if scope is None:
        raise HTTPException(
            400, "tracking goes only to the Home or Godfather group; "
                 f"{room!r} is not one of them" if room not in (None, "")
            else "no tracking room is configured "
                 "(TELEGRAM_CHAT_IDS, GODFATHER_CHAT_ID)")
    return scope, owner


@router.post("/candidates/{wallet}/track")
async def candidate_track(wallet: str, request: Request,
                          authorization: str | None = Header(default=None)):
    """Track it: the owner's list in a tracking room, tracking on, and the
    candidate PROMOTED onto probation. Sends no Telegram message.

    A body from the Track modal (nickname, alerts_on, thresholds, room)
    is passed through to the one tracking service; an empty body tracks
    it in the home room with alerts left as they were."""
    _auth(authorization)
    from services import wallet_import as _wi
    cand = _wi.candidate_by_address(wallet)
    if not cand:
        raise HTTPException(404, "no such candidate")
    body = await _track_body(request)
    scope, owner = _track_room_or_400(body)
    prefs = ({k: body.get(k) for k in ("nickname", "alerts_on", "thresholds")}
             if any(k in body for k in ("nickname", "alerts_on", "thresholds"))
             else None)
    got = _wi.track(cand, scope, owner, by="dashboard", prefs=prefs)
    if not got.get("ok"):
        raise HTTPException(400, str(got.get("outcome") or "could not track"))
    # The webhook streams tracked wallets; a list change it was not told
    # about is a wallet nobody is actually watching.
    synced = None
    try:
        import httpx
        import commands as _cmd
        async with httpx.AsyncClient() as c:
            synced = await _cmd.sync_webhook(c)
    except Exception as e:                                   # noqa: BLE001
        synced = f"webhook not synced: {type(e).__name__}"
    from services import tracked_wallets as _tw
    _tw.forget_cache()
    return {"ok": True, "address": got["address"], "outcome": got["outcome"],
            "tracking": bool((got.get("entry") or {}).get("tracking")),
            "alerts": bool((got.get("entry") or {}).get("alerts")),
            "room": str(scope),
            "entry": _tw.describe(got["address"], got.get("entry")),
            "webhook": synced}


@router.post("/candidates/{wallet}/reject")
def candidate_reject(wallet: str,
                     authorization: str | None = Header(default=None)):
    """Out of the inbox. Kept for 14 days, then purged by retention."""
    _auth(authorization)
    from services import wallet_import as _wi
    cand = _wi.candidate_by_address(wallet)
    if not cand:
        raise HTTPException(404, "no such candidate")
    return {"ok": _wi.reject(cand, by="dashboard"), "address": wallet}


# ---- tracking ----
#
# Owner sections 39-43: ONE Track for the dashboard, Telegram's /add and the
# candidate inbox (`services/tracked_wallets`), recorded in the owner's list
# in a TRACKING room. The rooms are the Home and Godfather groups from
# configuration, offered as a list; anything else is a 400, because a typed
# chat id is somebody else's group receiving the owner's wallets. GETs read
# stored rows only and never call a provider.

_TRACK_CHAINS = ("solana", "ethereum", "base", "bnb", "robinhood")


async def _resync_webhook() -> str:
    """The webhook streams tracked wallets; a list change it was not told
    about is a wallet nobody is actually watching."""
    try:
        import httpx
        import commands as _cmd
        async with httpx.AsyncClient() as c:
            return await _cmd.sync_webhook(c)
    except Exception as e:                                   # noqa: BLE001
        return f"webhook not synced: {type(e).__name__}"


@router.get("/tracked/vocabulary")
def tracked_vocabulary(authorization: str | None = Header(default=None)):
    """What the Track modal renders: recorded kinds, the alert categories
    that can fire, their USD bars and the limits, from the deciding code."""
    _auth(authorization)
    from services import tracked_wallets as _tw
    return _tw.vocabulary()


@router.get("/tracked/rooms")
def tracked_rooms(authorization: str | None = Header(default=None)):
    """The only rooms tracking may reach, each with its effective bars."""
    _auth(authorization)
    from services import tracked_wallets as _tw
    return {"rooms": _tw.rooms(), "owner_configured": _tw.owner_id() is not None}


@router.get("/wallets/{chain}/{address}/track")
def wallet_track_state(chain: str, address: str,
                       authorization: str | None = Header(default=None)):
    """The owner's tracking of this wallet, per tracking room, and its
    canonical nickname -- what the Track modal pre-fills from."""
    _auth(authorization)
    import personal as _personal
    from services import tracked_wallets as _tw
    nick = None
    try:
        from data import nicknames as _nn
        nick = _nn.get(address)
    except Exception:                                        # noqa: BLE001
        nick = None
    return {"ok": True, "address": _personal.norm(address),
            "family": _personal.chain_of(address),
            "nickname": nick, "entries": _tw.owner_entries(address)}


@router.post("/wallets/{chain}/{address}/track")
async def wallet_track(chain: str, address: str, request: Request,
                       authorization: str | None = Header(default=None)):
    """Track this wallet (or, with `{"tracking": false}`, stop) in the
    owner's list in the chosen tracking room. Body: nickname, alerts_on,
    thresholds ({min_*_usd: dollars}), room (an id from /tracked/rooms)."""
    _auth(authorization)
    import personal as _personal
    from services import tracked_wallets as _tw
    chain = (chain or "").lower()
    if chain not in _TRACK_CHAINS:
        raise HTTPException(400, f"chain must be one of {list(_TRACK_CHAINS)}")
    fam = _personal.chain_of(address)
    if not fam or fam != ("solana" if chain == "solana" else "evm"):
        raise HTTPException(400, f"not a {chain} wallet address")
    body = await _track_body(request)
    scope, owner = _track_room_or_400(body)
    if body.get("remove") is True:
        # Remove = gone from the list (2026-10-21), its record kept.
        got = _tw.remove(address, scope=scope, user_id=owner)
        if not got.get("ok"):
            raise HTTPException(404, "this wallet is not in that room's list")
    elif body.get("tracking") is False:
        got = _tw.untrack(address, scope=scope, user_id=owner)
        if not got.get("ok"):
            raise HTTPException(404, "this wallet is not tracked in that room")
    else:
        got = _tw.track(address, scope=scope, user_id=owner,
                        nickname=body.get("nickname") or None,
                        alerts_on=body.get("alerts_on"),
                        thresholds=body.get("thresholds"),
                        canonical_name=True, by="dashboard")
        if not got.get("ok"):
            raise HTTPException(400, str(got.get("outcome") or "could not track"))
    webhook = (await _resync_webhook() if got.get("webhook_changed")
               else "unchanged")
    _tw.forget_cache()
    # Every cached page naming the wallet re-reads whether it is tracked
    # (the wallet page, Good wallets' row, All wallets' list) -- owner,
    # 2026-10-21: a removed wallet must read "not tracked" everywhere.
    names = {a.lower() for a in (address, got.get("address")) if a}
    for k in [k for k in list(_RESPONSE_CACHE)
              if any(a in str(k).lower() for a in names)]:
        _RESPONSE_CACHE.pop(k, None)
    try:
        from services import wallet_discovery as _wd
        _wd._DISCOVERED_CACHE.clear()
    except Exception:                                        # noqa: BLE001
        pass
    labels = {r["id"]: r["label"] for r in _personal.tracking_rooms()}
    # The canonical nickname as STORED after this Track (trimmed, capped), so
    # the modal can say what every wallet row now shows. None when the store
    # will not answer -- never the typed name guessed at.
    nick = None
    try:
        from data import nicknames as _nn
        nick = _nn.get(got["address"])
    except Exception:                                        # noqa: BLE001
        nick = None
    return {"ok": True, "address": got["address"], "outcome": got["outcome"],
            "room": str(scope), "room_label": labels.get(scope),
            "entry": _tw.describe(got["address"], got.get("entry")),
            "nickname": nick, "named": bool(got.get("named")),
            "webhook": webhook}


@router.get("/tracked-performance")
def tracked_performance_table(authorization: str | None = Header(default=None)):
    """Tracked performance: every tracked buy and what its token did since,
    as last rebuilt (every 4 hours, or a Refresh press). Stored reads."""
    _auth(authorization)
    from services import tracked_performance as _tp
    return _tp.status()


@router.post("/tracked-performance/refresh")
async def tracked_performance_refresh(authorization: str | None = Header(default=None)):
    """The Refresh button: re-read the market for stale tokens and rebuild
    now. Once per cooldown; a second press is a 429 saying when."""
    _auth(authorization)
    from services import tracked_performance as _tp
    got = _tp.press()
    if not got.get("ok"):
        raise HTTPException(429, got.get("why") or "refreshed recently")
    return await _tp.rebuild()


@router.get("/tracked-wallets")
def tracked_wallets_performance(chain: str | None = None, who: str = "mine",
                                authorization: str | None = Header(default=None)):
    """Tracked Wallet Performance: every tracked wallet with its positions,
    recent trades, DCA, realised and unrealised P&L and last activity, from
    the one ledger. Cached 45s in the service; stored reads only."""
    _auth(authorization)
    from services import tracked_wallets as _tw
    return _tw.performance(chain, who)


@router.get("/tracked-alerts")
def tracked_alerts_feed(kind: str | None = None, state: str | None = None,
                        chain: str | None = None, wallet: str | None = None,
                        token: str | None = None,
                        days: int | None = Query(None, alias="range", ge=1,
                                                 le=3650),
                        offset: int = Query(0, ge=0),
                        limit: int = Query(100, ge=1, le=500),
                        authorization: str | None = Header(default=None)):
    """Tracked Alerts: every card a tracked wallet raised, per room, sent or
    not and why. Reported: "I got this alert, now I wanna see this tracking
    alert on dashboard in the respective category and it didnt show" --
    no page read the cards. `kind` is one kind or a group (entries, exits,
    transfers, multiples, buys, adds, sells, notsent); `range` is days.
    Stored reads only."""
    _auth(authorization)
    c = (chain or "").lower()
    if c and c != "all" and c not in _TRACK_CHAINS:
        raise HTTPException(400, f"chain must be one of {list(_TRACK_CHAINS)}")
    from services import tracked_feed as _tf
    got = _tf.feed(kind=kind, state=state, chain=chain, wallet=wallet,
                   token=token, days=days, offset=offset, limit=limit)
    if got.get("bad_request"):
        raise HTTPException(400, got.get("reason") or "bad filter")
    return got


@router.get("/tracked-wallets/{chain}/{address}/history")
def tracked_wallet_history(chain: str, address: str,
                           days: int = Query(90, ge=1, le=730),
                           authorization: str | None = Header(default=None)):
    """One tracked wallet's performance over time (one stored row per day),
    what became of each entry it made, and its card counts. Asked for as "a
    database of its performance overtime". Stored reads only."""
    _auth(authorization)
    chain = (chain or "").lower()
    if chain not in _TRACK_CHAINS:
        raise HTTPException(400, f"chain must be one of {list(_TRACK_CHAINS)}")
    from services import tracked_feed as _tf
    return _tf.history(chain, address, days=days)


@router.get("/tracked-wallets/export")
def tracked_wallets_export(fmt: str = Query("xlsx"), chain: str | None = None,
                           who: str = "mine",
                           authorization: str | None = Header(default=None)):
    """The whole tracked-wallet view as a file -- every wallet, not a page."""
    _auth(authorization)
    from services import tracked_wallets as _tw
    out = _tw.export(fmt, chain, who)
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/watchers")
def intel_watchers(status: str | None = "active", chain: str | None = None,
                   authorization: str | None = Header(default=None)):
    _auth(authorization)
    return {"rows": registry.watchers(status=status, chain=chain)}


@router.get("/intel/health")
def intel_health(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return wallet_intel.health()


# The Data Foundation page and the two forced repairs. They lived in
# `dashboard/patterns_api.py` (`/patterns/foundation`, `/patterns/repair/*`)
# and were MOVED, not deleted, when the pattern layer was retired: the graph
# and the funding flags belong to wallet intelligence, which still runs.
@router.get("/intel/foundation")
def intel_foundation(days: int = Query(90, ge=1, le=365),
                     authorization: str | None = Header(default=None)):
    """Whether the data underneath wallet intelligence can be trusted."""
    _auth(authorization)
    return {"ok": True, **wallet_intel.foundation(days)}


@router.post("/intel/repair/funding-flags")
def intel_repair_funding_flags(batches: int = Query(4, ge=1, le=40),
                               size: int = Query(500, ge=50, le=2000),
                               authorization: str | None = Header(default=None)):
    """Recompute stored funding-edge service flags. Bounded and idempotent."""
    _auth(authorization)
    return {"ok": True, **wallet_intel.repair_funding_flags(batches, size)}


@router.post("/intel/repair/relationships")
def intel_repair_relationships(full: bool = Query(False),
                               authorization: str | None = Header(default=None)):
    """Derive shared-funder relationships. `full=true` rebuilds from zero,
    which is what to use after the flag repair changed which edges count."""
    _auth(authorization)
    pairs = wallet_intel.derive_funding_relationships(full=bool(full))
    return {"ok": True, "pairs": pairs, "full": bool(full),
            "graph": wallet_intel.graph_health()}


# Operators, discovery effectiveness and the population cleanup (spec 26,
# 27, 33). Every GET is a store read; the two POSTs that write are the
# operator recompute and the cleanup, and the cleanup records who ran it.
@router.get("/intel/operators")
def intel_operators(chain: str | None = None, strength: str | None = None,
                    limit: int = Query(50, ge=1, le=200),
                    offset: int = Query(0, ge=0),
                    authorization: str | None = Header(default=None)):
    """Wallets that are probably one operator, grouped, with the evidence.
    POSSIBLE / LIKELY only -- never verified, never an accusation."""
    _auth(authorization)
    from services import operators
    return {"ok": True, **operators.groups(chain=chain or None,
                                           strength=strength, limit=limit,
                                           offset=offset)}


@router.get("/intel/operators/wallet")
def intel_operator_of_wallet(chain: str, address: str,
                             authorization: str | None = Header(default=None)):
    """The operator group one wallet belongs to, or `group: null`."""
    _auth(authorization)
    from services import operators
    return {"ok": True, "group": operators.of_wallet(chain, address)}


@router.get("/intel/operators/group/{operator_id}")
def intel_operator_group(operator_id: str,
                         authorization: str | None = Header(default=None)):
    _auth(authorization)
    from services import operators
    got = operators.group(operator_id)
    if not got:
        raise HTTPException(404, "no such operator group")
    return {"ok": True, "group": got}


@router.post("/intel/operators/recompute")
def intel_operators_recompute(force: bool = Query(True),
                              authorization: str | None = Header(default=None)):
    """A bounded operator pass now (store reads only, no provider)."""
    _auth(authorization)
    from services import operators, top_wallets as _tw
    got = operators.derive(force=bool(force))
    _tw.clear_cache()
    return {"ok": True, **got}


@router.get("/intel/discovery-effectiveness")
def intel_discovery_effectiveness(
        authorization: str | None = Header(default=None)):
    """Per discovery source and period: how many wallets later proved out.
    Reads the stored classification; computes nothing about a wallet."""
    _auth(authorization)
    from services import discovery_effectiveness as de
    return {"ok": True, **de.report()}


@router.get("/intel/cleanup/last")
def intel_cleanup_last(authorization: str | None = Header(default=None)):
    """The newest cleanup run (preview counts, examples, who applied it)."""
    _auth(authorization)
    from services import wallet_cleanup as wc
    run = wc.last_run()
    # WHO LAST CHANGED THE RANKINGS is a different question from "what is
    # the newest run": a preview after an apply is the newest run and
    # carries no applier, so the page would say nobody ever applied one.
    # One indexed read for the newest APPLIED run, beside it.
    applied = run if (run or {}).get("applied_at") else None
    if applied is None:
        try:
            from data import engine as _eng
            r = _eng.one("SELECT id FROM wallet_cleanup_runs WHERE "
                         "applied_at IS NOT NULL ORDER BY id DESC LIMIT 1")
            applied = wc._run_row(int(r["id"])) if r else None
        except Exception:                                    # noqa: BLE001
            applied = None
    return {"ok": True, "run": run, "last_applied": applied,
            **wc.vocabulary()}


@router.get("/intel/cleanup/wallets")
def intel_cleanup_wallets(run_id: int | None = None, cls: str | None = None,
                          limit: int = Query(100, ge=1, le=500),
                          offset: int = Query(0, ge=0),
                          authorization: str | None = Header(default=None)):
    _auth(authorization)
    from services import wallet_cleanup as wc
    return {"ok": True, **wc.wallets(run_id=run_id, cls=cls, limit=limit,
                                     offset=offset)}


@router.post("/intel/cleanup/preview")
async def intel_cleanup_preview(request: Request,
                                authorization: str | None = Header(default=None)):
    """Classify the whole population. Changes NO ranking flag. Runs on a
    thread unless `wait` is true; poll `/intel/cleanup/last`."""
    _auth(authorization)
    from services import wallet_cleanup as wc
    try:
        body = await request.json()
    except Exception:                                        # noqa: BLE001
        body = {}
    body = body if isinstance(body, dict) else {}
    return wc.preview(by=body.get("by") or "dashboard",
                      wait=bool(body.get("wait")))


@router.post("/intel/cleanup/apply")
async def intel_cleanup_apply(request: Request,
                              authorization: str | None = Header(default=None)):
    """Apply the newest preview: ACTIVE/EXCLUDED flags only. Never deletes
    a wallet; never changes a dormant one."""
    _auth(authorization)
    from services import wallet_cleanup as wc
    try:
        body = await request.json()
    except Exception:                                        # noqa: BLE001
        body = {}
    body = body if isinstance(body, dict) else {}
    got = wc.apply(run_id=body.get("run_id"), by=body.get("by") or "dashboard")
    if not got.get("ok"):
        raise HTTPException(409, got.get("why") or "refused")
    return got


@router.post("/intel/wallets/{chain}/{address}/status")
async def intel_set_status(chain: str, address: str, request: Request,
                           authorization: str | None = Header(default=None)):
    """Move a wallet through the workflow.

    One route for every transition rather than five verbs, because they are
    the same operation with a different value and five routes is five places
    to forget the audit row.
    """
    _auth(authorization)
    body = await request.json()
    status = (body.get("status") or "").upper()
    if status not in registry.STATUSES:
        raise HTTPException(400, f"status must be one of {registry.STATUSES}")
    if status == "WATCHER":
        # Promotion is its own operation: it writes a watcher row as well, and
        # letting it happen through a bare status write would leave a wallet
        # marked WATCHER that no watcher registry knows about.
        return registry.add_watcher(chain, address, reason=body.get("reason"),
                                    by=body.get("by") or "dashboard",
                                    config=body.get("config"))
    return registry.set_status(
        chain, address, status, reason=body.get("reason"),
        notes=body.get("notes"), by=body.get("by") or "dashboard",
        snoozed_until=body.get("snoozed_until"))


@router.post("/intel/wallets/{chain}/{address}/watcher")
async def intel_watcher(chain: str, address: str, request: Request,
                        authorization: str | None = Header(default=None)):
    """Promote, pause, resume or remove a watcher.

    Removing sets a status and never DELETEs -- "we watched this and stopped"
    is an answer worth keeping, and a missing row would say "we never watched
    it", which is a different and false one.
    """
    _auth(authorization)
    body = await request.json()
    action = (body.get("action") or "add").lower()
    if action == "add":
        return registry.add_watcher(chain, address, reason=body.get("reason"),
                                    by=body.get("by") or "dashboard",
                                    config=body.get("config"),
                                    chat_id=body.get("chat_id"))
    if action in ("pause", "resume", "remove"):
        mapped = {"pause": "paused", "resume": "active", "remove": "removed"}
        return registry.set_watcher_status(chain, address, mapped[action],
                                           by=body.get("by") or "dashboard")
    raise HTTPException(400, "action must be add, pause, resume or remove")


@router.post("/intel/wallets/{chain}/{address}/label")
async def intel_label(chain: str, address: str, request: Request,
                      authorization: str | None = Header(default=None)):
    """A human verdict on something the bot claimed. Kept, not acted on."""
    _auth(authorization)
    body = await request.json()
    out = registry.label_observation(
        chain, address, (body.get("verdict") or "").upper(),
        alert_id=body.get("alert_id"),
        observation_id=body.get("observation_id"),
        reason=body.get("reason"), by=body.get("by") or "dashboard")
    if out is None:
        raise HTTPException(400, "verdict must be VALID, FALSE_POSITIVE or UNKNOWN")
    return {"id": out}


# ---- nicknames ----
#
# Section 38: "Anywhere a wallet is shown, provide ADD NICKNAME / EDIT
# NICKNAME." ONE store (`data/nicknames`, held in process), read by every
# card, list and export; the address stays the identity. The SPA fetches
# the whole map once per session (`lib/nicknames.ts`, not a polling clock)
# and again only after an edit, so a page of 200 wallets costs no request
# per row.

def _nick_address(address: str) -> str:
    """A Solana or EVM wallet address, or a 400: a name keyed by a typo
    would be a name nothing ever reads."""
    import re
    a = (address or "").strip()
    if not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}|0x[0-9a-fA-F]{40}", a):
        raise HTTPException(400, "not a Solana or EVM wallet address")
    return a


@router.get("/nicknames")
def nicknames_map(authorization: str | None = Header(default=None)):
    """Every wallet's nickname, {address: name}: one read of an in-process
    map, never a provider."""
    _auth(authorization)
    from data import nicknames
    names = nicknames.all_names()
    return {"nicknames": names, "count": len(names)}


@router.put("/nicknames/{address}")
async def nickname_set(address: str, request: Request,
                       authorization: str | None = Header(default=None)):
    """Name (or rename) a wallet; an empty name clears it. Answers with
    what was STORED -- trimmed and capped -- so the page shows the truth."""
    _auth(authorization)
    a = _nick_address(address)
    try:
        body = await request.json()
    except Exception:                                        # noqa: BLE001
        body = {}
    raw = (body or {}).get("nickname") if isinstance(body, dict) else None
    from data import nicknames
    if not nicknames.set(a, raw if raw is not None else "", by="dashboard"):
        raise HTTPException(503, "the nickname could not be saved")
    return {"address": nicknames.norm(a), "nickname": nicknames.get(a)}


@router.delete("/nicknames/{address}")
def nickname_clear(address: str,
                   authorization: str | None = Header(default=None)):
    """Remove a wallet's nickname. The wallet and its record are untouched."""
    _auth(authorization)
    a = _nick_address(address)
    from data import nicknames
    if not nicknames.clear(a):
        raise HTTPException(503, "the nickname could not be cleared")
    return {"address": nicknames.norm(a), "nickname": None}


@router.post("/intel/bulk/status")
async def intel_bulk_status(request: Request,
                            authorization: str | None = Header(default=None)):
    """The same transition over many wallets.

    Reports per-wallet outcomes rather than one boolean: a bulk action that
    half worked and says "ok" is worse than one that failed, because nobody
    goes back to check which half.
    """
    _auth(authorization)
    body = await request.json()
    status = (body.get("status") or "").upper()
    wallets = body.get("wallets") or []
    if status not in registry.STATUSES:
        raise HTTPException(400, f"status must be one of {registry.STATUSES}")
    if not isinstance(wallets, list) or not wallets:
        raise HTTPException(400, "wallets must be a non-empty list")
    if len(wallets) > 200:
        raise HTTPException(400, "at most 200 wallets at a time")

    done, failed = [], []
    for w in wallets:
        chain, addr = w.get("chain"), w.get("address")
        if not chain or not addr:
            failed.append({"wallet": w, "why": "chain and address required"})
            continue
        fn = (registry.add_watcher if status == "WATCHER"
              else lambda c, a, **k: registry.set_status(c, a, status, **k))
        out = fn(chain, addr, reason=body.get("reason"),
                 by=body.get("by") or "dashboard")
        (done if out else failed).append({"chain": chain, "address": addr})
    return {"changed": len(done), "failed": failed, "status": status}


@router.get("/intel/tokens/{chain}/{token}/wallets")
def intel_token_wallets(chain: str, token: str, limit: int = Query(200, le=500),
                        offset: int = 0,
                        authorization: str | None = Header(default=None)):
    """Every wallet a token taught us about.

    Reads observations, never the watch -- this keeps answering after the
    token is unwatched, which is the product rule the whole layer exists for.
    """
    _auth(authorization)
    from data import registry as _reg
    rows = wallet_intel.token_wallets(chain, token, limit=limit,
                                      offset=offset)
    # THE SIZE OF THE SET, not the size of the page. The panel printed
    # `rows.length` as "observed wallets", so the 300 it asked for was
    # the largest number any token could ever have.
    total = _reg.count_wallets_for_token(chain, token)
    return {"rows": rows, "total": total, "limit": limit, "offset": offset,
            "truncated": total is not None and total > offset + len(rows)}


@router.get("/intel/tokens/{chain}/{token}/export")
def intel_token_export(chain: str, token: str, fmt: str = Query("txt"),
                       limit: int = Query(5000, le=5000),
                       view: str | None = None,
                       authorization: str | None = Header(default=None)):
    """The token's wallets, through the VIEW the panel is showing (Biggest
    sellers, Whale, ...) over the whole set -- it ignored the view and
    always sent every wallet in first-seen order."""
    _auth(authorization)
    if view and view not in wallet_export.TOKEN_VIEWS:
        raise HTTPException(400, f"view must be one of "
                                 f"{list(wallet_export.TOKEN_VIEWS)}")
    out = wallet_export.render(
        "token", fmt, wallet_export.gather_token(chain, token, limit=limit,
                                                 view=view))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/watchers/export")
def watchers_export(fmt: str = Query("xlsx"), status: str | None = "active",
                    chain: str | None = None,
                    authorization: str | None = Header(default=None)):
    """§11. The monitored-wallet list, with how each got there."""
    _auth(authorization)
    out = wallet_export.render("watchers", fmt,
                               wallet_export.gather_watchers(
                                   status=status, chain=chain))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/top-wallets/export")
def top_wallets_export(fmt: str = Query("xlsx"), chain: str | None = None,
                       period: str = "30d", min_sample: int = 3,
                       order_by: str = "total_pnl_usd",
                       order_dir: str = "desc",
                       measured_only: int = 1,
                       include_partial: int = 0,
                       evidence_gate: int = 1, include_excluded: int = 0,
                       limit: int = Query(5000, le=5000),
                       behaviour: str | None = None,
                       characteristic: str | None = None,
                       min_evidence: str | None = None,
                       follow: str | None = None,
                       authorization: str | None = Header(default=None)):
    """§11. The same reader the page uses, so the file IS the page.

    IT WAS NOT. The list route takes `include_partial` and the page
    sends that spelling to both; this one only knew `measured_only`,
    so FastAPI dropped the unknown parameter and the export always ran
    measured-only. Ticking "Include partial periods" changed the
    screen and not the file, silently -- which is worse than an export
    that refuses, because a file that disagrees with the page it came
    from is one somebody acts on.

    `measured_only` stays as the older spelling so an existing link
    keeps working; `include_partial` wins when it is sent.
    """
    _auth(authorization)
    picked = _walletui_filters(behaviour, characteristic, min_evidence, follow)
    out = wallet_export.render("top", fmt, wallet_export.gather_top(
        chain=chain, period=period, limit=limit, min_sample=min_sample,
        order_by=order_by, order_dir=order_dir,
        measured_only=(not include_partial) and bool(measured_only),
        # The page's own filters, so the file is the page (see above).
        evidence_gate=bool(evidence_gate),
        include_excluded=bool(include_excluded), **picked))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/candidates/export")
def candidates_export(fmt: str = Query("xlsx"), tab: str | None = None,
                      chain: str | None = None,
                      limit: int = Query(5000, le=5000),
                      authorization: str | None = Header(default=None)):
    """§11. Candidates with the evidence each was surfaced on."""
    _auth(authorization)
    out = wallet_export.render("candidates", fmt,
                               wallet_export.gather_candidates(
                                   tab=tab, chain=chain, limit=limit))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/intel/compare/export")
async def compare_export(request: Request, fmt: str = Query("xlsx"),
                         authorization: str | None = Header(default=None)):
    """§25. The comparison the page is showing, as a file.

    POST and not GET for the same reason `/intel/compare` is: the input is
    a list of wallet addresses, and a GET would put them in an access log.
    """
    _auth(authorization)
    body_in = await request.json()
    out = wallet_export.render("compare", fmt, wallet_export.gather_compare(
        body_in.get("wallets") or [], body_in.get("windows")))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/behaviour/export")
def behaviour_export(fmt: str = Query("xlsx"),
                     limit: int = Query(5000, le=5000),
                     authorization: str | None = Header(default=None)):
    """§25. Every ranked list the Behaviour page shows, in one sheet.

    `limit` defaults to the ceiling rather than the page's 15: the page
    shows what fits on a screen and an export that stopped there would be
    a screenshot with a .xlsx extension.
    """
    _auth(authorization)
    out = wallet_export.render("behaviour", fmt,
                               wallet_export.gather_behaviour(limit=limit))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/export")
def intel_export(fmt: str = Query("txt"), chain: str | None = None,
                 status: str | None = None, source: str | None = None,
                 search: str | None = None,
                 min_observations: int | None = None,
                 min_tokens: int | None = None,
                 min_signal: float | None = None,
                 min_discovery: float | None = None,
                 max_bot: float | None = None,
                 exclude_bots: int = 1,
                 quality: str | None = None,
                 order_by: str = Query("discovery"),
                 order_dir: str = Query("desc"),
                 since_ts: int | None = None, until_ts: int | None = None,
                 limit: int = Query(5000, le=5000),
                 min_worth: float | None = None, tracked: int = 0,
                 verdicts: int = 1,
                 authorization: str | None = Header(default=None)):
    """Export the observed wallet database, filtered exactly like the list.

    The parameter list is deliberately identical to `/intel/wallets`, and both
    end in `wallet_intel.leaderboard`. §25: if the screen says 42 wallets
    match, the file has those 42 -- not the 42 that survived a second filter
    written in Python over one page of results.

    `verdicts` (on by default) adds the ledger's columns -- behaviour,
    evidence, trader quality, profit factor, expectancy, drawdown, recent
    form, signal quality, confidence -- through the batched path Top Wallets
    reads; `verdicts=0` is the old, lighter file.
    """
    _auth(authorization)
    out = wallet_export.render("wallets", fmt, wallet_export.gather_wallets(
        chain=chain, status=status, source=source, search=search,
        min_observations=min_observations, min_tokens=min_tokens,
        min_signal=min_signal, min_discovery=min_discovery, max_bot=max_bot,
        exclude_bots=bool(exclude_bots), quality=quality, order_by=order_by,
        # The list sorts both ways; the file took only the column, so a
        # screen sorted ascending downloaded descending (section 36 audit).
        order_dir=ordering.direction(order_dir),
        since_ts=since_ts, until_ts=until_ts, limit=limit,
        min_worth=min_worth, tracked=bool(tracked) or None,
        verdicts=bool(verdicts)))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


# ---------------------------------------------------------------------------
# WALLET RESEARCH
#
# The measurement half. Every route reads through `services/wallet_perf`, so
# the window arithmetic behind a dashboard chart and the window arithmetic in
# an export are one implementation -- which is the only way "30D win rate"
# means the same thing in both places six months from now.
# ---------------------------------------------------------------------------


@router.get("/intel/wallets/{chain}/{address}/performance")
def intel_wallet_performance(chain: str, address: str,
                             window: str | None = None,
                             authorization: str | None = Header(default=None)):
    """One window, or every window at once when none is named."""
    _auth(authorization)
    if window and window not in wallet_perf.WINDOWS:
        raise HTTPException(400, f"window must be one of "
                                 f"{list(wallet_perf.WINDOWS)}")
    if window:
        return wallet_perf.performance(chain, address, window)
    return {"windows": wallet_perf.windows(chain, address),
            "available": list(wallet_perf.WINDOWS)}


@router.get("/intel/wallets/{chain}/{address}/timeline")
def intel_wallet_timeline(chain: str, address: str,
                          limit: int = Query(120, le=500),
                          token: str | None = None,
                          kinds: str | None = None,
                          since_ts: int | None = None,
                          min_signal: float | None = None,
                          authorization: str | None = Header(default=None)):
    """Meaningful events only, filterable by token, kind, date and score."""
    _auth(authorization)
    want = [k.strip().upper() for k in (kinds or "").split(",") if k.strip()]
    bad = [k for k in want if k not in wallet_perf.TIMELINE_EVENTS]
    if bad:
        raise HTTPException(400, f"unknown event kind(s) {bad}; available "
                                 f"{list(wallet_perf.TIMELINE_EVENTS)}")
    return {"rows": wallet_perf.timeline(
        chain, address, limit=limit, token=token, kinds=want or None,
        since_ts=since_ts, min_signal=min_signal),
        "kinds": list(wallet_perf.TIMELINE_EVENTS)}


@router.get("/intel/wallets/{chain}/{address}/capture")
def intel_wallet_capture(chain: str, address: str, window: str = "all",
                         authorization: str | None = Header(default=None)):
    """Exit against the peak of a move this wallet was actually in."""
    _auth(authorization)
    return wallet_perf.profit_capture(chain, address, window)


@router.get("/intel/wallets/{chain}/{address}/origin")
def intel_wallet_origin(chain: str, address: str,
                        authorization: str | None = Header(default=None)):
    """First trade, first token, first funder -- and how sure we are."""
    _auth(authorization)
    return wallet_perf.origin(chain, address)


@router.get("/intel/wallets/{chain}/{address}/export")
def intel_wallet_export(chain: str, address: str, fmt: str = Query("txt"),
                        authorization: str | None = Header(default=None)):
    _auth(authorization)
    out = wallet_export.render("wallet", fmt,
                               wallet_export.gather_wallet(chain, address))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/top-wallets")
def intel_top_wallets(chain: str | None = None, period: str = "30d",
                      min_sample: int = Query(3, ge=1, le=1000),
                      order_by: str = "total_pnl_usd", order_dir: str = "desc",
                      limit: int = Query(50, le=200), offset: int = Query(0, ge=0),
                      include_partial: int = 0,
                      evidence_gate: int = 1, include_excluded: int = 0,
                      behaviour: str | None = None,
                      characteristic: str | None = None,
                      min_evidence: str | None = None,
                      follow: str | None = None,
                      authorization: str | None = Header(default=None)):
    """Top Wallets (Part 44): ledger P&L per period, sorted server-side over
    the whole filtered set. See services/top_wallets.py for the universe.

    `evidence_gate=0` is the raw sort (by default tested wallets lead, so a
    tiny sample cannot outrank them); `include_excluded=1` lists the
    exchanges and machinery the ranking leaves out, with their reason.
    `behaviour`, `characteristic`, `min_evidence` and `follow` are the
    owner's filters (section 35), applied before the sort; an unknown value
    is refused, never read as "no filter"."""
    _auth(authorization)
    from services import top_wallets as _tw
    picked = _walletui_filters(behaviour, characteristic, min_evidence, follow)
    return _tw.top_wallets(chain=chain or None, period=period,
                           min_sample=min_sample, order_by=order_by,
                           order_dir=order_dir, limit=limit, offset=offset,
                           measured_only=not include_partial,
                           evidence_gate=bool(evidence_gate),
                           include_excluded=bool(include_excluded), **picked)


@router.get("/intel/top-wallets/overview")
def intel_wallets_overview(chain: str | None = None,
                           authorization: str | None = Header(default=None)):
    """The Wallets overview tiles: wallets per evidence state and per
    characteristic (observed, measured, proven, notable, dormant, freshies,
    whales, rich), counted on the server from the quality engine -- never by
    a page that fetched every row. Stored reads only, cached; each half says
    what it examined, and a partial universe is labelled a floor."""
    _auth(authorization)
    from services import wallet_overview as _wo
    return _wo.overview(chain=chain or None)


# ---- top traders ----
#
# The Top traders tab (the 2026-10-14 report: "in this category, only show
# top trader good wallets, not to scan top traders"): the good-wallet
# roster's wallets that a scan found among a token's top traders, best P&L
# on that token first, with one line of honest counts. Stored reads and the
# cached ledger batch only; no provider. The walk form, the repeat-trader
# and every-play panels left the page; their routes below stay for the
# exports and Scan History.

@router.get("/wallets/top-traders")
def wallets_top_traders(chain: str | None = None,
                        authorization: str | None = Header(default=None)):
    """Good wallets found as a top trader of a scanned token
    (`wallet_overview.good_top_traders`): one row per wallet, its best play
    (token, rank, P&L $ and % on it), its 30D win rate and lifetime
    realised, and `counts` -- from the top traders of N scanned tokens, how
    many are good, not good, or still being checked."""
    _auth(authorization)
    from services import wallet_overview as _wo
    ch = (chain or "").strip().lower() or None
    return _wo.good_top_traders(ch)


# ---- roster ----
#
# The good-wallet roster (.399): how many wallets are good now and the latest
# changes -- added to or removed from the good category, the quality word
# before and after, and why. The Good wallets tab's header and its "recent
# changes" panel (the 2026-10-09 brief). Stored reads only; no provider, no
# ledger.

@router.get("/wallets/roster")
def wallets_roster(chain: str | None = None,
                   limit: int = Query(30, ge=1, le=100),
                   authorization: str | None = Header(default=None)):
    """The Good wallets tab's header and its "recent changes" panel. The
    count and the baseline are read from the roster's OWN helpers (the
    2026-10-09 brief), not re-derived: `good` is `good_count()`, the number
    the tab's list totals to, and `baseline` says whether changes are being
    announced yet -- with how many verdicts are still on older rules while
    a re-assessment runs. Read-only; `wallet_roster` is not changed here."""
    _auth(authorization)
    from services import wallet_overview as _wo, wallet_roster as _wr
    ch = (chain or "").strip().lower() or None
    out = _wr.recent(chain=ch, limit=limit)
    if not out.get("ok"):
        return out
    b = _wr.baseline(count=True) or {}
    out["baseline"] = b.get("state")
    out["baseline_older"] = b.get("older")
    out["baseline_built_at"] = b.get("built_at")
    out["good"] = _wr.good_count(ch)
    # "N new": members the owner has not opened since they joined.
    out["unopened"] = _wr.unopened_count(ch)
    # "M not tracked yet" in the tab's header, from the list's own reader
    # under its own filter, so the header and "Not tracked yet" agree. A
    # failed read is None ("could not be read"), never 0.
    nt = _wo.members(_wo.GOOD, ch, limit=1, tracked="no",
                     grouped=False) or {}
    out["not_tracked"] = None if nt.get("error") else nt.get("total")
    # "How wallets get checked" rides this read (the 2026-10-10 report), so
    # the Good wallets page keeps its one roster clock: the same status
    # the check route serves, stored reads only. Its own failure is its
    # own section's, never the header's.
    try:
        from services import wallet_check as _wc
        out["check"] = _wc.status()
    except Exception as e:                                   # noqa: BLE001
        out["check"] = {"ok": False,
                        "why": f"could not be read ({type(e).__name__})"}
    return out


# The owner's MANUAL roster actions (master prompt 6.2): membership is
# permanent, so the only way a wallet leaves Good wallets is this button,
# behind a confirmation naming the wallet -- and the only way one the owner
# removed comes back is "Add back". Both go through the ONE service
# (`wallet_roster.remove` / `restore`, written by `data/repo.py`); who is
# recorded as "dashboard", with the optional note. A refusal (not on the
# roster, not removed by hand) is a 409 saying why; a store that did not
# answer is a 503 (it is ours, not the wallet's state); nothing
# half-written. The transaction runs in a worker thread: on the event loop
# it held every other request behind the store's one lock (the review).

async def _roster_note(request: Request) -> str | None:
    body = await _track_body(request)
    note = body.get("note")
    return str(note)[:300] if isinstance(note, str) and note.strip() else None


def _roster_answer(got: dict, chain: str, address: str, refused: str) -> dict:
    """The manual action's answer, and the cached pages it changed. The
    wallet page (`wallet-intel`, 15s) kept saying "good · proven" with
    Remove in its menu after a Remove -- a second press got 409 "already
    removed" (the review) -- so every cached response naming the wallet
    goes, as the other wallet-changing routes do. Case-folded: the page's
    key holds the address as the URL spelled it (a checksummed EVM path),
    and evicting one extra entry costs a rebuild, missing one costs a
    stale page."""
    if not got.get("ok"):
        raise HTTPException(503 if got.get("unavailable") else 409,
                            got.get("reason") or refused)
    names = {a.lower() for a in (address, got.get("wallet")) if a}
    for k in [k for k in list(_RESPONSE_CACHE)
              if any(a in str(k).lower() for a in names)]:
        _RESPONSE_CACHE.pop(k, None)
    # And All wallets' 30s list, whose rows carry the verdict ("REMOVED BY
    # YOU" / GOOD) and whose key does not name the wallet.
    try:
        from services import wallet_discovery as _wd
        _wd._DISCOVERED_CACHE.clear()
    except Exception:                                        # noqa: BLE001
        pass
    # And the Dormant page's 600s split, which files a wallet Good / Proven
    # by roster membership: it kept a removed wallet on "on Good wallets as
    # proven" for ten minutes (the fix review).
    try:
        from services import dormant as _dm
        _dm.clear_split_cache()
    except Exception:                                        # noqa: BLE001
        pass
    return got


@router.post("/wallets/{chain}/{address}/roster/remove")
async def wallet_roster_remove(chain: str, address: str, request: Request,
                               authorization: str | None = Header(default=None)):
    """Remove from Good Wallets, by hand. Keeps the wallet's history,
    discovery records and trades; never re-added automatically."""
    import asyncio as _asyncio
    _auth(authorization)
    from services import wallet_roster as _wr
    note = await _roster_note(request)
    got = await _asyncio.to_thread(_wr.remove, chain, address, by="dashboard",
                                   note=note)
    return _roster_answer(got, chain, address, "not removed")


@router.post("/wallets/{chain}/{address}/roster/restore")
async def wallet_roster_restore(chain: str, address: str, request: Request,
                                authorization: str | None = Header(default=None)):
    """Add back to Good Wallets: only a wallet removed by hand."""
    import asyncio as _asyncio
    _auth(authorization)
    from services import wallet_roster as _wr
    note = await _roster_note(request)
    got = await _asyncio.to_thread(_wr.restore, chain, address, by="dashboard",
                                   note=note)
    return _roster_answer(got, chain, address, "not added back")


# "NEW" on Good wallets (owner, 2026-10-27): a member stays new until its
# wallet page is opened. The wallet page posts `opened` on load (a POST:
# a dashboard GET never writes); "Mark all as seen" posts `opened-all`.
# Both are the roster service's (`wallet_roster.opened` / `all_opened`).

@router.post("/wallets/{chain}/{address}/roster/opened")
async def wallet_roster_opened(chain: str, address: str,
                               authorization: str | None = Header(default=None)):
    """The wallet page was opened: a good wallet stops being "new"."""
    import asyncio as _asyncio
    _auth(authorization)
    from services import wallet_roster as _wr
    got = await _asyncio.to_thread(_wr.opened, chain, address)
    if not got.get("ok"):
        raise HTTPException(503 if got.get("unavailable") else 400,
                            got.get("reason") or "not marked")
    return got


@router.post("/wallets/roster/opened-all")
async def wallet_roster_opened_all(chain: str | None = None,
                                   authorization: str | None = Header(default=None)):
    """Mark every new good wallet as seen."""
    import asyncio as _asyncio
    _auth(authorization)
    from services import wallet_roster as _wr
    got = await _asyncio.to_thread(_wr.all_opened, chain)
    if not got.get("ok"):
        raise HTTPException(503 if got.get("unavailable") else 400,
                            got.get("reason") or "not marked")
    return got


# ---- wallet check ----
#
# The 2026-10-10 report: "no button to run a quick check from all the
# wallets we have to get more good wallets, also no writeup on the web when
# is the auto check runs". GET is the Good wallets page's "how wallets get
# checked" panel (stored reads and configuration, never a provider); POST is
# Run check now (`services/wallet_check.py`): never-read observed wallets
# into the history line plus one verdict pass, at most once per 10 minutes.

@router.get("/wallets/check")
def wallets_check_status(authorization: str | None = Header(default=None)):
    """When and how wallets are checked: the rules from the real constants,
    the last and next verdict sweep, the history line and the counts."""
    _auth(authorization)
    from services import wallet_check as _wc
    return _wc.status()


@router.post("/wallets/check")
def wallets_check_now(authorization: str | None = Header(default=None)):
    """Run check now. A second press inside the cooldown is a 429 saying
    when the next is allowed -- refused out loud, never silently ignored."""
    _auth(authorization)
    from services import wallet_check as _wc
    got = _wc.check_now()
    if not got.get("ok"):
        raise HTTPException(429, got.get("why") or "a check ran recently")
    return got


# ---- walletui ----
#
# The wallet section the owner asked for (sections 35, 36, 56, 57, 59, 69):
# Top Traders' own filters, the characteristic lists behind the overview's
# Freshies / Whales / Rich / Dormant tiles (the SAME stored verdicts the
# tiles count, so tile == list), and the files the candidate inbox, each
# characteristic list and the operator groups had none of. Every GET is a
# stored read; nothing here reaches a provider.

def _walletui_filters(behaviour: str | None, characteristic: str | None,
                      min_evidence: str | None, follow: str | None) -> dict:
    """The owner's Top Traders filters, upper-cased and checked. An unknown
    value is a 400 naming what IS accepted -- read as "no filter" it would
    hand back the whole list under a label that promises a subset."""
    from services import top_wallets as _tw, wallet_quality as _wq
    allowed = {
        "behaviour": set(_tw._behaviours()),
        "characteristic": set(_wq.CHARACTERISTICS),
        "min_evidence": set(_wq.EVIDENCE_STATES),
        "follow": set(_tw.FOLLOW_ORDER) | {"ANY"},
    }
    out: dict = {}
    for name, raw in (("behaviour", behaviour),
                      ("characteristic", characteristic),
                      ("min_evidence", min_evidence), ("follow", follow)):
        v = (raw or "").strip().upper()
        if not v:
            continue
        if v not in allowed[name]:
            raise HTTPException(400, f"{name} must be one of "
                                     f"{sorted(allowed[name])}")
        out[name] = v
    return out


def _walletui_file(kind: str, fmt: str, bundle: dict) -> Response:
    """One export, with the row count and the truncation flag in headers
    the menu reads (`download()` in lib/api.ts), like the Rankings file."""
    out = wallet_export.render(kind, fmt, bundle)
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    meta = bundle.get("meta") or {}
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-RayTrack-Rows": str(meta.get("wallets") or 0),
        "X-RayTrack-Truncated": "1" if meta.get("capped_at") else "0"})


def _walletui_label(label: str) -> str:
    from services import wallet_overview as _wo
    lab = (label or "").strip().upper()
    if lab not in _wo.labels():
        raise HTTPException(400, f"label must be one of {_wo.labels()}")
    return lab


def _walletui_tracked(tracked: str | None) -> str:
    """all / no. Unknown is a 400: read as "all" it would hand back tracked
    wallets under a filter that promised none."""
    from services import wallet_overview as _wo
    v = (tracked or "all").strip().lower()
    if v not in _wo.TRACKED:
        raise HTTPException(400, f"tracked must be one of {list(_wo.TRACKED)}")
    return v


def _walletui_horizon(horizon: str | None) -> str | None:
    """The Good wallets win-rate window: none, or one of WIN_HORIZONS. An
    unknown value is a 400 -- read as "no window" a typo would quietly
    serve the list with no win rate (the 2026-10-11 spec)."""
    from services import wallet_overview as _wo
    v = (horizon or "").strip().lower()
    if not v:
        return None
    if v not in _wo.WIN_HORIZONS:
        raise HTTPException(
            400, f"horizon must be one of {list(_wo.WIN_HORIZONS)}")
    return v


def _walletui_pnl(pnl: str | None) -> str | None:
    """The Good wallets P&L band: none, or one of `PNL_KEYS`. An unknown
    value is a 400 -- read as "every band" a typo would serve the whole
    roster under a band's name."""
    from services import wallet_overview as _wo
    v = (pnl or "").strip().lower()
    if not v:
        return None
    if v not in _wo.PNL_KEYS:
        raise HTTPException(400, f"pnl must be one of {list(_wo.PNL_KEYS)}")
    return v


@router.get("/intel/characteristic/{label}")
def intel_characteristic(label: str, chain: str | None = None,
                         order: str = "evidence",
                         limit: int = Query(50, ge=1, le=200),
                         offset: int = Query(0, ge=0),
                         tracked: str = Query("all"),
                         horizon: str | None = Query(None),
                         pnl: str | None = Query(None),
                         authorization: str | None = Header(default=None)):
    """Freshies, Whales, Rich or classified Dormant wallets: the stored
    verdicts carrying the label -- the rows the overview tile counts. GOOD
    is the good-wallet roster (the Good wallets tab); `tracked=no` leaves
    out the wallets somebody already tracks; `horizon` (30d/60d/90d) adds
    each listed wallet's win rate for that window from the ledger."""
    _auth(authorization)
    from services import wallet_overview as _wo
    lab = _walletui_label(label)
    if order not in _wo.MEMBER_ORDERS:
        raise HTTPException(400, f"order must be one of {list(_wo.MEMBER_ORDERS)}")
    return {"ok": True, **_wo.members(lab, chain or None, limit=limit,
                                      offset=offset, order=order,
                                      tracked=_walletui_tracked(tracked),
                                      horizon=_walletui_horizon(horizon),
                                      pnl=_walletui_pnl(pnl))}


@router.get("/intel/characteristic/{label}/export")
def intel_characteristic_export(label: str, fmt: str = Query("xlsx"),
                                chain: str | None = None,
                                order: str = "evidence",
                                limit: int = Query(5000, ge=1, le=5000),
                                tracked: str = Query("all"),
                                horizon: str | None = Query(None),
                                pnl: str | None = Query(None),
                                authorization: str | None = Header(default=None)):
    """The whole list the page shows, in its order and under its Tracked
    filter, with the verdicts -- and the selected window's win rate when
    the page asked for one."""
    _auth(authorization)
    from services import wallet_overview as _wo
    lab = _walletui_label(label)
    if order not in _wo.MEMBER_ORDERS:
        raise HTTPException(400, f"order must be one of {list(_wo.MEMBER_ORDERS)}")
    return _walletui_file("characteristic", fmt, wallet_export.gather_characteristic(
        label=lab, chain=chain or None, order=order, limit=limit,
        tracked=_walletui_tracked(tracked),
        horizon=_walletui_horizon(horizon), pnl=_walletui_pnl(pnl)))


@router.get("/candidates/export")
def candidate_inbox_export(fmt: str = Query("xlsx"), view: str = "qualified",
                           chain: str | None = None,
                           limit: int = Query(5000, ge=1, le=5000),
                           authorization: str | None = Header(default=None)):
    """The candidate inbox view the page shows (qualified, tracked or
    rejected), every row, with the winners each was early in."""
    _auth(authorization)
    from services import wallet_import as _wi
    if view not in _wi.VIEWS:
        raise HTTPException(400, f"view must be one of {list(_wi.VIEWS)}")
    return _walletui_file("inbox", fmt, wallet_export.gather_inbox(
        view=view, chain=chain or None, limit=limit))


@router.get("/intel/operators/export")
def intel_operators_export(fmt: str = Query("xlsx"), chain: str | None = None,
                           strength: str | None = None,
                           limit: int = Query(5000, ge=1, le=5000),
                           authorization: str | None = Header(default=None)):
    """Every member of every operator group the page's filters match, one
    row each. POSSIBLE / LIKELY -- probably one operator, never verified."""
    _auth(authorization)
    return _walletui_file("operators", fmt, wallet_export.gather_operators(
        chain=chain or None, strength=strength or None, limit=limit))


@router.get("/intel/rankings")
def intel_rankings_index(authorization: str | None = Header(default=None)):
    """Which rankings exist, and the floor each enforces."""
    _auth(authorization)
    return {"rows": wallet_perf.rankings_available(),
            # §25: grouped by the question each ranking answers, so eleven
            # flat tabs stop asking the reader to already know which one
            # they want.
            "groups": wallet_perf.ranking_groups(),
            "windows": list(wallet_perf.WINDOWS)}


# DECLARED BEFORE `/{kind}`, AND IT HAS TO BE. Starlette matches routes in
# declaration order, so a literal path that looks like a path parameter is
# only reachable if it is registered first -- registered after, every
# request for it arrives at `intel_ranking` as `kind="top"` and comes back
# 404 "no ranking 'top'". Moving this below the next function is a working
# route that silently stops existing.
@router.get("/intel/rankings/top")
def intel_rankings_top(kinds: str, chain: str | None = None,
                       limit: int = Query(5, ge=1, le=25),
                       window: str = "all", include_bots: int = 0,
                       min_sample: int | None = Query(None, ge=1, le=1000),
                       authorization: str | None = Header(default=None)):
    """Several short rankings in ONE request.

    The wallets page shows four five-row strips above its table. Each one
    had its own poll, so opening that page opened four connections and
    four authentications for four reads of the same table -- and the
    shared store could not fold them, because four paths are four entries.

    This answers nothing `/intel/rankings/{kind}` does not: it calls the
    same `wallet_perf.ranking` with the same arguments, once per kind, and
    returns them under their keys. An unknown kind is reported in its own
    slot rather than failing the batch, because one bad name in a list of
    four must not blank the other three.
    """
    _auth(authorization)
    if window not in wallet_perf.WINDOWS:
        raise HTTPException(400, f"window must be one of "
                                 f"{list(wallet_perf.WINDOWS)}")
    want = [k for k in (kinds or "").split(",") if k.strip()]
    if not want:
        raise HTTPException(400, "kinds must name at least one ranking")
    if len(want) > 8:
        raise HTTPException(400, "at most 8 rankings in one call")
    out: dict = {}
    for kind in want:
        k = kind.strip()
        if k in out:
            continue
        if k not in wallet_perf.RANKINGS:
            # Its own slot, with the reason. A missing key reads as "no
            # rows" on the page, which is a different and wrong sentence.
            out[k] = {"rows": [],
                      "meta": {"error": f"no ranking {k!r}",
                               "available": sorted(wallet_perf.RANKINGS)}}
            continue
        out[k] = wallet_perf.ranking(k, chain=chain, limit=limit,
                                     window=window,
                                     exclude_bots=not include_bots,
                                     min_sample=min_sample)
    return {"rankings": out, "window": window}


@router.get("/intel/rankings/{kind}")
def intel_ranking(kind: str, chain: str | None = None,
                  limit: int = Query(25, le=200), window: str = "all",
                  include_bots: int = 0,
                  min_sample: int | None = Query(None, ge=1, le=1000),
                  authorization: str | None = Header(default=None)):
    """One ranking. Bots are excluded unless asked for -- §7."""
    _auth(authorization)
    if kind not in wallet_perf.RANKINGS:
        raise HTTPException(404, f"no ranking {kind!r}; available "
                                 f"{sorted(wallet_perf.RANKINGS)}")
    if window not in wallet_perf.WINDOWS:
        raise HTTPException(400, f"window must be one of "
                                 f"{list(wallet_perf.WINDOWS)}")
    return wallet_perf.ranking(kind, chain=chain, limit=limit, window=window,
                               exclude_bots=not include_bots,
                               min_sample=min_sample)


@router.post("/intel/rankings/{kind}/price")
async def intel_ranking_price(kind: str, chain: str | None = None,
                              window: str = "all", include_bots: int = 0,
                              min_sample: int | None = Query(None, ge=1, le=1000),
                              wallets: int = Query(10, ge=1, le=25),
                              authorization: str | None = Header(default=None)):
    """Price the top wallets of THIS ranking, now, on request.

    The Wealth column is the one thing on the page that cannot be filled
    from what RayTrack already stores: it is the wallet's whole portfolio,
    and only a provider knows that. Everything else the page shows was
    ours all along.

    A POST, bounded, and never automatic -- the same rule `token_read`
    and `holdings/refresh` follow: a GET here would price wallets every
    time a tab was left open. `wallet_backfill.snapshot_holdings` is the
    single implementation of "read what this wallet holds"; it already
    reuses a /walletcheck read taken in the last fifteen minutes, stores
    the prices for the ledger, and now writes the worth it established.

    THE SAME ROWS THE SCREEN IS SHOWING, through the same `ranking()`
    call with the same filters, so an operator prices what they are
    looking at rather than whatever the default happened to be.
    """
    _auth(authorization)
    import asyncio as _asyncio
    from services import wallet_backfill as _wb
    if kind not in wallet_perf.RANKINGS:
        raise HTTPException(404, f"no ranking {kind!r}")
    bundle = wallet_perf.ranking(kind, chain=chain, limit=int(wallets),
                                 window=window, exclude_bots=not include_bots,
                                 min_sample=min_sample)
    # ONLY THE ONES THAT NEED IT. Re-reading a wallet whose worth is
    # already on record spends a provider call to learn what we know.
    todo = [(r.get("chain"), r.get("wallet")) for r in bundle.get("rows") or []
            if r.get("wallet") and r.get("worth_usd") is None
            and r.get("worth_state") != "unsupported"]
    if not todo:
        return {"ok": True, "priced": 0, "asked": 0,
                "why": "every wallet on this page already has a worth, or is "
                       "on a chain that has no portfolio source"}
    got = await _asyncio.gather(
        *(_wb.snapshot_holdings(ch, w, priority=1) for ch, w in todo),
        return_exceptions=True)
    priced, failed = 0, []
    for (ch, w), r in zip(todo, got):
        if isinstance(r, dict) and r.get("worth_usd") is not None:
            priced += 1
        else:
            failed.append({"chain": ch, "wallet": w,
                           "why": (r.get("state") if isinstance(r, dict)
                                   else type(r).__name__)})
    for k in [k for k in _RESPONSE_CACHE
              if any(w in str(k) for _c, w in todo)]:
        _RESPONSE_CACHE.pop(k, None)
    # `failed` travels on success too: "priced 6 of 10" is a different
    # sentence from "priced", and a caller that cannot tell them apart
    # will print the second one.
    return {"ok": True, "asked": len(todo), "priced": priced,
            "failed": failed[:10], "failed_count": len(failed)}


@router.get("/intel/rankings/{kind}/export")
def intel_ranking_export(kind: str, fmt: str = Query("txt"),
                         chain: str | None = None,
                         limit: int = Query(5000, ge=1, le=5000),
                         window: str = "all",
                         include_bots: int = 0,
                         min_sample: int | None = Query(None, ge=1, le=1000),
                         authorization: str | None = Header(default=None)):
    """One ranking as a file (§17).

    The same `wallet_perf.ranking` call the list route makes, with the same
    arguments, so the rows in the file are the rows on the screen rather than
    two functions that agree today. The floor travels in the file's own header
    because a league table read without it is a list of names.
    """
    _auth(authorization)
    if kind not in wallet_perf.RANKINGS:
        raise HTTPException(404, f"no ranking {kind!r}; available "
                                 f"{sorted(wallet_perf.RANKINGS)}")
    if window not in wallet_perf.WINDOWS:
        raise HTTPException(400, f"window must be one of "
                                 f"{list(wallet_perf.WINDOWS)}")
    # THE FLOOR TRAVELS TOO. The page lets an operator RAISE a ranking's
    # sample floor and the export ignored it, so a file downloaded from a
    # screen showing eleven rows came back with two hundred -- "an export
    # takes the page's whole filter set", and this one took four of five.
    #
    # AND THE WHOLE RANKING, NOT ITS TOP 200. The page asked for 200 and this
    # route capped at 500, with nothing in the file saying it had stopped.
    # `gather_ranking` reads one row past the ceiling, so the file -- and the
    # header below -- says TRUNCATED only when more wallets really qualify.
    bundle = wallet_export.gather_ranking(kind, chain=chain, limit=limit,
                                          window=window,
                                          exclude_bots=not include_bots,
                                          min_sample=min_sample)
    out = wallet_export.render("ranking", fmt, bundle)
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    meta = bundle.get("meta") or {}
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-RayTrack-Rows": str(meta.get("wallets") or 0),
        "X-RayTrack-Truncated": "1" if meta.get("truncated") else "0"})


@router.post("/intel/compare")
async def intel_compare(request: Request,
                        authorization: str | None = Header(default=None)):
    """Two to five wallets side by side.

    POST because the input is a list of objects. A GET with five repeated
    query parameters would work and would put wallet addresses in an access
    log, which is a small privacy leak with no upside.
    """
    _auth(authorization)
    body = await request.json()
    return wallet_perf.compare(body.get("wallets") or [],
                               windows_wanted=body.get("windows")
                               or ("30d", "90d", "1y", "all"))


@router.get("/intel/alpha")
def intel_alpha(limit: int = Query(40, le=200), chain: str | None = None,
                since_ts: int | None = None, kind: str | None = None,
                min_signal: float | None = Query(None, ge=0, le=100),
                min_worth: float | None = Query(None, ge=0),
                order: str = Query("recent"),
                delivery: str | None = Query(None, pattern="^(card|feed)$"),
                authorization: str | None = Header(default=None)):
    """The high-value feed. Thresholds, not a recency sort -- §33.

    Part 24's filters narrow the database read; a floor can only raise a bar.
    """
    _auth(authorization)
    # Track A (2026-10-14): a failed read is `ok: false` with its reason,
    # never an empty week; each row says where it went (`delivery`); the
    # tiles count each kind over the window (`counts`, None when unread).
    # The Delivery filter is a READ filter like the rest, and every tile
    # counts inside the other group's filter (the review): `counts` under
    # the delivery filter, `events` (by delivery) under the kind filter,
    # `events_all` without it for the All tile.
    got = wallet_intel.alpha_read(limit=limit, chain=chain, since_ts=since_ts,
                                  kind=kind, min_signal=min_signal,
                                  min_worth=min_worth, order=order,
                                  delivery=delivery)
    rows = wallet_intel.alpha_delivery(
        query_service.fill_symbols(got["rows"]))
    window = {"since_ts": since_ts, "chain": chain, "min_signal": min_signal,
              "min_worth": min_worth}
    events_all = wallet_intel.alpha_event_counts(**window) if got["ok"] else None
    return {"ok": got["ok"], "reason": got.get("reason"),
            "detail": got.get("detail"),
            "rows": rows,
            "counts": wallet_intel.alpha_counts(
                **window, delivery=delivery) if got["ok"] else None,
            "events": (wallet_intel.alpha_event_counts(**window, kind=kind)
                       if got["ok"] and kind else events_all),
            "events_all": events_all,
            "kinds": list(wallet_intel.ALPHA_KINDS),
            # Which Type options the floors above have ruled out, so the
            # page can disable them with the reason rather than offering a
            # pair of chips that can never match.
            "excluded_kinds": wallet_intel.alpha_excluded(
                min_signal=min_signal, min_worth=min_worth),
            "thresholds": {"min_signal": wallet_intel.ALPHA_MIN_SIGNAL,
                           "min_buy_usd": wallet_intel.ALPHA_MIN_BUY_USD,
                           "min_worth_usd": wallet_intel.ALPHA_MIN_WORTH_USD}}


@router.get("/intel/counts")
def intel_counts(authorization: str | None = Header(default=None)):
    """The numbers the command centre leads with."""
    _auth(authorization)
    return wallet_intel.counts()


# ---------------------------------------------------------------------------
# MANUAL WALLET TRACKING (§22)
#
# Dashboard -> service -> wallet_watchers -> worker -> Telegram. The vocabulary
# route exists so the form is built from the service rather than from a copy of
# it in TypeScript: a checkbox that cannot appear without an event behind it is
# a checkbox that cannot be decorative.
# ---------------------------------------------------------------------------


@router.get("/intel/tracking/vocabulary")
def intel_tracking_vocabulary(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return wallet_tracking.vocabulary()


@router.get("/intel/tracking/health")
def intel_tracking_health(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return wallet_tracking.health()


@router.get("/intel/wallets/{chain}/{address}/tracking")
def intel_wallet_tracking(chain: str, address: str,
                          authorization: str | None = Header(default=None)):
    _auth(authorization)
    return wallet_tracking.describe(registry.get_watcher(chain, address))


@router.post("/intel/wallets/{chain}/{address}/tracking")
async def intel_wallet_tracking_set(chain: str, address: str, request: Request,
                                    authorization: str | None = Header(default=None)):
    """Start, change, pause, resume or stop tracking one wallet.

    One route with an action rather than five, the same shape the token
    tracking routes settled on: five verbs is five places to forget the audit
    row, and the registry writes one on every transition.
    """
    _auth(authorization)
    body = await request.json()
    action = (body.get("action") or "start").lower()
    if action == "start" and body.get("chat_id") not in (None, ""):
        # The digest may speak only to a tracking room (Home, Godfather).
        # It took a TYPED chat id once, and the worker sent there raw.
        import personal as _personal
        if not _personal.is_tracking_room(body.get("chat_id")):
            raise HTTPException(400, wallet_tracking.ROOM_REFUSED)
    if action == "start":
        out = wallet_tracking.start(
            chain, address, chat_id=body.get("chat_id"),
            duration=body.get("duration"), intervals=body.get("intervals"),
            events=body.get("events"), thresholds=body.get("thresholds"),
            reason=body.get("reason"), by=body.get("by") or "dashboard")
        if out is None:
            raise HTTPException(400, "could not start tracking")
        return out
    if action == "update":
        out = wallet_tracking.update(
            chain, address, duration=body.get("duration"),
            intervals=body.get("intervals"), events=body.get("events"),
            thresholds=body.get("thresholds"))
        if out is None:
            raise HTTPException(404, "this wallet is not being tracked")
        return out
    if action in ("pause", "resume", "stop"):
        return {"pause": wallet_tracking.pause,
                "resume": wallet_tracking.resume,
                "stop": wallet_tracking.stop}[action](
                    chain, address, by=body.get("by") or "dashboard")
    raise HTTPException(400, "action must be start, update, pause, resume or stop")


# ---------------------------------------------------------------------------
# DORMANT INTELLIGENCE
#
# The durable counterpart to `/dormantlist` in Telegram. That command reads the
# in-memory watch state and answers for one room; this reads `alert_intel`,
# which froze the dormancy verdict at alert time, and keeps answering after the
# token is unwatched.
#
# The parameter list is shared with the export below, deliberately and for the
# same reason as the wallet list: if the screen says 24, the file has those 24.
# ---------------------------------------------------------------------------


def _dormant_filters(chain, token, wallet, min_confidence, min_gap_days,
                     max_gap_days, min_signal, min_quality, min_buy_usd,
                     classification, verified_only, exclude_bots,
                     since_ts, until_ts) -> dict:
    """One place the query string becomes a filter dict.

    Written once because the list route and the export route must pass the
    identical set -- and a second copy is how they drift apart in a month.
    """
    return {"chain": chain, "token": token, "wallet": wallet,
            "min_confidence": min_confidence, "min_gap_days": min_gap_days,
            "max_gap_days": max_gap_days, "min_signal": min_signal,
            "min_quality": min_quality, "min_buy_usd": min_buy_usd,
            "classification": classification,
            "verified_only": bool(verified_only),
            "exclude_bots": bool(exclude_bots),
            "since_ts": since_ts, "until_ts": until_ts}


@router.get("/intel/dormant/cohorts")
def intel_dormant_cohorts(cohort: str = "all", chain: str | None = None,
                          horizon: str = "24h",
                          limit: int = Query(50, le=200),
                          offset: int = Query(0, ge=0),
                          authorization: str | None = Header(default=None)):
    """Part 23/89: BEST / GOOD / BAD dormant wallets from graded re-entries."""
    _auth(authorization)
    return dormant.cohorts(chain=chain or None, cohort=cohort,
                           horizon=horizon, limit=limit, offset=offset)


@router.get("/intel/dormant")
def intel_dormant(limit: int = Query(100, le=500), offset: int = 0,
                  order_by: str = Query("confidence"),
                  order_dir: str = Query("desc"),
                  chain: str | None = None, token: str | None = None,
                  wallet: str | None = None,
                  min_confidence: float | None = None,
                  min_gap_days: float | None = None,
                  max_gap_days: float | None = None,
                  min_signal: float | None = None,
                  min_quality: float | None = None,
                  min_buy_usd: float | None = None,
                  classification: str | None = None,
                  verified_only: int = 0, exclude_bots: int = 1,
                  since_ts: int | None = None, until_ts: int | None = None,
                  authorization: str | None = Header(default=None)):
    """Every dormant sighting RayTrack has recorded, filtered and ranked."""
    _auth(authorization)
    if order_by not in dormant.ORDERS:
        raise HTTPException(400, f"order_by must be one of "
                                 f"{sorted(dormant.ORDERS)}")
    f = _dormant_filters(chain, token, wallet, min_confidence, min_gap_days,
                         max_gap_days, min_signal, min_quality, min_buy_usd,
                         classification, verified_only, exclude_bots,
                         since_ts, until_ts)
    # THE SUMMARY FIRST, so its `sightings` can serve as the pager's
    # total. Both come from `dormant._where`, so they are the same count
    # under the same filters -- and running the nine-table join a fourth
    # time to get a number already in hand is the kind of cost that only
    # shows up as a page that feels slow.
    summary = dormant.summary(**f)
    out = dormant.listing(limit=limit, offset=offset, order_by=order_by,
                          order_dir=ordering.direction(order_dir),
                          total=summary.get("sightings"), **f)
    out["summary"] = summary
    out["sortable"] = ordering.keys(dormant.ORDERS)
    out["order_by"] = order_by
    out["order_dir"] = ordering.direction(order_dir)
    return out


@router.get("/intel/dormant/highlights")
def intel_dormant_highlights(chain: str | None = None,
                             limit: int = Query(5, le=25),
                             authorization: str | None = Header(default=None)):
    """Longest verified, most unusual, best performing -- §5's three questions."""
    _auth(authorization)
    return dormant.highlights(chain=chain, limit=limit)


@router.get("/intel/dormant/export")
def intel_dormant_export(fmt: str = Query("txt"),
                         limit: int = Query(5000, le=5000),
                         order_by: str = Query("confidence"),
                         order_dir: str = Query("desc"),
                         chain: str | None = None, token: str | None = None,
                         wallet: str | None = None,
                         min_confidence: float | None = None,
                         min_gap_days: float | None = None,
                         max_gap_days: float | None = None,
                         min_signal: float | None = None,
                         min_quality: float | None = None,
                         min_buy_usd: float | None = None,
                         classification: str | None = None,
                         verified_only: int = 0, exclude_bots: int = 1,
                         since_ts: int | None = None,
                         until_ts: int | None = None,
                         authorization: str | None = Header(default=None)):
    """The /dormantlist dataset as a file (§16).

    Identical parameters to the list route, and both end in one
    `dormant.listing` call, so the count on screen and the rows in the file
    cannot disagree.
    """
    _auth(authorization)
    f = _dormant_filters(chain, token, wallet, min_confidence, min_gap_days,
                         max_gap_days, min_signal, min_quality, min_buy_usd,
                         classification, verified_only, exclude_bots,
                         since_ts, until_ts)
    out = wallet_export.render("dormant", fmt, wallet_export.gather_dormant(
        limit=limit, order_by=order_by,
        order_dir=ordering.direction(order_dir), **f))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/dormant/cohorts/export")
def intel_dormant_cohorts_export(fmt: str = Query("xlsx"), cohort: str = "all",
                                 chain: str | None = None, horizon: str = "24h",
                                 limit: int = Query(5000, ge=1, le=5000),
                                 authorization: str | None = Header(default=None)):
    """The Best / Good / Bad tab as a file -- the whole cohort at the
    horizon on screen, not the visible page. It had no export at all."""
    _auth(authorization)
    out = wallet_export.render("dormant_cohorts", fmt,
                               wallet_export.gather_dormant_cohorts(
                                   chain=chain, cohort=cohort, horizon=horizon,
                                   limit=limit))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/intel/dormant/split")
def intel_dormant_split(side: str = "proven", chain: str | None = None,
                        limit: int = Query(50, ge=1, le=200),
                        offset: int = Query(0, ge=0),
                        authorization: str | None = Header(default=None)):
    """Section 21: Good / Proven dormants against Bad / Unproven dormants,
    each row with the evidence that decided its side. A classification of
    EVERY dormant wallet -- both sides together are all of them, and none
    is ever deleted or retired. Stored reads only, cached."""
    _auth(authorization)
    if side not in dormant.SPLIT_SIDES:
        raise HTTPException(400, f"side must be one of {list(dormant.SPLIT_SIDES)}")
    return dormant.split(chain=chain or None, side=side, limit=limit,
                         offset=offset)


@router.get("/intel/dormant/split/export")
def intel_dormant_split_export(fmt: str = Query("xlsx"),
                               side: str | None = None,
                               chain: str | None = None,
                               limit: int = Query(5000, ge=1, le=5000),
                               authorization: str | None = Header(default=None)):
    """The split as a file: the side on screen (or both), every wallet on
    it, with the evidence columns -- not the visible page."""
    _auth(authorization)
    if side and side not in dormant.SPLIT_SIDES:
        raise HTTPException(400, f"side must be one of {list(dormant.SPLIT_SIDES)}")
    out = wallet_export.render("dormant_split", fmt,
                               wallet_export.gather_dormant_split(
                                   chain=chain, side=side, limit=limit))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


# ---------------------------------------------------------------------------
# DATA COVERAGE
#
# What the store actually holds, per component. Exists because "data = thin" is
# one word for six different situations, and because a score that says "not
# enough evidence" is indistinguishable from one that looked and found nothing
# unless the missing input is named.
# ---------------------------------------------------------------------------


@router.get("/intel/coverage")
def intel_coverage(authorization: str | None = Header(default=None)):
    """System-wide: which tables are filled, by what, and what each gap costs.

    §21 adds the half that was missing: what each CHAIN can answer. A blank
    dormancy column on BNB is a chain with no explorer, not a fault, and an
    operator who cannot tell those apart chases the wrong thing.
    """
    _auth(authorization)
    out = coverage.system()
    out["by_chain"] = coverage.chains_matrix()
    return out


@router.get("/intel/wallets/{chain}/{address}/coverage")
def intel_wallet_coverage(chain: str, address: str,
                          authorization: str | None = Header(default=None)):
    """Per-component coverage for one wallet (§24)."""
    _auth(authorization)
    return coverage.for_wallet(chain, address)


# --------------------------------------------------- wallet discovery --
#
# SS1: web only. There is deliberately no Telegram command for any of this --
# the alert path stays exactly as it was, and discovery is a research tool
# somebody opens rather than something that interrupts a room.
#
# Every route calls services/wallet_discovery. No scoring, no filtering and no
# exclusion logic lives here, for the same reason it does not live in the
# Telegram handlers: two implementations of "what counts as a bot" is two
# answers to one question.


@router.get("/discovery/vocabulary")
def discovery_vocabulary(authorization: str | None = Header(default=None)):
    """Exclusion codes, labels, sort keys and caps, served rather than copied.

    The frontend builds its EXCLUDED tab and its sort dropdown from this. A
    TypeScript copy of the exclusion codes is a filter that silently stops
    matching the day one is renamed here.
    """
    _auth(authorization)
    from audit import chains as _chains
    return {
        "exclusions": [{"code": k, "label": v}
                       for k, v in wallet_discovery.EXCLUSION_LABELS.items()],
        "labels": ["ELITE", "STRONG", "PROMISING", "WATCH",
                   wallet_discovery.INSUFFICIENT, "EXCLUDED"],
        # §21: what each count MEANS, so the page does not carry a
        # second copy of the distinction it is rendering.
        "count_meanings": {
            "analysed": "every wallet the run looked at",
            "usable": "kept, and with enough record to judge",
            "needs_evidence": "kept, but too little record to judge yet",
            "excluded": "rejected by a filter",
            "high_confidence": "ELITE or STRONG",
        },
        "sorts": ["rank", "alpha", "discovery", "trust", "early", "sample",
                  "bot"],
        "caps": {"max_holders": wallet_discovery.MAX_HOLDERS,
                 "max_deep": wallet_discovery.MAX_DEEP},
        # Which chains can actually answer, and what is missing on the ones
        # that cannot (SS38). `can_discover` is the pipeline's OWN gate
        # (`wallet_discovery.chain_supported`, through the chain capability
        # map) -- it read wallet history alone while the scanner also needed
        # the holder list -- and `discover` says whether the key it needs is
        # set. The form hides UNSUPPORTED chains and names them.
        "chains": [_discovery_chain(c) for c in _chains.ALL],
        # The scan modes (owner, 2026-10-11), from the one table: notable
        # holders + top traders (the default, today's run), notable holders
        # only, top traders only -- with the chains each can run on and the
        # walk's own reason for the rest.
        "modes": wallet_discovery.modes_vocabulary(),
        # The top-traders pool rule, served so the page never hard-codes
        # 30 / 100 / $50M: the large pool only above a VERIFIED cap.
        "pool": _top_traders_pool_rule(),
    }


def _top_traders_pool_rule() -> dict:
    from services import top_traders as _tt
    return {"default": _tt.CANDIDATES, "large": _tt.large_pool(),
            "large_cap_usd": _tt.large_cap_usd(),
            # EXACTLY that many unique wallets (master prompt 2026-10-14,
            # section 5), taken in turn from these rankings; the return %
            # ranking counts only over this much priced cost.
            "rule": _tt.POOL_RULE,
            "rankings": list(_tt.POOL_RANKINGS),
            "return_min_cost_usd": _tt.pct_min_cost_usd(),
            "budget": {"default": _tt.walk_budget(_tt.CANDIDATES),
                       "large": _tt.walk_budget(_tt.large_pool())}}


def _discovery_chain(c) -> dict:
    from services import coverage as _coverage
    d = _coverage.chain_features(c.key)["discover"]
    return {"key": c.key, "name": c.name,
            "can_discover": bool(d.get("implemented")),
            "discover": d, "missing": c.missing_signals()}


@router.get("/discovery/runs")
def discovery_runs(chain: str | None = None, token: str | None = None,
                   limit: int = Query(10, ge=1, le=200),
                   offset: int = Query(0, ge=0),
                   source: str | None = None, telegram_id: int | None = None,
                   status: str | None = None, order: str = "asc",
                   authorization: str | None = Header(default=None)):
    """The global scan/discovery ledger -- Telegram and dashboard runs in one
    table (SS24: a newer run never destroys an older one). Paged, #1 first by
    default."""
    _auth(authorization)
    page = wallet_discovery.runs_page(
        chain=chain or None, token=token or None, source=source or None,
        telegram_id=telegram_id, status=status or None, limit=limit,
        offset=offset, order=order)
    return {"runs": page["rows"], "total": page["total"],
            "limit": limit, "offset": offset, "order": page["order"]}


@router.get("/discovery/runs/{run_id}/records")
def discovery_run_records(run_id: int, days: int = Query(30, ge=1, le=400),
                          authorization: str | None = Header(default=None)):
    """Each top wallet's own record over 7/30/120/360 days, and the run's
    averages and totals -- from the ledger, no provider called."""
    _auth(authorization)
    return wallet_discovery.run_records(run_id, days)


#: All wallets' Verdict and Type filters (the 2026-10-09 brief). Verdict is
#: the roster's one rule (good / not good), "not judged yet" or "removed by
#: you"; Type is the scan-time size/behaviour group a holder was kept for
#: (traders have none). The reader's own words, so a new state cannot be
#: refused here while the page offers it (the QA's H2 filter was a 400).
DISCOVERED_VERDICTS = ("all", *wallet_discovery.VERDICT_FILTERS)
DISCOVERED_GROUPS = ("all", "whales", "rich", "dormants", "freshies")


def _discovered_filters(verdict: str | None, group: str | None) -> dict:
    """The Verdict and Type filters, checked. An unknown value is a 400 --
    read as "all" it would list every wallet under a label promising a
    subset. Only a SET filter is passed on, so the default view is the
    call every version of the reader answers."""
    out: dict = {}
    for name, raw, allowed in (("verdict", verdict, DISCOVERED_VERDICTS),
                               ("group", group, DISCOVERED_GROUPS)):
        v = (raw or "all").strip().lower()
        if v not in allowed:
            raise HTTPException(400, f"{name} must be one of {list(allowed)}")
        if v != "all":
            out[name] = v
    return out


@router.get("/discovery/wallets")
def discovery_wallets(chain: str | None = None, order: str = "recent",
                      limit: int = Query(50, ge=1, le=200),
                      offset: int = Query(0, ge=0),
                      found_as: str = Query("all"),
                      verdict: str = Query("all"),
                      group: str = Query("all"),
                      authorization: str | None = Header(default=None)):
    """Every wallet Discovery found, once each -- the Wallets page's
    default view: top holders, (.399) the top 30 traders of every token
    a /scan or Discovery run walked and (the 2026-10-10 report) every
    wallet a /watch alert named, `found_as` all / holder / trader / watch /
    tracked (the role filter: listed wallets somebody tracks),
    `verdict` all / good / not_good / not_judged / removed and `group` (the
    holder's scan-time type), all filtered on the server."""
    _auth(authorization)
    return wallet_discovery.discovered_wallets(chain=chain or None, order=order,
                                               limit=limit, offset=offset,
                                               found_as=found_as,
                                               **_discovered_filters(verdict, group))


@router.get("/discovery/wallets/export")
def discovery_wallets_export(fmt: str = Query("xlsx"),
                             chain: str | None = None, order: str = "recent",
                             limit: int = Query(5000, ge=1, le=5000),
                             found_as: str = Query("all"),
                             verdict: str = Query("all"),
                             group: str = Query("all"),
                             authorization: str | None = Header(default=None)):
    """The Wallets page's DEFAULT view as a file. It had no export: the menu
    on that page exported the other view, so the download described
    different wallets from the screen it was pressed on. Same reader, same
    chain, order, found-as, verdict and type filters, every row (not the
    page), with the quality verdicts."""
    _auth(authorization)
    out = wallet_export.render("discovered", fmt,
                               wallet_export.gather_discovered(
                                   chain=chain, order=order, limit=limit,
                                   found_as=found_as,
                                   **_discovered_filters(verdict, group)))
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/discovery/contracts")
def discovery_contracts(limit: int = Query(10, ge=1, le=100),
                        offset: int = Query(0, ge=0),
                        source: str | None = None,
                        chain: str | None = None, token: str | None = None,
                        authorization: str | None = Header(default=None)):
    """Previously scanned contracts, one row each (latest HOLDER SCAN that
    read holders -- a scan's top-traders walk never stands in for it, and
    neither does a newer failed or empty try, which rides as `last_attempt`),
    newest first. `chain` + `token`: that one contract's row (the page's
    read-back after a press).

    `failed_only`: the contracts Rescan all ALSO takes -- every scan of
    them failed for a reason worth asking again, so they are no row here.
    Without it the button was disabled on a ledger of failed scans only,
    the very contracts it was fixed to revisit (the review)."""
    _auth(authorization)
    one = bool(chain and token)
    out = wallet_discovery.recent_contracts(
        limit=limit, offset=offset, source=source or None,
        chain=(chain or "").strip().lower() or None,
        token=(token or "").strip() or None)
    if one:
        return out
    if not source and isinstance(out, dict):
        from services import discovery_queue
        # And WHICH contracts those are, for Needs attention (the Track D
        # review: a contract whose every scan failed -- every quota-refused
        # /scan -- appeared nowhere on the page but as "+ N failed" on the
        # button). None when the read failed, never "nothing failed".
        from services import scan_outcome
        # And what refuses a scan NOW (the Track D re-review, N3): the
        # rows' outcomes are each try's, so the page's "Blocked" tile read a
        # quota refusal of long ago as today's state. State only, no request.
        # And how many of Rescan all's set the press would skip as refused
        # now (a key nobody set): the button counts what it queues (H3).
        out = {**out, "failed_only": discovery_queue.failed_only_count(),
               "never_read": wallet_discovery.never_read_contracts(),
               "blocked_now": scan_outcome.blocked_now(),
               "refused_now": discovery_queue.refused_counts()}
    return out


@router.get("/discovery/runs/{run_id}")
def discovery_run(run_id: int,
                  authorization: str | None = Header(default=None)):
    _auth(authorization)
    # With its linked top-30 walk (.399), from the store only.
    row = wallet_discovery.run(run_id, with_top_traders=True)
    if not row:
        raise HTTPException(404, "no such discovery run")
    return row


# ---- scantraders ----
# The Discovery run page's 'Top traders' panel polls this while the walk a
# /scan or Discovery run asked for is queued or running: the same block the
# run payload carries, without the rest of the run. Stored reads only -- the
# walk itself runs in the background; no GET here reaches a provider.
@router.get("/discovery/runs/{run_id}/top-traders")
def discovery_run_top_traders(run_id: int,
                              authorization: str | None = Header(default=None)):
    _auth(authorization)
    # A walk's own id answers with the walk's own rows (its run page).
    got = wallet_discovery.top_traders_of(run_id)
    if got is None:
        raise HTTPException(404, "no such discovery run")
    return got


# "Read the full history" (the 2026-10-15 Cali report, item 4): a partial
# walk ranks the most profitable in what it read; this asks for the rest.
# ONE deeper walk of the token, queued through `top_traders_queue` at the
# walk's own pool -- one at a time, paced -- with its cost said on the panel
# BEFORE the press, and refused (409) while the Helius allowance is used up.
# `run_id` is the walk, or the holder scan it answered. A second press while
# it is queued or running answers its state. No provider is called here.
@router.post("/discovery/runs/{run_id}/top-traders/full-history")
async def discovery_run_full_history(run_id: int,
                                     authorization: str | None = Header(default=None)):
    _auth(authorization)
    from services import top_traders
    got = top_traders.ask_full_history(run_id)
    if not got.get("ok"):
        raise HTTPException(int(got.get("code") or 409),
                            got.get("why") or "refused")
    return got


@router.get("/discovery/runs/{run_id}/wallets")
def discovery_run_wallets(
        run_id: int, scope: str = Query("qualified"),
        order: str = Query("rank"), limit: int = Query(100, le=500),
        offset: int = 0, min_alpha: float | None = None,
        min_discovery: float | None = None, min_trust: float | None = None,
        min_early: float | None = None, min_quality: float | None = None,
        min_sample: int | None = None, max_bot: float | None = None,
        label: str | None = None,
        authorization: str | None = Header(default=None)):
    """One run's wallets, filtered and ordered IN SQL.

    Every filter is applied in the query and `total` is counted under the same
    clause, which is what makes SS30 true: the number the page shows and the
    number the export writes come from one place rather than from a limit
    followed by a Python filter.
    """
    _auth(authorization)
    if not wallet_discovery.run(run_id):
        raise HTTPException(404, "no such discovery run")
    out = wallet_discovery.results(
        run_id, scope=scope, order=order, limit=limit, offset=offset,
        filters={"min_alpha": min_alpha, "min_discovery": min_discovery,
                 "min_trust": min_trust, "min_early": min_early,
                 "min_quality": min_quality, "min_sample": min_sample,
                 "max_bot": max_bot, "label": label})
    # Every row's 30D / 60D / 90D win rate (owner, 2026-10-15: "add a
    # column of winrate ... to quickly check if it's a wallet worth
    # watching"): the Good list's ledger records, cached; a failed read is
    # `windows_error`, never a table of "no trades".
    try:
        from services import wallet_overview as _wo
        out["windows_error"] = _wo.attach_windows(out.get("rows") or [])
    except Exception as e:                                   # noqa: BLE001
        out["windows_error"] = f"the win-rate figures could not be read ({type(e).__name__})"
    return out


@router.get("/discovery/wallets/{chain}/{address}/runs")
def discovery_wallet_runs(chain: str, address: str,
                          limit: int = Query(50, le=200),
                          authorization: str | None = Header(default=None)):
    """Every run that has seen this wallet, with its rank each time.

    SS25's rank-change history and SS18's cross-token evidence: "rank 8 in
    March, rank 2 in June" is the question the permanent database exists for.
    """
    _auth(authorization)
    return {"runs": wallet_discovery.wallet_runs(chain, address, limit=limit)}


@router.get("/discovery/queue")
def discovery_queue_status(authorization: str | None = Header(default=None)):
    """What is waiting to be re-scanned, and what the last ones did."""
    _auth(authorization)
    from services import discovery_queue
    return discovery_queue.status()


@router.post("/discovery/bulk-scan")
async def discovery_bulk_scan(request: Request,
                              authorization: str | None = Header(default=None)):
    """BULK SCAN (owner, 2026-10-17): paste any number of contracts, scanned
    one by one in the background. Body: raw_input (addresses one per line,
    comma- or space-separated, or inside URLs), chain (a hint for 0x
    addresses), mode (holders | traders | both), force (rescan contracts
    scanned in the last 15 minutes). The one parser
    (`audit.command.extract_all_token_addresses`); each 0x address's chain
    resolved one at a time (bounded); then ONE job
    (`discovery_queue.enqueue_bulk_scans`). Returns batch_id, queued_count,
    skipped_count and every address with why it was skipped."""
    _auth(authorization)
    import asyncio
    from audit import command as _ac
    from audit import evm as _evm
    from services import discovery_queue
    try:
        body = await request.json()
    except Exception:                                        # noqa: BLE001
        body = {}
    addrs = _ac.extract_all_token_addresses(str(body.get("raw_input") or ""))
    if not addrs:
        raise HTTPException(400, "no contract address found in that text")
    mode = str(body.get("mode") or "both").strip().lower()
    if mode not in discovery_queue.BULK_MODES:
        raise HTTPException(400, f"mode must be one of {sorted(discovery_queue.BULK_MODES)}")
    hint = (str(body.get("chain") or "").strip().lower() or None)
    resolved: dict = {}
    evm = [a for a in addrs if a.lower().startswith("0x")]
    if evm and not (hint and hint != "solana"):
        import httpx as _httpx
        async with _httpx.AsyncClient(timeout=10.0) as c:
            for a in evm:
                try:
                    ch = await asyncio.wait_for(_evm.resolve_chain(c, a), 10)
                except Exception:                            # noqa: BLE001
                    ch = None
                key = getattr(ch, "key", ch)
                if key:
                    resolved[a] = key
    out = await asyncio.to_thread(
        discovery_queue.enqueue_bulk_scans, addrs, hint, mode, "dashboard",
        force=bool(body.get("force")), resolved=resolved,
        meta={"source": "DASHBOARD"})
    if not (out or {}).get("ok"):
        raise HTTPException(500, (out or {}).get("error") or "could not queue")
    return out


@router.post("/discovery/queue")
async def discovery_queue_add(request: Request,
                              authorization: str | None = Header(default=None)):
    """Queue contracts for a re-scan, one at a time.

    A POST that spends NOTHING on its own: it writes rows and returns.
    The worker drains them with a gap, because forty-one holder reads
    fired together is the spike this product is built to avoid -- and
    the rate limit it earns is shared with the watcher's alert path.

    `all=1` queues every contract in the scan ledger rather than making
    the browser post four hundred addresses it already has on the server.
    """
    _auth(authorization)
    from services import discovery_queue
    body = await request.json()
    items = body.get("items") or []
    everything = bool(body.get("all"))
    if not everything and not items:
        raise HTTPException(400, "nothing to queue")
    # ONE JOB (master prompt 2026-10-14, 3.3-3.4): Rescan all and Queue
    # selected both open -- or join -- the persistent job the page shows
    # live. `all` reads THE SET THE BUTTON COUNTS on the server
    # (`all_scanned_contracts`, the same groups as `recent_contracts`):
    # this once read `runs_page(limit=1000)`, RUN rows, and past a
    # thousand runs the OLDEST contracts -- the ones a re-scan is for --
    # fell off the end. Ineligible contracts (unsupported chain, bad
    # address, already queued, rescanned recently with a complete result)
    # are SKIPPED with their reasons, never silently dropped.
    #
    # OFF THE EVENT LOOP (the review): this route is `async def`, and
    # `create_job` is one SELECT and one committed INSERT per contract (up
    # to 5,000) plus the freshness and walk reads -- on the loop the
    # webhook and the alert path share. `wake()` is thread-safe.
    import asyncio as _aio
    # `skip_refused`: the page counts and sends only what the job can run
    # now -- a chain refused by a key nobody set is skipped, by name (the
    # qa-discovery audit, H3).
    out = await _aio.to_thread(discovery_queue.create_job, items,
                               all_contracts=everything,
                               requested_by="dashboard",
                               skip_refused=bool(body.get("skip_refused")))
    if not out.get("ok"):
        raise HTTPException(503, out.get("error") or "could not queue")
    return {**out, **(await _aio.to_thread(discovery_queue.status))}


@router.post("/discovery/cancel-batch")
async def discovery_cancel_batch(request: Request,
                                 authorization: str | None = Header(default=None)):
    """Cancel a bulk scan's waiting contracts: `{"batch_id": N}`, or the
    newest running bulk scan with no body (`discovery_queue.cancel_batch`,
    shared with Telegram's /cancelscan). 409 when there is none to stop."""
    _auth(authorization)
    import asyncio
    from services import discovery_queue
    try:
        body = await request.json()
    except Exception:                                        # noqa: BLE001
        body = {}
    raw = (body or {}).get("batch_id") if isinstance(body, dict) else None
    try:
        job_id = int(raw) if raw not in (None, "") else None
    except (TypeError, ValueError):
        raise HTTPException(400, "batch_id must be a number")
    out = await asyncio.to_thread(discovery_queue.cancel_batch, job_id)
    if not out.get("ok"):
        raise HTTPException(409, out.get("error") or "nothing to cancel")
    return out


@router.post("/discovery/jobs/{job_id}/cancel")
def discovery_job_cancel(job_id: int,
                         authorization: str | None = Header(default=None)):
    """Stop a Rescan job: its waiting contracts are CANCELLED (kept, with
    the reason); the one in flight finishes and is recorded."""
    _auth(authorization)
    from services import discovery_queue
    out = discovery_queue.cancel(job_id)
    if not out.get("ok"):
        raise HTTPException(404, out.get("error") or "no such job")
    return {**out, **discovery_queue.status()}


@router.post("/discovery/jobs/{job_id}/retry")
async def discovery_job_retry(job_id: int, request: Request,
                              authorization: str | None = Header(default=None)):
    """Resume a Rescan job: its retryable failures and cancelled contracts go
    back in the line with their attempts cleared, and a partial one gets
    back only what it is missing (its walk, or its holders). 409 while
    another job is running. `skip_refused` (the page's Retry) leaves the
    rows on a chain refused now by a key nobody set as they are (M1)."""
    _auth(authorization)
    from services import discovery_queue
    try:
        body = await request.json()
    except Exception:                                        # noqa: BLE001
        body = {}
    import asyncio as _aio
    out = await _aio.to_thread(
        discovery_queue.retry, job_id,
        skip_refused=bool((body or {}).get("skip_refused")
                          if isinstance(body, dict) else False))
    if not out.get("ok"):
        raise HTTPException(int(out.get("status") or 404),
                            out.get("error") or "no such job")
    return {**out, **(await _aio.to_thread(discovery_queue.status))}


@router.delete("/discovery/queue")
def discovery_queue_clear(state: str | None = None,
                          authorization: str | None = Header(default=None)):
    """Drop finished entries, or everything still waiting.

    A RUNNING row is never dropped -- the scan is in flight, and deleting
    its row leaves the worker writing an outcome nobody can read.
    """
    _auth(authorization)
    from services import discovery_queue
    left = discovery_queue.clear(state)
    return {"ok": True, "remaining": left, **discovery_queue.status()}


@router.post("/discovery/runs")
async def discovery_start(request: Request,
                          authorization: str | None = Header(default=None)):
    """Run the pipeline over one contract.

    Stage 1 -- reading holders -- is the only part that touches a provider,
    and it reuses the scanner the Telegram /scan already uses rather than a
    second holder reader. Everything after it reads rows the bot already has.

    A chain that cannot supply wallet history is refused with its reason
    rather than returning an empty result, because an empty list reads as
    "no good wallets here" and that would be a claim the data does not support.
    """
    _auth(authorization)
    body = await request.json()
    chain = (body.get("chain") or "").strip().lower()
    token = (body.get("token") or body.get("ca") or "").strip()
    if not token:
        raise HTTPException(400, "token contract address is required")
    # THE MODE (owner, 2026-10-11): none is "both" -- today's run, holders
    # plus the top-traders walk. "traders" is the walk alone: a TOPTRADERS
    # run (never a holder-less discovery run), answered with the walk's id.
    mode = wallet_discovery.scan_mode_of(body.get("mode"))
    if mode is None:
        raise HTTPException(400, "mode must be one of "
                                 + ", ".join(wallet_discovery.SCAN_MODES))
    if mode == wallet_discovery.TRADERS:
        from services import top_traders as _tt
        st = await wallet_discovery.start_traders_scan(
            chain or None, token, source="DISCOVERY_TRADERS",
            requested_by=body.get("requested_by"))
        if st.get("state") == _tt.UNSUPPORTED:
            raise HTTPException(422, st.get("why") or "unsupported chain")
        if st.get("state") == _tt.BUSY:
            raise HTTPException(409, st.get("why") or "a walk is running")
        if st.get("state") != _tt.OK:
            raise HTTPException(400, st.get("why") or "could not start")
        return {"ok": True, "run_id": st["run_id"], "mode": mode,
                "kind": wallet_discovery.TOP_TRADERS_WALK,
                "reused": bool(st.get("reused")), "chain": st.get("chain"),
                "token": st.get("token"), "pool": st.get("pool")}

    # THROUGH THE SERVICE, which the queue worker also calls. This used to
    # be written out here, and when the queue needed the same thing a
    # second copy would have been a second place to forget `set_cost` or
    # to record a failure differently.
    out = await wallet_discovery.run_pipeline(
        chain, token, symbol=body.get("symbol"),
        requested_by=body.get("requested_by"),
        token_context=body.get("token_context"), source="DASHBOARD",
        mode=mode)
    # WHAT WAS KEPT (Track D, 2026-10-14): a try that failed -- or came back
    # with no holders -- leaves the contract's saved result in place, and
    # the answer names it (`preserved_run_id`) so the page shows that
    # result with this try beside it; the outcome carries its ONE sentence.
    from audit import chains as _chains
    from data.models import norm_address as _norm
    from services import scan_outcome as _SO
    oc = out.get("outcome") or {}
    _ch = _chains.get(chain or None)
    ch_key = _ch.key if _ch else ""
    no_result = (not out.get("ok")) or int(
        ((out.get("counts") or {}).get("holders_read")) or 0) == 0
    kept, known = None, False
    if no_result and ch_key:
        pair = (ch_key, _norm(ch_key, token))
        got = wallet_discovery.good_scans_of([pair])
        known = got is not None
        kept = (got or {}).get(pair)
    if oc.get("code"):
        oc = _SO.with_sentence(
            oc, preserved=bool(kept) if (no_result and known) else None)
    if not out.get("ok"):
        # The outcome code leads the sentence (3.2: distinguishable), so
        # "TIMEOUT" and "QUOTA_OR_KEY" never read alike on the page. The
        # raw text stays in `detail` (the page's collapsed technical
        # details); the sentence, the run and the saved result ride beside.
        return JSONResponse(
            status_code=int(out.get("status") or 400),
            content={"detail": (f"{oc['code']}: " if oc.get("code") else "")
                     + (out.get("error") or "discovery failed"),
                     "outcome": oc or None, "run_id": out.get("run_id"),
                     "preserved_run_id": kept})
    return {**out, "outcome": oc or out.get("outcome"),
            "preserved_run_id": kept}


# --------------------------------------------------------- top traders --

@router.post("/toptraders/runs")
async def toptraders_start(request: Request,
                           authorization: str | None = Header(default=None)):
    """Start a top-traders walk; returns the run id at once.

    The walk (up to 20 Helius calls; 25 at the large pool; plus up to 20
    signature calls while it looks for the token's launch) runs in the
    background and the page polls the GET below. The pool is 30, or 100
    when ONE market read verifies a current cap over $50M
    (`top_traders.begin` -> `read_pool`). A token walked in the last half
    hour at least that wide returns that run (`reused`) unless `fresh` is
    sent. A chain with no source for a token's past swaps is refused with
    the reason -- never an empty list.
    """
    _auth(authorization)
    from services import top_traders
    body = await request.json()
    token = (body.get("token") or body.get("ca") or "").strip()
    if not token:
        raise HTTPException(400, "token contract address is required")
    st = await top_traders.begin(body.get("chain") or None, token,
                                 source="DASHBOARD",
                                 requested_by=body.get("requested_by"),
                                 fresh=bool(body.get("fresh")))
    if st["state"] == top_traders.UNSUPPORTED:
        raise HTTPException(422, st.get("why") or "unsupported chain")
    if st["state"] == top_traders.BUSY:
        raise HTTPException(409, st.get("why") or "a walk is running")
    if st["state"] != top_traders.OK:
        raise HTTPException(400, st.get("why") or "could not start")
    return {"run_id": st["run_id"], "reused": bool(st.get("reused")),
            "chain": st["chain"], "token": st["token"],
            "pool": st.get("pool")}


@router.get("/toptraders/runs")
def toptraders_runs(limit: int = Query(20, ge=1, le=100),
                    offset: int = Query(0, ge=0),
                    authorization: str | None = Header(default=None)):
    """Recent top-traders runs, newest first. Stored rows only."""
    _auth(authorization)
    from services import top_traders
    return top_traders.runs(limit=limit, offset=offset)


@router.get("/toptraders/runs/{run_id}")
def toptraders_run(run_id: int,
                   authorization: str | None = Header(default=None)):
    """One stored run with each candidate's quality from the ledger as it
    stands now. Never calls a provider: what was walked is what is shown."""
    _auth(authorization)
    from services import top_traders
    got = top_traders.result(run_id)
    if not got:
        raise HTTPException(404, "no such top-traders run")
    return got


@router.get("/toptraders/runs/{run_id}/export")
def toptraders_export(run_id: int, fmt: str = Query("xlsx"),
                      authorization: str | None = Header(default=None)):
    """The run's candidates as CSV or XLSX: the page's columns, empty cells
    for unknowns."""
    _auth(authorization)
    from services import top_traders
    if not top_traders.result(run_id, with_quality=False):
        raise HTTPException(404, "no such top-traders run")
    out = top_traders.export(run_id, fmt)
    if out is None:
        raise HTTPException(400, "fmt must be csv or xlsx")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


# ---- plays ----
# Top Traders from Plays (owner sections 6, 7): every play a wallet was
# found on, and the wallets that repeat across plays. Stored reads of
# `wallet_plays` only -- no route here calls a provider.

def _plays_filters(chain, source, role, basis, strong, token, wallet,
                   min_return, min_realised, min_size, confidence,
                   since_days, min_plays) -> dict:
    return {"chain": chain, "source": source, "role": role,
            "basis": basis or "notable", "strong": strong, "token": token,
            "wallet": wallet, "min_return": min_return,
            "min_realised": min_realised, "min_size": min_size,
            "confidence": confidence, "since_days": since_days,
            "min_plays": min_plays}


@router.get("/plays")
def plays_list(chain: str | None = None, source: str | None = None,
               role: str | None = None, basis: str = Query("notable"),
               strong: str | None = None, token: str | None = None,
               wallet: str | None = None, min_return: float | None = None,
               min_realised: float | None = None,
               min_size: float | None = None, confidence: str | None = None,
               since_days: float | None = None,
               min_plays: int | None = Query(None, ge=1, le=50),
               order: str = Query("recent"),
               limit: int = Query(50, ge=1, le=500),
               offset: int = Query(0, ge=0),
               authorization: str | None = Header(default=None)):
    """Every play under the filters, paged, with each wallet's stored
    verdict beside it -- why it was found, kept apart from whether it is
    good."""
    _auth(authorization)
    from services import plays
    return {"ok": True, **plays.plays_page(
        _plays_filters(chain, source, role, basis, strong, token, wallet,
                       min_return, min_realised, min_size, confidence,
                       since_days, min_plays),
        order=order, limit=limit, offset=offset)}


@router.get("/plays/repeat")
def plays_repeat(chain: str | None = None,
                 min_plays: int = Query(2, ge=2, le=50),
                 basis: str = Query("notable"), source: str | None = None,
                 order: str = Query("plays"),
                 limit: int = Query(50, ge=1, le=500),
                 offset: int = Query(0, ge=0),
                 authorization: str | None = Header(default=None)):
    """Wallets with plays on two or more distinct tokens: plays, tokens,
    realised summed over the priced plays, median return, verdict."""
    _auth(authorization)
    from services import plays
    return {"ok": True, **plays.repeat_traders(
        chain, min_plays, basis=basis, source=source, order=order,
        limit=limit, offset=offset)}


@router.get("/plays/export")
def plays_export(view: str = Query("plays"), fmt: str = Query("xlsx"),
                 chain: str | None = None, source: str | None = None,
                 role: str | None = None, basis: str = Query("notable"),
                 strong: str | None = None, token: str | None = None,
                 wallet: str | None = None, min_return: float | None = None,
                 min_realised: float | None = None,
                 min_size: float | None = None,
                 confidence: str | None = None,
                 since_days: float | None = None,
                 min_plays: int | None = Query(None, ge=1, le=50),
                 order: str | None = None,
                 authorization: str | None = Header(default=None)):
    """The page's WHOLE filtered set (plays or repeat traders) as XLSX or
    CSV, with every filter and the sort the page used; empty cells for
    unknowns, and an About sheet saying whether it is complete."""
    _auth(authorization)
    from services import plays
    if view not in ("plays", "repeat"):
        raise HTTPException(400, "view must be plays or repeat")
    out = plays.export(view, _plays_filters(
        chain, source, role, basis, strong, token, wallet, min_return,
        min_realised, min_size, confidence, since_days, min_plays),
        order=order, fmt=fmt)
    if out is None:
        raise HTTPException(400, "fmt must be csv or xlsx")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


# ------------------------------------------------------------- chains --


@router.get("/chains")
def chains_registry(authorization: str | None = Header(default=None)):
    """Every chain, with the explorer links the bot itself uses.

    `lib/ui.tsx` kept its OWN table of explorer URLs, and it disagreed with
    `audit/chains.py` on three of the four chains it knew -- solscan where
    the bot links to gmgn, blockscout where the bot links to etherscan and
    basescan -- and had no Robinhood row at all, so a Robinhood address or
    transaction rendered as plain text with no link anywhere on the
    dashboard.

    Two tables of the same fact, and the one a reader clicks was the copy.
    `chains.py` stays authoritative; this is how the page reads it.
    """
    _auth(authorization)
    from audit import chains as _chains
    from services import coverage as _coverage
    return {"chains": [
        {"key": c.key, "name": c.name, "family": c.family,
         # The `{}` placeholder the backend stores is kept out of the
         # payload: the page appends, like it always has.
         "address_url": (c.address_url or "").replace("{}", ""),
         "tx_url": (c.tx_url or "").replace("{}", ""),
         "token_url": (getattr(c, "token_url", None) or c.address_url
                       or "").replace("{}", ""),
         "capabilities": sorted(c.capabilities),
         # WHICH WALLET FEATURES THIS CHAIN CAN ANSWER, per feature, read
         # from the operations' own code and the keys configured (env var
         # NAMES only). `ChainTabs feature=` hides a chain only where its
         # feature is UNSUPPORTED. Env and stored refusals; no provider call.
         "features": _coverage.chain_features(c.key)}
        for c in _chains.ALL],
        "features": _coverage.FEATURES,
        "states": _coverage.FEATURE_STATES}


# THE NEXT-LEVEL LANES: each lane's routes live in its own module, included
# here with one line, so two lanes never edit the same handler. A lane that
# cannot import costs the rest of the admin API nothing.
try:
    from dashboard.routes_pulse import router as _pulse_router  # noqa: E402
    router.include_router(_pulse_router)
except Exception as _e:                                      # noqa: BLE001
    print("[admin] pulse routes unavailable:", type(_e).__name__, str(_e)[:120])
try:
    from dashboard.routes_replay import router as _replay_router  # noqa: E402
    router.include_router(_replay_router)
except Exception as _e:                                      # noqa: BLE001
    print("[admin] replay routes unavailable:", type(_e).__name__, str(_e)[:120])
try:
    from dashboard.routes_map import router as _map_router  # noqa: E402
    router.include_router(_map_router)
except Exception as _e:                                      # noqa: BLE001
    print("[admin] smart-money map routes unavailable:", type(_e).__name__, str(_e)[:120])
try:
    from dashboard.routes_scoreboard import router as _scoreboard_router  # noqa: E402
    router.include_router(_scoreboard_router)
except Exception as _e:                                      # noqa: BLE001
    print("[admin] scoreboard routes unavailable:", type(_e).__name__, str(_e)[:120])
