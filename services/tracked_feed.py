"""Tracked-wallet cards on the dashboard: the feed, its chips, and one
wallet's performance over time.

Reported with a "🟢 BUY $HeeHaw ... tracked in this group" card: "I got this
alert, now I wanna see this tracking alert on dashboard in the respective
category and it didnt show, or if it did I couldn't navigate." Every alert
surface on the dashboard read the judges' `alerts` table, which a tracked
wallet's card never reached, so no page could list it. The cards are
recorded in `data.tracked_alerts` now (one row per card per room, sent or
not and why); this module is what the dashboard reads of them, beside
`data.entry_outcomes` (what became of each entry) and `data.perf_history`
(one row per tracked wallet per day).

STORED READS ONLY: a dashboard GET never calls a provider. UNKNOWN IS NOT
ZERO: an unpriced card keeps `usd` None, a wallet with no daily snapshot has
no series rather than a flat line, and a store that cannot be read says so
instead of answering "no cards".
"""
from __future__ import annotations

import time

import config
import personal
from data import entry_outcomes as EO
from data import perf_history as PH
from data import tracked_alerts as TA
from data.models import norm_address

DAY = 86400
PAGE_MAX = 500
#: How many entries a wallet's history lists, and how many the Tracked
#: Wallets card summarises (newest first; a summary of a capped list says so).
ENTRIES_SHOWN = 50
SUMMARY_ENTRIES = 200
#: One wallet's history page summarises every entry it has, up to this
#: (retention keeps ~500 closed per wallet plus the open ones).
HISTORY_SUMMARY = 5000
#: Follow-ups name the card they replied to. Resolving one is a read per
#: (room, wallet, token); a page of a hundred rows is bounded by this.
REPLY_LOOKUPS = 30
#: A PENDING row this old was claimed and never settled: the process died
#: between the claim and Telegram's answer.
PENDING_STUCK = 600

KIND_LABEL = {
    "buy": "Buy", "add": "Add", "new_position": "New position", "dca": "DCA",
    "large_change": "Large change", "confluence": "Confluence",
    "sell": "Sell", "trim": "Trim", "take_profit": "Take profit",
    "exit": "Exit", "transfer_out": "Moved out", "multiple": "Multiple",
    "airdrop": "Airdrop", "mint": "Mint",
}

#: Every `kind` value the feed accepts besides a single kind, and the kinds
#: it lists. The first five are the categories a link may name; the last
#: three are the page's own chips, so the chips never overlap (a sell is a
#: Sell, not also an Exit).
GROUPS: dict[str, tuple] = {
    "entries": ("buy", "add", "new_position", "dca", "large_change"),
    "exits": ("sell", "trim", "take_profit", "exit"),
    "transfers": ("transfer_out",),
    # A token ARRIVING (`alerts.deliver_received`): its value is a stored
    # price, never a trade, so it is neither an entry nor an exit.
    "received": TA.INBOUND_KINDS,
    "multiples": ("multiple",),
    "buys": ("buy", "new_position"),
    "adds": ("add", "dca", "large_change"),
    "sells": ("sell", "trim"),
}
NOT_SENT = "notsent"
NOT_SENT_STATES = (TA.SUPPRESSED, TA.FAILED)

#: The page's chips, in order. Every key is a `kind` the feed accepts; the
#: SPA's fallback list is pinned to this one by a test.
CHIPS = (("", "All"), ("buys", "Buys"), ("adds", "Adds"), ("sells", "Sells"),
         ("take_profit", "Take profit"), ("exit", "Exits"),
         ("transfers", "Transfers"), ("received", "Received"),
         ("multiples", "Multiples"),
         ("confluence", "Confluence"), (NOT_SENT, "Not sent"))

NOTE = ("Every card a tracked wallet raised, in every room it reached or was "
        "kept from, recorded from this release on. Cards sent before it were "
        "never stored, so they cannot be listed here.")


def _ready() -> bool:
    try:
        from data import store
        return bool(store.ready())
    except Exception:                                        # noqa: BLE001
        return False


def _admins() -> set:
    try:
        return {int(a) for a in (getattr(config, "ADMIN_IDS", None) or [])}
    except (TypeError, ValueError):
        return set()


# ------------------------------------------------------------- the filter --

