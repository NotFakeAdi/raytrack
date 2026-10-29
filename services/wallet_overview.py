"""The Wallets overview: WHO IS GOOD, WHY, and on HOW MUCH EVIDENCE -- counted
on the server, never by a page that fetched every row.

Section 36. The owner's tiles are Proven, Notable, Consistent, Dormant,
Freshies, Whales and Rich, each LINKING TO THE LIST IT COUNTS. A tile that
says 12 and opens a list of 9 is two answers to one question, so every
count here is produced by the same reader as the list behind its link:

* EVIDENCE rungs (consistent, proven, notable; measured rides along for the
  note) are `top_wallets.top_wallets(period="all", min_evidence=RUNG)` with
  the Top Traders page's own defaults (`LIST_ARGS`) -- the total of exactly
  the rows `/admin/top-wallets?period=all&min_evidence=RUNG` lists. That
  build examines the most active wallets (`MAX_CANDIDATES`) with at least
  `MIN_TRADES` trades; when more qualified than were examined the counts
  are floors and the payload says so.
* CHARACTERISTICS (DORMANT, FRESHIE, WHALE, RICH) are counted over the
  STORED VERDICTS (`wallet_verdicts.characteristics`, written by the
  evaluator from `wallet_quality.characteristics`, the one decider) -- the
  same table and the same `CAST(characteristics AS TEXT) LIKE` that
  `members()` lists the Freshies, Whales, Rich and classified-dormant pages
  from. (They used to be decided LIVE over the 5,000 most recent registry
  wallets, which no list could reproduce.)
* LEADERS are the measured-or-better rows of that same Top Traders read,
  ordered evidence first, then trader quality, then P&L, each with its WHY
  and the size of the evidence behind it.

The 2026-10-09 brief took the tiles and "Who is good" off the Wallets page
(the route stays): "good" now has ONE meaning, the good-wallet roster, and
`members("GOOD")` lists exactly its rows for the Good wallets tab, with
`tracked="no"` as the owner's shortlist of good wallets nobody tracks yet.
The 2026-10-10 report ("it shows only one? earlier it was showing 50 ish")
added WORTH WATCHING (`members("WATCH")`, `wallet_roster.watch_sql`):
measured, profitable, not vetoed, not good yet -- never announced and never
counted as good. The 2026-10-11 spec ("Good Wallets must contain ONLY
wallets that pass the canonical quality rules") took it OFF the Good page:
it is its own research list (More -> Worth watching), and the mixed
GOOD_OR_WATCH view is gone.

THE WINDOW RECORDS (the same spec's "Quick 30D / 60D / 90D win-rate
selector"). `members(..., horizon="60d")` attaches each listed wallet's
record for that window from `window_records`: ONE batched ledger read per
chain for the page (`wallet_ledger.ledgers` + `wallet_quality.coverage_for`
+ `wallet_ledger.horizons`), cached `RECORD_TTL` per wallet with a per-chain
build lock, so switching 30D -> 60D -> 90D re-reads nothing. The win rate is
the ledger's POSITION win rate (graded completed positions closed inside
the window at a profit), never the sell-based `win_rate`; a window the
ledger refuses (coverage, truncation) is INSUFFICIENT with its reason, and
fewer than `WIN_RATE_MIN_GRADED` graded positions is INSUFFICIENT too --
never a 0%.

No provider is called. Cached per chain for `TTL` seconds: the evidence half
replays ledgers (through the Top Traders cache) and neither half moves by
the minute.
"""
from __future__ import annotations

import threading
import time

from data import engine
from data.models import norm_address
from data.repo import safe
from services import wallet_quality as _wq

TTL = 600
#: Wallets in the "Who is good" table.
LEADERS = 10
#: WHY bullets per leader: the checkable figures, not the whole list.
WHY_BULLETS = 3
#: The most a characteristic list serves per page.
PAGE_MAX = 200

_cache: dict = {}
_lock = threading.Lock()

#: The overview's own rungs, named by the vocabulary the engine serves. A
#: rung counts every wallet AT OR ABOVE it ("consistent" includes proven).
ROLLUPS = (("measured", "MEASURED"), ("consistent", "CONSISTENT"),
           ("proven", "PROVEN"), ("notable", "NOTABLE"),
           ("exceptional", "EXCEPTIONAL"))

#: The Top Traders page's defaults (`TopWallets.tsx` `empty`), so a tile and
#: the list its link opens are one reader with one set of arguments.
LIST_ARGS = {"min_sample": 3, "measured_only": True, "evidence_gate": True,
             "include_excluded": False}

#: The orders a characteristic list offers. Unknown sorts last in each.
MEMBER_ORDERS = ("evidence", "worth", "realised", "recent")

#: The Good wallets page's win-rate windows (the 2026-10-11 spec). Each is a
#: LEDGER horizon, never a second clock, so a window the ledger refuses is
#: refused here with the ledger's own reason (60D is never answered with
#: 30D). `test_the_win_rate_selector_...` holds the page's fallback to it.
WIN_HORIZONS = ("30d", "60d", "90d")
#: Every window the WALLET PAGE prints a win rate for: the figure strip
#: (30D / 60D / 90D), the Windows table (7D / 30D / 90D / 1Y / Lifetime)
#: and Full analysis's every-window table. All of them read the record this
#: module builds, so the strip and the table beside it cannot print two
#: win rates for one window (the review: "30D 100% of 2" beside a strip
#: that refused 30D for the same two round trips). "5d" because Full
#: analysis's P&L panel offers it and prints the record too (the
#: wallet-pages QA, M5: its sell count said "75% of 4" beside a refused 30D).
PAGE_WINDOWS = ("5d", "7d", "30d", "60d", "90d", "180d", "1y", "last100", "all")
#: The words a window's sentence uses where its key is not a duration.
_WINDOW_WORDS = {"all": "its recorded history",
                 "last100": "its last 100 positions"}
#: A win rate needs a sample before it is a finding: fewer graded completed
#: positions in the window than this is INSUFFICIENT, never a percentage --
#: two lucky round trips are not a "100% win rate". The floor a concern
#: needs (`wallet_quality.CONCERN_MIN_POSITIONS`), one number for both.
WIN_RATE_MIN_GRADED = _wq.CONCERN_MIN_POSITIONS
#: How long a wallet's window records are reused. A page that switches
#: 30D -> 60D -> 90D, or re-polls, reads no trades inside it.
RECORD_TTL = 600
#: Past RECORD_TTL and under this, an entry is SERVED and rebuilt in a
#: background thread (owner, 2026-10-28: "loading is still slow"): the Good
#: wallets list replayed every row's ledger inside the request every ten
#: minutes. Only a wallet with no entry this young is built while the page
#: waits, so a window's record shown is at most an hour old.
RECORD_STALE_S = 3600
#: Wallets per ledger batch (`wallet_ledger.ledgers` caps one at 500; 100
#: is one trades read, the size `wallet_quality.iter_wallets` uses).
RECORD_BATCH = 100

_rec_cache: dict = {}
#: One build at a time PER CHAIN (the top_wallets lesson): five cold
#: requests for one page were five replays of every wallet on it.
_rec_builds: dict = {}
_rec_guard = threading.Lock()


def _rec_lock(chain: str) -> threading.Lock:
    with _rec_guard:
        return _rec_builds.setdefault(chain, threading.Lock())


#: GOOD WALLETS BUILT BEFORE ANYONE OPENS IT (owner, 2026-10-29: "every
#: fucking opening category is slow"). The records above live in memory, so
#: after every restart the page's first load replayed every row's ledger
#: inside the request: 81 s on .567. The default view (every chain, by
#: evidence, the first window, the first page) is built at boot and again
#: every WARM_EVERY_S while somebody read it inside WARM_WHILE_READ_S --
#: inside RECORD_STALE_S, so its rows are always served from memory.
WARM_EVERY_S = 1800.0
WARM_WHILE_READ_S = 3600.0
#: Rows the warm build reads: past the roster's size (193 on 2026-10-29).
WARM_ROWS = 1000
_WARM_THREAD = "good-wallets-warm"
_warm = {"at": 0.0, "read": 0.0, "running": False}


