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
import time

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import Response

from data import registry
from data import deploy_store
from services import deploy_export, deploy_settings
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


def _cached(key, seconds: float, build):
    hit = _RESPONSE_CACHE.get(key)
    now = time.time()
    if hit and now - hit[0] < seconds:
        return hit[1]
    value = build()
    _RESPONSE_CACHE[key] = (now, value)
    if len(_RESPONSE_CACHE) > 64:
        for k in sorted(_RESPONSE_CACHE, key=lambda k: _RESPONSE_CACHE[k][0])[:32]:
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
    state["deployintel"] = worker_state
    if providers is not None:
        state["api"] = providers
    try:
        from intel import deployer as _deployer
        state["rpc_cooldown"] = _deployer.rpc_health()
    except Exception:                                        # noqa: BLE001
        pass
    return state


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
    from data import deploy_store as dstore
    from data import store as datastore
    from audit import evm, market
    from services import deploy_worker

    since = int(time.time()) - hours * 3600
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

    # §3's deployment row, which the Command Centre did not have at all --
    # the most active pipeline in the system was invisible from the page an
    # operator opens first.
    recent = dstore.recent_alerts_grouped(since=since, limit=6) or []
    try:
        query_service.fill_symbols(recent)
        _with_verdicts(recent)
    except Exception:                                        # noqa: BLE001
        pass
    out["deployments"] = {
        "recent": recent,
        "funnel": dstore.funnel(since=since),
        "deployers": dstore.deployer_summary_stats(since=since),
    }

    # LAUNCHPAD ACTIVITY, from the function the Launchpads tab and
    # /deployerstatus read, over this page's window. Carried here rather than
    # fetched by the page on its own clock: a third request on the home page
    # is how it got to 790 an hour before.
    try:
        from services import deploy_status
        lp = deploy_status.launchpads_view(window=hours * 3600) or {}
        out["launchpads"] = {"now": lp.get("now") or int(time.time()),
                             "window_seconds": hours * 3600,
                             "protocols": lp.get("protocols") or [],
                             "unmatched_labels": lp.get("unmatched_labels") or {},
                             "labels_read": lp.get("labels_read") or 0}
    except Exception:                                        # noqa: BLE001
        out["launchpads"] = None

    # §3's SYSTEM WARNINGS. Derived from the same pipeline states /health
    # reads, so the home page cannot say healthy while Health says blocked.
    worker_state = {}
    try:
        worker_state = deploy_worker.health() or {}
    except Exception:                                        # noqa: BLE001
        worker_state = {}
    # Part 10's Queue health and Provider health widgets, carried on this one
    # cached response rather than two more polls from the home page.
    q = worker_state.get("queue") or {}
    out["queue"] = {
        "waiting": q.get("waiting"),
        "arrivals_per_min": q.get("arrivals_per_min"),
        "throughput_per_min": q.get("throughput_per_min"),
        "oldest_waiting_age": q.get("oldest_waiting_age"),
        "freshness_window_seconds": q.get("freshness_window_seconds"),
        "outcomes_24h": {k: (q.get("outcomes_24h") or {}).get(k) for k in (
            "detected", "enriched_pct", "stale_pct", "enrich_wait_p50",
            "enrich_wait_p95")},
    } if q else None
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
    deployments is a busy day or a dead one. Every read is a range on an
    indexed timestamp -- `ix_alerts_ts`, `ix_deploy_detected`,
    `ix_obs_recent`, `ix_deployalert_sent` -- so the whole block is a handful
    of index scans on a response that is cached for fifteen seconds.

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
        "deployments": {**pair("SELECT COUNT(*) AS n FROM deployments "
                               "WHERE detected_at>=? AND detected_at<?"),
                        "series": series("deployments", "detected_at")},
        "deployment_alerts": pair("SELECT COUNT(*) AS n FROM deployment_alerts "
                                  "WHERE sent_at>=? AND sent_at<?"),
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
           tradeability: str | None = None,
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
           q, offset, watch, activity, tradeability)
    return _cached(key, 15, lambda: query_service.token_performance(
        limit=limit, chain=chain, alert_type=alert_type, order_by=order_by,
        min_alerts=min_alerts, days=days, q=q, offset=offset,
        watch=watch, activity=activity, tradeability=tradeability))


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
    # Through `book_for`, so the paged tables value a bag the wallet no longer
    # holds the same way the page does -- one reconciliation, not two.
    return _cached(("wallet-ledger", chain, address), 15,
                   lambda: wallet_terminal.book_for(chain, address)[0])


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
    return _cached(
        ("wallet-intel", chain, address, source, tuple(want), replay,
         trades_limit, activity_limit, outcome_order), 15,
        lambda: wallet_terminal.intelligence(
            chain, address, source=source, sections=want or None,
            trades_limit=trades_limit, activity_limit=activity_limit,
            replay_token=replay, outcome_order=outcome_order))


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
    from services import wallet_ledger as _wl
    return _wl.outcomes(_book(chain, address), order_by=order, limit=limit,
                        since=since, min_capital=min_capital)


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
    """Trades, transfers, funding, alerts and deployments on one clock."""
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
    return wallet_ledger.outcomes(_book(chain, address), order_by=order_by,
                                  limit=limit)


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
        from services import deploy_worker
        pipeline_state = _pipeline_state(deploy_worker.health(),
                                         providers=providers)
        pipelines = coverage.pipelines(pipeline_state)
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
        "db_latency_ms": db_ms,
        "db_error": db_error,
        "explorers": evm.explorer_health(),
        "market": market.health(),
        "claude": claude.health(),
        "watches": counts,
        "providers_1h": providers,
        "chains": [
            {"key": c.key, "name": c.name, "family": c.family,
             "capabilities": sorted(c.capabilities),
             "missing_signals": c.missing_signals(),
             "watching": counts["by_chain"].get(c.key, 0)}
            for c in chains.ALL],
        "uptime_seconds": int(time.time() - _BOOTED),
        "server_time": int(time.time()),
    }


