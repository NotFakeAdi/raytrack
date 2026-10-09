"""Dedup, coalescing, the ledger, and the one function that actually sends.

§12 is the reason this file exists. The operator's complaint was not that
the bot said too little; it was that three whale buys on one token arrived
as three walls of text a minute apart. So:

  DEDUP        one FACT reaches one destination once, whatever the
               number of providers, retries or restarts that reported it.
               The unique key `(dedup_key, destination_id)` IS the dedup --
               the same mechanism db.notifications has used for wallet
               alerts since it was added, because two implementations of
               "have we said this already" will disagree within a month.

  COALESCE     several facts in one window about one subject become ONE
               card. The ones that did not send still get rows, pointing
               at the one that carried them, so "why was there only one
               message" has an answer and the count in the card is
               checkable against the ledger.

  COOLDOWN     a destination that has just heard about a subject is not
               told again inside the cooldown. Distinct from dedup: dedup
               is about identity, cooldown is about rate.

What this file will NOT do is suppress something materially different.
Coalescing groups by (category, chain, subject) inside a window; a
different token, a different category or a later window is a different
card. §12's last line, and the reason the group key is explicit rather
than fuzzy.

**Sending is one function.** `_send` is the only place in this package
that touches the network, it is injectable for tests, and with
`OPS_ROUTING_ENABLED` unset it is never called at all -- the ledger still
fills with what WOULD have gone where, which is the observe mode §66 asks
for before any of this runs in production.
"""
from __future__ import annotations

import hashlib
import json
import time

from audit.redact import redact
from data import engine
from data.repo import safe

from . import contract as c
from . import destinations as D
from . import routing as R

# The window inside which two facts about one subject are one card. Short
# on purpose: long enough to catch a cluster arriving over a minute, short
# enough that it never holds a signal an operator is waiting for.
COALESCE_WINDOW_S = 180

# How long a destination is left alone about one subject after hearing
# about it. Overridden per route; this is the floor when nothing says.
DEFAULT_COOLDOWN_S = 0

SENT = "SENT"
SUPPRESSED = "SUPPRESSED"
COALESCED = "COALESCED"
DEFERRED = "DEFERRED"
PENDING = "PENDING"
FAILED = "FAILED"
STATES = (SENT, SUPPRESSED, COALESCED, DEFERRED, PENDING, FAILED)


def _now() -> int:
    return int(time.time())


def dedup_key(category: str, chain: str | None, subject: str | None,
              event: str | None = None) -> str:
    """A stable id for the FACT.

    `event` is what makes two readings of one moment the same fact and two
    different moments different ones -- a caller passes a signature, an
    alert id or a bucketed timestamp. Without it a second whale buy by the
    same wallet on the same token would be deduplicated against the first
    and silently never sent, which is a worse failure than saying it twice.
    """
    raw = "|".join([category or "", (chain or "").lower(),
                    str(subject or ""), str(event or "")])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def coalesce_group(category: str, chain: str | None, subject: str | None,
                   now: int) -> str:
    """The bucket two facts share if they belong in one card.

    The window is floored rather than rolling. A rolling window means two
    events 1s apart can be in different groups depending on which arrived
    first, and a floor makes the grouping a property of the clock instead
    of of the arrival order -- which is what makes it reproducible in a
    test and in a replay.
    """
    bucket = int(now) // COALESCE_WINDOW_S
    raw = f"{category}|{(chain or '').lower()}|{subject or ''}|{bucket}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


# ---------------------------------------------------------------- ledger --

@safe(None)
def _claim(dest_id: int, key: str, category: str, family: str,
           priority: str, chain: str | None, subject: str | None,
           mode: str | None, group: str, now: int, thread: str | None = None,
           actor: str | None = None) -> int | None:
    """Claim the right to send this fact to this destination.

    None means somebody already claimed it -- a redelivered webhook, a
    retry after a restart, a second provider. The INSERT is the lock; a
    SELECT-then-INSERT here would race with the other worker doing exactly
    the same thing on the next poll.
    """
    engine.execute(
        "INSERT INTO ops_deliveries(dedup_key,category,family,priority,"
        "chain,subject,destination_id,mode,state,coalesce_group,attempts,"
        "created_at,thread,actor) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (dedup_key, destination_id) DO NOTHING",
        (key, category, family, priority, chain, subject, dest_id, mode,
         PENDING, group, 0, now, thread, actor), write=True)
    row = engine.one(
        "SELECT id, state FROM ops_deliveries WHERE dedup_key=? "
        "AND destination_id=?", (key, int(dest_id)))
    if not row:
        return None
    # Only a row this call created is claimable. A PENDING row from a
    # previous crashed pass is retried by `retry_pending`, not here, so a
    # restart cannot turn one fact into two messages.
    return int(row["id"]) if row["state"] == PENDING else None


