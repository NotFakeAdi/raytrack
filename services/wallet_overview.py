"""The Wallets overview: how many wallets sit at each evidence state and
carry each characteristic -- counted on the server, never by a page that
fetched every row.

Two deciders, both someone else's, and nothing decided here:

* EVIDENCE comes from Top Wallets' own build (`top_wallets.top_wallets`,
  period `all`, no floor, no gate, infrastructure included), so a wallet
  counted MEASURED here is MEASURED on Top Wallets and on its own page. That
  build examines the most active wallets (`MAX_CANDIDATES`) with at least
  `MIN_TRADES` trades; a wallet with fewer trades cannot have the fifteen
  closed positions MEASURED needs, and when more wallets qualified than were
  examined the counts are floors and the payload says so.
* CHARACTERISTICS (DORMANT, FRESHIE, WHALE, RICH) come from
  `wallet_quality.characteristics` -- the one decider -- over the registry,
  most recently observed first, up to `CHAR_CAP`, from stored rows only.

No provider is called. Cached per chain for `TTL` seconds: the evidence half
replays ledgers and the characteristic half reads every examined wallet's
trade timestamps, and neither changes by the minute.
"""
from __future__ import annotations

import threading
import time

from data import engine
from data.models import norm_address
from data.repo import safe

TTL = 600
#: Registry wallets examined for characteristics per build.
CHAR_CAP = 5000
BATCH = 200

_cache: dict = {}
_lock = threading.Lock()

#: The overview's own rungs, named by the vocabulary the engine serves. A
#: rung counts every wallet AT OR ABOVE it ("measured" includes proven).
ROLLUPS = (("measured", "MEASURED"), ("proven", "PROVEN"),
           ("notable", "NOTABLE"), ("exceptional", "EXCEPTIONAL"))


def _registry_total(chain: str | None) -> int:
    if chain:
        return int(engine.scalar("SELECT COUNT(*) FROM wallets WHERE chain=?",
                                 (chain,)) or 0)
    return int(engine.scalar("SELECT COUNT(*) FROM wallets") or 0)


def _evidence(chain: str | None) -> dict:
    from services import top_wallets as tw
    from services import wallet_quality as wq
    got = tw.top_wallets(chain=chain, period="all", min_sample=0,
                         limit=tw.MAX_CANDIDATES, offset=0,
                         measured_only=False, evidence_gate=False,
                         include_excluded=True) or {}
    rows = got.get("rows") or []
    by_state = {s: 0 for s in wq.EVIDENCE_STATES}
    for r in rows:
        st = r.get("evidence_state")
        if st in by_state:
            by_state[st] += 1
    rank = wq.EVIDENCE_RANK
    roll = {name: sum(n for s, n in by_state.items() if rank[s] >= rank[floor])
            for name, floor in ROLLUPS}
    uni = got.get("universe") or {}
    considered, qualified = uni.get("considered") or 0, uni.get("qualified") or 0
    complete = considered >= qualified
    return {
        "by_state": by_state, **roll,
        "examined": len(rows), "qualified": qualified,
        "considered": considered, "complete": complete,
        "excluded_infrastructure": sum(1 for r in rows
                                       if r.get("excluded_from_rankings")),
        "note": (f"From the ledger of the {considered} most active wallets with "
                 f"{tw.MIN_TRADES}+ recorded trades"
                 + ("" if complete else
                    f" ({qualified} qualified, so every count is a floor)")
                 + ". A wallet with fewer trades cannot reach MEASURED."),
    }


def _characteristics(chain: str | None, total: int) -> dict:
    from services import wallet_quality as wq
    where, args = ("WHERE chain=?", [chain]) if chain else ("", [])
    rows = engine.query(
        f"SELECT chain, address FROM wallets {where} "
        f"ORDER BY COALESCE(last_observed_ts, last_seen, 0) DESC "
        f"LIMIT ?", tuple(args + [CHAR_CAP])) or []
    counts = {c: 0 for c in wq.CHARACTERISTICS}
    now = int(time.time())
    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r["chain"], []).append(
            norm_address(r["chain"], r["address"]))
    examined = 0
    for ch, addrs in by_chain.items():
        for i in range(0, len(addrs), BATCH):
            part = addrs[i:i + BATCH]
            ctxs = wq.contexts_for(ch, part) or {}
            marks = ",".join("?" for _ in part)
            ts: dict = {}
            for t in engine.query(
                    f"SELECT wallet, ts FROM trades WHERE chain=? AND wallet IN "
                    f"({marks}) ORDER BY ts", (ch, *part)) or []:
                if t.get("ts"):
                    ts.setdefault(t["wallet"], []).append(int(t["ts"]))
            buys: dict = {}
            for t in engine.query(
                    f"SELECT wallet, MIN(ts) AS first_buy FROM trades WHERE "
                    f"chain=? AND side='buy' AND wallet IN ({marks}) "
                    f"GROUP BY wallet", (ch, *part)) or []:
                buys[t["wallet"]] = t.get("first_buy")
            for a in part:
                ctx = {**(ctxs.get(a) or {}), "first_buy_ts": buys.get(a)}
                for c in wq.characteristics(ctx, ts.get(a) or [], now):
                    if c["label"] in counts:
                        counts[c["label"]] += 1
                examined += 1
    return {**{k.lower(): v for k, v in counts.items()},
            "examined": examined, "of": total,
            "complete": examined >= total,
            "note": ("Decided by the quality engine's characteristics from "
                     "stored rows: dormant against the wallet's own rhythm, "
                     "fresh from its first transaction, whale $100K+ and rich "
                     "$20K+ from the largest known figure (unknown is never "
                     "small)."
                     + ("" if examined >= total else
                        f" The {examined} most recently observed of {total} "
                        "wallets were examined, so these are floors."))}


@safe({"ok": False, "reason": "the wallet overview could not be read"})
def overview(chain: str | None = None) -> dict:
    key = chain or ""
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    total = _registry_total(chain)
    out = {"ok": True, "chain": chain, "observed": total,
           "evidence": _evidence(chain),
           "characteristics": _characteristics(chain, total),
           "built_at": int(time.time())}
    with _lock:
        _cache[key] = (time.time(), out)
    return out


def clear_cache() -> None:
    with _lock:
        _cache.clear()