def _operator_events(providers: dict | None) -> list[dict]:
    """Things an operator should hear about, each with a stable id.

    Deliberately few, and each a CONDITION rather than a stream: a queue that
    is losing launches to staleness, a launchpad feed that stopped answering,
    a deployment card that went out, Telegram refusing sends. One 429 is
    weather; these are not.
    """
    out: list[dict] = []
    now = int(time.time())
    try:
        from data import deploy_store as dstore
        q = dstore.queue_health() or {}
        oldest = q.get("oldest_waiting_age")
        window = q.get("freshness_window_seconds")
        if oldest and window and oldest >= 0.9 * window:
            out.append({"id": "queue:critical", "tone": "bad",
                        "title": "Enrichment queue losing launches",
                        "why": (f"oldest waiting {oldest // 60}m against a "
                                f"{window // 60}m freshness window — "
                                f"{q.get('waiting')} waiting"),
                        "to": "/admin/deployments?tab=unresolved"})
    except Exception:                                        # noqa: BLE001
        pass
    try:
        from services import deploy_status
        for p in (deploy_status.launchpads_view(window=3600) or {}).get("protocols") or []:
            if p.get("state") == "ERROR":
                out.append({"id": f"launchpad:error:{p['key']}", "tone": "warn",
                            "title": f"{p['name']}: feed not answering",
                            "why": p.get("why") or "",
                            "to": f"/admin/deployments/launchpads/{p['key']}"})
    except Exception:                                        # noqa: BLE001
        pass
    try:
        from data import deploy_store as dstore
        last = (dstore.recent_alerts(since=now - 900, limit=1) or [None])[0]
        if last:
            out.append({"id": f"deploy:alert:{last.get('id')}", "tone": "warn",
                        "title": f"Deployment alert sent: ${last.get('symbol') or '?'}",
                        "why": f"{last.get('trigger') or 'trigger'} on {last.get('chain')}",
                        "to": f"/admin/deployments/{last.get('chain')}/{last.get('token')}"})
    except Exception:                                        # noqa: BLE001
        pass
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
    from config import CHAT_IDS
    out: dict = {}
    try:
        for r in access.chats():
            if r.get("type") == "private":
                continue
            out[str(r.get("id"))] = {"id": str(r.get("id")),
                                     "title": r.get("title") or None,
                                     "last_seen": r.get("lastSeen")}
    except Exception:                                        # noqa: BLE001
        pass
    for c in CHAT_IDS or []:
        out.setdefault(str(c), {"id": str(c), "title": None, "last_seen": None})
    rows = sorted(out.values(), key=lambda r: -(r.get("last_seen") or 0))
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


@router.get("/intel/watchers")
def intel_watchers(status: str | None = "active", chain: str | None = None,
                   authorization: str | None = Header(default=None)):
    _auth(authorization)
    return {"rows": registry.watchers(status=status, chain=chain)}


