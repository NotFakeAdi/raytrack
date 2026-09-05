"""What the Helius key has been spent on.

Helius does not expose usage to an API key -- the credit counter lives in the
dashboard and nowhere else, and every documented endpoint for it returns 404.
So the number is counted here instead, at the one place every Helius call in
this codebase goes through.

That makes it a tally rather than a bill. It is exact about CALLS, because it
sees all of them, and an estimate about CREDITS, because the price of a call is
Helius's to set and can change without telling anyone. Both are printed, and
the estimate is labelled as one wherever it appears. The dashboard remains the
authority; this exists to answer "are we about to run out" without opening it,
and to say so on its own before somebody finds out by being cut off.

Written to disk on a timer rather than on every call: at a few hundred calls a
scan, saving each one would cost more than the work being measured.
"""
import json
import os
import time
from datetime import datetime, timezone

import config

FILE = config.DATA_DIR / "usage.json"

# The plan's monthly allowance. Free keys are a million credits a month, which
# is the default; set HELIUS_MONTHLY_CREDITS if the key is on something else.
PLAN = int(os.getenv("HELIUS_MONTHLY_CREDITS", "1000000") or 1000000)

# What a call costs, as published by Helius at the time of writing. Standard
# RPC is one credit; the DAS methods and the enhanced transaction parser are
# dearer, which is worth knowing because the scanner leans on both.
#
# If these drift, the CALL counts stay right and only the estimate moves -- so
# a wrong weight here understates or overstates a number that is already
# labelled an estimate, rather than corrupting the record.
WEIGHTS = {
    "getAsset": 10,
    "getAssetsByOwner": 10,
    "searchAssets": 10,
    "getTokenAccounts": 10,
    "getProgramAccounts": 10,
    "parseTransactions": 100,
    "webhookEvent": 1,
}
DEFAULT_WEIGHT = 1

# Fractions of the allowance worth interrupting somebody about. Each fires once
# per calendar month: the point is a warning with time to act, not a countdown.
THRESHOLDS = (50, 75, 90, 100)

SAVE_EVERY = 20.0        # seconds
KEEP_DAYS = 40
KEEP_MONTHS = 6

_db: dict = {}
_dirty = False
_saved_at = 0.0


def _load() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _write() -> None:
    global _dirty, _saved_at
    try:
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_db, f)
        os.replace(tmp, FILE)
        _dirty, _saved_at = False, time.time()
    except Exception:
        pass


_db = _load()


def _day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _bucket(where: str, key: str) -> dict:
    rows = _db.setdefault(where, {})
    return rows.setdefault(key, {"calls": 0, "credits": 0, "methods": {}})


def _prune() -> None:
    for where, keep in (("days", KEEP_DAYS), ("months", KEEP_MONTHS)):
        rows = _db.get(where) or {}
        for old in sorted(rows)[:-keep]:
            del rows[old]


def record(method: str, n: int = 1) -> None:
    """One Helius call. Cheap enough to sit in the hot path."""
    global _dirty
    if not _db.get("startedAt"):
        _db["startedAt"] = int(time.time())
    method = method or "rpc"
    credits = WEIGHTS.get(method, DEFAULT_WEIGHT) * n
    for row in (_bucket("days", _day()), _bucket("months", _month())):
        row["calls"] += n
        row["credits"] += credits
        row["methods"][method] = row["methods"].get(method, 0) + n
    _dirty = True
    if time.time() - _saved_at > SAVE_EVERY:
        _prune()
        _write()


def flush() -> None:
    if _dirty:
        _write()


def month(key: str | None = None) -> dict:
    return dict((_db.get("months") or {}).get(key or _month())
                or {"calls": 0, "credits": 0, "methods": {}})


def day(key: str | None = None) -> dict:
    return dict((_db.get("days") or {}).get(key or _day())
                or {"calls": 0, "credits": 0, "methods": {}})


def share() -> float:
    """Where this month sits against the allowance, as a percentage."""
    return (month().get("credits", 0) / PLAN * 100) if PLAN else 0.0


def _num(n) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def _bar(pct: float, width: int = 12) -> str:
    filled = max(0, min(width, round(pct / 100 * width)))
    return "█" * filled + "░" * (width - filled)


def started_at() -> int:
    """When this meter first counted anything. Not when the billing month began.

    The distinction is the whole point: a tally that has been running for two
    hours and a dashboard counting a thirty-day cycle are answering different
    questions, and printing them as one number invites exactly the comparison
    that made this look broken -- 11.8k here against 140,598 there, most of
    which was spent before this existed.
    """
    return int(_db.get("startedAt") or 0)


def set_reading(credits: int) -> dict:
    """Record what the Helius dashboard actually says, right now.

    Two of these bracket an interval the tally also measured, and the ratio
    between the two deltas is the real cost of the calls this bot makes -- the
    weights below are published figures applied by hand, and the only way to
    know whether they are right is to check them against the bill.
    """
    global _db
    _db = _load()
    row = {"at": int(time.time()), "credits": int(credits),
           "tally": month().get("credits", 0)}
    _db.setdefault("readings", []).append(row)
    _db["readings"] = _db["readings"][-6:]
    _write()
    return row


