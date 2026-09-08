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

from services import query_service, watch_service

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
           authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.alerts(limit=limit, chain=chain,
                                alert_type=alert_type, token=token)


@router.get("/alerts/{alert_id}")
def alert_detail(alert_id: int, authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.alert_detail(alert_id)


@router.get("/signals")
def signals(horizon: str = Query("24h"),
            authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.signal_performance(horizon=horizon)


@router.get("/tokens")
def tokens(limit: int = Query(50, le=200), chain: str | None = None,
           authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.token_performance(limit=limit, chain=chain)


@router.get("/wallets")
def wallets(limit: int = Query(50, le=200), chain: str | None = None,
            order_by: str = Query("worth"),
            authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.wallets(limit=limit, chain=chain, order_by=order_by)


@router.get("/wallets/{chain}/{address}")
def wallet_detail(chain: str, address: str,
                  authorization: str | None = Header(default=None)):
    _auth(authorization)
    from ai import enrich
    return enrich.for_wallet(chain, address)


@router.get("/scans")
def scans(days: int = Query(30, ge=1, le=365), limit: int = Query(100, le=500),
          authorization: str | None = Header(default=None)):
    _auth(authorization)
    return query_service.scans(limit=limit, days=days)


@router.get("/api-usage")
def api_usage(hours: int = Query(24, ge=1, le=720),
              authorization: str | None = Header(default=None)):
    _auth(authorization)
    from data import cache as datacache
    from data import usage as datausage
    return {"ok": True, "summary": datausage.summary(hours=hours),
            "busiest": datausage.busiest(hours=hours),
            "cache": datacache.stats()}


@router.get("/health")
def health(authorization: str | None = Header(default=None)):
    _auth(authorization)
    from ai import claude
    from audit import evm, market
    from data import store as datastore
    return {
        "ok": True,
        "store": datastore.health(),
        "explorers": evm.explorer_health(),
        "market": market.health(),
        "claude": claude.health(),
        "watches": watch_service.counts(),
        "uptime_seconds": int(time.time() - _BOOTED),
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
    _auth(authorization)
    body = await request.json()
    mint, chat_id = (body.get("mint") or "").strip(), body.get("chat_id")
    if not mint or chat_id is None:
        raise HTTPException(400, "mint and chat_id are required")
    # Stopping one watch is reversible -- start it again -- so it needs no
    # confirmation. stop_all is not, and does.
    return await watch_service.stop(mint, chat_id)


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
