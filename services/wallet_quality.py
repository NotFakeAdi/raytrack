"""What a wallet's record is worth, in separate verdicts that each say why.

The ledger (`services/wallet_ledger.py`) turns trades into money and the
per-position record (`horizons`, `closed_positions`). This module reads that
record and decides nothing about money itself: it compares the ledger's own
figures against the documented constants below and returns VERDICTS, each
with the evidence it rests on and what is missing for the next one.

WHY SEVERAL VERDICTS AND NO SCORE. The reports this exists for:

  * a wallet with two trades and +800% sat above a wallet with forty-odd
    completed positions, positive expectancy and a dozen profitable tokens,
    because every list sorted on P&L or win rate alone;
  * a whale badge and a quality judgement were read as one claim ("big, so
    good"), and a dormant wallet was read as a bad one.

So wealth, trading quality, signal quality, activity and data confidence are
SEPARATE FIELDS, and nothing here folds them into one number: a 60 meaning
"rich, untested" and a 60 meaning "tested, small" are different wallets, and
one number cannot say which (`intel.md`, "a single axis is not a score").
Beside them (sections 23/25/29): CURRENT ACTIVITY as its own state word,
LIFETIME QUALITY apart from RECENT FORM ("PROVEN, recent form WEAK"), and a
FOLLOW verdict -- FOLLOW / WATCH / DO_NOT_FOLLOW / UNPROVEN -- that reads
the others and says why, the thin-data kind always "not yet".

THE RULES IT KEEPS:

  * Evidence gates come FIRST. `evidence_state` is a ladder of minimums --
    completed positions, distinct tokens, days of history, data confidence --
    and the upper rungs also require positive expectancy and low outlier
    dependence, so a tiny lucky sample cannot climb past a large good one.
  * Unknown is not zero. A figure the ledger could not produce (None) fails
    a gate that needs it; it is never read as 0 and never as a pass.
  * Characteristics never imply quality. WHALE, RICH, DORMANT and FRESHIE
    describe the wallet; `trader_quality` never reads them.
  * DORMANT WALLETS ARE NEVER DELETED OR RETIRED by anything here (section
    21). This module classifies; it writes nothing at all.
  * No provider call, ever. `assess` is pure over its inputs; the loaders
    (`context_for`, `contexts_for`) read the store and nothing else.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address
from data.repo import measured_sql, safe
from services import wallet_ledger as wl

DAY = 86400

# ------------------------------------------------------------ vocabulary --

# APPEND ONLY. `wallet_verdicts` and `wallet_classes` store `evidence_rank`
# as an index into this tuple, so a rung inserted in the middle would
# silently re-grade every stored row. EXCEPTIONAL is the owner's eighth
# stage and went on the end for exactly that reason.
EVIDENCE_STATES = ("NEW", "INSUFFICIENT", "EARLY_EVIDENCE", "MEASURED",
                   "CONSISTENT", "PROVEN", "NOTABLE", "EXCEPTIONAL")
TRADER_QUALITY = ("UNPROVEN", "PROMISING", "CONSISTENT", "PROVEN",
                  "EXCEPTIONAL")
CONCERNS = ("POOR", "INCONSISTENT", "DETERIORATING", "ONE_HIT",
            "OUTLIER_DEPENDENT", "LOW_CONFIDENCE", "HIGH_DRAWDOWN",
            "TOKEN_DEPENDENT", "SCALPER_FAST", "BOT_LIKE",
            "HIGH_FREQUENCY", "SMALL_APES", "OPEN_LOSSES", "EMPTY_WALLET")
#: SCALPER_FAST (owner, 2026-10-25): a median hold under SCALPER_HOLD_S over
#: at least SCALPER_MIN_CLOSED graded round trips -- a record nobody can
#: copy from a Telegram card. Named, never a bad record: the roster's veto
#: (`wallet_roster.veto`) keeps it off automatic promotion.
SCALPER_HOLD_S = 300
SCALPER_MIN_CLOSED = 8
#: BOT_LIKE (owner, 2026-11-04: "eliminate all wallets which have a bot
#: behaviour ... some are 5-7% gain buyers, and bot shows 80% winrate"):
#: half its winning round trips made under BOT_MEDIAN_WIN_PCT, over at
#: least BOT_MIN_GRADED graded positions with BOT_MIN_WINS wins. Small fixed
#: gains are how a trading bot grinds a high win rate, and no follower
#: copying from a card keeps +6%. A roster veto AND a removal of a member
#: (`wallet_roster.bot_behaviour`), with SCALPER_FAST.
BOT_MEDIAN_WIN_PCT = 15.0
BOT_MIN_GRADED = 10
BOT_MIN_WINS = 5

# THE GOOD-WALLET FILTERS (owner, 2026-11-12, after hand-checking a sample of
# Good wallets on GMGN: "manual testing results are pathetic"). Four
# concerns, each a roster veto that also takes a member OFF
# (`wallet_roster.RULE_CONCERNS`). Every one is judged only on what was
# read: a figure we could not read names no concern.
#
#: HIGH_FREQUENCY -- "wallets that are showing high number of transaction,
#: are looking like bot ... they don't trade unnatural amount of
#: transactions like 20-30 trades a day". Trades (buys + sells) per day it
#: traded, over the PACE_WINDOW_S ending at its OWN last trade, so a
#: dormant bot is still read on how it traded. Bot behaviour: it joins
#: `wallet_roster.BOT_CONCERNS`.
PACE_MAX_TRADES_PER_DAY = 20.0
PACE_MIN_ACTIVE_DAYS = 3
PACE_WINDOW_S = 90 * DAY
#: SMALL_APES -- "when they ape something, their ape size is big that is
#: atleast 1-3k$ worth buy if token is too early (below 500k mcap) if mcap
#: is bigger then 3-5k$ minimum ape size, and no upper limits". The APE is a
#: token's FIRST buy plus every buy inside APE_WINDOW_S of it (a router or
#: a nervous hand splits one decision); its cap is the ledger's own
#: `first_buy_market`. The floors are the LOW ends of the owner's ranges.
#: An ape whose cap is unknown is judged only where both floors agree
#: (under $1K fails, $3K or more passes). SMALL_APES when fewer than
#: APE_PASS_SHARE of its newest judged apes met their floor.
APE_EARLY_MCAP_USD = 500_000.0
APE_MIN_EARLY_USD = 1_000.0
APE_MIN_LATE_USD = 3_000.0
APE_WINDOW_S = 600
APE_MIN_ENTRIES = 5
APE_ENTRIES_MAX = 50
APE_PASS_SHARE = 50.0
#: OPEN_LOSSES -- "right now we only see realised profits/losses ... if they
#: are in big losses, such that it makes the realised profits
#: insignificant, then better we compare it with unrealised". The bags the
#: wallet STILL HOLDS (a complete balance read reconciles the ledger, so a
#: bag sent away is never counted), valued at a price under a day old:
#: their unrealised loss at OPEN_LOSS_SHARE_PCT or more of its realised
#: profit. A rug it never sold was invisible to every gate before this.
OPEN_LOSS_SHARE_PCT = 50.0
#: EMPTY_WALLET -- "wallets have showed big PNLs, but later on the wallet is
#: almost empty ... if there is no balance in the wallet, there is no
#: conviction attached". What it holds now (SOL, stables and every priced
#: token) under EMPTY_WALLET_USD -- the smallest ape the owner counts --
#: from a balance read at most CONVICTION_READ_MAX_AGE_S old.
EMPTY_WALLET_USD = 1_000.0
CONVICTION_READ_MAX_AGE_S = 2 * 86400

#: COLD 14D FORM (owner, 2026-10-25): at least COLD_MIN_GRADED graded
#: positions closed in the last 14 days, under COLD_WIN_PCT of them won, AND
#: realised over them below $0. A brake on what the bot says UNASKED about
#: the wallet (the home confluence card) and a warning line on its tracked
#: buy cards -- never a verdict, never a roster change. Decided by
#: `cold_form` only; an unmeasured window is unknown, never cold.
COLD_WINDOW = "14d"
COLD_MIN_GRADED = 6
COLD_WIN_PCT = 25.0


def cold_form(row: dict | None) -> dict:
    """The 14-day form from the ledger's `FORM_WINDOWS` row, copied.

    {"cold": True/False/None, "graded", "win_pct", "realised_usd"}: None
    when the window was not measured (refused, no trade) -- a wallet we
    could not see for 14 days is not cold, it is unknown."""
    out = {"cold": None, "graded": None, "win_pct": None, "realised_usd": None}
    if not row or row.get("state") != "measured":
        return out
    g = int(row.get("graded_positions") or 0)
    wr = row.get("position_win_rate")
    r = row.get("realised_positions_usd")
    out.update(graded=g, win_pct=wr, realised_usd=r)
    out["cold"] = bool(g >= COLD_MIN_GRADED and wr is not None
                       and wr < COLD_WIN_PCT and r is not None and r < 0)
    return out
CHARACTERISTICS = ("DORMANT", "FRESHIE", "WHALE", "RICH")
SIGNAL_QUALITY = ("UNPROVEN", "WEAK", "USEFUL", "STRONG", "HIGH_VALUE")
DATA_CONFIDENCE = ("INSUFFICIENT", "PARTIAL", "MEASURED", "VERIFIED")
#: Should anybody copy this wallet? DO_NOT_FOLLOW is a verdict as useful as
#: FOLLOW (the owner's words) -- and UNPROVEN is "nothing to judge yet",
#: which is NOT a do-not-follow: missing history is not negative performance.
FOLLOW_STATES = ("FOLLOW", "WATCH", "DO_NOT_FOLLOW", "UNPROVEN")
#: Why a follow verdict stands. `insufficient_evidence` is the thin-data
#: DO_NOT_FOLLOW and is always worded "not yet", never as a bad record.
FOLLOW_BASES = ("record", "bad_record", "not_a_trader",
                "insufficient_evidence", "no_record")
#: The current form, kept apart from the lifetime verdict, so "PROVEN with a
#: WEAK quarter" can be said rather than averaged into one middling word.
RECENT_FORM = ("STRONG", "GOOD", "FLAT", "WEAK", "QUIET", "UNKNOWN")
#: Current activity, its own axis: when it last traded, not how well.
ACTIVITY_STATES = ("ACTIVE", "RECENT", "QUIET", "DORMANT", "UNKNOWN")

EVIDENCE_RANK = {s: i for i, s in enumerate(EVIDENCE_STATES)}
QUALITY_RANK = {s: i for i, s in enumerate(TRADER_QUALITY)}
SIGNAL_RANK = {s: i for i, s in enumerate(SIGNAL_QUALITY)}
CONFIDENCE_RANK = {s: i for i, s in enumerate(DATA_CONFIDENCE)}
FOLLOW_RANK = {s: i for i, s in enumerate(FOLLOW_STATES)}

#: The rung a wallet must reach before a ranking may put it above wallets
#: that have not. Below it the sample is too small to outrank anybody.
RANKING_GATE = "MEASURED"

# ------------------------------------------------------------- constants --
#
# Every threshold, in one place, so raising one is a visible product
# decision rather than an edit buried in a rule. "positions" means GRADED
# completed positions (a round trip whose result is fully known); "tokens"
# means distinct tokens with a graded position; "days" is how long RayTrack
# has been able to see the wallet (the lifetime window's `days_covered`).

#: `token_share_max` is the best TOKEN's share of realised PnL (the ledger's
#: `best_token_share_pct`), the per-token twin of `outlier_max`: twenty
#: winning round trips in ONE token pass a per-position outlier test and are
#: still one bet. A wallet winning across many tokens must outrank one
#: winning repeatedly on one or two.
EVIDENCE_GATES: dict[str, dict] = {
    "EARLY_EVIDENCE": {"positions": 5, "tokens": 3},
    "MEASURED": {"positions": 15, "tokens": 5, "days": 30,
                 "confidence": "PARTIAL"},
    "CONSISTENT": {"positions": 25, "tokens": 8, "days": 60,
                   "confidence": "PARTIAL", "expectancy_positive": True,
                   "profit_factor": 1.3, "outlier_max": 50.0,
                   "token_share_max": 50.0},
    "PROVEN": {"positions": 40, "tokens": 12, "days": 90,
               "confidence": "MEASURED", "expectancy_positive": True,
               "profit_factor": 1.5, "outlier_max": 40.0,
               "token_share_max": 40.0},
    "NOTABLE": {"positions": 60, "tokens": 20, "days": 120,
                "confidence": "MEASURED", "expectancy_positive": True,
                "profit_factor": 2.0, "outlier_max": 25.0,
                "profitable_tokens_pct": 55.0, "token_share_max": 30.0},
    "EXCEPTIONAL": {"positions": 100, "tokens": 30, "days": 180,
                    "confidence": "MEASURED", "expectancy_positive": True,
                    "profit_factor": 2.5, "outlier_max": 20.0,
                    "profitable_tokens_pct": 60.0, "token_share_max": 25.0},
}

#: `profitable_tokens_pct` for CONSISTENT / PROVEN is 40 / 45 (it was 50 /
#: 55): the roster funnel measured production (owner, 2026-10-14: "only 2
#: wallets out of those 2k ... doesnt seem right") and the share of tokens
#: closed in profit was the gate a winning record fell at most -- of 71
#: wallets past the profit factor, 20 kept 50%+. A trader can lose on most
#: tokens and still win: the profit factor, the outlier and token-share caps
#: and the 90-day form still decide CONSISTENT. NOTABLE / EXCEPTIONAL are
#: unchanged. Moving this re-judges every stored verdict
#: (`data/wallet_verdicts.VERSION`).
QUALITY_GATES: dict[str, dict] = {
    "PROMISING": {"evidence": "EARLY_EVIDENCE", "expectancy_positive": True,
                  "profit_factor": 1.2, "form_not_negative": True},
    "CONSISTENT": {"evidence": "MEASURED", "expectancy_positive": True,
                   "profit_factor": 1.5, "profitable_tokens_pct": 40.0,
                   "outlier_max": 50.0, "token_share_max": 50.0,
                   "ex_top1_nonnegative": True, "form_positive": True},
    "PROVEN": {"evidence": "PROVEN", "expectancy_positive": True,
               "profit_factor": 1.8, "profitable_tokens_pct": 45.0,
               "outlier_max": 40.0, "token_share_max": 40.0,
               "ex_top1_nonnegative": True,
               "drawdown_max": 60.0, "form_positive": True},
    "EXCEPTIONAL": {"evidence": "NOTABLE", "expectancy_positive": True,
                    "profit_factor": 2.5, "profitable_tokens_pct": 60.0,
                    "outlier_max": 25.0, "token_share_max": 25.0,
                    "ex_top1_nonnegative": True,
                    "drawdown_max": 40.0, "form_positive": True},
}

#: The rungs every ladder walks, in order -- read from the gate tables so a
#: new rung cannot be added to one and forgotten in the loop.
EVIDENCE_RUNGS = tuple(EVIDENCE_GATES)
QUALITY_RUNGS = tuple(QUALITY_GATES)

#: 90-day form needs this many graded positions closed in the 90 days to be
#: a form at all. Fewer is QUIET -- no recent evidence -- never "bad".
FORM_MIN_POSITIONS = 3

#: A concern needs a sample before it is a finding. One losing trade is not
#: a POOR wallet; it is a wallet with one losing trade.
CONCERN_MIN_POSITIONS = 5
#: Best position's share of the realised total at or above which the
#: record leans on one trade.
OUTLIER_DEPENDENT_PCT = 50.0
#: Drawdown on the cumulative realised series, as a share of the capital
#: the graded positions put in.
HIGH_DRAWDOWN_PCT = 50.0
#: A run of consecutive losing positions this long is inconsistency even
#: inside an overall profit.
INCONSISTENT_LOSS_STREAK = 8
#: Best token's share of the realised total at or above which the record
#: leans on ONE token -- however many round trips it took in it.
TOKEN_DEPENDENT_PCT = 50.0

#: The concerns that cap trader quality at PROMISING: each says the result
#: rests on one trade or one token, which is exactly the record that looks
#: best on a P&L sort.
CAPPING_CONCERNS = ("ONE_HIT", "OUTLIER_DEPENDENT", "TOKEN_DEPENDENT")
#: The concerns that make a measured record a DO NOT FOLLOW -- the owner's
#: list: poor, inconsistent, deteriorating, one-hit. ONE_HIT counts here
#: only over CONCERN_MIN_POSITIONS graded positions; below that it is "not
#: yet" (one win is one hit, not a finding about a record).
DO_NOT_FOLLOW_CONCERNS = ("POOR", "INCONSISTENT", "DETERIORATING", "ONE_HIT")
#: The concerns that hold a good record at WATCH: real, named, and not a
#: reason to tell anybody to stay away.
WATCH_CONCERNS = ("OUTLIER_DEPENDENT", "TOKEN_DEPENDENT", "HIGH_DRAWDOWN")

#: Current activity: a trade inside ACTIVE_DAYS is ACTIVE, inside
#: RECENT_DAYS is RECENT. Older is QUIET, or DORMANT when the dormancy
#: characteristic (its OWN rhythm, `intel.dormancy`) says so.
ACTIVE_DAYS = 7
RECENT_DAYS = 30

#: The windows recent form is reported over, beside the lifetime verdict.
FORM_WINDOWS = ("7d", "30d", "90d", "180d", "1y")

#: Measured alert outcomes, one per watch event, before signal quality says
#: anything. Each rung's floor on events, positive-outcome rate (share of
#: events whose final measured move was up) and median move.
SIGNAL_MIN_EVENTS = 5
SIGNAL_GATES: dict[str, dict] = {
    "USEFUL": {"events": SIGNAL_MIN_EVENTS, "positive_rate": 40.0,
               "median_pct": 0.0},
    "STRONG": {"events": 10, "positive_rate": 55.0, "median_pct": 10.0},
    "HIGH_VALUE": {"events": 20, "positive_rate": 60.0, "median_pct": 25.0},
}

#: FORWARD-RETURN EVIDENCE (`services/forward_returns.py`): what the token
#: did in the 24h after each of the wallet's own buys, from stored snapshots.
#: The sample is EPISODES with a measured +24h return -- buys of one token
#: within an hour collapse to the first (one decision, one sample), and a
#: buy whose +24h had no snapshot in tolerance is not in it at all (unknown
#: is not a loss). Each rung's floor on that sample, on the share of those
#: episodes that were up at +24h, and on their median +24h return.
FORWARD_MIN_EPISODES = 10
FORWARD_GATES: dict[str, dict] = {
    "USEFUL": {"episodes": FORWARD_MIN_EPISODES, "hit_rate": 45.0,
               "median_pct": 0.0},
    "STRONG": {"episodes": 20, "hit_rate": 55.0, "median_pct": 10.0},
    "HIGH_VALUE": {"episodes": 40, "hit_rate": 60.0, "median_pct": 25.0},
}

#: Data confidence: the share of trades carrying a price, and the share of
#: completed positions whose result is fully known.
CONFIDENCE_MEASURED_SHARE = 0.7
CONFIDENCE_VERIFIED_SHARE = 0.9

# Labels the scanners attach that mean "this address is not a trader".
# The infrastructure set is wallet_discovery's, imported rather than
# re-listed; the automation words are the ones its exclusion codes name.
_AUTOMATION_LABELS = {"bot", "mev", "arbitrage", "arb", "machine"}


def _now() -> int:
    return int(time.time())


def _fmt_usd(v: float | None) -> str:
    if v is None:
        return "unknown"
    sign = "+" if v > 0 else "-" if v < 0 else ""
    a = abs(v)
    if a >= 1_000_000:
        return f"{sign}${a / 1_000_000:.1f}M"
    if a >= 1_000:
        return f"{sign}${a / 1_000:.1f}K"
    return f"{sign}${a:,.0f}"


# ------------------------------------------------------- data confidence --

def data_confidence(book: dict, life: dict, coverage: dict) -> dict:
    """How far the ledger's own record can be trusted, from how it was read.

    `coverage`: coverage_mode (tracked / backfilled / alerted_buys_only),
    history_complete, truncated. A tracked wallet sees every sell but not
    what came before tracking; a backfill that reached the wallet's first
    transaction sees all of it; an alerted-buys-only wallet's sells are
    invisible, so its completed positions are whatever few happened to be
    seen and its record is PARTIAL at best.
    """
    t = book.get("totals") or {}
    trades = t.get("trades") or 0
    priced = t.get("priced_trades") or 0
    closed = life.get("closed_positions") or 0
    graded = life.get("graded_positions") or 0
    mode = coverage.get("coverage_mode")
    why: list = []
    if book.get("truncated") or coverage.get("truncated"):
        return {"state": "INSUFFICIENT", "why": [
            f"more than {wl.MAX_TRADES:,} trades are recorded and only the "
            f"oldest were read, so no period ending now can be measured"]}
    if not trades:
        return {"state": "INSUFFICIENT",
                "why": ["no recorded trade for this wallet"]}
    if not closed:
        return {"state": "INSUFFICIENT",
                "why": [f"{trades} recorded trades and no completed position "
                        f"yet, so there is no result to measure"]}
    priced_share = priced / trades
    graded_share = graded / closed
    why.append(f"{priced} of {trades} trades carry a price "
               f"({priced_share * 100:.0f}%)")
    why.append(f"{graded} of {closed} completed positions have a fully known "
               f"result ({graded_share * 100:.0f}%)")
    if mode == "alerted_buys_only":
        why.append("RayTrack sees only this wallet's alerted buys, never its "
                   "sells, so its record is what happened to be seen")
        return {"state": "PARTIAL", "why": why}
    if (priced_share < CONFIDENCE_MEASURED_SHARE
            or graded_share < CONFIDENCE_MEASURED_SHARE):
        why.append(f"under {CONFIDENCE_MEASURED_SHARE * 100:.0f}% on one of "
                   f"those, so the record is partial")
        return {"state": "PARTIAL", "why": why}
    if (coverage.get("history_complete")
            and priced_share >= CONFIDENCE_VERIFIED_SHARE
            and graded_share >= CONFIDENCE_VERIFIED_SHARE):
        why.append("the history backfill read this wallet's whole history")
        return {"state": "VERIFIED", "why": why}
    why.append("every sell in the covered period is visible"
               if mode in ("tracked", "backfilled") else
               "coverage mode not recorded")
    if not coverage.get("history_complete"):
        why.append("history before RayTrack's view of it is not read, so it "
                   "is MEASURED, not VERIFIED")
    return {"state": "MEASURED", "why": why}


# --------------------------------------------------------------- gates --

def _pf_ok(life: dict, need: float) -> bool:
    """Profit factor at or above `need` -- or undefined because there is no
    losing position at all among graded ones, which is the strongest case
    rather than a missing one. None with nothing graded fails."""
    pf = life.get("profit_factor")
    if pf is not None:
        return pf >= need
    return bool(life.get("graded_positions")) and not life.get(
        "losing_positions")


def _check(req: dict, life: dict, conf: str, form: str,
           evidence: str | None = None) -> list:
    """The unmet requirements of one rung, as sentences. Empty means met."""
    miss: list = []
    g = life.get("graded_positions") or 0
    tok = life.get("graded_tokens") or 0
    days = life.get("days_covered")
    if "evidence" in req and EVIDENCE_RANK.get(evidence or "NEW", 0) < \
            EVIDENCE_RANK[req["evidence"]]:
        miss.append(f"evidence {req['evidence']} (have {evidence})")
    if "positions" in req and g < req["positions"]:
        miss.append(f"{req['positions']} graded completed positions (have {g})")
    if "tokens" in req and tok < req["tokens"]:
        miss.append(f"{req['tokens']} distinct tokens with a graded position "
                    f"(have {tok})")
    if "days" in req and (days is None or days < req["days"]):
        miss.append(f"{req['days']} days of visible history (have "
                    f"{'unknown' if days is None else f'{days:.0f}'})")
    if "confidence" in req and CONFIDENCE_RANK[conf] < \
            CONFIDENCE_RANK[req["confidence"]]:
        miss.append(f"data confidence {req['confidence']} (have {conf})")
    if req.get("expectancy_positive"):
        e = life.get("expectancy_usd")
        if e is None or e <= 0:
            miss.append(f"positive expectancy (have {_fmt_usd(e)}/position)")
    if "profit_factor" in req and not _pf_ok(life, req["profit_factor"]):
        pf = life.get("profit_factor")
        miss.append(f"profit factor {req['profit_factor']} (have "
                    f"{'undefined' if pf is None else pf})")
    if "outlier_max" in req:
        o = life.get("outlier_share_pct")
        if o is None or o >= req["outlier_max"]:
            miss.append(f"best position under {req['outlier_max']:.0f}% of "
                        f"realised PnL (have "
                        f"{'not measurable' if o is None else f'{o:.0f}%'})")
    if "profitable_tokens_pct" in req:
        p = life.get("profitable_tokens_pct")
        if p is None or p < req["profitable_tokens_pct"]:
            miss.append(f"profitable on {req['profitable_tokens_pct']:.0f}% of "
                        f"tokens (have {'unknown' if p is None else f'{p:.0f}%'})")
    # Only when the ledger computes the figure at all: a book from before
    # `best_token_share_pct` existed cannot fail on a number it never had.
    # Present and None is "not measurable" and fails, like `outlier_max`.
    if "token_share_max" in req and "best_token_share_pct" in life:
        s = life.get("best_token_share_pct")
        if s is None or s >= req["token_share_max"]:
            miss.append(f"best token under {req['token_share_max']:.0f}% of "
                        f"realised PnL (have "
                        f"{'not measurable' if s is None else f'{s:.0f}%'})")
    # THE ANTI-LOTTERY GATE (owner, 2026-10-25: "9 rugs and 1 lucky 50x can
    # still pass total PnL gates"): a positive realised total AND realised
    # without its single best token at least $0. Only when the ledger
    # computes the figure, like `token_share_max`.
    if req.get("ex_top1_nonnegative") and "realised_ex_top1_usd" in life:
        r = life.get("realised_positions_usd")
        x = life.get("realised_ex_top1_usd")
        if r is None or r <= 0:
            miss.append(f"positive realised PnL (have {_fmt_usd(r)})")
        elif x is None or x < 0:
            miss.append("realised PnL without its best token at least $0 "
                        f"(have {'one token only' if x is None else _fmt_usd(x)})")
    if "drawdown_max" in req:
        d = life.get("max_drawdown_pct_of_capital")
        if d is None or d > req["drawdown_max"]:
            miss.append(f"drawdown at most {req['drawdown_max']:.0f}% of "
                        f"capital (have {'unknown' if d is None else f'{d:.0f}%'})")
    if req.get("form_positive") and form != "POSITIVE":
        miss.append(f"positive 90-day form (have {form})")
    if req.get("form_not_negative") and form == "NEGATIVE":
        miss.append("90-day form not negative (it is NEGATIVE)")
    return miss


def evidence_state(life: dict, conf: str, *, refused: str | None = None,
                   gates: dict | None = None) -> dict:
    """How much the record can bear, as a ladder of minimums.

    NEW is "nothing completed to judge"; INSUFFICIENT is "something, but under
    the first rung". Every rung above lists what it needs, and `why_not` is
    the next rung's unmet list -- so the page can say exactly what a wallet
    is missing rather than that it is "low".

    `gates` is a COPY of `EVIDENCE_GATES` with some thresholds moved, for the
    roster funnel's counterfactuals only (`services/roster_funnel.py`: "who
    WOULD pass at 25 positions"), so a what-if walks this very ladder and
    cannot drift from it. Every real verdict passes nothing.
    """
    table = gates if gates is not None else EVIDENCE_GATES
    if refused:
        return {"state": "INSUFFICIENT", "why": [refused],
                "why_not": [refused], "next": "EARLY_EVIDENCE"}
    if not life.get("closed_positions"):
        return {"state": "NEW",
                "why": ["no completed position recorded yet"],
                "why_not": _check(table["EARLY_EVIDENCE"], life, conf,
                                  "QUIET"),
                "next": "EARLY_EVIDENCE"}
    state = "INSUFFICIENT"
    why = [f"{life.get('graded_positions') or 0} graded of "
           f"{life.get('closed_positions')} completed positions"]
    nxt, why_not = None, []
    for rung in (tuple(table) if gates is not None else EVIDENCE_RUNGS):
        miss = _check(table[rung], life, conf, "QUIET")
        if miss:
            nxt, why_not = rung, miss
            break
        state = rung
    return {"state": state, "why": why, "why_not": why_not, "next": nxt}


def form_90d(hz: dict) -> dict:
    """The 90-day form: POSITIVE / NEGATIVE / FLAT / QUIET / UNKNOWN.

    Primary for trader quality, because a wallet is followed for what it is
    doing now. A 90D the ledger refuses (seen for fewer days, truncated) is
    UNKNOWN -- never read from a shorter window.
    """
    return _form(hz.get("90d") or {}, "90 days", "no 90-day figure",
                 _has_record(hz))


#: How each window's span reads in a sentence.
_SPAN_WORDS = {"7d": "7 days", "30d": "30 days", "90d": "90 days",
               "180d": "180 days", "1y": "a year"}


def _has_record(hz: dict) -> bool:
    """Whether the wallet has any recorded trade at all. Only then is an
    empty window SILENCE (QUIET); with no trade anywhere it is unknown."""
    return (hz.get("all") or {}).get("state") not in (None, "not_measured")


def _form(h: dict, span: str, missing: str, has_record: bool = False) -> dict:
    """One window's form: POSITIVE / NEGATIVE / FLAT / QUIET / UNKNOWN. The
    ONE rule, so the 90-day form and the per-window forms beside the
    lifetime verdict cannot disagree about the same window.

    A window with no recorded trade (`not_measured`) in a wallet that HAS a
    record is QUIET -- no recent evidence, which is what QUIET means below
    FORM_MIN_POSITIONS too. It used to read UNKNOWN, which put a wallet
    silent for two years beside one RayTrack cannot see. A REFUSED window
    (seen for fewer days than it spans, truncated) stays UNKNOWN: it is
    never answered from a shorter one."""
    if h.get("state") == "not_measured" and has_record:
        return {"state": "QUIET",
                "why": f"no recorded trade in {span} — no recent form, "
                       f"which is not a bad one", "graded_positions": 0}
    if h.get("state") != "measured":
        return {"state": "UNKNOWN", "why": h.get("why") or missing}
    g = h.get("graded_positions") or 0
    if g < FORM_MIN_POSITIONS:
        return {"state": "QUIET",
                "why": f"{g} graded positions closed in {span} — fewer than "
                       f"{FORM_MIN_POSITIONS}, so there is no recent form",
                "graded_positions": g}
    r = h.get("realised_positions_usd")
    e = h.get("expectancy_usd")
    if r is not None and r > 0 and e is not None and e > 0:
        st = "POSITIVE"
    elif r is not None and r < 0:
        st = "NEGATIVE"
    else:
        st = "FLAT"
    return {"state": st,
            "why": f"{g} positions closed in {span}, realised "
                   f"{_fmt_usd(r)}, expectancy {_fmt_usd(e)}/position",
            "realised_usd": r, "expectancy_usd": e, "graded_positions": g}


def _form_word(form: dict, life_e) -> str:
    """POSITIVE splits into STRONG (at or above the wallet's own lifetime
    expectancy) and GOOD (profitable, below its own standard); NEGATIVE is
    WEAK. QUIET and UNKNOWN stay what they are: no recent evidence is not
    weak form (missing history is not negative performance)."""
    st = form.get("state")
    if st == "POSITIVE":
        e = form.get("expectancy_usd")
        return ("STRONG" if (e is not None and life_e is not None
                             and e >= life_e) else "GOOD")
    if st == "NEGATIVE":
        return "WEAK"
    return st if st in RECENT_FORM else "UNKNOWN"


def recent_form(hz: dict, life: dict, form: dict | None = None) -> dict:
    """CURRENT FORM, separate from the lifetime verdict.

    The headline is the 90-day window (the one `trader_quality` is gated
    on), worded STRONG / GOOD / FLAT / WEAK / QUIET / UNKNOWN; every other
    window (7D, 30D, 180D, 1Y) is reported beside it by the same rule and
    never substituted for it -- a refused window is UNKNOWN, not read from a
    shorter one.
    """
    life_e = life.get("expectancy_usd")
    form = form or form_90d(hz)
    seen = _has_record(hz)
    windows: dict = {}
    for w in FORM_WINDOWS:
        f = (form if w == "90d" else
             _form(hz.get(w) or {}, _SPAN_WORDS[w], f"no {w.upper()} figure",
                   seen))
        windows[w] = {"state": _form_word(f, life_e), "why": f.get("why"),
                      "realised_usd": f.get("realised_usd"),
                      "graded_positions": f.get("graded_positions")}
    state = windows["90d"]["state"]
    why = [form.get("why") or "no 90-day figure"]
    if state == "STRONG":
        why.append(f"at or above its own lifetime expectancy "
                   f"({_fmt_usd(life_e)}/position)")
    elif state == "GOOD":
        why.append(f"profitable, below its own lifetime expectancy "
                   f"({_fmt_usd(life_e)}/position)")
    return {"state": state, "basis": "90d", "why": why, "windows": windows}


def concerns(life: dict, hz: dict, conf: str, form: str) -> list:
    """Multi-label: every concern the record supports, each with its number.

    A concern needs CONCERN_MIN_POSITIONS graded positions except ONE_HIT,
    which is precisely the small-sample case: one profitable position IS a
    one-hit record, and saying so is the point.
    """
    out: list = []
    g = life.get("graded_positions") or 0
    total = life.get("realised_positions_usd")
    e = life.get("expectancy_usd")

    def add(code, why):
        out.append({"code": code, "why": why})

    if g >= CONCERN_MIN_POSITIONS and e is not None and e <= 0:
        add("POOR", f"expectancy {_fmt_usd(e)}/position over {g} graded "
                    f"positions"
                    + (f" despite a {life['position_win_rate']:.0f}% position "
                       f"win rate" if (life.get("position_win_rate") or 0) >= 50
                       else ""))
    if total is not None and total > 0:
        if g == 1:
            add("ONE_HIT", "the whole realised profit is one completed position")
        elif life.get("pnl_excl_best_usd") is not None \
                and life["pnl_excl_best_usd"] <= 0:
            add("ONE_HIT", f"without its best position the record is "
                           f"{_fmt_usd(life['pnl_excl_best_usd'])}")
    o = life.get("outlier_share_pct")
    if g >= 2 and o is not None and o >= OUTLIER_DEPENDENT_PCT:
        add("OUTLIER_DEPENDENT", f"best position is {o:.0f}% of realised PnL")
    elif g > 3 and life.get("pnl_excl_top3_usd") is not None \
            and total is not None and total > 0 \
            and life["pnl_excl_top3_usd"] <= 0:
        add("OUTLIER_DEPENDENT",
            f"without its three best positions the record is "
            f"{_fmt_usd(life['pnl_excl_top3_usd'])}")
    # The per-TOKEN twin of the outlier test. Read from the ledger's own
    # figure; a book that does not carry it (None or absent) is unknown, and
    # unknown names no concern.
    ts = life.get("best_token_share_pct")
    if g >= CONCERN_MIN_POSITIONS and ts is not None \
            and ts >= TOKEN_DEPENDENT_PCT:
        bt = life.get("best_token") or {}
        tok = life.get("graded_tokens")
        add("TOKEN_DEPENDENT",
            f"one token carries {ts:.0f}% of realised PnL"
            + (f" ({_fmt_usd(bt.get('usd'))})" if bt.get("usd") is not None
               else "")
            + (f" across {tok} tokens" if tok else ""))
    if e is not None and e > 0 and total is not None and total > 0 \
            and form == "NEGATIVE":
        h = hz.get("90d") or {}
        add("DETERIORATING", f"lifetime expectancy {_fmt_usd(e)}/position, "
                             f"but the last 90 days realised "
                             f"{_fmt_usd(h.get('realised_positions_usd'))}")
    else:
        signs = []
        for w in ("30d", "90d", "180d", "1y"):
            h = hz.get(w) or {}
            r = h.get("realised_positions_usd")
            if h.get("state") == "measured" and r is not None and \
                    (h.get("graded_positions") or 0) >= FORM_MIN_POSITIONS:
                signs.append((w, r))
        pos = [w for w, r in signs if r > 0]
        neg = [w for w, r in signs if r < 0]
        streak = life.get("longest_loss_streak") or 0
        if pos and neg:
            add("INCONSISTENT", f"profitable over {', '.join(pos)} and losing "
                                f"over {', '.join(neg)}")
        elif g >= CONCERN_MIN_POSITIONS and streak >= INCONSISTENT_LOSS_STREAK:
            add("INCONSISTENT", f"{streak} losing positions in a row")
    if conf in ("INSUFFICIENT", "PARTIAL"):
        add("LOW_CONFIDENCE", f"data confidence is {conf}")
    hold = life.get("median_hold_seconds")
    if g >= SCALPER_MIN_CLOSED and hold is not None and hold < SCALPER_HOLD_S:
        add("SCALPER_FAST", f"median hold {hold:.0f}s over {g} closed trades "
                            f"-- under {SCALPER_HOLD_S // 60} minutes, too fast "
                            f"to copy from an alert")
    mw = life.get("median_win_pct")
    wins = life.get("winning_positions") or 0
    if g >= BOT_MIN_GRADED and wins >= BOT_MIN_WINS and mw is not None \
            and mw < BOT_MEDIAN_WIN_PCT:
        wr = life.get("position_win_rate")
        add("BOT_LIKE", f"median winning trade +{mw:.1f}%"
                        + (f" at a {wr:.0f}% win rate" if wr is not None
                           else "")
                        + f" over {g} closed trades -- small fixed gains, "
                          f"how a trading bot works")
    d = life.get("max_drawdown_pct_of_capital")
    if g >= CONCERN_MIN_POSITIONS and d is not None and d >= HIGH_DRAWDOWN_PCT:
        add("HIGH_DRAWDOWN", f"realised drawdown reached {d:.0f}% of the "
                             f"capital its graded positions put in "
                             f"({_fmt_usd(-(life.get('max_drawdown_usd') or 0))})")
    return out


# ------------------------------------------------ the good-wallet filters --

def trade_pace(book: dict) -> dict | None:
    """Trades per day it traded, over the PACE_WINDOW_S that ends at its own
    last trade. None with no dated trade. Pure, from the book's trades."""
    ts = [int(t["ts"]) for t in (book.get("trades") or [])
          if t.get("ts") and t.get("side") in ("buy", "sell")]
    if not ts:
        return None
    since = max(ts) - PACE_WINDOW_S
    days: dict = {}
    for x in ts:
        if x >= since:
            days[x // DAY] = days.get(x // DAY, 0) + 1
    n = sum(days.values())
    return {"trades": n, "active_days": len(days),
            "per_day": n / len(days), "busiest_day": max(days.values())}


def ape_floor(mcap) -> float | None:
    """The owner's minimum ape at an entry cap; None when the cap is
    unknown (`apes` then judges only where both floors agree)."""
    if mcap is None:
        return None
    return (APE_MIN_EARLY_USD if float(mcap) < APE_EARLY_MCAP_USD
            else APE_MIN_LATE_USD)


def apes(book: dict) -> list:
    """Each token's FIRST ape, newest first: its first buy plus every buy
    inside APE_WINDOW_S of it, summed -- {token, ts, usd, mcap, floor,
    meets}. An ape with an unpriced buy in it has no size (left out: an
    unknown size is not a small one). `meets` is None where the cap is
    unknown and the size sits between the two floors."""
    firsts: dict = {}
    for t in book.get("trades") or []:              # oldest first (`load`)
        if t.get("side") != "buy" or not t.get("ts"):
            continue
        tok = t.get("token")
        f = firsts.get(tok)
        if f is None:
            f = firsts[tok] = {"token": tok, "ts": int(t["ts"]), "usd": 0.0,
                               "unpriced": False}
        elif int(t["ts"]) - f["ts"] > APE_WINDOW_S:
            continue
        if t.get("usd") is None:
            f["unpriced"] = True
        else:
            f["usd"] += float(t["usd"])
    books = book.get("books") or {}
    out = []
    for f in firsts.values():
        if f["unpriced"] or f["usd"] <= 0:
            continue
        mcap = ((books.get(f["token"]) or {}).get("first_buy_market")
                or {}).get("mcap_usd")
        floor = ape_floor(mcap)
        if floor is not None:
            meets = f["usd"] >= floor
        elif f["usd"] >= APE_MIN_LATE_USD:
            meets = True
        elif f["usd"] < APE_MIN_EARLY_USD:
            meets = False
        else:
            meets = None
        out.append({"token": f["token"], "ts": f["ts"], "usd": f["usd"],
                    "mcap": mcap, "floor": floor, "meets": meets})
    out.sort(key=lambda a: -a["ts"])
    return out


def open_losses(book: dict) -> dict | None:
    """The bags it STILL HOLDS against its realised profit, or None when that
    cannot be said: no complete balance read reconciled the book (a bag the
    wallet sent away would read as a loss it never took), or no realised
    profit to compare with. Unrealised is the ledger's, over bags with a
    price under a day old; a held bag without one is counted, not valued."""
    tot = book.get("totals") or {}
    realised = tot.get("realised_usd")
    if not tot.get("holdings_reconciled") or realised is None \
            or realised <= 0:
        return None
    held = [b for b in (book.get("books") or {}).values()
            if b.get("open") and b.get("held_state") != "not_held"]
    valued = [b for b in held if b.get("unrealised_usd") is not None]
    unreal = sum(float(b["unrealised_usd"]) for b in valued)
    return {"realised_usd": float(realised), "unrealised_usd": unreal,
            "held_bags": len(held), "valued_bags": len(valued),
            "share_pct": (100.0 * -unreal / float(realised)) if unreal < 0
            else 0.0}


def wallet_balance(ctx: dict, now: int) -> dict | None:
    """What the wallet holds now, from the stored balance read in the
    context (`portfolio`, `wallet_terminal._portfolio_from`'s shape): None
    when there is none, it is older than CONVICTION_READ_MAX_AGE_S, or it
    priced nothing. `kind` is exact, or floor when some holdings have no
    price on any index the read asked."""
    port = ctx.get("portfolio") or {}
    age = port.get("age")
    if age is None or age > CONVICTION_READ_MAX_AGE_S:
        return None
    if port.get("usd_total") is not None:
        usd, kind = float(port["usd_total"]), "exact"
    elif port.get("floor_usd") is not None:
        usd, kind = float(port["floor_usd"]), "floor"
    else:
        return None
    return {"usd": usd, "kind": kind, "age": int(age),
            "unpriced": int(port.get("unpriced_count") or 0)}


def filter_concerns(book: dict, ctx: dict | None = None, *,
                    now: int | None = None) -> list:
    """The owner's four Good-wallet filters (2026-11-12) as concerns, each
    with its numbers: HIGH_FREQUENCY, SMALL_APES, OPEN_LOSSES,
    EMPTY_WALLET. Pure over the book and the stored balance read."""
    ctx = ctx or {}
    t = int(now or _now())
    out: list = []
    pace = trade_pace(book)
    if pace and pace["active_days"] >= PACE_MIN_ACTIVE_DAYS \
            and pace["per_day"] > PACE_MAX_TRADES_PER_DAY:
        out.append({"code": "HIGH_FREQUENCY", "why": (
            f"{pace['per_day']:.0f} trades a day on the {pace['active_days']} "
            f"days it traded (busiest {pace['busiest_day']}) -- more than "
            f"{PACE_MAX_TRADES_PER_DAY:.0f} a day is how a bot trades")})
    judged = [a for a in apes(book) if a["meets"] is not None][
        :APE_ENTRIES_MAX]
    if len(judged) >= APE_MIN_ENTRIES:
        met = sum(1 for a in judged if a["meets"])
        if 100.0 * met / len(judged) < APE_PASS_SHARE:
            sizes = sorted(a["usd"] for a in judged)
            out.append({"code": "SMALL_APES", "why": (
                f"only {met} of its last {len(judged)} apes met the size "
                f"floor ({_fmt_usd(APE_MIN_EARLY_USD)} under a "
                f"{_fmt_usd(APE_EARLY_MCAP_USD)} cap, "
                f"{_fmt_usd(APE_MIN_LATE_USD)} above); median ape "
                f"{_fmt_usd(sizes[len(sizes) // 2])}")})
    ol = open_losses(book)
    if ol and ol["share_pct"] >= OPEN_LOSS_SHARE_PCT:
        rest = ol["held_bags"] - ol["valued_bags"]
        out.append({"code": "OPEN_LOSSES", "why": (
            f"bags it still holds are down "
            f"{_fmt_usd(ol['unrealised_usd'])} against "
            f"{_fmt_usd(ol['realised_usd'])} realised -- "
            f"{ol['share_pct']:.0f}% of its realised profit"
            + (f"; {rest} more held bag{'s' if rest != 1 else ''} with no "
               f"price" if rest else ""))})
    bal = wallet_balance(ctx, t)
    if bal and bal["usd"] < EMPTY_WALLET_USD:
        hours = max(1, round(bal["age"] / 3600))
        out.append({"code": "EMPTY_WALLET", "why": (
            f"holds {_fmt_usd(bal['usd'])} now"
            + (" that any index can price" if bal["kind"] == "floor" else "")
            + f" (read {hours}h ago) -- under "
              f"{_fmt_usd(EMPTY_WALLET_USD)}, no conviction left in it")})
    return out


def trader_quality(life: dict, evidence: str, conf: str, form: str,
                   flags: list, *, lifetime: bool = False,
                   gates: dict | None = None) -> dict:
    """UNPROVEN / PROMISING / CONSISTENT / PROVEN / EXCEPTIONAL.

    90-day form is primary (CONSISTENT and above need it POSITIVE), lifetime
    is context (expectancy, profit factor, profitable-token share, outlier
    dependence, drawdown). One-hit, outlier- and token-dependent records are
    capped at PROMISING EXPLICITLY, with the reason: a single trade (or a
    single token) carrying the whole result is exactly the record that looks
    best on a P&L sort.

    `lifetime=True` is the LIFETIME QUALITY: the same ladder with the form
    requirements taken out, so a wallet proven over years that had a bad
    quarter reads "PROVEN, recent form WEAK" instead of being pushed down to
    PROMISING and losing the fact that it was ever proven. The alert cards
    are named from the form-primary verdict (`audit/render.py`), never this.

    `gates`: a COPY of `QUALITY_GATES` for the roster funnel's
    counterfactuals only (see `evidence_state`); real verdicts pass nothing.
    """
    if conf == "INSUFFICIENT":
        return {"state": "UNPROVEN", "why": ["data confidence is INSUFFICIENT"],
                "why_not": ["a measurable record"], "next": "PROMISING"}
    table = gates if gates is not None else QUALITY_GATES
    state, nxt, why_not = "UNPROVEN", None, []
    for rung in (tuple(table) if gates is not None else QUALITY_RUNGS):
        req = table[rung]
        if lifetime:
            req = {k: v for k, v in req.items() if not k.startswith("form_")}
        miss = _check(req, life, conf, form, evidence)
        if miss:
            nxt, why_not = rung, miss
            break
        state = rung
    why: list = (["lifetime record (recent form is judged separately)",
                  f"evidence {evidence}"] if lifetime else
                 [f"90-day form {form}", f"evidence {evidence}"])
    capped = [c["code"] for c in flags if c["code"] in CAPPING_CONCERNS]
    if capped and QUALITY_RANK[state] > QUALITY_RANK["PROMISING"]:
        state = "PROMISING"
        nxt = "CONSISTENT"
        why_not = [f"no {c} concern" for c in capped] + why_not
        why.append(f"capped at PROMISING: {', '.join(capped)}")
    elif capped and state == "PROMISING":
        why.append(f"held at PROMISING by {', '.join(capped)}")
        why_not = [f"no {c} concern" for c in capped] + why_not
    return {"state": state, "why": why, "why_not": why_not, "next": nxt}


# --------------------------------------------------------- follow verdict --

def _form_pair(lifetime: str | None, recent: str | None) -> str | None:
    """'lifetime PROVEN · recent form WEAK' -- the two kept apart, in one
    line, because either alone misleads."""
    bits = []
    if lifetime:
        bits.append(f"lifetime {lifetime}")
    if recent:
        bits.append(f"recent form {recent}")
    return " · ".join(bits) or None


def follow_verdict(*, quality: str, lifetime: str | None, recent: str | None,
                   evidence: str, confidence: str, flags: list, infra: dict,
                   graded: int, closed: int,
                   evidence_missing: list | None = None) -> dict:
    """FOLLOW / WATCH / DO_NOT_FOLLOW / UNPROVEN, with its basis and why.

    The owner: identify poor, inconsistent, one-hit, deteriorating,
    low-confidence, infrastructure and non-trader wallets -- "DO NOT FOLLOW
    is as useful as FOLLOW". Pure: it reads verdicts `assess` already made
    and decides nothing about money.

    In order, first match wins:
      1. not_a_trader -- infrastructure (exchange, router, bridge, bot ...)
         or a wallet that moves tokens and never trades. DO_NOT_FOLLOW.
      2. bad_record -- POOR, INCONSISTENT, DETERIORATING, or ONE_HIT over a
         real sample. DO_NOT_FOLLOW, naming each with its number.
      3. nothing completed to judge -- UNPROVEN. Not a do-not-follow: a
         wallet with no round trip yet has no record, good or bad.
      4. insufficient_evidence -- one hit in a tiny sample, or data
         confidence too low to trust the record. DO_NOT_FOLLOW, worded
         "not yet" and never as a bad record (missing history is not
         negative performance). A CONSISTENT-or-better record on partial
         data is WATCH instead: the record is good, the data is thin.
      5. below the first evidence rung with clean data -- UNPROVEN.
      6. trader quality CONSISTENT or better with nothing holding it --
         FOLLOW. Outlier/token dependence or a high drawdown hold it at
         WATCH, said.
      7. everything else with a record -- WATCH.
    Dormancy is never a reason here: a proven wallet waking up is the thing
    this product exists to catch.
    """
    codes = {c["code"]: c.get("why") for c in flags or []}
    pair = _form_pair(lifetime, recent)

    def out(state, basis, why):
        return {"state": state, "basis": basis,
                "why": [w for w in why if w]}

    if (infra or {}).get("excluded_from_rankings"):
        return out("DO_NOT_FOLLOW", "not_a_trader",
                   [f"not a trader: {infra.get('why') or 'infrastructure'}"])
    bad = [c for c in DO_NOT_FOLLOW_CONCERNS if c in codes
           and (c != "ONE_HIT" or graded >= CONCERN_MIN_POSITIONS)]
    if bad:
        return out("DO_NOT_FOLLOW", "bad_record",
                   [f"{c.replace('_', ' ').lower()}: {codes[c]}" for c in bad]
                   + [pair])
    if not closed:
        return out("UNPROVEN", "no_record",
                   ["nothing completed to judge yet — not a verdict"])
    if "ONE_HIT" in codes:
        return out("DO_NOT_FOLLOW", "insufficient_evidence",
                   [f"not yet: {graded} graded position"
                    f"{'' if graded == 1 else 's'}, and the profit is one hit "
                    f"— too few to call a record, good or bad"])
    good = QUALITY_RANK.get(quality, 0) >= QUALITY_RANK["CONSISTENT"]
    if "LOW_CONFIDENCE" in codes:
        if good:
            return out("WATCH", "record",
                       [f"trader quality {quality} on {confidence} data — "
                        f"confirm on a fuller record before following", pair])
        return out("DO_NOT_FOLLOW", "insufficient_evidence",
                   [f"not yet: data confidence {confidence} — too thin to "
                    f"trust the record, which is not the same as a bad one"])
    if EVIDENCE_RANK.get(evidence, 0) < EVIDENCE_RANK["EARLY_EVIDENCE"]:
        need = (evidence_missing or [None])[0]
        return out("UNPROVEN", "no_record",
                   [f"not judged yet: {graded} graded position"
                    f"{'' if graded == 1 else 's'}, under the first evidence "
                    f"rung" + (f" (needs {need})" if need else "")])
    hold = [c for c in WATCH_CONCERNS if c in codes]
    held = [f"{c.replace('_', ' ').lower()}: {codes[c]}" for c in hold]
    if good and not hold:
        return out("FOLLOW", "record",
                   [f"trader quality {quality}, evidence {evidence}", pair])
    if good:
        return out("WATCH", "record",
                   [f"trader quality {quality}, held at WATCH by "
                    f"{', '.join(c.replace('_', ' ').lower() for c in hold)}",
                    *held, pair])
    return out("WATCH", "record",
               [f"trader quality {quality} — CONSISTENT or better is the line "
                f"for FOLLOW", *held, pair])


def activity_state(last_ts: int | None, now: int, dormant: bool) -> dict:
    """CURRENT ACTIVITY, its own axis -- when the wallet last traded, never
    how well. ACTIVE (a trade inside ACTIVE_DAYS), RECENT (inside
    RECENT_DAYS), DORMANT (the dormancy characteristic: quiet against its
    OWN rhythm), QUIET (older, not dormant), UNKNOWN (no recorded trade --
    unknown, not inactive). A wallet that woke and traded today is ACTIVE
    even with a stored dormancy label: that label says how it woke."""
    if not last_ts:
        return {"state": "UNKNOWN", "why": "no recorded trade — its activity "
                                           "is unknown, not nil"}
    days = max(0.0, (now - int(last_ts)) / DAY)
    ago = ("last trade under a day ago" if days < 1 else
           f"last trade {days:.0f} day{'' if round(days) == 1 else 's'} ago")
    if days <= ACTIVE_DAYS:
        return {"state": "ACTIVE", "why": ago}
    if dormant:
        return {"state": "DORMANT",
                "why": f"{ago} — quiet against its own trading rhythm"}
    if days <= RECENT_DAYS:
        return {"state": "RECENT", "why": ago}
    return {"state": "QUIET", "why": f"{ago}, not dormant by its own rhythm"}


# --------------------------------------------------------- signal quality --

def _ladder(gates: dict, n: int, rate: float, med, rate_key: str) -> str:
    state = "WEAK"
    for rung in ("USEFUL", "STRONG", "HIGH_VALUE"):
        g = gates[rung]
        # USEFUL needs the median strictly above zero: a signal whose typical
        # outcome is flat is not useful however often it ticks up.
        med_ok = med is not None and (med > g["median_pct"] if rung == "USEFUL"
                                      else med >= g["median_pct"])
        size = g.get("events", g.get("episodes"))
        if n >= size and rate >= g[rate_key] and med_ok:
            state = rung
        else:
            break
    return state


def forward_signal(forward: dict | None) -> dict:
    """The signal ladder over forward returns after the wallet's own buys.

    `forward` is `forward_returns.wallet_stats` (or None: never measured).
    Gated on episodes with a measured +24h return, so a wallet with forty
    buys of which three had a sample is judged on three.
    """
    f = forward or {}
    h24 = (f.get("hit_rate_24h") or {})
    n = int(h24.get("n") or 0)
    med = ((f.get("horizons") or {}).get("24h") or {}).get("median_pct")
    rate = h24.get("pct")
    base = {"episodes": n, "buys": f.get("buys"),
            "hit_rate_24h": rate, "median_24h_pct": med,
            "hit_rate_1h": (f.get("hit_rate_1h") or {}).get("pct"),
            "median_mfe_pct": (f.get("mfe") or {}).get("median_pct"),
            "median_mae_pct": (f.get("mae") or {}).get("median_pct"),
            "median_peak_capture": (f.get("peak_capture") or {}).get("median"),
            "followability": {k: (v or {}).get("median_share") for k, v in
                              (f.get("followability") or {}).items()}}
    if not forward:
        return {**base, "state": "UNPROVEN",
                "why": ["no buy of it measured forward yet"]}
    if n < FORWARD_MIN_EPISODES or rate is None:
        return {**base, "state": "UNPROVEN",
                "why": [f"{n} buys with a measured +24h — under "
                        f"{FORWARD_MIN_EPISODES}, too few to judge"]}
    state = _ladder(FORWARD_GATES, n, float(rate), med, "hit_rate")
    return {**base, "state": state,
            "why": [f"{n} buys with a measured +24h (one per token episode)",
                    f"{rate:.0f}% were up 24h after the wallet bought",
                    f"median +24h {med:+.1f}%"]}


def signal_quality(outcomes: list, forward: dict | None = None) -> dict:
    """How the wallet's signals turned out, from two kinds of evidence.

    ALERT OUTCOMES: `outcomes` is one final measured move (%) per WATCH
    EVENT -- an alert is one row per chat, so three rooms receiving one
    event are one signal, and counting three would triple every wallet's
    sample (`contexts_for` does the dedupe). Measured means
    `repo.measured_sql()`: the writer stores 'ok', and five readers once
    filtered a 'done' nothing writes.

    FORWARD RETURNS: `forward` is the wallet's stored aggregate of what each
    of its own buys did next (`forward_signal`, gated on episodes).

    Each climbs its OWN ladder against its own floors. The verdict is the
    one ladder that has a sample, and when both do, the LOWER of the two:
    a signal that worked by one measure and failed the other is not strong,
    and the two overlap (an alert is usually on one of the wallet's buys),
    so letting the better one win would count the same luck twice.
    """
    alerts = _alert_signal(outcomes)
    fwd = forward_signal(forward)
    sampled = [s for s in (alerts, fwd) if s["state"] != "UNPROVEN"]
    if not sampled:
        state, basis = "UNPROVEN", None
    elif len(sampled) == 1:
        state = sampled[0]["state"]
        basis = "alerts" if sampled[0] is alerts else "forward"
    else:
        state = min(alerts["state"], fwd["state"], key=SIGNAL_RANK.get)
        basis = "both"
    why = list(alerts["why"]) + list(fwd["why"])
    return {"state": state, "basis": basis, "events": alerts["events"],
            "positive_outcome_rate": alerts["positive_outcome_rate"],
            "median_outcome_pct": alerts["median_outcome_pct"],
            "alerts": alerts, "forward": fwd, "why": why}


def _alert_signal(outcomes: list) -> dict:
    vals = [float(v) for v in outcomes if v is not None]
    n = len(vals)
    if n < SIGNAL_MIN_EVENTS:
        return {"state": "UNPROVEN", "events": n,
                "why": [f"{n} measured alert outcomes — under "
                        f"{SIGNAL_MIN_EVENTS}, too few to judge"],
                "positive_outcome_rate": None, "median_outcome_pct": None}
    pos = sum(1 for v in vals if v > 0)
    rate = round(100.0 * pos / n, 1)
    med = wl._median(vals)
    state = _ladder(SIGNAL_GATES, n, rate, med, "positive_rate")
    return {"state": state, "events": n, "positive_outcome_rate": rate,
            "median_outcome_pct": med,
            "why": [f"{n} measured alert outcomes (one per watch event)",
                    f"{rate:.0f}% moved up after the alert",
                    f"median move {med:+.1f}%"]}


# ---------------------------------------------------------- infrastructure --

def infrastructure(ctx: dict) -> dict:
    """Exchanges, routers, pools and machinery: kept in the store, left out
    of every ranking, with the reason. Excluding is not deleting."""
    labels = {str(x).lower() for x in (ctx.get("labels") or [])}
    try:
        from services.wallet_discovery import INFRA_LABELS
    except Exception:                                        # noqa: BLE001
        INFRA_LABELS = {"exchange", "pool", "program", "router", "contract",
                        "lp", "burn", "team", "mm", "bridge", "treasury",
                        "multisig", "vault", "distributor", "airdrop"}
    if ctx.get("is_service"):
        return {"excluded_from_rankings": True, "kind": "exchange",
                "why": "a known exchange or service address"}
    if labels & {"exchange", "cex"}:
        return {"excluded_from_rankings": True, "kind": "exchange",
                "why": "labelled as an exchange address"}
    hit = sorted(labels & set(INFRA_LABELS))
    if hit:
        return {"excluded_from_rankings": True, "kind": "infrastructure",
                "why": f"labelled `{hit[0]}` — infrastructure, not a trader"}
    hit = sorted(labels & _AUTOMATION_LABELS)
    if hit:
        return {"excluded_from_rankings": True, "kind": "machinery",
                "why": f"labelled `{hit[0]}` — automated execution"}
    machine = _machine_txs()
    if ctx.get("tx_count_exact") and (ctx.get("tx_count") or 0) >= machine:
        return {"excluded_from_rankings": True, "kind": "machinery",
                "why": f"{ctx['tx_count']:,} transactions (exact) — past the "
                       f"{machine:,} machinery line"}
    return {"excluded_from_rankings": False, "kind": None, "why": None}


def _machine_txs() -> int:
    # The judge's own line (`WATCH_MACHINE_TXS`), read from where it lives so
    # the two cannot disagree. Only an EXACT count can cross it -- a floor
    # past 50,000 is unknown, not machinery (`evm-chains.md`).
    try:
        from audit.watch import MACHINE_TXS
        return int(MACHINE_TXS)
    except Exception:                                        # noqa: BLE001
        return 50_000


# --------------------------------------------------------- characteristics --

def characteristics(ctx: dict, trade_ts: list, now: int) -> list:
    """DORMANT, FRESHIE and ONE size tier (WHALE or RICH). The ONE decider.

    Every threshold is one the codebase already uses: the size tier is
    `wallet_discovery.size_tier` itself (whale $100K+, rich $20K+, from the
    largest KNOWN figure -- an unknown value is never read as small); fresh
    is `audit.classify` (freshAgeDays, freshMaxTx); dormant is
    `intel.dormancy.assess` -- this wallet's silence against its OWN rhythm,
    never a fixed threshold -- or a stored dormancy label from the alert
    judge or a scan. None of them says anything about quality.
    """
    out: list = []
    labels = {str(x).lower() for x in (ctx.get("labels") or [])}

    # --- dormant ---------------------------------------------------------
    dormant_why = None
    if trade_ts:
        try:
            from intel import dormancy as _d
            a = _d.assess(trade_ts, now)
            if a.get("classification") == _d.DORMANT:
                dormant_why = (f"quiet now against its own trading rhythm "
                               f"({a.get('headline') or 'dormant'}), from "
                               f"recorded trades")
        except Exception:                                    # noqa: BLE001
            dormant_why = None
    if not dormant_why and labels & {"dormant", "dormant_7d", "dormant_10d"}:
        dormant_why = ("a stored dormancy label: the alert judge or a scan saw "
                       "it buy after a long silence")
    if dormant_why:
        out.append({"label": "DORMANT", "why": dormant_why})

    # --- freshie ---------------------------------------------------------
    fresh_why = None
    if labels & {"fresh", "freshie"}:
        fresh_why = "a stored fresh-wallet label from the alert judge or a scan"
    else:
        try:
            from audit.classify import DEFAULTS
            first_tx, first_buy = ctx.get("first_tx_ts"), ctx.get("first_buy_ts")
            if (ctx.get("first_tx_exact") and first_tx and first_buy
                    and 0 <= first_buy - first_tx <= DEFAULTS["freshAgeDays"] * DAY
                    and ctx.get("tx_count") is not None
                    and ctx["tx_count"] < DEFAULTS["freshMaxTx"]):
                fresh_why = (f"first buy {(first_buy - first_tx) / DAY:.1f} days "
                             f"after its first transaction, "
                             f"{ctx['tx_count']} transactions in all")
        except Exception:                                    # noqa: BLE001
            fresh_why = None
    if fresh_why:
        out.append({"label": "FRESHIE", "why": fresh_why})

    # --- size tier -------------------------------------------------------
    tier = _size_tier(ctx)
    if tier:
        out.append({"label": tier[0].upper(),
                    "why": f"{_fmt_usd(tier[2])} {tier[1]}"
                           + (" (a floor)" if ctx.get("worth_kind") == "floor"
                              else "")})
    return out


def _size_tier(ctx: dict):
    try:
        from services.wallet_discovery import size_tier
    except Exception:                                        # noqa: BLE001
        return None
    return size_tier({"scan": {"worth_usd": ctx.get("worth_usd"),
                               "stable_usd": ctx.get("stable_usd")}})


# ---------------------------------------------------------------- assess --

def _recency(hz: dict) -> dict:
    out = {}
    for w in ("7d", "30d", "90d", "180d", "1y", "all", "last100"):
        h = hz.get(w)
        if not h:
            continue
        out[w] = {k: h.get(k) for k in (
            "state", "why", "closed_positions", "graded_positions",
            "realised_positions_usd", "expectancy_usd", "position_win_rate",
            "profit_factor", "max_drawdown_pct_of_capital")}
    return out


def _why_notable(life: dict, form: dict, sig: dict) -> list:
    """The positive evidence, as the bullets a reader can check."""
    out: list = []
    g = life.get("graded_positions") or 0
    if g:
        out.append(f"{g} closed positions")
    e = life.get("expectancy_usd")
    if e is not None and e > 0 and g >= CONCERN_MIN_POSITIONS:
        out.append(f"positive expectancy {_fmt_usd(e)}/trade")
    pf = life.get("profit_factor")
    if pf is not None and pf > 1 and g >= CONCERN_MIN_POSITIONS:
        out.append(f"profit factor {pf:.1f}")
    elif pf is None and g >= CONCERN_MIN_POSITIONS \
            and not life.get("losing_positions"):
        out.append(f"no losing position in {g}")
    if life.get("graded_tokens") and life.get("profitable_tokens") \
            and (life.get("profitable_tokens_pct") or 0) >= 50:
        out.append(f"profitable on {life['profitable_tokens']} of "
                   f"{life['graded_tokens']} tokens")
    o = life.get("outlier_share_pct")
    if o is not None and o < 25 and g >= CONCERN_MIN_POSITIONS:
        out.append(f"low outlier dependence (best trade {o:.0f}% of PnL)")
    if form.get("state") == "POSITIVE":
        out.append("90-day form positive")
    # Each evidence source speaks for itself, and only when IT reached the
    # rung: a forward-led STRONG has no alert rate to print, and formatting
    # the missing one raised.
    a, f = sig.get("alerts") or {}, sig.get("forward") or {}
    if sig.get("state") in ("STRONG", "HIGH_VALUE"):
        if a.get("state") in ("STRONG", "HIGH_VALUE"):
            out.append(f"alerts on it moved up {a['positive_outcome_rate']:.0f}% "
                       f"of the time over {a['events']} events")
        if f.get("state") in ("STRONG", "HIGH_VALUE"):
            out.append(f"its buys were up 24h later {f['hit_rate_24h']:.0f}% "
                       f"of the time over {f['episodes']} buys "
                       f"(median {f['median_24h_pct']:+.0f}%)")
    return out


def assess(book: dict, hz: dict, ctx: dict | None = None, *,
           now: int | None = None) -> dict:
    """Every verdict for one wallet, from its ledger book, its horizons and
    the stored context. Pure: no read, no write, no provider.

    `hz` must be `wallet_ledger.horizons` with the coverage the caller knows
    (observed_from, history_complete) -- this module never re-derives a
    figure the ledger produced.
    """
    ctx = ctx or {}
    now = int(now or book.get("now") or _now())
    life = dict(hz.get("all") or {})
    coverage = {"coverage_mode": ctx.get("coverage_mode"),
                "history_complete": bool(ctx.get("history_complete")),
                "truncated": bool(book.get("truncated"))}
    conf = data_confidence(book, life, coverage)
    refused = (life.get("why") if life.get("truncated") else None)
    ev = evidence_state(life, conf["state"], refused=refused)
    form = form_90d(hz)
    flags = (concerns(life, hz, conf["state"], form["state"])
             + filter_concerns(book, ctx, now=now))
    tq = trader_quality(life, ev["state"], conf["state"], form["state"], flags)
    sig = signal_quality(ctx.get("signal_outcomes") or [],
                         forward=ctx.get("forward"))
    trades = book.get("trades") or []
    trade_ts = [t["ts"] for t in trades if t.get("ts")]
    first_buy = next((t["ts"] for t in trades if t.get("side") == "buy"), None)
    chars = characteristics({**ctx, "first_buy_ts": first_buy}, trade_ts, now)
    closed = wl.closed_positions(book)
    try:
        from intel import style as _style
        beh = _style.behaviour({
            "buys": (book.get("totals") or {}).get("buys"),
            "sells": (book.get("totals") or {}).get("sells"),
            "closed_positions": len(closed["rows"]),
            "median_hold_seconds": life.get("median_hold_seconds"),
            "holds": [p["hold_seconds"] for p in closed["rows"]],
            "sniper_tokens": ctx.get("sniper_tokens") or 0,
        })
    except Exception:                                        # noqa: BLE001
        beh = {"label": "UNKNOWN", "evidence": [], "unavailable": []}
    infra = infrastructure(ctx)
    last_ts = trade_ts[-1] if trade_ts else None
    tier = next((c for c in chars if c["label"] in ("WHALE", "RICH")), None)
    # LIFETIME QUALITY and RECENT FORM, kept apart (section 29): the same
    # ladder without the form gates, and the form on its own scale. Neither
    # changes `trader_quality`, which the alert cards are named from.
    lq = trader_quality(life, ev["state"], conf["state"], form["state"],
                        flags, lifetime=True)
    rf = recent_form(hz, life, form)
    dormant = "DORMANT" in [c["label"] for c in chars]
    act = activity_state(last_ts, now, dormant)
    # A non-trader is known only from the transfers cleanup reads; it comes
    # in through the context and counts only while the book has no trade.
    follow = follow_verdict(
        quality=tq["state"], lifetime=lq["state"], recent=rf["state"],
        evidence=ev["state"], confidence=conf["state"], flags=flags,
        infra=infra, graded=life.get("graded_positions") or 0,
        closed=life.get("closed_positions") or 0,
        evidence_missing=ev.get("why_not"))

    return {
        "evidence_state": ev["state"],
        "evidence": ev,
        "trader_quality": tq["state"],
        "quality": tq,
        "concerns": [c["code"] for c in flags],
        "concern_detail": flags,
        "characteristics": [c["label"] for c in chars],
        "characteristic_detail": chars,
        "behaviour": beh.get("label"),
        "behaviour_detail": beh,
        "signal_quality": sig["state"],
        "signal": sig,
        "data_confidence": conf["state"],
        "confidence": conf,
        "infrastructure": infra,
        "excluded_from_rankings": bool(infra["excluded_from_rankings"]),
        "ranking_gate_passed": (EVIDENCE_RANK[ev["state"]]
                                >= EVIDENCE_RANK[RANKING_GATE]),
        "form_90d": form,
        "lifetime_quality": lq,
        "recent_form": rf,
        "follow": follow,
        # The five axes kept apart on purpose: no field below is derived from
        # another, and none of them is a score.
        "wealth": {"tier": tier["label"] if tier else None,
                   "worth_usd": ctx.get("worth_usd"),
                   "stable_usd": ctx.get("stable_usd"),
                   "basis": ctx.get("worth_kind"),
                   "why": tier["why"] if tier else
                   ("no known figure reaches the rich line ($20K)"
                    if ctx.get("worth_usd") is not None
                    else "worth not read — unknown, not small")},
        "activity": {
            "last_trade_ts": last_ts,
            "days_since_last_trade": (round((now - last_ts) / DAY, 1)
                                      if last_ts else None),
            "trades_by_window": {w: ((hz.get(w) or {}).get("buys") or 0)
                                 + ((hz.get(w) or {}).get("sells") or 0)
                                 for w in ("7d", "30d", "90d")
                                 if w in hz},
            "dormant": dormant,
            # CURRENT ACTIVITY as its own state word (section 23); never
            # read by trader quality.
            "state": act["state"],
            "why": act["why"],
            # Section 21, said where it applies: a quiet wallet is classified.
            "note": "Dormant wallets are classified, never deleted or retired.",
        },
        "recency": _recency(hz),
        "outlier_adjusted": {
            "realised_usd": life.get("realised_positions_usd"),
            "excl_best_usd": life.get("pnl_excl_best_usd"),
            "excl_top3_usd": life.get("pnl_excl_top3_usd"),
            "outlier_share_pct": life.get("outlier_share_pct"),
            "best_position": life.get("best_position"),
        },
        "why_notable": _why_notable(life, form, sig),
        "why_not": {"evidence": {"next": ev.get("next"),
                                 "missing": ev.get("why_not") or []},
                    "quality": {"next": tq.get("next"),
                                "missing": tq.get("why_not") or []}},
        "orphan_exits": closed["orphan_exits"],
        "vocabulary": vocabulary(),
    }


def vocabulary() -> dict:
    """Every verdict's words, served with each assessment and each list so
    the dashboard never keeps its own copy of a ladder."""
    return {"evidence_states": list(EVIDENCE_STATES),
            "trader_quality": list(TRADER_QUALITY),
            "lifetime_quality": list(TRADER_QUALITY),
            "recent_form": list(RECENT_FORM),
            "follow_states": list(FOLLOW_STATES),
            "follow_bases": list(FOLLOW_BASES),
            "activity_states": list(ACTIVITY_STATES),
            "concerns": list(CONCERNS),
            "characteristics": list(CHARACTERISTICS),
            "signal_quality": list(SIGNAL_QUALITY),
            "data_confidence": list(DATA_CONFIDENCE)}


# ----------------------------------------------------------------- loaders --

def _decode_labels(raw) -> list:
    got = engine.decode(raw) if isinstance(raw, str) else raw
    if isinstance(got, dict):
        got = list(got)
    return [str(x) for x in (got or []) if x]


def _wallet_rows(chain: str, addrs: list) -> dict:
    out: dict = {}
    for i in range(0, len(addrs), 200):
        part = addrs[i:i + 200]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT * FROM wallets WHERE chain=? AND address IN ({marks})",
                (chain, *part)) or []:
            out[r.get("address")] = r
    return out


