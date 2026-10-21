"""New activity updates what it touches. Nothing recomputes a wallet's history.

The naive version of this engine rebuilds a wallet's whole profile whenever a
transaction arrives. It is correct, it is simple, and it does not survive
contact with a token going vertical: fifty buys a minute, each triggering a
full recomputation over every trade the wallet has ever made, inside the same
worker that has to answer a webhook in seconds.

So the work is split by what actually changed:

    a new trade      -> that ONE position, and the counters
    a new transfer   -> the funding edge, if it is one
    scores           -> only when enough has changed to move them

The last is the important economy. Scores are computed from features that are
computed from every trade, so they are the expensive part -- and they are also
the part that does not move when one trade in four hundred arrives. `dirty()`
decides, and it errs toward recomputing: a stale score is worse than a wasted
cycle.

Cursors live in `intel_cursors` so a restart resumes rather than restarts.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe

from . import positions, prices, profile

# Recompute a wallet's scores after this many new trades, or when this long has
# passed since the last computation. Neither alone is enough: a busy wallet
# needs the count and a quiet one needs the clock, or its profile silently ages
# out of relevance while looking current.
SCORE_EVERY_TRADES = 10
SCORE_EVERY_SECONDS = 6 * 3600


@safe()
def cursor(chain: str, wallet: str, job: str) -> dict:
    row = engine.one(
        "SELECT cursor_ts, cursor_id, updated_at FROM intel_cursors "
        "WHERE chain=? AND wallet=? AND job=?", (chain, wallet, job))
    return dict(row) if row else {"cursor_ts": 0, "cursor_id": None,
                                  "updated_at": 0}


@safe()
def advance(chain: str, wallet: str, job: str, ts: int,
            marker: str | None = None) -> None:
    engine.execute(
        "INSERT INTO intel_cursors(chain,wallet,job,cursor_ts,cursor_id,"
        "updated_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet,job) DO UPDATE SET "
        "cursor_ts=excluded.cursor_ts, cursor_id=excluded.cursor_id, "
        "updated_at=excluded.updated_at",
        (chain, wallet, job, int(ts), marker, int(time.time())), write=True)


@safe(0)
def apply_trade(trade) -> int:
    """One new trade: store it, and rebuild only the position it touches.

    Rebuilt from that token's trades rather than adjusted in place, and the
    difference matters. An in-place adjustment has to know the position's
    current average cost, which is exactly the number a duplicate or an
    out-of-order arrival corrupts -- and both happen: Helius redelivers, and
    the EVM sweep re-reads a block range whenever a cursor write loses a race.
    Rebuilding one token's position is a handful of rows and is idempotent by
    construction.
    """
    from data import repo
    if not repo.record_trade(trade):
        return 0                       # already stored; nothing changed

    # `recipient`: a buy delivered to another wallet leaves this bag at once
    # (`intel.positions._with_deliveries`); without the column the replay
    # cannot know, and the row would hold tokens the wallet never had.
    rows = engine.query(
        "SELECT tx_hash, token, side, qty, usd, price_usd, ts, recipient "
        "FROM trades WHERE chain=? AND wallet=? AND token=? ORDER BY ts",
        (trade.chain, trade.wallet, trade.token))
    p = positions.build(rows, chain=trade.chain, wallet=trade.wallet,
                        token=trade.token)
    engine.execute(
        "INSERT INTO positions(chain,wallet,token,qty,cost_usd,realised_usd,"
        "buys,sells,opened_ts,closed_ts,updated_ts) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet,token) DO UPDATE SET qty=excluded.qty, "
        "cost_usd=excluded.cost_usd, realised_usd=excluded.realised_usd, "
        "buys=excluded.buys, sells=excluded.sells, "
        "closed_ts=excluded.closed_ts, updated_ts=excluded.updated_ts",
        (trade.chain, trade.wallet, trade.token, p.qty, p.cost_basis_usd,
         p.realised_usd, p.buys, p.sells, p.first_entry_ts,
         # The replay's one answer, delivered buys included (`repo.
         # _rebuild_position` writes the same row the same way).
         p.closed_ts, int(time.time())), write=True)

    advance(trade.chain, trade.wallet, "trades", trade.ts or 0, trade.tx_hash)
    return 1


@safe(False)
def dirty(chain: str, wallet: str) -> bool:
    """Have the scores drifted far enough to be worth recomputing?

    Two triggers, and the OR is deliberate. A wallet that has traded ten times
    since its last profile has genuinely changed; a wallet that has traded once
    in six hours has not, but its activity windows (7d/30d/90d) have moved
    underneath it and its profile is quietly describing a different week.
    """
    prof = engine.one("SELECT trade_count, computed_at FROM wallet_profiles "
                      "WHERE chain=? AND wallet=?", (chain, wallet))
    if not prof:
        return True
    now = int(time.time())
    if now - int(prof.get("computed_at") or 0) >= SCORE_EVERY_SECONDS:
        return True
    current = engine.scalar(
        "SELECT COUNT(*) AS n FROM trades WHERE chain=? AND wallet=?",
        (chain, wallet), default=0) or 0
    return (current - int(prof.get("trade_count") or 0)) >= SCORE_EVERY_TRADES


@safe()
def refresh(chain: str, wallet: str, *, force: bool = False) -> dict | None:
    """Rebuild and store the profile, if it is worth doing.

    Returns the profile when it recomputed, None when it decided not to -- so a
    caller can tell "nothing changed" from "here is the same answer again",
    which is the difference between a cheap loop and an expensive one.
    """
    if not force and not dirty(chain, wallet):
        return None
    doc = profile.build(chain, wallet)
    profile.save(chain, wallet, doc)
    advance(chain, wallet, "profile", int(time.time()))
    return doc


@safe(0)
def apply_price(chain: str, token: str, usd: float | None,
                source: str = "market") -> int:
    """A new price. Updates no position rows.

    Positions store COST, which a price cannot change. Value and unrealised
    P&L are computed at read time from the latest price precisely so that a
    price tick does not have to touch every position holding that token --
    which on a popular token is thousands of rows for a number that will be
    stale again in a minute.
    """
    if usd is None:
        return 0
    prices.record(chain, token, usd, source)
    return 1


@safe([])
def stale_profiles(limit: int = 20, older_than: int = SCORE_EVERY_SECONDS) -> list[dict]:
    """Wallets whose profiles are worth rebuilding, oldest first.

    What a background pass consumes, so refreshing is bounded work on a
    schedule rather than a stampede whenever something is read.

    Only wallets that ALREADY have a profile: this refreshes, it cannot
    bootstrap. `unprofiled()` is the other half, and a pass that calls only
    this one runs forever over an empty table (.198).
    """
    cutoff = int(time.time()) - older_than
    return engine.query(
        "SELECT chain, wallet, computed_at FROM wallet_profiles "
        "WHERE computed_at < ? ORDER BY computed_at LIMIT ?", (cutoff, limit))


@safe([])
def unprofiled(limit: int = 20, min_trades: int = 1) -> list[dict]:
    """Wallets with recorded trades and no profile at all, busiest first.

    The missing half of the background pass (.198). `stale_profiles` selects
    FROM wallet_profiles, so a wallet that has never been profiled can never
    appear in it -- and nothing else built one except a dashboard button
    somebody had to press. The measured consequence: `wallet_profiles` was
    empty in production, so `intel/signal.py :: wallet_quality` returned None
    for practically every wallet and the SIGNAL SCORE ran on two axes where
    three were designed. A score is not wrong when an axis is missing -- the
    scorers refuse rather than renormalise -- but it is weaker than the bot
    could afford, and the axis was missing for want of a caller.

    Busiest first because profile quality rises with sample count, and
    `MIN_SAMPLES` means a thin wallet produces `None` anyway: building those
    first would spend the pass on wallets that cannot be scored yet.
    """
    return engine.query(
        "SELECT t.chain AS chain, t.wallet AS wallet, COUNT(*) AS n "
        "FROM trades t LEFT JOIN wallet_profiles p "
        "  ON p.chain = t.chain AND p.wallet = t.wallet "
        "WHERE p.wallet IS NULL "
        "GROUP BY t.chain, t.wallet HAVING COUNT(*) >= ? "
        "ORDER BY COUNT(*) DESC LIMIT ?", (min_trades, limit))
