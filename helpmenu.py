"""/help: short pages, one message that swaps its own contents.

A home page naming the four jobs, a page for each, an index of every command,
and an admin page only admins are offered. Every page is sized for a phone --
two dozen lines at most -- because the old pages were read on a phone and ran
to four screens, and the middle of a four-screen help page is never read. The
detail that used to live here is on the cards themselves and on the dashboard.

The command index is built from `setup_telegram`, the list Telegram's "/" menu
is published from, so the help and the autocomplete cannot describe two
different bots. Callbacks are "h|<page>", clear of RayTrack's "p|" paging and
the audit keyboard's "a:".
"""
import html

import config
from audit.classify import DEFAULTS

# The four jobs, in the order the home page names them.
TOPICS = (("track", "📡 Tracking"), ("audit", "🔍 Auditing"),
          ("watch", "👀 Watching"), ("deploy", "🚀 Deployments"))

# Every page /help can show. "admin" renders only for an admin; anyone else
# asking for it gets home, so an old button cannot leak it.
PAGES = ("home",) + tuple(k for k, _ in TOPICS) + ("commands", "admin")


def _how_to_type() -> list[str]:
    """Discord has two ways to run a command and Telegram has one.

    Said once, on the home page, rather than rewriting every "/scan <mint>" in
    the help: on Discord both forms work and the slash form is the one the
    client autocompletes, so nothing below has to change.
    """
    if not config.IS_DISCORD:
        return []
    p = config.DISCORD_PREFIX
    return ["",
            f"<i>Type <b>/</b> for the command list, or use <b>{p}</b> — "
            f"<code>{p}scan &lt;mint&gt;</code> and <code>/scan</code> do the "
            "same thing.</i>"]


def _money(v) -> str:
    return f"${int(float(v or 0)):,}"


def _home() -> list[str]:
    return [
        "<b>Phooka Wallets — Help</b>",
        "",
        "📡 <b>Tracking</b> — your own named wallets, alerted when they trade",
        "🔍 <b>Auditing</b> — checks any token or wallet when you ask",
        "👀 <b>Watching</b> — watches one token for whale, dormant and fresh "
        "buyers",
        "🚀 <b>Deployments</b> — flags notable wallets launching new tokens",
        "",
        "<i>Tap a topic. Type / in the message box for every command.</i>",
        "<i>Chat locked? /redeem &lt;code&gt; unlocks it.</i>",
    ] + _how_to_type()


def _flag_kinds() -> str:
    """What /flag accepts, from the kinds themselves -- never a copy."""
    try:
        import flags
        return "|".join(flags.KINDS)
    except Exception:
        return "kol|bot|mm|…"


def _track() -> list[str]:
    return [
        "📡 <b>TRACKING</b> — your own list, private to you",
        "",
        "<b>/add</b> &lt;wallet&gt; &lt;name&gt; — save a named wallet",
        "<i>e.g.</i> <code>/add 7xKX…9fGh UncleWhale</code>",
        "<b>/trackedwallets</b> — your list: tracking and alerts per wallet",
        "<b>/remove</b> &lt;wallet&gt; — drop one from your list",
        "",
        "<i>Everyone starts empty. In a group each person has their own list "
        "and alerts arrive in your DM, so nobody else sees them. Nothing is "
        "sent until you switch alerts on, and nothing earlier is replayed.</i>",
        "",
        "<b>/wallet</b> &lt;address&gt; — one wallet's stats",
        "<b>/settings</b> · <b>/set</b> &lt;key&gt; &lt;value&gt; — this chat's "
        "thresholds",
        "",
        "<b>Flags</b>",
        f"<b>/flag</b> &lt;address&gt; {html.escape(_flag_kinds())} — say what "
        "a wallet is",
        "<b>/unflag</b> &lt;address&gt; · <b>/flaglist</b> — take one back; "
        "see them all",
        "<i>Flag a wallet as a bot, market maker, exchange or scam and its "
        "alerts go silent.</i>",
        "",
        "<i>Profit and win rate count closed trades only, so a wallet still "
        "holding a winner reads low.</i>",
    ]


def _audit() -> list[str]:
    floor = _money(DEFAULTS["minNotableUsd"])
    return [
        "🔍 <b>AUDITING</b> — you ask, it digs",
        "",
        "<b>/price</b> &lt;ca&gt; — price, market cap, liquidity, volume and "
        "holders in about a second",
        "<b>/holders</b> &lt;ca&gt; [14h] — how many hold it, and which way "
        "that is moving",
        "<b>/scan</b> &lt;ca&gt; — who holds it, when they got in and what "
        "they have done since",
        "<b>/walletcheck</b> &lt;address&gt; — net worth, holdings, win rate, "
        "best and worst trades",
        "<b>/walletalpha</b> — the wallets you track, the tokens they are "
        "buying, and the new wallets found from winners",
        "<b>/bundle</b> · <b>/cluster</b> &lt;ca&gt; — bundle-like groups and "
        "funding clusters among the top holders; no /scan needed "
        "<i>(experimental)</i>",
        "",
        f"<i>A scan reads holders worth {floor}+ and any fresh or dormant "
        "one, with each one's entry and record. 1–3 minutes, one at a "
        "time.</i>",
        "<i>Solana, Ethereum and Base. On Ethereum and Base the sniper, "
        "bundle and insider checks do not run, and the card says so.</i>",
        "<i>20 scans and 20 wallet checks per chat per day — /status shows "
        "what is left.</i>",
    ]


