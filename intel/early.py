"""How early a wallet gets in, as a score rather than a set of rates.

`features.entry()` already measures the rates -- first-10-minute rate, launch
participation, first-5%-of-holders rate, median entry market cap -- each over
its own denominator. This turns them into one 0-100 answer to "does this
wallet reliably get in before the move", and it exists as a separate module
because that question is asked in two places (a discovery run and a wallet
dossier) and one of them would drift.

**Early is not the same as good.** SS35 is explicit: a wallet that is
consistently early and consistently loses money must not rank highly. So this
score deliberately says NOTHING about profit -- `alpha.py` is what combines the
two, and keeping them apart is what lets a card show "early 94, profitable 18"
and have that read as the warning it is.

**A rate over three entries is not a rate.** Every component reports the
denominator it was computed over, and a component whose sample is too thin
drops out of the weighting rather than scoring zero -- the same renormalising
rule `significance.py` uses. Scoring an unmeasured dimension as zero is how a
wallet nobody has enough data about becomes a wallet that looks bad.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Entry market cap bands. A wallet buying at $20k-$100k before an expansion is
# doing something different from one buying the same token at $2M, and SS7
# names that gap explicitly. Log-shaped rather than linear: the difference
# between $30k and $300k is the whole finding, and between $8M and $12M is
# noise.
MCAP_BEST = 50_000.0        # at or under this, full credit
MCAP_WORST = 5_000_000.0    # at or over this, none

# Time-to-entry, measured from when the token started trading.
TIME_BEST = 600.0           # ten minutes
TIME_WORST = 7 * 86400.0    # a week

# Minimum samples per component. Below these the component is UNMEASURED and
# leaves the weighting rather than scoring badly.
MIN_TIMED = 3
MIN_RANKED = 3
MIN_MCAP = 3

WEIGHTS = {
    # How often it is in within ten minutes of the token trading.
    "speed": 0.30,
    # How cheap its entries are, which is the thing SS7 calls out by name.
    "valuation": 0.34,
    # Whether it is among the earliest holders -- a rank, not a time, and a
    # different question from either of the above.
    "rank": 0.18,
    # Whether the early entries repeat, or whether one launch is the record.
    "repeatability": 0.18,
}

BANDS = ((30, "LATE"), (55, "MIXED"), (75, "EARLY"), (101, "VERY EARLY"))


@dataclass
class Early:
    score: float | None
    band: str
    confidence: str
    parts: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    samples: int = 0

    def as_dict(self) -> dict:
        return {"score": None if self.score is None else round(self.score, 1),
                "band": self.band, "confidence": self.confidence,
                "parts": self.parts, "missing": self.missing,
                "evidence": self.evidence, "samples": self.samples}


def _band(v: float) -> str:
    for edge, name in BANDS:
        if v < edge:
            return name
    return BANDS[-1][1]


def _log_between(value: float, best: float, worst: float) -> float:
    """1.0 at `best` or better, 0.0 at `worst` or worse, log-scaled between.

    Log rather than linear because both axes here span two or three orders of
    magnitude, and on a linear scale every entry under a million dollars of
    market cap would score within a few points of every other.
    """
    import math
    if value <= best:
        return 1.0
    if value >= worst:
        return 0.0
    lo, hi = math.log(best), math.log(worst)
    return 1.0 - (math.log(value) - lo) / (hi - lo)


def score(entry_stats: dict, *, entries: list | None = None) -> Early:
    """Turn `features.entry()` output into one number, or refuse to.

    `entries` is the same per-token list `features.entry` was given, used only
    for the repeatability component -- how many DISTINCT tokens were entered
    early, which a rate cannot express. Two early entries out of two is 100%
    and is not a record.
    """
    st = entry_stats or {}
    rows = entries or []
    parts: dict = {}
    missing: list = []
    evidence: list = []

    timed = int(st.get("timed_samples") or 0)
    ranked = int(st.get("ranked_samples") or 0)

    # 1. Speed -- how often it is in inside ten minutes.
    if timed >= MIN_TIMED and st.get("first_10m_rate") is not None:
        parts["speed"] = float(st["first_10m_rate"]) / 100.0
        evidence.append(f"in within 10 minutes on "
                        f"{st['first_10m_rate']:.0f}% of {timed} timed entries")
    else:
        missing.append(f"speed (needs {MIN_TIMED} entries with a launch time, "
                       f"has {timed})")

    # 2. Valuation -- what market cap it typically buys at.
    mcap = st.get("median_entry_mcap")
    mcap_n = int(st.get("mcap_samples") or st.get("samples") or 0)
    if mcap and mcap_n >= MIN_MCAP:
        parts["valuation"] = _log_between(float(mcap), MCAP_BEST, MCAP_WORST)
        evidence.append(f"median entry at ${float(mcap):,.0f} market cap")
    else:
        missing.append("valuation (no median entry market cap)")

    # 3. Rank -- among the earliest holders.
    if ranked >= MIN_RANKED and st.get("first_5pct_rate") is not None:
        parts["rank"] = float(st["first_5pct_rate"]) / 100.0
        evidence.append(f"among the first 5% of holders on "
                        f"{st['first_5pct_rate']:.0f}% of {ranked} tokens")
    else:
        missing.append(f"holder rank (needs {MIN_RANKED} ranked entries, "
                       f"has {ranked})")

    # 4. Repeatability -- DISTINCT tokens entered early, not a rate.
    #
    # A rate cannot tell one lucky launch from a habit: two-for-two is 100%.
    # SS3 and SS18 both turn on this distinction, so it is its own component
    # rather than a modifier on speed.
    early_tokens = {r.get("token") for r in rows
                    if r.get("token") and r.get("token_first_ts")
                    and r.get("entry_ts")
                    and 0 <= r["entry_ts"] - r["token_first_ts"] <= 3600}
    n_early = len(early_tokens)
    if timed >= MIN_TIMED:
        # Saturating at six: past that it is a habit and more does not make it
        # more of one.
        parts["repeatability"] = min(1.0, n_early / 6.0)
        evidence.append(f"{n_early} distinct token(s) entered within the hour")
    else:
        missing.append("repeatability (too few timed entries)")

    if not parts:
        return Early(None, "UNKNOWN", "none", {}, missing,
                     ["nothing measurable about entry timing"], 0)

    # Renormalise over what was actually measured. A dimension that could not
    # be read leaves the average rather than dragging it to zero.
    total_w = sum(WEIGHTS[k] for k in parts)
    value = 100.0 * sum(parts[k] * WEIGHTS[k] for k in parts) / total_w

    measured = len(parts)
    confidence = ("low" if measured < 2 or timed < MIN_TIMED else
                  "medium" if measured < 4 or timed < 8 else "high")

    # Whole numbers, for the reason recorded in intel/alpha.py: a displayed
    # value that differs from the stored one makes a filter lie about its own
    # table.
    return Early(float(round(value)), _band(value), confidence,
                 {k: round(v, 3) for k, v in parts.items()},
                 missing, evidence, timed)


def timing(entries: list) -> dict:
    """Average and median time-to-entry, which SS7 asks for by name.

    Kept out of `score` because they are figures to show, not inputs to it --
    the score already reads speed from `first_10m_rate`, and feeding the same
    fact in twice would weight it twice.

    Returns None for both when no entry has a launch time to measure from. A
    wallet whose tokens' launch times are unknown has an unknown time-to-entry,
    which is not the same as a slow one.
    """
    rows = entries or []
    deltas = sorted(r["entry_ts"] - r["token_first_ts"] for r in rows
                    if r.get("entry_ts") and r.get("token_first_ts")
                    and r["entry_ts"] >= r["token_first_ts"])
    if not deltas:
        return {"samples": 0, "avg_sec": None, "median_sec": None,
                "fastest_sec": None}
    n = len(deltas)
    median = (deltas[n // 2] if n % 2
              else (deltas[n // 2 - 1] + deltas[n // 2]) / 2)
    return {"samples": n, "avg_sec": sum(deltas) / n,
            "median_sec": median, "fastest_sec": deltas[0]}