@router.get("/intel/health")
def intel_health(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return wallet_intel.health()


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
                       authorization: str | None = Header(default=None)):
    _auth(authorization)
    out = wallet_export.render(
        "token", fmt, wallet_export.gather_token(chain, token, limit=limit))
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
                       limit: int = Query(5000, le=5000),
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
    out = wallet_export.render("top", fmt, wallet_export.gather_top(
        chain=chain, period=period, limit=limit, min_sample=min_sample,
        order_by=order_by, order_dir=order_dir,
        measured_only=(not include_partial) and bool(measured_only)))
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
                 since_ts: int | None = None, until_ts: int | None = None,
                 limit: int = Query(5000, le=5000),
                 min_worth: float | None = None, tracked: int = 0,
                 authorization: str | None = Header(default=None)):
    """Export the observed wallet database, filtered exactly like the list.

    The parameter list is deliberately identical to `/intel/wallets`, and both
    end in `wallet_intel.leaderboard`. §25: if the screen says 42 wallets
    match, the file has those 42 -- not the 42 that survived a second filter
    written in Python over one page of results.
    """
    _auth(authorization)
    out = wallet_export.render("wallets", fmt, wallet_export.gather_wallets(
        chain=chain, status=status, source=source, search=search,
        min_observations=min_observations, min_tokens=min_tokens,
        min_signal=min_signal, min_discovery=min_discovery, max_bot=max_bot,
        exclude_bots=bool(exclude_bots), quality=quality, order_by=order_by,
        since_ts=since_ts, until_ts=until_ts, limit=limit,
        min_worth=min_worth, tracked=bool(tracked) or None))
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
                      authorization: str | None = Header(default=None)):
    """Top Wallets (Part 44): ledger P&L per period, sorted server-side over
    the whole filtered set. See services/top_wallets.py for the universe."""
    _auth(authorization)
    from services import top_wallets as _tw
    return _tw.top_wallets(chain=chain or None, period=period,
                           min_sample=min_sample, order_by=order_by,
                           order_dir=order_dir, limit=limit, offset=offset,
                           measured_only=not include_partial)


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
                         limit: int = Query(200, le=500), window: str = "all",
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
    bundle = wallet_perf.ranking(kind, chain=chain, limit=limit, window=window,
                                 exclude_bots=not include_bots,
                                 min_sample=min_sample)
    out = wallet_export.render("ranking", fmt, bundle)
    if out is None:
        raise HTTPException(400, f"fmt must be one of {wallet_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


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
                authorization: str | None = Header(default=None)):
    """The high-value feed. Thresholds, not a recency sort -- §33.

    Part 24's filters narrow the database read; a floor can only raise a bar.
    """
    _auth(authorization)
    return {"rows": query_service.fill_symbols(
                wallet_intel.alpha(limit=limit, chain=chain, since_ts=since_ts,
                                   kind=kind, min_signal=min_signal,
                                   min_worth=min_worth, order=order)),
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
        limit=limit, order_by=order_by, **f))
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
        # that cannot (SS38). Read from the capability table rather than
        # hard-coded, so a chain that gains wallet history gains discovery
        # without an edit here.
        "chains": [{"key": c.key, "name": c.name,
                    "can_discover": c.can(_chains.WALLET_HISTORY),
                    "missing": c.missing_signals()} for c in _chains.ALL],
    }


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


@router.get("/discovery/wallets")
def discovery_wallets(chain: str | None = None, order: str = "recent",
                      limit: int = Query(50, ge=1, le=200),
                      offset: int = Query(0, ge=0),
                      authorization: str | None = Header(default=None)):
    """Every top wallet Discovery found, once each -- the Wallets page's
    default view."""
    _auth(authorization)
    return wallet_discovery.discovered_wallets(chain=chain or None, order=order,
                                               limit=limit, offset=offset)


@router.get("/discovery/contracts")
def discovery_contracts(limit: int = Query(10, ge=1, le=100),
                        offset: int = Query(0, ge=0),
                        source: str | None = None,
                        authorization: str | None = Header(default=None)):
    """Previously scanned contracts, one row each (latest run), newest first."""
    _auth(authorization)
    return wallet_discovery.recent_contracts(limit=limit, offset=offset,
                                             source=source or None)


