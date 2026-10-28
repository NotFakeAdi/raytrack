"""Wallet intelligence: the leaderboard, the dossier, the candidate queue.

One implementation, called by both front ends. `/wallets` in Telegram and the
dashboard's Wallet Intelligence page end here, for the reason `services/`
exists at all: two front ends is two chances to drift, and the one that drifts
is always the one nobody checked by reading a file.

Two performance rules the brief is explicit about (§35) and that shape every
query below:

**No per-row queries.** A list page must not run one profile query, one
relationship query and one performance query per wallet — at two hundred rows
that is six hundred round trips and a page that times out against Postgres
while looking fine on a local SQLite file. Everything on a list comes from the
wallet row's own rollup columns, which exist for exactly this.

**Aggregate in SQL, not in Python.** Reading ten thousand rows to count them is
the same mistake wearing a loop.

The dossier is allowed to be expensive — it is one wallet, opened deliberately.
The list is not.
"""
from __future__ import annotations

import time

from data import engine, repo, registry
from data.models import norm_address
from data.repo import safe
from intel import discovery, style, trust
from services import ordering, wallet_perf


def _now() -> int:
    return int(time.time())


# What a list page may sort by, mapped to a column that is actually indexed.
#
# An allowlist rather than string interpolation: `order_by` arrives from a
# query string, and the alternative is a SQL injection with a friendly name.
ORDERS = {
    "discovery": "w.discovery_value DESC NULLS LAST",
    "signals": "w.discovery_count DESC NULLS LAST",
    "tokens": "w.unique_tokens DESC NULLS LAST",
    "best_signal": "w.best_signal DESC NULLS LAST",
    "avg_signal": "w.avg_signal DESC NULLS LAST",
    "worth": "w.worth_usd DESC NULLS LAST",
    "capital": "w.observed_capital DESC NULLS LAST",
    "recent": "w.last_observed_ts DESC NULLS LAST",
    "discovered": "w.first_observed_ts DESC NULLS LAST",
    "trades": "p.trade_count DESC NULLS LAST",
    "bot": "b.score DESC NULLS LAST",
    "smart_money": "sm.score DESC NULLS LAST",
    "status": "s.changed_at DESC NULLS LAST",
}
DEFAULT_ORDER = "discovery"

# Above this on the automation score a wallet is hidden from the ordinary
# intelligence views (§7). Not deleted, and not hidden from a search for it by
# address -- an investigation into a bot is a real thing somebody does.
BOT_HIDDEN_FROM = 60.0

# Every filter the wallet list understands, named once.
#
# §25 is the reason this is a function rather than eighty lines inside
# `leaderboard`: the export MUST return the same wallets the screen counted,
# and the only way that survives a later edit is for both to build their WHERE
# from this. A second filter implementation behind the download button is the
# classic way an export quietly stops matching the page.
FILTER_KEYS = ("chain", "status", "source", "search", "min_observations",
               "min_tokens", "min_signal", "min_discovery", "max_bot",
               "exclude_bots", "since_ts", "until_ts", "quality",
               "min_worth", "tracked")


def _filters(f: dict) -> tuple[str, list]:
    """Turn the filter dict into one WHERE clause and its arguments."""
    where = ["1=1"]
    args: list = []

    if f.get("chain"):
        where.append("w.chain = ?")
        args.append(f["chain"])
    if f.get("min_observations"):
        where.append("COALESCE(w.discovery_count,0) >= ?")
        args.append(f["min_observations"])
    if f.get("min_tokens"):
        where.append("COALESCE(w.unique_tokens,0) >= ?")
        args.append(f["min_tokens"])
    if f.get("min_signal") is not None:
        where.append("COALESCE(w.best_signal,0) >= ?")
        args.append(f["min_signal"])
    if f.get("min_discovery") is not None:
        # In SQL, not in Python afterwards. Filtering a page of fifty in the
        # caller returns "3 of 5000 match" when the truth is "3 of the first
        # fifty" -- which is exactly the incomplete export §25 forbids.
        where.append("w.discovery_value >= ?")
        args.append(f["min_discovery"])
    if f.get("since_ts"):
        where.append("COALESCE(w.last_observed_ts,0) >= ?")
        args.append(f["since_ts"])
    if f.get("until_ts"):
        where.append("COALESCE(w.first_observed_ts,0) <= ?")
        args.append(f["until_ts"])
    if f.get("quality"):
        # TWO COLUMNS, TWO VOCABULARIES, and the filter only knew one.
        # `wallets.data_quality` is written as 'exact' or 'partial';
        # `wallet_profiles.quality` as 'none'/'thin'/'ok'/'partial'.
        # The CELL already renders `data_quality ?? quality`, so the
        # screen showed words -- ok, thin -- that the filter could
        # never match: two of its four options returned nothing, every
        # time, whatever was in the table.
        #
        # COALESCE in the same order the cell displays them, so the
        # filter and the column it filters agree by construction. The
        # join is already in `_JOINS`.
        where.append("COALESCE(w.data_quality, p.quality) = ?")
        args.append(f["quality"])
    if f.get("search"):
        where.append("w.address LIKE ?")
        args.append(f"%{f['search']}%")
    if f.get("min_worth") is not None:
        # Part 19's WHALE: a stored worth at or over the floor. A wallet whose
        # worth was never read is left out rather than counted as poor --
        # this is a filter FOR whales, and unknown is not one.
        where.append("w.worth_usd >= ?")
        args.append(f["min_worth"])
    if f.get("tracked"):
        # TRACKED lives in the webhook list, not in wallet_status, so it is
        # an address set rather than a status value -- and it is the set the
        # webhook STREAMS (`personal`), the one Candidates' Tracked tab reads
        # (`_tracked_rows`). This read `store.py`, the old registry nobody
        # chose, so the Wallets filter and its export disagreed with that tab.
        try:
            import personal as _tracked
            addrs = sorted(_tracked.tracked_addresses("solana"))
        except Exception:                                    # noqa: BLE001
            addrs = []
        if addrs:
            marks = ",".join("?" for _ in addrs)
            where.append(f"w.chain = 'solana' AND w.address IN ({marks})")
            args += addrs
        else:
            where.append("1=0")
    if f.get("status"):
        if f["status"] == "OBSERVED":
            # The default is absence, so "observed" means "no row, or a row
            # that says so". Filtering on the column alone would return the
            # handful explicitly set back to OBSERVED and none of the rest.
            where.append("(s.status IS NULL OR s.status = 'OBSERVED')")
        else:
            where.append("s.status = ?")
            args.append(f["status"])
    if f.get("source"):
        where.append("EXISTS (SELECT 1 FROM wallet_observations o "
                     "WHERE o.chain=w.chain AND o.wallet=w.address "
                     "AND o.source=?)")
        args.append(f["source"])

    # Machinery. A wallet with NO bot score is kept: unscored is not the same
    # as clean, and dropping the wallets nobody has examined would silently
    # turn every ranking into a list of well-studied wallets.
    cap = f.get("max_bot")
    if cap is None and f.get("exclude_bots"):
        cap = BOT_HIDDEN_FROM
    if cap is not None:
        where.append("(b.score IS NULL OR b.score < ?)")
        args.append(cap)

    # Only wallets we have actually observed. The `wallets` table also holds
    # rows written by enrichment and scans that never produced a sighting, and
    # a discovery leaderboard listing wallets we never discovered anything
    # about is a list of addresses.
    where.append("COALESCE(w.discovery_count,0) > 0")
    return " AND ".join(where), args


# The joins every filtered read needs. Written once so the count query and the
# row query cannot join differently and disagree about the total.
_JOINS = (
    "FROM wallets w "
    "LEFT JOIN wallet_status s ON s.chain=w.chain AND s.wallet=w.address "
    "LEFT JOIN wallet_profiles p ON p.chain=w.chain AND p.wallet=w.address "
    "LEFT JOIN wallet_scores b ON b.chain=w.chain AND b.wallet=w.address "
    "AND b.kind='bot' "
    "LEFT JOIN wallet_scores sm ON sm.chain=w.chain AND sm.wallet=w.address "
    "AND sm.kind='smart_money' "
)


#: Whether an automation score has ever been written, cached. The
#: answer flips at most once in the product's life -- the day a scorer
#: lands -- and `test_the_leaderboard_is_one_query_not_one_per_wallet`
#: holds that route to three queries, which is a budget worth keeping
#: rather than spending on a constant.
_BOT_SCORED: dict = {"at": 0.0, "value": None}
_BOT_SCORED_TTL = 300.0


@safe(False)
def bot_scores_exist() -> bool:
    """Has anything ever written an automation score?

    `repo.put_score` is the function that would, and it has no callers
    -- nothing in production writes `wallet_scores` at all (the one
    other writer, `refresh_trust`, wrote only kind 'trust', had no caller
    and was deleted on the 2026-10-09 brief). So every control resting on
    `b.kind='bot'` (the
    AUTOMATED sort, the "show bots" checkbox, the "Bot <=" ceiling, and
    `exclude_bots` on every ranking) filters on a column that is
    empty in every row, in every deployment, always.

    Checked rather than assumed, so the day a scorer does land the
    controls come back on by themselves.
    """
    now = _now()
    if (_BOT_SCORED["value"] is not None
            and now - _BOT_SCORED["at"] < _BOT_SCORED_TTL):
        return bool(_BOT_SCORED["value"])
    got = bool(engine.scalar(
        "SELECT 1 AS n FROM wallet_scores WHERE kind='bot' LIMIT 1",
        default=0))
    _BOT_SCORED["at"], _BOT_SCORED["value"] = now, got
    return got


def bot_note(exclude_bots: bool, max_bot=None) -> str:
    """One sentence about the automation filter, told truthfully.

    It used to say "Wallets scoring 60+ on automation are hidden",
    which describes a filter doing work. Nothing writes those scores,
    so nothing was ever hidden -- the sentence claimed a judgement that
    had not happened, which is the one thing this codebase is most
    careful about elsewhere.
    """
    if not bot_scores_exist():
        return ("Nothing scores wallets for automation yet, so this "
                "filter has no effect: no wallet is hidden by it and "
                "none is marked automated. That is a gap in what we "
                "measure, not a finding that every wallet is clean.")
    if exclude_bots or max_bot is not None:
        floor = max_bot if max_bot is not None else BOT_HIDDEN_FROM
        return (f"Wallets scoring {floor:.0f}+ on automation are hidden. "
                "A wallet with no automation score is still shown - "
                "unscored is not the same as clean.")
    return "Automated wallets are included."


@safe({"rows": [], "total": 0})
def leaderboard(*, limit: int = 50, offset: int = 0, chain: str | None = None,
                status: str | None = None, order_by: str = DEFAULT_ORDER, order_dir: str = "desc",
                min_observations: int | None = None,
                min_tokens: int | None = None,
                min_signal: float | None = None,
                min_discovery: float | None = None,
                max_bot: float | None = None,
                exclude_bots: bool = False,
                since_ts: int | None = None,
                until_ts: int | None = None,
                quality: str | None = None,
                source: str | None = None,
                search: str | None = None,
                min_worth: float | None = None,
                tracked: bool = False) -> dict:
    """The ranked wallet list, in one query plus one count.

    Joined to `wallet_status` rather than subqueried per row, and LEFT joined
    so the wallets with no status row — which is most of them, because
    OBSERVED is not written — are still returned. An INNER join here would
    produce a leaderboard containing only the wallets somebody had already
    triaged, which is the opposite of a discovery queue.

    The count is taken over the SAME clause and the SAME joins as the rows, so
    "42 wallets match" is a statement about the filter rather than about the
    page size.
    """
    f = {"chain": chain, "status": status, "source": source, "search": search,
         "min_observations": min_observations, "min_tokens": min_tokens,
         "min_signal": min_signal, "min_discovery": min_discovery,
         "max_bot": max_bot, "exclude_bots": exclude_bots,
         "since_ts": since_ts, "until_ts": until_ts, "quality": quality,
         "min_worth": min_worth, "tracked": tracked}
    clause, args = _filters(f)
    order = ordering.clause(ORDERS, order_by, DEFAULT_ORDER, order_dir)

    rows = engine.query(
        f"SELECT w.chain, w.address, w.worth_usd, w.worth_kind, "
        f"w.discovery_count, w.unique_tokens, w.unique_alerts, w.alert_types, "
        f"w.best_signal, w.avg_signal, w.discovery_value, w.observed_capital, "
        f"w.first_observed_ts, w.last_observed_ts, w.data_quality, "
        f"w.tx_count, w.tx_count_exact, "
        f"COALESCE(s.status,'OBSERVED') AS status, s.changed_at AS status_at, "
        f"p.quality AS quality, p.trade_count AS trade_count, "
        f"b.score AS bot_score, sm.score AS smart_money_score "
        f"{_JOINS}"
        f"WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?",
        tuple(args) + (limit, offset)) or []

    total = engine.one(
        f"SELECT COUNT(*) AS n {_JOINS} WHERE {clause}", tuple(args)) or {}

    for r in rows:
        r["alert_types"] = engine.decode(r.get("alert_types")) or []
    return {"rows": rows, "total": total.get("n", 0),
            "limit": limit, "offset": offset, "order_by": order_by,
            "filters": {k: f.get(k) for k in FILTER_KEYS},
            "bot_note": bot_note(exclude_bots, max_bot),
            # Whether the control can do ANYTHING, so the page can grey
            # it out instead of offering a filter with no column behind
            # it. See `bot_scores_exist`.
            "bot_scored": bot_scores_exist()}


