"""Dormant wallets, from the permanent record rather than from a chat.

`/dormantlist` in Telegram reads `audit/watch.py`'s in-memory watch state: the
sleepers who bought a token THIS ROOM is watching, right now. That is the right
answer for a chat command and the wrong one for a research tool — it disappears
when the watch ends, it is scoped to one room, and §31 forbids building an
export from it for exactly that reason.

This module answers the same question from the durable side:

    every wallet RayTrack has ever judged dormant, with the evidence
    it judged on, whether or not anyone is still watching the token

The evidence is `alert_intel`, which freezes the dormancy verdict AS IT WAS at
alert time — gap, the wallet's own median and maximum gap, the ratio between
them, how many trades happened during the supposed quiet period, and the
confidence that came out. Nothing here recomputes it: a later re-read of the
wallet must not change what an alert claimed, which is §34 and is also the only
thing that makes the history usable later.

## An old timestamp is not dormancy

§5 is explicit and the data already agrees. `dormancy_confidence` is a
comparison against the wallet's OWN history, not a threshold on a date, and
`trades_in_gap` is carried on every row: a wallet that kept trading through its
supposed quiet period is an `active_rotator`, and it is shown as one rather
than filtered out silently. `verified_only` filters on the confidence the
scorer produced, never on the age of the gap.

## Everything is filtered in SQL

§18: if the screen says 24 wallets, the file has those 24. One `_where()` feeds
the list, its count and the export, the same arrangement `wallet_intel` uses —
because two functions that agree today are two functions.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import safe
from intel import dormancy
from services import ordering

DAY = 86400

# The confidence at which `intel/dormancy` calls a gap verified. Imported in
# spirit rather than by value would be a second threshold; this is the same
# number the scorer used and is named so a reader can find it there.
VERIFIED_FROM = 75.0

# What a list may sort by, mapped to a real expression. An allowlist, because
# `order_by` arrives from a query string.
ORDERS = {
    "confidence": "i.dormancy_confidence DESC NULLS LAST",
    "gap": "i.gap_sec DESC NULLS LAST",
    "unusual": "i.gap_ratio DESC NULLS LAST",
    "quality": "i.wallet_quality DESC NULLS LAST",
    "signal": "o.signal_score DESC NULLS LAST",
    "buy": "o.buy_usd DESC NULLS LAST",
    "worth": "w.worth_usd DESC NULLS LAST",
    "discovery": "w.discovery_value DESC NULLS LAST",
    "performance": "a.peak_roi_pct DESC NULLS LAST",
    "recent": "o.observed_at DESC NULLS LAST",
}
DEFAULT_ORDER = "confidence"

FILTER_KEYS = ("chain", "token", "wallet", "min_confidence", "min_gap_days",
               "max_gap_days", "min_signal", "min_quality", "min_buy_usd",
               "exclude_bots", "verified_only", "classification",
               "since_ts", "until_ts")

# The join every read shares. `alert_intel` is UNIQUE (chain, alert_id) and
# names the wallet its reasoning was about, so this joins on BOTH -- joining on
# the alert alone would attach one wallet's dormancy verdict to every other
# wallet on the same alert, which is a wrong number that looks right.
_JOINS = (
    "FROM wallet_observations o "
    "JOIN alert_intel i ON i.alert_id = o.alert_id AND i.wallet = o.wallet "
    "JOIN alerts a ON a.id = o.alert_id "
    "LEFT JOIN wallets w ON w.chain = o.chain AND w.address = o.wallet "
    "LEFT JOIN tokens tk ON tk.chain = o.chain AND tk.address = o.token "
    "LEFT JOIN wallet_status s ON s.chain = o.chain AND s.wallet = o.wallet "
    "LEFT JOIN wallet_scores b ON b.chain = o.chain AND b.wallet = o.wallet "
    "AND b.kind = 'bot' "
    "LEFT JOIN wallet_scores tr ON tr.chain = o.chain AND tr.wallet = o.wallet "
    "AND tr.kind = 'trust' "
    "LEFT JOIN wallet_scores sm ON sm.chain = o.chain AND sm.wallet = o.wallet "
    "AND sm.kind = 'smart_money' "
)


def _now() -> int:
    return int(time.time())


def _where(f: dict) -> tuple[str, list]:
    """One WHERE clause for the list, its count and the export."""
    where = ["i.dormancy_confidence IS NOT NULL"]
    args: list = []

    if f.get("chain"):
        where.append("o.chain = ?")
        args.append(f["chain"])
    if f.get("token"):
        where.append("o.token = ?")
        args.append(norm_address(f.get("chain") or "solana", f["token"]))
    if f.get("wallet"):
        where.append("o.wallet LIKE ?")
        args.append(f"%{f['wallet']}%")
    if f.get("min_confidence") is not None:
        where.append("i.dormancy_confidence >= ?")
        args.append(float(f["min_confidence"]))
    if f.get("verified_only"):
        where.append("i.dormancy_confidence >= ?")
        args.append(VERIFIED_FROM)
    if f.get("min_gap_days"):
        where.append("i.gap_sec >= ?")
        args.append(float(f["min_gap_days"]) * DAY)
    if f.get("max_gap_days"):
        where.append("i.gap_sec <= ?")
        args.append(float(f["max_gap_days"]) * DAY)
    # NO `COALESCE(x, 0)` ON A FLOOR. These three read it and their own
    # neighbours four lines up do not, which is the tell.
    #
    # The row set is identical either way -- NULL fails a comparison, so
    # an unmeasured wallet is excluded by both spellings. What changes is
    # what the SQL CLAIMS: `COALESCE(signal_score, 0) >= 60` says the
    # wallet scored zero, and a wallet nobody has scored has not scored
    # zero. That is this store's oldest rule, and the difference shows up
    # the moment somebody asks why a wallet is missing -- "below your
    # floor" and "never measured" are different answers and only one of
    # them is true here.
    if f.get("min_signal") is not None:
        where.append("o.signal_score >= ?")
        args.append(float(f["min_signal"]))
    if f.get("min_quality") is not None:
        where.append("i.wallet_quality >= ?")
        args.append(float(f["min_quality"]))
    if f.get("min_buy_usd") is not None:
        where.append("o.buy_usd >= ?")
        args.append(float(f["min_buy_usd"]))
    if f.get("classification"):
        # "unknown" IS NULL, and `= 'unknown'` can never match it. The
        # summary groups unclassified rows under that word (`by_class`
        # keys come from `r["kind"] or "unknown"`), so the dropdown offered
        # an option that returned nothing every time -- a filter whose own
        # count said there were rows behind it.
        if f["classification"] == "unknown":
            where.append("i.dormancy_class IS NULL")
        else:
            where.append("i.dormancy_class = ?")
            args.append(f["classification"])
    if f.get("since_ts"):
        where.append("o.observed_at >= ?")
        args.append(int(f["since_ts"]))
    if f.get("until_ts"):
        where.append("o.observed_at <= ?")
        args.append(int(f["until_ts"]))
    # Machinery, hidden by default like everywhere else. A wallet with NO bot
    # score is kept: unscored is not the same as clean, and on this store no
    # bot score has ever been computed, so excluding the unscored would empty
    # the page entirely.
    if f.get("exclude_bots"):
        where.append("(b.score IS NULL OR b.score < 60)")
    return " AND ".join(where), args


@safe({"rows": [], "total": 0})
def listing(*, limit: int = 100, offset: int = 0,
            order_by: str = DEFAULT_ORDER, order_dir: str = "desc",
            total: int | None = None, **filters) -> dict:
    """Dormant sightings, ranked, with the evidence on every row.

    One row per SIGHTING rather than per wallet: the same wallet waking on
    three tokens is three findings, and collapsing them would hide two. The
    wallet-level roll-up is on the wallet's own page.
    """
    f = {k: filters.get(k) for k in FILTER_KEYS}
    clause, args = _where(f)
    order = ordering.clause(ORDERS, order_by, DEFAULT_ORDER, order_dir)

    # `total=` LETS THE CALLER SKIP THE SECOND JOIN.
    #
    # One request for this page ran the same nine-table join FOUR times:
    # the page of rows, a COUNT(*) for the pager, the summary aggregate
    # and the per-class breakdown. The summary's `sightings` IS this
    # COUNT under the identical WHERE -- `_where` is shared, which is
    # the whole reason it exists -- so the route hands it across and one
    # of the four disappears.
    #
    # Still computed when nobody passes it, because the export calls
    # `listing` on its own and a pager without a total is a pager that
    # cannot say how far it goes.
    rows = engine.query(
        f"SELECT o.chain, o.wallet, o.token, "
        f"COALESCE(o.symbol, tk.symbol) AS symbol, o.observed_at, "
        f"o.alert_id, o.alert_type, o.signal_score, o.buy_usd, o.worth_usd, "
        f"o.worth_kind, o.data_quality, "
        f"i.dormancy_confidence, i.dormancy_class, i.dormancy_verdict, "
        f"i.gap_sec, i.gap_median_sec, i.gap_max_sec, i.gap_ratio, "
        f"i.trades_in_gap, i.active_days_90d, i.wallet_quality, "
        f"i.buy_significance, i.first_entry, i.position_before_usd, "
        f"i.position_after_usd, i.win_rate, i.graded_positions, "
        f"a.peak_roi_pct, a.max_drawdown_pct, a.trigger_mcap, "
        f"w.worth_usd AS wallet_worth, w.tx_count, w.tx_count_exact, "
        f"w.first_tx_ts, w.discovery_value, w.discovery_count, "
        f"w.unique_tokens, w.data_quality AS wallet_data_quality, "
        f"COALESCE(s.status,'OBSERVED') AS status, "
        f"b.score AS bot_score, tr.score AS trust_score, "
        f"sm.score AS smart_money_score "
        f"{_JOINS}WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?",
        tuple(args) + (limit, offset)) or []

    total = (int(total) if total is not None
             else (engine.one(f"SELECT COUNT(*) AS n {_JOINS}WHERE {clause}",
                              tuple(args)) or {}).get("n", 0))

    for r in rows:
        r["gap_days"] = (None if not r.get("gap_sec")
                         else round(r["gap_sec"] / DAY, 1))
        r["gap_median_days"] = (None if not r.get("gap_median_sec")
                                else round(r["gap_median_sec"] / DAY, 1))
        r["gap_max_days"] = (None if not r.get("gap_max_sec")
                             else round(r["gap_max_sec"] / DAY, 1))
        r["verified"] = (r.get("dormancy_confidence") or 0) >= VERIFIED_FROM
        # A row written before the verdict column existed has a confidence and
        # no word for it. Derived from the SAME band the scorer uses rather
        # than printed as "unknown", which sat next to "VERIFIED" on the same
        # line and contradicted it.
        if not r.get("dormancy_verdict"):
            r["dormancy_verdict"] = dormancy.verdict_for(
                r.get("dormancy_confidence"))
            r["verdict_derived"] = True
        # The one line that decides whether this is a finding or noise, spelled
        # out rather than left for a reader to derive from four columns.
        r["why"] = _why(r)

    return {"rows": rows, "total": total, "limit": limit, "offset": offset,
            "order_by": order_by,
            "filters": {k: f.get(k) for k in FILTER_KEYS},
            "note": ("Read from the permanent record, so a token being "
                     "unwatched does not remove its sleepers. The verdict is "
                     "the one made AT ALERT TIME and is never recomputed."),
            "verified_from": VERIFIED_FROM}


def _why(r: dict) -> str:
    """Why this gap was, or was not, believed."""
    bits = []
    if r.get("gap_days") and r.get("gap_median_days"):
        bits.append(f"{r['gap_days']:.0f}d quiet against a usual "
                    f"{r['gap_median_days']:.1f}d")
    elif r.get("gap_days"):
        bits.append(f"{r['gap_days']:.0f}d quiet, no history to compare against")
    if r.get("gap_ratio"):
        bits.append(f"{r['gap_ratio']:.1f}x its own median")
    trades = r.get("trades_in_gap")
    if trades:
        bits.append(f"but it made {trades} trade(s) during the gap")
    elif trades == 0:
        bits.append("nothing at all during the gap")
    if r.get("active_days_90d") is not None:
        bits.append(f"active {r['active_days_90d']}d of the last 90")
    return " · ".join(bits) or "no gap statistics recorded"


@safe({})
def summary(**filters) -> dict:
    """The headline numbers above the list, in one pass each."""
    f = {k: filters.get(k) for k in FILTER_KEYS}
    clause, args = _where(f)
    agg = engine.one(
        f"SELECT COUNT(*) AS sightings, COUNT(DISTINCT o.wallet) AS wallets, "
        f"COUNT(DISTINCT o.token) AS tokens, "
        f"SUM(CASE WHEN i.dormancy_confidence >= {VERIFIED_FROM} THEN 1 ELSE 0 END) "
        f"AS verified, MAX(i.gap_sec) AS longest_gap, "
        f"MAX(i.gap_ratio) AS most_unusual, AVG(i.dormancy_confidence) AS avg_conf, "
        f"SUM(o.buy_usd) AS bought_usd "
        f"{_JOINS}WHERE {clause}", tuple(args)) or {}
    by_class = engine.query(
        f"SELECT i.dormancy_class AS kind, COUNT(*) AS n "
        f"{_JOINS}WHERE {clause} GROUP BY i.dormancy_class", tuple(args)) or []
    # THE DROPDOWN'S OPTIONS, from the window and NOT from the current
    # filter. `by_class` is the breakdown of what is being shown, which is
    # the right number to print -- and it was also feeding the Class
    # dropdown, so picking a class left that class as the only option and
    # the only way back to "any" was the Clear button. A filter must not
    # erase the other values of itself.
    vocab_clause, vocab_args = _where({**f, "classification": None})
    classes = [r["kind"] or "unknown" for r in (engine.query(
        f"SELECT i.dormancy_class AS kind, COUNT(*) AS n {_JOINS}"
        f"WHERE {vocab_clause} GROUP BY i.dormancy_class ORDER BY n DESC",
        tuple(vocab_args)) or [])]
    return {
        "classes": classes,
        "sightings": agg.get("sightings") or 0,
        "wallets": agg.get("wallets") or 0,
        "tokens": agg.get("tokens") or 0,
        "verified": agg.get("verified") or 0,
        "longest_gap_days": (None if not agg.get("longest_gap")
                             else round(agg["longest_gap"] / DAY, 1)),
        "most_unusual_ratio": agg.get("most_unusual"),
        "avg_confidence": agg.get("avg_conf"),
        "bought_usd": agg.get("bought_usd"),
        "by_class": {r["kind"] or "unknown": r["n"] for r in by_class},
        "verified_from": VERIFIED_FROM,
    }


@safe({})
def highlights(chain: str | None = None, limit: int = 5) -> dict:
    """The three questions §5 says must be easy to answer.

    Three small queries rather than one clever one: they rank on different
    columns and a single query would need a window function per ranking to
    say the same thing less clearly.
    """
    base = {"chain": chain, "exclude_bots": True}
    return {
        "longest_verified": listing(limit=limit, order_by="gap",
                                    verified_only=True, **base)["rows"],
        "most_unusual": listing(limit=limit, order_by="unusual", **base)["rows"],
        "best_performing": listing(limit=limit, order_by="performance",
                                   verified_only=True, **base)["rows"],
        "note": ("Longest verified is a long gap the scorer believed; most "
                 "unusual is the biggest jump against a wallet's OWN history, "
                 "which is often the more interesting of the two."),
    }


# ------------------------------------------------------------------ cohorts --
#
# Part 23: GOOD / BEST / BAD dormants, as a SYSTEM watch -- never anybody's
# personal tracking list. Built from what happened after each re-entry the
# bot alerted on: the token's price change at a fixed horizon, from
# `alert_performance`, graded by the same follow-up worker every alert uses.
# That is a market outcome after the re-entry, not the wallet's realised P&L,
# and the payload says so.
#
# No wallet is classified on fewer than COHORT_MIN graded re-entries. One
# lucky wake-up is not a "best dormant", and a cohort of one-sample wallets
# would be a list of coincidences.

COHORT_MIN = 3
COHORT_HORIZONS = ("1h", "6h", "24h")
COHORTS = ("best", "good", "bad", "all")


def _median(xs: list) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2.0


def _classify(graded: int, median: float | None, positive: float | None
              ) -> tuple[str, str]:
    if graded < COHORT_MIN or median is None or positive is None:
        return "insufficient", (f"{graded} graded re-entr"
                                f"{'y' if graded == 1 else 'ies'}; "
                                f"{COHORT_MIN} needed before classifying")
    if median >= 50 and positive >= 0.6:
        return "best", "median outcome +50% or better, and 60%+ positive"
    if median > 0 and positive >= 0.5:
        return "good", "positive median outcome, and at least half positive"
    if median < 0 and positive < 0.5:
        return "bad", "negative median outcome, and most re-entries lost"
    return "mixed", "neither consistently good nor consistently bad"


def _cohort_rows(chain: str | None, horizon: str) -> list:
    """One row per dormant wallet with its graded re-entries and cohort.

    Shared by `cohorts` and `split`, so the re-entry half of the Good /
    Bad split is the cohort the Best/Good/Bad tabs already show -- one
    reading of the same outcomes, not two.
    """
    clause, args = _where({"chain": chain} if chain else {})
    rows = engine.query(
        f"SELECT o.chain, o.wallet, o.alert_id, o.buy_usd, o.observed_at, "
        f"i.gap_sec, i.dormancy_confidence, p.pct_change {_JOINS}"
        f"LEFT JOIN alert_performance p ON p.alert_id = o.alert_id "
        f"AND p.horizon = ? AND p.pct_change IS NOT NULL "
        f"WHERE {clause}", tuple([horizon] + list(args))) or []
    by: dict[tuple, dict] = {}
    for r in rows:
        w = by.setdefault((r["chain"], r["wallet"]), {
            "chain": r["chain"], "wallet": r["wallet"], "reentries": 0,
            "capital_usd": 0.0, "capital_known": 0, "outcomes": [],
            "last_ts": 0, "longest_gap_sec": None, "best_confidence": None})
        w["reentries"] += 1
        if r.get("buy_usd") is not None:
            w["capital_usd"] += float(r["buy_usd"])
            w["capital_known"] += 1
        if r.get("pct_change") is not None:
            w["outcomes"].append(float(r["pct_change"]))
        w["last_ts"] = max(w["last_ts"], int(r.get("observed_at") or 0))
        if r.get("gap_sec") is not None:
            w["longest_gap_sec"] = max(w["longest_gap_sec"] or 0, r["gap_sec"])
        if r.get("dormancy_confidence") is not None:
            w["best_confidence"] = max(w["best_confidence"] or 0,
                                       r["dormancy_confidence"])
    out = []
    for w in by.values():
        o = w.pop("outcomes")
        graded = len(o)
        med = _median(o)
        positive = (sum(1 for x in o if x > 0) / graded) if graded else None
        kind, rule = _classify(graded, med, positive)
        out.append({**w,
                    "capital_usd": round(w["capital_usd"], 2) if w["capital_known"] else None,
                    "graded": graded, "median_pct": med,
                    "mean_pct": (sum(o) / graded) if graded else None,
                    "positive_rate": positive,
                    "best_pct": max(o) if o else None,
                    "worst_pct": min(o) if o else None,
                    "cohort": kind, "rule": rule})
    return out


def cohorts(*, chain: str | None = None, cohort: str = "all",
            horizon: str = "24h", limit: int = 50, offset: int = 0) -> dict:
    cohort = cohort if cohort in COHORTS else "all"
    horizon = horizon if horizon in COHORT_HORIZONS else "24h"
    out = _cohort_rows(chain, horizon)
    counts = {k: sum(1 for x in out if x["cohort"] == k)
              for k in ("best", "good", "bad", "mixed", "insufficient")}
    picked = out if cohort == "all" else [x for x in out if x["cohort"] == cohort]
    worst_first = cohort == "bad"
    known = [x for x in picked if x["median_pct"] is not None]
    unknown = [x for x in picked if x["median_pct"] is None]
    known.sort(key=lambda x: (x["median_pct"], x["graded"]), reverse=not worst_first)
    ordered = known + sorted(unknown, key=lambda x: -x["reentries"])
    return {"rows": ordered[offset:offset + limit], "total": len(ordered),
            "counts": counts, "cohort": cohort, "horizon": horizon,
            "min_graded": COHORT_MIN,
            "note": (f"Outcome is the token's price change {horizon} after each "
                     "re-entry alert (a market outcome, not the wallet's "
                     f"realised P&L). Classified only with {COHORT_MIN}+ "
                     "graded re-entries. A system watch -- not anybody's "
                     "tracked wallets.")}


# -------------------------------------------------------------- the split --
#
# Section 21: GOOD / PROVEN dormants against BAD / UNPROVEN dormants. A
# CLASSIFICATION of every wallet RayTrack ever judged dormant, never a
# filter that removes one: every dormant wallet is on exactly one side, the
# store keeps all of them, and there is no delete. Two independent bodies of
# evidence decide it, and each row names which one did:
#
#   * what its re-entries were followed by -- the cohort above, from graded
#     re-entry alerts (a market outcome after the wake-up), and
#   * what the ledger says it IS as a trader -- GOOD is membership of the
#     good-wallet ROSTER (`wallet_roster`, the Good wallets page's own
#     count), so the two pages agree: a roster "proven dormant" (good by its
#     lifetime, or by the quiet route) is a Good / Proven Dormant here. It
#     used to be the form-based trader quality alone, and CONSISTENT needs a
#     positive 90-day form -- which a dormant wallet never has -- so every
#     roster dormant landed on Bad / Unproven (the review). BAD is the POOR
#     concern, from `wallet_quality` through the one batched path Top
#     Wallets and the exports use (`iter_wallets`).
#
# PROVEN needs one of them to say good and neither to say bad. Evidence that
# disagrees is CONFLICTING, never averaged into a side it does not support;
# no evidence either way is UNPROVEN, with what would prove it.

SPLIT_SIDES = ("proven", "unproven")
SPLIT_VERDICTS = ("PROVEN", "BAD", "CONFLICTING", "UNPROVEN")
SPLIT_HORIZON = "24h"
#: Wallets examined per build, most recently sighted first. The ledger half
#: replays every examined wallet's trades (batched); past this the payload
#: says how many were left unexamined rather than pretending they were.
SPLIT_CAP = 2000
SPLIT_TTL = 600
_split_cache: dict = {}


def _split_decide(c: dict, q: dict | None, roster=None, *,
                  warnings=None) -> dict:
    """One wallet's side, verdict and the evidence lines that decided it.
    `roster` is its good-roster label (on Good wallets), "" when the roster
    was read and it is not on it, None when unknown; `warnings` the
    member's stored warnings (`wallet_roster.warnings`), said in the
    evidence and carried as `roster_warnings`."""
    decided, missing = [], []
    good_re = c.get("cohort") in ("best", "good")
    bad_re = c.get("cohort") == "bad"
    graded = c.get("graded") or 0
    if c.get("median_pct") is not None and graded >= COHORT_MIN:
        decided.append(
            f"re-entries: {graded} graded at {SPLIT_HORIZON}, median "
            f"{c['median_pct']:+.0f}%, {100.0 * (c.get('positive_rate') or 0):.0f}% "
            f"positive -> {c['cohort']}")
    else:
        missing.append(f"{graded} of {COHORT_MIN} graded re-entries needed to "
                       f"judge its wake-ups")
    good_ledger = bad_ledger = False
    if roster:
        # THE ROSTER decides good, the Good wallets page's own rule and
        # count (`wallet_roster.judge`): never a second reading of a verdict.
        good_ledger = True
        decided.append(f"roster: on Good wallets as "
                       f"{str(roster).replace('_', ' ').lower()}")
        warned = _wr_text(warnings)
        if warned:
            # Kept on Good wallets (membership is permanent), never as if
            # it met the rule: the warning is part of what decided it.
            decided.append(f"roster: {warned}")
    if q:
        tq, ev = q.get("trader_quality"), q.get("evidence_state")
        conc = q.get("concerns") or []
        bad_ledger = "POOR" in conc
        decided.append(f"ledger: evidence {ev}, trader quality {tq}"
                       + (f", concerns {', '.join(conc)}" if conc else ""))
        if not good_ledger and not bad_ledger:
            nxt = (q.get("why_not") or {}).get("quality") or {}
            if nxt.get("next"):
                need = "; ".join((nxt.get("missing") or [])[:3])
                missing.append(f"ledger: {nxt['next']} needs "
                               + (need or "more closed positions"))
    else:
        missing.append("no recorded trades in the ledger to judge it as a trader")
    good, bad = good_re or good_ledger, bad_re or bad_ledger
    if good and not bad:
        side, verdict = "proven", "PROVEN"
    elif bad and not good:
        side, verdict = "unproven", "BAD"
    elif good and bad:
        side, verdict = "unproven", "CONFLICTING"
    else:
        side, verdict = "unproven", "UNPROVEN"
    # What is missing is said only where it is the answer: a BAD or a
    # CONFLICTING wallet is decided, just not in its favour.
    return {"side": side, "verdict": verdict, "decided_by": decided,
            "missing": missing if verdict == "UNPROVEN" else [],
            "roster_warnings": list(warnings or []) if roster else []}


def _wr_text(warnings) -> str | None:
    """The roster's flat warning sentence (`wallet_roster.warning_text`)."""
    if not warnings:
        return None
    from services import wallet_roster as _wr
    return _wr.warning_text(warnings)