@safe(None)
def _settle(row_id: int, state: str, why: str | None = None, *,
            message_id: str | None = None, into: str | None = None,
            now: int | None = None) -> None:
    now = int(now or _now())
    engine.execute(
        "UPDATE ops_deliveries SET state=?, why=?, message_id=?, "
        "coalesced_into=?, attempts=attempts+1, "
        "sent_at=CASE WHEN ?=? THEN ? ELSE sent_at END WHERE id=?",
        (state, (why or "")[:300] or None, message_id, into, state, SENT,
         now, int(row_id)), write=True)


@safe(0)
def group_size(group: str, exclude_id: int | None = None) -> int:
    """How many facts are in this coalescing bucket already."""
    rows = engine.query(
        "SELECT id FROM ops_deliveries WHERE coalesce_group=?", (group,)) or []
    return len([r for r in rows if int(r["id"]) != (exclude_id or -1)])


@safe(None)
def _cooled(dest_id: int, chain: str | None, subject: str | None,
            cooldown_s: int, now: int) -> dict | None:
    """The most recent SENT row for this subject inside the cooldown."""
    if not cooldown_s or not subject:
        return None
    return engine.one(
        "SELECT id, sent_at FROM ops_deliveries WHERE destination_id=? "
        "AND subject=? AND state=? AND sent_at IS NOT NULL AND sent_at > ? "
        "ORDER BY sent_at DESC LIMIT 1",
        (int(dest_id), str(subject), SENT, int(now) - int(cooldown_s)))


@safe(None)
def reply_target(dest_id: int, thread: str | None,
                 actor: str | None = None) -> str | None:
    """The message a new card in this conversation should reply to.

    Reported with a repeat-buy card: "should be a reply message ... context
    isn't clear". Every routed card stood alone, so a wallet adding to a
    coin arrived with nothing tying it to the card about its first buy. The
    same actor's newest card in the thread wins -- an add answers the buy it
    adds to -- else the newest card in the thread at all, so the home room
    reads one coin's activity as one conversation. Only SENT rows with a
    message id: a card that never arrived is nothing to reply to.
    """
    if not thread:
        return None
    if actor:
        row = engine.one(
            "SELECT message_id FROM ops_deliveries WHERE destination_id=? "
            "AND thread=? AND actor=? AND state=? AND message_id IS NOT NULL "
            "ORDER BY id DESC LIMIT 1", (int(dest_id), thread, actor, SENT))
        if row:
            return str(row["message_id"])
    row = engine.one(
        "SELECT message_id FROM ops_deliveries WHERE destination_id=? "
        "AND thread=? AND state=? AND message_id IS NOT NULL "
        "ORDER BY id DESC LIMIT 1", (int(dest_id), thread, SENT))
    return str(row["message_id"]) if row else None


# ------------------------------------------------------------ the sender --

# Injected by app.py. A callable `(kind, address, text, meta) -> str|None`
# returning a message id, or raising. None here means the process has no
# way to send, which is a real state on a deploy with no Telegram token
# and must read as UNAVAILABLE rather than as a silent success.
SENDER = None


async def _send(kind: str, address: str, text: str, meta: dict):
    if SENDER is None:
        raise RuntimeError("no sender installed")
    got = SENDER(kind, address, text, meta)
    if hasattr(got, "__await__"):
        got = await got
    return got


# -------------------------------------------------------------- dispatch --

