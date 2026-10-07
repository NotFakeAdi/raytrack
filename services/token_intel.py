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

Every crowd count carries its INDEPENDENT count beside it (section 26,
`crowd()`): wallets `services/operators` linked count once.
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


# --------------------------------------------------------------- crowds --
#
# Section 26. "5 wallets bought this" read as five independent opinions when
# three of them shared a private funder -- one operator with three keys
# presented as agreement. `services/operators` groups such wallets off the
# alert path; every crowd count here counts a linked group ONCE and prints
# both numbers, because hiding the raw count would be its own distortion.
#
# Evidence words only: "3 share a funder" is a stored fact, "3 are one
# person" would be an accusation the evidence cannot carry. An exchange
# funder links nobody (`operators._funder_evidence` refuses it), so two
# Binance-funded wallets stay two.

#: How each evidence kind reads beside a count ("3 share a funder"). First
#: match wins, strongest-reading first; a kind with no entry reads "are linked".
_LINK_WORDS = (("shared_funder", "share a funder"),
               ("recurring_funding", "are linked by repeated funding"),
               ("funding_cluster", "share a funding cluster"),
               ("same_deployer", "share a deployer"),
               ("coordinated_buys", "repeatedly buy together"),
               ("co_trading", "repeatedly buy together"))


def _link_words(evidence: dict | None) -> str:
    kinds = (evidence or {}).get("kinds") or {}
    for kind, words in _LINK_WORDS:
        if kinds.get(kind):
            return words
    return "are linked"


def crowd(chain: str, wallets: list) -> dict:
    """How many independent entities a crowd of wallets is, and why not all.

    ONE batched read (`operators.independent_count`), plus one more keyed by
    operator id ONLY when a linked group is in the crowd -- to say what links
    it. Never per wallet. Never raises: a failed read counts every wallet as
    itself, which is exactly the claim the card made before groups existed,
    and prints no independence claim at all.
    """
    raw = [w for w in dict.fromkeys(wallets or []) if w]
    out = {"wallets": len(raw), "independent": len(raw), "linked_wallets": 0,
           "linked_groups": [], "note": None}
    try:
        from services import operators
        ic = operators.independent_count(chain, raw) or {}
        groups = ic.get("linked_groups") or []
        out["wallets"] = int(ic.get("wallets") or len(raw))
        out["independent"] = int(ic.get("independent") or out["wallets"])
        if not groups:
            return out
        ids = [g["operator_id"] for g in groups]
        marks = ",".join("?" for _ in ids)
        ev: dict = {}
        for r in engine.query(
                f"SELECT operator_id, evidence FROM wallet_operators WHERE "
                f"chain=? AND operator_id IN ({marks}) LIMIT ?",
                (chain, *ids, len(ids) * operators.MAX_GROUP)) or []:
            ev.setdefault(r["operator_id"], engine.decode(r.get("evidence")) or {})
        out["linked_groups"] = [
            {"operator_id": g["operator_id"], "wallets": list(g["wallets"]),
             "strength": g.get("strength"),
             "evidence": _link_words(ev.get(g["operator_id"]))}
            for g in groups]
        out["linked_wallets"] = sum(len(g["wallets"]) for g in groups)
        out["note"] = operators.NOTE
    except Exception as e:                                   # noqa: BLE001
        print("[crowd]", type(e).__name__, str(e)[:100])
        out.update(independent=out["wallets"], linked_wallets=0,
                   linked_groups=[], note=None)
    return out


def independent_within(chain: str, subset: list, c: dict) -> int:
    """The independent count of part of a crowd `crowd()` already read --
    the smart wallets, one timing bucket -- without another query."""
    member = {w: g["operator_id"] for g in (c or {}).get("linked_groups") or []
              for w in g["wallets"]}
    addrs = {norm_address(chain, w) for w in subset or [] if w}
    return (len([a for a in addrs if a not in member])
            + len({member[a] for a in addrs if a in member}))


def crowd_words(c: dict, noun: str = "wallet", *, bold: bool = False) -> str:
    """'5 wallets (3 independent — 3 share a funder)', or just '5 wallets'
    when nothing in the crowd is linked -- no independence is claimed for
    a crowd the operator pass found nothing on."""
    n, ind = int(c.get("wallets") or 0), int(c.get("independent") or 0)
    b = (lambda x: f"<b>{x}</b>") if bold else (lambda x: str(x))
    base = f"{b(n)} {noun}{'' if n == 1 else 's'}"
    groups = c.get("linked_groups") or []
    if not groups or ind >= n:
        return base
    k = int(c.get("linked_wallets") or 0)
    link = (f"{k} {groups[0]['evidence']}" if len(groups) == 1
            else f"{k} in {len(groups)} linked groups")
    return f"{base} ({b(ind)} independent — {link})"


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

    # Linked wallets count once (section 26): one read for the whole token,
    # every subset below counted from it.
    linked = crowd(chain, list(by))

    def summary(ws):
        buyers = [w["wallet"] for w in ws if side(w) == "buying"]
        return {"wallets": len(ws),
                "independent": independent_within(
                    chain, [w["wallet"] for w in ws], linked),
                "buying_independent": independent_within(chain, buyers, linked),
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
        "crowd": {**linked, "words": crowd_words(linked)},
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
    # A cohort of five snipers sharing a funder is one early buyer, not five
    # (section 26). One read for every first buyer; each bucket counts from it.
    linked = crowd(chain, [r["wallet"] for r in firsts])
    for lo, hi, label in BUCKETS:
        ws = [r["wallet"] for r in firsts
              if (r["ts"] - ref) >= lo and (hi is None or (r["ts"] - ref) < hi)]
        if hi is not None and hi <= EARLY_UNTIL:
            early_wallets += ws
        realised = [float(pos[w]["realised_usd"]) for w in ws
                    if w in pos and pos[w].get("closed_ts")]
        out.append({
            "bucket": label, "wallets": len(ws),
            "independent": independent_within(chain, ws, linked),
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
            "crowd": {**linked, "words": crowd_words(linked, "early buyer")},
            "note": (f"Timed from the token's {basis}. From recorded buys only "
                     "(alerted, tracked and backfilled wallets). Outcomes are "
                     "what the ledger holds, not a prediction.")}
