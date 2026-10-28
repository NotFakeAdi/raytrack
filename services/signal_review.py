"""After the signal: postmortems (Part 38) and leader/follower (Part 27).

Both are evidence-only. A postmortem lists the findings the stored record
SUPPORTS and nothing else -- it never supplies a cause the data does not
show, and "insufficient data" is a finding. Leader/follower reports repeated
timing between wallets as an OBSERVED FOLLOWER PATTERN; it never asserts
that one wallet copies, controls or knows another.
"""
from __future__ import annotations

from audit.known_services import is_service
from data import engine
from data.models import norm_address

POOR_24H = -30.0          # a 24h move this bad (or worse) is a poor outcome
POOR_PEAK = 10.0          # ...or a peak that never reached +10%
FOLLOW_WINDOW = 2 * 3600  # "shortly after" for leader/follower
MIN_SHARED = 3            # repetitions before a pattern is reported
TOKENS_CAP = 50           # the wallet's most recent tokens examined


def _n(n: int, one: str) -> str:
    """'1 horizon', '2 horizons'. The alert page printed "1 horizon(s)
    measured" as a finding (the 2026-10-15 visual QA, D14)."""
    return f"{n} {one}{'' if n == 1 else 's'}"


def postmortem(alert_id: int) -> dict:
    a = engine.one(
        "SELECT id, chain, token, triggered_at, trigger_mcap, trigger_liquidity, "
        "peak_roi_pct, max_drawdown_pct FROM alerts WHERE id=?", (alert_id,))
    if not a:
        return {"available": False, "why": "no such alert"}
    perf = engine.query(
        "SELECT horizon, pct_change, liquidity_usd, status, measured_at FROM "
        "alert_performance WHERE alert_id=? ORDER BY due_ts", (alert_id,)) or []
    measured = [p for p in perf if p.get("pct_change") is not None]
    by_h = {p["horizon"]: p for p in measured}
    d24 = (by_h.get("24h") or {}).get("pct_change")
    peak = a.get("peak_roi_pct")
    poor = ((d24 is not None and d24 <= POOR_24H)
            or (peak is not None and peak < POOR_PEAK))
    findings: list[dict] = []
    if len(measured) < 2:
        findings.append({"kind": "insufficient data",
                         "evidence": f"{_n(len(measured), 'horizon')} measured"})
    unreadable = [p for p in perf if p.get("status") == "unreadable"]
    if unreadable:
        findings.append({"kind": "provider error",
                         "evidence": f"{_n(len(unreadable), 'horizon')} could not be "
                                     "priced by any index"})
    liq0 = a.get("trigger_liquidity")
    liq_last = next((p["liquidity_usd"] for p in reversed(measured)
                     if p.get("liquidity_usd") is not None), None)
    if liq0 and liq_last is not None and liq_last <= 0.5 * liq0:
        findings.append({"kind": "liquidity collapse",
                         "evidence": f"liquidity ${liq0:,.0f} at the alert, "
                                     f"${liq_last:,.0f} at the last measure"})
    if measured and all(abs(p["pct_change"]) < 5 for p in measured):
        findings.append({"kind": "no follow-through",
                         "evidence": "every measured horizon moved less than 5%"})
    wallets = [r["wallet"] for r in (engine.query(
        "SELECT DISTINCT wallet FROM wallet_observations WHERE alert_id=?",
        (alert_id,)) or [])]
    if wallets:
        marks = ",".join("?" for _ in wallets)
        sold = engine.query(
            f"SELECT wallet, MIN(ts) AS ts FROM trades WHERE chain=? AND token=? "
            f"AND side='sell' AND ts>? AND wallet IN ({marks}) GROUP BY wallet",
            tuple([a["chain"], a["token"], a["triggered_at"]] + wallets)) or []
        if sold:
            first = min(r["ts"] for r in sold)
            findings.append({"kind": "wallet exit",
                             "evidence": f"{len(sold)} of {len(wallets)} alerted "
                                         f"wallet{'' if len(wallets) == 1 else 's'} sold, the first "
                                         f"{(first - a['triggered_at']) / 3600:.1f}h "
                                         "after the alert"})
    return {
        "available": True, "poor_outcome": bool(poor),
        "outcome": {"pct_24h": d24, "peak_roi_pct": peak,
                    "max_drawdown_pct": a.get("max_drawdown_pct"),
                    "horizons_measured": len(measured)},
        "findings": findings if poor or not measured else [
            f for f in findings if f["kind"] in ("insufficient data",
                                                 "provider error")],
        "note": ("Only what the stored record supports. A cause the data "
                 "does not show is not supplied."),
    }


