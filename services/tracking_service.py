"""The one implementation of tracking. Telegram, the dashboard and the worker
all end here.

The rule this package exists for applies hardest to this feature. Tracking is
reachable from an inline keyboard, from a dashboard form and from a scheduler,
and three copies of "what does 15m mean" is three chances for a subscription to
be checked on a cadence nobody chose. So the vocabulary -- which intervals
exist, which events exist, what a threshold defaults to, when the next check
falls due -- is written once, here, and everything else asks.

## The cost model, which is the whole point of the change

Work is in three tiers and only the third costs money:

  FREE      Reading rows the bot already wrote. Wallet events, position
            events and follow-up checkpoints are all of this kind --
            `data/followup.py` never fetches, by design.
  CHEAP     One passive market read per alert, batched per token, so
            historical performance stays gradeable (SS7).
  PAID      A tracking check that selected a TOKEN event. One market read,
            for one token, because somebody asked.

Before this change every alert bought six of the third tier automatically.
Now nothing does: `wants_token_data` returns False for a subscription that
selected only wallet events, and such a subscription costs zero provider calls
for its whole life.

## Scheduling

Selected intervals are a CADENCE, not offsets from the alert. Somebody who
picks 15m means "look every fifteen minutes", and picking 15m + 1h + 6h means
the union of those marks -- which collapses to every 15m, and is one check at
each moment rather than three. `next_due` computes it from `starts_at` so the
marks stay aligned across restarts and a worker that ran late does not shift
the whole schedule.

`MIN_INTERVAL_SEC` and `MAX_ACTIVE_PER_CHAT` are the two ceilings on what one
room can spend.
"""
from __future__ import annotations

import math
import re
import time

from audit import cardkit
from data import store as datastore
from data import tracking as dt

# --------------------------------------------------------- the vocabulary --

# The interval names a user may choose, and the only place they become seconds.
# Matches data.repo.HORIZONS deliberately: a tracking checkpoint and a
# performance horizon that share a name must mean the same duration, or the
# dashboard puts two different things in one column.
INTERVALS: dict[str, int] = {
    "5m": 300, "15m": 900, "30m": 1800,
    "1h": 3600, "6h": 21600, "12h": 43200, "24h": 86400,
}

# The floor on how often anything may be checked. A user asking for something
# faster than this is asking the bot to poll an index harder than the index
# will answer.
MIN_INTERVAL_SEC = 300

# The floor on how often a subscription may read a MARKET, whatever cadence it
# chose. This exists because the two ceilings above are not enough on their
# own: measured after the change, a 5m subscription with a token event selected
# would take 288 lookups over 24h -- more than the entire bot spent per day on
# automatic follow-ups before any of this. That would have replaced one kind of
# waste with a worse one, behind a button somebody could press by accident.
#
# So the cadence still governs the FREE half at full speed -- wallet and
# position events are evaluated every 5m if that is what was asked for -- and
# the paid half is throttled to this. 24h of the worst case is 48 lookups
# rather than 288, and the panel says so rather than quietly doing less than
# the form implied.
MARKET_MIN_INTERVAL_SEC = 1800

# Durations offered for a subscription, and the ceiling on a custom one.
#
# NO_END IS "UNTIL I STOP" (owner 2026-11-06: "change that 7d to until I say").
# Stored the way a /watch with no end is (`cardkit.NO_END_S`, a clock a
# century out), so every reader that checks `expires_at > now` keeps working
# and `cardkit.endless` is the one test of "this never runs out". The ceiling
# on a custom number is the same clock: `/watch CA 300d` turns tracking on for
# 300 days, and the old 14-day cap would have quietly stopped it at day 14.
NO_END = "forever"
DURATIONS: dict[str, int] = {
    "1h": 3600, "6h": 21600, "12h": 43200,
    "24h": 86400, "3d": 259200, "7d": 604800,
    NO_END: cardkit.NO_END_S,
}
# What a button and a sentence call a duration, where the key is not words.
DURATION_LABELS = {NO_END: "Until I stop"}
MAX_DURATION_SEC = cardkit.NO_END_S
MAX_ACTIVE_PER_CHAT = 25


def duration_label(name) -> str:
    return DURATION_LABELS.get(name, str(name))

# Events, grouped the way the forms group them. The value is what the card and
# the dashboard print, so a name is written once here and nowhere else.
#
# `short` IS FOR THE PHONE, and only the phone. Telegram gives every button
# in a row the same width, so a row is only as readable as its widest
# member -- "Dormant / re-entry" rendered as "Dormant / re-..." beside a
# short label that fit perfectly. Shortening `label` instead would change
# what the dashboard and the cards say, and those have room; this is a fact
# about a narrow keyboard, not about the event. Absent, `label` is used.
#
# `needs` says which tier the event is in and is what the cost model is built
# from -- "market" is the only value that can cause a provider call.
#
# There is no `transfer` checkbox: RayTrack records no token transfers, so
# the box would be a control that can never fire.
WALLET_EVENTS: dict[str, dict] = {
    "whale_buy":    {"label": "Whale buy",        "needs": "rows"},
    "dormant":      {"label": "Dormant / re-entry", "needs": "rows",
                     "short": "Dormant"},
    "fresh":        {"label": "Fresh wallet",     "needs": "rows"},
    "dca":          {"label": "DCA / add",        "needs": "rows"},
    "sell":         {"label": "Partial sell",     "needs": "rows"},
    "exit":         {"label": "Full exit",        "needs": "rows"},
    "smart_money":  {"label": "New smart money",  "needs": "rows",
                     "short": "Smart money"},
}
TOKEN_EVENTS: dict[str, dict] = {
    "price_move":     {"label": "Price move",      "needs": "market",
                       "threshold": "price_pct"},
    "mcap_move":      {"label": "Market cap move", "needs": "market",
                       "threshold": "mcap_pct", "short": "MC move"},
    "liquidity_move": {"label": "Liquidity move",  "needs": "market",
                       "threshold": "liquidity_pct", "short": "Liquidity"},
    "volume_spike":   {"label": "Volume spike",    "needs": "market",
                       "threshold": "volume_x"},
}
POSITION_EVENTS: dict[str, dict] = {
    "wallet_add":    {"label": "Wallet adds",     "needs": "rows",
                      "threshold": "add_usd", "short": "Adds"},
    "wallet_reduce": {"label": "Wallet reduces",  "needs": "rows",
                      "threshold": "reduce_pct", "short": "Reduces"},
    "wallet_exit":   {"label": "Wallet exits",    "needs": "rows",
                     "short": "Exits"},
    # Needs a price as well as a quantity, so it is a market event wearing a
    # position label. Marked honestly rather than filed under "rows" -- the
    # `needs` value is what the cost model reads, and mislabelling one event
    # would make a subscription cost money while the card said it did not.
    "position_cross": {"label": "Position crosses", "needs": "market",
                       "threshold": "position_usd", "short": "Crosses"},
}
EVENTS: dict[str, dict] = {**WALLET_EVENTS, **TOKEN_EVENTS, **POSITION_EVENTS}