def parse_filter(kind: str | None, state: str | None):
    """(kinds, states) for `data.tracked_alerts.feed`, None meaning "any".
    Raises ValueError naming the value it does not know: a typo'd filter
    that quietly listed everything would read as a finding."""
    k = (kind or "").strip().lower()
    kinds = states = None
    if k == NOT_SENT:
        states = list(NOT_SENT_STATES)
    elif k in GROUPS:
        kinds = list(GROUPS[k])
    elif k in TA.KINDS:
        kinds = [k]
    elif k and k != "all":
        raise ValueError("kind must be one of "
                         + ", ".join(sorted({*GROUPS, *TA.KINDS, NOT_SENT})))
    s = (state or "").strip().upper()
    if s:
        if s == NOT_SENT.upper():
            want = list(NOT_SENT_STATES)
        elif s in TA.STATES:
            want = [s]
        else:
            raise ValueError("state must be one of "
                             + ", ".join((*TA.STATES, NOT_SENT)))
        # Both given: the rows that are both. An empty list here means
        # NOTHING matches -- never "no state filter", which is what the
        # reader takes an empty list to mean.
        states = want if states is None else [x for x in states if x in want]
    return kinds, states


def _total(raw: dict, kinds, states) -> int:
    n = 0
    for k, by in (raw or {}).items():
        if kinds is not None and k not in kinds:
            continue
        for s, c in (by or {}).items():
            if states is not None and s not in states:
                continue
            n += int(c or 0)
    return n


def chips(raw: dict) -> list[dict]:
    """The page's chips with how many rows each would list."""
    by_kind = {k: sum(int(c or 0) for c in (by or {}).values())
               for k, by in (raw or {}).items()}
    out = []
    for key, label in CHIPS:
        if key == "":
            n = sum(by_kind.values())
        elif key == NOT_SENT:
            n = sum(int((by or {}).get(s) or 0) for by in (raw or {}).values()
                    for s in NOT_SENT_STATES)
        else:
            n = sum(by_kind.get(k, 0) for k in GROUPS.get(key, (key,)))
        out.append({"key": key, "label": label, "n": n})
    return out


def by_state(raw: dict) -> dict:
    out = {s: 0 for s in TA.STATES}
    for by in (raw or {}).values():
        for s, c in (by or {}).items():
            out[s] = out.get(s, 0) + int(c or 0)
    return out


# ---------------------------------------------------------------- the rows --

def _group_of(kind: str) -> str:
    if kind == "confluence":
        return "confluence"
    if kind == "multiple":
        return "multiple"
    if kind == "transfer_out":
        return "transfer"
    if kind in TA.INBOUND_KINDS:
        return "received"
    if kind in TA.EXIT_KINDS:
        return "exit"
    return "entry"


def _room_names() -> tuple[dict, dict]:
    """({chat_id: tracking-room label}, {chat_id: the chat's own title}).
    The titles come from the access list the bot keeps (`/rooms` reads the
    same one); a room with neither is "another chat", never a bare id."""
    labels: dict = {}
    try:
        labels = {int(r["id"]): r["label"] for r in personal.tracking_rooms()}
    except Exception:                                        # noqa: BLE001
        pass
    titles: dict = {}
    try:
        import access
        for c in access.chats():
            try:
                if c.get("title"):
                    titles[int(c.get("id"))] = str(c["title"])
            except (TypeError, ValueError):
                continue
    except Exception:                                        # noqa: BLE001
        pass
    return labels, titles


def room_label(chat_id, user_id, labels: dict, titles: dict,
               admins: set) -> str:
    """Home / Godfather / the chat's own title / a DM / "another chat" --
    the same words Tracked Wallet Performance uses for a list's room."""
    try:
        c = int(chat_id)
    except (TypeError, ValueError):
        return "another chat"
    if c in labels:
        return labels[c]
    if titles.get(c):
        return titles[c]
    if user_id is not None and c == user_id:
        return "your DM" if c in admins else "a DM"
    return "another chat"


def names(addrs: list) -> dict:
    """{address: name}: the canonical nickname, else the name an ADMIN gave
    it in their own list. Another person's private list name is never shown
    (`services/tracked_wallets` keeps the same rule)."""
    out: dict = {}
    try:
        from data import nicknames
        out = dict(nicknames.many(addrs) or {})
    except Exception:                                        # noqa: BLE001
        pass
    want = {a for a in addrs if a and a not in out}
    if want:
        admins = _admins()
        try:
            for e in personal.entries():
                a = e.get("address")
                if a in want and e.get("user_id") in admins and e.get("name"):
                    out.setdefault(a, e["name"])
        except Exception:                                    # noqa: BLE001
            pass
    return out


