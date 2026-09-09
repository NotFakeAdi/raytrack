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

from services import query_service, tracking_service, watch_service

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


# Kept as a module attribute because the tests patch it directly, and because
# reading it once at boot is still useful for the log line below.
ADMIN_TOKEN = (os.getenv("ADMIN_API_TOKEN") or "").strip()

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
    # The patched module attribute wins when a test has set one; otherwise the
    # live environment is read on every request.
    secret = ADMIN_TOKEN or _token()
    if not secret:
        raise HTTPException(status_code=503,
                            detail="admin dashboard is not configured "
                                   "(ADMIN_API_TOKEN unset on the web service)")
    got = (authorization or "").removeprefix("Bearer ").strip()
    if not got or not hmac.compare_digest(got, secret):
        raise HTTPException(status_code=401, detail="unauthorised")


def _dep(authorization: str | None = Header(default=None)) -> None:
    _auth(authorization)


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
    if scope == "active":
        return watch_service.listing()
    return watch_service.history(chain=chain)


@router.get("/alerts")
def alerts(limit: int = Query(50, le=200), chain: str | None = None,
           alert_type: str | None = None, token: str | None = None,
           days: int | None = Query(None, ge=1, le=3650),
           outcome: str | None = None,
           authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.alerts(limit=limit, chain=chain,
                                alert_type=alert_type, token=token,
                                days=days, outcome=outcome)


@router.get("/alerts/series")
def alerts_series(days: int = Query(14, ge=1, le=365),
                  authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.alerts_over_time(days=days)


@router.get("/alerts/{alert_id}")
def alert_detail(alert_id: int, authorization: str | None = Header(default=None)):
    """The alert, the token around it, and the calls either side of it."""
    _auth(authorization)
    return query_service.alert_context(alert_id)


@router.get("/signals")
def signals(horizon: str = Query("24h"),
            authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.signal_performance(horizon=horizon)


@router.get("/performance")
def performance(days: int = Query(90, ge=1, le=3650),
                authorization: str | None = Header(default=None)):
    """Every signal at every horizon, in one query rather than six."""
    _auth(authorization)
    return query_service.performance_matrix(days=days)


@router.get("/performance/score")
def score_performance(horizon: str = Query("24h"),
                      days: int = Query(90, ge=1, le=3650),
                      authorization: str | None = Header(default=None)):
    """Whether a high Signal Score actually performed better. Measured."""
    _auth(authorization)
    return query_service.score_vs_outcome(horizon=horizon, days=days)


@router.get("/intelligence")
def intelligence(limit: int = Query(15, ge=1, le=50),
                 authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.intelligence(limit=limit)


@router.get("/activity")
def activity(limit: int = Query(40, ge=1, le=150),
             since: int | None = None,
             authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.live_activity(limit=limit, since=since)


@router.get("/search")
def search(q: str = Query(""), limit: int = Query(12, ge=1, le=40),
           authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.search(q, limit=limit)


@router.get("/tokens")
def tokens(limit: int = Query(50, le=200), chain: str | None = None,
           alert_type: str | None = None, order_by: str = Query("latest"),
           min_alerts: int = Query(1, ge=1), days: int | None = None,
           q: str | None = None,
           authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.token_performance(
        limit=limit, chain=chain, alert_type=alert_type, order_by=order_by,
        min_alerts=min_alerts, days=days, q=q)


@router.get("/tokens/{chain}/{token}")
def token_detail(chain: str, token: str,
                 authorization: str | None = Header(default=None)):
    """One call for the whole token page. §36: no N+1 from the browser."""
    _auth(authorization)
    return query_service.token_detail(chain, token)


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
def scans(days: int = Query(30, ge=1, le=365), limit: int = Query(100, le=500),
          chain: str | None = None, telegram_id: int | None = None,
          ok: bool | None = None,
          authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.scans(limit=limit, days=days, chain=chain,
                               telegram_id=telegram_id, ok=ok)


@router.get("/users/{telegram_id}")
def user_detail(telegram_id: int, days: int = Query(90, ge=1, le=3650),
                authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.user_detail(telegram_id, days=days)


@router.get("/api-usage")
def api_usage(hours: int = Query(24, ge=1, le=720),
              authorization: str | None = Header(default=None)):
    _auth(authorization)
    from data import cache as datacache
    from data import usage as datausage
    return {"ok": True, "summary": datausage.summary(hours=hours),
            "busiest": datausage.busiest(hours=hours),
            "cache": datacache.stats(),
            "series": query_service.usage_series(hours=hours).get("series", [])}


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
        db_error = f"{type(e).__name__}: {str(e)[:120]}"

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
        providers = {"error": f"{type(e).__name__}: {str(e)[:80]}"}

    counts = watch_service.counts()
    return {
        "ok": True,
        "store": datastore.health(),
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


@router.get("/database")
def database(authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.database_stats()


# ------------------------------------------------------------- controls --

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
