"""Where messages can go -- discovered, never typed.

§7. The operator does not enter a chat id. Every destination in this table
came from somewhere the system already knew about a room:

  ENV        the chat ids in `TELEGRAM_CHAT_IDS` / `DISCORD_CHANNEL_IDS`
  ADMIN_DM   the ids in `TELEGRAM_ADMIN_IDS`
  ACCESS     a room that redeemed a code (`access.chats()`)

That is the entire list, and `authorized_address` is the only thing
`routing.deliver` will send to. The reason it is a whitelist rather than a
validation is that the failure it prevents is not a typo: a routing table
that accepts an arbitrary chat id is a way to make this bot message a room
nobody invited it to, and the request body that sets it is one SQL
injection or one confused-deputy route away from being attacker-controlled.
Discovery closes that off at the source -- there is no code path from a
number in a request to a message on Telegram.

Health is MEASURED, not declared. A destination nothing has been sent to is
UNKNOWN. §37: green with no data is the lie this file refuses to tell.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe

from . import contract as c


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------- discovery --

#: Where alerts go when nothing else is configured.
#:
#: The owner's testing / grandfather group, given on 2026-09-30 with "all
#: alerts, if not set up yet, should be default directed into this group".
#: A LAST RESORT, not an override: if `TELEGRAM_CHAT_IDS` names any room,
#: those are the home rooms and this is never reached. It exists so that a
#: deploy which forgot the variable still delivers somewhere the owner can
#: see, rather than routing 33 live producers into silence -- which is the
#: exact failure this whole pass was opened to fix.
#:
#: A chat id, not a secret: it is a destination the bot posts to, and it is
#: already in `access.json` on the volume. Nothing here may ever hold a
#: token or a key.
#:
#: The value lives in `config.GODFATHER_CHAT_ID` now: tracked-wallet alerts
#: may go to this group too, and services/ cannot import ops/. This name is
#: kept for the readers that already use it; `discovered()` reads the config
#: at call time, like every other ceiling here.
FALLBACK_HOME_CHAT = "-1004402212651"


def _fallback_home() -> str:
    try:
        import config
        gf = getattr(config, "GODFATHER_CHAT_ID", None)
        return str(gf) if gf else FALLBACK_HOME_CHAT
    except Exception:                                        # noqa: BLE001
        return FALLBACK_HOME_CHAT


def discovered() -> list[dict]:
    """Every room the system already knows about, with its provenance.

    Reads the in-process configuration and the access file. No store, no
    provider, no network: this answers "where COULD we send" and must work
    on a deploy whose database is down, because "alert destinations are not
    configured" and "the database is unreachable" are different problems
    and the setup screen has to be able to tell them apart.
    """
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, address, name: str | None, provenance: str,
            **extra) -> None:
        a = str(address).strip()
        if not a or (kind, a) in seen:
            return
        seen.add((kind, a))
        out.append({"kind": kind, "address": a, "name": name,
                    "provenance": provenance, **extra})

    try:
        import config
        is_discord = getattr(config, "PLATFORM", "telegram") == "discord"
        group_kind = (c.DISCORD_CHANNEL if is_discord else c.TELEGRAM_GROUP)
        home = list(getattr(config, "CHAT_IDS", []) or [])
        fallback = not home
        if not home:
            # NOTHING CONFIGURED. Alerts go to the owner's group
            # rather than nowhere: a producer firing into an empty
            # destination list is indistinguishable from one that
            # never fired, and that ambiguity is what hid 33 live
            # producers emitting zero for the life of the feature.
            home = [_fallback_home()]
        for cid in home:
            # MARKED, so /health and the supervisor can say "the fallback
            # group is in use" instead of reading as a configured room
            # (owner section 46: invalid configuration fails loudly).
            add(group_kind, cid, "Home room", c.FROM_ENV, fallback=fallback)
        # An admin id is a USER id, and a user id is their DM chat id on
        # Telegram. That is the safe admin destination §55 wants for the
        # setup request -- and it is a DM, so it can never be the room a
        # trading group is reading.
        for uid in getattr(config, "ADMIN_IDS", []) or []:
            add(c.TELEGRAM_DM if not is_discord else c.DISCORD_CHANNEL,
                uid, "Admin", c.FROM_ADMIN_DM)
    except Exception as e:                                   # noqa: BLE001
        out.append({"kind": c.TELEGRAM_GROUP, "address": "", "name": None,
                    "provenance": c.FROM_ENV,
                    "error": f"{type(e).__name__}"})
        out = [r for r in out if r["address"]]

    try:
        import access
        for row in access.chats():
            kind = (c.TELEGRAM_DM if (row.get("type") == "private")
                    else c.TELEGRAM_GROUP)
            add(kind, row.get("id"), row.get("title") or row.get("name"),
                c.FROM_ACCESS)
    except Exception:                                        # noqa: BLE001
        pass                     # the access file is optional at boot

    return out


def authorized_address(kind: str, address: str) -> bool:
    """Is this an address we are allowed to send to AT ALL?

    Checked at delivery, not only at configuration, because the two happen
    at different times: a room that was revoked between being routed and
    being sent to must not receive the message, and the routing table has
    no way to know that on its own.
    """
    a = str(address or "").strip()
    if not a:
        return False
    return any(d["kind"] == kind and d["address"] == a for d in discovered())


# ----------------------------------------------------------------- store --

@safe(0)
def sync(now: int | None = None) -> int:
    """Write what was discovered into the table. Idempotent.

    Rows are never deleted. A room that leaves stops being discovered and
    is marked `authorized=0` here, which keeps its delivery history
    readable -- deleting it would silently rewrite the answer to "why did
    this not send" for every past row that pointed at it.
    """
    now = int(now or _now())
    found = discovered()
    live = {(d["kind"], d["address"]) for d in found}
    for d in found:
        engine.execute(
            "INSERT INTO notification_destinations(kind,address,name,"
            "provenance,authorized,paused,health,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (kind, address) DO UPDATE SET "
            "name=COALESCE(excluded.name, notification_destinations.name), "
            "provenance=excluded.provenance, authorized=1, "
            "updated_at=excluded.updated_at",
            (d["kind"], d["address"], d.get("name"), d["provenance"], 1, 0,
             c.DEST_UNKNOWN, now, now), write=True)
    for row in engine.query(
            "SELECT id, kind, address FROM notification_destinations "
            "WHERE authorized=1") or []:
        if (row["kind"], row["address"]) not in live:
            engine.execute(
                "UPDATE notification_destinations SET authorized=0, "
                "updated_at=? WHERE id=?", (now, int(row["id"])), write=True)
    return len(found)


@safe([])
def all_rows(include_unauthorized: bool = True) -> list[dict]:
    q = ("SELECT * FROM notification_destinations "
         + ("" if include_unauthorized else "WHERE authorized=1 ")
         + "ORDER BY authorized DESC, kind, id")
    return engine.query(q) or []


@safe(None)
def by_id(dest_id: int) -> dict | None:
    return engine.one("SELECT * FROM notification_destinations WHERE id=?",
                      (int(dest_id),))


@safe(None)
def by_address(kind: str, address: str) -> dict | None:
    return engine.one("SELECT * FROM notification_destinations "
                      "WHERE kind=? AND address=?",
                      (kind, str(address).strip()))


@safe(False)
def pause(dest_id: int, on: bool, operator: str) -> bool:
    """Pause or resume. An operator name is REQUIRED, like promotion's."""
    if not (operator or "").strip():
        return False
    return bool(engine.affected(
        "UPDATE notification_destinations SET paused=?, updated_at=? "
        "WHERE id=?", (1 if on else 0, _now(), int(dest_id))))


