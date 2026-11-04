"""What a tracked wallet is actually worth, measured from what it did.

Specification section 19, and the half that makes section 20 mean anything:
probation reads these numbers, so without this pass every wallet is held
forever on an empty sample and nothing is ever promoted or retired.

MEASURED FROM CANONICAL DATA ONLY. `trades` is the trade record and
`token_watches` is what happened to the tokens; this module joins them and
stores the result. It calls no provider. Section 73 puts existing data first
and section 18 says the same about tokens -- a nightly pass that cost a
provider call per wallet would be the most expensive thing in the product.

WHAT "WINNER" MEANS HERE, precisely, because it is the number everything
else hangs off: a token this wallet BOUGHT which later reached at least 2x
its first observed market cap. Measured against `token_watches.first_mc` --
the baseline the watch recorded when it opened, which is written once and
never overwritten for exactly this reason.

AND WHAT IT REFUSES TO CLAIM. Coverage is stored beside every figure. A
wallet whose trades are mostly in tokens the product never watched has a win
rate computed over the few it did, and saying so is the difference between a
measurement and a guess. `pnl_state` is `partial` unless every trade priced,
because "realised PnL" from half the trades is not realised PnL.
"""
from __future__ import annotations

import json
import statistics
import threading
import time

from audit.cardkit import cap_fits
from data import engine, universe as U

#: Windows measured, and what each is for. `all` is the sample probation
#: judges on; the shorter ones answer "is this wallet still good", which is
#: a different question and the one that catches a wallet going cold.
SPANS = {"7d": 7 * 86400, "30d": 30 * 86400, "all": None}

#: A token that reached this multiple counts as a winner.
WINNER_MULTIPLE = 2.0

#: Entering below this share of the token's eventual peak counts as early.
#: Not a rank among buyers -- that needs archaeology and is not always
#: available -- but a measure of where in the run the wallet got in, which
#: is computable from data the product already holds for every watch.
EARLY_MC_SHARE = 0.25


def _now() -> int:
    return int(time.time())


def evaluate_wallet(chain: str, address: str, spans=("7d", "30d", "all"),
                    now: int | None = None) -> dict:
    """Measure one wallet over each window and store the result.

    Returns what was stored, for the caller to log or show. One query per
    window rather than one per trade: a wallet with two thousand trades must
    not cost two thousand round trips, which is the N+1 the dashboard work
    already spent a release removing.
    """
    t = int(now or _now())
    ch = (chain or "").strip().lower()
    out = {}
    for span in spans:
        cutoff = t - SPANS[span] if SPANS.get(span) else 0
        m = _measure(ch, address, cutoff)
        U.put_metrics(ch, address, span, **m)
        out[span] = m
    return out


