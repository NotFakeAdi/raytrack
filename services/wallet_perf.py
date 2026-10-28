"""What a wallet has actually done, measured over a window and ranked.

Separate from `wallet_intel` deliberately. That module owns the RECORD -- who
we have seen, when, and what we thought. This one owns the MEASUREMENT -- what
came of it, over 30 days or 90 or a year, and which wallets come out on top.
Keeping them apart is what stops "we saw this wallet 40 times" and "this wallet
made money 40 times" from being written by the same function and then read as
the same fact.

Four rules run through everything below.

**No future leakage.** A window is a filter on WHEN THE SIGNAL HAPPENED, never
on when it was measured. `_window_clause` filters `alerts.triggered_at` and
`positions.closed_ts`; nothing filters on `measured_at`, because doing so would
quietly drop the signals whose outcome arrived late and keep the ones that
resolved fast -- which is a survivorship filter with a date on it.

**An ungraded signal is not a loss.** Rates are computed over the outcomes that
were actually measured, and the number that were not is reported beside them.
Counting a pending 24h horizon as 0% is how every recent wallet acquires a bad
record for the crime of being recent.

**Every ranking has a floor.** `MIN_SAMPLE` per ranking, enforced in SQL with
HAVING rather than filtered afterwards, so the ranking cannot be filled by one
wallet with one lucky trade. §18 asks for this explicitly and it is the whole
difference between a leaderboard and a lottery result.

**No per-row queries.** A ranking is one GROUP BY. A comparison of five wallets
is a handful of queries with an IN clause, not five dossiers.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import measured_sql, safe

# A horizon that was MEASURED, in the spelling the writer actually uses.
#
# These five queries filtered `status='done'`, which nothing has ever written
# -- `repo.record_performance` stores 'ok' -- so every outcome in this module
# came back ungraded in production while the tests, which inserted 'done' by
# hand, passed. `data/repo.py :: measured_sql` is the one place that decides.
MEASURED = measured_sql()
MEASURED_AP = measured_sql("ap")
MEASURED_AP1 = measured_sql("ap1")
MEASURED_AP2 = measured_sql("ap2")

DAY = 86400

# The windows a page may ask for. `all` is None rather than a huge number so
# the clause is dropped entirely -- a cutoff of 1970 still costs an index
# comparison on every row.
WINDOWS: dict[str, int | None] = {
    "30d": 30 * DAY, "90d": 90 * DAY, "6m": 182 * DAY, "1y": 365 * DAY,
    "all": None,
}
DEFAULT_WINDOW = "all"

# Peak multiples, matching `services/query_service` exactly. A 2x is +100%,
# not +200% -- the same arithmetic written twice is the same arithmetic until
# somebody fixes one of them.
MULTIPLES = (("x2", 100.0), ("x5", 400.0), ("x10", 900.0))


def _now() -> int:
    return int(time.time())


def _cutoff(window: str) -> int | None:
    secs = WINDOWS.get(window, WINDOWS[DEFAULT_WINDOW])
    return None if secs is None else _now() - secs


def _median(values: list) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    mid = len(vals) // 2
    return float(vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2)


def _spread(values: list) -> float | None:
    """The p90-p10 band of graded outcomes, in percentage points.

    Used as the stability input to the trust score. Deliberately not a standard
    deviation: with eight samples a standard deviation is a number computed
    from noise, and the band at least says what it is -- how far apart the
    typical good and bad outcomes were.
    """
    vals = sorted(v for v in values if v is not None)
    if len(vals) < 4:
        return None
    lo = vals[int(len(vals) * 0.1)]
    hi = vals[min(len(vals) - 1, int(len(vals) * 0.9))]
    return float(hi - lo)


# --------------------------------------------------------------- outcomes --

@safe([])
def graded_alerts(chain: str, wallet: str, window: str = DEFAULT_WINDOW,
                  limit: int = 1000) -> list:
    """Every alert this wallet was in, with what the market did after it.

    Two queries, never one per alert. The final outcome is the LONGEST horizon
    that finished, not the first -- a 5m reading is not the result, it is the
    first thing that happened.
    """
    addr = norm_address(chain, wallet)
    cut = _cutoff(window)
    args: list = [chain, addr]
    clause = ""
    if cut is not None:
        clause = " AND a.triggered_at >= ?"
        args.append(cut)

    alerts = engine.query(
        f"SELECT DISTINCT a.id, a.token, a.symbol, a.alert_type, "
        f"a.triggered_at, a.peak_roi_pct, a.max_drawdown_pct, a.trigger_mcap, "
        f"o.signal_score, o.buy_usd, o.labels "
        f"FROM wallet_observations o JOIN alerts a ON a.id = o.alert_id "
        f"WHERE o.chain=? AND o.wallet=?{clause} "
        f"ORDER BY a.triggered_at DESC LIMIT ?", tuple(args) + (limit,)) or []
    if not alerts:
        return []

    ids = [a["id"] for a in alerts]
    marks = ",".join("?" for _ in ids)
    perf: dict = {}
    for row in engine.query(
            f"SELECT alert_id, horizon, pct_change, due_ts FROM alert_performance "
            f"WHERE alert_id IN ({marks}) AND {MEASURED} "
            f"AND pct_change IS NOT NULL ORDER BY due_ts ASC", tuple(ids)) or []:
        # Later horizons overwrite earlier ones, so what survives is the last
        # measurement that finished -- the outcome, rather than a checkpoint.
        perf[row["alert_id"]] = row

    for a in alerts:
        got = perf.get(a["id"])
        a["outcome_pct"] = got["pct_change"] if got else None
        a["outcome_horizon"] = got["horizon"] if got else None
        a["labels"] = engine.decode(a.get("labels")) or []
    return alerts


@safe({})
def performance(chain: str, wallet: str, window: str = DEFAULT_WINDOW) -> dict:
    """One wallet's record over one window, with the sample size beside it.

    Every rate carries `graded` and `ungraded`. §5 is explicit that a wallet
    must not be ranked from a tiny sample as though it had a large history,
    and the only defence that survives a redesign is shipping the denominator
    with the number.
    """
    addr = norm_address(chain, wallet)
    cut = _cutoff(window)
    rows = graded_alerts(chain, addr, window)
    closed, open_now = _positions(chain, addr, cut)
    return _summarise(window, cut, rows, closed, open_now)


@safe(([], {}))
def _positions(chain: str, addr: str, cut: int | None) -> tuple[list, dict]:
    """Closed positions inside the window, and the open count.

    Ordered, which it was not. Without an ORDER BY the LIMIT takes an
    arbitrary thousand rows, so the same wallet could summarise differently
    between two reads -- and `windows` below now slices one read into five
    windows, which is only sound if the truncation is the newest rows rather
    than whichever ones the planner happened to reach first.
    """
    args: list = [chain, addr]
    # `+closed_ts` everywhere (.561): with a bare column SQLite answered
    # from `ix_positions_closed` -- EVERY closed position on the chain, in
    # closed order, filtered to this wallet one row at a time -- and the
    # wallet page's profile read took 87 s on production (/health
    # store_lock.readers.recent_slow, 2026-10-28). The unary plus keeps the
    # column off that index, so the wallet's own key (chain, wallet) is used
    # and its rows are sorted: the same rows, the same order.
    clause = ""
    if cut is not None:
        clause = " AND +closed_ts >= ?"
        args.append(cut)
    closed = engine.query(
        f"SELECT token, qty, cost_usd, realised_usd, buys, sells, opened_ts, "
        f"closed_ts FROM positions WHERE chain=? AND wallet=? "
        f"AND +closed_ts IS NOT NULL{clause} "
        f"ORDER BY +closed_ts DESC LIMIT 1000", tuple(args)) or []
    open_now = engine.one(
        "SELECT COUNT(*) AS n, SUM(cost_usd) AS cost FROM positions "
        "WHERE chain=? AND wallet=? AND +closed_ts IS NULL AND qty > 0",
        (chain, addr)) or {}
    return closed, open_now


def _summarise(window: str, cut: int | None, rows: list, closed: list,
               open_now: dict) -> dict:
    """The numbers, from rows already read. No queries -- see `windows`."""
    outcomes = [r["outcome_pct"] for r in rows if r["outcome_pct"] is not None]
    peaks = [r["peak_roi_pct"] for r in rows if r["peak_roi_pct"] is not None]
    draws = [r["max_drawdown_pct"] for r in rows
             if r["max_drawdown_pct"] is not None]
    graded = len(outcomes)
    wins = sum(1 for p in outcomes if p > 0)

    # Positions CLOSED inside the window are supplied by the caller. Realised
    # PnL is the only PnL that is a fact; unrealised is a price we do not hold
    # and is reported as unknown rather than as zero, which is §34 and is also
    # the difference between a ledger and a hope.
    pos_roi = [100.0 * p["realised_usd"] / p["cost_usd"] for p in closed
               if p.get("cost_usd")]
    realised = sum(p["realised_usd"] for p in closed
                   if p.get("realised_usd") is not None) if closed else None
    holds = [p["closed_ts"] - p["opened_ts"] for p in closed
             if p.get("opened_ts") and p.get("closed_ts")
             and p["closed_ts"] > p["opened_ts"]]

    def rate(n: int) -> float | None:
        return None if not graded else round(100.0 * n / graded, 1)

    out = {
        "window": window,
        "since_ts": cut,
        "signals": len(rows),
        "graded": graded,
        "ungraded": len(rows) - graded,
        "wins": wins,
        "losses": graded - wins,
        "win_rate": rate(wins),
        "median_roi": _median(outcomes),
        "avg_roi": (round(sum(outcomes) / graded, 1) if graded else None),
        "best_roi": max(outcomes) if outcomes else None,
        "worst_roi": min(outcomes) if outcomes else None,
        "median_peak": _median(peaks),
        "peak_roi": max(peaks) if peaks else None,
        "graded_peaks": len(peaks),
        "max_drawdown": min(draws) if draws else None,
        "outcome_spread": _spread(outcomes),
        "closed_positions": len(closed),
        "open_positions": open_now.get("n") or 0,
        "open_cost_usd": open_now.get("cost"),
        "realised_usd": realised,
        # Named for what it is. There is no live price in the durable store, so
        # an unrealised figure would be a guess wearing a currency symbol.
        "unrealised_usd": None,
        "unrealised_note": ("not computed - no stored price for the open "
                            "positions; a zero here would be a guess"),
        "position_roi_median": _median(pos_roi),
        "median_hold_seconds": _median(holds),
    }
    for name, floor in MULTIPLES:
        out[f"{name}_rate"] = (None if not peaks else
                               round(100.0 * sum(1 for p in peaks if p >= floor)
                                     / len(peaks), 1))
    return out


@safe({})
def windows(chain: str, wallet: str) -> dict:
    """Every window at once, for the wallet page's period switcher.

    Read ONCE and sliced, rather than five reads that differ only in a cutoff.
    Measured on a seeded store: twenty queries became four, and five of the
    twenty were the same open-position count asked five times -- that one does
    not depend on the window at all.

    Slicing is exact rather than approximate. Both underlying reads are
    newest-first with a LIMIT, so the widest window's rows are a superset of
    every narrower window's: taking the most recent N and then filtering by
    date gives the same set as filtering by date and then taking the most
    recent N. It is also MORE consistent than before -- all five windows now
    describe one snapshot, where five separate reads could straddle a write.
    """
    addr = norm_address(chain, wallet)
    rows = graded_alerts(chain, addr, DEFAULT_WINDOW)
    closed, open_now = _positions(chain, addr, None)
    out = {}
    for w in WINDOWS:
        cut = _cutoff(w)
        if cut is None:
            out[w] = _summarise(w, None, rows, closed, open_now)
            continue
        out[w] = _summarise(
            w, cut,
            [r for r in rows if (r.get("triggered_at") or 0) >= cut],
            [p for p in closed if (p.get("closed_ts") or 0) >= cut],
            open_now)
    return out


# ---------------------------------------------------------- profit capture --

@safe({})
def profit_capture(chain: str, wallet: str, window: str = DEFAULT_WINDOW,
                   limit: int = 100) -> dict:
    """Did the wallet actually realise the move, or only watch it?

    Token peak against wallet exit, per closed position (§17). The peak is
    taken from alerts on that token THAT THIS WALLET WAS IN, so it is a move
    the wallet was demonstrably present for -- a token's all-time peak from
    before they arrived would flatter or damn them for something else.

    Returns rows and a median. Anything where either side is unknown is
    excluded and counted, never imputed: a capture ratio built on a guessed
    peak is a number that looks like measurement.
    """
    addr = norm_address(chain, wallet)
    cut = _cutoff(window)
    args: list = [chain, addr]
    clause = ""
    if cut is not None:
        clause = " AND +p.closed_ts >= ?"
        args.append(cut)

    # `+` keeps `ix_positions_closed` (the whole chain) out of a one-wallet
    # read, as in `_positions`.
    closed = engine.query(
        f"SELECT p.token, p.cost_usd, p.realised_usd, p.buys, p.sells, "
        f"p.opened_ts, p.closed_ts FROM positions p "
        f"WHERE p.chain=? AND p.wallet=? AND +p.closed_ts IS NOT NULL "
        f"AND p.cost_usd > 0{clause} ORDER BY +p.closed_ts DESC LIMIT ?",
        tuple(args) + (limit,)) or []
    if not closed:
        return {"rows": [], "median_capture": None, "measured": 0,
                "unmeasurable": 0,
                "note": "no closed position with a recorded cost"}

    tokens = [p["token"] for p in closed]
    marks = ",".join("?" for _ in tokens)
    peaks = {
        r["token"]: r["peak"]
        for r in engine.query(
            f"SELECT a.token, MAX(a.peak_roi_pct) AS peak "
            f"FROM wallet_observations o JOIN alerts a ON a.id = o.alert_id "
            f"WHERE o.chain=? AND o.wallet=? AND a.token IN ({marks}) "
            f"AND a.peak_roi_pct IS NOT NULL GROUP BY a.token",
            (chain, addr, *tokens)) or []
    }
    symbols = {
        r["address"]: r["symbol"]
        for r in engine.query(
            f"SELECT address, symbol FROM tokens WHERE chain=? "
            f"AND address IN ({marks})", (chain, *tokens)) or []
    }

    rows, ratios, skipped = [], [], 0
    for p in closed:
        exit_roi = 100.0 * p["realised_usd"] / p["cost_usd"]
        peak = peaks.get(p["token"])
        capture = None
        if peak is not None and peak > 0:
            capture = round(100.0 * exit_roi / peak, 1)
            ratios.append(capture)
        else:
            skipped += 1
        rows.append({
            "token": p["token"], "symbol": symbols.get(p["token"]),
            "cost_usd": p["cost_usd"], "realised_usd": p["realised_usd"],
            "exit_roi_pct": round(exit_roi, 1),
            "token_peak_pct": peak,
            "capture_pct": capture,
            "closed_ts": p["closed_ts"],
            "why_unmeasured": (None if capture is not None else
                               "no alert on this token recorded a peak while "
                               "this wallet was in it"),
        })
    return {"rows": rows, "median_capture": _median(ratios),
            "measured": len(ratios), "unmeasurable": skipped,
            "note": "exit ROI against the peak of a move this wallet was in"}


# ---------------------------------------------------------- style inputs --

@safe({})
def style_stats(chain: str, wallet: str) -> dict:
    """The measurements `intel.style` classifies from. Four bounded queries."""
    addr = norm_address(chain, wallet)

    trades = engine.one(
        "SELECT COUNT(*) AS n, "
        "SUM(CASE WHEN side='buy' THEN 1 ELSE 0 END) AS buys, "
        "SUM(CASE WHEN side='sell' THEN 1 ELSE 0 END) AS sells, "
        "COUNT(DISTINCT token) AS tokens, MIN(ts) AS first_ts, MAX(ts) AS last_ts "
        "FROM trades WHERE chain=? AND wallet=?", (chain, addr)) or {}

    pos = engine.query(
        "SELECT token, cost_usd, buys, sells, opened_ts, closed_ts "
        "FROM positions WHERE chain=? AND wallet=? LIMIT 1000",
        (chain, addr)) or []
    costed = [p for p in pos if (p.get("cost_usd") or 0) > 0]
    total_cost = sum(p["cost_usd"] for p in costed)
    holds = [p["closed_ts"] - p["opened_ts"] for p in pos
             if p.get("opened_ts") and p.get("closed_ts")
             and p["closed_ts"] > p["opened_ts"]]

    span = None
    if trades.get("first_ts") and trades.get("last_ts"):
        span = max(1.0, (trades["last_ts"] - trades["first_ts"]) / DAY)

    perf = performance(chain, addr, "all")

    return {
        "trades": trades.get("n") or 0,
        "buys": trades.get("buys") or 0,
        "sells": trades.get("sells") or 0,
        "unique_tokens": trades.get("tokens") or 0,
        "active_days": span,
        "closed_positions": sum(1 for p in pos if p.get("closed_ts")),
        "open_positions": sum(1 for p in pos if not p.get("closed_ts")),
        "costed_positions": len(costed),
        "tokens_with_repeat_buys": sum(1 for p in pos if (p.get("buys") or 0) > 1),
        "largest_position_share": (None if not total_cost else
                                   max(p["cost_usd"] for p in costed) / total_cost),
        "median_hold_seconds": _median(holds),
        "graded": perf.get("graded"),
        "median_peak_after_entry": perf.get("median_peak"),
        # Entry timing needs a priced buy set against the token's own observed
        # range, and the store does not carry one for most wallets. Left None
        # so `intel.style` reports it as undecidable instead of guessing.
        "entry_position_in_range": None,
        "entry_priced_buys": 0,
    }


# --------------------------------------------------------------- rankings --

# Every ranking's floor, and the column it ranks on. In one table so a reader
# can audit the floors without reading nine queries -- and so raising one is a
# one-line change rather than a hunt.
RANKINGS: dict[str, dict] = {
    "profit_takers": {
        "title": "Best profit takers",
        "note": "Realised only, over positions that closed and could be priced.",
        "min": 3, "unit": "closed positions"},
    "consistent": {
        "title": "Most consistent",
        "note": "Highest share of graded signals that went positive.",
        "min": 6, "unit": "graded outcomes"},
    "early": {
        "title": "Best early buyers",
        # AVERAGE, which is what the SQL computes (`AVG(a.peak_roi_pct)`).
        # It said "median" on three surfaces and has never been one: a true
        # median needs the rows, which is affordable on one wallet's page
        # (`performance()` does compute it) and is a per-row query on a
        # leaderboard. The same distinction `dossier` already spells out --
        # the number is fine, the word was not.
        "note": "Highest AVERAGE peak AFTER we saw them enter. A median "
                "would need every graded row per wallet; the wallet's own "
                "page carries one.",
        "min": 5, "unit": "graded outcomes"},
    "x2": {"title": "Best 2x hit rate", "note": "Peak reached +100% or better.",
           "min": 5, "unit": "graded outcomes"},
    "x5": {"title": "Best 5x hit rate", "note": "Peak reached +400% or better.",
           "min": 5, "unit": "graded outcomes"},
    "x10": {"title": "Best 10x hit rate", "note": "Peak reached +900% or better.",
            "min": 5, "unit": "graded outcomes"},
    "dca": {"title": "Best DCA wallets",
            "note": "Tokens this wallet built a position in over several buys.",
            "min": 3, "unit": "staged positions"},
    "dormant": {"title": "Best dormant re-entries",
                "note": "Dormancy confidence is the bot's own verdict at the time.",
                "min": 2, "unit": "dormant signals"},
    "fresh": {"title": "Best fresh wallets",
              "note": "Wallets first seen as freshies that kept appearing.",
              "min": 2, "unit": "fresh signals"},
    # NOTHING WRITES THIS SCORE. `wallet_scores` had one writer
    # (`refresh_trust`, kind 'trust', uncalled and deleted on the 2026-10-09
    # brief) and `repo.put_score`, which would write the rest, has no
    # callers -- so this list has been empty in
    # every deployment since it shipped, under an empty state reading "no
    # wallet has enough graded history", which is a claim about the
    # wallets and was really a fact about the store. `ranking()` fills
    # `meta.unavailable` for it rather than letting the generic sentence
    # stand.
    "smart_money": {"title": "Best smart money",
                    "note": "From the independent smart-money score, not from PnL alone.",
                    "min": 1, "unit": "scored wallets",
                    "needs_score": "smart_money"},
    "discovery": {"title": "Highest discovery value",
                  "note": "How much the wallet has been worth to us, not how good a trader it is.",
                  "min": 3, "unit": "sightings"},
}


#: What the `wallets` row can tell us about a ranked wallet that the
#: ranking's own query does not. Every one of these is already stored and
#: was already being thrown away.
WALLET_FACTS = ("worth_usd", "worth_kind", "observed_capital",
                "position_count", "unique_tokens", "best_signal",
                "discovery_value", "discovery_count", "tx_count",
                "tx_count_exact", "first_observed_ts", "last_observed_ts",
                "data_quality")


@safe(None)
def _attach_wallet_facts(rows: list) -> None:
    """Fill in what `wallets` knows about each ranked wallet. ONE query.

    The Rankings page renders "Wealth" and "Last seen" on EVERY ranking,
    but only `discovery` and `smart_money` ever touched the `wallets`
    table -- so on the other nine those two headings sat over a column
    that could not have a value, on every row, for ever. Reported as
    "complete info isn't available ... don't skip any boxes unfilled",
    and that is what it was: a heading over a fact nobody had asked for.

    ATTACHED HERE RATHER THAN JOINED IN ELEVEN QUERIES. Nine of the
    branches group over `wallet_observations` or `positions`, so a join
    would have to be written nine times and would then be nine places
    that drift -- the file's own shared-query comment says the same
    thing. One batched read over at most `limit` wallets, keyed on the
    UNIQUE (chain, address) index, costs one query for the whole page.

    IT NEVER OVERWRITES. A branch that already selected `worth_usd` or a
    `last_seen` of its own keeps it: `discovery` means the wallet's own
    rollup and `profit_takers` means the last position it closed, and
    quietly replacing one with the other would make a column mean two
    things depending on which tab you were on.
    """
    pairs = {(r.get("chain"), r.get("wallet")) for r in rows
             if r.get("chain") and r.get("wallet")}
    if not pairs:
        return
    # ONE COLUMN IN THE `IN`, and the chain matched in Python. A row-value
    # `IN ((?,?),(?,?))` says exactly what is meant and is standard SQL,
    # but it is not a shape this repo has ever run through the Postgres
    # translation, and `pgcheck` only sees statements a seeded pass
    # actually executes -- so it would ship unverified. A single-column
    # `IN ({marks})` is the shape this repo runs in dozens of other
    # queries, and the pair match below keeps it exact: the same 0x
    # address is a different wallet on Base and on Ethereum.
    addrs = sorted({w for _c, w in pairs})
    marks = ",".join("?" for _ in addrs)
    got = engine.query(
        f"SELECT chain, address, {', '.join(WALLET_FACTS)} FROM wallets "
        f"WHERE address IN ({marks})", tuple(addrs)) or []
    by = {(r["chain"], r["address"]): r for r in got}
    for r in rows:
        w = by.get((r.get("chain"), r.get("wallet"))) or {}
        for k in WALLET_FACTS:
            if r.get(k) is None:
                r[k] = w.get(k)
        # `last_seen` is the one the page renders, and two branches --
        # profit_takers and dca -- produce none at all, so the column was
        # a dash on every row of both. The wallet's own last sighting is
        # the same claim the other nine make.
        if r.get("last_seen") is None:
            r["last_seen"] = w.get("last_observed_ts")
        # A CHAIN THAT CANNOT ANSWER IS NOT A MISSING READING. BNB and
        # Robinhood are watch-and-price only -- no portfolio source --
        # so a blank there is a limit, not a gap, and the page has a
        # different word for each.
        st = worth_state(r.get("chain"), r.get("worth_usd"))
        if st:
            r["worth_state"] = st


#: Chains with no free portfolio source, so "worth" can never be read
#: there. `evm-chains.md`: BNB and Robinhood are watch-and-price only.
#:
#: DERIVED FROM THE CHAIN REGISTRY, not typed out. `audit/chains.py` already
#: records which chains can answer PORTFOLIO, and a second hand-written list
#: is a sixth chain away from disagreeing with it.
def _no_portfolio() -> tuple:
    try:
        from audit import chains as _ch
        return tuple(c.key for c in _ch.ALL
                     if _ch.PORTFOLIO not in c.capabilities)
    except Exception:                                        # noqa: BLE001
        return ("bnb", "robinhood")


NO_PORTFOLIO = _no_portfolio()


def worth_state(chain: str | None, worth_usd) -> str | None:
    """Which kind of absence a blank `worth_usd` is, or None if it is not one.

    A CHAIN THAT CANNOT ANSWER IS NOT A MISSING READING. BNB and Robinhood
    are watch-and-price only -- no portfolio source -- so a blank there is
    a limit the page has a different word for (UNSUPPORTED), not a gap
    somebody could go and fill (NOT MEASURED).

    This lived inside `_attach_wallet_facts`, which only the rankings call,
    so every other surface that prints wallet worth -- the candidates
    queue, the wallets list, discovery, the quick views -- showed a BNB
    wallet's blank as an unfilled gap. The distinction is a fact about the
    chain, not about which page is asking.
    """
    if worth_usd is not None:
        return None
    return "unsupported" if (chain or "") in NO_PORTFOLIO else "not_measured"


def attach_worth_state(rows, *, chain_key: str = "chain",
                       worth_key: str = "worth_usd"):
    """Stamp `worth_state` on every row that has no worth. In place."""
    for r in rows or []:
        if isinstance(r, dict) and r.get(worth_key) is None:
            st = worth_state(r.get(chain_key), r.get(worth_key))
            if st:
                r["worth_state"] = st
    return rows


def _done(rows: list, spec: dict, kind: str, window: str,
          exclude_bots: bool, floor: int) -> dict:
    """Every ranking leaves through here, enriched, with its meta.

    Seven `return {"rows": ..., "meta": _meta(...)}` lines meant seven
    places to remember a new step, and the branch nobody remembered is
    the one that ships a column of dashes. One exit; a branch added
    tomorrow gets the wallet facts without being told.
    """
    _attach_wallet_facts(rows)
    meta = _meta(spec, kind, window, exclude_bots, floor)
    # A RANKING OVER A COLUMN NOTHING WRITES IS NOT A QUIET WEEK.
    #
    # The generic empty state blames the wallets ("no wallet has enough
    # graded history"). For a ranking that reads a score with no writer
    # that sentence is false in the one way this project minds most: a
    # failed lookup presented as a finding. Checked rather than hardcoded,
    # so the day a scorer lands the note disappears by itself.
    need = spec.get("needs_score")
    if need and not rows:
        from data import engine as _e
        n = _e.scalar("SELECT COUNT(*) AS n FROM wallet_scores WHERE kind=?",
                      (need,), default=0) or 0
        if not n:
            meta["unavailable"] = (
                f"Nothing writes a {need.replace('_', ' ')} score yet, so "
                f"this list cannot be built. It is not that no wallet "
                f"qualifies.")
    return {"rows": rows, "meta": meta}


@safe({"rows": [], "meta": {}})
def _bot_note(exclude_bots: bool) -> str:
    from services import wallet_intel as _wi
    return _wi.bot_note(exclude_bots)


def _bot_scored() -> bool:
    from services import wallet_intel as _wi
    return _wi.bot_scores_exist()


def ranking(kind: str, *, chain: str | None = None, limit: int = 25,
            window: str = DEFAULT_WINDOW, exclude_bots: bool = True,
            min_sample: int | None = None) -> dict:
    """One ranking, one GROUP BY, one floor enforced in SQL.

    `exclude_bots` defaults ON, per §7. A wallet with no bot score is NOT
    excluded -- unscored is not the same as clean, and dropping the wallets we
    have not examined would quietly make the rankings a list of well-studied
    wallets.
    """
    spec = RANKINGS.get(kind)
    if not spec:
        return {"rows": [], "meta": {"error": f"unknown ranking {kind!r}",
                                     "available": sorted(RANKINGS)}}
    cut = _cutoff(window)
    # Part 21: an operator may RAISE a ranking's floor, never lower it. The
    # ranking's own minimum is what makes a place on the list mean anything.
    floor = max(int(spec["min"]), int(min_sample or 0))
    args: list = []
    where = ["1=1"]
    if chain:
        where.append("o.chain = ?")
        args.append(chain)
    if cut is not None:
        where.append("a.triggered_at >= ?")
        args.append(cut)
    w = " AND ".join(where)
    bot_join = ("LEFT JOIN wallet_scores b ON b.chain=o.chain "
                "AND b.wallet=o.wallet AND b.kind='bot' ")
    bot_where = " AND (b.score IS NULL OR b.score < 60) " if exclude_bots else " "

    if kind == "profit_takers":
        pw = ["p.cost_usd > 0", "p.closed_ts IS NOT NULL"]
        pargs: list = []
        if chain:
            pw.append("p.chain = ?")
            pargs.append(chain)
        if cut is not None:
            pw.append("p.closed_ts >= ?")
            pargs.append(cut)
        rows = engine.query(
            f"SELECT p.chain, p.wallet, SUM(p.realised_usd) AS realised, "
            f"SUM(p.cost_usd) AS cost, COUNT(*) AS closed, "
            f"SUM(CASE WHEN p.realised_usd > 0 THEN 1 ELSE 0 END) AS wins "
            f"FROM positions p "
            f"LEFT JOIN wallet_scores b ON b.chain=p.chain AND b.wallet=p.wallet "
            f"AND b.kind='bot' "
            f"WHERE {' AND '.join(pw)}"
            f"{' AND (b.score IS NULL OR b.score < 60)' if exclude_bots else ''} "
            f"GROUP BY p.chain, p.wallet HAVING COUNT(*) >= ? "
            f"ORDER BY SUM(p.realised_usd) DESC LIMIT ?",
            tuple(pargs) + (floor, limit)) or []
        for r in rows:
            r["win_rate"] = (round(100.0 * r["wins"] / r["closed"], 1)
                             if r["closed"] else None)
            r["roi_pct"] = (round(100.0 * r["realised"] / r["cost"], 1)
                            if r.get("cost") else None)
            r["metric"] = r["realised"]
            r["sample"] = r["closed"]
        return _done(rows, spec, kind, window, exclude_bots, floor)

    if kind == "dca":
        pw = ["p.buys > 1"]
        pargs = []
        # THE WINDOW TABS WERE DECORATIVE HERE AND NOWHERE ELSE. Every
        # other branch applies the cutoff -- profit_takers on
        # `closed_ts`, the observation branches through `w`, and
        # smart_money and discovery were explicitly fixed to append it
        # with a comment reading "a filter that silently does nothing
        # is worse than no filter". This one built its WHERE and never
        # looked at `cut`, so 7D and 1Y returned the same rows.
        if cut is not None:
            pw.append("p.opened_ts >= ?")
            pargs.append(cut)
        if chain:
            pw.append("p.chain = ?")
            pargs.append(chain)
        rows = engine.query(
            f"SELECT p.chain, p.wallet, COUNT(*) AS staged, SUM(p.buys) AS buys, "
            f"SUM(p.cost_usd) AS cost, SUM(p.realised_usd) AS realised "
            f"FROM positions p "
            f"LEFT JOIN wallet_scores b ON b.chain=p.chain AND b.wallet=p.wallet "
            f"AND b.kind='bot' "
            f"WHERE {' AND '.join(pw)}"
            f"{' AND (b.score IS NULL OR b.score < 60)' if exclude_bots else ''} "
            f"GROUP BY p.chain, p.wallet HAVING COUNT(*) >= ? "
            f"ORDER BY COUNT(*) DESC, SUM(p.buys) DESC LIMIT ?",
            tuple(pargs) + (floor, limit)) or []
        for r in rows:
            r["metric"] = r["staged"]
            r["sample"] = r["staged"]
        return _done(rows, spec, kind, window, exclude_bots, floor)

    if kind == "dormant":
        rows = engine.query(
            f"SELECT o.chain, o.wallet, COUNT(*) AS signals, "
            f"AVG(i.dormancy_confidence) AS confidence, "
            f"MAX(i.gap_sec) AS longest_gap, AVG(i.gap_ratio) AS gap_ratio, "
            f"AVG(o.signal_score) AS avg_signal, MAX(a.peak_roi_pct) AS best_peak, "
            f"MAX(o.observed_at) AS last_seen "
            f"FROM wallet_observations o "
            f"JOIN alerts a ON a.id = o.alert_id "
            f"JOIN alert_intel i ON i.alert_id = o.alert_id AND i.wallet = o.wallet "
            f"{bot_join}"
            f"WHERE {w} AND i.dormancy_confidence IS NOT NULL{bot_where}"
            f"GROUP BY o.chain, o.wallet HAVING COUNT(*) >= ? "
            f"ORDER BY AVG(i.dormancy_confidence) DESC, COUNT(*) DESC LIMIT ?",
            tuple(args) + (floor, limit)) or []
        for r in rows:
            r["metric"] = r["confidence"]
            r["sample"] = r["signals"]
        return _done(rows, spec, kind, window, exclude_bots, floor)

    if kind == "fresh":
        rows = engine.query(
            f"SELECT o.chain, o.wallet, COUNT(*) AS signals, "
            f"AVG(o.signal_score) AS avg_signal, MAX(a.peak_roi_pct) AS best_peak, "
            f"COUNT(DISTINCT o.token) AS tokens, MAX(o.observed_at) AS last_seen "
            f"FROM wallet_observations o JOIN alerts a ON a.id = o.alert_id "
            f"{bot_join}"
            # `is_fresh`, NOT two leading-wildcard LIKEs -- one of them
            # over a JSON blob, which is the one predicate shape no index
            # can answer, on the table that grows fastest here. The flag
            # is written with the row (`data/registry._is_fresh`, the same
            # substring test) and backfilled once for older rows, so this
            # lists exactly the sightings it used to.
            f"WHERE {w} AND o.is_fresh = 1{bot_where}"
            f"GROUP BY o.chain, o.wallet HAVING COUNT(*) >= ? "
            f"ORDER BY COUNT(*) DESC, AVG(o.signal_score) DESC LIMIT ?",
            tuple(args) + (floor, limit)) or []
        for r in rows:
            r["metric"] = r["signals"]
            r["sample"] = r["signals"]
        return _done(rows, spec, kind, window, exclude_bots, floor)

    if kind == "smart_money":
        cw = ["s.kind='smart_money'", "s.score IS NOT NULL"]
        cargs: list = []
        if chain:
            cw.append("s.chain = ?")
            cargs.append(chain)
        # THE WINDOW ACTUALLY NARROWS IT NOW. This branch and `discovery`
        # both built their own WHERE and never appended the cut, so the
        # 30D / 90D / 6M / 1Y tabs changed the heading and nothing else --
        # every window returned the same rows and the page said which
        # window it was showing. A filter that silently does nothing is
        # worse than no filter, because the reader believes it.
        if cut is not None:
            cw.append("w.last_observed_ts >= ?")
            cargs.append(cut)
        rows = engine.query(
            f"SELECT s.chain, s.wallet, s.score AS metric, s.score, "
            f"w.discovery_count AS sample, w.unique_tokens, w.worth_usd, "
            f"w.last_observed_ts AS last_seen "
            f"FROM wallet_scores s "
            f"LEFT JOIN wallets w ON w.chain=s.chain AND w.address=s.wallet "
            f"LEFT JOIN wallet_scores b ON b.chain=s.chain AND b.wallet=s.wallet "
            f"AND b.kind='bot' "
            f"WHERE {' AND '.join(cw)} "
            f"AND COALESCE(w.discovery_count,0) >= ?"
            f"{' AND (b.score IS NULL OR b.score < 60)' if exclude_bots else ''} "
            f"ORDER BY s.score DESC LIMIT ?",
            tuple(cargs) + (floor, limit)) or []
        return _done(rows, spec, kind, window, exclude_bots, floor)

    if kind == "discovery":
        cw = ["w.discovery_value IS NOT NULL"]
        cargs = []
        if chain:
            cw.append("w.chain = ?")
            cargs.append(chain)
        # See the note in `smart_money`: the window tabs were decorative
        # on both of the rankings that read the `wallets` table.
        if cut is not None:
            cw.append("w.last_observed_ts >= ?")
            cargs.append(cut)
        rows = engine.query(
            f"SELECT w.chain, w.address AS wallet, w.discovery_value AS metric, "
            f"w.discovery_value, w.discovery_count AS sample, w.unique_tokens, "
            f"w.best_signal, w.worth_usd, w.worth_kind, w.discovery_detail, "
            f"w.discovery_computed_at, w.last_observed_ts AS last_seen "
            f"FROM wallets w "
            f"LEFT JOIN wallet_scores b ON b.chain=w.chain AND b.wallet=w.address "
            f"AND b.kind='bot' "
            f"WHERE {' AND '.join(cw)} AND COALESCE(w.discovery_count,0) >= ?"
            f"{' AND (b.score IS NULL OR b.score < 60)' if exclude_bots else ''} "
            f"ORDER BY w.discovery_value DESC LIMIT ?",
            tuple(cargs) + (floor, limit)) or []
        # THE SCORE'S OWN HONESTY, which it has always carried and nothing
        # has ever shown. `intel/discovery.py` returns a confidence band
        # and a `missing` list naming each part it could not compute, and
        # `refresh_discovery` stores both -- so 41.3 resting on three
        # sightings with no graded outcome rendered byte-identically to
        # 41.3 resting on thirty with twelve graded. A number whose
        # evidence is invisible is the one thing this file's own floor
        # exists to prevent, one layer up.
        #
        # PROJECTED, NOT SHIPPED WHOLE. `discovery_detail` also carries
        # the evidence parts and a recommendation; the page needs three
        # fields. And DECODED here: `JSON_` is TEXT on SQLite (which is
        # what production runs) and a parsed object on Postgres, so
        # passing it through raw is one field with two shapes.
        for r in rows:
            d = (engine.decode(r.pop("discovery_detail", None))
                 or {}).get("score") or {}
            r["discovery_confidence"] = d.get("confidence")
            r["discovery_reason"] = d.get("reason") or None
            r["discovery_missing"] = d.get("missing") or []
        return _done(rows, spec, kind, window, exclude_bots, floor)

    # The outcome-shaped rankings share one query and differ only in what they
    # rank on -- written once so a fix to the join reaches all four.
    metric = {
        "consistent": "100.0 * SUM(CASE WHEN ap.pct_change > 0 THEN 1 ELSE 0 END) "
                      "/ COUNT(*)",
        "early": "AVG(a.peak_roi_pct)",
        "x2": "100.0 * SUM(CASE WHEN a.peak_roi_pct >= 100 THEN 1 ELSE 0 END) "
              "/ COUNT(*)",
        "x5": "100.0 * SUM(CASE WHEN a.peak_roi_pct >= 400 THEN 1 ELSE 0 END) "
              "/ COUNT(*)",
        "x10": "100.0 * SUM(CASE WHEN a.peak_roi_pct >= 900 THEN 1 ELSE 0 END) "
               "/ COUNT(*)",
    }[kind]
    graded_join = ("JOIN alert_performance ap ON ap.alert_id = o.alert_id "
                   "AND " + MEASURED_AP + " AND ap.pct_change IS NOT NULL ")
    peak_only = kind in ("early", "x2", "x5", "x10")
    rows = engine.query(
        f"SELECT o.chain, o.wallet, COUNT(*) AS sample, {metric} AS metric, "
        f"AVG(a.peak_roi_pct) AS avg_peak, MIN(a.max_drawdown_pct) AS drawdown, "
        f"COUNT(DISTINCT o.token) AS tokens, MAX(o.observed_at) AS last_seen "
        f"FROM wallet_observations o JOIN alerts a ON a.id = o.alert_id "
        f"{'' if peak_only else graded_join}{bot_join}"
        f"WHERE {w}{' AND a.peak_roi_pct IS NOT NULL' if peak_only else ''}"
        f"{bot_where}"
        f"GROUP BY o.chain, o.wallet HAVING COUNT(*) >= ? "
        f"ORDER BY metric DESC, COUNT(*) DESC LIMIT ?",
        tuple(args) + (floor, limit)) or []
    return _done(rows, spec, kind, window, exclude_bots, floor)


def _meta(spec: dict, kind: str, window: str, exclude_bots: bool,
          floor: int | None = None) -> dict:
    floor = int(floor if floor is not None else spec["min"])
    return {
        "kind": kind, "title": spec["title"], "note": spec["note"],
        "window": window,
        "min_sample": floor, "base_min_sample": spec["min"],
        "sample_unit": spec["unit"],
        "excludes_bots": exclude_bots,
        "floor_note": (f"Wallets with fewer than {floor} "
                       f"{spec['unit']} are not ranked at all - a floor, not a "
                       f"filter applied afterwards."),
        # ONE sentence, from one place. Two copies of a claim about the
        # same column is how one of them stays wrong after the other is
        # fixed.
        "bot_note": _bot_note(exclude_bots),
        "bot_scored": _bot_scored(),
    }


# §25. Which question each ranking answers, so eleven flat tabs become four
# groups a reader can navigate. Grouped HERE rather than in the page: a
# ranking added to RANKINGS without a group shows up under "Other" instead of
# silently vanishing from a hardcoded TypeScript list.
RANKING_GROUPS = {
    "QUALITY": ("How good is this wallet?",
                ("consistent", "profit_takers", "smart_money")),
    "ENTRY": ("How early does it get in?", ("early", "x2", "x5", "x10")),
    "BEHAVIOUR": ("How does it trade?", ("dca", "dormant", "fresh")),
    "DISCOVERY": ("What is it worth to us?", ("discovery",)),
}


@safe([])
def rankings_available() -> list:
    return [{"kind": k, **{n: v[n] for n in ("title", "note", "min", "unit")},
             "group": _group_of(k)}
            for k, v in RANKINGS.items()]


def _group_of(kind: str) -> str:
    for name, (_why, kinds) in RANKING_GROUPS.items():
        if kind in kinds:
            return name
    return "OTHER"


@safe([])
def ranking_groups() -> list:
    """The groups, in reading order, each with the rankings it holds.

    A ranking with no group is reported under OTHER rather than dropped --
    an unlisted ranking is a thing somebody has to notice, and a page that
    silently omits it is how a feature ships invisible.
    """
    out = []
    for name, (why, kinds) in RANKING_GROUPS.items():
        rows = [{"kind": k, "title": RANKINGS[k]["title"]}
                for k in kinds if k in RANKINGS]
        if rows:
            out.append({"group": name, "why": why, "rankings": rows})
    ungrouped = [k for k in RANKINGS if _group_of(k) == "OTHER"]
    if ungrouped:
        out.append({"group": "OTHER",
                    "why": "not yet filed under a heading",
                    "rankings": [{"kind": k, "title": RANKINGS[k]["title"]}
                                 for k in ungrouped]})
    return out


# -------------------------------------------------------------- comparison --

# Two is the fewest that is a comparison; five is where a table stops being
# readable on one screen and starts being a spreadsheet with worse tooling.
COMPARE_MIN, COMPARE_MAX = 2, 5


@safe({"rows": [], "note": ""})
def compare(wallets: list, windows_wanted=("30d", "90d", "1y", "all")) -> dict:
    """Two to five wallets, side by side, on the axes that decide a promotion.

    Deliberately not a score. The columns are laid out and the reader decides
    -- a "winner" computed here would be a fourth ranking that nobody asked
    for, built from the three that already disagree.
    """
    from intel import trust
    from services import wallet_intel

    picked = [w for w in (wallets or [])
              if isinstance(w, dict) and w.get("chain") and w.get("address")]
    if not COMPARE_MIN <= len(picked) <= COMPARE_MAX:
        return {"rows": [], "note": f"pick between {COMPARE_MIN} and "
                                    f"{COMPARE_MAX} wallets"}

    rows = []
    for w in picked:
        chain, addr = w["chain"], norm_address(w["chain"], w["address"])
        stats = wallet_intel.discovery_stats(chain, addr)
        tstats = wallet_intel.trust_stats(chain, addr)
        w_all = windows(chain, addr) or {}
        row = {
            "chain": chain, "address": addr,
            "discovery_value": stats.get("discovery_value"),
            "bot_score": stats.get("bot_score"),
            "observations": stats.get("observations"),
            "unique_tokens": stats.get("unique_tokens"),
            "trust": trust.score(tstats).as_dict(),
            "status": (wallet_intel.registry.status_of(chain, addr) or {}).get("status"),
            # ONE READ, SLICED, not one read per window. `windows()`
            # exists for exactly this and the wallet page already uses
            # it: `performance()` per window is four reads each, so five
            # wallets at four windows was eighty queries to fill a
            # comparison table -- and five separate reads can straddle a
            # write, so the columns could describe different moments.
            "windows": {win: w_all[win] for win in windows_wanted
                        if win in w_all},
        }
        reg = engine.one("SELECT worth_usd, worth_kind, discovery_value, "
                         "data_quality FROM wallets WHERE chain=? AND address=?",
                         (chain, addr)) or {}
        row.update({k: reg.get(k) for k in
                    ("worth_usd", "worth_kind", "data_quality")})
        row["discovery_value"] = reg.get("discovery_value")

        # Part 29 asks for quality, entry, exits and consistency beside the
        # three axes. Each is read from where it is already measured; none is
        # computed here, and an unmeasured one stays None.
        # THE SAME COMPOSITE THE CARD PRINTS, not one of its four inputs.
        #
        # This read `wallet_scores WHERE kind='smart_money'` and labelled it
        # "Wallet Quality", which is the heading the Telegram card uses for
        # `intel.signal.wallet_quality` -- smart money AND trader, lifted by
        # a measured win rate, pulled down by automation. So the same wallet
        # could read 74 here and 61 on its card, with nothing on either
        # surface to say why.
        #
        # One function now (`intel.signal.quality_from_scores`), fed the
        # four scores in one read instead of one. It returns None with a
        # reason for a wallet it cannot judge, which is what the column
        # showed anyway for a wallet with no smart-money score.
        # THE PROFILE DOCUMENT FIRST, `wallet_scores` as the fallback.
        #
        # `wallet_scores` had exactly one writer -- `refresh_trust`, kind
        # 'trust', uncalled and deleted on the 2026-10-09 brief -- and
        # `repo.put_score`, which would write the rest, has no callers. So
        # every `kind='smart_money'` read in this file asks
        # a table that is empty in every row, in every deployment, always.
        # The numbers DO exist: the profiler writes them into
        # `wallet_profiles`, which is what the Telegram card has been
        # reading all along. That is the whole of the two-stores split --
        # one surface read the store with the data in it and the other
        # read the empty one.
        from intel import profile as _prof
        from intel import signal as _sig
        doc = _prof.load(chain, addr, max_age=86400) or {}
        scores = doc.get("scores") or {}
        if not scores:
            scores = {r["kind"]: {"score": r["score"]} for r in (engine.query(
                "SELECT kind, score FROM wallet_scores WHERE chain=? "
                "AND wallet=? AND kind IN "
                "('smart_money','trader','bot','machine')",
                (chain, addr)) or [])}
        trading = doc.get("trading") or {
            "win_rate": (None if not (stats.get("graded") or 0)
                         else round(100.0 * (stats.get("wins") or 0)
                                    / stats["graded"], 1)),
            "graded_positions": stats.get("graded")}
        q = _sig.quality_from_scores(scores, trading)
        row["wallet_quality"] = q.get("score")
        row["wallet_quality_basis"] = "profile" if doc else "scores"
        # WHY it is absent, where it is absent. A blank column with no
        # reason is the thing that gets "fixed" by defaulting it to zero.
        row["wallet_quality_confidence"] = q.get("confidence")
        row["wallet_quality_reason"] = q.get("reason")
        early = engine.one(
            "SELECT early_entry FROM discovery_wallets WHERE chain=? AND "
            "wallet=? AND early_entry IS NOT NULL ORDER BY run_id DESC LIMIT 1",
            (chain, addr)) or {}
        row["early_entry"] = early.get("early_entry")
        cap = profit_capture(chain, addr) or {}
        row["exits"] = {"median_capture": cap.get("median_capture"),
                        "measured": cap.get("measured") or 0}
        # Consistency is the discovery score's own part -- how widely the
        # results are spread across tokens rather than one lucky contract --
        # as a share of what that part can earn. None when it was not scored.
        from intel import discovery as _disc
        parts = ((_disc.score(stats).as_dict().get("evidence") or {})
                 .get("parts") or {})
        cons = parts.get("consistency")
        row["consistency"] = (round(100.0 * cons / _disc.WEIGHTS["consistency"])
                              if cons is not None else None)
        rows.append(row)
    return {"rows": rows,
            "note": "Laid out, not scored - the axes disagree and the reader "
                    "decides which one matters for this decision."}


# ------------------------------------------------------------------ origin --

@safe({})
def origin(chain: str, wallet: str) -> dict:
    """The wallet's first-ever anything, and how sure we are of it (§11).

    Three states, and the distinction is the entire point:

        VERIFIED  the explorer gave us an exact transaction count and a first
                  transaction, so the earliest thing we hold IS the earliest
                  thing there is
        PARTIAL   we hold history, but it is a floor from a read that stopped
                  paging -- the earliest thing we hold is the earliest we saw
        UNKNOWN   no transaction history at all

    A "first-ever token" claimed from a partial history is the field most
    likely to be quoted back later as a fact, which is why it carries its own
    confidence rather than borrowing the page's.
    """
    addr = norm_address(chain, wallet)
    w = engine.one("SELECT first_tx_ts, tx_count, tx_count_exact, funder "
                   "FROM wallets WHERE chain=? AND address=?",
                   (chain, addr)) or {}
    first_trade = engine.one(
        "SELECT t.token, t.side, t.usd, t.price_usd, t.ts, tk.symbol "
        "FROM trades t LEFT JOIN tokens tk ON tk.chain=t.chain "
        "AND tk.address=t.token "
        "WHERE t.chain=? AND t.wallet=? ORDER BY t.ts ASC LIMIT 1",
        (chain, addr))
    first_obs = engine.one(
        "SELECT token, symbol, observed_at, alert_type, source "
        "FROM wallet_observations WHERE chain=? AND wallet=? "
        "ORDER BY observed_at ASC LIMIT 1", (chain, addr))
    funder = engine.one(
        "SELECT src, usd, ts, is_exchange FROM funding_edges "
        "WHERE chain=? AND dst=? ORDER BY ts ASC LIMIT 1", (chain, addr))
    non_cex = engine.one(
        "SELECT src, usd, ts FROM funding_edges "
        "WHERE chain=? AND dst=? AND COALESCE(is_exchange,0)=0 "
        "ORDER BY ts ASC LIMIT 1", (chain, addr))

    if not w.get("first_tx_ts") and not first_trade and not first_obs:
        confidence = "UNKNOWN"
        why = "no transaction history, trade or sighting is recorded"
    elif w.get("tx_count_exact") and w.get("first_tx_ts"):
        confidence = "VERIFIED"
        why = (f"the explorer returned an exact count "
               f"({int(w['tx_count'] or 0)}) and a first transaction")
    else:
        confidence = "PARTIAL"
        why = ("history is a floor from a read that stopped paging, so this is "
               "the earliest thing we HOLD, not the earliest that exists")

    return {
        "confidence": confidence,
        "why": why,
        "first_tx_ts": w.get("first_tx_ts"),
        "tx_count": w.get("tx_count"),
        "tx_count_exact": bool(w.get("tx_count_exact")),
        "first_trade": first_trade,
        "first_observation": first_obs,
        "first_funding": funder,
        "first_non_exchange_funder": non_cex,
        "funder": w.get("funder"),
        "note": ("A first-ever claim is only as good as the history behind it. "
                 "PARTIAL means we did not see the beginning."),
    }


# ---------------------------------------------------------------- timeline --

# What belongs on a wallet's timeline. Chain noise does not: §12 asks for
# meaningful events, and a timeline that lists every transfer is a block
# explorer with fewer features.
TIMELINE_EVENTS = ("OBSERVATION", "ALERT", "BUY", "SELL", "POSITION_OPENED",
                   "POSITION_CLOSED", "STATUS", "WATCHER", "RELATIONSHIP")


@safe([])
def timeline(chain: str, wallet: str, *, limit: int = 120,
             token: str | None = None, kinds=None,
             since_ts: int | None = None, min_signal: float | None = None) -> list:
    """One wallet's meaningful history, merged and filtered.

    Four bounded reads merged in Python rather than a UNION, because the
    sources have genuinely different columns and a UNION would need every one
    padded to the widest -- which is how a timeline row ends up with eleven
    NULLs and a reader ends up guessing which ones mean anything.
    """
    addr = norm_address(chain, wallet)
    tok = norm_address(chain, token) if token else None
    want = set(kinds) if kinds else set(TIMELINE_EVENTS)
    out: list = []

    if {"OBSERVATION", "ALERT"} & want:
        args: list = [chain, addr]
        extra = ""
        if tok:
            extra += " AND o.token = ?"
            args.append(tok)
        if since_ts:
            extra += " AND o.observed_at >= ?"
            args.append(since_ts)
        if min_signal is not None:
            extra += " AND COALESCE(o.signal_score,0) >= ?"
            args.append(min_signal)
        for r in engine.query(
                f"SELECT o.id, o.token, o.symbol, o.observed_at, o.source, "
                f"o.alert_type, o.event_type, o.alert_id, o.signal_score, "
                f"o.buy_usd, o.worth_usd, o.labels, o.position_state "
                f"FROM wallet_observations o "
                f"WHERE o.chain=? AND o.wallet=?{extra} "
                f"ORDER BY o.observed_at DESC LIMIT ?",
                tuple(args) + (limit,)) or []:
            out.append({
                "ts": r["observed_at"],
                "kind": "ALERT" if r.get("alert_id") else "OBSERVATION",
                "token": r["token"], "symbol": r["symbol"],
                "alert_id": r.get("alert_id"),
                "detail": (r.get("alert_type") or r.get("event_type")
                           or r.get("source") or "sighting"),
                "signal_score": r.get("signal_score"),
                "usd": r.get("buy_usd"),
                "labels": engine.decode(r.get("labels")) or [],
                "position_state": r.get("position_state"),
                "source": r.get("source"),
            })

    if {"BUY", "SELL"} & want:
        args = [chain, addr]
        extra = ""
        if tok:
            extra += " AND token = ?"
            args.append(tok)
        if since_ts:
            extra += " AND ts >= ?"
            args.append(since_ts)
        for r in engine.query(
                f"SELECT tx_hash, token, side, qty, usd, price_usd, ts "
                f"FROM trades WHERE chain=? AND wallet=?{extra} "
                f"ORDER BY ts DESC LIMIT ?", tuple(args) + (limit,)) or []:
            out.append({"ts": r["ts"], "kind": r["side"].upper(),
                        "token": r["token"], "symbol": None,
                        "detail": f"{r['side']} recorded",
                        "usd": r.get("usd"), "tx_hash": r.get("tx_hash"),
                        "price_usd": r.get("price_usd")})

    if {"POSITION_OPENED", "POSITION_CLOSED"} & want:
        args = [chain, addr]
        extra = " AND token = ?" if tok else ""
        if tok:
            args.append(tok)
        for r in engine.query(
                f"SELECT token, opened_ts, closed_ts, cost_usd, realised_usd, "
                f"buys, sells FROM positions WHERE chain=? AND wallet=?{extra} "
                f"LIMIT ?", tuple(args) + (limit,)) or []:
            if r.get("opened_ts") and (not since_ts or r["opened_ts"] >= since_ts):
                out.append({"ts": r["opened_ts"], "kind": "POSITION_OPENED",
                            "token": r["token"],
                            "detail": f"opened over {r.get('buys') or 0} buys",
                            "usd": r.get("cost_usd")})
            if r.get("closed_ts") and (not since_ts or r["closed_ts"] >= since_ts):
                out.append({"ts": r["closed_ts"], "kind": "POSITION_CLOSED",
                            "token": r["token"],
                            "detail": f"closed over {r.get('sells') or 0} sells",
                            "usd": r.get("realised_usd")})

    if "STATUS" in want:
        # `to_status`, not `status`. The audit table records a MOVE, so it
        # names both ends -- and reading the column that does not exist made
        # the whole timeline come back empty behind @safe, which looks
        # exactly like a wallet with no history.
        for r in engine.query(
                "SELECT from_status, to_status, changed_at, changed_by, reason "
                "FROM wallet_status_events WHERE chain=? AND wallet=? "
                "ORDER BY changed_at DESC LIMIT 50", (chain, addr)) or []:
            if since_ts and r["changed_at"] < since_ts:
                continue
            moved = (f"{r['from_status']} to {r['to_status']}"
                     if r.get("from_status") else f"moved to {r['to_status']}")
            out.append({"ts": r["changed_at"], "kind": "STATUS",
                        "status": r["to_status"],
                        "detail": moved
                                  + (f" - {r['reason']}" if r.get("reason") else ""),
                        "by": r.get("changed_by")})

    if "RELATIONSHIP" in want:
        for r in engine.query(
                "SELECT wallet_a, wallet_b, kind, confidence, updated_at "
                "FROM wallet_relationships WHERE chain=? "
                "AND (wallet_a=? OR wallet_b=?) ORDER BY updated_at DESC LIMIT 20",
                (chain, addr, addr)) or []:
            if since_ts and r["updated_at"] < since_ts:
                continue
            other = r["wallet_b"] if r["wallet_a"] == addr else r["wallet_a"]
            out.append({"ts": r["updated_at"], "kind": "RELATIONSHIP",
                        "detail": f"{r['kind'].replace('_', ' ')} with {other}"
                                  f" ({r['confidence']})",
                        "other": other})

    out.sort(key=lambda e: e.get("ts") or 0, reverse=True)
    return out[:limit]


# ------------------------------------------------------------ bulk windows --

# The final outcome of an alert, as a joinable subquery: the LAST horizon that
# finished, not the first. Written once because it appears in every bulk
# aggregate below and because getting it wrong is silent -- joining every
# horizon multiplies each alert by however many were measured, which inflates
# a signal count by four and a win rate by nothing at all, so it looks fine.
_FINAL_OUTCOME = (
    "(SELECT ap1.alert_id, ap1.pct_change FROM alert_performance ap1 "
    " WHERE " + MEASURED_AP1 + " AND ap1.pct_change IS NOT NULL "
    "   AND ap1.due_ts = (SELECT MAX(ap2.due_ts) FROM alert_performance ap2 "
    "                     WHERE ap2.alert_id = ap1.alert_id "
    "                       AND " + MEASURED_AP2 + " "
    "                       AND ap2.pct_change IS NOT NULL))"
)


@safe({})
def windows_bulk(chain: str, wallets: list, window: str = DEFAULT_WINDOW) -> dict:
    """One window's performance for MANY wallets, in one query.

    The export needs 30D/90D/6M/1Y for every row it writes (§24), and the
    obvious way -- calling `performance` per wallet per window -- is twenty
    thousand queries on a five-thousand-row export. This is four.

    Returns {wallet: {...}}. A wallet with no alerts is simply absent, which
    the caller renders as unknown rather than as a row of zeros.
    """
    addrs = [norm_address(chain, w) for w in (wallets or []) if w]
    if not addrs:
        return {}
    out: dict = {}
    # Chunked so the IN list stays inside every driver's parameter ceiling.
    for i in range(0, len(addrs), 400):
        chunk = addrs[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        cut = _cutoff(window)
        args: list = [chain, *chunk]
        clause = ""
        if cut is not None:
            clause = " AND a.triggered_at >= ?"
            args.append(cut)
        for r in engine.query(
                f"SELECT o.wallet, COUNT(DISTINCT a.id) AS signals, "
                f"SUM(CASE WHEN f.pct_change IS NOT NULL THEN 1 ELSE 0 END) AS graded, "
                f"SUM(CASE WHEN f.pct_change > 0 THEN 1 ELSE 0 END) AS wins, "
                f"AVG(f.pct_change) AS avg_roi, "
                f"MAX(a.peak_roi_pct) AS peak_roi, "
                f"AVG(a.peak_roi_pct) AS avg_peak, "
                f"MIN(a.max_drawdown_pct) AS drawdown, "
                f"SUM(CASE WHEN a.peak_roi_pct >= 100 THEN 1 ELSE 0 END) AS x2, "
                f"SUM(CASE WHEN a.peak_roi_pct >= 400 THEN 1 ELSE 0 END) AS x5, "
                f"SUM(CASE WHEN a.peak_roi_pct >= 900 THEN 1 ELSE 0 END) AS x10, "
                f"SUM(CASE WHEN a.peak_roi_pct IS NOT NULL THEN 1 ELSE 0 END) AS peaked "
                f"FROM wallet_observations o "
                f"JOIN alerts a ON a.id = o.alert_id "
                f"LEFT JOIN {_FINAL_OUTCOME} f ON f.alert_id = a.id "
                f"WHERE o.chain=? AND o.wallet IN ({marks}){clause} "
                f"GROUP BY o.wallet", tuple(args)) or []:
            graded = r.get("graded") or 0
            peaked = r.get("peaked") or 0
            out[r["wallet"]] = {
                "window": window,
                "signals": r.get("signals") or 0,
                "graded": graded,
                "ungraded": (r.get("signals") or 0) - graded,
                "wins": r.get("wins") or 0,
                "win_rate": (round(100.0 * (r.get("wins") or 0) / graded, 1)
                             if graded else None),
                "avg_roi": r.get("avg_roi"),
                "peak_roi": r.get("peak_roi"),
                "avg_peak": r.get("avg_peak"),
                "max_drawdown": r.get("drawdown"),
                "x2_rate": (round(100.0 * (r.get("x2") or 0) / peaked, 1)
                            if peaked else None),
                "x5_rate": (round(100.0 * (r.get("x5") or 0) / peaked, 1)
                            if peaked else None),
                "x10_rate": (round(100.0 * (r.get("x10") or 0) / peaked, 1)
                             if peaked else None),
            }
    return out


@safe({})
def positions_bulk(chain: str, wallets: list) -> dict:
    """Position and realised-PnL totals for many wallets, in one query."""
    addrs = [norm_address(chain, w) for w in (wallets or []) if w]
    if not addrs:
        return {}
    out: dict = {}
    for i in range(0, len(addrs), 400):
        chunk = addrs[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        for r in engine.query(
                f"SELECT wallet, COUNT(*) AS positions, "
                f"SUM(CASE WHEN closed_ts IS NOT NULL THEN 1 ELSE 0 END) AS closed, "
                f"SUM(CASE WHEN closed_ts IS NULL THEN 1 ELSE 0 END) AS open, "
                f"SUM(cost_usd) AS cost_usd, SUM(realised_usd) AS realised_usd, "
                f"SUM(buys) AS buys, SUM(sells) AS sells "
                f"FROM positions WHERE chain=? AND wallet IN ({marks}) "
                f"GROUP BY wallet", (chain, *chunk)) or []:
            r["roi_pct"] = (round(100.0 * r["realised_usd"] / r["cost_usd"], 1)
                            if r.get("cost_usd") else None)
            out[r["wallet"]] = r
    return out


@safe({})
def scores_bulk(chain: str, wallets: list, kinds=("bot", "smart_money", "trust")) -> dict:
    """Stored scores for many wallets, in one query. {wallet: {kind: score}}."""
    addrs = [norm_address(chain, w) for w in (wallets or []) if w]
    if not addrs:
        return {}
    out: dict = {}
    kmarks = ",".join("?" for _ in kinds)
    for i in range(0, len(addrs), 400):
        chunk = addrs[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        for r in engine.query(
                f"SELECT wallet, kind, score FROM wallet_scores "
                f"WHERE chain=? AND wallet IN ({marks}) AND kind IN ({kmarks})",
                (chain, *chunk, *kinds)) or []:
            out.setdefault(r["wallet"], {})[r["kind"]] = r["score"]
    return out
