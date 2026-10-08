"""Phooka Wallets on Discord — the entry point.

Two things run in one process and one event loop:

  the gateway     discord.py, holding the connection Discord talks down
  the web app     FastAPI, holding the URL Helius talks down

Both are needed. Discord does not use webhooks for bots, but the wallet tracking
does: Helius pushes every swap by a tracked wallet to /helius, and that endpoint
has to be publicly reachable whichever chat platform the alerts come out on.

The alerting itself is not reimplemented. app.py owns parse, evaluate and the
follow-up worker; this module points them at Discord by swapping the two
functions that touch a chat -- commands.tg and alerts.send -- before anything
starts. Everything downstream keeps calling sendMessage and never learns.

    python discord_app.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from contextlib import asynccontextmanager

import httpx
import uvicorn
from fastapi import FastAPI, Request, Response

import alerts
import app as core
import commands
import config
import db
import store
from config import WEBHOOK_SECRET
from dcord import alerts as dalerts
from dcord import api as dapi
from dcord import bot as dbot

PORT = int(os.getenv("PORT", "8080"))


def wire() -> None:
    """Point the shared code at Discord.

    Two names, and only two. commands.tg is every message the router and the
    scanner send; alerts.send is the tracked-wallet broadcast. Both are looked
    up on the module at call time rather than bound at import, so replacing them
    here reaches every caller -- including audit/command.py, which is handed
    commands.tg as an argument.
    """
    commands.tg = dapi.tg
    alerts.send = dalerts.send


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    store.load_settings()
    wire()

    # The same client the Telegram app builds, for the same reasons: connection
    # retries, and a keep-alive short enough that the pool cannot hand out a
    # socket the far end has already closed.
    core.client = httpx.AsyncClient(
        timeout=httpx.Timeout(20.0, connect=8.0),
        transport=httpx.AsyncHTTPTransport(retries=2),
        limits=httpx.Limits(max_keepalive_connections=10, keepalive_expiry=15.0),
    )

    a, b = store.counts()
    print(f"[boot] tracking {a + b} wallets ({a} A / {b} B), "
          f"min_buy={config.MIN_BUY_SOL} SOL, "
          f"confluence>={config.CLUSTER_MIN_WALLETS} in "
          f"{config.CONFLUENCE_WINDOW_MIN}m, "
          f"follow-up {config.FOLLOWUP_MIN}m, "
          f"routing to {len(config.CHAT_IDS)} channel(s)")

    bot, gateway = await dbot.start(config.DISCORD_TOKEN, core.client)
    tasks = [gateway, asyncio.create_task(core.followup_worker())]

    # A fresh deployment has its own PUBLIC_URL and therefore no webhook at
    # Helius yet, so nothing would ever stream. Registering on boot means the
    # first thing this process does is make itself reachable.
    tasks.append(asyncio.create_task(_register_webhook()))
    # Close out any scan the previous process died holding, so a frozen progress
    # bar from a crash or a hard redeploy does not sit there forever.
    tasks.append(asyncio.create_task(_recover_scans()))

    try:
        yield
    finally:
        try:
            from audit.command import abort_inflight
            await asyncio.wait_for(abort_inflight("the bot restarted"), timeout=5)
        except Exception:
            pass
        for t in tasks:
            t.cancel()
        if not bot.is_closed():
            await bot.close()
        await core.client.aclose()


async def _register_webhook() -> None:
    await asyncio.sleep(2)          # let the wallet store settle first
    try:
        print("[boot]", await commands.sync_webhook(core.client))
    except Exception as e:
        print("[boot] webhook sync failed:", type(e).__name__, e)


async def _recover_scans() -> None:
    await asyncio.sleep(5)          # the gateway has to be up to send anything
    try:
        from audit.command import recover_interrupted
        n = await recover_interrupted(core.client, dapi.tg)
        if n:
            print(f"[boot] closed {n} scan(s) interrupted by the last shutdown")
    except Exception as e:
        print("[boot] scan recovery failed:", type(e).__name__, e)


app = FastAPI(lifespan=lifespan)


@app.post("/helius")
async def helius(req: Request):
    """The same receiver the Telegram bot uses, unchanged.

    Delegating rather than copying: parse, evaluate, the cluster logic and the
    watch pass all live in app.py, and a second copy of them here is a second
    copy to keep correct.
    """
    if WEBHOOK_SECRET and req.headers.get("authorization") != WEBHOOK_SECRET:
        return Response(status_code=401)
    return await core.hook(req)


@app.get("/health")
async def health():
    """Liveness plus a config audit — booleans only, never values."""
    a, b = store.counts()
    cfg = {
        "helius_key":    bool(config.HELIUS_KEY),
        "discord_token": bool(config.DISCORD_TOKEN),
        "channel_ids":   len(config.CHAT_IDS),
        "admin_ids":     len(config.ADMIN_IDS),
        "guild_ids":     len(config.GUILD_IDS),
        "public_url":    config.PUBLIC_URL or None,
        "helius_auth":   bool(WEBHOOK_SECRET),
        "prefix":        config.DISCORD_PREFIX,
        "data_dir":      str(config.DATA_DIR),
        "data_dir_writable": os.access(config.DATA_DIR, os.W_OK),
        "persistent":    config.storage_is_persistent(),
    }
    missing = [k for k, v in (("HELIUS_API_KEY", cfg["helius_key"]),
                              ("DISCORD_BOT_TOKEN", cfg["discord_token"]),
                              ("DISCORD_CHANNEL_IDS", cfg["channel_ids"]),
                              ("DISCORD_ADMIN_IDS", cfg["admin_ids"]),
                              ("PUBLIC_URL", cfg["public_url"]),
                              ("WEBHOOK_AUTH", cfg["helius_auth"])) if not v]
    if not cfg["persistent"]:
        missing.append("DATA_DIR (edits lost on redeploy)")
    return {"ok": not missing, "platform": "discord", "wallets": a + b,
            "a_tier": a, "b_tier": b, "muted_min": store.muted(),
            "pending_followups": db.pending_followups(),
            "config": cfg, "missing": missing}


@app.get("/stats")
async def stats():
    a, b = store.counts()
    return {**db.stats(24), "tracking": a + b,
            "pending_followups": db.pending_followups(),
            "policy": store.current_settings()}


def main() -> int:
    if not config.IS_DISCORD:
        print("PLATFORM is not 'discord'. Set PLATFORM=discord (or set "
              "DISCORD_BOT_TOKEN and leave TELEGRAM_BOT_TOKEN unset) so the "
              "channel ids and admin ids are read from the Discord variables.",
              file=sys.stderr)
        return 2
    if not config.DISCORD_TOKEN:
        print("DISCORD_BOT_TOKEN missing.", file=sys.stderr)
        return 2
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