#: The owner's names for the two sides (the 2026-10-14 brief).
SPLIT_LABELS = {"proven": "Good / Proven Dormants",
                "unproven": "Bad / Unproven Dormants"}


def _population_rows(chain: str | None, base: list,
                     failed: list) -> tuple[list, dict]:
    """Every dormant wallet `registry.dormant_population` knows that has no
    graded-sighting row in `base`, as a cohort-shaped row with nothing
    graded -- and {(chain, wallet): why lines} for every member.

    THE SAME POPULATION `known_dormant` PROTECTS. The split used to list
    only wallets with an alert_intel dormancy check, so a wallet a scan
    classed dormant, one tagged dormant on a watch, or one the quality
    engine called DORMANT was protected from retirement yet appeared on
    neither tab -- and a wallet the page listed could be outside the
    protection. One definition now (`registry._dormant_evidence`)."""
    from data import registry
    pop = registry.dormant_population(chain, failed=failed) or {}
    have = {(c["chain"], norm_address(c["chain"], c["wallet"])) for c in base}
    extra = []
    for (ch, w), info in pop.items():
        if (ch, norm_address(ch, w)) in have:
            continue
        kind, rule = _classify(0, None, None)
        extra.append({"chain": ch, "wallet": w, "reentries": 0,
                      "capital_usd": None, "capital_known": 0,
                      "last_ts": int(info.get("last_ts") or 0),
                      "longest_gap_sec": None, "best_confidence": None,
                      "graded": 0, "median_pct": None, "mean_pct": None,
                      "positive_rate": None, "best_pct": None,
                      "worst_pct": None, "cohort": kind, "rule": rule})
    return extra, {k: list(v.get("why") or []) for k, v in pop.items()}


