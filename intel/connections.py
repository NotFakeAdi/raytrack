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

from . import funder_kind, funding

try:
    from data import engine
    from data import store as datastore
except Exception:                                   # pragma: no cover
    engine = datastore = None

# A funder that has paid this many addresses is behaving like an exchange
# whether or not it is on the list. The list can only ever hold the hot wallets
# somebody has bothered to identify; this catches the rest. ONE number with
# the funder classifier's EXCHANGE threshold, so the two cannot drift.
MAX_FANOUT = funder_kind.EXCHANGE_FAN_OUT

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


_READ = object()     # "read it yourself" -- distinct from a caller's None


def _excluded(chain: str, address: str, info=_READ) -> str | None:
    """Why this address cannot carry a relationship, or None if it can.

    `info` is the address's STORED funder verdict (`funder_kind.stored`:
    live fan-out + the kind the worker's passes wrote). `for_wallet` reads
    it for every address it may print in ONE batched round trip; calling a
    query per candidate turned a two-query alert path into a twelve-query
    one -- measured, and exactly the N+1 the escalation rule exists to
    prevent. And it is READ, never classified: classifying here doubled the
    escalated path's round trips (the funder-rule review: 24 against 12).
    """
    if not address:
        return "no address"
    if _listed_exchange(chain, address):
        return "known exchange"
    if info is _READ:
        from data.models import norm_address
        addr = norm_address(chain, address)
        info = funder_kind.stored(chain, [addr]).get(addr)
    v = info or {}
    n = int(v.get("fan_out") or 0)
    if n > MAX_FANOUT:
        return f"funded at least {n:,} addresses — behaves like an exchange"
    # An airdrop distributor, a program, a labelled or flagged service, a
    # crowd: not a person, so neither its children nor its payments relate
    # anybody (`funder_kind`, the 2026-10-14 report). A funder of two or
    # more with no kind stored under this rule is "not classified yet" --
    # could not tell never draws a link.
    k = v.get("kind")
    if k != funder_kind.WALLET and (n >= 2 or k is not None):
        return funder_kind.not_counted(k)
    return None


def _first_with_kind(chain: str, me: str) -> dict | None:
    """`funding.first_funder` and that funder's stored verdict in ONE round
    trip (the alert path's budget): the earliest edge into `me`, its
    source's live fan-out and its `funder_kinds` row."""
    r = engine.one(
        "SELECT e.src AS src, e.usd AS usd, e.ts AS ts, e.tx_hash AS tx_hash, "
        "e.confidence AS confidence, e.is_exchange AS is_exchange, "
        "(SELECT COUNT(DISTINCT x.dst) FROM funding_edges x WHERE "
        "x.chain=e.chain AND x.src=e.src) AS n, k.kind AS kind, "
        "k.rule AS rule, k.why AS why, k.fan_out AS fan_out, "
        "k.rule_version AS rule_version, k.computed_at AS computed_at "
        "FROM funding_edges e LEFT JOIN funder_kinds k ON k.chain=e.chain "
        "AND k.address=e.src WHERE e.chain=? AND e.dst=? "
        "ORDER BY e.ts ASC LIMIT 1", (chain, me))
    return r


