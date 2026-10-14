"""Register the Telegram webhook and publish the command menu.

Run after deploying, or whenever PUBLIC_URL changes:
    python setup_telegram.py
"""
import sys, httpx
from config import TELEGRAM_TOKEN, PUBLIC_URL, TG_SECRET, CHAT_IDS, ADMIN_IDS

API = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/"

# The single source of truth for the command menu -- the list Telegram offers
# when someone types "/". app.py publishes this on boot, so a redeploy is
# enough. It drifted from the router twice: /check, /mute and /unmute stayed
# in the autocomplete after they were removed, and /dormantlist
# worked without ever appearing in it --
# a command nobody can find is a command nobody uses.
#
# Short descriptions: Telegram shows one line, and a phone cuts it.
COMMANDS = [
    # Ordered the way someone meets the bot, not alphabetically. Help first,
    # because it is the only one that explains the rest; then your own
    # wallets; then finding wallets worth following; then checking and
    # watching a token; then the plumbing you touch once. The same groups as
    # SECTIONS below and the /help topics, so the "/" menu, the index and the
    # pages describe one bot.
    ("help",           "what this bot does, and every command"),

    # Your own list.
    ("trackedwallets", "your tracked wallets: tracking and alerts"),
    ("add",            "save a named wallet: /add <wallet> <name>"),
    ("remove",         "drop one from your list: /remove <wallet>"),
    ("wallet",         "a wallet's recorded P&L in USD: /wallet <address>"),
    ("status",         "your list here, the last 24h, scans left"),
    ("settings",       "this chat's alert thresholds"),
    ("set",            "change a threshold: /set <key> <value>"),

    # Wallets worth following.
    ("walletalpha",    "followed wallets, what they buy, new finds"),
    ("walletcheck",    "a wallet read live: /walletcheck <address>"),
    ("toptraders",     "a token's best past traders: /toptraders <ca>"),
    ("flag",           "label a wallet: /flag <address> kol|bot|mm"),
    ("unflag",         "remove a label: /unflag <address>"),
    ("flaglist",       "every flagged wallet, with buttons"),

    # Ask about a token.
    ("price",          "price, liquidity and holders: /price <ca>"),
    ("scan",           "who holds a token: /scan <ca> [notable|traders|both]"),
    ("holders",        "holder count and trend: /holders <ca> 14h"),
    ("bundle",         "bundle-like groups among holders: /bundle <ca>"),
    ("cluster",        "funding clusters among holders: /cluster <ca>"),

    # Point it at a token and walk away.
    ("watch",          "alert on whale, dormant or fresh buys: /watch <ca> 6h"),
    ("unwatch",        "stop watching: /unwatch <ca>"),
    ("watchlist",      "tokens on watch here"),
    ("dormantlist",    "dormant wallets that bought a watched token"),
    ("dailyreport",    "the last 24h across the tokens this room watches"),

    # Touched once.
    ("redeem",         "unlock this chat: /redeem <code>"),
]

# Admin commands are NOT in the list above: autocompleting them for everybody
# offers a room of strangers a menu of things they will be refused. They are
# published separately, scoped to each admin's own DM with the bot, so the
# people who have them can find them too.
ADMIN_COMMANDS = [
    ("chats",          "everyone with access, sent to your DMs"),
    ("dmuser",         "the access list, on the DM page"),
    ("newcode",        "mint an access code"),
    ("lock",           "revoke a chat: /lock <chat id>"),
    ("lockdown",       "stop the bot everywhere but here"),
    ("terminatebot",   "schedule the bot out of a chat"),
    ("announce",       "propose the what's-new note"),
    ("health",         "lockdown, group reach, storage, release"),
    ("selftest",       "probe every dependency"),
    ("usage",          "Helius spend this month"),
    ("list",           "the system wallet registry: /list a | /list b"),
    ("top",            "registry wallets by profit"),
    ("topwallets",     "best measured wallets: /topwallets 30d"),
    ("nick",           "name a wallet everywhere: /nick <wallet> <name>"),
    # Operations. Admin-scoped, so a trading room is never offered them.
    #
    # `/alerts` is NOT here: it has been an alias for /trackedwallets since
    # .176 and re-pointing it would change what a room gets with nothing
    # failing.
    #
    # `/ops` is not here either, and that is a BUDGET decision rather than
    # an oversight: the All-commands help page has to fit a phone screen,
    # a test measures it, and these two are the ones §35 and §45 ask for.
    # `/ops` and `/opsstatus` still route, are still admin-only, and are
    # documented on the admin page below.
    ("notifications",  "where each kind of alert is delivered"),
    ("qa",             "audit the dashboard and report what broke"),
]