def _coverage_for(rows: list) -> bool:
    """Attach `history` -- how much of each wallet's past is read
    (`wallet_backfill.history_coverage`) -- to every examined row, in two
    batched reads per chain. False when they could not be read: each row
    then carries history None and says so, never "not read"."""
    from providers import registry as providers
    from services import wallet_backfill as bf
    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r["chain"], []).append(r)
    try:
        for ch, group in by_chain.items():
            addrs = sorted({norm_address(ch, r["wallet"]) for r in group})
            jobs, counts = {}, {}
            for i in range(0, len(addrs), 500):
                part = addrs[i:i + 500]
                marks = ",".join("?" for _ in part)
                for j in engine.query(
                        "SELECT * FROM wallet_backfills WHERE chain=? AND "
                        f"wallet IN ({marks})", (ch, *part)) or []:
                    jobs[j["wallet"]] = j
                for c in engine.query(
                        "SELECT wallet, COUNT(*) AS n, SUM(CASE WHEN usd IS "
                        "NULL THEN 1 ELSE 0 END) AS unpriced FROM trades "
                        f"WHERE chain=? AND wallet IN ({marks}) "
                        "GROUP BY wallet", (ch, *part)) or []:
                    counts[c["wallet"]] = (int(c["n"] or 0),
                                           int(c["unpriced"] or 0))
            try:
                plan = providers.plan(ch, "history")
            except Exception:                                # noqa: BLE001
                plan = None
            for r in group:
                a = norm_address(ch, r["wallet"])
                n, u = counts.get(a, (0, 0))
                r["history"] = bf.history_coverage(
                    jobs.get(a), chain=ch, trades=n, unpriced=u,
                    providers=plan)
                r["history_class"] = bf.coverage_class(r["history"])
    except Exception:                                        # noqa: BLE001
        for r in rows:
            r["history"] = None
            r["history_class"] = "unreadable"
            r["history_why"] = "coverage could not be read this time"
        return False
    return True


