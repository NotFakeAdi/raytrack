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
the period's ordering rather than ranked as if they were a full period. The
coverage is the wallet page's own (`observed_from`, `history_complete`), read
for the whole batch at once: without it a tracked wallet was judged from its
first TRADE, and one streamed for thirty days that traded on day four had no
30D here while its own page had one.

THE EVIDENCE GATE. Each row carries `services/wallet_quality`'s verdicts
(evidence state, trader quality, concerns, behaviour, signal quality, data
confidence) as separate fields -- still no combined score. By default the
ordering puts every wallet that has reached `wallet_quality.RANKING_GATE`
above every wallet that has not, and sorts within each group: a wallet with
two trades and +800% cannot outrank one with forty graded positions, on ANY
sort. `evidence_gate=False` gives the raw sort.

Exchanges, routers and machinery are left out of the rows (and counted in
the universe, with the reason on each); they stay in the store.
"""
from __future__ import annotations

import threading
import time

from data import engine
from data.models import norm_address
from services import wallet_ledger as wl
from services import wallet_quality as wq

PERIODS = ("7d", "30d", "60d", "90d", "180d", "1y", "all", "last100")
MIN_TRADES = 3
MAX_CANDIDATES = 200
CACHE_TTL = 600
SORTABLE = ("total_pnl_usd", "realised_usd", "unrealised_usd", "roi_pct",
            "win_rate", "trades", "capital_usd", "volume_usd",
            "open_positions", "graded_sells",
            # Per-position and quality orderings (each one measured fact or
            # one categorical verdict -- never a blend).
            "closed_positions", "position_win_rate", "profit_factor",
            "expectancy_usd", "form_90d_usd", "consistency",
            "signal_quality", "lowest_drawdown")

# The period figures copied onto each row from `wallet_ledger.horizons`.
_POSITION_FIELDS = (
    "closed_positions", "graded_positions", "ungraded_positions",
    "winning_positions", "losing_positions", "position_win_rate",
    "profit_factor", "expectancy_usd", "expectancy_pct", "avg_return_pct",
    "median_return_pct", "max_gain_pct", "max_loss_pct", "max_drawdown_usd",
    "max_drawdown_pct_of_capital", "longest_loss_streak", "avg_hold_seconds",
    "median_hold_seconds", "profitable_tokens", "profitable_tokens_pct",
    "graded_tokens", "pnl_excl_best_usd", "pnl_excl_top3_usd",
    "outlier_share_pct", "realised_positions_usd", "graded_cost_usd")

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
    for the same replay again. One book per wallet now feeds every period,
    and the cache holds them together.

    AND THE BOOKS ARE BATCHED. It called `wl.ledger` per wallet -- five
    reads each, a thousand for two hundred candidates (the N+1 the audit
    found). `wallet_quality.iter_wallets` answers a batch in a handful of
    reads through `wl.ledgers` (the same arithmetic), with the coverage and
    the quality context read per batch the same way.
    """
    now = int(time.time())
    cands, qualified = _candidates(chain)
    capital = {p: _capital(chain, (now - wl.HORIZONS[p]) if wl.HORIZONS.get(p)
                           else None)
               for p in PERIODS if p not in wl.COUNT_WINDOWS}
    by_period: dict[str, list] = {p: [] for p in PERIODS}
    excluded: list = []
    groups: dict = {}
    for c in cands:
        groups.setdefault(c["chain"], {})[
            norm_address(c["chain"], c["wallet"])] = c
    for ch, group in groups.items():
        try:
            for addr, got in wq.iter_wallets(ch, list(group), now=now):
                c = group.get(addr)
                if c is None:
                    continue
                try:
                    _rows_for(c, got, capital, by_period, excluded)
                except Exception:                            # noqa: BLE001
                    continue
        except Exception:                                    # noqa: BLE001
            continue
    return {"periods": by_period, "qualified": qualified,
            "considered": len(cands), "built_at": now,
            "excluded": excluded}


