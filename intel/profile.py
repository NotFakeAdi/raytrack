"""One wallet, everything deterministic we know about it, in one document.

Assembled from the tables rather than from the network: by the time this runs,
the trades, transfers and funding edges are already stored, so a profile is a
few indexed queries and some arithmetic. Nothing here fetches, and nothing here
decides what to fetch -- that keeps it fast, reproducible, and testable without
a key.

**`data_quality` is not decoration.** It is the section a reader has to see
before any of the others, and it travels inside the profile rather than beside
it so it cannot be dropped on the way to a card. A profile built from four
trades and one built from four hundred are the same shape and completely
different objects, and only this section says which one is in hand.

Claude does not appear anywhere in this file, and that is the Phase 3 boundary:
every number below is computed by code that can be read and disagreed with.
"""
from __future__ import annotations

import time

from data import engine

from . import features, funding, positions, prices, relations, scores

# Below this many trades, the behavioural scores are computed but the profile
# is labelled thin -- and `scores.py` will already have returned None for most
# of them on its own sample-size rules. Two layers saying the same thing, on
# purpose: one is per-score, this one is about the document as a whole.
THIN_TRADES = 10


def _rows(sql: str, args: tuple) -> list[dict]:
    return engine.query(sql, args)


def build(chain: str, wallet: str, *, now: int | None = None,
          allow_stale_prices: bool = False) -> dict:
    """The canonical profile. Deterministic given the stored data and `now`."""
    now = int(now or time.time())
    w = (wallet or "").lower() if (wallet or "").startswith("0x") else wallet

    # `recipient` closes a buy delivered to another wallet in the replay
    # (`intel.positions._with_deliveries`): no profile position of tokens
    # the wallet paid for and never held.
    trades = _rows(
        "SELECT tx_hash, token, side, qty, usd, price_usd, ts, venue, source, "
        "recipient FROM trades WHERE chain=? AND wallet=? ORDER BY ts",
        (chain, w))
    txs = _rows(
        "SELECT tx_hash, ts, block_number AS block, signer FROM transactions "
        "WHERE chain=? AND signer=? ORDER BY ts", (chain, w))
    stored = engine.one(
        "SELECT tx_count, tx_count_exact, worth_usd, worth_kind, first_tx_ts, "
        "last_tx_ts, position_count FROM wallets WHERE chain=? AND address=?",
        (chain, w)) or {}

    # Positions, one per token, from the trades themselves.
    by_token: dict[str, list] = {}
    for t in trades:
        by_token.setdefault(t["token"], []).append(t)
    pos = []
    for token, rows in by_token.items():
        p = positions.build(rows, chain=chain, wallet=w, token=token)
        positions.value_with(p, prices.latest(chain, token),
                             allow_stale=allow_stale_prices)
        pos.append(p)

    # Timestamps for the activity section. Transactions when we have them,
    # trades otherwise -- a wallet the bot has only ever seen trade has a real
    # activity record, just a narrower one, and `source` says which.
    stamps = [t["ts"] for t in txs if t.get("ts")] or \
             [t["ts"] for t in trades if t.get("ts")]
    act = features.activity(stamps, now=now)
    act["source"] = "transactions" if txs else ("trades" if trades else "none")

    trade_f = features.trading(trades, pos)
    exit_f = features.exit_quality(pos)

    # Entry timing needs each token's first trade, which is the closest thing
    # to a launch time available without another fetch. Labelled as such: it is
    # when this BOT first saw the token trade, which is a floor on the token's
    # age and not its birthday.
    entries = []
    for token, rows in by_token.items():
        first_seen = engine.scalar(
            "SELECT MIN(ts) AS t FROM trades WHERE chain=? AND token=?",
            (chain, token))
        buys = [r for r in rows if r["side"] == "buy" and r.get("ts")]
        if first_seen and buys:
            entries.append({"token": token, "token_first_ts": int(first_seen),
                            "entry_ts": min(r["ts"] for r in buys)})
    entry_f = features.entry(entries)
    entry_f["basis"] = "first trade this bot recorded for the token, which is " \
                       "a floor on its age rather than its launch"

    auto_f = features.automation(
        [{"ts": t.get("ts"), "block": t.get("block")} for t in txs], now=now)

    all_scores = scores.all_scores(
        activity_f=act, trading_f=trade_f, entry_f=entry_f, exit_f=exit_f,
        automation_f=auto_f,
        worth_usd=stored.get("worth_usd"), worth_kind=stored.get("worth_kind"),
        tx_count=stored.get("tx_count"),
        tx_count_exact=bool(stored.get("tx_count_exact")))

    root = funding.chain_to_root(chain, w)
    rels = _rows(
        "SELECT wallet_a, wallet_b, kind, score, confidence, evidence FROM "
        "wallet_relationships WHERE chain=? AND (wallet_a=? OR wallet_b=?) "
        "ORDER BY score DESC LIMIT 20", (chain, w, w))

    open_pos = [p for p in pos if p.is_open]
    return {
        "identity": {
            "chain": chain, "wallet": w,
            "first_tx_ts": stored.get("first_tx_ts") or act.get("first_seen"),
            "last_tx_ts": stored.get("last_tx_ts") or act.get("last_seen"),
            "tx_count": stored.get("tx_count"),
            "tx_count_exact": bool(stored.get("tx_count_exact")),
        },
        "activity": act,
        "balances": {
            "worth_usd": stored.get("worth_usd"),
            "worth_kind": stored.get("worth_kind") or "unknown",
            "position_count": stored.get("position_count"),
            "open_positions": len(open_pos),
        },
        "trading": trade_f,
        "entry": entry_f,
        "exit": exit_f,
        "automation": auto_f,
        "positions": [positions.summarise(p) for p in
                      sorted(pos, key=lambda x: -(x.invested_usd or 0))[:25]],
        "pnl": _pnl(pos),
        "scores": all_scores,
        "funding": {
            "first_funder": (root[0]["from"] if root else None),
            "reaches_exchange": any(h.get("is_exchange") for h in root),
            "hops": root,
        },
        "relationships": [
            {"other": (r["wallet_b"] if r["wallet_a"] == w else r["wallet_a"]),
             "kind": r["kind"], "score": r["score"],
             "confidence": r["confidence"],
             "evidence": engine.decode(r.get("evidence"))}
            for r in rels],
        "clusters": relations.clusters_for(chain, w),
        "data_quality": _quality(trades, txs, pos, act),
        "computed_at": now,
    }


