"""THE PULSE: the dashboard's live feed of what the bot just did.

Owner, 2026-10-21: "even after doing this I dont think the website will
look lively". The Pulse page is a trading-terminal feed: a dormant wallet
waking, a good wallet buying, two or more tracked wallets on one token, a
tracked buy crossing 2x / 5x, every watch alert -- each card with what the
token did since.

THE HARD RULES (the outage on 2026-10-21 came from breaking their siblings):

  * `publish` is an O(1) append to an in-memory ring (`collections.deque`,
    bounded) from code paths that ALREADY ran -- a card Telegram accepted,
    a rung reply that landed. It reads nothing, writes nothing, awaits
    nothing and never raises: the alert path is the bot, the feed is a
    window onto it. Nothing is added to the webhook's store traffic or to
    /health.
  * Every read that costs anything -- the newest STORED price per token
    (outcome since the alert), the good-roster set, the warm start from the
    record -- runs from a dashboard GET in a worker thread
    (`asyncio.to_thread`), batched, indexed, LIMITed and cached. No GET
    calls a provider.
  * The stream sends what the ring holds, presented with the CACHED roster
    set; it reads nothing either.

Never print a claim the data does not support: an outcome is drawn only
when BOTH prices are known and the stored one is newer than the event; a
failed read is said as a failed read, never as "no price"; the ring is
in-memory, so counts say which stretch they cover ("since 14:02") when it
is not the whole day; a warm start that hit its LIMIT says "at least".
"""
from __future__ import annotations

import asyncio
import collections
import json
import threading
import time

# ------------------------------------------------------------- the ring ----

#: Events the ring keeps. A busy day is a few hundred cards; the page shows
#: 100 at a time.
RING_MAX = 500
#: Dedup keys remembered (a card goes to several rooms; one event per card).
KEYS_MAX = 4000
#: The warm start replays the record of the last day: stored SENT tracked
#: cards and watch alerts from BEFORE this process booted, each read
#: newest-first and LIMITed (a redeploy empties the ring; the page must not
#: open dead after every push).
WARM_WINDOW_S = 86400
WARM_TRACKED_LIMIT = 600
WARM_ALERTS_LIMIT = 300
#: Stored watch alerts of one wallet, token, kind and size this close
#: together are one sighting's rooms (see `_warm_alerts`).
WARM_SAME_SIGHTING_S = 300
#: The good-roster set, refreshed in the GET's thread at most this often.
GOOD_TTL_S = 300
GOOD_MAX = 20000
#: A built page is served this long while no new event has arrived.
PAGE_TTL_S = 10
PAGE_MAX = 200
#: Live streams open at once (each is one coroutine and one Event).
STREAM_MAX = 8
STREAM_BEAT_S = 15
#: A stream closes itself after this long; the page reconnects with
#: `after=` the last id it saw, so nothing is missed and nothing is held
#: open for ever by a tab nobody closed.
STREAM_LIFE_S = 600
STREAM_BACKLOG = 60
#: A warm start that failed is tried again after this long (a store busy
#: at the first GET must not lose the day before for the process's life).
WARM_RETRY_S = 60
#: A crowd's members kept (the union of every room's card), and how many a
#: payload carries. Past the first the count is a floor and says so.
MEMBERS_KEEP = 200
MEMBERS_SHOWN = 12

KINDS = ("watch", "trade", "crowd", "multiple")
#: The filter segments the page offers, in order (the ONE vocabulary: the
#: page draws these, never a typed list of its own).
CATS = (("all", "All"), ("dormant", "Dormant"), ("good", "Good wallets"),
        ("confluence", "Confluence"), ("win", "Wins"))
FIELDS = ("chain", "wallet", "token", "symbol", "usd", "usd_floor",
          "value_usd", "ref_price", "ref_basis", "mcap", "labels", "badges",
          "topup", "reasons", "side", "change", "multiple", "rung", "peak",
          "members", "members_floor", "independent", "card_n", "venue")
#: A crowd's facts that belong to ONE card and travel together: the count,
#: the wallets it was over and the combined size. Mixed across rooms' cards
#: (one room's count over another's members) they claimed linkage nobody
#: found and understated the money.
CARD_FACTS = ("independent", "card_n", "usd", "usd_floor")

BOOT_TS = int(time.time())

_LOCK = threading.Lock()
_RING: collections.deque = collections.deque(maxlen=RING_MAX)
_KEYS: "collections.OrderedDict[str, dict]" = collections.OrderedDict()
_SEQ = [0]
_STATE: dict = {"published": 0, "merged": 0, "failed": 0, "dropped": 0,
                "dropped_newest_ts": None, "last_ts": None}
_SUBS: set = set()

_TRACKED_BUY = ("buy", "add", "new_position", "dca", "large_change")
_TRACKED_SELL = ("sell", "trim", "take_profit", "exit")


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _pos(v):
    """A price or a size that means something: positive, else unknown.
    `enrich.token` says an unread price as 0.0 -- unknown, never $0."""
    f = _num(v)
    return f if f is not None and f > 0 else None


def _norm(chain, address):
    if not address:
        return None
    try:
        from data.models import norm_address
        return norm_address((chain or "").lower(), str(address))
    except Exception:                                        # noqa: BLE001
        return str(address)


