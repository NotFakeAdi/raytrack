"""What changed, announced once per release.

Written by hand rather than read from git. Railway builds do not reliably carry
a .git directory, and commit subjects are written for whoever maintains the code
rather than for the room reading the message -- "Never print a label the card
cannot stand behind" means nothing to somebody who just wanted to know why the
alerts look different.

Announced only when VERSION changes, so a restart, a crash loop or a scale event
says nothing. Bumping VERSION is the deliberate act that makes a deploy speak.

Goes to the chats named in TELEGRAM_CHAT_IDS only. Everywhere else the bot is a
tool somebody was handed, and release notes for it are noise.
"""

VERSION = "2026.09.04"

HEADLINE = "New commands, a first-run setup, and a lot of failures that used to look like nothing"

ADDED = [
    "<b>/watch</b> a token and be told when a whale, a dormant wallet or a fresh "
    "one buys in — paste a contract address and pick a length, or type it. "
    "<b>/watchlist</b> shows what is running.",
    "<b>/trackedwallets</b> — what this chat follows, alerts on or off, and "
    "timed pauses.",
    "<b>/terminatebot 5d</b> — schedule the bot out of a group. Works without "
    "being an admin of it.",
    "A first run: a greeting, a code, three short pages to agree to, then a "
    "choice of where to start. Nothing arrives unprompted until it is answered.",
    "Pasting an address now asks the chain what it is, and offers to watch a "
    "token or check a wallet accordingly.",
]

CHANGED = [
    "<b>/walletcheck</b> is four pages behind buttons — wallet, verdict, record, "
    "performance — and shows the score behind the verdict, not just the band.",
    "Alerts are opt-in per chat. A new group is asked whether to keep the "
    "tracked wallets and whether it wants to hear from them.",
    "A wallet's first buy of a watched token gets a full card; every buy after "
    "that is a one-line top-up, and rapid ones are summed rather than repeated.",
    "Scans and wallet checks are capped at 20 each per day per chat, with no "
    "exemption for the owner. <b>/status</b> shows what is left.",
    "Every tracked-wallet alert says the wallets are still being tested and is "
    "not advice.",
]

FIXED = [
    "The bot had no Telegram webhook registered at all — deaf, with the process "
    "healthy and nothing in the logs. It registers itself on every boot now, and "
    "so does the Helius one, which a key rotation had quietly emptied.",
    "An arbitrageur was being called a bot; that one GMGN tag was responsible "
    "for every bot label on a forty-wallet sample.",
    "A wallet buying in fast clips produced several identical alerts at once.",
    "\"Entry not priced\", \"market cap unavailable\" and \"price unavailable\" "
    "were mostly one failed lookup with no second try. Prices now come from two "
    "independent indexes, and a real gap says which kind it is.",
    "An 11-month-old wallet was called three days old, because a capped "
    "signature scan was being read as a birthday.",
    "A group could be added and never asked for a code, so long as an admin was "
    "the one typing.",
    "\"Exchange\" was a pure size test, so a wallet with everything in one "
    "memecoin was called custodial. It now needs several large positions at "
    "once, which is what an exchange actually looks like.",
]

REMOVED = [
    "<b>/audit</b>, <b>/walletalerts</b>, <b>/id</b> and <b>/tier</b>. The first "
    "two duplicated help pages and <b>/trackedwallets</b>; the others were "
    "setup-time commands nobody was reaching for.",
]


def card() -> str:
    L = [f"🔧 <b>Updated</b> · <code>{VERSION}</code>", "", f"<i>{HEADLINE}</i>"]
    for title, items in (("ADDED", ADDED), ("CHANGED", CHANGED),
                         ("FIXED", FIXED), ("REMOVED", REMOVED)):
        if not items:
            continue
        L += ["", f"<b>{title}</b>"]
        L += [f"• {i}" for i in items]
    L += ["", "<i>/help for everything it does.</i>"]
    return "\n".join(L)[:4096]
