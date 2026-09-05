"""One command that says which parts are working and which are not.

Every failure this bot has had in practice was silent: a webhook that was never
registered, an API key whose account had no webhook on it, a price lookup that
returned nothing and a card that quietly left the number out. The process stayed
up and /health stayed green through all of them.

So this does not ask whether the code loads. It asks the things the code depends
on whether they are answering, right now, and prints what they said. Everything
runs concurrently with its own timeout, because a diagnostic that hangs on the
broken dependency is the one thing worse than no diagnostic.
"""
import asyncio
import os
import time

import config

def _ago(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, int(seconds // 60))}m"
    if seconds < 86400:
        return f"{int(seconds // 3600)}h"
    return f"{int(seconds // 86400)}d"


OK, WARN, BAD = "✅", "⚠️", "❌"

# A token that exists and trades, for probes that need a real one.
PROBE_MINT = "Ce2gx9KGXJ6C9Mp5b5x1sn9Mg87JwEbrQby4Zqo3pump"


async def _timed(name: str, coro, limit: float = 10.0) -> tuple[str, str, str]:
    """(icon, name, detail). Never raises: a check that throws is a result."""
    started = time.monotonic()
    try:
        icon, detail = await asyncio.wait_for(coro, timeout=limit)
    except asyncio.TimeoutError:
        return BAD, name, f"no answer in {limit:.0f}s"
    except Exception as e:
        return BAD, name, f"{type(e).__name__}: {e}"
    return icon, name, f"{detail} · {(time.monotonic() - started) * 1000:.0f}ms"


async def _telegram(client, tg) -> tuple[str, str]:
    me = await tg(client, "getMe")
    who = ((me or {}).get("result") or {}).get("username")
    info = ((await tg(client, "getWebhookInfo")) or {}).get("result") or {}
    url, err = info.get("url"), info.get("last_error_message")
    if not url:
        return BAD, f"@{who} has NO webhook — it receives nothing"
    if config.PUBLIC_URL and not url.startswith(config.PUBLIC_URL):
        return WARN, f"@{who} points at {url}, not {config.PUBLIC_URL}"
    pending = info.get("pending_update_count") or 0
    detail = f"@{who}, {pending} pending"
    # Telegram keeps the last delivery error for as long as it likes. Every
    # deploy produces one -- the container is briefly not there -- so an old
    # error with nothing pending is a record of a restart, not a fault.
    age = time.time() - (info.get("last_error_date") or 0)
    if err and (pending or age < 900):
        return WARN, f"{detail}, last error: {err}"
    if err:
        return OK, f"{detail} · last error {_ago(age)} ago, nothing pending since"
    return OK, detail


async def _helius_rpc(client) -> tuple[str, str]:
    from audit.helius import Helius
    from audit.solana import SolanaAdapter
    key = os.getenv("HELIUS_API_KEY", "")
    if not key:
        return BAD, "HELIUS_API_KEY is unset"
    async with Helius(key) as h:
        tok = await SolanaAdapter(h).get_token(PROBE_MINT)
    # Named as a probe. "priced neet" reads like a typo rather than like the
    # ticker of the test token it is.
    return ((OK, f"answered (probe token {tok.get('symbol')})") if tok.get("symbol")
            else (WARN, "answered with no metadata"))


async def _helius_webhook(client) -> tuple[str, str]:
    key = os.getenv("HELIUS_API_KEY", "")
    if not (key and config.PUBLIC_URL):
        return WARN, "cannot check: key or PUBLIC_URL unset"
    r = await client.get(f"https://api.helius.xyz/v0/webhooks?api-key={key}", timeout=20)
    if r.status_code != 200:
        return BAD, f"Helius refused the list ({r.status_code})"
    mine = [w for w in (r.json() or [])
            if (w.get("webhookURL") or "").startswith(config.PUBLIC_URL)]
    if not mine:
        return BAD, "no webhook on this account — alerts cannot arrive"

    # Read the single webhook, not the entry from the list. The list view omits
    # accountAddresses entirely, so counting them there reports every healthy
    # webhook as empty -- which it did, and which sent me off rebuilding a
    # webhook that had all 84 addresses on it the whole time.
    wid = mine[0].get("webhookID")
    one = await client.get(f"https://api.helius.xyz/v0/webhooks/{wid}?api-key={key}",
                           timeout=20)
    if one.status_code != 200:
        return WARN, f"exists, but could not be read ({one.status_code})"
    n = len((one.json() or {}).get("accountAddresses") or [])
    return (OK, f"{n} addresses registered") if n else (BAD, "registered but EMPTY — "
                                                            "no alert can arrive")


async def _dexscreener(client) -> tuple[str, str]:
    """Red only when nothing can price a token.

    A 429 here is a rate limit on a free index shared with everyone else on
    this address, and Jupiter answers the same question -- so it is a degraded
    source, not a broken bot. Reporting it as broken sent somebody looking for
    a fault that was not there.
    """
    r = await client.get(
        f"https://api.dexscreener.com/latest/dex/tokens/{PROBE_MINT}", timeout=10)
    if r.status_code == 429:
        from audit.market import health
        return WARN, ("rate-limited — Jupiter is covering it · " + health())
    if r.status_code != 200:
        return BAD, f"HTTP {r.status_code}"
    pairs = (r.json() or {}).get("pairs") or []
    return (OK, f"{len(pairs)} pairs") if pairs else (WARN, "answered with no pairs")


async def _jupiter(client) -> tuple[str, str]:
    r = await client.get("https://lite-api.jup.ag/tokens/v2/search",
                         params={"query": PROBE_MINT}, timeout=10)
    if r.status_code != 200:
        return BAD, f"HTTP {r.status_code}"
    d = r.json()
    t = (d[0] if isinstance(d, list) and d else d) or {}
    return (OK, "pricing") if t.get("usdPrice") else (WARN, "answered with no price")


async def _gmgn(client) -> tuple[str, str]:
    from audit import gmgn as g
    if not g.configured():
        return WARN, "no key — records and KOL flags are skipped"
    recs, err = await g.wallet_records(
        client, ["CP5PiAYxyxBvabpKg5HY8aFWeRNny5aUDQteMpRcSTXW"])
    if recs:
        return OK, "records coming back"
    return (WARN if err in ("rate-limited", "no record") else BAD), str(err)


def _storage() -> tuple[str, str]:
    import access
    writable = os.access(config.DATA_DIR, os.W_OK)
    persistent = config.storage_is_persistent()
    files = [f for f in ("access.json", "watches.json", "trackprefs.json",
                         "quota.json", "version.json")
             if (config.DATA_DIR / f).exists()]
    if not writable:
        return BAD, f"{config.DATA_DIR} is not writable"
    if not persistent:
        return WARN, ("not a mounted volume — codes, watches and settings "
                      "reset on every deploy")
    return OK, f"volume ok, {len(files)} state file(s), {len(access.chats())} chat(s) unlocked"


def _commands() -> tuple[str, str]:
    """Every command in the slash menu still has somewhere to go."""
    import re
    import setup_telegram as st
    src = open(os.path.join(os.path.dirname(__file__), "commands.py"),
               encoding="utf-8").read()
    routed = set()
    for m in re.finditer(r"cmd (?:==|in) \(?([^:\)]*)\)?:", src):
        routed |= set(re.findall(r'"(\w+)"', m.group(1)))
    routed |= {"watch"}
    orphans = [n for n, _ in st.COMMANDS if n not in routed]
    if orphans:
        return BAD, "in the menu but not routed: " + ", ".join("/" + o for o in orphans)
    return OK, f"{len(st.COMMANDS)} commands, all routed"


def _group_reach(chat_id) -> tuple[str, str]:
    """Whether a plain /command in this room reaches the bot at all.

    Worth its own row because the failure is invisible: the command is never
    delivered, so nothing answers and nothing is logged, and it looks like the
    bot ignored you.
    """
    if chat_id >= 0:
        return OK, "direct chat — every message reaches me"
    if config.BOT_READS_ALL:
        return OK, "privacy off — plain /commands reach me"
    me = config.BOT_USERNAME or "thisbot"
    return WARN, (f"privacy on — plain /commands do NOT reach me here. Use "
                  f"/command@{me}, make me an admin, or turn privacy off in "
                  "BotFather")


def _this_chat(chat_id) -> tuple[str, str]:
    import access
    import alertprefs
    import quota
    import trackprefs
    from audit import watch
    if not access.is_allowed(chat_id):
        return WARN, "this chat is locked"
    bits = ["unlocked"]
    bits.append("set up" if access.has_agreed(chat_id) else "SETUP NOT FINISHED")
    bits.append("alerts on" if trackprefs.wants_alerts(chat_id) else "alerts off")
    if alertprefs.is_paused(chat_id):
        bits.append("paused")
    left = quota.remaining(chat_id, "scan")
    bits.append("no daily cap" if left is None else f"{left} scans left today")
    w = len(watch.watching(chat_id))
    bits.append(f"{w} token{'' if w == 1 else 's'} watched")
    return OK, " · ".join(bits)


async def run(client, tg, chat_id) -> str:
    """The whole check, concurrently."""
    started = time.monotonic()
    live = await asyncio.gather(
        _timed("Telegram", _telegram(client, tg)),
        _timed("Helius RPC", _helius_rpc(client), 20),
        _timed("Helius webhook", _helius_webhook(client), 25),
        _timed("DexScreener", _dexscreener(client)),
        _timed("Jupiter", _jupiter(client)),
        _timed("GMGN", _gmgn(client), 25),
    )
    rows = list(live)
    for name, check in (("Storage", _storage), ("Commands", _commands)):
        try:
            icon, detail = check()
        except Exception as e:
            icon, detail = BAD, f"{type(e).__name__}: {e}"
        rows.append((icon, name, detail))
    for name, check in (("Group reach", _group_reach), ("This chat", _this_chat)):
        try:
            icon, detail = check(chat_id)
        except Exception as e:
            icon, detail = BAD, f"{type(e).__name__}: {e}"
        rows.append((icon, name, detail))

    bad = sum(1 for r in rows if r[0] == BAD)
    warn = sum(1 for r in rows if r[0] == WARN)
    head = ("✅ <b>Everything is answering</b>" if not bad and not warn else
            f"❌ <b>{bad} broken</b>" + (f", {warn} to look at" if warn else "")
            if bad else f"⚠️ <b>{warn} to look at</b>")

    L = [head, ""]
    for icon, name, detail in rows:
        L.append(f"{icon} <b>{name}</b> — {detail}")
    L += ["", f"<i>Checked in {time.monotonic() - started:.1f}s. Anything red or "
              "amber above is worth sending back verbatim.</i>"]
    return "\n".join(L)[:4096]


def state_card() -> str:
    """The three switches that can silence the bot, and what is running.

    /health is a URL, and typing it into the chat got silence -- which is a
    fair thing to try when the bot has stopped answering, and a poor thing to
    be met with. This is that page, as a message.

    Nothing here touches the network: it reports state this process already
    holds, instantly. /selftest is the one that goes and asks.
    """
    import access
    import changelog
    import store

    a, b = store.counts()
    lock = access.lockdown_on()
    reads = bool(getattr(config, "BOT_READS_ALL", False))
    me = config.BOT_USERNAME or "thisbot"

    L = [f"🩺 <b>STATE</b> · <code>{changelog.RELEASES[0]['version']}</code>", ""]

    L.append(f"{BAD if lock else OK} <b>Lockdown</b> — "
             + ("<b>ON</b>: only the home rooms answer. <code>/lockdown off</code>"
                if lock else "off, every unlocked chat answers"))
    L.append(f"{OK if reads else WARN} <b>Group reach</b> — "
             + ("privacy off: plain /commands reach me anywhere" if reads else
                f"privacy ON: in groups I only get <code>/cmd@{me}</code> "
                "unless I am an admin there"))
    L.append(f"{OK if config.storage_is_persistent() else BAD} <b>Storage</b> — "
             + (f"<code>{config.DATA_DIR}</code>"
                if config.storage_is_persistent()
                else "NOT persistent — everything is lost on redeploy"))
    L += ["",
          f"👥 <b>{len(access.chats())}</b> chats · <b>{a + b}</b> tracked wallets",
          f"🔑 Helius {'set' if config.HELIUS_KEY else 'MISSING'} · "
          f"{len(config.ADMIN_IDS)} admin · {len(config.CHAT_IDS)} home room"
          + ("s" if len(config.CHAT_IDS) != 1 else "")]

    missing = [n for n, v in (("HELIUS_API_KEY", config.HELIUS_KEY),
                              ("TELEGRAM_BOT_TOKEN", config.TELEGRAM_TOKEN),
                              ("PUBLIC_URL", config.PUBLIC_URL),
                              ("TELEGRAM_CHAT_IDS", config.CHAT_IDS),
                              ("TELEGRAM_ADMIN_IDS", config.ADMIN_IDS)) if not v]
    if missing:
        L += ["", f"{BAD} <b>Not configured:</b> " +
              ", ".join(f"<code>{n}</code>" for n in missing)]

    L += ["", "<i>State only, read from memory. </i><code>/selftest</code>"
          "<i> goes and asks every dependency whether it is answering.</i>"]
    return '\n'.join(L)