# The market events measured as a PERCENTAGE against the starting baseline,
# and therefore the ones that need an announced level remembered -- otherwise
# a token that moved past the threshold once is past it on every check
# afterwards and says so every time. See `crossed_after`.
#
# `volume_spike` is deliberately not here: it is a multiple rather than a
# percentage, so "one threshold further" means a different arithmetic and it
# is handled beside its own test.
_LEVELLED = frozenset({"price_move", "mcap_move", "liquidity_move"})

# Thresholds, and the defaults a form starts at. A threshold with no default
# would let a saved subscription mean "notify on any movement at all", which is
# the noise this change exists to remove.
THRESHOLDS: dict[str, dict] = {
    "price_pct":     {"label": "Price move %",     "default": 20.0, "min": 1.0,
                      "max": 1000.0, "unit": "%"},
    "mcap_pct":      {"label": "Market cap move %", "default": 25.0, "min": 1.0,
                      "max": 1000.0, "unit": "%"},
    "liquidity_pct": {"label": "Liquidity move %", "default": 25.0, "min": 1.0,
                      "max": 1000.0, "unit": "%"},
    "volume_x":      {"label": "Volume vs start",  "default": 2.0, "min": 1.1,
                      "max": 100.0, "unit": "x"},
    "add_usd":       {"label": "Wallet adds over", "default": 500.0, "min": 1.0,
                      "max": 10_000_000.0, "unit": "$"},
    "reduce_pct":    {"label": "Wallet reduces by", "default": 25.0, "min": 1.0,
                      "max": 100.0, "unit": "%"},
    "position_usd":  {"label": "Position crosses", "default": 10_000.0,
                      "min": 10.0, "max": 100_000_000.0, "unit": "$"},
}

# What a form is pre-filled with when somebody enables tracking without
# choosing anything, and what /watch switches on by itself. The OWNER'S
# preset (2026-11-06, a screenshot of the form with these ticked): every
# wallet event, checked at 1h and 6h, until stopped. Still no token event,
# so the default subscription costs ZERO provider calls and only speaks when
# a wallet actually does something.
DEFAULTS = {
    "duration": NO_END,
    "intervals": ["1h", "6h"],
    "events": list(WALLET_EVENTS),
}

# The two results a check can have, named because SS23 asks for them by name.
NO_CHANGE, EVENT_TRIGGERED, ERROR = "no_change", "event", "error"

ACTIVE, PAUSED, EXPIRED, STOPPED = dt.ACTIVE, dt.PAUSED, dt.EXPIRED, dt.STOPPED


def _now() -> int:
    return int(time.time())


# ---------------------------------------------------------- the schedule --

def normalise_intervals(names) -> list[str]:
    """Known names only, deduplicated, ordered shortest first.

    Anything below MIN_INTERVAL_SEC is dropped rather than clamped up. Silently
    turning a request for 1m into 5m would have the card say 1m and the worker
    do something else, and a subscription whose stated cadence is not its real
    one cannot be reasoned about by the person paying for it.
    """
    out = [n for n in dict.fromkeys(names or [])
           if n in INTERVALS and INTERVALS[n] >= MIN_INTERVAL_SEC]
    return sorted(out, key=lambda n: INTERVALS[n])


def normalise_events(names) -> list[str]:
    return [n for n in dict.fromkeys(names or []) if n in EVENTS]


def normalise_thresholds(values) -> dict:
    """Only known keys, only inside their band, defaults for what is missing.

    A threshold outside its band is clamped rather than dropped: somebody who
    typed 5000% meant "a lot", and dropping it would silently restore a 20%
    default that fires forty times.
    """
    out = {}
    for key, spec in THRESHOLDS.items():
        raw = (values or {}).get(key)
        try:
            v = float(raw) if raw is not None else None
        except (TypeError, ValueError):
            v = None
        if v is None:
            v = spec["default"]
        out[key] = max(spec["min"], min(spec["max"], v))
    return out


def duration_seconds(duration, *, names=None, ceiling=None,
                     default=None) -> int:
    """A named duration, or a number of seconds, bounded either way.

    `names` / `ceiling` / `default` let wallet digests keep their own
    vocabulary and 14-day cap through this ONE parser (they offer no
    "Until I stop")."""
    names = DURATIONS if names is None else names
    ceiling = MAX_DURATION_SEC if ceiling is None else ceiling
    if isinstance(duration, str) and duration in names:
        return names[duration]
    try:
        secs = int(float(duration))
    except (TypeError, ValueError):
        return names[default or DEFAULTS["duration"]]
    return max(MIN_INTERVAL_SEC, min(ceiling, secs))


def next_due(starts_at: int, intervals, after: int | None = None) -> int | None:
    """The next moment any selected cadence lands, measured from the start.

    From `starts_at` rather than from the last check on purpose. A worker that
    ran ninety seconds late must not push every later checkpoint ninety seconds
    out, and a restart must not restart the cadence -- otherwise a 6h
    subscription on a bot that redeploys twice a day never reaches six hours.

    Returns None when nothing was selected, which is a real configuration: a
    subscription with events but no intervals is checked when its events are
    evaluated, not on a clock.
    """
    secs = [INTERVALS[n] for n in normalise_intervals(intervals)]
    if not secs:
        return None
    after = _now() if after is None else after
    marks = []
    for step in secs:
        elapsed = max(0, after - starts_at)
        marks.append(starts_at + (math.floor(elapsed / step) + 1) * step)
    return min(marks)


def wants_token_data(sub: dict, now: int | None = None) -> bool:
    """Should this check read a market?

    Two questions, and both have to be yes. Does the subscription have a market
    event at all -- the line between a free subscription and a paid one, asked
    before the call rather than after. And is it due one, given
    MARKET_MIN_INTERVAL_SEC.

    A subscription with only wallet events never touches a provider for its
    whole life. One with a 5m cadence and a price threshold evaluates its free
    half every 5m and reads a market every 30, which is the difference between
    48 lookups a day and 288.
    """
    if not any(EVENTS.get(e, {}).get("needs") == "market"
               for e in (sub.get("events") or [])):
        return False
    last = (sub.get("baseline") or {}).get("market_ts")
    if not last:
        return True
    return (now or _now()) - int(last) >= MARKET_MIN_INTERVAL_SEC