def keep_warm() -> bool:
    """Start the default Good wallets build in a thread when it is due.
    Returns at once: safe on the loop. True when a build started."""
    now = time.time()
    if _warm["running"] or (_warm["at"] and (
            now - _warm["at"] < WARM_EVERY_S
            or now - _warm["read"] > WARM_WHILE_READ_S)):
        return False
    _warm["running"], _warm["at"] = True, now

    def run():
        try:
            _load_rec_snapshot()
            # The WHOLE roster's records, not the first page: a P&L band or
            # a sort shows other wallets, and each was a cold replay.
            members(GOOD, None, limit=WARM_ROWS, offset=0, order="evidence",
                    horizon=WIN_HORIZONS[0])
            _save_rec_snapshot()
        except Exception as e:                               # noqa: BLE001
            print("[good wallets] warm", type(e).__name__, str(e)[:100])
        finally:
            _warm["running"] = False
    try:
        threading.Thread(target=run, name=_WARM_THREAD, daemon=True).start()
        return True
    except Exception:                                        # noqa: BLE001
        _warm["running"] = False
        return False


def _win_record(h: dict | None, horizon: str) -> dict:
    """One wallet's win rate over one window, copied from the ledger's
    horizon row -- no arithmetic of its own. A WIN is a graded (fully
    priced) completed position that closed inside the window with realised
    > 0 (`position_win_rate`)."""
    hu = _WINDOW_WORDS.get(horizon) or horizon.upper()
    base = {"horizon": horizon, "state": "not_measured", "why": "",
            "win_rate": None, "closed": None, "graded": None,
            "ungraded": None, "winning": None, "losing": None,
            "tokens": None, "realised_usd": None,
            "days_covered": (h or {}).get("days_covered")}
    if not h:
        return {**base, "why": "no recorded trade"}
    if h.get("state") == "insufficient":
        # Coverage or truncation: the ledger REFUSED the window. Its figures
        # cover a shorter span, so none is copied -- shown under a 60D label
        # they would be 60D answered with 41D.
        # The ledger's sentence ends "The figures shown cover those N
        # days." for pages that show them; this one shows none, so that
        # sentence would be a claim about figures nobody sees.
        why = (h.get("why") or f"{hu} unavailable").split(
            " The figures shown cover", 1)[0]
        # WHAT THE READ SPAN SHOWED, kept APART from `win_rate` (which stays
        # None: 60D is never answered with 41D). A list that labels it with
        # its own days -- "62% over 41d read" -- can show it (owner,
        # 2026-10-15: the notable wallets' win-rate column was empty
        # "across multiple ca's" while their record had 65W / 62L).
        g = h.get("graded_positions") or 0
        part = ({"win_rate": h.get("position_win_rate"), "graded": g,
                 "winning": h.get("winning_positions"),
                 "days": h.get("days_covered")}
                if g >= WIN_RATE_MIN_GRADED and h.get("position_win_rate") is not None
                and h.get("days_covered") else None)
        return {**base, "state": "insufficient", "why": why, "partial": part}
    if h.get("state") == "not_measured":
        return {**base, "why": h.get("why") or f"no recorded trade in {hu}"}
    counts = {"closed": h.get("closed_positions"),
              "graded": h.get("graded_positions"),
              "ungraded": h.get("ungraded_positions"),
              "winning": h.get("winning_positions"),
              "losing": h.get("losing_positions"),
              "tokens": h.get("graded_tokens"),
              "realised_usd": h.get("realised_positions_usd")}
    closed, graded = counts["closed"] or 0, counts["graded"] or 0
    if not closed:
        return {**base, **counts,
                "why": f"no completed position closed in {hu}"}
    if not graded:
        return {**base, **counts, "state": "insufficient",
                "why": (f"{closed} completed position{'' if closed == 1 else 's'} "
                        f"closed in {hu}, none with a fully priced result")}
    if graded < WIN_RATE_MIN_GRADED:
        return {**base, **counts, "state": "insufficient",
                "why": (f"{graded} graded completed position"
                        f"{'' if graded == 1 else 's'} in {hu}; a win rate "
                        f"needs {WIN_RATE_MIN_GRADED}")}
    extra = h.get("why") or ""
    return {**base, **counts, "state": "measured",
            "win_rate": h.get("position_win_rate"),
            "why": (f"{counts['winning']} of {graded} graded completed "
                    f"positions closed in {hu} at a profit"
                    + (f" ({extra})" if extra else ""))}


def _life_record(h: dict | None) -> dict:
    """Consistency over the wallet's whole RECORDED history (the ledger
    now): profit factor and how much of the profit one trade or one token
    carries. Under `CONCERN_MIN_POSITIONS` graded positions the ratios are
    withheld -- a profit factor over three trades is not a finding."""
    from services import wallet_quality as wq
    keys = ("profit_factor", "profit_factor_note", "outlier_share_pct",
            "best_token_share_pct", "pnl_excl_best_usd")
    out = {"state": "not_measured", "why": "no recorded trade",
           "graded": None, "tokens": None, **{k: None for k in keys}}
    if not h:
        return out
    if h.get("state") in ("insufficient", "not_measured"):
        return {**out, "state": h["state"], "why": h.get("why") or out["why"]}
    graded = h.get("graded_positions") or 0
    out.update(graded=graded, tokens=h.get("graded_tokens"))
    if graded < wq.CONCERN_MIN_POSITIONS:
        return {**out, "state": "insufficient",
                "why": (f"{graded} graded completed position"
                        f"{'' if graded == 1 else 's'} recorded; consistency "
                        f"needs {wq.CONCERN_MIN_POSITIONS}")}
    return {**out, **{k: h.get(k) for k in keys}, "state": "measured",
            "why": ""}


def _build_records(chain: str, addrs: list) -> dict:
    """The window records for `addrs`, a ledger batch at a time. Store
    reads only (`ledgers`, `coverage_for`); raises on a failed read so the
    caller says "could not be read" rather than "no trades"."""
    from services import wallet_ledger as wl
    from services import wallet_quality as wq
    out: dict = {}
    for i in range(0, len(addrs), RECORD_BATCH):
        part = addrs[i:i + RECORD_BATCH]
        books = wl.ledgers(chain, part)
        if books is None:
            raise RuntimeError("the ledger batch could not be read")
        cov = wq.coverage_for(chain, part, books) or {}
        for a in part:
            book = books.get(a)
            if not book:
                # `ledger` is @safe({}): an EMPTY book is a replay that
                # failed, never "no trades" (a wallet with none still gets a
                # book, and its windows say "no recorded trade").
                gone = {"state": "unavailable",
                        "why": "its ledger could not be read"}
                out[a] = {**{h: {**_win_record(None, h), **gone}
                             for h in (*WIN_HORIZONS, "all")},
                          "lifetime": {**_life_record(None), **gone},
                          "last_trade_ts": None}
                continue
            c = cov.get(a) or {}
            hz = wl.horizons(book, wanted=(*WIN_HORIZONS, "all"),
                             observed_from=c.get("observed_from"),
                             history_complete=bool(c.get("history_complete")))
            out[a] = {**records_from(hz),
                      # The recorded history's win rate, by the same rule:
                      # All wallets' Performance cell falls back to it when
                      # 90D is not measured (the wallet page's "Lifetime").
                      "all": _win_record(hz.get("all"), "all"),
                      "last_trade_ts": (book.get("totals") or {}).get(
                          "last_trade_ts")}
    return out


def records_from(hz: dict | None, windows: tuple = WIN_HORIZONS) -> dict:
    """{<window>..., "lifetime"} records from ONE horizon table -- the Good
    list's rule (`_win_record` / `_life_record`), shared with the wallet
    page so the page and the list it was opened from print one win rate
    and one profit factor (dashboard.md: two sources for one number will
    disagree). The Good list asks for `WIN_HORIZONS`; the wallet page for
    `PAGE_WINDOWS`, so every win rate on it -- the strip's and each
    window table's -- is refused under the same floor. Copies only; no
    arithmetic of its own."""
    hz = hz or {}
    return {**{h: _win_record(hz.get(h), h) for h in windows},
            "lifetime": _life_record(hz.get("all"))}


