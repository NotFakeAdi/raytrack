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
#: Each tracked wallet's newest buys (owner, 2026-10-20: "it isn't showing
#: all wallets. It should show all tracked wallet regardless of alerts
#: received"): the newest 300 overall was one busy wallet's 255 and two
#: others', every other wallet missing.
MAX_PER_WALLET = 100
#: The market re-read is bounded like every pass: GeckoTerminal answers 30
#: tokens a call, so a few hundred entries are at most ten calls every 4 hours.
MARKET_TIMEOUT_S = 120
#: A failed rebuild waits this long before the worker tries again. A failure
#: never set `built_at`, so `due()` stayed true and EVERY worker tick re-read
#: the whole table (2026-10-21: the site stopped opening, /health 248 s).
RETRY_S = 600
#: Names learned since the build (the worker's naming pass) are folded into
#: the still-unnamed rows this often, in a thread -- never on a page read.
NAMES_EVERY_S = 600

# The page's table is BUILT (rows, wallets, tracked) and a read only copies
# it out: reading, naming and grouping on every poll held the store's one
# lock for seconds a time, and every other page waited behind it.
_STATE: dict = {"built_at": None, "rows": None, "wallets": None,
                "tracked": None, "error": None, "market": None,
                "pressed_at": 0, "building": False, "failed_at": 0,
                "named_at": 0}
_LOCK = threading.Lock()
#: One first read at a time: a second poll while it runs is told it is
#: loading, never a second copy of the same read behind the lock.
_FIRST = threading.Lock()


def _now() -> int:
    return int(time.time())


def _tracked() -> list | None:
    """Every wallet somebody tracks now, any chain (`personal`); None when
    the tracking store could not be read -- never "nobody is tracked"."""
    try:
        import personal
        return sorted(personal.tracked_addresses(None) or [])
    except Exception:                                        # noqa: BLE001
        return None


@safe(None)
def _read(limit: int | None = None) -> list | None:
    """Each tracked wallet's newest MAX_PER_WALLET buys (one batched read;
    entries are Solana's -- EVM lists are save-only), newest first."""
    from data import entry_outcomes as EO
    wallets = _tracked()
    if wallets is None:
        return None
    sol = [w for w in wallets if not w.lower().startswith("0x")]
    got = EO.for_wallets("solana", sol, limit_each=MAX_PER_WALLET) if sol else {}
    if got is None:
        return None
    rows = [r for rs in got.values() for r in rs]
    rows.sort(key=lambda r: (int(r.get("entry_ts") or 0), int(r.get("id") or 0)),
              reverse=True)
    return rows


def _view(rows: list) -> list:
    """The page's row: the entry, now, the peak and what the wallet did.
    Unknown stays None -- an entry never priced has no multiple, ever."""
    names: dict = {}
    try:
        from data import nicknames
        names = nicknames.many([r["wallet"] for r in rows]) or {}
    except Exception:                                        # noqa: BLE001
        pass
    from services import tracked_outcomes as TO
    out = []
    for r in rows:
        unknown = r.get("unknown") if isinstance(r.get("unknown"), dict) else {}
        # A fill whose own cap is under the floor, or under twice its buy:
        # its stored multiples are fiction (213,371x), so none is shown and
        # the note says which test it failed (`not_credible_why`, `_fold`'s).
        if not TO.credible_entry(r):
            r = {**r, "multiple_now": None, "peak_multiple": None,
                 "milestone_top": None}
            unknown = {**unknown,
                       "multiple": TO.not_credible_why(r.get("entry_mcap_usd"))}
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


def calls_summary(rows: list) -> dict:
    """{entries, priced, hit_2x, median_peak} over ONE wallet's tracked
    entries (`tracked_entry_outcomes` rows) -- the counts `verdict` judges,
    for this page (`_wallets`, every entry) and for an alert card's Calls
    line and its potential verdict (`services/wallet_potential`, the newest
    `alert_brief.ENTRIES_LIMIT`, said as "last N" when the read was full),
    so the two never count by different rules. Priced = a sampled peak on a CREDIBLE fill
    (`tracked_outcomes.credible_entry`: a fill whose own cap is under the
    floor has fictional multiples); the peak is "at least" (sampled)."""
    from services import tracked_outcomes as TO
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    peaks = [float(r["peak_multiple"]) for r in rows
             if r.get("peak_multiple") is not None and TO.credible_entry(r)]
    return {"entries": len(rows), "priced": len(peaks),
            "hit_2x": sum(1 for p in peaks if p >= 2),
            "median_peak": _median(peaks)}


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


