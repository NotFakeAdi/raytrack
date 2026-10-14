"""Manually tracked wallets, owned by ONE person in ONE chat.

Replaces the per-chat follow list in `trackprefs`, which was a subscription
to a shared registry of eighty-nine wallets somebody else picked. Three things
were wrong with that and all three were reported:

* Ownership was the ROOM. A new member of a group saw -- and was alerted by --
  whatever anybody else in it had added, and "Follow all 84" was one tap away
  for everybody.
* A new chat started from the registry, not from nothing, so the default was
  somebody else's list.
* `/add` put the wallet into the shared registry with a tier, which made a
  name somebody typed look like a quality judgement.

Now the key is `chat_id:user_id`. In a DM those are the same person; in a group
each member has a separate list that nobody else in the group can list, count,
name or be alerted by. Everything starts empty, and nothing here ever reads
the old registry to decide what somebody tracks.

A wallet here is a NAMED WALLET. It has no tier: identity somebody typed and a
classification the bot derived are different facts, and this file only holds
the first. Tracking and alerts are separate switches and both start OFF --
naming a wallet is not asking to be interrupted by it.

Alerts for a list kept in a group are delivered to the owner's DM. A message
posted in the group would show everybody else in it the wallet, its name and
what it did, which is exactly what per-person ownership exists to prevent.

`activated` is stamped whenever alerts are switched on, and `v` bumps on every
change. Delivery refuses anything that happened before the activation, so
switching alerts on never replays what the wallet did while they were off.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time

import config

FILE = config.DATA_DIR / "personal_wallets.json"
NAME_MAX = 32

B58 = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
EVM = re.compile(r"^0x[0-9a-fA-F]{40}$")

_lock = threading.Lock()
_db: dict[str, dict[str, dict]] = {}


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
            json.dump(_db, f, indent=1)
        os.replace(tmp, FILE)
    except Exception as e:
        print("[personal] could not save:", type(e).__name__, str(e)[:80])


_db = _load()


def reload() -> None:
    global _db
    with _lock:
        _db = _load()


def _lists() -> list[tuple[str, dict]]:
    """A SNAPSHOT of every list: [(owner key, {address: entry})], each list
    copied. Every reader that walks the store walks this, never `_db`.

    The writers mutate `_db` and its lists under `_lock`, but the readers
    run from worker threads and the webhook loop without it: a concurrent
    /add while `tracked_since` walked `_db.values()` raised "dictionary
    changed size during iteration", which `wallet_terminal.tracked_of`
    swallowed to None -- a tracked wallet judged as untracked, its periods
    as `alerted_buys_only`. `list()` and `dict()` of a dict copy in one C
    call (no Python runs between items, so no thread can interleave), and
    the lock is not taken: `_save` writes the file while holding it, and a
    reader on the event loop must not wait on a disk write."""
    return [(k, dict(own or {})) for k, own in list(_db.items())]


def key(chat_id, user_id) -> str:
    return f"{int(chat_id)}:{int(user_id)}"


def chain_of(address: str) -> str | None:
    """`solana`, `evm`, or None for something that is not an address.

    An EVM address is the same on all four EVM chains this bot covers, so it
    is stored as `evm` rather than guessed at.
    """
    a = (address or "").strip()
    if EVM.match(a):
        return "evm"
    if B58.match(a):
        return "solana"
    return None


def norm(address: str) -> str:
    """EVM lower-cased, Solana never (it is case-sensitive base58)."""
    a = (address or "").strip()
    return a.lower() if EVM.match(a) else a


def clean_name(raw) -> str:
    name = " ".join(str(raw or "").split())[:NAME_MAX]
    # Angle brackets and ampersands would be HTML on a card. Escaped at render
    # too; stripped here so a stored name is never markup.
    return name.replace("<", "").replace(">", "").replace("&", "and")


def listing(chat_id, user_id) -> list[tuple[str, dict]]:
    """This person's wallets in this chat, oldest first."""
    own = dict(_db.get(key(chat_id, user_id)) or {})
    return sorted(own.items(), key=lambda kv: (kv[1].get("added") or 0, kv[0]))