def _roster_of(by_chain: dict, verdicts: dict | None) -> dict | None:
    """{(chain, wallet): {"label", "warnings"}} for the examined wallets on
    the good-wallet ROSTER -- one read per chain per 500, the table the Good
    wallets page counts -- with each member's stored warning
    (`wallet_roster.warnings`): a member kept UNDER the rule sat on the
    Good / Proven side with nothing said (the review). It stays there
    (membership is permanent, as on Good wallets) and says so. When the
    table will not answer, the roster's ONE rule (`wallet_roster.judge`)
    over each replayed verdict instead, so the side is still the Good
    wallets rule, never a second one. None when neither can be read."""
    from services import wallet_roster as _wr
    out: dict = {}
    try:
        for ch, addrs in by_chain.items():
            part_all = sorted({norm_address(ch, a) for a in addrs})
            for i in range(0, len(part_all), 500):
                part = part_all[i:i + 500]
                for r in engine.query(
                        f"SELECT wallet, label, {', '.join(_wr.LAPSE_COLS)} "
                        "FROM wallet_roster WHERE chain=? AND wallet IN "
                        f"({','.join('?' * len(part))})", (ch, *part)) or []:
                    out[(ch, r["wallet"])] = {
                        "label": r.get("label") or "GOOD",
                        "warnings": _wr.warnings(r)}
        return out
    except Exception as e:                                   # noqa: BLE001
        print("[dormant split roster]", type(e).__name__, str(e)[:100])
    if verdicts is None:
        return None
    for key, q in verdicts.items():
        j = _wr.judge(q)
        if j["state"] == _wr.GOOD:
            out[key] = {"label": j["label"] or "GOOD", "warnings": []}
    return out


