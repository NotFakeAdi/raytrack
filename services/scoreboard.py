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
  tracked buys   `tracked_entry_outcomes.peak_multiple` -- only for a buy
                 the bot SENT a card for (a SENT entry card in
                 `tracked_alerts` during the entry, the rule the rung
                 replies thread by): an entry rebuilt from backfilled
                 history, or a buy under every room's bar, was never one of
                 our alerts (the review: they sat in "Tracked buy" and in
                 "Under $500"). The peak is the best stored snapshot since
                 the wallet's own entry, on the market base
                 (`tracked_outcomes._base`). A fill that is not credible
                 (`tracked_outcomes.credible_entry`: 213,371x $SAPLING) has
                 no multiple -- the one rule Tracked Performance and the 2x
                 replies already use.

A WALLET'S SIGNALS are every alert that NAMED it -- every `alert_wallets`
row, not only the alert's largest buyer (the review: a whale alert naming
three wallets credited one, and the other two got nothing) -- and its own
carded tracked buys. An alert's SIZE is its largest buy, the one
`due_performance` holds the trigger cap to.

A PEAK IS "AT LEAST". Both are the best of what was SAMPLED (a watch alert
is read at its scheduled horizons, 1h and 24h by default; a tracked buy at
each stored snapshot), never the token's continuous high, so a 2x between
two readings is never claimed and every peak is a floor.

UNKNOWN IS NOT ZERO. A signal whose horizon has not come due, or a tracked
buy the sampling still follows with no price stored yet, is "still being
measured"; one that cannot be (no price at the alert, a refused baseline,
a reading that could not be compared, an index that would not price it, a
fill that is not credible, a buy never priced while it was followed) is
"could not be measured". Neither is a miss: every rate is over the
MEASURED signals, with the count beside it, and a group under
`query_service.MEANINGFUL_SAMPLE` says it is a small sample.

BUILT, NEVER ON A GET (the 2026-10-21 outage came from store work on a hot
path). The table is rebuilt on the first read after REFRESH_S (30
minutes): a GET (in a worker thread, never on the event loop) copies the
last table out and, when it is due, starts the next build in a daemon
thread behind it. No clock rebuilds a table nobody reads, so after an idle
stretch the first view shows the older table -- with its build time --
while the new one is counted. Only the very first read of a process waits
for a build, and at most FIRST_WAIT_S. Three bounded, indexed reads plus
the roster set `services.pulse` already caches. A failed build keeps the
last table, says why, and is not retried for RETRY_S -- a failure never
makes every poll re-read the store (tracked_performance's 2026-10-21
lesson). Nothing here calls a provider.