# How /help's command index groups the list above. Every command in COMMANDS
# sits in exactly one group -- tested, so adding a command here without
# placing it fails rather than leaving it out of the help.
SECTIONS = (
    ("Your wallets", ("trackedwallets", "add", "remove", "wallet", "status",
                      "settings", "set")),
    ("Find wallets", ("walletalpha", "walletcheck", "toptraders", "flag",
                      "unflag", "flaglist")),
    ("Check a token", ("price", "scan", "holders", "bundle", "cluster")),
    ("Watch a token", ("watch", "unwatch", "watchlist", "dormantlist",
                       "dailyreport")),
    ("Getting started", ("help", "redeem")),
)


def payload(cmds) -> list[dict]:
    """The list in the shape setMyCommands takes."""
    return [{"command": c, "description": d} for c, d in cmds]


def call(c, method, **payload):
    r = c.post(API + method, json=payload, timeout=30)
    try:
        return r.json()
    except Exception:
        return {"ok": False, "raw": r.text[:200]}


def main() -> int:
    if not TELEGRAM_TOKEN:
        sys.exit("TELEGRAM_BOT_TOKEN missing")
    with httpx.Client() as c:
        me = call(c, "getMe")
        if not me.get("ok"):
            sys.exit(f"token rejected: {me}")
        print(f"bot @{me['result'].get('username')}")

        if PUBLIC_URL:
            body = {"url": f"{PUBLIC_URL}/telegram",
                    "allowed_updates": ["message", "edited_message", "callback_query",
                                        "my_chat_member"],
                    "drop_pending_updates": True}
            if TG_SECRET:
                body["secret_token"] = TG_SECRET
            r = call(c, "setWebhook", **body)
            print(f"setWebhook -> {r.get('ok')} {r.get('description', '')}")
            if not r.get("ok"):
                return 1
        else:
            print("setWebhook -> SKIPPED (PUBLIC_URL unset). Commands will appear "
                  "in the menu but won't respond until the app is deployed.")

        r = call(c, "setMyCommands", commands=payload(COMMANDS))
        print(f"setMyCommands -> {r.get('ok')} ({len(COMMANDS)} commands)")
        for admin in sorted(ADMIN_IDS or ()):
            r = call(c, "setMyCommands", commands=payload(COMMANDS + ADMIN_COMMANDS),
                     scope={"type": "chat", "chat_id": int(admin)})
            print(f"setMyCommands admin {admin} -> {r.get('ok')} "
                  f"{r.get('description', '')}")

        # The old text described A-tier and B-tier registry alerts, which
        # have not existed since per-person lists (.154): a stranger's first
        # read of the bot was a description of a different bot.
        call(c, "setMyDescription",
             description="Track the wallets you choose and get alerted when "
                         "they trade. Find wallets worth following, and audit "
                         "any token or wallet on Solana, Ethereum, Base, BNB "
                         "Chain and Robinhood Chain.")
        call(c, "setMyShortDescription",
             short_description="Wallet tracking and token audits, on-chain.")

        info = call(c, "getWebhookInfo").get("result", {})
        print(f"\nwebhook   {info.get('url')}")
        print(f"secret    {'set' if TG_SECRET else 'NONE — set TELEGRAM_WEBHOOK_SECRET'}")
        print(f"pending   {info.get('pending_update_count')}")
        if info.get("last_error_message"):
            print(f"last error: {info['last_error_message']}")
        print(f"\nalert chats {CHAT_IDS or 'NONE — set TELEGRAM_CHAT_IDS'}")
        print(f"admins      {ADMIN_IDS or 'NONE — anyone can edit the wallet list'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
