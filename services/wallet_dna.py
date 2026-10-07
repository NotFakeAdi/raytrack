"""Wallet DNA and behaviour change: how a wallet trades, and when it stops
trading like itself.

Descriptive only (Parts 24 and 25). There is no score here and nothing is
combined into one: each fingerprint line is a measured fact with its sample,
and a line the data cannot support says so instead of printing a guess.

Everything is read from rows the bot already wrote -- `trades`, `positions`,
`funding_edges` -- so opening a wallet costs no provider call. The ledger's
own P&L lives in wallet_ledger; nothing here computes money beyond sizes.

Behaviour change compares the wallet's latest activity against ITS OWN
baseline (the same rule dormancy uses): a $5k buy is ordinary for one wallet
and extraordinary for another, and only the comparison says which. It never
states an intent -- "3.2x its median buy" is a fact; "insider" is not.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address

DAY = 86400
MIN_SAMPLE = 5          # buys needed before a baseline is a baseline


def _median(xs: list) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2.0


def _line(value, sample: int, unit: str = "", why: str = "") -> dict:
    return {"value": value, "sample": sample, "unit": unit,
            "state": "measured" if value is not None else "insufficient",
            "why": why if value is None else ""}


def dna(chain: str, wallet: str) -> dict:
    addr = norm_address(chain, wallet)
    trades = engine.query(
        "SELECT token, side, usd, ts FROM trades WHERE chain=? AND wallet=? "
        "ORDER BY ts", (chain, addr)) or []
    buys = [t for t in trades if t["side"] == "buy"]
    pos = engine.query(
        "SELECT token, qty, cost_usd, buys, sells, opened_ts, closed_ts "
        "FROM positions WHERE chain=? AND wallet=?", (chain, addr)) or []
    closed = [p for p in pos if p.get("closed_ts") and p.get("opened_ts")]
    sold_some = [p for p in pos if (p.get("sells") or 0) > 0]
    partial = [p for p in sold_some if not p.get("closed_ts")]
    multi_buy = [p for p in pos if (p.get("buys") or 0) > 1]

    # Re-entry: a buy of a token after a sell that emptied it. Read from the
    # trade sequence, per token.
    reentries, state = 0, {}
    for t in trades:
        k = t["token"]
        if t["side"] == "sell":
            state[k] = "sold"
        elif state.get(k) == "sold":
            reentries += 1
            state[k] = "held"
        else:
            state[k] = "held"

    open_cost = [float(p.get("cost_usd") or 0) for p in pos
                 if not p.get("closed_ts") and (p.get("qty") or 0) > 0]
    conc = (max(open_cost) / sum(open_cost)) if open_cost and sum(open_cost) else None

    chains = engine.query(
        "SELECT chain, COUNT(*) AS n FROM trades WHERE wallet=? GROUP BY chain "
        "ORDER BY n DESC", (addr,)) or []
    now = int(time.time())
    recent7 = sum(1 for t in trades if t["ts"] >= now - 7 * DAY)
    recent30 = sum(1 for t in trades if t["ts"] >= now - 30 * DAY)
    fund = engine.query(
        "SELECT src, usd, ts, is_exchange FROM funding_edges WHERE chain=? AND "
        "dst=? ORDER BY ts", (chain, addr)) or []

    # Entry market cap, position size, hold time and exits are NOT here: the
    # ledger's own behaviour section (wallet_ledger.behaviour) already
    # measures them, and a second copy would be two answers to one question.
    return {
        "sample": {"trades": len(trades), "buys": len(buys),
                   "positions": len(pos), "closed": len(closed)},
        "dca_share": _line(round(len(multi_buy) / len(pos), 2) if pos else None,
                           len(pos), "share", "no positions recorded"),
        "reentries": _line(reentries, len(trades), "re-entries"),
        "partial_exit_share": _line(
            round(len(partial) / len(sold_some), 2) if sold_some else None,
            len(sold_some), "share", "it has not sold yet"),
        "concentration": _line(round(conc, 2) if conc is not None else None,
                               len(open_cost), "largest open / all open",
                               "nothing open with a known cost"),
        "chains": [{"chain": c["chain"], "trades": c["n"]} for c in chains],
        "recent": {"trades_7d": recent7, "trades_30d": recent30},
        "funding": {"edges": len(fund),
                    "from_exchange": sum(1 for f in fund if f.get("is_exchange")),
                    "first": fund[0] if fund else None},
        # Kept as an explicit "insufficient" line rather than dropped: the
        # page has a slot for it, and a blank slot reads as "this wallet
        # used no launchpad" when the truth is RayTrack records none.
        "launchpads": _line(None, 0, "", "RayTrack does not record which "
                            "launchpad a token came from"),
        "note": "Descriptive fingerprint from recorded trades, beside the entry "
                "and exit behaviour above. No score; every line carries its "
                "sample.",
    }


def behaviour(chain: str, wallet: str, *, recent_days: int = 7) -> dict:
    """The latest activity against this wallet's own baseline."""
    addr = norm_address(chain, wallet)
    now = int(time.time())
    cut = now - recent_days * DAY
    trades = engine.query(
        "SELECT token, side, usd, ts FROM trades WHERE chain=? AND wallet=? "
        "ORDER BY ts", (chain, addr)) or []
    base = [t for t in trades if t["ts"] < cut]
    recent = [t for t in trades if t["ts"] >= cut]
    base_buys = [float(t["usd"]) for t in base
                 if t["side"] == "buy" and t.get("usd") is not None]
    out: list[dict] = []
    if len(base_buys) < MIN_SAMPLE:
        return {"changes": [], "baseline_buys": len(base_buys),
                "state": "insufficient",
                "why": f"{len(base_buys)} priced buys before the last "
                       f"{recent_days} days; {MIN_SAMPLE} needed for a baseline"}
    med = _median(base_buys)
    for t in recent:
        if t["side"] == "buy" and t.get("usd") and med:
            ratio = float(t["usd"]) / med
            if ratio >= 3:
                out.append({"kind": "unusually large buy",
                            "baseline": f"median buy ${med:,.0f}",
                            "current": f"${float(t['usd']):,.0f}",
                            "deviation": f"{ratio:.1f}x",
                            "sample": len(base_buys), "ts": t["ts"],
                            "token": t["token"]})
    first_ts = base[0]["ts"] if base else None
    span_days = max(1.0, (cut - first_ts) / DAY) if first_ts else None
    if span_days:
        per_week = len(base) / span_days * 7
        if per_week and len(recent) >= 3 and len(recent) >= 3 * per_week:
            out.append({"kind": "unusual frequency",
                        "baseline": f"{per_week:.1f} trades a week",
                        "current": f"{len(recent)} in {recent_days} days",
                        "deviation": f"{len(recent) / per_week:.1f}x",
                        "sample": len(base), "ts": recent[-1]["ts"]})
    if base and recent:
        gap = recent[0]["ts"] - base[-1]["ts"]
        gaps = [b["ts"] - a["ts"] for a, b in zip(base, base[1:])]
        med_gap = _median(gaps)
        if med_gap and gap >= max(7 * DAY, 10 * med_gap):
            out.append({"kind": "returned after a long gap",
                        "baseline": f"median gap {med_gap / DAY:.1f} days",
                        "current": f"{gap / DAY:.0f} days silent",
                        "deviation": f"{gap / med_gap:.0f}x",
                        "sample": len(gaps), "ts": recent[0]["ts"]})
    chains_before = {r["chain"] for r in (engine.query(
        "SELECT DISTINCT chain FROM trades WHERE wallet=? AND ts<?",
        (addr, cut)) or [])}
    if chains_before and chain not in chains_before and recent:
        out.append({"kind": "new chain", "baseline": ", ".join(sorted(chains_before)),
                    "current": chain, "deviation": "first trades here",
                    "sample": len(chains_before), "ts": recent[0]["ts"]})
    return {"changes": out, "baseline_buys": len(base_buys), "state": "measured",
            "why": "" if out else "nothing in the last "
                                  f"{recent_days} days departs from its baseline",
            "note": "Compared with this wallet's own history. A deviation is a "
                    "fact, not an intent."}
