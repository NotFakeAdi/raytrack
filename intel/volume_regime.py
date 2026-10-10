"""Is this token's volume genuinely accelerating, or is it a spike?

§16E asks for "REAL / SUSTAINED VOLUME INCREASE" and then spends most of
its words on what must NOT fire it: one-off spikes, obvious wash-like
behaviour, transient noise, a single large transaction. That ratio is the
specification. Detecting that volume went up is one line; the module is
the refusals.

## Why a ratio alone is not a signal

A token doing $2k a day that does $20k in an hour is 10x "up" and is one
buy. The same token sustaining $20k a day for six hours is a different
event, and the only thing separating them is TIME AND REPETITION -- which
means a single reading can never answer this question. Two readings
cannot either: two is a spike and its echo.

So the test is a SHAPE over several consecutive readings, and the module
refuses rather than guesses when it does not have them. `UNKNOWN` is a
state here, not a quiet zero, for the reason the rest of this codebase
keeps writing down: a threshold applied to data you do not have is a
claim you cannot support.

## The four refusals, each for a different lie

THIN HISTORY. Fewer than `MIN_READINGS` and there is no baseline for the
current reading to be unusual against. Reported as UNKNOWN with the count.

NOT SUSTAINED. The recent window must hold up across `MIN_SUSTAINED` of
its readings, not just the newest one. One reading above the line is the
spike this whole module exists to refuse, and it is also what a single
large transaction looks like from here.

NO BROADENING. Volume rising while the number of distinct buyers does
not is the shape of wash trading and of one whale reloading -- the same
dollars moving more often rather than more people arriving. When buyer
counts are available they must rise too, by less than the volume (people
are lumpier than dollars), and when they are NOT available the verdict
says so rather than passing silently.

TOO SMALL TO MATTER. A floor in dollars, because a 5x on $400 is noise
with a good ratio, and percentage alone is how a dust token out-ranks a
real one. The same "a difference is not a change" rule `scan_diff`
already states: a move needs both a ratio AND an absolute size.

Nothing here reads a provider. It judges readings this bot already stored
in `token_performance_snapshots`, which is the same discipline as the
rest of the radar -- the first stage of the funnel spends nothing.
"""
from __future__ import annotations

#: Readings needed before any verdict at all.
#:
#: Four, because the comparison is "recent window against the ones before
#: it" and both halves need more than one member -- a baseline of one is
#: a single number wearing the word baseline.
MIN_READINGS = 4

#: How many of the recent readings must clear the bar.
#:
#: TWO, and this is the line between a surge and a spike. One reading
#: above the baseline is exactly what a single large buy looks like from
#: here, and it is the thing §16E names first among what must not fire.
MIN_SUSTAINED = 2

#: How many readings count as "recent".
RECENT = 3

#: Volume must be this multiple of the baseline.
#:
#: 2.5x rather than 2x: measured against real pools, a token's own daily
#: volume swings about 2x on nothing in particular, so a 2x bar fires on
#: a quiet Tuesday becoming a normal Wednesday.
MIN_RATIO = 2.5

#: ...and this many dollars above it, because a ratio alone ranks dust.
MIN_ABSOLUTE_USD = 25_000.0

#: Buyers must broaden by at least this much when buyer counts exist.
#:
#: 1.3x, deliberately far below the volume bar. More people arriving is
#: the thing being tested, and demanding they arrive as fast as the
#: dollars do would refuse every genuine surge -- a few large buyers are
#: how most real moves start. This separates "more people" from "the same
#: people, more often", which is the wash shape, and nothing finer.
MIN_BUYER_RATIO = 1.3

# The verdicts. Strings because they are read by a card and grouped by a
# dashboard, and an enum that renders as `VolumeRegime.SURGING` is a leak.
SURGING = "SURGING"
STEADY = "STEADY"
UNKNOWN = "UNKNOWN"


def _nums(rows: list, key: str) -> list:
    """The readings for one field, oldest first, Nones dropped."""
    out = []
    for r in rows or []:
        v = (r or {}).get(key)
        if v is None:
            continue
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            continue
    return out


