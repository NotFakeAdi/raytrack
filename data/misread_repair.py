"""Rows stored from a misread market cap, put right ONCE at boot.

The $Dacity report (owner, 2026-10-21: "Entry $5.0k · at $3.5k MC ... ▲
3,919x since the alert"). Dacity is the QUOTE currency of most of its
pairs -- pump.fun children launched against it -- and the watch path's old
Jupiter fallback took a search's first row with no id check: a child's
$3k cap was stored as Dacity's. The source is fixed (`watch._market_reading`,
`record.watch_alert`, `repo._hook_market`, the universe writers), and every
place a multiple is measured now asks `cardkit.cap_fits`. What is already
stored is not re-read by any of them, so this re-marks it:

- `alert_performance`: a measured row ('ok' / 'done') of an alert whose
  trigger cap fails `cap_fits` against its largest buy becomes
  'bad_baseline' with pct NULL -- out of `repo.measured_sql()`, so out of
  every win rate, x2 count and signal ranking. The alert's sampled extremes
  (peak ROI, ATH/ATL, drawdown) are cleared, as `record_performance` no
  longer writes them from such a baseline, and so is each follow-up's
  `market_pct` (the "since the alert" figure).
- `trades.mcap_usd` stored `read_at_detection` that fails against the
  trade's own buy: NULL (unknown, never a child's cap).
- `token_watch_wallets.first_buy_mc` failing against `first_buy_usd`, and
  `token_watches.first_mc` failing `universe.baseline_fits` (against its
  opening buy only when it was READ at that buy; a /watch's own cap is
  held to the floor alone): NULL. A milestone on such a watch is withdrawn
  too -- PROVABLY derived from the bad baseline: `universe.update_market`
  is the only writer of `milestone`, it measures only against `first_mc`,
  and `first_mc` is written once and travels with its milestone in every
  merge (`chain_repair.FOLD`). A closed watch's WINNER / FADED outcome,
  stamped from that milestone, becomes UNKNOWN. An excavation that already
  ran is counted, not undone (its buyers are evidence, never a verdict).

Only what `cap_fits` refuses is touched: the SQL below is a prefilter
built from the same two constants, and the rule decides in Python.
Bounded like `chain_repair`: in a thread; `alerts` and `trades` are paged
by id with the store's lock released between pages and a cursor in
`schema_meta` to resume from; the two watch tables are NOT paged -- ONE
prefiltered read each, capped at `MAX_ROWS` (a cap reached is PARTIAL; a
repaired row no longer matches the prefilter, so the next boot reads the
rest). The time budget is checked between pages and inside each
per-row write loop, and the `MARKER` is stamped only when every step
finished. /health reads `health()` -- this process's counts, never a store
read.
"""
from __future__ import annotations

import os
import time

from audit.cardkit import CAP_MIN_BUY_MULTIPLE, MIN_CREDIBLE_CAP_USD, cap_fits

from . import engine

MARKER = "misread_repair_v1"
CURSOR = MARKER + ":cursor"
#: Ids per read: each page is a primary-key range, so one read holds the
#: store's lock for a few milliseconds and the webhook's writes go between.
PAGE = int(os.getenv("MISREAD_REPAIR_PAGE", "5000"))
#: Rows per keyed table read (token_watch_wallets has no id to page on).
MAX_ROWS = int(os.getenv("MISREAD_REPAIR_MAX_ROWS", "5000"))
BUDGET_S = float(os.getenv("MISREAD_REPAIR_BUDGET_S", "120"))
PAUSE_S = 0.02

#: The prefilter's shape -- a cap under the floor, or under the multiple of
#: its buy. Never the decision: `cap_fits` confirms each row.
_SUSPECT = "({c} > 0 AND ({c} < ? OR {c} < ? * COALESCE({b}, 0)))"
_SUSPECT_ARGS = (MIN_CREDIBLE_CAP_USD, CAP_MIN_BUY_MULTIPLE)

_WATCH_OPEN = ("MILESTONE", "WINNER")

# What the last pass in THIS process did; /health reads only this.
_LAST: dict = {}