def publish(kind: str, *, key: str | None = None, ts=None,
            merge: bool = False, **fields) -> int | None:
    """Append one event the bot ALREADY acted on. O(1); never raises.

    `key` dedups: the same card reaching three rooms is one event, and a
    second publish of a key returns the first event's id. `merge` (a
    confluence the next room saw with more members) folds the newer facts
    into the event already shown instead of adding a second one.
    Subscribers are poked with `call_soon_threadsafe`, so a publish from a
    worker thread is as safe as one from the loop."""
    try:
        if kind not in KINDS:
            return None
        ev = {k: v for k, v in fields.items() if k in FIELDS and v is not None}
        if ev.get("chain"):
            ev["chain"] = str(ev["chain"]).lower()
        for f in ("token", "wallet"):
            if ev.get(f):
                ev[f] = _norm(ev.get("chain"), ev[f])
        if ev.get("members"):
            ms = []
            for m in ev["members"]:
                m = _norm(ev.get("chain"), m) if m else None
                if m and m not in ms:
                    ms.append(m)
            if len(ms) > MEMBERS_KEEP:
                ms, ev["members_floor"] = ms[:MEMBERS_KEEP], True
            ev["members"] = ms
        t = int(_num(ts) or time.time())
        with _LOCK:
            old = _KEYS.get(key) if key else None
            if old is not None:
                if merge:
                    _merge(old, ev)
                    _STATE["merged"] += 1
                    subs = list(_SUBS)
                else:
                    return old["id"]
            else:
                _SEQ[0] += 1
                ev.update(id=_SEQ[0], ts=t, kind=kind, source="live", rev=0)
                if key:
                    ev["key"] = key
                if len(_RING) == _RING.maxlen:
                    gone = _RING[0]
                    _STATE["dropped"] += 1
                    _STATE["dropped_newest_ts"] = max(
                        _STATE["dropped_newest_ts"] or 0, gone.get("ts") or 0)
                    if gone.get("key"):
                        _KEYS.pop(gone["key"], None)
                _RING.append(ev)
                if key:
                    _KEYS[key] = ev
                    if len(_KEYS) > KEYS_MAX:
                        _KEYS.popitem(last=False)
                _STATE["published"] += 1
                _STATE["last_ts"] = t
                subs = list(_SUBS)
            out = (old or ev)["id"]
        for s in subs:
            s.poke()
        return out
    except Exception:                                        # noqa: BLE001
        _STATE["failed"] += 1
        return None


def _card_rank(ev: dict) -> tuple:
    """Which card said the most: the larger independent count, then the
    larger combined size (unknown below any known)."""
    ind, usd = _num(ev.get("independent")), _num(ev.get("usd"))
    return (-1 if ind is None else ind, -1 if usd is None else usd)


def _merge(old: dict, new: dict) -> None:
    """A crowd event seen again (another room's card, or the same
    confluence at a higher tier): members unioned -- each room sees only the
    wallets it tracks -- and the facts of the card that said the MOST kept
    TOGETHER (`CARD_FACTS`: its count, the wallets it was over, its size),
    never one card's count beside another's size. Everything else
    first-seen. Runs under `_LOCK`; readers copy each event under it, and
    lists are replaced, never mutated in place. `rev` counts the merges, so
    a page holding two copies keeps the newer one whole."""
    have = list(old.get("members") or [])
    for m in new.get("members") or []:
        if m not in have:
            have.append(m)
    if len(have) > MEMBERS_KEEP:
        have, old["members_floor"] = have[:MEMBERS_KEEP], True
    if new.get("members_floor"):
        old["members_floor"] = True
    if have:
        old["members"] = have
    if _card_rank(new) > _card_rank(old):
        for f in CARD_FACTS:
            if new.get(f) is not None:
                old[f] = new[f]
            else:
                old.pop(f, None)
    for f in ("ref_price", "mcap", "symbol"):
        if old.get(f) is None and new.get(f) is not None:
            old[f] = new[f]
    old["rev"] = int(old.get("rev") or 0) + 1


# ------------------------------------------- what each path already knew ---

def _chain_of(token, *readings) -> str | None:
    """THE chain decision (`audit.chains.chain_for`), never `x or "solana"`:
    an 0x token is never Solana whatever a payload defaulted."""
    try:
        from audit import chains as _chains
        return _chains.chain_for(token, *readings)
    except Exception:                                        # noqa: BLE001
        return next((r for r in readings if r), None)


def watch_hit(hit: dict, intel: dict | None = None) -> int | None:
    """A watch alert Telegram accepted (`app` -- after `datarecord.watch_alert`
    on all three send paths). Exactly the hit the card was drawn from, and
    the enrichment the card read: the WHO badges are the card's own
    (`render.hit_tiers` -- the whale gate and the own-rhythm dormancy check),
    and a top-up (`kind` "dca", the quiet-window note carrying the first
    buy's labels) is a top-up, never a second wake. Pure arithmetic over
    the payload: no read."""
    try:
        from data.record import hit_chain
        chain = hit_chain(hit)
    except Exception:                                        # noqa: BLE001
        chain = _chain_of(hit.get("mint"), hit.get("chain"))
    snap = hit.get("token") or {}
    owner = hit.get("owner")
    topup = hit.get("kind") == "dca"
    try:
        from audit import render as _render
        badges = _render.hit_tiers({**hit, "intel": intel or {}}, topup=topup)
    except Exception:                                        # noqa: BLE001
        # The card's rule could not run: claim no badge at all rather than
        # the raw label the card may have withdrawn.
        badges = []
    return publish(
        "watch", key=f"watch:{chain}:{hit.get('sig') or ''}:{owner}",
        ts=hit.get("buyTs") or hit.get("ts"), chain=chain, wallet=owner,
        token=hit.get("mint"), symbol=hit.get("symbol") or None,
        usd=_pos(hit.get("buyUsd")),
        usd_floor=True if hit.get("buyUsdIsFloor") else None,
        ref_price=_pos(hit.get("priceUsd") or snap.get("price")),
        ref_basis="alert", mcap=_pos(hit.get("mcap") or snap.get("mcap")),
        labels=list(hit.get("labels") or []) or None, badges=list(badges),
        topup=True if topup else None,
        reasons=[str(r) for r in (hit.get("reasons") or [])[:2]] or None)