@safe({})
def discovery_stats(chain: str, wallet: str) -> dict:
    """The inputs the discovery score reads, in one query each.

    Kept apart from `score()` so the arithmetic can be tested against fixed
    numbers without a database, which is how every other scorer here is
    tested and why they can be trusted at all.
    """
    addr = norm_address(chain, wallet)
    base = engine.one(
        "SELECT COUNT(*) AS observations, COUNT(DISTINCT token) AS unique_tokens, "
        "AVG(signal_score) AS avg_signal, MAX(signal_score) AS best_signal, "
        "MAX(observed_at) AS last_ts, MIN(observed_at) AS first_ts "
        "FROM wallet_observations WHERE chain=? AND wallet=?",
        (chain, addr)) or {}

    # Outcomes, from the alerts this wallet was actually in. LEFT-joined
    # through alert_performance, which is where the market side already lives
    # -- a second outcome store would be a second answer to "did it work".
    # Peak and drawdown are running values on `alerts`, not per-horizon rows --
    # checked rather than assumed, because a column that does not exist makes
    # the whole aggregate return nothing and the wallet look ungraded.
    graded = engine.one(
        "SELECT COUNT(*) AS graded, "
        "SUM(CASE WHEN ap.pct_change > 0 THEN 1 ELSE 0 END) AS wins, "
        "AVG(ap.pct_change) AS avg_change "
        "FROM wallet_observations o "
        "JOIN alert_performance ap ON ap.alert_id = o.alert_id "
        "WHERE o.chain=? AND o.wallet=? AND " + repo.measured_sql("ap") + " "
        "AND ap.pct_change IS NOT NULL", (chain, addr)) or {}
    peaks = engine.one(
        "SELECT MAX(a.peak_roi_pct) AS best_peak, "
        "AVG(a.peak_roi_pct) AS avg_peak, "
        "MIN(a.max_drawdown_pct) AS worst_drawdown "
        "FROM wallet_observations o JOIN alerts a ON a.id = o.alert_id "
        "WHERE o.chain=? AND o.wallet=?", (chain, addr)) or {}

    bot = engine.one(
        "SELECT score FROM wallet_scores WHERE chain=? AND wallet=? AND kind='bot'",
        (chain, addr)) or {}

    # v35: the wallet's OWN realised trading, where the ledger can see it
    # (tracked, or history-backfilled). Only closed positions whose buys AND
    # sells were priced: a bag with no known cost "realises" 0.0 in the
    # position row, and counting that as a breakeven would grade a wallet on
    # trades nobody could price.
    realised = engine.one(
        "SELECT COUNT(*) AS closed, "
        "SUM(CASE WHEN p.realised_usd > 0 THEN 1 ELSE 0 END) AS wins, "
        "SUM(p.realised_usd) AS total FROM positions p "
        # `+`: the wallet's own key, never the chain-wide closed index
        # (wallet_perf._positions, .561).
        "WHERE p.chain=? AND p.wallet=? AND +p.closed_ts IS NOT NULL "
        "AND p.sells > 0 AND EXISTS (SELECT 1 FROM trades t WHERE "
        "t.chain=p.chain AND t.wallet=p.wallet AND t.token=p.token AND "
        "t.side='buy' AND t.usd IS NOT NULL) AND EXISTS (SELECT 1 FROM "
        "trades t WHERE t.chain=p.chain AND t.wallet=p.wallet AND "
        "t.token=p.token AND t.side='sell' AND t.usd IS NOT NULL)",
        (chain, addr)) or {}

    last_ts = base.get("last_ts")
    return {
        "observations": base.get("observations") or 0,
        "unique_tokens": base.get("unique_tokens") or 0,
        "avg_signal": base.get("avg_signal"),
        "best_signal": base.get("best_signal"),
        "first_ts": base.get("first_ts"),
        "last_ts": last_ts,
        "days_since_last": (None if not last_ts
                            else round((_now() - last_ts) / 86400.0, 1)),
        "graded": graded.get("graded") or 0,
        "wins": graded.get("wins") or 0,
        "avg_change": graded.get("avg_change"),
        "best_peak": peaks.get("best_peak"),
        # AVG, and named AVG. The brief asks for a median and this is not one:
        # a true median needs the rows, which is affordable on one dossier and
        # is a per-row query on a leaderboard. `median_peak` is computed in the
        # dossier where the rows are already read, and a card that has only
        # this one says average.
        "avg_peak": peaks.get("avg_peak"),
        "worst_drawdown": peaks.get("worst_drawdown"),
        "bot_score": bot.get("score"),
        "realised_closed": realised.get("closed") or 0,
        "realised_wins": realised.get("wins") or 0,
        "realised_usd": realised.get("total"),
    }


@safe(None)
def refresh_discovery(chain: str, wallet: str) -> dict | None:
    """Score one wallet and write the result onto its registry row.

    Stored so the leaderboard can sort on it without scoring ten thousand
    wallets per page load. The detail — every part, and what was missing — is
    stored beside it, because a number whose reasoning is not available is a
    number nobody can argue with.
    """
    stats = discovery_stats(chain, wallet)
    d = discovery.score(stats)
    rec = discovery.recommend(stats, d)
    # `recommended` AS A COLUMN as well as inside the detail. The Suggested
    # tab is "which wallets does the system put forward", and that test
    # lived only inside a JSON blob -- so listing five of them meant
    # selecting every scored wallet in the store with its blob attached and
    # decoding all of them in Python, and the count beside the tab did it a
    # second time. The blob stays: it carries WHY, which is the part nobody
    # can argue with. This is the same fact, in a form SQL can filter on.
    engine.execute(
        "UPDATE wallets SET discovery_value=?, discovery_detail=?, "
        "recommended=?, discovery_computed_at=? WHERE chain=? AND address=?",
        (d.value, engine.encode({"score": d.as_dict(), "recommend": rec}),
         1 if (rec or {}).get("recommended") else 0,
         _now(), chain, norm_address(chain, wallet)), write=True)
    return {"score": d.as_dict(), "recommend": rec, "stats": stats}


@safe(0)
def refresh_all_discovery(limit: int = 2000, stale_after: int = 3600) -> int:
    """Rescore the wallets whose score is missing or old.

    Bounded and staleness-filtered rather than "everything, every time": this
    is called from the minute worker, and a full rescore of every wallet the
    bot has ever seen would grow without limit and eventually be the most
    expensive thing it does.
    """
    cutoff = _now() - stale_after
    rows = engine.query(
        "SELECT chain, address FROM wallets "
        "WHERE COALESCE(discovery_count,0) > 0 "
        "AND (discovery_computed_at IS NULL OR discovery_computed_at < ?) "
        "ORDER BY COALESCE(discovery_computed_at,0) ASC LIMIT ?",
        (cutoff, limit)) or []
    n = 0
    for r in rows:
        if refresh_discovery(r["chain"], r["address"]):
            n += 1
    return n


@safe(None)
@safe(None)
def categorise(report: dict) -> dict | None:
    """The owner's category for a wallet on its own, for /walletcheck (.200).

    Asked for with a screenshot of a /walletcheck card: "needs to add the tag
    of category ... see trading history and find if its dormant, etc. or a
    freshie, or a whale or rich etc. Like we have on dashboard and telegram."

    The rule is NOT restated here. `wallet_discovery` owns the owner's bands
    (whale $100K+, rich $20K-$100K, crossed with dormant/freshie) and both
    Discovery and the dashboard read them from there; a second copy in this
    module is the drift the repo keeps writing rules about. This function only
    translates what /walletcheck knows into the shape `category_of` reads.

    Two differences from a scan holder, both stated rather than papered over:

    * A scan measures dormancy as the gap BEFORE the buy it is reporting.
      There is no buy here, so the gap is from the wallet's last activity to
      now -- the same question ("has this wallet gone quiet") asked of the
      present. Unknown last-activity is not a quiet wallet: no `lastTxTs`
      means no dormancy claim at all.
    * "Freshie" on a scan means this token was the wallet's first ever action.
      Off a scan it can only mean the wallet itself is new, so it is claimed
      only from a first-seen inside the same window, and never from a wallet
      whose history was not fully read (`txExact` False) -- an unread past is
      not a short one.
    """
    from services import wallet_discovery as wd
    if not isinstance(report, dict):
        return None

    largest = None
    for p in (report.get("positions") or []):
        try:
            v = float(p.get("usd"))
        except (TypeError, ValueError):
            continue
        if largest is None or v > largest:
            largest = v

    now = int(time.time())
    last = report.get("lastTxTs")
    first = report.get("firstTxTs")
    gap_days = ((now - int(last)) / 86400.0) if last else None
    # An unread history is not a short one, so a wallet whose past was cut by
    # the page budget is never called fresh.
    fresh = bool(first and report.get("txExact") is not False
                 and (now - int(first)) / 86400.0 <= FRESH_WALLET_DAYS)

    metrics = {
        "usd": largest,
        "scan": {
            "worth_usd": report.get("usdTotal"),
            "stable_usd": report.get("stableUsd"),
            "position_usd": largest,
            "dormant_gap_days": gap_days,
            "first_ever_action": fresh,
        },
    }
    category = wd.category_of([], metrics)
    if not category:
        return None
    tier = wd.size_tier(metrics)
    return {
        "category": category,
        "groups": wd.groups_of(category),
        "size_basis": tier[1] if tier else None,
        "size_usd": tier[2] if tier else None,
        "quiet_days": round(gap_days) if gap_days is not None else None,
        "fresh": fresh,
    }


# A wallet whose whole history is this recent is new in its own right. Longer
# than a scan's "first ever action" because that question is about one token
# and this one is about the wallet.
FRESH_WALLET_DAYS = 30


def stored_record(chain: str, wallet: str) -> dict | None:
    """What RayTrack already holds on one wallet, for /walletcheck. Part 41.

    Stored reads only. /walletcheck has already spent its provider calls on
    the live read; this is the other half the dashboard's wallet page shows
    and the Telegram card did not -- whether the bot has met this wallet,
    where it stands in the lifecycle, and whether it is tracked or watched.
    None when the store cannot be read, which the card renders as nothing
    rather than as "not in RayTrack".
    """
    addr = norm_address(chain, wallet)
    row = engine.one(
        "SELECT unique_tokens, unique_alerts, first_observed_ts, "
        "last_observed_ts, discovery_value, data_quality, best_signal "
        "FROM wallets WHERE chain=? AND address=?", (chain, addr)) or {}
    st = registry.status_of(chain, addr)
    watcher = registry.get_watcher(chain, addr)
    # Tracked = the webhook streams it (`personal`), not "in the old
    # store.py registry". A personal list carries no tier: a name somebody
    # chose is not a rating.
    tier = None
    if chain == "solana":
        try:
            import personal as _tracked
            tracked = addr in _tracked.tracked_addresses("solana")
        except Exception:                                    # noqa: BLE001
            tracked = False
    else:
        tracked = False
    return {
        "known": bool(row) or not st.get("default") or bool(watcher) or tracked,
        "status": st.get("status"),
        "tracked": tracked, "tier": tier,
        "watcher": (watcher or {}).get("status"),
        "tokens": row.get("unique_tokens"),
        "alerts": row.get("unique_alerts"),
        "discovery_value": row.get("discovery_value"),
        "data_quality": row.get("data_quality"),
        "best_signal": row.get("best_signal"),
        "first_observed_ts": row.get("first_observed_ts"),
        "last_observed_ts": row.get("last_observed_ts"),
        "ledger": _ledger_summary(chain, addr),
    }


