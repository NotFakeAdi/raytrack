"""What the bot could not read, remembered and tried again later.

Two alerts went out saying "wallet worth could not be priced" and "no trading
record found for this wallet". Both were false. The wallet priced fine and had
six buys and two sells on GMGN -- the lookups had been rate-limited behind a
shared throttle at the moment the alert was built, and a moment is exactly how
long an alert has.

The lesson is not "try harder next time", which costs the reader seconds on
every alert to fix a failure that happens to a few. It is: notice that the
lookup failed, write that down, and go back for it when nothing is waiting.
What comes back goes into the same cache the alerts read, so the NEXT buy from
that wallet -- which is when it matters, because these wallets buy in clips --
already has the answer and pays nothing for it.

The cost on the alert path is one dictionary write and no network call. The
work happens on the minute worker that was already running.

Kept in memory rather than on disk. A repair is only useful while the wallet is
still interesting, and a restart that drops the queue loses a retry, not data.
"""
import time

# How long to wait before going back. Long enough that whatever was congested
# has cleared, short enough that the wallet is still trading.
DELAY = 90.0

# How long a failure is worth remembering at all.
TTL = 3600.0

MAX = 400

_queue: dict[str, dict] = {}

# Failures by kind since boot, so a source that is quietly failing all the time
# shows up as a number somebody can look at rather than as the occasional
# strange card.
_seen: dict[str, int] = {}
_fixed: dict[str, int] = {}


def note(wallet: str, missing: list[str], mint: str | None = None) -> None:
    """Record that these lookups failed for this wallet. Never blocks."""
    if not wallet or not missing:
        return
    now = time.time()
    row = _queue.setdefault(wallet, {"at": now, "missing": set(), "mint": mint,
                                     "tries": 0})
    row["missing"] |= set(missing)
    row["at"] = now
    row["mint"] = row.get("mint") or mint
    for m in missing:
        _seen[m] = _seen.get(m, 0) + 1
    if len(_queue) > MAX:
        for old in sorted(_queue, key=lambda k: _queue[k]["at"])[:len(_queue) - MAX]:
            del _queue[old]


def due(limit: int = 8) -> list[dict]:
    """Failures old enough to be worth retrying, oldest first.

    Capped per sweep: these retries share the same rate limits that caused the
    failure, and a burst of them would be the congestion all over again.
    """
    now = time.time()
    for w, row in list(_queue.items()):
        if now - row["at"] > TTL or row["tries"] >= 3:
            del _queue[w]
    ready = [{"wallet": w, **row} for w, row in _queue.items()
             if now - row["at"] >= DELAY]
    ready.sort(key=lambda r: r["at"])
    return ready[:limit]


def done(wallet: str, fixed: list[str]) -> None:
    """Mark what came back. Anything still missing waits for the next sweep."""
    row = _queue.get(wallet)
    for f in fixed:
        _fixed[f] = _fixed.get(f, 0) + 1
    if not row:
        return
    row["missing"] -= set(fixed)
    row["tries"] += 1
    row["at"] = time.time()
    if not row["missing"]:
        del _queue[wallet]


def stats() -> dict:
    return {"waiting": len(_queue), "seen": dict(_seen), "recovered": dict(_fixed)}


def summary() -> str:
    """One line for /health: what has been failing, and what was recovered."""
    if not _seen:
        return "nothing has failed to read"
    parts = [f"{k} {_fixed.get(k, 0)}/{v}" for k, v in sorted(_seen.items())]
    return f"{len(_queue)} waiting · recovered " + ", ".join(parts)