def _symbols(pairs: set) -> dict:
    """{(chain, token): symbol} for tokens a row did not name itself."""
    out: dict = {}
    by_chain: dict = {}
    for ch, t in pairs:
        by_chain.setdefault(ch, []).append(t)
    if not by_chain:
        return out
    try:
        from services import wallet_ledger
    except Exception:                                        # noqa: BLE001
        return out
    for ch, toks in by_chain.items():
        try:
            for t, s in (wallet_ledger.symbols(ch, toks) or {}).items():
                if s:
                    out[(ch, t)] = s
        except Exception:                                    # noqa: BLE001
            continue
    return out


def _status(state: str, why, created_at, now: int) -> str:
    if state == TA.SENT:
        return "Sent"
    if state == TA.SUPPRESSED:
        return f"Not sent: {why}" if why else "Not sent (no reason recorded)"
    if state == TA.FAILED:
        return f"Failed: {why}" if why else "Failed (Telegram gave no reason)"
    if now - int(created_at or now) > PENDING_STUCK:
        return "Not settled: the send's outcome was never recorded"
    return "Sending"


def _replies(rows: list[dict]) -> dict:
    """{(chain, chat_id, message_id): row} for every card a row on this page
    replied to. The page's own rows first -- the buy a follow-up continues is
    usually beside it -- then one bounded read per (room, wallet, token)."""
    known: dict = {}
    for r in rows:
        if r.get("message_id") and r.get("state") == TA.SENT:
            known[(r["chain"], int(r["chat_id"]), int(r["message_id"]))] = r
    want: dict = {}
    for r in rows:
        if r.get("reply_to"):
            key = (r["chain"], int(r["chat_id"]), r["wallet"], r["token"])
            want.setdefault(key, set()).add(int(r["reply_to"]))
    looked = 0
    for (ch, chat, w, t), msgs in want.items():
        if all((ch, chat, m) in known for m in msgs):
            continue
        if looked >= REPLY_LOOKUPS:
            break
        looked += 1
        for r in TA.feed(chain=ch, wallet=w, token=t, chat_id=chat,
                         states=[TA.SENT], limit=100) or []:
            if r.get("message_id"):
                known.setdefault((ch, chat, int(r["message_id"])), r)
    return known


def shape(rows: list[dict], *, now: int | None = None) -> list[dict]:
    """The stored rows in the page's shape: who (canonical name), what
    token, which room, sent or why not, and what it replied to."""
    now = int(now or time.time())
    rows = [dict(r) for r in rows or []]
    nick = names(list(dict.fromkeys(r.get("wallet") for r in rows)))
    syms = _symbols({(r["chain"], r["token"]) for r in rows
                     if not r.get("symbol") and r.get("token")})
    labels, titles = _room_names()
    admins = _admins()
    known = _replies(rows)
    out = []
    for r in rows:
        kind = str(r.get("kind") or "")
        state = str(r.get("state") or "")
        chat = int(r["chat_id"])
        parent = None
        if r.get("reply_to"):
            p = known.get((r["chain"], chat, int(r["reply_to"])))
            parent = ({"id": p.get("id"), "kind": p.get("kind"),
                       "kind_label": KIND_LABEL.get(p.get("kind"), p.get("kind")),
                       "created_at": p.get("created_at"),
                       "message_id": int(r["reply_to"])} if p else
                      {"id": None, "kind": None, "kind_label": None,
                       "created_at": None, "message_id": int(r["reply_to"])})
        out.append({
            "id": r.get("id"), "chain": r.get("chain"),
            "token": r.get("token"),
            "symbol": r.get("symbol") or syms.get((r["chain"], r["token"])),
            "wallet": r.get("wallet"), "nickname": nick.get(r.get("wallet")),
            "kind": kind, "kind_label": KIND_LABEL.get(kind, kind),
            "group": _group_of(kind),
            "state": state, "sent": state == TA.SENT,
            "status": _status(state, r.get("why"), r.get("created_at"), now),
            "why": r.get("why"),
            "room": str(chat),
            "room_label": room_label(chat, r.get("user_id"), labels, titles,
                                     admins),
            "message_id": r.get("message_id"), "reply_to": r.get("reply_to"),
            "replied_to": parent,
            # None is an unpriced card, never $0 -- and so on for each.
            "usd": r.get("usd"), "qty": r.get("qty"),
            "price_usd": r.get("price_usd"), "mcap_usd": r.get("mcap_usd"),
            "multiple": r.get("multiple"), "tx_hash": r.get("tx_hash"),
            "categories": r.get("categories") or [],
            "detail": r.get("detail") if isinstance(r.get("detail"), dict)
            else None,
            "created_at": r.get("created_at"),
        })
    return out


