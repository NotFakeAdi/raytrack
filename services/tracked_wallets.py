"""Tracked wallets: ONE implementation for every Track (owner sections 39-43).

The dashboard's Track modal, Telegram's `/add` and the candidate inbox's
`+ Track` all land here, so a wallet tracked from any of them is the same
entry in the same store with the same categories, bars and room. Before
this there were three writers -- `/add` (personal.py), the candidate inbox
(`wallet_import.track`, which overwrote the owner's name with "Early winner
buyer") and the wallet page's form (`wallet_tracking`, a second system that
polled stored rows, never touched the webhook and sent to a TYPED chat id).

WHERE IT LIVES. `personal.py` is the live store the webhook streams from,
keyed by (chat, user). The owner's tracking is recorded in the owner's list
in a TRACKING ROOM -- the home room(s) and the Godfather group, from
configuration (`personal.tracking_rooms`). Nothing here accepts any other
room: a typed chat id is somebody else's group receiving the owner's wallets.

WHAT IS RECORDED VS WHAT ALERTS. A streamed (Solana) wallet has every swap
recorded as a trade, and the transfers, airdrops and mints the stream carries
recorded beside them; DCA and position changes are read from those trades.
Only the categories that can FIRE are offered as alerts
(`trackprefs.ALERT_KINDS`, filtered by `offered_kinds`). A transfer OUT, an
airdrop and a mint are alerted only while the tracked wallets' own webhook
(every transaction type) streams -- the main one carries swaps only -- and
the two inbound ones are opt-in, valued only at RayTrack's last STORED price
under 24h old, behind their own USD bar (`app._received`). A token arriving
from another wallet that is neither (a plain transfer IN) is recorded, never
alerted: where it came from is not established. EVM wallets are saved, not
streamed: no alert box is offered.

NICKNAMES. An explicit name from the dashboard or from an ADMIN is written to
`data/nicknames` -- the canonical label every surface shows. A non-admin's
`/add` name stays in their own list (privacy). A default label is never
written over a chosen one.
"""
from __future__ import annotations

import threading
import time

import config
import personal
import trackprefs

#: `alerts=KEEP`: leave the alert switch as it is (a new entry: off). What
#: the old candidate-card button does -- it never chose alerts.
KEEP = "keep"

#: What a streamed wallet has recorded, and how. Shown read-only in the
#: modal: the webhook records all of it for every streamed wallet, so a
#: checkbox here would be a control that changes nothing.
RECORD_KINDS: list[dict] = [
    {"key": "buys", "label": "Buys", "how": "every swap into a token, "
     "recorded as a trade from the webhook", "alert": "buy"},
    {"key": "sells", "label": "Sells", "how": "every swap out of a token, "
     "recorded as a trade", "alert": "sell"},
    {"key": "transfers", "label": "Transfers", "how": "token transfers the "
     "stream carries, in token_transfers. The webhook is registered for swap "
     "transactions, so a plain wallet-to-wallet transfer is usually NOT "
     "seen", "alert": None},
    {"key": "mints", "label": "Token mints", "how": "a mint inside a "
     "streamed transaction, in token_transfers (same limit as transfers)",
     "alert": None},
    {"key": "dca", "label": "DCA / accumulation", "how": "read from its "
     "trades: repeated buys into one open position", "alert": "dca"},
    {"key": "airdrops", "label": "Airdrops", "how": "one transaction handing "
     "a token to 3+ wallets, in token_transfers (same limit as transfers); "
     "never counted as trading profit", "alert": None},
    {"key": "position_changes", "label": "Large position changes",
     "how": "read from its trades and the balance after each one",
     "alert": "large_change"},
]

#: While the tracked wallets' own webhook is NOT streaming: the main webhook
#: carries swap transactions only, so none of the three could fire reliably.
#: `vocabulary` adds the webhook's state (`_feed_words`).
NOT_ALERTED_WHY = (
    "Transfers, token mints and airdrops are recorded, not alerted: they "
    "alert only while RayTrack streams these wallets' every transaction, and "
    "the main webhook carries swaps only.")

#: While it streams (every type): a held token moved OUT, an airdrop and a
#: mint can fire; a plain transfer IN never does.
NOT_ALERTED_WHY_STREAMED = (
    "A token arriving from another wallet (not an airdrop or a mint) is "
    "recorded, not alerted: where it came from is not established. "
    "Airdrops and mints alert only when ticked and worth their bar at "
    "RayTrack's last stored price under 24h old; a token with no stored "
    "price is recorded, not alerted. A held token moved OUT is alerted as "
    "\"Tokens moved out\", as a reply to its buy card.")

#: The transfers row's note while streaming: moved OUT alerts, IN does not.
TRANSFER_IN_WHY = (
    "a token arriving from another wallet (not an airdrop or a mint) is "
    "recorded, not alerted: where it came from is not established")

#: How an airdrop or a mint is valued -- one sentence for the modal.
INBOUND_PRICE = (
    "an airdrop or a mint is valued at RayTrack's last stored price under "
    "24h old -- never a provider call -- and labelled not proceeds")

EVM_WHY = (
    "EVM wallets are saved, not streamed: nothing reads their trades live, so "
    "no alert can fire. Their history comes from on-demand reads only.")

#: Ceiling on a per-wallet USD bar: a typo of an extra six zeros means "a
#: lot", not "never".
MAX_BAR_USD = 1_000_000_000.0


# ------------------------------------------------------------ vocabulary --

def _streams_transfers() -> bool:
    """Is the tracked wallets' own webhook (every transaction type) live
    right now? Wrapped: unknown is "no", so the box is not offered on a
    guess."""
    try:
        import transfer_feed
        return transfer_feed.streaming()
    except Exception:                                        # noqa: BLE001
        return False


def offered_kinds() -> list[str]:
    """The alert categories a Track offers RIGHT NOW: every category that
    can fire. "Tokens moved out", airdrops and mints only while the
    transfers webhook is synced -- a checkbox that cannot fire must not
    exist. A Track saved while it is down records them as not offered, and
    (not being follow-ups) they stay off until somebody ticks them."""
    stream = _streams_transfers()
    return [k for k, v in trackprefs.ALERT_KINDS.items()
            if v.get("streamed") != "transfers" or stream]