def _measure(chain: str, address: str, cutoff: int) -> dict:
    """The arithmetic. Pure over rows, so it can be reasoned about.

    The join is the whole method: every BUY this wallet made, against the
    watch for that token if the product has one. A LEFT JOIN, deliberately
    -- a trade in a token nobody watched still counts toward the sample and
    toward coverage, and dropping it would flatter the win rate by hiding
    every token that was never interesting enough to watch.
    """
    # EACH WALLET IS JUDGED FROM ITS OWN ENTRY. This measured every buyer
    # from the watch's `first_mc` -- the cap when the FIRST tracked wallet
    # bought -- so a wallet that bought at 5x that cap was credited with the
    # whole run before it arrived, and one with no opening cap on the watch
    # (most of them) was unmeasurable: the probation sample sat near zero
    # and nothing was ever promoted. `token_watch_wallets.first_buy_mc` is
    # the wallet's own first buy and is written once (`join_watch`).
    #
    # The watch's opening cap and peak still count, but ONLY for the wallet
    # the watch opened on (`first_tracked_wallet`): for that wallet they are
    # its entry and its after-entry peak. For anyone else the watch's peak
    # may have come before they bought, so their peak is read from the
    # market snapshots taken AT OR AFTER their own first buy.
    rows = engine.query(
        "SELECT t.token AS token, t.side AS side, t.usd AS usd, t.ts AS ts, "
        "ww.first_buy_mc AS entry_mc, ww.first_buy_ts AS entry_ts, "
        "ww.first_buy_usd AS entry_usd, w.reason AS watch_reason, "
        "CASE WHEN w.first_tracked_wallet=t.wallet THEN w.first_mc END "
        "AS opened_mc, "
        "CASE WHEN w.first_tracked_wallet=t.wallet THEN w.peak_mc END "
        "AS opened_peak "
        "FROM trades t LEFT JOIN token_watches w "
        "ON w.chain=t.chain AND w.token=t.token "
        "LEFT JOIN token_watch_wallets ww ON ww.chain=t.chain "
        "AND ww.token=t.token AND ww.wallet=t.wallet "
        "WHERE t.chain=? AND t.wallet=? AND t.ts>=?",
        (chain, address, int(cutoff))) or []
    # The highest cap seen since each token's own first buy, one read.
    after = {r["token"]: r["peak"] for r in engine.query(
        "SELECT s.token AS token, MAX(s.mcap_usd) AS peak "
        "FROM token_performance_snapshots s JOIN token_watch_wallets ww "
        "ON ww.chain=s.chain AND ww.token=s.token AND ww.wallet=? "
        "WHERE s.chain=? AND ww.first_buy_ts IS NOT NULL "
        "AND s.ts>=ww.first_buy_ts AND s.mcap_usd IS NOT NULL "
        "GROUP BY s.token", (address, chain)) or []}

    buys = [r for r in rows if (r.get("side") or "").lower() == "buy"]
    sells = [r for r in rows if (r.get("side") or "").lower() == "sell"]
    tokens = {r["token"] for r in rows}

    # One entry per TOKEN, not per trade. A wallet that bought the same
    # winner six times has found one winner, and counting six would make
    # averaging-in look like repeated skill.
    per_token: dict[str, dict] = {}
    for r in buys:
        tok = r["token"]
        cur = per_token.setdefault(tok, {"first_mc": None, "peak_mc": None,
                                         "entry_mc": None, "ts": r.get("ts")})
        # A first cap that could not be the token's cap at the wallet's own
        # first buy (`cardkit.cap_fits`, the one rule) is no entry: the
        # $Dacity watch opened at a pump.fun child's $3.5k cap and credited
        # its buyer a 3,919x winner (owner, 2026-10-21). Unmeasured, the
        # same as a token never watched -- not a loss, not a win.
        if r.get("entry_mc") is not None:
            # The wallet's own first buy: cap and size from ONE event.
            base = r["entry_mc"]
            fits = cap_fits(base, r.get("entry_usd"))
        else:
            # The watch's opening cap, held to this wallet's buy only when it
            # was read AT that buy (`universe.baseline_fits`): a /watch's own
            # cap and a later buy are two events (the review).
            base = r.get("opened_mc")
            fits = U.baseline_fits({"reason": r.get("watch_reason"),
                                    "first_mc": base,
                                    "opening_buy_mc": r.get("entry_mc"),
                                    "opening_buy_usd": r.get("entry_usd")})
        if base is not None and not fits:
            base = None
        if base is not None:
            cur["first_mc"] = base
        for p in (r.get("opened_peak"), after.get(tok)):
            if p is not None:
                cur["peak_mc"] = max(cur["peak_mc"] or 0, p)
        if cur["ts"] is None or (r.get("ts") or 0) < cur["ts"]:
            cur["ts"] = r.get("ts")

    multiples, winners, hits = [], 0, {2: 0, 5: 0, 10: 0, 20: 0}
    entry_mcs, early = [], 0
    measurable = 0
    for tok, d in per_token.items():
        base, peak = d.get("first_mc"), d.get("peak_mc")
        if not (base and peak and base > 0):
            # NOT a loss. A token with no baseline is a token the product
            # never watched closely enough to judge, and scoring it zero
            # would punish the wallet for the system's own coverage.
            continue
        measurable += 1
        mult = peak / base
        multiples.append(mult)
        entry_mcs.append(base)
        if mult >= WINNER_MULTIPLE:
            winners += 1
        for k in (2, 5, 10, 20):
            if mult >= k:
                hits[k] += 1
        if base <= (peak * EARLY_MC_SHARE):
            early += 1

    wins = [m for m in multiples if m >= WINNER_MULTIPLE]
    holds = _hold_times(buys, sells)
    return {
        "trades": len(rows),
        "buys": len(buys),
        "sells": len(sells),
        "unique_tokens": len(tokens),
        "winning_tokens": winners,
        "hits_2x": hits[2], "hits_5x": hits[5],
        "hits_10x": hits[10], "hits_20x": hits[20],
        # Over what could be MEASURED, not over every trade. The denominator
        # is stated by `coverage` beside it rather than hidden in the rate.
        "win_rate": (winners / measurable) if measurable else None,
        "usual_win_multiple": (sum(wins) / len(wins)) if wins else None,
        "median_win_multiple": statistics.median(wins) if wins else None,
        "best_multiple": max(multiples) if multiples else None,
        "average_entry_mc": (sum(entry_mcs) / len(entry_mcs)) if entry_mcs
        else None,
        "early_entry_rate": (early / measurable) if measurable else None,
        "average_hold_sec": holds,
        "realized_pnl_usd": None,
        # Never "measured" from here. `services/wallet_ledger` is the ONE
        # place trades become money, and a second implementation in this
        # module is exactly the drift `audit/worth.py` exists to prevent.
        "pnl_state": "not_computed",
        "sample": measurable,
        "coverage": (measurable / len(per_token)) if per_token else None,
        "trader_type": _trader_type(len(buys), len(sells), holds, multiples,
                                    entry_mcs,
                                    closed=_closed_tokens(buys, sells)),
        "specialization": {},
    }