def _clean_chain(chain) -> str | None:
    c = (chain or "").strip().lower()
    return None if c in ("", "all") else c


def feed(*, kind: str | None = None, state: str | None = None,
         chain: str | None = None, wallet: str | None = None,
         token: str | None = None, days: int | None = None,
         offset: int = 0, limit: int = 100, now: int | None = None) -> dict:
    """GET /tracked-alerts: a page of cards, newest first, with the chip
    counts for the same chain / wallet / token / range."""
    now = int(now or time.time())
    try:
        kinds, states = parse_filter(kind, state)
    except ValueError as e:
        return {"ok": False, "bad_request": True, "reason": str(e)}
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    chain = _clean_chain(chain)
    wallet = (wallet or "").strip() or None
    token = (token or "").strip() or None
    since = now - int(days) * DAY if days else None
    limit = max(1, min(int(limit or 100), PAGE_MAX))
    offset = max(0, int(offset or 0))
    raw = TA.counts(chain=chain, wallet=wallet, token=token, since=since)
    if states == []:
        rows, total = [], 0
    else:
        rows = TA.feed(chain=chain, wallet=wallet, token=token, kinds=kinds,
                       states=states, since=since, limit=limit, offset=offset)
        total = _total(raw, kinds, states)
    if raw is None or rows is None:
        # Reviewed: a failed read came back as total 0 and no rows, and the
        # page said "No tracked-wallet card recorded yet." A failed lookup
        # is not a finding.
        return {"ok": False, "reason": "the tracked cards could not be read"}
    return {
        "ok": True, "rows": shape(rows, now=now), "total": total,
        "offset": offset, "limit": limit,
        "chips": chips(raw), "by_state": by_state(raw),
        "filters": {"kind": (kind or "").strip().lower() or None,
                    "state": (state or "").strip().upper() or None,
                    "chain": chain, "wallet": wallet, "token": token,
                    "range": int(days) if days else None},
        "note": NOTE, "provider_calls": 0,
    }


def for_wallet(chain: str, wallet: str, limit: int = 50) -> dict | None:
    """One wallet's newest cards, for the wallet page's Alerts sub-tab.

    None when the cards could not be read (no durable store, or a read that
    failed): `wallet_terminal.alerts` passes it on as `tracked: null` and
    the page says "could not be read". Reviewed: this answered total 0 and
    "No tracked-wallet card recorded for it" about a wallet whose BUY card
    the owner was holding -- a failed lookup printed as a finding."""
    chain = (chain or "solana").lower()
    if not _ready():
        return None
    w = norm_address(chain, wallet)
    raw = TA.counts(chain=chain, wallet=w)
    rows = TA.feed(chain=chain, wallet=w, limit=max(1, min(int(limit), 200)))
    if raw is None or rows is None:
        return None
    return {"rows": shape(rows), "total": _total(raw, None, None),
            "chips": [c for c in chips(raw) if c["n"]],
            "link": f"/admin/tracked-alerts?chain={chain}&wallet={w}",
            "note": NOTE}


# ------------------------------------------------- performance over time --

#: The daily columns the page draws or prints. The rest of the row stays in
#: the store (and in the export a later page may want).
SERIES_FIELDS = ("day", "realised_usd", "unrealised_usd", "total_pnl_usd",
                 "value_usd", "cost_basis_usd", "open_positions",
                 "valued_positions", "unvalued_positions", "win_rate_pct",
                 "graded_closed", "trades", "entries_open", "entries_2x",
                 "entries_5x", "entries_10x", "best_multiple")