def _forget() -> None:
    """A fresh store (tests) must not inherit the last store's pass."""
    _LAST.clear()


try:
    from . import store as _store
    _store.ON_RESET.append(_forget)
except Exception:                                            # noqa: BLE001
    pass


class _Run:
    def __init__(self, budget_s: float, cursor: dict | None):
        self.t0 = time.time()
        self.budget = budget_s
        self.cursor = dict(cursor or {})
        self.partial = False
        self.errors: list = []
        self.out = {"alerts_misread": 0, "performance_rows_remarked": 0,
                    "alert_extremes_cleared": 0, "followups_cleared": 0,
                    "trades_cap_cleared": 0, "watch_wallet_entries_cleared": 0,
                    "watch_baselines_cleared": 0, "milestones_withdrawn": 0,
                    "winners_withdrawn": 0, "excavated_before_repair": 0}

    def late(self) -> bool:
        if time.time() - self.t0 > self.budget:
            self.partial = True
            return True
        return False


def _marks(n: int) -> str:
    return ",".join("?" for _ in range(n))


#: Ids per IN (...) list: under the oldest SQLite's 999 bound parameters.
CHUNK = 500


def _chunks(ids: list) -> list:
    return [ids[i:i + CHUNK] for i in range(0, len(ids), CHUNK)]


def _max_id(table: str) -> int:
    return int(engine.scalar(f"SELECT MAX(id) AS n FROM {table}", default=0)
               or 0)


def _alerts(run: _Run) -> None:
    """Alerts whose trigger cap could not hold their own largest buy."""
    top, after = _max_id("alerts"), int(run.cursor.get("alerts") or 0)
    while after < top:
        if run.late():
            break
        hi = after + PAGE
        rows = engine.query(
            "SELECT a.id AS id, a.trigger_mcap AS cap, "
            "(SELECT MAX(w.buy_usd) FROM alert_wallets w "
            " WHERE w.alert_id = a.id) AS buy "
            "FROM alerts a WHERE a.id > ? AND a.id <= ? "
            "AND a.trigger_mcap > 0", (after, hi)) or []
        bad_all = [int(r["id"]) for r in rows
                   if not cap_fits(r["cap"], r["buy"])]
        run.out["alerts_misread"] += len(bad_all)
        for bad in _chunks(bad_all):
            m = _marks(len(bad))
            run.out["performance_rows_remarked"] += engine.affected(
                "UPDATE alert_performance SET status='bad_baseline', "
                f"pct_change=NULL WHERE alert_id IN ({m}) "
                "AND status IN ('ok','done')", tuple(bad))
            run.out["alert_extremes_cleared"] += engine.affected(
                "UPDATE alerts SET peak_roi_pct=NULL, max_drawdown_pct=NULL, "
                "ath_price=NULL, ath_ts=NULL, atl_price=NULL, atl_ts=NULL "
                f"WHERE id IN ({m}) AND (peak_roi_pct IS NOT NULL OR "
                "max_drawdown_pct IS NOT NULL OR ath_price IS NOT NULL OR "
                "atl_price IS NOT NULL)", tuple(bad))
            run.out["followups_cleared"] += engine.affected(
                "UPDATE alert_followups SET market_pct=NULL "
                f"WHERE alert_id IN ({m}) AND market_pct IS NOT NULL",
                tuple(bad))
        after = hi
        run.cursor["alerts"] = after
        time.sleep(PAUSE_S)
    else:
        run.cursor["alerts_done"] = True


def _trades(run: _Run) -> None:
    """A buy's `read_at_detection` cap that could not hold the buy."""
    top, after = _max_id("trades"), int(run.cursor.get("trades") or 0)
    while after < top:
        if run.late():
            break
        hi = after + PAGE
        rows = engine.query(
            "SELECT id, mcap_usd AS cap, usd, side FROM trades "
            "WHERE id > ? AND id <= ? AND market_basis='read_at_detection' "
            "AND mcap_usd IS NOT NULL", (after, hi)) or []
        bad_all = [int(r["id"]) for r in rows
                   if not cap_fits(r["cap"], r["usd"]
                                   if (r.get("side") or "") == "buy" else None)]
        for bad in _chunks(bad_all):
            run.out["trades_cap_cleared"] += engine.affected(
                f"UPDATE trades SET mcap_usd=NULL WHERE id IN ({_marks(len(bad))})",
                tuple(bad))
        after = hi
        run.cursor["trades"] = after
        time.sleep(PAUSE_S)
    else:
        run.cursor["trades_done"] = True


