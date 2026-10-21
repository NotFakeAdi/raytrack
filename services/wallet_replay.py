"""The wallet REPLAY and the FOLLOW SIMULATOR (the next-level brief, owner,
2026-10-21: "WALLET REPLAY: the wallet's buys/sells as markers on the token's
price chart + a FOLLOW SIMULATOR ('if you had copied this wallet with $100
per buy' -> an equity curve)").

One read per wallet card, three parts, every one from the STORE:

    tokens     the wallet's traded tokens, from its recorded trades folded
               by the ledger's one replay (`intel.positions.replay`,
               snapshots=False -- only the running quantities are read, and a
               copy per row cost seconds on a busy wallet, 2026-10-21)
    chart      one token: its STORED candles (`data.candles.series`) over the
               position's window, decided by `token_candles.plan`, with the
               wallet's buys and sells as markers at their own fill prices. A
               window the store has not got is put on the candle worker's
               want-list (`token_candles.read`, need=) and says "fetching" --
               only when it really was queued. No provider is called here.
    sim        the follow simulator: a fixed stake on every PRICED buy at the
               wallet's own fill, selling the same SHARE of the bag the wallet
               sold at its fill, what is still held marked at the newest
               stored price under 24h (the ledger's rule for unrealised). The
               curve marks open bags at the last fill known at each moment.
               Everything it could not follow is COUNTED and said: unpriced
               buys and sells, transfers out, sells with nothing to mirror,
               and tokens still held with no stored price (left out whole,
               with their stake). No fees, no slippage, no delay -- said.

Nothing here runs on the event loop: `submit` runs the build in a small pool
(`WORKERS` threads) and the route waits at most `WAIT_S` before answering
"computing"; every result is cached (`BASE_TTL`, `CHART_TTL`), bounded
(`CACHE_MAX`), and a second request for the same view joins the build in
flight. Every read is indexed and LIMITed (`data.candles.SERIES_MAX`; the
trades read is the ledger's own keyset-paged `load`).
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor

from data.models import norm_address

#: The stake a follower puts on every priced buy unless the page asks for
#: another, and the range a page may ask for.
STAKE_DEFAULT = 100.0
STAKE_MIN, STAKE_MAX = 1.0, 1_000_000.0
#: Tokens in the picker (the most money first); the rest are counted.
TOKENS_SHOWN = 40
#: Candles one chart draws: a stored window is planned at <= 500, and a finer
#: range read for it is bucketed down to this (highs and lows kept).
CHART_CANDLES = 360
#: Markers one chart draws (the largest trades first when there are more).
MARKERS_MAX = 300
#: Points on the equity curve (thinned, the last kept; the figures are
#: computed over every point).
CURVE_MAX = 300
#: Tokens named in the simulator's best / worst list.
BY_TOKEN_SHOWN = 8
#: A wallet's folded trades are re-read after this; a chart whose candles
#: are still being fetched after CHART_FETCHING_TTL, else CHART_TTL.
BASE_TTL = 90
CHART_TTL = 120
CHART_FETCHING_TTL = 15
#: Views kept per cache (each a bounded LRU). A base holds a wallet's whole
#: folded trade list, so only a few are kept.
CACHE_MAX = 32
BASE_MAX = 4
#: Builds at once, and how long a GET waits for one before saying
#: "computing" (the page asks again).
WORKERS = 2
WAIT_S = 4.0
#: A sell that leaves the wallet less than this share of what it held is a
#: full exit (the exit classifier's crumbs rule, `trackprefs.EXIT_DUST`).
EXIT_DUST = 0.001

_LOCK = threading.Lock()
_BASE: "OrderedDict[tuple, tuple]" = OrderedDict()
_VIEW: "OrderedDict[tuple, tuple]" = OrderedDict()
_INFLIGHT: dict = {}
_BASE_LOCKS: dict = {}
_POOL: ThreadPoolExecutor | None = None
_STATE = {"builds": 0, "base_builds": 0, "last_build_s": None,
          "last_error": None}


def _now() -> int:
    return int(time.time())


def reset_for_tests() -> None:
    with _LOCK:
        _BASE.clear()
        _VIEW.clear()
        _INFLIGHT.clear()
        _BASE_LOCKS.clear()


def _pool() -> ThreadPoolExecutor:
    global _POOL
    with _LOCK:
        if _POOL is None:
            _POOL = ThreadPoolExecutor(max_workers=WORKERS,
                                       thread_name_prefix="wallet-replay")
        return _POOL


def _put(cache: OrderedDict, key, value, cap: int,
         ttl: float | None = None) -> None:
    """Bounded LRU; with `ttl`, an entry past twice its life is dropped on
    the next write instead of waiting to be pushed out (a busy wallet's
    folded trades are the largest thing held here)."""
    with _LOCK:
        cache[key] = value
        cache.move_to_end(key)
        if ttl is not None:
            old = time.time() - 2 * ttl
            for k in [k for k, v in cache.items() if v[0] < old]:
                cache.pop(k, None)
        while len(cache) > cap:
            cache.popitem(last=False)


def _get(cache: OrderedDict, key, ttl: float | None = None):
    with _LOCK:
        hit = cache.get(key)
        if not hit:
            return None
        if ttl is not None and time.time() - hit[0] >= ttl:
            return None
        cache.move_to_end(key)
        return hit


def stake_of(stake) -> float:
    """The stake a page asked for, inside the allowed range, to the cent."""
    try:
        s = float(stake)
    except (TypeError, ValueError):
        return STAKE_DEFAULT
    if s != s:                                               # NaN
        return STAKE_DEFAULT
    return round(min(STAKE_MAX, max(STAKE_MIN, s)), 2)


# ------------------------------------------------------------- the base --

def _base(chain: str, addr: str) -> dict:
    """The wallet's trades folded per token by the ledger's one replay
    (snapshots=False), with symbols and the newest stored market reading.
    Cached BASE_TTL per wallet."""
    key = (chain, addr)
    hit = _get(_BASE, key, BASE_TTL)
    if hit:
        return hit[1]
    # One build per wallet at a time: the picker's next token and a stake
    # change asked together must not replay the same trades twice.
    with _LOCK:
        lock = _BASE_LOCKS.setdefault(key, threading.Lock())
    with lock:
        hit = _get(_BASE, key, BASE_TTL)
        if hit:
            return hit[1]
        try:
            return _build_base(chain, addr, key)
        finally:
            with _LOCK:
                if _BASE_LOCKS.get(key) is lock:
                    _BASE_LOCKS.pop(key, None)


def _build_base(chain: str, addr: str, key: tuple) -> dict:
    from intel import positions as P
    from services import wallet_ledger as WL
    got = WL.load(chain, addr)
    trades = got.get("trades") or []
    books: dict = {}
    transfers_read = True
    if trades:
        sent_all = WL.transfers_out(chain, [addr])
        transfers_read = sent_all is not None
        # The ledger's own shaping: a transfer that IS a recorded trade is
        # the trade, and a token never bought makes no position.
        sent = WL._transfer_rows(chain, addr, (sent_all or {}).get(addr) or [],
                                 trades)
        by_token: dict = {}
        for t in trades:
            by_token.setdefault(t["token"], []).append(t)
        for t in sent:
            by_token.setdefault(t["token"], []).append(t)
        for token, rows in by_token.items():
            events = P.replay(rows, chain=chain, wallet=addr, token=token,
                              snapshots=False)
            if events:
                books[token] = {"events": events,
                                "position": events[-1]["position"]}
    tokens = list(books)
    market = WL.market_map(chain, tokens) if tokens else {}
    syms = WL.symbols(chain, tokens) if tokens else {}
    base = {"chain": chain, "wallet": addr, "built_at": _now(),
            "books": books, "market": market or {}, "symbols": syms or {},
            "trades": len(trades), "truncated": bool(got.get("truncated")),
            "truncated_after_ts": got.get("truncated_after_ts"),
            "first_ts": trades[0]["ts"] if trades else None,
            "transfers_read": transfers_read}
    _STATE["base_builds"] += 1
    _put(_BASE, key, (time.time(), base), BASE_MAX, ttl=BASE_TTL)
    return base


def _last_ts(events: list) -> int | None:
    return max((int(e.get("ts") or 0) for e in events), default=0) or None


def _token_row(token: str, b: dict, syms: dict) -> dict:
    p = b["position"]
    backed = bool(p.priced_sells and p.priced_buys)
    return {"token": token, "symbol": syms.get(token),
            "buys": p.buys, "sells": p.sells,
            "priced_buys": p.priced_buys, "priced_sells": p.priced_sells,
            "transfers_out": p.transfers_out,
            "invested_usd": p.invested_usd or None,
            # Realised over a bag whose cost was never known is UNKNOWN
            # (the ledger's rule), never 0.
            "realised_usd": p.realised_usd if backed else None,
            "open": p.is_open,
            "first_ts": p.first_entry_ts, "last_ts": _last_ts(b["events"])}


def tokens_of(base: dict) -> list:
    rows = [_token_row(t, b, base["symbols"]) for t, b in base["books"].items()]
    rows.sort(key=lambda r: (-(r["invested_usd"] or 0), -(r["last_ts"] or 0)))
    return rows


# ------------------------------------------------------------ the chart --

def _bucket(rows: list, cap: int) -> list:
    """At most `cap` candles: consecutive ones merged (first open, highest
    high, lowest low, last close), so a peak is never thinned away."""
    if len(rows) <= cap:
        return [list(r) for r in rows]
    k = -(-len(rows) // cap)
    out = []
    for i in range(0, len(rows), k):
        part = rows[i:i + k]
        out.append([part[0][0], part[0][1], max(r[2] for r in part),
                    min(r[3] for r in part), part[-1][4]])
    return out


def _supply(market: dict, token: str) -> tuple:
    m = market.get(token) or {}
    if m.get("supply_onchain"):
        return float(m["supply_onchain"]), "the token's supply on record"
    if m.get("supply_implied"):
        return (float(m["supply_implied"]),
                "the supply the latest stored reading implies")
    return None, None


def chart(chain: str, addr: str, base: dict, token: str,
          now: int | None = None) -> dict:
    """One token's stored candles over the wallet's window and its trades
    as markers. Store reads only; a window not stored is QUEUED for the
    candle worker and said as fetching (or why not)."""
    from data import candles as DC
    from services import token_candles as TC
    from services import wallet_ledger as WL
    t = int(now or _now())
    b = base["books"].get(token)
    if not b:
        return {"state": "none", "why": "no recorded trade in this token"}
    p, events = b["position"], b["events"]
    market = base["market"]
    facts = {"first_buy_ts": p.first_entry_ts, "open": p.is_open,
             "last_event_ts": _last_ts(events), "last_sell_ts": p.last_exit_ts}
    markers, moves, unpriced = [], [], 0
    for e in events:
        side = e["side"]
        if side == "transfer_out":
            moves.append({"ts": e["ts"], "qty": e["qty"],
                          "internal": bool((e.get("trade") or {}).get("internal"))})
            continue
        tr = e.get("trade") or {}
        price = e.get("price_usd")
        m = WL._trade_market(tr, market)
        before = e.get("qty_before") or 0.0
        share = ((before - e["qty_after"]) / before
                 if side == "sell" and before > 0 else None)
        if price is None:
            unpriced += 1
        markers.append({"ts": e["ts"], "side": side, "qty": e["qty"],
                        "usd": e.get("usd"), "price_usd": price,
                        "mcap_usd": m.get("mcap_usd"), "mcap_kind": m.get("kind"),
                        "mcap_basis": m.get("basis"),
                        "share_sold": (round(min(1.0, share), 4)
                                       if share is not None else None),
                        "tx": tr.get("tx_hash")})
    dropped = 0
    if len(markers) > MARKERS_MAX:
        keep = sorted(markers, key=lambda x: -(x.get("usd") or 0))[:MARKERS_MAX]
        dropped = len(markers) - len(keep)
        markers = sorted(keep, key=lambda x: x["ts"] or 0)

    out = {"token": token, "symbol": base["symbols"].get(token),
           "markers": markers, "moves": moves, "unpriced": unpriced,
           "markers_dropped": dropped,
           "avg_entry_usd": p.avg_entry_usd, "avg_exit_usd": p.avg_exit_usd,
           "open": p.is_open, "candles": [], "tf": None, "window": None,
           "coverage": None}
    sup, sup_basis = _supply(market, token)
    out["supply"], out["supply_basis"] = sup, sup_basis
    mk = market.get(token) or {}
    out["price_now"] = {"usd": mk.get("price_usd"), "at": mk.get("ts"),
                        "usable": bool(mk.get("usable")),
                        "source": mk.get("source")} if mk.get("price_usd") else None
    if not p.first_entry_ts:
        out.update(state="none", why="no buy of this token is recorded, so it "
                                     "has no window to draw")
        return out
    # The ONE reader of a position's candle state: covered at its own
    # resolution -> its timeframe; not covered -> QUEUED (want-list) and
    # "fetching" only when the list took it.
    row = (TC.read(chain, {token: facts}, need={token: True}, now=t) or {}
           ).get(token) or {}
    out["state"], out["why"] = row.get("state") or "none", row.get("why")
    w = TC.window_for(facts, t)
    a, z = w if w else (p.first_entry_ts, t)
    plan = TC.plan(a, z, bool(p.is_open), t)
    lo, hi = TC._span(*plan["req"], t, TC._retention())
    if lo >= hi:
        return out
    out["window"] = [int(lo), int(hi)]
    tf = row.get("tf")
    if tf:
        # The holding window is covered at its own step: the chart is whole.
        # (`read` may still say "fetching" for the opening day's 1h candles
        # the outcome cells want -- that queue is theirs, not this chart's.)
        out.update(coverage="whole", state="ok", why=None)
    else:
        # Not covered at the position's own step: draw what IS stored over
        # part of it (the most of the window, then the finer), said partial.
        st = (DC.states(chain, [token]) or {}).get(norm_address(chain, token))
        best = None
        for r in (st or {}).get("ranges") or []:
            if r.get("tf") not in DC.TF_SEC or r.get("from") is None:
                continue
            ov = min(hi, r["to"]) - max(lo, r["from"])
            if ov <= 0:
                continue
            k = (ov, -DC.TF_SEC[r["tf"]])
            if best is None or k > best[0]:
                best = (k, r["tf"])
        if best:
            tf, out["coverage"] = best[1], "part"
    if not tf:
        return out
    step = DC.TF_SEC[tf]
    # A finer stored range than the plan's step holds more candles than one
    # read draws: the read starts late enough to end at `hi`, and says so.
    start = max(lo, hi - step * DC.SERIES_MAX)
    rows = DC.series(chain, token, tf, start, hi) or []
    out["tf"] = tf
    out["clipped_from"] = int(start) if start > lo else None
    out["candles"] = _bucket(rows, CHART_CANDLES)
    out["candle_step"] = step * (-(-len(rows) // CHART_CANDLES)
                                 if len(rows) > CHART_CANDLES else 1)
    if not rows and out["state"] == "ok":
        out["why"] = out.get("why") or "GeckoTerminal has no candle inside this window"
    return out


# ------------------------------------------------------------ the sim --

def _follow(events: list, stake: float) -> dict:
    """One token, followed: a fixed stake per priced buy at its fill, the
    same share of the bag sold at each priced sell. Returns the steps (one
    per followed event) and the counts of what was not followed."""
    qty = cost = realised = staked = proceeds = 0.0
    last_px = None
    trip_cost = trip_proc = 0.0
    in_trip = False
    trips: list = []
    steps: list = []
    gaps = {"unpriced_buys": 0, "unpriced_sells": 0, "transfers_out": 0,
            "sells_nothing_held": 0}
    buys = sells = 0
    for e in events:
        side, q, usd = e["side"], e.get("qty") or 0.0, e.get("usd")
        px = (usd / q) if (usd is not None and q) else None
        if side == "transfer_out":
            # NOT a sale: the tokens left the wallet unsold, so there is no
            # price to sell the follower's share at. It keeps it; the next
            # sell's share is of the wallet's smaller bag, so the follower
            # still leaves when the wallet does.
            gaps["transfers_out"] += 1
            continue
        if side == "buy":
            if px is None or px <= 0:
                gaps["unpriced_buys"] += 1
                continue
            qty += stake / px
            cost += stake
            staked += stake
            trip_cost += stake
            in_trip = True
            last_px = px
            buys += 1
        elif side == "sell":
            before = e.get("qty_before") or 0.0
            if before <= 0 or qty <= 0:
                gaps["sells_nothing_held"] += 1
                continue
            if px is None or px <= 0:
                gaps["unpriced_sells"] += 1
                continue
            after = e.get("qty_after") or 0.0
            share = 1.0 if after <= before * EXIT_DUST else \
                max(0.0, min(1.0, (before - after) / before))
            out_q, out_cost = qty * share, cost * share
            got = out_q * px
            realised += got - out_cost
            proceeds += got
            trip_proc += got
            qty -= out_q
            cost -= out_cost
            last_px = px
            sells += 1
            if share >= 1.0:
                qty = cost = 0.0
                if in_trip:
                    trips.append(trip_proc - trip_cost)
                trip_cost = trip_proc = 0.0
                in_trip = False
        else:
            continue
        steps.append((int(e.get("ts") or 0), realised, qty, cost, last_px, staked))
    return {"steps": steps, "qty": qty, "cost": cost, "realised": realised,
            "staked": staked, "proceeds": proceeds, "trips": trips,
            "open_trip": in_trip and qty > 0, "buys": buys, "sells": sells,
            "gaps": gaps, "last_px": last_px}


def _age_words(sec: int | None) -> str:
    if sec is None:
        return "no stored price"
    if sec < 2 * 86400:
        return f"newest stored price {max(1, sec // 3600)}h old"
    return f"newest stored price {sec // 86400}d old"


def _thin(points: list, cap: int) -> list:
    if len(points) <= cap:
        return points
    k = len(points) // cap + 1
    return points[::k] + ([points[-1]] if (len(points) - 1) % k else [])


def simulate(base: dict, stake: float, now: int | None = None) -> dict:
    """The follow simulator over every token the wallet traded."""
    from services import wallet_ledger as WL
    t = int(now or _now())
    stake = stake_of(stake)
    market, syms = base["market"], base["symbols"]
    gaps = {"unpriced_buys": 0, "unpriced_sells": 0, "transfers_out": 0,
            "sells_nothing_held": 0}
    left_out, never_entered, included = [], 0, {}
    for token, b in base["books"].items():
        f = _follow(b["events"], stake)
        for k in gaps:
            gaps[k] += f["gaps"][k]
        if not f["buys"]:
            never_entered += 1
            continue
        mark = None
        if f["qty"] > 0:
            m = market.get(token) or {}
            if m.get("usable") and m.get("price_usd"):
                mark = float(m["price_usd"])
            else:
                left_out.append({"token": token, "symbol": syms.get(token),
                                 "staked": f["staked"], "buys": f["buys"],
                                 "why": ("still held in the simulation; "
                                         + _age_words(m.get("age")))})
                continue
        f["mark"] = mark
        included[token] = f
    if not included:
        return {"ok": True, "stake": stake, "state": "none",
                "why": ("no token could be followed: "
                        + ("no buy carried a price" if not left_out else
                           "every token is still held with no stored price "
                           "under 24h")),
                "left_out": left_out, "gaps": gaps,
                "never_entered": never_entered, "curve": [],
                "lines": _lines(stake, gaps, left_out, never_entered, base)}

    # The curve: every followed event of every token in time order; open
    # bags marked at the last fill known for that token at that moment.
    timeline = sorted(((s[0], tok, i) for tok, f in included.items()
                       for i, s in enumerate(f["steps"])), key=lambda x: x[:2])
    contrib: dict = {tok: 0.0 for tok in included}
    staked_by: dict = {tok: 0.0 for tok in included}
    pnl = 0.0
    points = []
    for ts, tok, i in timeline:
        _, real, q, c, px, st = included[tok]["steps"][i]
        val = real + ((q * px - c) if (q > 0 and px) else 0.0)
        pnl += val - contrib[tok]
        contrib[tok] = val
        staked_by[tok] = st
        points.append({"ts": ts, "pnl": round(pnl, 2),
                       "staked": round(sum(staked_by.values()), 2)})
    final = {}
    for tok, f in included.items():
        final[tok] = f["realised"] + ((f["qty"] * f["mark"] - f["cost"])
                                      if f["qty"] > 0 and f["mark"] else 0.0)
    pnl_final = sum(final.values())
    staked = sum(f["staked"] for f in included.values())
    points.append({"ts": t, "pnl": round(pnl_final, 2), "staked": round(staked, 2),
                   "mark": True})
    peak, dd = 0.0, 0.0
    for p in points:
        peak = max(peak, p["pnl"])
        dd = max(dd, peak - p["pnl"])
    trips = [x for f in included.values() for x in f["trips"]]
    wins = sum(1 for x in trips if x > 0)
    open_marked = sum(1 for f in included.values() if f["qty"] > 0)
    by_token = sorted(
        ({"token": tok, "symbol": syms.get(tok), "staked": round(f["staked"], 2),
          "pnl": round(final[tok], 2),
          "return_pct": (100.0 * final[tok] / f["staked"]) if f["staked"] else None,
          "open": f["qty"] > 0} for tok, f in included.items()),
        key=lambda r: -r["pnl"])
    shown = (by_token if len(by_token) <= BY_TOKEN_SHOWN else
             by_token[:BY_TOKEN_SHOWN // 2] + by_token[-(BY_TOKEN_SHOWN // 2):])
    return {
        "ok": True, "state": "ok", "stake": stake,
        "staked_usd": round(staked, 2), "pnl_usd": round(pnl_final, 2),
        "value_usd": round(staked + pnl_final, 2),
        "return_pct": (100.0 * pnl_final / staked) if staked else None,
        "buys_followed": sum(f["buys"] for f in included.values()),
        "sells_followed": sum(f["sells"] for f in included.values()),
        "tokens_followed": len(included),
        "closed": len(trips), "wins": wins,
        # Over the follower's completed round trips only; none -> unknown.
        "win_rate": (100.0 * wins / len(trips)) if trips else None,
        "open_marked": open_marked,
        "max_drawdown_usd": round(dd, 2),
        "max_drawdown_pct": (100.0 * dd / staked) if staked else None,
        "curve": _thin(points, CURVE_MAX), "points": len(points),
        "by_token": shown, "by_token_total": len(by_token),
        "left_out": left_out, "gaps": gaps, "never_entered": never_entered,
        "lines": _lines(stake, gaps, left_out, never_entered, base),
        "price_usable_h": WL.PRICE_USABLE // 3600,
    }


def _n(k: int, one: str, many: str | None = None) -> str:
    return f"{k:,} {one if k == 1 else (many or one + 's')}"


def _lines(stake: float, gaps: dict, left_out: list, never_entered: int,
           base: dict) -> dict:
    """What the simulation IS and what it left out, in words -- one place,
    so the page never invents a caveat or drops one."""
    s = f"${stake:,.0f}" if stake >= 1 and stake == int(stake) else f"${stake:,.2f}"
    basis = (f"{s} on every priced buy at the wallet's own fill, the same share "
             f"of the bag sold at each priced sell; what is still held is marked "
             f"at the newest stored price (under 24h). No fees, slippage or "
             f"delay are modelled.")
    out = []
    if gaps["unpriced_buys"]:
        out.append(f"{_n(gaps['unpriced_buys'], 'unpriced buy')} not copied")
    if gaps["unpriced_sells"]:
        out.append(f"{_n(gaps['unpriced_sells'], 'unpriced sell')} not followed "
                   f"(that share stayed in the bag)")
    if gaps["transfers_out"]:
        out.append(f"{_n(gaps['transfers_out'], 'transfer out')} not followed "
                   f"(tokens sent, not sold)")
    if gaps["sells_nothing_held"]:
        out.append(f"{_n(gaps['sells_nothing_held'], 'sell')} with nothing to "
                   f"mirror (no priced buy before it)")
    if left_out:
        st = sum(x["staked"] for x in left_out)
        out.append(f"{_n(len(left_out), 'token')} left out whole "
                   f"(${st:,.0f} staked): still held, no stored price under 24h")
    if never_entered:
        out.append(f"{_n(never_entered, 'token')} never entered (no priced buy)")
    if not base.get("transfers_read", True):
        out.append("transfers out could not be read, so none were weighed")
    hist = (f"Over the {base['trades']:,} trades RayTrack recorded"
            + (" (the newest past the read limit are not in it)"
               if base.get("truncated") else "") + ".")
    return {"basis": basis, "left_out": out, "history": hist}


# ------------------------------------------------------------- the view --

def build(chain: str, wallet: str, token: str | None = None,
          stake=STAKE_DEFAULT, now: int | None = None) -> dict:
    """The card's whole answer: the picker, one token's chart and the
    simulator at `stake`. Runs in the pool, never on the loop."""
    t0 = time.time()
    addr = norm_address(chain, wallet)
    stake = stake_of(stake)
    try:
        base = _base(chain, addr)
        rows = tokens_of(base)
        if not rows:
            out = {"ok": True, "state": "ready", "chain": chain, "wallet": addr,
                   "built_at": base["built_at"], "tokens": [], "tokens_total": 0,
                   "token": None, "chart": None, "sim": None,
                   "why": "no recorded trade for this wallet"}
            return out
        pick = token if token and token in base["books"] else rows[0]["token"]
        ckey = (chain, addr, pick)
        hit = _get(_VIEW, ckey)
        ch = None
        if hit:
            ttl = (CHART_FETCHING_TTL if hit[1].get("state") in (
                "fetching", "queue_full") or hit[1].get("coverage") != "whole"
                else CHART_TTL)
            if time.time() - hit[0] < ttl and hit[1].get("_base") == base["built_at"]:
                ch = hit[1]
        if ch is None:
            ch = chart(chain, addr, base, pick, now=now)
            ch["_base"] = base["built_at"]
            _put(_VIEW, ckey, (time.time(), ch), CACHE_MAX)
        skey = (chain, addr, "sim", stake)
        hit = _get(_VIEW, skey)
        if hit and hit[1].get("_base") == base["built_at"]:
            sim = hit[1]
        else:
            sim = simulate(base, stake, now=now)
            sim["_base"] = base["built_at"]
            _put(_VIEW, skey, (time.time(), sim), CACHE_MAX)
        _STATE["builds"] += 1
        return {"ok": True, "state": "ready", "chain": chain, "wallet": addr,
                "built_at": base["built_at"], "cache_ttl_s": BASE_TTL,
                "tokens": rows[:TOKENS_SHOWN], "tokens_total": len(rows),
                "token": pick,
                "chart": {k: v for k, v in ch.items() if not k.startswith("_")},
                "sim": {k: v for k, v in sim.items() if not k.startswith("_")}}
    except Exception as e:                                   # noqa: BLE001
        _STATE["last_error"] = type(e).__name__
        print("[wallet replay]", type(e).__name__, str(e)[:160])
        return {"ok": False, "state": "failed", "chain": chain, "wallet": addr,
                "reason": f"the replay could not be built ({type(e).__name__})"}
    finally:
        _STATE["last_build_s"] = round(time.time() - t0, 3)


def submit(chain: str, wallet: str, token: str | None = None,
           stake=STAKE_DEFAULT) -> Future:
    """The build for this view in the pool; a second ask for the same view
    while it runs joins it."""
    key = (chain, norm_address(chain, wallet), token or "", stake_of(stake))
    with _LOCK:
        fut = _INFLIGHT.get(key)
        if fut is not None and not fut.done():
            return fut
    fut = _pool().submit(build, chain, wallet, token, stake)
    with _LOCK:
        _INFLIGHT[key] = fut
        for k in [k for k, f in _INFLIGHT.items() if f.done() and k != key]:
            _INFLIGHT.pop(k, None)
    return fut


def computing(chain: str, wallet: str) -> dict:
    return {"ok": True, "state": "computing", "chain": chain,
            "wallet": norm_address(chain, wallet), "retry_s": 2,
            "why": "replaying this wallet's recorded trades in the background"}


def health() -> dict:
    """Counts only (for a /health line if one is ever wanted)."""
    with _LOCK:
        return {**_STATE, "bases": len(_BASE), "views": len(_VIEW),
                "inflight": sum(1 for f in _INFLIGHT.values() if not f.done())}