def _mean(xs: list) -> float | None:
    return (sum(xs) / len(xs)) if xs else None


def assess(rows: list, *, min_ratio: float = MIN_RATIO,
           min_absolute: float = MIN_ABSOLUTE_USD) -> dict:
    """Judge one token's volume readings, oldest first.

    `rows` are `token_performance_snapshots`-shaped: anything with
    `volume24h` and, where the source carried it, `buyers_24h`.

    Returns a verdict with its reasoning attached, always. A caller that
    gets SURGING can print why, and a caller that gets UNKNOWN can print
    what was missing -- which is the difference between "we looked and
    it is quiet" and "we could not look", and this codebase has paid for
    confusing those more than once.
    """
    vols = _nums(rows, "volume24h") or _nums(rows, "vol24h_usd")
    out = {"state": UNKNOWN, "readings": len(vols), "ratio": None,
           "recent_usd": None, "baseline_usd": None, "buyers_ratio": None,
           "sustained": 0, "why": ""}
    if len(vols) < MIN_READINGS:
        out["why"] = (f"only {len(vols)} volume readings, and a baseline "
                      f"needs {MIN_READINGS}")
        return out

    recent, base = vols[-RECENT:], vols[:-RECENT]
    # How many readings `sustained` counts out of: the card says "held 2 of
    # the last 3", never "in a row" -- [over, under, over] passes with 2 --
    # and `audit/render.py` cannot import RECENT.
    out["recent_n"] = len(recent)
    if not base:
        out["why"] = "no readings before the recent window to compare with"
        return out
    baseline = _mean(base)
    out["baseline_usd"] = round(baseline, 2)
    out["recent_usd"] = round(max(recent), 2)
    if not baseline or baseline <= 0:
        # A baseline of zero makes every ratio infinite, which is how a
        # token with no history becomes the biggest surge on the board.
        out["why"] = "the baseline volume is zero, so no ratio means anything"
        return out
    out["ratio"] = round(max(recent) / baseline, 2)

    # SUSTAINED, not peaked. Count how many of the recent readings clear
    # BOTH bars -- one is the spike this module exists to refuse.
    bar = max(baseline * float(min_ratio), baseline + float(min_absolute))
    clear = [v for v in recent if v >= bar]
    out["sustained"] = len(clear)
    if len(clear) < MIN_SUSTAINED:
        out["state"] = STEADY
        out["why"] = (
            f"{len(clear)} of {len(recent)} recent readings cleared the bar, "
            f"and a surge needs {MIN_SUSTAINED} -- one is a spike")
        return out

    # BROADENING. Volume up with the same buyers is wash, or one whale
    # reloading. Where the counts exist they must rise; where they do not
    # the verdict carries that rather than passing in silence.
    buyers = _nums(rows, "buyers_24h")
    if len(buyers) >= MIN_READINGS:
        b_recent, b_base = buyers[-RECENT:], buyers[:-RECENT]
        b_baseline = _mean(b_base) or 0.0
        if b_baseline > 0:
            ratio = max(b_recent) / b_baseline
            out["buyers_ratio"] = round(ratio, 2)
            if ratio < MIN_BUYER_RATIO:
                out["state"] = STEADY
                out["why"] = (
                    f"volume is {out['ratio']}x but unique buyers are only "
                    f"{round(ratio, 2)}x -- the same people trading more, "
                    f"not more people arriving")
                return out
    else:
        out["why_buyers"] = ("no buyer counts on these readings, so the "
                             "broadening test could not run")

    out["state"] = SURGING
    out["why"] = (
        f"volume {out['ratio']}x its baseline (${out['baseline_usd']:,.0f} "
        f"to ${out['recent_usd']:,.0f}) and held across {len(clear)} of "
        f"{len(recent)} readings")
    if out.get("buyers_ratio"):
        out["why"] += f", with {out['buyers_ratio']}x the unique buyers"
    return out


def surging(rows: list) -> bool:
    """The question most callers actually have."""
    return assess(rows).get("state") == SURGING