def _hold_times(buys: list[dict], sells: list[dict]) -> int | None:
    """Mean seconds between a token's first buy and its first sell.

    Only tokens with BOTH. A position still open has no hold time yet, and
    treating "still holding" as a hold of zero would make a patient wallet
    look like a scalper -- `unknown` is not `holding`, one layer up.
    """
    first_buy: dict[str, int] = {}
    for r in buys:
        tok, ts = r["token"], r.get("ts")
        if ts and (tok not in first_buy or ts < first_buy[tok]):
            first_buy[tok] = ts
    spans = []
    seen = set()
    for r in sorted(sells, key=lambda x: x.get("ts") or 0):
        tok, ts = r["token"], r.get("ts")
        if tok in first_buy and ts and tok not in seen:
            seen.add(tok)
            spans.append(ts - first_buy[tok])
    return int(sum(spans) / len(spans)) if spans else None


def _closed_tokens(buys: list[dict], sells: list[dict]) -> int:
    """Tokens with both a buy and a later sell -- the sample `_hold_times`
    averaged over, so the behaviour floor counts the same things."""
    first_buy: dict[str, int] = {}
    for r in buys:
        tok, ts = r["token"], r.get("ts")
        if ts and (tok not in first_buy or ts < first_buy[tok]):
            first_buy[tok] = ts
    return len({r["token"] for r in sells
                if r["token"] in first_buy and r.get("ts")})


def _trader_type(buys: int, sells: int, hold: int | None,
                 multiples: list, entry_mcs: list,
                 closed: int | None = None) -> str:
    """A description of observed behaviour, never a verdict.

    Section 25: derived from what the wallet did, and UNKNOWN when there is
    not enough to say. A label invented from four trades is the kind of
    confident-sounding noise this product is supposed to refuse.

    THE LABEL IS `intel.style.behaviour`'s. This function had its own
    vocabulary (LONG_HOLD, MICROCAP_SPECIALIST, HIGH_CONVICTION, and a
    MOMENTUM that meant "none of the above"), so `wallet_metrics.trader_type`
    and the wallet page described one wallet in two languages that could
    contradict each other. The evidence floor below is this pass's own -- it
    counts buys, not completed positions -- and everything past it is the
    one decider. `multiples` and `entry_mcs` are kept in the signature for
    callers; a market-cap band is not a behaviour.
    """
    if buys < 5:
        return "UNKNOWN"
    from intel import style as _style
    return _style.behaviour({
        "buys": buys, "sells": sells,
        "closed_positions": closed,
        "median_hold_seconds": hold,
        "hold_basis": "mean first buy to first sell, per token",
    })["label"]


