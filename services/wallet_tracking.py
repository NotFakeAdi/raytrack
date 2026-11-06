"""Tracking a WALLET, on the same terms as tracking a token.

§22 of the brief asks for manual wallet tracking that uses the canonical
tracking service rather than a dashboard-only watcher, and the important half
of that sentence is the second one: a subscription that lives in the browser
and is checked by nothing is a button that lies.

So the path is the same shape as the token one --

    dashboard -> this service -> wallet_watchers -> worker -> Telegram

-- and the vocabulary is IMPORTED rather than restated. `15m` means the same
900 seconds it means for a token, because it is the same dict; `next_due` is
the same function, so a wallet checkpoint and a token checkpoint land on the
same marks and a worker that ran late shifts neither.

What is NOT shared is the storage. `tracking` is keyed `UNIQUE (chat_id,
chain, token)` with `token NOT NULL`, and putting a wallet address in the token
column would make every token query silently include wallets -- a corruption
that shows up as a wrong count on an unrelated page weeks later. `wallet_
watchers` already exists for exactly this and already has `config`, `chat_id`,
`last_checked_ts` and `next_check_ts`; §23 lists those fields and they are
these columns.

## What it can actually see, said plainly

A wallet tracker reads rows the bot already wrote. It costs nothing and it is
bounded by that: it sees a wallet's activity **on tokens the bot is watching or
has alerted on**, plus positions and scores derived from those. It does not
subscribe to the wallet on-chain, so a buy on a token nobody is watching is
invisible to it.

That limit is returned in `describe()` and printed on the panel. A tracker that
implied full chain coverage would be the same failure as a checkbox for an
event that can never fire -- the bot would look broken precisely when it was
working as built.
"""
from __future__ import annotations

import time

from data import engine, registry
from data.models import norm_address
from data.repo import safe
from services import tracking_service as ts

# Imported, never redefined. Two definitions of "6h" is one bug away.
INTERVALS = ts.INTERVALS
# The token form's "Until I stop" is not offered to a wallet DIGEST: the owner
# asked for it on /watch tracking, and the wallet pages print no endless
# expiry. Filtered, not redefined -- the names and seconds are still ts's.
DURATIONS = {k: v for k, v in ts.DURATIONS.items() if k != ts.NO_END}
MIN_INTERVAL_SEC = ts.MIN_INTERVAL_SEC
MAX_DURATION_SEC = 604800 * 2


def _duration_seconds(duration) -> int:
    """ts's one parser, over this module's names and its 14-day cap."""
    return ts.duration_seconds(duration, names=DURATIONS,
                               ceiling=MAX_DURATION_SEC,
                               default=DEFAULTS["duration"])
NO_CHANGE, EVENT_TRIGGERED, ERROR = ts.NO_CHANGE, ts.EVENT_TRIGGERED, ts.ERROR

# The events a WALLET subscription may select, from §22. Every one is `rows`:
# there is no market read anywhere in this file and a wallet subscription
# therefore costs zero provider calls for its whole life. If a market-priced
# event is ever added it must say `market` here, because that is the field the
# cost model reads.
EVENTS: dict[str, dict] = {
    "buy":           {"label": "New buys", "needs": "rows",
                      "threshold": "buy_usd"},
    "sell":          {"label": "Sells", "needs": "rows"},
    "dca":           {"label": "DCA / adds", "needs": "rows"},
    "new_token":     {"label": "New token entry", "needs": "rows"},
    # The key is kept (stored subscriptions name it); the LABEL says what it
    # compares: `wallet_observations.worth_usd` is the wallet's whole worth
    # at the sighting (data/record.py), not one position.
    "large_position": {"label": "Wallet worth over", "needs": "rows",
                       "threshold": "position_usd"},
    "score_change":  {"label": "Score change", "needs": "rows",
                      "threshold": "score_delta"},
    "alert":         {"label": "Named on any alert", "needs": "rows"},
}

THRESHOLDS: dict[str, dict] = {
    "buy_usd":      {"label": "Buy over", "default": 1000.0, "min": 1.0,
                     "max": 10_000_000.0, "unit": "$"},
    "position_usd": {"label": "Wallet worth over", "default": 25_000.0, "min": 10.0,
                     "max": 100_000_000.0, "unit": "$"},
    "score_delta":  {"label": "Score moves by", "default": 10.0, "min": 1.0,
                     "max": 100.0, "unit": "pts"},
}