def market_paced(sub: dict) -> bool:
    """Is this subscription's cadence faster than its market reads can be?

    Printed on the panel. A form that accepted 5m and then quietly read a
    market every 30 would be doing something other than what it said, which is
    worse than refusing the cadence outright.
    """
    ivals = [INTERVALS[n] for n in normalise_intervals(sub.get("intervals"))]
    return bool(ivals) and min(ivals) < MARKET_MIN_INTERVAL_SEC and any(
        EVENTS.get(e, {}).get("needs") == "market"
        for e in (sub.get("events") or []))


# ------------------------------------------------------------ lifecycle --

def describe(sub: dict | None) -> dict:
    """The tracking state, in the shape every front end prints.

    Always returns something. A token nobody has tracked has no row, and
    "TRACKING: OFF" is the honest reading of that -- not an error and not an
    empty panel.
    """
    if not sub:
        return {"tracking": False, "status": None, "expires_in": None,
                "intervals": [], "events": [], "thresholds": {}}
    now = _now()
    live = sub.get("status") == ACTIVE and (sub.get("expires_at") or 0) > now
    return {
        "tracking": live,
        "id": sub.get("id"),
        "status": (EXPIRED if sub.get("status") == ACTIVE and not live
                   else sub.get("status")),
        "chain": sub.get("chain"),
        "token": sub.get("token"),
        "symbol": sub.get("symbol"),
        "expires_at": sub.get("expires_at"),
        "expires_in": max(0, (sub.get("expires_at") or 0) - now) if live else None,
        "intervals": sub.get("intervals") or [],
        "events": sub.get("events") or [],
        "thresholds": sub.get("thresholds") or {},
        "next_check_ts": sub.get("next_check_ts"),
        "checks": sub.get("checks") or 0,
        "no_change": sub.get("no_change") or 0,
        "events_fired": sub.get("events_fired") or 0,
        "provider_calls": sub.get("provider_calls") or 0,
        # Whether the CONFIGURATION can cost anything, not whether this
        # particular moment is due a lookup. A card saying "no lookups" because
        # the throttle happens to be closed right now would be true for thirty
        # minutes and misleading for the rest.
        "costs_provider_calls": any(
            EVENTS.get(e, {}).get("needs") == "market"
            for e in (sub.get("events") or [])),
        "market_paced": market_paced(sub),
        "market_min_interval": MARKET_MIN_INTERVAL_SEC,
    }


def get(chat_id: int, chain: str, token: str) -> dict:
    return describe(dt.get(chat_id, chain, token))


def by_id(tracking_id: int) -> dict | None:
    """The raw subscription row, for the worker and the test route.

    Raw rather than described because both callers pass it to `evaluate`, which
    needs `last_check_ts` and `starts_at` -- fields `describe` deliberately
    leaves out of the shape a front end prints.
    """
    return dt.by_id(tracking_id)


def enable(chat_id: int, chain: str, token: str, *, symbol=None,
           duration=None, intervals=None, events=None, thresholds=None,
           created_by=None, baseline=None) -> dict:
    """Create or replace this room's subscription. Idempotent by construction.

    Saving the same configuration twice is one subscription, because the table
    constrains it -- see data/tracking.upsert. This function only decides what
    the row should say.

    A subscription with neither intervals nor events is refused rather than
    stored. It would be an ACTIVE row that can never notify anybody and can
    never be told apart from a misconfigured one.
    """
    ivals = normalise_intervals(intervals if intervals is not None
                                else DEFAULTS["intervals"])
    evs = normalise_events(events if events is not None else DEFAULTS["events"])
    if not ivals and not evs:
        return {"ok": False, "error": "nothing selected",
                "detail": "Choose at least one interval or one event."}

    existing = dt.get(chat_id, chain, token)
    if not existing and dt.active_count(chat_id) >= MAX_ACTIVE_PER_CHAT:
        return {"ok": False, "error": "too many",
                "detail": f"This chat already tracks {MAX_ACTIVE_PER_CHAT} "
                          f"tokens. Stop one first."}

    now = _now()
    secs = duration_seconds(duration if duration is not None
                            else DEFAULTS["duration"])
    starts = now
    tid = dt.upsert(
        chat_id, chain, token, symbol=symbol, starts_at=starts,
        expires_at=starts + secs, intervals=ivals, events=evs,
        thresholds=normalise_thresholds(thresholds), baseline=baseline,
        next_check_ts=next_due(starts, ivals, after=now),
        created_by=created_by, status=ACTIVE)
    if not tid:
        return {"ok": False, "error": "store unavailable",
                "detail": "Tracking could not be saved."}
    return {"ok": True, "created": not existing,
            **describe(dt.by_id(tid))}


def pause(tracking_id: int) -> dict:
    sub = dt.by_id(tracking_id)
    if not sub:
        return {"ok": False, "error": "not found"}
    dt.set_status(tracking_id, PAUSED)
    return {"ok": True, **describe(dt.by_id(tracking_id))}


def resume(tracking_id: int) -> dict:
    """Back onto the schedule, with the next mark recomputed from now.

    Not from where it was paused: a subscription paused for two days would
    otherwise wake with a due timestamp far in the past and check immediately,
    then again on the next mark, which reads as the pause having done nothing.
    """
    sub = dt.by_id(tracking_id)
    if not sub:
        return {"ok": False, "error": "not found"}
    if (sub.get("expires_at") or 0) <= _now():
        dt.set_status(tracking_id, EXPIRED)
        return {"ok": False, "error": "expired",
                "detail": "That subscription has already run out."}
    dt.set_status(tracking_id, ACTIVE,
                  next_check_ts=next_due(sub["starts_at"], sub["intervals"]))
    return {"ok": True, **describe(dt.by_id(tracking_id))}


def stop(tracking_id: int) -> dict:
    sub = dt.by_id(tracking_id)
    if not sub:
        return {"ok": False, "error": "not found"}
    dt.set_status(tracking_id, STOPPED)
    return {"ok": True, **describe(dt.by_id(tracking_id))}


def stop_for(chat_id: int, chain: str, token: str) -> dict:
    sub = dt.get(chat_id, chain, token)
    if not sub:
        return {"ok": False, "error": "not found"}
    return stop(sub["id"])