def get(chat_id, user_id, address: str) -> dict | None:
    return (_db.get(key(chat_id, user_id)) or {}).get(norm(address))


def add(chat_id, user_id, address: str, name=None) -> tuple[bool, str, dict | None]:
    """Save or rename a named wallet. Idempotent.

    Returns (ok, outcome, entry) where outcome is `added`, `renamed`,
    `unchanged` or the reason it was refused.
    """
    chain = chain_of(address)
    if not chain:
        return False, "not a Solana or EVM address", None
    addr = norm(address)
    name = clean_name(name)
    with _lock:
        own = _db.setdefault(key(chat_id, user_id), {})
        cur = own.get(addr)
        if cur is None:
            own[addr] = {"name": name, "chain": chain, "tracking": False,
                         "alerts": False, "added": int(time.time()),
                         "activated": None, "v": 1}
            _save()
            return True, "added", dict(own[addr])
        if name and name != cur.get("name"):
            cur["name"] = name
            cur["v"] = int(cur.get("v") or 0) + 1
            _save()
            return True, "renamed", dict(cur)
        return True, "unchanged", dict(cur)


def remove(chat_id, user_id, address: str) -> bool:
    with _lock:
        own = _db.get(key(chat_id, user_id)) or {}
        if own.pop(norm(address), None) is None:
            return False
        if not own:
            _db.pop(key(chat_id, user_id), None)
        _save()
        return True


def remove_all(chat_id, user_id) -> int:
    with _lock:
        n = len(_db.pop(key(chat_id, user_id), None) or {})
        if n:
            _save()
        return n


def set_state(chat_id, user_id, address: str, *, tracking=None,
              alerts=None) -> dict | None:
    """Flip tracking and/or alerts. Alerts need tracking; stopping tracking
    stops alerts. Switching alerts ON stamps a new activation."""
    with _lock:
        cur = (_db.get(key(chat_id, user_id)) or {}).get(norm(address))
        if cur is None:
            return None
        was_tracking = bool(cur.get("tracking"))
        if tracking is not None:
            cur["tracking"] = bool(tracking)
            if not tracking:
                cur["alerts"] = False
        if alerts is not None:
            if alerts and not cur.get("alerts"):
                cur["activated"] = int(time.time())
            cur["alerts"] = bool(alerts)
            if alerts:
                cur["tracking"] = True
        # When the webhook started streaming it: the start of the window its
        # trades are complete over. `added` is when it was NAMED, which can be
        # weeks before anybody switched tracking on.
        if cur.get("tracking") and not was_tracking:
            cur["tracked_since"] = int(time.time())
        cur["v"] = int(cur.get("v") or 0) + 1
        _save()
        return dict(cur)


def set_prefs(chat_id, user_id, address: str, *, alerts_on=None,
              thresholds=None, alerts_offered=None) -> dict | None:
    """Which alert categories this entry wants, and its own USD bars.

    `alerts_on` is a list of category keys (`trackprefs.ALERT_KINDS`); an
    entry WITHOUT it is a list made before categories existed and keeps the
    behaviour it always had (buys, and sells where the chat asked for them).
    `thresholds` is {min_*_usd: dollars}; a key absent means "the room's".
    Validation is the caller's (`services/tracked_wallets`); this stores."""
    with _lock:
        cur = (_db.get(key(chat_id, user_id)) or {}).get(norm(address))
        if cur is None:
            return None
        if alerts_on is not None:
            cur["alerts_on"] = list(alerts_on)
        # The categories the person was SHOWN when they chose -- what makes
        # an unticked box a choice rather than a category added since
        # (`trackprefs.kinds_on`).
        if alerts_offered is not None:
            cur["alerts_offered"] = list(alerts_offered)
        if thresholds is not None:
            cur["thresholds"] = dict(thresholds)
        cur["v"] = int(cur.get("v") or 0) + 1
        _save()
        return dict(cur)


