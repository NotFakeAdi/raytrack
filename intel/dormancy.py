"""Was this wallet actually asleep, or is this just how it trades?

The bug this module exists for, in one sentence: a wallet that trades every
nine days, going quiet for eleven, was being announced as DORMANT. It was not
dormant. Eleven days is its Tuesday.

The old test was a fixed threshold -- seven days since the last transaction, ten
for the long tier -- and a fixed threshold cannot tell a wallet that stopped
from a wallet that is slow. The same gap means opposite things depending on
whose gap it is, and the only way to know is to compare a wallet's current
silence against its OWN history.

So this compares. `recentTs` is already in hand when the judge asks -- it is
what the existing gap walk reads -- so every statistic here costs zero extra
API calls, which is what makes it affordable on the alert path.

Four things it is careful about:

**Wallet-wide, never token-wide.** A wallet quiet in THIS token for a month
while trading fifteen others is not dormant. `recentTs` is the wallet's own
transaction history across everything it does, and that is the only series
this reads.

**Unknown history is not an empty history.** A wallet whose history could not
be read returns `unknown` with a reason. It never returns "no activity", which
is the same claim wearing a different hat and is how a busy wallet gets called
dormant.

**A thin history cannot support a confident claim.** Three recorded
transactions do not establish a rhythm, so there is nothing for the current gap
to be unusual against. That returns low confidence rather than a high one, and
the card says which.

**Detection and classification are separate.** Nothing here suppresses an
alert. The judge decides an event happened; this decides what to CALL it, and
the honest name for a long-but-normal gap is a re-entry rather than a
dormancy.
"""
from __future__ import annotations

# An "episode" is one waking session. A wallet that fires nine transactions in
# four minutes woke once, not nine times, and counting them as nine would make
# every wallet look like it never rests. These mirror audit/solana.py, which
# has walked episodes this way since long before this module existed.
EPISODE_STEP = 3600            # a gap this small continues the same episode
EPISODE_SPAN = 3 * 3600        # but an episode cannot run longer than this
EPISODE_TXS = 12               # nor cover more transactions than this

DAY = 86400

# How many past gaps before the wallet's rhythm is a rhythm rather than an
# anecdote. Below this the answer is "we cannot say", never "unusual".
MIN_GAPS = 4

# A gap has to be this many times the wallet's typical gap before the silence
# is its own evidence. 3x is deliberately not subtle: a trader whose median is
# two days going quiet for six is inside normal variance, and at eight days it
# is not.
UNUSUAL_RATIO = 3.0
STRONG_RATIO = 6.0

# How far past its own record a wallet has to go before that counts for
# anything. A history with no spread makes "beyond the maximum" trivially true,
# so the margin is what stops a rigid rhythm reading as a broken one.
BEYOND_MAX_MARGIN = 1.5

# What the classification is called, in the order the card prefers them.
DORMANT = "dormant"
RE_ENTRY = "re_entry"
INFREQUENT = "infrequent"
ROTATOR = "active_rotator"
UNKNOWN = "unknown"


def episodes(recent_ts: list[int], before: int | None = None) -> list[int]:
    """Collapse a transaction series into waking episodes, newest first.

    Returns the START of each episode -- the oldest transaction in it -- which
    is what a gap should be measured to. Measuring to the newest transaction of
    a burst would report the gap between two transactions inside one session.
    """
    ts = sorted({int(t) for t in (recent_ts or []) if t}, reverse=True)
    if before:
        ts = [t for t in ts if t < before]
    if not ts:
        return []

    out: list[int] = []
    start = cursor = ts[0]
    count = 1
    for t in ts[1:]:
        if (cursor - t <= EPISODE_STEP and start - t <= EPISODE_SPAN
                and count < EPISODE_TXS):
            cursor, count = t, count + 1
            continue
        out.append(cursor)             # the episode we were in ends here
        start = cursor = t
        count = 1
    out.append(cursor)
    return out


def gaps_between(eps: list[int]) -> list[int]:
    """Seconds between consecutive episodes, newest gap first."""
    return [eps[i] - eps[i + 1] for i in range(len(eps) - 1)] if len(eps) > 1 else []


def _pct(values: list[int], q: float) -> float | None:
    """Nearest-rank percentile. No numpy for six numbers."""
    if not values:
        return None
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round(q * (len(s) - 1)))))
    return float(s[k])


