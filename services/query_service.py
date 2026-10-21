"""Read-only questions the dashboard and Telegram both ask.

Everything here is a query against the durable store plus a little arithmetic.
No fetching, no side effects, and nothing that can change what the bot does --
which is what makes it safe to expose to a browser behind an admin check.

The recurring rule: **a small sample is labelled as one.** Signal performance
over four alerts is not a statistic, and a dashboard that prints "Dormant+Whale
+340%" over three data points is worse than one that prints nothing, because a
number on a screen reads as a finding. `MEANINGFUL_SAMPLE` gates every rate,
and the count travels beside it.
"""
from __future__ import annotations
from audit.redact import redact

import time

try:
    from data import engine, usage
    from data import store as datastore
    from data.models import norm_address
except Exception:                                   # pragma: no cover
    engine = usage = datastore = None

    def norm_address(chain, address):               # pragma: no cover
        return address

# Below this many measured alerts, a performance figure is reported with
# `meaningful: False` and the caller is expected to say so. Chosen small enough
# to be reachable and large enough that one lucky call cannot set the tone.
MEANINGFUL_SAMPLE = 10

HORIZONS = ("5m", "15m", "30m", "1h", "6h", "24h")

#: A `discovery_runs` row that is a holder scan, not a top-traders walk
#: (`top_traders.RUN_SOURCE`): what every "scans" reader here counts.
_NOT_WALK = "COALESCE(source,'DASHBOARD')<>'TOPTRADERS'"


def _ready() -> bool:
    return bool(engine and datastore and datastore.ready())


def _safe(default):
    """A dashboard page degrades; it does not 500.

    Every function here is a read, and a read that fails should produce a panel
    saying so rather than an error page. The gap this closes was real: a
    connected-but-unmigrated store answered `ready()` truthfully and then raised
    "no such table" from inside a query, which reached the browser as a 500 --
    an admin surface that breaks hardest exactly when something is already
    wrong with the store it exists to show you.
    """
    def wrap(fn):
        import functools

        @functools.wraps(fn)
        def inner(*a, **kw):
            try:
                return fn(*a, **kw)
            except Exception as e:
                print(f"[query.{fn.__name__}]", type(e).__name__, redact(e)[:120])
                out = dict(default)
                out["reason"] = f"{type(e).__name__}: {redact(e)[:120]}"
                return out
        return inner
    return wrap


