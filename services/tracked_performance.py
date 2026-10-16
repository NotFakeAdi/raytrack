"""Tracked performance: every tracked-wallet buy the bot followed, with what
the token did since -- ONE table, rebuilt every REFRESH_S (4 hours) by the
worker and on the owner's Refresh press (owner, 2026-10-16: "add a category
of tracked performance and put all the alerts in there with their
performance, keep updating it every 4 hours, and add refresh button").

The figures are `tracked_entry_outcomes` -- the rows the 2x / 3x replies
read, multiples on the market base (`tracked_outcomes._base`), so this page
and the replies never disagree. A rebuild first re-reads the market for the
listed tokens nobody sampled inside REFRESH_S (an entry past its follow
window is no longer sampled, so its "now" would freeze), through the ONE
snapshot pass (`watch_passes.entry_snapshot_pass`, GeckoTerminal's batch),
then folds the readings in with `tracked_outcomes.sample_pass(rows=)`.
Nothing is SENT from here: replies are `multiples_pass`'s, over followed
entries only. A failed rebuild keeps the last table and says why.
"""
from __future__ import annotations

import asyncio
import threading
import time

from data import engine
from data.repo import safe

REFRESH_S = 4 * 3600
PRESS_COOLDOWN_S = 300
MAX_ROWS = 300
#: The market re-read is bounded like every pass: GeckoTerminal answers 30
#: tokens a call, so MAX_ROWS entries are at most ten calls every 4 hours.
MARKET_TIMEOUT_S = 120

_STATE: dict = {"built_at": None, "rows": None, "error": None,
                "market": None, "pressed_at": 0, "building": False}
_LOCK = threading.Lock()


def _now() -> int:
    return int(time.time())


@safe(None)
def _read(limit: int = MAX_ROWS) -> list | None:
    """The newest `limit` entries, every chain, newest first."""
    from data import entry_outcomes as EO
    rows = engine.query(
        "SELECT * FROM tracked_entry_outcomes ORDER BY entry_ts DESC, id DESC "
        "LIMIT ?", (int(limit),)) or []
    return [EO._row(r) for r in rows]


def _view(rows: list) -> list:
    """The page's row: the entry, now, the peak and what the wallet did.
    Unknown stays None -- an entry never priced has no multiple, ever."""
    names: dict = {}
    try:
        from data import nicknames
        names = nicknames.many([r["wallet"] for r in rows]) or {}
    except Exception:                                        # noqa: BLE001
        pass
    out = []
    for r in rows:
        unknown = r.get("unknown") if isinstance(r.get("unknown"), dict) else {}
        out.append({
            "id": r.get("id"), "chain": r.get("chain"), "wallet": r.get("wallet"),
            "name": names.get(r.get("wallet")), "token": r.get("token"),
            "symbol": r.get("symbol"), "entry_ts": r.get("entry_ts"),
            "entry_mcap_usd": r.get("entry_mcap_usd"),
            "cost_usd": r.get("cost_usd"), "buys": r.get("buys"),
            "last_mcap_usd": r.get("last_mcap_usd"),
            "last_price_ts": r.get("last_price_ts"),
            "multiple_now": r.get("multiple_now"),
            "peak_multiple": r.get("peak_multiple"),
            "peak_mcap_usd": r.get("peak_mcap_usd"), "peak_ts": r.get("peak_ts"),
            "milestone_top": r.get("milestone_top"),
            "state": r.get("state"), "sold_share": r.get("sold_share"),
            "realised_usd": r.get("realised_usd"),
            "exited_at": r.get("exited_at"),
            "notes": [str(v) for v in unknown.values() if v],
        })
    return out


#: The verdict on a wallet's ALERTS (owner, 2026-10-16: "every tracked buy
#: should come under a respective wallet ... if that wallet is performing,
#: alerts, peak, median, and verdict based on alerts"). Judged only over
#: alerts whose buy was priced, and only from VERDICT_MIN of them: fewer is
#: "too few to judge", never a weak wallet. A peak is "at least" (sampled).
VERDICT_MIN = 3
STRONG_HIT, STRONG_MEDIAN = 0.40, 2.0     # 40%+ of alerts reached 2x, or median peak 2x+
MIXED_HIT, MIXED_MEDIAN = 0.20, 1.3


def _median(xs: list) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def verdict(priced: int, hits: int, median_peak: float | None) -> tuple:
    """(STRONG | MIXED | WEAK | TOO_FEW, the sentence) over a wallet's
    priced alerts -- the one place this is decided."""
    if priced < VERDICT_MIN:
        return "TOO_FEW", (f"{priced} priced alert{'' if priced == 1 else 's'}; "
                           f"a verdict needs {VERDICT_MIN}")
    rate = hits / priced
    words = (f"{hits} of {priced} alerts reached 2x, median peak "
             f"{median_peak:.2f}x" if median_peak is not None
             else f"{hits} of {priced} alerts reached 2x")
    if rate >= STRONG_HIT or (median_peak or 0) >= STRONG_MEDIAN:
        return "STRONG", words
    if rate >= MIXED_HIT and (median_peak or 0) >= MIXED_MEDIAN:
        return "MIXED", words
    return "WEAK", words