def calibration() -> dict | None:
    """What the dashboard says our estimate is worth, from the last two readings.

    None until there are two, because one reading cannot separate "our weights
    are wrong" from "the cycle started before we did".
    """
    rows = (_load().get("readings") or [])[-2:]
    if len(rows) < 2:
        return None
    spent = rows[1]["credits"] - rows[0]["credits"]
    counted = rows[1]["tally"] - rows[0]["tally"]
    if spent <= 0 or counted <= 0:
        return None
    return {"factor": spent / counted, "spent": spent, "counted": counted,
            "hours": max(0.01, (rows[1]["at"] - rows[0]["at"]) / 3600)}


def latest_reading() -> dict | None:
    rows = _load().get("readings") or []
    return rows[-1] if rows else None


def card(days: int = 1) -> str:
    """The usage card. Also what /status shows and what the digest posts."""
    m, d = month(), day()
    pct = share()
    left = max(0, PLAN - m.get("credits", 0))

    # The month's own pace, projected to its end -- the question behind "how
    # much is left" is always "does it last".
    now = datetime.now(timezone.utc)
    elapsed = now.day - 1 + now.hour / 24
    in_month = 30.44
    pace = (m.get("credits", 0) / elapsed * in_month) if elapsed > 0.2 else None

    since = started_at()
    hours = max(0.1, (time.time() - since) / 3600) if since else None
    cal = calibration()
    est = m.get("credits", 0) * (cal["factor"] if cal else 1)

    L = [f"🔑 <b>HELIUS USAGE</b> · {now.strftime('%b %Y')}", "",
         f"{_bar(pct)} <b>{pct:.1f}%</b>",
         f"<b>{_num(m.get('credits'))}</b> of {_num(PLAN)} credits · "
         f"{_num(left)} left",
         f"<i>{_num(m.get('calls'))} calls this month · "
         f"{_num(d.get('calls'))} today ({_num(d.get('credits'))} credits)</i>"]

    # Said plainly, because it is the difference between this number and the
    # dashboard's: the meter counts from the moment it was switched on, and the
    # billing cycle does not.
    if hours:
        L.append(f"<i>counted over the last {hours:.0f}h — the dashboard "
                 "counts the whole billing cycle, so it will read higher</i>")

    if cal:
        L += ["", f"📐 <b>Against your dashboard:</b> ×{cal['factor']:.1f}",
              f"<i>{_num(cal['spent'])} real credits over an interval this "
              f"counted as {_num(cal['counted'])} — so the estimate above is "
              f"nearer <b>{_num(est)}</b>.</i>"]
    elif latest_reading():
        L += ["", "<i>One dashboard reading recorded. Send "
              "<code>/usage &lt;number&gt;</code> again later and the gap "
              "between the two becomes a correction factor.</i>"]

    if pace:
        verdict = ("on pace to run out" if pace > PLAN
                   else "comfortable at this rate")
        L.append(f"📈 <b>Pace:</b> {_num(pace)}/month — <i>{verdict}</i>")

    top = sorted((m.get("methods") or {}).items(), key=lambda kv: -kv[1])[:4]
    if top:
        L.append("")
        L.append("<b>What is spending it</b>")
        for name, n in top:
            w = WEIGHTS.get(name, DEFAULT_WEIGHT)
            L.append(f"<code>{name}</code> · {_num(n)} calls"
                     + (f" · ×{w} credits" if w != 1 else ""))

    L += ["", "<i>Counted here, not fetched: Helius gives an API key no way to "
          "read its own usage. Calls are exact; credits are an estimate from "
          "their published costs, and the dashboard is the authority — send "
          "<code>/usage &lt;number&gt;</code> with what it shows to correct "
          "this against it.</i>"]
    return "\n".join(L)


def due_alert() -> str | None:
    """The next threshold this month has crossed and not been told about."""
    key = _month()
    seen = set((_db.get("alerted") or {}).get(key) or [])
    pct = share()
    crossed = [t for t in THRESHOLDS if pct >= t and t not in seen]
    if not crossed:
        return None
    # Every crossed threshold is marked, not just the one being announced.
    # Marking only the highest let a later tick fire "75%" after "90%" had
    # already gone out, which reads like the usage went backwards.
    hit = max(crossed)
    _db.setdefault("alerted", {})[key] = sorted(seen | set(crossed))
    _write()

    m = month()
    if hit >= 100:
        head = "🛑 <b>The Helius allowance for this month is gone</b>"
        tail = ("Scans, wallet checks and watch alerts all read from it, so they "
                "will start failing. Either the key needs a bigger plan or the "
                "month needs to end.")
    else:
        head = f"⚠️ <b>Helius is {hit}% through this month's allowance</b>"
        tail = ("Worth knowing now rather than when a scan starts failing. "
                "<code>/usage</code> shows what is spending it.")
    return (f"{head}\n\n{_num(m.get('credits'))} of {_num(PLAN)} credits, "
            f"{_num(m.get('calls'))} calls.\n\n<i>{tail}</i>")


def digest_due() -> bool:
    """Once per UTC day, for the standing report to the home group."""
    today = _day()
    if (_db.get("lastDigest") or "") == today:
        return False
    _db["lastDigest"] = today
    _write()
    return True


def yesterday_card() -> str:
    """The daily digest: what the last full day cost, and where the month is."""
    from datetime import timedelta
    key = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    d = day(key)
    if not d.get("calls"):
        return ""
    m, pct = month(), share()
    return (f"🔑 <b>Helius yesterday</b> · {key}\n"
            f"{_num(d.get('calls'))} calls · ~{_num(d.get('credits'))} credits\n"
            f"<i>Month to date: {_num(m.get('credits'))} of {_num(PLAN)} "
            f"({pct:.1f}%) — /usage for the breakdown.</i>")
