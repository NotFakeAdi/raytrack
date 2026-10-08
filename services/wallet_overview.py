"""The Wallets overview: WHO IS GOOD, WHY, and on HOW MUCH EVIDENCE -- counted
on the server, never by a page that fetched every row.

Section 36. The owner's tiles are Proven, Notable, Consistent, Dormant,
Freshies, Whales and Rich, each LINKING TO THE LIST IT COUNTS. A tile that
says 12 and opens a list of 9 is two answers to one question, so every
count here is produced by the same reader as the list behind its link:

* EVIDENCE rungs (consistent, proven, notable; measured rides along for the
  note) are `top_wallets.top_wallets(period="all", min_evidence=RUNG)` with
  the Top Traders page's own defaults (`LIST_ARGS`) -- the total of exactly
  the rows `/admin/top-wallets?period=all&min_evidence=RUNG` lists. That
  build examines the most active wallets (`MAX_CANDIDATES`) with at least
  `MIN_TRADES` trades; when more qualified than were examined the counts
  are floors and the payload says so.
* CHARACTERISTICS (DORMANT, FRESHIE, WHALE, RICH) are counted over the
  STORED VERDICTS (`wallet_verdicts.characteristics`, written by the
  evaluator from `wallet_quality.characteristics`, the one decider) -- the
  same table and the same `CAST(characteristics AS TEXT) LIKE` that
  `members()` lists the Freshies, Whales, Rich and classified-dormant pages
  from. (They used to be decided LIVE over the 5,000 most recent registry
  wallets, which no list could reproduce.)
* LEADERS are the measured-or-better rows of that same Top Traders read,
  ordered evidence first, then trader quality, then P&L, each with its WHY
  and the size of the evidence behind it.

No provider is called. Cached per chain for `TTL` seconds: the evidence half
replays ledgers (through the Top Traders cache) and neither half moves by
the minute.
"""
from __future__ import annotations

import threading
import time

from data import engine
from data.models import norm_address
from data.repo import safe

TTL = 600
#: Wallets in the "Who is good" table.
LEADERS = 10
#: WHY bullets per leader: the checkable figures, not the whole list.
WHY_BULLETS = 3
#: The most a characteristic list serves per page.
PAGE_MAX = 200

_cache: dict = {}
_lock = threading.Lock()

#: The overview's own rungs, named by the vocabulary the engine serves. A
#: rung counts every wallet AT OR ABOVE it ("consistent" includes proven).
ROLLUPS = (("measured", "MEASURED"), ("consistent", "CONSISTENT"),
           ("proven", "PROVEN"), ("notable", "NOTABLE"),
           ("exceptional", "EXCEPTIONAL"))

#: The Top Traders page's defaults (`TopWallets.tsx` `empty`), so a tile and
#: the list its link opens are one reader with one set of arguments.
LIST_ARGS = {"min_sample": 3, "measured_only": True, "evidence_gate": True,
             "include_excluded": False}

#: The orders a characteristic list offers. Unknown sorts last in each.
MEMBER_ORDERS = ("evidence", "worth", "realised", "recent")


def _registry_total(chain: str | None) -> int:
    if chain:
        return int(engine.scalar("SELECT COUNT(*) FROM wallets WHERE chain=?",
                                 (chain,)) or 0)
    return int(engine.scalar("SELECT COUNT(*) FROM wallets") or 0)


def _rung_total(tw, chain: str | None, floor: str) -> int:
    got = tw.top_wallets(chain=chain, period="all", min_evidence=floor,
                         limit=1, offset=0, **LIST_ARGS) or {}
    return int(got.get("total") or 0)


def _leaders(tw, wq, chain: str | None) -> list:
    """The measured-or-better wallets the Top Traders list holds, best
    evidence first. Copies of its rows' fields, never re-derived."""
    got = tw.top_wallets(chain=chain, period="all", min_evidence="MEASURED",
                         order_by="consistency", limit=tw.MAX_CANDIDATES,
                         offset=0, **LIST_ARGS) or {}
    rows = list(got.get("rows") or [])
    ev, qr = wq.EVIDENCE_RANK, wq.QUALITY_RANK

    def key(r):
        pnl = r.get("total_pnl_usd")
        return (ev.get(r.get("evidence_state") or "", -1),
                qr.get(r.get("trader_quality") or "", -1),
                pnl is not None, pnl if pnl is not None else 0.0)
    rows.sort(key=key, reverse=True)
    out = []
    try:
        from data import nicknames as _nn
        names = _nn.many([r.get("wallet") for r in rows[:LEADERS]]) or {}
    except Exception:                                        # noqa: BLE001
        names = {}
    for r in rows[:LEADERS]:
        out.append({
            "chain": r.get("chain"), "wallet": r.get("wallet"),
            "nickname": names.get(r.get("wallet")),
            "evidence_state": r.get("evidence_state"),
            "evidence_next": r.get("evidence_next"),
            "trader_quality": r.get("trader_quality"),
            # The verdicts the engine may add (follow, lifetime quality,
            # recent form): carried when the row has them, never invented.
            "follow_state": r.get("follow_state"),
            "lifetime_quality": r.get("lifetime_quality"),
            "recent_form": r.get("recent_form"),
            "form_90d": r.get("form_90d"),
            "why": [str(w) for w in (r.get("why_notable") or []) if w][:WHY_BULLETS],
            "graded_positions": r.get("graded_positions"),
            "closed_positions": r.get("closed_positions"),
            "graded_tokens": r.get("graded_tokens"),
            "days_covered": r.get("days_covered"),
            "data_confidence": r.get("data_confidence"),
            "total_pnl_usd": r.get("total_pnl_usd"),
            "characteristics": r.get("characteristics") or [],
        })
    return out