@_safe({"ok": False})
def overview(hours: int = 24, fields=None) -> dict:
    """The dashboard's front page.

    `fields` is passed through to `repo.overview` and also decides whether
    the three reads below are made at all. The Command Centre polls this
    every thirty seconds and renders five of the dozen numbers in it; the
    rest included a full COUNT over `trades`, the largest table in the
    store, three times a minute for a figure nothing displayed.

    Naming nothing still returns everything, so /overview is unchanged.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from data import repo
    base = repo.overview(hours=hours, fields=fields)
    want = None if fields is None else set(fields)
    if want is None or "watches" in want:
        from . import watch_service
        base["watches"] = watch_service.counts()
    if want is None or "api" in want:
        base["api"] = usage.summary(hours=hours)["sources"]
    if want is None or "alerts_by_type" in want:
        base["alerts_by_type"] = engine.query(
            "SELECT alert_type, COUNT(*) AS n FROM alerts WHERE triggered_at>=? "
            "GROUP BY alert_type ORDER BY n DESC",
            (int(time.time()) - hours * 3600,))
    return {"ok": True, **base}


# ------------------------------------------------------------- alerts -----

@_safe({"ok": False, "alerts": []})
def alerts(limit: int = 50, chain: str | None = None,
           alert_type: str | None = None, token: str | None = None,
           days: int | None = None, since: int | None = None,
           until: int | None = None, outcome: str | None = None,
           horizon: str | None = None,
           offset: int = 0, hours: int | None = None,
           kind: str | None = None, scope: str = "wallet") -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    now = int(time.time())
    h = horizon if horizon in HORIZONS else None

    def clauses(*, no_kind: bool = False, no_time: bool = False,
                no_outcome: bool = False) -> tuple[list, list]:
        """The list's WHERE, piece by piece. ONE builder for the rows, the
        summary and the summary tiles (Track A, 2026-10-14: every tile is a
        filter), so a tile counts exactly what pressing it would list."""
        where, args = ["1=1"], []
        if chain:
            # The chain the row is SHOWN under (`_shown_chain_where`): an
            # 0x alert the repair could not place is listed under the EVM
            # default, so filtering by Solana must not bring it back.
            cond, cargs = _shown_chain_where("alerts", chain)
            where.append(cond)
            args.extend(cargs)
        if alert_type:
            where.append("alert_type=?")
            args.append(alert_type)
        # Part 18's TYPE filter. DORMANT means "an alert with a dormant
        # buyer", which includes DORMANT + WHALE; the combinations are their
        # own exact types. Read off the per-category counts `record_alert`
        # derives from the labels, so the filter and the row cannot disagree.
        k = None if no_kind else kind
        if k:
            ksql, kargs = _kind_sql(k)
            where.append(ksql)
            args.extend(kargs)
        # WALLET ALERTS ONLY, unless asked otherwise. Deployment and
        # autonomous alerts share this table and have their own pages;
        # listing them here made the count on a page headed "Wallet Alerts"
        # a different number from the thing it names. `scope=all` is the
        # way to see everything.
        if (scope or "wallet") == "wallet" and not k:
            marks = ",".join("?" for _ in NON_WALLET_ALERT_TYPES)
            where.append(f"(alert_type IS NULL OR alert_type NOT IN ({marks}))")
            args.extend(NON_WALLET_ALERT_TYPES)
        if token:
            where.append("token=?")
            args.append(token.lower() if token.startswith("0x") else token)
        if not no_time:
            if days:
                where.append("triggered_at>=?")
                args.append(now - days * 86400)
            if hours:
                where.append("triggered_at>=?")
                args.append(now - int(hours) * 3600)
            if since:
                where.append("triggered_at>=?")
                args.append(int(since))
            if until:
                where.append("triggered_at<=?")
                args.append(int(until))
        # THE FILTER MEASURES WHAT THE COLUMN SHOWS.
        #
        # Asked for: "I need a filter on outcome 24H so I can see profitable
        # wallets in one go" -- and Positive already existed, which is why
        # this is a fix and not a feature. It filtered on `peak_roi_pct`, the
        # BEST the token ever reached, while the screen was showing the
        # outcome at the chosen horizon. On the reported page those
        # disagreed hard: rows reading -71.6% at 24h with a peak of -16.7%.
        # Picking "Positive" gave alerts that were once briefly up, not
        # alerts that were up when it mattered.
        #
        # With a horizon, the filter reads `alert_performance` for THAT
        # horizon. Without one it keeps the old meaning, so every other
        # caller of this function is unchanged.
        #
        # AND WITHOUT ONE IT READS THE SAME TABLE, at any horizon. It used to
        # fall back to `peak_roi_pct`, which is only written for a PRICE
        # reading -- so an alert measured by market cap alone was
        # "Unmeasured" here and carried an outcome in its own row.
        # `_measured_exists` is now the single definition the tile, this
        # filter and the column all answer to.
        if not no_outcome and outcome in ("positive", "negative", "unmeasured"):
            hit, hargs = _measured_exists(h)
            if outcome == "positive":
                where.append(f"EXISTS ({hit} AND p.pct_change>0)")
            elif outcome == "negative":
                where.append(f"EXISTS ({hit} AND p.pct_change<=0)")
            else:
                # UNMEASURED IS THE ABSENCE OF A READING, not a reading of
                # zero. A horizon that could not be read is not a flat one.
                where.append(f"NOT EXISTS ({hit})")
            args.extend(hargs)
        return where, args

    # The summary is about the same chain / type / token, before the time and
    # outcome filters narrow it -- otherwise picking POSITIVE would make
    # "Unmeasured" read zero, which is the filter talking, not the data.
    # The horizon travels WITH the summary, because the tiles are
    # clickable: pressing Positive filters on `alert_performance` at
    # the chosen horizon, and the tile counted `alerts.peak_roi_pct`
    # -- the best reading at ANY horizon. So the number on the tile
    # and the number of rows you got for pressing it were measuring
    # different things, and on a token whose 1h was flat and whose 24h
    # ran they disagreed hard.
    where, args = clauses(no_time=True, no_outcome=True)
    summary = _alert_summary(" AND ".join(where), tuple(args), horizon=h)
    # Track A's strip: the TYPES inside the window and outcome filter in
    # force, the OUTCOMES inside the window and type filter in force.
    tiles = _alert_tiles(clauses(no_kind=True), clauses(no_outcome=True), h)
    where, args = clauses()
    rows = engine.query(
        f"SELECT id, chain, token, symbol, alert_type, triggered_at, "
        f"trigger_price, trigger_mcap, trigger_liquidity, wallets_involved, "
        f"dormant_count, freshie_count, whale_count, smart_money_count, "
        f"ath_price, peak_roi_pct, max_drawdown_pct, chat_id, message_id "
        f"FROM alerts WHERE {' AND '.join(where)} "
        f"ORDER BY triggered_at DESC, id DESC LIMIT ? OFFSET ?",
        (*args, limit, max(0, int(offset))))
    # The same filter, counted: "1-80 of 4,210" is about the matching set,
    # and a pager that only knew the page could not offer Last.
    total = engine.scalar(
        f"SELECT COUNT(*) AS n FROM alerts WHERE {' AND '.join(where)}",
        tuple(args), default=None)
    from data import repo as _repo
    ids = [r["id"] for r in rows]
    perf = _performance_map(ids)
    # The alert-time scores. The Alerts page has always read `intel`, and this
    # route never sent it -- so its Signal column, "Scored" and "Median
    # signal" were blank for every alert that HAD a score. The token page's
    # route sent it; this one did not.
    intel_map = _intel_map(ids)
    lead = _lead_wallets(ids)
    names = _room_names_of(r.get("chat_id") for r in rows)
    from audit.chains import chain_for as _chain_for
    good = _roster_of({(r["chain"], (lead.get(r["id"]) or {}).get("wallet"))
                       for r in rows})
    for r in rows:
        r["performance"] = perf.get(r["id"], {})
        r["intel"] = intel_map.get(r["id"])
        r["lead_wallet"] = lead.get(r["id"])
        if r["lead_wallet"]:
            # The Good roster's word for the buyer, for the row's WHY line;
            # absent is "not on it", never "not good".
            r["lead_wallet"]["roster"] = good.get(
                (r["chain"], r["lead_wallet"].get("wallet")))
        r["delivery"] = alert_delivery(r, names)
        # Shown, never as Solana for an 0x token: a row the repair could not
        # place (still filed under Solana) is listed under the EVM default
        # and SAYS it was defaulted -- the same rule as the Tokens list
        # (the review: the feed still printed such a row as "solana"). The
        # lookups above used the chain the row is filed under.
        shown = _chain_for(r.get("token"), r.get("chain"))
        r["chain_guessed"] = shown != r.get("chain")
        r["chain"] = shown
    return {"ok": True, "alerts": rows, "total": total, "limit": limit,
            "offset": offset, "summary": summary, "tiles": tiles,
            # WHICH HORIZONS ARE REALLY MEASURED. The page offers six and
            # `repo.perf_horizons()` schedules two -- a deliberate cut made
            # when every alert was costing six passive market reads -- so
            # four of the six tabs, and every outcome filter under them,
            # could only ever return nothing. `services.md`: a checkbox
            # that cannot fire must not exist. Reported rather than
            # removed, because the set is a budget decision that can
            # change and a hard-coded copy here would drift from it.
            "horizons": list(HORIZONS),
            "scheduled_horizons": [h for h, _ in _repo.perf_horizons()]}


ALERT_KIND_COUNT = {"dormant": "dormant_count", "fresh": "freshie_count",
                    "whale": "whale_count", "smart_money": "smart_money_count"}


#: The type filter's exact-type keys, beside `ALERT_KIND_COUNT`'s
#: counters: the page offers these when the store holds any.
ALERT_EXACT_KINDS = ("dormant_whale", "dormant_fresh")


def _kind_sql(kind: str) -> tuple[str, tuple]:
    """The type filter's clause: a category counter for a category, the
    exact type for a combination. The list and its tiles both read it."""
    if kind in ALERT_KIND_COUNT:
        return f"{ALERT_KIND_COUNT[kind]}>0", ()
    return "alert_type=?", (kind,)


def _alert_tiles(by_type: tuple, by_outcome: tuple,
                 horizon: str | None) -> dict | None:
    """Wallet Alerts' summary strip (Track A, 2026-10-14: "counts by kind /
    severity for the window ... each a filter"). `by_type` is the list's
    WHERE without the type filter, `by_outcome` without the outcome filter
    -- each tile counts the rows pressing it lists. Two reads. None when
    either failed: a strip of zeros would be a finding we did not make."""
    (tw, ta), (ow, oa) = by_type, by_outcome
    try:
        keys = list(ALERT_KIND_COUNT) + list(ALERT_EXACT_KINDS)
        cols, cargs = [], []
        for k in keys:
            ksql, kargs = _kind_sql(k)
            cols.append(f"SUM(CASE WHEN {ksql} THEN 1 ELSE 0 END) AS k_{k}")
            cargs.extend(kargs)
        trow = engine.one(
            f"SELECT COUNT(*) AS total, {', '.join(cols)} FROM alerts "
            f"WHERE {' AND '.join(tw)}", (*cargs, *ta))
        hit, hargs = _measured_exists(horizon)
        orow = engine.one(
            f"SELECT COUNT(*) AS total, "
            f"SUM(CASE WHEN EXISTS ({hit} AND p.pct_change>0) THEN 1 ELSE 0 END) AS positive, "
            f"SUM(CASE WHEN EXISTS ({hit} AND p.pct_change<=0) THEN 1 ELSE 0 END) AS negative, "
            f"SUM(CASE WHEN NOT EXISTS ({hit}) THEN 1 ELSE 0 END) AS unmeasured "
            f"FROM alerts WHERE {' AND '.join(ow)}",
            (*hargs, *hargs, *hargs, *oa))
    except Exception:                                        # noqa: BLE001
        return None
    if trow is None or orow is None:
        return None
    return {"types": {k: int(trow.get(f"k_{k}") or 0) for k in keys},
            "types_total": int(trow.get("total") or 0),
            "outcomes": {o: int(orow.get(o) or 0)
                         for o in ("positive", "negative", "unmeasured")},
            "outcomes_total": int(orow.get("total") or 0),
            "horizon": horizon}


def _room_names_of(chat_ids) -> dict:
    """{chat_id: room name}, the words Tracked Alerts uses. Unnamed (an
    empty map) when the rooms cannot be read -- never a wrong name."""
    want = {c for c in chat_ids if c is not None}
    if not want:
        return {}
    try:
        from services import tracked_feed
        return tracked_feed.room_names(want)
    except Exception:                                        # noqa: BLE001
        return {}


def _roster_of(pairs) -> dict:
    """{(chain, wallet): roster word} -- `tracked_feed.roster_words`, so
    every event page says "good wallet" from the one table."""
    try:
        from services import tracked_feed
        return tracked_feed.roster_words(pairs)
    except Exception:                                        # noqa: BLE001
        return {}


def alert_delivery(row: dict, names: dict | None = None) -> dict:
    """Where a wallet alert went (Track A, 2026-10-14: every event says
    "sent to which room / not sent and why"). A wallet alert row IS a
    delivery: `data.record.watch_alert` stores it only after Telegram
    ACCEPTED the card (all three call sites in app.py check `sent.ok`), one
    row per room. So a row says its room; a refused card left no row, and
    that is said where the list is, never invented per row. A row with no
    room stored (written before rooms were) says so."""
    chat = row.get("chat_id")
    if chat is None:
        return {"state": "unknown", "word": "Room not recorded",
                "tone": "muted", "room_label": None,
                "reason": "this alert was stored without its room",
                "message_id": None}
    try:
        label = (names or {}).get(int(chat))
    except (TypeError, ValueError):
        label = None
    return {"state": "sent", "word": "Sent", "tone": "ok",
            "room_label": label, "reason": None,
            "message_id": row.get("message_id")}


def alert_deliveries(ids) -> dict:
    """{alert id: `alert_delivery`} for alerts named elsewhere (Alpha's
    sightings carry an `alert_id`). THE ONE READING: Alpha used to decide
    it itself and called an alert stored without its room "Sent" while
    Wallet Alerts and the alert's page said "Room not recorded" (the Track A
    review). Two more facts are said apart, never as a room: an alert whose
    own row is no longer stored (alert rows are pruned, sightings are not),
    and a read that failed -- a failed lookup is not a finding."""
    want = sorted({int(i) for i in ids if i})
    if not want:
        return {}
    try:
        marks = ",".join("?" for _ in want)
        got = {int(a["id"]): a for a in engine.query(
            f"SELECT id, chat_id, message_id FROM alerts WHERE id IN ({marks})",
            tuple(want)) or []}
    except Exception:                                        # noqa: BLE001
        return {i: {"state": "unknown", "word": "Room not read", "tone": "muted",
                    "room_label": None, "message_id": None,
                    "reason": "the alert's room could not be read just now"}
                for i in want}
    names = _room_names_of(a.get("chat_id") for a in got.values())
    return {i: (alert_delivery(got[i], names) if i in got else
                {"state": "unknown", "word": "Room not recorded",
                 "tone": "muted", "room_label": None, "message_id": None,
                 "reason": "the alert's own record is no longer stored"})
            for i in want}

#: `alerts` is the ONE alert ledger, and more than the wallet watcher has
#: written to it: the autonomous engine (alert_type "autonomous") and the
#: deployment pipeline (alert_type "deployment"), both since retired.
#:
#: The page titled "Wallet Alerts" listed and counted all of them, under a
#: hint reading "every wallet alert", while saying in its own subtitle that
#: the others live elsewhere. BOTH names STAY in this list after their
#: subsystems' retirement: the rows they wrote are still in `alerts`, and
#: dropping a name would silently fold them back into the wallet count.
NON_WALLET_ALERT_TYPES = ("deployment", "autonomous")


def _measured_exists(horizon: str | None) -> tuple[str, tuple]:
    """The ONE definition of "this alert was measured", and its binds.

    There were two on the Alerts page and they disagreed about a real
    class of alert. The tiles counted `alerts.peak_roi_pct`, which
    `repo._update_extremes` writes ONLY when a price reading came back
    (`if price_usd is not None`). The Outcome column on each row reads
    `alert_performance.status`, which `record_performance` sets to 'ok'
    when price OR market cap was readable -- and `pct_change` falls back
    to market cap for exactly that case. So an alert measured by market
    cap alone showed an outcome in its row and counted as UNMEASURED on
    the tile above it, and clicking the tile returned a different set
    from the number on it.

    This is the column's definition, expressed once: a measured reading
    with a usable change, at the chosen horizon or at any of them. The
    tile, its link and the row now answer the same question.

    `peak_roi_pct` is untouched and still means what it says -- the best
    PRICE reading taken -- and is still what the Peak column shows.
    """
    from data import repo
    sql = (f"SELECT 1 FROM alert_performance p WHERE p.alert_id=alerts.id "
           f"AND {repo.measured_sql('p')} AND p.pct_change IS NOT NULL")
    if horizon:
        return sql + " AND p.horizon=?", (horizon,)
    return sql, ()


def _alert_summary(where: str, args: tuple,
                   horizon: str | None = None) -> dict | None:
    """Total / today / measured / positive / unmeasured, in one read.

    COUNTED THE SAME WAY THE TILE'S OWN LINK FILTERS. The tiles are
    clickable and the filter behind them reads `alert_performance` at
    one horizon with `repo.measured_sql`; this counted
    `alerts.peak_roi_pct`, which is the best reading at ANY horizon.
    So "Positive 7" could open a list of two, and nothing on the page
    explained the difference because there was nothing wrong with
    either number on its own.

    With no horizon chosen the peak is the right answer and is still
    what is used -- that is what the unfiltered page means by measured.
    """
    try:
        hit, hargs = _measured_exists(horizon)
        row = engine.one(
            f"SELECT COUNT(*) AS total, "
            f"SUM(CASE WHEN triggered_at>=? THEN 1 ELSE 0 END) AS today, "
            f"SUM(CASE WHEN EXISTS ({hit}) THEN 1 ELSE 0 END) AS measured, "
            f"SUM(CASE WHEN EXISTS ({hit} AND p.pct_change>0) "
            f"THEN 1 ELSE 0 END) AS positive "
            f"FROM alerts WHERE {where}",
            (int(time.time()) - 86400, *hargs, *hargs, *args)) or {}
    except Exception:                                        # noqa: BLE001
        return None
    total = row.get("total")
    measured = row.get("measured") or 0
    return {"total": total, "today": row.get("today") or 0,
            "measured": measured, "positive": row.get("positive") or 0,
            "unmeasured": (total - measured) if total is not None else None}


@_safe({"ok": False, "types": []})
def alert_types() -> dict:
    """The alert types that actually exist in the store, with counts.

    Part 23 lists DCA, BUY, SELL and CLUSTER as types. The wallet-alert
    pipeline does not write those -- offering them as filters would be a
    control that can only ever return nothing -- so the page offers what the
    table holds and says so.
    """
    if not _ready():
        return {"ok": False, "types": [], "kinds": {}}
    # THE CATEGORY COUNTS TOO, because that is what the category filters
    # actually test. `kind=smart_money` filters on `smart_money_count > 0`
    # -- a per-category counter `record_alert` derives from the labels --
    # while the page gated the option on an alert_type literally NAMED
    # "smart_money". Those are different questions: a dormant-whale alert
    # can carry a smart-money wallet without being typed as one, so the
    # option hid itself on exactly the store where it had rows to show.
    kinds = {}
    for key, col in ALERT_KIND_COUNT.items():
        kinds[key] = engine.scalar(
            f"SELECT COUNT(*) AS n FROM alerts WHERE {col} > 0",
            default=0) or 0
    # The two-label combinations the page offers, counted the same way the
    # filter reads them rather than by their type name.
    kinds["dormant_fresh"] = engine.scalar(
        "SELECT COUNT(*) AS n FROM alerts WHERE dormant_count > 0 "
        "AND freshie_count > 0", default=0) or 0
    kinds["dormant_whale"] = engine.scalar(
        "SELECT COUNT(*) AS n FROM alerts WHERE dormant_count > 0 "
        "AND whale_count > 0", default=0) or 0
    return {"ok": True, "kinds": kinds, "types": engine.query(
        "SELECT alert_type AS type, COUNT(*) AS n FROM alerts "
        "GROUP BY alert_type ORDER BY n DESC") or []}


def _lead_wallets(alert_ids: list[int]) -> dict[int, dict]:
    """The largest buyer named on each alert, in one query. Part 24: a
    wallet alert without its wallet is half a row."""
    if not alert_ids:
        return {}
    marks = ",".join("?" for _ in alert_ids)
    out: dict[int, dict] = {}
    try:
        for w in engine.query(
                f"SELECT alert_id, wallet, buy_usd, labels FROM alert_wallets "
                f"WHERE alert_id IN ({marks})", tuple(alert_ids)) or []:
            best = out.get(w["alert_id"])
            if best is None or (w.get("buy_usd") or 0) > (best.get("buy_usd") or 0):
                out[w["alert_id"]] = {"wallet": w["wallet"],
                                      "buy_usd": w.get("buy_usd"),
                                      "labels": engine.decode(w.get("labels")) or []}
    except Exception:                                        # noqa: BLE001
        return {}
    return out


@_safe({"ok": False})
def alert_detail(alert_id: int) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    row = engine.one("SELECT * FROM alerts WHERE id=?", (alert_id,))
    if not row:
        # `not_found`: the read SUCCEEDED and there is no such alert -- a
        # finding, not a failure. Without the flag the page could only
        # print it as "Could not read the alert" with a Retry that can
        # never succeed (the adopt review, 2026-10-15, /admin/alerts/99999).
        return {"ok": False, "reason": "no such alert", "not_found": True}
    row["payload"] = engine.decode(row.get("payload"))
    row["wallets"] = engine.query(
        "SELECT wallet, labels, buy_usd, worth_usd, worth_kind FROM "
        "alert_wallets WHERE alert_id=?", (alert_id,))
    for w in row["wallets"]:
        w["labels"] = engine.decode(w.get("labels")) or []
    row["performance"] = engine.query(
        "SELECT horizon, due_ts, measured_at, price_usd, mcap_usd, pct_change,"
        " status FROM alert_performance WHERE alert_id=?", (alert_id,))
    row["delivery"] = alert_delivery(row, _room_names_of([row.get("chat_id")]))

    # The SAME alert-time snapshot the Telegram card was built from.
    #
    # §23: the dashboard and the card must not disagree. Recomputing the score
    # here would compute it from today's market data against an alert fired
    # last week, and the two surfaces would quietly diverge -- the dashboard
    # would be the one that looked authoritative and the one that was wrong.
    intel = engine.one("SELECT * FROM alert_intel WHERE alert_id=?", (alert_id,))
    if intel:
        for col in ("wallet_scores", "reasons", "inputs_used",
                    "inputs_missing", "aggregate"):
            intel[col] = engine.decode(intel.get(col))
    row["intel"] = intel
    # WHY THERE IS NO SNAPSHOT, truthfully, per alert kind. The page used
    # to print one reason for every absent snapshot -- "this alert fired
    # before the scoring layer shipped, or the snapshot could not be
    # written" -- and for two whole families that is simply false.
    # `data.record.watch_alert` is the ONLY writer of `alert_intel`, so a
    # deployment alert (from the retired pipeline) and an engine alert
    # (`app._autonomous_alert_sink`) have never had one and never will:
    # the wallet scorer has no wallet to score. Telling an operator the
    # snapshot "could not be written" about an alert that was never
    # scored sends them looking for a fault that does not exist.
    kind = str(row.get("alert_type") or "").lower()
    row["intel_expected"] = kind not in _NO_INTEL_KINDS
    if intel:
        row["intel_note"] = (
            "these are the values the scorer had when the alert fired, not "
            "today's — outcomes are measured separately and joined by alert id")
    elif not row["intel_expected"]:
        row["intel_note"] = _NO_INTEL_KINDS[kind]
    else:
        row["intel_note"] = (
            "no intelligence snapshot was stored for this alert — it fired "
            "before the scoring layer shipped, or the snapshot could not be "
            "written. The alert itself is unaffected")
    return {"ok": True, "alert": row}


#: Alert kinds that carry no wallet-intelligence snapshot BY DESIGN, with
#: the reason each one does not. `data.record.watch_alert` is the only
#: writer of `alert_intel` and it scores the WALLETS that tripped a watch;
#: these two families have no such wallet, so "the snapshot could not be
#: written" is a fault report about something that was never attempted.
_NO_INTEL_KINDS = {
    "deployment": ("a deployment alert is about a contract and its deployer, "
                   "not about wallets that bought — so there is no wallet "
                   "scoring snapshot to show. The pipeline that sent these "
                   "has been retired; the alert itself is unaffected"),
    "autonomous": ("an engine alert carried its investigation's own "
                   "reasoning rather than the watch scorer's, so there is "
                   "no wallet scoring snapshot to show. The engine that sent "
                   "these has been retired; the alert itself is unaffected"),
}


# -------------------------------------------------- signal performance ----

@_safe({"ok": False, "signals": []})
def signal_performance(horizon: str = "24h",
                       chain: str | None = None) -> dict:
    """How each signal type has actually done, with the sample size attached.

    The rates the brief asks for -- positive, 2x, 5x, 10x -- are computed from
    the measured rows only. An alert whose horizon was never read contributes
    nothing rather than a zero: averaging unmeasured calls in as flat
    understates a good signal and flatters a bad one by exactly the same
    amount, so it is not even a conservative error.
    """
    from data import repo
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    # `chain` for the same reason the series above takes one: the page has
    # a chain tab, and two panels on one page describing different chains
    # is the drift every other filter on this dashboard is careful about.
    ch_sql, ch_args = (" AND a.chain=?", (chain,)) if chain else ("", ())
    rows = engine.query(
        "SELECT a.alert_type AS kind, p.pct_change AS pct "
        "FROM alert_performance p JOIN alerts a ON a.id=p.alert_id "
        "WHERE p.horizon=? AND " + repo.measured_sql("p")
        + " AND p.pct_change IS NOT NULL" + ch_sql,
        (horizon, *ch_args))
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["kind"], []).append(float(r["pct"]))

    # `_rates` is shared with the token page and the performance matrix, so
    # three screens cannot disagree about what a 2x is over the same alerts.
    out = [{"signal": kind, **_rates(pcts)}
           for kind, pcts in sorted(groups.items())]
    return {"ok": True, "horizon": horizon, "chain": chain, "signals": out,
            "meaningful_sample": MEANINGFUL_SAMPLE,
            "note": "rates are over MEASURED alerts only; unreadable horizons "
                    "are excluded rather than counted as flat"}


# The orderings the Tokens page offers, named here rather than accepted from
# the query string. A sort key that reaches SQL from a URL is an injection
# waiting to happen, and an allowlist costs one dict.
def _shown_chain_sql(alias: str, col: str = "token") -> str:
    """The chain a token row is SHOWN and grouped under, as SQL.

    An 0x token is never listed as Solana. The old writers filed EVM tokens
    under "solana" (the owner, 2026-10-15: CUBE on the Tokens page twice,
    as Solana and as Base), and `data/chain_repair` re-files every one the
    store holds evidence for; one it could not place (no evidence, or two
    EVM chains) is shown under the labelled EVM default rather than as
    Solana, and grouped with that chain's row so it is not a second line.
    """
    from audit import chains as _c
    return (f"(CASE WHEN {alias}.chain='solana' AND {alias}.{col} >= '0x' "
            f"AND {alias}.{col} < '0y' AND LENGTH({alias}.{col})=42 "
            f"THEN '{_c.DEFAULT_EVM.key}' ELSE {alias}.chain END)")


def _shown_chain_where(alias: str, chain: str, col: str = "token") -> tuple:
    """`_shown_chain_sql(alias) = chain`, spelled so the (chain, token)
    index still serves it: the plain test, widened by the strays for the
    EVM default and narrowed by them for Solana."""
    from audit import chains as _c
    stray = (f"({alias}.chain='solana' AND {alias}.{col} >= '0x' AND "
             f"{alias}.{col} < '0y' AND LENGTH({alias}.{col})=42)")
    if chain == _c.DEFAULT_EVM.key:
        return f"({alias}.chain=? OR {stray})", [chain]
    if chain == _c.SOLANA.key:
        return f"({alias}.chain=? AND NOT {stray})", [chain]
    return f"{alias}.chain=?", [chain]


def _stray_sql(alias: str, col: str = "token") -> str:
    """1 for a row of an 0x token still filed under Solana, else 0."""
    return (f"(CASE WHEN {alias}.chain='solana' AND {alias}.{col} >= '0x' "
            f"AND {alias}.{col} < '0y' AND LENGTH({alias}.{col})=42 "
            f"THEN 1 ELSE 0 END)")


TOKEN_ORDERS = {
    "latest": "last_alert DESC",
    "oldest_activity": "last_alert ASC",
    "alerts": "alerts DESC",
    "fewest_alerts": "alerts ASC",
    "peak": "peak_roi DESC",
    "drawdown": "drawdown ASC",
    "first": "first_alert DESC",
    "symbol": "symbol ASC",
    "symbol_desc": "symbol DESC",
    "chain": "a.chain ASC",
    "holders": "holders DESC",
    "holders_asc": "holders ASC",
}

@_safe({"ok": False, "tokens": []})
def token_performance(limit: int = 50, chain: str | None = None,
                      alert_type: str | None = None, order_by: str = "latest",
                      min_alerts: int = 1, days: int | None = None,
                      q: str | None = None, offset: int = 0,
                      watch: str | None = None,
                      activity: str | None = None) -> dict:
    """Every watched contract, with what happened after its alerts.

    Filtered and sorted server side. A dashboard that fetches 2,000 rows and
    filters them in the browser is fast exactly until the table it reads is
    large, which is the point at which anyone would notice.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    CH = _shown_chain_sql("a")
    where, args = [], []
    if chain:
        cond, cargs = _shown_chain_where("a", chain)
        where.append(cond)
        args += cargs
    if alert_type:
        where.append("a.alert_type=?")
        args.append(alert_type)
    if days:
        where.append("a.triggered_at>=?")
        args.append(int(time.time()) - days * 86400)
    if q:
        text = q.strip()
        where.append("(a.token=? OR a.symbol=? OR a.symbol=?)")
        args += [text.lower() if text.startswith("0x") else text,
                 text, text.upper()]
    # Which tokens are being watched right now. Read once: it is both the
    # WATCHING filter and the badge on every row, and the registry is an
    # in-process dict, so this is free.
    # `live_by_chain` counts by KIND too (`watch_service.ALERTING` / ENGINE
    # / CANNOT_ALERT): the "Watching now" tile counted the engine's watches
    # -- which send no buyer alert -- as watching. None, never {}, when the
    # read fails: the tile then says unknown, not 0 (`_token_summary`).
    kind_of: dict = {}
    engine_error = None
    try:
        from . import watch_service
        # Both records: an engine-opened watch is a watch, and a WATCHING
        # filter that hides it is a filter that disagrees with the page
        # the token was opened from.
        every = watch_service.everything()
        live_rows = every["watches"]
        engine_error = every.get("engine_error")
        live = {w["mint"] for w in live_rows}
        live_by_chain = {}
        for w in live_rows:
            k = w.get("kind") or watch_service.ALERTING
            kind_of[w["mint"]] = k
            per = live_by_chain.setdefault(w.get("chain"), {})
            per[k] = per.get(k, 0) + 1
    except Exception:
        live, live_by_chain = set(), None
    if watch in ("watching", "unwatched"):
        if not live:
            if watch == "watching":
                where.append("1=0")
        else:
            marks = ",".join("?" for _ in live)
            where.append(f"a.token {'IN' if watch == 'watching' else 'NOT IN'} ({marks})")
            args += sorted(live)
    now_i = int(time.time())
    having, having_args = ["COUNT(*)>=?"], [min_alerts]
    # NEW: first alerted in the last day. ACTIVE: alerted in the last day. The
    # page's universe is every alerted token, which is what ALERTED means.
    if activity == "new":
        having.append("MIN(a.triggered_at)>=?")
        having_args.append(now_i - 86400)
    elif activity == "active":
        having.append("MAX(a.triggered_at)>=?")
        having_args.append(now_i - 86400)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    having_sql = " AND ".join(having)
    order = TOKEN_ORDERS.get(order_by, TOKEN_ORDERS["latest"]).replace(
        "a.chain", CH)
    rows = engine.query(
        f"SELECT {CH} AS chain, a.token, MAX(a.symbol) AS symbol, "
        f"COUNT(*) AS alerts, "
        # Whether any of the row's alerts sit under a chain that was
        # DEFAULTED for display (`_shown_chain_sql`), said rather than hidden.
        f"MAX({_stray_sql('a')}) AS chain_guessed, "
        # RECENT APART FROM HISTORICAL (the redesign override, 2026-10-15:
        # each row says its last alert AND how many in the last day). Over
        # the same grouping, so the row's 24h count can never disagree
        # with its total.
        f"SUM(CASE WHEN a.triggered_at>=? THEN 1 ELSE 0 END) AS alerts_24h, "
        f"MIN(a.triggered_at) AS first_alert, MAX(a.triggered_at) AS last_alert, "
        f"SUM(a.dormant_count) AS dormant, SUM(a.freshie_count) AS freshie, "
        f"SUM(a.whale_count) AS whale, MAX(a.peak_roi_pct) AS peak_roi, "
        f"MIN(a.max_drawdown_pct) AS drawdown, "
        # `MIN(trigger_mcap)` was returned as `first_mcap`: the LOWEST cap at
        # any alert, labelled as the cap at the first one. Nothing read it yet,
        # which is the only reason it had not misinformed anybody. Named for
        # what it is now.
        f"MAX(a.trigger_mcap) AS best_mcap, MIN(a.trigger_mcap) AS lowest_mcap, "
        # Holders from the token row, so a Holders sort orders the whole set
        # in the database rather than the hundred rows on screen.
        f"MAX(t.holder_count) AS holders "
        f"FROM alerts a LEFT JOIN tokens t ON t.chain=a.chain AND t.address=a.token "
        f"{clause} GROUP BY {CH}, a.token "
        f"HAVING {having_sql} ORDER BY {order}, {CH}, a.token LIMIT ? OFFSET ?",
        (now_i - 86400, *args, *having_args, limit, max(0, int(offset))))
    # The same grouping, counted, so the pager can say "of N" about the set.
    total = engine.scalar(
        f"SELECT COUNT(*) AS n FROM (SELECT {CH} AS chain, a.token FROM "
        f"alerts a {clause} GROUP BY {CH}, a.token HAVING {having_sql}) x",
        (*args, *having_args), default=None)

    for r in rows:
        # None when the watch read failed: "Not watching" would be a claim
        # made from our own failure.
        r["watching"] = None if live_by_chain is None else r["token"] in live
        # Which KIND of watch, so the row's pill can say an engine watch
        # sends no buyer alert (`watch_service.ENGINE`).
        r["watch_kind"] = kind_of.get(r["token"])
        r["chain_guessed"] = bool(r.get("chain_guessed"))

    # Part 21: the page is Token Intelligence, not an alert tally. Name, MC,
    # liquidity and volume from what is already STORED -- the newest snapshot
    # and the token row -- in two batched reads, never a call per row and
    # never a provider. A token with no reading keeps None, which the page
    # shows as not measured rather than as zero, and the reading's time
    # travels with it.
    try:
        from data import repo as _repo
        snaps = _repo.latest_snapshots([(r["chain"], r["token"]) for r in rows])
        names: dict = {}
        pairs = [(r["chain"], r["token"]) for r in rows]
        for i in range(0, len(pairs), 200):
            chunk = pairs[i:i + 200]
            marks = ",".join("(?,?)" for _ in chunk)
            flat: list = []
            for c, t in chunk:
                flat += [c, t]
            for t in engine.query(
                    f"SELECT chain, address, name, holder_count FROM tokens "
                    f"WHERE (chain, address) IN ({marks})", tuple(flat)) or []:
                names[(t["chain"], t["address"])] = t
    except Exception:                                        # noqa: BLE001
        snaps, names = {}, {}
    now = time.time()
    from services import market_state as _ms
    learned: list = []
    for r in rows:
        s = dict(snaps.get((r["chain"], r["token"])) or {})
        s.setdefault("source", "stored snapshot" if s else None)
        # The bot's own newer reading wins, as on the token page and the
        # watchboard -- one rule for "latest", so the three never disagree.
        cached = _cached_market(r["token"])
        measure = "mcap"
        # The 24h change rides ONLY a reading that carried one: the bot's own
        # cached index answer. A stored snapshot has no such column, so a
        # row read from one has no change -- None, which the page draws as a
        # dash with its why, never 0% (the redesign override's 24h column).
        change = None
        if cached and (cached.get("ts") or 0) >= (s.get("ts") or 0):
            change = cached.get("change24h")
            # FDV stands in only when no market cap was reported, and SAYS it
            # does: for a token with a locked or unminted supply the two can
            # differ by an order of magnitude, and the column is headed MC.
            if cached.get("mcap_usd") is None and cached.get("fdv_usd") is not None:
                measure = "fdv"
            s = {"ts": cached["ts"],
                 "mcap_usd": (cached.get("mcap_usd") if cached.get("mcap_usd") is not None
                              else cached.get("fdv_usd")),
                 "liquidity_usd": cached.get("liquidity_usd"),
                 "price_usd": cached.get("price_usd"),
                 "volume24h": cached.get("volume24h"),
                 "source": cached.get("source")}
        t = names.get((r["chain"], r["token"])) or {}
        # The name the token row stored; failing that, the name the bot's own
        # market reading carried (never invented). A name learned that way is
        # written back once, so the next page does not depend on the cache.
        r["name"] = t.get("name")
        r["name_source"] = "token record" if r["name"] else None
        if not r["name"] and cached and cached.get("name"):
            r["name"], r["name_source"] = cached["name"], cached.get("source")
            # Never written back under a DEFAULTED chain: a token row there
            # would read, later, as evidence of a chain nobody read.
            if not r["chain_guessed"]:
                learned.append((r["chain"], r["token"], cached["name"],
                                cached.get("symbol")))
        # Holders as the token row stored them; None when never read, which
        # the page shows as not measured rather than as zero holders.
        r["holder_count"] = t.get("holder_count")
        r["mcap_usd"] = s.get("mcap_usd")
        r["mcap_measure"] = measure if s.get("mcap_usd") is not None else None
        r["liquidity_usd"] = s.get("liquidity_usd")
        r["volume24h"] = s.get("volume24h")
        # From the SAME reading as the cap and liquidity beside it, and its
        # age (`market_ts`) is theirs.
        r["price_usd"] = s.get("price_usd")
        r["change24h"] = change
        r["market_ts"] = s.get("ts")
        # ONE state for every market surface (services/market_state): a
        # young reading with no price, cap or liquidity is not LIVE.
        st = _ms.describe(s if s.get("ts") else None, now=now,
                          live_seconds=MARKET_LIVE_SECONDS,
                          core=("mcap_usd", "liquidity_usd"))
        r["market_state"] = st
        r["market_freshness"] = _ms.legacy(st["state"])
        r["last_activity"] = max([x for x in (r.get("last_alert"), s.get("ts"))
                                  if x], default=None)
    if learned:
        try:
            from data import repo as _repo
            for c, a, nm, sym in learned[:50]:
                _repo.upsert_token(c, a, name=nm,
                                   **({"symbol": sym} if sym else {}))
        except Exception:                                    # noqa: BLE001
            pass
    _token_extras(rows)
    return {"ok": True, "tokens": rows, "orders": sorted(TOKEN_ORDERS),
            "total": total, "limit": limit, "offset": offset,
            "summary": _token_summary(chain, live_by_chain, now_i,
                                      engine_error=engine_error)}


