"""Telegram command handling.

Read-only commands work for anyone in an allowed chat. Mutating commands
(/add, /remove, /tier, /set, /mute, /unmute) require an admin user id.
"""
import asyncio, html, re, time
import httpx

import config, store, db
from config import CHAT_IDS, ADMIN_IDS, TELEGRAM_TOKEN, short

B58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
API = "https://api.telegram.org/bot{}/{}"

HELP = """<b>RayTrack</b> — tracked-wallet alerts

<b>Info</b>
/status — what's tracked, 24h activity, mute state
/list [a|b] — tracked wallets
/top [n] — best tracked wallets by realized PnL
/wallet &lt;address&gt; — stats for a tracked wallet
/check &lt;address&gt; — grade any wallet live from chain
/settings — current alert thresholds
/id — this chat's id

<b>Manage</b> (admins)
/add &lt;address&gt; [A|B] — track a wallet
/remove &lt;address&gt; — stop tracking
/tier &lt;address&gt; &lt;A|B&gt; — change tier
/set &lt;key&gt; &lt;value&gt; — tune a threshold
/mute [minutes] — pause alerts (default 60)
/unmute — resume

<b>Policy</b>
A-tier buys alert individually above the size floor.
B-tier is silent alone and surfaces only in a conviction cluster
(2+ wallets buying one token inside the window).

<b>What the numbers mean</b>
<b>profit</b> — realised SOL, buys vs sells on positions already closed
<b>wins</b> — share of completed trades that made money
<b>trades</b> — completed round trips (bought, then sold out)
Open positions are excluded, so a wallet still holding a winner reads low."""


async def tg(client: httpx.AsyncClient, method: str, **payload):
    try:
        r = await client.post(API.format(TELEGRAM_TOKEN, method), json=payload, timeout=20)
        return r.json()
    except Exception as e:
        print("[tg]", method, type(e).__name__, e)
        return {"ok": False}


async def reply(client, chat_id, text, reply_to=None):
    p = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
         "disable_web_page_preview": True}
    if reply_to:
        p["reply_to_message_id"] = reply_to
    return await tg(client, "sendMessage", **p)


async def sync_webhook(client: httpx.AsyncClient) -> str:
    """Push the current address list to Helius so new wallets actually stream."""
    if not (config.HELIUS_KEY and config.PUBLIC_URL):
        return "webhook not synced (PUBLIC_URL unset)"
    url = f"{config.PUBLIC_URL}/helius"
    addrs = sorted(store.all())
    base = f"https://api.helius.xyz/v0/webhooks?api-key={config.HELIUS_KEY}"
    try:
        cur = (await client.get(base, timeout=40)).json()
        mine = next((w for w in cur if w.get("webhookURL") == url), None)
        body = {"webhookURL": url, "transactionTypes": ["SWAP"],
                "accountAddresses": addrs, "webhookType": "enhanced"}
        if config.WEBHOOK_SECRET:
            body["authHeader"] = config.WEBHOOK_SECRET
        if mine:
            r = await client.put(
                f"https://api.helius.xyz/v0/webhooks/{mine['webhookID']}"
                f"?api-key={config.HELIUS_KEY}", json=body, timeout=40)
        else:
            r = await client.post(base, json=body, timeout=40)
        return f"webhook synced ({len(addrs)} addresses)" if r.status_code < 300 \
            else f"webhook sync failed: {r.status_code}"
    except Exception as e:
        return f"webhook sync error: {type(e).__name__}"


def _is_admin(uid: int) -> bool:
    return not ADMIN_IDS or uid in ADMIN_IDS


PAGE = 12          # full addresses are long; keep under Telegram's 4096 cap


def _fmt_w(n: int, a: str, w: dict, show_tier: bool = True) -> str:
    """Numbered entry: stats first, then the address alone so it copies clean."""
    import alerts
    parts = []
    if show_tier:
        parts.append(f"{w.get('tier', '?')}-tier")
    st = alerts.stats_line(w)
    if st:
        parts.append(st)
    return f"<b>{n}.</b> {' · '.join(parts)}\n<code>{a}</code>"


def _page_args(args: list[str]) -> tuple[str | None, int]:
    """Accepts '/list', '/list a', '/list 2', '/list a 2' in any order."""
    tier, page = None, 1
    for x in args:
        if x.upper() in ("A", "B"):
            tier = x.upper()
        elif x.isdigit():
            page = max(1, int(x))
    return tier, page


