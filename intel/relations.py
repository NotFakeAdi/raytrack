"""Links between wallets, and a standing refusal to over-read them.

Everything here answers one question -- are these two wallets related? -- and
the honest answer is almost always "there is no way to tell". Chain data can
show that two addresses bought the same token in the same block and were
deployed by the same contract. It cannot show they have the same owner, and
this module never says they do. (Funding-based links were removed entire,
owner 2026-10-30.)

The vocabulary is fixed for that reason. Relationships are `possible`,
`likely`, or `strong`, and even `strong` means "these behave as one operation",
never "this is one person". `CONFIRMED` does not exist as a value.

The rule the code enforces rather than documents:

**Co-trading needs coincidence, not overlap.** Thousands of wallets buy the
same token in a day; that is what a token trading looks like. What is unusual
is buying the same tokens within seconds, repeatedly. The window is tight and
the repetition requirement is real.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address


# The tightest window in which two buys of the same token count as coincident.
# Sixty seconds: long enough to survive block timing across two chains' worth
# of clock skew, short enough that ordinary interest in the same token does not
# qualify.
CO_TRADE_WINDOW = 60

# How many coincidences before it stops being coincidence. One shared buy is
# nothing -- it is a token having a good minute.
CO_TRADE_MIN = 3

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
    own `co_trading` writes 10-100, and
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
# later reader can tell without guessing from a date.
DERIVATION_VERSION = 2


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
    "same deployer AND coincident entries" is much stronger than either alone --
    and keeping them as separate rows is what lets a reader see that, rather
    than being handed one blended number.
    """
    found = []
    for fn in (co_trading, same_deployer):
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