def _bar_rows(chat_id=None) -> list[dict]:
    """Each USD bar with its default -- this room's value when one is given.
    A bar-free follow-up (price multiples, a transfer) has no row: its own
    rule decides it, and a dollar box beside it would be a control that
    changes nothing."""
    out = []
    for kind, spec in trackprefs.ALERT_KINDS.items():
        key = spec["usd_key"]
        if not key:
            continue
        attr, _cast = config.TUNABLE[key]
        value = (trackprefs.setting(chat_id, key) if chat_id is not None
                 else getattr(config, attr))
        out.append({"key": key, "kind": kind, "label": f"{spec['label']} over",
                    "unit": "$", "default": float(value), "min": 0.0,
                    "max": MAX_BAR_USD})
    return out


def _feed_words() -> str:
    """Why the tracked wallets' own webhook is not streaming, in words for
    the form: its state and Helius' redacted reason only -- never the
    address count, the URL or the key. A state that cannot be read is
    UNKNOWN, not a finding."""
    try:
        import transfer_feed
        st = transfer_feed.state()
        state, why = st.get("state") or "UNKNOWN", st.get("why")
        if st.get("enabled") is False:
            # Switched off here: the last sync's words are about a webhook
            # this process no longer keeps.
            why = "TRACK_TRANSFERS=0"
    except Exception:                                        # noqa: BLE001
        state, why = "UNKNOWN", None
    words = f"the tracked-wallets webhook is {state}"
    return words + (f": {str(why)[:120]}" if why else "")


def _airdrop_recipients() -> int:
    """`flows.AIRDROP_RECIPIENTS` -- the one airdrop rule -- for the text."""
    try:
        import flows
        return int(flows.AIRDROP_RECIPIENTS)
    except Exception:                                        # noqa: BLE001
        return 3


#: The record rows that alert only while every transaction streams, and the
#: category each then alerts as.
_STREAMED_ROWS = {"transfers": "transfer_out", "mints": "mint",
                  "airdrops": "airdrop"}


def vocabulary() -> dict:
    """Everything the Track modal renders, from the code that decides it.

    The modal asks rather than keeping a list, so an alert box appears there
    only by existing in `trackprefs.ALERT_KINDS` -- which is the list the
    alert path fires from -- AND being able to fire now (`offered_kinds`).
    Transfers out, airdrops and mints alert only while the tracked wallets'
    own webhook streams every transaction; otherwise each is recorded, not
    alerted, and its row's `why` names the webhook's state. Every row that
    does not alert says why (`why`), so "recorded, not alerted" is never a
    bare claim."""
    offered = offered_kinds()
    stream = "transfer_out" in offered
    waiting = None if stream else (
        "alerted only while RayTrack streams this wallet's every "
        f"transaction ({_feed_words()})")
    n = _airdrop_recipients()
    record = []
    for r in RECORD_KINDS:
        row = {**r, "why": None}
        kind = _STREAMED_ROWS.get(row["key"])
        if kind and stream and kind in offered:
            row["alert"] = kind
            if row["key"] == "transfers":
                row["how"] = ("token transfers of streamed wallets, in "
                              "token_transfers, from a second webhook that "
                              "carries every transaction of theirs; a held "
                              "token moved OUT alerts")
                # Moved out alerts; a transfer IN never does -- said here,
                # beside the row, not only in the footnote.
                row["why"] = TRANSFER_IN_WHY
            elif row["key"] == "mints":
                row["how"] = ("tokens minted to this wallet (Helius types "
                              "the transaction as a mint), in "
                              "token_transfers; alerted only when worth its "
                              "number ($10 and up when blank) at RayTrack's "
                              "last stored price under 24h old -- never a trade")
            else:
                row["how"] = (f"one transaction handing a token to {n}+ "
                              "wallets (likely an airdrop), in "
                              "token_transfers; alerted only when worth its "
                              "number ($10 and up when blank) at RayTrack's "
                              "last stored price under 24h old -- never "
                              "trading profit")
        elif kind:
            row["alert"] = None
            row["why"] = waiting
        record.append(row)
    return {
        "record": record,
        "alerts": [{"key": k, "label": trackprefs.ALERT_KINDS[k]["label"],
                    "what": trackprefs.ALERT_KINDS[k]["what"],
                    "usd_key": trackprefs.ALERT_KINDS[k]["usd_key"]}
                   for k in offered],
        "defaults": {"alerts_on": [k for k in trackprefs.DEFAULT_ALERTS
                                   if k in offered]},
        "thresholds": _bar_rows(),
        "not_alerted": [r["key"] for r in record if not r["alert"]],
        "not_alerted_why": (NOT_ALERTED_WHY_STREAMED if stream
                            else f"{NOT_ALERTED_WHY} Now: {_feed_words()}."),
        "evm": EVM_WHY,
        "rules": {"dca_min_buys": trackprefs.DCA_MIN_BUYS,
                  "dca_window_days": trackprefs.DCA_WINDOW_DAYS,
                  "large_change_pct": trackprefs.LARGE_CHANGE_PCT,
                  "unpriced": "With a number typed, an unpriced trade is "
                              "measured against this room's SOL bar "
                              "(/settings) on the SOL it moved, never as $0",
                  # A ticked box with no number alerts on every size
                  # (2026-10-21). What still holds a card back, said once,
                  # in the server's own numbers (the review: the modal
                  # claimed dust was the only thing).
                  "dust": (f"Under {trackprefs.alert_floor():g} SOL and under "
                           f"${trackprefs.MIN_LEG_USD:g} in stablecoins is dust "
                           "and never sent (a sell taking "
                           f"${trackprefs.MIN_LEG_USD:g}+ of cost out still is). "
                           f"Cooldowns still apply: one buy card per token per "
                           f"room per {config.TOKEN_COOLDOWN_MIN} min (a buy "
                           "3x bigger breaks through), one sell card per wallet "
                           f"and token per {trackprefs.SELL_COOLDOWN_MIN} min."),
                  "inbound_price": INBOUND_PRICE,
                  "airdrop_recipients": n},
    }


