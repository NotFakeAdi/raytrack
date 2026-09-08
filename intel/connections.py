"""Which other wallets is this one actually connected to?

Built on `intel/relations.py` and `intel/funding.py` rather than beside them --
those already hold the rules about what a relationship is, and a second opinion
on that question is the drift this package keeps warning about. What this adds
is the per-wallet view a card needs: rank the other wallets, attach the
evidence, and say how much of it there is.

**An exchange is not a connection, and this is the whole point.**

    Wallet A → Binance → Wallet B

is not evidence that A and B are related. Binance funds millions of wallets;
sharing one is sharing a bank, and a relationship graph that counts it will
connect the entire chain to itself. Every path here is filtered on
`funding.is_exchange` and on the funder's fan-out, and the two are different
guards: the first catches the exchanges we know about, the second catches the
ones we do not -- an unlisted hot wallet that has funded four thousand
addresses is an exchange whether or not it is on a list.

**One coincidence is not a connection.** Two wallets buying the same token on
the same day is a token being popular. `CONFIDENCE` weights each kind of
evidence and requires repetition before it will call anything strong, and the
levels stop at `strong` -- there is no `confirmed`, and nothing here ever says
two wallets have the same owner, because nothing available can establish that.
"""
from __future__ import annotations

import time

from . import funding, relations

try:
    from data import engine
    from data import store as datastore
except Exception:                                   # pragma: no cover
    engine = datastore = None

# A funder that has paid this many addresses is behaving like an exchange
# whether or not it is on the list. The list can only ever hold the hot wallets
# somebody has bothered to identify; this catches the rest.
MAX_FANOUT = 200

# Two wallets entering the same token inside this window is the co-trading
# signal. Wide enough to survive block timing, narrow enough that it is not
# "both bought it this week".
CO_WINDOW = 180

