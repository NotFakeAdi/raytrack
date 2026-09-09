"""What KIND of trader a wallet behaves like, when there is enough to say.

Descriptive, never evaluative. "Quick flipper" is not worse than "Long holder"
and "High-frequency" is not an accusation -- they are shapes of behaviour, and
the wallet's performance is measured somewhere else entirely. Collapsing the
two is how a dashboard ends up recommending a style instead of a wallet.

The rule that shapes every function below, from §10 of the brief:

    Never invent labels when evidence is insufficient.

So every rule states its own minimum sample, checks it before any arithmetic,
and a rule that cannot run is REPORTED rather than skipped. A wallet with four
trades gets `[]` and a list of what could not be decided -- not "Selective
trader", which is what four trades looks like to a rule that forgot to check.

Three styles the brief names are deliberately absent unless the data is there:
momentum, breakout and bottom buying are all statements about the price at the
moment of entry, and without a priced trade set against the token's own range
they can only be guessed at. `unavailable` says so by name rather than leaving
a reader to wonder why a wallet has no entry style.
"""
from __future__ import annotations

from dataclasses import dataclass, field

HOUR = 3600
DAY = 86400

# Every rule's minimum evidence, in one place so a reader can see the floors
# without reading the rules. Raising one of these is a product decision;
# scattering them through the code is how one gets raised and five do not.
MINIMUMS = {
    "accumulation": 8,        # buys
    "dca_heavy": 3,           # tokens with a repeat buy
    "swing": 6,               # sells
    "quick_flipper": 5,       # closed positions
    "long_holder": 5,         # closed positions
    "selective": 10,          # trades
    "high_frequency": 30,     # trades
    "conviction": 4,          # positions with a cost
    "early_buyer": 5,         # graded outcomes
    "entry_timing": 5,        # priced buys placed within a token's range
}


@dataclass(slots=True)
class Style:
    label: str
    evidence: list = field(default_factory=list)
    confidence: str = "low"

    def as_dict(self) -> dict:
        return {"label": self.label, "evidence": self.evidence,
                "confidence": self.confidence}


def _conf(have: float, need: float) -> str:
    if have >= need * 4:
        return "high"
    if have >= need * 2:
        return "medium"
    return "low"


