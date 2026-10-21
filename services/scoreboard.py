"""The Signal Scoreboard: how good are our alerts? (owner, 2026-10-21, the
next-level plan, item 4: "hit rates of 2x/5x/10x by alert type, by wallet
and by size over time").

How often a signal REACHED 2x / 5x / 10x, by alert type, by buy size, by
wallet (best and worst) and week by week, from STORED outcomes only:

  watch alerts   `alerts` + `alert_performance`, measured rows only --
                 `repo.measured_sql()`, so a refused baseline
                 ('bad_baseline', the $Dacity fix: a child token's $3.5k cap
                 under a $5.0k buy measured "+391,800%") and an unreadable
                 horizon are never a measurement here either. The peak is
                 the best measured horizon against the alert's own trigger.
  tracked buys   `tracked_entry_outcomes.peak_multiple`: the best stored
                 snapshot since the wallet's own entry, on the market base
                 (`tracked_outcomes._base`). A fill that is not credible
                 (`tracked_outcomes.credible_entry`: 213,371x $SAPLING) has
                 no multiple -- the one rule Tracked Performance and the 2x
                 replies already use.

A PEAK IS "AT LEAST". Both are the best of what was SAMPLED (a watch alert
is read at its scheduled horizons, 1h and 24h by default; a tracked buy at
each stored snapshot), never the token's continuous high, so a 2x between
two readings is never claimed and every peak is a floor.

UNKNOWN IS NOT ZERO. A signal whose horizon has not come due is "still
being measured"; one that cannot be (no price at the alert, a refused
baseline, an index that would not price it, a fill that is not credible)
is "could not be measured". Neither is a miss: every rate is over the
MEASURED signals, with the count beside it, and a group under
`query_service.MEANINGFUL_SAMPLE` says it is a small sample.

BUILT, NEVER ON A GET (the 2026-10-21 outage came from store work on a hot
path). A daemon thread rebuilds the table every REFRESH_S (30 minutes)
from three bounded, indexed reads plus the roster set `services.pulse`
already caches; a GET (in a worker thread, never on the event loop) copies
the last table out and, when it is due, starts the next build behind it.
Only the very first read waits for a build, and at most FIRST_WAIT_S. A
failed build keeps the last table, says why, and is not retried for
RETRY_S -- a failure never makes every poll re-read the store
(tracked_performance's 2026-10-21 lesson). Nothing here calls a provider.
"""
from __future__ import annotations

import threading
import time

#: Under this many measured signals a rate is a small sample, and says so:
#: the threshold every other outcome page uses (`query_service`).
from services.query_service import MEANINGFUL_SAMPLE

#: The table is rebuilt this often; a GET in between copies it out.
REFRESH_S = 30 * 60
#: A failed build waits this long before a GET may start another.
RETRY_S = 5 * 60
#: The very first GET waits this long for the first build (in its worker
#: thread); past it, the page is told "building" and asks again.
FIRST_WAIT_S = 8.0

#: The page's ONE segmented window, and how its bars are cut.
WINDOWS = (("7d", 7, 86400), ("30d", 30, 7 * 86400), ("90d", 90, 7 * 86400))
LONGEST_DAYS = max(d for _k, d, _u in WINDOWS)
#: The rungs a signal is scored on, as multiples of its own reference price.
#: 2x is +100%, the `query_service._rates` arithmetic -- one meaning of 2x.
RUNGS = (2, 5, 10)
#: Buy size, in the owner's tiers. (key, words, low inclusive, high exclusive).
SIZE_TIERS = (("lt500", "Under $500", None, 500.0),
              ("500_1k", "$500 to $1k", 500.0, 1_000.0),
              ("1k_5k", "$1k to $5k", 1_000.0, 5_000.0),
              ("5k_plus", "$5k and up", 5_000.0, None))
#: Each read is LIMITed; a window the cap cut short says so (`capped`).
MAX_ALERTS = 20_000
MAX_ENTRIES = 20_000
#: Wallets shown at each end of the ranking.
WALLETS_SHOWN = 8
#: The type key of a tracked buy (an alert's type is `record.alert_type`).
TRACKED = "tracked_buy"

