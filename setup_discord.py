"""Pre-flight for the Discord bot: check the token, print the invite link.

Run this before the first deploy. It answers the two questions that otherwise
cost an evening -- is this token real, and what URL adds the bot to a server
with the right permissions -- without connecting to the gateway.

    python setup_discord.py
"""
import os
import sys

# Set before config is imported: config reads the platform once, at import, to
# decide whether "chat ids" mean Telegram chats or Discord channels.
os.environ.setdefault("PLATFORM", "discord")

import httpx                                     # noqa: E402

import config                                    # noqa: E402

API = "https://discord.com/api/v10"

# What the bot actually needs, and nothing more.
#   View Channels             1024
#   Send Messages             2048
#   Embed Links              16384          every card is an embed
#   Read Message History     65536          replies and edits
#   Use External Emoji      262144
#   Send Messages in Threads 274877906944
PERMISSIONS = 1024 | 2048 | 16384 | 65536 | 262144 | 274877906944


def main() -> int:
    if not config.DISCORD_TOKEN:
        print("DISCORD_BOT_TOKEN missing. Discord Developer Portal -> your app "
              "-> Bot -> Reset Token.", file=sys.stderr)
        return 2

    with httpx.Client(timeout=20) as c:
        r = c.get(f"{API}/users/@me",
                  headers={"Authorization": f"Bot {config.DISCORD_TOKEN}"})
        if r.status_code != 200:
            print(f"token rejected ({r.status_code}): {r.text[:200]}", file=sys.stderr)
            return 1
        me = r.json()

    app_id = me["id"]
    print(f"bot        {me.get('username')}#{me.get('discriminator')}  ({app_id})")
    print(f"prefix     {config.DISCORD_PREFIX}   e.g. {config.DISCORD_PREFIX}scan <mint>")
    print(f"channels   {config.CHAT_IDS or 'NONE - set DISCORD_CHANNEL_IDS'}")
    print(f"admins     {config.ADMIN_IDS or 'NONE - anyone can edit the wallet list'}")
    print(f"guilds     {config.GUILD_IDS or 'none named (slash commands roll out globally, up to 1h)'}")
    print(f"public url {config.PUBLIC_URL or 'NONE - Helius cannot reach you, no alerts will arrive'}")
    print(f"helius key {'set' if config.HELIUS_KEY else 'NONE'}")
    print(f"data dir   {config.DATA_DIR}  "
          f"({'persistent' if config.storage_is_persistent() else 'EPHEMERAL - mount a volume'})")

    print("\nInvite it to a server:")
    print(f"https://discord.com/oauth2/authorize?client_id={app_id}"
          f"&permissions={PERMISSIONS}&scope=bot%20applications.commands")

    print("\nOne switch is easy to miss: Developer Portal -> Bot -> "
          "Privileged Gateway Intents -> MESSAGE CONTENT INTENT must be ON, or "
          f"'{config.DISCORD_PREFIX}' commands and pasted mint addresses are "
          "invisible to the bot. Slash commands work either way.")

    missing = [k for k, v in (("DISCORD_CHANNEL_IDS", config.CHAT_IDS),
                              ("DISCORD_ADMIN_IDS", config.ADMIN_IDS),
                              ("HELIUS_API_KEY", config.HELIUS_KEY),
                              ("PUBLIC_URL", config.PUBLIC_URL),
                              ("WEBHOOK_AUTH", config.WEBHOOK_SECRET)) if not v]
    if missing:
        print("\nStill to set: " + ", ".join(missing))
        return 1
    print("\nEverything is set. Start it with:  python discord_app.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
