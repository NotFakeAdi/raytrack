"""Find your Telegram chat id. Message the bot first, then run this."""
import os, json, urllib.request, urllib.error
from dotenv import load_dotenv
load_dotenv()
T = os.getenv("TELEGRAM_BOT_TOKEN", "")
if not T:
    raise SystemExit("TELEGRAM_BOT_TOKEN missing from .env")

def call(m):
    try:
        return json.load(urllib.request.urlopen(f"https://api.telegram.org/bot{T}/{m}", timeout=25))
    except urllib.error.HTTPError as e:
        return json.loads(e.read().decode(errors="replace"))

me = call("getMe")
if not me.get("ok"):
    raise SystemExit(f"token rejected: {me}")
print(f"bot: @{me['result'].get('username')}  (bot id {me['result']['id']} -- NOT your chat id)")

u = call("getUpdates")
chats = {}
for x in u.get("result", []):
    msg = x.get("message") or x.get("channel_post") or x.get("my_chat_member") or {}
    ch = msg.get("chat") or {}
    if ch.get("id"):
        chats[ch["id"]] = ch
if not chats:
    raise SystemExit("\nNo messages yet. Open the bot in Telegram, send /start, then re-run.")
print("\nchat id(s) found:")
for cid, ch in chats.items():
    who = " ".join(filter(None, [ch.get("first_name"), ch.get("last_name")])) or ch.get("title", "")
    print(f"  TELEGRAM_CHAT_ID={cid}   ({ch.get('type')}  {who})")
print("\nPut that value into .env, and into Railway's variables.")