#: Why a signal is not measured, in a reader's words (one vocabulary).
WHY = {
    "pending": "its horizon has not come due",
    "no_price": "no price at the alert",
    "refused": "the alert's market cap could not be this token's (refused)",
    "unreadable": "no index could price it",
    "not_credible": "the buy's own price is not a credible fill",
    "unpriced": "the buy was not priced",
    "no_sample": "no stored price since the buy yet",
}

_STATE: dict = {"data": None, "built_at": None, "took_s": None,
                "error": None, "failed_at": 0.0, "building": False,
                "thread": None, "builds": 0}
_LOCK = threading.Lock()


def _now() -> float:
    return time.time()


# ------------------------------------------------------------- the reads ---

def _alerts(since: int) -> tuple[list, bool]:
    """Every watch alert since `since`, newest first, each with its best
    MEASURED horizon and why it has none. ONE read: `ix_alerts_ts` for the
    window, the performance primary key (alert_id, horizon) for the join."""
    from data import engine, repo
    m = repo.measured_sql("p") + " AND p.pct_change IS NOT NULL"
    rows = engine.query(
        "SELECT a.id, a.chain, a.token, a.symbol, a.alert_type, a.triggered_at, "
        f"MAX(CASE WHEN {m} THEN p.pct_change END) AS peak_pct, "
        f"SUM(CASE WHEN {m} THEN 1 ELSE 0 END) AS n_measured, "
        "SUM(CASE WHEN p.status='pending' THEN 1 ELSE 0 END) AS n_pending, "
        "SUM(CASE WHEN p.status='bad_baseline' THEN 1 ELSE 0 END) AS n_refused, "
        "COUNT(p.alert_id) AS n_rows "
        "FROM alerts a LEFT JOIN alert_performance p ON p.alert_id=a.id "
        "WHERE a.triggered_at >= ? "
        "GROUP BY a.id, a.chain, a.token, a.symbol, a.alert_type, a.triggered_at "
        "ORDER BY a.triggered_at DESC LIMIT ?", (int(since), MAX_ALERTS))
    return rows or [], len(rows or []) >= MAX_ALERTS


def _alert_wallets(since: int) -> dict:
    """{alert_id: (wallet, buy_usd)} for the window: the alert's largest
    buy (the one `due_performance` holds the trigger cap to). ONE read."""
    from data import engine
    rows = engine.query(
        "SELECT aw.alert_id, aw.wallet, aw.buy_usd FROM alert_wallets aw "
        "JOIN alerts a ON a.id=aw.alert_id WHERE a.triggered_at >= ? "
        "ORDER BY a.triggered_at DESC LIMIT ?", (int(since), MAX_ALERTS * 2))
    out: dict = {}
    for r in rows or []:
        had = out.get(r["alert_id"])
        usd = r.get("buy_usd")
        if had is None or (usd is not None and (had[1] is None or usd > had[1])):
            out[r["alert_id"]] = (r["wallet"], usd)
    return out


def _entries(since: int) -> tuple[list, bool]:
    """Every tracked buy (entry) since `since`, newest first. ONE read on
    `ix_entryout_ts`."""
    from data import engine
    rows = engine.query(
        "SELECT chain, wallet, token, symbol, entry_ts, entry_price_usd, "
        "entry_mcap_usd, cost_usd, peak_multiple, samples "
        "FROM tracked_entry_outcomes WHERE entry_ts >= ? "
        "ORDER BY entry_ts DESC LIMIT ?", (int(since), MAX_ENTRIES))
    return rows or [], len(rows or []) >= MAX_ENTRIES


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _from_alert(r: dict, wallets: dict) -> dict:
    """One watch alert as a signal: the peak as a multiple of its trigger,
    or the state that says why there is none."""
    wallet, size = wallets.get(r["id"], (None, None))
    peak = _num(r.get("peak_pct"))
    if int(r.get("n_measured") or 0) > 0 and peak is not None:
        state, x = "measured", round(1.0 + peak / 100.0, 4)
    elif int(r.get("n_pending") or 0) > 0:
        state, x = "pending", None
    elif int(r.get("n_refused") or 0) > 0:
        state, x = "refused", None
    elif int(r.get("n_rows") or 0) == 0:
        # `record_alert` schedules horizons only beside a trigger price or
        # cap: no rows is an alert that carried neither.
        state, x = "no_price", None
    else:
        state, x = "unreadable", None
    return {"src": "watch", "type": r.get("alert_type") or "other",
            "ts": int(r["triggered_at"]), "chain": r["chain"], "token": r["token"],
            "symbol": r.get("symbol"), "wallet": wallet, "size": _num(size),
            "x": x, "state": state}