def rooms() -> list[dict]:
    """The rooms tracking may reach, each with its own effective USD bars.
    Ids are strings: a chat id is an identifier, not a number to round."""
    return [{"id": str(r["id"]), "label": r["label"], "kind": r["kind"],
             "thresholds": {b["key"]: b["default"] for b in _bar_rows(r["id"])}}
            for r in personal.tracking_rooms()]


def owner_id() -> int | None:
    admins = list(getattr(config, "ADMIN_IDS", None) or [])
    return int(admins[0]) if admins else None


def resolve_room(room=None) -> int | None:
    """A tracking room's id, or None for anything that is not one. No room
    given means the first (the home room)."""
    ids = [r["id"] for r in personal.tracking_rooms()]
    if room in (None, ""):
        return ids[0] if ids else None
    try:
        r = int(str(room).strip())
    except (TypeError, ValueError):
        return None
    return r if r in ids else None


def owner_scope(room=None) -> tuple:
    """(room, owner) for the dashboard: the owner's list in a tracking room.
    (None, None) when no owner is configured or the room is not one."""
    who = owner_id()
    where = resolve_room(room)
    if who is None or where is None:
        return None, None
    return where, who


# ------------------------------------------------------------- the verbs --

def clean_alerts_on(raw, family: str = "solana") -> list[str]:
    """Known categories only, in the vocabulary's order. EVM has none."""
    if family != "solana":
        return []
    want = {str(k) for k in (raw or [])}
    return [k for k in trackprefs.ALERT_KINDS if k in want]


def clean_thresholds(raw) -> dict:
    """{usd_key: dollars} for the keys that exist; blank means no bar for a
    ticked category (`trackprefs.clears(custom=)`, 2026-10-21).
    A negative or unreadable value is dropped rather than guessed."""
    out = {}
    for k, v in (raw or {}).items():
        if k not in trackprefs.USD_KEYS or v in (None, ""):
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f < 0:
            continue
        out[k] = min(f, MAX_BAR_USD)
    return out


def alerts_effective(chat_id, e: dict | None) -> list[str] | None:
    """The categories this entry ACTUALLY fires on (`trackprefs.kinds_on`:
    its ticks plus the follow-ups it was never shown), limited to what a
    Track offers now -- what the modal pre-fills.

    Reported (release review): the modal pre-filled the raw `alerts_on`, so
    on a list saved before the follow-ups they showed unticked although
    they were on, and saving it for any reason (a rename, a bar) stored
    them as declined: the 10x and take-profit replies stopped with nobody
    unticking a box. None for an EVM entry (it alerts on nothing) or when
    the room is unknown."""
    if not e or chat_id is None or e.get("chain") == "evm":
        return None
    try:
        offered = set(offered_kinds())
        return [k for k in trackprefs.kinds_on(chat_id, e.get("alerts_on"),
                                               e.get("alerts_offered"))
                if k in offered]
    except Exception:                                        # noqa: BLE001
        return None


def describe(address: str, e: dict | None, chat_id=None) -> dict | None:
    """One entry in the shape every caller shows. `chat_id` is the room
    the entry is in (an entry from `personal.entries()` carries its own)."""
    if not e:
        return None
    fam = e.get("chain")
    room = chat_id if chat_id is not None else e.get("chat_id")
    return {"address": personal.norm(address), "chain": fam,
            "name": e.get("name") or None,
            "tracking": bool(e.get("tracking")),
            "alerts": bool(e.get("alerts")),
            "alerts_on": (list(e["alerts_on"]) if e.get("alerts_on")
                          is not None else None),
            "alerts_effective": alerts_effective(room, e),
            "thresholds": dict(e.get("thresholds") or {}),
            "streamed": fam == "solana" and bool(e.get("tracking")),
            "added": e.get("added"), "tracked_since": e.get("tracked_since"),
            "activated": e.get("activated"), "v": e.get("v")}


def _name_canonically(addr: str, name: str, by) -> bool:
    try:
        from data import nicknames
        return bool(nicknames.set(addr, name, by=by))
    except Exception:                                        # noqa: BLE001
        return False


def save(address: str, *, scope, user_id, nickname=None,
         canonical_name: bool = False, by=None) -> dict:
    """Name a wallet in one person's list without changing what it streams
    or alerts -- what `/add` does outside the tracking rooms, exactly as it
    always has."""
    fam = personal.chain_of(address)
    if not fam:
        return {"ok": False, "outcome": "not a Solana or EVM address"}
    addr = personal.norm(address)
    name = personal.clean_name(nickname) if nickname else ""
    ok, outcome, entry = personal.add(scope, user_id, addr, name or None)
    if not ok:
        return {"ok": False, "outcome": outcome}
    named = bool(canonical_name and name and _name_canonically(addr, name, by))
    return {"ok": True, "outcome": outcome, "address": addr, "chain": fam,
            "scope": scope, "entry": entry, "named": named,
            "webhook_changed": False}