def tracked_card(chain: str, token: str, wallet: str, card_kind: str,
                 event_id: str, record: dict | None) -> int | None:
    """A tracked wallet's own card that reached at least one room
    (`alerts.deliver`, after the send loop). `record` is the measured
    fields its rows store: `usd` None is unpriced, never $0."""
    rec = record or {}
    detail = rec.get("detail") or {}
    ck = str(card_kind or "")
    side = ("buy" if ck in _TRACKED_BUY else "sell" if ck in _TRACKED_SELL
            else "out" if ck == "transfer_out" else "in")
    return publish(
        "trade", key=f"trade:{chain}:{event_id}", chain=chain, wallet=wallet,
        token=token, symbol=rec.get("symbol") or None, usd=_pos(rec.get("usd")),
        value_usd=_pos(detail.get("value_usd")),
        ref_price=_pos(rec.get("price_usd")), ref_basis="alert",
        mcap=_pos(rec.get("mcap_usd")), side=side, change=ck or None,
        multiple=_pos(detail.get("multiple")), venue=detail.get("venue"))


def crowd(conf: dict, tok: dict | None, now: int | None = None) -> int | None:
    """A confluence / distribution card that went out (`app._confluence`:
    the home copy reached a room, or a room's own card landed). One event
    per (side, token, window): a second room's card merges in."""
    try:
        from services import confluence as CF
        bucket = CF.bucket(now)
    except Exception:                                        # noqa: BLE001
        bucket = int(now or time.time()) // 3600
    tok = tok or {}
    side = conf.get("side") or "buy"
    token = conf.get("token")
    chain = _chain_of(token, conf.get("chain"))
    wallets = [m for m in conf.get("wallets") or [] if m.get("wallet")]
    return publish(
        "crowd", key=f"crowd:{side}:{chain}:{_norm(chain, token)}:{bucket}",
        merge=True, ts=now, chain=chain, token=token,
        symbol=tok.get("symbol") or None, usd=_pos(conf.get("combined_usd")),
        # The card's own "AT LEAST": a member with some trades unpriced.
        usd_floor=True if any(m.get("unpriced") for m in wallets) else None,
        ref_price=_pos(tok.get("price_usd")), ref_basis="alert",
        mcap=_pos(tok.get("mcap")), side=side,
        members=[m["wallet"] for m in wallets] or None,
        independent=conf.get("independent"), card_n=len(wallets) or None)


def rung(r: dict, step: int, now: int | None = None) -> int | None:
    """A multiples reply that landed (`tracked_outcomes.multiples_pass`):
    the entry crossed `step`x. The outcome is measured from the wallet's own
    fill (`ref_basis` "entry"), the peak is "at least" the sampled max."""
    return publish(
        "multiple",
        key=f"multiple:{r.get('token')}:{r.get('wallet')}:"
            f"{r.get('entry_tx')}:{step}",
        ts=now, chain=_chain_of(r.get("token"), r.get("chain")),
        wallet=r.get("wallet"),
        token=r.get("token"), symbol=r.get("symbol") or None,
        ref_price=_pos(r.get("entry_price_usd")), ref_basis="entry",
        rung=int(step), multiple=_pos(r.get("multiple_now")),
        peak=_pos(r.get("peak_multiple")),
        mcap=_pos(r.get("last_mcap_usd") or r.get("entry_mcap_usd")))


# ------------------------------------------------------- presentation -----

def _sym(ev: dict) -> str:
    s = ev.get("symbol")
    if s:
        return f"${s}"
    t = str(ev.get("token") or "")
    return f"{t[:4]}…{t[-4:]}" if len(t) > 10 else (t or "a token")


def _x(v) -> str:
    f = _num(v) or 0.0
    return f"{f:.0f}x" if f >= 10 else f"{f:.1f}x"