def _from_entry(r: dict, credible) -> dict:
    """One tracked buy as a signal: the peak since the wallet's own entry,
    never from a fill `credible` (`tracked_outcomes.credible_entry`)
    refuses."""
    peak = _num(r.get("peak_multiple"))
    if not credible(r):
        state, x = "not_credible", None
    elif peak is not None:
        state, x = "measured", round(peak, 4)
    elif _num(r.get("entry_price_usd")) is None:
        state, x = "unpriced", None
    else:
        state, x = "no_sample", None
    return {"src": "tracked", "type": TRACKED, "ts": int(r["entry_ts"]),
            "chain": r["chain"], "token": r["token"], "symbol": r.get("symbol"),
            "wallet": r["wallet"], "size": _num(r.get("cost_usd")),
            "x": x, "state": state}


# ------------------------------------------------------- the arithmetic ---

def _median(xs: list) -> float | None:
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def _pending(s: dict) -> bool:
    return s["state"] in ("pending", "no_sample")


def rates(sigs: list) -> dict:
    """Hit rates over the MEASURED signals: per rung the count that reached
    it and the share; the median and best peak (each "at least"); and how
    many are still being measured or could not be, with why. A rate is None
    with nothing measured -- never 0%."""
    measured = [s for s in sigs if s["state"] == "measured"]
    xs = [s["x"] for s in measured]
    n = len(measured)
    hits = {str(r): sum(1 for x in xs if x >= r) for r in RUNGS}
    why: dict = {}
    for s in sigs:
        if s["state"] != "measured":
            why[s["state"]] = why.get(s["state"], 0) + 1
    best = max(measured, key=lambda s: s["x"]) if measured else None
    med = _median(xs)
    return {
        "signals": len(sigs), "measured": n,
        "pending": sum(1 for s in sigs if _pending(s)),
        "unmeasured": sum(1 for s in sigs if s["state"] != "measured"
                          and not _pending(s)),
        "why": why,
        "hits": hits,
        "rates": {k: (round(100.0 * v / n, 1) if n else None)
                  for k, v in hits.items()},
        "median_x": round(med, 3) if med is not None else None,
        "best": ({k: best[k] for k in ("x", "symbol", "chain", "token", "type",
                                       "wallet", "ts", "src")}
                 if best else None),
        "small": n < MEANINGFUL_SAMPLE,
    }


def tier_of(size: float | None) -> str | None:
    """The size tier a buy falls in; None when its size was never priced
    (never "under $500")."""
    if size is None:
        return None
    for key, _words, lo, hi in SIZE_TIERS:
        if (lo is None or size >= lo) and (hi is None or size < hi):
            return key
    return None


def _by_type(sigs: list) -> list:
    groups: dict = {}
    for s in sigs:
        groups.setdefault(s["type"], []).append(s)
    out = [{"type": t, "src": ("tracked" if t == TRACKED else "watch"),
            **rates(ss)} for t, ss in groups.items()]
    # The measured, meaningful groups first, best 2x share first; a small
    # sample never outranks one that can carry a rate.
    out.sort(key=lambda g: (g["small"], -(g["rates"]["2"] or 0.0),
                            -g["measured"], g["type"]))
    return out


