"""How meaningful is THIS buy? Deterministic, explainable, 0-100.

Not "how big is it in dollars". A $500 buy is a rounding error against a $10M
market cap and a serious position against a $50k one, and the dollar figure is
identical in both. The card has been printing the dollar figure and leaving the
reader to do the division, which is exactly the question they cannot answer
without the market data the bot already has in hand.

Six dimensions, each scored 0-100 on its own and combined by weight:

    buy / market cap        how much of the token was bought
    buy / liquidity         how much of the tradable depth it took
    buy / 24h volume        how much of current flow it is
    buy / wallet worth      how much of their money they committed
    position                a first entry, or averaging into one already held
    entry timing            how early, against a basis that is named

**A dimension that cannot be read is DROPPED, never scored zero.** The weights
renormalise over what was present. A missing market cap must not drag a score
down -- that would make an unreadable token look insignificant, which is the
same failure as printing "no trading record found" about a wallet nobody looked
up. `inputs_used` and `inputs_missing` travel with the answer so a reader can
see the score is over four dimensions rather than six.

**Every ratio is log-scaled.** Buy sizes span six orders of magnitude and a
linear scale puts every ordinary buy in the bottom percent of the range, which
is a score that never moves. The anchors below are the two ends of what is
worth distinguishing, not the two ends of what is possible.

Nothing here fetches. Everything is arithmetic over numbers the judge already
had, so this cannot slow an alert down or fail in a way that costs a card.
"""
from __future__ import annotations

import math

# Each ratio dimension is (low, high): at or below `low` scores 0, at or above
# `high` scores 100, and everything between is linear in log10. The numbers are
# the range worth telling apart, chosen per dimension.
BANDS = {
    # 0.0005% of the cap is noise; 2% of it is somebody taking a real position.
    "mcap": (0.000005, 0.02),
    # 5% of tradable depth moves the price; 0.002% does not.
    "liquidity": (0.00002, 0.05),
    # 2% of a day's flow in one buy is a large share of what is happening.
    "volume": (0.00001, 0.02),
    # A quarter of a wallet is conviction; 0.2% is a click.
    "wallet": (0.002, 0.25),
}

WEIGHTS = {
    "mcap": 0.26,
    "liquidity": 0.22,
    "wallet": 0.16,
    "volume": 0.12,
    "position": 0.12,
    "timing": 0.12,
}

# A worth that is a FLOOR understates the wallet, which overstates buy/worth
# and would read as conviction the evidence does not support. The dimension is
# still used -- a floor is real information -- but it cannot alone say "huge
# commitment".
FLOOR_WORTH_CAP = 70.0

BANDS_TIMING = ((3600, 100.0, "under an hour old"),
                (6 * 3600, 85.0, "under six hours old"),
                (86400, 70.0, "under a day old"),
                (3 * 86400, 55.0, "a few days old"),
                (14 * 86400, 40.0, "a couple of weeks old"),
                (float("inf"), 25.0, "an established token"))


def _log_score(ratio: float | None, band: tuple) -> float | None:
    """Position of `ratio` inside a log band, as 0-100. None stays None."""
    if ratio is None or ratio <= 0:
        return None
    lo, hi = band
    if ratio <= lo:
        return 0.0
    if ratio >= hi:
        return 100.0
    return 100.0 * (math.log10(ratio) - math.log10(lo)) / (
        math.log10(hi) - math.log10(lo))


def _ratio(num: float | None, den: float | None) -> float | None:
    """A ratio, or None when the denominator is missing or not usable.

    A zero or negative denominator is UNKNOWN, not infinity. A token whose
    liquidity read as 0 has not got infinitely significant buys; it has an
    unreadable liquidity, and the dimension has to drop out.
    """
    if num is None or den is None:
        return None
    try:
        num, den = float(num), float(den)
    except (TypeError, ValueError):
        return None
    if den <= 0 or num <= 0:
        return None
    return num / den