def present(ev: dict, good: frozenset | None) -> dict:
    """What the page draws for one event: its category, tier, title and
    subtitle, decided HERE (one place) for live and warm events alike.
    `good` is the roster set, None when it could not be read -- then no
    event is called good, and the payload says the set is unknown."""
    out = {k: v for k, v in ev.items() if k != "key"}
    chain, kind = ev.get("chain"), ev.get("kind")
    w = ev.get("wallet")
    members = list(ev.get("members") or [])
    if members:
        # The payload carries the first few; the count is the whole union
        # (a floor past MEMBERS_KEEP, said by `members_floor`).
        out["members"] = members[:MEMBERS_SHOWN]
        out["members_n"] = len(members)
    is_good = (None if good is None else
               bool(w) and (chain, w) in good)
    good_n = (None if good is None or not members else
              sum(1 for m in members if (chain, m) in good))
    # The card's own WHO badges (`render.hit_tiers`, carried on the event):
    # never the raw labels, which the card may have withdrawn (a whale it
    # could not show the money for) or reclassified (a Re-entry).
    badges = set(ev.get("badges") or [])
    topup = bool(ev.get("topup"))
    dormant = kind == "watch" and not topup and "DORMANT" in badges
    side, change = ev.get("side"), ev.get("change")
    sym = _sym(ev)
    cat, tier, sub = "other", "normal", None
    if kind == "multiple":
        step = int(_num(ev.get("rung")) or 0)
        cat, tier = "win", ("top" if step >= 5 else "high")
        title = f"{sym} hit {step}x"
        peak = _num(ev.get("peak"))
        sub = ("since a tracked wallet's buy" +
               (f" · peak at least {_x(peak)}" if peak and peak > step else ""))
    elif kind == "crowd":
        # The count, the wallets it was over and the size are ONE card's
        # (`CARD_FACTS`, the card that said the most); `members` is the
        # union of every room's card.
        n = int(_num(ev.get("independent")) or len(members) or 0)
        card_n = int(_num(ev.get("card_n")) or 0)
        total = len(members)
        floor = bool(ev.get("members_floor"))
        cat = "confluence"
        good_title = side != "sell" and bool(good_n) and good_n >= 2
        if side == "sell":
            title, tier = f"{n} tracked wallets sold {sym}", "high"
        elif good_title:
            title, tier = f"{good_n} good wallets bought {sym}", "top"
        else:
            title, tier = f"{n} tracked wallets bought {sym}", "high"
        in_all = (f"{'at least ' if floor else ''}{total} tracked wallets "
                  "in all")
        if card_n > n:
            # That card's OWN linkage: its wallets counted linked groups
            # once (`confluence.evaluate`). Never inferred from members
            # merged across rooms against one card's count.
            sub = f"{card_n} wallets, linked ones counted once"
        elif good_title:
            # The title already named the good ones; the sub says the rest
            # (it said "2 of them on the good roster" under "2 good wallets").
            sub = in_all if (floor or total > good_n) else None
        elif total > n or floor:
            sub = in_all
        elif good_n:
            sub = f"{good_n} of them on the good roster"
    elif kind == "watch":
        reasons = ev.get("reasons") or []
        sub = reasons[0] if reasons else None
        if topup:
            # A top-up inside the quiet window carries the FIRST buy's
            # labels; it is the same wallet adding, never a second wake and
            # never a top event (it chimed and counted twice).
            who = ("Good wallet" if is_good else
                   "Whale" if "WHALE" in badges else "Wallet")
            title = f"{who} topped up {sym}"
        elif dormant:
            cat, tier, title = "dormant", "top", f"Dormant wallet woke on {sym}"
        elif is_good:
            cat, tier, title = "good", "top", f"Good wallet bought {sym}"
        elif "WHALE" in badges:
            tier, title = "high", f"Whale bought {sym}"
        elif "FRESH" in badges:
            title = f"Fresh wallet bought {sym}"
        elif "SMART MONEY" in badges:
            title = f"Smart-money wallet bought {sym}"
        else:
            title = f"Watch alert on {sym}"
    else:                                                    # trade
        m = _num(ev.get("multiple"))
        if side == "buy":
            word = {"add": "added to", "dca": "added to",
                    "large_change": "added to",
                    "new_position": "opened"}.get(change or "", "bought")
            if is_good:
                cat, tier, title = "good", "top", f"Good wallet {word} {sym}"
            else:
                title = f"Tracked wallet {word} {sym}"
        elif change == "take_profit":
            title = f"Took profit on {sym}" + (f" at {_x(m)}" if m else "")
            if m and m >= 2:
                cat, tier = "win", "high"
        elif change == "trim":
            title = f"Trimmed {sym}" + (f" at {_x(m)}" if m else "")
        elif change == "exit":
            title = f"Sold all of {sym}" + (f" at {_x(m)}" if m else "")
        elif change == "transfer_out":
            title = f"Moved {sym} out"
            sub = "a transfer, not a sale"
        elif change in ("airdrop", "mint"):
            title = f"Received {sym} ({change})"
        else:
            title = f"Sold {sym}"
    out.update(cat=cat, tier=tier, good=is_good, good_n=good_n,
               dormant=dormant, title=title, subtitle=sub)
    return out


def _in_cat(e: dict, cat: str) -> bool:
    if cat in ("", "all", None):
        return True
    if cat == "good":
        return bool(e.get("good")) or bool(e.get("good_n"))
    return e.get("cat") == cat


# ------------------------------------------------------ the cached reads ---

_GOOD: dict = {"at": 0.0, "set": None, "error": None}
_GOOD_LOCK = threading.Lock()


