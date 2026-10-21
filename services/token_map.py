"""The token page's SMART-MONEY MAP: who that matters is in this token.

The owner (2026-10-21, the next-level plan he approved with "do it all"):
"a SMART-MONEY MAP on the token page: which good / tracked / dormant wallets
hold it, entry vs now, still holding or trimming, and a bubble map of
wallets linked by a shared funder".

ONE build per (chain, token), from what the store already holds -- no
provider, nothing queued, nothing written:

  who      the wallets that TRADED it (`trades`, ix_trades_token) and the
           newest holder scan's owners, kept only when they are on the good
           roster (`wallet_roster`, the table the Good tab reads), tracked
           (`personal.tracked_addresses`, the webhook's own reader) or
           dormant (`registry.dormant_among`, THE dormant definition)
  money    each wallet's book on THIS token from the ONE ledger
           (`wallet_ledger.ledger` with this token's trades prefetched, the
           same pattern `tracked_outcomes._rebuild` uses: its arithmetic is
           per token, so the figures are the wallet page's own)
  links    a shared funder from `funding_edges`, drawn ONLY when its STORED
           kind is WALLET (`intel.funder_kind.stored`: the alert path's
           read, never a classification here). Exchanges, programs,
           distributors and crowds never link anybody; an unclassified
           funder links nobody either. A shared funder is never a claim of
           common ownership -- the words say "shared funder".

Never a claim the data does not support:
  * a bag is "holding" only where exits are VISIBLE (tracked, or a history
    read): with alerted buys only, it is "bought -- exits not visible",
    and its open P&L is "if still held";
  * a sale nobody priced realises UNKNOWN, never $0 (the ledger's rule);
  * a source that could not be read is named in `unread`, never an empty
    category;
  * the wallets examined are bounded and the payload says by how much.

Run in a worker thread by the route and cached (`get`): a GET never replays
anything on the event loop, and the page's 60-second clock costs one build
per `CACHE_TTL_S` per token however many tabs hold it.
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict

from data import engine
from data.models import norm_address

#: The newest distinct wallets that traded the token, examined for
#: dormancy (good and tracked are matched over EVERY trader in SQL).
TRADER_SCAN_MAX = 500
#: Category wallets whose books are built (good first, then tracked, then
#: dormant -- each by its newest trade).
BOOK_MAX = 150
#: Bubbles drawn, largest position first; the rest are counted.
MAP_MAX = 60
#: Funding rows read per batch of wallets. A cut is said ("at least").
FUNDING_ROWS_MAX = 4000
#: A bag is NEW on the map when its first buy is this recent.
NEW_S = 24 * 3600
CACHE_TTL_S = 90
#: A build that failed is retried sooner.
FAIL_TTL_S = 15
CACHE_MAX = 64
#: A second caller waits this long for the build already running.
BUILD_WAIT_S = 20.0

GOOD, TRACKED, DORMANT = "good", "tracked", "dormant"
CATS = (GOOD, TRACKED, DORMANT)

HOLDING, TRIMMED, EXITED, MOVED, BOUGHT, AT_SCAN = (
    "holding", "trimmed", "exited", "moved_out", "bought", "held_at_scan")

BASIS = ("Positions come from RayTrack's ledger: every trade of a tracked "
         "wallet, a backfilled wallet's history inside its read, and the "
         "alerted buys of everyone else -- so exits are visible only for "
         "tracked and backfilled wallets. Entry is the cost-weighted "
         "average; 'x since entry' is the newest stored price over it. "
         "Links: a funder is drawn only when its stored kind is a wallet; "
         "exchanges, programs and distributors never link, and a shared "
         "funder is not common ownership.")


# ------------------------------------------------------------ the cache --

_CACHE: "OrderedDict[tuple, tuple]" = OrderedDict()
_BUILDING: dict = {}
_LOCK = threading.Lock()


def forget() -> None:
    """Drop every cached map (tests; a fresh store)."""
    with _LOCK:
        _CACHE.clear()


def _register_reset() -> None:
    try:
        from data import store as _store
        if forget not in _store.ON_RESET:
            _store.ON_RESET.append(forget)
    except Exception:                                        # noqa: BLE001
        pass


_register_reset()


def get(chain: str, token: str) -> dict:
    """The map for one token: cached, built at most once at a time.

    Called from a worker thread (the route's `asyncio.to_thread`), never on
    the event loop. A second caller while a build runs waits for THAT build
    rather than starting another (the top_wallets lesson: two tabs opening
    one heavy read must not cost it twice)."""
    key = (str(chain or "").lower(), str(token or ""))
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < hit[2]:
            _CACHE.move_to_end(key)
            return hit[1]
        ev = _BUILDING.get(key)
        mine = ev is None
        if mine:
            ev = threading.Event()
            _BUILDING[key] = ev
    if not mine:
        ev.wait(BUILD_WAIT_S)
        with _LOCK:
            hit = _CACHE.get(key)
        if hit:
            return hit[1]
        return {"ok": False, "building": True,
                "reason": "the map is still being built -- it will appear "
                          "on the next refresh"}
    out: dict = {}
    try:
        out = build(key[0], key[1])
    except Exception as e:                                   # noqa: BLE001
        print("[token map]", type(e).__name__, str(e)[:160])
        out = {"ok": False, "reason": "the map could not be built from the "
                                      "store", "error": type(e).__name__}
    finally:
        ttl = CACHE_TTL_S if out.get("ok") else FAIL_TTL_S
        with _LOCK:
            _CACHE[key] = (time.time(), out, ttl)
            _CACHE.move_to_end(key)
            while len(_CACHE) > CACHE_MAX:
                _CACHE.popitem(last=False)
            _BUILDING.pop(key, None)
        ev.set()
    return out


# ------------------------------------------------------------ the build --

def _batches(xs: list, size: int = 200):
    for i in range(0, len(xs), size):
        yield xs[i:i + size]


def _traders(chain: str, token: str) -> tuple[list, bool]:
    """The newest distinct wallets that traded it, and whether more exist."""
    rows = engine.query(
        "SELECT wallet, MAX(ts) AS last_ts FROM trades WHERE chain=? AND "
        "token=? GROUP BY wallet ORDER BY last_ts DESC LIMIT ?",
        (chain, token, TRADER_SCAN_MAX + 1)) or []
    more = len(rows) > TRADER_SCAN_MAX
    return [(r["wallet"], r.get("last_ts")) for r in rows[:TRADER_SCAN_MAX]], more


def _scan_holders(chain: str, token: str) -> dict | None:
    """The newest stored holder scan of this token (any room's), or None."""
    row = engine.one(
        "SELECT ts, holders FROM scan_snapshots WHERE chain=? AND token=? "
        "ORDER BY ts DESC LIMIT 1", (chain, token))
    if not row:
        return None
    rows = {}
    for h in engine.decode(row.get("holders")) or []:
        if isinstance(h, dict) and h.get("owner"):
            rows[norm_address(chain, h["owner"])] = h
    return {"ts": row.get("ts"), "rows": rows}


def _roster(chain: str, token: str, extra: list) -> dict:
    """{wallet: roster row} for every roster member that traded the token
    (one indexed subquery over ALL its traders) or is in `extra`."""
    from services import wallet_roster as WR
    cols = "wallet, label, reason, entered_at, " + ", ".join(WR.LAPSE_COLS)
    out = {r["wallet"]: r for r in engine.query(
        f"SELECT {cols} FROM wallet_roster WHERE chain=? AND wallet IN "
        f"(SELECT DISTINCT wallet FROM trades WHERE chain=? AND token=?)",
        (chain, chain, token)) or []}
    want = [w for w in extra if w not in out]
    for part in _batches(want):
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT {cols} FROM wallet_roster WHERE chain=? AND wallet "
                f"IN ({marks})", (chain, *part)) or []:
            out[r["wallet"]] = r
    return out


def _tracked(chain: str, token: str, extra: list) -> set | None:
    """Tracked wallets that traded the token (over EVERY trader) or are in
    `extra`; None when the tracking lists could not be read."""
    try:
        import personal
        streamed = {norm_address(chain, a)
                    for a in personal.tracked_addresses(chain)}
    except Exception as e:                                   # noqa: BLE001
        print("[token map tracked]", type(e).__name__, str(e)[:100])
        return None
    out = {w for w in extra if w in streamed}
    for part in _batches(sorted(streamed - out)):
        marks = ",".join("?" for _ in part)
        out |= {r["wallet"] for r in engine.query(
            f"SELECT DISTINCT wallet FROM trades WHERE chain=? AND token=? "
            f"AND wallet IN ({marks})", (chain, token, *part)) or []}
    return out


def _books(chain: str, token: str, wallets: list) -> tuple[dict, dict]:
    """Each wallet's ledger book on THIS token, from the ONE ledger.

    The ledger is handed only this token's trades (one read per 100
    wallets), the batch's tokens sent out, and the token's stored market:
    its arithmetic is per token, so the book is the one the wallet page
    shows for this token (`tracked_outcomes._rebuild`, same pattern)."""
    from services import wallet_ledger as WL
    trades: dict = {w: [] for w in wallets}
    for part in _batches(wallets, 100):
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT wallet, {WL._TRADE_COLS} FROM trades WHERE chain=? "
                f"AND token=? AND wallet IN ({marks}) "
                f"ORDER BY wallet ASC, ts ASC, id ASC",
                (chain, token, *part)) or []:
            rows = trades.get(r["wallet"])
            if rows is not None:
                rows.append(r)
    market = WL.market_map(chain, [token]) or {}
    syms = WL.symbols(chain, [token]) or {}
    sent = WL.transfers_out(chain, [w for w in wallets if trades.get(w)])
    pre = {"trades": trades, "truncated": {w: False for w in wallets},
           "truncated_after_ts": {w: None for w in wallets},
           "market": market, "symbols": syms,
           # A failed transfer read is not "no transfers": the ledger is
           # handed None and marks the book (`transfers_read`), and the map
           # says so in `unread`.
           "transfers": sent}
    books = {}
    for w in wallets:
        if not trades.get(w):
            continue
        book = WL.ledger(chain, w, prefetch=pre) or {}
        b = (book.get("books") or {}).get(token)
        if b:
            books[w] = b
    meta = {"market": market.get(token) or {}, "symbol": syms.get(token),
            "transfers_read": sent is not None}
    return books, meta


