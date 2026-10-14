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

CARD SYSTEM v3 (owner 2026-10-10: "all these alert cards aren't looking
good, unorganised ... design it like a pro"): every page is a
`cardkit.card` on the PANEL budget -- `📖 HELP · {topic}`, one line on what
the topic is for, the commands in one quote, the notes in titled quotes. The
topic emoji left the text (the buttons carry them), and a page still fits
one phone screen (`test_help_pages_fit_one_screen` counts its lines).
"""
import html

import config
from audit import cardkit as kit
from audit.classify import DEFAULTS

# The four jobs, in the order the home page names them. "wallets" is its own
# page because finding wallets worth following (/walletalpha, /walletcheck)
# is the product, and it used to be split between Tracking and Auditing where
# neither page said what it was for. /topwallets is on the ADMIN page: it is
# a system-wide leaderboard over a ledger every person's private list feeds.
TOPICS = (("track", "📡 Tracking"), ("wallets", "🏆 Wallets"),
          ("audit", "🔍 Auditing"), ("watch", "👀 Watching"))

# Every page /help can show. "admin" renders only for an admin; anyone else
# asking for it gets home, so an old button cannot leak it.
PAGES = ("home",) + tuple(k for k, _ in TOPICS) + ("commands", "admin")


def _how_to_type() -> str | None:
    """Discord has two ways to run a command and Telegram has one.

    Said once, on the home page, rather than rewriting every "/scan <mint>" in
    the help: on Discord both forms work and the slash form is the one the
    client autocompletes, so nothing below has to change.
    """
    if not config.IS_DISCORD:
        return None
    p = html.escape(config.DISCORD_PREFIX)
    return (f"<i>Type <b>/</b> for the command list, or use <b>{p}</b> — "
            f"<code>{p}scan &lt;mint&gt;</code> and <code>/scan</code> do the "
            "same thing.</i>")


def _money(v) -> str:
    return f"${int(float(v or 0)):,}"


def _page(topic: str, lead: str | None, commands: list, *sections,
          close=(), top_extra: str | None = None,
          extra_html: str | None = None) -> str:
    """One help page: `📖 HELP · {topic}`, the lead line, the commands in
    one quote, then each (title, lines) note in its own titled quote.
    `extra_html` is one ready section (the group hint) placed last, before
    the meta -- never appended after the card."""
    return kit.card(
        kit.head("help", slot_html=kit.esc(topic)),
        top=[kit.esc(lead) if lead else None, top_extra],
        panel_html=kit.panel(*commands),
        sections=[*(kit.section(t, *lines) for t, lines in sections),
                  extra_html],
        foot=[kit.meta(bits=list(close))],
        budget=kit.PANEL, name=f"helpmenu {topic}")


def _home(chat_type: str | None = None) -> str:
    import intro
    # The Deployments line is gone: deployment tracking was retired, and a
    # help page naming a job the bot no longer does is a promise nobody can
    # collect on.
    return _page(
        "Phooka Wallets", None,
        ["<b>Tracking</b> — your own named wallets, alerted when they trade",
         "<b>Wallets</b> — the wallets worth following, and any one's record",
         "<b>Auditing</b> — checks any token when you ask",
         "<b>Watching</b> — watches one token for whale, dormant and fresh "
         "buyers"],
        close=("Tap a topic", "type / in the message box for every command",
               "chat locked? /redeem <code> unlocks it"),
        top_extra=_how_to_type(),
        # /start and /help in a group: the "addressed to me" hint, inside
        # the card. It was `panel(...) + address_hint(...)`, a paragraph
        # after the meta line.
        extra_html=intro.hint_section(chat_type))


def _flag_kinds() -> str:
    """What /flag accepts, from the kinds themselves -- never a copy."""
    try:
        import flags
        return "|".join(flags.KINDS)
    except Exception:
        return "kol|bot|mm|…"


def _track() -> str:
    return _page(
        "Tracking", "Your own list of named wallets",
        ["<b>/add</b> &lt;wallet&gt; &lt;name&gt; — save a named wallet",
         "<i>e.g.</i> <code>/add 7xKX…9fGh UncleWhale</code>",
         "<b>/trackedwallets</b> — your list: tracking and alerts per wallet",
         "<b>/remove</b> &lt;wallet&gt; — drop one from your list",
         "<b>/wallet</b> &lt;address&gt; — one wallet's recorded P&amp;L, in USD",
         "<b>/status</b> — your list here, the last 24h, scans left today",
         "<b>/settings</b> · <b>/set</b> &lt;key&gt; &lt;value&gt; — this "
         "chat's alert thresholds, in dollars per kind of alert"],
        # Owner sections 39-42: an admin's /add in the Home or Godfather group
        # is the dashboard's Track (`services/tracked_wallets`), so the page
        # says so rather than promising "nothing is sent" to the one person
        # for whom something is.
        #
        # It said a group list's alerts "arrive in your DM". Not since .176:
        # personal.recipients delivers to the chat the wallet was tracked in,
        # so a reader told "nobody else sees them" was told something false
        # about who reads their wallet's moves.
        ("Alerts", [
            "By kind: important buys and sells, a new position, heavy DCA and "
            "a large position change, each only at or over its dollar bar. "
            "The owner's /add in the Home or Godfather group tracks the "
            "wallet straight away with those alerts on.",
            "<i>Everyone starts empty, and in a group each person keeps their "
            "own list that only they can change. A list kept in a group "
            "alerts in that group, so the room sees those alerts; keep a list "
            "in a DM with the bot to keep it private. Nothing is sent until "
            "you switch alerts on, and nothing earlier is replayed.</i>"]),
        # Owner section 49: say what alerts a tracked wallet produces. The
        # window comes from config -- never a copy that drifts from /set.
        ("Several wallets, one token", [
            f"When {max(2, int(config.CLUSTER_MIN_WALLETS))}+ independent "
            f"wallets buy one token within {int(config.CONFLUENCE_WINDOW_MIN)} "
            "min you get ONE confluence card (each wallet, its size, "
            "quality); a top-up adds nothing, and the same move again waits "
            f"about {int(config.CONFLUENCE_COOLDOWN_MIN)} min unless more "
            "wallets join. "
            f"{max(2, int(config.CONFLUENCE_MIN_SELLERS))}+ selling: one "
            "distribution warning. Linked wallets count once.",
            "<i>The home group gets these for the wallets it tracks "
            "automatically — nothing to switch on.</i>"]))


def _topwallet_periods() -> str:
    """The periods /topwallets takes, from top_wallets itself -- never a copy.
    The brief said 7d; top_wallets has no 7d, and a help line offering one
    would be a switch that silently answers 30d."""
    try:
        from services.top_wallets import PERIODS
        return "|".join(PERIODS)
    except Exception:                                        # noqa: BLE001
        return "period"


def _wallets() -> str:
    return _page(
        "Wallets", "Who is worth following",
        ["<b>/walletalpha</b> — the wallets RayTrack follows, what they are "
         "buying, and new wallets found from winners",
         "<b>/walletcheck</b> &lt;address&gt; — net worth, holdings, win "
         "rate, best and worst trades, read live",
         "<b>/toptraders</b> &lt;ca&gt; — the token's best past traders by "
         "profit on it, sold out or still holding"],
        ("Flags", [
            f"<b>/flag</b> &lt;address&gt; {html.escape(_flag_kinds())} — say "
            "what a wallet is",
            "<b>/unflag</b> &lt;address&gt; · <b>/flaglist</b> — take one "
            "back; see them all",
            "<i>A wallet flagged as a bot, market maker, exchange or scam "
            "goes silent.</i>"]),
        close=("P&L comes from trades RayTrack recorded",
               "each card says how much of a wallet it could see, and an "
               "unmeasured figure is never shown as zero"))


def _audit() -> str:
    floor = _money(DEFAULTS["minNotableUsd"])
    return _page(
        "Auditing", "You ask about a token, it digs",
        ["<b>/price</b> &lt;ca&gt; — price, market cap, liquidity, volume "
         "and holders in about a second",
         "<b>/holders</b> &lt;ca&gt; [14h] — how many hold it, and which way "
         "that is moving",
         "<b>/scan</b> &lt;ca&gt; — who holds it, when they got in and what "
         "they have done since; its top traders are read in the background. "
         "Add <code>notable</code> for holders only, <code>traders</code> "
         "for its top traders only",
         "<b>/bundle</b> · <b>/cluster</b> &lt;ca&gt; — bundle-like groups "
         "and funding clusters among the top holders <i>(experimental)</i>"],
        ("How a scan reads", [
            f"Holders worth {floor}+ and any fresh or dormant one, with each "
            "one's entry and record. 1–3 minutes, one at a time.",
            "Solana, Ethereum and Base. On Ethereum and Base the sniper, "
            "bundle and insider checks do not run, and the card says so."]),
        close=("20 scans and 20 wallet checks per chat per day",
               "/status shows what is left"))


def _watch() -> str:
    return _page(
        "Watching", "You point, it keeps looking",
        ["Paste a contract address and pick how long, or:",
         "<b>/watch</b> &lt;ca&gt; [30m|6h|3d] — alert when the right wallet "
         "buys (up to 14d)",
         "<b>/unwatch</b> &lt;ca&gt; — stop early",
         "<b>/watchlist</b> — what is on watch; set alerts per token, or "
         "Unwatch all",
         "<b>/dormantlist</b> — the dormant wallets that bought, longest "
         "asleep first",
         "<b>/dailyreport</b> — the last 24h across every token this room "
         "tracks: who came in, which kind of wallet, and what it adds up to"],
        ("Who sets off an alert", [
            "<b>Dormant</b> — silent a week or more, then bought",
            "<b>Fresh</b> — days old, barely any history",
            "<b>Whale</b> — six figures across everything it holds",
            "<i>A first buy gets the full card; later buys are top-ups.</i>"]),
        ("Then", [
            "<b>Track</b> on an alert keeps checking afterwards — you pick "
            "the events, thresholds and how long, and nothing runs until you "
            "press Save.",
            # "BNB is not supported" was false: BNB and Robinhood are watched
            # and priced (evm-chains.md); only the wallet checks are missing.
            "<i>Solana, Ethereum and Base in full. BNB Chain and Robinhood "
            "Chain: buys and prices, without the dormant, fresh or whale "
            "checks.</i>"]))


def _wrap(words: list[str], width: int = 40) -> list[str]:
    """Commands to lines a phone does not wrap. Plain text on purpose: a bare
    /command in a bot's message is a link Telegram sends when tapped. Joined
    " · " like every list on a v3 card -- the double space it used read as
    a gap nobody meant."""
    out, cur = [], ""
    for w in words:
        nxt = f"{cur} · {w}" if cur else w
        if cur and len(nxt) > width:
            out.append(cur)
            nxt = w
        cur = nxt
    if cur:
        out.append(cur)
    return out


def _commands(is_admin: bool) -> str:
    import setup_telegram as _st
    groups = list(_st.SECTIONS)
    if is_admin:
        groups.append(("Admin", tuple(c for c, _ in _st.ADMIN_COMMANDS)))
    rows = []
    for title, names in groups:
        rows.append(f"<b>{html.escape(title)}</b>")
        rows += _wrap([f"/{n}" for n in names])
    return _page("All commands", None, rows,
                 close=("Tap one to run it",
                        "typing / shows what each does; the topics below "
                        "have the detail"))


def _admin() -> str:
    me = html.escape(config.BOT_USERNAME or "thisbot")
    return _page(
        "Admin", "Only admins are shown this",
        ["<b>/chats</b> — everyone with access, DMs and groups apart, sent to "
         "your DMs. <b>🚫 Revoke</b> asks first, then ends access; "
         "<b>⏳ Terminate</b> schedules the bot out",
         "<b>/dmuser</b> — the same list, on the DM page",
         "<b>/newcode</b> — mint an access code",
         "<b>/list</b> [a|b] · <b>/top</b> [n] — the system wallet registry "
         "(intelligence records, not anybody's tracking)",
         f"<b>/topwallets</b> [{html.escape(_topwallet_periods())}] — the "
         "best measured wallets: P&amp;L, win rate, trades",
         "<b>/nick</b> &lt;wallet&gt; &lt;name&gt; — its one nickname on "
         "every card, page and export; no name clears it",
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
         "<b>/testalert</b> — send a SAMPLE alert through the real delivery "
         "path, to see it as the room will",
         "<b>/ops</b> · <b>/qa</b> — workers and incidents; audit the "
         "dashboard and say what broke"],
        # The most reported "bug", and it is not one: Telegram withholds plain
        # commands from a privacy-mode bot that is not an admin, so nothing
        # arrives, nothing answers, and nothing can be logged.
        ("When a command does nothing in a group", [
            "<i>It was never delivered: Telegram hides plain messages from a "
            "bot that is not admin there, so nothing here can answer or even "
            "notice it.</i>",
            f"Now: address it — <code>/scan@{me} &lt;mint&gt;</code>",
            "For good, either:",
            "• make the bot an <b>admin</b> of that group",
            "• BotFather → <code>/mybots</code> → Bot Settings → <b>Group "
            "Privacy</b> → Turn off, then remove and re-add the bot",
            "<i>Admin also brings back pasting a contract address on its own. "
            "/health → Group reach says which state you are in.</i>"]))


def panel(which: str, *, is_admin: bool = False,
          chat_type: str | None = None) -> str:
    """`chat_type` only shapes the home page (the group hint); callers that
    do not pass it get the page with no hint, as before."""
    if which == "admin" and not is_admin:
        which = "home"
    if which == "commands":
        return _commands(is_admin)
    build = {"track": _track, "wallets": _wallets, "audit": _audit,
             "watch": _watch, "admin": _admin}
    if which not in build:
        return _home(chat_type)
    return build[which]()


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