def _split_build(chain: str | None) -> dict:
    now = _now()
    base = _cohort_rows(chain, SPLIT_HORIZON)
    failed: list = []
    extra, why_of = _population_rows(chain, base, failed)
    base += extra
    base.sort(key=lambda x: -(x.get("last_ts") or 0))
    examined, skipped = base[:SPLIT_CAP], base[SPLIT_CAP:]
    verdicts: dict = {}
    by_chain: dict = {}
    for c in examined:
        by_chain.setdefault(c["chain"], []).append(c["wallet"])
    try:
        from services import wallet_quality as _wq
        for ch, addrs in by_chain.items():
            for addr, got in _wq.iter_wallets(ch, addrs, now=now):
                q = got["quality"]
                life = (got.get("horizons") or {}).get("all") or {}
                verdicts[(ch, addr)] = {
                    "evidence_state": q["evidence_state"],
                    "trader_quality": q["trader_quality"],
                    "concerns": q["concerns"],
                    "characteristics": q["characteristics"],
                    "behaviour": q["behaviour"],
                    "data_confidence": q["data_confidence"],
                    "why_not": q["why_not"],
                    "why_notable": q["why_notable"],
                    # What `wallet_roster.judge` reads, for `_roster_of`'s
                    # fallback when the roster table will not answer.
                    "lifetime_quality": (q.get("lifetime_quality")
                                         or {}).get("state"),
                    "recent_form": (q.get("recent_form") or {}).get("state"),
                    "activity_state": (q.get("activity") or {}).get("state"),
                    "follow_state": (q.get("follow") or {}).get("state"),
                    "follow_basis": (q.get("follow") or {}).get("basis"),
                    "closed_positions": life.get("graded_positions"),
                    "realised_usd": life.get("realised_positions_usd"),
                    "profit_factor": life.get("profit_factor"),
                    "last_trade_ts": (q.get("activity") or {}).get("last_trade_ts"),
                }
    except Exception:                                        # noqa: BLE001
        # The ledger half failed to read: every row keeps its re-entry
        # evidence and says the ledger could not be read -- never "no trades".
        verdicts = None
    roster = _roster_of(by_chain, verdicts)
    rows = []
    for c in examined:
        key = (c["chain"], norm_address(c["chain"], c["wallet"]))
        q = None if verdicts is None else verdicts.get(key)
        member = None if roster is None else roster.get(key) or {}
        d = _split_decide(c, q, None if member is None
                          else member.get("label", ""),
                          warnings=(member or {}).get("warnings"))
        if verdicts is None:
            d["missing"] = [m for m in d["missing"]
                            if not m.startswith("no recorded trades")]
            d["decided_by"].append("ledger: could not be read this time")
        rows.append({
            "chain": c["chain"], "wallet": c["wallet"],
            **d,
            "sightings": c["reentries"], "graded": c["graded"],
            "median_pct": c["median_pct"], "positive_rate": c["positive_rate"],
            # A wallet known dormant only from a scan, a tag, a verdict or
            # a cleanup run has had no re-entry: its newest evidence is
            # `last_evidence_ts`, never shown as a "last re-entry".
            "cohort": c["cohort"],
            "last_sighting_ts": c["last_ts"] if c["reentries"] else None,
            "last_evidence_ts": c["last_ts"] or None,
            "longest_gap_days": (round(c["longest_gap_sec"] / DAY, 1)
                                 if c.get("longest_gap_sec") else None),
            "best_confidence": c.get("best_confidence"),
            "capital_usd": c["capital_usd"],
            # Why RayTrack calls it dormant, one line per source.
            "dormant_why": why_of.get(
                (c["chain"], norm_address(c["chain"], c["wallet"])))
            or why_of.get((c["chain"], c["wallet"])) or [],
            **{k: (q or {}).get(k) for k in (
                "evidence_state", "trader_quality", "concerns",
                "characteristics", "behaviour", "data_confidence",
                "why_notable", "closed_positions", "realised_usd",
                "profit_factor", "last_trade_ts")},
        })
    coverage_read = _coverage_for(rows)
    return {"rows": rows, "built_at": now, "examined": len(examined),
            "unexamined": len(skipped), "ledger_read": verdicts is not None,
            "coverage_read": coverage_read, "sources_failed": failed}