def _wallets(rows: list, tracked: list | None = None) -> list:
    """One summary per wallet over its rows: alerts, priced, 2x hits, median
    and best peak, median now, still holding, realised (summed over the
    alerts whose sales were priced, with how many were not), and the
    verdict. Newest alert's order is kept for the entry ids."""
    by: dict = {}
    for r in rows:
        by.setdefault((r["chain"], r["wallet"]), []).append(r)
    out = []
    for (chain, wallet), rs in by.items():
        # `_view` already blanked a non-credible fill's multiples, so these
        # are the rows `calls_summary` counts -- ONE count for the page and
        # an alert card's Calls line.
        priced = [r for r in rs if r.get("peak_multiple") is not None]
        calls = calls_summary(rs)
        hits, med = calls["hit_2x"], calls["median_peak"]
        real = [r["realised_usd"] for r in rs if r.get("realised_usd") is not None]
        sold = [r for r in rs if r.get("exited_at") or (r.get("sold_share") or 0) > 0]
        word, why = verdict(calls["priced"], hits, med)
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
    # EVERY tracked wallet, buys or not (owner, 2026-10-20: "regardless of
    # alerts received"): one with none is listed as such, never left out.
    have = {(w["chain"], w["wallet"]) for w in out}
    names: dict = {}
    try:
        from data import nicknames
        names = nicknames.many(list(tracked or [])) or {}
    except Exception:                                        # noqa: BLE001
        pass
    for a in tracked or []:
        ch = "evm" if a.lower().startswith("0x") else "solana"
        if (ch, a) in have or ("solana", a) in have:
            continue
        out.append({"chain": ch, "wallet": a, "name": names.get(a), "alerts": 0,
                    "priced": 0, "hit_2x": 0, "median_peak": None, "best_peak": None,
                    "best_symbol": None, "median_now": None, "holding": 0,
                    "realised_usd": None, "realised_unknown": 0, "last_alert_ts": 0,
                    "verdict": "NO_BUYS",
                    "verdict_why": ("EVM wallets are tracked for alerts only; "
                                    "their buys are not followed yet" if ch == "evm"
                                    else "no tracked buy recorded yet"),
                    "entries": []})
    rank = {"STRONG": 3, "MIXED": 2, "WEAK": 1, "TOO_FEW": 0, "NO_BUYS": -1}
    out.sort(key=lambda w: (rank[w["verdict"]], w["median_peak"] or 0,
                            w["alerts"]), reverse=True)
    return out


def _named(rows: list | None) -> list | None:
    """Every row's token NAMED where the store knows it (owner, 2026-10-20:
    "it didn't give the name of token. Needs universal fixing"): the entry
    row kept no symbol when its trade carried none, so the page showed a
    bare address. `query_service.token_labels` asks every table that
    records a symbol (store reads, no provider); the tokens still unnamed
    are queued for the worker's naming pass (`wallet_backfill.
    want_described`), and are named on a later pass. Run when the table is
    built and every NAMES_EVERY_S after (`rename`), in a thread -- run on
    every page read it held the store's lock for minutes (2026-10-21)."""
    if not rows:
        return rows
    missing = list(dict.fromkeys((r.get("chain") or "solana", r["token"])
                                 for r in rows if not r.get("symbol") and r.get("token")))
    if not missing:
        return rows
    try:
        from services import query_service as QS
        labels = QS.token_labels(missing) or {}
    except Exception:                                        # noqa: BLE001
        labels = {}
    from data.models import norm_address
    out, unnamed = [], []
    for r in rows:
        if r.get("symbol") or not r.get("token"):
            out.append(r)
            continue
        ch = r.get("chain") or "solana"
        lab = labels.get((ch, norm_address(ch, r["token"]))) or {}
        sym = lab.get("symbol") or lab.get("name")
        if sym:
            out.append({**r, "symbol": sym})
        else:
            out.append(r)
            unnamed.append(r["token"])
    if unnamed:
        try:
            from services import wallet_backfill as WB
            WB.want_described("solana", list(dict.fromkeys(unnamed)))
        except Exception:                                    # noqa: BLE001
            pass
    return out


def _compose(raw: list) -> dict:
    """The page's table from the stored entries: rows, named, then grouped
    per wallet with every tracked wallet listed. Blocking store reads -- a
    thread's work, never the event loop's."""
    rows = _named(_view(raw))
    tracked = _tracked()
    return {"rows": rows, "tracked": tracked, "wallets": _wallets(rows, tracked)}


def due(now: int | None = None) -> bool:
    t = int(now or _now())
    if _STATE["building"] or t - int(_STATE.get("failed_at") or 0) < RETRY_S:
        return False
    built = _STATE.get("built_at")
    return built is None or t - built >= REFRESH_S


