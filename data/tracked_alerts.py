"""Tracked-wallet cards: the ONE writer and reader of `tracked_alerts`.

Reported with a "🟢 BUY $HeeHaw ... tracked in this group" card: "I got this
alert, now I want to see this tracking alert on the dashboard in the
respective category and it didn't show, or if it did I couldn't navigate."
`alerts.deliver` recorded a tracked wallet's card only in the legacy
`db.notifications` ledger -- no token, no Telegram message id, no reader --
so no page could list it and no later card could reply to it.

One row per (event, room), written at the moment the room's fate is known:
SENT with the Telegram message id, or SUPPRESSED / FAILED with the reason.
The same row is what a follow-up threads under (`anchor`): a sell, a take
profit, a transfer out or a "2x since its buy" REPLIES to the buy card it
continues, in the room that got that card (`rooms_for`).

`event_id` is the fact's own identity -- `buy:{sig}:{wallet}` for a trade,
`multiple:{token}:{wallet}:{entry_tx}:{rung}` for a price rung -- so a
redelivered webhook or a second pass lands on the row already written
(`claim`) instead of sending the card twice.

Nothing here is awaited by anything that decides an alert, and every
function is wrapped: a failed write returns its default and the card it
describes has already gone.
"""
from __future__ import annotations

import time

from audit.chains import chain_for
from data import engine
from data.models import norm_address
from data.repo import safe

SENT, SUPPRESSED, FAILED, PENDING = "SENT", "SUPPRESSED", "FAILED", "PENDING"
STATES = (SENT, SUPPRESSED, FAILED, PENDING)

#: The card kinds a row may carry. ENTRY kinds open or add to a position
#: and are what a follow-up replies to first.
ENTRY_KINDS = ("buy", "add", "new_position", "dca", "large_change",
               "confluence")
EXIT_KINDS = ("sell", "trim", "take_profit", "exit", "transfer_out")
#: A token ARRIVING (`alerts.deliver_received`). Not an entry: nothing was
#: bought, so a later sell of an airdropped token threads under it only
#: through `anchor` (any card about the bag), never as its entry card.
INBOUND_KINDS = ("airdrop", "mint")
KINDS = ENTRY_KINDS + EXIT_KINDS + ("multiple",) + INBOUND_KINDS

#: The optional measured columns, NULL unless the caller has them.
_FIELDS = ("symbol", "user_id", "message_id", "reply_to", "why",
           "categories", "tx_hash", "usd", "qty", "price_usd", "mcap_usd",
           "multiple", "detail")

_COLS = ("chain", "token", "wallet", "kind", "event_id", "chat_id", "state",
         *_FIELDS, "created_at")

_JSON = ("categories", "detail")


def _now() -> int:
    return int(time.time())


@safe(None)
def record(chain: str, token: str, wallet: str, kind: str, event_id: str,
           chat_id, state: str, **fields) -> int | None:
    """Write (or settle) one room's row for one card. Returns its id.

    Upserts on (chain, event_id, chat_id): a row claimed PENDING and then
    SENT is one row, and a later write that knows less (no message id)
    cannot blank what an earlier one recorded. `usd` None is an unpriced
    card, never $0.

    A SENT row is never downgraded: a later decision about the same event
    (a late webhook copy of a sale the position catch-up already sent,
    judged by the cooldown, a pause or the confluence) writes nothing over
    it. Reported (review): the room's row flipped to SUPPRESSED "sell card
    cooldown" for a card that was in the chat, so the dashboard counted it
    "not sent" and the cooldown and the reply anchor stopped seeing it.
    `settle` (PENDING -> SENT / FAILED) is a separate UPDATE and unaffected."""
    chain = chain_for(token, chain)
    vals = {"chain": chain, "token": norm_address(chain, token or ""),
            "wallet": norm_address(chain, wallet or ""),
            "kind": str(kind or "buy"), "event_id": str(event_id),
            "chat_id": int(chat_id), "state": str(state or SENT),
            "created_at": int(fields.pop("created_at", None) or _now())}
    for k in _FIELDS:
        v = fields.get(k)
        vals[k] = engine.encode(v) if (k in _JSON and v is not None) else v
    engine.execute(
        f"INSERT INTO tracked_alerts({','.join(_COLS)}) "
        f"VALUES({','.join('?' for _ in _COLS)}) "
        "ON CONFLICT (chain, event_id, chat_id) DO UPDATE SET "
        "state=excluded.state, "
        + ", ".join(f"{c}=COALESCE(excluded.{c}, tracked_alerts.{c})"
                    for c in _FIELDS)
        + f" WHERE tracked_alerts.state != '{SENT}' "
          f"OR excluded.state = '{SENT}'",
        tuple(vals[c] for c in _COLS), write=True)
    row = engine.one(
        "SELECT id FROM tracked_alerts WHERE chain=? AND event_id=? "
        "AND chat_id=?", (chain, str(event_id), int(chat_id)))
    return int(row["id"]) if row else None