@router.get("/discovery/runs/{run_id}")
def discovery_run(run_id: int,
                  authorization: str | None = Header(default=None)):
    _auth(authorization)
    row = wallet_discovery.run(run_id)
    if not row:
        raise HTTPException(404, "no such discovery run")
    return row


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
    return wallet_discovery.results(
        run_id, scope=scope, order=order, limit=limit, offset=offset,
        filters={"min_alpha": min_alpha, "min_discovery": min_discovery,
                 "min_trust": min_trust, "min_early": min_early,
                 "min_quality": min_quality, "min_sample": min_sample,
                 "max_bot": max_bot, "label": label})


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
    if body.get("all"):
        # THE SET THE BUTTON COUNTS. This read `runs_page(limit=1000)` --
        # RUN rows, newest first -- while the button's number comes from
        # `recent_contracts`, which is DISTINCT contracts. Past a
        # thousand runs the two diverge, and what fell off the end was
        # the OLDEST contracts: exactly the ones a re-scan is for.
        items = [{"chain": r.get("chain"), "token": r.get("token"),
                  "symbol": r.get("symbol")}
                 for r in wallet_discovery.all_scanned_contracts()]
    if not items:
        raise HTTPException(400, "nothing to queue")
    out = discovery_queue.enqueue(items, requested_by="dashboard")
    # The caller asked for N and may have got fewer: `enqueue` leaves a
    # row already waiting alone, and the read above is itself bounded.
    # Saying how many were ASKED FOR is what lets the page tell "already
    # queued" from "quietly dropped".
    return {**out, "requested": len(items), **discovery_queue.status()}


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

    # THROUGH THE SERVICE, which the queue worker also calls. This used to
    # be written out here, and when the queue needed the same thing a
    # second copy would have been a second place to forget `set_cost` or
    # to record a failure differently.
    out = await wallet_discovery.run_pipeline(
        chain, token, symbol=body.get("symbol"),
        requested_by=body.get("requested_by"),
        token_context=body.get("token_context"), source="DASHBOARD")
    if not out.get("ok"):
        raise HTTPException(int(out.get("status") or 400),
                            out.get("error") or "discovery failed")
    return out


# ---------------------------------------------------- deployment intel --
#
# §28-§31 and §40-§45. Everything here reads durable rows: the dashboard is
# where the deep investigation happens (§54), but "deep" means more of what
# was already concluded and stored, never a live re-analysis triggered by
# somebody opening a page.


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
    return {"chains": [
        {"key": c.key, "name": c.name, "family": c.family,
         # The `{}` placeholder the backend stores is kept out of the
         # payload: the page appends, like it always has.
         "address_url": (c.address_url or "").replace("{}", ""),
         "tx_url": (c.tx_url or "").replace("{}", ""),
         "token_url": (getattr(c, "token_url", None) or c.address_url
                       or "").replace("{}", ""),
         "capabilities": sorted(c.capabilities)}
        for c in _chains.ALL]}


@router.get("/deployments/vocabulary")
def deployments_vocabulary(authorization: str | None = Header(default=None)):
    """What the settings form is built from.

    Fetched rather than hard-coded, exactly as the tracking panel does it:
    the triggers, filters and thresholds live in `services/deploy_settings`
    and a second copy in TypeScript is a second place they drift.
    """
    _auth(authorization)
    return deploy_settings.vocabulary()


@router.get("/deployments/settings/{chat_id}")
def deployments_settings(chat_id: int,
                         authorization: str | None = Header(default=None)):
    _auth(authorization)
    return deploy_settings.get(chat_id)


@router.post("/deployments/settings/{chat_id}")
async def deployments_save(chat_id: int, request: Request,
                           authorization: str | None = Header(default=None)):
    """§22 from the web, landing on the same function /deployintel uses."""
    _auth(authorization)
    body = await request.json()
    deploy_settings.save(chat_id, **{
        k: v for k, v in (body or {}).items()
        if k in ("enabled", "chains", "triggers", "filters", "thresholds",
                 "risk", "protocols")})
    # §32: the editor writes the SAME record Telegram writes, so the rules
    # explanation comes back reflecting the change immediately rather than
    # the page keeping its own idea of what was saved.
    from services import deploy_explain
    out = deploy_settings.get(chat_id)
    out["rules"] = deploy_explain.rules(chat_id)
    row = deploy_settings._row(chat_id) or {}
    out["updated_at"] = row.get("updated_at")
    out["updated_by"] = row.get("updated_by")
    return out


@router.get("/deployments")
def deployments_list(window: str = Query("24h"), chain: str | None = None,
                     excluded: bool | None = None,
                     order: str = Query("detected_at"),
                     direction: str = Query("desc"),
                     limit: int = Query(100, le=500),
                     offset: int = Query(0, ge=0),
                     protocol: str | None = None,
                     tradeability: str | None = None,
                     risk: str | None = None,
                     actionability: str | None = None,
                     trigger: str | None = None,
                     min_score: float | None = None,
                     status: str | None = None,
                     q: str | None = None,
                     max_age: int | None = Query(None, ge=60),
                     authorization: str | None = Header(default=None)):
    """§40's window filters over every deployment seen, alerted or not.

    Including the excluded ones, because §18 stores rather than deletes them
    and "why did nothing fire on this launch" is a question only answerable
    from the rows that were dismissed. Part 26's filters -- protocol,
    tradeability, risk, actionability, trigger, signal floor -- all narrow the
    DATABASE read, and `total` is the same filter counted, so the pager can
    say "1-100 of 4,210" about the whole set rather than the page.
    """
    _auth(authorization)
    since = _deploy_since(window)
    filters = dict(protocol=protocol, tradeability=tradeability, risk=risk,
                   actionability=actionability, trigger=trigger,
                   min_score=min_score, status=status, q=q, max_age=max_age)
    rows = deploy_store.recent(since=since, chain=chain, excluded=excluded,
                               order=order, direction=direction, limit=limit,
                               offset=offset, **filters)
    query_service.fill_symbols(rows)
    return {"window": window, "since": since,
            "deployments": [_with_validation(r) for r in rows],
            "count": len(rows),
            "total": deploy_store.recent_count(since=since, chain=chain,
                                               excluded=excluded, **filters),
            "limit": limit, "offset": offset,
            "orders": sorted(deploy_store.RECENT_ORDERS)}


