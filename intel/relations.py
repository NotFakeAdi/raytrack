"""Links between wallets, and a standing refusal to over-read them.

Everything here answers one question -- are these two wallets related? -- and
the honest answer is almost always "there is no way to tell". Chain data can
show that two addresses were funded by the same wallet, bought the same token
in the same block, and were deployed by the same contract. It cannot show they
have the same owner, and this module never says they do.

The vocabulary is fixed for that reason. Relationships are `possible`,
`likely`, or `strong`, and even `strong` means "these behave as one operation",
never "this is one person". `CONFIRMED` does not exist as a value.

Three rules the code enforces rather than documents:

**A shared exchange funder is not a relationship.** Binance funds millions of
wallets. `funding.is_exchange` marks them and `shared_funder` refuses them
outright -- not scored low, refused, because a low score reads as a small
amount of evidence rather than as none.

**A funder's fan-out is part of the evidence.** Sharing a funder that has
funded four wallets is a strong signal. Sharing one that has funded four
thousand is not, and the same relationship kind covers both, so the number
travels with it.

**Only a funder that is plausibly a person's wallet relates anybody.** An
airdrop distributor, a program or an unlisted exchange-like hub is refused
the same way a named exchange is (`intel/funder_kind.py`).

**Co-trading needs coincidence, not overlap.** Thousands of wallets buy the
same token in a day; that is what a token trading looks like. What is unusual
is buying the same tokens within seconds, repeatedly. The window is tight and
the repetition requirement is real.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address

from . import funding

# The tightest window in which two buys of the same token count as coincident.
# Sixty seconds: long enough to survive block timing across two chains' worth
# of clock skew, short enough that ordinary interest in the same token does not
# qualify.
CO_TRADE_WINDOW = 60

# How many coincidences before it stops being coincidence. One shared buy is
# nothing -- it is a token having a good minute.
CO_TRADE_MIN = 3

# Above this fan-out, a shared funder tells you nothing about any pair.
FUNDER_FAN_OUT_MAX = 25

LEVELS = ("possible", "likely", "strong")


def _pair(chain: str, a: str, b: str) -> tuple:
    """Ordered, so one relationship is one row rather than two that disagree.

    Normalised per CHAIN, never lower-cased blindly (.197). This module used
    `.lower()` on every address it touched, which is right for EVM and
    destroys a Solana address: base58 is case-sensitive, so every Solana
    relationship was WRITTEN under a spelling no reader could ever match --
    `between`, `clusters_for` and the wallet page all look the row up by the
    real address. The rows were there and unreachable, on the chain that
    carries almost all of this bot's traffic. `data/models.py :: norm_address`
    is the one place that knows which chains may be folded.
    """
    x, y = norm_address(chain, a), norm_address(chain, b)
    return (x, y) if x <= y else (y, x)


def record(chain: str, a: str, b: str, kind: str, score: float,
           confidence: str, evidence: dict) -> None:
    """One relationship row. `score` is 0-100, normalised here (.197).

    Two callers wrote two different units into this one column: this module's
    own `co_trading` and `shared_funder` write 10-100, and
    `services/wallet_intel.py :: derive_cotrading` writes a saturating
    0.25-0.75 -- for the SAME primary key (chain, wallet_a, wallet_b, kind),
    so whichever ran last decided what the number meant. Every reader sorts
    and bands on it, and 0.75 sorts below 10. The unit is settled at the
    writer rather than in each caller, because there are two callers and only
    one of them can be checked by reading a file.
    """
    if not a or not b or norm_address(chain, a) == norm_address(chain, b):
        return
    score = float(score)
    if 0.0 < score <= 1.0:
        score *= 100.0
    score = round(max(0.0, min(100.0, score)), 1)
    wa, wb = _pair(chain, a, b)
    now = int(time.time())
    # `updated_at` moves every time the link is re-derived, so it says when
    # the row was last touched and NOT when the link was first drawn -- which
    # is why the point-in-time layer can only ever read this table as
    # PARTIAL. `first_observed` is the stamp that does answer it, written
    # once and never moved: the DO UPDATE clause deliberately leaves it
    # alone. .211 added the column and no writer, so it stayed NULL on every
    # row including new ones.
    #
    # `derivation_version` records WHICH RULE drew it. A relationship drawn
    # by one version of the curve and one drawn by the next are not the same
    # claim, and a reader comparing them without knowing that is comparing
    # two things.
    engine.execute(
        "INSERT INTO wallet_relationships(chain,wallet_a,wallet_b,kind,score,"
        "confidence,evidence,updated_at,first_observed,derivation_version) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,wallet_a,wallet_b,kind) DO UPDATE SET "
        "score=excluded.score, confidence=excluded.confidence, "
        "evidence=excluded.evidence, updated_at=excluded.updated_at, "
        "derivation_version=excluded.derivation_version",
        (chain, wa, wb, kind, score, confidence,
         engine.encode(evidence), now, now, DERIVATION_VERSION), write=True)


# Bumped when a rule that DRAWS a relationship changes. Two links written
# under different versions are different claims, and the column is how a
# later reader can tell without guessing from a date. 2: only a funder of
# kind WALLET draws one (`intel/funder_kind.py`, the 2026-10-14 report).
DERIVATION_VERSION = 2

# "Ask the store" -- distinct from a caller passing kind=None (unread).
_ASK = object()


def funder_strength(chain: str, src: str, fan_out: int,
                    kind=_ASK) -> dict | None:
    """What sharing THIS funder is worth, or None when it is worth nothing.

    The one place the curve lives. It is read by the pairwise check below and
    by the derivation pass that populates the graph, and those two answering
    differently about the same funder is the drift this repo keeps paying
    for -- two callers already did exactly that to `score`'s units (.197).

    Tighter fan-out is stronger evidence, and the curve is deliberately
    steep: two wallets out of three from one funder is close to conclusive;
    two out of twenty-five is a hint. A NAMED service is refused outright
    rather than scored down, because half of an exchange's customers share a
    funder and that says nothing about any of them.

    And only a funder whose KIND is WALLET relates anybody (owner,
    2026-10-14: "see if it's actually a real wallet or a universal airdrop
    wallet, or a potential exchange wallet"). A pass hands in the kind it
    classified in one batch (`funder_kind.Memo`); a caller that passes
    nothing gets it read here, so no caller can forget to ask. An unread
    kind (None) is refused: "could not tell" never draws a link.
    """
    addr = norm_address(chain, src or "")
    if not addr or funding.is_exchange(chain, addr):
        return None
    n = int(fan_out or 0)
    if n < 2 or n > FUNDER_FAN_OUT_MAX:
        return None
    from . import funder_kind
    if kind is _ASK:
        kind = funder_kind.classify(chain, addr).get("kind")
    if kind != funder_kind.WALLET:
        return None
    score = max(10.0, 100.0 * (1.0 - (n - 2) / float(FUNDER_FAN_OUT_MAX)))
    level = "strong" if n <= 4 else "likely" if n <= 12 else "possible"
    return {"kind": "shared_funder", "score": round(score, 1),
            "confidence": level,
            "evidence": {"funder": addr, "funder_fan_out": n,
                         "funder_kind": funder_kind.WALLET,
                         "note": "same funder; not proof of common ownership"}}


def forget_pairs(chain: str, pairs: list, kind: str = "shared_funder") -> int:
    """Delete relationship rows a rule no longer draws. This module is the
    table's one writer, so the removal lives beside `record`."""
    rows = [(chain, *_pair(chain, a, b), kind) for a, b in pairs or ()]
    if rows:
        for i in range(0, len(rows), 200):
            engine.executemany(
                "DELETE FROM wallet_relationships WHERE chain=? AND "
                "wallet_a=? AND wallet_b=? AND kind=?", rows[i:i + 200])
    return len(rows)


def restamp(chain: str, pairs: list, kind: str = "shared_funder") -> int:
    """Mark rows re-checked under this DERIVATION_VERSION: a link that
    survived the new rule is the new rule's claim, not the old one's."""
    rows = [(DERIVATION_VERSION, chain, *_pair(chain, a, b), kind)
            for a, b in pairs or ()]
    for i in range(0, len(rows), 200):
        engine.executemany(
            "UPDATE wallet_relationships SET derivation_version=? WHERE "
            "chain=? AND wallet_a=? AND wallet_b=? AND kind=?",
            rows[i:i + 200])
    return len(rows)


def forget_funder(chain: str, src: str) -> list:
    """Remove the shared-funder rows ONE funder drew, now that it is refused
    (it became a distributor, or a crowd). Returns the pairs removed.

    Its earliest FUNDER_FAN_OUT_MAX children by first edge are every wallet
    it could have related while it was still small enough to relate anybody;
    a row is removed only when its evidence names THIS funder. A pair has
    ONE shared-funder row, so a pair a second, real wallet also funded loses
    it too -- the caller redraws those wallets' WALLET funders
    (`wallet_intel.redraw_funders_of`, the funder-rule review).
    """
    src = norm_address(chain, src or "")
    kids = [r["dst"] for r in engine.query(
        "SELECT dst, MIN(id) AS first FROM funding_edges WHERE chain=? "
        "AND src=? AND dst IS NOT NULL GROUP BY dst ORDER BY MIN(id) LIMIT ?",
        (chain, src, FUNDER_FAN_OUT_MAX)) or []]
    if len(kids) < 2:
        return []
    marks = ",".join("?" for _ in kids)
    rows = engine.query(
        f"SELECT wallet_a, wallet_b, evidence FROM wallet_relationships "
        f"WHERE chain=? AND kind='shared_funder' AND wallet_a IN ({marks}) "
        f"AND wallet_b IN ({marks})", (chain, *kids, *kids)) or []
    gone = [(r["wallet_a"], r["wallet_b"]) for r in rows
            if (engine.decode(r.get("evidence")) or {}).get("funder") == src]
    forget_pairs(chain, gone)
    return gone


def shared_funder(chain: str, a: str, b: str) -> dict | None:
    """Were these two funded by the same non-exchange wallet?

    Returns None when there is no shared funder, when the shared funder is an
    exchange, or when it has funded so many wallets that sharing it is
    unremarkable. All three are "no relationship", and none of them is a weak
    one.
    """
    fa = funding.first_funder(chain, a)
    fb = funding.first_funder(chain, b)
    if not fa or not fb:
        return None
    if not fa.get("src") or norm_address(chain, fa["src"]) != norm_address(
            chain, fb.get("src") or ""):
        return None
    src = norm_address(chain, fa["src"])
    if fa.get("is_exchange"):
        return None            # refused, not scored down
    got = funder_strength(chain, src, funding.fan_out(chain, src))
    if got:
        got["evidence"]["note"] = ("same first funder; not proof of common "
                                   "ownership")
    return got


def co_trading(chain: str, a: str, b: str, *, window: int = CO_TRADE_WINDOW,
               minimum: int = CO_TRADE_MIN) -> dict | None:
    """Did they repeatedly buy the same tokens within seconds of each other?

    Counts DISTINCT tokens, not events: one token bought together five times is
    one coincidence repeated, which is far weaker than five different tokens
    bought together once each. Counting rows would let a single busy pair look
    like a fleet.
    """
    rows = engine.query(
        "SELECT ta.token AS token, MIN(ABS(ta.ts - tb.ts)) AS gap "
        "FROM trades ta JOIN trades tb "
        "  ON ta.token = tb.token AND ta.chain = tb.chain "
        " AND ta.side = tb.side AND ABS(ta.ts - tb.ts) <= ? "
        "WHERE ta.chain=? AND ta.wallet=? AND tb.wallet=? AND ta.side='buy' "
        "GROUP BY ta.token",
        (window, chain, norm_address(chain, a), norm_address(chain, b)))
    if len(rows) < minimum:
        return None
    gaps = [int(r["gap"] or 0) for r in rows]
    tightness = 1.0 - (sum(gaps) / len(gaps)) / float(window)
    score = min(100.0, 40 + 12 * len(rows) + 30 * max(0.0, tightness))
    level = ("strong" if len(rows) >= 8 and tightness > 0.7
             else "likely" if len(rows) >= 5 else "possible")
    return {"kind": "co_trading", "score": round(score, 1), "confidence": level,
            "evidence": {"tokens": len(rows),
                         "median_gap_seconds": sorted(gaps)[len(gaps) // 2],
                         "window": window,
                         "note": "coincident entries; behaviour, not ownership"}}


def same_deployer(chain: str, a: str, b: str) -> dict | None:
    """Both wallets deployed by the same address.

    Strong, because deployment is deliberate: nobody deploys a contract wallet
    for a stranger. Still stops short of ownership -- a deployer can be a
    service.
    """
    rows = engine.query(
        "SELECT address, deployer FROM contracts WHERE chain=? AND "
        "address IN (?,?) AND deployer IS NOT NULL",
        (chain, norm_address(chain, a), norm_address(chain, b)))
    if len(rows) < 2:
        return None
    deployers = {r["deployer"] for r in rows if r.get("deployer")}
    if len(deployers) != 1:
        return None
    return {"kind": "same_deployer", "score": 85.0, "confidence": "strong",
            "evidence": {"deployer": next(iter(deployers)),
                         "note": "same deployer; a deployer may be a service"}}


def between(chain: str, a: str, b: str) -> list[dict]:
    """Every relationship that holds between two wallets, each with its reason.

    Stored as found. Several kinds between one pair is the interesting case --
    "same funder AND coincident entries" is much stronger than either alone --
    and keeping them as separate rows is what lets a reader see that, rather
    than being handed one blended number.
    """
    found = []
    for fn in (shared_funder, co_trading, same_deployer):
        try:
            got = fn(chain, a, b)
        except Exception:
            got = None
        if got:
            found.append(got)
            record(chain, a, b, got["kind"], got["score"], got["confidence"],
                   got["evidence"])
    return found


def strength(relations: list[dict]) -> dict:
    """One summary of several relationships, without losing the parts.

    The combined level is raised only by INDEPENDENT mechanisms. Two kinds
    agreeing is real corroboration; one kind with a high score is still one
    observation, and treating a single strong signal as if it were two is how a
    coincidence becomes an accusation.
    """
    if not relations:
        return {"level": "none", "score": 0.0, "reasons": [],
                "note": "no link found"}
    best = max(r["score"] for r in relations)
    kinds = {r["kind"] for r in relations}
    level = max((r["confidence"] for r in relations),
                key=lambda c: LEVELS.index(c) if c in LEVELS else -1)
    if len(kinds) >= 2 and level == "likely":
        level = "strong"
    return {
        "level": level,
        "score": round(min(100.0, best + 10 * (len(kinds) - 1)), 1),
        "reasons": sorted(kinds),
        "detail": relations,
        # Repeated at every layer because it is the thing most likely to be
        # dropped on the way to a card.
        "note": "behavioural association, not evidence of common ownership",
    }


# ------------------------------------------------------------- clusters ---

def cluster_from_funder(chain: str, funder: str, *,
                        max_size: int = 200, kind=_ASK) -> dict | None:
    """The wallets one funder created, as a conservative group.

    Refused for exchanges and for funders above the fan-out limit, exactly as
    `shared_funder` is: a group of four thousand wallets sharing a hot wallet
    is not a fleet, it is an exchange's customer list. And, like it, refused
    for any funder whose kind is not WALLET -- an airdrop distributor's
    recipients are its customers too (`funder_kind`).
    """
    src = norm_address(chain, funder)
    if not src or funding.is_exchange(chain, src):
        return None
    n = funding.fan_out(chain, src)
    if n < 2 or n > FUNDER_FAN_OUT_MAX:
        return None
    from . import funder_kind
    if kind is _ASK:
        kind = funder_kind.classify(chain, src).get("kind")
    if kind != funder_kind.WALLET:
        return None
    rows = engine.query(
        "SELECT DISTINCT dst FROM funding_edges WHERE chain=? AND src=? "
        "LIMIT ?", (chain, src, max_size))
    members = [r["dst"] for r in rows]
    if len(members) < 2:
        return None
    level = "strong" if n <= 4 else "likely" if n <= 12 else "possible"
    return {"kind": "funded_group", "members": members, "size": len(members),
            "score": round(max(10.0, 100.0 * (1 - (n - 2) / FUNDER_FAN_OUT_MAX)), 1),
            "confidence": level,
            "evidence": {"funder": src, "fan_out": n,
                         "note": "wallets funded by one non-exchange address"}}


def save_cluster(chain: str, cluster: dict) -> int | None:
    now = int(time.time())
    cid = engine.returning_id(
        "INSERT INTO wallet_clusters(chain,kind,score,confidence,evidence,"
        "size,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
        (chain, cluster["kind"], cluster.get("score"),
         cluster.get("confidence", "possible"),
         engine.encode(cluster.get("evidence")), cluster.get("size", 0),
         now, now))
    if not cid:
        return None
    for w in cluster.get("members") or []:
        # `observed_at` is when THIS BOT saw the wallet in this cluster.
        # Without it the row had no timestamp of any kind, so "was this
        # wallet in that cluster in March" had no stored answer at all and
        # the point-in-time layer had to refuse the table outright. DO
        # NOTHING on conflict keeps the FIRST stamp, which is the one that
        # answers the question -- a re-write would move membership forward
        # every time the cluster was re-derived.
        engine.execute(
            "INSERT INTO cluster_members(cluster_id,chain,wallet,role,"
            "observed_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT (cluster_id,chain,wallet) DO NOTHING",
            (cid, chain, norm_address(chain, w), "member", now), write=True)
    return cid


def drop_clusters(ids: list) -> int:
    """Delete funding-cluster snapshots (and their members) a rule no longer
    draws -- `save_cluster`'s other half, so the tables keep one writer."""
    ids = [int(i) for i in ids or () if i is not None]
    for i in range(0, len(ids), 200):
        part = [(x,) for x in ids[i:i + 200]]
        engine.executemany("DELETE FROM cluster_members WHERE cluster_id=?",
                           part)
        engine.executemany("DELETE FROM wallet_clusters WHERE id=?", part)
    return len(ids)


def clusters_for(chain: str, wallet: str) -> list[dict]:
    return engine.query(
        "SELECT c.id, c.kind, c.score, c.confidence, c.size, c.evidence "
        "FROM wallet_clusters c JOIN cluster_members m ON m.cluster_id = c.id "
        "WHERE c.chain=? AND m.wallet=? ORDER BY c.score DESC",
        (chain, norm_address(chain, wallet)))