def evaluate_due(limit: int = 50, now: int | None = None) -> dict:
    """The daily pass. Wallets first that have been measured least recently.

    Bounded per run: a universe of several hundred wallets is measured over
    a few passes rather than all at once, so the pass length stays flat as
    the universe grows. Section 82 asks for several hundred wallets to work;
    a pass whose cost is linear in the universe would not.
    """
    t = int(now or _now())
    marks = ",".join("?" for _ in U.LIVE_STATES)
    rows = engine.query(
        f"SELECT u.chain AS chain, u.address AS address "
        f"FROM wallet_universe u LEFT JOIN wallet_metrics m "
        f"ON m.chain=u.chain AND m.address=u.address AND m.span='all' "
        f"WHERE u.status IN ({marks}) "
        f"ORDER BY COALESCE(m.computed_at, 0) LIMIT ?",
        (*U.LIVE_STATES, max(1, min(int(limit), 200)))) or []
    out = {"measured": 0, "errors": 0}
    for r in rows:
        try:
            evaluate_wallet(r["chain"], r["address"], now=t)
            out["measured"] += 1
        except Exception as e:                               # noqa: BLE001
            out["errors"] += 1
            print("[wallet eval]", type(e).__name__, str(e)[:120])
    try:
        out["verdicts"] = refresh_verdicts(
            [(r["chain"], r["address"]) for r in rows], now=t)
    except Exception as e:                                   # noqa: BLE001
        # The measurement above stands on its own; a verdict that could not
        # be refreshed keeps its last row (and its assessed_at says how old).
        out["verdicts"] = {"error": type(e).__name__}
        print("[wallet verdicts]", type(e).__name__, str(e)[:120])
    return out


#: Verdicts (re)assessed per pass, at most. `assess` needs the wallet's book,
#: so this is the pass's ledger budget; the rest wait for the next pass and
#: keep their previous verdict meanwhile.
VERDICT_LIMIT = 100


def refresh_verdicts(pairs, now: int | None = None,
                     limit: int = VERDICT_LIMIT, *,
                     defer_roster: bool = False) -> dict:
    """Store `wallet_quality.assess` for each wallet whose verdict is stale.

    `defer_roster=True` writes the verdict and leaves Good-wallets
    MEMBERSHIP alone: no `wallet_roster.observe`, so nothing is added or
    removed and no roster event is written -- the roster's own pass decides
    when it next re-judges the wallet. The wallet page's Recent checkup
    passes it (owner, 2026-10-14: a checkup updates evidence and metrics,
    never membership); every other caller leaves it False. A deferred
    verdict is stored with NO evidence mark, so it stays due (`V.stale`
    reads a NULL mark as new evidence) and the very next ordinary pass --
    the sweep takes it first, `_verdict_after`, Run check now -- runs
    `observe`. The review of the checkup: stored with the fresh mark, the
    verdict read as up to date and the roster change the sweep would have
    made in ten minutes waited for the 24h TTL or the wallet's next trade.

    THIS is where a verdict is built, so the alert path never has to: an
    alert reads the stored row in one primary-key lookup
    (`data.wallet_verdicts.for_alert`). Stale means never assessed, NEW
    EVIDENCE (the wallet's recorded trades changed), the TTL expired, or the
    verdict was reached under an older rule version -- see
    `data/wallet_verdicts.py`. A wallet with nothing new inside the TTL costs
    one GROUP BY row and no ledger replay.

    Books are read through `wallet_quality.iter_wallets`, which chunks them
    through `wallet_ledger.ledgers` (a batch in a handful of reads), never one
    ledger per wallet. Nothing here deletes or retires anything: a dormant
    wallet is re-classified and keeps its row.
    """
    from data import wallet_verdicts as V
    from services import wallet_overview as _wo
    from services import wallet_ledger as _wl
    from services import wallet_quality as Q
    t = int(now or _now())
    by_chain: dict[str, list] = {}
    for ch, addr in pairs or []:
        ch = (ch or "").strip().lower()
        if ch and addr:
            by_chain.setdefault(ch, []).append(addr)
    out = {"assessed": 0, "fresh": 0, "deferred": 0, "reasons": {},
           "roster": {}}
    budget = max(0, int(limit))
    silent = None
    for ch, addrs in by_chain.items():
        due = V.stale(ch, addrs, now=t) or {}
        out["fresh"] += len(set(addrs)) - len(due)
        todo = list(due)[:budget]
        out["deferred"] += len(due) - len(todo)
        budget -= len(todo)
        if not todo:
            continue
        # The verdicts these writes replace, ONE batched read: the roster
        # prints the old word as "before". It never decides membership --
        # that is compared against the roster table (`wallet_roster`).
        before = V.for_alert(ch, todo) or {}
        if silent is None and not defer_roster:
            silent = _roster_silent()
        for addr, got in Q.iter_wallets(ch, todo, now=t):
            q = got.get("quality") or {}
            hz = got.get("horizons") or {}
            life = hz.get("all") or {}
            reason, mark = due.get(addr, ("new", None))
            # The win rate the roster card prints, by the Good list's ONE
            # rule (`wallet_overview._win_record`): a refused 90D or too few
            # graded positions stores NULL -- never 0%, never a shorter
            # window's figure under the 90D label.
            wr_life = _wo._win_record(life or None, "all")
            wr_90 = _wo._win_record(hz.get("90d"), "90d")
            ok_90 = wr_90.get("state") == "measured"
            # The 14-day cold-form brake, from the SAME book: one more slice
            # of the replay already done, never a second read.
            cov = got.get("coverage") or {}
            form_14d = Q.cold_form((_wl.horizons(
                got.get("book") or {}, wanted=(Q.COLD_WINDOW,),
                observed_from=cov.get("observed_from"),
                history_complete=bool(cov.get("history_complete")))
                or {}).get(Q.COLD_WINDOW))
            # Deferred: no mark, so the roster pass still owes this wallet
            # its `observe` (see the docstring).
            if V.put(ch, addr, q,
                     evidence_mark=None if defer_roster else mark,
                     realised_usd=life.get("realised_usd"),
                     realised_state=life.get("realised_state"),
                     graded_positions=life.get("graded_positions"),
                     coverage=got.get("coverage") or {},
                     win_rate_pct=(wr_life.get("win_rate")
                                   if wr_life.get("state") == "measured"
                                   else None),
                     win_rate_90d_pct=wr_90.get("win_rate") if ok_90 else None,
                     graded_90d=wr_90.get("graded") if ok_90 else None,
                     form_14d=form_14d,
                     now=t):
                out["assessed"] += 1
                out["reasons"][reason] = out["reasons"].get(reason, 0) + 1
                if defer_roster:
                    continue
                change = _roster_observe(ch, addr, before.get(addr),
                                         silent, t)
                if change:
                    out["roster"][change] = out["roster"].get(change, 0) + 1
    return out