def _coverage(chain: str, wallets: list, books: dict) -> dict:
    """coverage_mode per wallet, decided by the wallet page's own functions
    (`wallet_quality.coverage_for`: two reads for the batch)."""
    if not wallets:
        return {}
    try:
        from services import wallet_quality as WQ
        return WQ.coverage_for(chain, wallets, {})
    except Exception as e:                                   # noqa: BLE001
        print("[token map coverage]", type(e).__name__, str(e)[:100])
        return {}


def _funders(chain: str, wallets: list) -> tuple[list, bool, bool]:
    """Shared funders among `wallets`: [{address, kind, counted, words, why,
    fan_out, wallets}], whether a read was cut, and whether it failed.
    Only funders reaching two or more of these wallets; kinds from the
    STORE (`funder_kind.stored`), never classified here."""
    from intel import funder_kind as FK
    by_src: dict = {}
    cut = False
    try:
        for part in _batches(wallets):
            marks = ",".join("?" for _ in part)
            rows = engine.query(
                f"SELECT DISTINCT src, dst FROM funding_edges WHERE chain=? "
                f"AND dst IN ({marks}) LIMIT ?",
                (chain, *part, FUNDING_ROWS_MAX)) or []
            cut = cut or len(rows) >= FUNDING_ROWS_MAX
            for r in rows:
                by_src.setdefault(r["src"], set()).add(r["dst"])
    except Exception as e:                                   # noqa: BLE001
        print("[token map funding]", type(e).__name__, str(e)[:100])
        return [], False, True
    shared = {s: d for s, d in by_src.items() if len(d) >= 2}
    if not shared:
        return [], cut, False
    try:
        kinds = FK.stored(chain, list(shared))
    except Exception as e:                                   # noqa: BLE001
        print("[token map kinds]", type(e).__name__, str(e)[:100])
        return [], cut, True
    out = []
    for src, dsts in shared.items():
        v = kinds.get(norm_address(chain, src)) or {}
        kind = v.get("kind")
        counted = kind == FK.WALLET
        out.append({
            "address": src, "kind": kind, "counted": counted,
            "words": ("a shared funder (a wallet)" if counted
                      else FK.not_counted(kind)),
            "why": v.get("why") or None,
            # Stored edges cover tracked and backfilled wallets only, so a
            # fan-out is a floor: "at least N stored wallets".
            "fan_out": v.get("fan_out"),
            "wallets": sorted(dsts)})
    out.sort(key=lambda f: (not f["counted"], -len(f["wallets"]),
                            f["address"]))
    return out, cut, False