def _ledger_summary(chain: str, addr: str) -> dict | None:
    """The wallet page's money, in the few lines a Telegram card has room for.

    v35. /walletcheck IS an explicit investigation, so it queues the bounded
    history backfill at priority 1 -- one row, deduplicated, run by the worker
    after the card is sent, never inside it. What is printed is what the
    store holds NOW, from the same ledger, the same holdings reconciliation
    and the same horizon rules the wallet page uses -- `wallet_terminal` is
    the only reader, so the card and the page cannot disagree about a number.
    """
    try:
        from services import wallet_backfill as wb
        from services import wallet_ledger as wl
        from services import wallet_terminal as wt
        job = wb.request(chain, addr, priority=1, reason="/walletcheck",
                         requested_by="telegram")
        book, port = wt.book_for(chain, addr)
        prof = wt.profile(chain, addr, book, port)
        mode = prof.get("coverage_mode")
        hz = wl.horizons(book, wanted=("30d", "60d"),
                         observed_from=wt._observed_from(prof, book),
                         history_complete=wt.history_complete(prof))
        t = book.get("totals") or {}
        # The SAME canonical holdings the wallet page shows: balance-led,
        # costed from the ledger, with the reconciliation that explains any
        # gap between them (v36). The card and the page cannot disagree about
        # what a wallet holds, because they no longer compute it separately.
        canon = wl.holdings(book, limit=3, **wt.balances_of(port))
        top = canon["rows"]
        rec = wt.reconcile(chain, addr, book, port,
                           wt._reported_record(chain, addr), prof, canon,
                           hz.get("30d"))
        fund = engine.one(
            "SELECT src, asset, amount, usd, ts, is_exchange FROM funding_edges "
            "WHERE chain=? AND dst=? ORDER BY ts ASC LIMIT 1", (chain, addr))
        dorm = wt.dormant(chain, addr, book)
        fresh = wt.freshie(chain, addr, book, prof,
                           wt.discovery(chain, addr, None))

        def period(h):
            h = h or {}
            return {"state": h.get("state"), "realised_usd": h.get("realised_usd"),
                    "win_rate": h.get("win_rate"),
                    "trades": (h.get("buys") or 0) + (h.get("sells") or 0),
                    "sells": h.get("sells") or 0,
                    "days_covered": h.get("days_covered")}

        return {
            "mode": mode,
            "holding_verified": wt._holding_verified(mode, port),
            "trades": t.get("trades") or 0,
            "realised_usd": t.get("realised_usd"),
            "unrealised_usd": t.get("unrealised_usd"),
            "value_usd": t.get("value_usd"),
            "open_positions": t.get("open_positions"),
            "h30": period(hz.get("30d")), "h60": period(hz.get("60d")),
            "top": [{"symbol": r.get("symbol"), "value_usd": r.get("value_usd"),
                     "unrealised_pct": r.get("unrealised_pct"),
                     "cost_state": r.get("cost_state")} for r in top],
            "holdings_source": canon.get("source"),
            "holdings_counts": canon.get("counts"),
            "statements": [x["text"] for x in rec["statements"]][:2],
            "first_funding": fund,
            "dormant": ({"gap_seconds": dorm.get("gap_seconds"),
                         "woke": dorm.get("reactivated_at"),
                         "verdict": dorm.get("verdict")}
                        if dorm.get("applies") else None),
            "fresh": ({"funding_to_first_trade_seconds":
                       fresh.get("funding_to_first_trade_seconds"),
                       "first_buy": fresh.get("first_buy")}
                      if fresh.get("applies") else None),
            "backfill": {"state": job.get("state"),
                         "provider": job.get("provider"),
                         "tx_seen": job.get("tx_seen"),
                         "coverage_start_ts": job.get("coverage_start_ts"),
                         "requeued": job.get("requeued")},
        }
    except Exception as e:                                   # noqa: BLE001
        print("[walletcheck ledger]", type(e).__name__, str(e)[:120])
        return None


# Part 19: the lifecycle tabs, and the explicit status each one lists. The
# counts beside the tabs come from the SAME definitions, so a tab can never
# say 12 while its list shows 3.
#
# TRACKED is not a registry status. It is the bot's webhook list -- a
# different store (`personal`, what the webhook streams), Solana only -- so
# it gets its own branch in `_candidate_rows` and its own count, both from
# that store.
CANDIDATE_TABS = {"suggested": None, "all": None, "candidate": "CANDIDATE",
                  "approved": "REVIEWED", "watcher": "WATCHER",
                  "tracked": "TRACKED",
                  "ignored": "IGNORED", "snoozed": "SNOOZED"}


def _tracked_rows(limit: int, chain: str | None) -> list:
    """The webhook-tracked wallets, as candidate rows. Every tracked address
    is a row, with or without a `wallets` record -- a count of 84 over a list
    of 60 is exactly the drift Part 19 forbids.

    "Tracked" is what somebody is personally tracking now (`personal`), the
    same set the webhook streams -- not the old default registry, which
    nobody chose. Aggregate only: an admin view, naming no owner."""
    if chain and chain != "solana":
        return []
    try:
        import personal as _tracked
        addrs = sorted(_tracked.tracked_addresses("solana"))
    except Exception:                                        # noqa: BLE001
        return []
    if not addrs:
        return []
    marks = ",".join("?" for _ in addrs)
    found = {r["address"]: r for r in (engine.query(
        "SELECT w.chain, w.address, w.discovery_value, w.discovery_detail, "
        "w.discovery_count, w.unique_tokens, w.best_signal, w.avg_signal, "
        "w.worth_usd, w.last_observed_ts, "
        # `registry.status_of`'s rule, in SQL: a snooze that has run out is
        # not a snooze. The join printed SNOOZED for ever while the batched
        # read below (and every single read) said OBSERVED.
        "CASE WHEN s.status='SNOOZED' AND COALESCE(s.snoozed_until,0) < ? "
        "THEN 'OBSERVED' ELSE COALESCE(s.status,'OBSERVED') END AS status "
        "FROM wallets w "
        "LEFT JOIN wallet_status s ON s.chain=w.chain AND s.wallet=w.address "
        f"WHERE w.chain='solana' AND w.address IN ({marks})",
        (int(time.time()), *addrs)) or [])}
    # ONE status read for every tracked address with no `wallets` row. It
    # was `registry.status_of` per address -- a query per row on a list the
    # owner keeps adding to.
    missing = [a for a in addrs if a not in found]
    status = registry.statuses_of("solana", missing) if missing else {}
    rows = []
    for a in addrs:
        r = found.get(a)
        if r is None:
            r = {"chain": "solana", "address": a, "discovery_value": None,
                 "discovery_detail": None, "discovery_count": None,
                 "unique_tokens": None, "best_signal": None,
                 "avg_signal": None, "worth_usd": None,
                 "last_observed_ts": None,
                 "status": status.get(a, registry.DEFAULT_STATUS)}
        rows.append(r)
    rows.sort(key=lambda r: (r.get("discovery_value") is None,
                             -(r.get("discovery_value") or 0)))
    return rows if limit <= 0 else rows[:limit]


def _candidate_rows(limit: int, tab: str, chain: str | None,
                    scan_all: bool = False) -> list:
    if tab == "tracked":
        return _tracked_rows(0 if scan_all else limit, chain)
    sql, args = _candidate_sql(tab, chain)
    if scan_all:
        return engine.query(sql, tuple(args)) or []
    return engine.query(sql + " LIMIT ?", (*args, limit)) or []


def _candidate_sql(tab: str, chain: str | None, *, count: bool = False,
                   pending: bool = False) -> tuple[str, list]:
    """The one query behind every lifecycle tab, and behind its count.

    `count` swaps the select list for a COUNT and drops the ORDER BY -- the
    WHERE is identical, which is the whole point of building both here.
    `pending` narrows it to the rows whose `recommended` column has not been
    filled yet, which is the only set either side still has to decode.
    """
    status = CANDIDATE_TABS.get(tab)
    where, args = [], []
    if status:
        # An explicit status is the list, whether or not discovery scored it.
        where.append("s.status = ?")
        args.append(status)
    else:
        where.append("w.discovery_value IS NOT NULL")
        # Already triaged is not a suggestion. A wallet somebody ignored
        # coming back on the queue every hour is how a queue becomes noise.
        where.append("COALESCE(s.status,'OBSERVED') IN "
                     + ("('OBSERVED','INTERESTING')" if tab == "suggested"
                        else "('OBSERVED','INTERESTING','CANDIDATE')"))
        if tab == "suggested" and pending:
            where.append("w.recommended IS NULL")
        elif tab == "suggested" and count:
            where.append("w.recommended = 1")
        elif tab == "suggested":
            # THE RECOMMENDATION, IN SQL. This test lived only inside
            # `discovery_detail`, which is JSON -- so showing five
            # suggestions meant selecting EVERY scored wallet in the store
            # with its blob attached and decoding all of them in Python,
            # and the count beside the tab paid it a second time.
            #
            # NULL is not excluded: it means "scored before this column
            # existed", and the one-time backfill fills those. Reading it
            # as "not recommended" would empty the tab on the deploy that
            # introduced the column.
            where.append("(w.recommended = 1 OR w.recommended IS NULL)")
    if chain:
        where.append("w.chain = ?")
        args.append(chain)
    cols = ("COUNT(*) AS n" if count else
            "w.discovery_detail" if pending else
            "w.chain, w.address, w.discovery_value, w.discovery_detail, "
            "w.discovery_count, w.unique_tokens, w.best_signal, w.avg_signal, "
            "w.worth_usd, w.last_observed_ts, "
            "COALESCE(s.status,'OBSERVED') AS status")
    sql = (f"SELECT {cols} FROM wallets w "
           "LEFT JOIN wallet_status s ON s.chain=w.chain AND s.wallet=w.address "
           f"WHERE {' AND '.join(where)}")
    if not count:
        sql += (" ORDER BY CASE WHEN w.discovery_value IS NULL THEN 1 ELSE 0 "
                "END, w.discovery_value DESC")
    return sql, args



def _candidate_count(chain: str | None, tab: str) -> int:
    """How many rows a tab lists, from the SAME WHERE the list uses.

    Built from `_candidate_sql` rather than from a clause written out again:
    a count and a list that do not share a WHERE cannot agree, and this pair
    has to agree -- the number is printed ON the tab the list opens behind.

    The one row that needs care is a wallet scored before the `recommended`
    column existed. The list admits those (`recommended IS NULL`) and tests
    them in Python, because reading an unfilled column as "not recommended"
    would empty the tab on the deploy that added it. So the count does the
    same: the filled rows in SQL, and the unfilled ones -- normally none,
    since the one-time backfill runs at boot -- decoded exactly as the list
    decodes them. Counting them as recommended instead would print a number
    larger than the list beneath it.
    """
    sql, args = _candidate_sql(tab, chain, count=True)
    n = int(engine.scalar(sql, tuple(args), default=0) or 0)
    if tab != "suggested":
        return n
    pend, pargs = _candidate_sql(tab, chain, pending=True)
    for r in engine.query(pend, tuple(pargs)) or []:
        if (((engine.decode(r.get("discovery_detail")) or {})
                .get("recommend") or {}).get("recommended")):
            n += 1
    return n


@safe({})
def candidate_counts(chain: str | None = None) -> dict:
    """How many wallets each lifecycle tab lists, by the tab's own rule."""
    out: dict = {}
    # COUNTED IN SQL, both of them. This selected every scored wallet in the
    # store -- rows, JSON blobs and all -- and counted them in Python, to
    # print two numbers above a list of five. `recommended` is a column now
    # (`refresh_discovery` writes it), so the database can answer.
    out["all"] = _candidate_count(chain, "all")
    out["suggested"] = _candidate_count(chain, "suggested")
    where, args = "", ()
    if chain:
        where, args = " WHERE chain = ?", (chain,)
    by_status = {r["status"]: r["n"] for r in (engine.query(
        f"SELECT status, COUNT(*) AS n FROM wallet_status{where} GROUP BY status",
        args) or [])}
    for tab, status in CANDIDATE_TABS.items():
        if status and tab != "tracked":
            out[tab] = by_status.get(status, 0)
    out["tracked"] = len(_tracked_rows(0, chain))
    return out


@safe([])
def candidates(limit: int = 50, include_recommended_only: bool = True,
               tab: str | None = None, chain: str | None = None) -> list:
    """Wallets worth a person's attention, with the evidence on each.

    Recommendation only. Nothing here promotes anything — §41 of the brief is
    explicit that the system recommends and a person approves, and a queue
    that empties itself is a queue nobody reviews.

    `tab` selects a lifecycle stage (Part 19); without one this is the legacy
    Suggested / everything-considered pair.
    """
    tab = tab if tab in CANDIDATE_TABS else (
        "suggested" if include_recommended_only else "all")
    only_recommended = tab == "suggested"
    # NO `scan_all` ANY MORE. The recommendation is in the WHERE, so the
    # LIMIT is honest: this asked for every scored wallet in the store and
    # decoded each blob until it had five. A little headroom is kept because
    # rows scored before the `recommended` column existed come back with it
    # NULL and are still tested in Python below -- the backfill empties that
    # set on the first boot after the deploy.
    rows = _candidate_rows(limit * 3 if only_recommended else limit, tab,
                           chain)

    out = []
    for r in rows:
        detail = engine.decode(r.get("discovery_detail")) or {}
        rec = detail.get("recommend") or {}
        # Still checked here, for the rows the column has not reached yet.
        # The WHERE admits `recommended IS NULL` on purpose -- reading an
        # unfilled column as "no" would empty the tab on the deploy that
        # added it -- so this is what keeps the list exact meanwhile.
        if only_recommended and not rec.get("recommended"):
            continue
        r["recommend"] = rec
        r["score_detail"] = detail.get("score")
        r.pop("discovery_detail", None)
        out.append(r)
        # A CHAIN THAT CANNOT ANSWER IS NOT A MISSING READING. The rule
        # lived inside the rankings' own enricher, so a BNB or Robinhood
        # wallet's blank worth read as an unfilled gap on every other
        # surface -- including this queue, which is where somebody decides
        # whether a wallet is worth following.
        wallet_perf.attach_worth_state([r])
        if len(out) >= limit:
            break
    return out