def window_records(chain: str, wallets: list) -> dict | None:
    """{address: {"30d": rec, "60d": rec, "90d": rec, "lifetime": rec,
    "last_trade_ts": ts}} for one chain's wallets -- the visible page, not
    the store. Cached per wallet for `RECORD_TTL`, then served while a thread
    rebuilds it up to `RECORD_STALE_S`; the misses are ONE ledger batch under
    a per-chain build lock. None when the read failed: a failed
    read is never a finding, so the caller must not read it as "no trades"."""
    try:
        ch = (chain or "").strip().lower()
        addrs = list(dict.fromkeys(norm_address(ch, w) for w in wallets or [] if w))
        out: dict = {}
        stale: list = []

        _load_rec_snapshot()

        def take(keys: list) -> list:
            t = time.time()
            miss = []
            with _lock:
                for a in keys:
                    hit = _rec_cache.get((ch, a))
                    age = t - hit[0] if hit else None
                    if hit and age < RECORD_TTL:
                        out[a] = hit[1]
                    elif hit and age < (SNAPSHOT_STALE_S if (ch, a) in _rec_from_disk
                                        else RECORD_STALE_S):
                        out[a] = hit[1]
                        if a not in stale:
                            stale.append(a)
                    else:
                        miss.append(a)
            return miss

        miss = take(addrs)
        if miss:
            with _rec_lock(ch):
                # SECOND LOOK, INSIDE THE LOCK: whoever was ahead of us may
                # have built these wallets while we waited.
                miss = take(miss)
                if miss:
                    out.update(_store_records(ch, _build_records(ch, miss)))
        if stale:
            _refresh_later(ch, stale)
        return out
    except Exception as e:                                   # noqa: BLE001
        print("[wallet_overview] window records failed", type(e).__name__,
              str(e)[:120])
        return None


def _store_records(ch: str, built: dict) -> dict:
    t = time.time()
    with _lock:
        # Bounded by what pages showed: entries too old to serve go (a
        # snapshot's entry at its own longer bound).
        for k in [k for k, v in _rec_cache.items()
                  if t - v[0] >= (SNAPSHOT_STALE_S if k in _rec_from_disk
                                  else RECORD_STALE_S)]:
            del _rec_cache[k]
            _rec_from_disk.discard(k)
        for a, e in built.items():
            _rec_cache[(ch, a)] = (t, e)
            _rec_from_disk.discard((ch, a))
    return built


#: THE RECORDS KEPT ACROSS A RESTART (owner, 2026-10-29: "slow" -- Good
#: wallets 37-81 s on the first load after each release). After every warm
#: build the cache is written to the store (`data.page_snapshots`), read
#: once per process, and its entries served as OLD copies up to
#: SNAPSHOT_STALE_S while they rebuild behind the page, never as fresh.
SNAPSHOT_NAME = "good_wallet_records"
SNAPSHOT_STALE_S = 12 * 3600.0
_rec_from_disk: set = set()
_rec_snap_loaded = [False]


def _load_rec_snapshot() -> int:
    """Seed the record cache from the last snapshot, once per process,
    never over an entry already built. The entries it added."""
    if _rec_snap_loaded[0]:
        return 0
    _rec_snap_loaded[0] = True
    from data import page_snapshots
    got = page_snapshots.load(SNAPSHOT_NAME)
    if not got or not isinstance(got[1], list):
        return 0
    t, n = time.time(), 0
    with _lock:
        for row in got[1]:
            try:
                ch, a, at, entry = row
            except (TypeError, ValueError):
                continue
            if t - float(at) >= SNAPSHOT_STALE_S or (ch, a) in _rec_cache:
                continue
            _rec_cache[(ch, a)] = (float(at), entry)
            _rec_from_disk.add((ch, a))
            n += 1
    return n


def _save_rec_snapshot() -> bool:
    from data import page_snapshots
    with _lock:
        rows = [[ch, a, at, e] for (ch, a), (at, e) in _rec_cache.items()]
    return page_snapshots.save(SNAPSHOT_NAME, rows) if rows else False


#: Chains with a background rebuild in flight: one at a time per chain.
_refreshing: set = set()


def _refresh_later(ch: str, wallets: list) -> None:
    """Rebuild served-stale entries in a thread, never inside the request.
    A failed rebuild keeps the entries it had (they age out at
    RECORD_STALE_S and are then built while the page waits)."""
    with _lock:
        if ch in _refreshing:
            return
        _refreshing.add(ch)

    def run():
        try:
            with _rec_lock(ch):
                t = time.time()
                with _lock:
                    due = [a for a in wallets
                           if (h := _rec_cache.get((ch, a))) is None
                           or t - h[0] >= RECORD_TTL]
                if due:
                    _store_records(ch, _build_records(ch, due))
        except Exception as e:                               # noqa: BLE001
            print("[wallet_overview] background records failed",
                  type(e).__name__, str(e)[:120])
        finally:
            with _lock:
                _refreshing.discard(ch)
    try:
        threading.Thread(target=run, name="records-refresh", daemon=True).start()
    except Exception:                                        # noqa: BLE001
        with _lock:
            _refreshing.discard(ch)


def _attach_records(rows: list, win: str) -> str | None:
    """Each row's `record` (the `win` window), `lifetime` and
    `last_trade_ts` from `window_records`, one batch per chain (chain is
    part of identity). A failed batch leaves those rows' record None and
    returns why, once: the list still lists, and no cell reads "no
    trades". The Good wallets list and the Top traders tab both call it."""
    record_error = None
    by_chain: dict = {}
    for x in rows:
        by_chain.setdefault(x.get("chain") or "", []).append(x["wallet"])
    recs: dict = {}
    for ch, addrs in by_chain.items():
        got = window_records(ch, addrs)
        if got is None:
            record_error = "the window figures could not be read"
            continue
        recs.update({(ch, a): e for a, e in got.items()})
    for x in rows:
        e = recs.get((x.get("chain") or "", x["wallet"]))
        x["record"] = e.get(win) if e else None
        # Every window, from the SAME cache entry (no second read): the Good
        # list prints 30D / 60D / 90D on each row instead of a page-wide
        # selector (owner, 2026-10-14: "winrate etc. it's gonna be wallet
        # specific ... everything has to be visible when I open" it).
        x["records"] = ({h: e.get(h) for h in WIN_HORIZONS} if e else None)
        x["lifetime"] = e.get("lifetime") if e else None
        # The recorded history's win rate by the same rule (owner,
        # 2026-10-27: "good wallets lacking winrate 30d"): a quiet member
        # closed nothing in 30D, and the row says its lifetime beside the
        # window's dash -- labelled, never put in the window's place.
        x["record_all"] = e.get("all") if e else None
        x["last_trade_ts"] = e.get("last_trade_ts") if e else None
    return record_error


def attach_windows(rows: list, key: str = "wallet") -> str | None:
    """Each row's `windows` = {"30d", "60d", "90d"} position win-rate records
    from `window_records` (the Good list's rule and cache), one batch per
    chain. For lists that are NOT the roster -- a scan's notable wallets, the
    Telegram notable list -- so their own `record` / `lifetime` keys are left
    alone. A failed batch leaves `windows` None and returns why: never read
    as "no trades" (owner, 2026-10-15: "add a column of winrate, 30d, 60d,
    90d ... to quickly check if it's a wallet worth watching")."""
    error = None
    by_chain: dict = {}
    for x in rows:
        if x.get(key):
            by_chain.setdefault(x.get("chain") or "", []).append(x[key])
    recs: dict = {}
    for ch, addrs in by_chain.items():
        got = window_records(ch, addrs) if ch else None
        if got is None:
            error = "the win-rate figures could not be read"
            continue
        recs.update({(ch, a): e for a, e in got.items()})
    for x in rows:
        if not x.get(key):
            continue
        ch = x.get("chain") or ""
        e = recs.get((ch, norm_address(ch, x[key]))) if ch else None
        x["windows"] = {h: e.get(h) for h in WIN_HORIZONS} if e else None
    return error


def _registry_total(chain: str | None) -> int:
    if chain:
        return int(engine.scalar("SELECT COUNT(*) FROM wallets WHERE chain=?",
                                 (chain,)) or 0)
    return int(engine.scalar("SELECT COUNT(*) FROM wallets") or 0)


