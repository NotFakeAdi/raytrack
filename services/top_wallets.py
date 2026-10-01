"""Top Wallets: wallets with strong OBSERVED performance, per period.

Separate from Rankings, which grade the bot's own alerts ("did the token go
up after we saw this wallet buy"). This page asks what the wallet itself made
or lost, from the RayTrack ledger -- the same `wallet_ledger.ledger` and
`horizons` the wallet page and /walletcheck read, so a wallet's 30D here is
its 30D there. There is no second P&L formula in this file, and no combined
"best wallet" score: each column is one measured fact, sorted on the server
over the WHOLE filtered set, never the visible page.

The universe is stated, not implied. Rebuilding a ledger costs a query per
wallet, so the candidates are the wallets with the most recorded trades (at
least MIN_TRADES, at most MAX_CANDIDATES), and the response says how many
qualified and how many were considered. A wallet outside that set is not
"not a top wallet"; it was not examined.

A period the ledger cannot cover (a wallet seen for eight days has no 30D)
keeps its horizon state -- `insufficient` -- and its figures are excluded from
the period's ordering rather than ranked as if they were a full period.
"""
from __future__ import annotations

import threading
import time

from data import engine
from services import wallet_ledger as wl

PERIODS = ("30d", "60d", "90d", "180d", "1y", "all")
MIN_TRADES = 3
MAX_CANDIDATES = 200
CACHE_TTL = 600
SORTABLE = ("total_pnl_usd", "realised_usd", "unrealised_usd", "roi_pct",
            "win_rate", "trades", "capital_usd", "volume_usd",
            "open_positions", "graded_sells")

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()
#: One build at a time PER CHAIN. The cache lock was taken to read the
#: entry and released before `_build`, so every request arriving during
#: a build started its own -- and `_build` replays a ledger per wallet
#: for two hundred wallets, about a thousand queries. Five concurrent
#: readers of a cold cache were five thousand. Keyed rather than one
#: global lock so a build for one chain does not block a cached read of
#: another.
_builds: dict[str, threading.Lock] = {}
_builds_guard = threading.Lock()


def _build_lock(key: str) -> threading.Lock:
    with _builds_guard:
        return _builds.setdefault(key, threading.Lock())


def _candidates(chain: str | None) -> tuple[list[dict], int]:
    where, args = "", []
    if chain:
        where, args = "WHERE chain=?", [chain]
    rows = engine.query(
        f"SELECT chain, wallet, COUNT(*) AS n, MAX(ts) AS last_ts FROM trades "
        f"{where} GROUP BY chain, wallet HAVING COUNT(*) >= ? "
        f"ORDER BY n DESC LIMIT ?", tuple(args + [MIN_TRADES, MAX_CANDIDATES])) or []
    total = engine.scalar(
        f"SELECT COUNT(*) FROM (SELECT 1 FROM trades {where} GROUP BY chain, "
        f"wallet HAVING COUNT(*) >= ?) q", tuple(args + [MIN_TRADES])) or 0
    return rows, int(total)


def _capital(chain: str | None, cut: int | None) -> dict:
    """Buy capital per wallet in the period, one GROUP BY for all of them."""
    where, args = ["side='buy'", "usd IS NOT NULL"], []
    if chain:
        where.append("chain=?")
        args.append(chain)
    if cut:
        where.append("ts>=?")
        args.append(cut)
    rows = engine.query(
        "SELECT chain, wallet, SUM(usd) AS usd FROM trades WHERE "
        + " AND ".join(where) + " GROUP BY chain, wallet", tuple(args)) or []
    return {(r["chain"], r["wallet"]): float(r["usd"] or 0) for r in rows}