def _paged(rows: list, page: int, label: str, cmd: str,
           show_tier: bool = True) -> str:
    total = len(rows)
    pages = max(1, (total + PAGE - 1) // PAGE)
    page = min(page, pages)
    lo = (page - 1) * PAGE
    chunk = rows[lo:lo + PAGE]
    head = f"<b>{label}</b> — {total} wallet(s)"
    if pages > 1:
        head += f"   ·   page {page}/{pages}"
    body = "\n\n".join(_fmt_w(lo + i + 1, a, w, show_tier)
                       for i, (a, w) in enumerate(chunk))
    foot = ""
    if page < pages:
        foot = f"\n\nnext: <code>{cmd} {page + 1}</code>"
    return f"{head}\n\n{body}{foot}"


async def handle(client: httpx.AsyncClient, msg: dict) -> None:
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    uid = (msg.get("from") or {}).get("id")
    text = (msg.get("text") or msg.get("caption") or "").strip()
    mid = msg.get("message_id")
    if not chat_id or not text.startswith("/"):
        return

    parts = text.split()
    cmd = parts[0].lstrip("/").split("@")[0].lower()
    args = parts[1:]

    # /id works anywhere -- it's how you discover a chat id in the first place.
    if cmd == "id":
        await reply(client, chat_id,
                    f"chat id: <code>{chat_id}</code> ({chat.get('type')})\n"
                    f"your user id: <code>{uid}</code>", mid)
        return

    if CHAT_IDS and chat_id not in CHAT_IDS and uid not in ADMIN_IDS:
        return  # ignore chats we don't serve

    if cmd in ("start", "help"):
        await reply(client, chat_id, HELP, mid)

    elif cmd in ("status", "stats"):
        a, b = store.counts()
        s = db.stats(24)
        m = store.muted()
        lines = [f"<b>Tracking {a + b}</b> — {a} A-tier · {b} B-tier", "",
                 f"last 24h: {s['events']} swaps seen · {s['alerts']} alerts sent",
                 f"alerts: {'🔇 muted ' + str(m) + 'm' if m else '🔔 live'}",
                 f"min buy: {config.MIN_BUY_SOL} SOL · "
                 f"cluster: {config.CLUSTER_MIN_WALLETS}+ in {config.CLUSTER_WINDOW_MIN}m",
                 f"routing to {len(CHAT_IDS)} chat(s)"]
        if not ADMIN_IDS:
            lines += ["", "⚠️ TELEGRAM_ADMIN_IDS unset — anyone here can edit the list"]
        await reply(client, chat_id, "\n".join(lines), mid)

    elif cmd == "list":
        tier, page = _page_args(args)
        rows = [(a, w) for a, w in store.all().items()
                if not tier or w.get("tier") == tier]
        rows.sort(key=lambda kv: (kv[1].get("tier", "Z"),
                                  -(kv[1].get("realized_sol_pnl") or 0)))
        if not rows:
            await reply(client, chat_id, "nothing tracked", mid); return
        label = f"{tier}-tier wallets" if tier else "Tracked wallets"
        await reply(client, chat_id,
                    _paged(rows, page, label,
                           f"/list {tier.lower()}" if tier else "/list",
                           show_tier=not tier), mid)

    elif cmd == "top":
        tier, page = _page_args(args)
        rows = [(a, w) for a, w in store.all().items()
                if not tier or w.get("tier") == tier]
        rows.sort(key=lambda kv: -(kv[1].get("realized_sol_pnl") or 0))
        label = "Most profitable" + (f" · {tier}-tier" if tier else "")
        await reply(client, chat_id,
                    _paged(rows, page, label,
                           f"/top {tier.lower()}" if tier else "/top",
                           show_tier=not tier), mid)

    elif cmd == "wallet":
        if not args:
            await reply(client, chat_id, "usage: /wallet &lt;address&gt;", mid); return
        w = store.get(args[0])
        if not w:
            await reply(client, chat_id, "not tracked — try /check to grade it live", mid)
            return
        lines = [f"<b>{w.get('tier', '?')}-TIER WALLET</b>", "",
                 f"<code>{args[0]}</code>", "",
                 f"Profit      <b>{(w.get('realized_sol_pnl') or 0):+,.2f} SOL</b>",
                 f"Win rate    {w.get('real_win_rate')}%",
                 f"Trades      {w.get('closed_positions')} completed",
                 f"Activity    {w.get('swaps_per_day')} swaps/day",
                 f"Holding     {w.get('sol_balance')} SOL",
                 f"Airdrops    {(w.get('airdrop_share') or 0) * 100:.0f}% of sales"]
        await reply(client, chat_id, "\n".join(lines), mid)

    elif cmd == "check":
        if not args or not B58.match(args[0]):
            await reply(client, chat_id, "usage: /check &lt;solana address&gt;", mid); return
        await reply(client, chat_id, f"grading <code>{short(args[0], 5)}</code> from chain…", mid)
        try:
            res = await asyncio.to_thread(_grade, args[0])
        except Exception as e:
            await reply(client, chat_id, f"check failed: {type(e).__name__}", mid); return
        await reply(client, chat_id, res, mid)

    elif cmd == "settings":
        cur = store.current_settings()
        await reply(client, chat_id, "<b>Thresholds</b>\n\n" +
                    "\n".join(f"<code>{k}</code> = {v}" for k, v in cur.items()) +
                    "\n\nchange with /set &lt;key&gt; &lt;value&gt;", mid)

    # ---- mutating ---------------------------------------------------------
    elif cmd in ("add", "remove", "tier", "set", "mute", "unmute"):
        if not _is_admin(uid):
            await reply(client, chat_id, "not authorised", mid); return

        if cmd == "add":
            if not args or not B58.match(args[0]):
                await reply(client, chat_id, "usage: /add &lt;address&gt; [A|B]", mid); return
            tier = args[1].upper() if len(args) > 1 and args[1].upper() in ("A", "B") else "B"
            ok, why = store.add(args[0], tier)
            note = await sync_webhook(client) if ok else ""
            await reply(client, chat_id,
                        f"{'✅' if ok else '⚠️'} <code>{short(args[0], 5)}</code> {why}"
                        + (f"\n{note}" if note else ""), mid)

        elif cmd == "remove":
            if not args:
                await reply(client, chat_id, "usage: /remove &lt;address&gt;", mid); return
            ok, why = store.remove(args[0])
            note = await sync_webhook(client) if ok else ""
            await reply(client, chat_id,
                        f"{'✅' if ok else '⚠️'} <code>{short(args[0], 5)}</code> {why}"
                        + (f"\n{note}" if note else ""), mid)

        elif cmd == "tier":
            if len(args) < 2 or args[1].upper() not in ("A", "B"):
                await reply(client, chat_id, "usage: /tier &lt;address&gt; &lt;A|B&gt;", mid); return
            ok, why = store.set_tier(args[0], args[1])
            await reply(client, chat_id,
                        f"{'✅' if ok else '⚠️'} <code>{short(args[0], 5)}</code> {why}", mid)

        elif cmd == "set":
            if len(args) < 2:
                await reply(client, chat_id, "usage: /set &lt;key&gt; &lt;value&gt;", mid); return
            ok, why = store.set_setting(args[0], args[1])
            await reply(client, chat_id, f"{'✅' if ok else '⚠️'} {why}", mid)

        elif cmd == "mute":
            n = int(args[0]) if args and args[0].isdigit() else 60
            store.mute(n)
            await reply(client, chat_id, f"🔇 muted for {n} minutes", mid)

        elif cmd == "unmute":
            store.unmute()
            await reply(client, chat_id, "🔔 alerts resumed", mid)


def _grade(address: str) -> str:
    """Blocking on-chain grade for /check. Runs in a worker thread."""
    import rescore
    with httpx.Client(headers=rescore.UA, timeout=90) as c:
        txs = rescore.history(c, address)
        pusd, sol = rescore.value(c, address)
        e = rescore.score(address, txs, pusd, sol)
    grade = e.get("grade", "?")
    icon = {"A-PRIME": "🟢", "B-SOLID": "🔵"}.get(grade, "🔴")
    lines = [f"{icon} <b>{grade}</b> — <code>{short(address, 5)}</code>",
             f"<i>{e.get('reason', '')}</i>", ""]
    if e.get("swaps") is not None:
        lines += [f"realized {e['realized_sol_pnl']:+.2f} SOL over {e['swaps']} swaps",
                  f"win rate {e.get('real_win_rate')}% · {e.get('closed_positions')} closed",
                  f"airdrop share {e.get('airdrop_share')} · "
                  f"{e.get('swaps_per_day')} swaps/day",
                  f"last active {e.get('days_since_last')}d ago · "
                  f"{(e.get('sol_balance') or 0):.2f} SOL held"]
    if grade in ("A-PRIME", "B-SOLID") and address not in store.all():
        lines += ["", f"track it: <code>/add {address} {grade[0]}</code>"]
    return "\n".join(lines)