def _watch() -> list[str]:
    return [
        "👀 <b>WATCHING</b> — you point, it keeps looking",
        "",
        "Paste a contract address and pick how long, or:",
        "<b>/watch</b> &lt;ca&gt; [30m|6h|3d] — alert when the right wallet "
        "buys (up to 14d)",
        "<b>/unwatch</b> &lt;ca&gt; — stop early",
        "<b>/watchlist</b> — what is on watch; set alerts per token, or "
        "Unwatch all",
        # In the WATCHING section rather than a section of its own: the
        # radar is how a token gets onto the watchlist without anybody
        # pasting it, so it belongs beside the command that shows the
        # result rather than filed under a heading nobody opens.
        "<b>/dexradar</b> — what the radar is scanning for and what it has "
        "promoted to a watch (home room only)",
        "<b>/dormantlist</b> — the dormant wallets that bought, longest "
        "asleep first",
        "<b>/dailyreport</b> — the last 24h across every token this room "
        "tracks: who came in, which kind of wallet, and what it adds up to",
        "",
        "<b>Who sets off an alert</b>",
        "<b>Dormant</b> — silent a week or more, then bought",
        "<b>Fresh</b> — days old, barely any history",
        "<b>Whale</b> — six figures across everything it holds",
        "<i>A first buy gets the full card; later buys are one-line "
        "top-ups.</i>",
        "",
        "<i>🔔 Track on an alert keeps checking afterwards — you pick the "
        "events, thresholds and how long, and nothing runs until you press "
        "Save.</i>",
        "<i>Solana, Ethereum and Base. BNB is not supported.</i>",
    ]


def _deploy() -> list[str]:
    # Built from the settings and the chain tables rather than typed out, so
    # a trigger added or a chain gaining a creation feed cannot leave this
    # page describing a system that no longer exists -- which is exactly how
    # the last version came to say every launch is seen at its pool.
    from audit import chains as _ch
    from services import deploy_explain as _ex
    from services import deploy_settings as _ds
    try:
        from services import deploy_mints as _dm
        cov = _dm.COVERAGE or {}
    except Exception:
        cov = {}
    feed = [c for c in _ch.ALL if c.can(_ch.DEPLOY_FEED)]
    at_creation = [c.name for c in feed
                   if (cov.get(c.key) or {}).get("creation") == "full"]
    at_pool = [c.name for c in feed if c.name not in at_creation]
    blind = [c.name for c in feed if not c.can(_ch.PORTFOLIO)]
    d = _ds.defaults()["thresholds"]

    L = [
        "🚀 <b>DEPLOYMENTS</b> — who just launched",
        "",
        "New launches on every chain, the wallet behind each, and whether it "
        "matters. OFF until you turn it on in this chat.",
        "",
        "<b>/deployintel</b> — turn it on; pick chains, triggers, launchpads",
        "<b>/deployerstatus</b> — is the feed live; mute a launchpad's alerts",
        "",
        "<b>Triggers</b>",
    ]
    for key, name in _ds.TRIGGERS.items():
        what = _ex.PREMISE.get(key)
        L.append(f"<b>{html.escape(name)}</b>"
                 + (f" — {html.escape(what)}" if what else ""))
    seen = []
    if at_creation:
        seen.append(f"{', '.join(at_creation)}: seen at creation.")
    if at_pool:
        seen.append(f"{', '.join(at_pool)}: seen when a pool appears.")
    L += [
        "",
        f"<b>Default floors</b> — wealth {_money(d['min_wealth'])} · "
        f"funding {_money(d['min_funding'])} · dormant "
        f"{int(d['dormant_days'])}d · signal {int(d['min_score'])}",
        "<i>Exchanges, bridges, bots, market makers and arbitrage are "
        "filtered out — stored, never deleted.</i>",
        f"<i>{html.escape(' '.join(seen))}</i>" if seen else "",
    ]
    if blind:
        L.append(f"<i>{html.escape(', '.join(blind))}: no explorer exists, "
                 "so the wallet behind a launch cannot be read.</i>")
    L.append("<i>Everything detected and dismissed, with downloads: the "
             "dashboard's Deployment intel page.</i>")
    return [line for i, line in enumerate(L) if line or L[i - 1]]


