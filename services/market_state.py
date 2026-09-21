"""One market-data state, for every surface that shows a token's market.

Alerted Contracts and Active Watches each decided "LIVE" on their own, from
the reading's AGE alone -- so a reading taken a minute ago that carried no
price, no cap and no liquidity was "LIVE" beside three NOT MEASURED cells.
And watch state and market state were one badge, so an ACTIVE watch with no
market data looked either healthy or dead, never "running, but blind".

Now one function says what a reading is:

  CURRENT      younger than the live window, and every core field present
  PARTIAL      young, but a core field is missing (which ones: `missing`)
  STALE        older than the window -- last-known-good values, with age
  UNAVAILABLE  no reading at all -- nothing is shown as a value

Watch status (active / ending) is NOT decided here: a watch can be ACTIVE
while its market is STALE or UNAVAILABLE, and the page shows both.

Never fetches. The readings are what the bot's sweeps already stored.
"""
from __future__ import annotations

import time

LIVE_SECONDS = 600
CORE = ("price_usd", "mcap_usd", "liquidity_usd")
EXTRA = ("volume24h",)
CURRENT, PARTIAL, STALE, UNAVAILABLE = "CURRENT", "PARTIAL", "STALE", "UNAVAILABLE"
NAMES = {"price_usd": "price", "mcap_usd": "market cap",
         "liquidity_usd": "liquidity", "volume24h": "24h volume"}

# The strings the pages already read, kept so an older bundle still renders.
LEGACY = {CURRENT: "LIVE", PARTIAL: "PARTIAL", STALE: "STALE",
          UNAVAILABLE: "NOT_MEASURED"}


def describe(reading: dict | None, *, now: float | None = None,
             live_seconds: int = LIVE_SECONDS, source: str | None = None,
             core=CORE) -> dict:
    """The state of one reading, and of each field in it."""
    now = time.time() if now is None else now
    fields = tuple(core) + EXTRA
    if not reading or not reading.get("ts"):
        return {"state": UNAVAILABLE, "age_s": None, "source": None,
                "missing": list(core),
                "fields": {k: "NOT_MEASURED" for k in fields},
                "why": "no market reading has been stored for this token"}
    age = max(0, int(now - int(reading["ts"])))
    stale = age > live_seconds
    missing = [k for k in core if reading.get(k) is None]
    if stale:
        state = STALE
    elif not missing:
        state = CURRENT
    elif len(missing) < len(core):
        state = PARTIAL
    else:
        state = UNAVAILABLE
    per = {k: ("NOT_MEASURED" if reading.get(k) is None
               else "STALE" if stale else "CURRENT") for k in fields}
    why = {CURRENT: "", STALE: f"last reading {age // 60}m old",
           PARTIAL: "reading is current but missing " + ", ".join(
               NAMES.get(k, k) for k in missing),
           UNAVAILABLE: "the latest reading carried no price, cap or liquidity"}
    return {"state": state, "age_s": age,
            "source": source or reading.get("source"),
            "missing": missing, "fields": per, "why": why[state]}


def legacy(state: str) -> str:
    return LEGACY.get(state, "NOT_MEASURED")