# How much each kind of evidence is worth, and what it is called. Direct
# funding between two wallets is the strongest thing available: somebody sent
# money from one to the other, which is a fact rather than an inference.
WEIGHTS = {
    "direct_funding": 45.0,
    "shared_funder": 32.0,
    "co_trading": 14.0,       # per token entered together, capped below
    "same_deployer": 25.0,
    "cluster": 18.0,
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


def _listed_exchange(chain: str, address: str) -> bool:
    """The free half of the check: a set lookup, no database.

    Run on every candidate, because it costs nothing.
    """
    return bool(address) and funding.is_exchange(chain, address)


def _excluded(chain: str, address: str) -> str | None:
    """Why this address cannot carry a relationship, or None if it can.

    The fan-out half is a DATABASE QUERY, so it runs only on addresses that
    have already survived the free check and are about to be printed. Calling
    it per candidate turned a two-query alert path into a twelve-query one --
    measured, and exactly the N+1 the escalation rule exists to prevent.
    """
    if not address:
        return "no address"
    if _listed_exchange(chain, address):
        return "known exchange"
    try:
        n = funding.fan_out(chain, address)
    except Exception:                               # pragma: no cover
        return None
    if n and n > MAX_FANOUT:
        return f"funded {n:,} addresses — behaves like an exchange"
    return None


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
        if not other or other == me:
            return
        row = found.setdefault(other, {"wallet": other, "score": 0.0,
                                       "evidence": [], **extra})
        row["score"] += points
        row["evidence"].append({"kind": kind, "text": why})

    # --- direct funding, either direction ---------------------------------
    for edge in funding.funders_of(chain, me, limit=25):
        src = edge.get("src")
        if edge.get("is_exchange") or _listed_exchange(chain, src):
            continue
        add(src, "direct_funding", WEIGHTS["direct_funding"],
            f"sent this wallet its funding"
            + (f" ({_usd(edge.get('usd'))})" if edge.get("usd") else ""))
    for edge in engine.query(
            "SELECT dst, usd, ts FROM funding_edges WHERE chain=? AND src=? "
            "AND is_exchange=0 ORDER BY ts DESC LIMIT 25", (chain, me)):
        if _listed_exchange(chain, edge.get("dst")):
            continue
        add(edge["dst"], "direct_funding", WEIGHTS["direct_funding"],
            "this wallet funded it"
            + (f" ({_usd(edge.get('usd'))})" if edge.get("usd") else ""))

    # --- a shared non-exchange funder -------------------------------------
    first = funding.first_funder(chain, me)
    src = (first or {}).get("src")
    why_not = _excluded(chain, src) if src else "no funder recorded"
    if src and not why_not and not (first or {}).get("is_exchange"):
        for sib in engine.query(
                "SELECT DISTINCT dst FROM funding_edges WHERE chain=? AND "
                "src=? AND is_exchange=0 LIMIT 60", (chain, src)):
            add(sib["dst"], "shared_funder", WEIGHTS["shared_funder"],
                f"funded by the same wallet ({_short(src)})", funder=src)

    # --- entering the same tokens at the same moment ----------------------
    for row in _co_entries(chain, me):
        points = min(CO_TRADE_CAP, WEIGHTS["co_trading"] * row["tokens"])
        add(row["wallet"], "co_trading", points,
            f"entered {row['tokens']} of the same token"
            f"{'' if row['tokens'] == 1 else 's'} within "
            f"{CO_WINDOW // 60} minutes")

    # --- relationships the engine already derived -------------------------
    for r in engine.query(
            "SELECT wallet_a, wallet_b, kind, score, confidence FROM "
            "wallet_relationships WHERE chain=? AND (wallet_a=? OR wallet_b=?)",
            (chain, me, me)):
        other = r["wallet_b"] if r["wallet_a"] == me else r["wallet_a"]
        if _listed_exchange(chain, other):
            continue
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

    # The fan-out check, now, on the handful about to be shown rather than on
    # every candidate. An unlisted hot wallet that has funded four thousand
    # addresses is an exchange whether or not anybody has named it.
    kept = []
    for row in out:
        if len(kept) >= limit:
            break
        why_not = _excluded(chain, row["wallet"])
        if why_not:
            continue
        kept.append(row)
    out = kept

    return {
        "available": True,
        "checked": True,
        "related": out,
        "found": len(out),
        # Said explicitly so a card can print "no non-exchange relationship
        # found" rather than an empty section, which reads as broken.
        "reason": None if out else
                  "no non-exchange wallet relationship found",
        "note": "exchange funding is excluded — sharing Binance is sharing a "
                "bank, not a relationship. Common ownership is never claimed.",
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


@_safe(lambda: {"linked": 0, "pairs": 0, "note": None})
def among(chain: str, wallets: list[str]) -> dict:
    """How connected a GROUP of wallets is -- for cluster and scan cards.

    Answers "are these independent opinions or one", which is the difference
    between several smart wallets agreeing and one person with several keys.
    """
    uniq = sorted({w for w in wallets if w})
    if len(uniq) < 2 or not _ready():
        return {"linked": 0, "pairs": 0, "note": None}
    pairs = len(uniq) * (len(uniq) - 1) // 2
    linked, kinds = 0, set()
    for i, a in enumerate(uniq):
        for b in uniq[i + 1:]:
            for finder in (relations.shared_funder, relations.co_trading):
                got = finder(chain, a, b)
                if got:
                    linked += 1
                    kinds.add(got.get("kind") or finder.__name__)
                    break
    return {
        "pairs": pairs, "linked": linked, "kinds": sorted(kinds),
        "note": (f"{linked} of {pairs} wallet pairs here are linked by "
                 f"non-exchange evidence — treat these as fewer independent "
                 f"opinions than wallets") if linked else None,
    }


def _short(a: str | None) -> str:
    if not a:
        return "?"
    return f"{a[:6]}…{a[-4:]}" if len(a) > 14 else a


def _usd(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "?"
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}m"
    if v >= 1_000:
        return f"${v / 1_000:.1f}k"
    return f"${v:.0f}"


def freshness(chain: str, wallet: str, *, first_tx_ts: int | None = None,
              tx_count: int | None = None) -> dict:
    """How notable a NEW wallet is -- §16.

    "Recently created" is not a signal on its own; thousands of wallets are
    created every hour. What makes a fresh wallet interesting is where its
    money came from and what it did with it, and the difference between

        funded by Binance, buys $80 of something

    and

        funded $18k by a wallet that funds other buyers, takes a position
        forty seconds after them

    is the entire signal. This scores that difference.
    """
    out = {"confidence": None, "reasons": [], "funded_by": None,
           "funder_is_exchange": None, "available": False}
    if not _ready():
        out["reason"] = "no durable store, so funding was not checked"
        return out
    out["available"] = True

    from data.models import norm_address
    me = norm_address(chain, wallet)
    first = funding.first_funder(chain, me)
    score = 40.0

    def say(text, sign="·"):
        out["reasons"].append({"sign": sign, "text": text})

    if not first:
        say("no funding source recorded, so where its money came from is "
            "unknown", "?")
        out["confidence"] = None
        return out

    src = first.get("src")
    out["funded_by"] = src
    is_cex = bool(first.get("is_exchange")) or funding.is_exchange(chain, src)
    out["funder_is_exchange"] = is_cex

    if is_cex:
        # Not a mark against the wallet -- most people fund from an exchange.
        # It is the absence of a signal, and it must not be dressed as one.
        score = 25.0
        say("funded from an exchange, which is how most wallets start and "
            "tells us nothing about who is behind it", "−")
    else:
        score = 65.0
        say(f"funded by a non-exchange wallet ({_short(src)})", "+")
        fan = funding.fan_out(chain, src) or 0
        if 1 < fan <= 25:
            score += 15.0
            say(f"that funder has backed {fan} addresses — a small set rather "
                f"than a crowd", "+")
        elif fan > MAX_FANOUT:
            score -= 25.0
            say(f"that funder has backed {fan:,} addresses, so it behaves "
                f"like an exchange", "−")

    if first.get("usd"):
        usd = float(first["usd"])
        if usd >= 10_000:
            score += 12.0
            say(f"opened with {_usd(usd)}", "+")
        elif usd < 200:
            score -= 8.0
            say(f"opened with only {_usd(usd)}", "−")

    rel = for_wallet(chain, me, limit=3)
    if rel.get("related"):
        score += 12.0
        say(f"{len(rel['related'])} non-exchange wallet relationship"
            f"{'' if len(rel['related']) == 1 else 's'} already recorded", "+")
    out["connections"] = rel

    if tx_count is not None and tx_count <= 2:
        say(f"only {tx_count} transaction{'' if tx_count == 1 else 's'} in its "
            f"whole history", "·")

    out["confidence"] = round(max(0.0, min(100.0, score)), 1)
    out["verdict"] = ("notable" if out["confidence"] >= 65 else
                      "ordinary" if out["confidence"] >= 40 else "routine")
    return out