# ------------------------------------------------- tracking follows /watch --

def follow_watch(chat_id: int, chain: str, token: str, *, until: int,
                 symbol=None, extended: bool = False, user_id=None) -> dict:
    """Tracking ON for a watch the room just placed or extended.

    Owner 2026-11-06: "after I do /watch the notifications are off, keep them
    on" -- the watchlist showed a 🔕 beside every token. A /watch IS the
    room asking, so this is not the unasked follow-up `wants` exists to stop.

    It runs as long as the watch does: no end for a watch with none
    (`cardkit.endless`), else to the watch's own end, so `/watch CA 3d`
    stops checking when the watch stops. The room's own choices stand:
    a live subscription keeps its events, intervals and thresholds and only
    gains time; a PAUSED or STOPPED one on an EXTENDED watch is left as the
    room set it (somebody who switched tracking off and then added a day to
    the watch did not ask for it back). Never raises.
    """
    try:
        left = max(MIN_INTERVAL_SEC, int(until) - _now())
        dur = NO_END if cardkit.endless(left) else left
        sub = dt.get(chat_id, chain, token)
        live = describe(sub)
        if live.get("tracking"):
            have = live.get("expires_in") or 0
            if cardkit.endless(have) or have >= left:
                return {"ok": True, "kept": True, **live}
            return enable(chat_id, chain, token, symbol=symbol or live.get("symbol"),
                          duration=dur, intervals=live.get("intervals"),
                          events=live.get("events"),
                          thresholds=live.get("thresholds"),
                          baseline=(sub or {}).get("baseline"),
                          created_by=user_id)
        if extended and (sub or {}).get("status") in (PAUSED, STOPPED):
            return {"ok": True, "kept": True, **live}
        return enable(chat_id, chain, token, symbol=symbol, duration=dur,
                      intervals=list(DEFAULTS["intervals"]),
                      events=list(DEFAULTS["events"]),
                      thresholds=(sub or {}).get("thresholds"),
                      created_by=user_id)
    except Exception as e:                                   # noqa: BLE001
        print("[tracking] not switched on with the watch",
              type(e).__name__, str(e)[:120])
        return {"ok": False, "error": "store unavailable",
                "detail": "Tracking could not be switched on."}


def adopt_watches(seats) -> int:
    """Tracking ON for watches placed before /watch switched it on itself.

    The owner's watchlist read 🔕 PEAK / RAYDOG / HOPE when this was asked
    for, and those watches were placed before the rule existed. Adopted:
    a seat with NO tracking row, or one whose row merely RAN OUT (status
    expired, or active past its end -- the old 24h default). Never a row
    the room PAUSED or STOPPED by hand, and never a live one. .579 skipped
    every row, and production had 33 expired ones: a watch whose tracking
    lapsed under the old default kept its 🔕. Safe on every boot: an
    adopted seat is live, so the next boot passes it. `seats` is
    `audit.watch.live_seats()`. Returns how many were switched on."""
    n = 0
    for chat_id, chain, token, until, symbol in seats or []:
        try:
            row = dt.get(chat_id, chain, token)
        except Exception:                                    # noqa: BLE001
            continue
        if row and (row.get("status") in (PAUSED, STOPPED)
                    or describe(row).get("tracking")):
            continue
        if follow_watch(chat_id, chain, token, until=until,
                        symbol=symbol).get("ok"):
            n += 1
    return n


def end_with_watch(chat_id: int, chain: str, token: str) -> bool:
    """/unwatch switches the room's tracking of that token off too.

    Tracking reads the alerts the WATCH writes, so with the watch gone it
    could only sit there -- and with "Until I stop" a forgotten one would be
    on the room's tracking list (MAX_ACTIVE_PER_CHAT) for ever. Never raises.
    """
    try:
        sub = dt.get(chat_id, chain, token)
        if not sub or sub.get("status") not in (ACTIVE, PAUSED):
            return False
        dt.set_status(sub["id"], STOPPED)
        return True
    except Exception as e:                                   # noqa: BLE001
        print("[tracking] not stopped with the watch",
              type(e).__name__, str(e)[:120])
        return False


def expire_due() -> int:
    """Run by the worker. Every subscription past its expiry leaves the queue."""
    return dt.expire_due()


def for_chat(chat_id: int, **kw) -> list[dict]:
    return [describe(s) for s in dt.for_chat(chat_id, **kw)]


def due(limit: int = 25) -> list[dict]:
    return dt.due(limit=limit)


def health(hours: int = 1) -> dict:
    return dt.health(hours=hours)


def record_check(sub: dict, *, result: str, next_check_ts: int | None,
                 provider_calls: int = 0, events=None,
                 detail: str | None = None) -> bool:
    """Write the outcome of one check and schedule the next.

    Takes the subscription rather than an id so the check row carries the room
    and token without the worker having to pass them separately -- the cost
    ledger is only useful if you can tell whose spending it was.
    """
    return dt.record_check(
        sub["id"], result=result, next_check_ts=next_check_ts,
        provider_calls=provider_calls, events=events, detail=detail,
        chat_id=sub.get("chat_id"), chain=sub.get("chain"),
        token=sub.get("token"),
        reason=",".join(sub.get("intervals") or []) or "events")


def set_baseline(tracking_id: int, baseline: dict) -> bool:
    return dt.set_baseline(tracking_id, baseline)


def learn_symbol(tracking_id: int, symbol: str) -> bool:
    """Fill in a ticker a market read discovered. Never overwrites one."""
    return dt.learn_symbol(tracking_id, symbol)


def note_market_read(sub: dict, market: dict | None) -> bool:
    """Stamp when this subscription last read a market, and seed its baseline.

    Two jobs in one write because they happen at the same moment and a second
    write would be a second row-lock for one fact.

    The BASELINE is taken on the first successful reading rather than when
    somebody presses Save, so enabling tracking costs no provider call at all
    -- a form tapped twice would otherwise be two lookups for one subscription.
    It is never overwritten afterwards: thresholds measure from where the token
    was when tracking started, and a baseline that followed the price would
    make every threshold unreachable.
    """
    base = dict(sub.get("baseline") or {})
    if not base.get("priceUsd") and not base.get("marketCap"):
        base.update(baseline_from(market) or {})
    base["market_ts"] = _now()
    return dt.set_baseline(sub["id"], base)


def checks(tracking_id: int, limit: int = 50) -> list[dict]:
    return dt.checks(tracking_id, limit=limit)