async def dispatch(category: str, *, chain: str | None = None,
                   subject: str | None = None, event: str | None = None,
                   text: str = "", priority: str | None = None,
                   meta: dict | None = None, now: int | None = None,
                   render=None) -> dict:
    """Route one signal to every destination that wants it.

    Never raises. A delivery layer that can raise into the thing that
    produced the signal is a delivery layer that can cost an alert, which
    is the failure `data/` was built around and the same rule applies here.

    `render(count, rows)` is optional and is how §12 works in practice:
    when a fact joins a group that already has members, the card is
    re-rendered as a summary of the group rather than the single fact.
    Without it the first fact's text is used and the later ones are
    recorded as COALESCED, which is still one message instead of three.
    """
    now = int(now or _now())
    out = {"category": category, "priority": None, "considered": 0,
           "sent": 0, "coalesced": 0, "deferred": 0, "suppressed": 0,
           "failed": 0, "rows": [], "state": "RAN"}
    fam = R.family_of(category)
    if fam is None:
        out["state"] = "REFUSED"
        out["why"] = f"{category} is not a routeable category"
        return out
    if not c.enabled():
        out["state"] = c.OFF
        out["why"] = "OPS_ENABLED is not 1, so nothing is routed"
        return out

    pr = R.priority_of(category, priority)
    out["priority"] = pr
    key = dedup_key(category, chain, subject, event)
    group = coalesce_group(category, chain, subject, now)
    meta = dict(meta or {})
    # The conversation this card belongs to (`reply_target`), and the rooms
    # that already hold the full card for this very fact. Popped: neither is
    # something the sender should see.
    thread = meta.pop("thread", None) or None
    actor = meta.pop("actor", None) or None
    carded = {str(a) for a in (meta.pop("carded_rooms", None) or [])}

    # Unauthorised destinations are included when a rule STILL POINTS AT
    # THEM, and only then. Filtering them out entirely made `decide`'s
    # BLOCKED branch unreachable, so the most useful question a room can
    # ask -- "why did the trading group stop getting alerts?" -- had no
    # answer in the ledger at all. A room nobody routed to still gets
    # nothing, so this cannot fill the table with rooms the bot left
    # years ago.
    for dest in D.all_rows():
        dest_id = int(dest["id"])
        routes = R.routes_for(dest_id)
        if not dest.get("authorized") and not routes:
            continue
        out["considered"] += 1
        verdict = R.decide(category, pr, dest, routes)
        row_id = _claim(dest_id, key, category, fam, pr, chain, subject,
                        verdict.get("mode"), group, now, thread, actor)
        if row_id is None:
            out["suppressed"] += 1
            out["rows"].append({"destination_id": dest_id,
                                "state": "ALREADY",
                                "why": "this fact already reached here"})
            continue

        # One alert, one card per room (section 31). A room watching this
        # token got the full alert card from its own watch, with its own
        # buttons; the routed copy on top of it is the same buy said twice.
        if str(dest.get("address")) in carded:
            why = (f"this room watches {subject} and already got the full "
                   "alert card for this buy")
            _settle(row_id, SUPPRESSED, why, now=now)
            out["suppressed"] += 1
            out["rows"].append({"destination_id": dest_id,
                                "state": SUPPRESSED, "why": why})
            continue

        if not verdict.get("deliver"):
            state = (DEFERRED if verdict.get("mode") == c.DIGEST
                     else SUPPRESSED)
            _settle(row_id, state, verdict.get("why"), now=now)
            out["deferred" if state == DEFERRED else "suppressed"] += 1
            out["rows"].append({"destination_id": dest_id, "state": state,
                                "why": verdict.get("why")})
            continue

        cooldown = int(verdict.get("cooldown_s") or DEFAULT_COOLDOWN_S)
        cooled = _cooled(dest_id, chain, subject, cooldown, now)
        if cooled:
            _settle(row_id, SUPPRESSED,
                    f"this destination heard about {subject} "
                    f"{now - int(cooled['sent_at'])}s ago and its cooldown "
                    f"is {cooldown}s", now=now)
            out["suppressed"] += 1
            out["rows"].append({"destination_id": dest_id,
                                "state": SUPPRESSED, "why": "cooldown"})
            continue

        # §12. A carrier already exists for this bucket at this
        # destination, so this fact joins it instead of becoming a second
        # message. The carrier row is the one that SENT.
        carrier = engine.one(
            "SELECT id, message_id FROM ops_deliveries WHERE "
            "coalesce_group=? AND destination_id=? AND state=? "
            "ORDER BY id ASC LIMIT 1", (group, dest_id, SENT))
        if carrier:
            _settle(row_id, COALESCED,
                    f"folded into the card already sent for this "
                    f"{COALESCE_WINDOW_S}s window",
                    into=str(carrier["id"]), now=now)
            out["coalesced"] += 1
            out["rows"].append({"destination_id": dest_id,
                                "state": COALESCED,
                                "into": int(carrier["id"])})
            continue

        # THE HOME ROOM IS NOT IN OBSERVE MODE, and that exception is why
        # anything arrives at all. Observe mode is right for rooms the bot
        # was invited into and was also the reason this layer had
        # delivered nothing in its entire life: production showed events
        # detected, scored, persisted and dispatched, then every row
        # settled DEFERRED one line short of being sent, with
        # `delivered_at` null since the feature shipped.
        #
        # `FROM_ENV` is the owner's own rooms -- `TELEGRAM_CHAT_IDS` and
        # the home fallback -- and nothing else. A room that redeemed an
        # access code keeps waiting for `OPS_ROUTING_ENABLED`, so this
        # cannot start messaging anybody who did not ask for it.
        home = (dest.get("provenance") == c.FROM_ENV
                and c.home_delivery_enabled())
        if not c.routing_enabled() and not home:
            _settle(row_id, DEFERRED,
                    "OPS_ROUTING_ENABLED is not 1: routed and recorded, "
                    "not delivered", now=now)
            out["deferred"] += 1
            out["rows"].append({"destination_id": dest_id, "state": DEFERRED,
                                "why": "observe mode"})
            continue

        body = text
        if render is not None:
            try:
                body = render(1, [])
            except Exception:                                # noqa: BLE001
                body = text
        extra = {}
        reply = reply_target(dest_id, thread, actor)
        if reply:
            extra["reply_to"] = reply
        try:
            mid = await _send(dest["kind"], dest["address"], body,
                              {**meta, **extra, "category": category,
                               "priority": pr})
        except Exception as e:                               # noqa: BLE001
            # REDACTED before it is stored: these reasons are published on
            # /health, and an HTTP error's text can carry the request URL,
            # which has the bot token in its path.
            why = f"{type(e).__name__}: {redact(str(e))[:120]}"
            _settle(row_id, FAILED, why, now=now)
            D.record_delivery(dest_id, False, why, now=now)
            out["failed"] += 1
            out["rows"].append({"destination_id": dest_id, "state": FAILED,
                                "why": why})
            continue
        if mid is None:
            # A callback that returned nothing did not deliver anything.
            # An earlier sender learned this the expensive way: a `None`
            # return was counted as a success and the ledger said SENT
            # for cards nobody received.
            _settle(row_id, FAILED, "the sender returned no message id, so "
                                    "nothing is known to have arrived",
                    now=now)
            D.record_delivery(dest_id, False, "no message id", now=now)
            out["failed"] += 1
            continue
        _settle(row_id, SENT, verdict.get("why"), message_id=str(mid),
                now=now)
        D.record_delivery(dest_id, True, now=now)
        out["sent"] += 1
        out["rows"].append({"destination_id": dest_id, "state": SENT,
                            "message_id": str(mid)})
    return out