def _token_summary(chain: str | None, live_by_chain: dict | None, now: int,
                   engine_error: str | None = None) -> dict:
    """Part 16's four numbers, for the chain in view and nothing else.

    Each is one indexed read. None -- never 0 -- when a read fails, so a
    broken count cannot pass for a quiet day.

    `watching` is the ALERTING watches (`watch_service.ALERTING`); the
    engine's, which measure outcomes and send no buyer alert, are
    `watching_engine`, and seats on chains nothing sweeps are
    `watching_cannot_alert` -- each counted apart, never summed into one
    "watching". The watch read failing is None for all three (it was 0).
    """
    from . import watch_service as _ws

    def kind(k):
        if live_by_chain is None:
            return None
        per = ([live_by_chain.get(chain) or {}] if chain
               else list(live_by_chain.values()))
        return sum(p.get(k, 0) for p in per)
    CH = _shown_chain_sql("alerts")
    if chain:
        cond, args = _shown_chain_where("alerts", chain)
        cond = "WHERE " + cond
    else:
        cond, args = "", []
    day = now - 86400
    and_ = "AND" if cond else "WHERE"
    return {
        "total": engine.scalar(
            f"SELECT COUNT(*) AS n FROM (SELECT {CH} AS c, token FROM alerts "
            f"{cond} GROUP BY {CH}, token) x", tuple(args), default=None),
        "active_24h": engine.scalar(
            f"SELECT COUNT(*) AS n FROM (SELECT {CH} AS c, token FROM alerts "
            f"{cond} {and_} triggered_at>=? GROUP BY {CH}, token) x",
            (*args, day), default=None),
        "watching": kind(_ws.ALERTING),
        "watching_engine": None if engine_error else kind(_ws.ENGINE),
        "watching_cannot_alert": kind(_ws.CANNOT_ALERT),
        "engine_note": _ws.ENGINE_NOTE,
        "alerts_24h": engine.scalar(
            f"SELECT COUNT(*) AS n FROM alerts {cond} {and_} triggered_at>=?",
            (*args, day), default=None),
    }


def _token_extras(rows: list) -> None:
    """Best stored signal and wallet count per token.

    Part 16's optional columns. Two batched reads for the page, never one
    per row and never a provider. The deployer and launchpad columns went
    with the deployment pipeline: a column whose only source is a dropped
    table is a column that can only ever say NOT MEASURED.
    """
    if not rows:
        return
    # A row shown under the EVM default with alerts still filed under Solana
    # (`chain_guessed`) is read where its rows ARE as well, grouped under the
    # chain it is shown as -- read under the shown chain alone, its best
    # signal and wallet count were blank (the review).
    ach, wch = _shown_chain_sql("a"), _shown_chain_sql("w")
    sig: dict = {}
    seen: dict = {}
    # A row's pairs stay in ONE chunk, so a distinct-wallet count is never
    # split across two reads.
    for i in range(0, len(rows), 100):
        chunk = [p for r in rows[i:i + 100] for p in (
            [(r["chain"], r["token"])]
            + ([("solana", r["token"])] if r.get("chain_guessed") else []))]
        marks = ",".join("(?,?)" for _ in chunk)
        flat: list = [x for p in chunk for x in p]
        try:
            for d in engine.query(
                    f"SELECT {ach} AS chain, a.token, "
                    f"MAX(i.signal_score) AS best "
                    f"FROM alerts a JOIN alert_intel i ON i.alert_id=a.id "
                    f"WHERE (a.chain, a.token) IN ({marks}) "
                    f"GROUP BY {ach}, a.token", tuple(flat)) or []:
                k = (d["chain"], d["token"])
                if d.get("best") is not None:
                    sig[k] = max(sig.get(k) or d["best"], d["best"])
            for d in engine.query(
                    f"SELECT {wch} AS chain, w.token, "
                    f"COUNT(DISTINCT w.wallet) AS n "
                    f"FROM wallet_observations w "
                    f"WHERE (w.chain, w.token) IN ({marks}) "
                    f"GROUP BY {wch}, w.token", tuple(flat)) or []:
                seen[(d["chain"], d["token"])] = d.get("n")
        except Exception:                                    # noqa: BLE001
            continue
    for r in rows:
        k = (r["chain"], r["token"])
        r["best_signal"] = sig.get(k)
        r["wallet_count"] = seen.get(k)


# ------------------------------------------------------- users / scans ----

@_safe({"ok": False, "users": []})
def users(limit: int = 100, days: int = 30) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    return {"ok": True, "users": engine.query(
        "SELECT telegram_id, username, first_seen, last_seen, command_count "
        "FROM users WHERE last_seen>=? ORDER BY last_seen DESC LIMIT ?",
        (cutoff, limit)),
        # THE COUNT, apart from the capped list. The Users page drew
        # `users.length` as "N active", so past `limit` it printed the cap
        # as the total -- a floor as a total (the 2026-10-14 UX brief's
        # review, L3). None when the count fails: no figure, never 0.
        "total": engine.scalar(
            "SELECT COUNT(*) AS n FROM users WHERE last_seen>=?", (cutoff,)),
        "limit": limit}


@_safe({"ok": False, "recent": [], "frequency": []})
def commands(limit: int = 100, days: int = 7) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    return {"ok": True,
            "recent": engine.query(
                "SELECT telegram_id, command, chain, entity, ok, duration_ms, ts "
                "FROM commands WHERE ts>=? ORDER BY ts DESC LIMIT ?",
                (cutoff, limit)),
            "frequency": engine.query(
                "SELECT command, COUNT(*) AS n, "
                "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failures, "
                "AVG(duration_ms) AS avg_ms FROM commands WHERE ts>=? "
                "GROUP BY command ORDER BY n DESC", (cutoff,))}


@_safe({"ok": False, "scans": []})
def scans(limit: int = 50, days: int = 30, chain: str | None = None,
          telegram_id: int | None = None, ok: bool | None = None,
          source: str | None = None, offset: int = 0,
          order: str = "asc") -> dict:
    """Scan History, from the ONE ledger (discovery_runs).

    Every /scan (Telegram) and every dashboard run writes there; the legacy
    `scans` table had no writer at all. Failed runs are included, and the
    row carries what the scan-to-scan diff said when there was one.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from services import wallet_discovery as _wd
    page = _wd.runs_page(
        chain=chain or None, source=source or None, telegram_id=telegram_id,
        status=(None if ok is None else (_wd.DONE if ok else _wd.FAILED)),
        since=int(time.time()) - days * 86400, limit=limit, offset=offset,
        # #1, #2, #3 unless asked otherwise (hardening brief, Part 17): it
        # was newest first, which the brief asked to reverse.
        order="desc" if order == "desc" else "asc")
    # EACH OUTCOME IN ITS ONE SENTENCE (the Track D review, D7): the Status
    # column printed the raw exception, cut at 28 characters ("HeliusError:
    # Helius 429 afte..."). The row says its outcome's word; the sentence
    # rides beside it, and the raw text stays on the run's own page, folded.
    from services import scan_outcome as _SO
    from audit import chains as _chains
    # A FAILED 0x scan's chain was never read (no result) -- before
    # 2026-10-15 it was the Base default, and one with no stored evidence
    # at the time still is. Listed under the one EVM chain the store's READ
    # evidence names now (one batched read for the page, the repair's own
    # evidence), so ASTEROID's scans read under Ethereum, not split across
    # Base and Ethereum (the review). The run keeps where it is filed,
    # said as `stored_chain`.
    failed_evm = sorted({str(r.get("token")).lower() for r in page["rows"]
                         if r.get("status") == _wd.FAILED
                         and _chains.family(r.get("token")) == "evm"})
    read_on: dict = {}
    if failed_evm:
        try:
            from data import chain_repair as _cr
            read_on = _cr._evidence(None, failed_evm, _cr.TOKEN_EVIDENCE)
        except Exception:                                    # noqa: BLE001
            read_on = {}
    for r in page["rows"]:
        # An 0x token's scan is never listed as Solana (`chain_for`), so one
        # token's scans read under one chain.
        filed = r.get("chain")
        ev = read_on.get(str(r.get("token")).lower()) or set()
        r["chain"] = _chains.chain_for(
            r.get("token"), *(sorted(ev) if len(ev) == 1 else ()), filed)
        if r["chain"] != filed:
            r["stored_chain"] = filed
        oc = r.get("outcome")
        if isinstance(oc, dict) and oc.get("code") not in (None, _SO.COMPLETE):
            r["outcome"] = _SO.with_sentence(oc)
    return {"ok": True, "scans": page["rows"], "total": page["total"],
            "limit": limit, "offset": offset, "days": days,
            "order": page.get("order", "asc")}


# ------------------------------------------------------------- wallets ----

@_safe({"ok": False, "wallets": []})
def wallets(limit: int = 50, chain: str | None = None,
            order_by: str = "worth") -> dict:
    """Wallets with intelligence attached, for the dashboard list."""
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    order = {"worth": "w.worth_usd DESC", "recent": "w.last_seen DESC",
             "trades": "trade_count DESC"}.get(order_by, "w.worth_usd DESC")
    where, args = [], []
    if chain:
        where.append("w.chain=?")
        args.append(chain)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    rows = engine.query(
        f"SELECT w.chain, w.address, w.worth_usd, w.worth_kind, w.tx_count, "
        f"w.first_tx_ts, w.last_seen, "
        f"(SELECT COUNT(*) FROM trades t WHERE t.chain=w.chain AND "
        f" t.wallet=w.address) AS trade_count, "
        f"p.quality, p.computed_at, p.profile "
        f"FROM wallets w LEFT JOIN wallet_profiles p "
        f"  ON p.chain=w.chain AND p.wallet=w.address "
        f"{clause} ORDER BY {order} LIMIT ?", (*args, limit))
    # The profile document comes from the join above, not from a query per row.
    #
    # This was one `engine.one` per wallet against the SAME table the statement
    # was already LEFT JOINing for `p.quality` -- so the row was fetched twice
    # and the second fetch was the only one that read `profile`. Measured
    # 2026-09-09: reads scaled exactly with the page, 11 for 10 wallets, 51 for
    # 50, while /intel/wallets stayed flat at 2 for the same data. Free to fix,
    # because the join was already paid for.
    for r in rows:
        doc = engine.decode(r.pop("profile", None))
        r["scores"] = (doc or {}).get("scores") if doc else None
    return {"ok": True, "wallets": rows}


@_safe({"ok": False})
def database_stats() -> dict:
    """Row counts, growth and span, for /admin/database.

    Row counts alone answer "how big" and nothing else. Growth answers "is it
    still being written to", which is the question an operator actually has --
    a table frozen at 400 rows since Tuesday is a broken writer, and a count
    cannot show that.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from data import schema
    day = int(time.time()) - 86400
    # Every row count in ONE statement rather than one round trip per table.
    #
    # Measured 2026-09-09: this page cost 76 round trips, 48 of them a bare
    # COUNT(*) per table. On SQLite that is a couple of milliseconds and looks
    # free; on Postgres each COUNT is a sequential scan AND a network round
    # trip, so the page gets slower exactly as the database it is describing
    # gets bigger -- which is when an operator is most likely to open it.
    #
    # Table names come from `schema.TABLES`, which this module defines, so they
    # are not user input; they are still validated against that dict before
    # being interpolated, because an identifier reaching SQL by string is worth
    # one cheap assertion whatever its provenance.
    counts, growth = {}, {}
    safe_names = [n for n in schema.TABLES if n.replace("_", "").isalnum()]
    try:
        union = " UNION ALL ".join(
            f"SELECT '{n}' AS t, COUNT(*) AS n FROM {n}" for n in safe_names)
        for row in engine.query(union) or []:
            counts[row["t"]] = row["n"]
    except Exception:
        # One unreadable table must not lose the other 47, so fall back to the
        # per-table loop and let each fail on its own.
        for name in safe_names:
            try:
                counts[name] = engine.scalar(
                    f"SELECT COUNT(*) AS n FROM {name}", default=0)
            except Exception:
                counts[name] = None
    for name in schema.TABLES:
        # None, not 0. A table that could not be counted is not empty.
        counts.setdefault(name, None)

    # Only tables with a timestamp can report growth, and they are named rather
    # than guessed: a column called `ts` on one table and `triggered_at` on
    # another is exactly the sort of thing a loop over table names gets wrong.
    STAMPED = {"alerts": "triggered_at", "trades": "ts",
               "commands": "ts", "watch_events": "ts", "api_usage": "ts",
               "token_transfers": "ts", "user_activity": "ts",
               "watch_targets": "started_ts", "prices": "ts",
               "position_snapshots": "ts", "funding_edges": "ts",
               "token_performance_snapshots": "ts"}
    # Growth and span together, one scan per table, one round trip for all of
    # them. It was two statements per table -- a COUNT with a WHERE and a
    # separate MIN/MAX -- which is 28 round trips over the same 14 tables, and
    # both facts come out of the same pass with a conditional SUM.
    span = {}
    try:
        parts, args = [], []
        for name, col in STAMPED.items():
            parts.append(
                f"SELECT '{name}' AS t, "
                f"SUM(CASE WHEN {col}>=? THEN 1 ELSE 0 END) AS grew, "
                f"MIN({col}) AS oldest, MAX({col}) AS newest FROM {name}")
            args.append(day)
        for row in engine.query(" UNION ALL ".join(parts), tuple(args)) or []:
            growth[row["t"]] = row["grew"] or 0
            if row.get("newest"):
                span[row["t"]] = {"oldest": row["oldest"],
                                  "newest": row["newest"]}
    except Exception:
        # Same reasoning as the counts above: one unreadable table must not
        # cost the other thirteen their growth figure.
        for name, col in STAMPED.items():
            try:
                growth[name] = engine.scalar(
                    f"SELECT COUNT(*) AS n FROM {name} WHERE {col}>=?", (day,),
                    default=0)
                row = engine.one(f"SELECT MIN({col}) AS oldest, MAX({col}) AS "
                                 f"newest FROM {name}")
                if row and row.get("newest"):
                    span[name] = {"oldest": row["oldest"],
                                  "newest": row["newest"]}
            except Exception:
                growth[name] = None
    # WHICH TABLES THE GROWTH FIGURE COVERS. The page summed `growth_24h`
    # and labelled it "Written today", over a map of fourteen names out of
    # the schema's forty-odd -- so a figure that describes a seventh of
    # the database read as the whole of it, while the TABLE below
    # correctly showed the rest as a dash. The number is right; it just
    # never said what it was counting.
    readable = sum(1 for v in growth.values() if v is not None)
    # THE VOLUME, from the storage audit's cache: the same reading /health
    # takes, so the Database page shows the disk without a second clock or
    # a COUNT/GROUP BY of its own per poll.
    try:
        from data import store as _store
        storage = _store.storage_report()
    except Exception as e:                                   # noqa: BLE001
        storage = {"error": type(e).__name__}
    return {"ok": True, "backend": engine.backend(), "tables": counts,
            "storage": storage,
            "growth_24h": growth, "span": span,
            "growth_tables": readable,
            "growth_tables_total": len(schema.TABLES),
            "growth_note": (f"counted over the {readable} tables that carry a "
                            f"timestamp, of {len(schema.TABLES)} in the "
                            f"schema. The rest cannot report growth and show "
                            f"a dash rather than a zero"),
            "total_rows": sum(v for v in counts.values() if v is not None),
            "schema_version": schema.current_version()}