# ------------------------------------------------ the notification policy --

def wants(chat_id: int, chain: str, token: str,
          event: str | None = None, *, created_ts: int | None = None) -> bool:
    """The central gate: may the bot send an unsolicited follow-up here?

    SS21 asks for this to be enforced in one place, and this is the place.
    Everything that is not the initial alert and not a direct answer to a
    command asks this first, so "quiet by default" is one function returning
    False rather than a rule several call sites have to remember.

    An unreadable store answers False. Failing closed is the correct direction
    for a notification: the cost of a missed follow-up is one missed follow-up,
    and the cost of the other mistake is the behaviour this change removes.
    """
    try:
        sub = dt.get(chat_id, chain, token)
    except Exception:
        return False
    if not sub or sub.get("status") != ACTIVE:
        return False
    if (sub.get("expires_at") or 0) <= _now():
        return False
    # Something queued before THIS activation belongs to an earlier one. A
    # room that stopped and re-enabled between two drains got yesterday's
    # queued 24h update the moment it switched tracking back on.
    if created_ts is not None and int(created_ts) < int(sub.get("starts_at") or 0):
        return False
    if event is None:
        return True
    return event in (sub.get("events") or [])


def tracked_tokens(status: str | None = ACTIVE) -> set:
    """Every (chat_id, chain, token) currently entitled to follow-ups.

    Read once per worker pass and used to filter a batch, rather than asking
    `wants` per row -- that was a query per checkpoint on a path whose whole
    justification is that it makes no queries it does not need.
    """
    try:
        rows = datastore.engine.query(
            "SELECT chat_id, chain, token FROM tracking "
            "WHERE status=? AND expires_at>?", (status, _now()))
    except Exception:
        return set()
    return {(r["chat_id"], r["chain"], r["token"]) for r in rows}


# ------------------------------------------------------------- evaluation --

# What a stored label means in this vocabulary. Written as a map rather than a
# chain of ifs because it is read in both directions -- a card names an event
# and the evaluator names a label, and the two have to agree.
_LABEL_EVENTS = {
    "dormant_7d": "dormant", "dormant_10d": "dormant",
    "whale": "whale_buy", "fresh": "fresh", "smart_money": "smart_money",
}


def _wallet_events(sub: dict, since: int) -> list[dict]:
    """Alerts this token produced since the last check.

    Reads `watch_events`, which the alert path already wrote. Nothing is
    fetched: a tracking check that re-read a chain to find what the bot had
    already recorded would be paying twice for one fact, and CLAUDE.md already
    says what a wallet history read costs on a large token.
    """
    wanted = set(sub.get("events") or [])
    if not (wanted & set(_LABEL_EVENTS.values())):
        return []
    rows = datastore.engine.query(
        "SELECT id, wallet, kind, labels, buy_usd, ts, payload, tx_hash "
        "FROM watch_events "
        "WHERE chain=? AND token=? AND ts>? ORDER BY ts LIMIT 40",
        (sub["chain"], sub["token"], since)) or []
    # The cap each buy was made at (alerts.trigger_mcap) and the wallet's
    # worth as the alert read it (alert_wallets, EXACT readings only --
    # data/record.py stores worth_usd NULL for a floor). One batched read; a
    # buy with no alert row has neither. The card names a wallet "Whale"
    # only beside a worth it can print (CARD_SYSTEM_V3 3.3): it printed
    # "Whale bought $586" with no worth anywhere on the card.
    caps: dict = {}
    ids = [r["id"] for r in rows if r.get("id") is not None]
    if ids:
        marks = ",".join("?" for _ in ids)
        for a in datastore.engine.query(
                f"SELECT a.watch_event_id AS watch_event_id, "
                f"MAX(a.trigger_mcap) AS m, "
                f"MAX(CASE WHEN aw.worth_kind = 'exact' THEN aw.worth_usd "
                f"END) AS worth "
                f"FROM alerts a JOIN watch_events w ON w.id = a.watch_event_id "
                f"LEFT JOIN alert_wallets aw ON aw.alert_id = a.id "
                f"AND aw.chain = a.chain AND aw.wallet = w.wallet "
                f"WHERE a.watch_event_id IN ({marks}) "
                f"GROUP BY a.watch_event_id", tuple(ids)) or []:
            caps[a["watch_event_id"]] = a
    out = []
    for r in rows:
        labels = datastore.engine.decode(r.get("labels")) or []
        hits = {_LABEL_EVENTS[l] for l in labels if l in _LABEL_EVENTS}
        reasons = [str(x) for x in ((datastore.engine.decode(r.get("payload"))
                                     or {}).get("reasons") or []) if x]
        alert = caps.get(r.get("id")) or {}
        for name in sorted(hits & wanted):
            # The reason that is ABOUT this event, never reasons[0]: a
            # dormant whale's first reason is its silence, which is not why
            # it is a whale.
            why = _reason_for(name, reasons)
            worth, kind = _worth_for(name, alert.get("worth"), why)
            # One watch_event is one transaction, so the card can link it.
            out.append({"event": name, "wallet": r["wallet"],
                        "usd": r.get("buy_usd"), "ts": r["ts"],
                        "side": "buy", "mcap": alert.get("m"),
                        "worth_usd": worth, "worth_kind": kind,
                        "why": why, "sig": r.get("tx_hash")})
    return out


#: The judge's reason sentence for each label event (audit/watch.py words
#: them: "silent for …", "wallet is N days old, …", "wallet holds …").
_REASON_PREFIX = {"dormant": ("silent for",), "fresh": ("wallet is ",),
                  "whale_buy": ("wallet holds ",)}

#: A whale reason's FLOOR figure, "wallet holds at least $12,345 — in SOL
#: alone, with the rest unpriced" (audit/watch.py). The only place a floor
#: reading is stored: alert_wallets keeps exact worth only.
_FLOOR_REASON = re.compile(r"^wallet holds at least \$([0-9][0-9,]*)\b")


def _reason_for(event: str, reasons: list) -> str | None:
    """The stored reason sentence about `event`, or None -- never a reason
    about some other label."""
    pre = _REASON_PREFIX.get(event)
    if not pre:
        return None
    return next((x for x in reasons if x.startswith(pre)), None)