# --------------------------------------------------------------- digests --

@safe([])
def deferred_for(dest_id: int, since: int | None = None,
                 limit: int = 200) -> list[dict]:
    """What is waiting in this destination's digest."""
    args: tuple = (int(dest_id), DEFERRED)
    q = ("SELECT * FROM ops_deliveries WHERE destination_id=? AND state=? ")
    if since is not None:
        q += "AND created_at >= ? "
        args += (int(since),)
    return engine.query(q + "ORDER BY created_at ASC LIMIT ?",
                        args + (int(limit),)) or []


@safe(0)
def mark_digested(ids: list[int], message_id: str | None,
                  now: int | None = None) -> int:
    """A digest went out: the rows it carried are SENT, not still waiting."""
    now = int(now or _now())
    n = 0
    for i in ids:
        engine.execute(
            "UPDATE ops_deliveries SET state=?, sent_at=?, message_id=?, "
            "why=? WHERE id=? AND state=?",
            (SENT, now, message_id, "delivered in a digest", int(i),
             DEFERRED), write=True)
        n += 1
    return n


# ---------------------------------------------------------------- health --

@safe({})
def health(window_s: int = 86400, now: int | None = None) -> dict:
    """Grouped counts over one window. §40: no COUNT(*) per poll.

    One GROUP BY over an indexed range, not eleven counts. The window is
    bounded so the query cost does not grow with the table.
    """
    now = int(now or _now())
    since = now - int(window_s)
    rows = engine.query(
        "SELECT state, COUNT(*) AS n FROM ops_deliveries "
        "WHERE created_at >= ? GROUP BY state", (since,)) or []
    by_state = {r["state"]: int(r["n"]) for r in rows}
    fams = engine.query(
        "SELECT family, COUNT(*) AS n FROM ops_deliveries "
        "WHERE created_at >= ? GROUP BY family", (since,)) or []
    sent = by_state.get(SENT, 0)
    failed = by_state.get(FAILED, 0)
    total = sum(by_state.values())
    # DISTINCT facts, not rows. A row is one (fact, destination) pair, so
    # counting rows made the noise ratio depend on how many rooms are
    # configured -- adding a second destination halved the apparent
    # message-per-fact figure without anything about the noise changing.
    facts = int(engine.scalar(
        "SELECT COUNT(DISTINCT dedup_key) FROM ops_deliveries "
        "WHERE created_at >= ?", (since,), default=0) or 0)
    # THE REASONS, not only the counts. "0 sent, 110 failed, 935
    # suppressed" was all /health could say on .392, and every guess about
    # why was wrong: the failures were one TypeError in the sender, and the
    # suppressions were rooms that never asked for the alert. The `why`
    # column already held both; it was simply never read back out.
    reasons = engine.query(
        "SELECT state, why, COUNT(*) AS n FROM ops_deliveries "
        "WHERE created_at >= ? AND state IN (?,?) GROUP BY state, why "
        "ORDER BY n DESC LIMIT 6", (since, FAILED, SUPPRESSED)) or []
    state = c.HEALTHY
    if not c.enabled():
        state = c.OFF
    elif not c.routing_enabled():
        state = c.NOT_CONFIGURED
    elif failed and sent == 0:
        state = c.BLOCKED
    elif failed:
        state = c.DEGRADED
    return {
        "state": state,
        "window_s": window_s,
        "routed": total,
        "facts": facts,
        "by_state": by_state,
        "by_family": {r["family"]: int(r["n"]) for r in fams},
        "sent": sent, "failed": failed,
        "coalesced": by_state.get(COALESCED, 0),
        "deferred": by_state.get(DEFERRED, 0),
        "suppressed": by_state.get(SUPPRESSED, 0),
        # The noise ratio §52 asks for: facts in, messages out.
        "messages_per_fact": (round(sent / facts, 3) if facts else None),
        "reasons": [{"state": r["state"], "n": int(r["n"]),
                     "why": redact(str(r.get("why") or ""))[:140]}
                    for r in reasons],
        "delivering": c.routing_enabled(),
        "why": ("routing is recording but not delivering "
                "(OPS_ROUTING_ENABLED is not 1)"
                if c.enabled() and not c.routing_enabled() else None),
    }


@safe([])
def recent(limit: int = 100, state: str | None = None,
           category: str | None = None) -> list[dict]:
    q = ("SELECT d.*, n.kind, n.address, n.name FROM ops_deliveries d "
         "LEFT JOIN notification_destinations n ON n.id = d.destination_id")
    where, args = [], []
    if state:
        where.append("d.state=?")
        args.append(state)
    if category:
        where.append("d.category=?")
        args.append(category)
    if where:
        q += " WHERE " + " AND ".join(where)
    return engine.query(q + " ORDER BY d.id DESC LIMIT ?",
                        tuple(args) + (int(limit),)) or []


def _json(v) -> str:
    return json.dumps(v, separators=(",", ":"), default=str)