@safe(None)
def claim(chain: str, token: str, wallet: str, kind: str, event_id: str,
          chat_id, **fields) -> int | None:
    """Claim the right to send this card to this room: the row's id when
    this call created it, None when the room already has a row for this
    event (sent, suppressed or in flight). The INSERT is the lock -- a
    SELECT-then-INSERT would race the next pass doing the same."""
    chain = chain_for(token, chain)
    before = engine.one(
        "SELECT id FROM tracked_alerts WHERE chain=? AND event_id=? "
        "AND chat_id=?", (chain, str(event_id), int(chat_id)))
    if before:
        return None
    vals = {"chain": chain, "token": norm_address(chain, token or ""),
            "wallet": norm_address(chain, wallet or ""),
            "kind": str(kind or "buy"), "event_id": str(event_id),
            "chat_id": int(chat_id), "state": PENDING,
            "created_at": int(fields.pop("created_at", None) or _now())}
    for k in _FIELDS:
        v = fields.get(k)
        vals[k] = engine.encode(v) if (k in _JSON and v is not None) else v
    engine.execute(
        f"INSERT INTO tracked_alerts({','.join(_COLS)}) "
        f"VALUES({','.join('?' for _ in _COLS)}) "
        "ON CONFLICT (chain, event_id, chat_id) DO NOTHING",
        tuple(vals[c] for c in _COLS), write=True)
    row = engine.one(
        "SELECT id, state FROM tracked_alerts WHERE chain=? AND event_id=? "
        "AND chat_id=?", (chain, str(event_id), int(chat_id)))
    return int(row["id"]) if row and row["state"] == PENDING else None


@safe(None)
def settle(row_id: int, state: str, *, message_id=None, why=None,
           reply_to=None) -> None:
    """A claimed row's outcome: SENT with its message id, or SUPPRESSED /
    FAILED with the reason. Telegram's refusal is FAILED, not SENT."""
    engine.execute(
        "UPDATE tracked_alerts SET state=?, "
        "message_id=COALESCE(?, message_id), why=COALESCE(?, why), "
        "reply_to=COALESCE(?, reply_to) WHERE id=?",
        (str(state), message_id, (str(why)[:300] if why else None),
         reply_to, int(row_id)), write=True)