def _worth_for(event: str, exact, why: str | None) -> tuple:
    """(worth_usd, worth_kind) the alert stood behind, for a whale event:
    the exact reading the alert row stored, else the floor its own reason
    printed, else (None, None) -- unknown, and the card says "Wallet"."""
    if event != "whale_buy":
        return None, None
    try:
        if exact is not None and float(exact) > 0:
            return float(exact), "exact"
    except (TypeError, ValueError):
        pass
    m = _FLOOR_REASON.match(why or "")
    if m:
        v = float(m.group(1).replace(",", ""))
        if v > 0:
            return v, "floor"
    return None, None


def _trade_events(sub: dict, since: int) -> list[dict]:
    """What wallets DID with the token since the last check.

    Buys, sells and exits, derived from `trades` and `positions` -- both
    written by the alert path, both free to read. A buy by a wallet that
    already held is a DCA and a buy by one that did not is an entry; the
    distinction is the position row, not the trade.
    """
    wanted = set(sub.get("events") or [])
    interesting = {"dca", "sell", "exit", "wallet_add", "wallet_reduce",
                   "wallet_exit"}
    if not (wanted & interesting):
        return []
    th = sub.get("thresholds") or {}
    add_usd = float(th.get("add_usd") or THRESHOLDS["add_usd"]["default"])
    reduce_pct = float(th.get("reduce_pct")
                       or THRESHOLDS["reduce_pct"]["default"])

    rows = datastore.engine.query(
        "SELECT wallet, side, qty, usd, price_usd, ts, tx_hash FROM trades "
        "WHERE chain=? AND token=? AND ts>? ORDER BY ts LIMIT 80",
        (sub["chain"], sub["token"], since))
    if not rows:
        return []

    by_wallet: dict = {}
    for r in rows:
        w = by_wallet.setdefault(r["wallet"], {"bought": 0.0, "sold": 0.0,
                                               "sold_qty": 0.0, "bought_qty": 0.0,
                                               "buys": 0, "sells": 0,
                                               "bought_unpriced": 0,
                                               "sold_unpriced": 0,
                                               "price": None, "ts": r["ts"],
                                               "buy_sigs": set(),
                                               "sell_sigs": set()})
        # PER SIDE, and a set. This loop SUMS up to eighty trades into one
        # row, and "the transaction" for a row that is six of them does not
        # exist -- linking one of the six would be a claim the data does
        # not support. One hash survives only where there was one trade.
        #
        # And the UNPRICED rows are counted, not summed as $0: trades.usd is
        # NULL for a trade nobody priced, so one priced plus one unpriced
        # buy printed "added $1.5k" -- a floor shown as a total -- and a
        # window of unpriced buys emitted nothing at all.
        side = "buy" if r["side"] == "buy" else "sell"
        pre = "bought" if side == "buy" else "sold"
        w[f"{side}s"] += 1
        if not r.get("usd"):
            w[f"{pre}_unpriced"] += 1
        else:
            w[pre] += float(r["usd"])
        w[f"{pre}_qty"] += float(r.get("qty") or 0)
        if r.get("tx_hash"):
            w[f"{side}_sigs"].add(r["tx_hash"])
        px = r.get("price_usd") or ((float(r["usd"]) / float(r["qty"]))
                                    if r.get("usd") and r.get("qty") else None)
        if px:
            w["price"] = float(px)
        w["ts"] = max(w["ts"], r["ts"])

    supply = _supply(sub)
    out = []
    for wallet, w in by_wallet.items():
        pos = datastore.engine.one(
            "SELECT qty, buys, closed_ts, rebuild_due FROM positions WHERE "
            "chain=? AND wallet=? AND token=?",
            (sub["chain"], wallet, sub["token"])) or {}
        # A busy pair's row the worker has yet to rebuild (`rebuild_due`,
        # `repo.LIVE_REBUILD_MAX_ROWS`) may not hold the trades this window
        # read: its bag, its exit and its share are unknown this check --
        # never read off a row that is behind (the worker rebuilds marked
        # rows just before this pass, so only legs since then are left).
        behind = pos.get("rebuild_due") is not None
        if behind:
            pos = {}
        closed = bool(pos.get("closed_ts"))
        # What each event needs to stand on its own (Part 6 of the hardening
        # brief): the position before and after, in tokens and at the last
        # trade's price, and the cap that price implies. "Whale buy $2.5k"
        # over a bare address left the reader to guess what $2.5k was.
        after = None if behind else max(0.0, float(pos.get("qty") or 0))
        before = (None if behind
                  else max(0.0, after - w["bought_qty"] + w["sold_qty"]))
        only = lambda sigs: next(iter(sigs)) if len(sigs) == 1 else None
        buy_sig, sell_sig = only(w["buy_sigs"]), only(w["sell_sigs"])
        ctx = {"qty_before": before, "qty_after": after,
               "value_before": (before * w["price"]
                                if w["price"] and before is not None else None),
               "value_after": (after * w["price"]
                               if w["price"] and after is not None else None),
               "mcap": (w["price"] * supply) if (w["price"] and supply) else None,
               "mcap_derived": True}

        buy_money = _side_money(w["bought"], w["bought_unpriced"], w["buys"])
        sell_money = _side_money(w["sold"], w["sold_unpriced"], w["sells"])

        if w["bought_qty"] > 0 or w["bought"] > 0:
            # A DCA is an add by a wallet that was already in. `buys` counts
            # every buy the position ever recorded, so more than one means this
            # was not the entry -- the same test conviction scoring uses.
            if "dca" in wanted and (pos.get("buys") or 0) > 1:
                out.append({"event": "dca", "wallet": wallet, "side": "buy",
                            **buy_money, "ts": w["ts"],
                            "sig": buy_sig, **ctx})
            # Over the bar on its PRICED part alone: a floor over the bar is
            # over it; an unpriced add cannot be said to be.
            if "wallet_add" in wanted and w["bought"] >= add_usd:
                out.append({"event": "wallet_add", "wallet": wallet, "side": "buy",
                            **buy_money, "ts": w["ts"],
                            "sig": buy_sig, **ctx})

        if w["sold"] > 0 or w["sold_qty"] > 0:
            if closed and float(pos.get("qty") or 0) <= 0:
                for name in ("exit", "wallet_exit"):
                    if name in wanted:
                        out.append({"event": name, "wallet": wallet, "side": "sell",
                                    **sell_money, "ts": w["ts"],
                                    "share": 100.0, "sig": sell_sig,
                                    **ctx})
            else:
                # The share sold is a QUANTITY ratio against what is left plus
                # what went out. Proceeds over cost is a return, not a share --
                # it once printed "sold 240% of what it put in".
                held = float(pos.get("qty") or 0) + w["sold_qty"]
                share = ((100.0 * w["sold_qty"] / held)
                         if held and not behind else None)
                if "sell" in wanted:
                    out.append({"event": "sell", "wallet": wallet, "side": "sell",
                                **sell_money, "share": share,
                                "ts": w["ts"], "sig": sell_sig, **ctx})
                if ("wallet_reduce" in wanted and share is not None
                        and share >= reduce_pct):
                    out.append({"event": "wallet_reduce", "wallet": wallet,
                                "side": "sell", **sell_money,
                                "share": share, "ts": w["ts"],
                                "sig": sell_sig, **ctx})
    return out


