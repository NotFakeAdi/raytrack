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
    ("scan",        "audit a token's holders: /scan <mint>"),
    ("walletcheck", "everything about one wallet: /walletcheck <address>"),
    ("audit",       "what a scan measures, and how to read one"),
    ("status",      "what's tracked and 24h activity"),
    ("list",        "tracked wallets (/list a | /list b)"),
    ("top",         "best tracked wallets by realized PnL"),
    ("wallet",      "stats for a tracked wallet"),
    ("add",         "track a wallet: /add <address> [A|B]"),
    ("remove",      "stop tracking: /remove <address>"),
    ("tier",        "change tier: /tier <address> <A|B>"),
    ("settings",    "current alert thresholds"),
    ("set",         "tune a threshold: /set <key> <value>"),
    ("id",          "show this chat's id"),
    ("redeem",      "unlock this chat: /redeem <code>"),
    ("help",        "command reference"),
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