def _build(chain: str | None) -> dict:
    """Every period for every candidate, from ONE ledger per wallet.

    It rebuilt all the ledgers for each period, so switching 30D to 60D paid
    for the same replay again. One book per wallet now feeds all six
    periods, and the cache holds them together.
    """
    now = int(time.time())
    cands, qualified = _candidates(chain)
    capital = {p: _capital(chain, (now - wl.HORIZONS[p]) if wl.HORIZONS.get(p)
                           else None) for p in PERIODS}
    by_period: dict[str, list] = {p: [] for p in PERIODS}
    for c in cands:
        try:
            book = wl.ledger(c["chain"], c["wallet"])
            hz = wl.horizons(book, wanted=PERIODS) or {}
        except Exception:                                    # noqa: BLE001
            continue
        t = book.get("totals") or {}
        for period in PERIODS:
            h = hz.get(period) or {}
            cap = capital[period].get((c["chain"], c["wallet"]))
            total = h.get("total_pnl_usd")
            trades = (h.get("buys") or 0) + (h.get("sells") or 0)
            by_period[period].append({
                "chain": c["chain"], "wallet": c["wallet"],
                "state": h.get("state") or "not_measured",
                "why": h.get("why") or "",
                "days_covered": h.get("days_covered"),
                "realised_usd": h.get("realised_usd"),
                "realised_state": h.get("realised_state"),
                "unrealised_usd": h.get("unrealised_usd"),
                "unrealised_state": h.get("unrealised_state"),
                "total_pnl_usd": total,
                "capital_usd": round(cap, 2) if cap else None,
                "roi_pct": (round(100.0 * total / cap, 1)
                            if (total is not None and cap) else None),
                "win_rate": h.get("win_rate"),
                "graded_sells": h.get("graded_sells") or 0,
                "trades": trades, "buys": h.get("buys") or 0,
                "sells": h.get("sells") or 0,
                "volume_usd": h.get("volume_usd"),
                "open_positions": t.get("open_positions"),
                "last_ts": c.get("last_ts"),
                # Not derivable from the ledger alone: an "early" entry needs
                # the token's launch time beside each buy. Said, not blank.
                "early_entries": None,
                "early_entries_state": "not_measured",
            })
    return {"periods": by_period, "qualified": qualified,
            "considered": len(cands), "built_at": now}


def top_wallets(*, chain: str | None = None, period: str = "30d",
                min_sample: int = 3, order_by: str = "total_pnl_usd",
                order_dir: str = "desc", limit: int = 50, offset: int = 0,
                measured_only: bool = True) -> dict:
    period = period if period in PERIODS else "30d"
    order_by = order_by if order_by in SORTABLE else "total_pnl_usd"
    key = chain or ""
    with _lock:
        hit = _cache.get(key)
    if not hit or time.time() - hit[0] > CACHE_TTL:
        with _build_lock(key):
            # SECOND LOOK, INSIDE THE LOCK. Whoever was ahead of us has
            # finished by now, and the whole point is not to repeat the
            # work they just did.
            with _lock:
                hit = _cache.get(key)
            if not hit or time.time() - hit[0] > CACHE_TTL:
                built = _build(chain)
                with _lock:
                    _cache[key] = (time.time(), built)
            else:
                built = hit[1]
    else:
        built = hit[1]
    rows = [r for r in built["periods"].get(period, [])
            if r["trades"] >= int(min_sample or 0)]
    insufficient = [r for r in rows if r["state"] == "insufficient"]
    if measured_only:
        rows = [r for r in rows if r["state"] != "insufficient"]
    # Unknown sorts LAST in either direction: an unmeasured value is not the
    # smallest value, and ranking it below a real loss would be a claim.
    known = [r for r in rows if r.get(order_by) is not None]
    unknown = [r for r in rows if r.get(order_by) is None]
    known.sort(key=lambda r: r[order_by], reverse=(order_dir != "asc"))
    ordered = known + unknown
    # Over the whole filtered set, not the page: the page is 50 rows of a
    # sort, and a summary of it would describe the sort.
    measured = [r for r in ordered if r.get("total_pnl_usd") is not None]
    summary = {
        "wallets": len(ordered),
        "measured": len(measured),
        "in_profit": sum(1 for r in measured if r["total_pnl_usd"] > 0),
        "in_loss": sum(1 for r in measured if r["total_pnl_usd"] < 0),
        "total_pnl_usd": (round(sum(r["total_pnl_usd"] for r in measured), 2)
                          if measured else None),
        "capital_usd": (round(sum(r["capital_usd"] for r in ordered
                                  if r.get("capital_usd") is not None), 2)
                        or None),
    }
    return {
        "rows": ordered[offset:offset + limit],
        "summary": summary,
        "total": len(ordered), "period": period, "order_by": order_by,
        "order_dir": "asc" if order_dir == "asc" else "desc",
        "sortable": list(SORTABLE), "periods": list(PERIODS),
        "universe": {
            "qualified": built["qualified"], "considered": built["considered"],
            "min_trades": MIN_TRADES, "cap": MAX_CANDIDATES,
            "insufficient_period": len(insufficient),
            "built_at": built["built_at"],
            "note": (f"{built['considered']} of {built['qualified']} wallets with "
                     f"{MIN_TRADES}+ recorded trades examined (the most active "
                     f"first). {len(insufficient)} were seen for less than the "
                     "period and are "
                     + ("left out rather than ranked on a partial period."
                        if measured_only else "shown with their real span.")),
        },
        "early_entries_note": "Early entries are not measured from the ledger "
                              "yet: it needs each token's launch time beside "
                              "each buy.",
    }


def clear_cache() -> None:
    with _lock:
        _cache.clear()