def _rung_total(tw, chain: str | None, floor: str) -> int:
    got = tw.top_wallets(chain=chain, period="all", min_evidence=floor,
                         limit=1, offset=0, **LIST_ARGS) or {}
    return int(got.get("total") or 0)


def _leaders(tw, wq, chain: str | None) -> list:
    """The measured-or-better wallets the Top Traders list holds, best
    evidence first. Copies of its rows' fields, never re-derived."""
    got = tw.top_wallets(chain=chain, period="all", min_evidence="MEASURED",
                         order_by="consistency", limit=tw.MAX_CANDIDATES,
                         offset=0, **LIST_ARGS) or {}
    rows = list(got.get("rows") or [])
    ev, qr = wq.EVIDENCE_RANK, wq.QUALITY_RANK

    def key(r):
        pnl = r.get("total_pnl_usd")
        return (ev.get(r.get("evidence_state") or "", -1),
                qr.get(r.get("trader_quality") or "", -1),
                pnl is not None, pnl if pnl is not None else 0.0)
    rows.sort(key=key, reverse=True)
    out = []
    try:
        from data import nicknames as _nn
        names = _nn.many([r.get("wallet") for r in rows[:LEADERS]]) or {}
    except Exception:                                        # noqa: BLE001
        names = {}
    for r in rows[:LEADERS]:
        out.append({
            "chain": r.get("chain"), "wallet": r.get("wallet"),
            "nickname": names.get(r.get("wallet")),
            "evidence_state": r.get("evidence_state"),
            "evidence_next": r.get("evidence_next"),
            "trader_quality": r.get("trader_quality"),
            # The verdicts the engine may add (follow, lifetime quality,
            # recent form): carried when the row has them, never invented.
            "follow_state": r.get("follow_state"),
            "lifetime_quality": r.get("lifetime_quality"),
            "recent_form": r.get("recent_form"),
            "form_90d": r.get("form_90d"),
            "why": [str(w) for w in (r.get("why_notable") or []) if w][:WHY_BULLETS],
            "graded_positions": r.get("graded_positions"),
            "closed_positions": r.get("closed_positions"),
            "graded_tokens": r.get("graded_tokens"),
            "days_covered": r.get("days_covered"),
            "data_confidence": r.get("data_confidence"),
            "total_pnl_usd": r.get("total_pnl_usd"),
            "characteristics": r.get("characteristics") or [],
        })
    return out


def _evidence(chain: str | None) -> dict:
    from services import top_wallets as tw
    from services import wallet_quality as wq
    # The whole examined set, every state, for the per-state breakdown and
    # the universe note. The rungs below read the LIST, not this.
    got = tw.top_wallets(chain=chain, period="all", min_sample=0,
                         limit=tw.MAX_CANDIDATES, offset=0,
                         measured_only=False, evidence_gate=False,
                         include_excluded=True) or {}
    rows = got.get("rows") or []
    by_state = {s: 0 for s in wq.EVIDENCE_STATES}
    for r in rows:
        st = r.get("evidence_state")
        if st in by_state:
            by_state[st] += 1
    roll = {name: _rung_total(tw, chain, floor) for name, floor in ROLLUPS}
    uni = got.get("universe") or {}
    considered, qualified = uni.get("considered") or 0, uni.get("qualified") or 0
    complete = considered >= qualified
    return {
        "by_state": by_state, **roll,
        "links": {name: {"period": "all", "min_evidence": floor}
                  for name, floor in ROLLUPS},
        "leaders": _leaders(tw, wq, chain),
        "examined": len(rows), "qualified": qualified,
        "considered": considered, "complete": complete,
        "excluded_infrastructure": sum(1 for r in rows
                                       if r.get("excluded_from_rankings")),
        "built_at": uni.get("built_at"),
        "note": (f"From the ledger of the {considered} most active wallets with "
                 f"{tw.MIN_TRADES}+ recorded trades"
                 + ("" if complete else
                    f" ({qualified} qualified, so every count is a floor)")
                 + ". Each rung counts exactly the Top Traders list its tile "
                   "opens; exchanges and machinery are left out. A wallet "
                   "with fewer trades cannot reach MEASURED."),
    }


# ------------------------------------------------- characteristic lists --
#
# JSON_ is JSONB on Postgres, where a bare LIKE on the column is a type
# error; CAST(... AS TEXT) renders the array as text on both backends
# (`data-store.md`). The label is matched WITH its quotes, so RICH can never
# match inside another word.

def _like(label: str) -> str:
    return f'%"{label}"%'


#: The good-wallet roster as a list (the 2026-10-09 brief): not a
#: characteristic of the verdict but membership of `wallet_roster`, so the
#: Good wallets tab, its count and `wallet_roster.good_count()` are one set.
GOOD = "GOOD"
#: WORTH WATCHING (the 2026-10-10 report, "it shows only one? earlier it was
#: showing 50 ish"): MEASURED+ evidence, a positive realised P&L, not vetoed,
#: not on the roster -- `wallet_roster.watch_sql`, the rule's one home. Its
#: own research list since the 2026-10-11 spec ("Do NOT mix unqualified
#: candidates or merely promising wallets into the Good Wallets roster
#: view"): the GOOD_OR_WATCH mix that was the Good page's default is gone,
#: and asking for it is a 400.
WATCH = "WATCH"
#: The labels that list a tier: each row says which tier and why, and
#: carries whether somebody already tracks it (the Track button).
TIERED = (GOOD, WATCH)

#: The Tracked filter: every member, or only those nobody tracks yet (the
#: owner's shortlist of wallets to add).
TRACKED = ("all", "no")

#: HOW RAYTRACK FOUND A GOOD WALLET -- for DISPLAY only (the 2026-10-14
#: report: "puts wallets based on their discovery i.e. top trader good
#: wallets and notable wallets from a play in a single category along with
#: other wallets, with a divider"). In this order: a TOP TRADER of a
#: scanned token (a `wallet_plays` row, role trader -- the walk's pool,
#: by P&L $ and P&L %), a NOTABLE HOLDER a holder scan kept
#: (`discovery_wallets`, excluded=0, a run under the top-wallet rule, never
#: a walk), and everything else (tracked, /watch alerts, a winner's early
#: buyers, candidates). A wallet found both ways is listed ONCE, as a top
#: trader with `also_holder`. `found_groups` is the one place this is
#: decided; `wallet_roster.judge` reads none of it -- how a wallet was found
#: never decides whether it is good.
TOP_TRADERS, HOLDERS, OTHER = "top_traders", "holders", "other"
FOUND_GROUPS = (TOP_TRADERS, HOLDERS, OTHER)
FOUND_GROUP_LABELS = {TOP_TRADERS: "Top traders", HOLDERS: "Notable holders",
                      OTHER: "Other"}
#: The Good wallets list is read WHOLE to be grouped (the roster is small),
#: at most this many rows -- and a payload that hit the cap says so
#: (`truncated`), never a silent cut.
GROUPED_MAX = 2000
#: The Good wallets P&L bands (owner, 2026-10-28: "categorize all good
#: wallets. Like PNL under 2k, PNL under 5k, PNL under 10k, then PNL
#: 10-50k, PNL 50-100k, PNL 100k+"): (key, label, from, below) over the
#: LIFETIME realised P&L the row's Realised cell leads with
#: (`wallet_verdicts.realised_usd`). Contiguous, no overlap: every known
#: figure is in exactly one band, a loss in the first. Unknown is in none
#: -- it is never $0 -- and is counted apart (`PNL_UNKNOWN`).
PNL_BANDS = (("u2k", "Under $2k", None, 2_000),
             ("2k-5k", "$2k–5k", 2_000, 5_000),
             ("5k-10k", "$5k–10k", 5_000, 10_000),
             ("10k-50k", "$10k–50k", 10_000, 50_000),
             ("50k-100k", "$50k–100k", 50_000, 100_000),
             ("100k+", "$100k+", 100_000, None))
PNL_UNKNOWN = "unknown"
PNL_KEYS = tuple(b[0] for b in PNL_BANDS) + (PNL_UNKNOWN,)