def _with_validation(row: dict) -> dict:
    """One deployment row, with its tradeability and risk made readable.

    §19 wants tradeability and risk as COLUMNS rather than as a JSON blob the
    operator has to open, and §29 wants one vocabulary: a row that was never
    validated says NOT_CHECKED rather than showing an empty cell that reads
    like a pass.
    """
    from data import engine
    from intel import deploy_funnel as fn
    from intel import token_validation as tv
    out = dict(row)
    v = engine.decode(row.get("validation")) or {}
    t = (v.get("tradeability") or {})
    state = t.get("state") or row.get("tradeability") or tv.NOT_CHECKED
    out["validation"] = v or None
    out["tradeability_state"] = state
    out["tradeability_meaning"] = tv.TRADEABILITY_MEANING.get(state, "not checked")
    out["tradeability_verified"] = state in tv.FULLY_VERIFIED
    out["risk_level"] = row.get("risk_level") or "NOT_CHECKED"
    out["risk_flags"] = engine.decode(row.get("risk_flags")) or []
    stage = row.get("funnel_stage") or fn.DETECTED
    out["funnel_stage"] = stage
    out["funnel_meaning"] = fn.MEANING.get(stage, stage)
    out["funnel_detail"] = row.get("funnel_detail")
    out["funnel_rank"] = fn.rank(stage)
    # §19: so the operator can tell interesting from tradable from actionable
    # in one glance at the table.
    out["actionability"] = row.get("actionability") or "NOT_CHECKED"
    out["actionability_why"] = row.get("actionability_why")
    return out


@router.get("/deployments/stages")
def deployments_stages(window: str = Query("24h"),
                       authorization: str | None = Header(default=None)):
    """§13. How far deployments get, and where they stop.

    NOT `/deployments/funnel`, which already exists and answers a different
    question -- that one counts detected / resolved / enriched / alerted plus
    the reasons. This is the ORDERED stage walk, including the tradeability
    and risk-gate stages that funnel predates. Registering a second route on
    the same path would have shadowed it silently, since FastAPI takes the
    first match and the two shapes are nothing alike.

    Ordered, with the drop-off between adjacent stages, so "no alerts" reads
    as a specific stage rather than as a mystery. Counted from stored rows,
    so a restart does not zero it.
    """
    _auth(authorization)
    from intel import deploy_funnel as fn
    counts = deploy_store.funnel_counts(since=_deploy_since(window))
    total = sum(counts.values()) or 0
    stages, running = [], total
    for stage in fn.ORDER:
        stopped = counts.get(stage, 0)
        stages.append({
            "stage": stage, "meaning": fn.MEANING.get(stage, stage),
            "reached": running, "stopped_here": stopped,
            "pct_of_total": (round(running / total * 100, 1) if total else None),
        })
        running -= stopped
    return {"window": window, "total": total, "stages": stages,
            # §19: never call a provider failure a dismissal.
            "note": ("`stopped_here` is where a deployment's progress ended. "
                     "A stage that could not run is a coverage gap, not a "
                     "decision about the token.")}


@router.get("/deployments/alerts")
def deployments_alerts(window: str = Query("24h"), trigger: str | None = None,
                       limit: int = Query(100, le=500),
                       chain: str | None = None,
                       protocol: str | None = None,
                       tradeability: str | None = None,
                       risk: str | None = None,
                       actionability: str | None = None,
                       min_score: float | None = None,
                       max_age: int | None = Query(None, ge=60),
                       authorization: str | None = Header(default=None)):
    """§28's Recent Alerts, and the source of the four dedicated views.

    Part 29: the alerts table takes the same filters as Detected, applied to
    the DEPLOYMENT through the same `_recent_where` -- it took the window and
    trigger only, so choosing Solana on the Alerts tab changed nothing.
    """
    _auth(authorization)
    since = _deploy_since(window)
    # §15: one row per (deployment, trigger). Two chats receiving one finding
    # is one alert delivered twice, not two alerts, and the flat table made it
    # look like duplicate deployments.
    rows = deploy_store.recent_alerts_grouped(
        since=since, trigger=trigger, limit=limit, chain=chain,
        protocol=protocol, tradeability=tradeability, risk=risk,
        actionability=actionability, min_score=min_score, max_age=max_age)
    query_service.fill_symbols(rows)
    # §19: the ALERTS table shows tradeability and risk beside the signal, so
    # a reader can see at a glance that a 98 sat on an unsellable token.
    #
    # One query for the page. This was one per row, so `limit=500` meant 500
    # queries on a route the Deployment Intel tab loads on every open.
    _with_verdicts(rows)
    return {"window": window, "alerts": rows, "count": len(rows)}