def _watch_wallets(run: _Run) -> None:
    """A wallet's first-buy cap that could not hold its first buy. Cap and
    size are columns of ONE row, written at one event (`join_watch`)."""
    rows = engine.query(
        "SELECT chain, token, wallet, first_buy_mc AS cap, first_buy_usd AS buy "
        "FROM token_watch_wallets WHERE "
        + _SUSPECT.format(c="first_buy_mc", b="first_buy_usd")
        + " LIMIT ?", (*_SUSPECT_ARGS, MAX_ROWS)) or []
    if len(rows) >= MAX_ROWS:
        run.partial = True
    bad = [(r["chain"], r["token"], r["wallet"]) for r in rows
           if not cap_fits(r["cap"], r["buy"])]
    for key in bad:
        # The budget holds inside the step too: one keyed UPDATE per row,
        # and a cut is PARTIAL (no marker), so the next boot finishes it.
        if run.late():
            break
        run.out["watch_wallet_entries_cleared"] += engine.affected(
            "UPDATE token_watch_wallets SET first_buy_mc=NULL "
            "WHERE chain=? AND token=? AND wallet=?", key)


#: What a repaired watch's closed outcome becomes. WINNER / FADED were
#: stamped from the withdrawn milestone (`watch_evaluator`); what it would
#: have earned from a true baseline was never measured.
_WITHDRAWN_OUTCOMES = ("WINNER", "FADED")
_OUTCOME_UNMEASURED = "UNKNOWN"


def _watches(run: _Run) -> None:
    """A watch's first MC that could not hold its opening buy, and the
    milestone measured from it.

    Held to the opening buy ONLY when `first_mc` was read AT that buy
    (`universe.baseline_fits`, the rule `update_market` applies): a /watch
    reads its own cap when it is sent, and the first tracked buy may come
    hours later at another cap. The review measured the old cross-event
    rule clearing a real /watch WINNER's baseline for good -- `first_mc`
    is written once, so nothing could restore it. Runs BEFORE
    `_watch_wallets`: "the same reading" is the opener's `first_buy_mc`,
    which that step may clear."""
    from . import universe as U
    rows = engine.query(
        "SELECT * FROM (SELECT w.id AS id, w.first_mc AS first_mc, "
        "w.reason AS reason, w.milestone AS milestone, w.status AS status, "
        "w.outcome AS outcome, w.excavation AS excavation, "
        + U.OPENING_COLS + ", "
        # The prefilter's buy: the opening buy only where `first_mc` was read
        # at it -- the SQL shape of `baseline_from_opening_buy`.
        "CASE WHEN w.reason=? OR w.first_mc=ow.first_buy_mc "
        "THEN ow.first_buy_usd END AS held_to "
        "FROM token_watches w " + U.OPENING_JOIN + " WHERE w.first_mc > 0) x "
        "WHERE " + _SUSPECT.format(c="x.first_mc", b="x.held_to") + " LIMIT ?",
        (U.TRACKED_WALLET_BUY, *_SUSPECT_ARGS, MAX_ROWS)) or []
    if len(rows) >= MAX_ROWS:
        run.partial = True
    for r in rows:
        if U.baseline_fits(r):
            continue
        if run.late():
            break
        n = engine.affected(
            "UPDATE token_watches SET first_mc=NULL, milestone=NULL, "
            "milestone_at=NULL, status=CASE WHEN status IN (?,?) THEN ? "
            "ELSE status END, outcome=CASE WHEN outcome IN (?,?) THEN ? "
            "ELSE outcome END, updated_at=? WHERE id=? AND first_mc IS NOT NULL",
            (*_WATCH_OPEN, U.ACTIVE, *_WITHDRAWN_OUTCOMES, _OUTCOME_UNMEASURED,
             engine.now(), int(r["id"])))
        if not n:
            continue
        run.out["watch_baselines_cleared"] += 1
        if r.get("milestone"):
            run.out["milestones_withdrawn"] += 1
            # An ARCHIVED winner too: its status moved on, its outcome did
            # not, and `wallet_cleanup._strong_plays` reads the outcome.
            if r.get("status") == U.WINNER or r.get("outcome") == "WINNER":
                run.out["winners_withdrawn"] += 1
            if r.get("excavation"):
                run.out["excavated_before_repair"] += 1
        U.note_watch(int(r["id"]), "repaired",
                     "first MC could not be this token's cap at its opening "
                     "buy (a misread reading); baseline cleared"
                     + (f", milestone {r['milestone']} withdrawn"
                        if r.get("milestone") else "")
                     + (f", outcome {r['outcome']} now unmeasured"
                        if r.get("outcome") in _WITHDRAWN_OUTCOMES else ""))