def _roster_silent() -> bool:
    """Whether this pass's roster changes are the silent baseline (a
    re-assessment wave, or no complete roster build yet). Read ONCE a pass."""
    try:
        from services import wallet_roster
        return wallet_roster.silent_now()
    except Exception as e:                                   # noqa: BLE001
        print("[wallet roster]", type(e).__name__, str(e)[:100])
        return True


def _roster_observe(chain: str, wallet: str, previous: dict | None,
                    silent: bool, now: int) -> str | None:
    """After a verdict write: the good-wallet roster compares the STORED row
    (read back by its primary key, exactly as every reader sees it) with
    the roster table. Never raises -- a roster that could not be updated
    costs no verdict, and the next refresh of this wallet catches it up."""
    try:
        from data import wallet_verdicts as V
        from services import wallet_roster
        stored = (V.for_alert(chain, [wallet]) or {}).get(wallet)
        return wallet_roster.observe(chain, wallet, stored, previous=previous,
                                     silent=silent, now=now)
    except Exception as e:                                   # noqa: BLE001
        print("[wallet roster]", type(e).__name__, str(e)[:100])
        return None


# ------------------------------------------------------- the whole registry --
#
# EVERY KNOWN WALLET GETS A VERDICT, not only the wallet universe. Asked as
# "have you scored all sol wallets? If not do it", and the honest answer was
# no: `evaluate_due` reads `wallet_universe`, which nothing in production
# writes, so the quality engine's stored verdicts covered almost none of the
# ~2,600 wallets the registry holds while the Wallets page's SCORED tile
# counted the older discovery value.
#
# Only wallets with a RECORDED TRADE are candidates: `wallet_verdicts.stale`
# leaves the rest out, because a verdict over no data is a claim from nothing
# -- they get one once `wallet_backfill.registry_sweep` has read their
# history. Never-assessed first (Solana first among THOSE only), then any
# verdict on an older rules VERSION, then the oldest verdicts, so the pass
# works through the backlog and then keeps it fresh.
#
# Solana first was once across EVERY wallet, and that froze the good-wallet
# list on production at 1: 2,219 Solana wallets with trades filled the
# 600-wallet window ahead of every EVM wallet, so 373 EVM verdicts on the
# previous rules VERSION were never re-assessed, the roster's baseline stayed
# in its silent rebuild (WAVE) for ever, and `build()` refused to run. A
# verdict on an older VERSION is due whatever its chain.
SWEEP_VERDICTS = 150
SWEEP_CANDIDATES = 600
#: A RULES-CHANGE WAVE re-judges at this pace instead. A re-judge reads
#: stored trades only (the roster funnel replays ~1,100 wallets in ~20 s),
#: so a VERSION bump at 150 every ten minutes took ~2.5 hours to show its
#: effect -- the owner saw "2 good wallets" with 2,354 verdicts still on the
#: old rules (2026-10-14: "so you mean still these wallets are good? and
#: only these two?"). The roster's silent baseline keeps the wave silent.
WAVE_VERDICTS = 800
WAVE_CANDIDATES = 1200