@safe(None)
def anchor(chain: str, chat_id, wallet: str, token: str,
           since: int | None = None,
           until: int | None = None) -> int | None:
    """The message a follow-up about this wallet's position in this token
    should REPLY to in this room: its newest delivered ENTRY card (the buy
    or add the follow-up continues), else its newest delivered card of any
    kind there. None when the room never got one -- a follow-up then
    starts no thread rather than replying to some other wallet's card.

    `since` (owner, 2026-10-10): a position update now reaches rooms that
    never got this position's buy card, and without a lower bound one
    would thread under the card of a position closed months ago -- the
    release-review bug `rooms_for(since=)` fixed for transfers. `until`
    is the catch-up's upper bound (`rooms_for`): a sell caught up hours
    late must not thread under the card of the bag the wallet opened
    AFTER it."""
    chain = chain_for(token, chain)
    w, t = norm_address(chain, wallet or ""), norm_address(chain, token or "")
    marks = ",".join("?" for _ in ENTRY_KINDS)
    low = int(since or 0)
    high = int(until) if until is not None else 2 ** 62
    row = engine.one(
        "SELECT message_id FROM tracked_alerts WHERE chat_id=? AND chain=? "
        "AND wallet=? AND token=? AND state=? AND message_id IS NOT NULL "
        f"AND kind IN ({marks}) AND created_at >= ? AND created_at <= ? "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (int(chat_id), chain, w, t, SENT, *ENTRY_KINDS, low, high))
    if not row:
        row = engine.one(
            "SELECT message_id FROM tracked_alerts WHERE chat_id=? AND "
            "chain=? AND wallet=? AND token=? AND state=? AND message_id "
            "IS NOT NULL AND created_at >= ? AND created_at <= ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (int(chat_id), chain, w, t, SENT, low, high))
    return int(row["message_id"]) if row and row.get("message_id") else None


@safe(list)
def rooms_for(chain: str, wallet: str, token: str,
              since: int | None = None,
              until: int | None = None) -> list[dict]:
    """Every room that was SENT an entry card for this wallet on this
    token (since `since`, and up to `until` when given), with the newest
    such card's message id: [{chat_id, user_id, message_id, created_at,
    first_at}]. `first_at` is when the room got its FIRST such card. A
    follow-up nobody asked for is not sent: these rooms got the buy, so
    they get what became of it -- and no other room does.

    `until` (reviewed): with only a lower bound, a closed entry's rung
    reply threaded under the buy card of the wallet's NEXT entry in the
    same token -- "10x since W's buy · exited at 1.5x" under a buy that
    was 2x -- and reached rooms that only ever got that later card."""
    chain = chain_for(token, chain)
    w, t = norm_address(chain, wallet or ""), norm_address(chain, token or "")
    marks = ",".join("?" for _ in ENTRY_KINDS)
    bound, args = "", [chain, w, t, SENT, *ENTRY_KINDS, int(since or 0)]
    if until is not None:
        bound = "AND created_at <= ? "
        args.append(int(until))
    rows = engine.query(
        "SELECT chat_id, user_id, message_id, created_at FROM tracked_alerts "
        "WHERE chain=? AND wallet=? AND token=? AND state=? AND message_id "
        f"IS NOT NULL AND kind IN ({marks}) AND created_at >= ? {bound}"
        "ORDER BY created_at DESC, id DESC", tuple(args)) or []
    out: dict = {}
    for r in rows:
        room = out.setdefault(int(r["chat_id"]), {
            "chat_id": int(r["chat_id"]), "user_id": r.get("user_id"),
            "message_id": int(r["message_id"]),
            "created_at": r.get("created_at")})
        # Newest first, so the last row seen for a room is its first card.
        room["first_at"] = r.get("created_at")
    return list(out.values())


@safe(None)
def thread_rung(chain: str, chat_id, token: str, reply_to) -> int | None:
    """The highest price rung already replied -- sent, in flight or refused
    -- under one card in one room: 0 when none, None when the read failed.

    Reviewed: a confluence card is ONE message with one row per member, so
    each member's entry found the same card and a single price move sent N
    "2x since X's buy" replies under it, then N more at 3x. The thread is
    the unit a room reads; one reply per rung per card."""
    chain = chain_for(token, chain)
    rows = engine.query(
        "SELECT event_id FROM tracked_alerts WHERE chain=? AND token=? AND "
        "chat_id=? AND kind='multiple' AND reply_to=? AND state IN (?,?,?)",
        (chain, norm_address(chain, token or ""), int(chat_id), int(reply_to),
         SENT, PENDING, FAILED)) or []
    top = 0
    for r in rows:
        # `multiple:{token}:{wallet}:{entry_tx}:{rung}` -- the rung is last.
        try:
            top = max(top, int(str(r.get("event_id") or "").rsplit(":", 1)[1]))
        except (IndexError, ValueError):
            continue
    return top


def _row(r: dict) -> dict:
    out = dict(r)
    for k in _JSON:
        if out.get(k) is not None:
            out[k] = engine.decode(out[k])
    return out


@safe(None)
def feed(*, chain: str | None = None, wallet: str | None = None,
         token: str | None = None, kinds=None, states=None,
         chat_id=None, since: int | None = None, limit: int = 100,
         offset: int = 0) -> list[dict] | None:
    """Rows newest first, filtered. The dashboard's tracked-alerts feed.

    None when the read FAILED, never []: an empty list here was rendered
    as "no tracked-wallet card recorded for it" about a wallet whose BUY
    card the owner was holding (reviewed)."""
    where, args = [], []
    if chain:
        where.append("chain=?")
        args.append(chain.lower())
    if wallet:
        where.append("wallet=?")
        args.append(norm_address(chain or "solana", wallet))
    if token:
        where.append("token=?")
        args.append(norm_address(chain or "solana", token))
    if kinds:
        kinds = [str(k) for k in kinds]
        where.append(f"kind IN ({','.join('?' for _ in kinds)})")
        args += kinds
    if states:
        states = [str(s) for s in states]
        where.append(f"state IN ({','.join('?' for _ in states)})")
        args += states
    if chat_id is not None:
        where.append("chat_id=?")
        args.append(int(chat_id))
    if since:
        where.append("created_at >= ?")
        args.append(int(since))
    sql = ("SELECT * FROM tracked_alerts"
           + (" WHERE " + " AND ".join(where) if where else "")
           + " ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?")
    rows = engine.query(sql, (*args, max(1, min(int(limit), 500)),
                              max(0, int(offset)))) or []
    return [_row(r) for r in rows]


@safe(None)
def counts(*, chain: str | None = None, wallet: str | None = None,
           since: int | None = None, token: str | None = None) -> dict | None:
    """{kind: {state: n}} for the feed's filter chips. `token` narrows them
    the way `feed(token=)` narrows the list: chips counting every token
    beside a list of one would promise rows the list cannot show. None when
    the read failed -- a total of 0 is a finding, and a failure is not."""
    where, args = [], []
    if chain:
        where.append("chain=?")
        args.append(chain.lower())
    if wallet:
        where.append("wallet=?")
        args.append(norm_address(chain or "solana", wallet))
    if token:
        where.append("token=?")
        args.append(norm_address(chain or "solana", token))
    if since:
        where.append("created_at >= ?")
        args.append(int(since))
    rows = engine.query(
        "SELECT kind, state, COUNT(*) AS n FROM tracked_alerts"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " GROUP BY kind, state", tuple(args)) or []
    out: dict = {}
    for r in rows:
        out.setdefault(r["kind"], {})[r["state"]] = int(r["n"] or 0)
    return out


@safe(None)
def recent_entry_rooms(chain: str, token: str, since: int) -> dict | None:
    """{chat_id: the largest usd of a BUY-family card SENT there for this
    token since `since` (None when no sent card had a size)} -- the token
    buy cooldown, PER ROOM (2026-10-21: one global cooldown let a $25 card
    in one room silence a $50k buy in another). One indexed read
    (ix_tralert_token). None when the read FAILED: the caller then cools
    nobody, never everybody."""
    chain = (chain or "solana").lower()
    with engine.cursor() as cur:
        if cur is None:
            return None
        cur.execute(engine._q(
            "SELECT chat_id, MAX(usd) AS usd FROM tracked_alerts WHERE chain=? "
            "AND token=? AND created_at>=? AND state=? AND kind IN "
            f"({','.join('?' for _ in ENTRY_KINDS)}) GROUP BY chat_id"),
            (chain, token, int(since), SENT, *ENTRY_KINDS))
        return {int(r["chat_id"]): (float(r["usd"]) if r.get("usd") is not None
                                    else None)
                for r in engine._rows(cur)}


def handled(chain: str, event_ids) -> set | None:
    """The event ids among `event_ids` that have a row in ANY room --
    sent, suppressed, failed or in flight. None when the read FAILED: the
    position catch-up (`services/tracked_outcomes.position_pass`) treats
    an event with no row as one the live path never handled, and a failed
    read is never that finding."""
    chain = (chain or "solana").lower()
    ids = [str(e) for e in dict.fromkeys(event_ids or ())]
    got: set = set()
    # Through the cursor, not `engine.query`: that answers [] when the
    # store is down, which here would read as "no room has it" and send.
    with engine.cursor() as cur:
        if cur is None:
            return None
        for i in range(0, len(ids), 400):
            part = ids[i:i + 400]
            cur.execute(engine._q(
                "SELECT DISTINCT event_id FROM tracked_alerts WHERE chain=? "
                f"AND event_id IN ({','.join('?' for _ in part)})"),
                (chain, *part))
            got |= {str(r["event_id"]) for r in engine._rows(cur)}
    return got


@safe(None)
def states_for(chain: str, event_id: str) -> dict | None:
    """{state: rooms} for one event -- what one delivery came to. None
    when the read failed."""
    rows = engine.query(
        "SELECT state, COUNT(*) AS n FROM tracked_alerts WHERE chain=? AND "
        "event_id=? GROUP BY state", ((chain or "solana").lower(),
                                     str(event_id))) or []
    return {r["state"]: int(r["n"] or 0) for r in rows}