def track(address: str, *, scope, user_id, nickname=None, alerts_on=None,
          thresholds=None, alerts=None, canonical_name: bool = False,
          by=None) -> dict:
    """THE Track. Every front end calls this; none writes `personal` itself.

    - The wallet lands in `user_id`'s list in `scope`, named only if a name
      was given (an existing name is never replaced by a default).
    - `alerts_on`: the categories to alert on. None keeps the entry's own,
      or the defaults for an entry that never chose.
    - `thresholds`: per-wallet USD bars; None keeps them, {} clears them.
    - `alerts`: None = on exactly when a category is ticked; KEEP = leave
      the switch; True/False = as given (True still needs a category).
    - Solana is streamed (tracking on); EVM is saved only, with no alerts.
    Returns {ok, outcome, address, chain, scope, entry, named,
    webhook_changed}: `named` when the canonical nickname was written; the
    caller resyncs the webhook when it changed (it holds the client).
    """
    fam = personal.chain_of(address)
    if not fam:
        return {"ok": False, "outcome": "not a Solana or EVM address"}
    addr = personal.norm(address)
    before = personal.tracked_addresses("solana")
    existing = personal.get(scope, user_id, addr)
    name = personal.clean_name(nickname) if nickname else ""
    ok, outcome, entry = personal.add(scope, user_id, addr, name or None)
    if not ok:
        return {"ok": False, "outcome": outcome}

    if alerts_on is None:
        cats = (existing or {}).get("alerts_on")
        cats = list(trackprefs.DEFAULT_ALERTS) if cats is None else list(cats)
    else:
        cats = list(alerts_on)
    cats = clean_alerts_on(cats, fam)
    bars = clean_thresholds(thresholds) if thresholds is not None else None
    # What the person was SHOWN when they chose, recorded here rather than
    # sent by the modal (so no front end has to): a box they left unticked
    # stays off, and a category added after they chose is not one they
    # declined (`trackprefs.kinds_on`). Only when they chose: a Track that
    # keeps the entry's own categories was shown nothing new.
    offered = (offered_kinds() if alerts_on is not None and fam == "solana"
               else None)
    personal.set_prefs(scope, user_id, addr, alerts_on=cats, thresholds=bars,
                       alerts_offered=offered)

    if fam == "solana":
        if alerts == KEEP:
            want = bool((existing or {}).get("alerts")) and bool(cats)
        elif alerts is None:
            want = bool(cats)
        else:
            want = bool(alerts) and bool(cats)
        entry = personal.set_state(scope, user_id, addr, tracking=True,
                                   alerts=want)
    else:
        # A switch that cannot fire must not exist: nothing streams an EVM
        # wallet, so it is saved with tracking and alerts both off.
        entry = personal.get(scope, user_id, addr)
    named = bool(canonical_name and name and _name_canonically(addr, name, by))
    return {"ok": True, "outcome": outcome, "address": addr, "chain": fam,
            "scope": scope, "entry": entry, "named": named,
            "webhook_changed": personal.tracked_addresses("solana") != before}


def untrack(address: str, *, scope, user_id) -> dict:
    """Stop streaming and alerting. The entry -- and everything RayTrack
    recorded about the wallet -- is kept."""
    addr = personal.norm(address)
    before = personal.tracked_addresses("solana")
    entry = personal.set_state(scope, user_id, addr, tracking=False)
    if entry is None:
        return {"ok": False, "outcome": "not in this list"}
    return {"ok": True, "outcome": "stopped", "address": addr,
            "scope": scope, "entry": entry,
            "webhook_changed": personal.tracked_addresses("solana") != before}


def remove(address: str, *, scope, user_id) -> dict:
    """REMOVE from this room's list (owner, 2026-10-21: "if tracked wallet is
    removed, then it should be removed from the category as well"): the
    entry goes, so the Tracked pages stop listing it and Good wallets reads
    it as not tracked. Everything RayTrack recorded about the wallet --
    trades, verdicts, roster membership -- is kept; only the list entry goes.
    `untrack` (stop streaming, keep the entry) stays for the Telegram list."""
    addr = personal.norm(address)
    before = personal.tracked_addresses("solana")
    if not personal.remove(scope, user_id, addr):
        return {"ok": False, "outcome": "not in this list"}
    return {"ok": True, "outcome": "removed", "address": addr,
            "scope": scope, "entry": None,
            "webhook_changed": personal.tracked_addresses("solana") != before}


def get(address: str, *, scope, user_id) -> dict | None:
    return describe(address, personal.get(scope, user_id, address),
                    chat_id=scope)


def owner_entries(address: str | None = None) -> list[dict]:
    """The owner's entries in the tracking rooms (optionally one wallet),
    each with the room's label -- what the modal pre-fills from."""
    who = owner_id()
    if who is None:
        return []
    labels = {r["id"]: r["label"] for r in personal.tracking_rooms()}
    want = personal.norm(address) if address else None
    out = []
    for e in personal.entries():
        if e["user_id"] != who or e["chat_id"] not in labels:
            continue
        if want and e["address"] != want:
            continue
        d = describe(e["address"], e)
        out.append({**d, "room": str(e["chat_id"]),
                    "room_label": labels[e["chat_id"]]})
    return out


def listing(chain: str | None = None) -> list[dict]:
    """The owner's tracked wallets across the tracking rooms."""
    fam = None if not chain else ("solana" if chain == "solana" else "evm")
    return [r for r in owner_entries() if fam is None or r["chain"] == fam]


# ------------------------------------------------- tracked wallet performance --
#
# Owner section 43. Every tracked wallet with what it holds and how it is
# doing, from the ONE ledger (`wallet_ledger.ledgers`, batched once per
# chain). Stored reads only -- the ledger's prices are stored readings -- so
# the page can poll it; a 45-second cache means five open tabs cost one
# build. Unknown stays None: a wallet RayTrack has no trades for has no P&L,
# not a P&L of $0.

PERF_TTL = 45
POSITIONS_SHOWN = 8
RECENT_SHOWN = 10
DAY = 86400
_perf_cache: dict = {}
_perf_lock = threading.Lock()


def _evm_chains() -> list[str]:
    try:
        from audit import chains as _chains
        return [c.key for c in _chains.ALL if c.is_evm]
    except Exception:                                        # noqa: BLE001
        return ["ethereum", "base", "bnb", "robinhood"]


def _evm_chains_with_trades(addrs: list) -> dict | None:
    """{address: [chains it has recorded trades on]} in one read, so the
    ledger is asked only where there is something to replay. None when the
    read failed -- which is not "no trades"."""
    if not addrs:
        return {}
    try:
        from data import engine
        out: dict = {}
        for i in range(0, len(addrs), 200):
            part = addrs[i:i + 200]
            marks = ",".join("?" for _ in part)
            for r in engine.query(
                    f"SELECT DISTINCT chain, wallet FROM trades WHERE "
                    f"chain != 'solana' AND wallet IN ({marks})",
                    tuple(part)) or []:
                out.setdefault(r["wallet"], []).append(r["chain"])
        return out
    except Exception:                                        # noqa: BLE001
        return None