def _merged_scores(chain: str, addr: str) -> dict:
    """Every behaviour score for one wallet, profile first, table second.

    See the note at the call site: the two stores held half the answer
    each, and whichever one a surface happened to read decided whether it
    showed a number or a dash.
    """
    out: dict = {}
    try:
        from intel import profile as _prof
        doc = _prof.load(chain, addr, max_age=86400) or {}
    except Exception:                                        # noqa: BLE001
        doc = {}
    for kind, v in (doc.get("scores") or {}).items():
        if not isinstance(v, dict):
            continue
        out[kind] = {"score": v.get("score"),
                     "detail": {k: v[k] for k in
                                ("confidence", "evidence", "samples", "why")
                                if k in v} or None,
                     "computed_at": doc.get("computed_at"),
                     "basis": "profile"}
    # The table second, and only where the profile said nothing. A stored
    # score is not better than a computed one, but it is better than a dash.
    for r in engine.query(
            "SELECT kind, score, detail, computed_at "
            "FROM wallet_scores WHERE chain=? AND wallet=?",
            (chain, addr)) or []:
        if out.get(r["kind"], {}).get("score") is None:
            out[r["kind"]] = {"score": r["score"],
                              "detail": engine.decode(r.get("detail")),
                              "computed_at": r.get("computed_at"),
                              "basis": "wallet_scores"}
    return out