def _side_money(priced_sum: float, unpriced: int, n: int) -> dict:
    """The money one side of a window moved: the priced sum when every
    trade was priced; a FLOOR when some were not (`usd_floor`: the card says
    "at least"); None when none was -- unpriced, never $0."""
    if unpriced >= n or priced_sum <= 0:
        return {"usd": None}
    return {"usd": priced_sum, **({"usd_floor": True} if unpriced else {})}


def _supply(sub: dict) -> float | None:
    """The token's supply, for putting a trade's price on a market-cap scale:
    the supply on record (tokens.supply, whole tokens), else the one the
    latest stored reading implies. Local reads only; None when neither."""
    try:
        t = datastore.engine.one(
            "SELECT supply FROM tokens WHERE chain=? AND address=?",
            (sub["chain"], sub["token"])) or {}
        if t.get("supply"):
            v = float(t["supply"])
            if v > 0:
                return v
        s = datastore.engine.one(
            "SELECT price_usd, mcap_usd FROM token_performance_snapshots "
            "WHERE chain=? AND token=? AND price_usd>0 AND mcap_usd>0 "
            "ORDER BY ts DESC LIMIT 1", (sub["chain"], sub["token"])) or {}
        if s.get("price_usd") and s.get("mcap_usd"):
            return float(s["mcap_usd"]) / float(s["price_usd"])
    except Exception:                                        # noqa: BLE001
        return None
    return None


def _market_events(sub: dict, market: dict | None) -> list[dict]:
    """Token movement against the baseline taken when tracking started.

    Against the BASELINE, not the previous check: six 4% steps are not a 20%
    move and reporting them as one would make the threshold meaningless. A
    reading that could not be taken produces no event -- a failed lookup is not
    a finding, and "price is unreadable" must never render as "price is flat".
    """
    wanted = set(sub.get("events") or [])
    base = sub.get("baseline") or {}
    if not market or not base:
        return []
    th = sub.get("thresholds") or {}
    # What has already been said about each kind, so the same move is not
    # announced twice. See `crossed_after` for the card this shipped on.
    said = base.get("said") or {}
    out = []
    # ONE INDEX, ONE BASIS. `market_for` answers from DexScreener, else
    # Jupiter, else GeckoTerminal, and DexScreener refuses most calls -- so
    # the baseline and this check can come from different indexes. Their
    # caps are different numbers (GeckoTerminal's falls back to the FDV,
    # `capIsFdv`) and so is their liquidity (deepest pool, one pool's
    # reserve, Jupiter's total): "MC ▲ 25%" across two indexes was a change
    # of source, not of market. Across a switch the cap is measured on the
    # BASELINE's supply (its cap x the price ratio, which any index agrees
    # on), and liquidity is not compared at all. A baseline from before
    # `source` was stored is treated as a switch.
    # CoinGecko onchain is GeckoTerminal's index on a keyed host
    # (`audit/gecko.py`): one index, so `index_of` compares them as one.
    from audit.gecko import index_of
    same_index = bool(base.get("source")) and \
        index_of(base.get("source")) == index_of(market.get("source"))
    same_cap = same_index and \
        bool(base.get("capIsFdv")) == bool(market.get("capIsFdv"))

    for event, field, key in (("price_move", "priceUsd", "price_pct"),
                              ("mcap_move", "marketCap", "mcap_pct"),
                              ("liquidity_move", "liquidityUsd",
                               "liquidity_pct")):
        if event not in wanted:
            continue
        was, now_v = base.get(field), market.get(field)
        derived = False
        if event == "liquidity_move" and not same_index:
            continue
        if event == "mcap_move" and not same_cap:
            bp, np_ = base.get("priceUsd"), market.get("priceUsd")
            if not (was and bp and np_):
                continue
            now_v = float(was) * float(np_) / float(bp)
            derived = True
        if not was or now_v is None:
            continue
        pct = 100.0 * (float(now_v) - float(was)) / float(was)
        limit = float(th.get(key) or THRESHOLDS[key]["default"])
        if abs(pct) < limit:
            continue
        # Already told them about this move? Then it takes another whole
        # threshold of movement to be worth saying again -- and in the SAME
        # direction, because a token that fell 50% and recovered to -20% has
        # not moved another 25% down, it has come back.
        before = said.get(event)
        if before is not None and abs(pct - float(before)) < limit:
            continue
        ev = {"event": event, "pct": pct, "was": was, "now": now_v,
              "said_before": before}
        if event == "mcap_move":
            # The cap's basis travels with it: the card writes FDV for an
            # FDV, and "≈" for a cap put on the baseline's supply.
            if base.get("capIsFdv"):
                ev["capIsFdv"] = True
            if derived:
                ev["derived"] = True
        out.append(ev)

    if "volume_spike" in wanted:
        was, now_v = base.get("volume24h"), market.get("volume24h")
        mult = float(th.get("volume_x") or THRESHOLDS["volume_x"]["default"])
        if was and now_v is not None and float(was) > 0:
            ratio = float(now_v) / float(was)
            before = said.get("volume_spike")
            # A spike is a multiple rather than a percentage, so "another
            # threshold further" is another multiple, not another N points.
            if ratio >= mult and (before is None
                                  or ratio >= float(before) * mult):
                out.append({"event": "volume_spike", "ratio": ratio,
                            "was": was, "now": now_v, "said_before": before})
    return out