def stats(recent_ts: list[int], now: int) -> dict:
    """Everything measurable about how this wallet spends its time.

    Windows are counted over EPISODES rather than transactions, so a wallet
    that batches ten transfers at once is one active day and not ten.
    """
    eps = episodes(recent_ts, before=now + 1)
    gaps = gaps_between(eps)
    days = {t // DAY for t in eps}
    return {
        "episodes": len(eps),
        "first_seen": min(eps) if eps else None,
        "last_seen": max(eps) if eps else None,
        "gaps": len(gaps),
        "median_gap_sec": _pct(gaps, 0.5),
        "p75_gap_sec": _pct(gaps, 0.75),
        "max_gap_sec": max(gaps) if gaps else None,
        "min_gap_sec": min(gaps) if gaps else None,
        "active_days_30d": len({t // DAY for t in eps if now - t <= 30 * DAY}),
        "active_days_90d": len({t // DAY for t in eps if now - t <= 90 * DAY}),
        "episodes_7d": sum(1 for t in eps if now - t <= 7 * DAY),
        "episodes_30d": sum(1 for t in eps if now - t <= 30 * DAY),
        "episodes_90d": sum(1 for t in eps if now - t <= 90 * DAY),
        "active_days_total": len(days),
        # The span the series actually covers. A wallet whose visible history
        # is four hours cannot have a meaningful "typical gap", and this is
        # what says so.
        "span_sec": (max(eps) - min(eps)) if len(eps) > 1 else 0,
    }


def longest_before(recent_ts: list[int], entry_ts: int,
                   gap_sec: int | None) -> int | None:
    """The longest quiet this wallet showed BEFORE the current one.

    `stats(recent_ts, entry_ts)` counts the current wake too, so its
    `max_gap_sec` is usually THIS silence: a big buy's card printed
    "💤 Silent 41d (usually 2d) · verified" over "Activity longest gap 40d"
    -- the current silence shown as an earlier one, which reads "it has
    been this quiet before" and undercut the line above it (the review,
    2026-10-21). Cut at the last transaction before the silence (`entry_ts
    - gap_sec`, `audit.solana.dormancy_gap`'s own measure) and only the
    earlier gaps remain. None when there is no gap, or fewer than two
    earlier episodes: unknown, never zero."""
    if not gap_sec or not entry_ts:
        return None
    return stats(recent_ts, int(entry_ts) - int(gap_sec))["max_gap_sec"]


def assess(recent_ts: list[int], entry_ts: int, *,
           gap_sec: int | None = None,
           trades_in_gap: int | None = None,
           history_unknown: bool = False,
           tx_count: int | None = None,
           tx_count_exact: bool | None = None,
           first_tx_ts: int | None = None) -> dict:
    """Is this silence unusual FOR THIS WALLET?

    `gap_sec` is what the existing judge already computed; it is passed in
    rather than recomputed so this module and audit/solana.py cannot disagree
    about the length of the same gap.

    `trades_in_gap`, when the caller knows it, is decisive: meaningful trading
    inside the supposed quiet period means there was no quiet period.
    """
    now = int(entry_ts or 0)
    s = stats(recent_ts, now)
    gap = gap_sec
    if gap is None:
        eps = episodes(recent_ts, before=now)
        gap = (now - eps[0]) if eps else None

    out = {
        "gap_sec": gap,
        "stats": s,
        # Carried on the answer, not just consumed: the snapshot stores it and
        # a reader needs to know whether the question was even asked. None is
        # "no store to ask", which is not zero.
        "trades_in_gap": trades_in_gap,
        "confidence": None,
        "verdict": UNKNOWN,
        "classification": UNKNOWN,
        "reasons": [],
        "ratio": None,
    }

    def say(text: str, weight: str = "·"):
        out["reasons"].append({"sign": weight, "text": text})

    # --- the states where no claim is possible ----------------------------
    if history_unknown:
        out["reason_missing"] = (
            "this wallet's transaction history could not be read, so a quiet "
            "period cannot be confirmed — this is not the same as having none")
        out["headline"] = headline(out)
        say(out["reason_missing"], "?")
        return out

    if gap is None:
        out["reason_missing"] = (
            "no transaction before this buy was visible, so there is no gap "
            "to measure")
        out["headline"] = headline(out)
        say(out["reason_missing"], "?")
        return out

    # Meaningful trading inside the gap ends the question outright. §11: this
    # is not a score adjustment, it is a disqualification.
    if trades_in_gap:
        out["classification"] = ROTATOR
        out["verdict"] = "verified"
        out["confidence"] = 0.0
        say(f"{trades_in_gap} meaningful trade"
            f"{'' if trades_in_gap == 1 else 's'} during the supposed quiet "
            f"period — the wallet was not asleep", "−")
        out["reason_missing"] = None
        out["headline"] = headline(out)
        return out

    # --- not enough of a rhythm to call anything unusual -------------------
    if s["gaps"] < MIN_GAPS:
        out["classification"] = RE_ENTRY
        out["verdict"] = "weak"
        # Deliberately middling and capped. A thin history is not evidence of
        # dormancy and is not evidence against it either.
        out["confidence"] = 35.0
        # Said as MISSING evidence, never as a refutation (owner, 2026-10-21:
        # "I want my dormant wallets to be handled with care"). The card read
        # this branch's RE_ENTRY as "Silent 33d · not dormant for it" and
        # swapped the WHO to Re-entry -- an absence of history printed as a
        # finding against the wallet. `thin_history` is the card's words.
        # Counted BEFORE this silence: `s` holds the current wake too, so
        # its `gaps` include the gap being judged, and "3 past gaps" with
        # two before it overstated the history (the review's Activity
        # finding: the current silence shown as an earlier one). The
        # MIN_GAPS cut above is unchanged.
        earlier = stats(recent_ts, now - int(gap))["gaps"]
        out["thin_history"] = thin_words(gaps=earlier)
        say(f"only {earlier} previous quiet period"
            f"{' is' if earlier == 1 else 's are'} visible, which is not enough "
            f"to know what is normal for this wallet", "?")
        if tx_count and not tx_count_exact:
            say(f"the wallet has at least {tx_count:,} transactions but its "
                f"history is only readable in part", "?")
        return out

    median = s["median_gap_sec"] or 0
    # The longest gap BEFORE this one (`longest_before`), never
    # `s["max_gap_sec"]`: `s` holds the current wake, so its max is usually
    # THIS silence, and a silence measured from the start of a longer burst
    # beat the judge's own gap -- "it has been quiet this long before
    # (longest seen 30d)" of a 30d silence, 14 points off, a DORMANT turned
    # RE-ENTRY by comparing the gap with itself (the review's Activity
    # finding, 2026-10-21; same root as the card's row).
    longest = longest_before(recent_ts, now, gap) or 0
    ratio = (gap / median) if median else None
    out["ratio"] = round(ratio, 2) if ratio else None

    # --- the comparison this module exists to make ------------------------
    score = 50.0
    if ratio is None:
        say("this wallet has no measurable typical gap", "?")
    elif ratio >= STRONG_RATIO:
        score = 92.0
        say(f"quiet {_span(gap)} against a typical {_span(median)} — "
            f"{ratio:.0f}x its own normal pause", "+")
    elif ratio >= UNUSUAL_RATIO:
        score = 78.0
        say(f"quiet {_span(gap)} against a typical {_span(median)} — "
            f"{ratio:.1f}x its own normal pause", "+")
    elif ratio >= 1.5:
        score = 45.0
        say(f"quiet {_span(gap)} against a typical {_span(median)} — longer "
            f"than usual, but within the range this wallet shows", "·")
    else:
        score = 18.0
        say(f"quiet {_span(gap)} against a typical {_span(median)} — this is "
            f"consistent with its normal trading cycle", "−")

    # Clearing the wallet's own previous maximum NUDGES within the band the
    # ratio chose; it does not override it.
    #
    # As an override it manufactured the exact false positive this module
    # exists for. A wallet with a rigid six-day rhythm has a maximum of six
    # days, so fourteen days "beats its record" -- and scored 70, printing
    # DORMANT over a wallet keeping perfect time. Its median is the thing that
    # says whether the silence is unusual; its maximum only says whether it is
    # unprecedented, and with no spread in the history those are not the same
    # question.
    if longest and gap > longest * BEYOND_MAX_MARGIN and score < 70:
        score += 10.0
        say(f"and longer than any pause previously seen from it "
            f"({_span(longest)})", "+")
    elif longest and gap <= longest and score > 60:
        # It has done this before, which is evidence against however large the
        # ratio looks.
        score -= 14.0
        say(f"it has been quiet this long before (longest seen {_span(longest)})",
            "−")

    # A wallet that was genuinely busy before it stopped is a better dormancy
    # story than one that was already barely trading.
    if s["episodes_90d"] >= 12:
        score += 6.0
        say(f"{s['episodes_90d']} separate active sessions in 90 days before "
            f"this", "+")
    elif s["episodes_90d"] <= 3:
        score -= 10.0
        say(f"only {s['episodes_90d']} active session"
            f"{'' if s['episodes_90d'] == 1 else 's'} in 90 days — an "
            f"infrequent wallet rather than a stopped one", "−")

    # A history that only covers a few days cannot establish a habit no matter
    # how many gaps are in it.
    if s["span_sec"] and s["span_sec"] < 7 * DAY:
        score = min(score, 40.0)
        say(f"only {_span(s['span_sec'])} of history is visible, so its normal "
            f"rhythm is not established", "?")
        # The same missing evidence as too few gaps: whatever the cap leaves
        # it called, a rhythm under a week long refutes nothing.
        out["thin_history"] = thin_words(span_sec=s["span_sec"])

    score = max(0.0, min(100.0, score))
    out["confidence"] = round(score, 1)
    out["verdict"] = verdict_for(score)

    # §6: the name follows the evidence.
    if score >= 70:
        out["classification"] = DORMANT
    elif score >= 40:
        out["classification"] = RE_ENTRY
    else:
        out["classification"] = INFREQUENT
    out["headline"] = headline(out)
    return out


# What the card calls each classification, and the icon it wears. Kept here
# rather than in render.py because the vocabulary and the rule that produced it
# belong together -- two places deciding one name is how "DORMANT" ends up on a
# card whose own numbers say re-entry.
NAMES = {
    DORMANT: ("😴", "DORMANT", "genuinely stopped trading, then resumed"),
    RE_ENTRY: ("↩️", "RE-ENTRY", "a long pause, but within what this wallet does"),
    INFREQUENT: ("🐢", "INFREQUENT TRADER",
                 "this pause is normal for this wallet"),
    ROTATOR: ("🔄", "ACTIVE ROTATOR",
              "it kept trading through the supposed quiet period"),
    UNKNOWN: ("❔", "UNVERIFIED GAP", "its history could not be read"),
}


# Where a confidence score becomes a word. One definition, because the
# dashboard and the export both have to say the same thing about the same
# number -- and because a row whose stored verdict is missing must be described
# by the same rule that would have produced it, not by "unknown" next to a
# score of 83.
VERDICT_BANDS = ((75.0, "verified"), (55.0, "probable"), (30.0, "weak"))


def verdict_for(score) -> str:
    """The word for a dormancy confidence. `None` in, `None` out."""
    if score is None:
        return None
    try:
        v = float(score)
    except (TypeError, ValueError):
        return None
    for edge, name in VERDICT_BANDS:
        if v >= edge:
            return name
    return "contradicted"


def thin_words(*, gaps: int | None = None,
               span_sec: int | None = None) -> str:
    """Why a dormancy check could not judge THIS wallet, in the card's
    words: "thin history, 2 past gaps" / "thin history, 3d visible". Short
    on purpose -- the card prints "💤 Dormancy unverified · " before it
    inside one 50-wide line. Owned here, beside MIN_GAPS and the span rule
    that decide it, so render.py carries no threshold of its own."""
    if span_sec is not None:
        return f"thin history, {_span(span_sec)} visible"
    if gaps is None:                 # a stored check: how thin was not kept
        return "thin history"
    n = int(gaps)
    if n <= 0:
        return "thin history, no past gap"
    return f"thin history, {n} past gap{'' if n == 1 else 's'}"


def label(assessment: dict) -> tuple[str, str, str]:
    """Icon, headline and one-line explanation for a card."""
    return NAMES.get((assessment or {}).get("classification") or UNKNOWN,
                     NAMES[UNKNOWN])


def headline(assessment: dict) -> str:
    """The badge text a card should print, icon included.

    Returned FROM here rather than mapped in render.py, so the classification
    and the word for it live in one module. Two places deciding one name is
    how "DORMANT" ends up on a card whose own numbers say re-entry.
    """
    icon, name, _ = label(assessment)
    return f"{icon} {name}"


def _span(seconds) -> str:
    """A duration in the units a person would use."""
    s = int(seconds or 0)
    if s >= 2 * DAY:
        return f"{s // DAY}d"
    if s >= 2 * 3600:
        return f"{s // 3600}h"
    if s >= 120:
        return f"{s // 60}m"
    return f"{s}s"
