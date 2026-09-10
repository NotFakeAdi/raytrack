"""Alpha Quality: how useful is this wallet as a source of FUTURE early profit?

The one question the discovery pipeline exists to answer, and the reason it is
its own module is that it is the only score here that is allowed to combine
the others. Wallet Quality, Trust, Discovery Value, Early Entry and the
behavioural scores all stay separate (SS9); this reads them.

## What it refuses to do

**It will not rank a wallet on being early alone.** SS35 Case A -- early 94,
profitable 18 -- must not be a top candidate, and the way that is enforced is
structural rather than a weight: `PROFIT_GATE` means a wallet with measured,
losing profitability cannot reach the top band however early it is. A weight
alone would let a 94 drown an 18.

**It will not rank a wallet on one enormous trade.** SS3 and SS16. The profit
component reads the MEDIAN outcome and the win rate, never the total, so
+900%/-80%/-90% loses to five steady +40%s. `best_single` is carried as
evidence and is deliberately not an input.

**It will not call a machine good.** SS35 Case D -- early 95, profitable 94,
bot 92 -- is an exclusion, not a high score. `automation_veto` returns the
score to None with a reason, because a number next to "probably a bot" invites
somebody to use it anyway.

**It will not treat unknown as bad.** Every component that cannot be measured
leaves the weighting and is named in `missing`; the weights renormalise over
what survived. A wallet with no closed positions scores None on profit, not 0,
and the card says which -- SS34's "never interpret missing information as no
activity", which on this codebase is the single most repeated rule.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# What the score is built from. Early entry and profitability dominate because
# they are the two halves of the actual objective; everything else shapes how
# much the first two can be believed.
WEIGHTS = {
    "profit": 0.30,          # does it actually make money
    "early": 0.24,           # does it get in before the move
    "repeatability": 0.16,   # across how many separate tokens
    "consistency": 0.12,     # median-driven, not one outlier
    "recency": 0.10,         # is it still doing it
    "capture": 0.08,         # does it convert paper gains into realised ones
}

# Below this many graded outcomes, profitability is not scored at all. Chosen
# to match intel/discovery.MIN_GRADED so two modules do not disagree about how
# much evidence is enough.
MIN_GRADED = 3
MIN_TOKENS = 3

# A measured, losing wallet cannot reach the top band however early it is.
# This is SS35 Case A expressed as a ceiling rather than a weight.
PROFIT_GATE = 40.0           # profit component below this...
# ...caps the whole score here. Deliberately just under the PROMISING band:
# SS35 Case A is a wallet that is early and loses money, and "PROMISING" is
# the wrong word for that however the arithmetic lands. It reads WATCH.
PROFIT_GATE_CEILING = 54.0

# Automation. Above this the wallet is refused rather than scored (SS35 Case D).
BOT_VETO = 70.0
MM_VETO = 70.0

BANDS = ((35, "WEAK"), (55, "WATCH"), (70, "PROMISING"), (85, "STRONG"),
         (101, "ELITE"))

# ELITE is never awarded on a thin record, whatever the arithmetic says (SS33).
ELITE_MIN_GRADED = 8
ELITE_MIN_TOKENS = 5


@dataclass
class Alpha:
    score: float | None
    band: str
    confidence: str
    parts: dict = field(default_factory=dict)
    missing: list = field(default_factory=list)
    evidence: list = field(default_factory=list)
    cautions: list = field(default_factory=list)
    excluded: bool = False
    exclusion_reason: str | None = None

    # The label for a wallet nothing could be established about. Named here,
# where it is produced, because §21 turns on counting these APART from
# the wallets that were judged and kept -- and a string literal repeated
# in three modules is three places for that distinction to rot.
INSUFFICIENT = "INSUFFICIENT DATA"


def as_dict(self) -> dict:
        return {"score": None if self.score is None else round(self.score, 1),
                "band": self.band, "confidence": self.confidence,
                "parts": self.parts, "missing": self.missing,
                "evidence": self.evidence, "cautions": self.cautions,
                "excluded": self.excluded,
                "exclusion_reason": self.exclusion_reason}


def _band(v: float) -> str:
    for edge, name in BANDS:
        if v < edge:
            return name
    return BANDS[-1][1]


def _clamp01(v: float) -> float:
    return max(0.0, min(1.0, v))


def automation_veto(bot_score, mm_score, arb_score=None) -> str | None:
    """Is this a machine? Returns the reason, or None.

    A veto rather than a penalty. SS35 Case D is a wallet that is early,
    profitable and automated, and the honest output there is EXCLUDED with a
    reason -- not 88/100 with an asterisk, which is a number somebody will act
    on and a footnote they will not read.

    `None` scores never veto. An unmeasured bot score is not a clean bill of
    health, and it is reported as a caution instead.
    """
    if bot_score is not None and float(bot_score) >= BOT_VETO:
        return f"bot score {float(bot_score):.0f} — automated execution"
    if mm_score is not None and float(mm_score) >= MM_VETO:
        return f"market-maker score {float(mm_score):.0f} — liquidity provision"
    if arb_score is not None and float(arb_score) >= BOT_VETO:
        return f"arbitrage score {float(arb_score):.0f} — systematic arbitrage"
    return None


def score(stats: dict) -> Alpha:
    """Alpha Quality from an assembled stats dict.

    Expected keys, every one optional -- an absent key is a component that
    leaves the weighting rather than one that scores zero:

      graded, tokens          how much evidence there is
      win_rate                0-100, over closed/graded outcomes
      median_roi              the typical outcome, NOT the total
      realised_usd            money actually taken out
      best_single             carried as evidence, never an input
      early_score             from intel/early.py
      profit_capture          0-100, realised against the peak available
      recent_trend            'improving'|'stable'|'declining'|'mixed'|None
      recent_win_rate         0-100 over the last window
      drawdown_pct            worst observed drawdown, negative
      bot_score, mm_score, arb_score
    """
    st = stats or {}
    parts: dict = {}
    missing: list = []
    evidence: list = []
    cautions: list = []

    # Automation first. Nothing else matters if this is a machine.
    veto = automation_veto(st.get("bot_score"), st.get("mm_score"),
                           st.get("arb_score"))
    if veto:
        return Alpha(None, "EXCLUDED", "high", {}, [], [], [veto],
                     excluded=True, exclusion_reason=veto)
    if st.get("bot_score") is None:
        cautions.append("automation not measured — no transaction feed")

    graded = int(st.get("graded") or 0)
    tokens = int(st.get("tokens") or 0)

    # 1. Profit. Win rate and MEDIAN outcome, never the total: SS3 forbids one
    #    huge trade carrying a wallet, and a sum is exactly how that happens.
    if graded >= MIN_GRADED:
        bits = []
        wr = st.get("win_rate")
        if wr is not None:
            bits.append(_clamp01(float(wr) / 70.0))     # 70% is excellent
            evidence.append(f"{float(wr):.0f}% win rate over {graded} outcomes")
        med = st.get("median_roi")
        if med is not None:
            # 0% median -> 0.35, +100% -> 1.0, -50% -> 0. A losing median is
            # meant to be genuinely bad here, not merely unimpressive.
            bits.append(_clamp01(0.35 + float(med) / 200.0))
            evidence.append(f"median outcome {float(med):+.0f}%")
        if bits:
            parts["profit"] = sum(bits) / len(bits)
        else:
            missing.append("profitability (no win rate or median outcome)")
    else:
        missing.append(f"profitability (needs {MIN_GRADED} graded outcomes, "
                       f"has {graded})")

    # 2. Early entry, straight from intel/early.py.
    if st.get("early_score") is not None:
        parts["early"] = _clamp01(float(st["early_score"]) / 100.0)
        evidence.append(f"early-entry score {float(st['early_score']):.0f}")
    else:
        missing.append("early entry (no timed entries)")

    # 3. Repeatability -- across how many DISTINCT tokens. One token is an
    #    anecdote whatever its return.
    if tokens:
        parts["repeatability"] = min(1.0, tokens / 8.0)
        evidence.append(f"observed across {tokens} token(s)")
    else:
        missing.append("repeatability (no token count)")

    # 4. Consistency -- SS16. Dispersion is what separates +900/-80/-90 from
    #    five steady gains, and the median already carried the central case, so
    #    this reads the spread and the drawdown.
    cons = []
    if st.get("win_rate") is not None and graded >= MIN_GRADED:
        cons.append(_clamp01(float(st["win_rate"]) / 65.0))
    dd = st.get("drawdown_pct")
    if dd is not None:
        # -20% is unremarkable, -80% is a wallet that rides them down.
        cons.append(_clamp01(1.0 - (abs(float(dd)) - 20.0) / 60.0))
    if cons:
        parts["consistency"] = sum(cons) / len(cons)
    else:
        missing.append("consistency (no dispersion or drawdown data)")

    # 5. Recency -- SS15. A wallet that was excellent a year ago and is losing
    #    now is not currently hot, and must not be ranked as if it were.
    trend = st.get("recent_trend")
    if trend in ("improving", "stable", "declining", "mixed"):
        parts["recency"] = {"improving": 1.0, "stable": 0.75,
                            "mixed": 0.5, "declining": 0.15}[trend]
        evidence.append(f"recent performance {trend}")
        if trend == "declining":
            cautions.append("recent performance is declining")
    elif st.get("recent_win_rate") is not None:
        parts["recency"] = _clamp01(float(st["recent_win_rate"]) / 70.0)
    else:
        missing.append("recency (no recent window)")

    # 6. Profit capture -- SS17. How much of the move it actually took out.
    if st.get("profit_capture") is not None:
        parts["capture"] = _clamp01(float(st["profit_capture"]) / 100.0)
        evidence.append(f"{float(st['profit_capture']):.0f}% profit capture")
    else:
        missing.append("profit capture (needs realised exits)")

    if not parts:
        return Alpha(None, INSUFFICIENT, "none", {}, missing,
                     [], cautions or ["nothing measurable about this wallet"])

    total_w = sum(WEIGHTS[k] for k in parts)
    value = 100.0 * sum(parts[k] * WEIGHTS[k] for k in parts) / total_w

    # The profitability gate. Early and busy is not the same as good, and a
    # measured-losing wallet is capped rather than merely down-weighted.
    if "profit" in parts and parts["profit"] * 100 < PROFIT_GATE:
        if value > PROFIT_GATE_CEILING:
            value = PROFIT_GATE_CEILING
            cautions.append("capped: enters early but does not make money")

    # An unprofitable-but-unmeasured wallet must not look proven either.
    if "profit" not in parts:
        value = min(value, 70.0)
        cautions.append("no profitability evidence — score is a ceiling")

    measured = len(parts)
    confidence = ("low" if measured <= 2 or graded < MIN_GRADED else
                  "medium" if measured <= 4 or graded < 8 else "high")

    band = _band(value)
    # ELITE is earned on a record, not on arithmetic over three trades (SS33).
    if band == "ELITE" and (graded < ELITE_MIN_GRADED or tokens < ELITE_MIN_TOKENS):
        band = "STRONG"
        cautions.append(f"not ELITE: needs {ELITE_MIN_GRADED} graded outcomes "
                        f"across {ELITE_MIN_TOKENS} tokens")

    if st.get("best_single") is not None:
        evidence.append(f"best single outcome {float(st['best_single']):+.0f}% "
                        f"(not counted toward the score)")

    # Whole numbers, not one decimal.
    #
    # A tenth of an alpha point is false precision on a weighted blend of soft
    # components, and storing it caused a real bug found by driving the page:
    # 76.7 DISPLAYED as 77, so filtering the dashboard at "min alpha 77" made
    # a row showing 77 disappear. The number somebody reads has to be the
    # number they can filter on, and that is only guaranteed when there is one
    # number rather than a stored one and a rounded one. Ties are honest --
    # rank order is settled by the secondary sort keys, not a hidden decimal.
    return Alpha(float(round(value)), band, confidence,
                 {k: round(v, 3) for k, v in parts.items()},
                 missing, evidence, cautions)


def label(alpha: Alpha, trust_score=None) -> str:
    """The one word SS33 asks for, over the score and the confidence together.

    A high number on a wallet nobody can judge is not STRONG, so trust caps the
    label. The score stays what it was -- this only changes what it is CALLED,
    because the number is arithmetic and the label is a recommendation.
    """
    if alpha.excluded:
        return "EXCLUDED"
    if alpha.score is None:
        return INSUFFICIENT
    if alpha.confidence in ("none", "low"):
        return INSUFFICIENT if alpha.score < 55 else "WATCH"
    if trust_score is not None and float(trust_score) < 40:
        return "WATCH"
    return {"ELITE": "ELITE", "STRONG": "STRONG", "PROMISING": "PROMISING",
            "WATCH": "WATCH", "WEAK": "WATCH"}.get(alpha.band, "WATCH")
