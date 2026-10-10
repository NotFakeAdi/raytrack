"""Who may use the bot.

The unit of access is a CHAT, not a person. In a group everyone can read the
replies, so gating individuals there would be theatre — one authorised member
turns the bot on for the whole room. A code unlocks the chat it is redeemed in:
a private chat unlocks that one person, a group unlocks that group.

State lives under DATA_DIR, which matters more here than anywhere else in the
app: if DATA_DIR is not a mounted volume, every redeploy locks every chat out
again and the codes come back unused. /status warns when that is the case.

TELEGRAM_CHAT_IDS still works and is checked first, so chats that were allowed
by environment before codes existed keep working without redeeming anything.
"""
import json
import os
import secrets
import time

import config

FILE = config.DATA_DIR / "access.json"

# The codes minted for the bot this replaced. Seeded on first boot so the ones
# already handed out keep working — they were given to people on the
# understanding they would, and quietly invalidating them would be worse than
# not having ported the feature at all.
SEED_CODES = [
    "JX8L-7ZJ7", "QHKZ-2L3F", "SKWB-K3JQ", "HJDR-84KC", "BBVB-HPDN",
    "7QT3-S46J", "9KP7-PJJZ", "S4PF-JMM4", "H5V4-QM4D", "8R4X-ZZWD",

    # Minted 2026-09-04. Seeds are topped up on every boot, so a batch added
    # here reaches a running deployment on its next restart -- which is the only
    # way to hand out codes without shell access to the volume.
    "KNRS-GRPQ", "RLRH-Z7Z3", "58L6-PCSX", "WNKH-GYXG", "PSGV-VQS3",
    "YJWH-QWFY", "JQ8B-KNZR", "PN92-HL7Y", "TFR8-DKQQ", "4XLM-5SYK",
    "G6CD-KQML", "CFYG-RV5R", "3BRJ-6G2W", "PD4K-HWYT", "6TXL-Y22W",
    "TJ27-67XD", "8GN4-H9BM", "D8Z5-277B", "DWTM-BL4J", "7Z8P-5K68",
    "6TF8-9VYT", "3S5V-YDZN", "TGPJ-4VJZ", "RR3F-2M5B", "TFDS-KBRJ",
    "MXZT-86PL", "DCGM-9Z39", "PVKJ-8QT9", "T6QY-HN62", "7CWD-7MPT",
    "QZ63-7X44", "P679-YRKJ", "LMHP-RBDX", "85ZD-HY7Q", "JV6Q-47GH",
    "5NMT-K56Y", "DYF9-ZVP2", "RTW2-CVV3", "MN66-FBHQ", "NZZP-FQYW",
    "SQ37-JR3G", "S3DS-FDQS", "FHQP-R54R", "W7P6-VSPD", "HF26-S3SY",
    "P5PG-4TZJ", "MB8F-C9CS", "C7R5-X86P", "RQ2F-LHNY", "25PD-C6RD",
]

# Unambiguous by construction: no vowels, so nothing spells a word, and no 0/O
# or 1/I, which are the characters people mistype reading a code aloud.
ALPHABET = "23456789BCDFGHJKLMNPQRSTVWXYZ"

_EMPTY = {"chats": {}, "codes": {}, "greeted": {}, "leaving": {}, "meta": {}}


BACKUP = FILE.with_suffix(".bak")


def _seeded() -> dict:
    return {"chats": {}, "codes": {c: {"uses": 1, "created": 0, "note": "seed"}
                                   for c in SEED_CODES}}


