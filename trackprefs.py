"""Which tracked wallets a chat wants to hear about, and whether it wants to.

The wallet list itself stays one shared registry: the stats, the tiers and the
Helius webhook are all built around a single set of addresses, and forking that
per chat would fork the whole tracker. What is per chat is the SUBSCRIPTION --
which of those wallets this room cares about, and whether it wants messages at
all.

That split keeps the expensive half shared and the opinionated half local. A
room can follow everything, follow a handful it picked, or follow nothing while
still using the audit side.

Nothing is delivered to a chat that has not opted in. A bot added to a group and
left alone stays quiet, which is the polite default and also the honest one:
nobody asked it to start talking.
"""
import json
import os
import time

import config

FILE = config.DATA_DIR / "trackprefs.json"

ALL = "all"        # follow every wallet in the registry, including future ones
CUSTOM = "custom"  # follow only what this chat picked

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


def _default(chat_id) -> dict:
    """What a chat looks like before anyone has chosen anything.

    The rooms named in TELEGRAM_CHAT_IDS are the ones this was built for and
    were receiving alerts before any of this existed, so they keep receiving
    them. Everywhere else starts silent and opted out.
    """
    grandfathered = bool(config.CHAT_IDS) and chat_id in config.CHAT_IDS
    return {"mode": ALL, "wallets": [], "alerts": grandfathered,
            "onboarded": grandfathered}


def prefs(chat_id) -> dict:
    return {**_default(chat_id), **_db.get(str(chat_id), {})}


def is_onboarded(chat_id) -> bool:
    return prefs(chat_id).get("onboarded", False)


def wants_alerts(chat_id) -> bool:
    p = prefs(chat_id)
    return bool(p.get("alerts")) and p.get("onboarded")


def follows(chat_id, wallet: str) -> bool:
    p = prefs(chat_id)
    if not (p.get("alerts") and p.get("onboarded")):
        return False
    if p.get("mode") == ALL:
        return True
    return wallet in (p.get("wallets") or [])


def followed(chat_id) -> list[str] | None:
    """The chat's own list, or None when it follows everything."""
    p = prefs(chat_id)
    return None if p.get("mode") == ALL else list(p.get("wallets") or [])


def set_prefs(chat_id, **fields) -> dict:
    row = {**_db.get(str(chat_id), {}), **fields}
    _db[str(chat_id)] = row
    _save()
    return prefs(chat_id)


def onboard(chat_id, keep: bool, alerts: bool, seed: list[str]) -> dict:
    """Answer the question asked when a chat first unlocks.

    keep=False starts the room empty rather than deleting anything: the wallets
    are shared, and one room clearing its own list must not take them away from
    another.
    """
    return set_prefs(chat_id, onboarded=True, alerts=alerts,
                     mode=ALL if keep else CUSTOM,
                     wallets=[] if keep else list(seed or []))


def follow(chat_id, wallet: str) -> bool:
    """Add one wallet to this chat's list, switching it off "everything" if
    needed -- picking a wallet is how somebody says they want a subset."""
    p = prefs(chat_id)
    wallets = list(p.get("wallets") or [])
    if p.get("mode") == ALL:
        return False  # already following it, by definition
    if wallet in wallets:
        return False
    wallets.append(wallet)
    set_prefs(chat_id, mode=CUSTOM, wallets=wallets)
    return True


def unfollow(chat_id, wallet: str, everything: list[str]) -> bool:
    """Drop one wallet here only.

    A chat following everything that removes one is really saying "everything
    except this", so the list is materialised at that moment and the wallet
    taken out of it. Otherwise the next wallet added globally would silently
    re-add the one they just removed.
    """
    p = prefs(chat_id)
    wallets = list(everything) if p.get("mode") == ALL else list(p.get("wallets") or [])
    if wallet not in wallets:
        return False
    wallets.remove(wallet)
    set_prefs(chat_id, mode=CUSTOM, wallets=wallets)
    return True


def chats_following(wallet: str, chat_ids) -> list:
    return [c for c in chat_ids if follows(c, wallet)]


def touched(chat_id) -> float:
    return float(_db.get(str(chat_id), {}).get("at") or 0)


def stamp(chat_id) -> None:
    set_prefs(chat_id, at=time.time())