def _series_rows(rows: list[dict]) -> list[dict]:
    return [{k: r.get(k) for k in SERIES_FIELDS} for r in rows or []]


def sold_pct(e: dict) -> float | None:
    """How much of the bag it sold, as a percent. From the quantities when
    both are known; else `sold_share`, a 0-1 quantity ratio. None when
    neither was measured -- never 0%."""
    sold, bought = e.get("qty_sold"), e.get("qty_bought")
    if sold is not None and bought:
        return round(max(0.0, min(100.0, 100.0 * float(sold) / float(bought))), 1)
    share = e.get("sold_share")
    if share is None:
        return None
    share = float(share)
    return round(max(0.0, min(100.0, share * 100.0 if share <= 1.0 else share)), 1)


def state_label(e: dict) -> str:
    """holding / sold N% / exited at Nx / moved out / unknown."""
    st = e.get("state")
    if st == EO.HOLDING:
        return "holding"
    if st == EO.TRIMMED:
        p = sold_pct(e)
        if p is not None and p > 0:
            return f"sold {p:.0f}%"
        if e.get("qty_transferred_out"):
            return "moved part out"
        return "sold part"
    if st == EO.EXITED:
        m = e.get("exit_multiple")
        return f"exited at {float(m):.1f}x" if m is not None else "exited"
    if st == EO.TRANSFERRED:
        return "moved out (not sold)"
    return "unknown"


def _rung(key: str) -> float:
    try:
        return float(str(key).lower().rstrip("x"))
    except ValueError:
        return 0.0


def entry_row(e: dict, sym: str | None = None) -> dict:
    ms = e.get("milestones") if isinstance(e.get("milestones"), dict) else {}
    return {
        "token": e.get("token"), "symbol": e.get("symbol") or sym,
        "entry_tx": e.get("entry_tx"), "entry_ts": e.get("entry_ts"),
        "entry_price_usd": e.get("entry_price_usd"),
        "entry_mcap_usd": e.get("entry_mcap_usd"),
        "entry_market_basis": e.get("entry_market_basis"),
        "cost_usd": e.get("cost_usd"), "buys": e.get("buys"),
        "multiple_now": e.get("multiple_now"),
        "last_mcap_usd": e.get("last_mcap_usd"),
        "last_price_ts": e.get("last_price_ts"),
        "peak_multiple": e.get("peak_multiple"),
        "peak_mcap_usd": e.get("peak_mcap_usd"), "peak_ts": e.get("peak_ts"),
        "milestones": [{"rung": k, "ts": v} for k, v in
                       sorted(ms.items(), key=lambda kv: _rung(kv[0]))],
        "state": e.get("state"), "state_label": state_label(e),
        "sold_pct": sold_pct(e), "realised_usd": e.get("realised_usd"),
        "exit_multiple": e.get("exit_multiple"),
        "exited_at": e.get("exited_at"),
    }


def entry_summary(rows: list[dict], capped_at: int | None = None) -> dict:
    """One line for a Tracked Wallets card: how many entries, how many still
    open, how many reached 2x / 5x / 10x at their peak, the best peak. A
    peak never measured is not a 1x: it is left out of the best, and the
    count of unmeasured entries rides beside it."""
    peaks = [float(r["peak_multiple"]) for r in rows
             if r.get("peak_multiple") is not None]
    return {
        "total": len(rows),
        "capped": bool(capped_at and len(rows) >= capped_at),
        "open": sum(1 for r in rows if r.get("state") in EO.OPEN_STATES),
        "exited": sum(1 for r in rows if r.get("state") == EO.EXITED),
        "hit_2x": sum(1 for p in peaks if p >= 2),
        "hit_5x": sum(1 for p in peaks if p >= 5),
        "hit_10x": sum(1 for p in peaks if p >= 10),
        "best_peak": max(peaks) if peaks else None,
        "unmeasured": len(rows) - len(peaks),
        "newest_ts": max((r.get("entry_ts") or 0 for r in rows), default=None)
        or None,
    }