def _wrap(words: list[str], width: int = 40) -> list[str]:
    """Commands to lines a phone does not wrap. Plain text on purpose: a bare
    /command in a bot's message is a link Telegram sends when tapped."""
    out, cur = [], ""
    for w in words:
        nxt = f"{cur}  {w}" if cur else w
        if cur and len(nxt) > width:
            out.append(cur)
            nxt = w
        cur = nxt
    if cur:
        out.append(cur)
    return out


def _commands(is_admin: bool) -> list[str]:
    import setup_telegram as _st
    groups = list(_st.SECTIONS)
    if is_admin:
        groups.append(("Admin", tuple(c for c, _ in _st.ADMIN_COMMANDS)))
    L = ["📖 <b>ALL COMMANDS</b>"]
    for title, names in groups:
        L += ["", f"<b>{html.escape(title)}</b>"]
        L += _wrap([f"/{n}" for n in names])
    L += ["", "<i>Tap one to run it. Typing / shows what each does; the "
              "topics below have the detail.</i>"]
    return L


def _admin() -> list[str]:
    me = config.BOT_USERNAME or "thisbot"
    return [
        "🛠 <b>ADMIN</b> — only admins are shown this",
        "",
        "<b>/chats</b> — everyone with access, DMs and groups apart, sent to "
        "your DMs. <b>🚫 Revoke</b> asks first, then ends access; "
        "<b>⏳ Terminate</b> schedules the bot out",
        "<b>/dmuser</b> — the same list, on the DM page",
        "<b>/newcode</b> — mint an access code",
        "<b>/list</b> [a|b] · <b>/top</b> [n] — the system wallet registry "
        "(intelligence records, not anybody's tracking)",
        "<b>/lock</b> &lt;chat id&gt; — revoke a chat",
        "<b>/lockdown</b> — stop the bot everywhere but here; "
        "<code>/lockdown off</code> resumes",
        "<b>/terminatebot</b> &lt;chat&gt; &lt;5d|2h|now|cancel&gt; — "
        "schedule the bot out of a chat",
        "<b>/announce</b> [chat] — propose the what's-new note; it reaches "
        "your DMs to approve first",
        "<b>/health</b> — lockdown, group reach, storage, running release",
        "<b>/selftest</b> — probe every dependency, say what is broken",
        "<b>/usage</b> — Helius spend this month, and whether the pace lasts",
        "<b>/notifications</b> — where each kind of alert is delivered; "
        "<code>rooms</code> lists them, <code>preset</code> sets one",
        "<b>/ops</b> · <b>/qa</b> — workers and incidents; audit the "
        "dashboard and say what broke",
        "",
        # The most reported "bug", and it is not one: Telegram withholds plain
        # commands from a privacy-mode bot that is not an admin, so nothing
        # arrives, nothing answers, and nothing can be logged.
        "<b>When a command does nothing in a group</b>",
        "<i>It was never delivered: Telegram hides plain messages from a bot "
        "that is not admin there, so nothing here can answer or even notice "
        "it.</i>",
        f"Now: address it — <code>/scan@{html.escape(me)} &lt;mint&gt;</code>",
        "For good, either:",
        "• make the bot an <b>admin</b> of that group",
        "• BotFather → <code>/mybots</code> → Bot Settings → <b>Group "
        "Privacy</b> → Turn off, then remove and re-add the bot",
        "<i>Admin also brings back pasting a contract address on its own. "
        "/health → Group reach says which state you are in.</i>",
    ]


def panel(which: str, *, is_admin: bool = False) -> str:
    if which == "admin" and not is_admin:
        which = "home"
    if which == "commands":
        return "\n".join(_commands(is_admin))
    build = {"track": _track, "audit": _audit, "watch": _watch,
             "deploy": _deploy, "admin": _admin}
    return "\n".join(build.get(which, _home)())


def keyboard(which: str, *, is_admin: bool = False) -> dict:
    """The topics you are not on, the index, and the way back.

    A button to the page you are already reading does nothing, and Telegram
    shows no feedback for a no-op tap, so it reads as a missed press. Two a
    row: four on one row squeeze each label until a phone truncates it.
    """
    if (which == "admin" and not is_admin) or which not in PAGES:
        which = "home"
    buttons = [{"text": n, "callback_data": f"h|{k}"}
               for k, n in TOPICS if k != which]
    if which != "commands":
        buttons.append({"text": "📖 All commands", "callback_data": "h|commands"})
    if is_admin and which != "admin":
        buttons.append({"text": "🛠 Admin", "callback_data": "h|admin"})
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if which != "home":
        back = {"text": "↩ Back", "callback_data": "h|home"}
        if rows and len(rows[-1]) == 1:
            rows[-1].append(back)
        else:
            rows.append([back])
    return {"inline_keyboard": rows}