def _with_verdicts(rows: list) -> list:
    """Tradeability, risk and actionability onto deployment alert rows.

    One query for the page. It was one per row, so `limit=500` meant 500
    queries. Shared with the Command Centre, whose deployment widget printed
    NOT MEASURED in its verdict column for every row because its rows came
    from the same store read and never had this step.
    """
    from data import engine
    verdicts = deploy_store.verdicts_for(
        [r.get("deployment_id") for r in rows])
    for r in rows:
        dep = verdicts.get(r.get("deployment_id")) or {}
        r["tradeability_state"] = dep.get("tradeability") or "NOT_CHECKED"
        r["risk_level"] = dep.get("risk_level") or "NOT_CHECKED"
        r["risk_flags"] = engine.decode(dep.get("risk_flags")) or []
        r["funnel_stage"] = dep.get("funnel_stage")
        r["actionability"] = dep.get("actionability") or "NOT_CHECKED"
        r["actionability_why"] = dep.get("actionability_why")
    return rows


@router.get("/deployments/launchpads")
def deployments_launchpads(window: str = Query("24h"),
                           authorization: str | None = Header(default=None)):
    """Part H2: per launchpad, what the detector actually recorded.

    The same section `/deployerstatus` shows, from the same function, so the
    tab and the command cannot disagree. Stored rows only -- opening the tab
    calls no provider. "all" reads the last 30 days: the view is about whether
    detection is working, and a year of history does not answer that better.
    """
    _auth(authorization)
    from services import deploy_status
    secs = _DEPLOY_WINDOWS.get((window or "24h").lower(), 86400) or 2592000
    # Part 42, and this one needed it more than most: `launchpads_view`
    # runs three GROUP BY passes over `deployments` -- 820k rows -- and
    # three surfaces ask for it. The tab polls on the active tier, the
    # detail page asks for TWO windows on every open, and `/deployerstatus`
    # reads the same thing again. Twenty seconds is under every one of
    # those clocks, so nothing on screen is older than its own poll.
    got = _cached(("launchpads-view", secs), 20,
                  lambda: deploy_status.launchpads_view(window=secs)) or {}
    return {"window": window, "window_seconds": secs,
            "now": got.get("now") or int(time.time()),
            "protocols": got.get("protocols") or [],
            "unmatched_labels": got.get("unmatched_labels") or {},
            "labels_read": got.get("labels_read") or 0}


@router.get("/deployments/launchpads/{key}")
def deployments_launchpad(key: str,
                          authorization: str | None = Header(default=None)):
    """Part 26/57: one launchpad -- evidence model, state, recent launches.

    The state rows come from the same `launchpads_view` the tab and
    `/deployerstatus` read, at two windows, so the three can never disagree.
    Stored rows only; retired protocols are not served here.
    """
    _auth(authorization)
    from intel import launchpads
    from services import deploy_status
    p = launchpads.get(key, include_retired=False)
    if not p:
        return {"ok": False, "reason": "not an active launchpad"}
    views = {}
    for label, secs in (("24h", 86400), ("7d", 604800)):
        # Shared with the Launchpads tab, which has usually just built the
        # 24h one. Narrowing the SQL to this protocol instead would be
        # cheaper still and is deliberately not done: `_protocols` reads
        # the per-chain detection lag to tell "this launchpad is quiet"
        # from "the feed that would have seen it is down", and that answer
        # needs every chain's rows. Part 28 says those two must never be
        # printed as the same thing.
        got = _cached(("launchpads-view", secs), 20,
                      lambda s=secs: deploy_status.launchpads_view(window=s)) or {}
        views[label] = next((r for r in got.get("protocols") or []
                             if r.get("key") == key), None)
    rows = deploy_store.recent(since=int(time.time()) - 604800,
                               protocol=key, limit=50)
    query_service.fill_symbols(rows)
    return {
        "ok": True, "key": key, "name": p.get("display_name"),
        "chain": p.get("chain"), "type": p.get("protocol_type"),
        "attribution": p.get("attribution_capability"),
        "detection": p.get("detection_capability"),
        "issues_through": p.get("issues_through"),
        # How many programs identify it, never the programs' addresses as a
        # claim beyond what the registry measured; `samples` says how many
        # launches confirmed them.
        "programs": list(p.get("programs") or []),
        "samples": p.get("samples") or 0,
        "notes": p.get("notes"),
        "windows": views,
        "recent": [_with_validation(r) for r in rows],
        "note": ("Attribution is from the creation program or a provider "
                 "label, never from a token's name, symbol or website."),
    }


