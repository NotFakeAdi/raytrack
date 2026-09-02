"""RayTrack — Helius webhook receiver -> Telegram alerts.

Policy (set in config / env):
  A-tier  : every buy >= MIN_BUY_SOL fires immediately.
  B-tier  : silent alone; surfaces only inside a conviction cluster.
  Cluster : CLUSTER_MIN_WALLETS distinct wallets buying one mint inside
            CLUSTER_WINDOW_MIN, re-alerting once at CLUSTER_ESCALATE_AT.
"""
import time, httpx
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response

import db, alerts, enrich
from config import (WALLETS, A_TIER, QUOTE_MINTS, WEBHOOK_SECRET, MIN_BUY_SOL,
                    ALERT_A_SELLS, MIN_SELL_SOL, CLUSTER_WINDOW_MIN,
                    CLUSTER_MIN_WALLETS, CLUSTER_MIN_SOL, TOKEN_COOLDOWN_MIN,
                    CLUSTER_ESCALATE_AT, short)

client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global client
    db.init()
    client = httpx.AsyncClient()
    print(f"[boot] tracking {len(WALLETS)} wallets "
          f"({len(A_TIER)} A / {len(WALLETS)-len(A_TIER)} B), "
          f"min_buy={MIN_BUY_SOL} SOL, cluster>={CLUSTER_MIN_WALLETS} "
          f"in {CLUSTER_WINDOW_MIN}m")
    yield
    await client.aclose()


app = FastAPI(lifespan=lifespan)


def parse(tx: dict) -> list[dict]:
    """Extract (wallet, mint, side, sol) legs for tracked wallets in one tx."""
    if tx.get("transactionError"):
        return []
    sig = tx.get("signature")
    ts = tx.get("timestamp") or int(time.time())
    acct = tx.get("accountData") or []
    xfers = tx.get("tokenTransfers") or []

    involved = {a["account"] for a in acct if a.get("account") in WALLETS}
    for t in xfers:
        for k in ("fromUserAccount", "toUserAccount"):
            if t.get(k) in WALLETS:
                involved.add(t[k])

    legs = []
    for w in involved:
        nbc = sum((a.get("nativeBalanceChange") or 0) for a in acct
                  if a.get("account") == w) / 1e9
        got, gave = {}, {}
        for t in xfers:
            m = t.get("mint")
            if not m or m in QUOTE_MINTS:
                continue
            amt = float(t.get("tokenAmount") or 0)
            if amt <= 0:
                continue
            if t.get("toUserAccount") == w:
                got[m] = got.get(m, 0) + amt
            elif t.get("fromUserAccount") == w:
                gave[m] = gave.get(m, 0) + amt
        if got and nbc < 0:
            legs.append({"sig": sig, "wallet": w, "mint": max(got, key=got.get),
                         "side": "buy", "sol": -nbc, "ts": ts})
        elif gave and nbc > 0:
            legs.append({"sig": sig, "wallet": w, "mint": max(gave, key=gave.get),
                         "side": "sell", "sol": nbc, "ts": ts})
    return legs


def cooling(mint: str) -> bool:
    la = db.last_alert(mint)
    return bool(la and time.time() - la["ts"] < TOKEN_COOLDOWN_MIN * 60)


async def evaluate(leg: dict) -> None:
    """Decide whether this leg is worth a message, then send it."""
    mint, wallet, side, sol = leg["mint"], leg["wallet"], leg["side"], leg["sol"]

    if side == "buy":
        members = db.cluster_for(mint, CLUSTER_WINDOW_MIN, CLUSTER_MIN_SOL)
        n = len(members)
        if n >= CLUSTER_MIN_WALLETS:
            prev = db.last_alert(mint)
            seen_n = prev["wallets"] if prev and prev["kind"] == "cluster" else 0
            escalate = n >= CLUSTER_ESCALATE_AT and n > seen_n
            if escalate or not cooling(mint):
                tok = await enrich.token(client, mint)
                px = await enrich.sol_price(client)
                if await alerts.send(client, alerts.cluster(members, tok, px, escalate), mint):
                    db.log_alert(mint, "cluster", n)
                return

    if wallet not in A_TIER:
        return  # B-tier is cluster-only by design
    if side == "buy" and sol < MIN_BUY_SOL:
        return
    if side == "sell" and (not ALERT_A_SELLS or sol < MIN_SELL_SOL):
        return
    if cooling(mint):
        return

    tok = await enrich.token(client, mint)
    px = await enrich.sol_price(client)
    text = alerts.single_buy(wallet, tok, sol, sol * px)
    if side == "sell":
        text = text.replace("🟢 <b>A-TIER BUY</b>", "🔴 <b>A-TIER SELL</b>").replace("bought", "sold")
    if await alerts.send(client, text, mint):
        db.log_alert(mint, side, 1)


@app.post("/helius")
async def hook(req: Request):
    if WEBHOOK_SECRET and req.headers.get("authorization") != WEBHOOK_SECRET:
        return Response(status_code=401)
    try:
        body = await req.json()
    except Exception:
        return Response(status_code=400)
    txs = body if isinstance(body, list) else [body]

    for tx in txs:
        sig = tx.get("signature")
        if not sig or not db.mark_seen(sig):
            continue
        for leg in parse(tx):
            db.record(leg["sig"], leg["wallet"], leg["mint"],
                      leg["side"], leg["sol"], leg["ts"])
            try:
                await evaluate(leg)
            except Exception as e:              # never 500 back at Helius
                print("[evaluate]", type(e).__name__, e)
    return {"ok": True, "n": len(txs)}


@app.get("/health")
async def health():
    return {"ok": True, "wallets": len(WALLETS), "a_tier": len(A_TIER)}


@app.get("/stats")
async def stats():
    return {**db.stats(24), "tracking": len(WALLETS),
            "policy": {"min_buy_sol": MIN_BUY_SOL,
                       "cluster_min_wallets": CLUSTER_MIN_WALLETS,
                       "cluster_window_min": CLUSTER_WINDOW_MIN}}