# ------------------------------------------------------ shared arithmetic --

def _rates(pcts: list[float]) -> dict:
    """Positive / 2x / 5x / 10x and the extremes, over measured values only.

    One function rather than one per caller. The token page, the signals table
    and the performance matrix all print these numbers, and three copies of the
    "is 100% a 2x" arithmetic is three chances for two screens to disagree
    about the same alerts -- the drift CLAUDE.md records twice.
    """
    pcts = sorted(pcts)
    n = len(pcts)
    if not n:
        return {"samples": 0, "meaningful": False}
    return {
        "samples": n,
        "meaningful": n >= MEANINGFUL_SAMPLE,
        "median_roi": round(pcts[n // 2], 1),
        "avg_roi": round(sum(pcts) / n, 1),
        "positive_rate": round(100 * sum(1 for p in pcts if p > 0) / n, 1),
        "x2_rate": round(100 * sum(1 for p in pcts if p >= 100) / n, 1),
        "x5_rate": round(100 * sum(1 for p in pcts if p >= 400) / n, 1),
        "x10_rate": round(100 * sum(1 for p in pcts if p >= 900) / n, 1),
        "best": round(max(pcts), 1),
        "worst": round(min(pcts), 1),
    }


def _performance_map(alert_ids: list[int]) -> dict[int, dict]:
    """Every horizon for a page of alerts, in ONE query.

    `_performance_for` per row was an N+1: sixty alerts on the Alerts page was
    sixty-one round trips, and the token page would have added forty more. The
    shape it returns is identical, so callers did not change.
    """
    out: dict[int, dict] = {i: {h: None for h in HORIZONS} for i in alert_ids}
    if not alert_ids:
        return out
    marks = ",".join("?" for _ in alert_ids)
    for r in engine.query(
            f"SELECT alert_id, horizon, status, pct_change FROM "
            f"alert_performance WHERE alert_id IN ({marks})",
            tuple(alert_ids)):
        # A horizon that could not be read stays None rather than becoming 0.
        # A rug and a dead index would otherwise both read as "flat".
        if r["status"] == "ok" and r["pct_change"] is not None:
            out[r["alert_id"]][r["horizon"]] = round(r["pct_change"], 1)
    return out


def _intel_map(alert_ids: list[int]) -> dict[int, dict]:
    """Alert-time scores for a page of alerts, in one query.

    Only the columns a list needs. The full snapshot is on the detail page --
    a table of sixty alerts does not need sixty JSON blobs of reasons.
    """
    if not alert_ids:
        return {}
    marks = ",".join("?" for _ in alert_ids)
    try:
        rows = engine.query(
            f"SELECT alert_id, signal_score, signal_band, signal_confidence, "
            f"buy_significance, buy_band, wallet_quality, ratio_mcap, "
            f"ratio_liquidity, ratio_wallet, first_entry "
            f"FROM alert_intel WHERE alert_id IN ({marks})", tuple(alert_ids))
    except Exception as e:
        # A store migrated to v2 but not v3 has no such table. That is a
        # missing column on a dashboard, never a failed page.
        print("[query._intel_map]", type(e).__name__, redact(e)[:100])
        return {}
    return {r["alert_id"]: r for r in rows}


@_safe({"ok": False, "buckets": []})
def score_vs_outcome(horizon: str = "24h", days: int = 90,
                     chain: str | None = None,
                     alert_type: str | None = None) -> dict:
    """Did a high signal score actually do better? Measured, never assumed.

    §19 and §20. The score is an ordering somebody chose weights for; whether
    it means anything is an empirical question, and this is the join that
    answers it once there is enough history. Every bucket carries its sample
    size, and `meaningful` is false until MEANINGFUL_SAMPLE alerts have been
    measured in it -- three data points in the 80+ bucket would otherwise be
    the most persuasive and least reliable number on the whole dashboard.
    """
    from data import repo
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    # Part 22: chain and alert type narrow the join itself, so every band's
    # sample is the filtered sample -- not the whole book with a label on it.
    extra, args = "", [horizon, cutoff]
    if chain:
        extra += " AND a.chain=?"
        args.append(chain)
    if alert_type:
        extra += " AND a.alert_type=?"
        args.append(alert_type)
    try:
        rows = engine.query(
            "SELECT i.signal_score AS score, p.pct_change AS pct "
            "FROM alert_intel i JOIN alerts a ON a.id=i.alert_id "
            "JOIN alert_performance p ON p.alert_id=i.alert_id "
            "WHERE p.horizon=? AND " + repo.measured_sql("p") + " AND p.pct_change IS NOT NULL "
            f"AND i.signal_score IS NOT NULL AND a.triggered_at>=?{extra}",
            tuple(args))
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}: {redact(e)[:100]}"}

    bands = [(90, 101, "90-100 exceptional"), (80, 90, "80-89 strong"),
             (70, 80, "70-79 good"), (55, 70, "55-69 moderate"),
             (40, 55, "40-54 weak"), (0, 40, "0-39 low significance")]
    out = []
    for lo, hi, name in bands:
        pcts = [float(r["pct"]) for r in rows
                if lo <= float(r["score"]) < hi]
        out.append({"band": name, "low": lo, **_rates(pcts)})
    return {"ok": True, "horizon": horizon, "days": days, "buckets": out,
            "chain": chain, "alert_type": alert_type,
            "measured": len(rows),
            "meaningful_sample": MEANINGFUL_SAMPLE,
            "note": "Signal Score is an ordering, not a probability. This is "
                    "the check on whether the ordering holds; until the "
                    "samples are large enough the honest answer is that we do "
                    "not know yet."}


@_safe({"ok": False, "signals": []})
def signals_for(chain: str, wallet: str | None = None,
                token: str | None = None, limit: int = 5) -> dict:
    """The last few alerts about one wallet or one token, with their outcomes.

    §24: one implementation. The Telegram card calls repo.recent_signals
    through ai/enrich, the dashboard calls it through here, and neither has its
    own copy of the query -- two histories of the same wallet that disagree is
    the drift this layer exists to prevent.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store", "signals": []}
    from data import repo
    return {"ok": True, "signals": repo.recent_signals(
        chain, wallet=wallet, token=token, limit=limit)}


@_safe({"ok": False})
def alert_outcome(alert_id: int) -> dict:
    """Market outcome and wallet outcome, kept apart (§23)."""
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from data import followup
    out = followup.outcome(alert_id)
    return {"ok": bool(out), "outcome": out}


@_safe({"ok": False, "scans": []})
def scan_history(chat_id, chain: str, token: str, limit: int = 10) -> dict:
    """Every stored scan of one token by one room, newest first."""
    from . import scan_diff
    got = scan_diff.history(chat_id, chain, token, limit=limit)
    return {"ok": bool(got.get("available")), **got}


@_safe({"ok": False})
def scan_detail(chat_id, chain: str, token: str) -> dict:
    """The latest scan, the one before it, and the changes between them.

    Recomputed from the two STORED snapshots rather than from a live scan: the
    dashboard must show what the room was actually told, and re-scanning to
    render a page would both cost the API budget and answer a different
    question.
    """
    from . import scan_diff
    latest = scan_diff.previous(chat_id, chain, token)
    if not latest:
        # A FAILED READ IS NOT "NEVER SCANNED". `previous` is @_safe(None),
        # so a refused store answered "this chat has not scanned that
        # token" and the page drew it as an empty finding (the 2026-10-14
        # UX brief's review, L8). Asked again through the read that says
        # when it failed: only a history that ANSWERED with no scan is the
        # finding, and it says so with `stored: 0`; anything else is a
        # refusal with no such key.
        seen = scan_diff.history(chat_id, chain, token, limit=1)
        if seen.get("available") and not seen.get("scans"):
            return {"ok": False, "stored": 0,
                    "reason": "this chat has not scanned that token"}
        return {"ok": False,
                "reason": "could not read this room's stored scans of the token"}
    prior = scan_diff.previous(chat_id, chain, token, before=latest["ts"])
    history = scan_diff.history(chat_id, chain, token).get("scans", [])
    # The price and the floor flag ride along too: a position move is sized
    # from the quantity at the latest scan's price, and a holder count is
    # compared only when neither side was a floor -- the same two facts the
    # live path hands `compare`, or the room and the page would disagree.
    diff = scan_diff.compare({"holders": latest.get("holders") or [],
                              "market": {"marketCap": latest.get("mcap_usd"),
                                         "liquidityUsd": latest.get("liquidity_usd"),
                                         "priceUsd": latest.get("price_usd")},
                              "stats": {"uniqueOwners": latest.get("holder_count"),
                                        "ownersCapped": (latest.get("summary") or {})
                                        .get("ownersCapped")}},
                             prior,
                             # THE LATEST SCAN'S OWN TIME. Without it the
                             # noise gate measures from NOW, so the same
                             # two stored scans read as "too close
                             # together" on the day and as comparable the
                             # next morning.
                             at=latest.get("ts")) if prior else {
        "available": False,
        # `previous` asks for a scan strictly OLDER than the latest. Two
        # stored in the same second have none, and the page said "only one
        # scan ... is stored" beside a list of two (the rd-command review,
        # D10): what is stored is said from the history it shows.
        "reason": "only one scan of this token is stored for this chat"
        if len(history) < 2 else
        "every other stored scan of this token has the same time as the "
        "latest, so there is no earlier one to compare it with"}
    return {"ok": True, "latest": latest, "previous": prior, "diff": diff,
            "history": history}


# -------------------------------------------------------- one token, whole --

# A stored market reading counts as LIVE for this long; older is STALE. The
# same cadence the watchboard uses, so the two pages never disagree about
# whether one reading is current.
MARKET_LIVE_SECONDS = 600


def _engine_watch(chain: str, addr: str) -> dict | None:
    """The wallet-first engine's OPEN watch of this token, or None.

    `watch` on the token page is the /watch registry's alone
    (`watch_service.one`), so a token the engine was watching -- a tracked
    wallet bought it -- read "not being watched" on its own page while the
    Tokens list, which reads BOTH records (`watch_service.everything`),
    said watching (seen in the rd-tokens redesign QA, 2026-10-15). Open
    means the same states `everything` lists (`OPEN_WATCH_STATES`), so the
    two pages cannot disagree. A read that fails is None: the header then
    says what the registry said, never a watch it cannot show.
    """
    try:
        from data import universe as _uni
        from . import watch_service as _ws
        w = _uni.get_watch(chain, addr)
        if not w or w.get("status") not in _uni.OPEN_WATCH_STATES:
            return None
        # A hand-added watch whose room watch is over is ENDED, the same
        # reading `everything` gives the list (`manual_ended`): it was a
        # green "Watching" here for ~12h after the room's watch ran out.
        if _ws.manual_ended(w):
            return None
        # What it does rides with it (`watch_service.ENGINE`): the badge
        # was the alerting watch's green "Watching", and this watch never
        # sends a buyer alert.
        return {"reason": w.get("reason"), "started_at": w.get("started_at"),
                "expires_at": w.get("expires_at"),
                "kind": _ws.ENGINE, "note": _ws.ENGINE_NOTE}
    except Exception:                                        # noqa: BLE001
        return None


def _cached_market(*keys: str) -> dict | None:
    """The reading the bot's own sweeps last took, from the in-process cache.

    Never fetches. The watchboard already preferred this over the stored
    snapshot when it was newer, while the token page read snapshots only --
    so the same token showed a market cap on one page and "no reading" on the
    other. One rule now, read here.
    """
    try:
        from audit import market as _market
    except Exception:
        return None
    for k in keys:
        hit = _market._cache.get(k) if k else None
        if hit and isinstance(hit[1], dict):
            row = hit[1]
            return {"ts": int(hit[0]), "mcap_usd": row.get("marketCap"),
                    "fdv_usd": row.get("fdv"),
                    "liquidity_usd": row.get("liquidityUsd"),
                    "price_usd": row.get("priceUsd"),
                    "volume24h": row.get("volume24h"),
                    # The index's own 24h move, when it reported one. Only
                    # this reading has it (no snapshot column does).
                    "change24h": row.get("change24h"),
                    # Identity and provenance ride along: the same response
                    # named the token and said which index answered.
                    "name": row.get("name"), "symbol": row.get("symbol"),
                    "source": row.get("source") or "market index"}
    return None


#: A pool has to have been worth something for its emptying to mean
#: anything. Without a floor, a launch detected with $40 of liquidity
#: that now holds $1 reads as a 97% collapse -- arithmetic, not a finding.
LIQ_COLLAPSE_FLOOR_USD = 5_000.0

#: And how much has to be gone. Pools drift; this is the share at which
#: what is left cannot be traded out of at any size.
LIQ_COLLAPSE_SHARE = 0.90


@_safe({"ok": False})
def _token_market(snapshots: list, alerts: list, live: dict,
                  cached: dict | None = None,
                  now: float | None = None) -> dict:
    """Every market cap and liquidity reading this token has, each SAYING
    WHICH ONE IT IS and when it was taken.

    §11: "Do not collapse these into one ambiguous 'Market cap'." The page
    showed a single tile reading "—" while the alert timeline three panels
    below it listed an entry cap of $1.84m on the same screen -- so the token
    looked unpriced and unreadable while its own page was displaying a price.
    They are different facts: what it is worth now, what it was worth when
    somebody started watching, and what it was worth when the bot interrupted
    a room. A page that merges them answers none of the three.

    There is no live read here and there must not be: §40 forbids a dashboard
    GET from reaching a provider, so "current" can only ever mean **the most
    recent reading we stored, and when**. That is why every entry carries `at`
    -- a forty-minute-old cap presented as today's is the same lie in a
    quieter voice.
    """
    def entry(mcap, liq, at, source, measure="market_cap"):
        if mcap is None and liq is None:
            return None
        return {"mcap": mcap, "liquidity": liq, "at": at, "source": source,
                "measure": measure}

    latest = snapshots[-1] if snapshots else None       # oldest-first above
    oldest = snapshots[0] if snapshots else None
    latest_source = "stored snapshot"
    # WHICH NUMBER THE STORED CAP IS. NULL on rows written before `.262`,
    # and NULL stays "market_cap" here on purpose: unknown provenance is
    # not a licence to relabel history as FDV.
    latest_measure = (latest or {}).get("measure") or "market_cap"
    # The bot's own cached reading wins when it is newer. It carries its own
    # time, so "latest" is never older than what the watchboard shows.
    if cached and (cached.get("mcap_usd") is not None
                   or cached.get("fdv_usd") is not None
                   or cached.get("liquidity_usd") is not None):
        if not latest or (cached.get("ts") or 0) >= (latest.get("ts") or 0):
            latest = {"ts": cached.get("ts"),
                      "mcap_usd": (cached.get("mcap_usd")
                                   if cached.get("mcap_usd") is not None
                                   else cached.get("fdv_usd")),
                      "liquidity_usd": cached.get("liquidity_usd")}
            # NEITHER IS NOT FDV. A DexScreener pool with depth and no
            # supply data has no cap at all, and calling that "fdv"
            # relabelled the tile "Current FDV" over an empty value --
            # a heading about a number nobody read. Same rule as
            # `repo.cap_of`, which returns (None, None) for this case.
            latest_measure = ("market_cap" if cached.get("mcap_usd") is not None
                              else "fdv" if cached.get("fdv_usd") is not None
                              else "market_cap")
            latest_source = ("last reading the bot took"
                             if cached.get("mcap_usd") is not None
                             else "last reading the bot took (FDV; no market cap reported)")
    peak = max(
        (s for s in snapshots if s.get("mcap_usd") is not None),
        key=lambda s: s["mcap_usd"], default=None)

    # Newest LAST in the alert list is not safe to assume: the query orders
    # them newest first, and reading [0] as "oldest" was how an "at first
    # alert" figure came to be the most recent one.
    first_alert = alerts[-1] if alerts else None
    last_alert = alerts[0] if alerts else None

    # The cap the watch started from, per room. Rooms start at different
    # moments, so there is no single "at watch" -- the earliest is the one
    # that describes this token's watch rather than one chat's.
    #
    # Read from `seats`, which is what watch_service.one() actually returns:
    # its `chats` is a LIST of chat ids. This used to call `.values()` on that
    # list, so every token somebody was watching -- the ones an operator opens
    # this page for -- came back with no market section at all, only an
    # AttributeError where the caps should be. Liquidity at watch is not
    # recorded by the watch, so it stays absent rather than borrowed.
    watched = (live or {}).get("watch") or {}
    seats = [s for s in (watched.get("seats") or [])
             if isinstance(s, dict) and s.get("mcap_at_watch") is not None]
    if seats:
        first = min(seats, key=lambda s: s.get("started") or 0)
        at_watch = {"mcapAt": first["mcap_at_watch"], "at": first.get("started")}
    elif watched.get("mcap_at_watch") is not None:
        at_watch = {"mcapAt": watched["mcap_at_watch"], "at": watched.get("started")}
    else:
        at_watch = None

    now = time.time() if now is None else now
    latest_entry = entry((latest or {}).get("mcap_usd"),
                         (latest or {}).get("liquidity_usd"),
                         (latest or {}).get("ts"), latest_source,
                         measure=latest_measure)
    if latest_entry:
        age = (now - latest_entry["at"]) if latest_entry.get("at") else None
        latest_entry["age"] = int(age) if age is not None else None
        # NEVER DECIDE "LIVE" FROM AGE ALONE -- `market_state` exists to
        # stop exactly this, and its docstring names the symptom: "a
        # reading taken a minute ago that carried no price, no cap and
        # no liquidity was LIVE beside three NOT MEASURED tiles".
        # `entry()` returns a row when EITHER the cap or the liquidity
        # is present, so a reading with liquidity and no market cap was
        # published as LIVE on a page whose headline number is the cap.
        #
        # One describer for every market surface, and the legacy word
        # kept beside it so nothing reading `freshness` breaks.
        from services import market_state as _ms
        st = _ms.describe(latest if (latest or {}).get("ts") else None,
                          now=now, live_seconds=MARKET_LIVE_SECONDS,
                          source=latest_source,
                          core=("mcap_usd", "liquidity_usd"))
        latest_entry["market_state"] = st
        latest_entry["freshness"] = _ms.legacy(st["state"])
    # LIQUIDITY THAT HAS GONE. Reported against a token showing $208.4K
    # at detection and $55.52 now, with the page saying "not_checked" in
    # three places and otherwise nothing at all.
    #
    # BOTH NUMBERS ARE ALREADY HERE, so this costs no read: the depth the
    # launch feed saw against the last depth anything measured. The page
    # was printing the two tiles side by side and leaving the subtraction
    # to whoever was looking.
    #
    # IT DOES NOT SAY "RUG". That is a claim about intent and nothing
    # here can support it -- a pool empties because somebody pulled it,
    # because a migration moved it, or because the token simply died. The
    # measurement is what we have, so the verdict names the drop and the
    # two readings it came from and stops there.
    # THE EARLIEST READING WE STILL HAVE, now that the launch feed's own
    # `liq_usd` is gone with it. A drop is measured against the oldest
    # SAMPLED liquidity rather than against detection -- a smaller claim,
    # and one the remaining rows can actually support.
    collapse = None
    was = (oldest or {}).get("liquidity_usd")
    nowliq = (latest or {}).get("liquidity_usd")
    if (isinstance(was, (int, float)) and isinstance(nowliq, (int, float))
            and was >= LIQ_COLLAPSE_FLOOR_USD and was > 0):
        drop = 1.0 - (float(nowliq) / float(was))
        if drop >= LIQ_COLLAPSE_SHARE:
            collapse = {
                "from": float(was), "to": float(nowliq),
                "pct": round(drop * 100.0, 2),
                "from_at": (oldest or {}).get("ts"),
                "to_at": (latest or {}).get("ts"),
            }

    return {
        "latest": latest_entry,
        "liquidity_collapse": collapse,
        "at_watch": entry(at_watch.get("mcapAt"), None, at_watch.get("at"),
                          "when this token was first watched") if at_watch else None,
        "at_first_alert": entry((first_alert or {}).get("trigger_mcap"),
                                (first_alert or {}).get("trigger_liquidity"),
                                (first_alert or {}).get("triggered_at"),
                                "first alert on this token") if first_alert else None,
        "at_last_alert": entry((last_alert or {}).get("trigger_mcap"),
                               (last_alert or {}).get("trigger_liquidity"),
                               (last_alert or {}).get("triggered_at"),
                               "most recent alert") if last_alert else None,
        "peak_sampled": entry((peak or {}).get("mcap_usd"),
                              (peak or {}).get("liquidity_usd"),
                              (peak or {}).get("ts"),
                              "highest SAMPLED, not a continuous high") if peak else None,
        # Said once, here, so neither front end has to remember it.
        #
        # REWORDED, NOT RELAXED. "Never calls a market provider" stopped
        # being true the moment Read now shipped, and a page carrying a
        # button beside a sentence denying the button can exist is worse
        # than either alone. What the rule actually says is that no
        # automatic read spends: the page refreshes on a thirty-second
        # clock, so a GET that fetched would poll a provider for ever.
        # A press is not automatic.
        # TRUE OF THE PAGE AS IT NOW BEHAVES. The first rewording said
        # "loading or refreshing this page never calls a market provider"
        # in the same release that made opening an unread token call one
        # -- a page denying its own behaviour two lines above the button
        # that does it. What is actually guaranteed is narrower and is
        # the thing worth guaranteeing: nothing is on a CLOCK. The
        # thirty-second refresh re-reads the store and never a provider;
        # the one automatic read happens once, for a token with nothing
        # to show, and never again for it.
        "note": ("Nothing here is fetched on a timer: the page refreshes "
                 "from what is stored, never from a provider. Each figure "
                 "is the reading taken at the moment it names — opening "
                 "a token nothing has sampled takes one reading, once, "
                 "and Read now takes another when you ask."),
    }


@_safe(None)
def _holders_view(chain: str, addr: str) -> dict | None:
    """Holder concentration from the newest stored scan of this token.

    Part 14. A scan stores each holder's share of circulating supply; nothing
    else on the token page had it, so "top 10 hold 62%" was unreadable even
    though the bot had measured it. Any room's scan will do -- concentration
    is a fact about the token, not about who asked -- and the scan's own time
    travels with it, because a concentration from last week is not today's.
    None when the token was never scanned: absent, not zero.
    """
    row = engine.one(
        "SELECT ts, holder_count, scanned, notable, notable_pct, holders, "
        "summary FROM scan_snapshots WHERE chain=? AND token=? "
        "ORDER BY ts DESC LIMIT 1", (chain, addr))
    if not row:
        return None
    holders = [h for h in (engine.decode(row.get("holders")) or [])
               if isinstance(h, dict)]
    shares = sorted((float(h["pct"]) for h in holders
                     if isinstance(h.get("pct"), (int, float))), reverse=True)

    def top(n):
        # Only when at least n shares were read: a "top 10" summed from four
        # holders is a smaller number wearing a bigger name.
        return round(sum(shares[:n]), 2) if len(shares) >= n else None

    def labelled(word):
        return sum(1 for h in holders
                   if any(word in str(lb).lower() for lb in (h.get("labels") or [])))

    summary = engine.decode(row.get("summary")) or {}
    return {
        "scanned_at": row.get("ts"),
        "source": "newest stored scan",
        "holder_count": row.get("holder_count"),
        "scanned": row.get("scanned"),
        "top1_pct": top(1), "top5_pct": top(5), "top10_pct": top(10),
        "top_n_pct": summary.get("topNPct"),
        "notable": row.get("notable"), "notable_pct": row.get("notable_pct"),
        "whales": labelled("whale"), "fresh": labelled("fresh"),
        "dormant": labelled("dormant"), "rich": labelled("rich"),
        "kinds": list(NOTABLE_KINDS),
        "rows": _notable_first(holders),
    }


#: What makes a holder worth looking at. Asked for in these words:
#: "on holder count I dont have any option to chose from freshie, rich,
#: dormant, whale. mainly notable wallets, so keep it to notable wallets
#: from holders. I dont wanna see top 50 or any shit."
#:
#: `fish` is a size and so is the absence of a label; neither is a
#: finding. These four are the ones a scan actually concludes something
#: from, and they are the same words `wallet_discovery.category_of`
#: uses, so the page and the scanner cannot drift on what "whale" means.
NOTABLE_KINDS = ("whale", "rich", "dormant", "fresh")


def _notable_first(holders: list) -> list:
    """Every holder, each tagged with the notable kinds it carries.

    SORTED BY WORTH rather than by share of supply. The table prints
    wallet worth and was ordered by percentage, so the biggest wallets on
    a token could sit below dust that happened to hold more of it -- and
    worth is the number somebody is scanning the column for.
    """
    out = []
    for h in holders:
        labels = [str(lb).lower() for lb in (h.get("labels") or [])]
        kinds = [k for k in NOTABLE_KINDS
                 if any(k in lb for lb in labels)]
        out.append({**h, "kinds": kinds, "notable": bool(kinds)})
    # `worth`, which is the key `scan_diff.capture` actually writes.
    # This read `worth_usd` -- a name nothing in the snapshot has -- so the
    # term was always 0 and the sort silently fell through to `pct`: the
    # exact ordering the docstring above says was WRONG, under a note
    # claiming it had been fixed. The page renders `h.worth`, which is how
    # the mismatch stayed invisible: the column had numbers in it.
    #
    # `worth_usd` is kept as a fallback for any snapshot written under the
    # other spelling rather than assumed absent.
    def _worth(h):
        v = h.get("worth")
        return v if v is not None else h.get("worth_usd")

    return sorted(out, key=lambda h: (not h["notable"],
                                      -(_worth(h) or 0),
                                      -(h.get("pct") or 0)))[:120]


def token_detail(chain: str, token: str, *, alert_limit: int = 60,
                 trade_limit: int = 40) -> dict:
    """Everything the token page opens with, in one call.

    §36: one detail endpoint rather than ten the browser has to stitch. The
    deep sections -- full transfer history -- are deliberately NOT here; they
    are a separate lazy call, because a page that exists is not a reason to
    read a million transfers.
    """
    from data import repo
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    from audit import chains
    from services import token_intel as _token_intel
    # Shown under one chain, read where its rows ARE (`_token_page_chain`):
    # an 0x token is never a Solana page, and a stray the boot repair could
    # not place is still found from the EVM link the Tokens list gives it.
    shown, chain = _token_page_chain(chain, token)
    addr = norm_address(chain, token)

    row = engine.one("SELECT symbol, name, decimals, holder_count, supply, "
                     "first_seen, last_seen FROM tokens WHERE chain=? AND "
                     "address=?", (chain, addr))
    contract = engine.one("SELECT is_token, verified, proxy, deployer, "
                          "creation_ts, checked_at FROM contracts WHERE "
                          "chain=? AND address=?", (chain, addr))

    alerts_rows = engine.query(
        "SELECT id, chain, token, symbol, alert_type, triggered_at, "
        "trigger_price, trigger_mcap, trigger_liquidity, wallets_involved, "
        "dormant_count, freshie_count, whale_count, smart_money_count, "
        "peak_roi_pct, max_drawdown_pct FROM alerts WHERE chain=? AND token=? "
        "ORDER BY triggered_at DESC LIMIT ?", (chain, addr, alert_limit))
    perf = _performance_map([a["id"] for a in alerts_rows])
    intel_map = _intel_map([a["id"] for a in alerts_rows])
    for a in alerts_rows:
        a["performance"] = perf.get(a["id"], {})
        a["intel"] = intel_map.get(a["id"])

    # Signal quality for THIS token, every horizon, one query.
    quality: dict[str, dict] = {}
    for r in engine.query(
            "SELECT a.alert_type AS kind, p.horizon AS horizon, "
            "p.pct_change AS pct FROM alert_performance p "
            "JOIN alerts a ON a.id=p.alert_id WHERE a.chain=? AND a.token=? "
            "AND " + repo.measured_sql("p") + " AND p.pct_change IS NOT NULL", (chain, addr)):
        quality.setdefault(r["kind"], {}).setdefault(r["horizon"], []).append(
            float(r["pct"]))
    signal_quality = {kind: {h: _rates(v) for h, v in horizons.items()}
                      for kind, horizons in quality.items()}

    wallets_rows = engine.query(
        "SELECT aw.wallet, aw.labels, aw.buy_usd, aw.worth_usd, aw.worth_kind, "
        "a.alert_type, a.triggered_at, a.id AS alert_id "
        "FROM alert_wallets aw JOIN alerts a ON a.id=aw.alert_id "
        "WHERE aw.chain=? AND a.token=? ORDER BY a.triggered_at DESC LIMIT 100",
        (chain, addr))
    # DISTINCT WALLETS, counted -- the page showed `wallets.length`, which
    # is a hundred rows of alert APPEARANCES, so one wallet named on four
    # alerts counted four times and any token past a hundred read exactly
    # 100. The same `_total`/`_truncated` pair the snapshots below use.
    wallets_total = engine.scalar(
        "SELECT COUNT(*) AS n FROM (SELECT aw.wallet FROM alert_wallets aw "
        "JOIN alerts a ON a.id=aw.alert_id WHERE aw.chain=? AND a.token=? "
        "GROUP BY aw.wallet) x", (chain, addr), default=None)
    for w in wallets_rows:
        w["labels"] = engine.decode(w.get("labels")) or []

    trades_rows = engine.query(
        "SELECT tx_hash, wallet, side, qty, usd, price_usd, ts, venue "
        "FROM trades WHERE chain=? AND token=? ORDER BY ts DESC LIMIT ?",
        (chain, addr, trade_limit))

    #: The chart's cap. Not a window -- the newest N readings, whatever
    #: span they happen to cover.
    SNAPSHOT_CAP = 200
    snapshots = engine.query(
        "SELECT ts, price_usd, mcap_usd, liquidity_usd, volume24h, measure "
        "FROM token_performance_snapshots WHERE chain=? AND token=? "
        "ORDER BY ts DESC LIMIT ?", (chain, addr, SNAPSHOT_CAP))
    snapshots.reverse()                      # oldest first, for a chart
    # "SINCE SAMPLING BEGAN" WAS NOT TRUE WHENEVER THIS CAP BIT. The
    # panel is titled that and offers an ALL range whose filter passes
    # everything, over a fixed newest-200 read -- so on a token with
    # more readings than that, ALL quietly meant "the most recent 200"
    # and the earliest history the title promises was never fetched.
    # The page cannot know that by looking at the rows, so it is told.
    snapshots_total = engine.scalar(
        "SELECT COUNT(*) AS n FROM token_performance_snapshots "
        "WHERE chain=? AND token=?", (chain, addr), default=0) or 0

    from . import watch_service
    live = watch_service.one(token)

    market = _token_market(snapshots, alerts_rows, live,
                           cached=_cached_market(addr, token))
    holders = _holders_view(chain, addr)

    ch = chains.get(shown)
    known_as = token_labels([(chain, addr)]).get((chain, addr)) or {}
    return {
        "ok": True, "chain": shown, "token": addr,
        # Set only when the rows are still filed under another chain (an
        # unresolved stray): said, so the page never claims more than it read.
        **({"stored_chain": chain} if chain != shown else {}),
        "identity": {
            "symbol": ((row or {}).get("symbol")
                       or (alerts_rows[0]["symbol"] if alerts_rows else None)
                       or known_as.get("symbol")),
            "name": (row or {}).get("name") or known_as.get("name"),
            "decimals": (row or {}).get("decimals"),
            "holder_count": (row or {}).get("holder_count"),
            "first_seen": (row or {}).get("first_seen"),
            "last_seen": (row or {}).get("last_seen"),
            # Absent, not false. A contract nobody read is not an unverified
            # contract -- the same distinction audit/render.py makes.
            "known": bool(row),
        },
        "contract": contract,
        # Parts 33/34, in the same one call (§36): who is buying and selling
        # among the wallets RayTrack recorded, and how the early buyers did.
        "consensus": _token_intel.consensus(chain, addr),
        "early_cohorts": _token_intel.early_cohorts(chain, addr),
        "watch": live.get("watch") if live.get("ok") else None,
        "watch_reason": None if live.get("ok") else live.get("reason"),
        "engine_watch": _engine_watch(chain, addr),
        "alerts": alerts_rows,
        "alert_count": engine.scalar(
            "SELECT COUNT(*) AS n FROM alerts WHERE chain=? AND token=?",
            (chain, addr), default=0),
        # TRUNCATED, AND SAYING SO -- the same pair `snapshots_total` and
        # `snapshots_truncated` already carry two lines below.
        #
        # The Alerts tab printed `alert_count` on its label and listed
        # `alert_limit` (60) rows under a note reading "Every alert on
        # this contract". The Trades tab had the opposite half of the
        # fault: its label printed `trades.length`, the CUT row count,
        # presented as the token's trade count. One of them overstated
        # what the list held and the other understated what the token had.
        "alerts_truncated": engine.scalar(
            "SELECT COUNT(*) AS n FROM alerts WHERE chain=? AND token=?",
            (chain, addr), default=0) > len(alerts_rows or []),
        "trade_count": engine.scalar(
            "SELECT COUNT(*) AS n FROM trades WHERE chain=? AND token=?",
            (chain, addr), default=0),
        "signal_quality": signal_quality,
        "wallets": wallets_rows,
        "wallets_total": wallets_total,
        "wallets_truncated": (wallets_total is not None
                              and len(wallets_rows or []) >= 100),
        "trades": trades_rows,
        "snapshots": snapshots,
        # How many there really are, and whether the chart is all of
        # them. The panel says "since sampling began".
        "snapshots_total": snapshots_total,
        "snapshots_truncated": snapshots_total > len(snapshots or []),
        "market": market,
        "holders": holders,
        "missing_signals": ch.missing_signals(),
        "capabilities": sorted(ch.capabilities),
        # Every room tracking this token, so the page can show the panel SS11
        # asks for without a second call. Empty is the normal state and means
        # exactly what it says: nothing recurring is being spent here.
        "tracking": tracking_for_token(chain, addr),
        "note": "peak and drawdown are extremes of what was SAMPLED at the "
                "measured horizons, not continuous highs",
    }


def _token_page_chain(chain: str, token: str) -> tuple:
    """(chain to SHOW, chain to READ) for one token page.

    Shown: `chain_for` -- an 0x token is never Solana. Read: where its
    alerts are. Normally the same; an old `/tokens/solana/0x...` link finds
    the token on the one EVM chain that holds it, and a stray left under
    Solana by the old writers (the boot repair counts those it could not
    place) is read there, shown under the EVM chain asked for.
    """
    from audit import chains as _c
    shown = _c.chain_for(token, chain)
    if _c.family(token) != "evm":
        return shown, shown
    addr = norm_address(shown, token)
    have = {r["chain"] for r in engine.query(
        f"SELECT DISTINCT chain FROM alerts WHERE chain IN "
        f"({','.join('?' * len(_c.BY_KEY))}) AND token=?",
        (*_c.BY_KEY, addr)) or []}
    if shown in have:
        return shown, shown
    evm = sorted(c for c in have if c in _c.EVM_KEYS)
    if len(evm) == 1:
        return evm[0], evm[0]
    if _c.SOLANA.key in have:
        return shown, _c.SOLANA.key
    return shown, shown


@_safe([])
def tracking_for_token(chain: str, token: str) -> list[dict]:
    """Who is tracking this token, and what it has cost them.

    Read here rather than through tracking_service so the token page stays one
    query -- the service's per-chat reader would be a call per room.
    """
    if not _ready():
        return []
    rows = engine.query(
        "SELECT id, chat_id, status, intervals, events, thresholds, "
        "expires_at, checks, no_change, events_fired, provider_calls, "
        "last_check_ts, next_check_ts FROM tracking WHERE chain=? AND token=? "
        "ORDER BY expires_at DESC LIMIT 50", (chain, norm_address(chain, token)))
    now = int(time.time())
    for r in rows:
        for k in ("intervals", "events", "thresholds"):
            r[k] = engine.decode(r.get(k))
        r["live"] = r["status"] == "active" and (r.get("expires_at") or 0) > now
        r["expires_in"] = max(0, (r.get("expires_at") or 0) - now)
    return rows


@_safe({"ok": False, "tracking": []})
def tracking_all(status: str | None = None, limit: int = 100) -> dict:
    """Every subscription in the bot, for the dashboard's watchlist page.

    Joined to `tokens` for a symbol, because a page listing forty contract
    addresses is a page nobody can read.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store", "tracking": []}
    where, args = "", []
    if status:
        where, args = "WHERE t.status=?", [status]
    rows = engine.query(
        "SELECT t.*, COALESCE(t.symbol, k.symbol) AS symbol FROM tracking t "
        "LEFT JOIN tokens k ON k.chain=t.chain AND k.address=t.token "
        f"{where} ORDER BY t.status, t.expires_at DESC LIMIT ?",
        tuple(args + [limit]))
    now = int(time.time())
    for r in rows:
        for k in ("intervals", "events", "thresholds", "baseline"):
            r[k] = engine.decode(r.get(k))
        r["live"] = r["status"] == "active" and (r.get("expires_at") or 0) > now
        r["expires_in"] = max(0, (r.get("expires_at") or 0) - now)
    return {"ok": True, "tracking": rows}


# ------------------------------------------------------- one wallet, whole --

@_safe({"ok": False})
def wallet_detail(chain: str, address: str, *, trade_limit: int = 60) -> dict:
    """The wallet page, in one call: profile, trades, positions, network.

    The profile is the expensive half and is CACHED rather than rebuilt on
    every load -- `intel.profile.load` returns one under six hours old, and a
    rebuild only happens when there is none. A dashboard auto-refreshing every
    ten seconds must not recompute eleven feature sections each time.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    addr = norm_address(chain, address)

    stored = engine.one(
        "SELECT chain, address, first_tx_ts, last_tx_ts, tx_count, "
        "tx_count_exact, worth_usd, worth_kind, position_count, funder, "
        "first_seen, last_seen FROM wallets WHERE chain=? AND address=?",
        (chain, addr))

    doc, profile_state = None, "none"
    try:
        from intel import profile
        doc = profile.load(chain, addr, max_age=6 * 3600)
        profile_state = "cached"
        if doc is None:
            doc = profile.build(chain, addr)
            profile.save(chain, addr, doc)
            profile_state = "built"
    except Exception as e:
        print("[query.wallet_detail profile]", type(e).__name__, redact(e)[:120])
        profile_state = f"unavailable ({type(e).__name__})"

    trades = engine.query(
        "SELECT tx_hash, token, side, qty, usd, price_usd, ts, venue, source "
        "FROM trades WHERE chain=? AND wallet=? ORDER BY ts DESC LIMIT ?",
        (chain, addr, trade_limit))
    symbols = _symbols(chain, [t["token"] for t in trades])
    for t in trades:
        t["symbol"] = symbols.get(t["token"])

    positions = engine.query(
        "SELECT token, qty, cost_usd, realised_usd, buys, sells, opened_ts, "
        "closed_ts, updated_ts FROM positions WHERE chain=? AND wallet=? "
        "ORDER BY updated_ts DESC LIMIT 60", (chain, addr))
    psym = _symbols(chain, [p["token"] for p in positions])
    for p in positions:
        p["symbol"] = psym.get(p["token"])

    appearances = engine.query(
        "SELECT a.id, a.chain, a.token, a.symbol, a.alert_type, "
        "a.triggered_at, aw.labels, aw.buy_usd FROM alert_wallets aw "
        "JOIN alerts a ON a.id=aw.alert_id WHERE aw.chain=? AND aw.wallet=? "
        "ORDER BY a.triggered_at DESC LIMIT 40", (chain, addr))
    for a in appearances:
        a["labels"] = engine.decode(a.get("labels")) or []

    funding_in = engine.query(
        "SELECT src, asset, amount, usd, tx_hash, ts, confidence, is_exchange "
        "FROM funding_edges WHERE chain=? AND dst=? ORDER BY ts LIMIT 20",
        (chain, addr))
    funding_out = engine.query(
        "SELECT dst, asset, amount, usd, tx_hash, ts, confidence, is_exchange "
        "FROM funding_edges WHERE chain=? AND src=? ORDER BY ts DESC LIMIT 20",
        (chain, addr))

    relationships = engine.query(
        "SELECT wallet_a, wallet_b, kind, score, confidence, evidence, "
        "updated_at FROM wallet_relationships WHERE chain=? AND "
        "(wallet_a=? OR wallet_b=?) ORDER BY score DESC LIMIT 30",
        (chain, addr, addr))
    for r in relationships:
        r["other"] = r["wallet_b"] if r["wallet_a"] == addr else r["wallet_a"]
        r["evidence"] = engine.decode(r.get("evidence"))

    labels = engine.query(
        "SELECT label, source, confidence, first_seen, last_seen FROM "
        "wallet_classifications WHERE chain=? AND wallet=?", (chain, addr))

    return {
        "ok": True, "chain": chain, "wallet": addr,
        "stored": stored,
        "profile": doc,
        "profile_state": profile_state,
        "trades": trades,
        "positions": positions,
        "alerts": appearances,
        "funding": {"in": funding_in, "out": funding_out},
        "relationships": relationships,
        "labels": labels,
        "pnl_series": _realised_series(chain, addr),
        "activity": _wallet_timeline(trades, funding_in, funding_out,
                                     appearances),
        "note": "relationships are possible / likely / strong. Common "
                "ownership is never claimed.",
    }


def _symbols(chain: str, tokens: list[str]) -> dict[str, str]:
    """Ticker per contract, one query for the page rather than one per row."""
    uniq = sorted({t for t in tokens if t})
    if not uniq:
        return {}
    marks = ",".join("?" for _ in uniq)
    return {r["address"]: r["symbol"] for r in engine.query(
        f"SELECT address, symbol FROM tokens WHERE chain=? AND address IN "
        f"({marks})", (chain, *uniq)) if r.get("symbol")}


def _realised_series(chain: str, wallet: str) -> list[dict]:
    """Cumulative realised PnL over time, from the ledger.

    It used to be sells minus buys -- which is CASH FLOW, not realised profit,
    and the panel above it said "Realised PnL over time". A wallet that had
    just bought showed a line falling off a cliff; a wallet that sold a bag it
    was airdropped showed one going vertical. Neither had made or lost
    anything. `services/wallet_ledger` owns the arithmetic now, so the chart
    and the figures beside it cannot disagree.
    """
    from services import wallet_ledger
    return [{"ts": p["ts"], "cum_usd": p["realised_usd"]}
            for p in wallet_ledger.series(wallet_ledger.ledger(chain, wallet))]


def _wallet_timeline(trades, funding_in, funding_out, alerts) -> list[dict]:
    """Trades, funding and alert appearances on one clock."""
    items = []
    for t in trades[:40]:
        items.append({"ts": t.get("ts"), "kind": f"trade_{t.get('side')}",
                      "detail": t.get("symbol") or (t.get("token") or "")[:10],
                      "usd": t.get("usd"), "tx_hash": t.get("tx_hash")})
    for f in funding_in[:10]:
        items.append({"ts": f.get("ts"), "kind": "funded_by",
                      "detail": f.get("src"), "usd": f.get("usd"),
                      "tx_hash": f.get("tx_hash")})
    for f in funding_out[:10]:
        items.append({"ts": f.get("ts"), "kind": "funded",
                      "detail": f.get("dst"), "usd": f.get("usd"),
                      "tx_hash": f.get("tx_hash")})
    for a in alerts[:20]:
        items.append({"ts": a.get("triggered_at"), "kind": "alert",
                      "detail": a.get("symbol") or a.get("alert_type"),
                      "alert_id": a.get("id")})
    return sorted([i for i in items if i.get("ts")],
                  key=lambda i: -i["ts"])[:60]


# --------------------------------------------------------- one alert, whole --

@_safe({"ok": False})
def alert_context(alert_id: int) -> dict:
    """`alert_detail` plus what surrounds it: the token, and its other calls.

    "Why did RayTrack alert me and what happened next" needs the alert and the
    alerts either side of it -- the third dormant buy in an hour means
    something the first one did not.
    """
    base = alert_detail(alert_id)
    if not base.get("ok"):
        return base
    a = base["alert"]
    chain, token = a["chain"], a["token"]

    a["token_row"] = engine.one(
        "SELECT symbol, name, holder_count, first_seen FROM tokens WHERE "
        "chain=? AND address=?", (chain, token))
    a["neighbours"] = engine.query(
        "SELECT id, alert_type, triggered_at, wallets_involved, peak_roi_pct "
        "FROM alerts WHERE chain=? AND token=? AND id<>? "
        "ORDER BY triggered_at DESC LIMIT 12", (chain, token, alert_id))

    # Scores for the wallets on the card, so the page can say WHO bought
    # without a call per wallet.
    addrs = [w["wallet"] for w in a.get("wallets") or []]
    a["wallet_scores"] = _scores_for(chain, addrs)

    from . import watch_service
    live = watch_service.one(token)
    a["watch"] = live.get("watch") if live.get("ok") else None
    # Part 38: what the stored record says about a poor outcome -- evidence
    # only, never a cause the data does not show.
    from . import signal_review
    a["postmortem"] = signal_review.postmortem(alert_id)
    # WHICH HORIZONS ARE SCHEDULED. The Market outcome table walks all six
    # and printed a bare dash for the four nothing ever measures -- a dash
    # meaning "we have no row", which reads as "we looked and found
    # nothing" and is wrong in a way §18 exists to prevent. Four rows of
    # it, on every alert, for ever.
    from data import repo as _repo
    return {"ok": True, "alert": a,
            "horizons": list(HORIZONS),
            "scheduled_horizons": [h for h, _ in _repo.perf_horizons()]}


def _scores_for(chain: str, wallets: list[str]) -> dict[str, dict]:
    """Every stored score for a set of wallets, in one query.

    A missing score is an ABSENT KEY, never a zero. `scores.all_scores` returns
    None when a wallet is too thin to judge, and nothing is written -- so a
    wallet with no row here is one nobody could judge, which is what the card
    must say.
    """
    uniq = sorted({w for w in wallets if w})
    if not uniq:
        return {}
    marks = ",".join("?" for _ in uniq)
    out: dict[str, dict] = {}
    for r in engine.query(
            f"SELECT wallet, kind, score, computed_at FROM wallet_scores "
            f"WHERE chain=? AND wallet IN ({marks}) AND score IS NOT NULL",
            (chain, *uniq)):
        out.setdefault(r["wallet"], {})[r["kind"]] = {
            "score": round(float(r["score"]), 1),
            "computed_at": r["computed_at"]}
    return out


# ---------------------------------------------------------- one user, whole --

@_safe({"ok": False})
def user_detail(telegram_id: int, days: int = 90) -> dict:
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    row = engine.one("SELECT telegram_id, username, first_seen, last_seen, "
                     "command_count FROM users WHERE telegram_id=?",
                     (telegram_id,))
    if not row:
        return {"ok": False, "reason": "no such user"}
    chats = [r["chat_id"] for r in engine.query(
        "SELECT DISTINCT chat_id FROM commands WHERE telegram_id=? AND "
        "chat_id IS NOT NULL LIMIT 50", (telegram_id,))]
    return {
        "ok": True,
        "user": row,
        "frequency": engine.query(
            "SELECT command, COUNT(*) AS n, "
            "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failures, "
            "AVG(duration_ms) AS avg_ms FROM commands WHERE telegram_id=? AND "
            "ts>=? GROUP BY command ORDER BY n DESC", (telegram_id, cutoff)),
        "recent": engine.query(
            "SELECT command, chain, entity, ok, error, duration_ms, ts FROM "
            "commands WHERE telegram_id=? AND ts>=? ORDER BY ts DESC LIMIT 80",
            (telegram_id, cutoff)),
        # THE ONE LEDGER (`discovery_runs`), never the legacy `scans`
        # table -- it has had no writer since .165, so this list was
        # empty and `scans_total` was 0 for every user who had ever run
        # a scan. `services.md` says never read it again; this was the
        # last place that did, along with the live feed below.
        #
        # Shaped to the columns the page already renders: `ok` from the
        # status, `ts` from `started_at`.
        # HOLDER SCANS ONLY (the 2026-10-10 report). A /scan's top-30
        # walk records its own run under the same person, so each scan was
        # listed twice -- the second with no holders -- and counted twice.
        "scans": engine.query(
            "SELECT chain, token, holders_read, notable, duration_ms, "
            "CASE WHEN status='done' THEN 1 ELSE 0 END AS ok, error, "
            "started_at AS ts FROM discovery_runs WHERE telegram_id=? "
            f"AND {_NOT_WALK} "
            "ORDER BY started_at DESC LIMIT 40", (telegram_id,)),
        "watches": engine.query(
            "SELECT chain, token, symbol, chat_id, started_ts, ends_ts, "
            "ended_ts, active FROM watch_targets WHERE user_id=? "
            "ORDER BY started_ts DESC LIMIT 40", (telegram_id,)),
        # THE COUNTS, AS COUNTS. The page rendered `scans.length` and
        # `watches.length` as its two headline numbers, and both lists
        # are capped at 40 -- so a heavy user read exactly "40" and
        # "40" forever, which is a page-size constant doing duty as a
        # metric. The lists stay capped; these are what the KPIs read.
        #
        # Both over the SAME window the rest of the page uses: the two
        # list queries ignored `cutoff` while `frequency` and `recent`
        # apply it, so even the capped figures were counting a
        # different period from everything beside them.
        "scans_total": engine.scalar(
            "SELECT COUNT(*) AS n FROM discovery_runs WHERE telegram_id=? "
            f"AND started_at>=? AND {_NOT_WALK}", (telegram_id, cutoff),
            default=0),
        "watches_total": engine.scalar(
            "SELECT COUNT(*) AS n FROM watch_targets WHERE user_id=? "
            "AND started_ts>=?", (telegram_id, cutoff), default=0),
        "activity": engine.query(
            "SELECT kind, detail, chat_id, ts FROM user_activity WHERE "
            "telegram_id=? ORDER BY ts DESC LIMIT 60", (telegram_id,)),
        "chats": len(chats),
        # Deliberately NOT called "alerts received". The store knows which
        # chats an alert was sent to and which chats this user has typed in;
        # it does not know who was in the room to read it. Naming it for what
        # was measured is the difference between a number and a claim.
        "alerts_in_their_chats": engine.scalar(
            "SELECT COUNT(*) AS n FROM alerts WHERE chat_id IN (" +
            ",".join("?" for _ in chats) + ")", tuple(chats), default=0)
        if chats else 0,
    }


# ------------------------------------------------------------ live activity --

# The kinds whose tables record no failure of their own, so "problems only"
# can never list one. Named here rather than inferred from the `and not
# problems` guards below, because the page has to be able to DISABLE those
# options with a reason -- a control that silently does nothing is the thing
# `services.md` forbids, and three of these were offered.
PROBLEM_FREE_KINDS = frozenset({"alert", "signal", "watch_started",
                                "watch_stopped", "trade"})

# What each event kind links to. Kept in one table so a new event type cannot
# be added that nothing can click through to -- §33 says a table must not be a
# dead end, and a map is easier to keep honest than a switch in the browser.
ACTIVITY_LINKS = {
    "alert": "alert", "signal": "token", "watch_started": "token",
    "watch_stopped": "token", "scan": "token", "trade": "wallet",
    "command": "user", "provider_error": "api",
}


ACTIVITY_KINDS = ("alert", "signal", "watch_started", "watch_stopped", "scan",
                  "command", "provider_error")


@_safe({"ok": False, "events": []})
def live_activity(limit: int = 40, since: int | None = None,
                  chain: str | None = None, kinds: str | None = None,
                  provider: str | None = None,
                  severity: str | None = None) -> dict:
    """One merged feed of everything that just happened.

    Six small indexed reads merged in Python rather than a SQL UNION: the
    columns differ per table and a UNION would need six casts that behave
    differently on the two backends, which is a lot of risk for a list.

    Part 25. Filters narrow each read (`chain`, `kinds` -- a comma list --
    `provider`, and `severity=problems` for failures only), and a read a
    filter rules out is not made at all. Provider errors are GROUPED here, by
    provider, category and status, with a count and a first and latest time:
    a rate-limited hour used to arrive as dozens of identical rows that buried
    every event worth reading.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = since or (int(time.time()) - 86400)
    per = max(5, min(limit, 60))
    wanted = ({k.strip() for k in kinds.split(",") if k.strip()}
              if kinds else set(ACTIVITY_KINDS))
    problems = (severity or "").lower() == "problems"
    asked = set(wanted)

    # A COMBINATION THAT CANNOT MATCH IS SAID OUT LOUD.
    #
    # Two filters on this page silently void a third. Picking a Provider
    # narrows the feed to provider errors, so a Provider plus an Event of
    # "alert" left `wanted` EMPTY -- a valid-looking pair of chips over a
    # list that could never have a row in it. And "problems only" skips the
    # alert, signal and watch reads entirely (those tables record no
    # failure), so that pair is empty by construction too.
    #
    # Neither failed. Both rendered "Nothing recorded yet.", which is a
    # claim about the data and was really a statement about the filters --
    # the §18 distinction between a failed lookup and a finding, in the one
    # place a reader has no way to tell them apart.
    voided: list[str] = []
    if provider:
        # A provider filter is a question about providers.
        lost = sorted(wanted - {"provider_error"})
        if lost and wanted != {"provider_error"}:
            voided.append("a provider was chosen, so only provider errors "
                          "are listed")
        wanted &= {"provider_error"}
    # Only when the kind was ASKED FOR. "Problems only" with Event set to
    # Everything is a perfectly ordinary pair -- it means "of everything,
    # show me the failures" -- and warning about it would put a notice on
    # the normal case, which is worse than the silence it replaced.
    if problems and kinds:
        quiet = sorted(wanted & PROBLEM_FREE_KINDS)
        if quiet:
            voided.append(
                "problems only, and " + ", ".join(quiet)
                + (" record" if len(quiet) == 1 else " records")
                + " no failure of their own")
    ch_sql, ch_args = ("", ())
    if chain:
        ch_sql, ch_args = " AND chain=?", (chain,)
    out: list[dict] = []

    if "alert" in wanted and not problems:
        for a in engine.query(
                "SELECT id, chain, token, symbol, alert_type, triggered_at AS ts, "
                "wallets_involved, dormant_count, freshie_count, whale_count, "
                f"trigger_mcap FROM alerts WHERE triggered_at>=?{ch_sql} "
                "ORDER BY triggered_at DESC LIMIT ?", (cutoff, *ch_args, per)):
            out.append({"kind": "alert", "ts": a["ts"], "chain": a["chain"],
                        "title": a["symbol"] or a["token"][:10],
                        "label": a["alert_type"],
                        "detail": f"{a['dormant_count']}D / {a['freshie_count']}F "
                                  f"/ {a['whale_count']}W",
                        "usd": a["trigger_mcap"], "target": a["id"],
                        "token": a["token"]})

    if "signal" in wanted and not problems:
        for w in engine.query(
                "SELECT chain, token, wallet, kind, buy_usd, ts FROM watch_events "
                f"WHERE ts>=?{ch_sql} ORDER BY ts DESC LIMIT ?",
                (cutoff, *ch_args, per)):
            out.append({"kind": "signal", "ts": w["ts"], "chain": w["chain"],
                        "title": w["token"][:10], "label": w["kind"],
                        "detail": w["wallet"][:10] + "…", "usd": w["buy_usd"],
                        "target": w["token"], "token": w["token"],
                        "wallet": w["wallet"]})

    if wanted & {"watch_started", "watch_stopped"} and not problems:
        for t in engine.query(
                "SELECT chain, token, symbol, chat_id, started_ts, ended_ts, "
                f"active FROM watch_targets WHERE (started_ts>=? OR ended_ts>=?){ch_sql} "
                "ORDER BY started_ts DESC LIMIT ?", (cutoff, cutoff, *ch_args, per)):
            if ("watch_started" in wanted and t["started_ts"]
                    and t["started_ts"] >= cutoff):
                out.append({"kind": "watch_started", "ts": t["started_ts"],
                            "chain": t["chain"],
                            "title": t["symbol"] or t["token"][:10],
                            "label": "watch started", "detail": f"chat {t['chat_id']}",
                            "target": t["token"], "token": t["token"]})
            if ("watch_stopped" in wanted and t["ended_ts"]
                    and t["ended_ts"] >= cutoff):
                out.append({"kind": "watch_stopped", "ts": t["ended_ts"],
                            "chain": t["chain"],
                            "title": t["symbol"] or t["token"][:10],
                            "label": "watch stopped", "detail": f"chat {t['chat_id']}",
                            "target": t["token"], "token": t["token"]})

    if "scan" in wanted:
        # BOOL_ is an integer on both backends (SMALLINT on Postgres since
        # .149), so the integer spelling is the portable one. `NOT ok` on a
        # smallint is a Postgres type error.
        # A FAILED SCAN IS A STATUS, not a BOOL_ -- the ledger records
        # `running` / `done` / `failed`, so "only problems" has to ask
        # for the status rather than for `ok=0`, which is a column this
        # table does not have.
        extra = " AND status<>'done'" if problems else ""
        for s_ in engine.query(
                "SELECT chain, token, telegram_id, holders_read, "
                "CASE WHEN status='done' THEN 1 ELSE 0 END AS ok, error, "
                f"started_at AS ts FROM discovery_runs WHERE started_at>=?{ch_sql}"
                # A top-traders walk is not a scan: it read no holders, and
                # listed here it said "0 holders" beside every /scan.
                f" AND {_NOT_WALK}"
                f"{extra} ORDER BY started_at DESC LIMIT ?",
                (cutoff, *ch_args, per)):
            out.append({"kind": "scan", "ts": s_["ts"], "chain": s_["chain"],
                        "title": s_["token"][:10], "label": "scan",
                        "detail": (s_["error"] or f"{s_['holders_read'] or 0} holders")
                        if not s_["ok"] else f"{s_['holders_read'] or 0} holders",
                        "ok": bool(s_["ok"]), "target": s_["token"],
                        "token": s_["token"]})

    if "command" in wanted:
        extra = " AND ok=0" if problems else ""
        for c in engine.query(
                "SELECT telegram_id, command, chain, entity, ok, ts FROM commands "
                f"WHERE ts>=?{ch_sql}{extra} ORDER BY ts DESC LIMIT ?",
                (cutoff, *ch_args, per)):
            out.append({"kind": "command", "ts": c["ts"], "chain": c["chain"],
                        "title": f"/{c['command']}", "label": "command",
                        "detail": (c["entity"] or "")[:14] or "—",
                        "ok": bool(c["ok"]), "target": c["telegram_id"]})

    if "provider_error" in wanted:
        pv_sql, pv_args = ("", ())
        if provider:
            pv_sql, pv_args = " AND source=?", (provider,)
        for e in engine.query(
                "SELECT source, category, status, COUNT(*) AS n, "
                "MIN(ts) AS first_ts, MAX(ts) AS ts, "
                "SUM(CASE WHEN rate_limited=1 THEN 1 ELSE 0 END) AS limited "
                f"FROM api_usage WHERE ts>=? AND ok=0{ch_sql}{pv_sql} "
                "GROUP BY source, category, status ORDER BY MAX(ts) DESC LIMIT ?",
                (cutoff, *ch_args, *pv_args, per)):
            n = int(e["n"] or 0)
            word = ("RATE LIMITED" if (e.get("limited") or 0) >= max(1, n) / 2
                    else "failed")
            out.append({"kind": "provider_error", "ts": e["ts"],
                        "chain": chain, "title": e["source"],
                        "label": "provider error",
                        "detail": f"{e['category']} · {e['status'] or word}"
                                  + (f" × {n}" if n > 1 else ""),
                        "count": n, "first_ts": e["first_ts"],
                        "ok": False, "target": e["source"]})

    out.sort(key=lambda e: -(e.get("ts") or 0))
    return {"ok": True, "events": out[:limit], "links": ACTIVITY_LINKS,
            "kinds": list(ACTIVITY_KINDS),
            # What was asked for, what is actually being read, and why the
            # difference -- so an empty list can say which filter emptied
            # it instead of implying the period was quiet.
            "asked_kinds": sorted(asked),
            "reading_kinds": sorted(wanted),
            "voided": voided,
            "problem_free_kinds": sorted(PROBLEM_FREE_KINDS),
            "server_time": int(time.time())}


# ----------------------------------------------------------- performance ----

# Measured rows the matrix reads at once. Far above anything this
# the store holds, so in practice nothing is cut; it exists so that the
# page's cost stops growing with the whole history, and so that the day it
# does bite the response says which rows it described.
MATRIX_CAP = 50_000


@_safe({"ok": False, "matrix": {}})
def performance_matrix(days: int = 90, chain: str | None = None) -> dict:
    """Every signal at every horizon, in one query.

    The Performance page needs 6 horizons x N signals. Six calls to
    `signal_performance` would be six scans of the same join for the same
    rows; this is one, grouped in Python.
    """
    from data import repo
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    # `chain`, because the page has a chain tab that reached its alert list
    # and not this matrix -- so the table and the list beneath it described
    # different chains under one heading.
    ch_sql, ch_args = (" AND a.chain=?", (chain,)) if chain else ("", ())
    # BOUNDED, AND IT SAYS SO WHEN THE BOUND BITES. This pulled every
    # measured row into Python with no LIMIT, over a window the route
    # accepts up to 3,650 days of -- so the cost of the Performance page
    # grew with the whole history and nothing stopped it. The grouping
    # and the percentiles stay in Python on purpose: `_rates` is the ONE
    # place the "is 100% a 2x" arithmetic lives, and a second copy in SQL
    # is the two-places-deciding-one-fact drift CLAUDE.md records twice.
    #
    # Newest first, so a capped matrix describes the most recent
    # MATRIX_CAP measurements rather than an arbitrary slice -- and
    # `capped` travels with it, because a number computed over part of
    # the set must not be printed as if it were over all of it.
    rows = engine.query(
        "SELECT a.alert_type AS kind, p.horizon AS horizon, "
        "p.pct_change AS pct FROM alert_performance p "
        "JOIN alerts a ON a.id=p.alert_id WHERE a.triggered_at>=? AND "
        + repo.measured_sql("p") + " AND p.pct_change IS NOT NULL" + ch_sql
        + " ORDER BY a.triggered_at DESC LIMIT ?",
        (cutoff, *ch_args, MATRIX_CAP + 1)) or []
    capped = len(rows) > MATRIX_CAP
    if capped:
        rows = rows[:MATRIX_CAP]
    grouped: dict[str, dict[str, list]] = {}
    for r in rows:
        grouped.setdefault(r["kind"], {}).setdefault(r["horizon"], []).append(
            float(r["pct"]))
    matrix = {kind: {h: _rates(v) for h, v in hz.items()}
              for kind, hz in grouped.items()}

    # Pending and unreadable are reported beside the measured ones. A signal
    # with 40 alerts and 3 measurements is not a signal with 3 alerts, and only
    # this line can tell them apart.
    coverage = engine.query(
        "SELECT a.alert_type AS kind, p.status AS status, COUNT(*) AS n "
        "FROM alert_performance p JOIN alerts a ON a.id=p.alert_id "
        "WHERE a.triggered_at>=? GROUP BY a.alert_type, p.status", (cutoff,))
    cov: dict[str, dict] = {}
    for c in coverage:
        cov.setdefault(c["kind"], {})[c["status"]] = c["n"]

    return {"ok": True, "days": days, "horizons": list(HORIZONS),
            "capped": capped, "cap": MATRIX_CAP,
            "capped_why": (f"the most recent {MATRIX_CAP:,} measurements in "
                           f"this window, not all of them"
                           if capped else None),
            "matrix": matrix, "coverage": cov,
            "meaningful_sample": MEANINGFUL_SAMPLE,
            "totals": engine.query(
                "SELECT alert_type AS kind, COUNT(*) AS alerts, "
                "MIN(triggered_at) AS first_alert, MAX(triggered_at) AS "
                "last_alert FROM alerts WHERE triggered_at>=? "
                "GROUP BY alert_type", (cutoff,)),
            "note": "rates are over MEASURED alerts only; a horizon that could "
                    "not be read is excluded rather than counted as flat"}


@_safe({"ok": False, "series": []})
def alerts_over_time(days: int = 14, chain: str | None = None) -> dict:
    """Alerts per day per type, for the chart on the Alerts page.

    `chain` because the page has a chain tab and this panel did not read
    it: picking SOLANA narrowed the table and the KPIs above it and left
    the chart describing every chain, under one heading, on one page.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - days * 86400
    extra, args = ("", ())
    if chain:
        extra, args = " AND chain=?", (chain,)
    return {"ok": True, "chain": chain, "series": engine.query(
        f"SELECT (triggered_at/86400)*86400 AS day, alert_type AS kind, "
        f"COUNT(*) AS n FROM alerts WHERE triggered_at>=?{extra} "
        f"GROUP BY (triggered_at/86400)*86400, alert_type ORDER BY day",
        (cutoff, *args))}


# ---------------------------------------------------------- intelligence ----

@_safe({"ok": False})
def intelligence(limit: int = 15) -> dict:
    """Rankings, and an honest account of which ones cannot be produced yet.

    Every list here is empty until something fills the table underneath it.
    That is reported as a named gap rather than as an empty panel: an empty
    "top smart money" reads as "no wallet is smart", and the truth is usually
    "no wallet has enough trades to score".
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}

    #: Which label in `wallet_observations` stands for an axis nothing
    #: scores. Not a guess: these are the words the alert path writes.
    _AS_LABEL = {"smart_money": "smart", "bot": "bot", "kol_like": "kol",
                 "trader": "trader", "whale": "whale"}
    #: How far back the label fallback reads. Unbounded, this is a scan
    #: of every sighting ever recorded on the page somebody opens first.
    _LABEL_DAYS = 90
    _LABEL_ROWS = 4000

    # FIVE AXES, TWO QUERIES -- not ten. Asking per kind meant a scored
    # lookup and a fallback lookup each, on a page already doing sixty.
    # Both sides come back once and are partitioned here.
    #
    # FIVE OF THESE LISTS COULD NEVER FILL. Nothing in production writes
    # `wallet_scores` (`wallet_intel.refresh_trust`, kind 'trust' only,
    # had no caller and was deleted on the 2026-10-09 brief), and
    # `repo.put_score` -- which would write the others -- has no callers
    # at all. So "top smart money", "whales", "bots",
    # "kol-like" and "traders" each queried for a kind nothing has ever
    # produced, and five permanently empty panels said "no wallet has
    # enough graded history", a claim about history nobody read.
    #
    # The labels ARE recorded, on every sighting, and answering from
    # them is a weaker but honest claim: not "scored highest on this
    # axis" but "seen under this label most often". `basis` says which,
    # on every row, so the page cannot present one as the other.
    _scored: dict = {}
    for r in engine.query(
            # `s.chain`, NOT `w.chain`. The join is a LEFT one, so a
            # scored wallet with no `wallets` row came back with chain
            # NULL -- and the page builds its links from the chain, so
            # those rows rendered unclickable with a blank chain column
            # while the score they were listed for sat beside them.
            # `wallet_scores` carries the chain itself; the join is only
            # for the worth columns.
            "SELECT s.kind, s.wallet, s.score, s.computed_at, s.chain, "
            "w.worth_usd, w.worth_kind, w.tx_count FROM wallet_scores s "
            "LEFT JOIN wallets w ON w.chain=s.chain AND w.address=s.wallet "
            "WHERE s.kind IN (?,?,?,?,?) AND s.score IS NOT NULL "
            "ORDER BY s.score DESC", tuple(_AS_LABEL)) or []:
        _scored.setdefault(r["kind"], []).append(
            {**{k: v for k, v in r.items() if k != "kind"},
             "basis": "score", "sightings": None})

    _bylabel: dict = {}
    if len(_scored) < len(_AS_LABEL):
        for r in engine.query(
                "SELECT o.chain, o.wallet, o.labels, COUNT(*) AS sightings, "
                "MAX(o.observed_at) AS computed_at, w.worth_usd, "
                "w.worth_kind, w.tx_count FROM wallet_observations o "
                "LEFT JOIN wallets w ON w.chain=o.chain AND w.address=o.wallet "
                "WHERE o.labels IS NOT NULL AND o.observed_at >= ? "
                "GROUP BY o.chain, o.wallet, o.labels, w.worth_usd, "
                "w.worth_kind, w.tx_count LIMIT ?",
                (int(time.time()) - _LABEL_DAYS * 86400, _LABEL_ROWS)) or []:
            words = " ".join(str(x).lower()
                             for x in (engine.decode(r.get("labels")) or []))
            for kind, word in _AS_LABEL.items():
                if word not in words:
                    continue
                key = (r["chain"], r["wallet"])
                cur = _bylabel.setdefault(kind, {}).get(key)
                if cur:
                    # One wallet, two label sets: add the sightings
                    # rather than letting the second row replace the
                    # first with a smaller count.
                    cur["sightings"] += int(r["sightings"] or 0)
                    cur["computed_at"] = max(cur["computed_at"] or 0,
                                             r["computed_at"] or 0)
                    continue
                _bylabel[kind][key] = {
                    "chain": r["chain"], "wallet": r["wallet"],
                    # score stays NULL. A sighting count is not a score,
                    # and putting one in the score column is how "seen 3
                    # times" becomes "rated 3 out of 100".
                    "score": None, "sightings": int(r["sightings"] or 0),
                    "computed_at": r["computed_at"],
                    "worth_usd": r.get("worth_usd"),
                    "worth_kind": r.get("worth_kind"),
                    "tx_count": r.get("tx_count"), "basis": "sightings",
                }

    def top(kind: str) -> list[dict]:
        """One axis: a real score if any exists, else the sightings."""
        from services import wallet_perf as _wp
        if _scored.get(kind):
            return _wp.attach_worth_state(_scored[kind][:limit])
        rows = list((_bylabel.get(kind) or {}).values())
        rows.sort(key=lambda r: (-(r["sightings"] or 0),
                                 -(r["computed_at"] or 0)))
        # A BNB or Robinhood wallet has no portfolio source, so its blank
        # worth is a limit and not a gap. The rule lived in the rankings'
        # own enricher and nothing else applied it.
        return _wp.attach_worth_state(rows[:limit])

    profitable = engine.query(
        "SELECT chain, wallet, SUM(realised_usd) AS realised, "
        "COUNT(*) AS tokens, SUM(buys) AS buys, SUM(sells) AS sells "
        "FROM positions GROUP BY chain, wallet HAVING SUM(sells)>0 "
        "ORDER BY realised DESC LIMIT ?", (limit,))
    active = engine.query(
        "SELECT chain, wallet, COUNT(*) AS trades, MAX(ts) AS last_trade "
        "FROM trades GROUP BY chain, wallet ORDER BY trades DESC LIMIT ?",
        (limit,))
    clusters = engine.query(
        "SELECT id, chain, kind, score, confidence, size, updated_at FROM "
        "wallet_clusters ORDER BY updated_at DESC LIMIT ?", (limit,))
    relations = engine.query(
        "SELECT chain, wallet_a, wallet_b, kind, score, confidence, "
        "updated_at FROM wallet_relationships ORDER BY updated_at DESC "
        "LIMIT ?", (limit,))
    rescored = engine.query(
        "SELECT chain, wallet, kind, score, computed_at FROM wallet_scores "
        "WHERE score IS NOT NULL ORDER BY computed_at DESC LIMIT ?", (limit,))
    repeaters = engine.query(
        "SELECT aw.chain, aw.wallet, COUNT(*) AS appearances, "
        "COUNT(DISTINCT a.token) AS tokens, MAX(a.triggered_at) AS last_seen "
        "FROM alert_wallets aw JOIN alerts a ON a.id=aw.alert_id "
        "GROUP BY aw.chain, aw.wallet HAVING COUNT(*)>1 "
        "ORDER BY appearances DESC LIMIT ?", (limit,))

    # Why a list is empty, when it is. Named for the table that has to fill
    # first, because "no data" tells an operator nothing they can act on.
    gaps = []
    if not engine.scalar("SELECT COUNT(*) AS n FROM transactions", default=0):
        gaps.append("bot and arbitrage scores need per-transaction timing; "
                    "nothing writes the transactions table yet, so those "
                    "scores are absent rather than low")
    if not engine.scalar("SELECT COUNT(*) AS n FROM trades", default=0):
        gaps.append("no trades are stored yet, so profit, activity and smart "
                    "money rankings have nothing to rank")
    if not engine.scalar("SELECT COUNT(*) AS n FROM funding_edges", default=0):
        gaps.append("no funding edges are stored yet, so relationships and "
                    "clusters are empty rather than absent")
    # The gap that was missing from the list of gaps.
    if not engine.scalar("SELECT COUNT(*) AS n FROM wallet_scores "
                         "WHERE kind <> 'trust'", default=0):
        gaps.append("nothing scores the smart-money, bot, KOL, trader or "
                    "whale axes -- `wallet_scores` is written only with "
                    "'trust' -- so those five are ranked by how often a "
                    "wallet was SEEN under the label, not by a score")

    return {"ok": True,
            "smart_money": top("smart_money"), "bots": top("bot"),
            "kol_like": top("kol_like"), "traders": top("trader"),
            "whales": top("whale"),
            "profitable": profitable, "active": active,
            "clusters": clusters, "relationships": relations,
            "rescored": rescored, "repeat_signals": repeaters,
            "gaps": gaps,
            "note": "a wallet with no score was not judged low — it had too "
                    "few samples to judge at all"}