def _wallets(rows: list) -> list:
    """One summary per wallet over its rows: alerts, priced, 2x hits, median
    and best peak, median now, still holding, realised (summed over the
    alerts whose sales were priced, with how many were not), and the
    verdict. Newest alert's order is kept for the entry ids."""
    by: dict = {}
    for r in rows:
        by.setdefault((r["chain"], r["wallet"]), []).append(r)
    out = []
    for (chain, wallet), rs in by.items():
        priced = [r for r in rs if r.get("peak_multiple") is not None]
        peaks = [r["peak_multiple"] for r in priced]
        hits = sum(1 for p in peaks if p >= 2)
        med = _median(peaks)
        real = [r["realised_usd"] for r in rs if r.get("realised_usd") is not None]
        sold = [r for r in rs if r.get("exited_at") or (r.get("sold_share") or 0) > 0]
        word, why = verdict(len(priced), hits, med)
        best = max(priced, key=lambda r: r["peak_multiple"]) if priced else None
        out.append({
            "chain": chain, "wallet": wallet, "name": rs[0].get("name"),
            "alerts": len(rs), "priced": len(priced), "hit_2x": hits,
            "median_peak": med, "best_peak": best["peak_multiple"] if best else None,
            "best_symbol": best.get("symbol") if best else None,
            "median_now": _median([r.get("multiple_now") for r in priced]),
            "holding": sum(1 for r in rs if not r.get("exited_at")),
            "realised_usd": sum(real) if real else None,
            "realised_unknown": max(0, len(sold) - len(real)),
            "last_alert_ts": max(int(r.get("entry_ts") or 0) for r in rs),
            "verdict": word, "verdict_why": why,
            "entries": [r["id"] for r in rs],
        })
    rank = {"STRONG": 3, "MIXED": 2, "WEAK": 1, "TOO_FEW": 0}
    out.sort(key=lambda w: (rank[w["verdict"]], w["median_peak"] or 0,
                            w["alerts"]), reverse=True)
    return out


def due(now: int | None = None) -> bool:
    built = _STATE.get("built_at")
    return not _STATE["building"] and (built is None
                                       or int(now or _now()) - built >= REFRESH_S)


async def rebuild(*, client=None, now: int | None = None) -> dict:
    """Re-read the market for stale listed tokens, fold it in, rebuild the
    table. One at a time; a second caller gets the running build's state."""
    with _LOCK:
        if _STATE["building"]:
            return status()
        _STATE["building"] = True
    t = int(now or _now())
    try:
        rows = await asyncio.to_thread(_read, MAX_ROWS)
        if rows is None:
            raise RuntimeError("the entries could not be read")
        stale = [r for r in rows
                 if int(r.get("last_price_ts") or 0) < t - REFRESH_S]
        market = None
        if stale:
            from services import watch_passes
            try:
                market = await asyncio.wait_for(
                    watch_passes.entry_snapshot_pass(
                        stale, client=client, now=t, limit=len(stale)),
                    MARKET_TIMEOUT_S)
            except Exception as e:                           # noqa: BLE001
                market = {"error": type(e).__name__}
        from services import tracked_outcomes as TO
        await asyncio.to_thread(TO.sample_pass, rows, now=t)
        fresh = await asyncio.to_thread(_read, MAX_ROWS)
        if fresh is None:
            raise RuntimeError("the entries could not be read back")
        _STATE.update(built_at=t, rows=_view(fresh), error=None,
                      market={"stale": len(stale), **(market or {})})
    except Exception as e:                                   # noqa: BLE001
        _STATE["error"] = f"{type(e).__name__}: {str(e)[:120]}"
    finally:
        _STATE["building"] = False
    return status()


def press(now: int | None = None) -> dict:
    """The Refresh button's gate: once per PRESS_COOLDOWN_S, said with when."""
    t = int(now or _now())
    left = PRESS_COOLDOWN_S - (t - int(_STATE.get("pressed_at") or 0))
    if left > 0:
        return {"ok": False, "why": f"refreshed a moment ago; the next press "
                                    f"is allowed in {left // 60 + 1} min"}
    _STATE["pressed_at"] = t
    return {"ok": True}


def status() -> dict:
    """What the page draws. Before the first rebuild in this process the
    rows come straight from the store (as last sampled), and say so."""
    rows = _STATE.get("rows")
    stored = rows is None
    if stored:
        got = _read(MAX_ROWS)
        rows = _view(got) if got is not None else None
    built = _STATE.get("built_at")
    return {"rows": rows, "wallets": _wallets(rows) if rows is not None else None,
            "built_at": built,
            "next_at": (built + REFRESH_S) if built else None,
            "refresh_s": REFRESH_S, "building": _STATE["building"],
            "error": _STATE.get("error") if rows is not None
            else (_STATE.get("error") or "the entries could not be read"),
            "from_store": stored, "max_rows": MAX_ROWS,
            "market": _STATE.get("market")}