def _human(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    s = float(seconds)
    if s < HOUR:
        return f"{s / 60:.0f}m"
    if s < DAY:
        return f"{s / HOUR:.1f}h"
    return f"{s / DAY:.1f}d"


def classify(stats: dict) -> dict:
    """Describe a wallet's behaviour, and say what could not be described.

    Returns styles ordered by how much evidence each rests on, so a reader
    scanning the first badge is reading the best-supported claim rather than
    whichever rule happens to sit first in the file.
    """
    styles: list[Style] = []
    unavailable: list[str] = []

    buys = stats.get("buys")
    sells = stats.get("sells")
    trades = stats.get("trades")
    closed = stats.get("closed_positions")
    tokens = stats.get("unique_tokens")
    repeat_tokens = stats.get("tokens_with_repeat_buys")
    hold = stats.get("median_hold_seconds")
    active_days = stats.get("active_days")
    top_share = stats.get("largest_position_share")
    graded = stats.get("graded")
    median_peak = stats.get("median_peak_after_entry")
    entry_pos = stats.get("entry_position_in_range")
    entry_samples = stats.get("entry_priced_buys")

    # --- accumulation vs swing ------------------------------------------
    # One ratio, two readings. Kept together so the thresholds cannot drift
    # apart into a gap where a wallet is neither.
    if buys is not None and sells is not None and buys >= MINIMUMS["accumulation"]:
        ratio = buys / max(1, sells)
        if sells == 0 or ratio >= 3.0:
            styles.append(Style(
                "Accumulation",
                [f"{buys} buys against {sells} sells",
                 "buys outnumber sells at least three to one"],
                _conf(buys, MINIMUMS["accumulation"])))
        elif 0.6 <= ratio <= 1.6 and sells >= MINIMUMS["swing"]:
            styles.append(Style(
                "Swing trader",
                [f"{buys} buys and {sells} sells, roughly balanced",
                 f"median hold {_human(hold)}" if hold else
                 "hold time not measured"],
                _conf(sells, MINIMUMS["swing"])))
    else:
        unavailable.append(
            f"accumulation or swing (needs {MINIMUMS['accumulation']} buys; "
            f"have {buys if buys is not None else 'no count'})")

    # --- DCA ---------------------------------------------------------------
    # Measured as tokens bought into MORE THAN ONCE, not as a count of buys: a
    # wallet that bought one token nine times is not a DCA wallet, it is a
    # wallet that liked one token.
    if repeat_tokens is not None and tokens:
        if repeat_tokens >= MINIMUMS["dca_heavy"] and repeat_tokens / tokens >= 0.4:
            styles.append(Style(
                "DCA-heavy",
                [f"bought into {repeat_tokens} of {tokens} tokens more than once",
                 f"{repeat_tokens / tokens * 100:.0f}% of positions were built "
                 f"in stages"],
                _conf(repeat_tokens, MINIMUMS["dca_heavy"])))
    else:
        unavailable.append("DCA behaviour (no per-token buy counts recorded)")

    # --- hold time ---------------------------------------------------------
    if hold is not None and closed is not None and closed >= MINIMUMS["quick_flipper"]:
        if hold < 6 * HOUR:
            styles.append(Style(
                "Quick flipper",
                [f"median hold {_human(hold)} across {closed} closed positions",
                 "most positions are gone within a session"],
                _conf(closed, MINIMUMS["quick_flipper"])))
        elif hold > 14 * DAY:
            styles.append(Style(
                "Long holder",
                [f"median hold {_human(hold)} across {closed} closed positions"],
                _conf(closed, MINIMUMS["long_holder"])))
    else:
        unavailable.append(
            f"hold style (needs {MINIMUMS['quick_flipper']} closed positions "
            f"with both ends recorded; have {closed if closed is not None else 0})")

    # --- cadence -----------------------------------------------------------
    if trades is not None and active_days:
        per_day = trades / max(1.0, float(active_days))
        if trades >= MINIMUMS["high_frequency"] and per_day >= 8:
            styles.append(Style(
                "High-frequency",
                [f"{trades} trades over {active_days:.0f} active days",
                 f"{per_day:.1f} trades a day"],
                _conf(trades, MINIMUMS["high_frequency"])))
        elif (trades >= MINIMUMS["selective"] and tokens is not None
                and tokens <= 6 and active_days >= 60):
            styles.append(Style(
                "Selective trader",
                [f"only {tokens} tokens in {active_days:.0f} days",
                 f"{trades} trades total"],
                _conf(trades, MINIMUMS["selective"])))
    else:
        unavailable.append("cadence (no active-day span recorded)")

    # --- conviction --------------------------------------------------------
    # Share of total cost in the single largest position. A wallet that put
    # 60% of everything into one contract is telling us something a count of
    # trades cannot.
    if top_share is not None and (stats.get("costed_positions") or 0) >= MINIMUMS["conviction"]:
        n = stats["costed_positions"]
        if top_share >= 0.4:
            styles.append(Style(
                "High-conviction",
                [f"largest position is {top_share * 100:.0f}% of all recorded cost",
                 f"across {n} costed positions"],
                _conf(n, MINIMUMS["conviction"])))
        elif top_share <= 0.12 and (tokens or 0) >= 10:
            styles.append(Style(
                "Low-conviction",
                [f"no position exceeds {top_share * 100:.0f}% of recorded cost",
                 f"spread across {tokens} tokens"],
                _conf(n, MINIMUMS["conviction"])))
    else:
        unavailable.append(
            f"conviction (needs {MINIMUMS['conviction']} positions with a "
            f"recorded cost)")

    # --- entry timing ------------------------------------------------------
    # The honest version of "bottom buyer". `entry_position_in_range` is where
    # the wallet's buys sat inside the token's own observed price range, 0 at
    # the low and 1 at the high -- computed from prices we actually recorded,
    # and absent whenever we did not record them.
    if entry_pos is not None and (entry_samples or 0) >= MINIMUMS["entry_timing"]:
        if entry_pos <= 0.3:
            styles.append(Style(
                "Bottom buyer",
                [f"buys sat in the bottom {entry_pos * 100:.0f}% of each "
                 f"token's observed range",
                 f"over {entry_samples} priced buys"],
                _conf(entry_samples, MINIMUMS["entry_timing"])))
        elif entry_pos >= 0.7:
            styles.append(Style(
                "Momentum",
                [f"buys sat in the top {(1 - entry_pos) * 100:.0f}% of each "
                 f"token's observed range",
                 f"over {entry_samples} priced buys"],
                _conf(entry_samples, MINIMUMS["entry_timing"])))
    else:
        unavailable.append(
            "entry timing - momentum, breakout and bottom buying are claims "
            "about the price at the moment of entry, and there are not enough "
            "priced buys against a token range to make one")

    # --- early ------------------------------------------------------------
    # Not an entry price: what the market did AFTER we saw them arrive. A
    # wallet whose sightings are consistently followed by a run was early to
    # something, whatever the price was.
    if median_peak is not None and (graded or 0) >= MINIMUMS["early_buyer"]:
        if median_peak >= 60:
            styles.append(Style(
                "Early buyer",
                [f"median peak of {median_peak:+.0f}% after we saw it enter",
                 f"over {graded} graded outcomes"],
                _conf(graded, MINIMUMS["early_buyer"])))

    styles.sort(key=lambda s: {"high": 0, "medium": 1, "low": 2}[s.confidence])
    return {"styles": [s.as_dict() for s in styles],
            "unavailable": unavailable,
            # Said out loud so an empty badge row is never read as "this wallet
            # has no style" when it means "we could not decide".
            "note": ("No style could be decided from what is recorded."
                     if not styles else
                     "Descriptive only - a style is not a verdict on skill.")}