def _by_size(sigs: list) -> dict:
    tiers = []
    for key, words, lo, hi in SIZE_TIERS:
        ss = [s for s in sigs if tier_of(s["size"]) == key]
        tiers.append({"tier": key, "label": words, "low": lo, "high": hi,
                      **rates(ss)})
    unsized = [s for s in sigs if s["size"] is None]
    return {"tiers": tiers, "unsized": len(unsized),
            "unsized_measured": sum(1 for s in unsized if s["state"] == "measured")}


def _wallets(sigs: list, good: frozenset | None) -> dict:
    """Each wallet's signals -- the watch alerts that named it and its own
    tracked buys -- ranked by how often they reached 2x. Only a wallet with
    `tracked_performance.VERDICT_MIN` measured signals is ranked (fewer is
    too few to judge, never a weak wallet), and its verdict is that
    module's, the one place a wallet's alerts are judged."""
    from services.tracked_performance import VERDICT_MIN, verdict
    by: dict = {}
    for s in sigs:
        if s["wallet"]:
            by.setdefault((s["chain"], s["wallet"]), []).append(s)
    rows = []
    for (chain, wallet), ss in by.items():
        r = rates(ss)
        if r["measured"] < VERDICT_MIN:
            continue
        word, why = verdict(r["measured"], r["hits"]["2"], r["median_x"])
        rows.append({
            "chain": chain, "wallet": wallet,
            "good": (None if good is None else (chain, wallet) in good),
            "watch": sum(1 for s in ss if s["src"] == "watch"),
            "tracked": sum(1 for s in ss if s["src"] == "tracked"),
            "last_ts": max(s["ts"] for s in ss),
            "verdict": word, "verdict_why": why, **r})
    key = (lambda w: (w["rates"]["2"] or 0.0, w["median_x"] or 0.0, w["measured"]))
    best = sorted(rows, key=key, reverse=True)[:WALLETS_SHOWN]
    taken = {(w["chain"], w["wallet"]) for w in best}
    rest = [w for w in rows if (w["chain"], w["wallet"]) not in taken]
    worst = sorted(rest, key=lambda w: (w["rates"]["2"] or 0.0, w["median_x"] or 0.0,
                                        -w["measured"]))[:WALLETS_SHOWN]
    return {"best": best, "worst": worst, "ranked": len(rows),
            "unranked": len(by) - len(rows), "min_measured": VERDICT_MIN}


