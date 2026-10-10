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

from audit import cardkit as kit

# CARD SYSTEM v3 (owner 2026-10-10: "all these alert cards aren't looking
# good, unorganised ... design it like a pro"): every screen here is a
# `cardkit.card` on the PANEL budget -- line 1 says what the screen is, one
# sentence under it, each topic one titled quote, the closing line italic.
# The topic emoji went: the buttons carry icons, the text does not.


def greeting(owner: str, chat_type: str | None = None, *,
             is_admin: bool = False) -> str:
    """The welcome a locked chat gets, WITH the group hint inside the card.

    It used to be a constant, and every caller appended
    `address_hint(chat_type)` after it -- so in a group the card ended in a
    stray italic paragraph below its own meta line, and the gallery (which
    drew the constant alone) never showed what a group actually received.
    The hint is a titled section here now, before the meta, and it is left
    out where it is false: in a DM, when the bot reads everything, and when
    the bot was added as an ADMIN (admins receive plain commands; the
    membership handler knows, the other callers do not and keep the hint).
    """
    return kit.card(
        kit.head("welcome", tag="WELCOME", slot_html="Phooka Wallets"),
        top=["This is a private bot. It follows wallets and audits tokens, "
             "and it only works in chats that have been given a code."],
        sections=[
            kit.section("What it does",
                         "Keeps your own list of named wallets and, once you "
                         "switch it on, says when they trade",
                         "Audits any token's holders, or any single wallet",
                         "Watches one token and speaks up when a whale, a "
                         "dormant wallet or a fresh one buys in"),
            kit.section("To use it here",
                         "Ask " + kit.link(f"https://t.me/{owner}",
                                           f"@{owner}")
                         + " for a code, then send "
                           "<code>/redeem YOUR-CODE</code>."),
            hint_section(chat_type, is_admin=is_admin),
        ],
        foot=[kit.meta(bits=["A code unlocks the chat it is sent in, and each "
                              "one works once"])],
        budget=kit.PANEL, name="intro.greeting")


# Page 3's cap sentence is built when the page is drawn, from
# `quota.LIMITS` -- the numbers `quota.denied()` enforces. It said "Twenty
# of each per day" in this constant, which was the default and nothing
# more: setting DAILY_SCANS on the host changed the ceiling and not the
# page that announces it.
_CAPS = "\x00caps\x00"

#: The three setup pages: (title, lead sentence, [(topic, text)], closing).
#
# Written against `personal.py`, which is what a new chat actually gets:
# lists are per person, everything starts EMPTY, and tracking and alerts are
# two switches that both start off. These pages used to describe the old
# shared registry -- "a set of wallets is watched", "they were picked on
# past performance", "you will be asked whether to keep the tracked
# wallets" -- none of which a new chat has, and the keep question was
# removed from the su|ok handler long ago.
PAGES = [
    ("What this is",
     "You have a code and this chat is unlocked. Three short pages before it "
     "starts, then it is yours.",
     [("Tracking",
       "Your own list of named wallets. It starts empty: save one with "
       "<code>/add</code>, then switch on tracking and alerts for it in "
       "<code>/trackedwallets</code>. This is the only part that speaks "
       "without being asked, and both switches start off."),
      ("Auditing",
       "<code>/scan</code> a token to see who is actually holding it. "
       "<code>/walletcheck</code> any wallet to see what it is worth, how it "
       "trades, and whether its record is worth anything."),
      ("Watching",
       "Point <code>/watch</code> at a token for an hour or a week. It tells "
       "you when a whale, a dormant wallet or a freshly made one buys in.")],
     None),
    ("What this is not", None,
     [("It is not advice, and it is not a signal",
       "Everything here describes what already happened on chain, seconds "
       "after it happened. It has no view on whether any of it was a good "
       "idea, and it cannot have one."),
      ("A wallet's record is not a promise",
       "A good record describes what a wallet already did, not what it does "
       "next. A wallet buying is not a reason to buy."),
      ("The data can be wrong or missing",
       "It comes from public indexes that rate-limit, lag, and occasionally "
       "have no idea what a token minted this morning is worth. Where a figure "
       "could not be had, the bot says so rather than guessing — but read it "
       "as a starting point, not a source of truth.")],
     "Do your own research before buying anything."),
    ("House rules", None,
     [("The code was for this chat",
       "It unlocked this room, it only worked once, and anyone here can use "
       "the bot now. If that is not what you intended, this is the moment to "
       "stop."),
      ("Scans and wallet checks are capped",
       _CAPS + " They cost real money and share one allowance with the "
       "alerts, so an afternoon of curiosity in one chat would otherwise "
       "silence every other one. <code>/status</code> shows what is left."),
      ("Alerts are off until you ask for them",
       "Nothing arrives unprompted. Your list starts empty, and a wallet you "
       "add says nothing until you switch its alerts on in "
       "<code>/trackedwallets</code>.")],
     "Tap below and the bot is on."),
]