def good_set(now: float | None = None) -> tuple:
    """The good roster as {(chain, wallet)}, refreshed at most every
    `GOOD_TTL_S` -- ONE read of `wallet_roster` (its primary key), LIMITed.
    Called from a GET's worker thread only. None when it could not be
    read: unknown, never "nobody is good"."""
    t = now or time.time()
    if _GOOD["set"] is not None and t - _GOOD["at"] < GOOD_TTL_S:
        return _GOOD["set"], _GOOD["error"]
    with _GOOD_LOCK:
        if _GOOD["set"] is not None and t - _GOOD["at"] < GOOD_TTL_S:
            return _GOOD["set"], _GOOD["error"]
        try:
            from data import engine, store as _ds
            if not _ds.ready():
                raise RuntimeError("the store is not open")
            rows = engine.query("SELECT chain, wallet FROM wallet_roster "
                                "LIMIT ?", (GOOD_MAX,))
            _GOOD.update(set=frozenset((r["chain"], r["wallet"]) for r in rows),
                         at=t, error=None)
        except Exception as e:                               # noqa: BLE001
            # Keep the last good answer if there is one; say the failure.
            _GOOD.update(at=t, error=type(e).__name__)
        return _GOOD["set"], _GOOD["error"]


def cached_good() -> frozenset | None:
    """The last roster set read, for the stream. Never reads."""
    return _GOOD["set"]


def _fold(rows: list[dict]) -> str | None:
    """Outcome since each event: the newest STORED price of its token
    against the price the event carried. ONE batched read for the page
    (`repo.latest_snapshots`: the (chain, token, ts) index answers each
    group's MAX). Called through `__wrapped__` so a failed read RAISES and
    is said as one -- the @safe wrapper's {} would read as "no price since"
    for every card, a claim made from our own failure."""
    want = sorted({(e["chain"], e["token"]) for e in rows
                   if e.get("chain") and e.get("token") and e.get("ref_price")})
    for e in rows:
        if not e.get("ref_price"):
            e["outcome"] = {"x": None, "why": "no price at the alert"}
    if not want:
        return None
    try:
        from data import repo, store as _ds
        if not _ds.ready():
            raise RuntimeError("the store is not open")
        read = getattr(repo.latest_snapshots, "__wrapped__",
                       repo.latest_snapshots)
        snaps = read(want) or {}
    except Exception as e:                                   # noqa: BLE001
        for ev in rows:
            if ev.get("ref_price"):
                ev["outcome"] = {"x": None, "why": "price read failed"}
        return type(e).__name__
    for ev in rows:
        if not ev.get("ref_price"):
            continue
        s = snaps.get((ev["chain"], ev["token"]))
        price = _pos((s or {}).get("price_usd"))
        at = int(_num((s or {}).get("ts")) or 0)
        if not s or price is None:
            ev["outcome"] = {"x": None, "why": "no stored price yet"}
        elif at <= int(ev.get("ts") or 0):
            ev["outcome"] = {"x": None, "why": "no stored price since",
                             "at": at}
        else:
            ev["outcome"] = {"x": round(price / ev["ref_price"], 4),
                             "price": price, "at": at,
                             "basis": ("newest stored price vs the wallet's "
                                       "entry" if ev.get("ref_basis") == "entry"
                                       else "newest stored price vs the "
                                       "price at the alert")}
    return None


# ------------------------------------------------------- the warm start ----

_WARM: dict = {"done": False, "ok": None, "why": None, "events": 0,
               "truncated": False, "covered_from": None, "failed_at": None,
               "retry_at": None}
_WARM_LOCK = threading.Lock()


def _decode(v):
    if isinstance(v, (dict, list)) or v is None:
        return v
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return None


def _warm_tracked(since: int, until: int) -> tuple[list, bool]:
    """Stored SENT tracked cards from before boot, as events: ONE read on
    `ix_tralert_ts`, newest first, LIMITed; rooms folded per event id."""
    from data import engine
    rows = engine.query(
        "SELECT chain, token, symbol, wallet, kind, event_id, usd, price_usd, "
        "mcap_usd, multiple, detail, created_at, tx_hash, state "
        "FROM tracked_alerts WHERE created_at >= ? AND created_at < ? "
        "ORDER BY created_at DESC LIMIT ?",
        (since, until, WARM_TRACKED_LIMIT))
    out: dict = {}
    for r in rows:
        if r.get("state") != "SENT":
            continue
        d = _decode(r.get("detail"))
        d = d if isinstance(d, dict) else {}
        chain, eid, kind = r["chain"], str(r["event_id"]), r["kind"]
        crowdish = isinstance(d, dict) and "independent" in d
        if kind == "multiple":
            m, p = _pos(r.get("multiple")), _pos(r.get("price_usd"))
            key = f"multiple:{eid.split(':', 1)[-1]}" if eid.startswith(
                "multiple:") else f"multiple:{eid}"
            out.setdefault(key, dict(
                kind="multiple", key=key, ts=r["created_at"], chain=chain,
                wallet=r["wallet"], token=r["token"], symbol=r.get("symbol"),
                ref_price=(p / m) if (p and m) else None, ref_basis="entry",
                rung=int(_num(d.get("rung")) or 0) or None, multiple=m,
                peak=_pos(d.get("peak_multiple")),
                mcap=_pos(r.get("mcap_usd") or d.get("entry_mcap_usd"))))
        elif kind == "confluence" or crowdish:
            parts = eid.split(":")
            side = d.get("side") or ("sell" if kind == "sell" else "buy")
            key = (f"crowd:{side}:{chain}:{r['token']}:{parts[4]}"
                   if len(parts) >= 6 and parts[0] == "conf" else f"crowd:{eid}")
            ev = out.setdefault(key, dict(
                kind="crowd", key=key, ts=r["created_at"], chain=chain,
                token=r["token"], symbol=r.get("symbol"),
                ref_price=_pos(r.get("price_usd")), ref_basis="alert",
                side=side, members=[]))
            if r["wallet"] not in ev["members"]:
                ev["members"].append(r["wallet"])
            # Every member row of every room's card is here; the event keeps
            # the facts of the card that said the MOST, together (as
            # `_merge` does live) -- the newest row's count beside another
            # card's members read "linked ones counted once" for a 4-wallet
            # home card plus a DM's own 2-wallet card, at the DM's $5.0K.
            card = {"independent": d.get("independent"),
                    "card_n": _num(d.get("wallets")) or None,
                    "usd": _pos(r.get("usd")),
                    # A row from before the card's floor was stored cannot
                    # say whether its total was "AT LEAST": a floor is
                    # always true, a total might not be.
                    "usd_floor": (bool(d.get("usd_floor")) if "usd_floor" in d
                                  else True) or None}
            if _card_rank(card) > _card_rank(ev):
                ev.update(card)
        else:
            ck = str(kind)
            side = ("buy" if ck in _TRACKED_BUY else "sell" if ck in
                    _TRACKED_SELL else "out" if ck == "transfer_out" else "in")
            key = f"trade:{chain}:{eid}"
            out.setdefault(key, dict(
                kind="trade", key=key, ts=r["created_at"], chain=chain,
                wallet=r["wallet"], token=r["token"], symbol=r.get("symbol"),
                usd=_pos(r.get("usd")), value_usd=_pos(d.get("value_usd")),
                ref_price=_pos(r.get("price_usd")), ref_basis="alert",
                mcap=_pos(r.get("mcap_usd")), side=side, change=ck,
                multiple=_pos(d.get("multiple")), venue=d.get("venue")))
    return list(out.values()), len(rows) >= WARM_TRACKED_LIMIT


