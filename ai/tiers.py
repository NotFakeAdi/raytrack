"""How significant is this alert, and does it deserve anything expensive?

The whole point is that **most alerts never reach a model**. The cheapest call
is the one not made, and a bot that pays for an explanation of every $300 buy
is a bot with an invoice and no extra insight. So a tier is computed from
things already in hand -- the labels the judge produced, the buy size, and the
wallet's scores if a profile happens to exist -- and nothing here fetches.

    L0  ignore              below the floor; no card
    L1  normal              a plain alert, exactly as before
    L2  interesting         deterministic enrichment only
    L3  high value          Claude optional
    L4  strong / unusual    Claude likely
    L5  critical            Claude plus security context

Two properties that matter more than the thresholds:

**Tiering never suppresses an alert that would have fired before.** L1 is the
existing behaviour and is the floor for anything the judge approved. A tier can
add enrichment; it cannot take a card away, because that would be Phase 4
quietly changing what Dormant, Freshie and Whale mean.

**The tier is advisory.** `should_enrich` can say yes and the enrichment can
still fail, and the alert goes out regardless.
"""
from __future__ import annotations

from audit import cardkit as _cardkit

L0, L1, L2, L3, L4, L5 = 0, 1, 2, 3, 4, 5

NAMES = {0: "ignore", 1: "normal", 2: "interesting", 3: "high value",
         4: "strong", 5: "critical"}

# Dollar thresholds for the size half of the judgement. Deliberately well above
# the watch floor: a $300 buy from a dormant wallet is a real alert and a
# perfectly ordinary one. BIG_BUY_USD is the card's FULL tier, READ from
# `cardkit.size_tier`'s own bar (owner, 2026-10-21: one size decider, no
# second threshold): the buy that earns L3 here is the buy that earns the
# full card, and moving one moves the other. ai/ may import audit/; audit/
# never imports ai/.
BIG_BUY_USD = _cardkit.SIZE_FULL
HUGE_BUY_USD = 25_000

# What the model layer is allowed to cost, per tier.
CLAUDE_FROM = L3          # below this, never
CLAUDE_DEEP_FROM = L4     # at or above this, the strong model


def classify(labels: list, *, buy_usd: float | None = None,
             scores: dict | None = None, chain: str = "solana",
             security: dict | None = None) -> dict:
    """Rank one alert. Returns the tier, why, and what may be spent on it."""
    have = set(labels or [])
    scores = scores or {}
    why: list[str] = []

    if not have:
        return _result(L0, ["nothing the judge would report"])

    tier = L1                      # anything the judge approved is at least L1
    why.append("the judge produced a label")

    dormant = bool(have & {"dormant_7d", "dormant_10d"})
    fresh = "fresh" in have
    whale = "whale" in have

    # Combinations are the point. A dormant whale is the thing this bot exists
    # to find, and it is worth more than either signal alone.
    if sum([dormant, fresh, whale]) >= 2:
        tier = max(tier, L3)
        why.append("two signals at once")
    elif whale or dormant:
        tier = max(tier, L2)
        why.append("a size or dormancy signal")

    if "dormant_10d" in have and whale:
        tier = max(tier, L4)
        why.append("a long-dormant wallet with size")

    if buy_usd and buy_usd >= HUGE_BUY_USD:
        tier = max(tier, L4)
        why.append(f"${int(buy_usd):,} buy")
    elif buy_usd and buy_usd >= BIG_BUY_USD:
        tier = max(tier, L3)
        why.append(f"${int(buy_usd):,} buy")

    # Scores lift a tier only when they were actually computed. A null score is
    # not evidence of anything and must not quietly become a reason.
    sm = (scores.get("smart_money") or {}).get("score")
    if sm is not None and sm >= 70:
        tier = max(tier, L4)
        why.append(f"smart-money score {sm:.0f}")
    bot = (scores.get("bot") or {}).get("score")
    if bot is not None and bot >= 80:
        # Lowered, not raised. A bot buying is a weaker signal for a reader,
        # and paying a model to explain it is paying for the obvious. Never
        # below L1 -- the alert still goes out.
        tier = max(L1, min(tier, L2))
        why.append(f"bot score {bot:.0f}; less interesting to a reader")

    if security and security.get("flag"):
        tier = L5
        why.append(f"security: {security.get('flag')}")

    return _result(tier, why)


def _result(tier: int, why: list) -> dict:
    return {
        "tier": tier,
        "name": NAMES[tier],
        "why": why,
        "enrich": tier >= L2,
        "claude": tier >= CLAUDE_FROM,
        "deep": tier >= CLAUDE_DEEP_FROM,
    }


def should_enrich(tier: dict) -> bool:
    """Deterministic enrichment -- scores, history, P&L -- costs a database
    read and no API call, so the bar is low."""
    return bool(tier and tier.get("enrich"))


def should_ask_claude(tier: dict) -> bool:
    return bool(tier and tier.get("claude"))
