"""What happened after each alert.

The one capability Phase 1 found the bot could not have at any price: the
legacy store deletes alerts after seven days and the follow-up worker re-prices
an alerted token once and then throws the answer away. So "which signal
performs best" has never been answerable, and no amount of querying the old
tables can make it answerable retroactively.

This measures each alert at 5m, 15m, 30m, 1h, 6h and 24h, using the price index
the cards already read, and stores the reading against the trigger captured at
alert time.

Three rules it will not break.

**Only alerts with a baseline are scheduled.** repo.record_alert writes the
horizon rows only when a trigger price or market cap was actually read. An
alert measured against a baseline nobody captured is a percentage invented from
two unknowns.

**An unreadable measurement is stored as unreadable, not as zero.** A token
whose pool has gone, or an index that refused, produces status='unreadable'
with NULL numbers. Averaging those in as flat would make a rug look like a
sideways call, and make a dead index look like a bad signal.

**The extremes are extremes OF WHAT WAS SAMPLED.** ATH and max drawdown here
come from six readings, not from a continuous feed. Anything reporting them has
to say so; they are honest as "the highest we saw" and dishonest as "the high".
"""
from __future__ import annotations


from . import repo

# How many due horizons one pass will measure. The worker this runs inside also
# sends follow-ups and expires watches, and a backlog must not hold that up --
# a horizon measured a minute late is fine, and `measured_at` records when it
# actually happened so nobody has to assume it was on time.
BATCH = 12


async def measure_due(client, market_for, limit: int = BATCH) -> dict:
    """Read the market for every alert horizon that has come due.

    `market_for` is passed in rather than imported, so this module never
    reaches into audit/ and the caller keeps control of which index chain is
    used -- the full DexScreener -> Jupiter -> GeckoTerminal fallback, never
    the DexScreener-only shortcut, because this runs on tokens the bot has
    already alerted on and being refused is not the same as the token being
    gone.
    """
    due = repo.due_performance(limit=limit)
    if not due:
        return {"due": 0, "measured": 0, "unreadable": 0}

    # One market read per TOKEN, not per horizon. Several horizons of the same
    # alert routinely come due together after a restart, and so do different
    # alerts on the same token -- reading the index once for each would be the
    # duplicate-call pattern this phase exists to remove.
    tokens = {(r["chain"], r["token"]) for r in due}
    prices: dict = {}
    for chain, token in tokens:
        try:
            # `market_for` records the call against whichever index
            # answered. Recording it again here as "dexscreener" counted
            # every read twice and credited the wrong provider.
            m = await market_for(client, token) or {}
            prices[(chain, token)] = m
        except Exception:                                    # noqa: BLE001
            prices[(chain, token)] = {}

    out = {"due": len(due), "measured": 0, "unreadable": 0}
    for row in due:
        m = prices.get((row["chain"], row["token"])) or {}
        price = m.get("priceUsd")
        mcap = m.get("marketCap")
        repo.record_performance(
            row["alert_id"], row["horizon"],
            price_usd=price, mcap_usd=mcap,
            liquidity_usd=m.get("liquidityUsd"),
            trigger_price=row.get("trigger_price"),
            trigger_mcap=row.get("trigger_mcap"),
            # The trigger cap is held to the alert's own buy: a cap that
            # could not hold it is a misread baseline (`bad_baseline`),
            # never a multiple ($Dacity, owner 2026-10-21).
            buy_usd=row.get("buy_usd"))
        if price is None and mcap is None:
            out["unreadable"] += 1
        else:
            out["measured"] += 1
            # `measure` SAYS WHICH NUMBER THIS IS, and it was the one
            # snapshot writer not saying. `schema.py` records why that
            # matters: three writers fall back to FDV when the index
            # reports no market cap and every one of them threw away
            # which it had written, so a token with most of its supply
            # locked was shown an FDV under the heading "Current MC".
            #
            # This writer never takes that fallback -- `mcap` above is
            # `marketCap` and nothing else -- so the label is simply the
            # truth about it, and stating it is what stops a later reader
            # having to guess. It deliberately does NOT switch to
            # `repo.cap_of` like the other two: that would start storing
            # FDVs here, and `record_performance` above compares this
            # figure against `trigger_mcap` to produce a percentage, so
            # changing what it holds would change every measured return.
            repo.snapshot_token(row["chain"], row["token"], price_usd=price,
                                mcap_usd=mcap,
                                liquidity_usd=m.get("liquidityUsd"),
                                source="alert_performance",
                                measure="market_cap" if mcap is not None
                                else None)
    return out


def report(horizon: str = "24h") -> list[dict]:
    """Signal performance at one horizon, measured rows only."""
    rows = repo.signal_performance(horizon=horizon)
    for r in rows:
        n = int(r.get("measured") or 0)
        w = int(r.get("winners") or 0)
        r["win_rate"] = round(100 * w / n, 1) if n else None
        if r.get("avg_pct") is not None:
            r["avg_pct"] = round(float(r["avg_pct"]), 1)
    return rows


def summary() -> dict:
    """Everything a dashboard needs about grading, in one call.

    `pending` is reported because it is the honest denominator: a horizon that
    has not come due yet is not a missing measurement, and a reader comparing
    signals needs to know how much of the picture has arrived.
    """
    from . import engine
    return {
        "by_horizon": {h: report(h) for h, _ in repo.HORIZONS},
        "pending": engine.scalar(
            "SELECT COUNT(*) AS n FROM alert_performance WHERE status='pending'",
            default=0),
        "measured": engine.scalar(
            "SELECT COUNT(*) AS n FROM alert_performance WHERE "
            + repo.measured_sql(),
            default=0),
        "unreadable": engine.scalar(
            "SELECT COUNT(*) AS n FROM alert_performance WHERE status='unreadable'",
            default=0),
        # Read, but against a trigger cap that could not hold the alert's
        # buy ($Dacity, 2026-10-21): no multiple. Counted apart so the
        # denominator still adds up.
        "bad_baseline": engine.scalar(
            "SELECT COUNT(*) AS n FROM alert_performance "
            "WHERE status='bad_baseline'", default=0),
    }