@safe({})
def contexts_for(chain: str, wallets: list, *,
                 wallet_rows: dict | None = None) -> dict:
    """The stored, non-ledger facts quality needs, for many wallets in a
    handful of reads -- never one query per wallet (the N+1 top wallets
    had). Store only: no provider is asked anything.

    Signal outcomes are DEDUPED PER WATCH EVENT: `record_alert` writes one
    `alerts` row per chat, so an event three rooms received is three rows
    with one `watch_event_id`, and it is one signal. Each event keeps the
    LONGEST measured horizon (its outcome, not its first checkpoint).
    """
    addrs = list(dict.fromkeys(norm_address(chain, w) for w in wallets if w))
    out: dict = {a: {"labels": [], "signal_outcomes": [], "sniper_tokens": 0}
                 for a in addrs}
    if not addrs:
        return out
    events: dict = {a: {} for a in addrs}
    alert_key: dict = {}
    sniper: dict = {a: set() for a in addrs}
    for i in range(0, len(addrs), 200):
        part = addrs[i:i + 200]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT aw.wallet, aw.labels, a.id, a.watch_event_id, a.token, "
                f"a.triggered_at FROM alert_wallets aw JOIN alerts a "
                f"ON a.id = aw.alert_id WHERE aw.chain=? AND aw.wallet IN "
                f"({marks})", (chain, *part)) or []:
            w = r["wallet"]
            if w not in out:
                continue
            labels = _decode_labels(r.get("labels"))
            out[w]["labels"].extend(labels)
            if any("snip" in str(x).lower() for x in labels):
                sniper[w].add(r.get("token"))
            key = (("e", r["watch_event_id"]) if r.get("watch_event_id")
                   is not None else ("a", r.get("token"), r.get("triggered_at")))
            alert_key[r["id"]] = (w, key)
            events[w].setdefault(key, None)
        for r in engine.query(
                f"SELECT wallet, label FROM wallet_classifications WHERE "
                f"chain=? AND wallet IN ({marks})", (chain, *part)) or []:
            if r["wallet"] in out and r.get("label"):
                out[r["wallet"]]["labels"].append(str(r["label"]))
    rows = wallet_rows if wallet_rows is not None else _wallet_rows(chain, addrs)
    for a, r in rows.items():
        if a not in out:
            continue
        out[a].update({
            "worth_usd": r.get("worth_usd"),
            "worth_kind": r.get("worth_kind"),
            "first_tx_ts": r.get("first_tx_ts"),
            "first_tx_exact": bool(r.get("tx_count_exact")),
            "tx_count": r.get("tx_count"),
            "tx_count_exact": bool(r.get("tx_count_exact")),
        })

    ids = list(alert_key)
    best: dict = {}
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        marks = ",".join("?" for _ in part)
        for r in engine.query(
                f"SELECT alert_id, horizon, pct_change, due_ts FROM "
                f"alert_performance WHERE alert_id IN ({marks}) AND "
                f"{measured_sql()} AND pct_change IS NOT NULL",
                tuple(part)) or []:
            w, key = alert_key[r["alert_id"]]
            cur = best.get((w, key))
            if cur is None or (r.get("due_ts") or 0) > (cur.get("due_ts") or 0):
                best[(w, key)] = r
    for (w, key), r in best.items():
        out[w]["signal_outcomes"].append(r["pct_change"])
    # Forward returns after the wallet's own buys: the STORED aggregate, one
    # read per 200 wallets, never recomputed here. Absent means never
    # measured, and stays absent (UNPROVEN), not an empty record.
    try:
        from services import forward_returns as fr
        fwd = fr.stats_for(chain, addrs) or {}
    except Exception:                                        # noqa: BLE001
        fwd = {}
    for a in addrs:
        if a in fwd:
            out[a]["forward"] = fwd[a]
    for a in addrs:
        out[a]["signal_events"] = len(events[a])
        out[a]["sniper_tokens"] = len({t for t in sniper[a] if t})
        try:
            from audit.known_services import is_service
            out[a]["is_service"] = bool(is_service(chain, a))
        except Exception:                                    # noqa: BLE001
            out[a]["is_service"] = False
        out[a]["labels"] = list(dict.fromkeys(out[a]["labels"]))
    return out