#: The wallet-alpha clock: `app.wallet_alpha_worker` sleeps this between
#: passes, and the sweep is one step of each pass. The Good wallets page's
#: "how wallets get checked" panel names it -- one number, so the page can
#: never promise a cadence the loop does not keep.
SWEEP_EVERY = 600

#: `schema_meta` key holding the last sweep: when, who ran it (the clock or
#: the dashboard's Run check now) and what it assessed. Durable, so the
#: panel survives a restart with the truth rather than "never".
SWEEP_META_KEY = "wallet_verdict_sweep"

# ONE SWEEP AT A TIME. The dashboard's Run check now (`wallet_check`) runs a
# sweep beside the clock's; two at once would replay the same 150 ledgers
# twice and race each other's roster writes for nothing. The second caller
# is told it is busy and does no work.
_sweep_lock = threading.Lock()


def sweep_verdicts(limit: int = SWEEP_VERDICTS,
                   now: int | None = None, *, by: str = "clock") -> dict:
    """(Re)assess registry wallets with trades whose verdict is due.
    `by` is who asked ("clock" or "check"), recorded with the result."""
    if not _sweep_lock.acquire(blocking=False):
        return {"assessed": 0, "busy": True, "candidates": 0,
                "why": "a verdict sweep is already running"}
    try:
        from data import wallet_verdicts as V
        # A verdict on an older rules VERSION is a wave in progress: take it
        # at the wave's pace (stored reads only; this runs in a thread).
        older = engine.scalar(
            "SELECT COUNT(*) FROM wallet_verdicts "
            "WHERE COALESCE(quality_version, 0) < ?", (V.VERSION,),
            default=0) or 0
        if older and limit == SWEEP_VERDICTS:
            limit = WAVE_VERDICTS
        candidates = WAVE_CANDIDATES if older else SWEEP_CANDIDATES
        rows = engine.query(
            "SELECT w.chain AS chain, w.address AS address FROM wallets w "
            "LEFT JOIN wallet_verdicts v "
            "ON v.chain=w.chain AND v.wallet=w.address "
            "WHERE EXISTS (SELECT 1 FROM trades t "
            "              WHERE t.chain=w.chain AND t.wallet=w.address) "
            # A verdict with no evidence mark was written by a Recent
            # checkup (`defer_roster`): its roster `observe` is owed, so it
            # goes first with the never-assessed -- by its fresh
            # `assessed_at` it would sort last, a day away in a big registry.
            # A Good member on an older rules version goes first too: a
            # rules change may take it off (the bot rule, VERSION 5), and
            # the owner should not wait a whole wave to see it go.
            "ORDER BY CASE WHEN v.assessed_at IS NULL "
            "OR v.evidence_mark IS NULL THEN 0 "
            "WHEN COALESCE(v.quality_version, 0) < ? AND EXISTS ("
            "SELECT 1 FROM wallet_roster r WHERE r.chain=w.chain "
            "AND r.wallet=w.address) THEN 0 "
            "WHEN COALESCE(v.quality_version, 0) < ? THEN 1 ELSE 2 END, "
            "CASE WHEN v.assessed_at IS NULL AND w.chain <> 'solana' "
            "THEN 1 ELSE 0 END, "
            "COALESCE(v.assessed_at, 0) "
            "LIMIT ?", (V.VERSION, V.VERSION, candidates)) or []
        out = refresh_verdicts([(r["chain"], r["address"]) for r in rows],
                               now=now, limit=limit)
        out["candidates"] = len(rows)
        _record_sweep(out, by)
        return out
    finally:
        _sweep_lock.release()