def pnl_band(realised) -> str:
    """The ONE band decision for a realised P&L figure; None -> unknown."""
    if realised is None:
        return PNL_UNKNOWN
    v = float(realised)
    for key, _label, lo, hi in PNL_BANDS:
        if (lo is None or v >= lo) and (hi is None or v < hi):
            return key
    return PNL_UNKNOWN                                       # NaN only


#: The Top traders tab's order: P&L $ on the token the wallet was found on.
PNL_ORDER = "pnl"
_GROUP_CHUNK = 400


def _play_view(p: dict, ranked: int | None) -> dict:
    """One trader play as the Top traders tab shows it: the token, its rank
    "of" the walk's ranked count, and the P&L said apart -- total (what the
    walk ranked by), realised, the open bag, return % -- each unknown kept
    unknown. No arithmetic here: these are the walk's stored figures."""
    ev = p.get("evidence")
    ev = engine.decode(ev) if isinstance(ev, str) else ev
    ev = ev if isinstance(ev, dict) else {}
    holding = (bool(p["still_holding"])
               if p.get("still_holding") is not None else None)
    sells = ev.get("sells")
    realised = p.get("realised_usd")
    return {"token": p.get("token"), "symbol": p.get("symbol"),
            "rank": p.get("rank"), "of": ranked, "run_id": p.get("run_id"),
            "total_usd": p.get("total_usd"), "realised_usd": realised,
            "unrealised_usd": p.get("unrealised_usd"),
            "pnl_basis": p.get("pnl_basis"),
            "return_pct": p.get("return_pct"),
            "invested_usd": p.get("invested_usd"),
            "still_holding": holding, "sells": sells,
            # No realised figure is two facts (`top_traders.realised_state`):
            # never sold, or sold with no sale priced -- unknown, not zero.
            "realised_state": ("realised" if realised is not None
                               else None if sells is None
                               else "unknown" if sells else "none"),
            "realised_why": ev.get("realised_why"),
            "open_unmarked": bool(holding and p.get("unrealised_usd") is None),
            "unrealised_why": ev.get("unrealised_why"),
            "mark_usd": ev.get("mark_usd"), "mark_ts": ev.get("mark_ts"),
            "kept_for": ev.get("kept_for"),
            # Whether the walk read the token's whole history, and when it
            # did not, what the rank is over (`top_traders.scope_of`, the
            # Cali report: "#3 of 30" of a partial read is not the token's
            # #3). None when the play predates the field: not known.
            "walk_complete": ev.get("walk_complete"),
            "walk_scope": _walk_scope(ev),
            # The compact coverage itself (a partial walk only): the Top
            # traders tab's "Read the full history" estimate reads it.
            "walk_coverage": (ev.get("walk_scope")
                              if ev.get("walk_complete") is False else None),
            "found_at": p.get("found_at")}


def _walk_scope(ev: dict) -> dict | None:
    """A play's walk scope in words, from the compact coverage the play
    kept (`top_traders._play_of`); None for a complete walk or an older
    play that kept none."""
    cov = ev.get("walk_scope")
    if not isinstance(cov, dict) or ev.get("walk_complete") is not False:
        return None
    try:
        from services import top_traders as TT
        return TT.scope_of(cov)
    except Exception:                                        # noqa: BLE001
        return None


def _pnl_key(p: dict | None):
    """A play's P&L to order by: the total the walk ranked by, else its
    realised; unknown sorts last, never as $0."""
    if not p:
        return None
    v = p.get("total_usd")
    return v if v is not None else p.get("realised_usd")


def found_groups(rows: list) -> dict:
    """{(chain, wallet): {"found_group", "found_label", "also_holder",
    "play", "plays"}} for the given member rows -- the ONE decision of how
    a good wallet was found (`FOUND_GROUPS`). Batched: two reads per chain
    per 400 wallets, plus one read of the walks' ranked counts. A top
    trader's `play` is its best trader play (by the total the walk ranked
    by), `plays` the distinct tokens it was a top trader on. A failed read
    raises: the caller says "could not be read", never "other"."""
    by_chain: dict = {}
    for x in rows:
        by_chain.setdefault(x.get("chain") or "", []).append(x["wallet"])
    plays: dict = {}
    held: set = set()
    for ch, addrs in by_chain.items():
        addrs = list(dict.fromkeys(addrs))
        for i in range(0, len(addrs), _GROUP_CHUNK):
            part = addrs[i:i + _GROUP_CHUNK]
            marks = ",".join("?" * len(part))
            got = engine.query(
                "SELECT chain, wallet, token, symbol, rank, run_id, "
                "realised_usd, unrealised_usd, total_usd, pnl_basis, "
                "return_pct, invested_usd, still_holding, evidence, found_at "
                "FROM wallet_plays WHERE chain=? AND role='trader' "
                f"AND wallet IN ({marks})", (ch, *part)) or []
            for p in got:
                plays.setdefault((ch, p["wallet"]), []).append(dict(p))
            # A NOTABLE HOLDER: kept (excluded=0) by a holder scan recorded
            # under the top-wallet rule -- the rows All wallets lists as
            # holders -- never a walk's run.
            hs = engine.query(
                "SELECT DISTINCT d.wallet AS wallet FROM discovery_wallets d "
                "JOIN discovery_runs r ON r.id = d.run_id WHERE d.chain=? "
                "AND d.excluded=0 AND r.notable IS NOT NULL "
                "AND COALESCE(r.source,'DASHBOARD') <> 'TOPTRADERS' "
                f"AND d.wallet IN ({marks})", (ch, *part)) or []
            held.update((ch, h["wallet"]) for h in hs)
    best: dict = {}
    for key, ps in plays.items():
        known = [p for p in ps if _pnl_key(p) is not None]
        pick = (max(known, key=lambda p: (_pnl_key(p), p.get("found_at") or 0))
                if known else max(ps, key=lambda p: p.get("found_at") or 0))
        best[key] = (pick, len({p.get("token") for p in ps}))
    # "#3 of 41": each best play's walk's ranked count (`qualified`), one
    # read -- unknown when the walk row is gone, never a guess.
    runs = sorted({int(b[0]["run_id"]) for b in best.values()
                   if b[0].get("run_id") is not None})
    ranked: dict = {}
    for i in range(0, len(runs), _GROUP_CHUNK):
        part = runs[i:i + _GROUP_CHUNK]
        for r in engine.query(
                "SELECT id, qualified FROM discovery_runs WHERE id IN "
                f"({','.join('?' * len(part))})", tuple(part)) or []:
            if r.get("qualified") is not None:
                ranked[int(r["id"])] = int(r["qualified"])
    out: dict = {}
    for x in rows:
        key = (x.get("chain") or "", x["wallet"])
        if key in best:
            p, n = best[key]
            group = TOP_TRADERS
            play = _play_view(p, ranked.get(int(p["run_id"]))
                              if p.get("run_id") is not None else None)
        else:
            group, play, n = (HOLDERS if key in held else OTHER), None, 0
        out[key] = {"found_group": group,
                    "found_label": FOUND_GROUP_LABELS[group],
                    "also_holder": group == TOP_TRADERS and key in held,
                    "play": play, "plays": n}
    return out


def labels() -> list[str]:
    from services import wallet_quality as wq
    return [*wq.CHARACTERISTICS, *TIERED]


def _label(label: str | None) -> str | None:
    lab = (label or "").strip().upper()
    return lab if lab in labels() else None


def _tracked_set() -> set | None:
    """Every address somebody tracks, every chain -- the webhook's own set
    (`personal`), which the Tracked tab and every alert read. None when it
    could not be read: unknown, never "nobody tracks anything"."""
    try:
        import personal
        return set(personal.tracked_addresses(None))
    except Exception:                                        # noqa: BLE001
        return None