# ---------------------------------------------------------------- search ----

def token_labels(pairs: list) -> dict:
    """A token's ticker and name, from everything the store knows about it.

    Many tables record a symbol -- the token row, an alert, a
    discovery run, a watch -- and each page used to read only its own, so a
    token known by name in one place showed as a raw address in another. This
    is the one place that asks all of them, in batched reads keyed on
    (chain, token), and returns {(chain, token): {"symbol", "name"}} for the
    ones it could name. Nothing is guessed and no provider is called.
    """
    keys = [(c, norm_address(c, t)) for c, t in dict.fromkeys(pairs or [])
            if c and t]
    out: dict = {}
    if not keys:
        return out

    def batch(sql_head: str, col: str):
        todo = [k for k in keys if k not in out or not out[k].get("symbol")]
        by_chain: dict = {}
        for c, t in todo:
            by_chain.setdefault(c, []).append(t)
        # `chain=? AND col IN (...)`, never a row-value `(chain, col) IN`:
        # that form scanned the whole alerts table once per 200 tokens, under
        # the store's one lock (2026-10-21: /health took 248 s).
        for c, toks in by_chain.items():
            for i in range(0, len(toks), 200):
                chunk = toks[i:i + 200]
                try:
                    rows = engine.query(
                        f"{sql_head} WHERE chain=? AND {col} IN "
                        f"({','.join('?' for _ in chunk)})", (c, *chunk)) or []
                except Exception:                            # noqa: BLE001
                    rows = []
                for r in rows:
                    k = (r["chain"], r["token"])
                    cur = out.setdefault(k, {"symbol": None, "name": None})
                    cur["symbol"] = cur["symbol"] or r.get("symbol")
                    cur["name"] = cur["name"] or r.get("name")

    batch("SELECT chain, address AS token, symbol, name FROM tokens", "address")
    batch("SELECT DISTINCT chain, token, symbol, NULL AS name FROM alerts",
          "token")
    batch("SELECT chain, token, symbol, NULL AS name FROM discovery_runs", "token")
    # Watches carry their symbol in the live registry.
    wanted = set(keys)
    try:
        from . import watch_service
        for w in watch_service.everything()["watches"]:
            k = (w.get("chain"), norm_address(w.get("chain"), w.get("mint")))
            if k in wanted and w.get("symbol"):
                cur = out.setdefault(k, {"symbol": None, "name": None})
                cur["symbol"] = cur["symbol"] or w["symbol"]
    except Exception:                                        # noqa: BLE001
        pass
    return {k: v for k, v in out.items() if v.get("symbol") or v.get("name")}