def _rows_for(c: dict, got: dict, capital: dict, by_period: dict,
              excluded: list) -> None:
    book, hz, cov, q = (got["book"], got["horizons"], got["coverage"],
                        got["quality"])
    t = book.get("totals") or {}
    form = q["form_90d"]
    wallet_fields = {
        "observed_from": cov.get("observed_from"),
        "history_complete": bool(cov.get("history_complete")),
        "coverage_mode": cov.get("coverage_mode"),
        "evidence_state": q["evidence_state"],
        "evidence_next": q["why_not"]["evidence"]["next"],
        "evidence_missing": q["why_not"]["evidence"]["missing"],
        "trader_quality": q["trader_quality"],
        "concerns": q["concerns"],
        "characteristics": q["characteristics"],
        "behaviour": q["behaviour"],
        "signal_quality": q["signal_quality"],
        "signal_events": q["signal"].get("events"),
        "data_confidence": q["data_confidence"],
        "ranking_gate_passed": q["ranking_gate_passed"],
        "excluded_from_rankings": q["excluded_from_rankings"],
        "exclusion_reason": q["infrastructure"].get("why"),
        "form_90d": form["state"],
        # Only a MEASURED 90 days is a form; a refused 90D is unknown, never
        # answered from a shorter window.
        "form_90d_usd": form.get("realised_usd"),
        "why_notable": q["why_notable"],
    }
    if q["excluded_from_rankings"]:
        excluded.append({"chain": c["chain"], "wallet": c["wallet"],
                         "kind": q["infrastructure"].get("kind"),
                         "why": q["infrastructure"].get("why")})
    for period in PERIODS:
        h = hz.get(period) or {}
        count = period in wl.COUNT_WINDOWS
        total = h.get("total_pnl_usd")
        if count:
            # A count window has no dated capital query: its capital is what
            # its own graded positions put in, and its return is theirs.
            cap = h.get("graded_cost_usd")
            gain = h.get("realised_positions_usd")
        else:
            cap = capital[period].get((c["chain"], c["wallet"]))
            gain = total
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
            "roi_pct": (round(100.0 * gain / cap, 1)
                        if (gain is not None and cap) else None),
            "win_rate": h.get("win_rate"),
            "graded_sells": h.get("graded_sells") or 0,
            "trades": trades, "buys": h.get("buys") or 0,
            "sells": h.get("sells") or 0,
            "tokens": h.get("tokens"),
            "volume_usd": h.get("volume_usd"),
            "open_positions": t.get("open_positions"),
            "last_ts": c.get("last_ts"),
            # Not derivable from the ledger alone: an "early" entry needs
            # the token's launch time beside each buy. Said, not blank.
            "early_entries": None,
            "early_entries_state": "not_measured",
            **{k: h.get(k) for k in _POSITION_FIELDS},
            **wallet_fields,
        })


def _sort_value(r: dict, order_by: str):
    """The value a row sorts on, or None when it is unknown (sorted last).

    The categorical sorts order by the VERDICT and then by the size of the
    evidence behind it -- a lexicographic order a reader can follow, not a
    blended number.
    """
    if order_by == "consistency":
        if not r.get("trader_quality"):
            return None
        return (wq.QUALITY_RANK.get(r["trader_quality"], 0),
                wq.EVIDENCE_RANK.get(r.get("evidence_state") or "NEW", 0),
                r.get("graded_positions") or 0)
    if order_by == "signal_quality":
        if not r.get("signal_quality"):
            return None
        return (wq.SIGNAL_RANK.get(r["signal_quality"], 0),
                r.get("signal_events") or 0)
    if order_by == "lowest_drawdown":
        d = r.get("max_drawdown_pct_of_capital")
        # Negated so "desc" (best first) puts the SMALLEST drawdown first.
        return None if d is None else -d
    return r.get(order_by)


def top_wallets(*, chain: str | None = None, period: str = "30d",
                min_sample: int = 3, order_by: str = "total_pnl_usd",
                order_dir: str = "desc", limit: int = 50, offset: int = 0,
                measured_only: bool = True, evidence_gate: bool = True,
                include_excluded: bool = False) -> dict:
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
    # Infrastructure is left out, not deleted: the store keeps every row and
    # the universe below counts them with the reason.
    excluded_rows = [r for r in rows if r.get("excluded_from_rankings")]
    if not include_excluded:
        rows = [r for r in rows if not r.get("excluded_from_rankings")]
    insufficient = [r for r in rows if r["state"] == "insufficient"]
    if measured_only:
        rows = [r for r in rows if r["state"] != "insufficient"]
    # Unknown sorts LAST in either direction: an unmeasured value is not the
    # smallest value, and ranking it below a real loss would be a claim.
    known = [r for r in rows if _sort_value(r, order_by) is not None]
    unknown = [r for r in rows if _sort_value(r, order_by) is None]
    known.sort(key=lambda r: _sort_value(r, order_by),
               reverse=(order_dir != "asc"))
    ordered = known + unknown
    if evidence_gate:
        # THE GATE: every wallet past `RANKING_GATE` before any wallet that
        # is not, in either direction. A stable sort, so the order inside
        # each group is the one just computed.
        ordered.sort(key=lambda r: 0 if r.get("ranking_gate_passed") else 1)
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
        "evidence_gate": {
            "applied": bool(evidence_gate), "gate": wq.RANKING_GATE,
            "passed": sum(1 for r in ordered if r.get("ranking_gate_passed")),
            "note": (f"Wallets at evidence {wq.RANKING_GATE} or above are "
                     f"listed first, so a tiny sample cannot outrank a "
                     f"tested one."
                     if evidence_gate else
                     "Raw sort: the evidence gate is off."),
        },
        "vocabulary": {"evidence_states": list(wq.EVIDENCE_STATES),
                       "trader_quality": list(wq.TRADER_QUALITY),
                       "signal_quality": list(wq.SIGNAL_QUALITY),
                       "data_confidence": list(wq.DATA_CONFIDENCE),
                       "concerns": list(wq.CONCERNS),
                       "characteristics": list(wq.CHARACTERISTICS)},
        "universe": {
            "qualified": built["qualified"], "considered": built["considered"],
            "min_trades": MIN_TRADES, "cap": MAX_CANDIDATES,
            "insufficient_period": len(insufficient),
            "excluded_infrastructure": len(excluded_rows),
            "excluded": (built.get("excluded") or [])[:50],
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