def _summary(run: _Run, state: str) -> dict:
    out = {"state": state, "at": int(run.t0),
           "ms": int((time.time() - run.t0) * 1000), **run.out}
    if run.errors:
        out["errors"] = run.errors
    return out


def run(*, force: bool = False, budget_s: float | None = None) -> dict:
    """The boot-time repair. Never raises; returns (and keeps) its counts.
    `force` re-runs a store already stamped; a second run changes nothing."""
    try:
        if engine.connect() is None:
            _LAST.clear()
            _LAST.update(state="unavailable")
            return dict(_LAST)
        if not force:
            row = engine.one("SELECT value FROM schema_meta WHERE key=?",
                             (MARKER,))
            if row and row.get("value"):
                _LAST.clear()
                _LAST.update(state="done earlier",
                             last=engine.decode(row["value"]))
                return dict(_LAST)
        cur_row = engine.one("SELECT value FROM schema_meta WHERE key=?",
                             (CURSOR,))
        resume = (engine.decode(cur_row["value"]) if cur_row
                  and cur_row.get("value") else None)
        r = _Run(BUDGET_S if budget_s is None else budget_s,
                 resume if isinstance(resume, dict) else None)
        # `_watches` before `_watch_wallets`: it reads the opener's
        # `first_buy_mc` to tell a baseline read at the opening buy.
        for step, done in ((_alerts, "alerts_done"), (_trades, "trades_done"),
                           (_watches, None), (_watch_wallets, None)):
            if done and r.cursor.get(done):
                continue
            if r.late():
                break
            try:
                step(r)
            except Exception as e:                           # noqa: BLE001
                r.errors.append(f"{step.__name__.strip('_')}: "
                                f"{type(e).__name__}")
        state = "partial" if (r.partial or r.errors) else "done"
        out = _summary(r, state)
        upsert = ("INSERT INTO schema_meta(key, value, updated_at) "
                  "VALUES(?,?,?) ON CONFLICT (key) DO UPDATE SET "
                  "value=excluded.value, updated_at=excluded.updated_at")
        if state == "done":
            engine.execute(upsert, (MARKER, engine.encode(out), engine.now()),
                           write=True)
            if cur_row:
                engine.execute("DELETE FROM schema_meta WHERE key=?",
                               (CURSOR,), write=True)
        else:
            engine.execute(upsert, (CURSOR, engine.encode(r.cursor),
                                    engine.now()), write=True)
        print("[misread repair]", state,
              " ".join(f"{k}={v}" for k, v in r.out.items() if v),
              f"{out['ms']}ms")
        _LAST.clear()
        _LAST.update(out)
        return out
    except Exception as e:                                   # noqa: BLE001
        _LAST.clear()
        _LAST.update(state="failed", error=type(e).__name__)
        print("[misread repair] failed", type(e).__name__)
        return dict(_LAST)


def health() -> dict:
    """What /health shows: this process's pass (counts and state only --
    never an address). No store read: before the boot thread has run it is
    "not run yet in this process"."""
    return dict(_LAST) if _LAST else {"state": "not run yet in this process"}