@safe({})
def coverage_for(chain: str, addrs: list, books: dict, *,
                 wallet_rows: dict | None = None) -> dict:
    """observed_from / history_complete / coverage_mode for a batch, decided
    by the wallet page's OWN functions (`wallet_terminal._observed_from`,
    `history_complete`) over the same three facts its profile reads -- the
    wallet row, the tracked set and the backfill job -- in two queries for
    the whole batch rather than three per wallet.

    Without it Top Wallets judged every period from the wallet's first
    TRADE: a wallet streamed for thirty days that traded on day four had no
    30D there while its own page had one.
    """
    from services import wallet_terminal as wt
    try:
        from services import wallet_backfill as bf
    except Exception:                                        # noqa: BLE001
        bf = None
    marks = ",".join("?" for _ in addrs)
    rows = (wallet_rows if wallet_rows is not None
            else _wallet_rows(chain, addrs))
    jobs = ({r["wallet"]: r for r in engine.query(
        f"SELECT * FROM wallet_backfills WHERE chain=? AND wallet IN ({marks})",
        (chain, *addrs)) or []} if bf else {})
    out = {}
    for a in addrs:
        row = rows.get(a) or {}
        job = jobs.get(a)
        backfill = None
        if job:
            detail = engine.decode(job.get("detail")) or {}
            backfill = {"coverage_start_ts": bf.coverage_start(
                            {**job, "detail": detail}),
                        "reached_start": bool(job.get("reached_start")),
                        "age_bounded": bool(detail.get("age_bounded")),
                        # An unread gap is not whole history either
                        # (`full_history` reads it).
                        "unread_gaps": detail.get("unread_gaps") or [],
                        "stopped": detail.get("stopped")}
        tracked = wt.tracked_of(chain, a)
        prof = {"coverage_mode": (
                    wt.COVERAGE_TRACKED if tracked else
                    wt.COVERAGE_BACKFILLED
                    if (backfill or {}).get("coverage_start_ts")
                    else wt.COVERAGE_ALERTS),
                "backfill": backfill, "tracked": tracked,
                "first_observed": (row.get("first_observed_ts")
                                   or row.get("first_seen"))}
        out[a] = {"observed_from": wt._observed_from(prof, books.get(a) or {}),
                  "history_complete": wt.history_complete(prof),
                  "coverage_mode": prof["coverage_mode"]}
    return out


