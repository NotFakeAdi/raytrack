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
  * a bag is "holding" only where the WALLET PAGE calls it held
    (`wallet_terminal._holding_verified`: tracked, or backfilled WITH a
    current balance read) and each book is reconciled against that read
    (`ledger(held=)`, as `book_for` does) -- the map links to that page and
    the two never disagree about one bag. Otherwise it is "bought -- exits
    not visible" and its open P&L is "if still held";
  * a sale nobody priced realises UNKNOWN, never $0 (the ledger's rule); a
    PARTLY priced set of sales is "priced sells only" and is never summed
    into the strip's total as if whole;
  * a wallet that sold more than RayTrack saw it buy is not "out": whether
    it still holds tokens from before its record is unknown;
  * a source that could not be read is named in `unread`, never an empty
    category or a verdict;
  * the wallets examined, the trades read per wallet and every other read
    are bounded by the TOKEN, not by the wallets' histories, and the
    payload says where a bound cut.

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
#: Trades of ONE wallet in this token read for its book (the oldest first:
#: past it the newest are dropped and the book is marked, the ledger's own
#: truncation, and the map calls where it stands unknown).
BOOK_TRADES_MAX = 2000
#: Distinct traders of the token read to match the tracking lists against
#: (ONE read, whatever the size of the lists). A cut is said.
TRACKED_MATCH_MAX = 20000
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
#: Gone from a COMPLETE current balance read while the ledger still counts
#: the bag: sold or sent in history RayTrack has not read (out, how unknown).
NOT_HELD = "not_held"
#: Sold more than RayTrack saw it buy: tokens from before its record, so
#: whether it still holds any is unknown -- never "out".
OVERSOLD = "sold_unrecorded"
#: Its book could not be read (or was cut): where it stands is unknown.
UNREAD = "unread"

#: The strip's three groups. Every row is in exactly one; a trim is HELD
#: only when its holding is verified, else exits are not visible.
OUT_STATES = (EXITED, MOVED, NOT_HELD)
UNSEEN_STATES = (BOUGHT, AT_SCAN, OVERSOLD, UNREAD)

BASIS = ("Positions come from RayTrack's ledger: every trade of a tracked "
         "wallet, a backfilled wallet's history inside its read, and the "
         "alerted buys of everyone else. A bag is 'holding' where the "
         "wallet page calls it held: a tracked wallet, or a backfilled one "
         "with a current balance read (valued on what that read holds). "
         "Entry is the cost-weighted average; 'x since entry' is the "
         "newest stored price over it. A P&L with an unpriced sale is "
         "'priced sells only' and is left out of the total. Links: a "
         "funder is drawn only when its stored kind is a wallet; "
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
                "reason": "the map is still being built — it will appear "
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


def _tracked(chain: str, token: str, extra: list) -> tuple[set | None, bool]:
    """Tracked wallets that traded the token (over its traders) or are in
    `extra`, and whether the trader read was cut; None when the tracking
    lists could not be read.

    ONE read of the token's distinct traders (`ix_trades_token`),
    intersected here: it was one read per 200 TRACKED addresses, a cost
    that grew with the lists, not with the token."""
    try:
        import personal
        streamed = {norm_address(chain, a)
                    for a in personal.tracked_addresses(chain)}
    except Exception as e:                                   # noqa: BLE001
        print("[token map tracked]", type(e).__name__, str(e)[:100])
        return None, False
    out = {w for w in extra if w in streamed}
    if not streamed:
        return out, False
    rows = engine.query(
        "SELECT DISTINCT wallet FROM trades WHERE chain=? AND token=? LIMIT ?",
        (chain, token, TRACKED_MATCH_MAX + 1)) or []
    cut = len(rows) > TRACKED_MATCH_MAX
    out |= {r["wallet"] for r in rows[:TRACKED_MATCH_MAX]
            if r["wallet"] in streamed}
    return out, cut


def _books(chain: str, token: str, wallets: list,
           ports: dict) -> tuple[dict, dict, set]:
    """Each wallet's ledger book on THIS token, from the ONE ledger, and
    the wallets whose trades here were cut.

    The ledger is handed only this token's trades -- at most
    `BOOK_TRADES_MAX` per wallet, oldest first (a window over
    `ix_trades_token`, one read per 100 wallets: the read is bounded by the
    token, never by a bot's ten thousand swaps) -- this token's transfers
    out (one read, `token=`), the token's stored market, and each wallet's
    current balance read (`held`, exactly as `wallet_terminal.book_for`
    reconciles the wallet page's book): its arithmetic is per token, so the
    book is the one the wallet page shows for this token."""
    from services import wallet_ledger as WL
    trades: dict = {w: [] for w in wallets}
    cut: set = set()
    for part in _batches(wallets, 100):
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT * FROM (SELECT wallet, {WL._TRADE_COLS}, "
                f"ROW_NUMBER() OVER (PARTITION BY wallet ORDER BY ts ASC, "
                f"id ASC) AS rn_, COUNT(*) OVER (PARTITION BY wallet) AS n_ "
                f"FROM trades WHERE chain=? AND token=? AND wallet IN "
                f"({marks})) x WHERE rn_ <= ? "
                f"ORDER BY wallet ASC, ts ASC, id ASC",
                (chain, token, *part, BOOK_TRADES_MAX)) or []:
            rows = trades.get(r["wallet"])
            if rows is None:
                continue
            if int(r.pop("n_", 0) or 0) > BOOK_TRADES_MAX:
                cut.add(r["wallet"])
            r.pop("rn_", None)
            rows.append(r)
    market = WL.market_map(chain, [token]) or {}
    syms = WL.symbols(chain, [token]) or {}
    sent = WL.transfers_out(chain, [w for w in wallets if trades.get(w)],
                            token=token)
    pre = {"trades": trades, "truncated": {w: w in cut for w in wallets},
           "truncated_after_ts": {w: (trades[w][-1]["ts"]
                                      if w in cut and trades[w] else None)
                                  for w in wallets},
           "market": market, "symbols": syms,
           # A failed transfer read is not "no transfers": the ledger is
           # handed None and marks the book (`transfers_read`), and the map
           # says so in `unread`.
           "transfers": sent}
    books = {}
    for w in wallets:
        if not trades.get(w):
            continue
        book = WL.ledger(chain, w, prefetch=pre,
                         held=(ports.get(w) or {}).get("held")) or {}
        b = (book.get("books") or {}).get(token)
        if b:
            books[w] = b
    meta = {"market": market.get(token) or {}, "symbol": syms.get(token),
            "transfers_read": sent is not None}
    return books, meta, cut


def _coverage(chain: str, wallets: list, books: dict) -> dict | None:
    """coverage_mode per wallet, decided by the wallet page's own functions
    (`wallet_quality.coverage_for`: two reads for the batch). None when it
    could not be read -- said in `unread`, never "every wallet is alerted
    buys only"."""
    if not wallets:
        return {}
    try:
        from services import wallet_quality as WQ
        return WQ.coverage_for(chain, wallets, {})
    except Exception as e:                                   # noqa: BLE001
        print("[token map coverage]", type(e).__name__, str(e)[:100])
        return None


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


def _ago_words(age) -> str:
    if age is None:
        return ""
    age = max(0, int(age))
    return (f" ({age // 86400}d ago)" if age >= 86400 else
            f" ({age // 3600}h ago)" if age >= 3600 else
            f" ({max(1, age // 60)}m ago)")


def _row(w: str, cats: list, b: dict | None, cov: str | None,
         scan: dict | None, scan_ts, roster: dict | None, now: int, *,
         port: dict | None = None, cut: bool = False,
         cov_read: bool = True) -> dict:
    """One wallet's line on the map, from its book (or the scan).

    `port` is the wallet's stored balance read (`wallet_terminal.
    portfolios`), the one the wallet page reconciles its book against;
    `cut` says its trades here were more than `BOOK_TRADES_MAX`;
    `cov_read` False says the coverage record could not be read."""
    from services import wallet_roster as WR
    from services import wallet_terminal as WT
    row: dict = {"wallet": w, "cats": cats, "coverage": cov,
                 "roster": None, "status": None, "verified": False,
                 "status_why": None, "held_state": None,
                 "sold_pct": None, "moved_pct": None,
                 "entry_mcap": None, "entry_basis": None,
                 "entry_price": None, "x_now": None, "x_exit": None,
                 "invested_usd": None, "value_usd": None,
                 "realised_usd": None, "realised_state": None,
                 "unbacked_proceeds_usd": None,
                 "unrealised_usd": None, "pnl_usd": None, "pnl_basis": None,
                 "pnl_state": None, "pnl_why": None,
                 "size_usd": None, "size_basis": None,
                 "first_buy_ts": None, "last_ts": None, "buys": 0,
                 "sells": 0, "new": False, "scan_usd": None}
    if roster:
        row["roster"] = {"label": roster.get("label"),
                         "reason": roster.get("reason"),
                         "warnings": WR.warnings(roster)}
    if scan:
        row["scan_usd"] = _f(scan.get("usd"))
    if not b:
        if scan:
            # In the newest holder scan, with no trade RayTrack recorded:
            # what the scan read is all there is, said as the scan's.
            row.update(status=AT_SCAN, coverage="scan",
                       status_why="held at the newest holder scan — "
                                  "RayTrack recorded no trade of it in this "
                                  "token",
                       pnl_why="no trade recorded here")
            if row["scan_usd"] is not None:
                row.update(size_usd=row["scan_usd"], size_basis="at the scan")
            row["last_ts"] = scan_ts
        else:
            # It TRADED the token (that is how it got here) and is not in
            # the scan, so "held at the scan, no trade recorded" would be
            # false twice over: its book could not be built.
            row.update(status=UNREAD,
                       status_why="RayTrack holds trades of it in this token, "
                                  "and its book could not be built from them "
                                  "— where it stands is unknown",
                       pnl_why="its book could not be read")
        return row

    p = b.get("position")
    bought = _f(getattr(p, "bought_qty", None)) or 0.0
    sold = _f(getattr(p, "sold_qty", None)) or 0.0
    qty = _f(b.get("qty")) or 0.0
    moved = max(0.0, bought - sold - qty) if bought else 0.0
    unbacked = int(((getattr(p, "evidence", None) or {})
                    .get("unbacked_sells")) or 0)
    held_state = b.get("held_state")
    row["held_state"] = held_state
    port = port or {}
    # THE wallet page's rule (`_holding_verified`): tracked, or backfilled
    # WITH a current balance read. A backfill alone was "holding" here
    # while the page it links to said "value if still held".
    seen = WT._holding_verified(cov, port)
    open_bag = bool(b.get("open"))
    read_age = _ago_words(port.get("age"))
    if cut:
        row["status"] = UNREAD
        row["status_why"] = (f"more than {BOOK_TRADES_MAX:,} trades of it "
                             f"are recorded here and the newest were not "
                             f"read — where it stands is unknown")
    elif open_bag and held_state == "not_held":
        # A COMPLETE balance read under a day old does not hold it, while
        # the ledger still counts the bag: out, and how is not recorded.
        row["status"] = NOT_HELD
        row["verified"] = True
        row["status_why"] = (f"not in its holdings at the last balance "
                             f"read{read_age} — sold or sent in history "
                             f"RayTrack has not read")
    elif not open_bag and unbacked:
        # It sold more than RayTrack saw it buy (the ledger clamps the bag
        # at 0): tokens from before its record, so it may hold more.
        row["status"] = OVERSOLD
        row["status_why"] = ("it sold more than RayTrack saw it buy — it "
                             "had tokens from before its record, so whether "
                             "it still holds any is unknown")
    elif not open_bag:
        row["status"] = MOVED if (moved > sold and moved > 0) else EXITED
        row["verified"] = True
    elif sold > 0 or moved > 0 or held_state == "partly_held":
        row["status"] = TRIMMED
        row["verified"] = seen
        if not seen:
            row["status_why"] = (
                "no current balance read — a sale after its history read "
                "would not be seen"
                if cov == WT.COVERAGE_BACKFILLED else
                "a sale is on record, but its coverage could not be read, "
                "so whether it still holds the rest is unknown"
                if not cov_read else
                "a sale is on record, but its exits are not visible now — "
                "a later sale would not be seen")
    elif seen:
        row["status"] = HOLDING
        row["verified"] = True
    else:
        # Silence is not evidence it still holds.
        row["status"] = BOUGHT
        row["status_why"] = (
            "no current balance read — its history read shows no sale, but "
            "one since would not be seen"
            if cov == WT.COVERAGE_BACKFILLED else
            "its coverage could not be read, so whether its exits are "
            "visible is unknown" if not cov_read else
            "exits not visible — RayTrack records this wallet's alerted "
            "buys only, so a sale would not be seen")
    if row["verified"] and cov == WT.COVERAGE_BACKFILLED \
            and row["status"] in (HOLDING, TRIMMED):
        row["status_why"] = (f"held at its last balance read{read_age} — a "
                             f"sale since then would not be seen until the "
                             f"next read")
    if held_state == "partly_held" and row["status"] == TRIMMED:
        row["status_why"] = (f"holds less than its recorded trades account "
                             f"for at the last balance read{read_age} — "
                             f"valued on what it holds")
    if bought > 0:
        # A quantity share, capped at what the record supports: a wallet
        # that sold tokens from before its record sold "all of it", never
        # 1000% of it.
        row["sold_pct"] = (min(100.0, round(100.0 * sold / bought, 1))
                           if sold else None)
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
    rstate = b.get("realised_state")
    row.update(invested_usd=inv, value_usd=val, realised_usd=rl,
               realised_state=rstate, unrealised_usd=ur,
               unbacked_proceeds_usd=_f(b.get("unbacked_proceeds_usd")),
               buys=int(b.get("buys") or 0), sells=int(b.get("sells") or 0),
               first_buy_ts=b.get("first_buy_ts"),
               last_ts=b.get("last_event_ts"))
    row["new"] = bool(row["first_buy_ts"]
                      and now - int(row["first_buy_ts"]) <= NEW_S)

    # P&L: every part that APPLIES must be known, or the total is unknown.
    sold_any = (b.get("sells") or 0) > 0
    parts, why = [], None
    if row["status"] == UNREAD:
        why = "its newest trades here were not read"
    if sold_any and why is None:
        if rl is None:
            why = b.get("realised_why") or "a sale with no known cost"
        else:
            parts.append(rl)
    if open_bag and why is None:
        if held_state == "not_held":
            why = "gone from its holdings — what it fetched is not recorded"
        elif ur is None:
            why = ("no stored price under a day old"
                   if price is None else "the bag's cost is unknown")
        else:
            parts.append(ur)
    if why is None and parts:
        row["pnl_usd"] = round(sum(parts), 2)
        # PARTLY priced: realised over the priced sells only (an unpriced
        # sale's result is unknown in sign), or over the recorded buys
        # only (proceeds with no recorded cost). The figure is shown with
        # that basis and NEVER summed into the strip's total as if whole.
        part = rstate == "partial" or row["status"] == OVERSOLD
        row["pnl_state"] = "partial" if part else "complete"
        held_if = open_bag and not row["verified"]
        unpriced_sale = (b.get("priced_sells") or 0) < (b.get("sells") or 0)
        if part:
            row["pnl_basis"] = (
                ("priced sells only" if unpriced_sale else
                 "recorded buys only") +
                (" · if still held" if held_if else
                 " + open" if open_bag else ""))
        elif held_if:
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


def figures(rows: list) -> dict:
    """The strip's figures, decided HERE so the page only draws them.

    Every row is in exactly one of three groups: HELD (holding or trimmed,
    its holding VERIFIED -- an unverified trim was counted as "Holding"
    and drawn with the holding ring while its own P&L said "if still
    held"), UNSEEN (exits not visible, a scan only, sold more than
    recorded, or unread), OUT (sold, moved out, or gone from a balance
    read). The P&L total sums only COMPLETE figures: a partly priced one
    (`pnl_state` "partial") is counted apart, never part of the total."""
    held = [r for r in rows
            if r["status"] in (HOLDING, TRIMMED) and r["verified"]]
    unseen = [r for r in rows if r["status"] in UNSEEN_STATES
              or (r["status"] == TRIMMED and not r["verified"])]
    out = [r for r in rows if r["status"] in OUT_STATES]
    whole = [r for r in rows if r.get("pnl_state") == "complete"]
    return {
        "held": len(held),
        "held_trimmed": sum(1 for r in held if r["status"] == TRIMMED),
        "unseen": len(unseen),
        "unseen_trimmed": sum(1 for r in unseen if r["status"] == TRIMMED),
        "out": len(out),
        "out_moved": sum(1 for r in out if r["status"] == MOVED),
        "out_not_held": sum(1 for r in out if r["status"] == NOT_HELD),
        "pnl_usd": (round(sum(r["pnl_usd"] for r in whole), 2)
                    if whole else None),
        "pnl_priced": len(whole),
        "pnl_if_held": sum(1 for r in whole
                           if r["pnl_basis"] == "if still held"),
        "pnl_partial": sum(1 for r in rows
                           if r.get("pnl_state") == "partial"),
        "of": len(rows),
    }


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
    tracked, tracked_cut = _tracked(chain, token, holders)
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

    # Each booked wallet's stored balance read, batched: the read the
    # wallet page reconciles its book against (`book_for`) and decides
    # "held" from (`_holding_verified`). Unread = said, and then no bag is
    # verified by a balance read.
    from services import wallet_terminal as WT
    ports = WT.portfolios(chain, booked) if booked else {}
    if ports is None:
        unread.append("the balance reads")
        ports = {}
    books, meta, cut = (_books(chain, token, booked, ports) if booked else
                        ({}, {"market": {}, "symbol": None,
                              "transfers_read": True}, set()))
    if not meta.get("transfers_read"):
        unread.append("tokens sent out (a bag sent away may read as held)")
    cov = _coverage(chain, [w for w in booked if w in books], books)
    cov_read = cov is not None
    if not cov_read:
        unread.append("the coverage record")
        cov = {}

    rows = []
    for w in booked:
        scan_row = ((scan or {}).get("rows") or {}).get(w)
        rows.append(_row(w, cats_of[w], books.get(w),
                         (cov.get(w) or {}).get("coverage_mode"),
                         scan_row, (scan or {}).get("ts"), roster.get(w),
                         now, port=ports.get(w), cut=w in cut,
                         cov_read=cov_read))
    no_book = sum(1 for r in rows if r["status"] == UNREAD)
    if no_book:
        unread.append("1 wallet's book in this token" if no_book == 1 else
                      f"{no_book} wallets' books in this token")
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
    for s in (HOLDING, TRIMMED, EXITED, MOVED, BOUGHT, AT_SCAN, NOT_HELD,
              OVERSOLD, UNREAD):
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
        "figures": figures(rows),
        "checked": {"traders": len(traders), "traders_more": more,
                    "trader_max": TRADER_SCAN_MAX,
                    "tracked_cut": tracked_cut,
                    "tracked_max": TRACKED_MATCH_MAX,
                    "holders": len(holders) if scan else None,
                    "scan_at": (scan or {}).get("ts")},
        "unread": unread,
        "basis": BASIS,
    }
