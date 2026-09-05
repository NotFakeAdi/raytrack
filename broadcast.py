"""Nothing goes out to other people's chats without being shown first.

The bot has two kinds of outbound message. One is an answer: somebody typed a
command and the reply goes back to them. The other is the bot speaking on its
own, to rooms full of people who did not ask -- a lockdown notice, an
explanation of why commands are not working, whatever the next one turns out to
be. The second kind is the one worth a second pair of eyes, and it went out to
thirteen chats before anybody saw it.

So it queues instead. A proposal is written, the owner gets it as a direct
message with the exact text and the exact list of rooms, and nothing moves
until they press the button. Rejecting is one press and needs no reason.

Held on disk rather than in memory: a redeploy between proposing and approving
is ordinary, and a queue that forgets across one is a queue nobody trusts.
"""
import json
import os
import time

import config

FILE = config.DATA_DIR / "broadcasts.json"

# How long a proposal waits before it is not worth sending. A day: the news in
# these is about the state of the bot right now, and approving yesterday's
# explanation tomorrow tells people something that is no longer true.
TTL = 86400

_db: dict = {}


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
        pass


_db = _load()


def _prune() -> None:
    now = time.time()
    for k, row in list(_db.items()):
        if now - (row.get("at") or 0) > TTL and row.get("state") == "pending":
            row["state"] = "expired"
        if now - (row.get("at") or 0) > 7 * 86400:
            del _db[k]


def propose(kind: str, text: str, chats: list, note: str = "") -> str:
    """Queue one outbound message. Returns the id the buttons carry."""
    global _db
    _db = _load()
    _prune()
    # Short, because it rides in callback data alongside a verb and a prefix --
    # but unique, which the clock alone is not: two proposals made in the same
    # second took the same id, and the second quietly replaced the first, so
    # approving what you had read sent something else.
    import secrets
    while True:
        bid = f"{int(time.time()) % 100000:05d}{secrets.choice('abcdefghjkmnpqrstuvwxyz')}"
        if bid not in _db:
            break
    _db[bid] = {"kind": kind, "text": text, "chats": [int(c) for c in chats],
                "note": note, "at": int(time.time()), "state": "pending"}
    _save()
    return bid


def get(bid: str) -> dict | None:
    return _load().get(str(bid))


def pending() -> list[dict]:
    _prune()
    return [{"id": k, **v} for k, v in sorted(_load().items())
            if v.get("state") == "pending"]


def settle(bid: str, state: str, by=None, sent: int = 0) -> dict | None:
    """Mark a proposal decided. Claims it first, so two taps cannot both send."""
    global _db
    _db = _load()
    row = _db.get(str(bid))
    if not row or row.get("state") != "pending":
        return None
    row.update(state=state, by=by, decidedAt=int(time.time()), sent=sent)
    _save()
    return row


def card(bid: str, row: dict) -> str:
    """The proposal, as the owner sees it: what, to whom, and the text itself."""
    n = len(row.get("chats") or [])
    where = "chat" if n == 1 else "chats"
    L = [f"📤 <b>Send this to {n} {where}?</b>",
         f"<i>{row.get('note') or row.get('kind')}</i>", ""]
    # Quoted so the message being proposed cannot be mistaken for the bot
    # talking to the owner, which matters when the text is itself an
    # instruction ("use /price@phookabot").
    L.append("<blockquote>" + (row.get("text") or "") + "</blockquote>")
    L += ["", "<i>Nothing has been sent. This waits a day, then lapses.</i>"]
    return "\n".join(L)[:4096]


def keyboard(bid: str, n: int) -> dict:
    return {"inline_keyboard": [
        [{"text": f"✅ Send to {n}", "callback_data": f"bc|ok|{bid}"},
         {"text": "🚫 Discard", "callback_data": f"bc|no|{bid}"}],
        [{"text": "👀 Where exactly", "callback_data": f"bc|who|{bid}"}]]}


def recipients(row: dict, names: dict | None = None) -> str:
    names = names or {}
    lines = [f"• {names.get(str(c)) or c}" for c in (row.get("chats") or [])[:30]]
    extra = len(row.get("chats") or []) - len(lines)
    return ("<b>Going to</b>\n" + "\n".join(lines)
            + (f"\n<i>and {extra} more</i>" if extra > 0 else ""))