def _members_where(label: str, chain: str | None,
                   mine: set | None = None) -> tuple[str, list]:
    """`mine`: the tracked addresses to leave out (the "not tracked yet"
    filter), or None for every member."""
    from services import wallet_roster as _wr
    if label == GOOD:
        # The roster ROW, never a second reading of the verdict: a wallet
        # judged good here by a re-derivation and not by `observe` would
        # make the tab and the roster's count two answers to one question.
        where: list = [_wr.ON_ROSTER_SQL]
        args: list = []
    elif label == WATCH:
        sql, args = _wr.watch_sql()
        where = [f"({sql})"]
    else:
        where, args = ["CAST(v.characteristics AS TEXT) LIKE ?"], [_like(label)]
    if chain:
        where.append("v.chain = ?")
        args.append(chain)
    if mine:
        # Bound inline like the backfill's tier: a few hundred addresses,
        # far under SQLite's variable limit.
        where.append(f"v.wallet NOT IN ({','.join('?' * len(mine))})")
        args.extend(sorted(mine))
    return " AND ".join(where), args


def _chain_counts(label: str, skip: set | None) -> dict | None:
    """{chain: rows} for a list over EVERY chain (its other filters kept),
    in ONE GROUP BY -- so the chain tabs offer only chains that have rows
    (owner, 2026-10-14: every good wallet was Solana and the strip still
    offered ALL SOLANA ETHEREUM BASE BNB ROBINHOOD). None when it could not
    be read: unknown hides no chain."""
    try:
        w, a = _members_where(label, None, skip)
        rows = engine.query(
            f"SELECT v.chain AS chain, COUNT(*) AS n FROM wallet_verdicts v "
            f"WHERE {w} GROUP BY v.chain", tuple(a)) or []
        return {str(r["chain"]): int(r["n"] or 0) for r in rows
                if r.get("chain")}
    except Exception as e:                                   # noqa: BLE001
        print("[wallet_overview] chain counts", type(e).__name__, str(e)[:100])
        return None


def _characteristics(chain: str | None, total: int) -> dict:
    """Wallets per characteristic, over the stored verdicts, in ONE read."""
    from services import wallet_quality as wq
    labels = list(wq.CHARACTERISTICS)
    sums = ", ".join(
        f"SUM(CASE WHEN CAST(characteristics AS TEXT) LIKE ? THEN 1 ELSE 0 END)"
        f" AS c{i}" for i in range(len(labels)))
    where, args = ("WHERE chain = ?", [chain]) if chain else ("", [])
    row = engine.one(f"SELECT COUNT(*) AS n, {sums} FROM wallet_verdicts {where}",
                     tuple([_like(lab) for lab in labels] + args)) or {}
    has = ("EXISTS (SELECT 1 FROM trades t WHERE t.chain=w.chain "
           "AND t.wallet=w.address)")
    traded = engine.scalar(
        "SELECT COUNT(*) FROM wallets w WHERE "
        + ("w.chain = ? AND " if chain else "") + has,
        tuple([chain] if chain else []), default=None)
    examined = int(row.get("n") or 0)
    traded = None if traded is None else int(traded)
    complete = traded is not None and examined >= traded
    return {**{lab.lower(): int(row.get(f"c{i}") or 0)
               for i, lab in enumerate(labels)},
            "examined": examined, "with_trades": traded, "of": total,
            "complete": complete,
            "note": ("Counted over the stored verdicts the quality engine "
                     "writes for every wallet with a recorded trade: dormant "
                     "against the wallet's own rhythm, fresh from its first "
                     "transaction, whale $100K+ and rich $20K+ from the "
                     "largest known figure (unknown is never small). Each "
                     "tile opens exactly the wallets it counts."
                     + ("" if complete else
                        f" {examined} of {traded if traded is not None else '?'} "
                        "wallets with trades have a verdict so far, so these "
                        "are floors."))}