def _buckets(sigs: list, since: int, now: int, unit: int) -> list:
    """The window cut into days (7D) or weeks, oldest first, ending with
    the UTC day that holds `now`; the oldest one starts at the window's
    edge and says it is partial. Each bucket carries `rates` over its own
    signals -- an empty bucket is a gap (measured 0), never a 0% week."""
    end = (now // 86400 + 1) * 86400
    out = []
    hi = end
    while hi > since:
        lo = max(hi - unit, since)
        ss = [s for s in sigs if lo <= s["ts"] < hi]
        r = rates(ss)
        r.pop("best", None)
        out.append({"start": lo, "end": hi, "partial": (hi - lo) < unit, **r})
        hi -= unit
    return out[::-1]


def build(now: float | None = None) -> dict:
    """The whole scoreboard, every window, from three reads (and the
    roster set the Pulse already caches). Raises on a failed read: the
    caller keeps the last table and says why."""
    from services import pulse
    from services import tracked_outcomes as TO
    t = int(now or _now())
    since = t - LONGEST_DAYS * 86400
    alerts, alerts_capped = _alerts(since)
    wallets = _alert_wallets(since) if alerts else {}
    entries, entries_capped = _entries(since)
    good, good_error = pulse.good_set()
    sigs = ([_from_alert(r, wallets) for r in alerts]
            + [_from_entry(r, TO.credible_entry) for r in entries])
    # A cap reached means the oldest row read is the edge of what is known:
    # a window reaching past it is computed over part of itself, and says so.
    edges = []
    if alerts_capped and alerts:
        edges.append(min(int(r["triggered_at"]) for r in alerts))
    if entries_capped and entries:
        edges.append(min(int(r["entry_ts"]) for r in entries))
    edge = max(edges) if edges else None
    windows = {}
    for key, days, unit in WINDOWS:
        lo = t - days * 86400
        ss = [s for s in sigs if s["ts"] >= lo]
        windows[key] = {
            "days": days, "since": lo, "unit": "day" if unit == 86400 else "week",
            "capped_from": (edge if edge is not None and edge > lo else None),
            "totals": rates(ss),
            "sources": {src: rates([s for s in ss if s["src"] == src])
                        for src in ("watch", "tracked")},
            "types": _by_type(ss),
            "sizes": _by_size(ss),
            "wallets": _wallets(ss, good),
            "buckets": _buckets(ss, lo, t, unit),
        }
    return {"built_for": t, "windows": windows,
            "read": {"alerts": len(alerts), "alerts_capped": alerts_capped,
                     "entries": len(entries), "entries_capped": entries_capped},
            "good_known": good is not None, "good_error": good_error}


# ------------------------------------------------------- the cache ---------

def _run() -> None:
    t0 = time.monotonic()
    try:
        data = build()
    except Exception as e:                                   # noqa: BLE001
        with _LOCK:
            _STATE.update(error=f"{type(e).__name__}: {str(e)[:160]}",
                          failed_at=_now(), building=False)
        return
    with _LOCK:
        _STATE.update(data=data, built_at=int(data["built_for"]), error=None,
                      took_s=round(time.monotonic() - t0, 3), building=False,
                      builds=_STATE["builds"] + 1)


def _due(t: float) -> bool:
    if _STATE["building"]:
        return False
    if _STATE["failed_at"] and t - _STATE["failed_at"] < RETRY_S:
        return False
    return _STATE["built_at"] is None or t - _STATE["built_at"] >= REFRESH_S


def kick(now: float | None = None) -> threading.Thread | None:
    """Start a build in a daemon thread when one is due; never more than
    one at a time. Returns the thread it started, or None."""
    t = now or _now()
    with _LOCK:
        if not _due(t):
            return None
        th = threading.Thread(target=_run, name="scoreboard-build", daemon=True)
        _STATE.update(building=True, thread=th)
    th.start()
    return th


def page(now: float | None = None) -> dict:
    """What GET /admin/api/scoreboard answers: the last table, copied out.
    Called in a worker thread. Starts the next build when one is due; only
    a page with no table yet waits for it (FIRST_WAIT_S at most)."""
    th = kick(now)
    if _STATE["data"] is None:
        th = th or _STATE.get("thread")
        if th is not None and th.is_alive():
            th.join(FIRST_WAIT_S)
    with _LOCK:
        data, built_at = _STATE["data"], _STATE["built_at"]
        error, building = _STATE["error"], _STATE["building"]
    state = ("ready" if data is not None else
             "building" if building else "failed")
    return {"ok": True, "state": state, "built_at": built_at,
            "refresh_s": REFRESH_S,
            "next_at": (built_at + REFRESH_S) if built_at else None,
            "building": building, "error": error,
            "rungs": list(RUNGS),
            "windows_order": [k for k, _d, _u in WINDOWS],
            "tiers": [{"tier": k, "label": w} for k, w, _lo, _hi in SIZE_TIERS],
            "why_words": WHY, **(data or {})}


def health() -> dict:
    """This process's builds, for a status line. Reads nothing."""
    return {"built_at": _STATE["built_at"], "took_s": _STATE["took_s"],
            "builds": _STATE["builds"], "error": _STATE["error"],
            "building": _STATE["building"]}


def reset_for_tests() -> None:
    th = _STATE.get("thread")
    if th is not None and th.is_alive():
        th.join(30)
    with _LOCK:
        _STATE.update(data=None, built_at=None, took_s=None, error=None,
                      failed_at=0.0, building=False, thread=None, builds=0)