@router.get("/deployments/rules")
def deployments_rules(chat_id: int | None = None,
                      authorization: str | None = Header(default=None)):
    """§31. "What exactly causes RayTrack to send me a deployment alert?"

    Derived from `deploy_settings` and the same trigger/threshold mapping the
    disposition layer decides with, so the answer cannot describe a rule the
    code does not follow. Change a threshold and the sentence changes.

    With no chat_id it explains the first chat that has alerts on, falling
    back to the defaults -- so the page says something useful before anybody
    has configured anything.
    """
    _auth(authorization)
    from services import deploy_explain
    if chat_id is None:
        live = deploy_settings.enabled_chats()
        chat_id = live[0]["chat_id"] if live else 0
    out = deploy_explain.rules(chat_id)
    out["vocabulary"] = _deploy_vocabulary()
    return out


def _deploy_vocabulary() -> dict:
    """Every internal code with the sentence a person reads (§1, §24, §26).

    Served WITH the data rather than kept in TypeScript, for the reason every
    other vocabulary here is: a code renamed in Python would otherwise keep
    rendering its old label until somebody noticed.
    """
    from intel import deploy_disposition as _dd
    from intel import deploy_resolution as _rs
    return {
        "disposition": {k: {"plain": v,
                            "evaluable": k not in (
                                _dd.NO_DEPLOYER, _dd.ENRICH_FAILED)}
                        for k, v in _dd.PLAIN.items()},
        "resolution": {k: {"plain": _rs.plain(k),
                           "outlook": _rs.outlook(k),
                           "evaluable": _rs.evaluable(k)}
                       for k in _rs.MEANING},
        "events": {
            _rs.CREATION: "Confirmed creation — established as the "
                          "transaction that made the token",
            _rs.FIRST_MINT: "First mint observed — evidence, not yet a "
                            "verdict",
            _rs.POOL: "Pool discovery — a pool appeared; says nothing about "
                      "when the token was made",
            _rs.MULTI: "Seen by more than one feed",
        },
        "creation": {k: v for k, v in _rs.CREATION_MEANING.items()},
    }


@router.get("/deployments/funnel")
def deployments_funnel(window: str = Query("24h"),
                       chain: str | None = None,
                       authorization: str | None = Header(default=None)):
    """§B14. Why a quiet period was quiet, as counts rather than an inference.

    Reads durable rows only -- no provider call is possible from this path,
    which is §B20's rule for every dashboard endpoint.
    """
    _auth(authorization)
    from intel import deploy_resolution as _rs
    out = deploy_store.funnel(since=_deploy_since(window), chain=chain)
    # The vocabulary travels WITH the counts, so the page never keeps its own
    # copy of what each state means or which ones are coverage gaps.
    out["states"] = {code: {"label": _rs.label(code),
                            "evaluable": _rs.evaluable(code)}
                     for code in _rs.MEANING}
    out["window"] = window
    return out


@router.get("/deployments/detail/{chain}/{token}")
def deployments_detail(chain: str, token: str,
                       authorization: str | None = Header(default=None)):
    """Part 26/60: one deployment -- evidence, pipeline, per-chat verdicts.

    Where it stopped, in the pipeline's own order, from the stored row. Sends
    nothing and calls no provider, like every other dashboard GET.
    """
    _auth(authorization)
    from services import deploy_diag
    return deploy_diag.explain_one(chain, token)


@router.get("/deployments/rich")
def deployments_rich(window: str = Query("24h"),
                     limit: int = Query(50, le=200),
                     only_alerted: bool = False, chain: str | None = None,
                     authorization: str | None = Header(default=None)):
    """§41: what are the notable wallets deploying right now.

    Grouped in SQL rather than by walking alerts in Python -- one query
    instead of one per deployer, which is the N+1 shape this codebase has
    already paid for twice.
    """
    _auth(authorization)
    return {"window": window,
            # §7. Counted over the WINDOW, not over the rows this page
            # happens to show -- a summary derived from a paginated list
            # describes the page rather than the period.
            "summary": deploy_store.deployer_summary_stats(
                since=_deploy_since(window)),
            "deployers": deploy_store.top_deployers(
                since=_deploy_since(window), limit=limit,
                only_alerted=only_alerted, chain=chain)}


