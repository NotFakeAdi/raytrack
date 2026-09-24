"""Point-in-time rules for an outside provider. The part that can leak.

Phase 4 built a dataset whose whole claim is that a feature was computable
at T0. Everything else in this phase is enrichment; this module is the part
that can quietly destroy that claim, so it is small, it is separate, and
every rule in it is a refusal rather than a conversion.

THE THREE CLOCKS, and why none of them substitutes for another:

  PROVIDER_REFERENCE_TS   what Nansen says the answer is ABOUT
  RETRIEVED_AT            when RayTrack asked
  KNOWLEDGE_TS            the earliest moment RayTrack could have known it

For a CURRENT_ONLY endpoint, knowledge time IS retrieval time. A label
fetched today about a wallet that has existed for six months is not
something this bot knew six months ago; it is something it learned today.
Putting it into a historical training example dated six months back hands
the model the answer.

For a POINT_IN_TIME endpoint, Nansen reconstructs the state at a past day
and resolves labels as of that day -- so the provider reference time is
genuinely historical. Knowledge time is still retrieval time, and the two
worlds stay separate exactly as `learning.contract` requires: MARKET as-of
may use the provider reference, KNOWLEDGE as-of may not.

And the granularity problem, which is the one that would have been invisible:
Nansen's as-of is a calendar day; RayTrack's T0 is a second. Asking for T0's
OWN day returns a state computed at the end of it, which for an early-morning
T0 is most of a day of future. So the anchor is the day STRICTLY BEFORE, and
the staleness that buys is recorded on the fact rather than rounded away.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from . import contract as nc

# What a historical answer is allowed to be worth. A day-before anchor is
# between 24 and 48 hours stale by construction; past this the answer is
# reported with its age and is not offered as a feature at all.
MAX_ANCHOR_STALENESS_S = 60 * 60 * 72


def _utc_day(ts: int) -> datetime:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0)


def as_of_for(t0: int) -> dict:
    """The historical anchor for a T0, with the cost of choosing it.

    Returns the `as_of_date` string an endpoint wants, the timestamp that
    date actually denotes, and how stale the answer therefore is. Never
    returns T0's own calendar day: that day's snapshot is computed at the
    END of the day and contains the future.
    """
    t0 = int(t0 or 0)
    if t0 <= 0:
        return {"as_of_date": None, "state": nc.UNAVAILABLE,
                "why": "no reference time, so there is no day to anchor to"}
    day = _utc_day(t0)
    anchor = day - timedelta(days=1)
    # The end of the anchor day is the latest moment its snapshot can
    # contain, and that is what the staleness is measured from -- not from
    # the start of the day, which would flatter it by 24 hours.
    anchor_end = int((anchor + timedelta(days=1)).timestamp()) - 1
    stale = max(0, t0 - anchor_end)
    return {
        "as_of_date": anchor.strftime("%Y-%m-%d"),
        "anchor_ts": int(anchor.timestamp()),
        "anchor_end_ts": anchor_end,
        "reference_ts": t0,
        "staleness_s": stale,
        "state": nc.AVAILABLE,
        "why": nc.PIT_DAY_GRANULARITY_NOTE,
    }


def covered(chain: str, as_of_date: str | None) -> bool:
    """Does Nansen have data for this chain on this day at all?

    Robinhood begins on 2026-04-30. A request before a chain's first day is
    not an error -- it comes back empty, and an empty holder list reads as
    "nobody held it", which is the most dangerous shape a missing answer
    can take. So it is refused here instead.
    """
    if not as_of_date:
        return False
    first = nc.COVERAGE_FROM.get((chain or "").lower())
    return bool(first and as_of_date >= first)


def knowledge_ts(endpoint_key: str, retrieved_at: int,
                 provider_reference_ts: int | None = None) -> int:
    """When RayTrack could FIRST have known this. Always retrieval time.

    Both endpoint families answer the same way here and that is the point.
    A point-in-time endpoint tells you what was true in March; it does not
    tell you that you knew it in March. Knowledge time is when you asked,
    whatever the answer was about.
    """
    return int(retrieved_at)


def usable_for_training(fact: dict, world: str, t0: int) -> dict:
    """May this enrichment fact be a feature of a historical example?

    Three ways to say no, and they are different reasons:

      * the endpoint is CURRENT_ONLY -- there is no historical answer, only
        today's answer misfiled;
      * the fact's knowledge time is after T0 -- RayTrack did not have it;
      * the anchor is too stale to stand in for T0.

    A no is UNKNOWN or UNAVAILABLE, never a zero and never a default. This
    returns a decision with its reason so the refusal is reportable rather
    than a silently absent column.
    """
    from learning import contract as lc

    ep = nc.ENDPOINTS.get(fact.get("endpoint") or "")
    pit = (ep or {}).get("point_in_time", nc.CURRENT_ONLY)
    t0 = int(t0 or 0)
    know = int(fact.get("knowledge_ts") or fact.get("retrieved_at") or 0)
    ref = fact.get("provider_reference_ts")

    if world == lc.AS_OF_KNOWLEDGE:
        # The strict world. Only a fact this bot actually held at T0.
        if not know or know > t0:
            return {"usable": False, "state": nc.UNKNOWN,
                    "why": "RayTrack retrieved this after T0, so it was not "
                           "knowledge it had then. A point-in-time answer "
                           "about the past is still learned today"}
        if pit != nc.POINT_IN_TIME and know > t0:
            return {"usable": False, "state": nc.UNKNOWN,
                    "why": "this endpoint answers about now"}
        return {"usable": True, "state": nc.AVAILABLE,
                "why": "retrieved before T0, so it was held then"}

    if world == lc.AS_OF_MARKET:
        # The market world asks what was TRUE, not what was known -- so a
        # genuine point-in-time reconstruction qualifies and a current
        # reading does not, however recently it was taken.
        if pit != nc.POINT_IN_TIME:
            return {"usable": False, "state": nc.UNAVAILABLE,
                    "why": "CURRENT_ONLY: this endpoint has no historical "
                           "answer to give, so there is nothing to place at "
                           "T0"}
        if not ref or int(ref) > t0:
            return {"usable": False, "state": nc.UNKNOWN,
                    "why": "the provider's reference time is not before T0"}
        stale = int(fact.get("staleness_s") or (t0 - int(ref)))
        if stale > MAX_ANCHOR_STALENESS_S:
            return {"usable": False, "state": nc.STALE,
                    "why": f"the anchor is {stale // 3600}h before T0, past "
                           f"the {MAX_ANCHOR_STALENESS_S // 3600}h bound"}
        return {"usable": True, "state": nc.AVAILABLE,
                "why": f"reconstructed as of a day {stale // 3600}h before T0"}

    return {"usable": False, "state": nc.UNAVAILABLE,
            "why": f"{world} is not a world this layer knows"}


def stamp(endpoint_key: str, *, provider_reference_ts: int | None = None,
          staleness_s: int | None = None, now: int | None = None) -> dict:
    """The three clocks and the capability, attached to every fact.

    Written once, here, so no call site has to remember which of the three
    it is holding. A fact without these is refused by the store.
    """
    now = int(now or time.time())
    ep = nc.ENDPOINTS.get(endpoint_key) or {}
    pit = ep.get("point_in_time", nc.CURRENT_ONLY)
    return {
        "endpoint": endpoint_key,
        "point_in_time": pit,
        "point_in_time_supported": pit == nc.POINT_IN_TIME,
        "provider_reference_ts": (int(provider_reference_ts)
                                  if provider_reference_ts else None),
        "retrieved_at": now,
        "knowledge_ts": knowledge_ts(endpoint_key, now,
                                     provider_reference_ts),
        "staleness_s": (int(staleness_s) if staleness_s is not None else None),
        "schema_version": nc.ENRICHMENT_SCHEMA_VERSION,
    }
