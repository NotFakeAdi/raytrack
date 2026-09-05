"""How many wallets hold a token, and how that number has been moving.

Two different questions, answered from two different places, because nobody
serves both.

The fixed windows -- an hour, six hours, a day -- come from Jupiter, which
tracks holder counts for every token and hands back the percentage change in
one call. Instant, for any address, with no history of our own required.

Anything else -- "the last fourteen hours" -- cannot be fetched, because no
free index stores a holder series you can query at an arbitrary offset. So the
bot keeps its own: every time it learns a count, for any reason, it writes it
down here. A token the bot has seen before can be asked about at any offset it
has a snapshot for; one it has never seen gets the fixed windows and starts
being recorded from that moment.

Which of the two answered is always stated. A number measured from our own
snapshot four hours ago is a different claim from Jupiter's rolling six-hour
window, and reading them as the same thing is how somebody ends up trusting a
figure that was never measured.
"""
import json
import os
import time

import config

FILE = config.DATA_DIR / "holders.json"

KEEP_DAYS = 8
KEEP_POINTS = 240          # per token, plenty for a week at 45-minute spacing
MIN_GAP = 600.0            # do not store two points inside ten minutes
MAX_TOKENS = 300

# How far from the asked-for moment a snapshot may sit and still answer. Ten
# per cent of the window: half an hour out on a five-hour question is fine,
# half an hour out on a one-hour question is not.
def tolerance(seconds: float) -> float:
    return max(600.0, seconds * 0.1)


_db: dict = {}


def _load() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save() -> None:
    try:
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_db, f)
        os.replace(tmp, FILE)
    except Exception:
        pass


_db = _load()


def record(mint: str, count) -> None:
    """Note a holder count. Called wherever one is learned, never on its own."""
    global _db
    if not mint or not isinstance(count, (int, float)) or count <= 0:
        return
    now = time.time()
    rows = _db.setdefault(str(mint), [])
    if rows and now - rows[-1][0] < MIN_GAP:
        rows[-1] = [now, int(count)]        # refresh rather than pile up
    else:
        rows.append([now, int(count)])
    cutoff = now - KEEP_DAYS * 86400
    _db[str(mint)] = [r for r in rows if r[0] >= cutoff][-KEEP_POINTS:]
    if len(_db) > MAX_TOKENS:
        # Drop whichever token has been quiet longest.
        oldest = sorted(_db, key=lambda k: _db[k][-1][0])[:len(_db) - MAX_TOKENS]
        for k in oldest:
            del _db[k]
    _save()


def series(mint: str) -> list:
    return list(_db.get(str(mint)) or [])


def at(mint: str, seconds_ago: float):
    """The count this many seconds ago, if a snapshot sits close enough.

    Returns (count, actual_age_seconds) or None. The real age is returned
    rather than the asked-for one so the card can say what it actually
    measured.
    """
    rows = series(mint)
    if not rows:
        return None
    want = time.time() - seconds_ago
    best = min(rows, key=lambda r: abs(r[0] - want))
    if abs(best[0] - want) > tolerance(seconds_ago):
        return None
    return int(best[1]), time.time() - best[0]


def oldest(mint: str):
    rows = series(mint)
    return (int(rows[0][1]), time.time() - rows[0][0]) if rows else None