def _position_cross(sub: dict, market: dict | None) -> list[dict]:
    """A wallet's holding in this token passing a dollar line.

    Quantity is free -- the bot already wrote the position -- and the price
    comes from the reading this check already took, so it adds no call of its
    own. Only wallets the bot has actually seen buy this token are considered;
    it is not a holder list and does not claim to be one.

    Fires on the CROSSING, not on being above the line. Without that it would
    re-fire on every check for the whole subscription, which is the routine
    noise SS22 asks for the removal of.
    """
    if "position_cross" not in set(sub.get("events") or []):
        return []
    price = (market or {}).get("priceUsd")
    if not price:
        return []
    limit = float((sub.get("thresholds") or {}).get("position_usd")
                  or THRESHOLDS["position_usd"]["default"])
    # Not a row marked `rebuild_due`: a busy pair's position the worker has
    # yet to rebuild (`repo.LIVE_REBUILD_MAX_ROWS`) does not hold its newest
    # legs, so its value is not what the wallet holds. It crosses on the
    # pass after the rebuild, never on a stale quantity.
    rows = datastore.engine.query(
        "SELECT wallet, qty FROM positions WHERE chain=? AND token=? "
        "AND qty>0 AND rebuild_due IS NULL ORDER BY qty DESC LIMIT 25",
        (sub["chain"], sub["token"]))
    seen = set((sub.get("baseline") or {}).get("crossed") or [])
    out = []
    for r in rows:
        usd = float(r["qty"] or 0) * float(price)
        if usd >= limit and r["wallet"] not in seen:
            # `position_usd`, NEVER `usd`. On every other event in this
            # module `usd` is MONEY THAT MOVED -- what the wallet paid or
            # took out -- and the card renders it as "bought $X". This is
            # the value of what the wallet HOLDS. A wallet that put in $3k
            # and rode it to $146k crosses at $146k having bought nothing
            # in this window at all.
            #
            # Reported live with a screenshot: a card reading "12 new buys
            # · net +$606k" over twelve position crossings, and rows saying
            # "0x838c…4ab9 bought $146k" about a holding. Two different
            # facts sharing one key is what let that happen, so they do not
            # share one any more.
            #
            # `basis`: the bag is the stored `positions` row, which folds
            # the TRADES RayTrack saw and nothing else -- for an untracked
            # wallet its alerted buys only, and for any wallet no transfer
            # out. A wallet that sold or moved everything still "now holds
            # $25k" by it, so the card says "by its seen trades", never
            # "holds".
            out.append({"event": "position_cross", "wallet": r["wallet"],
                        "position_usd": usd, "limit": limit,
                        "basis": "seen_trades"})
    return out


def evaluate(sub: dict, market: dict | None = None) -> dict:
    """One tracking check. Returns NO_CHANGE or EVENT_TRIGGERED, and why.

    `market` is passed in already read, so the caller can take one reading per
    TOKEN and share it across every room tracking that token -- several
    subscriptions on one contract must not become several provider calls.

    Nothing is sent from here. This decides; the worker delivers.
    """
    # Never earlier than the activation. `last_check_ts or starts_at` read a
    # stale check stamp in preference to the start, so a re-enabled
    # subscription delivered what happened while nobody had asked.
    since = max(int(sub.get("last_check_ts") or 0),
                int(sub.get("starts_at") or 0))
    events = (_wallet_events(sub, since) + _trade_events(sub, since)
              + _market_events(sub, market) + _position_cross(sub, market))
    if not events:
        return {"result": NO_CHANGE, "events": []}
    # The display name travels WITH the event, so audit/render.py can print it
    # without importing this module. Same reason MIN_GRADED rides in the alert
    # payload: the card knowing a name it did not define is one import away
    # from making the renderer depend on the intelligence layer, and the
    # alternative -- a second copy of the names in render.py -- is the
    # two-places-decide-one-fact drift audit/worth.py exists to prevent.
    for e in events:
        e["label"] = EVENTS.get(e.get("event"), {}).get("label") or e.get("event")
    return {"result": EVENT_TRIGGERED, "events": events[:12]}


def crossed_after(sub: dict, events: list) -> dict | None:
    """The baseline updated with everything we just told somebody about.

    Returned rather than written so the caller decides when to persist it --
    something recorded before the message is accepted would be something
    nobody was ever told about.

    ## The bug this exists for now

    Reported live with a screenshot: "$world — tracking update · Price move
    -52.7% since tracking started", arriving over and over for a token the
    user had already tried to stop following.

    It only ever remembered POSITION crossings. A market move was compared
    against the starting baseline on every check and the baseline never
    moved -- so a token 52.7% below where tracking began was 52.7% below it
    on the next check too, and the one after that. With a 25% threshold and
    a 15-minute cadence that is the same sentence every fifteen minutes for
    the life of the subscription: about 120 more messages on the one in the
    screenshot. The threshold decided whether to ever speak, and then nothing
    decided whether to speak AGAIN.

    ## Why the levels rather than re-baselining

    Re-anchoring to the current price after each send would be the one-line
    fix and it would break what the baseline is for. `_market_events` says
    it: "six 4% steps are not a 20% move". Re-baselining makes every
    announcement the new zero, so a token sliding steadily would report each
    slide as a fresh move from flat.

    So the ANNOUNCED LEVEL is remembered instead, per event kind. The move is
    still measured from the original baseline -- unchanged -- and a second
    message needs a further move of at least one whole threshold beyond
    whatever was last said. A token that falls 25%, then 52%, then 80% is
    three messages; one that falls 52% and sits there is one.
    """
    base = dict(sub.get("baseline") or {})
    changed = False

    fired = [e["wallet"] for e in (events or [])
             if e.get("event") == "position_cross" and e.get("wallet")]
    if fired:
        base["crossed"] = sorted(
            set(base.get("crossed") or []) | set(fired))[:100]
        changed = True

    said = dict(base.get("said") or {})
    for e in events or []:
        kind = e.get("event")
        if kind in _LEVELLED and e.get("pct") is not None:
            said[kind] = float(e["pct"])
            changed = True
        elif kind == "volume_spike" and e.get("ratio") is not None:
            said[kind] = float(e["ratio"])
            changed = True
    if said != (base.get("said") or {}):
        base["said"] = said
        changed = True

    return base if changed else None


def baseline_from(market: dict | None) -> dict | None:
    """The four numbers a threshold is measured against, and only if read.

    A baseline built from a failed lookup would make the first successful read
    look like an infinite move. Missing fields are left out rather than
    zeroed -- unknown is not zero, here as everywhere.
    """
    if not market:
        return None
    out = {k: market.get(k) for k in
           ("priceUsd", "marketCap", "liquidityUsd", "volume24h")
           if market.get(k) is not None}
    if not out:
        return None
    # Which index answered and whether its cap was an FDV: a later reading
    # from another index is not compared against this one as if it were
    # the same measurement (`_market_events`).
    if market.get("source"):
        out["source"] = market["source"]
    if market.get("capIsFdv"):
        out["capIsFdv"] = True
    out["ts"] = _now()
    return out
