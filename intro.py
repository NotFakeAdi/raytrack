"""Saying hello, and the short read somebody agrees to before the bot starts.

Two gates rather than one. A code proves you were given access; it does not
mean anybody told you what this does, what it is not, or what it costs. A bot
that begins scanning and alerting the second a code lands has explained none of
that, and the first thing it says will be a wallet card nobody asked for.

So: hello once, a code, three short pages, and a button. Only then does the
rest of it turn on.

Deliberately short. Nobody reads a wall of terms, and a page people skip is
worse than no page at all -- it lets the bot claim it told them.
"""

GREETING = (
    "👋 <b>Phooka Wallets</b>\n\n"
    "This is a private bot. It watches Solana wallets and audits tokens, and it "
    "only works in chats that have been given a code.\n\n"
    "<b>What it does</b>\n"
    "📡 Follows a set of wallets and says when they buy\n"
    "🔍 Audits any token's holders, or any single wallet\n"
    "👀 Watches one token and speaks up when a whale, a dormant wallet or a "
    "fresh one buys in\n\n"
    "<b>To use it here</b>\n"
    'Ask <a href="https://t.me/{owner}">@{owner}</a> for a code, then send '
    "<code>/redeem YOUR-CODE</code>.\n\n"
    "<i>A code unlocks the chat it is sent in, and each one works once.</i>"
)

PAGES = [
    ("1/3 · What this is", [
        "You have a code and this chat is unlocked. Three short pages before it "
        "starts, then it is yours.",
        "",
        "<b>📡 Tracking</b>",
        "A set of wallets is watched continuously and a message arrives when "
        "they buy. This is the only part that speaks without being asked — and "
        "it stays off here until you turn it on.",
        "",
        "<b>🔍 Auditing</b>",
        "<code>/scan</code> a token to see who is actually holding it. "
        "<code>/walletcheck</code> any wallet to see what it is worth, how it "
        "trades, and whether its record is worth anything.",
        "",
        "<b>👀 Watching</b>",
        "Point <code>/watch</code> at a token for an hour or a week. It tells "
        "you when a whale, a dormant wallet or a freshly made one buys in.",
    ]),
    ("2/3 · What this is not", [
        "<b>It is not advice, and it is not a signal.</b>",
        "Everything here describes what already happened on chain, seconds "
        "after it happened. It has no view on whether any of it was a good "
        "idea, and it cannot have one.",
        "",
        "<b>The tracked wallets are being tested.</b>",
        "They were picked on past performance, that performance is being "
        "measured as it goes, and some of them will turn out not to be worth "
        "following. A wallet buying is not a reason to buy.",
        "",
        "<b>The data can be wrong or missing.</b>",
        "It comes from public indexes that rate-limit, lag, and occasionally "
        "have no idea what a token minted this morning is worth. Where a figure "
        "could not be had, the bot says so rather than guessing — but read it "
        "as a starting point, not a source of truth.",
        "",
        "<i>Do your own research before buying anything.</i>",
    ]),
    ("3/3 · House rules", [
        "<b>The code was for this chat.</b>",
        "It unlocked this room, it only worked once, and anyone here can use "
        "the bot now. If that is not what you intended, this is the moment to "
        "stop.",
        "",
        "<b>Scans and wallet checks are capped.</b>",
        "Twenty of each per day. They cost real money and share one allowance "
        "with the alerts, so an afternoon of curiosity in one chat would "
        "otherwise silence every other one. <code>/status</code> shows what is "
        "left.",
        "",
        "<b>Alerts are off until you ask for them.</b>",
        "Nothing arrives unprompted. Once you are through this you will be "
        "asked whether to keep the tracked wallets and whether you want to hear "
        "from them.",
        "",
        "<i>Tap below and the bot is on.</i>",
    ]),
]


def page(i: int) -> str:
    i = max(0, min(i, len(PAGES) - 1))
    title, body = PAGES[i]
    return f"<b>{title}</b>\n\n" + "\n".join(body)


def keyboard(i: int) -> dict:
    """Back and next, and the agree button only on the last page.

    Agreeing is offered at the end rather than on every page, because a button
    that ends the reading is a button people press instead of reading.
    """
    i = max(0, min(i, len(PAGES) - 1))
    row = []
    if i > 0:
        row.append({"text": "‹ Back", "callback_data": f"su|p|{i - 1}"})
    if i < len(PAGES) - 1:
        row.append({"text": "Next ›", "callback_data": f"su|p|{i + 1}"})
    rows = [row] if row else []
    if i == len(PAGES) - 1:
        rows.append([{"text": "✅ I understand — turn it on",
                      "callback_data": "su|ok"}])
    return {"inline_keyboard": rows}


NUDGE = (
    "⚙️ <b>Nearly there.</b>\n\n"
    "This chat is unlocked but the setup was never finished. Three short pages "
    "and a button, and everything works.")


def nudge_keyboard() -> dict:
    return {"inline_keyboard": [[{"text": "📖 Read it", "callback_data": "su|p|0"}]]}


def address_hint(chat_type: str) -> str:
    """The line that stops a group wondering why nothing happened.

    Only shown where it is true and where it can be read: in a group, when
    privacy mode means plain commands never arrive. It cannot be shown on the
    command that failed, because that command was never delivered — so it goes
    on the messages the bot IS reached by.
    """
    import config
    if chat_type == "private" or config.BOT_READS_ALL:
        return ""
    me = config.BOT_USERNAME or "thisbot"
    return ('\n\n' + "ℹ️ <i>In groups I only receive commands "
            "addressed to me. Add</i> " + f"<code>@{me}</code>"
            + "<i> to any command, like</i> " + f"<code>/help@{me}</code>"
            + "<i> — tap to copy.</i>")


def addressing_card() -> str:
    """How to reach the bot in a group that will not let it hear.

    Sent by the bot rather than triggered by the command that failed, because
    the command that failed never arrived: Telegram withholds it. That is the
    whole difficulty -- the bot cannot notice a silence it was never told
    about, so it has to speak first, in the room where the silence is going to
    happen.

    Every command is given in full so it can be copied rather than retyped with
    the handle wedged into the right place.
    """
    import config
    me = config.BOT_USERNAME or "phookabot"
    lines = [f"<code>/price@{me} &lt;mint&gt;</code>",
             f"<code>/watch@{me} &lt;mint&gt; 5d</code>",
             f"<code>/scan@{me} &lt;mint&gt;</code>",
             f"<code>/walletcheck@{me} &lt;address&gt;</code>",
             f"<code>/help@{me}</code>"]
    return ("📣 <b>Commands here need my name on them</b>\n\n"
            "Telegram does not show me plain messages in a group unless I am an "
            "admin of it, so a command without my handle never reaches me at "
            "all. Nothing is broken, and I am not ignoring you.\n\n"
            "<b>Use these</b> — <i>tap to copy</i>\n" + "\n".join(lines) +
            "\n\n<b>Or fix it once:</b> make me an admin of this group and every "
            "plain command starts working — including pasting a contract "
            "address on its own.")