def _position_row(b: dict) -> dict:
    """One open position as the page shows it. `invested_usd` is the
    accumulated buy size -- every PRICED buy of the token on record (the
    ledger's own figure, lifetime, not just this bag) -- and
    `invested_floor` says some buys could not be priced, so it is "at
    least". None, never $0, when no buy was priced."""
    buys = int(b.get("buys") or 0)
    priced = int(b.get("priced_buys") or 0)
    return {"token": b.get("token"), "symbol": b.get("symbol"),
            "qty": b.get("qty"), "cost_basis_usd": b.get("cost_basis_usd"),
            "invested_usd": b.get("invested_usd"),
            "invested_floor": bool(b.get("invested_usd")) and priced < buys,
            "avg_entry_usd": b.get("avg_entry_usd"),
            "value_usd": b.get("value_usd"),
            "unrealised_usd": b.get("unrealised_usd"),
            "realised_usd": b.get("realised_usd"),
            "roi_pct": b.get("roi_pct"), "hold_seconds": b.get("hold_seconds"),
            "buys": b.get("buys"), "sells": b.get("sells"),
            "first_buy_ts": b.get("first_buy_ts"),
            "last_buy_ts": b.get("last_buy_ts"),
            "price_state": b.get("price_state"),
            "price_age": b.get("price_age"),
            "held_state": b.get("held_state")}


def _book_view(book: dict | None, now: int) -> dict:
    """What one ledger says, in the page's shape. None for every number the
    ledger could not establish."""
    if not book:
        return {"read": False, "totals": None, "positions": [], "recent": [],
                "buys_7d": None, "sells_7d": None, "dca_adds_7d": None,
                "dca_usd_7d": None, "dca_usd_floor_7d": False,
                "dca_unpriced_7d": None, "dca_tokens": [],
                "last_activity_ts": None}
    from services import wallet_ledger
    t = book.get("totals") or {}
    books = book.get("books") or {}
    open_books = [b for b in books.values() if b.get("open")]
    open_books.sort(key=lambda b: (b.get("value_usd") is None,
                                   -(b.get("value_usd") or 0),
                                   -(b.get("last_buy_ts") or 0)))
    week = now - 7 * DAY
    trades = book.get("trades") or []
    recent = [x for x in trades if (x.get("ts") or 0) >= week]
    # A DCA ADD is a buy into a position that was already open -- the
    # replay's own `qty_before`, so a re-entry after a full exit is not one.
    # Its dollars are summed beside the count (the owner's "accumulated buy
    # size / DCA"): only PRICED adds, and an unpriced one makes the sum a
    # floor -- never a $0 add.
    adds: dict = {}
    add_usd: dict = {}
    add_unpriced: dict = {}
    for e in book.get("events") or []:
        if (e.get("side") == "buy" and (e.get("ts") or 0) >= week
                and (e.get("qty_before") or 0) > 0):
            tk = e.get("token")
            adds[tk] = adds.get(tk, 0) + 1
            if e.get("usd") is None:
                add_unpriced[tk] = add_unpriced.get(tk, 0) + 1
            else:
                add_usd[tk] = add_usd.get(tk, 0.0) + float(e["usd"])
    dca_usd = (round(sum(add_usd.values()), 2) if add_usd else None)
    syms = book.get("symbols") or {}
    rows = wallet_ledger.trade_rows(book, limit=RECENT_SHOWN).get("rows") or []
    # Win rate over the CLOSED positions whose result is known. A position
    # sold from a bag of unknown cost realised an unknown, so it is neither
    # a win nor a loss -- and with none graded the rate is None, not 0%.
    graded = [b.get("realised_usd") for b in books.values()
              if not b.get("open") and b.get("realised_usd") is not None]
    won = sum(1 for x in graded if x > 0)
    # Open bags with a stored price but no priced buy: their unrealised is
    # unknown, and the ledger's unrealised total adds them as nothing. The
    # page shows an unrealised total only while this and the unpriced count
    # are both 0 (the 2026-10-14 UX brief: "only when reliable").
    uncosted = sum(1 for b in open_books if b.get("value_usd") is not None
                   and b.get("unrealised_usd") is None)
    # Whether each recent SALE closed its bag, by the ledger's own rule
    # (`Position.is_open` on the event's snapshot). The page decided "Sold
    # all" from rounded quantities, so a 99.6% sale read "the whole bag"
    # beside a card that still counted that bag open (the 2026-10-14 review).
    want = {(r.get("tx_hash"), r.get("token"), r.get("ts"), r.get("qty"))
            for r in rows if r.get("side") == "sell"}
    closed: dict = {}
    for e in (book.get("events") or []) if want else []:
        k = ((e.get("trade") or {}).get("tx_hash"), e.get("token"),
             e.get("ts"), e.get("qty"))
        if e.get("side") == "sell" and k in want and e.get("position") is not None:
            closed[k] = not e["position"].is_open
    return {
        "read": True,
        "totals": {**{k: t.get(k) for k in (
            "realised_usd", "unrealised_usd", "total_pnl_usd", "value_usd",
            "cost_basis_usd", "invested_usd", "open_positions",
            "closed_positions", "valued_positions", "unvalued_positions",
            "positions_without_cost", "unbacked_proceeds_usd", "trades",
            "buys", "sells", "first_trade_ts", "last_trade_ts")},
            "graded_closed": len(graded), "won_closed": won,
            "uncosted_positions": uncosted,
            "win_rate_pct": (round(100.0 * won / len(graded), 1)
                             if graded else None)},
        "positions": [_position_row(b) for b in open_books[:POSITIONS_SHOWN]],
        "positions_more": max(0, len(open_books) - POSITIONS_SHOWN),
        "recent": [{"ts": r.get("ts"), "side": r.get("side"),
                    "token": r.get("token"), "symbol": r.get("symbol"),
                    "qty": r.get("qty"), "usd": r.get("usd"),
                    "price_usd": r.get("price_usd"),
                    "position_before": r.get("position_before"),
                    "position_after": r.get("position_after"),
                    "usd_basis": r.get("usd_basis"),
                    # What this sale realised (None: unknown -- an unpriced
                    # sale or a bag of unknown cost, never $0), so the page
                    # colours a sale by its money, not every exit red.
                    "realised_usd": (r.get("realised_usd")
                                     if r.get("side") == "sell" else None),
                    "bag_closed": closed.get((r.get("tx_hash"), r.get("token"),
                                              r.get("ts"), r.get("qty"))),
                    "tx_hash": r.get("tx_hash")} for r in rows],
        "buys_7d": sum(1 for x in recent if x.get("side") == "buy"),
        "sells_7d": sum(1 for x in recent if x.get("side") == "sell"),
        "dca_adds_7d": sum(adds.values()),
        "dca_usd_7d": dca_usd,
        "dca_usd_floor_7d": bool(dca_usd is not None and add_unpriced),
        "dca_unpriced_7d": sum(add_unpriced.values()),
        "dca_tokens": [{"token": k, "symbol": syms.get(k), "adds": n,
                        "usd": (round(add_usd[k], 2) if k in add_usd
                                else None),
                        "usd_floor": bool(k in add_usd and k in add_unpriced)}
                       for k, n in sorted(adds.items(), key=lambda kv: -kv[1])
                       if n >= 1][:5],
        "last_activity_ts": t.get("last_trade_ts"),
        "truncated": bool(book.get("truncated")),
    }