def score(*, buy_usd: float | None, mcap: float | None = None,
          liquidity: float | None = None, volume24h: float | None = None,
          wallet_worth: float | None = None, worth_kind: str | None = None,
          held_before: bool | None = None, prior_txs: int | None = None,
          position_usd: float | None = None,
          token_age_sec: float | None = None,
          age_basis: str | None = None) -> dict:
    """Buy significance, with the arithmetic that produced it.

    Returns score (0-100 or None), confidence, the ratios, which inputs were
    used and which were missing, and one reason per dimension in the reader's
    units -- "0.06% of market cap", not "mcap 31".
    """
    if not buy_usd or buy_usd <= 0:
        # A buy with no dollar value is not a buy worth zero. It is a buy the
        # quote side would not price, which is a different sentence.
        return {"score": None, "confidence": "none",
                "reason_missing": "the buy could not be priced, so its size "
                                  "relative to anything is unknown",
                "ratios": {}, "inputs_used": [], "inputs_missing": ["buy_usd"],
                "reasons": [], "parts": {}}

    ratios = {
        "mcap": _ratio(buy_usd, mcap),
        "liquidity": _ratio(buy_usd, liquidity),
        "volume": _ratio(buy_usd, volume24h),
        "wallet": _ratio(buy_usd, wallet_worth),
    }

    parts: dict[str, float] = {}
    reasons: list[dict] = []
    missing: list[str] = []

    for name in ("mcap", "liquidity", "volume", "wallet"):
        v = _log_score(ratios[name], BANDS[name])
        if v is None:
            missing.append(name)
            continue
        if name == "wallet" and worth_kind not in ("exact", "priced"):
            # A floor cannot carry the top of this dimension. See FLOOR_WORTH_CAP.
            v = min(v, FLOOR_WORTH_CAP)
        parts[name] = round(v, 1)

    # Position: a first entry is the event. A top-up onto something already
    # held is real but is not the same news, and CLAUDE.md's rule about
    # unknown history applies -- when nothing read it, the dimension drops out
    # rather than assuming either.
    first = None
    if held_before is not None:
        first = not held_before
    elif prior_txs is not None:
        first = prior_txs == 0
    if first is None:
        missing.append("position")
    else:
        parts["position"] = 75.0 if first else 45.0

    if token_age_sec is None:
        missing.append("timing")
        age_label = None
    else:
        age_label = None
        for limit, val, label in BANDS_TIMING:
            if token_age_sec < limit:
                parts["timing"] = val
                age_label = label
                break

    # A score needs something to be relative TO.
    #
    # Renormalising over whatever is present is right for four dimensions and
    # nonsense for one: measured 2026-09-08, a buy with no market cap, no
    # liquidity, no volume and no wallet worth scored 75 -- "strong" -- purely
    # because it was a first entry, which says nothing about size at all. Two
    # dimensions minimum, and at least one of them has to compare the buy to
    # the market or the wallet. Below that the honest answer is that the buy
    # could not be put in context, which is what the card then says.
    relative = [k for k in parts if k in BANDS]
    if not relative or len(parts) < 2:
        return {"score": None, "confidence": "none",
                "reason_missing": _why_thin(relative, parts),
                "ratios": ratios, "inputs_used": sorted(parts),
                "inputs_missing": sorted(set(missing)),
                "reasons": [], "parts": parts, "first_entry": first}

    # Renormalised over what was actually present, so four dimensions produce a
    # four-dimension score rather than a six-dimension one with two zeros in it.
    total_w = sum(WEIGHTS[k] for k in parts)
    value = sum(parts[k] * WEIGHTS[k] for k in parts) / total_w

    # --- the reasons, in the reader's own units ---------------------------
    if ratios["mcap"] is not None:
        reasons.append(_reason(parts["mcap"],
                               f"{_pct(ratios['mcap'])} of market cap"))
    if ratios["liquidity"] is not None:
        reasons.append(_reason(parts["liquidity"],
                               f"{_pct(ratios['liquidity'])} of liquidity"))
    if ratios["volume"] is not None:
        reasons.append(_reason(parts["volume"],
                               f"{_pct(ratios['volume'])} of 24h volume"))
    if ratios["wallet"] is not None:
        basis = "" if worth_kind in ("exact", "priced") else " (worth is a floor)"
        reasons.append(_reason(parts["wallet"],
                               f"{_pct(ratios['wallet'])} of what the wallet "
                               f"holds{basis}"))
    if first is not None:
        reasons.append(_reason(parts["position"],
                               "a first position in this token" if first
                               else "adding to a position already held"))
    if age_label:
        basis = age_basis or "the pool's creation time"
        reasons.append(_reason(parts["timing"],
                               f"bought into {age_label}", basis))

    # Confidence is about the EVIDENCE, not the score. Four good dimensions
    # deserve more trust than six ropey ones.
    used = sorted(parts)
    strong = len(used)
    if strong >= 5 and worth_kind in ("exact", "priced"):
        confidence = "high"
    elif strong >= 3:
        confidence = "medium"
    else:
        confidence = "low"

    return {
        "score": round(value, 1),
        "band": band(value),
        "confidence": confidence,
        "ratios": {k: (round(v, 8) if v is not None else None)
                   for k, v in ratios.items()},
        "parts": parts,
        "inputs_used": used,
        "inputs_missing": sorted(set(missing)),
        "reasons": reasons,
        "first_entry": first,
        # So a card can label the buy/wallet ratio without re-deriving the
        # rule. A floor understates the wallet and overstates the ratio.
        "worth_exact": worth_kind in ("exact", "priced"),
        "position_usd": position_usd,
        "age_basis": age_basis,
    }


def _why_thin(relative: list, parts: dict) -> str:
    """Name what was missing, rather than saying "insufficient data"."""
    if not relative:
        return ("neither the token's market cap, liquidity or volume nor the "
                "wallet's worth could be read, so there is nothing to measure "
                "this buy against")
    return (f"only {relative[0].replace('mcap', 'market cap')} could be read, "
            "which is one comparison and not enough to score a buy on")


def _reason(part: float, text: str, basis: str | None = None) -> dict:
    """One line of the explanation, with the direction it pushed the score."""
    return {"sign": "+" if part >= 55 else ("−" if part < 35 else "·"),
            "text": text, "weight": round(part, 1),
            **({"basis": basis} if basis else {})}


def _pct(r: float) -> str:
    """A ratio as a percentage nobody has to count zeros in."""
    p = r * 100
    if p >= 10:
        return f"{p:.0f}%"
    if p >= 1:
        return f"{p:.1f}%"
    if p >= 0.01:
        return f"{p:.2f}%"
    return f"{p:.4f}%".rstrip("0").rstrip(".") + "%"


# The bands the card prints. A low score is a low-significance BUY and is never
# described as a bad wallet -- they are different measurements and conflating
# them would put a verdict on a wallet the buy says nothing about.
BANDS_NAMED = ((90, "exceptional"), (80, "strong"), (70, "good"),
               (55, "moderate"), (40, "weak"), (0, "low significance"))


def band(value: float | None) -> str | None:
    if value is None:
        return None
    for floor, name in BANDS_NAMED:
        if value >= floor:
            return name
    return "low significance"