def _coverage_summary(rows: list) -> dict:
    """{class: count} over `rows`, every class present (0 is a count here:
    each row WAS examined), plus `total`."""
    from services import wallet_backfill as bf
    out = {k: 0 for k in (*bf.COVERAGE_CLASSES, "unreadable")}
    for r in rows:
        out[r.get("history_class") or "unreadable"] += 1
    out["total"] = len(rows)
    return out


def _split_order(r: dict):
    # Proven: strongest trader verdict first, then the best wake-ups.
    # Unproven: BAD first (the finding), then CONFLICTING, then the wallets
    # that simply have no evidence yet, most recent first.
    from services import wallet_quality as _wq
    if r["side"] == "proven":
        return (0, -_wq.QUALITY_RANK.get(r.get("trader_quality") or "", -1),
                -(r.get("median_pct") if r.get("median_pct") is not None
                  else -1e9), -(r.get("last_evidence_ts") or 0))
    return (SPLIT_VERDICTS.index(r["verdict"]), 0, 0,
            -(r.get("last_evidence_ts") or 0))


def split(*, chain: str | None = None, side: str = "proven",
          limit: int = 50, offset: int = 0) -> dict:
    """Every dormant wallet, on one side of the Good / Bad line, with why.

    The counts cover BOTH sides over the whole examined set, so the two tabs
    always add up to every dormant wallet examined.
    """
    side = side if side in SPLIT_SIDES else "proven"
    key = chain or ""
    hit = _split_cache.get(key)
    if not hit or time.time() - hit[0] > SPLIT_TTL:
        hit = (time.time(), _split_build(chain))
        _split_cache[key] = hit
    built = hit[1]
    rows = sorted((r for r in built["rows"] if r["side"] == side),
                  key=_split_order)
    # The two SIDES, and the three verdicts the unproven side holds. Named
    # apart -- `unproven` the side and UNPROVEN the verdict are not one
    # number, and keying both by the lower-cased word counted them twice.
    counts = {"proven": 0, "unproven": 0, "bad": 0, "conflicting": 0,
              "no_evidence": 0}
    for r in built["rows"]:
        counts[r["side"]] += 1
        if r["verdict"] == "BAD":
            counts["bad"] += 1
        elif r["verdict"] == "CONFLICTING":
            counts["conflicting"] += 1
        elif r["verdict"] == "UNPROVEN":
            counts["no_evidence"] += 1
    every = built["rows"]
    coverage = {"all": _coverage_summary(every),
                **{s: _coverage_summary([r for r in every if r["side"] == s])
                   for s in SPLIT_SIDES}}
    failed = built.get("sources_failed") or []
    return {
        "rows": rows[offset:offset + limit], "total": len(rows),
        "side": side, "counts": counts, "labels": dict(SPLIT_LABELS),
        "coverage": coverage,
        "coverage_read": built.get("coverage_read", True),
        "sources_failed": failed,
        "examined": built["examined"], "unexamined": built["unexamined"],
        "ledger_read": built["ledger_read"], "built_at": built["built_at"],
        "rule": {
            "proven": ("Its re-entries were followed by gains (cohort best or "
                       f"good, {COHORT_MIN}+ graded at {SPLIT_HORIZON}) OR it "
                       "is on Good wallets (the good-wallet roster: a "
                       "consistent or proven trader, a proven lifetime, or a "
                       "consistent lifetime gone quiet) -- and neither body "
                       "of evidence says bad."),
            "bad": ("Its re-entries mostly lost (cohort bad) or the ledger "
                    "flags it POOR, and nothing says good."),
            "conflicting": "One body of evidence says good, the other bad.",
            "unproven": "Not enough of either to decide yet.",
        },
        "note": ("A classification, not a filter: every dormant wallet stays "
                 "listed on one side or the other, and none is ever deleted "
                 "or retired. "
                 + (f"{built['unexamined']} older dormant wallets were not "
                    f"examined in this pass (the {SPLIT_CAP} most recently "
                    "sighted were). " if built["unexamined"] else "")
                 + ("History coverage is what the backfill has actually "
                    "read: 'whole history' only when a read reached the "
                    "wallet's first transaction; dormant reads have no age "
                    "bound and resume to the dormant page ceiling."
                    if built.get("coverage_read", True) else
                    "History coverage could not be read this time.")
                 + (f" Could not read these dormant sources: "
                    f"{', '.join(failed)} -- wallets known only from them "
                    "are missing from this pass." if failed else "")),
    }


def split_index(chain: str | None = None) -> dict:
    """{(chain, wallet): split row} over the whole examined set -- for the
    exports, which annotate every sighting with its wallet's side."""
    split(chain=chain, limit=0)
    built = (_split_cache.get(chain or "") or (0, {"rows": []}))[1]
    return {(r["chain"], r["wallet"]): r for r in built["rows"]}


def clear_split_cache() -> None:
    _split_cache.clear()