def _siblings_with_kind(chain: str, src: str) -> list[dict]:
    """The other wallets one funder paid, each with ITS live fan-out and
    stored kind, in ONE round trip -- so the exclusion check on them costs
    nothing more."""
    return engine.query(
        "SELECT s.dst AS dst, COALESCE(a.n, 0) AS n, k.kind AS kind, "
        "k.rule AS rule, k.why AS why, k.fan_out AS fan_out, "
        "k.rule_version AS rule_version, k.computed_at AS computed_at "
        "FROM (SELECT DISTINCT dst FROM funding_edges WHERE chain=? AND "
        "src=? AND is_exchange=0 LIMIT 60) s "
        "LEFT JOIN (SELECT src, COUNT(DISTINCT dst) AS n FROM funding_edges "
        "WHERE chain=? AND src IN (SELECT dst FROM funding_edges WHERE "
        "chain=? AND src=?) GROUP BY src) a ON a.src = s.dst "
        "LEFT JOIN funder_kinds k ON k.chain=? AND k.address=s.dst",
        (chain, src, chain, chain, src, chain)) or []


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
    # Every address this view may print or lean on, with its STORED funder
    # verdict -- filled by the reads that already happen (the first funder,
    # its siblings) and ONE batched read for the rest. Never classified
    # here (`funder_kind.stored` / `from_stored`).
    info: dict[str, dict] = {}

    def remember(addr: str, row: dict | None) -> None:
        if addr and addr not in info:
            flagged = funder_kind.flag_labels(chain, [addr])
            info[addr] = funder_kind.from_stored(
                chain, addr, (row or {}).get("n") or 0, row,
                flagged.get(addr, ()))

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
            "sent this wallet its funding"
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
    # The first funder and its stored KIND in one round trip: an airdrop
    # distributor's recipients are strangers, not siblings (the 2026-10-14
    # report), and the alert path reads the kind the worker stored.
    first = _first_with_kind(chain, me)
    src = (first or {}).get("src")
    if src:
        remember(src, first)
    why_not = _excluded(chain, src, info.get(src)) if src \
        else "no funder recorded"
    if src and not why_not and not (first or {}).get("is_exchange"):
        for sib in _siblings_with_kind(chain, src):
            remember(sib["dst"], sib)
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
    rels = engine.query(
        "SELECT wallet_a, wallet_b, kind, score, confidence, evidence FROM "
        "wallet_relationships WHERE chain=? AND (wallet_a=? OR wallet_b=?)",
        (chain, me, me)) or []
    rel_funder = {}
    for r in rels:
        if r.get("kind") == "shared_funder":
            rel_funder[id(r)] = (engine.decode(r.get("evidence")) or {}).get(
                "funder")

    # ONE batched read for every address not already known: the candidates
    # about to be ranked and the funders stored relationship rows name.
    need = [a for a in list(found) + [
        r["wallet_b"] if r["wallet_a"] == me else r["wallet_a"] for r in rels
    ] + [f for f in rel_funder.values() if f] if a and a not in info]
    if need:
        info.update(funder_kind.stored(chain, need))

    for r in rels:
        other = r["wallet_b"] if r["wallet_a"] == me else r["wallet_a"]
        if _listed_exchange(chain, other):
            continue
        if r.get("kind") == "shared_funder":
            # A row an older rule drew, through a funder that is now a
            # distributor (or flagged, or unclassified), draws nothing.
            f = rel_funder.get(id(r))
            if not f or _excluded(chain, f, info.get(f)):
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

    # The fan-out and kind check on the ranked rows, from what was read
    # above in batches -- no query per row. An unlisted hot wallet that has
    # funded four thousand addresses is an exchange whether or not anybody
    # has named it.
    passed = [row for row in out
              if not _excluded(chain, row["wallet"], info.get(row["wallet"]))]
    out = passed[:limit]

    return {
        "available": True,
        "checked": True,
        "related": out,
        "found": len(out),
        # Counted BEFORE the cut to `limit` (the review, 2026-10-21): a card
        # printed "Linked 5 wallets" off the five it was handed, a floor
        # said as a total. Free -- the same rows, already checked above.
        "found_total": len(passed),
        "strong_total": sum(1 for r in passed if r.get("level") == "strong"),
        # The wallet's FIRST funder and the kind the worker STORED for it,
        # from the read above -- no second query. A $5k+ card's Signals box
        # says who funded the buyer (owner, 2026-10-21); `kind` None is "not
        # classified yet", which a card leaves unsaid.
        # With the funding edge's own facts from the same row (owner,
        # 2026-10-28, on a $10k card: "cant go on funded by wallet or tx"):
        # the card links the funder and its funding transaction.
        "funder": ({"address": src,
                    "kind": (info.get(src) or {}).get("kind"),
                    "usd": (first or {}).get("usd"),
                    "ts": (first or {}).get("ts"),
                    "tx": (first or {}).get("tx_hash")}
                   if src else None),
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
    # The first funder with its live fan-out and STORED kind, one round trip
    # (it was first_funder + fan_out: two).
    first = _first_with_kind(chain, me)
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
        fan = int(first.get("n") or 0)
        v = funder_kind.from_stored(
            chain, src, fan, first,
            funder_kind.flag_labels(chain, [src]).get(src, ()))
        kind = v.get("kind")
        if fan > MAX_FANOUT:
            score -= 25.0
            say(f"that funder has backed at least {fan:,} addresses, so it "
                f"behaves like an exchange", "−")
        elif kind not in (funder_kind.WALLET, None):
            # The sibling of the linked-wallets rule (2026-10-14): a small
            # fan-out from an airdrop distributor is not "a small set", it
            # is strangers it paid.
            score -= 10.0
            say(f"that funder is {funder_kind.WORDS.get(kind)} "
                f"({v.get('why')}), so its other recipients are not a group",
                "−")
        elif 1 < fan <= 25 and kind == funder_kind.WALLET:
            score += 15.0
            say(f"that funder has backed at least {fan} stored addresses — "
                f"a small set rather than a crowd", "+")
        elif 1 < fan <= 25:
            say(f"that funder has backed at least {fan} stored addresses; "
                f"what kind of funder it is is not classified yet", "·")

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