@safe({"rows": [], "total": 0, "error": "the list could not be read"})
def members(label: str, chain: str | None = None, *, limit: int = 50,
            offset: int = 0, order: str = "evidence",
            tracked: str = "all", horizon: str | None = None,
            found: str | None = None, grouped: bool = True,
            pnl: str | None = None) -> dict:
    """The wallets whose STORED verdict carries `label` (DORMANT, FRESHIE,
    WHALE, RICH): the list behind the overview's tile, read from the same
    rows the tile counts. GOOD is the good-wallet roster (`wallet_roster`),
    so its total is `wallet_roster.good_count()`, and every row carries the
    roster's quality word (`good_label`) and reason; WATCH is worth watching
    (`tiers` counts each, `tier`/`tier_why` on every row). `tracked="no"`
    leaves out every wallet somebody already tracks. Stored reads only, a
    few COUNTs plus one page read and the nickname map, whatever the page
    size -- unless `horizon` (one of `WIN_HORIZONS`) asks for the PAGE's
    window records, which are one batched, cached ledger read per chain
    (`window_records`).

    GOOD IS GROUPED by how RayTrack found each wallet (the 2026-10-14
    report): the roster is read whole (at most GROUPED_MAX, `truncated`
    when cut), each row gets `found_group` / `also_holder` / its best top-
    trader `play` from `found_groups`, the list runs Top traders -> Notable
    holders -> Other (the order inside each group is `order`'s), `groups`
    counts each over the whole roster, and the page is sliced after.
    `found` keeps one group (the Top traders tab: `found="top_traders"`,
    `order="pnl"` -- P&L $ on the token, unknown last). Display only: the
    rows are the roster's whatever the group. `grouped=False` (a count)
    reads the old way."""
    from services import wallet_quality as wq
    from services import wallet_roster as _wr
    lab = _label(label)
    if not lab:
        return {"rows": [], "total": 0, "label": label,
                "error": f"label must be one of {labels()}"}
    if lab == GOOD and threading.current_thread().name != _WARM_THREAD:
        _warm["read"] = time.time()
    fnd = found if found in FOUND_GROUPS else None
    group = lab == GOOD and (grouped or fnd is not None)
    # A P&L band filters the whole roster read (`PNL_BANDS`), so only a
    # grouped GOOD read takes one; anywhere else it is not applied.
    band = pnl if group and pnl in PNL_KEYS else None
    by_pnl = group and order == PNL_ORDER and fnd == TOP_TRADERS
    order = order if order in MEMBER_ORDERS else "evidence"
    tracked = tracked if tracked in TRACKED else "all"
    good = lab in TIERED
    mine = _tracked_set() if (good or tracked == "no") else None
    if tracked == "no" and mine is None:
        # Read as "nobody tracks anything" this would list tracked wallets
        # under a filter promising none -- a failed read shown as a finding.
        return {"rows": [], "total": None, "label": lab, "chain": chain,
                "tracked": tracked, "tiers": None, "not_tracked": None,
                "error": ("who is tracked could not be read, so the wallets "
                          "not tracked yet cannot be listed")}

    def count(label: str, skip: set | None) -> int:
        w, a = _members_where(label, chain, skip)
        return int(engine.scalar(
            f"SELECT COUNT(*) FROM wallet_verdicts v WHERE {w}",
            tuple(a), default=0) or 0)

    skip = mine if tracked == "no" else None
    where, args = _members_where(lab, chain, skip)
    total = count(lab, skip)
    chains = _chain_counts(lab, skip)
    tiers = not_tracked = None
    if good:
        # Each tier's count, from THIS reader under the SAME chain and
        # Tracked filter as the list: a number that says 41 opens a list of
        # 41. The tiers never overlap and are never summed into one "good".
        tiers = {"good": count(GOOD, skip), "watch": count(WATCH, skip)}
        # "Not tracked yet · N" for THIS tier; None when who is tracked
        # could not be read -- never 0.
        not_tracked = None if mine is None else (
            total if tracked == "no" else count(lab, mine))
    rank = " ".join(f"WHEN '{s}' THEN {i}" for s, i in wq.EVIDENCE_RANK.items())
    ev = f"CASE v.evidence_state {rank} ELSE -1 END"
    by = {"evidence": f"{ev} DESC, v.realised_usd IS NULL, v.realised_usd DESC",
          "worth": "w.worth_usd IS NULL, w.worth_usd DESC",
          "realised": "v.realised_usd IS NULL, v.realised_usd DESC",
          "recent": "w.last_seen IS NULL, w.last_seen DESC"}[order]
    lim = max(1, min(int(limit or 50), 5000))
    off = max(0, int(offset or 0))
    # A good wallet carries when it entered the roster, the roster's quality
    # word and its own reason -- the words the Home-group card printed, not
    # a re-derivation.
    rcols = (", r.entered_at AS good_since, r.reason AS good_why, "
             "r.label AS good_label, r.wallet AS roster_wallet, "
             "r.opened_at AS opened_at"
             + "".join(f", r.{c} AS {c}" for c in _wr.LAPSE_COLS)
             ) if good else ""
    rjoin = (" LEFT JOIN wallet_roster r ON r.chain = v.chain "
             "AND r.wallet = v.wallet") if good else ""
    # Grouped: the whole roster (one row past the cap, to know it was cut),
    # sliced after grouping; otherwise the page itself.
    sql_lim, sql_off = (GROUPED_MAX + 1, 0) if group else (lim, off)
    rows = engine.query(
        f"SELECT v.*, w.worth_usd AS worth_usd, w.worth_kind AS worth_kind, "
        f"w.first_seen AS first_seen, w.last_seen AS last_seen, "
        f"w.discovery_count AS observations, w.tx_count AS tx_count, "
        f"w.first_tx_ts AS first_tx_ts{rcols} "
        f"FROM wallet_verdicts v LEFT JOIN wallets w "
        f"ON w.chain = v.chain AND w.address = v.wallet{rjoin} "
        f"WHERE {where} ORDER BY {by}, v.chain, v.wallet LIMIT ? OFFSET ?",
        tuple(args + [sql_lim, sql_off])) or []
    truncated = None
    if group:
        truncated = len(rows) > GROUPED_MAX
        rows = rows[:GROUPED_MAX]
    try:
        from data import nicknames as _nn
        names = _nn.many([r.get("wallet") for r in rows]) or {}
    except Exception:                                        # noqa: BLE001
        names = {}
    out = []
    for r in rows:
        x = dict(r)
        for k in ("evidence_mark", "quality_version"):
            x.pop(k, None)
        for k in ("characteristics", "concerns"):
            got = engine.decode(x.get(k)) if isinstance(x.get(k), str) else x.get(k)
            x[k] = [str(v) for v in (got or []) if v] if isinstance(got, list) else []
        x["why"] = [w for w in (x.get("why") or "").split("; ") if w]
        x["history_complete"] = bool(x.get("history_complete"))
        x["nickname"] = names.get(x.get("wallet"))
        x["wallet"] = norm_address(x.get("chain") or "", x.get("wallet") or "")
        if good:
            # Whether to offer Track or say "tracked"; None (not False)
            # when the tracking store did not answer.
            x["tracked"] = None if mine is None else x["wallet"] in mine
            # Which tier, and why, on every row: the roster's own reason for
            # a good wallet, the verdict's evidence and realised P&L for one
            # worth watching.
            on_roster = bool(x.pop("roster_wallet", None))
            x["tier"] = "good" if on_roster else "watch"
            x["tier_why"] = ((x.get("good_why") or "on the good-wallet roster")
                             if on_roster else _wr.watch_why(x))
            # A member's warnings (membership is permanent; a verdict under
            # the rule is said beside it, never a removal): the roster's
            # ONE reading of the stored lapse and the 90-day form.
            lapse = {k: x.pop(k, None) for k in _wr.LAPSE_COLS}
            x["good_warnings"] = (_wr.warnings({**lapse, "recent_form":
                                                x.get("recent_form")})
                                  if on_roster else [])
        out.append(x)
    groups = groups_all = groups_error = pnl_counts = None
    if group:
        try:
            fg = found_groups(out)
        except Exception as e:                               # noqa: BLE001
            print("[wallet_overview] found groups failed", type(e).__name__,
                  str(e)[:120])
            fg = None
        if fg is None:
            # Unknown is not "other": the list stays the roster in its own
            # order, ungrouped, and says why; a one-group view lists nothing.
            groups_error = "how each wallet was found could not be read"
            if fnd:
                return {"rows": [], "total": None, "label": lab,
                        "chain": chain, "found": fnd, "groups": None,
                        "error": groups_error}
        else:
            groups_all = {g: 0 for g in FOUND_GROUPS}
            for x in out:
                x.update(fg.get((x.get("chain") or "", x["wallet"])) or {})
                groups_all[x.get("found_group") or OTHER] += 1
            groups = groups_all
            if fnd:
                out = [x for x in out if x.get("found_group") == fnd]
                total = len(out)
    if group:
        # The P&L bands: each counted over the rows every OTHER filter keeps
        # (a band that says 12 opens a list of 12), then the band applied.
        # The section dividers count the band's rows (`groups`); the whole
        # roster's sections stay in `groups_all` for the figures row.
        pnl_counts = {k: 0 for k in PNL_KEYS}
        for x in out:
            pnl_counts[pnl_band(x.get("realised_usd"))] += 1
        if band:
            out = [x for x in out if pnl_band(x.get("realised_usd")) == band]
            total = len(out)
            if groups is not None:
                groups = {g: 0 for g in FOUND_GROUPS}
                for x in out:
                    groups[x.get("found_group") or OTHER] += 1
        if groups is not None:
            if by_pnl:
                # Known P&L first, largest first; unknown last, never $0.
                out.sort(key=lambda x: (_pnl_key(x.get("play")) is None,
                                        -(_pnl_key(x.get("play")) or 0)))
            else:
                # Stable: the SQL order (`order`) holds inside each group.
                out.sort(key=lambda x: FOUND_GROUPS.index(
                    x.get("found_group") or OTHER))
        out = out[off:off + lim]
    win = horizon if horizon in WIN_HORIZONS else None
    record_error = _attach_records(out, win) if win and out else None
    if good:
        source = ("good-wallet roster (wallet_roster)" if lab == GOOD else
                  "worth-watching rule (wallet_roster.watch_sql) over the "
                  "stored verdicts")
        rule_good = ("Good: on the good-wallet roster -- promoted when trader "
                     "quality is CONSISTENT or better, or a PROVEN lifetime, "
                     "or a CONSISTENT lifetime gone quiet or dormant (the "
                     "quiet route), and not marked poor, do not follow or "
                     "not a trader. Membership is permanent: a member whose "
                     "record no longer meets the rule stays, with its "
                     "warning, until it is removed by hand. The count is the "
                     "roster's own, and how a wallet was found never decides "
                     "it.")
        rule_watch = ("Worth watching: MEASURED or better evidence and a "
                      "positive realised P&L, not marked poor, do not follow "
                      "or not a trader, and not good yet. A research list: "
                      "never on Good wallets, never announced.")
        note = {GOOD: rule_good, WATCH: rule_watch}[lab] + (
            " A wallet whose history is not read yet has no verdict, so it "
            "is not here yet: unknown, never not good.")
    else:
        source = "stored quality verdicts (wallet_verdicts)"
        note = ("Wallets whose stored verdict carries "
                f"{lab}: the same rows the overview tile counts. A "
                "wallet with no recorded trade has no verdict yet, and "
                "a characteristic says what a wallet is, never how good "
                "it is.")
    try:
        from services import metric_methods as _mm
        method = _mm.METHODS.get("position_win_rate") or ""
    except Exception:                                        # noqa: BLE001
        method = ""
    return {"rows": out, "total": total, "label": lab, "chain": chain,
            # Rows per chain over the WHOLE list (every chain, the list's
            # other filters): the chain tabs offer only chains with rows.
            "chains": chains,
            "order": PNL_ORDER if by_pnl else order,
            "orders": list(MEMBER_ORDERS), "tracked": tracked,
            "tiers": tiers, "not_tracked": not_tracked,
            "limit": lim, "offset": off,
            "source": source, "note": note,
            # How each wallet was found (display only), counted over the
            # whole roster read; `truncated` when the read hit GROUPED_MAX.
            "grouped": bool(group and groups is not None),
            "found": fnd, "groups": groups,
            "group_order": list(FOUND_GROUPS),
            "group_labels": dict(FOUND_GROUP_LABELS),
            "groups_error": groups_error, "groups_all": groups_all,
            # The P&L band strip: the vocabulary (served, so the page's
            # buttons are the server's), each band's count over the rows the
            # other filters keep, and the band applied (None = every band).
            "pnl": band,
            "pnl_bands": ([{"key": k, "label": lab_, "n": (pnl_counts or {}).get(k)}
                           for k, lab_, _lo, _hi in PNL_BANDS]
                          if group else None),
            "pnl_unknown": (pnl_counts or {}).get(PNL_UNKNOWN) if group else None,
            "truncated": truncated, "grouped_max": GROUPED_MAX if group else None,
            # The win-rate selector's vocabulary, served so the page's
            # buttons are the server's (a test holds its fallback to it).
            "horizon": win, "horizons": list(WIN_HORIZONS),
            "win_rate_min": WIN_RATE_MIN_GRADED,
            "record_method": (
                f"{method} Only positions that CLOSED inside the window; a "
                f"win is realised > 0 on a fully priced completed position. "
                f"Fewer than {WIN_RATE_MIN_GRADED} graded positions is "
                f"insufficient, never a percentage. From the RayTrack ledger "
                f"now; the quality verdict is the stored one.").strip(),
            "record_error": record_error}