@safe(None)
def record_delivery(dest_id: int, ok: bool, error: str | None = None,
                    now: int | None = None) -> None:
    """Measure health from what actually happened.

    A success resets the failure run; a failure grows it. Three in a row is
    DEGRADED and ten is BLOCKED -- both computed here rather than stored as
    a verdict somewhere else, so there is one answer to "is this room
    reachable" and it is derived from deliveries.
    """
    now = int(now or _now())
    if ok:
        engine.execute(
            "UPDATE notification_destinations SET last_delivery_at=?, "
            "consecutive_failures=0, last_error=NULL, health=?, updated_at=? "
            "WHERE id=?", (now, c.DEST_HEALTHY, now, int(dest_id)), write=True)
        return
    row = by_id(dest_id) or {}
    n = int(row.get("consecutive_failures") or 0) + 1
    health = (c.DEST_BLOCKED if n >= 10 else
              c.DEST_DEGRADED if n >= 3 else c.DEST_UNKNOWN)
    engine.execute(
        "UPDATE notification_destinations SET consecutive_failures=?, "
        "last_error=?, health=?, updated_at=? WHERE id=?",
        (n, str(error or "")[:200], health, now, int(dest_id)), write=True)


def state_of(row: dict) -> str:
    """The word a surface may print for this destination."""
    if not row:
        return c.UNKNOWN
    if not row.get("authorized"):
        return c.BLOCKED
    if row.get("paused"):
        return c.DEST_PAUSED
    return row.get("health") or c.DEST_UNKNOWN


@safe({})
def health() -> dict:
    """Grouped counts. Never a COUNT(*) per destination."""
    rows = all_rows()
    by_state: dict = {}
    for r in rows:
        s = state_of(r)
        by_state[s] = by_state.get(s, 0) + 1
    found = discovered()
    return {
        "known": len(rows),
        "authorized": sum(1 for r in rows if r.get("authorized")),
        "discovered_now": len(found),
        "by_state": by_state,
        "by_kind": {k: sum(1 for r in rows if r["kind"] == k)
                    for k in c.DESTINATION_KINDS},
        "provenance": {p: sum(1 for d in found if d["provenance"] == p)
                       for p in c.PROVENANCE},
    }