def entries() -> list[dict]:
    """Every entry, with its owner -- for the admin view only. Callers that
    show anything to a person must filter to that person's own lists."""
    out = []
    for k, own in _lists():
        try:
            chat_id, user_id = (int(x) for x in k.split(":"))
        except ValueError:
            continue
        for addr, e in own.items():
            out.append({**e, "address": addr, "chat_id": chat_id,
                        "user_id": user_id})
    return out


def tracked_since(address: str) -> int | None:
    """The earliest moment anybody's tracking of `address` began, or None
    when nobody tracks it. Lists from before the stamp existed answer with
    when the wallet was saved -- the closest thing they recorded."""
    addr = norm(address)
    starts = []
    for _k, own in _lists():
        e = own.get(addr)
        if e and e.get("tracking"):
            t = e.get("tracked_since") or e.get("added")
            if t:
                starts.append(int(t))
    return min(starts) if starts else None


# ------------------------------------------------------------- the rooms --
#
# Tracking may ONLY reach the designated rooms: the home room(s) in
# TELEGRAM_CHAT_IDS and the owner's Godfather group. Discovered from
# configuration, never typed -- a dashboard field that accepted a chat id
# would be somebody else's group receiving the owner's wallets.

def tracking_rooms() -> list[dict]:
    """[{id, label}] -- the home rooms, then the Godfather group, deduped."""
    out: list[dict] = []
    seen: dict[int, dict] = {}
    # The FIRST home room only. The owner, 2026-10-10, over a dropdown
    # offering "Home (Godfather group)" and "Home 2": "there is no home 2".
    # A further TELEGRAM_CHAT_IDS entry still receives home alerts; it is
    # not offered as a place to send a tracked wallet's cards.
    homes = list(getattr(config, "CHAT_IDS", None) or [])[:1]
    for i, cid in enumerate(homes):
        try:
            c = int(cid)
        except (TypeError, ValueError):
            continue
        if c in seen:
            continue
        row = {"id": c, "label": "Home", "kind": "home"}
        seen[c] = row
        out.append(row)
    gf = getattr(config, "GODFATHER_CHAT_ID", None)
    if gf:
        g = int(gf)
        if g in seen:
            seen[g]["label"] += " (Godfather group)"
            seen[g]["kind"] = "home+godfather"
        else:
            row = {"id": g, "label": "Godfather", "kind": "godfather"}
            seen[g] = row
            out.append(row)
    # Further tracking groups (config.TRACKING_GROUP_IDS), named by their
    # Telegram title when the bot has seen it -- an id is not a name.
    titles: dict = {}
    try:
        import access
        titles = {int(c["id"]): (c.get("title") or c.get("name"))
                  for c in access.chats() if c.get("id") is not None}
    except Exception:                                        # noqa: BLE001
        titles = {}
    for cid in getattr(config, "TRACKING_GROUP_IDS", None) or []:
        try:
            c = int(cid)
        except (TypeError, ValueError):
            continue
        if c in seen:
            continue
        title = titles.get(c)
        row = {"id": c, "label": f"{title} (tracking group)" if title
               else "Tracking group", "kind": "tracking"}
        seen[c] = row
        out.append(row)
    return out


def tracking_room_ids() -> set[int]:
    return {r["id"] for r in tracking_rooms()}


def is_tracking_room(chat_id) -> bool:
    try:
        return int(chat_id) in tracking_room_ids()
    except (TypeError, ValueError):
        return False


def tracked_addresses(chain: str | None = "solana") -> set[str]:
    """Every address somebody is actively tracking. Feeds the webhook."""
    out = set()
    for _k, own in _lists():
        for addr, e in own.items():
            if e.get("tracking") and (chain is None or e.get("chain") == chain):
                out.add(addr)
    return out


