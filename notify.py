"""Tell the home group when somebody else touches the bot.

The bot is private, handed out by code, and mostly used where its owner is not
watching. Everything worth knowing about that happens in a chat he will never
see: a stranger opening a DM, a code being spent, a group adding it, somebody
finishing setup and starting to scan.

So the events get reported to the rooms in TELEGRAM_CHAT_IDS. Not a log —
specific moments that mean a person did something the owner would want to know
about, written as a sentence rather than a record.

Never reports the owner's own actions, and never reports anything happening
inside the home rooms themselves: those are already visible to the people there,
and a bot narrating a room back to itself is noise.
"""
import asyncio
import html
import time

import config

# Repeats of the same event from the same chat inside this window are dropped.
# Somebody sending /start six times is one person once, not six notices.
DEDUPE_WINDOW = 900
_recent: dict[tuple, float] = {}


def _who(user: dict | None) -> str:
    u = user or {}
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x)
    handle = f"@{u['username']}" if u.get("username") else None
    bits = [b for b in (html.escape(name) if name else None, handle) if b]
    return " · ".join(bits) or f"user {u.get('id', '?')}"


def _where(chat: dict | None) -> str:
    c = chat or {}
    if c.get("type") == "private":
        return "a direct message"
    title = html.escape(str(c.get("title") or "a group"))
    return f"<b>{title}</b>"


def _fresh(key) -> bool:
    now = time.time()
    for k, at in list(_recent.items()):
        if now - at > DEDUPE_WINDOW:
            del _recent[k]
    if key in _recent:
        return False
    _recent[key] = now
    return True


async def report(client, tg, event: str, *, chat: dict | None = None,
                 user: dict | None = None, detail: str = "") -> None:
    """Send one line to the home rooms. Never raises, never blocks the caller."""
    if not config.CHAT_IDS:
        return
    cid = (chat or {}).get("id")
    # Nothing about the home rooms, and nothing the owner did himself.
    if cid in config.CHAT_IDS:
        return
    if (user or {}).get("id") in config.ADMIN_IDS:
        return
    if not _fresh((event, cid, (user or {}).get("id"))):
        return

    icon = {"dm": "💬", "added": "➕", "redeemed": "🔓", "setup": "✅",
            "blocked": "🚫", "left": "👋", "scan": "🔍"}.get(event, "•")
    line = {
        "dm": f"{_who(user)} opened a direct message",
        "added": f"Added to {_where(chat)} by {_who(user)}",
        "redeemed": f"{_who(user)} unlocked {_where(chat)} with a code",
        "setup": f"{_who(user)} finished setup in {_where(chat)}",
        "blocked": f"{_who(user)} tried to use it in {_where(chat)} without a code",
        "left": f"Left {_where(chat)}",
        "scan": f"{_who(user)} ran a scan in {_where(chat)}",
    }.get(event, f"{event} in {_where(chat)}")

    text = f"{icon} {line}"
    if detail:
        text += f"\n<i>{detail}</i>"
    if cid:
        text += f"\n<code>{cid}</code>"

    for home in config.CHAT_IDS:
        try:
            await tg(client, "sendMessage", chat_id=home, text=text,
                     parse_mode="HTML", disable_web_page_preview=True)
        except Exception as e:
            print("[notify]", type(e).__name__, e)


def fire(client, tg, event: str, **kw) -> None:
    """Report without making the caller wait.

    Detached deliberately: this is a courtesy to somebody who is not in the
    room, and it must never slow down or break the thing the person in the room
    actually asked for.
    """
    try:
        asyncio.create_task(report(client, tg, event, **kw))
    except RuntimeError:
        pass  # no loop running (tests, scripts) — nothing to report to anyway