def _coverage(fam: str, streamed: bool, since) -> dict:
    if fam != "solana":
        return {"mode": "not_streamed", "observed_from": None,
                "note": EVM_WHY}
    if streamed:
        return {"mode": "tracked", "observed_from": since,
                "note": "Streamed: every swap it makes from the start of "
                        "tracking is recorded. Before that, only what a "
                        "history read found."}
    return {"mode": "paused", "observed_from": since,
            "note": "Saved with tracking off: nothing new is streamed, so "
                    "figures stop at the last trade RayTrack saw."}


def _build(chain: str | None, who: str, now: int) -> dict:
    from services import wallet_ledger
    try:
        from data import nicknames
        names_of = nicknames.many
    except Exception:                                        # noqa: BLE001
        names_of = lambda addrs: {}                          # noqa: E731
    owner = owner_id()
    admins = {int(a) for a in (getattr(config, "ADMIN_IDS", None) or [])}
    labels = {r["id"]: r["label"] for r in personal.tracking_rooms()}

    by_addr: dict = {}
    for e in personal.entries():
        mine = e["user_id"] in admins
        if who == "mine" and not mine:
            continue
        # Somebody else's list counts only while it streams: a wallet they
        # merely named is their private note, not something RayTrack tracks.
        if not mine and not e.get("tracking"):
            continue
        fam = e.get("chain") or personal.chain_of(e["address"]) or "solana"
        # A STOPPED Solana wallet is not tracked, and the Tracked page is the
        # tracked ones (owner, 2026-10-21: removed, "it still shows me
        # there"). EVM wallets are saved with tracking off by design (nothing
        # streams them), so they stay listed.
        if fam == "solana" and not e.get("tracking"):
            continue
        if chain and (("solana" if chain == "solana" else "evm") != fam):
            continue
        row = by_addr.setdefault(e["address"], {
            "address": e["address"], "family": fam, "lists": [],
            "others": 0, "own_name": None})
        if mine:
            row["lists"].append({
                "room": str(e["chat_id"]),
                "room_label": labels.get(e["chat_id"]) or (
                    "your DM" if e["chat_id"] == e["user_id"] else "another chat"),
                "owner": e["user_id"] == owner,
                "tracking": bool(e.get("tracking")),
                "alerts": bool(e.get("alerts")),
                "alerts_on": e.get("alerts_on"),
                "thresholds": dict(e.get("thresholds") or {}),
                "since": e.get("tracked_since") or e.get("added")})
            row["own_name"] = row["own_name"] or (e.get("name") or None)
        else:
            row["others"] += 1

    addrs = list(by_addr)
    names = names_of(addrs) or {}
    sol_addrs = [a for a in addrs if by_addr[a]["family"] == "solana"]
    evm_addrs = [a for a in addrs if by_addr[a]["family"] != "solana"]
    books: dict = {}
    read_ok: dict = {}
    if sol_addrs:
        got = wallet_ledger.ledgers("solana", sol_addrs)
        for a in sol_addrs:
            books[(a, "solana")] = (got or {}).get(a)
            read_ok[a] = bool(got)
    evm_seen = _evm_chains_with_trades(evm_addrs)
    evm_where = evm_seen or {}
    for ch in _evm_chains():
        part = [a for a in evm_addrs if ch in (evm_where.get(a) or [])]
        if not part:
            continue
        got = wallet_ledger.ledgers(ch, part)
        for a in part:
            books[(a, ch)] = (got or {}).get(a)

    rows = []
    for a in addrs:
        r = by_addr[a]
        fam = r["family"]
        chains = (["solana"] if fam == "solana"
                  else (evm_where.get(a) or []))
        # One book per wallet: Solana's, or the EVM chain with the most
        # recent trade (an EVM address is the same on all four chains).
        book, used = None, (chains[0] if chains else None)
        for ch in chains:
            b = books.get((a, ch))
            if b and (book is None or ((b.get("totals") or {}).get(
                    "last_trade_ts") or 0) > ((book.get("totals") or {}).get(
                    "last_trade_ts") or 0)):
                book, used = b, ch
        view = _book_view(book, now)
        if fam == "solana" and not read_ok.get(a):
            view["read_error"] = "the ledger could not be read"
        elif fam != "solana" and not chains:
            if evm_seen is None:
                view["read_error"] = "the trade store could not be read"
            else:
                # Read, and there is nothing: RayTrack holds no trade for it.
                view["read"] = True
                view["no_trades"] = True
        streamed = fam == "solana" and any(x["tracking"] for x in r["lists"])
        if not r["lists"] and fam == "solana":
            streamed = True            # somebody else streams it
        starts = [int(x["since"]) for x in r["lists"] if x.get("since")]
        if not starts and fam == "solana" and personal.tracked_since(a):
            starts = [personal.tracked_since(a)]
        since = min(starts) if starts else None
        rows.append({
            "address": a,
            "chain": used or ("solana" if fam == "solana" else "evm"),
            "family": fam,
            "nickname": names.get(a) or r["own_name"],
            "nickname_source": ("nickname" if names.get(a) else
                                "your list" if r["own_name"] else None),
            "lists": r["lists"],
            "tracked_by_others": r["others"],
            "tracking": streamed,
            "alerts": any(x["alerts"] for x in r["lists"]),
            "coverage": _coverage(fam, streamed, since),
            **view,
        })
    rows.sort(key=lambda x: (x.get("last_activity_ts") is None,
                             -(x.get("last_activity_ts") or 0)))
    # Performance over time on each card: its last 30 daily snapshots and
    # what became of its entries, batched once per chain inside this build
    # (and so inside its 45s cache) -- not a second clock on the page.
    try:
        from services import tracked_feed
        tracked_feed.attach_history(rows, now=now)
    except Exception:                                        # noqa: BLE001
        for x in rows:
            x.setdefault("series_30d", [])
            x.setdefault("entries", None)

    def total(key):
        vals = [(x.get("totals") or {}).get(key) for x in rows]
        known = [v for v in vals if v is not None]
        return sum(known) if known else None

    dca = [x["dca_adds_7d"] for x in rows if x.get("dca_adds_7d") is not None]
    dca_usd = [x["dca_usd_7d"] for x in rows if x.get("dca_usd_7d") is not None]
    unread = sum(1 for x in rows if x.get("read_error"))
    # Active 24h counts the wallets whose ledger ANSWERED. While any did not
    # it is a floor -- and a floor of 0 is no finding at all: Solana's ledger
    # is one batched read, so one failure printed "0 active" over every
    # Solana wallet (the 2026-10-14 review). Unknown, never 0.
    active = sum(1 for x in rows if x.get("last_activity_ts")
                 and x["last_activity_ts"] >= now - DAY)

    return {
        # When THESE figures were built, and how stale the cache may let
        # them get: the page prints both, so a 40-second-old build never
        # reads as "just updated" from the browser's own fetch time.
        "ok": True, "generated_at": now, "cache_ttl_s": PERF_TTL,
        "who": who, "chain": chain,
        "rows": rows,
        "summary": {
            "wallets": len(rows),
            "streamed": sum(1 for x in rows if x["tracking"]),
            "alerting": sum(1 for x in rows if x["alerts"]),
            "realised_usd": total("realised_usd"),
            "unrealised_usd": total("unrealised_usd"),
            "value_usd": total("value_usd"),
            "open_positions": total("open_positions"),
            "active_24h": active if (active or not unread) else None,
            "dca_adds_7d": sum(dca) if dca else None,
            # The dollars across those adds: priced adds only, a floor when
            # any add (or a whole wallet's adds) could not be priced.
            "dca_usd_7d": round(sum(dca_usd), 2) if dca_usd else None,
            "dca_usd_floor_7d": bool(dca_usd) and any(
                x.get("dca_unpriced_7d") for x in rows),
            # Unrealised and open value are sums over PRICED positions: how
            # many of the open ones that covers, so a partial sum is said.
            "valued_positions": total("valued_positions"),
            "unvalued_positions": total("unvalued_positions"),
            "with_pnl": sum(1 for x in rows if (x.get("totals") or {}).get(
                "total_pnl_usd") is not None),
            # What the realised sum is OVER (with_pnl also counts a wallet
            # whose only figure is unrealised), the open bags whose
            # unrealised is unknown, and the wallets whose ledger did not
            # answer: while any did not, every count over the rows (active
            # 24h) is a floor -- the page says so (2026-10-14 UX brief).
            "with_realised": sum(1 for x in rows if (x.get("totals") or {}).get(
                "realised_usd") is not None),
            "uncosted_positions": total("uncosted_positions"),
            "unread": unread,
            # Wallets with at least one recorded trade: a view where none
            # has one says "no recorded trade", never "could not be read"
            # (the review: an EVM view that answered empty read as a failure).
            "with_trades": sum(1 for x in rows if (x.get("totals") or {}).get(
                "trades")),
        },
        "rooms": [{"id": str(k), "label": v} for k, v in labels.items()],
        "note": ("Money is RayTrack's own ledger of the trades it recorded: "
                 "streamed wallets from the start of tracking, plus anything "
                 "a history read found. A blank is a figure RayTrack cannot "
                 "establish, never a zero."),
        "provider_calls": 0,
    }


