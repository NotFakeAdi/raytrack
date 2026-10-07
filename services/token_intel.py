"""Smart-money consensus and early-buyer cohorts for one token (Parts 33, 34).

Descriptive, from trades RayTrack RECORDED -- alerted buys, tracked wallets,
backfilled wallets. That is not every trade on the token, and every payload
says so: a consensus over the wallets we saw is not a consensus of the
market, and "3 wallets buying" means three we know of.

"Smart money" is a stored smart-money score of at least SMART_FROM. Wallets
without a score are counted as unscored, never as not-smart: unexamined is
not the same as examined and found wanting.

Early-buyer timing is measured from the first trade RayTrack recorded, unless
a caller hands `early_cohorts` a launch time it knows from elsewhere
(`launch_ts`, optional -- RayTrack stopped recording token launches itself, so
nothing in the product supplies one today). The payload names which reference
it used, because "bought in the first 5 minutes" means something different
against each.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address

SMART_FROM = 60.0
WINDOW_DAYS = 7
BUCKETS = ((0, 300, "0–5m"), (300, 900, "5–15m"), (900, 3600, "15–60m"),
           (3600, 6 * 3600, "1–6h"), (6 * 3600, 86400, "6–24h"),
           (86400, None, "24h+"))
EARLY_UNTIL = 3600          # the buckets that count as "early" for recurrence


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2.0


def consensus(chain: str, token: str, *, window_days: int = WINDOW_DAYS) -> dict:
    addr = norm_address(chain, token)
    cut = int(time.time()) - window_days * 86400
    rows = engine.query(
        "SELECT t.wallet, t.side, t.usd, t.ts, s.score AS smart "
        "FROM trades t LEFT JOIN wallet_scores s ON s.chain=t.chain AND "
        "s.wallet=t.wallet AND s.kind='smart_money' "
        "WHERE t.chain=? AND t.token=? AND t.ts>=? ORDER BY t.ts",
        (chain, addr, cut)) or []
    by: dict[str, dict] = {}
    for r in rows:
        w = by.setdefault(r["wallet"], {"wallet": r["wallet"], "bought": 0.0,
                                        "sold": 0.0, "buys": 0, "sells": 0,
                                        "smart": r.get("smart"), "last_ts": 0})
        if r["side"] == "buy":
            w["buys"] += 1
            w["bought"] += float(r.get("usd") or 0)
        else:
            w["sells"] += 1
            w["sold"] += float(r.get("usd") or 0)
        w["last_ts"] = max(w["last_ts"], r["ts"])

    def side(w):
        if w["buys"] and not w["sells"]:
            return "buying"
        if w["sells"] and not w["buys"]:
            return "selling"
        return "both"

    def summary(ws):
        return {"wallets": len(ws),
                "buying": sum(1 for w in ws if side(w) == "buying"),
                "selling": sum(1 for w in ws if side(w) == "selling"),
                "both": sum(1 for w in ws if side(w) == "both"),
                "capital_bought_usd": round(sum(w["bought"] for w in ws), 2),
                "capital_sold_usd": round(sum(w["sold"] for w in ws), 2)}

    all_w = list(by.values())
    smart = [w for w in all_w if (w.get("smart") or 0) >= SMART_FROM]
    scored = sum(1 for w in all_w if w.get("smart") is not None)
    buy_ts = [r["ts"] for r in rows if r["side"] == "buy"]
    busiest = None
    if buy_ts:
        hours: dict[int, int] = {}
        for t in buy_ts:
            hours[t // 3600] = hours.get(t // 3600, 0) + 1
        busiest = round(max(hours.values()) / len(buy_ts), 2)
    caps = engine.query(
        "SELECT trigger_mcap FROM alerts WHERE chain=? AND token=? AND "
        "triggered_at>=? AND trigger_mcap IS NOT NULL", (chain, addr, cut)) or []
    return {
        "window_days": window_days,
        "all": summary(all_w),
        "smart": summary(smart),
        "scored_wallets": scored,
        "unscored_wallets": len(all_w) - scored,
        "median_alert_mcap": _median([float(c["trigger_mcap"]) for c in caps]),
        "mcap_basis": "market cap at the alerts RayTrack sent on this token",
        "timing_concentration": busiest,
        "wallets": sorted(({**w, "side": side(w),
                            "bought": round(w["bought"], 2),
                            "sold": round(w["sold"], 2)} for w in all_w),
                          key=lambda w: -(w["bought"] + w["sold"]))[:25],
        "smart_from": SMART_FROM,
        "note": ("From trades RayTrack recorded (alerted buys, tracked and "
                 "backfilled wallets) — not every trade on the token. "
                 f"\"Smart\" is a stored smart-money score of {SMART_FROM:.0f}+; "
                 "unscored wallets are not counted as not-smart. Descriptive, "
                 "not a prediction."),
    }


def early_cohorts(chain: str, token: str, *, launch_ts: int | None = None) -> dict:
    addr = norm_address(chain, token)
    firsts = engine.query(
        "SELECT wallet, MIN(ts) AS ts FROM trades WHERE chain=? AND token=? "
        "AND side='buy' GROUP BY wallet ORDER BY ts", (chain, addr)) or []
    if not firsts:
        return {"buckets": [], "reference": None, "recurring": [],
                "note": "No recorded buys of this token yet."}
    if launch_ts:
        ref, basis = int(launch_ts), "deployment"
    else:
        ref, basis = int(firsts[0]["ts"]), "first recorded trade"
    first_usd = {r["wallet"]: float(r["usd"] or 0) for r in (engine.query(
        "SELECT t.wallet, t.usd FROM trades t JOIN (SELECT wallet, MIN(ts) AS ts "
        "FROM trades WHERE chain=? AND token=? AND side='buy' GROUP BY wallet) f "
        "ON f.wallet=t.wallet AND f.ts=t.ts WHERE t.chain=? AND t.token=? "
        "AND t.side='buy'", (chain, addr, chain, addr)) or [])}
    pos = {r["wallet"]: r for r in (engine.query(
        "SELECT wallet, qty, realised_usd, closed_ts FROM positions WHERE "
        "chain=? AND token=?", (chain, addr)) or [])}
    out = []
    early_wallets = []
    for lo, hi, label in BUCKETS:
        ws = [r["wallet"] for r in firsts
              if (r["ts"] - ref) >= lo and (hi is None or (r["ts"] - ref) < hi)]
        if hi is not None and hi <= EARLY_UNTIL:
            early_wallets += ws
        realised = [float(pos[w]["realised_usd"]) for w in ws
                    if w in pos and pos[w].get("closed_ts")]
        out.append({
            "bucket": label, "wallets": len(ws),
            "capital_usd": round(sum(first_usd.get(w, 0) for w in ws), 2),
            "still_holding": sum(1 for w in ws if w in pos
                                 and (pos[w].get("qty") or 0) > 0),
            "exited": sum(1 for w in ws if w in pos and pos[w].get("closed_ts")),
            "realised_usd": round(sum(realised), 2) if realised else None,
            "realised_known": len(realised),
        })
    # Recurring early buyers: among the first-hour buyers here, how many were
    # also among the first ten recorded buyers of other tokens. Bounded: at
    # most 40 wallets, one query each.
    recurring = []
    for w in early_wallets[:40]:
        n = engine.scalar(
            "SELECT COUNT(*) FROM (SELECT t.token FROM trades t WHERE t.chain=? "
            "AND t.wallet=? AND t.side='buy' AND t.token<>? GROUP BY t.token "
            "HAVING MIN(t.ts) <= (SELECT MIN(ts) FROM (SELECT MIN(ts) AS ts FROM "
            "trades u WHERE u.chain=? AND u.token=t.token AND u.side='buy' "
            "GROUP BY u.wallet ORDER BY ts LIMIT 10 OFFSET 9) q)) z",
            (chain, w, addr, chain), default=0) or 0
        if n >= 1:
            recurring.append({"wallet": w, "other_early_tokens": int(n)})
    recurring.sort(key=lambda r: -r["other_early_tokens"])
    return {"buckets": out, "reference": {"ts": ref, "basis": basis},
            "recurring": recurring[:15],
            "note": (f"Timed from the token's {basis}. From recorded buys only "
                     "(alerted, tracked and backfilled wallets). Outcomes are "
                     "what the ledger holds, not a prediction.")}
