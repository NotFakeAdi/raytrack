"""RayTrack — Helius webhook receiver -> Telegram alerts.

Policy (set in config / env):
  A-tier  : every buy >= MIN_BUY_SOL fires immediately.
  B-tier  : silent alone; surfaces only inside a conviction cluster.
  Cluster : CLUSTER_MIN_WALLETS distinct wallets buying one mint inside
            CLUSTER_WINDOW_MIN, re-alerting once at CLUSTER_ESCALATE_AT.
"""
import os, time, httpx
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Response

import config, db, alerts, enrich, store, commands
from config import QUOTE_MINTS, WEBHOOK_SECRET, TG_SECRET, CHAT_IDS, short

client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    global client
    db.init()
    store.load_settings()
    client = httpx.AsyncClient()
    a, b = store.counts()
    print(f"[boot] tracking {a + b} wallets ({a} A / {b} B), "
          f"min_buy={config.MIN_BUY_SOL} SOL, "
          f"cluster>={config.CLUSTER_MIN_WALLETS} in {config.CLUSTER_WINDOW_MIN}m, "
          f"routing to {len(CHAT_IDS)} chat(s)")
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

    tracked = store.all()
    involved = {a["account"] for a in acct if a.get("account") in tracked}
    for t in xfers:
        for k in ("fromUserAccount", "toUserAccount"):
            if t.get(k) in tracked:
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
    return bool(la and time.time() - la["ts"] < config.TOKEN_COOLDOWN_MIN * 60)


async def evaluate(leg: dict) -> None:
    """Decide whether this leg is worth a message, then send it."""
    mint, wallet, side, sol = leg["mint"], leg["wallet"], leg["side"], leg["sol"]

    if side == "buy":
        members = db.cluster_for(mint, config.CLUSTER_WINDOW_MIN, config.CLUSTER_MIN_SOL)
        n = len(members)
        if n >= config.CLUSTER_MIN_WALLETS:
            prev = db.last_alert(mint)
            seen_n = prev["wallets"] if prev and prev["kind"] == "cluster" else 0
            escalate = n >= config.CLUSTER_ESCALATE_AT and n > seen_n
            if escalate or not cooling(mint):
                tok = await enrich.token(client, mint)
                px = await enrich.sol_price(client)
                if await alerts.send(client, alerts.cluster(members, tok, px, escalate), mint):
                    db.log_alert(mint, "cluster", n)
                return

    w = store.get(wallet) or {}
    if w.get("tier") != "A":
        return  # B-tier is cluster-only by design
    if side == "buy" and sol < config.MIN_BUY_SOL:
        return
    if side == "sell" and (not config.ALERT_A_SELLS or sol < config.MIN_SELL_SOL):
        return
    if cooling(mint):
        return

    tok = await enrich.token(client, mint)
    px = await enrich.sol_price(client)
    text = (alerts.single_sell(wallet, tok, sol, sol * px) if side == "sell"
            else alerts.single_buy(wallet, tok, sol, sol * px))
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


@app.post("/telegram")
async def telegram(req: Request):
    if TG_SECRET and req.headers.get("x-telegram-bot-api-secret-token") != TG_SECRET:
        return Response(status_code=401)
    try:
        upd = await req.json()
    except Exception:
        return Response(status_code=400)
    try:
        if cq := upd.get("callback_query"):
            await commands.handle_callback(client, cq)
        elif msg := (upd.get("message") or upd.get("edited_message")):
            await commands.handle(client, msg)
    except Exception as e:                # a bad update must never 500 Telegram
        print("[telegram]", type(e).__name__, e)
    return {"ok": True}


@app.get("/health")
async def health():
    """Liveness plus a config audit -- booleans only, never values."""
    a, b = store.counts()
    cfg = {
        "helius_key":      bool(config.HELIUS_KEY),
        "telegram_token":  bool(config.TELEGRAM_TOKEN),
        "chat_ids":        len(CHAT_IDS),
        "admin_ids":       len(config.ADMIN_IDS),
        "public_url":      config.PUBLIC_URL or None,
        "helius_auth":     bool(WEBHOOK_SECRET),
        "telegram_secret": bool(TG_SECRET),
        "data_dir":        str(config.DATA_DIR),
        "data_dir_writable": os.access(config.DATA_DIR, os.W_OK),
        "persistent":      str(config.DATA_DIR) not in (".", str(config.ROOT)),
    }
    missing = [k for k, v in (("HELIUS_API_KEY", cfg["helius_key"]),
                              ("TELEGRAM_BOT_TOKEN", cfg["telegram_token"]),
                              ("TELEGRAM_CHAT_IDS", cfg["chat_ids"]),
                              ("TELEGRAM_ADMIN_IDS", cfg["admin_ids"]),
                              ("PUBLIC_URL", cfg["public_url"]),
                              ("WEBHOOK_AUTH", cfg["helius_auth"]),
                              ("TELEGRAM_WEBHOOK_SECRET", cfg["telegram_secret"])) if not v]
    if not cfg["persistent"]:
        missing.append("DATA_DIR (edits lost on redeploy)")
    return {"ok": not missing, "wallets": a + b, "a_tier": a, "b_tier": b,
            "muted_min": store.muted(), "config": cfg, "missing": missing}


@app.get("/stats")
async def stats():
    a, b = store.counts()
    return {**db.stats(24), "tracking": a + b,
            "policy": store.current_settings()}