def _record_sweep(out: dict, by: str) -> None:
    """Keep the last sweep's result for the Good wallets page. Never raises:
    a sweep whose record could not be written still assessed its wallets."""
    try:
        t = int(time.time())
        prev = last_sweep() or {}
        doc = {"at": t, "by": by,
               "assessed": out.get("assessed"),
               "candidates": out.get("candidates"),
               "fresh": out.get("fresh"), "deferred": out.get("deferred"),
               "roster": out.get("roster") or {},
               # When the CLOCK last swept, carried across a dashboard
               # check, so "next sweep" is the clock's and not the button's.
               "clock_at": t if by == "clock" else prev.get("clock_at")}
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (SWEEP_META_KEY, json.dumps(doc), t), write=True)
    except Exception as e:                                   # noqa: BLE001
        print("[verdict sweep] record", type(e).__name__, str(e)[:100])


def last_sweep() -> dict | None:
    """The last recorded sweep, or None when none was recorded (or the
    store did not answer -- the page says "not recorded", never 0)."""
    try:
        raw = engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                            (SWEEP_META_KEY,), default=None)
        got = json.loads(raw) if raw else None
        return got if isinstance(got, dict) else None
    except Exception:                                        # noqa: BLE001
        return None


#: How long the progress counts are reused. /health and the Wallets page both
#: ask, and the counts move by at most a pass's worth every ten minutes.
PROGRESS_TTL = 120
_progress: dict = {"at": 0.0, "value": None}


_PROGRESS_BUSY = __import__("threading").Lock()


def scoring_progress_cached() -> dict | None:
    """/health's scoring progress, READ ONLY: the last count, and a new
    one started in a thread once it is older than PROGRESS_TTL. Computed
    inline, its nine sub-counts held the store's one lock up to 6 s inside
    the health route (/health store_lock, 2026-10-27). None before the
    first count lands -- not measured yet, never zeros."""
    import threading
    stale = (_progress["value"] is None
             or time.time() - _progress["at"] >= PROGRESS_TTL)
    if stale and _PROGRESS_BUSY.acquire(blocking=False):
        def run():
            try:
                scoring_progress()
            except Exception:                                # noqa: BLE001
                pass
            finally:
                _PROGRESS_BUSY.release()
        try:
            threading.Thread(target=run, name="scoring-progress",
                             daemon=True).start()
        except Exception:                                    # noqa: BLE001
            _PROGRESS_BUSY.release()
    return _progress["value"]