def leader_follower(chain: str, wallet: str) -> dict:
    addr = norm_address(chain, wallet)
    # INSIDE THE WINDOW, the same answer (.562): the join read EVERY buy by
    # every other wallet, all time, in each of the wallet's last TOKENS_CAP
    # tokens -- 75 s on production for one wallet page (/health
    # store_lock.readers.recent_slow, 2026-10-28). Only a wallet whose FIRST
    # buy of the token lands within FOLLOW_WINDOW of this one's counts, so
    # the other wallets' buys are read inside that window (`ix_trades_token`
    # is (chain, token, ts)) and one with an EARLIER buy before the window is
    # left out by key (`ix_trades_wallet_token`): its first buy was outside,
    # exactly as the whole-history MIN said. CROSS JOIN fixes the loop order
    # (SQLite and Postgres alike): with a plain JOIN SQLite walked
    # `ix_trades_wallet (chain=?)` -- every trade on the chain -- and matched
    # the tokens after; measured, test_owner_leader_follower_reads_inside_*.
    rows = engine.query(
        "SELECT o.wallet, t.token, MIN(o.ts) - t.ts AS delay FROM "
        "(SELECT token, MIN(ts) AS ts FROM trades WHERE chain=? AND wallet=? "
        " AND side='buy' GROUP BY token ORDER BY ts DESC LIMIT ?) t "
        "CROSS JOIN trades o "
        "WHERE o.chain=? AND o.token=t.token AND o.side='buy' "
        "AND o.wallet<>? AND o.ts >= t.ts - ? AND o.ts <= t.ts + ? "
        "AND NOT EXISTS (SELECT 1 FROM trades e WHERE e.chain=o.chain "
        " AND e.wallet=o.wallet AND e.token=o.token AND e.side='buy' "
        " AND e.ts < t.ts - ?) "
        "GROUP BY o.wallet, t.token",
        (chain, addr, TOKENS_CAP, chain, addr, FOLLOW_WINDOW, FOLLOW_WINDOW,
         FOLLOW_WINDOW)) or []
    followers: dict[str, list] = {}
    leaders: dict[str, list] = {}
    for r in rows:
        other, d = r["wallet"], r.get("delay")
        if d is None or is_service(chain, other):
            continue
        if 0 < d <= FOLLOW_WINDOW:
            followers.setdefault(other, []).append(d)
        elif -FOLLOW_WINDOW <= d < 0:
            leaders.setdefault(other, []).append(-d)
    mine = engine.scalar(
        "SELECT COUNT(DISTINCT token) FROM trades WHERE chain=? AND wallet=? "
        "AND side='buy'", (chain, addr), default=0) or 0

    def rows_of(m):
        out = []
        for w, ds in m.items():
            if len(ds) < MIN_SHARED:
                continue
            ds.sort()
            med = ds[len(ds) // 2] if len(ds) % 2 else (ds[len(ds) // 2 - 1]
                                                         + ds[len(ds) // 2]) / 2
            out.append({"wallet": w, "shared_tokens": len(ds),
                        "median_delay_s": int(med),
                        "consistency": round(len(ds) / min(mine, TOKENS_CAP), 2)
                        if mine else None,
                        "label": "OBSERVED FOLLOWER PATTERN"})
        return sorted(out, key=lambda x: (-x["shared_tokens"], x["median_delay_s"]))[:15]

    return {"followers": rows_of(followers), "leaders": rows_of(leaders),
            "tokens_examined": min(mine, TOKENS_CAP), "window_s": FOLLOW_WINDOW,
            "min_shared": MIN_SHARED,
            "note": (f"Wallets whose first buy of the same token came within "
                     f"{FOLLOW_WINDOW // 3600}h after (followers) or before "
                     f"(leaders) this one, on {MIN_SHARED}+ tokens. Repeated "
                     "timing only -- not evidence of copying, control or "
                     "shared ownership. Known exchanges are left out.")}