def recipients(address: str, ts: int | None = None) -> list[dict]:
    """Who should hear about `address`, one entry per delivery chat.

    Only entries with tracking AND alerts on, and -- when `ts` is given --
    only those whose alerts were switched on before the event happened.

    Delivered where the wallet was tracked (.176): a DM entry to the DM, a
    group entry to the GROUP. It went to the owner's DM, and the owner asked
    for the group -- "if I track a wallet in a group, it works in the group".
    Two members tracking one wallet in one group make one message there.
    """
    addr = norm(address)
    out: dict[int, dict] = {}
    for k, own in _lists():
        e = own.get(addr)
        if not e or not (e.get("tracking") and e.get("alerts")):
            continue
        if ts is not None and int(e.get("activated") or 0) > int(ts):
            continue
        chat_id, user_id = (int(x) for x in k.split(":"))
        deliver = chat_id
        # The entry's own categories and bars ride with it, so the gate in
        # `alerts.deliver` decides per person without reading this store
        # again. Two members tracking one wallet in one group make one
        # message there, and the first entry's choices decide it -- the same
        # rule the header's name has always followed.
        out.setdefault(deliver, {"deliver_to": deliver, "chat_id": chat_id,
                                 "user_id": user_id, "name": e.get("name") or "",
                                 "v": e.get("v"), "activated": e.get("activated"),
                                 "alerts_on": (list(e["alerts_on"])
                                               if e.get("alerts_on") is not None
                                               else None),
                                 "alerts_offered": (list(e["alerts_offered"])
                                                    if e.get("alerts_offered")
                                                    is not None else None),
                                 "thresholds": dict(e.get("thresholds") or {})})
    return list(out.values())


def names_of(address: str) -> list[str]:
    """Every name somebody gave this wallet in their own list, distinct,
    oldest list first -- the names only, never whose list or which chat.

    For the owner's wallet page (section 37's identity): a name a member
    chose is that member's label and is never made canonical
    (`data/nicknames` is), so the page shows it as "tracked as", beside the
    nickname rather than instead of it."""
    addr = norm(address)
    out: list[str] = []
    for _k, own in _lists():
        n = ((own or {}).get(addr) or {}).get("name")
        if n and n not in out:
            out.append(n)
    return out


def still_wants(r: dict, address: str) -> bool:
    """The final recheck, one step before the send: is the entry that made
    this recipient still there, still alerting, and the same activation?"""
    e = get(r["chat_id"], r["user_id"], address)
    return bool(e and e.get("tracking") and e.get("alerts")
                and e.get("activated") == r.get("activated"))


def _lists_in(chat_ids):
    want = {int(c) for c in chat_ids or () if str(c).lstrip("-").isdigit()}
    for k, own in _lists():
        try:
            chat = int(k.split(":")[0])
        except (ValueError, IndexError):
            continue
        if chat in want:
            yield own


def names_in(chat_ids, addresses) -> dict:
    """{address: name} from the lists KEPT IN these chats only.

    A card posted in a room may name a wallet the way that room's own lists
    name it -- never the way somebody's DM list does: a DM nickname printed
    in a group would tell the group what that person tracks (`.154`).
    First name found wins; unnamed wallets are absent."""
    wanted = {norm(a): a for a in addresses or () if a}
    out: dict = {}
    for own in _lists_in(chat_ids):
        for addr, e in own.items():
            if addr in wanted and e.get("name") and wanted[addr] not in out:
                out[wanted[addr]] = e["name"]
    return out


def tracking_in(chat_ids, chain: str | None = "solana") -> set[str]:
    """Every wallet with tracking ON in a list kept in these chats -- the
    wallets a room can already see it tracks, alerts switched on or not."""
    out = set()
    for own in _lists_in(chat_ids):
        for addr, e in own.items():
            if e.get("tracking") and (chain is None or e.get("chain") == chain):
                out.add(addr)
    return out


def counts() -> dict:
    """Aggregate only -- for the admin view and /health. Never per person."""
    lists = [own for _k, own in _lists() if own]
    entries = [e for own in lists for e in own.values()]
    return {"owners": len(lists), "wallets": len(entries),
            "tracking": sum(1 for e in entries if e.get("tracking")),
            "alerting": sum(1 for e in entries if e.get("alerts"))}