#: The Top traders tab's win-rate window (the 2026-10-14 report: "Win rate
#: 30D"), and the most rows it lists.
TOP_TRADERS_HORIZON = "30d"
TOP_TRADERS_MAX = 500


def trader_counts(chain: str | None = None) -> dict:
    """ONE honest line under the Top traders tab: "From the top traders of
    N scanned tokens: X good · Y not good · Z still being checked".

    Over every `wallet_plays` trader row (each walk's pool), judged by the
    ONE verdict view (`wallet_discovery._verdict_states`: on the roster =
    good, a stored verdict off it = not good). A wallet with no verdict is
    never "not good", and each kind of waiting is said as what it is:
    `checking` (in the history-reading line, or read and waiting for its
    verdict), `not_read` (never put in that line -- nothing is checking it),
    `no_verdict` (its read failed, or it read no trades: nothing to judge).
    Stored reads only."""
    from services import wallet_discovery as _wd
    where = "role='trader'" + (" AND chain=?" if chain else "")
    args = (chain,) if chain else ()
    tokens = engine.scalar(
        "SELECT COUNT(*) FROM (SELECT DISTINCT chain, token FROM wallet_plays "
        f"WHERE {where}) t", args, default=0)
    pairs = [(r["chain"], r["wallet"]) for r in engine.query(
        f"SELECT DISTINCT chain, wallet FROM wallet_plays WHERE {where}",
        args) or []]
    history = {(b["chain"], b["wallet"]): b["state"] for b in _wd._pairs_query(
        "SELECT chain, wallet, state FROM wallet_backfills "
        "WHERE (chain, wallet) IN ({marks})", pairs)} if pairs else {}
    trades = {(t["chain"], t["wallet"]): int(t.get("n") or 0)
              for t in _wd._pairs_query(
                  "SELECT chain, wallet, COUNT(*) AS n FROM trades "
                  "WHERE (chain, wallet) IN ({marks}) GROUP BY chain, wallet",
                  pairs)} if pairs else {}
    vs = _wd._verdict_states(pairs, history=history, trades=trades)
    out = {"tokens": int(tokens or 0), "traders": len(pairs), "good": 0,
           "good_under_rule": 0, "not_good": 0, "removed": 0, "checking": 0,
           "not_read": 0, "no_verdict": 0}
    for key in pairs:
        st = (vs.get(key) or {}).get("verdict_state") or _wd.NOT_JUDGED
        hist = history.get(key)
        if st == _wd.GOOD:
            out["good"] += 1
            # Of the good, the members KEPT under the rule (permanent
            # membership), said apart: counted as plain good they read as
            # wallets meeting the rule (the review).
            out["good_under_rule"] += any(
                w.get("kind") == "lapsed"
                for w in (vs.get(key) or {}).get("verdict_warnings") or [])
        elif st == _wd.NOT_GOOD:
            out["not_good"] += 1
        elif st == _wd.REMOVED:
            # The owner's act, said apart: never a "not good" RayTrack
            # reached (the wallet-pages QA, H2).
            out["removed"] += 1
        elif hist == "FAILED" or (hist in ("COMPLETE", "PARTIAL")
                                  and not trades.get(key)):
            out["no_verdict"] += 1
        elif hist in ("COMPLETE", "PARTIAL", "QUEUED", "RUNNING",
                      "RATE_LIMITED"):
            out["checking"] += 1
        else:
            out["not_read"] += 1
    return out


def _attach_full_history(rows: list) -> None:
    """Each listed play from a PARTIAL walk gets that walk's "Read the full
    history" control (`top_traders.full_history_offers`: the cost from the
    play's own compact coverage, the ask's state, the allowance) -- the
    Cali report's item 4 on the Top traders tab. The page's rows only, two
    batched reads; a failure leaves the plays without it, never a guess
    (and never takes the tab down with it)."""
    try:
        walks = {}
        for r in rows:
            p = r.get("play") if isinstance(r, dict) else None
            if p and p.get("walk_complete") is False and p.get("run_id") \
                    and isinstance(p.get("walk_coverage"), dict):
                walks[int(p["run_id"])] = p["walk_coverage"]
        if not walks:
            return
        from services import top_traders as TT
        offers = TT.full_history_offers(walks)
        for r in rows:
            p = r.get("play") if isinstance(r, dict) else None
            if p and p.get("run_id") is not None:
                p["full_history"] = offers.get(int(p["run_id"]))
    except Exception as e:                                   # noqa: BLE001
        print("[wallet_overview] full history", type(e).__name__, str(e)[:120])


# THE DECORATOR IS good_top_traders' (the Cali review, D5): the helper
# above was inserted between it and its function, so the route lost its
# ok:false answer (a 500) and the helper returned a stray dict on error.
@safe({"ok": False, "rows": [], "total": None,
       "reason": "the top traders could not be read"})
def good_top_traders(chain: str | None = None, *,
                     horizon: str = TOP_TRADERS_HORIZON) -> dict:
    """THE TOP TRADERS TAB (the 2026-10-14 report: "in this category, only
    show top trader good wallets, not to scan top traders"): the GOOD
    wallets -- the roster, the one quality rule -- found as a top trader of
    a scanned token, best P&L $ on that token first (`members(GOOD,
    found="top_traders", order="pnl")`, so it can never list a wallet Good
    wallets does not), each with its `play` (token, rank of the walk's
    ranked, total / realised / open bag / return %), the 30D window record
    in the members batch, and `counts` (`trader_counts`). Stored reads and
    the cached ledger batch only; no provider."""
    win = horizon if horizon in WIN_HORIZONS else TOP_TRADERS_HORIZON
    got = members(GOOD, chain, limit=TOP_TRADERS_MAX, order=PNL_ORDER,
                  found=TOP_TRADERS, horizon=win) or {}
    if got.get("error"):
        return {"ok": False, "rows": [], "total": None,
                "reason": got["error"]}
    try:
        counts = trader_counts(chain)
    except Exception as e:                                   # noqa: BLE001
        print("[wallet_overview] trader counts failed", type(e).__name__,
              str(e)[:120])
        counts = None
    _attach_full_history(got.get("rows") or [])
    return {"ok": True, **got, "counts": counts,
            "listed_max": TOP_TRADERS_MAX,
            "note": ("Good wallets (the roster's one quality rule) that a "
                     "scan found among a token's top traders -- the walk's "
                     "pool by P&L $ and by P&L % over a priced-cost floor. "
                     "P&L is on that token: the total the walk ranked by, "
                     "realised and the open bag said apart, unknown kept "
                     "unknown. How a wallet was found never made it good.")}


@safe({"ok": False, "reason": "the wallet overview could not be read"})
def overview(chain: str | None = None) -> dict:
    key = chain or ""
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    total = _registry_total(chain)
    try:
        from services import metric_methods as _mm
        methods = _mm.methods()
        source = _mm.SOURCE
    except Exception:                                        # noqa: BLE001
        methods, source = {}, None
    out = {"ok": True, "chain": chain, "observed": total,
           "evidence": _evidence(chain),
           "characteristics": _characteristics(chain, total),
           "source": source,
           "methods": {k: v for k, v in methods.items()
                       if k.startswith("evidence_") or k in (
                           "characteristics", "evidence_state",
                           "trader_quality", "graded_positions",
                           "data_confidence")},
           "built_at": int(time.time())}
    with _lock:
        _cache[key] = (time.time(), out)
    return out


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _rec_cache.clear()