#: Wallets per batched pass. `wallet_ledger.ledgers` answers a batch in a
#: handful of reads; the per-wallet loop it replaced made five each.
BATCH = 100


def iter_wallets(chain: str, wallets: list, *, now: int | None = None):
    """(address, {"book", "horizons", "quality", "coverage"}) for many
    wallets, a batch at a time.

    The ONE batched path from stored trades to verdicts: Top Wallets and the
    wallet exports both consume it, so a wallet's evidence state in the file
    is the one on the page. A generator so a five-thousand-row export holds
    one batch of books in memory, not all of them.

    `read` says whether the wallet's coverage and context were READ. Both
    readers are `@safe({})` and answer every wallet they read, so a wallet
    missing from one means that read failed -- and the verdict was reached
    without it (no coverage: every period judged from the first trade; no
    context: no infrastructure label, so no `not_a_trader` veto). A caller
    counting verdicts (the roster funnel) leaves such a wallet out rather
    than tally a verdict built on a failed read.
    """
    addrs = list(dict.fromkeys(norm_address(chain, w) for w in wallets if w))
    for i in range(0, len(addrs), BATCH):
        part = addrs[i:i + BATCH]
        # The stored balance reads (the wallet page's own `portfolios`, two
        # indexed reads a batch): the EMPTY_WALLET filter reads the worth,
        # and a COMPLETE read under a day old reconciles each book
        # (`held`) so OPEN_LOSSES never counts a bag the wallet sent away.
        # A failed read is None: no wallet is judged on a balance.
        ports = _portfolios(chain, part)
        books = wl.ledgers(chain, part, held_by={
            a: (p or {}).get("held") for a, p in ports.items()}) or {}
        rows = _wallet_rows(chain, part)
        cov = coverage_for(chain, part, books, wallet_rows=rows) or {}
        ctxs = contexts_for(chain, part, wallet_rows=rows) or {}
        for a in part:
            book = books.get(a)
            if not book:
                continue
            c = cov.get(a) or {}
            hz = wl.horizons(book, observed_from=c.get("observed_from"),
                             history_complete=bool(c.get("history_complete")))
            ctx = {**(ctxs.get(a) or {}), **c}
            if ports.get(a):
                ctx["portfolio"] = ports[a]
            yield a, {"book": book, "horizons": hz, "coverage": c,
                      "read": {"coverage": a in cov, "contexts": a in ctxs},
                      "quality": assess(book, hz, ctx, now=now)}