@safe({})
def dossier(chain: str, wallet: str) -> dict:
    """Everything known about one wallet.

    Allowed to be expensive — it is one wallet, opened deliberately, and the
    list page is what had to be cheap. Still bounded: every list inside is
    limited, because a wallet with nine thousand observations should render a
    page rather than a download.
    """
    addr = norm_address(chain, wallet)
    row = engine.one("SELECT * FROM wallets WHERE chain=? AND address=?",
                     (chain, addr))
    stats = discovery_stats(chain, addr)
    d = discovery.score(stats)

    # The true median, here only. Reading every graded peak for ONE wallet is
    # a few dozen rows; doing it per row on a leaderboard is the N+1 the whole
    # module is shaped to avoid, so the list carries the average and says so.
    peaks = [r["peak_roi_pct"] for r in engine.query(
        "SELECT a.peak_roi_pct FROM wallet_observations o "
        "JOIN alerts a ON a.id = o.alert_id "
        "WHERE o.chain=? AND o.wallet=? AND a.peak_roi_pct IS NOT NULL "
        "LIMIT 500", (chain, addr)) or []]
    peaks.sort()
    stats["median_peak"] = (None if not peaks else
                            peaks[len(peaks) // 2] if len(peaks) % 2
                            else (peaks[len(peaks) // 2 - 1]
                                  + peaks[len(peaks) // 2]) / 2)
    stats["graded_peaks"] = len(peaks)

    # The three axes, computed together so a reader sees them together. They
    # answer different questions and a page that shows one of them alone is a
    # page somebody will read as the other two.
    tstats = trust_stats(chain, addr)
    tr = trust.score(tstats)
    styles = style.classify(wallet_perf.style_stats(chain, addr))

    detail = engine.decode((row or {}).get("discovery_detail")) or {}
    out = {
        "chain": chain,
        "address": addr,
        "registry": dict(row) if row else None,
        "known": bool(row),
        "status": registry.status_of(chain, addr),
        "status_history": registry.status_history(chain, addr, limit=20),
        "watcher": registry.get_watcher(chain, addr),
        "discovery": {"score": d.as_dict(),
                      "recommend": discovery.recommend(stats, d),
                      "stats": stats},
        "trust": tr.as_dict(),
        "trust_stats": tstats,
        # ONE SOURCE, AND IT HAS TO BE THE ONE WITH THE DATA IN IT.
        #
        # This read the profile document, then was changed to read
        # `wallet_scores` because a wallet could show 77 in the list and
        # "not judged" on its own page. Right diagnosis, wrong direction:
        # nothing in production writes `wallet_scores` (`repo.put_score`
        # has no callers, and `refresh_trust`, which wrote only 'trust',
        # had none either and was deleted on the 2026-10-09 brief). So
        # unifying on that table unified both surfaces on a blank --
        # twelve permanently dashed meters on a page whose numbers were
        # sitting in `wallet_profiles` the whole time, which is where the
        # Telegram card reads them.
        #
        # The profile leads, `wallet_scores` fills what it lacks (legacy
        # rows only, today), and `scores_basis` says per kind which
        # store answered -- so a reader can never be shown one as the
        # other, and the day a scorer starts writing `wallet_scores` the
        # page picks it up without a change here.
        "scores": _merged_scores(chain, addr),
        "style": styles,
        "origin": wallet_perf.origin(chain, addr),
        "windows": wallet_perf.windows(chain, addr),
        "profit_capture": wallet_perf.profit_capture(chain, addr),
        "timeline": wallet_perf.timeline(chain, addr, limit=80),
        "relationships": relationships(chain, addr),
        "trail": registry.discovery_trail(chain, addr, limit=50),
        "observations": registry.observations(chain, addr, limit=50),
        "labels": registry.labels_for_wallet(chain, addr, limit=20),
    }
    if out["registry"]:
        out["registry"]["alert_types"] = \
            engine.decode(out["registry"].get("alert_types")) or []
        out["registry"].pop("discovery_detail", None)
    out["discovery"]["stored"] = detail.get("score")

    # Part 20: "tracked" is its own stage, held in a different store -- the
    # wallets the Telegram bot follows and alerts on. A watcher is checked on
    # a schedule; a tracked wallet streams through the webhook. The page used
    # to show neither distinction.
    # From `personal` -- what the webhook streams -- never `store.py`.
    try:
        import personal as _tracked
        since = (_tracked.tracked_since(addr) if chain == "solana"
                 else None)
        out["tracked"] = ({"tier": None, "added": since}
                          if since is not None else None)
    except Exception:                                        # noqa: BLE001
        out["tracked"] = None

    return out


@safe([])
def token_wallets(chain: str, token: str, limit: int = 500,
                  offset: int = 0) -> list:
    """Every wallet a token taught us about, with what each did.

    Reads observations, never the watch. This is the query that must keep
    answering after the token is unwatched, and it is the one the export is
    built from.
    """
    rows = registry.wallets_for_token(chain, token, limit=limit, offset=offset)
    if not rows:
        return []

    # The registry columns for all of them, in ONE query rather than one per
    # row. At five hundred wallets the difference is a page and a timeout.
    addrs = [r["wallet"] for r in rows]
    marks = ",".join("?" for _ in addrs)
    extra = {
        (x["chain"], x["address"]): x
        for x in engine.query(
            f"SELECT w.chain, w.address, w.worth_usd, w.worth_kind, "
            f"w.discovery_count, w.unique_tokens, w.discovery_value, "
            f"w.first_observed_ts, w.data_quality, "
            f"COALESCE(s.status,'OBSERVED') AS status, p.quality AS quality "
            f"FROM wallets w "
            f"LEFT JOIN wallet_status s ON s.chain=w.chain AND s.wallet=w.address "
            f"LEFT JOIN wallet_profiles p ON p.chain=w.chain AND p.wallet=w.address "
            f"WHERE w.chain=? AND w.address IN ({marks})",
            (chain, *addrs)) or []
    }
    positions = {
        (x["wallet"]): x
        for x in engine.query(
            f"SELECT wallet, qty, cost_usd, realised_usd, buys, sells, "
            f"opened_ts, closed_ts FROM positions "
            f"WHERE chain=? AND token=? AND wallet IN ({marks})",
            (chain, norm_address(chain, token), *addrs)) or []
    }
    # How each wallet was FOUND here, as the distinct set rather than one
    # arbitrary pick. A wallet seen once as a dormant re-entry and once as a
    # whale is both, and `MAX(alert_type)` would answer "whale" for no reason
    # beyond the alphabet. One grouped query, not one per wallet.
    found: dict = {}
    for x in engine.query(
            f"SELECT wallet, alert_type, source, COUNT(*) AS n "
            f"FROM wallet_observations WHERE chain=? AND token=? "
            f"AND wallet IN ({marks}) GROUP BY wallet, alert_type, source",
            (chain, norm_address(chain, token), *addrs)) or []:
        label = x.get("alert_type") or (x.get("source") or "").lower()
        if label:
            found.setdefault(x["wallet"], []).append(label)

    # THE LABELS, WHICH NOTHING READ BACK FOR THE WHOLE LIFE OF THIS
    # PAGE. `observe()` writes `wallet_observations.labels` and the
    # column has been there since the table was; `wallets_for_token`
    # groups by wallet and never selected it, so every row reached the
    # browser with `labels` undefined. The "Smart money" view filters on
    # exactly that field and nothing else, so it matched zero wallets on
    # every token forever -- reported as "all these buttons have either
    # incorrect data or a lot of empty spaces".
    #
    # A separate query because `labels` is JSON per observation and the
    # listing is grouped: a wallet seen twice has two label sets, and
    # the answer is their UNION, not whichever row the group picked.
    labels: dict = {}
    for x in engine.query(
            f"SELECT wallet, labels FROM wallet_observations "
            f"WHERE chain=? AND token=? AND wallet IN ({marks}) "
            f"AND labels IS NOT NULL",
            (chain, norm_address(chain, token), *addrs)) or []:
        for lb in (engine.decode(x.get("labels")) or []):
            if lb:
                labels.setdefault(x["wallet"], set()).add(str(lb))

    for r in rows:
        r["alert_types"] = sorted(set(found.get(r["wallet"]) or []))
        r["labels"] = sorted(labels.get(r["wallet"]) or [])
        # A NULL from the registry must not overwrite a figure the
        # observations already carry. `wallets.worth_usd` is often unset --
        # nothing writes it unless an enrichment ran -- and a blind update
        # blanked the worth every alert had recorded, so an export said
        # "unknown" about a wallet it had priced at $88k three lines earlier.
        # Same rule put_wallet follows, arriving through a different door.
        for k, v in (extra.get((chain, r["wallet"])) or {}).items():
            if k in ("chain", "address"):
                continue
            if v is not None or r.get(k) is None:
                r[k] = v
        r["position"] = positions.get(r["wallet"])
    return rows


@safe({})
def health() -> dict:
    h = registry.health()
    scored = engine.one("SELECT COUNT(*) AS n FROM wallets "
                        "WHERE discovery_value IS NOT NULL") or {}
    h["discovery_scored"] = scored.get("n", 0)
    return h


# ------------------------------------------------------------------ trust --

@safe({})
def trust_stats(chain: str, wallet: str) -> dict:
    """What `intel.trust` needs to rate our own confidence. Four reads.

    Deliberately separate from `discovery_stats` even though both count
    observations: they answer different questions and merging them would
    produce one query that half of each caller does not need, on the page
    where cost matters most.
    """
    addr = norm_address(chain, wallet)
    base = engine.one(
        "SELECT COUNT(*) AS observations, COUNT(DISTINCT token) AS unique_tokens "
        "FROM wallet_observations WHERE chain=? AND wallet=?",
        (chain, addr)) or {}
    reg = engine.one(
        "SELECT tx_count, tx_count_exact, data_quality FROM wallets "
        "WHERE chain=? AND address=?", (chain, addr)) or {}
    prof = engine.one(
        "SELECT quality, trade_count FROM wallet_profiles "
        "WHERE chain=? AND wallet=?", (chain, addr)) or {}
    pos = engine.one(
        "SELECT COUNT(*) AS n, "
        "SUM(CASE WHEN closed_ts IS NOT NULL THEN 1 ELSE 0 END) AS closed, "
        "SUM(CASE WHEN closed_ts IS NULL THEN 1 ELSE 0 END) AS open "
        "FROM positions WHERE chain=? AND wallet=?", (chain, addr)) or {}
    trades = engine.one(
        "SELECT COUNT(*) AS n FROM trades WHERE chain=? AND wallet=?",
        (chain, addr)) or {}
    bot = engine.one(
        "SELECT score FROM wallet_scores WHERE chain=? AND wallet=? "
        "AND kind='bot'", (chain, addr)) or {}

    perf = wallet_perf.performance(chain, addr, "all")

    return {
        "observations": base.get("observations"),
        "unique_tokens": base.get("unique_tokens"),
        "trades": trades.get("n") if trades.get("n") is not None
                  else prof.get("trade_count"),
        "closed_positions": pos.get("closed") if pos.get("n") else None,
        "open_positions": pos.get("open") if pos.get("n") else None,
        # The registry column is written by the observation path; the profile
        # one by the profiler. Registry first because it is refreshed more
        # often -- and either is better than the absence that would make the
        # component unscoreable.
        "data_quality": reg.get("data_quality") or prof.get("quality"),
        "tx_count": reg.get("tx_count"),
        "tx_count_exact": bool(reg.get("tx_count_exact")),
        "graded": perf.get("graded"),
        "outcome_spread": perf.get("outcome_spread"),
        "bot_score": bot.get("score"),
    }


# --------------------------------------------------------- relationships --

# Routes that connect everybody to everybody. §14 is explicit: a shared
# exchange is not a relationship, and inferring one from `A -> Binance -> B`
# would relate several million strangers.
@safe([])
def relationships(chain: str, wallet: str, limit: int = 25) -> list:
    """Non-CEX relationships only, with the evidence on each."""
    addr = norm_address(chain, wallet)
    rows = engine.query(
        "SELECT wallet_a, wallet_b, kind, score, confidence, evidence, "
        "updated_at FROM wallet_relationships "
        "WHERE chain=? AND (wallet_a=? OR wallet_b=?) "
        "ORDER BY score DESC LIMIT ?", (chain, addr, addr, limit)) or []
    out = []
    for r in rows:
        other = r["wallet_b"] if r["wallet_a"] == addr else r["wallet_a"]
        ev = engine.decode(r.get("evidence")) or {}
        # Belt and braces. The relationship builder already excludes exchange
        # hops; this is the read side refusing to render one if a future
        # writer forgets, because the failure is silent and looks like a
        # finding.
        if ev.get("via_exchange") or ev.get("is_exchange"):
            continue
        out.append({"other": other, "kind": r["kind"], "score": r["score"],
                    "confidence": r["confidence"], "evidence": ev,
                    "first_seen": ev.get("first_seen"),
                    "last_seen": r.get("updated_at")})
    return out


# ------------------------------------------------------------- alpha feed --

# What earns a place in the feed. §33 is explicit that this must not become a
# raw transaction stream, so the bar is a THRESHOLD rather than a recency
# sort: an event that would not make somebody look does not belong here.
ALPHA_MIN_SIGNAL = 70.0
ALPHA_MIN_BUY_USD = 25_000.0
ALPHA_MIN_WORTH_USD = 100_000.0


ALPHA_KINDS = ("HIGH_SCORE_SIGNAL", "LARGE_POSITION", "WHALE_EVENT",
               "NEW_CANDIDATE", "PROMOTION", "RELATIONSHIP")

# WHICH KINDS A FLOOR RULES OUT, and why -- declared beside the kinds rather
# than left implicit in the `no_signal_kinds` guards below.
#
# A signal floor excludes the last three, because they carry no alert-time
# signal and letting them through unscored would be the floor doing nothing.
# A worth floor excludes the last two for the same reason. That is correct,
# and it was also INVISIBLE: the Type filter still offered all six, so
# "signal >= 70" plus Type "promotion" was a pair of chips over a list that
# could never have a row -- rendering as an empty feed, which reads as a
# quiet week.
NO_SIGNAL_KINDS = ("NEW_CANDIDATE", "PROMOTION", "RELATIONSHIP")
NO_WORTH_KINDS = ("PROMOTION", "RELATIONSHIP")


def alpha_excluded(min_signal=None, min_worth=None) -> dict:
    """{kind: why} for every kind the given floors rule out entirely.

    The page disables those options with the reason on them, so a filter
    that cannot match is never offered -- `services.md`: a checkbox that
    cannot fire must not exist.
    """
    out: dict = {}
    if min_signal:
        for k in NO_SIGNAL_KINDS:
            out[k] = ("this event carries no alert-time signal, so a "
                      "signal floor excludes it")
    if min_worth:
        for k in NO_WORTH_KINDS:
            out.setdefault(k, "this event carries no wallet worth, so a "
                              "worth floor excludes it")
    return out


def _dash_usd(v) -> str:
    """Dollars in the dashboard's own words (`lib/ui.tsx` `usd`): $38.0K,
    $2.40M. Alpha's WHY line printed "$38,000 · wallet worth $2,400,000"
    beside Wallet Alerts and the alert's own page saying $38.0K / $2.40M
    for the same buy (the Track A review, 2026-10-14)."""
    f = float(v)
    s, a = ("-" if f < 0 else ""), abs(f)
    if a >= 1e9:
        return f"{s}${a / 1e9:.2f}B"
    if a >= 1e6:
        return f"{s}${a / 1e6:.2f}M"
    if a >= 1e3:
        return f"{s}${a / 1e3:.1f}K"
    if a >= 100:
        return f"{s}${a:.0f}"
    return f"{s}${a:.2f}"


#: A status a person moved a wallet to, in words (the Track A review: the
#: raw enum "moved to WATCHER - repeat early buyer" was the row's WHY).
_STATUS_WORDS = {"CANDIDATE": "made a candidate", "WATCHER": "made a watcher",
                 "INTERESTING": "marked interesting"}
#: The judge's alert types, in words, for "signal 84 on a whale alert".
_ALERT_WORDS = {"whale": "a whale alert", "dormant": "a dormant-wallet alert",
                "fresh": "a fresh-wallet alert",
                "dormant_whale": "a dormant-whale alert",
                "dormant_fresh": "a dormant fresh-wallet alert",
                "smart_money": "a smart-money alert"}

#: The two delivery classes the feed filters and counts by: an event that IS
#: an alert card (its room is on the row), and one that never was a card.
ALPHA_DELIVERY = ("card", "feed")


def _alpha_reads(since_ts: int | None = None, chain: str | None = None,
                 kind: str | None = None, min_signal: float | None = None,
                 min_worth: float | None = None,
                 order: str = "recent",
                 delivery: str | None = None) -> list[tuple]:
    """Each kind's read, as (KIND, columns, FROM...WHERE body, binds, ORDER
    BY, shape, event key). THE ONE DEFINITION OF EVERY BAR: `alpha` selects
    rows with it and `alpha_counts` / `alpha_event_counts` count with it
    (the page's summary tiles, Track A 2026-10-14) -- two copies of a WHERE
    clause would be two feeds that disagree about what cleared the bar.
    The event key is `alpha`'s merge key as columns, so a UNION of the
    reads counts EVENTS exactly as the feed lists them.

    `delivery` ("card" / "feed") is the Delivery tiles' filter, applied in
    the READ like every other filter (the review: applied to the page's rows
    in the browser, it left every kind tile counting events the list did not
    show). An alert card is a sighting with an alert row; the three kinds
    that are never a card are feed only.

    One query per event kind, each with its own bar. A single query with an
    OR of five conditions would be shorter and would make the bars
    impossible to read or change independently -- and these bars are the
    entire product decision.

    Filters narrow the READ, never the rows after it: `chain` applies to every
    kind (it used to reach only the three observation kinds, so a Solana-only
    feed still listed Base candidates and promotions), `kind` skips the other
    queries entirely, and the two floors can only RAISE a bar. A floor on a
    value an event does not carry excludes the event rather than treating the
    missing value as zero.
    """
    order = order if order in ("recent", "signal", "buy") else "recent"
    # NULLS LAST, spelled portably. An unread score is not a low score, and
    # on SQLite a NULL sorts first under DESC unless it is asked not to --
    # the same rule the rankings already keep.
    obs_order = {
        "recent": "o.observed_at DESC",
        "signal": ("CASE WHEN o.signal_score IS NULL THEN 1 ELSE 0 END, "
                   "o.signal_score DESC, o.observed_at DESC"),
        "buy": ("CASE WHEN o.buy_usd IS NULL THEN 1 ELSE 0 END, "
                "o.buy_usd DESC, o.observed_at DESC"),
    }[order]
    cut = since_ts or (_now() - 7 * 86400)
    want = (lambda k: kind in (None, "", k))
    sig_floor = max(ALPHA_MIN_SIGNAL, float(min_signal)) if min_signal else None
    obs_extra, obs_args = "", []
    if chain:
        obs_extra += " AND o.chain = ?"
        obs_args.append(chain)
    if min_signal:
        obs_extra += " AND o.signal_score IS NOT NULL AND o.signal_score >= ?"
        obs_args.append(float(min_signal))
    if min_worth:
        obs_extra += " AND o.worth_usd IS NOT NULL AND o.worth_usd >= ?"
        obs_args.append(float(min_worth))
    if delivery == "card":
        obs_extra += " AND o.alert_id IS NOT NULL"
    elif delivery == "feed":
        obs_extra += " AND o.alert_id IS NULL"
    # An alert card is only ever a sighting: under "card" the three kinds
    # that are never one have nothing to list (absent, never counted 0).
    never_cards = delivery != "card"
    obs_key = ("o.chain AS chain, o.wallet AS wallet, o.token AS token, "
               "o.observed_at AS ts, o.alert_id AS alert_id")
    # `source` rides along so the page can say how a sighting with no alert
    # card reached the feed (a scan, a walk) -- the delivery line.
    obs_cols = ("o.chain, o.wallet, o.token, o.symbol, o.observed_at, "
                "o.alert_type, o.signal_score, o.buy_usd, o.worth_usd, "
                "o.alert_id, o.source")
    obs_from = "FROM wallet_observations o WHERE o.observed_at >= ?"

    reads: list[tuple] = []

    # 1. A strong signal, whatever kind it was.
    if want("HIGH_SCORE_SIGNAL"):
        reads.append((
            "HIGH_SCORE_SIGNAL", obs_cols,
            f"{obs_from}{obs_extra} AND o.signal_score >= ?",
            (cut, *obs_args, sig_floor or ALPHA_MIN_SIGNAL), obs_order,
            lambda r: {**r, "kind": "HIGH_SCORE_SIGNAL", "ts": r["observed_at"],
                       # "on an alert" only when there IS one: a scan's
                       # sighting carries a score and no alert (seen on the
                       # Track A page, 2026-10-14). The type in words.
                       "why": f"signal {r['signal_score']:.0f} on "
                              + (_ALERT_WORDS.get(r.get("alert_type") or "")
                                 or ("an alert" if r.get("alert_id")
                                     else "a sighting"))},
            obs_key))

    # 2. A large buy, whatever the score said.
    if want("LARGE_POSITION"):
        reads.append((
            "LARGE_POSITION", obs_cols,
            f"{obs_from}{obs_extra} AND o.buy_usd >= ?",
            (cut, *obs_args, ALPHA_MIN_BUY_USD), obs_order,
            lambda r: {**r, "kind": "LARGE_POSITION", "ts": r["observed_at"],
                       "why": f"bought {_dash_usd(r['buy_usd'])}"},
            obs_key))

    # 3. A wallet worth watching turning up at all.
    if want("WHALE_EVENT"):
        reads.append((
            "WHALE_EVENT", obs_cols,
            f"{obs_from}{obs_extra} AND o.worth_usd >= ?",
            (cut, *obs_args, max(ALPHA_MIN_WORTH_USD, float(min_worth or 0))),
            obs_order,
            lambda r: {**r, "kind": "WHALE_EVENT", "ts": r["observed_at"],
                       "why": f"wallet worth {_dash_usd(r['worth_usd'])} entered"},
            obs_key))

    # Kinds 4-6 carry no alert-time signal. A signal floor therefore excludes
    # them rather than letting them through unscored -- `NO_SIGNAL_KINDS`
    # and `NO_WORTH_KINDS` above say the same thing where the page can read
    # it, so the Type filter can stop offering what a floor has ruled out.
    no_signal_kinds = not min_signal

    # 4. A wallet the system newly suggests. The queue moving IS news.
    if want("NEW_CANDIDATE") and no_signal_kinds and never_cards:
        extra, args = "", [cut]
        if chain:
            extra += " AND w.chain = ?"
            args.append(chain)
        if min_worth:
            extra += " AND w.worth_usd IS NOT NULL AND w.worth_usd >= ?"
            args.append(float(min_worth))
        args.append(discovery.CANDIDATE_MIN_VALUE)
        reads.append((
            "NEW_CANDIDATE",
            "w.chain, w.address AS wallet, w.discovery_value, "
            "w.discovery_computed_at AS ts, w.discovery_count, "
            "w.unique_tokens, w.worth_usd",
            "FROM wallets w LEFT JOIN wallet_status s "
            "ON s.chain=w.chain AND s.wallet=w.address "
            f"WHERE w.discovery_computed_at >= ?{extra} "
            "AND w.discovery_value >= ? "
            "AND COALESCE(s.status,'OBSERVED') IN ('OBSERVED','INTERESTING')",
            tuple(args), "w.discovery_value DESC",
            lambda r: {**r, "kind": "NEW_CANDIDATE",
                       "why": f"discovery value {r['discovery_value']:.0f} over "
                              f"{r['discovery_count']} sightings"},
            "w.chain AS chain, w.address AS wallet, CAST(NULL AS TEXT) AS token, "
            "w.discovery_computed_at AS ts, CAST(NULL AS INTEGER) AS alert_id"))

    # 5. A person moved a wallet. The audit trail is part of the feed because
    #    a queue nobody is working is a different problem from a quiet market.
    if want("PROMOTION") and no_signal_kinds and not min_worth and never_cards:
        extra, args = "", [cut]
        if chain:
            extra = " AND chain = ?"
            args.append(chain)
        reads.append((
            "PROMOTION",
            "chain, wallet, to_status AS status, changed_at AS ts, "
            "changed_by, reason",
            f"FROM wallet_status_events WHERE changed_at >= ?{extra} "
            "AND to_status IN ('CANDIDATE','WATCHER','INTERESTING')",
            tuple(args), "changed_at DESC",
            lambda r: {**r, "kind": "PROMOTION",
                       "why": _STATUS_WORDS.get(r["status"],
                                                f"moved to {str(r['status']).lower()}")
                              + (f" — {r['reason']}" if r.get("reason") else "")},
            "chain AS chain, wallet AS wallet, CAST(NULL AS TEXT) AS token, "
            "changed_at AS ts, CAST(NULL AS INTEGER) AS alert_id"))

    # 6. A relationship worth knowing about. Weak ones are noise by definition.
    if want("RELATIONSHIP") and no_signal_kinds and not min_worth and never_cards:
        extra, args = "", [cut]
        if chain:
            extra = " AND chain = ?"
            args.append(chain)
        reads.append((
            "RELATIONSHIP",
            "chain, wallet_a AS wallet, wallet_b, kind AS relation, "
            "score, confidence, updated_at AS ts",
            f"FROM wallet_relationships WHERE updated_at >= ?{extra} "
            "AND confidence IN ('likely','strong')",
            tuple(args), "updated_at DESC",
            lambda r: {**r, "kind": "RELATIONSHIP",
                       "why": f"{r['relation'].replace('_', ' ')} "
                              f"({r['confidence']})"},
            "chain AS chain, wallet_a AS wallet, CAST(NULL AS TEXT) AS token, "
            "updated_at AS ts, CAST(NULL AS INTEGER) AS alert_id"))
    return reads


@safe([])
def alpha(limit: int = 40, since_ts: int | None = None,
          chain: str | None = None, kind: str | None = None,
          min_signal: float | None = None,
          min_worth: float | None = None,
          order: str = "recent", delivery: str | None = None) -> list:
    """The high-value events, and only those (the bars: `_alpha_reads`).
    `delivery` ("card" / "feed") narrows the read like any filter.

    AND SO DOES THE SORT. Every query here ends `ORDER BY ... DESC LIMIT ?`,
    so the LIMIT decides which rows exist at all. The page offered "Biggest
    buy" and "Strongest" and applied them in the browser, to the eighty
    most RECENT rows the server had already cut -- so the biggest buy of
    the week was listed only if it also happened to be recent, and the
    sort silently meant "biggest of the newest eighty". The order has to
    be in the SQL for the LIMIT to keep the right rows.

    `order` is "recent" (the default), "signal" or "buy". The three
    observation kinds carry those columns; the other three do not and keep
    recency, which is the honest answer rather than a zero.
    """
    order = order if order in ("recent", "signal", "buy") else "recent"
    out: list = []
    for _kind, cols, body, args, by, shape, _key in _alpha_reads(
            since_ts, chain, kind, min_signal, min_worth, order, delivery):
        for r in engine.query(f"SELECT {cols} {body} ORDER BY {by} LIMIT ?",
                              (*args, limit)) or []:
            out.append(shape(r))

    # The same sighting can clear several bars -- a $200k buy at signal 88 is
    # all three of the first rules. Keyed on the EVENT rather than on the rule,
    # so it appears once and carries every reason it qualified. Three rows
    # saying the same thing in different words is how a curated feed becomes
    # the raw stream §33 forbids.
    merged: dict = {}
    for e in out:
        # `alert_id` is part of the key. Without it, two alerts on the same
        # token in the same second collapse into one row and the feed under-
        # reports a busy minute -- which is precisely the minute somebody
        # opened the feed to look at.
        key = (e.get("chain"), e.get("wallet"), e.get("token"), e.get("ts"),
               e.get("alert_id"))
        if key in merged:
            also = merged[key].setdefault("also", [])
            if e["why"] not in also and e["why"] != merged[key].get("why"):
                also.append(e["why"])
        else:
            merged[key] = dict(e)
    # THE MERGE IS ORDERED THE SAME WAY THE QUERIES WERE, and then cut.
    #
    # Six queries each kept their own best `limit` rows; merging them and
    # cutting by RECENCY would throw away exactly the rows the order was
    # asked for -- so "biggest buy" could return a row from the
    # high-signal query that happens to be newer than the biggest buy.
    # Absent sinks, as everywhere here: an unread figure is not a small one.
    key = {"signal": "signal_score", "buy": "buy_usd"}.get(order)
    if key:
        rows = sorted(merged.values(),
                      key=lambda e: (e.get(key) is None,
                                     -(e.get(key) or 0),
                                     -(e.get("ts") or 0)))
    else:
        rows = sorted(merged.values(), key=lambda e: e.get("ts") or 0,
                      reverse=True)
    return rows[:limit]


@safe(None)
def alpha_counts(since_ts: int | None = None, chain: str | None = None,
                 min_signal: float | None = None,
                 min_worth: float | None = None,
                 delivery: str | None = None) -> dict | None:
    """{KIND: events that cleared its bar in the window}, before any LIMIT
    -- the page's summary tiles (Track A, 2026-10-14: "counts by kind ...
    for the window ... each a filter"). The same reads as `alpha`
    (`_alpha_reads`), so a tile's number is what its filter lists, up to
    the page's limit. A kind a floor rules out is ABSENT, never 0; one
    event clearing two bars counts under both (the feed shows it once,
    carrying its other reasons). None when the store is not there or a
    count failed: a tile of zeros would be a quiet week we did not see.
    Counted inside the Delivery filter in force: a kind tile is what
    pressing it lists under that filter (the Track A review)."""
    from data import store
    if not store.ready():
        return None
    out: dict = {}
    for kind, _cols, body, args, _by, _shape, _key in _alpha_reads(
            since_ts, chain, None, min_signal, min_worth, delivery=delivery):
        n = engine.scalar(f"SELECT COUNT(*) AS n {body}", args)
        if n is None:
            return None
        out[kind] = int(n)
    return out


@safe(None)
def alpha_event_counts(since_ts: int | None = None, chain: str | None = None,
                       kind: str | None = None,
                       min_signal: float | None = None,
                       min_worth: float | None = None) -> dict | None:
    """{"card": n, "feed": n}: the EVENTS in the window under the other
    filters, by delivery -- the Delivery tiles, and summed (or picked) the
    All tile. One UNION of the kinds' reads on `alpha`'s merge key, so an
    event clearing three bars is one event here as it is one row in the
    list (the review: "Events listed" counted the page's rows while the
    kind tiles counted the server's, and a browser-side delivery filter
    made the two disagree). None when the store is not there or the count
    failed -- never a strip of zeros."""
    from data import store
    if not store.ready():
        return None
    reads = _alpha_reads(since_ts, chain, kind, min_signal, min_worth)
    if not reads:
        return {"card": 0, "feed": 0}
    union = " UNION ".join(f"SELECT {key} {body}"
                           for _k, _c, body, _a, _b, _s, key in reads)
    args = tuple(a for r in reads for a in r[3])
    row = engine.one(
        "SELECT SUM(CASE WHEN u.alert_id IS NOT NULL THEN 1 ELSE 0 END) AS card, "
        "SUM(CASE WHEN u.alert_id IS NULL THEN 1 ELSE 0 END) AS feed "
        f"FROM ({union}) u", args)
    if row is None:
        return None
    return {"card": int(row.get("card") or 0), "feed": int(row.get("feed") or 0)}


def alpha_read(**kw) -> dict:
    """The feed for the page: {"ok", "rows"} or {"ok": False, "reason"}.

    `alpha` answers [] when its read fails (its other callers want a list),
    and the page printed that as "Nothing has cleared the bar in this
    window" -- our own failure said as a quiet market. Track A (2026-10-14)
    separates a valid empty from a failure."""
    from data import store
    try:
        ready = bool(store.ready())
    except Exception:                                        # noqa: BLE001
        ready = False
    if not ready:
        return {"ok": False, "reason": "no durable store", "rows": []}
    try:
        return {"ok": True, "rows": alpha.__wrapped__(**kw)}
    except Exception as e:                                   # noqa: BLE001
        # The sentence first, the exception's class behind it (`detail`, the
        # page's collapsed Technical details): "the feed could not be read
        # (RuntimeError)" put backend detail in the primary text (review).
        return {"ok": False, "rows": [],
                "reason": "the alpha feed could not be read just now",
                "detail": type(e).__name__}


#: How a sighting with no alert card reached the feed, by its source.
_SIGHTING_SOURCE = {
    registry.WALLET_DISCOVERY: "seen in a holder scan",
    "TOP_TRADERS": "seen in a top-traders walk",
    "WINNER_EXCAVATION": "seen among a winner's early buyers",
}
#: The kinds that are never a Telegram card: they live on the dashboard.
_FEED_ONLY = {
    "NEW_CANDIDATE": "a candidate, triaged on the dashboard; no card is sent for one",
    "PROMOTION": "a status change; no card is sent for one",
    "RELATIONSHIP": "a wallet link; no card is sent for one",
}


def alpha_delivery(rows: list) -> list:
    """Each event's DELIVERY line (Track A, 2026-10-14: "sent to which room
    / not sent and why"). An event that IS an alert says what Wallet Alerts
    and the alert's own page say about that alert: `query_service.
    alert_deliveries` is the ONE reading (the review: this function decided
    it a second time and called an alert stored without its room "Sent"
    while both of those pages said "Room not recorded"). Any other event
    never was a card, and says how it reached the feed instead."""
    from services import query_service
    ids = [r["alert_id"] for r in rows if r.get("alert_id")]
    sent = query_service.alert_deliveries(ids) if ids else {}
    good: dict = {}
    try:
        from services import tracked_feed
        # The Good roster's word for the wallet, for the WHY line (absent
        # is "not on it", never "not good").
        good = tracked_feed.roster_words(
            {(r.get("chain"), r.get("wallet")) for r in rows})
    except Exception:                                        # noqa: BLE001
        good = {}
    for r in rows:
        r["roster"] = good.get((r.get("chain"), r.get("wallet")))
        aid = r.get("alert_id")
        if aid:
            r["delivery"] = sent.get(int(aid))
        elif r.get("kind") in _FEED_ONLY:
            r["delivery"] = {"state": "feed", "word": "Feed only",
                             "tone": "muted", "room_label": None,
                             "reason": _FEED_ONLY[r["kind"]]}
        else:
            how = _SIGHTING_SOURCE.get(r.get("source"), "a recorded sighting")
            r["delivery"] = {"state": "feed", "word": "Feed only",
                             "tone": "muted", "room_label": None,
                             "reason": f"{how}; a sighting is not an alert card"}
    return rows


@safe({})
def counts() -> dict:
    """The numbers the command centre leads with, in one pass each."""
    out = {"status": registry.status_counts()}
    # SEVEN COUNTS, ONE ROUND TRIP. This ran a query per number on the
    # Command Centre's own path, and three of them could not use an index:
    #
    #   * `COALESCE(discovery_count,0) > 0` wraps the column, so no index
    #     can serve it -- and it means exactly what `discovery_count > 0`
    #     means, because NULL > 0 is not true on either backend. Same
    #     answer, and now sargable.
    #   * `wallet_scores` is keyed (chain, wallet, kind) and the bot count
    #     filters on `kind`, which is not the leading column, so every
    #     home page scanned the table. `ix_wscores_kind` covers it.
    #   * `first_observed_ts` had no index at all.
    #
    # Scalar subqueries in one SELECT rather than a UNION ALL: they answer
    # different tables and the caller wants them labelled.
    day = _now() - 86400
    row = engine.one(
        "SELECT "
        "(SELECT COUNT(*) FROM wallets WHERE discovery_count > 0) AS wallets, "
        "(SELECT COUNT(*) FROM wallet_observations) AS observations, "
        "(SELECT COUNT(*) FROM wallets WHERE discovery_value IS NOT NULL) "
        "  AS scored, "
        "(SELECT COUNT(*) FROM wallet_watchers WHERE status='active') "
        "  AS watchers, "
        "(SELECT COUNT(*) FROM wallet_scores WHERE kind='bot' AND score >= 60) "
        "  AS bots, "
        "(SELECT COUNT(*) FROM wallets WHERE first_observed_ts >= ?) "
        "  AS discovered_24h, "
        "(SELECT COUNT(*) FROM wallet_observations WHERE observed_at >= ?) "
        "  AS observations_24h", (day, day)) or {}
    for key in ("wallets", "observations", "scored", "watchers", "bots"):
        # A read that failed is not a zero -- but this function has always
        # answered 0 and the tiles above it read numbers, so the shape is
        # kept and the failure is visible as every count being 0 at once.
        out[key] = row.get(key) or 0
    # HOW MANY ARE SUGGESTED, as a count. The Command Centre's "Interesting
    # wallets" tile read `candidates.length` off a list the route caps at
    # FIVE, so the number on an operator's home screen could never say more
    # than 5 however many wallets the system had put forward. A page-size
    # constant doing duty as a metric -- the same fault the user page's scan
    # and watch KPIs had.
    out["suggested"] = _candidate_count(None, "suggested")
    out["discovered_24h"] = row.get("discovered_24h") or 0
    out["observations_24h"] = row.get("observations_24h") or 0
    # THE QUALITY ENGINE'S COVERAGE, beside the older discovery value. The
    # Wallets page tile was labelled SCORED and counted `discovery_value`
    # (it needs 3 sightings), so it read as "1,028 wallets scored" while the
    # quality engine's verdicts covered almost none of them. Cached counts
    # from the evaluator; absent, not zero, when they could not be read.
    try:
        from services import wallet_evaluator as _we
        prog = _we.scoring_progress() or {}
        if "assessed" in prog:
            out["assessed"] = prog["assessed"]
            out["with_trades"] = prog["with_trades"]
            out["measured_plus"] = prog["measured_plus"]
            # The OBSERVED Solana wallets still to be read -- the set the
            # history sweep works through, not the counterparties beside it.
            out["history_never_read"] = (prog.get("observed") or {}).get(
                "solana_never_read")
    except Exception:                                        # noqa: BLE001
        pass
    # The last stage of the lifecycle: wallets the Telegram bot follows and
    # alerts on. A different store from the registry -- the tracked-wallet
    # list the webhook streams -- so it is read from there, and reported as
    # unknown rather than zero if that store cannot be read.
    try:
        import personal as _tracked
        out["tracked"] = len(_tracked.tracked_addresses("solana"))
    except Exception:                                        # noqa: BLE001
        out["tracked"] = None
    return out


# ------------------------------------------------------- derived relations

# Co-trading, derived from observations, and the three guards that stop it
# relating everyone to everyone.
#
# This is the only relationship source available without new ingestion:
# `funding_edges` and `token_transfers` have no writer, so funding-based
# inference cannot run at all. Co-occurrence CAN run, and is dangerous exactly
# because it always produces something -- "both bought TOAD" is true of four
# hundred wallets and means nothing.
#
# So a pair has to clear all three:
#
#   TOGETHER_ON_TOKENS   the same two wallets on the same MULTIPLE tokens.
#                        One shared token is a coincidence with a contract.
#   CROWD_MAX            neither sighting may come from a token so busy that
#                        being on it says nothing. A launch with 300 observed
#                        buyers relates nobody.
#   TOGETHER_WITHIN      and they have to have arrived close together. Two
#                        wallets on the same token four months apart did not
#                        act together, whatever the pair count says.
#
# Even then the result is `possible` or `likely`, never `strong`, and never
# `confirmed` -- `intel/relations.py` does not have that word and neither does
# this. Common ownership is not claimed.
TOGETHER_ON_TOKENS = 3
CROWD_MAX = 40
TOGETHER_WITHIN = 6 * 3600

#: Tokens per statement of the quiet-token read, and the pause between two
#: statements OUTSIDE the store's lock (`threading.RLock` is not fair: a
#: thread that lets go and takes it straight back can keep the waiting
#: event loop out -- `db.STEP_PAUSE_S`).
QUIET_TOKEN_PAGE = 500
QUIET_PAGE_PAUSE_S = 0.002


def _quiet_tokens(cutoff: int) -> list[dict]:
    """Every (chain, token) 2..CROWD_MAX distinct wallets were observed on
    since `cutoff`, read a page of tokens per statement.

    The loop-stalls review (2026-10-21): this was ONE statement over every
    token, so one hold of the store's one lock for the whole read -- in the
    worker's thread (`offloop`) just as on the loop, since the webhook's
    every store call waits for that lock. Measured on a seeded store (1M
    observations over 50K tokens across 120 days -- a scratch store, not
    production): the pass's longest hold 6.7 s, all of it this statement;
    in pages of 500 tokens, 56 ms (200K observations: 153 ms -> 39 ms).
    Keyset on (chain, token), the order
    of `ix_obs_token`; `+observed_at` so the time range is never picked as
    the index a page is read by (each page would then sort every recent
    row). Same set as the one statement: the filter is per group either way."""
    out: list[dict] = []
    last = ("", "")
    while True:
        page = engine.query(
            "SELECT chain, token, COUNT(DISTINCT wallet) AS n "
            "FROM wallet_observations WHERE token IS NOT NULL "
            "AND (chain, token) > (?, ?) AND +observed_at >= ? "
            "GROUP BY chain, token ORDER BY chain, token LIMIT ?",
            (*last, cutoff, QUIET_TOKEN_PAGE)) or []
        out.extend({"chain": r["chain"], "token": r["token"]} for r in page
                   if 2 <= int(r["n"] or 0) <= CROWD_MAX)
        if len(page) < QUIET_TOKEN_PAGE:
            return out
        last = (page[-1]["chain"], page[-1]["token"])
        time.sleep(QUIET_PAGE_PAUSE_S)


@safe(0)
def derive_cotrading(limit_pairs: int = 400, since_days: int = 90) -> int:
    """Write co-trading edges the observations already prove.

    Bounded and idempotent: `relations.record` upserts on
    (chain, wallet_a, wallet_b, kind), so running this every pass rewrites the
    same rows rather than accumulating. Returns how many pairs were written.
    """
    from intel import relations

    cutoff = _now() - since_days * 86400

    # Tokens quiet enough for co-occurrence on them to mean anything. Done as
    # its own query so the crowd guard is applied BEFORE the pair join rather
    # than filtered out of a cartesian product afterwards -- on a busy token
    # that product is hundreds of thousands of rows. In pages of tokens
    # (`_quiet_tokens`): one statement over all of them held the store's
    # lock for seconds on a large store.
    quiet = _quiet_tokens(cutoff)
    if not quiet:
        return 0

    pairs: dict = {}
    for t in quiet:
        seen = engine.query(
            "SELECT wallet, MIN(observed_at) AS ts FROM wallet_observations "
            "WHERE chain=? AND token=? AND observed_at >= ? "
            "GROUP BY wallet ORDER BY ts", (t["chain"], t["token"], cutoff)) or []
        for i, a in enumerate(seen):
            for b in seen[i + 1:]:
                gap = abs((b["ts"] or 0) - (a["ts"] or 0))
                if gap > TOGETHER_WITHIN:
                    continue
                key = (t["chain"], *sorted((a["wallet"], b["wallet"])))
                hit = pairs.setdefault(
                    key, {"tokens": set(), "gaps": [], "first": None})
                hit["tokens"].add(t["token"])
                hit["gaps"].append(gap)
                earliest = min(a["ts"] or 0, b["ts"] or 0)
                if hit["first"] is None or earliest < hit["first"]:
                    hit["first"] = earliest

    written = 0
    for (chain, a, b), hit in sorted(
            pairs.items(), key=lambda kv: -len(kv[1]["tokens"])):
        n = len(hit["tokens"])
        if n < TOGETHER_ON_TOKENS:
            continue
        if written >= limit_pairs:
            break
        # Saturating, and capped below `strong`. The evidence here supports
        # "these two keep turning up together"; it does not support a claim
        # about who owns them, and a score that could reach 1.0 would read as
        # one.
        score = min(0.75, 0.25 + 0.12 * (n - TOGETHER_ON_TOKENS + 1))
        relations.record(
            chain, a, b, "co_trading", score,
            confidence="likely" if n >= TOGETHER_ON_TOKENS + 2 else "possible",
            evidence={"shared_tokens": n,
                      "tokens": sorted(hit["tokens"])[:10],
                      "median_gap_sec": sorted(hit["gaps"])[len(hit["gaps"]) // 2],
                      "window_sec": TOGETHER_WITHIN,
                      "crowd_max": CROWD_MAX,
                      "basis": "observed on the same quiet tokens within hours",
                      "first_seen": hit["first"]})
        written += 1
    return written


@safe(0)
def derive_clusters(limit_funders: int = 60) -> int:
    """Write the funding clusters `intel/relations.py` has always known how to
    build but nothing ever asked it for (.198).

    `cluster_from_funder` and `save_cluster` were written, tested
    (`test_a_shared_exchange_funder_is_not_a_relationship`) and never called,
    so `wallet_clusters` and `cluster_members` were empty -- `services/
    coverage.py` said so out loud in its own gap table. The reason was true
    when it was written and is not any more: funding-based inference had
    nothing to read because `funding_edges` had no writer, and it has had
    three since `.150` (the webhook, the backfill, and `intel/funding.py`).

    Every refusal is `relations.cluster_from_funder`'s, not a second set:
    exchanges are excluded by the one service list, a funder above
    FUNDER_FAN_OUT_MAX is refused outright rather than scored low, and a
    cluster of fewer than two is not a cluster. Nothing here claims common
    ownership -- `confidence` stops at `strong` and the evidence says "wallets
    funded by one non-exchange address".

    Bounded: the busiest candidate funders per pass. Idempotent in effect
    rather than by constraint -- `save_cluster` inserts a new row per call, so
    a funder whose cluster is unchanged is skipped by `_cluster_seen`.
    """
    from intel import funder_kind, funding, relations

    candidates = engine.query(
        "SELECT chain, src, COUNT(DISTINCT dst) AS n FROM funding_edges "
        "WHERE src IS NOT NULL GROUP BY chain, src "
        "HAVING COUNT(DISTINCT dst) BETWEEN 2 AND ? "
        "ORDER BY COUNT(DISTINCT dst) DESC LIMIT ?",
        (relations.FUNDER_FAN_OUT_MAX, limit_funders)) or []

    # The funder's KIND, read once per pass in batches: a distributor's
    # recipients are not a cluster (`intel/funder_kind.py`).
    memo = funder_kind.Memo()
    by_chain: dict = {}
    for row in candidates:
        by_chain.setdefault(row["chain"], []).append(row["src"])
    for chain, srcs in by_chain.items():
        memo.kinds(chain, srcs)

    written = 0
    for row in candidates:
        chain, src = row["chain"], row["src"]
        if funding.is_exchange(chain, src):
            continue
        cluster = relations.cluster_from_funder(
            chain, src, kind=memo.kind(chain, src))
        if not cluster:
            continue
        if _cluster_seen(chain, src, cluster):
            continue
        if relations.save_cluster(chain, cluster):
            written += 1
    return written


# How many wallets one funder may relate in a single pass. The pair count
# grows as n(n-1)/2, so a funder at the fan-out ceiling is already 300 pairs;
# this is the second bound, on the pass rather than on the funder.
RELATION_PAIRS_PER_PASS = 4000
RELATION_FUNDERS_PER_PASS = 250
# The cursor job name, in the intelligence layer's job cursor table.
RELATION_JOB = "relations:funding"


RECONCILE_JOB = "funding:flags"
RECONCILE_PER_PASS = 400


@safe({})
def reconcile_funding_pass(limit: int = RECONCILE_PER_PASS) -> dict:
    """Recompute stored service flags, a bounded slice per worker pass.

    The repair has to RUN, not merely exist. An admin route that somebody has
    to remember to call is a fix that stays unapplied -- and until these rows
    are reconciled, every edge written under the old either-end meaning keeps
    being excluded from the relationship graph this phase exists to populate.

    Resumable through a stored cursor, idempotent by construction (it replays
    a pure function over the addresses already on each row), and it stops
    when it reaches the end rather than cycling: `done` parks the cursor at
    the top so a later pass picks up only new rows.
    """
    from data import cursors as _cur
    from data import repo as _repo

    after = int((_cur.cursor(RECONCILE_JOB) or {}).get("cursor_id") or 0)
    got = _repo.reconcile_funding_flags(after, limit) or {}
    reached = int(got.get("after_id") or after)
    if got.get("done"):
        # Park at the current top. Rows added later have correct flags from
        # their writer, so the repair only ever needs to catch up once.
        reached = int(engine.scalar("SELECT MAX(id) AS n FROM funding_edges",
                                    default=reached) or reached)
    _cur.advance(RECONCILE_JOB, ts=int(time.time()), row_id=reached)
    return got


@safe(0)
def derive_funding_relationships(limit_funders: int = RELATION_FUNDERS_PER_PASS,
                                 limit_pairs: int = RELATION_PAIRS_PER_PASS,
                                 full: bool = False) -> int:
    """Write the shared-funder edges the graph has never had. Returns pairs.

    `wallet_relationships` was EMPTY on production -- zero rows against 50,460
    funding edges and 119 clusters -- and the reason was not a threshold or a
    filter. It was that nothing wrote them. `derive_cotrading` is the only
    production writer, and it needs the same two wallets on three separate
    quiet tokens within six hours; `relations.shared_funder` and
    `relations.same_deployer` exist, are tested, and have no caller outside
    tests. Clusters were 119 because `derive_clusters` writes
    `wallet_clusters` DIRECTLY and never touches the relationship table, so
    the cluster pipeline had been running happily on top of a graph with no
    edges in it.

    This is that missing writer, and it deliberately reuses every refusal
    `relations` already makes rather than inventing a second set: a NAMED
    service funder is refused outright, a funder above `FUNDER_FAN_OUT_MAX`
    is refused rather than scored low, and `funder_strength` is the one place
    the score curve lives so the pairwise check and this pass cannot disagree.

    INCREMENTAL. Only funders touched by an edge newer than the cursor are
    recomputed, so a pass costs one aggregate plus the affected funders
    rather than the whole graph. `full=True` rebuilds from the beginning,
    which is what the admin repair route asks for.

    ONLY A WALLET FUNDER RELATES ANYBODY (the 2026-10-14 report: a 25-wallet
    "operator" drawn through fan-out-16 funders). Each candidate's kind is
    read in one batch (`intel/funder_kind.py`); a candidate that is now a
    distributor, an exchange-like hub or a program has the rows it drew
    earlier removed (`relations.forget_funder`), so the same rule holds for
    links already stored, not only for new ones.
    """
    from intel import funder_kind, funding, relations
    from data import cursors as _cur

    after = 0 if full else int(
        (_cur.cursor(RELATION_JOB) or {}).get("cursor_id") or 0)
    top = int(engine.scalar("SELECT MAX(id) AS n FROM funding_edges",
                            default=0) or 0)

    # The funders with something NEW under them. `is_exchange=0` is the
    # canonical source-is-a-service flag; rows written before the semantics
    # were split are included rather than trusted, and `funder_strength`
    # re-asks the allowlist per funder below.
    candidates = engine.query(
        "SELECT chain, src FROM funding_edges "
        "WHERE src IS NOT NULL AND dst IS NOT NULL AND id>? "
        "GROUP BY chain, src ORDER BY MAX(id) DESC LIMIT ?",
        (after, max(1, int(limit_funders)))) or []

    memo = funder_kind.Memo()
    by_chain: dict = {}
    for row in candidates:
        if not funding.is_exchange(row["chain"], row["src"]):
            by_chain.setdefault(row["chain"], []).append(row["src"])
    for chain, srcs in by_chain.items():
        memo.kinds(chain, srcs)

    written = 0
    for row in candidates:
        chain, src = row["chain"], row["src"]
        if written >= limit_pairs:
            break
        if funding.is_exchange(chain, src):
            continue
        kind = memo.kind(chain, src)
        if kind != funder_kind.WALLET:
            # Refused -- and whatever it related while it still looked like
            # a wallet goes too. A pair has ONE shared-funder row, so a pair
            # a real wallet also funded lost its row with it: redraw the
            # WALLET funders of those wallets (the funder-rule review).
            gone = relations.forget_funder(chain, src)
            if gone:
                written += redraw_funders_of(
                    chain, [w for p in gone for w in p], memo,
                    room=limit_pairs - written)
            continue
        written += _relate_funder(chain, src, kind, limit_pairs - written)

    if not full and top:
        _cur.advance(RELATION_JOB, ts=int(time.time()), row_id=top)
    return written


def _relate_funder(chain: str, src: str, kind: str | None, room: int) -> int:
    """Record the shared-funder pairs ONE funder draws, at most `room` rows;
    nothing unless `relations.funder_strength` (kind WALLET, fan-out
    2..FUNDER_FAN_OUT_MAX, not a service) says it relates anybody."""
    from intel import relations
    if room <= 0:
        return 0
    children = [r["dst"] for r in engine.query(
        "SELECT DISTINCT dst FROM funding_edges WHERE chain=? AND src=? "
        "AND dst IS NOT NULL ORDER BY dst LIMIT ?",
        (chain, src, relations.FUNDER_FAN_OUT_MAX + 1)) or []]
    got = relations.funder_strength(chain, src, len(children), kind=kind)
    if not got:
        # Too few to be a coincidence worth naming, too many to mean
        # anything, a named service, or not a WALLET. All "no relationship".
        return 0
    written = 0
    for i, a in enumerate(children):
        for b in children[i + 1:]:
            if written >= room:
                return written
            relations.record(chain, a, b, got["kind"], got["score"],
                             confidence=got["confidence"],
                             evidence=dict(got["evidence"]))
            written += 1
    return written


def redraw_funders_of(chain: str, wallets, memo, *,
                      room: int = RELATION_PAIRS_PER_PASS) -> int:
    """Relate again through every WALLET funder of `wallets` -- the wallets
    whose shared-funder row was just removed for naming a refused funder.

    THE REVIEW (funder rule, 2026-10-14): a pair has ONE `shared_funder`
    row, and it may name the distributor even though a real wallet funded
    both. Deleting it lost the real link, and nothing redrew it: the
    incremental pass revisits only funders with NEW edges. Returns rows
    written; kinds come from the pass's own `memo`."""
    from intel import funder_kind, funding, relations
    ws = sorted({w for w in wallets or () if w})
    srcs: set = set()
    for i in range(0, len(ws), 200):
        part = ws[i:i + 200]
        marks = ",".join("?" for _ in part)
        # Only funders that COULD relate anybody (fan-out 2..MAX): a wallet's
        # own one-child root needs no kind, and a crowd relates nobody.
        for r in engine.query(
                f"SELECT src FROM funding_edges WHERE chain=? AND src IN "
                f"(SELECT DISTINCT src FROM funding_edges WHERE chain=? AND "
                f"dst IN ({marks})) GROUP BY src "
                f"HAVING COUNT(DISTINCT dst) BETWEEN 2 AND ?",
                (chain, chain, *part, relations.FUNDER_FAN_OUT_MAX)) or []:
            if r.get("src") and not funding.is_exchange(chain, r["src"]):
                srcs.add(r["src"])
    if not srcs:
        return 0
    kinds = memo.kinds(chain, sorted(srcs))
    written = 0
    for s in sorted(srcs):
        if written >= room:
            break
        if (kinds.get(s) or {}).get("kind") == funder_kind.WALLET:
            written += _relate_funder(chain, s, funder_kind.WALLET,
                                      room - written)
    return written


# ------------------------------------------------------ the data foundation --
#
# What the Data Foundation page reads, and the two forced repairs. MOVED here
# from `dashboard/patterns_api.py` when the pattern layer was retired: the
# graph, the timing record and the outcome horizons are wallet-intelligence
# facts that outlived the layer that first displayed them, and deleting the
# router with the layer would have taken the only window onto "is the
# relationship graph alive" with it.

@safe(None)
def _f_rows(sql: str, params: tuple = ()) -> list | None:
    """Rows, or None when the read raised. Never `[]` for a failure."""
    return engine.query(sql, params) or []


@safe(None)
def _f_total(sql: str, params: tuple = ()) -> int | None:
    """A count, or None when the read raised. Never 0 for a failure."""
    return int(engine.scalar(sql, params, default=0) or 0)


@safe({})
def graph_health() -> dict:
    """Is the relationship graph alive, or merely present?

    `wallet_relationships` read ZERO on production against fifty thousand
    funding edges, and nothing on any page said so -- the cluster count was
    rising the whole time, because clusters are built straight from funding
    and never touched the relationship table. These numbers together are
    what makes that visible at a glance.
    """
    day = 86400
    now = int(time.time())
    edges = _f_total("SELECT COUNT(*) AS n FROM funding_edges")
    service = _f_total("SELECT COUNT(*) AS n FROM funding_edges "
                       "WHERE is_exchange=1")
    unreconciled = _f_total("SELECT COUNT(*) AS n FROM funding_edges "
                            "WHERE flags_at IS NULL")
    return {
        "funding_edges": edges,
        "from_a_named_service": service,
        "usable_edges": (edges - service) if (edges is not None
                                              and service is not None) else None,
        "flags_unreconciled": unreconciled,
        "relationships": _f_total("SELECT COUNT(*) AS n FROM "
                                  "wallet_relationships"),
        "relationships_by_kind": {
            r["kind"]: r["n"] for r in (_f_rows(
                "SELECT kind, COUNT(*) AS n FROM wallet_relationships "
                "GROUP BY kind") or [])},
        # SNAPSHOTS, not groups. `save_cluster` inserts a fresh row per
        # call and `_cluster_seen` only suppresses a re-write when the member
        # count is unchanged, so a funder that gains one child writes a brand
        # new row -- the count rose from 119 to 129 during the audit that
        # found this. Both numbers are shown because a rising snapshot count
        # alone reads as a growing graph.
        "cluster_snapshots": _f_total(
            "SELECT COUNT(*) AS n FROM wallet_clusters"),
        "distinct_clustered_wallets": _f_total(
            "SELECT COUNT(*) AS n FROM (SELECT DISTINCT chain, wallet "
            "FROM cluster_members) q"),
        "cluster_members": _f_total("SELECT COUNT(*) AS n FROM cluster_members"),
        "new_edges_24h": _f_total("SELECT COUNT(*) AS n FROM funding_edges "
                                  "WHERE ts>=?", (now - day,)),
        "new_relationships_24h": _f_total(
            "SELECT COUNT(*) AS n FROM wallet_relationships WHERE updated_at>=?",
            (now - day,)),
        "why": ("a graph with edges and no relationships is a cluster "
                "pipeline running on nothing; these are counted together so "
                "that cannot happen quietly again. `cluster_snapshots` is a "
                "count of rows written, not of distinct groups -- a funder "
                "gaining one child writes a new row -- so the distinct "
                "wallet count beside it is the one that says whether the "
                "graph actually grew"),
    }


@safe({})
def timing_health() -> dict:
    """How much of the trade record can say when this bot LEARNED it."""
    total = _f_total("SELECT COUNT(*) AS n FROM trades")
    known = _f_total("SELECT COUNT(*) AS n FROM trades "
                     "WHERE observed_ts IS NOT NULL")
    lag = _f_rows("SELECT observed_ts - ts AS lag FROM trades "
                  "WHERE observed_ts IS NOT NULL AND ts IS NOT NULL "
                  "ORDER BY id DESC LIMIT 200") or []
    lags = sorted(int(r["lag"]) for r in lag if r.get("lag") is not None)
    return {
        "trades": total,
        "observation_time_known": known,
        "observation_time_unknown": (total - known) if (
            total is not None and known is not None) else None,
        "median_lag_s": lags[len(lags) // 2] if lags else None,
        "why": ("`ts` is when the chain did it; `observed_ts` is when this "
                "bot first stored it. Rows written before the column existed "
                "are UNKNOWN, and nothing substitutes the chain time for "
                "them -- a backtest on `ts` alone would trade on information "
                "the bot did not have"),
    }


@safe({})
def outcome_health(since: int) -> dict:
    """Matured, not matured, and unreadable -- told apart.

    The horizons are `repo.perf_horizons()`, the ones the passive outcome
    pass actually schedules, rather than a second list of what "a horizon"
    is (the pattern layer kept its own, and it is gone).
    """
    scheduled = _f_total(
        "SELECT COUNT(*) AS n FROM alert_performance p JOIN alerts a "
        "ON a.id=p.alert_id WHERE a.triggered_at>=?", (since,))
    mature = _f_total(
        "SELECT COUNT(*) AS n FROM alert_performance p JOIN alerts a "
        f"ON a.id=p.alert_id WHERE a.triggered_at>=? AND {repo.measured_sql('p')} "
        "AND p.pct_change IS NOT NULL", (since,))
    unreadable = _f_total(
        "SELECT COUNT(*) AS n FROM alert_performance p JOIN alerts a "
        "ON a.id=p.alert_id WHERE a.triggered_at>=? AND p.status=?",
        (since, "unreadable"))
    pending = _f_total(
        "SELECT COUNT(*) AS n FROM alert_performance p JOIN alerts a "
        "ON a.id=p.alert_id WHERE a.triggered_at>=? AND p.status=?",
        (since, "pending"))
    # Read, but measured from nothing: the alert's cap could not hold its
    # own buy (`repo.record_performance`, $Dacity 2026-10-21). Its own
    # count, or the four parts stop adding up to `scheduled` -- and it is
    # neither unreadable (the read worked) nor mature (no move).
    bad_baseline = _f_total(
        "SELECT COUNT(*) AS n FROM alert_performance p JOIN alerts a "
        "ON a.id=p.alert_id WHERE a.triggered_at>=? AND p.status=?",
        (since, "bad_baseline"))
    return {
        "horizons_scheduled": scheduled,
        "mature": mature,
        "unreadable": unreadable,
        "not_measured_yet": pending,
        "bad_baseline": bad_baseline,
        "horizons": [h[0] for h in (repo.perf_horizons() or [])],
        "why": ("a horizon that has not elapsed has no result -- not a flat "
                "one and not a failed one -- and a token nothing would quote "
                "is UNAVAILABLE rather than absent, because dropping it "
                "conditions every rate on the token still being quotable"),
    }


def foundation(days: int = 90) -> dict:
    """The Data Foundation document: graph, timing, outcomes, in one read."""
    since = int(time.time()) - int(days) * 86400
    return {"window_days": int(days), "graph": graph_health(),
            "timing": timing_health(), "outcomes": outcome_health(since)}


@safe({})
def repair_funding_flags(batches: int = 4, size: int = 500) -> dict:
    """Recompute the service flags on stored funding edges. Bounded.

    Idempotent and resumable: it replays a pure function over the addresses
    already on each row, so running it twice changes nothing the second time.
    `cleared` is the number that matters -- edges that were excluded from
    every relationship because their RECIPIENT was a service. The worker's
    `reconcile_funding_pass` does the same a slice at a time; this is the
    forced re-run, from the start.
    """
    after, totals = 0, {"examined": 0, "changed": 0, "unchanged": 0,
                        "cleared": 0, "set": 0, "ambiguous": 0}
    for _ in range(max(1, int(batches))):
        got = repo.reconcile_funding_flags(after, int(size)) or {}
        for k in totals:
            totals[k] += int(got.get(k) or 0)
        after = int(got.get("after_id") or after)
        if got.get("done"):
            break
    return {"after_id": after, **totals}


def _cluster_seen(chain: str, funder: str, cluster: dict) -> bool:
    """Has this exact cluster already been saved for this funder?

    `save_cluster` INSERTs, so without this a pass every ten minutes would
    write the same group forever and `wallet_clusters` would measure how long
    the bot has been running rather than what it found. Compared on size,
    because a funder gaining a child is a different cluster worth recording
    and a funder gaining nothing is not.
    """
    prior = engine.one(
        "SELECT size FROM wallet_clusters WHERE chain=? AND kind=? "
        "AND evidence LIKE ? ORDER BY created_at DESC LIMIT 1",
        (chain, cluster.get("kind"), f'%"{funder}"%'))
    return bool(prior and int(prior.get("size") or 0) == int(
        cluster.get("size") or 0))