# Quiet by default, like the token one: a subscription that speaks on every
# sighting is a subscription somebody mutes in a day.
DEFAULTS = {
    "duration": "7d",
    "intervals": ["1h", "6h"],
    "events": ["buy", "dca", "new_token", "large_position"],
}

ACTIVE, PAUSED, REMOVED = "active", "paused", "removed"

ROOM_REFUSED = ("a digest can only be sent to the Home or Godfather group "
                "(TELEGRAM_CHAT_IDS, GODFATHER_CHAT_ID), never a typed chat")

COVERAGE_NOTE = (
    "Reads rows the bot already holds, so it costs nothing to run. It sees "
    "this wallet on tokens RayTrack is watching or has alerted on - not the "
    "whole chain. A buy on a token nobody is watching will not appear."
)


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------ vocabulary --

def normalise_events(names) -> list[str]:
    return [n for n in dict.fromkeys(names or []) if n in EVENTS]


def normalise_thresholds(values) -> dict:
    """Known keys only, clamped into their band, defaults for what is missing.

    Same rule as the token side and for the same reason: somebody who typed
    5,000,000 meant "a lot", and dropping it would silently restore a $1,000
    default that fires all afternoon.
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


def vocabulary() -> dict:
    """Everything a form needs to render itself, from the service.

    The dashboard asks rather than hard-coding, so a new event appears in the
    UI by existing here -- and cannot appear in the UI without existing here,
    which is the failure mode that produces a checkbox nothing reads.
    """
    return {
        "intervals": [{"key": k, "seconds": v} for k, v in INTERVALS.items()
                      if v >= MIN_INTERVAL_SEC],
        "durations": [{"key": k, "seconds": v} for k, v in DURATIONS.items()],
        "events": [{"key": k, **v} for k, v in EVENTS.items()],
        "thresholds": [{"key": k, **v} for k, v in THRESHOLDS.items()],
        "defaults": DEFAULTS,
        "coverage": COVERAGE_NOTE,
        "cost": "zero provider calls - every event reads stored rows",
    }


# ------------------------------------------------------------------ config --

def _config(w: dict | None) -> dict:
    return engine.decode((w or {}).get("config")) or {}


def describe(w: dict | None) -> dict:
    """One watcher, in the shape the panel renders."""
    if not w:
        return {"tracking": False, "coverage": COVERAGE_NOTE}
    c = _config(w)
    now = _now()
    expires = c.get("expires_at")
    return {
        "tracking": w.get("status") == ACTIVE and bool(w.get("enabled")),
        "chain": w.get("chain"), "wallet": w.get("wallet"),
        "status": w.get("status"), "added_at": w.get("added_at"),
        "added_by": w.get("added_by"), "reason": w.get("reason"),
        "chat_id": w.get("chat_id"),
        "intervals": c.get("intervals") or [],
        "events": c.get("events") or [],
        "thresholds": c.get("thresholds") or {},
        "starts_at": c.get("starts_at"), "expires_at": expires,
        "expires_in": (None if not expires else max(0, expires - now)),
        "checks": c.get("checks") or 0,
        "events_fired": c.get("events_fired") or 0,
        "no_change": c.get("no_change") or 0,
        "last_checked": w.get("last_checked_ts"),
        "next_check": w.get("next_check_ts"),
        "last_error": c.get("last_error"),
        "coverage": COVERAGE_NOTE,
        "provider_calls": 0,
    }


@safe(None)
def start(chain: str, wallet: str, *, chat_id: int | None = None,
          duration=None, intervals=None, events=None, thresholds=None,
          reason: str | None = None, by: str | None = None) -> dict | None:
    """Turn tracking on for one wallet.

    Writes through `registry.add_watcher`, so a tracked wallet is a WATCHER by
    definition rather than by convention: there is no way to end up with a
    subscription the watcher list does not show, which was the specific failure
    §22 names when it says not to build a dashboard-only watcher.
    """
    if chat_id not in (None, ""):
        # Only the tracking rooms (Home, Godfather). The form used to take a
        # TYPED chat id and the worker sent there raw, past every whitelist.
        import personal
        if not personal.is_tracking_room(chat_id):
            return {"ok": False, "reason": ROOM_REFUSED}
        chat_id = int(chat_id)
    else:
        chat_id = None
    addr = norm_address(chain, wallet)
    now = _now()
    secs = _duration_seconds(duration or DEFAULTS["duration"])
    ivals = ts.normalise_intervals(
        DEFAULTS["intervals"] if intervals is None else intervals)
    # `None` means "nothing was chosen, use the defaults"; `[]` means "I
    # unticked every box". Collapsing them with `or` made an empty selection
    # silently become the default four events -- a subscription the person
    # did not ask for, which is worse than the refusal below.
    evs = normalise_events(DEFAULTS["events"] if events is None else events)
    if not evs:
        # An empty selection is not "everything". It is a subscription that can
        # never fire, and saving one silently is how somebody waits a week for
        # an alert that was never going to come.
        return {"ok": False, "reason": "select at least one event to watch for"}

    config = {
        "intervals": ivals, "events": evs,
        "thresholds": normalise_thresholds(thresholds),
        "duration": duration or DEFAULTS["duration"],
        "starts_at": now, "expires_at": now + secs,
        "checks": 0, "events_fired": 0, "no_change": 0,
        # The high-water marks a check compares against. Set at creation so the
        # first check reports what happened SINCE tracking started, rather than
        # replaying the wallet's whole history into a room as news.
        "since_ts": now,
        "seen_tokens": _known_tokens(chain, addr),
        "scores_at_start": _scores(chain, addr),
    }
    registry.add_watcher(chain, addr, reason=reason, by=by or "dashboard",
                         config=config, chat_id=chat_id)
    engine.execute(
        "UPDATE wallet_watchers SET next_check_ts=? WHERE chain=? AND wallet=?",
        (ts.next_due(now, ivals) or (now + secs), chain, addr), write=True)
    return describe(registry.get_watcher(chain, addr))


@safe(None)
def update(chain: str, wallet: str, **changes) -> dict | None:
    """Change a live subscription without losing its counters or its clock."""
    w = registry.get_watcher(chain, wallet)
    if not w:
        return None
    c = _config(w)
    if changes.get("intervals") is not None:
        c["intervals"] = ts.normalise_intervals(changes["intervals"])
    if changes.get("events") is not None:
        c["events"] = normalise_events(changes["events"])
    if changes.get("thresholds") is not None:
        c["thresholds"] = normalise_thresholds(changes["thresholds"])
    if changes.get("duration") is not None:
        c["expires_at"] = _now() + _duration_seconds(changes["duration"])
        c["duration"] = changes["duration"]
    addr = norm_address(chain, wallet)
    engine.execute(
        "UPDATE wallet_watchers SET config=?, next_check_ts=? "
        "WHERE chain=? AND wallet=?",
        (engine.encode(c),
         ts.next_due(c.get("starts_at") or _now(), c.get("intervals")),
         chain, addr), write=True)
    return describe(registry.get_watcher(chain, addr))


@safe(None)
def stop(chain: str, wallet: str, *, by: str | None = None) -> dict | None:
    """Stop watching. Never deletes -- §23, and the reason is in the registry."""
    return describe(registry.set_watcher_status(chain, wallet, REMOVED,
                                                by=by or "dashboard"))


@safe(None)
def pause(chain: str, wallet: str, *, by: str | None = None) -> dict | None:
    return describe(registry.set_watcher_status(chain, wallet, PAUSED,
                                                by=by or "dashboard"))


@safe(None)
def resume(chain: str, wallet: str, *, by: str | None = None) -> dict | None:
    return describe(registry.set_watcher_status(chain, wallet, ACTIVE,
                                                by=by or "dashboard"))


# ------------------------------------------------------------- the worker --

@safe([])
def due(limit: int = 25) -> list:
    """Subscriptions whose next check has come around.

    Ordered by how overdue they are so a backlog drains oldest first rather
    than starving one subscription forever behind a busier one.
    """
    now = _now()
    return engine.query(
        "SELECT * FROM wallet_watchers WHERE status=? AND enabled=1 "
        "AND (next_check_ts IS NULL OR next_check_ts <= ?) "
        "ORDER BY COALESCE(next_check_ts, 0) ASC LIMIT ?",
        (ACTIVE, now, limit)) or []


@safe(0)
def expire_due() -> int:
    """End subscriptions whose duration ran out. Status, never deletion."""
    now = _now()
    n = 0
    for w in engine.query("SELECT chain, wallet, config FROM wallet_watchers "
                          "WHERE status=? AND enabled=1", (ACTIVE,)) or []:
        c = engine.decode(w.get("config")) or {}
        if c.get("expires_at") and c["expires_at"] <= now:
            registry.set_watcher_status(w["chain"], w["wallet"], "expired",
                                        by="worker")
            n += 1
    return n


def _known_tokens(chain: str, addr: str) -> list:
    return [r["token"] for r in engine.query(
        "SELECT DISTINCT token FROM wallet_observations "
        "WHERE chain=? AND wallet=? AND token IS NOT NULL LIMIT 500",
        (chain, addr)) or []]


def _scores(chain: str, addr: str) -> dict:
    return {r["kind"]: r["score"] for r in engine.query(
        "SELECT kind, score FROM wallet_scores WHERE chain=? AND wallet=?",
        (chain, addr)) or [] if r.get("score") is not None}


@safe({"result": ERROR, "events": []})
def evaluate(w: dict) -> dict:
    """What has this wallet done since we last looked?

    Reads only. Every branch below is a query against a table the bot already
    fills, which is what makes a wallet subscription free -- and what bounds
    what it can see. The coverage note travels with the result so a card can
    say it.
    """
    chain, addr = w["chain"], w["wallet"]
    c = _config(w)
    # Captured before any read. Advancing the watermark to the moment the check
    # FINISHED would silently drop anything that landed while it was running --
    # rare, and the kind of gap nobody can reconstruct afterwards.
    started = _now()
    since = c.get("since_ts") or w.get("last_checked_ts") or (started - 3600)
    want = set(c.get("events") or [])
    th = c.get("thresholds") or {}
    events: list = []

    if {"buy", "dca", "alert", "new_token", "large_position"} & want:
        seen = set(c.get("seen_tokens") or [])
        for o in engine.query(
                "SELECT token, symbol, observed_at, source, alert_type, "
                "event_type, signal_score, buy_usd, worth_usd, alert_id, "
                "labels "
                "FROM wallet_observations WHERE chain=? AND wallet=? "
                "AND observed_at > ? ORDER BY observed_at ASC LIMIT 50",
                (chain, addr, since)) or []:
            labels = engine.decode(o.get("labels")) or []
            # Not every observation is a TRADE: a scan holder
            # (WALLET_DISCOVERY), a top-trader walk ('top_trader') and an
            # excavation candidate ('early_buyer') are SIGHTINGS, and the
            # card printed each as "Bought $TOK · unpriced" -- a buy that
            # never happened. Only a watch alert's BUY/ADD, or a row with a
            # buy size, is a trade; the rest say how they were seen.
            base = {"ts": o["observed_at"], "token": o["token"],
                    "symbol": o.get("symbol"), "alert_id": o.get("alert_id"),
                    "usd": o.get("buy_usd"), "score": o.get("signal_score"),
                    "seen_as": o.get("event_type") or o.get("source"),
                    "trade": ((o.get("event_type") or "").upper()
                              in ("BUY", "ADD")
                              or o.get("buy_usd") is not None)}

            if "new_token" in want and o["token"] and o["token"] not in seen:
                events.append({**base, "kind": "new_token",
                               "detail": "first time we have seen this wallet "
                                         "on this token"})
                seen.add(o["token"])
            if ("large_position" in want and o.get("worth_usd") is not None
                    and o["worth_usd"] >= th.get("position_usd", 25_000.0)):
                events.append({**base, "kind": "large_position",
                               "usd": o["worth_usd"],
                               "detail": f"wallet worth {o['worth_usd']:,.0f}"})
            if ("buy" in want and o.get("buy_usd") is not None
                    and o["buy_usd"] >= th.get("buy_usd", 1000.0)):
                events.append({**base, "kind": "buy",
                               "detail": f"bought {o['buy_usd']:,.0f}"})
            if "dca" in want and ("dca" in labels
                                  or (o.get("alert_type") or "").lower() == "dca"):
                events.append({**base, "kind": "dca",
                               "detail": "added to an existing position"})
            if "alert" in want and o.get("alert_id"):
                events.append({**base, "kind": "alert",
                               "detail": f"named on a "
                                         f"{o.get('alert_type') or 'n'} alert"})
        c["seen_tokens"] = list(seen)[:2000]

    if {"sell"} & want:
        # The ticker from `tokens` (trades carries only the QUOTE symbol):
        # a sell line read "Sold EEpng7…pump" beside "Bought $BOCCA". A
        # token nobody named keeps the short address.
        for t in engine.query(
                "SELECT t.token, t.side, t.usd, t.ts, t.tx_hash, k.symbol "
                "FROM trades t LEFT JOIN tokens k "
                "ON k.chain=t.chain AND k.address=t.token "
                "WHERE t.chain=? AND t.wallet=? AND t.ts > ? "
                "AND t.side='sell' ORDER BY t.ts ASC LIMIT 25",
                (chain, addr, since)) or []:
            events.append({"kind": "sell", "ts": t["ts"], "token": t["token"],
                           "symbol": t.get("symbol"), "trade": True,
                           "usd": t.get("usd"), "tx_hash": t.get("tx_hash"),
                           "detail": "sold"})

    if "score_change" in want:
        before = c.get("scores_at_start") or {}
        now_scores = _scores(chain, addr)
        delta = th.get("score_delta", 10.0)
        for kind, val in now_scores.items():
            was = before.get(kind)
            if was is not None and abs(float(val) - float(was)) >= delta:
                events.append({"kind": "score_change", "ts": _now(),
                               "detail": f"{kind.replace('_', ' ')} moved "
                                         f"{float(was):.0f} to {float(val):.0f}",
                               "score": val})
        c["scores_at_start"] = now_scores

    # Deduplicated on (kind, token, ts): one observation can satisfy several
    # selected events and three lines about one buy is noise wearing a checkbox.
    seen_keys = set()
    unique = []
    for e in events:
        key = (e["kind"], e.get("token"), e.get("ts"))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        unique.append(e)

    c["since_ts"] = started
    return {"result": EVENT_TRIGGERED if unique else NO_CHANGE,
            "events": unique[:20], "config": c, "coverage": COVERAGE_NOTE}


@safe(False)
def record_check(w: dict, *, result: str, config: dict | None = None,
                 next_check_ts: int | None = None,
                 error: str | None = None) -> bool:
    """Book one check, whatever came of it.

    The counters live in `config` rather than in columns because §23's field
    list is about the subscription, not about its statistics, and five more
    columns on a table that already has twelve buys nothing.
    """
    c = dict(config or _config(w))
    c["checks"] = (c.get("checks") or 0) + 1
    if result == EVENT_TRIGGERED:
        c["events_fired"] = (c.get("events_fired") or 0) + 1
    elif result == NO_CHANGE:
        c["no_change"] = (c.get("no_change") or 0) + 1
    # `since_ts` is set by `evaluate`, from the moment it started reading. It
    # is deliberately NOT set here: an error path that advanced the watermark
    # would skip whatever the failed check was about to report.
    c["last_error"] = error
    return engine.execute(
        "UPDATE wallet_watchers SET config=?, last_checked_ts=?, next_check_ts=? "
        "WHERE chain=? AND wallet=?",
        (engine.encode(c), _now(), next_check_ts, w["chain"], w["wallet"]),
        write=True)


@safe({})
def health() -> dict:
    out = {}
    for row in engine.query("SELECT status, COUNT(*) AS n FROM wallet_watchers "
                            "GROUP BY status") or []:
        out[row["status"]] = row["n"]
    overdue = engine.one(
        "SELECT COUNT(*) AS n FROM wallet_watchers WHERE status=? AND enabled=1 "
        "AND next_check_ts IS NOT NULL AND next_check_ts < ?",
        (ACTIVE, _now() - 3600)) or {}
    out["overdue_1h"] = overdue.get("n", 0)
    out["provider_calls"] = 0
    out["note"] = COVERAGE_NOTE
    return out