def _stored_badges(labels: list, *, topup: bool, worth, dormancy_class):
    """A stored alert's WHO badges by the card's own rule
    (`render.who_tiers`), from what its rows kept: the whale badge only over
    a stored worth the card could show (exact or a floor) at whale size, the
    dormant badge swapped exactly when the stored own-rhythm check
    (`alert_intel.dormancy_class`) disagreed. A top-up's first-buy check is
    not stored -- a top-up is never a wake on the page anyway. [] when the
    rule cannot run: no badge is claimed."""
    try:
        from audit import render as _render
        from audit.classify import DEFAULTS
        dorm = None
        if dormancy_class:
            from intel import dormancy as _D
            dorm = {"classification": dormancy_class,
                    "headline": _D.headline({"classification": dormancy_class})}
        w = _num(worth)
        return _render.who_tiers(
            labels, whale_ok=w is not None and w >= DEFAULTS["whaleUsd"],
            dormancy=dorm, topup=topup)
    except Exception:                                        # noqa: BLE001
        return []


def _warm_alerts(since: int, until: int) -> tuple[list, bool]:
    """Stored watch alerts from before boot: ONE read on `ix_alerts_ts`
    joined to `alert_wallets` and `alert_intel` by their keys, newest
    first, LIMITed; the rooms of one sighting folded into one event. Its
    badges are decided by the card's rule over what was stored -- the
    replay of a dormant wallet's top-up woke it again."""
    from data import engine
    rows = engine.query(
        "SELECT a.id AS id, a.chain AS chain, "
        "a.token AS token, a.symbol AS symbol, a.triggered_at AS ts, "
        "a.trigger_price AS price, a.trigger_mcap AS mcap, a.payload AS "
        "payload, w.wallet AS wallet, w.labels AS labels, w.buy_usd AS "
        "buy_usd, w.worth_usd AS worth_usd, w.worth_kind AS worth_kind, "
        "i.dormancy_class AS dormancy_class, i.wallet_worth_usd AS "
        "intel_worth, i.worth_kind AS intel_worth_kind "
        "FROM alerts a LEFT JOIN alert_wallets w ON w.alert_id = a.id "
        "LEFT JOIN alert_intel i ON i.chain = a.chain AND i.alert_id = a.id "
        "WHERE a.triggered_at >= ? AND a.triggered_at < ? "
        "ORDER BY a.triggered_at DESC LIMIT ?",
        (since, until, WARM_ALERTS_LIMIT))
    out: dict = {}
    # One sighting reaches every room watching the token, one `alerts` row
    # each -- and only the FIRST room's row carries the watch event's id
    # (`record_watch_event` is ON CONFLICT DO NOTHING; the next room's id is
    # NULL, or on SQLite a stale lastrowid), so keyed on it a two-room
    # sighting replayed as two events. The rooms' rows of one sighting are
    # the same wallet, token, kind and size within minutes of each other.
    near: dict = {}
    for r in rows:
        payload = _decode(r.get("payload"))
        payload = payload if isinstance(payload, dict) else {}
        same = (r["chain"], r["token"], r.get("wallet"),
                payload.get("kind") == "dca", _num(r.get("buy_usd")))
        ts = int(_num(r.get("ts")) or 0)
        prev = near.get(same)
        near[same] = ts
        if prev is not None and prev - ts <= WARM_SAME_SIGHTING_S:
            continue
        key = f"watch:{r['chain']}:record:{r['token']}:{r.get('wallet')}:{ts}"
        reasons = [str(x) for x in (payload.get("reasons") or [])[:2]]
        labels = _decode(r.get("labels"))
        labels = [str(x) for x in labels] if isinstance(labels, list) else []
        # `alerts.payload.kind` is the hit's own ("dca" = a top-up note).
        topup = payload.get("kind") == "dca"
        worth = (_pos(r.get("worth_usd"))
                 if r.get("worth_kind") in ("exact", "floor") else None)
        if worth is None and r.get("intel_worth_kind") in ("exact", "floor"):
            worth = _pos(r.get("intel_worth"))
        out[key] = dict(
            kind="watch", key=key, ts=r["ts"], chain=r["chain"],
            wallet=r.get("wallet"), token=r["token"], symbol=r.get("symbol"),
            usd=_pos(r.get("buy_usd")), ref_price=_pos(r.get("price")),
            ref_basis="alert", mcap=_pos(r.get("mcap")),
            labels=labels or None, topup=True if topup else None,
            badges=_stored_badges(labels, topup=topup, worth=worth,
                                  dormancy_class=r.get("dormancy_class")),
            reasons=reasons or None)
    return list(out.values()), len(rows) >= WARM_ALERTS_LIMIT