def _evidence(chain: str | None) -> dict:
    from services import top_wallets as tw
    from services import wallet_quality as wq
    # The whole examined set, every state, for the per-state breakdown and
    # the universe note. The rungs below read the LIST, not this.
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
    roll = {name: _rung_total(tw, chain, floor) for name, floor in ROLLUPS}
    uni = got.get("universe") or {}
    considered, qualified = uni.get("considered") or 0, uni.get("qualified") or 0
    complete = considered >= qualified
    return {
        "by_state": by_state, **roll,
        "links": {name: {"period": "all", "min_evidence": floor}
                  for name, floor in ROLLUPS},
        "leaders": _leaders(tw, wq, chain),
        "examined": len(rows), "qualified": qualified,
        "considered": considered, "complete": complete,
        "excluded_infrastructure": sum(1 for r in rows
                                       if r.get("excluded_from_rankings")),
        "built_at": uni.get("built_at"),
        "note": (f"From the ledger of the {considered} most active wallets with "
                 f"{tw.MIN_TRADES}+ recorded trades"
                 + ("" if complete else
                    f" ({qualified} qualified, so every count is a floor)")
                 + ". Each rung counts exactly the Top Traders list its tile "
                   "opens; exchanges and machinery are left out. A wallet "
                   "with fewer trades cannot reach MEASURED."),
    }


# ------------------------------------------------- characteristic lists --
#
# JSON_ is JSONB on Postgres, where a bare LIKE on the column is a type
# error; CAST(... AS TEXT) renders the array as text on both backends
# (`data-store.md`). The label is matched WITH its quotes, so RICH can never
# match inside another word.

def _like(label: str) -> str:
    return f'%"{label}"%'


def _label(label: str | None) -> str | None:
    from services import wallet_quality as wq
    lab = (label or "").strip().upper()
    return lab if lab in wq.CHARACTERISTICS else None


def _members_where(label: str, chain: str | None) -> tuple[str, list]:
    where, args = ["CAST(v.characteristics AS TEXT) LIKE ?"], [_like(label)]
    if chain:
        where.append("v.chain = ?")
        args.append(chain)
    return " AND ".join(where), args


def _characteristics(chain: str | None, total: int) -> dict:
    """Wallets per characteristic, over the stored verdicts, in ONE read."""
    from services import wallet_quality as wq
    labels = list(wq.CHARACTERISTICS)
    sums = ", ".join(
        f"SUM(CASE WHEN CAST(characteristics AS TEXT) LIKE ? THEN 1 ELSE 0 END)"
        f" AS c{i}" for i in range(len(labels)))
    where, args = ("WHERE chain = ?", [chain]) if chain else ("", [])
    row = engine.one(f"SELECT COUNT(*) AS n, {sums} FROM wallet_verdicts {where}",
                     tuple([_like(lab) for lab in labels] + args)) or {}
    has = ("EXISTS (SELECT 1 FROM trades t WHERE t.chain=w.chain "
           "AND t.wallet=w.address)")
    traded = engine.scalar(
        f"SELECT COUNT(*) FROM wallets w WHERE "
        + ("w.chain = ? AND " if chain else "") + has,
        tuple([chain] if chain else []), default=None)
    examined = int(row.get("n") or 0)
    traded = None if traded is None else int(traded)
    complete = traded is not None and examined >= traded
    return {**{lab.lower(): int(row.get(f"c{i}") or 0)
               for i, lab in enumerate(labels)},
            "examined": examined, "with_trades": traded, "of": total,
            "complete": complete,
            "note": ("Counted over the stored verdicts the quality engine "
                     "writes for every wallet with a recorded trade: dormant "
                     "against the wallet's own rhythm, fresh from its first "
                     "transaction, whale $100K+ and rich $20K+ from the "
                     "largest known figure (unknown is never small). Each "
                     "tile opens exactly the wallets it counts."
                     + ("" if complete else
                        f" {examined} of {traded if traded is not None else '?'} "
                        "wallets with trades have a verdict so far, so these "
                        "are floors."))}