def fill_symbols(rows, *, token_key: str = "token", chain_key: str = "chain"):
    """Give every row that names a token by address its ticker, where the
    store knows one. In place, one batched lookup, returns the rows.

    The dashboard showed raw addresses wherever a table happened not to carry
    a symbol of its own -- every scan, and any alert whose own
    row was written before the name was read -- although another table had
    the name all along. A row that already has a symbol keeps it.
    """
    if not rows:
        return rows
    need = [(r.get(chain_key), r.get(token_key)) for r in rows
            if isinstance(r, dict) and not r.get("symbol")
            and r.get(chain_key) and r.get(token_key)]
    if not need:
        return rows
    names = token_labels(need)
    for r in rows:
        if isinstance(r, dict) and not r.get("symbol") and r.get(token_key):
            v = names.get((r.get(chain_key),
                           norm_address(r.get(chain_key) or "", r.get(token_key))))
            if v and v.get("symbol"):
                r["symbol"] = v["symbol"]
    return rows


@_safe({"ok": False, "results": []})
def search(q: str, limit: int = 12) -> dict:
    """Resolve one box of text to the thing it names.

    Deliberately several small exact-or-prefix lookups rather than one clever
    query: an admin pasting a contract wants that contract, and a LIKE across
    six tables would rank it below a symbol that happens to contain the string.
    """
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    text = (q or "").strip()
    # Two characters, unless it is a number: alert #7 and a short id are both
    # one character and both real things to look up. A one-letter free-text
    # search is not, and would scan every table for nothing.
    if len(text) < 2 and not text.isdigit():
        return {"ok": True, "query": text, "results": []}
    if not text:
        return {"ok": True, "query": text, "results": []}
    out: list[dict] = []
    low = text.lower()

    def add(kind, chain, ident, label, sub, **extra):
        out.append({"kind": kind, "chain": chain, "id": ident,
                    "label": label, "sub": sub, **extra})

    looks_evm = low.startswith("0x") and len(low) == 42
    looks_hash = low.startswith("0x") and len(low) == 66
    key = low if looks_evm or looks_hash else text

    if looks_hash:
        for r in engine.query(
                "SELECT chain, wallet, token, side, usd, ts FROM trades "
                "WHERE tx_hash=? LIMIT 5", (low,)):
            add("wallet", r["chain"], r["wallet"], r["wallet"][:14] + "…",
                f"{r['side']} · tx {low[:10]}…")
        for r in engine.query(
                "SELECT chain, signer, ts FROM transactions WHERE tx_hash=? "
                "LIMIT 3", (low,)):
            if r.get("signer"):
                add("wallet", r["chain"], r["signer"], r["signer"][:14] + "…",
                    "signer of " + low[:10] + "…")
        if not out:
            # A hash we hold nothing for is SAID so, rather than silently
            # returning nothing that looks like "no such transaction".
            return {"ok": True, "query": text, "results": [],
                    "reason": "that looks like a transaction hash, and this "
                              "store holds no rows for it"}

    for r in engine.query(
            "SELECT chain, address, symbol, name, holder_count FROM tokens "
            "WHERE address=? LIMIT 6", (key,)):
        add("token", r["chain"], r["address"], r["symbol"] or r["address"][:12],
            r["name"] or "token")
    for r in engine.query(
            "SELECT chain, address, worth_usd, tx_count FROM wallets "
            "WHERE address=? LIMIT 6", (key,)):
        add("wallet", r["chain"], r["address"], r["address"][:14] + "…",
            "wallet")

    if not looks_evm and not looks_hash:
        for r in engine.query(
                "SELECT chain, address, symbol, name FROM tokens WHERE "
                "symbol=? OR symbol=? LIMIT ?", (text, text.upper(), limit)):
            add("token", r["chain"], r["address"], r["symbol"],
                r["name"] or "token")
        # Part 7: a symbol can be found from its first letters ("zc" ->
        # ZCAT). Prefix only, on `tokens` -- the alerted and scanned set,
        # hundreds of rows. Exact hits stay first; LIKE wildcards in the
        # typed text are removed so "%" cannot turn a prefix into a
        # scan-everything.
        stem = text.replace("%", "").replace("_", "").upper()
        if len(stem) >= 2 and len(out) < limit:
            have = {(o["chain"], o["id"]) for o in out}
            for r in engine.query(
                    "SELECT chain, address, symbol, name FROM tokens WHERE "
                    "UPPER(symbol) LIKE ? ORDER BY LENGTH(symbol), symbol LIMIT ?",
                    (stem + "%", limit)):
                if (r["chain"], r["address"]) not in have:
                    add("token", r["chain"], r["address"], r["symbol"],
                        r["name"] or "token")
        uname = text.lstrip("@")
        for r in engine.query(
                "SELECT telegram_id, username, command_count FROM users WHERE "
                "username=? LIMIT 5", (uname,)):
            add("user", None, r["telegram_id"], "@" + (r["username"] or ""),
                f"{r['command_count']} commands")
        if text.isdigit():
            for r in engine.query(
                    "SELECT telegram_id, username, command_count FROM users "
                    "WHERE telegram_id=? LIMIT 2", (int(text),)):
                add("user", None, r["telegram_id"],
                    "@" + (r["username"] or str(r["telegram_id"])),
                    f"{r['command_count']} commands")
            # Scans by id. The one result kind the box could not resolve:
            # a scan id typed in returned nothing, which reads as "no such
            # scan" rather than "nobody looked".
            for r in engine.query(
                    "SELECT id, chat_id, chain, token, ts, scanned, notable "
                    "FROM scan_snapshots WHERE id=? LIMIT 1", (int(text),)):
                add("scan", r["chain"], r["id"], f"scan #{r['id']}",
                    f"{r.get('notable') or 0} notable of "
                    f"{r.get('scanned') or 0}",
                    token=r.get("token"), chat_id=r.get("chat_id"))
            for r in engine.query(
                    "SELECT id, chain, token, symbol, alert_type FROM alerts "
                    "WHERE id=? LIMIT 1", (int(text),)):
                add("alert", r["chain"], r["id"],
                    f"alert #{r['id']}",
                    f"{r['alert_type']} · {r['symbol'] or r['token'][:10]}")

    # Scans of a contract somebody pasted. Same reasoning as the live-watch
    # lookup below -- what is being searched for is often the scan that was
    # just run on it.
    for r in engine.query(
            "SELECT id, chat_id, chain, token, ts, scanned, notable FROM "
            "scan_snapshots WHERE token=? ORDER BY ts DESC LIMIT 3",
            (key,)) or []:
        add("scan", r["chain"], r["id"], f"scan #{r['id']}",
            f"{r.get('notable') or 0} notable of {r.get('scanned') or 0}",
            token=r.get("token"), chat_id=r.get("chat_id"))

    # Live watches are searched too: the thing an operator is looking for is
    # often the one running right now, which may have no stored rows at all.
    try:
        from . import watch_service
        # Both records, like every other watch reader: a token the
        # radar escalated is being watched, and search saying "never
        # seen" about it is the worst version of this bug -- "nothing"
        # and "never seen" are indistinguishable to whoever pasted it.
        for w in watch_service.everything()["watches"]:
            if (w["mint"].lower() == low or
                    (w.get("symbol") or "").lower() == low):
                if not any(r["id"] == w["mint"] for r in out):
                    add("token", w["chain"], w["mint"],
                        w.get("symbol") or w["mint"][:12], "watching now")
    except Exception:
        pass

    looks_sol = not low.startswith("0x") and 32 <= len(text) <= 44

    # A contract the tokens table does not hold can still be known by name --
    # from a discovery run, a scan or an alert. Searched by its address it
    # should come back as its TICKER, and link to its page.
    if looks_evm or looks_sol:
        from audit import chains as _chains
        have = {(r["chain"], str(r["id"])) for r in out
                if r["kind"] == "token"}
        cands = [(c.key, key) for c in _chains.ALL
                 if (c.family == "solana") == bool(looks_sol)]
        scanned = [(r["chain"], r["token"]) for r in engine.query(
            "SELECT DISTINCT chain, token FROM scan_snapshots WHERE token=? "
            "LIMIT 5", (key,)) or []]
        for (c, t), v in token_labels(cands + scanned).items():
            if (c, t) not in have and t == key:
                add("token", c, t, f"${v['symbol']}" if v.get("symbol")
                    else (v.get("name") or t[:12]),
                    v.get("name") or "token")

    # Every token-shaped hit named by its ticker where any table knows one.
    names = token_labels([(r["chain"], str(r["id"])) for r in out
                          if r["kind"] == "token" and r["chain"]]
                         + [(r["chain"], r.get("token")) for r in out
                            if r["kind"] == "scan" and r.get("token")])
    for r in out:
        if r["kind"] == "token" and r["chain"]:
            v = names.get((r["chain"], str(r["id"]))) or {}
            if v.get("symbol") and not str(r["label"]).lstrip("$"):
                r["label"] = f"${v['symbol']}"
            elif v.get("symbol") and str(r["label"]).startswith(str(r["id"])[:6]):
                r["label"] = f"${v['symbol']}"
            r["symbol"] = v.get("symbol")
        elif r["kind"] == "scan" and r.get("token"):
            v = names.get((r["chain"], r["token"])) or {}
            if v.get("symbol"):
                r["sub"] = f"${v['symbol']} · {r['sub']}"
                r["symbol"] = v["symbol"]

    seen, uniq = set(), []
    for r in out:
        k = (r["kind"], r["chain"], str(r["id"]))
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    uniq = uniq[:limit]

    # §31 asks for results GROUPED by type. Grouped here rather than in the
    # page, so the ordering and the labels cannot drift from what the search
    # actually returns.
    order = ["token", "wallet", "alert", "scan", "user"]
    groups: dict = {}
    for r in uniq:
        groups.setdefault(r["kind"], []).append(r)
    return {"ok": True, "query": text, "results": uniq,
            "groups": [{"kind": k, "label": _KIND_LABELS.get(k, k),
                        "results": groups[k]}
                       for k in order if k in groups]}


_KIND_LABELS = {"token": "Tokens", "wallet": "Wallets", "alert": "Alerts",
                "scan": "Scans", "user": "Users"}


# ------------------------------------------------------------- api usage ----

@_safe({"ok": False, "series": []})
def usage_series(hours: int = 24) -> dict:
    """Calls, cache hits and failures per hour per provider."""
    if not _ready():
        return {"ok": False, "reason": "no durable store"}
    cutoff = int(time.time()) - hours * 3600
    return {"ok": True, "hours": hours, "series": engine.query(
        "SELECT (ts/3600)*3600 AS bucket, source, COUNT(*) AS calls, "
        "SUM(cache_hit) AS hits, SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS "
        "failures FROM api_usage WHERE ts>=? "
        "GROUP BY (ts/3600)*3600, source ORDER BY bucket", (cutoff,))}