def _warm_due(t: float) -> bool:
    """Not done, and not inside the backoff after a failed try."""
    return not _WARM["done"] and (_WARM["retry_at"] is None
                                  or t >= _WARM["retry_at"])


def warm_up(now: int | None = None) -> dict:
    """Once per process, from a GET's worker thread: the record of the day
    BEFORE boot, through the same `present` as live events. Live events
    cover everything since boot, so the two never overlap. A failed try is
    tried again after `WARM_RETRY_S` (`retry_at`, said on the page) -- it
    set `done` and the day before was lost for the process's life while
    the page offered a Retry that could never run it."""
    t = now or time.time()
    if not _warm_due(t):
        return _WARM
    with _WARM_LOCK:
        if not _warm_due(t):
            return _WARM
        since = BOOT_TS - WARM_WINDOW_S
        try:
            from data import store as _ds
            if not _ds.ready():
                raise RuntimeError("the store is not open")
            tracked, cut_t = _warm_tracked(since, BOOT_TS)
            alerts, cut_a = _warm_alerts(since, BOOT_TS)
            warm = sorted(tracked + alerts, key=lambda e: e["ts"])
            covered = since
            if cut_t or cut_a:
                # Newest first, LIMITed: complete only back to the oldest
                # row the shorter read reached.
                covered = max([min((e["ts"] for e in grp), default=since)
                               for grp, cut in ((tracked, cut_t), (alerts, cut_a))
                               if cut] or [since])
            with _LOCK:
                live = list(_RING)
                n = 0
                for i, e in enumerate(reversed(warm), start=1):
                    e = {k: v for k, v in e.items() if v is not None}
                    e.update(id=-i, source="record")
                    if e.get("key") in _KEYS:
                        continue
                    live.append(e)
                    n += 1
                live.sort(key=lambda e: (e.get("ts") or 0, e["id"]))
                keep = live[-RING_MAX:]
                _RING.clear()
                _RING.extend(keep)
                for e in keep:
                    if e.get("key") and e["source"] == "record":
                        _KEYS.setdefault(e["key"], e)
                if len(live) > len(keep):
                    covered = max(covered, keep[0].get("ts") or covered)
            _WARM.update(ok=True, why=None, events=n,
                         truncated=bool(cut_t or cut_a), covered_from=covered,
                         done=True, failed_at=None, retry_at=None)
        except Exception as e:                               # noqa: BLE001
            _WARM.update(ok=False, why=type(e).__name__, events=0,
                         truncated=False, covered_from=BOOT_TS,
                         failed_at=int(t), retry_at=int(t) + WARM_RETRY_S)
        return _WARM


# --------------------------------------------------------------- reads -----

_PAGES: dict = {}


def _midnight(now: int, tz_min: int = 0) -> int:
    """The start of the VIEWER's day (`tz_min` minutes east of UTC, as the
    page sends it): "today" at 16:06 in Kolkata began at 18:30 UTC the day
    before, not at UTC midnight."""
    off = max(-840, min(840, int(tz_min or 0))) * 60
    return (now + off) // 86400 * 86400 - off