def performance(chain: str | None = None, who: str = "mine", *,
                fresh: bool = False, now: int | None = None) -> dict:
    """Tracked Wallet Performance. `who`: "mine" (the admins' lists) or
    "all" (every streamed wallet; other people's are counted, never named
    from their private lists)."""
    who = "all" if who == "all" else "mine"
    chain = (chain or None) if chain not in ("all", "") else None
    key = (chain, who)
    at = int(now or time.time())
    hit = _perf_cache.get(key)
    if hit and not fresh and at - hit[0] < PERF_TTL:
        return hit[1]
    with _perf_lock:
        hit = _perf_cache.get(key)
        if hit and not fresh and at - hit[0] < PERF_TTL:
            return hit[1]
        try:
            out = _build(chain, who, at)
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "reason": f"could not build the tracked "
                    f"wallet view: {type(e).__name__}"}
        _perf_cache[key] = (at, out)
        if len(_perf_cache) > 16:
            _perf_cache.clear()
            _perf_cache[key] = (at, out)
        return out


def forget_cache() -> None:
    _perf_cache.clear()


# ----------------------------------------------------------------- export --

EXPORT_COLUMNS = [
    ("nickname", "Nickname"), ("address", "Wallet"), ("chain", "Chain"),
    ("rooms", "Rooms"), ("tracking", "Streamed"), ("alerts", "Alerts on"),
    ("open_positions", "Open positions"), ("value_usd", "Value (USD)"),
    ("realised_usd", "Realised P&L (USD)"),
    ("unrealised_usd", "Unrealised P&L (USD)"),
    ("total_pnl_usd", "Total P&L (USD)"),
    ("win_rate_pct", "Win rate % (closed)"), ("buys_7d", "Buys 7d"),
    ("sells_7d", "Sells 7d"), ("dca_adds_7d", "DCA adds 7d"),
    # Priced adds only; the unpriced count beside it says when the dollars
    # are a floor (a file has no "at least").
    ("dca_usd_7d", "DCA bought 7d (USD, priced adds)"),
    ("dca_unpriced_7d", "DCA adds 7d unpriced"),
    ("last_activity_ts", "Last activity"), ("coverage", "Coverage"),
]