@safe({"rows": [], "total": 0, "error": "the list could not be read"})
def members(label: str, chain: str | None = None, *, limit: int = 50,
            offset: int = 0, order: str = "evidence") -> dict:
    """The wallets whose STORED verdict carries `label` (DORMANT, FRESHIE,
    WHALE, RICH): the list behind the overview's tile, read from the same
    rows the tile counts. Stored reads only, two queries plus the nickname
    map, whatever the page size."""
    from services import wallet_quality as wq
    lab = _label(label)
    if not lab:
        return {"rows": [], "total": 0, "label": label,
                "error": f"label must be one of {list(wq.CHARACTERISTICS)}"}
    order = order if order in MEMBER_ORDERS else "evidence"
    where, args = _members_where(lab, chain)
    total = int(engine.scalar(
        f"SELECT COUNT(*) FROM wallet_verdicts v WHERE {where}",
        tuple(args), default=0) or 0)
    rank = " ".join(f"WHEN '{s}' THEN {i}" for s, i in wq.EVIDENCE_RANK.items())
    ev = f"CASE v.evidence_state {rank} ELSE -1 END"
    by = {"evidence": f"{ev} DESC, v.realised_usd IS NULL, v.realised_usd DESC",
          "worth": "w.worth_usd IS NULL, w.worth_usd DESC",
          "realised": "v.realised_usd IS NULL, v.realised_usd DESC",
          "recent": "w.last_seen IS NULL, w.last_seen DESC"}[order]
    lim = max(1, min(int(limit or 50), 5000))
    rows = engine.query(
        f"SELECT v.*, w.worth_usd AS worth_usd, w.worth_kind AS worth_kind, "
        f"w.first_seen AS first_seen, w.last_seen AS last_seen, "
        f"w.discovery_count AS observations, w.tx_count AS tx_count, "
        f"w.first_tx_ts AS first_tx_ts "
        f"FROM wallet_verdicts v LEFT JOIN wallets w "
        f"ON w.chain = v.chain AND w.address = v.wallet "
        f"WHERE {where} ORDER BY {by}, v.chain, v.wallet LIMIT ? OFFSET ?",
        tuple(args + [lim, max(0, int(offset or 0))])) or []
    try:
        from data import nicknames as _nn
        names = _nn.many([r.get("wallet") for r in rows]) or {}
    except Exception:                                        # noqa: BLE001
        names = {}
    out = []
    for r in rows:
        x = dict(r)
        for k in ("evidence_mark", "quality_version"):
            x.pop(k, None)
        for k in ("characteristics", "concerns"):
            got = engine.decode(x.get(k)) if isinstance(x.get(k), str) else x.get(k)
            x[k] = [str(v) for v in (got or []) if v] if isinstance(got, list) else []
        x["why"] = [w for w in (x.get("why") or "").split("; ") if w]
        x["history_complete"] = bool(x.get("history_complete"))
        x["nickname"] = names.get(x.get("wallet"))
        x["wallet"] = norm_address(x.get("chain") or "", x.get("wallet") or "")
        out.append(x)
    return {"rows": out, "total": total, "label": lab, "chain": chain,
            "order": order, "orders": list(MEMBER_ORDERS),
            "limit": lim, "offset": max(0, int(offset or 0)),
            "source": "stored quality verdicts (wallet_verdicts)",
            "note": ("Wallets whose stored verdict carries "
                     f"{lab}: the same rows the overview tile counts. A "
                     "wallet with no recorded trade has no verdict yet, and "
                     "a characteristic says what a wallet is, never how good "
                     "it is.")}


@safe({"ok": False, "reason": "the wallet overview could not be read"})
def overview(chain: str | None = None) -> dict:
    key = chain or ""
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    total = _registry_total(chain)
    try:
        from services import metric_methods as _mm
        methods = _mm.methods()
        source = _mm.SOURCE
    except Exception:                                        # noqa: BLE001
        methods, source = {}, None
    out = {"ok": True, "chain": chain, "observed": total,
           "evidence": _evidence(chain),
           "characteristics": _characteristics(chain, total),
           "source": source,
           "methods": {k: v for k, v in methods.items()
                       if k.startswith("evidence_") or k in (
                           "characteristics", "evidence_state",
                           "trader_quality", "graded_positions",
                           "data_confidence")},
           "built_at": int(time.time())}
    with _lock:
        _cache[key] = (time.time(), out)
    return out


def clear_cache() -> None:
    with _lock:
        _cache.clear()