def page(cat: str = "all", limit: int = 100, after: int | None = None,
         now: int | None = None, tz_min: int = 0) -> dict:
    """The ring, presented and folded: what GET /pulse answers (first
    paint, the slow refresh that ticks the outcomes, and a reconnect's
    catch-up with `after=`). Runs in a worker thread; cached `PAGE_TTL_S`
    while no event has arrived."""
    t = int(now or time.time())
    cat = cat if cat in dict(CATS) else "all"
    limit = max(1, min(int(limit or 100), PAGE_MAX))
    ck = (cat, limit, int(tz_min or 0))
    hit = _PAGES.get(ck) if after is None else None
    if hit and hit[1] == _SEQ[0] and t - hit[0] < PAGE_TTL_S:
        return hit[2]
    warm = warm_up(t)
    good, good_err = good_set(t)
    with _LOCK:
        # Each event COPIED under the lock: `_merge` (on the loop) adds keys
        # to a shared dict while this thread iterates it ("dictionary
        # changed size during iteration", a 500 for that GET).
        ring = [dict(e) for e in _RING]
        seq = _SEQ[0]
        dropped_ts = _STATE["dropped_newest_ts"]
    shown = [present(e, good) for e in ring]
    covered = int(warm.get("covered_from") or BOOT_TS)
    if dropped_ts:
        covered = max(covered, int(dropped_ts))
    day = _midnight(t, tz_min)
    frm = max(day, covered)
    today = [e for e in shown if (e.get("ts") or 0) >= frm]
    counts = {c: sum(1 for e in shown if _in_cat(e, c)) for c, _ in CATS}
    rows = [e for e in shown if _in_cat(e, cat)
            and (after is None or (e.get("id") or 0) > after)]
    rows.sort(key=lambda e: (e.get("ts") or 0, e.get("id") or 0), reverse=True)
    rows = rows[:limit]
    fold_err = _fold(rows)
    if good is None:
        # The roster could not be read: how many events are good wallets'
        # is UNKNOWN, never 0 (`good_error` says the read failed).
        counts["good"] = None
    out = {
        "ok": True, "events": rows, "seq": seq, "cat": cat,
        "cats": [{"key": c, "label": label, "n": counts[c]} for c, label in CATS],
        "today": {"from": frm, "complete": covered <= day,
                  "events": len(today),
                  "wins": sum(1 for e in today if e.get("cat") == "win"),
                  "top": sum(1 for e in today if e.get("tier") == "top")},
        "ring": {"size": len(ring), "max": RING_MAX, "boot": BOOT_TS},
        "warm": {k: warm.get(k) for k in ("ok", "why", "events", "truncated",
                                          "covered_from", "retry_at")},
        "good_known": good is not None, "good_error": good_err,
        "outcome_error": fold_err, "generated_at": t,
    }
    if after is None:
        _PAGES[ck] = (t, seq, out)
        if len(_PAGES) > 16:
            _PAGES.clear()
    return out


def stats() -> dict:
    """Counters only, for a test or a debug read. Never on /health."""
    with _LOCK:
        return {**_STATE, "size": len(_RING), "seq": _SEQ[0],
                "subscribers": len(_SUBS)}


# -------------------------------------------------------------- stream -----

class _Sub:
    """One open stream: its loop and the Event a publish sets."""

    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.event = asyncio.Event()

    def poke(self) -> None:
        try:
            self.loop.call_soon_threadsafe(self.event.set)
        except RuntimeError:                                 # loop closed
            pass


def capacity() -> bool:
    with _LOCK:
        return len(_SUBS) < STREAM_MAX


def _line(obj: dict) -> bytes:
    return (json.dumps(obj, separators=(",", ":"), default=str) + "\n").encode()


async def stream(after: int | None = None, *, boot: int | None = None,
                 life_s: float = STREAM_LIFE_S,
                 beat_s: float = STREAM_BEAT_S, is_gone=None):
    """Newline-delimited JSON: `hello`, the backlog (live events after
    `after`, else the last `STREAM_BACKLOG`), then each new event as it is
    published, a `beat` every `beat_s` of quiet, and `bye` when the stream
    recycles itself. Reads nothing: events are presented with the CACHED
    roster set, outcomes come from the GET.

    Ids are this PROCESS's counter (a restart, every push, starts at 1), so
    `after` means something only from the same boot: a page reconnecting
    with `boot` from an earlier process gets the backlog as a fresh page
    would -- its old `after` would hide every event the new process has
    made so far -- and `hello.boot` tells it to forget the old ids."""
    if boot is not None and int(boot) != BOOT_TS:
        after = None
    sub = _Sub(asyncio.get_running_loop())
    with _LOCK:
        _SUBS.add(sub)
        last = _SEQ[0]
        # Copied under the lock, like every reader (`_merge` writes the
        # shared dicts from the loop).
        backlog = [dict(e) for e in _RING if (e.get("id") or 0) > 0
                   and (after is None or e["id"] > after)][-STREAM_BACKLOG:]
    try:
        good = cached_good()
        yield _line({"type": "hello", "seq": last, "boot": BOOT_TS,
                     "at": int(time.time()), "beat_s": beat_s})
        for e in backlog:
            yield _line({"type": "event", "event": present(e, good)})
        end = time.monotonic() + life_s
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            if is_gone is not None and await is_gone():
                return
            sub.event.clear()
            with _LOCK:
                new = []
                for e in reversed(_RING):
                    if (e.get("id") or 0) <= last:
                        break
                    new.append(dict(e))
            if new:
                good = cached_good()
                for e in reversed(new):
                    last = max(last, e["id"])
                    yield _line({"type": "event", "event": present(e, good)})
                continue
            try:
                await asyncio.wait_for(sub.event.wait(),
                                       timeout=max(0.05, min(beat_s, left)))
            except asyncio.TimeoutError:
                yield _line({"type": "beat", "at": int(time.time()),
                             "seq": last})
        yield _line({"type": "bye", "why": "recycled", "seq": last})
    finally:
        with _LOCK:
            _SUBS.discard(sub)


def reset_for_tests() -> None:
    """A fresh ring (tests only)."""
    with _LOCK:
        _RING.clear()
        _KEYS.clear()
        _SEQ[0] = 0
        _SUBS.clear()
        _STATE.update(published=0, merged=0, failed=0, dropped=0,
                      dropped_newest_ts=None, last_ts=None)
    _PAGES.clear()
    _GOOD.update(at=0.0, set=None, error=None)
    _WARM.update(done=False, ok=None, why=None, events=0, truncated=False,
                 covered_from=None, failed_at=None, retry_at=None)
