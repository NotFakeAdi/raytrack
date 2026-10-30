"""Which other wallets is this one actually connected to?

Built on the relationships the engine already derived (`intel/relations.py`,
`wallet_intel.derive_cotrading`) and on entering the same tokens at the same
moment, rather than beside them -- those already hold the rules about what a
relationship is, and a second opinion on that question is the drift this
package keeps warning about. What this adds is the per-wallet view a card
needs: rank the other wallets, attach the evidence, and say how much of it
there is.

Funding-based evidence (who paid whom, shared funders) was removed entire
with the funding tables (owner, 2026-10-30: "remove funding links and token
transfers completely from raytrack").

**An exchange is not a connection.** A known service is never a related
wallet (`audit.known_services.is_service`).

**One coincidence is not a connection.** Two wallets buying the same token on
the same day is a token being popular. `WEIGHTS` weights each kind of
evidence and requires repetition before it will call anything strong, and the
levels stop at `strong` -- there is no `confirmed`, and nothing here ever says
two wallets have the same owner, because nothing available can establish that.
"""
from __future__ import annotations

from audit.known_services import is_service

try:
    from data import engine
    from data import store as datastore
except Exception:                                   # pragma: no cover
    engine = datastore = None

# Two wallets entering the same token inside this window is the co-trading
# signal. Wide enough to survive block timing, narrow enough that it is not
# "both bought it this week".
CO_WINDOW = 180

# How much each kind of evidence is worth, and what it is called.
WEIGHTS = {
    "co_trading": 14.0,       # per token entered together, capped below
    "same_deployer": 25.0,
}
CO_TRADE_CAP = 55.0           # repeated co-entry saturates; it is not linear

# One KIND of evidence, however often it repeats, cannot reach "strong".
#
# Five wallets sniping the same five launches co-enter constantly without being
# related -- that is a pattern in the tokens, not in the wallets. "Strong"
# means two independent kinds agree, which is a different and much harder
# thing for a coincidence to produce.
SINGLE_KIND_CEILING = 69.0

LEVELS = (("strong", 70.0), ("likely", 45.0), ("possible", 20.0))


def _ready() -> bool:
    return bool(engine and datastore and datastore.ready())


def _level(score: float) -> str:
    for name, floor in LEVELS:
        if score >= floor:
            return name
    return "weak"


def _safe(default):
    def wrap(fn):
        import functools

        @functools.wraps(fn)
        def inner(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:
                print(f"[connections.{fn.__name__}]", type(e).__name__,
                      str(e)[:110])
                return default() if callable(default) else default
        return inner
    return wrap


@_safe(lambda: {"available": False, "related": [], "reason": "unavailable"})
def for_wallet(chain: str, wallet: str, *, limit: int = 5) -> dict:
    """Other wallets this one is meaningfully connected to, ranked.

    Returns `available: False` with a reason when there is no store, and an
    EMPTY list with `checked: True` when there is one and nothing was found --
    those are different answers and a card must be able to tell them apart.
    """
    if not _ready():
        return {"available": False, "related": [],
                "reason": "no durable store, so relationships were not checked"}
    from data.models import norm_address
    me = norm_address(chain, wallet)

    found: dict[str, dict] = {}

    def add(other: str, kind: str, points: float, why: str, **extra):
        if not other or other == me or is_service(chain, other):
            return
        row = found.setdefault(other, {"wallet": other, "score": 0.0,
                                       "evidence": [], **extra})
        row["score"] += points
        row["evidence"].append({"kind": kind, "text": why})

    # --- entering the same tokens at the same moment ----------------------
    for row in _co_entries(chain, me):
        points = min(CO_TRADE_CAP, WEIGHTS["co_trading"] * row["tokens"])
        add(row["wallet"], "co_trading", points,
            f"entered {row['tokens']} of the same token"
            f"{'' if row['tokens'] == 1 else 's'} within "
            f"{CO_WINDOW // 60} minutes")

    # --- relationships the engine already derived -------------------------
    rels = engine.query(
        "SELECT wallet_a, wallet_b, kind, score, confidence, evidence FROM "
        "wallet_relationships WHERE chain=? AND (wallet_a=? OR wallet_b=?)",
        (chain, me, me)) or []
    for r in rels:
        other = r["wallet_b"] if r["wallet_a"] == me else r["wallet_a"]
        add(other, r["kind"], WEIGHTS.get(r["kind"], 15.0),
            f"{r['kind'].replace('_', ' ')} (recorded, {r['confidence']})")

    out = []
    for row in found.values():
        # One coincidence is not a connection. A single co-trading entry, and
        # nothing else, does not clear the floor -- that is a popular token,
        # not a relationship.
        if len(row["evidence"]) == 1 and row["evidence"][0]["kind"] == "co_trading" \
                and row["score"] < WEIGHTS["co_trading"] * 3:
            continue
        kinds = {e["kind"] for e in (row.get("evidence") or [])}
        cap = 100.0 if len(kinds) > 1 else SINGLE_KIND_CEILING
        row["score"] = round(min(cap, row["score"]), 1)
        row["kinds"] = sorted(kinds)
        row["level"] = _level(row["score"])
        out.append(row)
    out.sort(key=lambda r: -r["score"])
    passed = out
    out = passed[:limit]

    return {
        "available": True,
        "checked": True,
        "related": out,
        "found": len(out),
        # Counted BEFORE the cut to `limit` (the review, 2026-10-21): a card
        # printed "Linked 5 wallets" off the five it was handed, a floor
        # said as a total.
        "found_total": len(passed),
        "strong_total": sum(1 for r in passed if r.get("level") == "strong"),
        # Said explicitly so a card can print "no wallet relationship found"
        # rather than an empty section, which reads as broken.
        "reason": None if out else "no wallet relationship found",
        "note": "exchanges are excluded. Common ownership is never claimed.",
    }


@_safe([])
def _co_entries(chain: str, wallet: str) -> list[dict]:
    """Wallets that bought the same tokens within CO_WINDOW of this one.

    One query with a self-join rather than a loop over tokens: the loop is the
    N+1 that makes a relationship check too expensive to run on an alert.
    """
    return engine.query(
        "SELECT o.wallet AS wallet, COUNT(DISTINCT o.token) AS tokens "
        "FROM trades t JOIN trades o "
        "  ON o.chain=t.chain AND o.token=t.token AND o.side='buy' "
        " AND o.wallet<>t.wallet "
        " AND o.ts BETWEEN t.ts - ? AND t.ts + ? "
        "WHERE t.chain=? AND t.wallet=? AND t.side='buy' "
        "GROUP BY o.wallet ORDER BY tokens DESC LIMIT 20",
        (CO_WINDOW, CO_WINDOW, chain, wallet))
