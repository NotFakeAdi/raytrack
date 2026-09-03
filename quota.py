"""Daily ceilings on the two commands that cost real money.

A scan reads hundreds of wallets and a wallet check reads one properly; both
spend a Helius allowance that is shared by every chat the bot serves and does
not grow when somebody gets curious. One enthusiastic afternoon in one group
can leave the tracking half unable to price an alert, and that failure lands
somewhere else entirely -- which makes it hard to connect to its cause.

Counted per chat, because a chat is the unit of access everywhere else here: a
code unlocks a chat, the alert pause is per chat, a watch belongs to a chat.

No exemption for the owner. A limit that the person most likely to hit it can
ignore is not a limit, and the shared allowance does not care whose key it is.

The one exception is the chats named in TELEGRAM_CHAT_IDS -- the rooms this was
built for, which were trusted before codes existed and are where the tracking
alerts land anyway.
"""
import json
import os
import time

import config

FILE = config.DATA_DIR / "quota.json"

LIMITS = {
    "scan": int(os.getenv("DAILY_SCANS", "20")),
    "walletcheck": int(os.getenv("DAILY_WALLETCHECKS", "20")),
}

_db: dict = {}


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _load() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save() -> None:
    try:
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_db, f, indent=2)
        os.replace(tmp, FILE)
    except Exception:
        pass  # a count that cannot be written still holds until restart


_db = _load()


def exempt(chat_id) -> bool:
    return bool(config.CHAT_IDS) and chat_id in config.CHAT_IDS


def _row(chat_id) -> dict:
    key = str(chat_id)
    row = _db.get(key)
    if not row or row.get("day") != _today():
        row = {"day": _today()}
        _db[key] = row
    return row


def used(chat_id, kind: str) -> int:
    return int(_row(chat_id).get(kind) or 0)


def remaining(chat_id, kind: str) -> int | None:
    """None means no limit applies here."""
    if exempt(chat_id):
        return None
    return max(0, LIMITS.get(kind, 0) - used(chat_id, kind))


def spend(chat_id, kind: str) -> tuple[bool, int]:
    """Take one from today's allowance. Returns (allowed, left afterwards).

    Counted when the work starts rather than when it finishes: a scan that fails
    halfway has still spent most of what it was going to spend, and refunding it
    would let a failing token be retried without limit.
    """
    if exempt(chat_id):
        return True, -1
    left = remaining(chat_id, kind)
    if left <= 0:
        return False, 0
    row = _row(chat_id)
    row[kind] = int(row.get(kind) or 0) + 1
    _save()
    return True, left - 1


def until_reset() -> str:
    secs = 86400 - (int(time.time()) % 86400)
    h, m = secs // 3600, (secs % 3600) // 60
    return f"{h}h {m}m" if h else f"{m}m"


def denied(kind: str) -> str:
    limit = LIMITS.get(kind, 0)
    return (f"\U0001f6d1 This chat has used all {limit} <code>/{kind}</code> runs for "
            f"today.\n\nThe allowance resets in <b>{until_reset()}</b>.\n\n"
            "<i>Scans and wallet checks share one paid data allowance across every "
            "chat this bot serves, so the cap is what keeps one busy afternoon from "
            "silencing the alerts everywhere else.</i>")
