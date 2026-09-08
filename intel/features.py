"""Measurable facts about a wallet. No opinions, no scores, no thresholds.

The split between this module and `scores.py` is deliberate and load-bearing.
Here: countable things, each of which is either measured or `None`. There:
judgements built from them. Mixing the two is how "this wallet made 400
transactions" silently becomes "this wallet is a bot" with no place left to
disagree, and no way to show a reader the arithmetic.

Everything returns `None` rather than `0` where it was not measured. A wallet
with no trades has `win_rate = None`, not `0.0` -- one is "we have nothing to
judge", the other is "it loses every time", and only one of them is true.

`coverage` is attached to every group. A feature set built from eleven trades
is not the same object as one built from eleven hundred, and `scores.py`
refuses to grade the first.
"""
from __future__ import annotations

import statistics
from collections import Counter

DAY = 86400


def _median(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return (sum(xs) / len(xs)) if xs else None


def _pct(part, whole):
    return (100.0 * part / whole) if whole else None


# ------------------------------------------------------------- activity ---

def activity(timestamps: list[int], *, now: int) -> dict:
    """When the wallet has been active, from transaction timestamps alone.

    `now` is passed in rather than read from the clock so the output is
    reproducible: a feature set that changes between two runs over the same
    data cannot be tested, and cannot be compared with one computed yesterday.
    """
    ts = sorted(t for t in (timestamps or []) if t)
    if not ts:
        return {"tx_count": 0, "first_seen": None, "last_seen": None,
                "active_days": None, "tx_7d": None, "tx_30d": None,
                "tx_90d": None, "avg_per_active_day": None,
                "median_gap_seconds": None, "coverage": "none"}

    gaps = [b - a for a, b in zip(ts, ts[1:])] if len(ts) > 1 else []
    days = {t // DAY for t in ts}
    span_days = max(1, (ts[-1] - ts[0]) // DAY)

    return {
        "tx_count": len(ts),
        "first_seen": ts[0],
        "last_seen": ts[-1],
        "active_days": len(days),
        "span_days": span_days,
        "tx_7d": sum(1 for t in ts if t >= now - 7 * DAY),
        "tx_30d": sum(1 for t in ts if t >= now - 30 * DAY),
        "tx_90d": sum(1 for t in ts if t >= now - 90 * DAY),
        "avg_per_active_day": len(ts) / len(days) if days else None,
        # The median, not the mean. One dormant year between two busy weeks
        # drags a mean gap to something no transaction ever waited, and the
        # regularity tests downstream would read that as machine-like.
        "median_gap_seconds": _median(gaps),
        "mean_gap_seconds": _mean(gaps),
        # A wallet seen once has a first and last transaction and no rhythm at
        # all. Said out loud so scores.py can decline rather than divide.
        "coverage": ("none" if len(ts) < 2 else
                     "thin" if len(ts) < 20 else "ok"),
    }


# -------------------------------------------------------------- trading ---

def trading(trades: list, positions: list | None = None) -> dict:
    """What the wallet actually did, and how it went.

    Win rate counts CLOSED, PRICED positions only. An open position has not
    won or lost yet, and an unpriced one cannot be scored -- counting either as
    a loss is how a patient holder is graded as a bad trader.
    """
    trades = trades or []
    if not trades:
        return {"trade_count": 0, "buys": 0, "sells": 0, "unique_tokens": 0,
                "unique_venues": 0, "win_rate": None, "wins": 0, "losses": 0,
                "realised_usd": None, "median_trade_usd": None,
                "median_hold_seconds": None, "coverage": "none"}

    buys = [t for t in trades if _g(t, "side") == "buy"]
    sells = [t for t in trades if _g(t, "side") == "sell"]
    sizes = [_f(_g(t, "usd")) for t in trades if _g(t, "usd") is not None]
    venues = {_g(t, "venue") for t in trades if _g(t, "venue")}
    tokens = {_g(t, "token") for t in trades if _g(t, "token")}

    wins = losses = 0
    realised = 0.0
    graded = 0
    holds = []
    for p in positions or []:
        if p.is_open or not p.priced_sells or not p.priced_buys:
            continue
        graded += 1
        realised += p.realised_usd
        if p.realised_usd > 0:
            wins += 1
        elif p.realised_usd < 0:
            losses += 1
        if p.holding_seconds is not None:
            holds.append(p.holding_seconds)

    return {
        "trade_count": len(trades),
        "buys": len(buys),
        "sells": len(sells),
        "unique_tokens": len(tokens),
        "unique_venues": len(venues),
        "graded_positions": graded,
        "wins": wins,
        "losses": losses,
        # None until something has actually been closed and priced.
        "win_rate": _pct(wins, graded) if graded else None,
        "realised_usd": realised if graded else None,
        "median_trade_usd": _median(sizes),
        "median_hold_seconds": _median(holds),
        # Priced share of the trades, so a downstream reader knows how much of
        # the money side is real rather than absent.
        "priced_share": _pct(len(sizes), len(trades)),
        "coverage": ("none" if graded == 0 else
                     "thin" if graded < 5 else "ok"),
    }


# ---------------------------------------------------------------- entry ---

def entry(entries: list[dict]) -> dict:
    """How early this wallet tends to be.

    `entries` are per-token rows the caller assembles, each optionally
    carrying: `token_first_ts` (when the token started trading), `entry_ts`,
    `entry_mcap`, `holder_rank_pct`.

    Every rate is computed over the entries that HAVE the field it needs, and
    each reports its own denominator. A token with no known launch time cannot
    say whether an entry was early, and excluding it silently would let three
    measurable entries speak for thirty.
    """
    rows = entries or []
    if not rows:
        return {"samples": 0, "early_rate": None, "first_10m_rate": None,
                "launch_participation": None, "median_entry_mcap": None,
                "coverage": "none"}

    timed = [r for r in rows if r.get("token_first_ts") and r.get("entry_ts")]
    within_10m = sum(1 for r in timed
                     if 0 <= r["entry_ts"] - r["token_first_ts"] <= 600)
    within_1h = sum(1 for r in timed
                    if 0 <= r["entry_ts"] - r["token_first_ts"] <= 3600)
    ranked = [r for r in rows if r.get("holder_rank_pct") is not None]
    top5 = sum(1 for r in ranked if r["holder_rank_pct"] <= 5)
    mcaps = [r.get("entry_mcap") for r in rows if r.get("entry_mcap")]

    return {
        "samples": len(rows),
        "timed_samples": len(timed),
        "first_10m_rate": _pct(within_10m, len(timed)) if timed else None,
        "launch_participation": _pct(within_1h, len(timed)) if timed else None,
        "ranked_samples": len(ranked),
        # "First 5%" means among the earliest 5% of holders, which is a rank
        # and not a time -- a different question from the two above, and kept
        # separate because a token can be entered early in one sense and late
        # in the other.
        "first_5pct_rate": _pct(top5, len(ranked)) if ranked else None,
        "early_rate": _pct(within_10m, len(timed)) if timed else None,
        "median_entry_mcap": _median(mcaps),
        "coverage": ("none" if not timed else
                     "thin" if len(timed) < 5 else "ok"),
    }


# ----------------------------------------------------------------- exit ---

def exit_quality(positions: list) -> dict:
    """How the wallet gets out.

    Average return and average loss are kept apart on purpose: a wallet that
    takes small profits and rides losses to zero has a fine-looking mean and a
    terrible strategy, and one number would hide it.
    """
    closed = [p for p in (positions or [])
              if not p.is_open and p.priced_sells and p.priced_buys
              and p.invested_usd > 0]
    if not closed:
        return {"closed": 0, "avg_return_pct": None, "avg_loss_pct": None,
                "partial_exit_rate": None, "coverage": "none"}

    returns = [100.0 * p.realised_usd / p.invested_usd for p in closed]
    gains = [r for r in returns if r > 0]
    drops = [r for r in returns if r < 0]
    partial = sum(1 for p in (positions or []) if p.sells > 1)
    withsells = sum(1 for p in (positions or []) if p.sells)

    return {
        "closed": len(closed),
        "avg_return_pct": _mean(gains),
        "avg_loss_pct": _mean(drops),
        "median_return_pct": _median(returns),
        "best_pct": max(returns) if returns else None,
        "worst_pct": min(returns) if returns else None,
        # Scaling out rather than dumping is a style, not a virtue -- reported
        # as a rate and left for a reader to interpret.
        "partial_exit_rate": _pct(partial, withsells) if withsells else None,
        "coverage": "thin" if len(closed) < 5 else "ok",
    }


# ----------------------------------------------------------- automation ---

def automation(txs: list[dict], *, now: int) -> dict:
    """Signals that a wallet is executed by software rather than by a person.

    Every one of these is a MEASUREMENT, not a verdict, and the distinction is
    the point: high activity alone is not automation. A busy trader and a bot
    both make four hundred transactions a week, and what separates them is
    regularity, repetition and whether they ever sleep.

    `txs` rows may carry: ts, to (contract), method (selector), block,
    gas_price, calldata_len.
    """
    rows = [t for t in (txs or []) if t.get("ts")]
    if len(rows) < 2:
        return {"samples": len(rows), "regularity": None,
                "repeat_contract_rate": None, "same_block_rate": None,
                "calldata_similarity": None, "active_hours": None,
                "round_the_clock": None, "gas_uniformity": None,
                "coverage": "none"}

    ts = sorted(t["ts"] for t in rows)
    gaps = [b - a for a, b in zip(ts, ts[1:])]

    # Regularity: how tightly the gaps cluster. A human's gaps are wildly
    # uneven; a scheduled job's are nearly identical. Expressed as 1 - the
    # coefficient of variation, clamped, so 1.0 is metronomic and 0.0 is not.
    reg = None
    if len(gaps) >= 3:
        m = _mean(gaps)
        if m and m > 0:
            sd = statistics.pstdev(gaps)
            reg = max(0.0, min(1.0, 1.0 - (sd / m)))

    contracts = Counter(t.get("to") for t in rows if t.get("to"))
    methods = Counter(t.get("method") for t in rows if t.get("method"))
    blocks = Counter(t.get("block") for t in rows if t.get("block") is not None)
    gas = [t.get("gas_price") for t in rows if t.get("gas_price")]
    lens = [t.get("calldata_len") for t in rows if t.get("calldata_len")]

    hours = {(t["ts"] % DAY) // 3600 for t in rows}
    gas_uniform = None
    if len(gas) >= 3:
        gm = _mean(gas)
        if gm and gm > 0:
            gas_uniform = max(0.0, min(1.0, 1.0 - statistics.pstdev(gas) / gm))

    return {
        "samples": len(rows),
        "regularity": reg,
        # One contract taking most of the traffic is a strong tell; a person
        # touching thirty is not.
        "repeat_contract_rate": (_pct(contracts.most_common(1)[0][1], len(rows))
                                 if contracts else None),
        "contract_diversity": len(contracts) or None,
        "repeat_method_rate": (_pct(methods.most_common(1)[0][1], len(rows))
                               if methods else None),
        # Several transactions in one block is bundling or racing; both are
        # machine behaviour, neither is a person.
        "same_block_rate": (_pct(sum(c for c in blocks.values() if c > 1),
                                 len(rows)) if blocks else None),
        "calldata_similarity": (_pct(Counter(lens).most_common(1)[0][1],
                                     len(lens)) if lens else None),
        "active_hours": len(hours),
        # A person sleeps. Activity in 20+ hours of the day, sustained, is the
        # single least ambiguous signal here.
        "round_the_clock": (len(hours) >= 20) if len(rows) >= 50 else None,
        "gas_uniformity": gas_uniform,
        "coverage": ("thin" if len(rows) < 30 else "ok"),
    }


def _g(t, name):
    return t.get(name) if isinstance(t, dict) else getattr(t, name, None)


def _f(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None
