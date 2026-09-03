"""Whether a chat wants tracked-wallet alerts right now.

Scoped to the tracking half only. Holder audits, wallet checks and token watches
are all things somebody asked for by name in the moment, and pausing them would
mean discarding a reply to a question that was just put. This pauses the half
that speaks without being asked.

Per chat, not global. The bot serves more than one room and the old mute was a
single switch: quietening a group also silenced the DMs, which is not what
anybody pressing it meant.

Persisted, because the old one lived in memory and a redeploy quietly turned
every alert back on. Someone who paused for eight hours and got alerts twenty
minutes later has been told the button does not work.
"""
import json
import os
import time

import config

FILE = config.DATA_DIR / "alertprefs.json"

# Pause lengths offered on the panel. A forever option too, because "until I say
# otherwise" is a real intention and making someone re-press a timer to express
# it is how they end up muting the bot at the Telegram level instead -- which
# nothing here can see or undo.
OFFERS = (("1 hour", 3600), ("8 hours", 28800), ("24 hours", 86400))
FOREVER = 0  # stored as "no expiry" rather than a date far in the future

_db: dict[str, float] = {}


def _load() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            return {str(k): float(v) for k, v in (json.load(f) or {}).items()}
    except Exception:
        return {}


def _save() -> None:
    try:
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_db, f, indent=2)
        os.replace(tmp, FILE)
    except Exception:
        pass  # a preference that cannot be written still holds until restart


_db = _load()


def paused_until(chat_id) -> float | None:
    """None if alerts are on. 0 means paused with no end date."""
    key = str(chat_id)
    if key not in _db:
        return None
    until = _db[key]
    if until and until <= time.time():
        del _db[key]
        _save()
        return None
    return until


def is_paused(chat_id) -> bool:
    return paused_until(chat_id) is not None


def pause(chat_id, seconds: int = FOREVER) -> float:
    _db[str(chat_id)] = (time.time() + seconds) if seconds else 0.0
    _save()
    return _db[str(chat_id)]


def resume(chat_id) -> bool:
    if _db.pop(str(chat_id), None) is None:
        return False
    _save()
    return True


def awake(chat_ids) -> list:
    """The chats an alert should actually go to."""
    return [c for c in chat_ids if not is_paused(c)]