def _pnl(pos: list) -> dict:
    """Wallet-level P&L, with its coverage stated.

    Realised and unrealised are summed separately and NEVER filled in for the
    positions that could not be priced. `priced_positions` against `positions`
    is what tells a reader how much of the wallet these numbers describe --
    without it, a total from three of forty positions reads as the whole
    wallet's performance.
    """
    priced = [p for p in pos if p.priced_buys]
    realised = sum(p.realised_usd for p in priced if p.priced_sells)
    unreal = [p.unrealised_usd for p in priced if p.unrealised_usd is not None]
    invested = sum(p.invested_usd for p in priced)
    return {
        "realised_usd": realised if any(p.priced_sells for p in priced) else None,
        "unrealised_usd": sum(unreal) if unreal else None,
        "invested_usd": invested or None,
        "roi_pct": (100.0 * (realised + sum(unreal)) / invested)
                   if invested and (unreal or realised) else None,
        "positions": len(pos),
        "priced_positions": len(priced),
        "valued_positions": len(unreal),
    }


def _quality(trades, txs, pos, act) -> dict:
    """How much of this profile is actually supported.

    Read this before anything else in the document.
    """
    graded = sum(1 for p in pos if not p.is_open and p.priced_sells and p.priced_buys)
    priced = sum(1 for t in trades if t.get("usd") is not None)
    level = ("none" if not trades else
             "thin" if len(trades) < THIN_TRADES else
             "ok" if graded >= 5 else "partial")
    gaps = []
    if not txs:
        gaps.append("no transaction history; activity is inferred from trades")
    if trades and priced < len(trades):
        gaps.append(f"{len(trades) - priced} of {len(trades)} trades had no "
                    "quotable price")
    if pos and not graded:
        gaps.append("no closed, priced position yet, so performance is not graded")
    return {
        "level": level,
        "trades": len(trades),
        "priced_trades": priced,
        "transactions": len(txs),
        "graded_positions": graded,
        "activity_coverage": act.get("coverage"),
        "gaps": gaps,
    }


def save(chain: str, wallet: str, doc: dict) -> None:
    engine.execute(
        "INSERT INTO wallet_profiles(chain,wallet,profile,quality,trade_count,"
        "computed_at) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet) DO UPDATE SET profile=excluded.profile, "
        "quality=excluded.quality, trade_count=excluded.trade_count, "
        "computed_at=excluded.computed_at",
        (chain, (wallet or "").lower() if (wallet or "").startswith("0x") else wallet,
         engine.encode(doc), (doc.get("data_quality") or {}).get("level"),
         (doc.get("data_quality") or {}).get("trades", 0),
         int(doc.get("computed_at") or time.time())), write=True)


def load(chain: str, wallet: str, *, max_age: int = 3600) -> dict | None:
    """A stored profile, if it is fresh enough. None otherwise -- never a stale
    one silently."""
    w = (wallet or "").lower() if (wallet or "").startswith("0x") else wallet
    row = engine.one("SELECT profile, computed_at FROM wallet_profiles "
                     "WHERE chain=? AND wallet=?", (chain, w))
    if not row:
        return None
    if int(time.time()) - int(row["computed_at"] or 0) > max_age:
        return None
    return engine.decode(row["profile"])