def attach_history(rows: list[dict], *, now: int | None = None,
                   days: int = 30) -> None:
    """Give each Tracked Wallets row its last `days` of daily snapshots
    (`series_30d`) and its entry-outcome summary (`entries`), in one batched
    read per chain each. A wallet with no snapshot gets an empty series: not
    tracked long enough is not a flat line."""
    by_chain: dict = {}
    for r in rows:
        ch = r.get("chain")
        if ch and ch != "evm":
            by_chain.setdefault(ch, []).append(r["address"])
    series: dict = {}
    entries: dict = {}
    unread: set = set()
    for ch, addrs in by_chain.items():
        for a, s in (PH.series(ch, addrs, days=days, now=now) or {}).items():
            series[(ch, a)] = s
        got = EO.for_wallets(ch, addrs, limit_each=SUMMARY_ENTRIES)
        if got is None:
            # Unknown, not "No entry recorded yet": the card says the
            # entries could not be read (the same rule as `for_wallet`).
            unread.add(ch)
            continue
        for a, e in got.items():
            entries[(ch, a)] = e
    for r in rows:
        key = (r.get("chain"), norm_address(r.get("chain") or "solana",
                                            r.get("address") or ""))
        r["series_30d"] = _series_rows(series.get(key) or [])
        r["entries"] = (None if r.get("chain") in unread else
                        entry_summary(entries.get(key) or [],
                                      capped_at=SUMMARY_ENTRIES))


def history(chain: str, wallet: str, *, days: int = 90,
            now: int | None = None) -> dict:
    """GET /tracked-wallets/{chain}/{address}/history: the wallet's daily
    performance series, what became of its entries, and its card counts."""
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    chain = (chain or "solana").lower()
    w = norm_address(chain, wallet)
    days = max(1, min(int(days or 90), 730))
    s = (PH.series(chain, [w], days=days, now=now) or {}).get(w) or []
    # The summary counts EVERY stored entry (HISTORY_SUMMARY, marked capped
    # past it) and the list shows the newest ENTRIES_SHOWN. Reviewed: the
    # summary was built from the 50 listed, uncapped, so a wallet with 300
    # entries showed "Entries 50" -- a floor printed as the total, and a
    # best peak that left out its older winners -- beside a Tracked Wallets
    # card saying "200+ entries". Still one read: `for_wallets` fetches
    # every row of the wallet and only trims in Python.
    got = EO.for_wallets(chain, [w], limit_each=HISTORY_SUMMARY)
    if got is None:
        return {"ok": False, "reason": "its entries could not be read"}
    all_ents = got.get(w) or []
    ents = all_ents[:ENTRIES_SHOWN]
    syms = _symbols({(chain, e["token"]) for e in ents
                     if not e.get("symbol") and e.get("token")})
    raw = TA.counts(chain=chain, wallet=w)
    admins = _admins()
    labels, titles = _room_names()
    rooms = []
    others = 0
    try:
        for e in personal.entries():
            if e.get("address") != w:
                continue
            if e.get("user_id") in admins:
                rooms.append({
                    "room": str(e["chat_id"]),
                    "room_label": room_label(e["chat_id"], e["user_id"],
                                             labels, titles, admins),
                    "tracking": bool(e.get("tracking")),
                    "alerts": bool(e.get("alerts"))})
            elif e.get("tracking"):
                others += 1
    except Exception:                                        # noqa: BLE001
        pass
    return {
        "ok": True, "chain": chain, "wallet": w,
        "nickname": names([w]).get(w), "days": days,
        "series": _series_rows(s),
        "first_day": s[0]["day"] if s else None,
        "entries": [entry_row(e, syms.get((chain, e.get("token"))))
                    for e in ents],
        # More than are listed -- exactly ENTRIES_SHOWN is the whole list.
        "entries_capped": len(all_ents) > ENTRIES_SHOWN,
        "summary": entry_summary(all_ents, capped_at=HISTORY_SUMMARY),
        # A card count that could not be read is unknown, never 0.
        "chips": chips(raw) if raw is not None else None,
        "total_cards": _total(raw, None, None) if raw is not None else None,
        "rooms": rooms, "tracked_by_others": others,
        "links": {
            "wallet": f"/admin/wallets/{chain}/{w}",
            "tracked": f"/admin/tracked?who=all&wallet={w}",
            "alerts": f"/admin/tracked-alerts?chain={chain}&wallet={w}"},
        "note": ("One row per day, written by the daily snapshot from "
                 "RayTrack's own ledger. A day it could not price stays "
                 "blank, never $0; a wallet tracked since today has no line "
                 "yet."),
        "provider_calls": 0,
    }