@router.get("/deployments/deployer/{chain}/{address}")
def deployments_deployer(chain: str, address: str,
                         authorization: str | None = Header(default=None)):
    """§30's deployer detail: identity, history, and what we could not read."""
    from audit import chains as _chains
    _auth(authorization)
    summary = deploy_store.deployer_summary(chain, address)
    if not summary or not summary.get("deploys"):
        raise HTTPException(404, "no deployments on record for that wallet")
    history = deploy_store.prior_deployments(chain, address, limit=200)
    ch = _chains.get(chain)
    return {
        "chain": chain, "address": address, "summary": summary,
        "deployments": history,
        # §38 and §30's "do not expose fake precision": the page says which
        # signals this chain can never answer, rather than rendering them as
        # empty and letting a reader assume we looked.
        "unavailable": [] if ch.can(_chains.PORTFOLIO) else
                       ["wallet worth", "funding trace", "wallet history"],
    }


@router.get("/deployments/export")
def deployments_export(fmt: str = Query("txt"), window: str = Query("7d"),
                       trigger: str | None = None,
                       chain: str | None = None,
                       protocol: str | None = None,
                       tradeability: str | None = None,
                       risk: str | None = None,
                       actionability: str | None = None,
                       min_score: float | None = None,
                       max_age: int | None = Query(None, ge=60),
                       limit: int = Query(2000, le=5000),
                       authorization: str | None = Header(default=None)):
    """§45. The export matches the filter -- a download that quietly returned
    everything while the page showed a filtered view is a file that does not
    say what the reader thinks it says.

    Part 52: it took the window and trigger only, while the page it sits on
    had grown chain, launchpad, tradeability, risk, actionability and signal
    filters -- so a Solana-only, ACTIONABLE-only view downloaded every chain.
    """
    _auth(authorization)
    rows = deploy_export.gather(since=_deploy_since(window), trigger=trigger,
                                limit=limit, chain=chain, protocol=protocol,
                                tradeability=tradeability, risk=risk,
                                actionability=actionability,
                                min_score=min_score, max_age=max_age)
    out = deploy_export.render(fmt, rows)
    if out is None:
        raise HTTPException(400, f"fmt must be one of {deploy_export.FORMATS}")
    body, media, filename = out
    return Response(content=body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


# The §40 windows, in one place. A string the browser sends is never
# interpolated into SQL -- it is mapped to a number here or rejected.
_DEPLOY_WINDOWS = {"1h": 3600, "6h": 21600, "24h": 86400, "7d": 604800,
                   "30d": 2592000, "all": None}


def _deploy_since(window: str) -> int | None:
    secs = _DEPLOY_WINDOWS.get((window or "24h").lower(), 86400)
    return None if secs is None else int(time.time()) - secs


@router.get("/intel/deployments/diagnose")
def intel_deploy_diagnose(limit: int = Query(100, le=200),
                          chain: str | None = None,
                          authorization: str | None = Header(default=None)):
    """Why did these deployments not alert? §8.

    Replays stored assessments against every enabled chat's CURRENT settings
    and reports a disposition per candidate and per chat. It sends nothing and
    re-enriches nothing, so it is free to call and cannot deliver a card by
    accident -- which is what makes it usable for answering "why zero alerts"
    without changing any threshold first (§10).
    """
    _auth(authorization)
    from services import deploy_diag
    return deploy_diag.explain(limit=limit, chain=chain)


@router.get("/intel/deployments/queue")
def intel_deploy_queue(authorization: str | None = Header(default=None)):
    """The enrichment backlog: depth, oldest wait, and measured drain time."""
    _auth(authorization)
    from data import deploy_store
    from services import deploy_worker
    state = deploy_worker.health()
    rate = float(state.get("throughput_per_pass") or 0)
    # Arrivals as well as throughput: without it the estimate answers "how long
    # if nothing else arrives", which read 311 minutes against a backlog that
    # grew every one of those minutes.
    arrivals = state.get("arrivals_per_pass")
    per_min = 60.0 / max(1, deploy_worker.POLL_SECONDS)
    return {"queue": deploy_store.queue_health(
                throughput=rate * per_min,
                arrivals=(float(arrivals) * per_min
                          if arrivals is not None else None),
                fresh_within=deploy_worker.STALE_AFTER),
            "last_pass": {k: state.get(k) for k in
                          ("detected", "stored", "touched", "enriched",
                           "alerted", "queued", "failed", "send_attempts",
                           "send_success", "send_failure", "arrivals_per_pass",
                           "duplicate_suppressed", "dispositions",
                           "chat_rejections", "per_chat", "last_pass_ts")}}