def scoring_progress(now: float | None = None) -> dict:
    """How far scoring every known wallet has got. Small tables, one pass.

    `with_trades` is the ceiling the quality engine can reach today: a wallet
    with no recorded trade has nothing to judge until its history is read,
    which is what `history` counts for Solana.
    """
    t = float(now or time.time())
    if _progress["value"] is not None and t - _progress["at"] < PROGRESS_TTL:
        return _progress["value"]
    has_trades = ("EXISTS (SELECT 1 FROM trades t "
                  "WHERE t.chain=w.chain AND t.wallet=w.address)")
    row = engine.one(
        "SELECT "
        "(SELECT COUNT(*) FROM wallets) AS wallets, "
        "(SELECT COUNT(*) FROM wallets WHERE chain='solana') AS solana, "
        f"(SELECT COUNT(*) FROM wallets w WHERE {has_trades}) AS with_trades, "
        f"(SELECT COUNT(*) FROM wallets w WHERE w.chain='solana' "
        f" AND {has_trades}) AS solana_with_trades, "
        "(SELECT COUNT(*) FROM wallets w JOIN wallet_verdicts v "
        " ON v.chain=w.chain AND v.wallet=w.address) AS assessed, "
        "(SELECT COUNT(*) FROM wallets w JOIN wallet_verdicts v "
        " ON v.chain=w.chain AND v.wallet=w.address "
        " WHERE w.chain='solana') AS solana_assessed, "
        "(SELECT COUNT(*) FROM wallets w JOIN wallet_backfills b "
        " ON b.chain=w.chain AND b.wallet=w.address "
        " WHERE w.chain='solana' AND b.state IN ('COMPLETE','PARTIAL')) "
        " AS solana_history_read, "
        "(SELECT COUNT(*) FROM wallets w JOIN wallet_backfills b "
        " ON b.chain=w.chain AND b.wallet=w.address "
        " WHERE w.chain='solana' AND b.state IN ('QUEUED','RUNNING')) "
        " AS solana_history_queued, "
        # THE OBSERVED SET -- what the Wallets page counts and the history
        # sweep reads. The registry also holds tens of thousands of
        # counterparties seen in passing; they are counted, not chased.
        "(SELECT COUNT(*) FROM wallets WHERE discovery_count > 0) AS observed, "
        f"(SELECT COUNT(*) FROM wallets w WHERE w.discovery_count > 0 "
        f" AND {has_trades}) AS observed_with_trades, "
        "(SELECT COUNT(*) FROM wallets w JOIN wallet_verdicts v "
        " ON v.chain=w.chain AND v.wallet=w.address "
        " WHERE w.discovery_count > 0) AS observed_assessed, "
        "(SELECT COUNT(*) FROM wallets WHERE chain='solana' "
        " AND discovery_count > 0) AS observed_solana, "
        "(SELECT COUNT(*) FROM wallets w LEFT JOIN wallet_backfills b "
        " ON b.chain=w.chain AND b.wallet=w.address "
        " WHERE w.chain='solana' AND w.discovery_count > 0 "
        " AND b.wallet IS NULL) AS observed_solana_never_read") or {}
    if not row:
        # A failed read is not a zero: say it could not be read.
        return {"state": "UNAVAILABLE", "why": "the counts could not be read"}
    by_evidence = {r["evidence_state"]: int(r["n"] or 0) for r in engine.query(
        "SELECT v.evidence_state AS evidence_state, COUNT(*) AS n "
        "FROM wallet_verdicts v JOIN wallets w "
        "ON w.chain=v.chain AND w.address=v.wallet "
        "GROUP BY v.evidence_state") or [] if r.get("evidence_state")}
    sol = int(row.get("solana") or 0)
    read = int(row.get("solana_history_read") or 0)
    queued = int(row.get("solana_history_queued") or 0)
    try:
        from services import wallet_backfill as _bf
        from providers import solana_history as _sh
        pages = _bf.solana_background_pages_per_hour()
        key = "dedicated" if _sh.dedicated() else "shared with the webhook"
    except Exception:                                        # noqa: BLE001
        pages, key = None, None
    # Every rung at or above the ranking gate, read from the ladder itself:
    # a hard-coded list here missed EXCEPTIONAL the day it was appended.
    from services import wallet_quality as _wq
    measured_plus = sum(by_evidence.get(k, 0) for k in
                        _wq.EVIDENCE_STATES[_wq.EVIDENCE_RANK[_wq.RANKING_GATE]:])
    value = {
        "wallets": int(row.get("wallets") or 0),
        "with_trades": int(row.get("with_trades") or 0),
        "assessed": int(row.get("assessed") or 0),
        "measured_plus": measured_plus,
        "by_evidence": by_evidence,
        "solana": {
            "wallets": sol,
            "with_trades": int(row.get("solana_with_trades") or 0),
            "assessed": int(row.get("solana_assessed") or 0),
            "history_read": read,
            "history_queued": queued,
            "history_never_read": max(0, sol - read - queued),
        },
        "observed": {
            "wallets": int(row.get("observed") or 0),
            "with_trades": int(row.get("observed_with_trades") or 0),
            "assessed": int(row.get("observed_assessed") or 0),
            "solana": int(row.get("observed_solana") or 0),
            "solana_never_read": int(row.get("observed_solana_never_read") or 0),
        },
        "history_pages_per_hour": pages,
        "history_key": key,
    }
    _progress.update(at=t, value=value)
    return value