def _f(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _row(w: str, cats: list, b: dict | None, cov: str | None,
         scan: dict | None, scan_ts, roster: dict | None, now: int) -> dict:
    """One wallet's line on the map, from its book (or the scan)."""
    from services import wallet_roster as WR
    from services import wallet_terminal as WT
    row: dict = {"wallet": w, "cats": cats, "coverage": cov,
                 "roster": None, "status": None, "verified": False,
                 "status_why": None, "sold_pct": None, "moved_pct": None,
                 "entry_mcap": None, "entry_basis": None,
                 "entry_price": None, "x_now": None, "x_exit": None,
                 "invested_usd": None, "value_usd": None,
                 "realised_usd": None, "realised_state": None,
                 "unrealised_usd": None, "pnl_usd": None, "pnl_basis": None,
                 "pnl_why": None, "size_usd": None, "size_basis": None,
                 "first_buy_ts": None, "last_ts": None, "buys": 0,
                 "sells": 0, "new": False, "scan_usd": None}
    if roster:
        row["roster"] = {"label": roster.get("label"),
                         "reason": roster.get("reason"),
                         "warnings": WR.warnings(roster)}
    if scan:
        row["scan_usd"] = _f(scan.get("usd"))
    if not b:
        # In the newest holder scan, with no trade RayTrack recorded: what
        # the scan read is all there is, said as the scan's.
        row.update(status=AT_SCAN, coverage="scan",
                   status_why="held at the newest holder scan -- RayTrack "
                              "recorded no trade of it in this token",
                   pnl_why="no trade recorded here")
        if row["scan_usd"] is not None:
            row.update(size_usd=row["scan_usd"], size_basis="at the scan")
        row["last_ts"] = scan_ts
        return row

    p = b.get("position")
    bought = _f(getattr(p, "bought_qty", None)) or 0.0
    sold = _f(getattr(p, "sold_qty", None)) or 0.0
    qty = _f(b.get("qty")) or 0.0
    moved = max(0.0, bought - sold - qty) if bought else 0.0
    exits_visible = cov in (WT.COVERAGE_TRACKED, WT.COVERAGE_BACKFILLED)
    if not b.get("open"):
        row["status"] = MOVED if (moved > sold and moved > 0) else EXITED
        row["verified"] = True
    elif sold > 0 or moved > 0:
        row["status"] = TRIMMED
        row["verified"] = exits_visible
    elif exits_visible:
        row["status"] = HOLDING
        row["verified"] = True
    else:
        # Alerted buys only: silence is not evidence it still holds.
        row["status"] = BOUGHT
        row["status_why"] = ("exits not visible -- RayTrack records this "
                             "wallet's alerted buys only, so a sale would "
                             "not be seen")
    if cov == WT.COVERAGE_BACKFILLED and row["status"] in (HOLDING, TRIMMED):
        row["status_why"] = ("as of its last history read -- a sale since "
                             "then would not be seen until the next read")
    if bought > 0:
        row["sold_pct"] = round(100.0 * sold / bought, 1) if sold else None
        row["moved_pct"] = round(100.0 * moved / bought, 1) if moved else None

    em = b.get("entry_market") or {}
    row["entry_mcap"] = _f(em.get("mcap_usd"))
    row["entry_basis"] = em.get("basis")
    row["entry_price"] = _f(b.get("avg_entry_usd")) or _f(em.get("price_usd"))
    price = _f(b.get("price_usd"))
    if price and row["entry_price"]:
        row["x_now"] = round(price / row["entry_price"], 4)
    # What its PRICED sales fetched over what it paid: a price ratio of two
    # averages, never a peak.
    ax = _f(b.get("avg_exit_usd"))
    if ax and row["entry_price"] and (b.get("priced_sells") or 0) > 0:
        row["x_exit"] = round(ax / row["entry_price"], 4)

    inv = _f(b.get("invested_usd"))
    val = _f(b.get("value_usd"))
    rl = _f(b.get("realised_usd"))
    ur = _f(b.get("unrealised_usd"))
    row.update(invested_usd=inv, value_usd=val, realised_usd=rl,
               realised_state=b.get("realised_state"), unrealised_usd=ur,
               buys=int(b.get("buys") or 0), sells=int(b.get("sells") or 0),
               first_buy_ts=b.get("first_buy_ts"),
               last_ts=b.get("last_event_ts"))
    row["new"] = bool(row["first_buy_ts"]
                      and now - int(row["first_buy_ts"]) <= NEW_S)

    # P&L: every part that APPLIES must be known, or the total is unknown.
    sold_any = (b.get("sells") or 0) > 0
    open_bag = bool(b.get("open"))
    parts, why = [], None
    if sold_any:
        if rl is None:
            why = b.get("realised_why") or "a sale with no known cost"
        else:
            parts.append(rl)
    if open_bag and why is None:
        if ur is None:
            why = ("no stored price under a day old"
                   if price is None else "the bag's cost is unknown")
        else:
            parts.append(ur)
    if why is None and parts:
        row["pnl_usd"] = round(sum(parts), 2)
        if open_bag and not row["verified"]:
            row["pnl_basis"] = "if still held"
        elif open_bag and sold_any:
            row["pnl_basis"] = "realised + open"
        elif open_bag:
            row["pnl_basis"] = "open"
        else:
            row["pnl_basis"] = "realised"
    else:
        row["pnl_why"] = why or "nothing priced"

    if open_bag and val is not None:
        row.update(size_usd=val, size_basis="value now")
    elif inv:
        row.update(size_usd=inv, size_basis="cost")
    elif row["scan_usd"] is not None:
        row.update(size_usd=row["scan_usd"], size_basis="at the scan")
    return row


_CAT_ORDER = {GOOD: 0, TRACKED: 1, DORMANT: 2}


def build(chain: str, token: str, *, now: int | None = None) -> dict:
    """The whole map for one token, from the store. Pure reads."""
    from data import store as datastore
    from services import query_service as QS
    now = int(now or time.time())
    if not datastore.ready():
        return {"ok": False, "reason": "no durable store"}
    _shown, chain = QS._token_page_chain(chain, token)
    token = norm_address(chain, token)
    unread: list = []

    traders, more = _traders(chain, token)
    last_trade = {w: ts for w, ts in traders}
    scan = _scan_holders(chain, token)
    holders = list((scan or {}).get("rows") or {})

    roster = _roster(chain, token, holders)
    tracked = _tracked(chain, token, holders)
    if tracked is None:
        unread.append("the tracking lists")
        tracked = set()
    from data import registry
    pool = list(dict.fromkeys([w for w, _ in traders] + holders
                              + list(roster) + sorted(tracked)))
    dormant = registry.dormant_among(chain, pool) if pool else set()
    if dormant is None:
        unread.append("the dormant record")
        dormant = set()

    cats_of: dict = {}
    for w in pool:
        cats = [c for c, s in ((GOOD, roster), (TRACKED, tracked),
                               (DORMANT, dormant)) if w in s]
        if cats:
            cats_of[w] = cats
    found = len(cats_of)
    order = sorted(cats_of, key=lambda w: (
        min(_CAT_ORDER[c] for c in cats_of[w]),
        -(last_trade.get(w) or 0)))
    booked = order[:BOOK_MAX]

    books, meta = _books(chain, token, booked) if booked else ({}, {
        "market": {}, "symbol": None, "transfers_read": True})
    if not meta.get("transfers_read"):
        unread.append("tokens sent out (a bag sent away may read as held)")
    cov = _coverage(chain, [w for w in booked if w in books], books)

    rows = []
    for w in booked:
        scan_row = ((scan or {}).get("rows") or {}).get(w)
        rows.append(_row(w, cats_of[w], books.get(w),
                         (cov.get(w) or {}).get("coverage_mode"),
                         scan_row, (scan or {}).get("ts"), roster.get(w),
                         now))
    rows.sort(key=lambda r: (-(r["size_usd"] or 0), -(r["last_ts"] or 0)))
    shown = rows[:MAP_MAX]

    funders, funding_cut, funding_failed = _funders(
        chain, [r["wallet"] for r in shown]) if len(shown) >= 2 else ([], False, False)
    if funding_failed:
        unread.append("the funding record")
    linked: dict = {}
    for f in funders:
        if f["counted"]:
            for w in f["wallets"]:
                linked.setdefault(w, []).append(f["address"])
    for r in shown:
        r["funders"] = linked.get(r["wallet"], [])

    m = meta.get("market") or {}
    counts = {c: sum(1 for r in rows if c in r["cats"]) for c in CATS}
    for s in (HOLDING, TRIMMED, EXITED, MOVED, BOUGHT, AT_SCAN):
        counts[s] = sum(1 for r in rows if r["status"] == s)
    counts.update(found=found, booked=len(booked), shown=len(shown))
    return {
        "ok": True, "chain": chain, "token": token,
        "symbol": meta.get("symbol"),
        "built_at": now, "ttl_s": CACHE_TTL_S,
        "now": {"mcap_usd": _f(m.get("mcap_usd")),
                "price_usd": _f(m.get("price_usd")),
                "at": m.get("ts"), "age_s": m.get("age"),
                "state": m.get("state") or "unavailable",
                "usable": bool(m.get("usable"))},
        "wallets": shown,
        "not_drawn": max(0, len(rows) - len(shown)),
        "not_booked": max(0, found - len(booked)),
        "funders": funders,
        "funding_cut": funding_cut,
        "counts": counts,
        "checked": {"traders": len(traders), "traders_more": more,
                    "trader_max": TRADER_SCAN_MAX,
                    "holders": len(holders) if scan else None,
                    "scan_at": (scan or {}).get("ts")},
        "unread": unread,
        "basis": BASIS,
    }