def _load() -> dict:
    """Read the allowlist, and be careful about what counts as a first boot.

    Seeding on any read failure was reissuing spent codes. A truncated write or
    a half-written file is not a fresh install, but it looked like one, and
    every code that had been handed out and used came back valid -- which is the
    one thing a single-use code must never do.

    So: the live file, then the backup of the last good write, and only a
    genuine absence of both seeds. If both exist and neither parses, start
    locked and say so loudly. An access list that fails open is worse than one
    that fails shut, because nobody notices.
    """
    for path in (FILE, BACKUP):
        try:
            with open(path, encoding="utf-8") as f:
                return {**_EMPTY, **json.load(f)}
        except FileNotFoundError:
            continue
        except Exception as e:
            print(f"[access] {path.name} is unreadable ({type(e).__name__})")

    if FILE.exists() or BACKUP.exists():
        print("[access] WARNING: access state exists but could not be read. "
              "Starting locked rather than reissuing every code.")
        return {"chats": {}, "codes": {}}
    return _seeded()


def _save(db: dict) -> None:
    """Written to a temporary file and renamed, so a crash mid-write cannot
    leave a half-written allowlist. The previous good copy is kept alongside:
    the rename is atomic, but the file it replaces can still be lost to a
    truncated volume, and a spare costs nothing."""
    tmp = FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2)
    os.replace(tmp, FILE)
    # The backup is written AFTER, so it holds what was just saved rather than
    # what was there before. Copying the old file first made the backup one
    # write stale: restoring it after a corrupt read brought back the state
    # from before the last redeem, which un-spent a code that had been used.
    # A regression test found this; the version it replaced looked correct.
    try:
        with open(BACKUP, "w", encoding="utf-8") as f:
            json.dump(db, f, indent=2)
    except Exception:
        pass


_db = _load()

# Top up with any seed code the file has never seen.
#
# Seeding only ever happened on a first boot, so a code added to SEED_CODES
# could not reach a deployment that already had a file -- and there is no shell
# on the volume to put one there by hand. Codes already present keep whatever
# state they have, so a spent one stays spent: only genuinely new ones appear.
_fresh = [c for c in SEED_CODES if c not in _db.get("codes", {})]
if _fresh or not FILE.exists():
    for c in _fresh:
        _db.setdefault("codes", {})[c] = {"uses": 1, "created": 0, "note": "seed"}
    _save(_db)
    if _fresh:
        print(f"[access] {len(_fresh)} new code(s) added from the seed list")


def is_admin(user_id) -> bool:
    return user_id in config.ADMIN_IDS


# Chats allowed for the life of this process, without a code and without being
# written to disk. Discord's unit of ownership is a server rather than a
# channel, so DISCORD_GUILD_IDS names servers and the bot registers each
# channel here as it meets one. Not persisted on purpose: it is derived from the
# environment, so it should disappear when the environment changes.
_session_allowed: set[int] = set()


def allow_chat(chat_id) -> None:
    try:
        _session_allowed.add(int(chat_id))
    except (TypeError, ValueError):
        pass


def lockdown_on() -> bool:
    return bool((_db.get("meta") or {}).get("lockdown"))


def set_lockdown(on: bool) -> None:
    global _db
    _db = _load()
    _db.setdefault("meta", {})["lockdown"] = bool(on)
    _save(_db)


def is_allowed(chat_id) -> bool:
    # Lockdown closes everywhere except the home rooms, which is where the
    # switch has to be operated from and where the alerts still need to land.
    if lockdown_on() and not (config.CHAT_IDS and chat_id in config.CHAT_IDS):
        return False

    # Environment allowlist first, so chats served before codes existed are
    # grandfathered in rather than being locked out by an upgrade.
    if config.CHAT_IDS and chat_id in config.CHAT_IDS:
        return True
    try:
        if int(chat_id) in _session_allowed:
            return True
    except (TypeError, ValueError):
        pass
    return str(chat_id) in _db["chats"]


def _word(n: int = 4) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(n))


def mint(note: str = "") -> str:
    global _db
    _db = _load()
    code = f"{_word()}-{_word()}"
    _db["codes"][code] = {"uses": 1, "created": int(time.time()), "note": note}
    _save(_db)
    return code