def names_due(now: int | None = None) -> bool:
    rows = _STATE.get("rows")
    return (not _STATE["building"] and bool(rows)
            and any(not r.get("symbol") for r in rows)
            and int(now or _now()) - int(_STATE.get("named_at") or 0) >= NAMES_EVERY_S)


def rename(now: int | None = None) -> int:
    """Fold names learned since the build into the unnamed rows; how many
    gained one. A thread's work (the worker's), like `_compose`."""
    _STATE["named_at"] = int(now or _now())
    rows = _STATE.get("rows")
    if not rows:
        return 0
    named = _named(rows)
    gained = sum(1 for a, b in zip(rows, named)
                 if b.get("symbol") and not a.get("symbol"))
    # A rebuild that landed meanwhile wins: never put back an older table.
    if gained and _STATE.get("rows") is rows:
        _STATE.update(rows=named, wallets=_wallets(named, _STATE.get("tracked")))
    return gained


async def rebuild(*, client=None, now: int | None = None) -> dict:
    """Re-read the market for stale listed tokens, fold it in, rebuild the
    table. One at a time; a second caller gets the running build's state."""
    with _LOCK:
        if _STATE["building"]:
            return _payload()
        _STATE["building"] = True
    t = int(now or _now())
    try:
        rows = await asyncio.to_thread(_read)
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
        fresh = await asyncio.to_thread(_read)
        if fresh is None:
            raise RuntimeError("the entries could not be read back")
        table = await asyncio.to_thread(_compose, fresh)
        _STATE.update(built_at=t, error=None, failed_at=0, named_at=t,
                      market={"stale": len(stale), **(market or {})}, **table)
    except Exception as e:                                   # noqa: BLE001
        _STATE.update(error=f"{type(e).__name__}: {str(e)[:120]}", failed_at=t)
    finally:
        _STATE["building"] = False
    return _payload()


def press(now: int | None = None) -> dict:
    """The Refresh button's gate: once per PRESS_COOLDOWN_S, said with when."""
    t = int(now or _now())
    left = PRESS_COOLDOWN_S - (t - int(_STATE.get("pressed_at") or 0))
    if left > 0:
        return {"ok": False, "why": f"refreshed a moment ago; the next press "
                                    f"is allowed in {left // 60 + 1} min"}
    _STATE["pressed_at"] = t
    return {"ok": True}


def _first_read() -> None:
    """Before the first rebuild in this process: the table straight from the
    store (as last sampled), built ONCE and kept. A caller that finds the
    read running returns at once and is told it is loading."""
    if not _FIRST.acquire(blocking=False):
        return
    try:
        if _STATE.get("rows") is not None:
            return
        got = _read()
        if got is None:
            _STATE["error"] = "the entries could not be read"
            return
        table = _compose(got)
        if _STATE.get("rows") is None:            # a rebuild may have landed
            _STATE.update(named_at=_now(), **table)
    finally:
        _FIRST.release()


def _payload() -> dict:
    """The built table as the page draws it -- no store read, so it is safe
    on the event loop (`rebuild`, the Refresh route)."""
    rows = _STATE.get("rows")
    built = _STATE.get("built_at")
    tracked = _STATE.get("tracked")
    wallets = _STATE.get("wallets")
    # A wallet removed since the build leaves the page NOW, not at the next
    # 4-hourly rebuild (owner, 2026-10-21). `_tracked` is the in-memory
    # tracking lists -- no store read, safe on the loop.
    try:
        now_tracked = _tracked()
    except Exception:                                        # noqa: BLE001
        now_tracked = None          # unreadable: show the build as it was
    if now_tracked is not None and tracked is not None:
        gone = set(tracked) - set(now_tracked)
        if gone:
            tracked = [a for a in tracked if a not in gone]
            if rows is not None:
                rows = [r for r in rows if r.get("wallet") not in gone]
            if wallets is not None:
                wallets = [w for w in wallets if w.get("wallet") not in gone]
    loading = rows is None and _FIRST.locked()
    return {"rows": rows,
            "wallets": wallets if rows is not None else None,
            "tracked": None if tracked is None else len(tracked),
            "built_at": built,
            "next_at": (built + REFRESH_S) if built else None,
            "refresh_s": REFRESH_S, "building": _STATE["building"] or loading,
            "error": _STATE.get("error") if rows is not None
            else ("the table is being read -- it shows in a moment" if loading
                  else _STATE.get("error") or "the entries could not be read"),
            "from_store": rows is not None and built is None,
            "max_per_wallet": MAX_PER_WALLET, "market": _STATE.get("market")}


def status() -> dict:
    """What the page draws (the sync route, a threadpool thread). Before the
    first rebuild in this process the rows come straight from the store, and
    say so; after, the built table -- a read never rebuilds it."""
    if _STATE.get("rows") is None:
        _first_read()
    return _payload()