A ROW CAP IS SAID, AND BOUNDS THE WORK. The newest MAX_ALERTS alerts are
picked FIRST on `ix_alerts_ts`, and only theirs are joined to their
horizons and their wallets. When any read reaches its cap, the oldest row
it read is the edge of what is known, and every window counts only the
signals from that edge on (`capped_from`) -- never a signal whose wallets
were simply not read, printed as "no priced size".
"""
from __future__ import annotations

import threading
import time

#: Under this many measured signals a rate is a small sample, and says so:
#: the threshold every other outcome page uses (`query_service`).
from services.query_service import MEANINGFUL_SAMPLE

#: A GET this long after the last build starts the next one behind it.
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
#: Each read is LIMITed; a window the cap cut short says so (`capped_from`).
MAX_ALERTS = 20_000
#: The wallets those alerts named, one row per (alert, wallet): a crowd
#: alert names several.
MAX_ALERT_WALLETS = 100_000
MAX_ENTRIES = 20_000
#: Wallets shown at each end of the ranking.
WALLETS_SHOWN = 8
#: The verdicts (`tracked_performance.verdict`) a "best" wallet may carry;
#: the weakest list is the WEAK ones. Never one ranking cut in half: with
#: 16 ranked wallets, a split at #8 put an 18% "weak" wallet in Best.
BEST_VERDICTS = ("STRONG", "MIXED")
WEAK_VERDICT = "WEAK"
#: The type key of a tracked buy (an alert's type is `record.alert_type`).
TRACKED = "tracked_buy"

#: Why a signal is not measured, in a reader's words (one vocabulary).
WHY = {
    "pending": "its horizon has not come due",
    "no_price": "no price at the alert",
    "refused": "the alert's market cap could not be this token's (refused)",
    "uncomparable": "the reading could not be compared with the alert's price",
    "unreadable": "no index could price it",
    "not_credible": "the buy's own price is not a credible fill",
    "unpriced": "the buy was not priced",
    "no_sample": "no stored price since the buy yet",
    "never_sampled": "no price was stored while the buy was followed",
}
#: The two states that are still being measured; every other unmeasured
#: state never will be.
PENDING_STATES = ("pending", "no_sample")

_STATE: dict = {"data": None, "built_at": None, "took_s": None,
                "error": None, "failed_at": 0.0, "building": False,
                "thread": None, "builds": 0}
_LOCK = threading.Lock()


def _now() -> float:
    return time.time()


# ------------------------------------------------------------- the reads ---

def _alerts(since: int) -> tuple[list, bool]:
    """The newest MAX_ALERTS watch alerts since `since`, each with its best
    MEASURED horizon and the counts that say why it has none. ONE read: the
    alerts are picked FIRST, newest first on `ix_alerts_ts` (the inner
    LIMIT), and only theirs are joined to `alert_performance` on its
    primary key. The review: a LIMIT after the GROUP BY aggregated every
    alert of the window, every horizon, in a temp B-tree under the store's
    one lock before it cut anything."""
    from data import engine, repo
    ok = repo.measured_sql("p")
    m = f"{ok} AND p.pct_change IS NOT NULL"
    rows = engine.query(
        "SELECT a.id, a.chain, a.token, a.symbol, a.alert_type, a.triggered_at, "
        f"MAX(CASE WHEN {m} THEN p.pct_change END) AS peak_pct, "
        f"SUM(CASE WHEN {m} THEN 1 ELSE 0 END) AS n_measured, "
        # A reading the store took with no multiple: it could not be
        # compared with the trigger (a price-only reading against a
        # cap-only trigger). An index DID price it -- never "unreadable".
        f"SUM(CASE WHEN {ok} AND p.pct_change IS NULL THEN 1 ELSE 0 END) "
        "AS n_uncomparable, "
        "SUM(CASE WHEN p.status='pending' THEN 1 ELSE 0 END) AS n_pending, "
        "SUM(CASE WHEN p.status='bad_baseline' THEN 1 ELSE 0 END) AS n_refused, "
        "COUNT(p.alert_id) AS n_rows "
        "FROM (SELECT id, chain, token, symbol, alert_type, triggered_at "
        "FROM alerts WHERE triggered_at >= ? "
        "ORDER BY triggered_at DESC, id DESC LIMIT ?) a "
        "LEFT JOIN alert_performance p ON p.alert_id=a.id "
        "GROUP BY a.id, a.chain, a.token, a.symbol, a.alert_type, a.triggered_at",
        (int(since), MAX_ALERTS))
    return rows or [], len(rows or []) >= MAX_ALERTS


def _alert_wallets(since: int, upto_id: int) -> dict:
    """EVERY wallet each alert named, for the SAME alerts `_alerts` read
    (the newest MAX_ALERTS since `since`, none newer than `upto_id`, the
    newest id that read saw -- an alert written between the two reads is
    in neither). ONE read, newest alert first, LIMITed at
    MAX_ALERT_WALLETS rows.

    Returns {"by": {alert_id: [(wallet, buy_usd), ...]}, "rows", "capped",
    "edge", "cut"}. A cap reached may have cut through the last alert's
    wallets, so that alert is dropped; `cut` is its (triggered_at, id) --
    every alert after it was read whole -- and `edge` the oldest alert
    whose wallets were ALL read. The review: the cap was silent, and 1,661
    signals whose wallets were never read printed as "no priced size"."""
    from data import engine
    rows = engine.query(
        "SELECT aw.alert_id, aw.wallet, aw.buy_usd, a.triggered_at FROM "
        "(SELECT id, triggered_at FROM alerts WHERE triggered_at >= ? AND id <= ? "
        "ORDER BY triggered_at DESC, id DESC LIMIT ?) a "
        "JOIN alert_wallets aw ON aw.alert_id=a.id "
        "ORDER BY a.triggered_at DESC, a.id DESC LIMIT ?",
        (int(since), int(upto_id), MAX_ALERTS, MAX_ALERT_WALLETS)) or []
    by: dict = {}
    for r in rows:
        by.setdefault(r["alert_id"], []).append((r["wallet"], _num(r.get("buy_usd"))))
    capped = len(rows) >= MAX_ALERT_WALLETS
    edge = cut = None
    if capped:
        last = rows[-1]
        by.pop(last["alert_id"], None)
        cut = (int(last["triggered_at"]), int(last["alert_id"]))
        kept = [int(r["triggered_at"]) for r in rows if r["alert_id"] in by]
        edge = min(kept) if kept else cut[0] + 1
    return {"by": by, "rows": len(rows), "capped": capped, "edge": edge, "cut": cut}


def _entries(since: int) -> tuple[list, bool]:
    """Every tracked buy (entry) since `since` that the bot SENT a card
    for, newest first. ONE read on `ix_entryout_ts`; the card is an EXISTS
    on `ix_tralert_wallet`: a SENT entry-kind card (`tracked_alerts.
    ENTRY_KINDS`) for this wallet and token from the buy on, and -- for a
    closed entry -- no later than its exit plus `CARD_LAG`, the bound
    `tracked_outcomes._cycle_end` gives the rung replies."""
    from data import engine
    from data import tracked_alerts as TA
    from services.tracked_outcomes import CARD_LAG
    kinds = ",".join("?" for _ in TA.ENTRY_KINDS)
    rows = engine.query(
        "SELECT e.chain, e.wallet, e.token, e.symbol, e.entry_ts, e.entry_price_usd, "
        "e.entry_mcap_usd, e.cost_usd, e.peak_multiple, e.samples, e.state, "
        "e.exited_at FROM tracked_entry_outcomes e WHERE e.entry_ts >= ? "
        "AND EXISTS (SELECT 1 FROM tracked_alerts ta WHERE ta.chain=e.chain "
        "AND ta.wallet=e.wallet AND ta.token=e.token AND ta.state=? "
        f"AND ta.kind IN ({kinds}) AND ta.created_at >= e.entry_ts "
        "AND (e.exited_at IS NULL OR ta.created_at <= e.exited_at + ?)) "
        "ORDER BY e.entry_ts DESC LIMIT ?",
        (int(since), TA.SENT, *TA.ENTRY_KINDS, int(CARD_LAG), MAX_ENTRIES))
    return rows or [], len(rows or []) >= MAX_ENTRIES


def _num(v) -> float | None:
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _from_alert(r: dict, aw: dict) -> dict:
    """One watch alert as a signal: the peak as a multiple of its trigger,
    or the state that says why there is none; every wallet it named, and
    its size (the largest buy) -- or `size_read` False when the wallet read
    stopped at its cap before this alert."""
    aid = r["id"]
    named = aw["by"].get(aid)
    read = (named is not None or aw["cut"] is None
            or (int(r["triggered_at"]), int(aid)) > aw["cut"])
    named = named or []
    priced = [(w, u) for w, u in named if u is not None]
    top = max(priced, key=lambda wu: wu[1]) if priced else (named[0] if named else (None, None))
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
    elif int(r.get("n_uncomparable") or 0) > 0:
        state, x = "uncomparable", None
    else:
        state, x = "unreadable", None
    return {"src": "watch", "type": r.get("alert_type") or "other",
            "ts": int(r["triggered_at"]), "chain": r["chain"], "token": r["token"],
            "symbol": r.get("symbol"), "wallet": top[0],
            "wallets": list(dict.fromkeys(w for w, _u in named)),
            "size": top[1] if priced else None, "size_read": read,
            "x": x, "state": state}


def _from_entry(r: dict, credible, followed) -> dict:
    """One tracked buy as a signal: the peak since the wallet's own entry,
    never from a fill `credible` (`tracked_outcomes.credible_entry`)
    refuses. A priced buy with no sample is still being measured only
    while `followed` (`tracked_outcomes.still_followed`) holds."""
    peak = _num(r.get("peak_multiple"))
    if not credible(r):
        state, x = "not_credible", None
    elif peak is not None:
        state, x = "measured", round(peak, 4)
    elif _num(r.get("entry_price_usd")) is None:
        state, x = "unpriced", None
    elif followed(r):
        state, x = "no_sample", None
    else:
        state, x = "never_sampled", None
    return {"src": "tracked", "type": TRACKED, "ts": int(r["entry_ts"]),
            "chain": r["chain"], "token": r["token"], "symbol": r.get("symbol"),
            "wallet": r["wallet"], "wallets": [r["wallet"]],
            "size": _num(r.get("cost_usd")), "size_read": True,
            "x": x, "state": state}


# ------------------------------------------------------- the arithmetic ---

def _median(xs: list) -> float | None:
    xs = sorted(xs)
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def _pending(s: dict) -> bool:
    return s["state"] in PENDING_STATES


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
    """The owner's tiers. A size that was read and never priced is
    `unsized`; one the wallet read never reached (its cap) is `unread` --
    two different sentences, never one."""
    tiers = []
    for key, words, lo, hi in SIZE_TIERS:
        ss = [s for s in sigs if tier_of(s["size"]) == key]
        tiers.append({"tier": key, "label": words, "low": lo, "high": hi,
                      **rates(ss)})
    unread = [s for s in sigs if not s["size_read"]]
    unsized = [s for s in sigs if s["size_read"] and s["size"] is None]
    return {"tiers": tiers, "unsized": len(unsized),
            "unsized_measured": sum(1 for s in unsized if s["state"] == "measured"),
            "unread": len(unread)}


def _wallets(sigs: list, good: frozenset | None) -> dict:
    """Each wallet's signals -- EVERY watch alert that named it and its own
    carded tracked buys -- ranked by how often they reached 2x. Only a
    wallet with `tracked_performance.VERDICT_MIN` measured signals is
    ranked (fewer is too few to judge, never a weak wallet), and its
    verdict is that module's, the one place a wallet's alerts are judged.
    Best lists the BEST_VERDICTS, best first; weakest lists the WEAK ones,
    weakest first -- a wallet is never "best" on a weak record."""
    from services.tracked_performance import VERDICT_MIN, verdict
    by: dict = {}
    for s in sigs:
        for w in s["wallets"]:
            if w:
                by.setdefault((s["chain"], w), []).append(s)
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
    def key(w):
        return (w["rates"]["2"] or 0.0, w["median_x"] or 0.0, w["measured"])
    good_rows = [w for w in rows if w["verdict"] in BEST_VERDICTS]
    weak_rows = [w for w in rows if w["verdict"] == WEAK_VERDICT]
    best = sorted(good_rows, key=key, reverse=True)[:WALLETS_SHOWN]
    worst = sorted(weak_rows, key=lambda w: (w["rates"]["2"] or 0.0, w["median_x"] or 0.0,
                                             -w["measured"]))[:WALLETS_SHOWN]
    return {"best": best, "worst": worst, "ranked": len(rows),
            "best_of": len(good_rows), "weak_of": len(weak_rows),
            "unranked": len(by) - len(rows), "min_measured": VERDICT_MIN,
            "best_verdicts": list(BEST_VERDICTS)}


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
    aw = (_alert_wallets(since, max(int(r["id"]) for r in alerts)) if alerts else
          {"by": {}, "rows": 0, "capped": False, "edge": None, "cut": None})
    entries, entries_capped = _entries(since)
    good, good_error = pulse.good_set()
    sigs = ([_from_alert(r, aw) for r in alerts]
            + [_from_entry(r, TO.credible_entry,
                           lambda e: TO.still_followed(e, t)) for r in entries])
    # A cap reached means the oldest row read is the edge of what is known:
    # a window reaching past it counts only the signals from the edge on,
    # and says so -- "the newest signals only" is then literally true.
    edges, caps = [], []
    if alerts_capped and alerts:
        edges.append(min(int(r["triggered_at"]) for r in alerts))
        caps.append("alerts")
    if aw["capped"]:
        edges.append(aw["edge"])
        caps.append("alert_wallets")
    if entries_capped and entries:
        edges.append(min(int(r["entry_ts"]) for r in entries))
        caps.append("entries")
    edge = max(edges) if edges else None
    windows = {}
    for key, days, unit in WINDOWS:
        lo = t - days * 86400
        cut = edge if edge is not None and edge > lo else None
        ss = [s for s in sigs if s["ts"] >= (cut or lo)]
        windows[key] = {
            "days": days, "since": lo, "unit": "day" if unit == 86400 else "week",
            "capped_from": cut,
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
                     "alert_wallets": aw["rows"],
                     "alert_wallets_capped": aw["capped"],
                     "entries": len(entries), "entries_capped": entries_capped,
                     "caps": caps},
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
    Called in a worker thread. Starts the next build when one is due (the
    first read after REFRESH_S); only a page with no table yet waits for
    it (FIRST_WAIT_S at most)."""
    th = kick(now)
    if _STATE["data"] is None:
        th = th or _STATE.get("thread")
        if th is not None and th.is_alive():
            th.join(FIRST_WAIT_S)
    with _LOCK:
        data, built_at = _STATE["data"], _STATE["built_at"]
        error, building = _STATE["error"], _STATE["building"]
        took = _STATE["took_s"]
    state = ("ready" if data is not None else
             "building" if building else "failed")
    return {"ok": True, "state": state, "built_at": built_at,
            "took_s": took, "refresh_s": REFRESH_S,
            "next_at": (built_at + REFRESH_S) if built_at else None,
            "building": building, "error": error,
            "rungs": list(RUNGS),
            "windows_order": [k for k, _d, _u in WINDOWS],
            "tiers": [{"tier": k, "label": w} for k, w, _lo, _hi in SIZE_TIERS],
            "why_words": WHY, "pending_states": list(PENDING_STATES),
            **(data or {})}


def reset_for_tests() -> None:
    th = _STATE.get("thread")
    if th is not None and th.is_alive():
        th.join(30)
    with _LOCK:
        _STATE.update(data=None, built_at=None, took_s=None, error=None,
                      failed_at=0.0, building=False, thread=None, builds=0)