def redeem(code: str, chat: dict) -> tuple[bool, str]:
    """Re-reads first: codes can be minted by another process or seeded on boot,
    and an in-memory copy from start-up would reject one sitting in the file.

    Returns a reason rather than a bare false, because "that code is used up"
    and "that code was never real" should not read the same to someone handed a
    code a friend already redeemed.
    """
    global _db
    _db = _load()
    key = str(code).strip().upper()
    entry = _db["codes"].get(key)
    if not entry:
        return False, "unknown"
    if entry.get("uses", 0) <= 0:
        return False, "spent"

    cid = str(chat.get("id"))
    if cid in _db["chats"]:
        return False, "already"

    entry["uses"] -= 1
    _db["chats"][cid] = {
        "title": chat.get("title") or chat.get("username") or chat.get("first_name") or cid,
        "type": chat.get("type"),
        "added": int(time.time()),
        "viaCode": key,
    }
    _save(_db)
    return True, "ok"


def greeted(chat_id) -> bool:
    """Whether this chat has ever had the introduction.

    Tracked for locked chats too, which is why it does not live alongside the
    unlocked ones: the whole point is to say hello once to somebody who cannot
    use the bot yet, and then stop repeating it at them.
    """
    return str(chat_id) in (_db.get("greeted") or {})


def mark_greeted(chat_id) -> None:
    _db.setdefault("greeted", {})[str(chat_id)] = int(time.time())
    _save(_db)


def has_agreed(chat_id) -> bool:
    """A code opens the door; this is the step through it.

    Redeeming proves somebody was given access. It does not mean they have been
    told what the thing does, what it is not, or what it costs -- and a bot that
    starts scanning and alerting the moment a code lands has told them none of
    it.
    """
    # Chats allowed by environment are treated as already through it. They were
    # serving before any of this existed and were never asked, and there is no
    # row for them to record an answer in -- so gating them would have left the
    # rooms this was built for stuck on "nearly there" with a button that could
    # not write anywhere.
    if config.CHAT_IDS and chat_id in config.CHAT_IDS:
        return True
    return bool((_db.get("chats") or {}).get(str(chat_id), {}).get("agreed"))


def set_agreed(chat_id) -> None:
    global _db
    _db = _load()
    # Created if missing rather than dropped. Anything that got far enough to
    # press the button has agreed, and losing that to a bookkeeping gap would
    # put it back at the start with no way forward.
    row = _db.setdefault("chats", {}).setdefault(
        str(chat_id), {"title": str(chat_id), "added": int(time.time())})
    row["agreed"] = int(time.time())
    _save(_db)


# ------------------------------------------------------------- departures --
#
# A bot can always remove itself from a group -- leaveChat needs no permission
# from anyone, which is what makes this possible for someone who owns the bot
# but is only a member of the room.

def schedule_leave(chat_id, seconds: int, by=None) -> int:
    global _db
    _db = _load()
    at = int(time.time()) + int(seconds)
    _db.setdefault("leaving", {})[str(chat_id)] = {"at": at, "by": by}
    _save(_db)
    return at


def cancel_leave(chat_id) -> bool:
    global _db
    _db = _load()
    if str(chat_id) not in (_db.get("leaving") or {}):
        return False
    del _db["leaving"][str(chat_id)]
    _save(_db)
    return True


def leaving_at(chat_id) -> int | None:
    row = (_db.get("leaving") or {}).get(str(chat_id))
    return int(row["at"]) if row else None


def due_departures() -> list[int]:
    now = time.time()
    return [int(c) for c, v in (_load().get("leaving") or {}).items()
            if v.get("at", 0) <= now and str(c).lstrip("-").isdigit()]


def forget(chat_id) -> None:
    """Everything this chat had: its access, its schedule, its greeting.

    Leaving is a full exit rather than a pause. Re-adding the bot afterwards
    starts from the top and needs a new code, which is the point -- otherwise a
    room could remove it and pull it straight back in with nothing reset.
    """
    global _db
    _db = _load()
    for bucket in ("chats", "leaving", "greeted"):
        (_db.get(bucket) or {}).pop(str(chat_id), None)
    _save(_db)


