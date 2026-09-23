"""What was true at a moment, and nothing that became true afterwards.

This is the module the whole package depends on being right. A pattern is
only as honest as its features, and a feature read from a column that is
UPDATED IN PLACE is a fact from the future wearing a historical timestamp --
it makes a mined pattern look excellent and mean nothing.

So the sources here are chosen, not convenient:

* **`alert_intel` is the primary universe.** It is the one table in this
  store that was built to hold what was known AT a moment: its schema comment
  forbids any column that could name a future fact, and a test fails if a
  future-sounding column name appears. Forty-odd frozen columns per alert,
  with the outcome living in `alert_performance` joined on `alert_id`. That
  separation is the no-lookahead rule already enforced by somebody else, and
  building on it is better than re-deriving it.
* **`autonomous_events.evidence`** is second, because a runner captured those
  values at emission. The event's own COLUMNS are not safe in the same way --
  `events.record` back-fills every optional column from later deliveries, so
  `usd_value` as stored may have arrived hours after `ts`.
* **`funding_edges` and `trades`** are used only for ORDER and TIMING, with
  an explicit `ts <=` bound.

And the sources deliberately NOT used, each one a trap the audit found:

* `wallets.worth_usd`, `wallet_profiles`, `positions` -- upserted in place.
  Today's balance against a three-month-old buy.
* `alerts.ath_price`, `peak_roi_pct`, `max_drawdown_pct` -- outcomes stored
  ON the alert row, which is why nothing here ever does `SELECT a.*`.
* `wallet_relationships.evidence` -- its token list is the whole mining
  window, including tokens entered after the moment.
* `wallets.discovery_value`, `intel/trust.py` scores -- computed from alert
  outcomes, so they ARE the answer.

One limit is structural and is reported rather than papered over: `trades`
has no `ingested_at`, so a trade's presence at time T does not prove the bot
KNEW it at T -- the history backfill writes old trades long after the fact.
Timing features built from trades describe what the chain did, which is what
a pattern about the chain should describe; they do not describe what RayTrack
could have acted on. `TRADE_KNOWLEDGE_NOTE` says so on every observation.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import measured_sql, norm_address, safe

from . import contract as c

# Carried on every observation built from trade timing, because the honest
# caveat belongs with the data rather than in a document nobody opens.
TRADE_KNOWLEDGE_NOTE = (
    "trade timing is when the chain did it, not when this bot learned it: "
    "`trades` has no ingestion stamp and history is backfilled later")

# The bands, imported from their owners rather than restated. A second copy
# of "what is a whale" here is the drift the repo keeps writing rules about.
from services.wallet_discovery import RICH_USD, WHALE_USD          # noqa: E402
from autonomous.decisions import BIG_BUY_USD                       # noqa: E402

# Timing windows for the sequence predicates. Round numbers on purpose: a
# threshold tuned to make a pattern appear is the overfitting section 18
# warns about, and these are the windows the product already talks in.
FUNDED_BEFORE_S = 24 * 3600
FUNDED_JUST_BEFORE_S = 3600
FRESH_TOKEN_S = 3600
NEW_TOKEN_S = 6 * 3600
EARLY_ENTRY_S = 300

# Liquidity and cap bands, in the words the cards already use.
THIN_LIQ_USD = 10_000.0
DEEP_LIQ_USD = 50_000.0
MICRO_CAP_USD = 100_000.0

# A win rate over fewer trades than this is not a win rate.
PROVEN_TRADES = 8

# The alert columns that are SAFE to read. Named explicitly, because
# `SELECT a.*` would quietly hand the miner ath_price, peak_roi_pct and
# max_drawdown_pct -- the outcome, as a feature.
_ALERT_COLS = ("a.id AS alert_id, a.chain, a.token, a.symbol, a.alert_type, "
               "a.triggered_at, a.trigger_price, a.trigger_mcap, "
               "a.trigger_liquidity, a.dormant_count, a.freshie_count, "
               "a.whale_count, a.wallets_involved")

_INTEL_COLS = (
    "i.wallet, i.signal_band, i.signal_confidence, i.buy_band, "
    "i.wallet_quality, i.buy_usd, i.mcap_usd, i.liquidity_usd, "
    "i.volume24h_usd, i.wallet_worth_usd, i.worth_kind, i.ratio_mcap, "
    "i.ratio_liquidity, i.token_age_sec, i.age_basis, i.first_entry, "
    "i.graded_positions, i.win_rate, i.dormancy_class, i.dormancy_verdict, "
    "i.gap_sec, i.gap_ratio, i.active_days_90d, i.conviction_class, "
    "i.position_before_usd, i.position_buys, i.inputs_missing")


def _now() -> int:
    return int(time.time())


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _is_service(chain: str, addr: str) -> bool:
    """Whether an address is a NAMED exchange, bridge or router.

    `audit/known_services.py` owns the list and the folding rule (EVM case
    folded, Solana base58 never), so it is asked rather than re-implemented.
    """
    try:
        from audit.known_services import is_service
        return bool(is_service(chain, addr))
    except Exception:                                            # noqa: BLE001
        return False


def _f(v, floor):
    """True only when the number is present AND over the floor.

    A missing number never satisfies a predicate. This is the whole of "unknown
    is not zero" as it applies to mining: a pattern must never be built out of
    the absence of a reading, because absence is a fact about our coverage and
    not about the wallet.
    """
    n = _num(v)
    return n is not None and n >= floor


def _u(v, ceiling):
    n = _num(v)
    return n is not None and n <= ceiling


# ===========================================================================
# The moments
# ===========================================================================

@safe([])
def alert_moments(*, since: int = 0, until: int | None = None,
                  limit: int = 1000, chain: str | None = None) -> list:
    """Every alert with a frozen feature row, oldest first.

    The join is INNER on purpose. An alert with no `alert_intel` row has no
    as-of features at all, and including it with empty predicates would put a
    row with no evidence into the same population as rows with evidence --
    which quietly moves every baseline.
    """
    where, args = ["a.triggered_at >= ?"], [int(since)]
    if until:
        where.append("a.triggered_at <= ?")
        args.append(int(until))
    if chain:
        where.append("a.chain = ?")
        args.append(chain)
    clause = " AND ".join(where)
    rows = engine.query(
        f"SELECT {_ALERT_COLS}, {_INTEL_COLS} FROM alerts a "
        f"JOIN alert_intel i ON i.alert_id = a.id AND i.chain = a.chain "
        f"WHERE {clause} AND a.id IN ("
        # ONE ROW PER UNDERLYING BUY, not per room it was sent to.
        #
        # `record_alert` is a plain insert and the caller loops over the
        # chats a token is watched in, so a buy seen in five rooms is five
        # alert rows carrying the same wallet, the same token and the same
        # graded outcome. Counted as five, a popular token's result is
        # weighted by its popularity -- in the pattern rate AND in the
        # baseline, and not by the same factor, so the comparison the whole
        # layer rests on is quietly wrong. `watch_event_id` is the id of the
        # buy itself; an alert with none is its own event, and the negated
        # id cannot collide with a real one.
        f"  SELECT MIN(id) FROM alerts WHERE {clause} "
        f"  GROUP BY COALESCE(watch_event_id, -id)) "
        f"ORDER BY a.triggered_at ASC LIMIT ?",
        (*args, *args, max(1, min(int(limit), 5000)))) or []
    return [dict(r) for r in rows]


@safe({})
def fan_out(since: int = 0, chain: str | None = None) -> dict:
    """How much of the alert ledger is the same buy sent to several rooms.

    Published beside every mined figure. If this is large, every rate in the
    layer was computed over a de-duplicated universe that is much smaller
    than the alert count somebody sees elsewhere in the dashboard, and the
    two numbers disagreeing is a question worth being able to answer.
    """
    where, args = ["triggered_at>=?"], [int(since)]
    if chain:
        where.append("chain=?")
        args.append(chain)
    clause = " AND ".join(where)
    rows = int(engine.scalar(f"SELECT COUNT(*) AS n FROM alerts WHERE {clause}",
                             tuple(args), default=0) or 0)
    events = int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM (SELECT 1 FROM alerts WHERE {clause} "
        f"GROUP BY COALESCE(watch_event_id, -id)) q", tuple(args),
        default=0) or 0)
    return {"alert_rows": rows, "underlying_events": events,
            "duplicates_removed": max(0, rows - events),
            "why": "one buy sent to several rooms is several alert rows with "
                   "one outcome; counted once here",
            "state": c.COMPUTED if rows else c.INSUFFICIENT_DATA}


def moment_of(row: dict) -> dict:
    """One alert row as a moment the miner can work on."""
    chain = row.get("chain")
    wallet = row.get("wallet")
    at = int(row.get("triggered_at") or 0)
    # The subject is the WALLET when there is one -- a buy alert is about who
    # bought -- and the token otherwise. Same rule the autonomous engine uses
    # to decide whose investigation it is, so a pattern and an investigation
    # name the same subject for the same event.
    if wallet:
        kind, ident = c.E_WALLET, norm_address(chain, wallet)
    else:
        kind, ident = c.E_TOKEN, norm_address(chain, row.get("token"))
    return {"chain": chain, "entity_type": kind, "entity_id": ident,
            "as_of": at, "alert_id": row.get("alert_id"),
            "token": norm_address(chain, row.get("token")),
            "wallet": norm_address(chain, wallet) if wallet else None,
            "symbol": row.get("symbol")}


# ===========================================================================
# The predicates
# ===========================================================================

def frozen_predicates(row: dict) -> set:
    """Named conditions, every one from a column frozen at alert time.

    Every predicate is a SENTENCE somebody can check, not a bucket index.
    That is the difference between a pattern a person can act on and a
    coefficient nobody can argue with -- and the brief asks for fewer,
    stronger, interpretable patterns.
    """
    p = set()

    # --- who bought -------------------------------------------------------
    # Worth: a floor is not a total, so "at least $120K" satisfies a whale
    # test and "at least $900" satisfies nothing. The comparison is >= either
    # way, which is the safe direction for a floor.
    if _f(row.get("wallet_worth_usd"), WHALE_USD):
        p.add("whale_wallet")
    elif _f(row.get("wallet_worth_usd"), RICH_USD):
        p.add("rich_wallet")
    if (row.get("worth_kind") or "").lower() in ("floor", "partial",
                                                 "at_least"):
        p.add("worth_is_a_floor")

    verdict = str(row.get("dormancy_verdict") or "").lower()
    dclass = str(row.get("dormancy_class") or "").lower()
    if "dormant" in verdict or "dormant" in dclass:
        p.add("dormant_wallet")
    if _f(row.get("gap_ratio"), 3.0):
        # Quiet for several times its OWN usual gap, which is the canonical
        # dormancy question (`intel.md`: dormancy compares a wallet with its
        # own rhythm) rather than a calendar threshold.
        p.add("quiet_vs_own_rhythm")
    if row.get("first_entry"):
        p.add("first_ever_entry")
    if _f(row.get("graded_positions"), PROVEN_TRADES):
        p.add("has_a_track_record")
        if _f(row.get("win_rate"), 0.5):
            p.add("winning_track_record")
    if _f(row.get("wallet_quality"), 70.0):
        p.add("high_wallet_quality")

    # --- what they did ----------------------------------------------------
    if _f(row.get("buy_usd"), BIG_BUY_USD):
        p.add("large_buy")
    if _f(row.get("position_before_usd"), 1.0):
        p.add("adding_to_a_position")
    elif row.get("position_before_usd") is not None:
        p.add("opening_a_position")
    if _f(row.get("position_buys"), 3):
        p.add("repeat_buyer_of_this_token")
    if str(row.get("conviction_class") or "").lower() in ("high", "strong"):
        p.add("high_conviction_add")

    # --- what they bought into -------------------------------------------
    age = _num(row.get("token_age_sec"))
    # Only when the age has a basis. `age_basis` exists precisely because the
    # age is sometimes a floor derived from first-seen, and treating a floor
    # as the age would call a month-old token fresh.
    if age is not None and row.get("age_basis"):
        if age <= FRESH_TOKEN_S:
            p.add("token_under_an_hour_old")
        elif age <= NEW_TOKEN_S:
            p.add("token_under_six_hours_old")
    if _u(row.get("liquidity_usd"), THIN_LIQ_USD):
        p.add("thin_liquidity")
    elif _f(row.get("liquidity_usd"), DEEP_LIQ_USD):
        p.add("deep_liquidity")
    if _u(row.get("mcap_usd"), MICRO_CAP_USD):
        p.add("micro_cap")
    if _f(row.get("ratio_mcap"), 0.01):
        # The buy is at least a hundredth of the whole cap.
        p.add("buy_is_large_against_the_cap")
    if _f(row.get("ratio_liquidity"), 0.10):
        p.add("buy_is_large_against_liquidity")

    # --- what the bot already thought ------------------------------------
    band = str(row.get("signal_band") or "").lower()
    if band:
        p.add(f"signal_band_{band}")
    kind = str(row.get("alert_type") or "").lower().strip()
    if kind:
        p.add(f"alert_{kind}")
    if _f(row.get("whale_count"), 2):
        p.add("several_whales_in_one_alert")
    if _f(row.get("dormant_count"), 2):
        p.add("several_dormants_in_one_alert")

    # --- and what could NOT be read --------------------------------------
    # A predicate about our own coverage, kept separate from predicates about
    # the market. If a pattern turns out to be driven by this one, it is a
    # pattern about the bot's blind spots -- worth knowing, and not the same
    # finding as a pattern about wallets.
    missing = engine.decode(row.get("inputs_missing"))
    if isinstance(missing, (list, tuple)) and len(missing) >= 3:
        p.add("several_inputs_were_unreadable")
    return p


@safe(set())
def sequence_predicates(chain: str, wallet: str | None, token: str | None,
                        as_of: int) -> set:
    """Order and gap: what happened BEFORE this moment, and how long before.

    Everything here is bounded by `ts <= as_of`, which is the whole of the
    no-lookahead rule at this layer. `funding_edges.ts` is nullable, so rows
    with no stamp are excluded rather than treated as ancient -- and the
    caller is told how many were dropped, because a silently shrinking
    universe is how a funding pattern comes to describe only the edges that
    happened to carry a timestamp.
    """
    p = set()
    at = int(as_of or 0)
    if not at:
        return p

    if wallet:
        w = norm_address(chain, wallet)
        # The newest funding that was NOT from a known service. The stored
        # `is_exchange` flag is not asked, because two writers disagree about
        # it: one sets it when either end is a service, the other from the
        # source alone, and every reader means the source. Filtering on it
        # dropped real edges whose RECIPIENT happened to be an exchange.
        last = None
        for row in engine.query(
                "SELECT src, ts FROM funding_edges WHERE chain=? AND dst=? "
                "AND ts IS NOT NULL AND ts<=? ORDER BY ts DESC LIMIT 20",
                (chain, w, at)) or []:
            if row.get("src") and _is_service(chain, row["src"]):
                continue
            last = row.get("ts")
            break
        if last:
            gap = at - int(last)
            if gap <= FUNDED_JUST_BEFORE_S:
                p.add("funded_within_an_hour_before")
            if gap <= FUNDED_BEFORE_S:
                p.add("funded_within_a_day_before")

        prior = engine.scalar(
            "SELECT COUNT(*) AS n FROM trades WHERE chain=? AND wallet=? "
            "AND ts<?", (chain, w, at), default=0) or 0
        if int(prior) == 0:
            p.add("no_prior_trade_on_record")
        elif int(prior) >= 50:
            p.add("heavily_traded_wallet")

        if token:
            # Did this wallet deploy something before? A deployer buying into
            # a launch is a different story from a trader doing it.
            deployed = engine.scalar(
                "SELECT COUNT(*) AS n FROM deployments WHERE chain=? AND "
                "deployer=? AND COALESCE(deployed_at, detected_at)<?",
                (chain, w, at), default=0) or 0
            if int(deployed) > 0:
                p.add("wallet_has_deployed_before")

    if token:
        t = norm_address(chain, token)
        first = engine.scalar(
            "SELECT MIN(ts) AS t FROM trades WHERE chain=? AND token=? "
            "AND ts<=?", (chain, t, at))
        if first and (at - int(first)) <= EARLY_ENTRY_S:
            p.add("within_five_minutes_of_first_recorded_trade")
        buyers = engine.scalar(
            "SELECT COUNT(DISTINCT wallet) AS n FROM trades WHERE chain=? "
            "AND token=? AND side='buy' AND ts<=?", (chain, t, at),
            default=0) or 0
        if int(buyers) >= 5:
            p.add("five_or_more_buyers_already")
        elif int(buyers) <= 1:
            p.add("among_the_very_first_buyers")
    return p


@safe({"dropped": 0, "total": 0})
def funding_coverage(chain: str | None = None) -> dict:
    """How much of the funding graph the sequence predicates can even see.

    `funding_edges.ts` is nullable and a time-window predicate silently skips
    those rows. Published rather than swallowed: a funding pattern measured
    over half the edges is a pattern about the half that carried a timestamp.
    """
    where, args = [], []
    if chain:
        where.append("chain=?")
        args.append(chain)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM funding_edges{clause}", tuple(args),
        default=0) or 0)
    stamped = int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM funding_edges{clause}"
        f"{' AND' if where else ' WHERE'} ts IS NOT NULL", tuple(args),
        default=0) or 0)
    return {"total": total, "stamped": stamped,
            "dropped": max(0, total - stamped),
            "state": c.COMPUTED if total else c.INSUFFICIENT_DATA}


# ===========================================================================
# The outcome
# ===========================================================================

# The horizon rows an alert actually has, with the basis recovered. The basis
# is NOT stored: `pct_change` is a price return when a price was readable and
# a market-cap return otherwise, and pooling the two averages two different
# numbers together.
_OUTCOME_SQL = (
    "SELECT p.alert_id, p.horizon, p.pct_change, p.measured_at, p.status, "
    "p.price_usd, a.trigger_price, a.triggered_at "
    "FROM alert_performance p JOIN alerts a ON a.id=p.alert_id "
    "WHERE p.alert_id IN ({marks}) AND p.horizon=?")


@safe({})
def outcomes(alert_ids, horizon: str = c.DEFAULT_HORIZON) -> dict:
    """{alert_id: {pct, basis, at, state}} for one horizon.

    An alert whose market read failed at trigger time never got horizon rows
    at all, and one whose token stopped being quotable is stored `unreadable`.
    Both come back as states rather than as absences, because a rate computed
    over only the readable ones is conditioned on the token still being
    quotable -- which correlates with not having rugged, and would make every
    pattern look better than it was.
    """
    ids = [int(i) for i in (alert_ids or []) if i]
    out: dict = {}
    for i in range(0, len(ids), 200):
        chunk = ids[i:i + 200]
        marks = ",".join("?" for _ in chunk)
        for r in engine.query(_OUTCOME_SQL.format(marks=marks),
                              (*chunk, horizon)) or []:
            measured = str(r.get("status") or "").lower() in ("ok", "done")
            pct = _num(r.get("pct_change"))
            priced = r.get("price_usd") is not None and r.get("trigger_price")
            # A row exists, but `record_alert` SCHEDULES horizon rows at
            # trigger time, so most of them are `pending` -- scheduled and
            # never measured. Only a row that left pending was attempted, and
            # the difference matters: "nothing would quote it" is a coverage
            # fact that correlates with the outcome, while "the measurement
            # is overdue" is a fact about the worker.
            attempted = str(r.get("status") or "").lower() != "pending"
            ripe = c.maturity(horizon, r.get("triggered_at"), _now(),
                              attempted=attempted,
                              readable=measured and pct is not None)
            out[int(r["alert_id"])] = {
                # MATURITY, separate from the number. A horizon that has not
                # elapsed has no result -- not a flat one, and certainly not a
                # failed one -- and the clock runs from the alert rather than
                # from the horizon row's due stamp, which is set when the row
                # was scheduled and can be hours later on a tracked token.
                "maturity": ripe,
                "maturity_means": c.OUTCOME_MEANING.get(ripe),
                "pct": pct if (measured and ripe == c.MATURE) else None,
                "basis": ("price return against the price at the alert"
                          if priced else
                          "market cap return against the cap at the alert"),
                "at": r.get("measured_at"),
                # The horizon LABEL is not elapsed time: the row's due stamp
                # is set from when it was scheduled, not from the alert. The
                # real gap is measured here so nothing reads "24h" as 24h.
                "elapsed_s": (int(r["measured_at"]) - int(r["triggered_at"]))
                if r.get("measured_at") and r.get("triggered_at") else None,
                "state": c.COMPUTED if (measured and pct is not None
                                        and ripe == c.MATURE)
                else (c.INSUFFICIENT_DATA if ripe == c.NOT_MATURE
                      else c.UNAVAILABLE),
            }
    for i in ids:
        out.setdefault(i, {"pct": None, "basis": None, "at": None,
                           "elapsed_s": None, "maturity": c.NOT_COMPUTED,
                           "maturity_means": c.OUTCOME_MEANING.get(
                               c.NOT_COMPUTED),
                           "state": c.NOT_COMPUTED})
    return out


@safe({})
def outcome_coverage(since: int = 0, horizon: str = c.DEFAULT_HORIZON) -> dict:
    """Of the alerts in the window, how many can be graded at all.

    The three numbers that stop a rate from lying: how many alerts there
    were, how many have a horizon row, and how many of those could be read.
    A pattern page that prints a success rate without these is printing a
    rate over a population it has not described.
    """
    total = int(engine.scalar(
        "SELECT COUNT(*) AS n FROM alerts WHERE triggered_at>=?",
        (int(since),), default=0) or 0)
    scheduled = int(engine.scalar(
        "SELECT COUNT(DISTINCT p.alert_id) AS n FROM alert_performance p "
        "JOIN alerts a ON a.id=p.alert_id WHERE a.triggered_at>=? "
        "AND p.horizon=?", (int(since), horizon), default=0) or 0)
    readable = int(engine.scalar(
        "SELECT COUNT(DISTINCT p.alert_id) AS n FROM alert_performance p "
        "JOIN alerts a ON a.id=p.alert_id WHERE a.triggered_at>=? "
        f"AND p.horizon=? AND {measured_sql('p')} AND p.pct_change IS NOT NULL",
        (int(since), horizon), default=0) or 0)
    return {
        "alerts": total, "with_a_horizon": scheduled, "readable": readable,
        "unreadable": max(0, scheduled - readable),
        "never_scheduled": max(0, total - scheduled),
        "why": "an alert whose market could not be read at trigger time is "
               "never given horizons, and a token that stops being quotable "
               "is stored unreadable -- both are excluded from a rate, and "
               "both correlate with the outcome",
        "state": c.COMPUTED if total else c.INSUFFICIENT_DATA,
    }