def _portfolios(chain: str, addrs: list) -> dict:
    """{wallet: stored balance read} through the wallet page's one reader,
    or {} when the store would not answer (every wallet then unread)."""
    try:
        from services import wallet_terminal as _wt
        return _wt.portfolios(chain, addrs) or {}
    except Exception as e:                                   # noqa: BLE001
        print("[wallet_quality] balance reads", type(e).__name__,
              str(e)[:90])
        return {}


def context_for(chain: str, wallet: str, *, prof: dict | None = None,
                port: dict | None = None) -> dict:
    """One wallet's context, with the page's own profile and portfolio when
    the caller already read them (the wallet terminal does), so the page's
    figures and these verdicts come from the same reads."""
    addr = norm_address(chain, wallet)
    ctx = dict((contexts_for(chain, [addr]) or {}).get(addr) or {})
    prof = prof or {}
    port = port or {}
    if port.get("usd_total") is not None:
        ctx["worth_usd"], ctx["worth_kind"] = port["usd_total"], "exact"
    elif ctx.get("worth_usd") is None and port.get("floor_usd") is not None:
        ctx["worth_usd"], ctx["worth_kind"] = port["floor_usd"], "floor"
    if port.get("stable_usd") is not None:
        ctx["stable_usd"] = port["stable_usd"]
    if port:
        # The same balance read the batch path hands the filters
        # (`iter_wallets`), so the page's verdict and the stored one agree.
        ctx["portfolio"] = port
    for k_ctx, k_prof in (("first_tx_ts", "first_tx_ts"),
                          ("tx_count", "tx_count")):
        if ctx.get(k_ctx) is None and prof.get(k_prof) is not None:
            ctx[k_ctx] = prof[k_prof]
    if prof.get("tx_count_exact"):
        ctx["tx_count_exact"] = ctx["first_tx_exact"] = True
    return ctx