def export_rows(data: dict) -> list[dict]:
    out = []
    for r in data.get("rows") or []:
        t = r.get("totals") or {}
        out.append({
            "nickname": r.get("nickname"), "address": r.get("address"),
            "chain": r.get("chain"),
            "rooms": ", ".join(x["room_label"] for x in r.get("lists") or [])
                     or (f"{r['tracked_by_others']} other list(s)"
                         if r.get("tracked_by_others") else None),
            "tracking": bool(r.get("tracking")),
            "alerts": bool(r.get("alerts")),
            "open_positions": t.get("open_positions"),
            "value_usd": t.get("value_usd"),
            "realised_usd": t.get("realised_usd"),
            "unrealised_usd": t.get("unrealised_usd"),
            "total_pnl_usd": t.get("total_pnl_usd"),
            "win_rate_pct": t.get("win_rate_pct"),
            "buys_7d": r.get("buys_7d"), "sells_7d": r.get("sells_7d"),
            "dca_adds_7d": r.get("dca_adds_7d"),
            "dca_usd_7d": r.get("dca_usd_7d"),
            "dca_unpriced_7d": r.get("dca_unpriced_7d"),
            "last_activity_ts": r.get("last_activity_ts"),
            "coverage": (r.get("coverage") or {}).get("mode"),
        })
    return out


def export(fmt: str, chain: str | None = None, who: str = "mine"):
    """(body, media_type, filename), or None for a format this box cannot
    write. Every matching wallet, never just the visible page."""
    from services import wallet_export as wx
    fmt = (fmt or "xlsx").lower()
    if fmt not in wx.FORMATS:
        return None
    data = performance(chain, who)
    rows = export_rows(data)
    day = time.strftime("%Y%m%d", time.gmtime())
    stem = f"raytrack-tracked-wallets-{chain or 'all'}-{day}"
    if fmt == "xlsx":
        body = wx._xlsx(rows, EXPORT_COLUMNS, "Tracked wallets",
                        about=[("who", who), ("chain", chain or "all"),
                               ("note", data.get("note") or "")])
    elif fmt == "json":
        body = wx.as_json(data)
    else:
        body = wx._csv(rows, EXPORT_COLUMNS)
    media = {"txt": "text/plain; charset=utf-8",
             "csv": "text/csv; charset=utf-8",
             "json": "application/json",
             "xlsx": "application/vnd.openxmlformats-officedocument"
                     ".spreadsheetml.sheet"}[fmt]
    return body, media, f"{stem}.{fmt}"


# ------------------------------------------------------ daily performance --

#: The ledger totals copied into `wallet_perf_daily`, by the same names.
DAILY_TOTALS = ("realised_usd", "unrealised_usd", "total_pnl_usd",
                "value_usd", "cost_basis_usd", "invested_usd",
                "open_positions", "closed_positions", "graded_closed",
                "won_closed", "win_rate_pct", "valued_positions",
                "unvalued_positions", "trades", "buys", "sells",
                "last_trade_ts")


def snapshot_daily(*, now: int | None = None, force: bool = False) -> dict:
    """One `wallet_perf_daily` row per tracked wallet, once per UTC day.

    Asked for with a tracked buy that went ~12x unremarked: "make a
    database of its performance over time and all other wallets which get
    added to tracking". Every per-wallet table here is overwritten in
    place, so "how has this wallet done since we began tracking it" had
    only today's answer.

    From `performance(who="all", fresh=True)` -- the ONE batched ledger
    build the page uses, no provider call -- plus each wallet's stored
    verdict and its entry outcomes (open, reached 2x/5x/10x, best sampled
    multiple). UNKNOWN STAYS NULL: unrealised the ledger could not price is
    NULL beside `unvalued_positions`, a ledger that could not be read
    writes no money at all, and EVM wallets (save-only, no entries) carry
    no entry counts rather than zeros. Gated on `perf_history.last_day`, so
    the wallet-alpha loop may call it every pass."""
    from data import entry_outcomes as EO, perf_history as PH
    from data import wallet_verdicts as WV
    t = int(now or time.time())
    day = PH.day_of(t)
    last = PH.last_day()
    if not force and last is not None and int(last) >= day:
        return {"ran": False, "day": day, "why": "already written today"}
    data = performance(None, "all", fresh=True, now=t)
    if not data.get("ok"):
        return {"ran": False, "day": day,
                "error": data.get("reason") or "performance unavailable"}
    by_chain: dict = {}
    for r in data.get("rows") or []:
        ch = r.get("chain")
        # "evm" is a family, not a chain: an EVM wallet RayTrack holds no
        # trade for has nothing to record on any chain.
        if ch and ch != "evm" and r.get("address"):
            by_chain.setdefault(ch, []).append(r)
    rows: list = []
    for ch, items in by_chain.items():
        addrs = [r["address"] for r in items]
        verdicts = WV.for_alert(ch, addrs) or {}
        entries = (EO.for_wallets(ch, addrs, limit_each=1000) or {}
                   if ch == "solana" else None)
        for r in items:
            a = r["address"]
            tot = r.get("totals") or {}
            out = {"chain": ch, "wallet": a,
                   "coverage_mode": (r.get("coverage") or {}).get("mode")}
            if r.get("read") and not r.get("read_error"):
                out.update({k: tot.get(k) for k in DAILY_TOTALS})
            else:
                out["detail"] = {"read_error": r.get("read_error")
                                 or "the ledger was not read"}
            v = verdicts.get(a) or {}
            for k in ("trader_quality", "lifetime_quality", "follow_state"):
                out[k] = v.get(k)
            if entries is not None:
                mine = entries.get(a) or []
                tops = [float(e.get("milestone_top") or 0) for e in mine]
                peaks = [float(e["peak_multiple"]) for e in mine
                         if e.get("peak_multiple") is not None]
                out.update({
                    "entries_open": sum(1 for e in mine
                                        if e.get("state") in EO.OPEN_STATES),
                    "entries_2x": sum(1 for x in tops if x >= 2),
                    "entries_5x": sum(1 for x in tops if x >= 5),
                    "entries_10x": sum(1 for x in tops if x >= 10),
                    "best_multiple": max(peaks) if peaks else None})
            rows.append(out)
    written = PH.put(rows, now=t)
    return {"ran": True, "day": day, "wallets": len(rows),
            "written": written}