def _caps() -> str:
    """"20 scans and 20 wallet checks per day." from the enforced ceilings.
    Imported here, not at the top: `quota` opens its file on import."""
    import quota

    def n(key, word):
        v = int(quota.LIMITS[key])
        return f"{v} {word}{'' if v == 1 else 's'}"
    return f"{n('scan', 'scan')} and {n('walletcheck', 'wallet check')} per day."


def page(i: int) -> str:
    i = max(0, min(i, len(PAGES) - 1))
    title, lead, topics, close = PAGES[i]
    return kit.card(
        kit.head("welcome", tag=f"SETUP {i + 1}/{len(PAGES)}",
                  slot_html=kit.esc(title)),
        top=[lead],
        sections=[kit.section(t, body.replace(_CAPS, _caps())
                              if _CAPS in body else body)
                  for t, body in topics],
        foot=[kit.meta(bits=[(close or "").rstrip(".")])],
        budget=kit.PANEL, name=f"intro.page {i}")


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


NUDGE = kit.card(
    kit.head("settings", tag="NEARLY THERE"),
    top=["This chat is unlocked but the setup was never finished."],
    foot=[kit.meta(bits=["Three short pages and a button, and everything "
                          "works"])],
    budget=kit.PANEL, name="intro.NUDGE")


def nudge_keyboard() -> dict:
    return {"inline_keyboard": [[{"text": "📖 Read it", "callback_data": "su|p|0"}]]}


def address_hint(chat_type: str | None, *, is_admin: bool = False) -> str:
    """The sentence that stops a group wondering why nothing happened, or "".

    Only where it is true and where it can be read: in a group, when privacy
    mode means plain commands never arrive. It cannot be shown on the command
    that failed, because that command was never delivered — so it goes on the
    messages the bot IS reached by, as `hint_section`, inside the card.

    Never to a bot that is an ADMIN of the room: admins receive plain
    commands. Joining as admin used to send "Admin here now, so plain
    commands work" and then this hint saying the opposite, back to back.
    Not on Discord either: `@bot` addressing is Telegram's.
    """
    import config
    if (chat_type == "private" or is_admin or config.BOT_READS_ALL
            or getattr(config, "IS_DISCORD", False)):
        return ""
    me = kit.esc(config.BOT_USERNAME or "thisbot")
    return ("I only receive commands addressed to me. Add "
            f"<code>@{me}</code> to any command, like "
            f"<code>/help@{me}</code> — tap to copy.")


def hint_section(chat_type: str | None, *, is_admin: bool = False) -> str | None:
    """The hint as a PANEL section ("In groups"), or None where it is false.
    A section, not a paragraph appended after the card: appended, it landed
    below the meta line, and the meta is the card's last line."""
    text = address_hint(chat_type, is_admin=is_admin)
    return kit.section("In groups", text) if text else None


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
    me = kit.esc(config.BOT_USERNAME or "phookabot")
    return kit.card(
        kit.head("notice", tag="COMMANDS NEED MY NAME"),
        top=["Telegram does not show me plain messages in a group unless I am "
             "an admin of it, so a command without my handle never reaches me "
             "at all. Nothing is broken, and I am not ignoring you."],
        sections=[
            kit.section("Use these — tap to copy",
                         f"<code>/price@{me} &lt;mint&gt;</code>",
                         f"<code>/watch@{me} &lt;mint&gt; 5d</code>",
                         f"<code>/scan@{me} &lt;mint&gt;</code>",
                         f"<code>/walletcheck@{me} &lt;address&gt;</code>",
                         f"<code>/help@{me}</code>"),
            kit.section("Or fix it for good",
                         "Simply make me an admin of this group, and every "
                         "plain command starts working — including pasting a "
                         "contract address on its own."),
        ],
        budget=kit.PANEL, name="intro.addressing_card")