def revoke(chat_id) -> bool:
    global _db
    _db = _load()
    if str(chat_id) not in _db["chats"]:
        return False
    del _db["chats"][str(chat_id)]
    _save(_db)
    return True


# Written at most this often per chat. Recording every command would mean a
# file write per message, which is a lot of disk for a timestamp nobody reads
# more precisely than "today".
TOUCH_INTERVAL = 300


def touch(chat_id, name: str | None = None) -> None:
    """Note that this chat used the bot just now."""
    row = (_db.get("chats") or {}).get(str(chat_id))
    if row is None:
        return
    now = int(time.time())
    row.setdefault("firstSeen", now)
    if name and not row.get("who"):
        row["who"] = name
    if now - int(row.get("lastSeen") or 0) < TOUCH_INTERVAL:
        row["lastSeen"] = now      # in memory only, until the interval passes
        return
    row["lastSeen"] = now
    _save(_db)


def dm_chats() -> list[dict]:
    """Private chats that have unlocked the bot, most recently active first."""
    rows = [{"id": k, **v} for k, v in (_load().get("chats") or {}).items()
            if v.get("type") == "private"]
    return sorted(rows, key=lambda r: -(r.get("lastSeen") or r.get("added") or 0))


def told(chat_id, what: str) -> int:
    """When this chat was last told `what`, as a timestamp, or 0."""
    return int(((_db.get("told") or {}).get(str(chat_id)) or {}).get(what) or 0)


def mark_told(chat_id, what: str) -> None:
    global _db
    _db = _load()
    _db.setdefault("told", {}).setdefault(str(chat_id), {})[what] = int(time.time())
    _save(_db)


def chats() -> list[dict]:
    return [{"id": k, **v} for k, v in _load()["chats"].items()]


def unused_codes() -> list[str]:
    return [c for c, v in _load()["codes"].items() if v.get("uses", 0) > 0]


def owner_link(owner: str) -> str:
    """How to point at the person who hands out codes, on this platform.

    Telegram has a t.me link for every handle. Discord has none -- a username
    is not addressable -- so a numeric id becomes a real mention and a bare
    handle stays a bare handle rather than a dead link.
    """
    if not config.IS_DISCORD:
        return f'<a href="https://t.me/{owner}">@{owner}</a>'
    if config.BOT_OWNER_ID.isdigit():
        return f"<@{config.BOT_OWNER_ID}>"
    return f"<b>@{owner}</b>"


def locked_message(chat: dict, owner: str) -> str:
    """What a locked chat is told. Named after the owner rather than a generic
    "ask for access", because the next question is always who to ask.

    CARD SYSTEM v3 (PANEL). It was a hand-built v2 string, and every caller
    appended `intro.address_hint` after it -- a stray italic paragraph below
    the card's own closing line. The hint is this card's own "In groups"
    section now, from the chat it is handed (left out in a DM, on Discord,
    and when the bot reads every message)."""
    from audit import cardkit as kit
    import intro
    group = chat.get("type") != "private"
    where = ("this channel" if config.IS_DISCORD else "this group") if group \
        else "your DMs"
    cmd = kit.esc(f"{config.DISCORD_PREFIX}redeem" if config.IS_DISCORD
                  else "/redeem")
    return kit.card(
        kit.head("locked", slot_html="Phooka Wallets"),
        top=[f"The bot is locked in {where}. Tracked-wallet alerts, and "
             "holder audits for any Solana token."],
        sections=[
            kit.section(f"To unlock {where}",
                        f"1. Ask {owner_link(owner)} for a code",
                        f"2. Send <code>{cmd} YOUR-CODE</code> "
                        + ("right here" if group else "here")),
            intro.hint_section(chat.get("type")),
        ],
        foot=[kit.meta(bits=["A code unlocks the chat it is redeemed in"
                             + (", so one code covers everyone here"
                                if group else "")])],
        budget=kit.PANEL, name="access.locked_message")
