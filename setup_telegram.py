"""Register the Telegram webhook and publish the command menu.

Run after deploying, or whenever PUBLIC_URL changes:
    python setup_telegram.py
"""
import sys, json, httpx
from config import TELEGRAM_TOKEN, PUBLIC_URL, TG_SECRET, CHAT_IDS, ADMIN_IDS

API = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/"

# The single source of truth for the command menu. app.py publishes this on
# boot, so a redeploy is enough — the list drifted from the router once already,
# leaving /check, /mute and /unmute in the autocomplete after they were removed
# and none of the audit commands in it at all.
COMMANDS = [
    # Ordered the way someone meets the bot, not alphabetically and not grouped
    # by which half of the code owns them. Help first because it is the only one
    # that explains the rest; then the things you reach for, which are the
    # on-demand tools; then looking at what tracking is doing; then changing it;
    # then the plumbing you touch once.
    ("help",        "start here — what this bot does"),

    # Ask it something.
    ("scan",        "audit a token's holders: /scan <mint>"),
    ("walletcheck", "everything about one wallet: /walletcheck <address>"),

    # Point it at a token and walk away.
    ("watch",       "watch a token for whale/dormant/fresh buys: /watch <mint> 6h"),
    ("unwatch",     "stop watching a token: /unwatch <mint>"),
    ("watchlist",   "tokens on watch here, and how long each has left"),

    # See what it is watching.
    ("status",      "what's tracked and 24h activity"),
    ("list",        "tracked wallets (/list a | /list b)"),
    ("top",         "best tracked wallets by realized PnL"),
    ("wallet",      "stats for a tracked wallet"),
    ("trackedwallets", "what this chat follows, and whether it gets alerts"),
    ("settings",    "alert thresholds, and what each one decides"),

    # Admin commands are deliberately absent: /add, /remove, /set, /newcode,
    # /chats, /lock, /terminatebot, /selftest, /dmuser and /lockdown all route
    # and are documented on the Tracking page for the people who have them, but
    # autocompleting them for everybody else offers a room of strangers a menu
    # of things they will be refused.

    # Setup, touched once.
    ("add",         "follow a wallet here: /add <address> [A|B]"),
    ("remove",      "stop following it here: /remove <address>"),
    ("set",         "tune this chat's alert thresholds: /set <key> <value>"),
    ("flag",        "say what a wallet is: /flag <address> kol|bot|mm|..."),
    ("unflag",      "take a flag back: /unflag <address>"),
    ("price",       "price, liquidity and holders in one look: /price <ca>"),
    ("holders",     "holder count and which way it is moving: /holders <ca> 14h"),
    ("flaglist",    "every wallet anyone has flagged, with buttons"),
    ("redeem",      "unlock this chat: /redeem <code>"),
]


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
            payload = {"url": f"{PUBLIC_URL}/telegram",
                       "allowed_updates": ["message", "edited_message", "callback_query",
                                           "my_chat_member"],
                       "drop_pending_updates": True}
            if TG_SECRET:
                payload["secret_token"] = TG_SECRET
            r = call(c, "setWebhook", **payload)
            print(f"setWebhook -> {r.get('ok')} {r.get('description', '')}")
            if not r.get("ok"):
                return 1
        else:
            print("setWebhook -> SKIPPED (PUBLIC_URL unset). Commands will appear "
                  "in the menu but won't respond until the app is deployed.")

        cmds = [{"command": k, "description": d} for k, d in COMMANDS]
        r = call(c, "setMyCommands", commands=cmds)
        print(f"setMyCommands -> {r.get('ok')} ({len(cmds)} commands)")

        call(c, "setMyDescription",
             description="Alerts on wallets verified profitable on-chain. "
                         "A-tier buys fire individually; B-tier surfaces only "
                         "when several wallets buy the same token at once.")
        call(c, "setMyShortDescription",
             short_description="On-chain-verified Solana wallet alerts.")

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
