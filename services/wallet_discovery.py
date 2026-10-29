"""Enter a contract, get back the wallets worth watching.

The staged pipeline SS2 and SS37 describe, and the staging is the whole cost
model rather than a tidiness argument: a scan of a large token turns up
hundreds of holders, and deep-profiling all of them would cost more than every
other thing this bot does put together. So each stage is cheaper than the one
after it and its job is to make the next stage smaller.

    STAGE 1  holders / buyers for the contract          one scan
    STAGE 2  free exclusion: CEX, infrastructure, noise  zero calls
    STAGE 3  scored exclusion: bot, MM, arbitrage        stored rows only
    STAGE 4  deep profile of the survivors               batched, capped
    STAGE 5  rank, persist, and freeze the run           zero calls

Stage 2 runs before stage 3 because it costs nothing, and stage 3 before
stage 4 because SS37 is explicit: do not deep-analyse a thousand wallets if
seven hundred can be excluded first.

## What this module does NOT do

It builds no scorer of its own. Bot, market-maker, arbitrage, sniper and whale
come from `intel/scores.py`; CEX from `intel/funding.is_exchange`; trust from
`intel/trust.py`; early entry from `intel/early.py`; alpha from
`intel/alpha.py`; the permanent wallet record from `data/registry.py`. A
second copy of any of those would drift from the one the alert path uses,
which is the failure `services/` exists to prevent.

It also never deletes an excluded wallet (SS10). Exclusion is a finding, it is
stored with its reason and confidence, and the next run does not pay to
rediscover it.

## Honesty rules that shaped the code

**A wallet nobody can judge is not a bad wallet.** Every score here can be
None, and None never sorts as zero -- `_rank_key` puts unscored wallets after
scored ones rather than at the bottom of a numeric range.

**Discovery-time scores are frozen** (SS36). The run row and its wallet rows
record what was known THEN. Nothing recomputes them later from what happened,
because the entire value of keeping runs is being able to ask whether the
judgement was right.

**A chain that cannot answer says so** (SS38). BNB has no free wallet history
-- Blockscout runs no instance and BscScan wants a key -- and Robinhood has no
explorer at all. Those return a run with a stated limitation rather than an
empty result that reads as "no good wallets here".
"""
from __future__ import annotations

import asyncio
import os
import threading
import time

from data import engine, registry
from data import repo as _repo
from data.models import norm_address
from data.repo import safe
from intel import alpha as _alpha
from intel.alpha import INSUFFICIENT
from intel import early as _early
from intel import funding as _funding

# How many holders one run will look at, and how many of those get the
# expensive treatment. The second number is the one that costs money.
#
# Measured 2026-09-09 on SQLite: the deep stage is 17 database round trips per
# wallet -- the batched observation and entry reads, plus trust_stats (6) and
# discovery_stats (4) per wallet, which are called individually because they
# are the canonical shapes and a batched copy of them would drift. Six wallets
# took 10ms. At MAX_DEEP that is roughly 680 reads, which is fine on SQLite
# and is the number to re-check before this ever runs against Postgres, where
# round trips are not free.
#
# It is bounded rather than lazy: a run is a deliberate, once-per-contract
# action, and the cap is what stops a token with two thousand holders becoming
# the most expensive thing the bot does.
# The workflow is CA -> the top 50 holders -> the notable ones -> enrich only
# those. It read up to 200 and profiled the 40 largest, so "40 analysed" read
# like a wallet database and a freshie with a small bag was never looked at.
MAX_HOLDERS = 50
MAX_DEEP = 50

SOURCES = ("TELEGRAM", "DASHBOARD")
# Read, and not notable: no whale / fresh / dormant / early / cluster signal
# and the scanner did not flag it. Kept as a row so the run can say how many
# it read, never shown as a candidate and never counted as "excluded" -- a
# filter did not reject it; there was simply nothing to say about it.
NOT_NOTABLE = "NOT_NOTABLE"
NOT_PROFILED = "NOT_PROFILED"

# The owner's categories (.182), the same size words as Telegram's /scan:
# a WHALE has $100K+ and a RICH wallet $20K to $100K -- in the whole wallet,
# in stablecoins or in any one holding (the holding of this token counts).
# Crossed with behaviour: whales, rich, dormant rich, dormant whales, normal
# dormants, freshies, freshie rich, freshie whales. Anything else under $20K
# is discarded. Before this a $53K and a $97K wallet were both "whale",
# because the scan's "rich" label was folded into the whale cohort.
WHALE_USD = 100_000
RICH_USD = 20_000
CATEGORY_ORDER = ("whale", "rich", "dormant_rich", "dormant_whale", "dormant",
                  "freshie", "freshie_rich", "freshie_whale")
CATEGORY_LABEL = {"whale": "whale", "rich": "rich",
                  "dormant_rich": "dormant rich", "dormant_whale": "dormant whale",
                  "dormant": "dormant", "freshie": "freshie",
                  "freshie_rich": "freshie rich", "freshie_whale": "freshie whale"}
# What the page SHOWS is four groups, not the eight combinations (.183, the
# owner: "just have four... under dormant no need to give them all
# separate"). A wallet sits in every group its category names, so a dormant
# whale is listed under Whales AND Dormants; the combination stays on the
# row as its label.
GROUP_ORDER = ("whale", "rich", "dormant", "freshie")


def groups_of(category: str | None) -> list[str]:
    """The groups a category belongs to: "dormant_whale" -> dormant, whale."""
    parts = set((category or "").split("_"))
    return [g for g in GROUP_ORDER if g in parts]


def size_tier(token_metrics: dict) -> tuple[str, str, float] | None:
    """("whale"|"rich", what it is measured on, the value), or None under
    $20K. The largest KNOWN of: the whole wallet, stablecoins, the holding
    of this token -- an unknown value is never read as small."""
    sc = (token_metrics or {}).get("scan") or {}
    best = None
    for label, v in (("in the wallet", sc.get("worth_usd")),
                     ("in stablecoins", sc.get("stable_usd")),
                     ("holding this token", (token_metrics or {}).get("usd")
                      if (token_metrics or {}).get("usd") is not None
                      else sc.get("position_usd"))):
        try:
            fv = float(v)
        except (TypeError, ValueError):
            continue
        if best is None or fv > best[1]:
            best = (label, fv)
    if not best:
        return None
    if best[1] >= WHALE_USD:
        return "whale", best[0], best[1]
    if best[1] >= RICH_USD:
        return "rich", best[0], best[1]
    return None


def behaviour_of(cohorts, token_metrics: dict | None = None) -> str | None:
    """dormant / freshie, from the cohorts -- or, for a row recorded before
    cohorts were kept, from what its scan read (a gap of 7+ days; a first
    action that was this token)."""
    c = set(cohorts or [])
    sc = ((token_metrics or {}).get("scan") or {})
    if "dormant" in c or (sc.get("dormant_gap_days") or 0) >= 7:
        return "dormant"
    if "freshie" in c or sc.get("first_ever_action"):
        return "freshie"
    return None


def category_of(cohorts, token_metrics: dict) -> str | None:
    """The owner's category for a holder, or None when it is not notable."""
    beh = behaviour_of(cohorts, token_metrics)
    tier = size_tier(token_metrics)
    t = tier[0] if tier else None
    if beh and t:
        return f"{beh}_{t}"
    return beh or t

# "Enriched" used to mean RayTrack's own records only -- no provider was
# asked -- so a top wallet opened from Discovery showed a $1.5M portfolio
# beside a ledger of zero trades and NOT MEASURED everywhere. Each run now
# queues a bounded history read for its top wallets, the largest first, at
# most this many. Priority 3 (below an explicit investigation) and ONE pass:
# a discovery read does not resume on its own, because Solana history
# spends the Helius key the webhook runs on. Opening the wallet raises it to
# an investigation, which does.
DISCOVERY_BACKFILL_PRIORITY = 3


def discovery_backfill_cap() -> int:
    """How many top wallets per run get a history read -- all of them by
    default (.186: "I need all entries filled"); the backfill's hourly
    allowance paces the spend, not a cut-off here."""
    try:
        return max(0, int(os.environ.get("DISCOVERY_BACKFILL_CAP", "100")))
    except ValueError:
        return 100


def telegram_runs_read_history() -> bool:
    """Telegram /scan runs are recorded here too. Every one of them queuing
    Solana history reads would multiply Helius spend by the scan count, so
    they only do when switched on (DISCOVERY_BACKFILL_TELEGRAM=1); dashboard
    runs -- somebody investigating -- always do."""
    # On by default since .186 ("fix it for all ca's ... scanned"): the
    # backfill's hourly Solana allowance bounds the spend. "0" switches off.
    return os.environ.get("DISCOVERY_BACKFILL_TELEGRAM", "").strip() != "0"


def notable_reason(cohorts, token_metrics: dict) -> list[str] | None:
    """Why a holder is notable, or None when it is not. The one rule
    (`category_of`), used by the analyser and by every read of a run."""
    cat = category_of(cohorts, token_metrics)
    if not cat:
        return None
    tier = size_tier(token_metrics)
    return [CATEGORY_LABEL[cat] + (f": ${tier[2]:,.0f} {tier[1]}" if tier else "")]

# Part 42. The deep shortlist used to be the forty largest positions -- so a
# freshie, a dormant re-entry or an early buyer with a small bag was never
# profiled, and "40 analysed" read as if it were the holder population. The
# cohorts a holder list already names get their places FIRST, round-robin so
# no one cohort crowds out the rest, and position size fills what is left.
# Every deep row records why it was chosen.
COHORT_LABELS = (
    ("freshie", {"fresh"}),
    ("dormant", {"dormant_7d", "dormant_10d"}),
    ("early_buyer", {"sniper", "early"}),
    ("cluster", {"bundle", "insider_linked", "team"}),
)
# Size cohorts come from dollars (`size_tier`), not from the scan's labels.
TIER_COHORTS = ("whale", "rich")
# A holding this small, with no cohort signal at all, is not worth a place in
# the deep stage. Only a KNOWN value counts: an unknown one is never dust.
DUST_USD = 5.0

# Exclusion codes, and the order they are tested in -- cheapest first. The
# strings are what the UI shows in the EXCLUDED tab (SS20), so they are
# written once here and never re-spelled in TypeScript.
CEX = "CEX"
INFRASTRUCTURE = "INFRASTRUCTURE"
BOT = "BOT"
MM = "MM"
ARBITRAGE = "ARBITRAGE"
SNIPER = "SNIPER"
LOW_DATA = "LOW_DATA"
LOW_SAMPLE = "LOW_SAMPLE"
UNKNOWN = "UNKNOWN"

EXCLUSION_LABELS = {
    CEX: "Centralised exchange or custodian",
    INFRASTRUCTURE: "Router, pool or program account",
    BOT: "Automated execution",
    MM: "Market making / liquidity provision",
    ARBITRAGE: "Systematic arbitrage",
    SNIPER: "Launch sniping",
    LOW_DATA: "Too little history to judge",
    LOW_SAMPLE: "Too few observations to judge",
    UNKNOWN: "Excluded",
}

# Labels the scanners already attach that mean "not a wallet worth studying".
# Imported rather than re-listed would be better; these are the ones neither
# NOISE_TAGS nor HIDDEN covers, and they are about the ADDRESS not the trader.
INFRA_LABELS = {"exchange", "pool", "program", "router", "contract", "lp",
                "burn", "team", "mm",
                # Section 26: service addresses that move money for others.
                # A bridge was caught only by the hard-coded address list,
                # and a treasury, multisig, vault or airdrop distributor
                # by nothing -- so one could top a trader ranking.
                # `wallet_quality.infrastructure` reads this same set.
                "bridge", "treasury", "multisig", "vault", "distributor",
                "airdrop"}

RUNNING, DONE, FAILED = "running", "done", "failed"


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------- stage 2 --

def _free_exclusion(chain: str, wallet: str, labels: list) -> tuple | None:
    """The checks that cost nothing. Returns (code, reason, confidence).

    Runs before anything is fetched or scored, because a Binance hot wallet
    should never reach the stage that costs money -- and because SS12 is
    explicit that CEX funding must not improve anybody's score, which is
    easiest to guarantee by removing the address before scoring starts.
    """
    have = {str(l).lower() for l in (labels or [])}

    if _funding.is_exchange(chain, wallet):
        return (CEX, "known centralised exchange or custodian address", "high")
    if have & {"exchange", "cex"}:
        return (CEX, "labelled as an exchange address", "high")
    if have & INFRA_LABELS:
        which = sorted(have & INFRA_LABELS)[0]
        return (INFRASTRUCTURE, f"labelled `{which}` — infrastructure, not a "
                                f"trader", "high")
    return None


# ------------------------------------------------------------- stage 3 --

@safe({})
def _stored_scores(chain: str, wallets: list) -> dict:
    """Every behavioural score the bot already holds, in ONE query.

    A query per wallet is the N+1 SS45 names, and on a two-hundred-holder run
    it is the difference between one round trip and two hundred.
    """
    if not wallets:
        return {}
    marks = ",".join("?" for _ in wallets)
    # `detail`, not `confidence`: wallet_scores has no confidence COLUMN --
    # `put_score` stores the Score's reasoning as JSON in `detail`, and the
    # confidence lives inside it. An earlier draft selected a column that does
    # not exist, and because this reader is @safe-wrapped the OperationalError
    # became an empty dict: every bot score unreadable, so the automation
    # exclusion in stage 3 would never once have fired. Silent, and exactly the
    # failure the whole exclusion stage exists to prevent.
    rows = engine.query(
        f"SELECT wallet, kind, score, detail FROM wallet_scores "
        f"WHERE chain=? AND wallet IN ({marks})", (chain, *wallets)) or []
    out: dict = {}
    for r in rows:
        detail = engine.decode(r.get("detail")) or {}
        out.setdefault(r["wallet"], {})[r["kind"]] = {
            "score": r.get("score"),
            "confidence": detail.get("confidence"),
            "detail": detail}
    return out


def _scored_exclusion(scores: dict) -> tuple | None:
    """Bot / MM / arbitrage, from scores the bot already computed.

    Evidence-based, per SS11: these come from `intel/scores.py`, which reads
    rhythm, repetition and hours rather than transaction COUNT. A busy human
    trader is not a bot, and that distinction lives in the scorer rather than
    being re-litigated here.

    A None score never excludes. Unmeasured automation is a caution the card
    carries, not a verdict -- excluding on it would remove every wallet the
    transaction feed cannot see, which today is all of them.
    """
    def val(kind):
        v = (scores.get(kind) or {}).get("score")
        return None if v is None else float(v)

    bot, mm, arb = val("bot"), val("market_maker"), val("arbitrage")
    reason = _alpha.automation_veto(bot, mm, arb)
    if not reason:
        return None
    code = (BOT if bot is not None and bot >= _alpha.BOT_VETO else
            MM if mm is not None and mm >= _alpha.MM_VETO else ARBITRAGE)
    conf = (scores.get({BOT: "bot", MM: "market_maker",
                        ARBITRAGE: "arbitrage"}[code]) or {}).get("confidence")
    return (code, reason, conf or "medium")


# ------------------------------------------------------------- stage 4 --

@safe({})
def _observation_stats(chain: str, wallets: list) -> dict:
    """Cross-token evidence for many wallets in ONE query (SS18, SS45).

    This is what makes a discovery run affordable: every wallet's history with
    RayTrack -- how many times it has been seen, across how many tokens, at
    what signal scores, and how those calls turned out -- comes from rows the
    bot already wrote, in a single aggregate.
    """
    if not wallets:
        return {}
    marks = ",".join("?" for _ in wallets)
    rows = engine.query(
        f"SELECT o.wallet, COUNT(*) AS observations, "
        f"COUNT(DISTINCT o.token) AS tokens, "
        f"MAX(o.signal_score) AS best_signal, AVG(o.signal_score) AS avg_signal, "
        f"MIN(o.observed_at) AS first_seen, MAX(o.observed_at) AS last_seen, "
        f"SUM(o.buy_usd) AS observed_capital, MAX(o.worth_usd) AS worth_usd "
        f"FROM wallet_observations o "
        f"WHERE o.chain=? AND o.wallet IN ({marks}) GROUP BY o.wallet",
        (chain, *wallets)) or []
    out = {r["wallet"]: dict(r) for r in rows}

    # How those calls actually turned out -- the peak the TOKEN reached after
    # each observation. This is signal outcome, not wallet profit: it says the
    # call was good, not that the wallet sold into it. They are different
    # facts and SS5 forbids presenting one as the other, so the key says so.
    graded = engine.query(
        f"SELECT o.wallet, a.peak_roi_pct AS peak, a.max_drawdown_pct AS dd "
        f"FROM wallet_observations o JOIN alerts a ON a.id=o.alert_id "
        f"WHERE o.chain=? AND o.wallet IN ({marks}) "
        f"AND a.peak_roi_pct IS NOT NULL", (chain, *wallets)) or []
    by: dict = {}
    for r in graded:
        by.setdefault(r["wallet"], []).append(r)
    for w, rows_ in by.items():
        peaks = sorted(float(r["peak"]) for r in rows_)
        dds = [float(r["dd"]) for r in rows_ if r.get("dd") is not None]
        n = len(peaks)
        med = peaks[n // 2] if n % 2 else (peaks[n // 2 - 1] + peaks[n // 2]) / 2
        e = out.setdefault(w, {"wallet": w})
        e["graded"] = n
        e["median_signal_roi"] = med
        e["best_signal_roi"] = peaks[-1]
        e["signal_win_rate"] = 100.0 * sum(1 for p in peaks if p > 0) / n
        e["worst_drawdown"] = min(dds) if dds else None
    return out


@safe([])
def _entries(chain: str, wallets: list) -> list:
    """Per-token entry rows for `features.entry` and `early.timing`.

    `entry_mcap` is the market cap the ALERT recorded at trigger time, which is
    the closest thing to an entry valuation the store holds. `token_first_ts`
    is the token's first-seen timestamp; where it is unknown the row still
    travels, and `features.entry` drops it from the timed denominator rather
    than treating an unknown launch as an instant one.
    """
    if not wallets:
        return []
    from audit.cardkit import cap_fits
    marks = ",".join("?" for _ in wallets)
    rows = engine.query(
        f"SELECT o.wallet, o.token, o.observed_at AS entry_ts, "
        f"a.trigger_mcap AS entry_mcap, tk.first_seen AS token_first_ts, "
        f"(SELECT MAX(w.buy_usd) FROM alert_wallets w "
        f" WHERE w.alert_id = o.alert_id) AS alert_buy_usd "
        f"FROM wallet_observations o "
        f"LEFT JOIN alerts a ON a.id = o.alert_id "
        f"LEFT JOIN tokens tk ON tk.chain=o.chain AND tk.address=o.token "
        f"WHERE o.chain=? AND o.wallet IN ({marks}) "
        f"ORDER BY o.observed_at LIMIT 2000", (chain, *wallets)) or []
    # A trigger cap that could not hold the alert's own largest buy is no
    # entry valuation (`cardkit.cap_fits`, the rule `record_performance`
    # and the boot repair hold an alert to): the legacy $Dacity alert kept
    # its child token's $3.5k cap, and `features.entry` / `early.score`
    # read its buyer as a $3.5k-cap early entrant (the review). Unknown
    # instead -- the row still travels for its timing.
    for r in rows:
        if not cap_fits(r.get("entry_mcap"), r.pop("alert_buy_usd", None)):
            r["entry_mcap"] = None
    return rows


def _assemble(wallet: str, obs: dict, entries: list, scores: dict,
              token_metrics: dict) -> dict:
    """Everything one wallet's scores are computed from, in one dict.

    Assembled rather than fetched: every value here came from the batched
    queries above, so profiling the fortieth wallet costs no more round trips
    than profiling the first.
    """
    from intel import features
    mine = [e for e in entries if e["wallet"] == wallet]
    entry_stats = features.entry(mine)
    entry_stats["mcap_samples"] = sum(1 for e in mine if e.get("entry_mcap"))
    early = _early.score(entry_stats, entries=mine)
    timing = _early.timing(mine)

    def sc(kind):
        v = (scores.get(kind) or {}).get("score")
        return None if v is None else float(v)

    return {
        "graded": obs.get("graded") or 0,
        "tokens": obs.get("tokens") or 0,
        "observations": obs.get("observations") or 0,
        # Signal outcome, NOT wallet profit. Named so throughout: the wallet
        # may never have sold. SS5's "do not call UPNL realized profit" is the
        # same rule one step earlier.
        "win_rate": obs.get("signal_win_rate"),
        "median_roi": obs.get("median_signal_roi"),
        "best_single": obs.get("best_signal_roi"),
        "drawdown_pct": obs.get("worst_drawdown"),
        "early_score": early.score,
        "bot_score": sc("bot"), "mm_score": sc("market_maker"),
        "arb_score": sc("arbitrage"), "sniper_score": sc("sniper"),
        "smart_money": sc("smart_money"), "whale_score": sc("whale"),
        # Left None deliberately. Both need realised exits, which the store
        # cannot supply until sells are ingested -- and an unmeasured
        # component leaves alpha's weighting rather than scoring zero.
        "profit_capture": None,
        "recent_trend": None,
        "_early": early, "_timing": timing, "_entry_stats": entry_stats,
        "_token": token_metrics,
        "worth_usd": obs.get("worth_usd"),
        "observed_capital": obs.get("observed_capital"),
        "first_seen": obs.get("first_seen"), "last_seen": obs.get("last_seen"),
    }


def _rank_key(row: dict):
    """Sort: qualified first, then alpha, then discovery, then trust.

    An unscored wallet sorts AFTER every scored one rather than as a zero. A
    wallet nobody could judge is not the worst wallet -- it is an unknown one,
    and putting it below a measured failure would be a claim the data does not
    support.
    """
    a = row.get("alpha_quality")
    d = row.get("discovery_score")
    t = row.get("trust_score")
    return (0 if not row.get("excluded") else 1,
            0 if a is not None else 1, -(a or 0.0),
            0 if d is not None else 1, -(d or 0.0),
            -(t or 0.0))


# --------------------------------------------------------------- the run --

@safe(None)
def start_run(chain: str, token: str, *, symbol=None, requested_by=None,
              token_context=None, source: str = "DASHBOARD",
              identity: dict | None = None) -> int | None:
    """Open a run row before any work happens.

    Before, so a run that crashes half way is visible as a failed run rather
    than as nothing at all. A discovery pipeline that silently produces no row
    when it breaks is indistinguishable from one nobody started.

    `source` is TELEGRAM or DASHBOARD; `identity` carries the Telegram user
    and chat for a Telegram run. One table for both, so the history cannot
    split in two again.
    """
    # Filed by the one chain decision (`repo.filed` over
    # `audit.chains.chain_for`): an 0x token is never a Solana row.
    chain = _repo.filed(chain, token, "wallet_discovery.start_run")
    who = identity or {}
    src = source if source in SOURCES else "DASHBOARD"
    return engine.returning_id(
        "INSERT INTO discovery_runs(chain,token,symbol,started_at,status,"
        "requested_by,token_context,source,telegram_id,telegram_username,"
        "telegram_name,chat_id,chat_type) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (chain, norm_address(chain, token), symbol, _now(), RUNNING,
         requested_by if requested_by is not None else who.get("telegram_id"),
         engine.encode(token_context or {}), src, who.get("telegram_id"),
         who.get("username"), who.get("name"), who.get("chat_id"),
         who.get("chat_type")))


@safe(False)
def set_token(run_id: int, *, symbol=None, token_context=None) -> bool:
    """The token's ticker and market, once the scan has read them.

    The run row is opened BEFORE the scan so a failure is still recorded, so
    it cannot carry what the scan finds. It used to keep the null it was
    opened with: every run was labelled by its contract address, and the
    registry recorded the discovered wallets against a token with no name.
    """
    return engine.execute(
        "UPDATE discovery_runs SET symbol=COALESCE(?, symbol), "
        "token_context=? WHERE id=?",
        (symbol, engine.encode(token_context or {}), run_id), write=True)


@safe(False)
def set_cost(run_id: int, *, duration_ms: int, provider_calls) -> bool:
    """The whole run's time and calls, scan included. `analyse` can only time
    itself, which is how a run that read 200 holders reported 13ms."""
    return engine.execute(
        "UPDATE discovery_runs SET duration_ms=?, provider_calls=? WHERE id=?",
        (int(duration_ms), int(provider_calls or 0), run_id), write=True)


@safe(False)
def finish_run(run_id: int, *, counts: dict, stages=None, provider_calls=0,
               duration_ms=None, status: str = DONE, error=None) -> bool:
    """Freeze the summary. Counts are STORED, not derived later (SS36)."""
    return engine.execute(
        "UPDATE discovery_runs SET finished_at=?, status=?, analysed=?, "
        "excluded=?, qualified=?, usable=?, needs_evidence=?, "
        "high_confidence=?, stages=?, "
        "provider_calls=?, duration_ms=?, error=?, holders_read=?, "
        "notable=?, enriched=?, not_notable=? WHERE id=?",
        (_now(), status, counts.get("analysed", 0), counts.get("excluded", 0),
         counts.get("qualified", 0), counts.get("usable", 0),
         counts.get("needs_evidence", 0), counts.get("high_confidence", 0),
         engine.encode(stages or {}), provider_calls, duration_ms,
         (error or None), counts.get("holders_read"), counts.get("notable"),
         counts.get("enriched"), counts.get("not_notable"), run_id),
        write=True)


def analyse(chain: str, token: str, holders: list, *, run_id: int,
            symbol=None, token_context=None, max_deep: int = MAX_DEEP,
            extra_stages: dict | None = None,
            queue_history: bool = True, scan: bool = False) -> dict:
    """Stages 2-5. Pure over the holder list it is handed.

    `holders` is what a scanner already produced -- {address, labels, usd, qty,
    pct, rank} -- so this function fetches NOTHING and can be tested against a
    fixture. The one expensive step, reading holders for the contract, happens
    in the caller and is stage 1.

    `scan` says a person's scan asked (`_queue_history`): its wallets go in
    the backfill's scan line rather than under the background cap.

    Returns the ranked rows and the counts, and writes both.
    """
    started = time.time()
    stages: dict = {}
    rows: list = []

    seen = []
    for h in (holders or [])[:MAX_HOLDERS]:
        addr = (h.get("address") or h.get("owner") or h.get("wallet") or "")
        if not addr:
            continue
        seen.append({"wallet": norm_address(chain, addr),
                     "labels": h.get("labels") or [],
                     "token_metrics": {
                         "usd": h.get("usd"), "qty": h.get("qty"),
                         "share_pct": h.get("pct"), "rank": h.get("rank"),
                         # Named `basis` for the same reason data/followup.py
                         # carries one: a holdings figure read from a holder
                         # list is a position, not a realised outcome.
                         "basis": "holder_list",
                         "scan": h.get("scan") or {}}})
    stages["stage1_holders"] = len(seen)

    # STAGE 2 -- free exclusions. No fetch, no score, no query.
    survivors = []
    for s in seen:
        hit = _free_exclusion(chain, s["wallet"], s["labels"])
        if hit:
            code, reason, conf = hit
            rows.append({**s, "excluded": True, "exclusion_code": code,
                         "exclusion_reason": reason,
                         "exclusion_confidence": conf})
        else:
            survivors.append(s)
    stages["stage2_free_excluded"] = len(seen) - len(survivors)

    # STAGE 3 -- scored exclusions, from rows already stored. One query.
    addrs = [s["wallet"] for s in survivors]
    scores = _stored_scores(chain, addrs)
    still = []
    for s in survivors:
        hit = _scored_exclusion(scores.get(s["wallet"], {}))
        if hit:
            code, reason, conf = hit
            rows.append({**s, "excluded": True, "exclusion_code": code,
                         "exclusion_reason": reason,
                         "exclusion_confidence": conf,
                         "bot_score": (scores.get(s["wallet"], {})
                                       .get("bot", {}) or {}).get("score")})
        else:
            still.append(s)
    stages["stage3_scored_excluded"] = len(survivors) - len(still)

    # STAGE 3b -- dust with no cohort signal. Excluded, and said.
    kept = []
    for s in still:
        s["cohorts"] = [name for name, labels in COHORT_LABELS
                        if labels & set(s.get("labels") or [])]
        _tier = size_tier(s["token_metrics"])
        if _tier:
            s["cohorts"].append(_tier[0])
        usd = s["token_metrics"].get("usd")
        if usd is not None and float(usd) < DUST_USD and not s["cohorts"]:
            rows.append({**s, "excluded": True, "exclusion_code": LOW_DATA,
                         "exclusion_reason": f"dust holding (${float(usd):.2f}) "
                                             "with no cohort signal",
                         "exclusion_confidence": "high"})
        else:
            kept.append(s)
    stages["stage3_dust_excluded"] = len(still) - len(kept)
    still = kept

    # STAGE 3c -- notable or not, by the one rule (`category_of`): a
    # freshie, a dormant wallet, or $20K+ (RICH_USD) in the wallet, the
    # holding or stablecoins. Everything else was READ and is recorded as
    # such -- not a candidate, never enriched, costs nothing further.
    for s in still:
        s["notable_because"] = notable_reason(s["cohorts"], s["token_metrics"])
        if not s["notable_because"]:
            rows.append({**s, "excluded": True, "exclusion_code": NOT_NOTABLE,
                         "exclusion_reason": "not a top wallet: under $20K in "
                                             "the wallet, stablecoins and any "
                                             "holding, and not a freshie or "
                                             "dormant wallet",
                         "exclusion_confidence": "none"})
    notable = [s for s in still if s["notable_because"]]
    stages["stage3_not_notable"] = len(still) - len(notable)

    # STAGE 4 -- deep profile for the NOTABLE ones only: cohort members first
    # (round-robin across cohorts, largest position first within one), then
    # those the scanner flagged without a cohort label. Nothing is profiled
    # merely for holding a lot of the token.
    by_size = sorted(notable, key=lambda s: -(s["token_metrics"].get("usd") or 0))
    queues = [[s for s in by_size if name in s["cohorts"]]
              for name in [n for n, _ in COHORT_LABELS] + list(TIER_COHORTS)]
    deep, picked = [], set()
    while len(deep) < max_deep and any(queues):
        for q in queues:
            while q and q[0]["wallet"] in picked:
                q.pop(0)
            if q and len(deep) < max_deep:
                s = q.pop(0)
                s["selected_because"] = s["cohorts"]
                deep.append(s)
                picked.add(s["wallet"])
    for s in by_size:
        if len(deep) >= max_deep:
            break
        if s["wallet"] not in picked:
            s["selected_because"] = s.get("notable_because") or ["top wallet"]
            deep.append(s)
            picked.add(s["wallet"])
    thin = [s for s in by_size if s["wallet"] not in picked]
    stages["stage4_deep"] = len(deep)
    stages["selection"] = ("whales ($100K+), rich ($20K-$100K), dormant and "
                           "fresh wallets -- in the wallet, stablecoins or any "
                           "holding; everything else under $20K is discarded")
    stages["cohorts_found"] = {name: sum(1 for s in still if name in s["cohorts"])
                               for name in [n for n, _ in COHORT_LABELS]
                               + list(TIER_COHORTS)}
    stages["categories_found"] = {
        c: sum(1 for s in still if category_of(s["cohorts"], s["token_metrics"]) == c)
        for c in CATEGORY_ORDER}

    obs = _observation_stats(chain, [s["wallet"] for s in deep])
    entries = _entries(chain, [s["wallet"] for s in deep])

    from intel import trust as _trust
    from intel import discovery as _discovery
    from . import wallet_intel as _wi

    for s in deep:
        w = s["wallet"]
        # Why it surfaced, stored WITH the row: the cohorts it belongs to and
        # the scanner's own reasons -- the same words the Telegram card uses.
        s["token_metrics"]["categories"] = s.get("cohorts") or []
        s["token_metrics"]["category"] = category_of(s.get("cohorts"), s["token_metrics"])
        s["token_metrics"]["selected_because"] = s.get("selected_because") or []
        o = obs.get(w, {})
        stats = _assemble(w, o, entries, scores.get(w, {}), s["token_metrics"])
        a = _alpha.score(stats)
        # The CANONICAL stats readers, not a shape assembled here. Trust wants
        # `unique_tokens`, `closed_positions`, `trades`, `tx_count`; an earlier
        # draft passed `tokens` and `observations` and nothing else, which left
        # trust below MIN_MEASURABLE and returned None for every wallet on
        # every run. Two shapes for one scorer is the drift services/ exists to
        # prevent, so the price of correctness here is the reads below --
        # bounded by MAX_DEEP and measured in the test rather than assumed.
        t = _trust.score(_wi.trust_stats(chain, w))
        d = _discovery.score(_wi.discovery_stats(chain, w))
        # Direct attribute access, NOT getattr with a default. Trust and
        # Discovery both expose `.value`; an earlier draft read `.score` and
        # getattr turned that typo into a permanent None -- every wallet
        # unscored, no error, and a column of dashes that looks like missing
        # data rather than a bug.
        trust_value, discovery_value = t.value, d.value

        # An automation veto inside alpha is an exclusion here too, so the two
        # cannot disagree about the same wallet.
        if a.excluded:
            rows.append({**s, "excluded": True, "exclusion_code": BOT,
                         "exclusion_reason": a.exclusion_reason,
                         "exclusion_confidence": "high",
                         "bot_score": stats.get("bot_score"),
                         "mm_score": stats.get("mm_score")})
            continue

        early = stats["_early"]
        label = _alpha.label(a, trust_value)
        rows.append({
            **s, "excluded": False,
            "alpha_quality": a.score,
            "discovery_score": discovery_value,
            "trust_score": trust_value,
            "early_entry": early.score,
            "wallet_quality": stats.get("smart_money"),
            "bot_score": stats.get("bot_score"),
            "mm_score": stats.get("mm_score"),
            "label": label,
            "sample_size": stats["observations"],
            "data_quality": a.confidence,
            "performance": {
                "graded": stats["graded"], "tokens": stats["tokens"],
                "observations": stats["observations"],
                # Named for what it is. These describe how the TOKENS moved
                # after this wallet bought, not what the wallet realised.
                "signal_win_rate": stats["win_rate"],
                "median_signal_roi": stats["median_roi"],
                "best_signal_roi": stats["best_single"],
                "worst_drawdown": stats["drawdown_pct"],
                "basis": "signal_outcome",
                "realised_usd": None,
                "realised_basis": "no sell is ingested yet — unknown, not zero",
                "worth_usd": stats.get("worth_usd"),
                "observed_capital": stats.get("observed_capital"),
                "first_seen": stats.get("first_seen"),
                "last_seen": stats.get("last_seen"),
            },
            "early": {**early.as_dict(), "timing": stats["_timing"],
                      "rates": stats["_entry_stats"]},
            "evidence": {"alpha": a.evidence, "cautions": a.cautions,
                         "missing": a.missing,
                         "early": early.evidence,
                         # Trust names its supporting facts `why`;
                         # Discovery names its `evidence`. Read as they are
                         # rather than normalised, so neither is silently empty.
                         "trust": t.why, "trust_cautions": t.cautions,
                         "discovery": d.evidence},
        })

    # Everything past the deep cap is reported as UNRANKED rather than dropped
    # -- SS20 forbids silently hiding wallets, and "we did not look at this
    # one" is a different statement from "we looked and it was poor".
    for s in thin:
        rows.append({**s, "excluded": True, "exclusion_code": NOT_PROFILED,
                     "exclusion_reason": f"notable, but outside the {max_deep} "
                                         "profiled this run",
                     "exclusion_confidence": "none"})
    stages["stage4_skipped"] = len(thin)

    # STAGE 5 -- rank and persist.
    rows.sort(key=_rank_key)
    rank = 0
    for r in rows:
        if not r.get("excluded"):
            rank += 1
            r["rank"] = rank
    # §21. "Not excluded" is not the same as "usable".
    #
    # `qualified` counted every wallet that survived the exclusion filters,
    # INSUFFICIENT DATA ones included -- so a wallet nothing could be
    # established about was counted beside a proven one, and the headline
    # number meant "we looked at these and did not reject them" while being
    # read as "these are good". The three below say which is which, and a
    # low-sample wallet can never again be mistaken for a proven one by
    # reading a count.
    def keep(r):
        return not r.get("excluded")

    def thin(r):
        return r.get("label") == INSUFFICIENT

    def filtered(r):
        return r.get("excluded") and r.get("exclusion_code") not in (
            NOT_NOTABLE, NOT_PROFILED)

    counts = {
        "analysed": len(rows),
        # A filter's rejections only (exchange, pool, bot, dust...). "Read,
        # not notable" is its own count, never folded in here.
        "excluded": sum(1 for r in rows if filtered(r)),
        # Kept, because it is a stored column and old rows mean what they
        # meant when they were written. It is no longer the headline.
        "qualified": sum(1 for r in rows if keep(r)),
        "usable": sum(1 for r in rows if keep(r) and not thin(r)),
        "needs_evidence": sum(1 for r in rows if keep(r) and thin(r)),
        "high_confidence": sum(1 for r in rows if keep(r)
                               and (r.get("label") in ("ELITE", "STRONG"))),
        # Part 42: what was read against what exists, and who was found. The
        # holder list a scanner hands over can be longer than MAX_HOLDERS;
        # "remaining" is everything nobody looked at closely this run.
        "holders_available": len(holders or []),
        "holders_read": stages["stage1_holders"],
        "candidates": len(still),
        "whales": stages["cohorts_found"]["whale"],
        "freshies": stages["cohorts_found"]["freshie"],
        "dormants": stages["cohorts_found"]["dormant"],
        "early_buyers": stages["cohorts_found"]["early_buyer"],
        "cluster_participants": stages["cohorts_found"]["cluster"],
        # stage4_skipped, not len(thin): `thin` is rebound to a helper above.
        "remaining": (max(0, len(holders or []) - stages["stage1_holders"])
                      + stages["stage4_skipped"]),
        "notable": len(notable),
        "enriched": stages["stage4_deep"],
        "not_notable": stages["stage3_not_notable"],
    }
    stages.update(extra_stages or {})
    stages["stage5_ranked"] = counts["usable"]

    counts["history_queued"] = stages["history_queued"] = (
        _queue_history(chain, run_id, rows, scan) if queue_history else 0)
    saved = _persist(run_id, chain, rows)
    if rows and saved < len(rows):
        # A STORE THAT DID NOT TAKE THE WALLETS IS NOT A FINISHED SCAN
        # (Track D, 2026-10-14: "persistence failures (the run could not be
        # saved) ... never read as success"). `_persist` is @safe and
        # returned how many rows landed, and nobody read it: a full volume
        # finished the run DONE / COMPLETE over a wallet table with nothing
        # in it -- "0 top wallets" said about a token we never saved, and
        # the newest "done" run stood in front of the last good result.
        # FAILED, so it never replaces one (`_contract_groups`), retryable.
        from services import scan_outcome as _SO
        oc = _SO.outcome(_SO.NOT_SAVED,
                         f"{len(rows) - saved} of {len(rows)} wallets read "
                         f"could not be written to the store")
        stages["outcome"] = oc
        finish_run(run_id, counts=counts, stages=stages, status=FAILED,
                   error=oc["why"],
                   duration_ms=int((time.time() - started) * 1000))
        return {"run_id": run_id, "counts": counts, "stages": stages,
                "rows": rows, "outcome": oc}
    finish_run(run_id, counts=counts, stages=stages,
               duration_ms=int((time.time() - started) * 1000))

    # And the permanent record. A discovery is a discovery in exactly the
    # sense an alert is -- it is why RayTrack knows this wallet -- so the
    # qualified ones enter the registry and outlive the token being unwatched
    # (SS23, SS47).
    #
    # WITH ITS PROVENANCE. These rows used to carry the token and a score and
    # nothing else: no run, no Telegram-or-dashboard, no category, no labels
    # -- so a sighting could not be joined back to the run that made it, and
    # "seen as a dormant whale on a Telegram /scan" was unanswerable from the
    # one table built to answer it. `evidence` carries it (the observation
    # schema has no columns for it and is not this module's to change).
    run_row = _run_provenance(run_id)
    for r in rows:
        if r.get("excluded"):
            continue
        registry.observe(chain, r["wallet"], source=registry.WALLET_DISCOVERY,
                         token=token, symbol=symbol,
                         signal_score=r.get("alpha_quality"),
                         worth_usd=(r.get("performance") or {}).get("worth_usd"),
                         token_context=token_context or {},
                         evidence=discovery_provenance(r, run_id, run_row))
    # NO CANDIDATE IS MADE HERE (the 2026-10-09 brief). Being a top holder
    # of three scanned tokens made a wallet a candidate with no record at
    # all; whether a found wallet is GOOD is now its own verdict, judged
    # once its history lands (`wallet_backfill._verdict_after`), and the
    # Good wallets tab is the shortlist.
    return {"run_id": run_id, "counts": counts, "stages": stages, "rows": rows}


@safe({})
def _run_provenance(run_id: int) -> dict:
    """Who asked for the run, read once per run rather than per wallet."""
    return engine.one(
        "SELECT COALESCE(source,'DASHBOARD') AS source, telegram_id, chat_id, "
        "chat_type FROM discovery_runs WHERE id=?", (run_id,)) or {}


def discovery_provenance(row: dict, run_id: int, run_row: dict | None) -> dict:
    """What a Discovery sighting carries so it stays joinable to its run.

    `run_id` is the join; `scan_source` (TELEGRAM / DASHBOARD) and the chat
    say who asked; `category`, `groups`, `cohorts` and `selected_because`
    say what the wallet was taken for; `labels` are the scanner's own; and
    `position_usd`/`share_pct`/`rank` are the token context AT THE SCAN --
    the holding, never the wallet's entry. `label` is the alpha verdict.
    Nothing is defaulted: a missing value is absent, not zero.
    """
    tm = row.get("token_metrics") or {}
    cat = tm.get("category") or category_of(row.get("cohorts"), tm)
    out = {"run_id": run_id,
           "scan_source": (run_row or {}).get("source"),
           "telegram_id": (run_row or {}).get("telegram_id"),
           "chat_id": (run_row or {}).get("chat_id"),
           "category": cat,
           "groups": groups_of(cat),
           "cohorts": list(row.get("cohorts") or []),
           "selected_because": list(row.get("selected_because")
                                    or row.get("notable_because") or []),
           "labels": list(row.get("labels") or []),
           "label": row.get("label"),
           "rank": row.get("rank"),
           "position_usd": tm.get("usd"),
           "share_pct": tm.get("share_pct"),
           "holder_rank": tm.get("rank")}
    return {k: v for k, v in out.items() if v not in (None, [], "")}


def _queue_history(chain: str, run_id: int, rows: list,
                   scan: bool = False) -> int:
    """Queue bounded history reads for the run's top wallets. Returns how
    many were queued. Never raises: discovery works without a backfill.

    `scan` (a /scan, or a person's Discovery run) puts them in the backfill's
    scan line: past the background cap, newest scan first, inside the line's
    own ceiling (`wallet_backfill.request`). A bulk re-scan from the queue
    passes False and stays under the cap."""
    try:
        from services import wallet_backfill as _bf
    except Exception:                                        # noqa: BLE001
        return 0
    if chain not in _bf.CHAINS:
        return 0
    kept = [r for r in rows if not r.get("excluded")]

    def size(r):
        tm = r.get("token_metrics") or {}
        sc = tm.get("scan") or {}
        return max(float(tm.get("usd") or 0), float(sc.get("worth_usd") or 0))

    def dormant(r):
        # Said here, not looked up: this runs BEFORE the run's sightings
        # are written, so the registry does not know yet what this run saw.
        tm = r.get("token_metrics") or {}
        cat = tm.get("category") or category_of(r.get("cohorts"), tm)
        return "dormant" in groups_of(cat)

    n = 0
    for r in sorted(kept, key=size, reverse=True)[:discovery_backfill_cap()]:
        try:
            got = _bf.request(chain, r["wallet"],
                              priority=DISCOVERY_BACKFILL_PRIORITY,
                              reason=f"discovery run #{run_id}",
                              requested_by="discovery",
                              dormant=dormant(r) or None, scan=scan)
            if got.get("state") in (_bf.QUEUED, _bf.RUNNING):
                n += 1
        except Exception:                                    # noqa: BLE001
            continue
    return n


@safe(0)
def _persist(run_id: int, chain: str, rows: list) -> int:
    """Write every wallet, qualified and excluded alike.

    ON CONFLICT DO NOTHING on (run_id, chain, wallet): a run is a snapshot and
    re-running the analyser over the same run must not double its rows. A NEW
    analysis gets a NEW run (SS25), which is what keeps both results.
    """
    n = 0
    for r in rows:
        ok = engine.execute(
            "INSERT INTO discovery_wallets(run_id,chain,wallet,rank,"
            "discovery_score,alpha_quality,trust_score,early_entry,"
            "wallet_quality,bot_score,mm_score,excluded,exclusion_code,"
            "exclusion_reason,exclusion_confidence,classification,label,"
            "sample_size,data_quality,token_metrics,performance,early,"
            "evidence,observed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (run_id,chain,wallet) DO NOTHING",
            (run_id, chain, r["wallet"], r.get("rank"),
             r.get("discovery_score"), r.get("alpha_quality"),
             r.get("trust_score"), r.get("early_entry"),
             r.get("wallet_quality"), r.get("bot_score"), r.get("mm_score"),
             1 if r.get("excluded") else 0, r.get("exclusion_code"),
             r.get("exclusion_reason"), r.get("exclusion_confidence"),
             r.get("classification"), r.get("label"), r.get("sample_size"),
             r.get("data_quality"),
             engine.encode(r.get("token_metrics")),
             engine.encode(r.get("performance")),
             engine.encode(r.get("early")), engine.encode(r.get("evidence")),
             _now()), write=True)
        n += 1 if ok else 0
    return n


# ------------------------------------------------------------- reading --

@safe(None)
def run(run_id: int, *, with_top_traders: bool = False,
        with_check: bool = True) -> dict | None:
    """One run row. `with_top_traders` adds the run's linked top-30 walk
    (`top_traders_of`) -- the run page's payload; the routes that only ask
    "does this run exist" leave it off and pay nothing for it.
    `wallet_check` is the run's wallet check (`run_check`); None when it
    could not be read, which never costs the run itself."""
    r = engine.one("SELECT * FROM discovery_runs WHERE id=?", (run_id,))
    if not r:
        return None
    r["token_context"] = engine.decode(r.get("token_context"))
    r["stages"] = engine.decode(r.get("stages"))
    if not r.get("symbol"):
        from services import query_service as _qs
        r["symbol"] = (_qs.token_labels([(r["chain"], r["token"])])
                       .get((r["chain"], r["token"])) or {}).get("symbol")
    # WHAT KIND OF RUN THIS IS (the 2026-10-10 report). A top-traders walk
    # opened as if it were a holder scan read "68 holders read, and none is
    # a top wallet" -- 68 was the TRADERS it saw -- with no way back to the
    # scan that asked for it. The page heads a walk as a walk, links its
    # scan (`asked_by_run`, from the walk's own context), and its counts are
    # traders seen / with a P&L / ranked (`walk_counts`).
    if (r.get("source") or "").upper() == _WALK_SOURCE:
        r["kind"] = TOP_TRADERS_WALK
        ctx = r["token_context"] if isinstance(r["token_context"], dict) else {}
        r["asked_by_run"] = _asked_by(ctx.get("discovery_run_id"))
        r["walk_counts"] = _walk_counts(r)
    else:
        r["kind"] = HOLDER_SCAN
    # Notable holders / top traders / both (`SCAN_MODES`): what was asked.
    r["scan_mode"] = scan_mode_of_run(r)
    if with_top_traders:
        r["top_traders"] = top_traders_of(run_id, row=r)
    if r["kind"] == HOLDER_SCAN:
        # Its outcome in the one vocabulary (master prompt 2026-10-14,
        # 3.2); combined with the walk only when the walk was read.
        r["outcome"] = (run_outcome(r) if with_top_traders
                        else holder_outcome(r))
        _attach_preserved(r)
    if with_check:
        r["wallet_check"] = run_check(run_id, row=r)
    return r


#: `top_traders.RUN_SOURCE`, spelled here so reading a run needs no import
#: of the walk module.
_WALK_SOURCE = "TOPTRADERS"


def _attach_preserved(r: dict) -> None:
    """A holder scan that is NOT a result -- failed, or finished with no
    holders -- names the contract's saved one (`preserved_run_id`, the
    newest scan that read holders), and its outcome says it in one
    sentence: the page shows the saved result with this try beside it
    (Track D, 2026-10-14). A result itself gets nothing added; a complete
    one says nothing more."""
    from services import scan_outcome as SO
    oc = r.get("outcome")
    status = r.get("status")
    empty = status == DONE and r.get("holders_read") is not None \
        and int(r.get("holders_read") or 0) == 0
    if status in (FAILED, DONE) and (status == FAILED or empty):
        got = good_scans_of([(r.get("chain"), r.get("token"))])
        gid = (got or {}).get((r.get("chain"), r.get("token")))
        r["preserved_run_id"] = gid if gid and gid != int(r["id"]) else None
        if isinstance(oc, dict):
            r["outcome"] = SO.with_sentence(
                oc, preserved=(None if got is None
                               else bool(r["preserved_run_id"])))
    elif isinstance(oc, dict) and oc.get("code") not in (None, SO.COMPLETE):
        r["outcome"] = SO.with_sentence(oc)


def _asked_by(run_id) -> dict | None:
    """The holder scan a walk was asked for by: {id, source, started_at,
    status}, or None when the walk was typed (no asking run) or that run is
    gone -- a link to nothing is not drawn."""
    try:
        rid = int(run_id)
    except (TypeError, ValueError):
        return None
    r = engine.one("SELECT id, COALESCE(source,'DASHBOARD') AS source, "
                   "started_at, status FROM discovery_runs WHERE id=?", (rid,))
    return dict(r) if r else None


def _walk_counts(r: dict) -> dict:
    """A walk's own counts, in its own words: traders seen, with a P&L
    (realised, or an open bag marked at the walk's price), ranked. Each is
    None when the walk did not record it (failed, running, or walked before
    the count existed) -- not read, never 0."""
    st = r.get("stages") if isinstance(r.get("stages"), dict) else {}
    tt = st.get("top_traders") if isinstance(st.get("top_traders"), dict) \
        else {}
    ok = tt.get("state") == "OK"
    cov = tt.get("coverage") if isinstance(tt.get("coverage"), dict) else {}
    with_pnl = tt.get("measured") if ok else None
    ranked = len(tt.get("rows") or []) if ok else None
    return {
        "traders_seen": cov.get("traders") if ok else None,
        "with_pnl": with_pnl,
        "ranked": ranked,
        "realised": tt.get("realised_count"),
        "marked": tt.get("marked"),
        "strong": tt.get("strong"),
        # Traders with NO P&L at all (neither a priced result nor a priced
        # open bag). Not "not ranked": the wallets with a P&L that fell
        # below the cut are not ranked either, and are `below_cut` (the
        # review: "Not ranked 1" beside 38 with a P&L and 30 ranked).
        # `not_ranked` is the same count under its older name.
        "no_pnl": tt.get("unmeasured"),
        "not_ranked": tt.get("unmeasured"),
        # With a P&L on a position under the size floor (the Cali report):
        # counted, never ranked -- and not "below the cut" either.
        "dust": tt.get("dust"),
        "rank_min_size_usd": tt.get("rank_min_size_usd"),
        "below_cut": (with_pnl - ranked - int(tt.get("dust") or 0)
                      if with_pnl is not None and ranked is not None
                      else None),
        # What the ranking is over (`top_traders.scope_of`).
        "scope": _scope_of(cov) if ok else None,
        "realised_extra": tt.get("realised_extra"),
        "return_extra": tt.get("return_extra"),
        "pool_rule": tt.get("pool_rule") or (
            "union" if tt.get("by_total") is not None else None),
        "excluded": tt.get("excluded_count"),
        "rank_basis": tt.get("rank_basis") or ("realised" if ok else None),
    }


def _scope_of(cov: dict | None) -> dict | None:
    """`top_traders.scope_of`, imported when a walk is read (the walk
    module is not needed to read a holder scan)."""
    from services import top_traders as TT
    return TT.scope_of(cov)


#: How many good wallets a run's check names; the rest are counted. A play
#: yields a handful (the 2026-10-14 report: "2-5 good wallets" from 25 top
#: traders, "2-3" from the notable holders), so this is a ceiling, not a cut.
RUN_CHECK_NAMED = 50


def _trader_figures(x: dict | None) -> dict | None:
    """A good top trader's figures ON THE TOKEN for the run's lead section
    (Discovery's "Good wallets from this play"), from a walk's ranked row
    or a stored play row (whose extras sit in `evidence`): rank, the total
    the walk ranked by, realised and the open bag apart, return %. No
    arithmetic; an unknown stays unknown -- a sale nobody priced is
    "unknown", never "nothing realised"."""
    if not x:
        return None
    ev = x.get("evidence")
    ev = engine.decode(ev) if isinstance(ev, str) else ev
    ev = ev if isinstance(ev, dict) else {}

    def pick(k):
        return x.get(k) if x.get(k) is not None else ev.get(k)

    realised = x.get("realised_usd")
    sells = pick("sells")
    holding = (bool(x["still_holding"])
               if x.get("still_holding") is not None else None)
    state = x.get("realised_state") or (
        "realised" if realised is not None else None if sells is None
        else "unknown" if sells else "none")
    return {"rank": x.get("rank"), "total_usd": x.get("total_usd"),
            "realised_usd": realised,
            "unrealised_usd": x.get("unrealised_usd"),
            "pnl_basis": x.get("pnl_basis"),
            "return_pct": x.get("return_pct"),
            "invested_usd": x.get("invested_usd"),
            "still_holding": holding, "sells": sells,
            "realised_state": state, "realised_why": pick("realised_why"),
            "open_unmarked": bool(x.get("open_unmarked") or (
                holding and x.get("unrealised_usd") is None)),
            "unrealised_why": pick("unrealised_why"),
            "mark_usd": pick("mark_usd"), "mark_ts": pick("mark_ts"),
            "kept_for": pick("kept_for")}


@safe(None)
def run_check(run_id: int, *, row: dict | None = None) -> dict | None:
    """THE WALLET CHECK OF ONE SCAN (the 2026-10-09 brief: "now we run
    another wallet check on that once the scan of discovery is done to find
    the wallets which are good"). Stored reads only, no provider:

      found       the run's kept holders plus its token's top traders, once
      holders     kept holders (`discovery_wallets`, excluded=0)
      traders     top traders that were not also kept holders, so
                  holders + traders == found
      read        history read (COMPLETE or PARTIAL)
      waiting     queued, running, or due again after a rate limit
      failed      the read failed -- said as that, never as "not good"
      not_queued  no history read was ever queued (or a full scan line
                  dropped it before it ran) -- said as that
      judged      a stored verdict exists (`wallet_verdicts.for_alert`)
      good        on the good-wallet roster -- the Good wallets tab's rule
      good_wallets  the first RUN_CHECK_NAMED good ones, holders first

    read + waiting + failed + not_queued == found. Waiting is never "not
    good": a wallet with no verdict is unknown, not bad.

    A WALK'S OWN CHECK is its own ranked rows (the review): the token's
    traders were read through `top_traders_requests`, which only a scan's
    walk writes, so a walk typed with /toptraders read "0 found (0
    holders, 0 traders)" directly above its 30 ranked traders. A walk that
    has not finished (or failed) has no traders to check yet: None, and
    the panel is not drawn -- never 0.

    THE OUTCOME (owner, 2026-10-11: "never present empty as success; never
    call an unprocessed wallet bad"). Beside the counts:

      mode        the scan's (`scan_mode_of_run`); a walk's is "traders"
      by_role     holders / traders, INCLUSIVE (a wallet found both ways
                  counts in each): found, read, waiting, failed,
                  not_queued, judged, good, insufficient, pending
      overlap     wallets found both as a holder and as a trader
      insufficient  read with no trades + read failed + judged "NOT YET"
                  (thin data): no verdict could be made from its history
      pending     waiting + not queued + read and waiting for a verdict
      walk        the trader half's state {state, why} (`_walk_status`)
      outcome     {code, text, parts}: GOOD_FOUND > PENDING > NO_CANDIDATES
                  > INSUFFICIENT_HISTORY > NONE_HOLDERS /
                  NONE_TRADERS / NONE_BOTH (`_outcome`). Never a NONE_*
                  while anything is unprocessed."""
    r = row or engine.one("SELECT id, chain, token, source, stages FROM "
                          "discovery_runs WHERE id=?", (run_id,))
    if not r:
        return None
    chain, token = r["chain"], r["token"]
    mode = scan_mode_of_run(r)
    if (r.get("source") or "").upper() == _WALK_SOURCE:
        st = r.get("stages")
        st = st if isinstance(st, dict) else (engine.decode(st) or {})
        tt = st.get("top_traders") if isinstance(st, dict) else None
        if not isinstance(tt, dict) or tt.get("state") != "OK":
            return None
        holders = []
        ranked = sorted((x for x in tt.get("rows") or []
                         if isinstance(x, dict) and x.get("wallet")),
                        key=lambda x: (x.get("rank") is None,
                                       x.get("rank") or 0, x["wallet"]))
        all_traders = list(dict.fromkeys(x["wallet"] for x in ranked))
        trader_rows = {x["wallet"]: x for x in ranked}
        walk = {"state": "done", "why": None}
    else:
        holders = [h["wallet"] for h in engine.query(
            "SELECT wallet FROM discovery_wallets WHERE run_id=? AND chain=? "
            "AND excluded=0 ORDER BY COALESCE(rank, 999999), wallet",
            (run_id, chain)) or []]
        if mode == NOTABLE:
            # Notable holders only, as asked: the token's traders (walked
            # by some other scan) are not this run's finding.
            all_traders, walk, trader_rows = [], None, {}
        else:
            plays = _discovery_traders(chain, token)
            trader_rows = {k[1]: v for k, v in plays.items()}
            all_traders = [k[1] for k, _ in sorted(
                plays.items(), key=lambda kv: (kv[1].get("rank") is None,
                                               kv[1].get("rank") or 0,
                                               kv[0][1]))]
            walk = _walk_status(int(r["id"]), r)
    held = set(holders)
    traders = [w for w in all_traders if w not in held]
    trader_set = set(all_traders)
    found = list(dict.fromkeys(holders + traders))
    pairs = [(chain, w) for w in found]
    states = {b["wallet"]: b["state"] for b in _pairs_query(
        "SELECT chain, wallet, state FROM wallet_backfills "
        "WHERE (chain, wallet) IN ({marks})", pairs)} if pairs else {}
    n_trades = {t["wallet"]: int(t.get("n") or 0) for t in _pairs_query(
        "SELECT chain, wallet, COUNT(*) AS n FROM trades "
        "WHERE (chain, wallet) IN ({marks}) GROUP BY chain, wallet",
        pairs)} if pairs else {}
    vs = _verdict_states(pairs,
                         history={(chain, w): s for w, s in states.items()},
                         trades={(chain, w): n for w, n in n_trades.items()})
    blank = {"found": 0, "read": 0, "waiting": 0, "failed": 0,
             "not_queued": 0, "judged": 0, "good": 0, "insufficient": 0,
             "pending": 0}
    out = {"found": len(found), "holders": len(holders),
           "traders": len(traders), "read": 0, "waiting": 0, "failed": 0,
           "not_queued": 0, "judged": 0, "good": 0, "insufficient": 0,
           "pending": 0, "good_wallets": [], "mode": mode,
           "pending_by": {"waiting": 0, "awaiting": 0, "not_queued": 0},
           "overlap": len(held & trader_set),
           "by_role": {"holders": dict(blank), "traders": dict(blank)},
           "walk": walk}
    for w in found:
        st = states.get(w)
        v = vs.get((chain, w)) or {}
        state = v.get("verdict_state") or NOT_JUDGED
        if st in ("COMPLETE", "PARTIAL"):
            read_as = "read"
        elif st in ("QUEUED", "RUNNING", "RATE_LIMITED"):
            read_as = "waiting"
        elif st == "FAILED":
            read_as = "failed"
        else:
            read_as = "not_queued"
        judged = state != NOT_JUDGED
        thin = (read_as == "failed"
                or (read_as == "read" and not judged
                    and not n_trades.get(w))
                or (state == NOT_GOOD and v.get("verdict_label") == "NOT YET"))
        pending = (not judged and (read_as in ("waiting", "not_queued")
                                   or (read_as == "read"
                                       and n_trades.get(w))))
        if pending:
            out["pending_by"]["awaiting" if read_as == "read"
                              else read_as] += 1
        roles = [x for x, on in (("holders", w in held),
                                 ("traders", w in trader_set)) if on]
        for bucket in [out] + [out["by_role"][x] for x in roles]:
            if bucket is not out:
                bucket["found"] += 1
            bucket[read_as] += 1
            bucket["judged"] += int(judged)
            bucket["good"] += int(state == GOOD)
            bucket["insufficient"] += int(bool(thin))
            bucket["pending"] += int(bool(pending))
        if state == GOOD:
            # THE PLAY'S GOOD WALLETS, split the way Discovery leads with
            # them (the 2026-10-14 report): a top trader (with its P&L on
            # the token) or a notable holder (with its position). Found
            # both ways = a top trader, `also_holder`; display only.
            is_trader = w in trader_set
            out["good_wallets"].append({
                "chain": chain, "wallet": w,
                "found_as": (BOTH if w in held and is_trader
                             else HOLDER if w in held else TRADER),
                "role": "traders" if is_trader else "holders",
                "also_holder": is_trader and w in held,
                "label": v.get("verdict_label"),
                "why": v.get("verdict_reason"),
                # A member under the rule is said so beside its old reason.
                "warnings": v.get("verdict_warnings") or [],
                "trader": (_trader_figures(trader_rows.get(w))
                           if is_trader else None)})
    good_held = [g["wallet"] for g in out["good_wallets"]
                 if g["role"] == "holders"]
    if good_held and (r.get("source") or "").upper() != _WALK_SOURCE:
        # What the scan read of each good holder: its position on the token
        # and its wallet worth -- not read is None, never $0.
        marks = ",".join("?" * len(good_held))
        tms = {h["wallet"]: engine.decode(h.get("token_metrics")) or {}
               for h in engine.query(
                   "SELECT wallet, token_metrics FROM discovery_wallets "
                   f"WHERE run_id=? AND chain=? AND wallet IN ({marks})",
                   (run_id, chain, *good_held)) or []}
        for g in out["good_wallets"]:
            if g["role"] == "holders":
                tm = tms.get(g["wallet"]) or {}
                g["position_usd"] = tm.get("usd")
                g["worth_usd"] = (tm.get("scan") or {}).get("worth_usd")
    # Traders by the P&L the walk ranked by, then holders by position --
    # unknown last in each, never as $0 -- and named up to the ceiling.
    def _order(g):
        if g["role"] == "traders":
            t = g.get("trader") or {}
            v = t.get("total_usd") if t.get("total_usd") is not None \
                else t.get("realised_usd")
            return (0, v is None, -(v or 0))
        p = g.get("position_usd")
        return (1, p is None, -(p or 0))
    out["good_wallets"] = sorted(out["good_wallets"],
                                 key=_order)[:RUN_CHECK_NAMED]
    out["outcome"] = _outcome(out)
    return out


#: The trader half of a scan that could not run, by its walk state.
_WALK_UNAVAILABLE = ("unsupported", "failed", "off", "not_requested")


def _outcome(c: dict) -> dict:
    """THE ONE SENTENCE a finished check says (owner, 2026-10-11, F), from
    `run_check`'s counts: {code, text, parts}. In order:

      GOOD_FOUND        at least one wallet is on the roster (with the split
                        by role, and what is still being analysed)
      PENDING           anything waiting, never queued, read but awaiting a
                        verdict, or the walk still queued / running
      NO_CANDIDATES     nothing was found to judge
      INSUFFICIENT_HISTORY  everything found was processed, none judged
      NONE_HOLDERS / NONE_TRADERS / NONE_BOTH  everything judged, no good
                        wallet -- only now, never while one is unprocessed

    Waiting and never-queued are never counted as "not good"."""
    mode = c.get("mode") or BOTH_MODE
    walk = c.get("walk") or {}
    wstate = walk.get("state")
    roles = c.get("by_role") or {}
    hold, trad = roles.get("holders") or {}, roles.get("traders") or {}
    walk_pending = wstate in ("queued", "running")
    trader_down = (mode in (TRADERS, BOTH_MODE) and wstate in _WALK_UNAVAILABLE)
    # A FAILED walk is said by its outcome's word, never its raw exception
    # (the Track D review, D7: "top traders unavailable: HeliusError: ...");
    # its sentence is the traders section's line, the raw why folded there.
    failed_word = ((walk.get("outcome") or {}).get("label")
                   if wstate == "failed" else None)
    down_part = (("top traders unavailable: the walk failed"
                  + (f" ({failed_word})" if failed_word else ""))
                 if trader_down and wstate == "failed" else
                 f"top traders unavailable: {walk.get('why') or wstate}"
                 if trader_down else None)
    parts: list = []

    def plural(n, word):
        return f"{n} {word}{'' if n == 1 else 's'}"
    if c.get("good"):
        split = []
        if mode != TRADERS:
            split.append(f"{hold.get('good', 0)} among notable holders")
        if mode != NOTABLE and not trader_down:
            split.append(f"{trad.get('good', 0)} among top traders")
        text = f"{plural(c['good'], 'good wallet')} found"
        if split and mode == BOTH_MODE:
            text += " (" + ", ".join(split) + ")"
        if c.get("pending"):
            parts.append(f"{c['pending']} still being analysed")
        if walk_pending:
            parts.append("top traders still being walked")
        if down_part:
            parts.append(down_part)
        return {"code": "GOOD_FOUND", "text": text, "parts": parts}
    if c.get("pending") or walk_pending:
        pb = c.get("pending_by") or {}
        bits = []
        if pb.get("waiting"):
            bits.append(f"{pb['waiting']} queued for a history read")
        if pb.get("awaiting"):
            bits.append(f"{pb['awaiting']} read, waiting for a verdict")
        if pb.get("not_queued"):
            bits.append(f"{pb['not_queued']} not yet queued for a history "
                        f"read")
        if walk_pending:
            bits.append("top traders still being walked")
        if down_part:
            bits.append(down_part)
        text = (f"Analysis pending: {c['pending']} of "
                f"{plural(c['found'], 'wallet')} not judged yet"
                if c.get("pending") else
                "Analysis pending: top traders are still being walked")
        return {"code": "PENDING", "text": text, "parts": bits}
    if not c.get("found"):
        # (A traders-only scan whose walk could not run has no check at
        # all -- `run_check` answers None for an unfinished or failed walk
        # -- so the trader half's unavailability is said here as a part.)
        what = {NOTABLE: "no notable holder was kept",
                TRADERS: "the walk kept no top trader",
                BOTH_MODE: "no notable holder was kept and no top trader "
                           "was ranked"}[mode]
        if mode == BOTH_MODE and trader_down:
            what = "no notable holder was kept"
            parts.append(down_part)
        return {"code": "NO_CANDIDATES",
                "text": f"No candidate wallets: {what}", "parts": parts}
    if not c.get("judged"):
        bits = []
        if c.get("failed"):
            bits.append(f"{c['failed']} history read"
                        f"{'' if c['failed'] == 1 else 's'} failed")
        thin = (c.get("insufficient") or 0) - (c.get("failed") or 0)
        if thin > 0:
            bits.append(f"{thin} read with no trades recorded")
        if down_part:
            bits.append(down_part)
        return {"code": "INSUFFICIENT_HISTORY",
                "text": f"Insufficient history: none of the "
                        f"{plural(c['found'], 'wallet')} found could be "
                        f"judged",
                "parts": bits}
    if c.get("insufficient"):
        parts.append(f"{c['insufficient']} with insufficient or unavailable "
                     f"history")
    judged = f"{c['judged']} judged"
    if mode == NOTABLE or (mode == BOTH_MODE and trader_down):
        if down_part:
            parts.append(down_part)
        return {"code": "NONE_HOLDERS",
                "text": f"No good wallets among notable holders ({judged})",
                "parts": parts}
    if mode == TRADERS:
        return {"code": "NONE_TRADERS",
                "text": f"No good wallets from top traders ({judged})",
                "parts": parts}
    return {"code": "NONE_BOTH",
            "text": f"Neither notable holders nor top traders produced a "
                    f"good wallet ({judged})",
            "parts": parts}


def _queued_walk_why() -> str:
    """Why a queued walk is waiting, in what is TRUE now (the review: it
    always said "waiting for the walk running now", while the drain was
    paused for the used-up Helius allowance and nothing was running). The
    quota state is read, never a request (`scan_outcome.helius_block`)."""
    from services import scan_outcome as SO, top_traders as TT
    block = SO.helius_block("walk")
    if block:
        return (f"paused: {block.get('why') or 'the Helius allowance is used up'}"
                f" -- walks resume when it recovers ({block.get('env')}). "
                f"{SO.HELIUS_MESSAGE}")
    if TT.busy():
        return ("waiting for the walk running now; walks go one at a time "
                "on the Helius key the alerts use")
    return ("waiting for its turn; walks go one at a time on the Helius key "
            "the alerts use, a person's before a Rescan's")


def _walk_said(st: dict, *, scan_kept: bool = True) -> dict:
    """A walk's failure -- or a wait on the used-up Helius allowance -- in
    ONE sentence (`sentence`) with its outcome (`outcome`, the raw why only
    there, for the page's collapsed technical details). The Track D review
    (D7): the run page printed the raw why as its message -- "The walk
    failed: HeliusError: Helius 429 after retries". `scan_kept`: the scan
    that asked for the walk read its holders, and they stand."""
    from services import scan_outcome as SO
    state = st.get("state")
    kept = "This scan's holders are kept" if scan_kept else None
    if state == "failed":
        oc = SO.classify(error=str(st.get("why") or "the walk failed"))
        st["outcome"] = SO.with_sentence(oc, subject="Top-traders walk",
                                         kept=kept)
        st["sentence"] = st["outcome"]["sentence"]
    elif state == "queued":
        block = SO.helius_block("walk")
        if block:
            st["outcome"] = {**block, "sentence": (
                "Top-traders walk is waiting: the Helius allowance is used "
                "up. " + (f"{kept}. " if kept else "")
                + "It resumes by itself when the allowance recovers. Check "
                "Helius usage/quota; additional capacity or another "
                "configured key may be needed."), "severity": "critical"}
            st["sentence"] = st["outcome"]["sentence"]
    return st


def _walk_status(run_id: int, r: dict) -> dict:
    """The trader half of one holder scan, from stored rows only: {state,
    why, walk_run_id, pool} with state not_requested / queued / running /
    done / failed / unsupported / off -- a failure, or a wait on the
    allowance, also in ONE sentence (`_walk_said`). ONE reader, shared by
    the run's wallet check and its Top traders panel (`top_traders_of`)."""
    return _walk_said(_walk_status_of(run_id, r))


def _walk_status_of(run_id: int, r: dict) -> dict:
    from services import top_traders as TT, top_traders_queue as Q
    stages = r.get("stages")
    stages = stages if isinstance(stages, dict) else (engine.decode(stages)
                                                      or {})
    link = stages.get("top_traders") if isinstance(
        stages.get("top_traders"), dict) else {}
    req = Q.for_run(int(run_id)) or {}
    walk_id = req.get("walk_run_id") or link.get("run_id")
    pool = link.get("pool") if isinstance(link.get("pool"), dict) else (
        engine.decode(req.get("pool")) if req.get("pool") else None)
    out = {"walk_run_id": walk_id, "pool": pool if isinstance(pool, dict)
           else None}
    if not link and not req:
        # A run that FAILED never reached the walk (the request is made after
        # the holder read): saying "recorded before scans walked (.399)"
        # over a scan refused a second ago was false (QA, 2026-10-24). Only
        # a finished run with no link is the pre-.399 history.
        status = str(r.get("status") or "").lower()
        if status == FAILED:
            return {**out, "state": "not_requested",
                    "why": "the holder scan did not run, so its top traders "
                           "were not walked"}
        if status == RUNNING:
            return {**out, "state": "not_requested",
                    "why": "the walk is asked once the holder scan finishes"}
        return {**out, "state": "not_requested",
                "why": "this run was recorded before scans walked their "
                       "token's top traders (.399)"}
    if walk_id:
        w = engine.one("SELECT status, error, started_at FROM discovery_runs "
                       "WHERE id=?", (int(walk_id),)) or {}
        status = w.get("status") or "running"
        if status == "running" and (w.get("started_at") or 0) \
                < _now() - TT.STALE_RUNNING:
            return {**out, "state": "failed",
                    "why": "the walk stopped without finishing; ask again "
                           "to walk it"}
        state = _WALK_STATE.get(status, "running")
        return {**out, "state": state,
                "why": (w.get("error") or "the walk failed")
                if state == "failed" else None}
    state = str(req.get("state") or link.get("state") or "").upper()
    if state in (Q.QUEUED, Q.RUNNING):
        return {**out, "state": "queued",
                "position": (Q.position(req) if req.get("state") == Q.QUEUED
                             else None),
                "why": _queued_walk_why()}
    if state == TT.UNSUPPORTED:
        return {**out, "state": "unsupported", "why": link.get("why")}
    if state == "OFF":
        return {**out, "state": "off", "why": link.get("why")}
    if state == "NOT_REQUESTED":
        return {**out, "state": "not_requested", "why": link.get("why")}
    return {**out, "state": "failed",
            "why": req.get("error") or link.get("why")
            or "the request did not start"}


RUN_COLUMNS = (
    "id, chain, token, symbol, started_at, finished_at, status, analysed, "
    "excluded, qualified, usable, needs_evidence, high_confidence, "
    "duration_ms, error, COALESCE(source,'DASHBOARD') AS source, telegram_id, "
    "telegram_username, telegram_name, chat_id, chat_type, holders_read, "
    "notable, enriched, not_notable, stages")


def _run_where(chain=None, token=None, source=None, telegram_id=None,
               status=None, since=None) -> tuple[str, list]:
    where, args = [], []
    if chain:
        where.append("chain=?")
        args.append(chain)
    if token:
        where.append("token=?")
        args.append(norm_address(chain or "solana", token))
    if source:
        where.append("COALESCE(source,'DASHBOARD')=?")
        args.append(source.upper())
    else:
        # EACH SCAN ONCE (the 2026-10-09 brief). A scan's top-30 walk is
        # its own TOPTRADERS run, so Scan History listed every scan twice.
        # A walk a scan asked for (linked in `top_traders_requests`) is
        # left out by default; a typed /toptraders walk stays, the
        # TOPTRADERS source filter still lists every walk, and a walk is
        # still opened by its id (From Plays' `?run=` links).
        # A "Read the full history" walk is shown under the walk it read
        # further, never as a row of its own (its context names `deepens`);
        # and a SCAN's walk that a full read replaced -- `_relink_deepened`
        # moved every request row off it, so the first rule no longer saw
        # it, and Scan History grew a standalone walk row (the Cali review,
        # D4) -- stays out too: it was a scan's walk (its context names the
        # scan) and a FULL_HISTORY ask names it.
        where.append(
            "(COALESCE(source,'DASHBOARD')<>'TOPTRADERS' OR (NOT EXISTS "
            "(SELECT 1 FROM top_traders_requests q "
            "WHERE q.walk_run_id = discovery_runs.id) "
            "AND COALESCE(CAST(token_context AS TEXT),'') NOT LIKE ? "
            "AND NOT (COALESCE(CAST(token_context AS TEXT),'') LIKE ? "
            "AND EXISTS (SELECT 1 FROM top_traders_requests f "
            "WHERE f.discovery_run_id = discovery_runs.id "
            "AND f.origin = ?))))")
        from services.top_traders_queue import FULL_HISTORY as _FH
        args.extend(['%"deepens"%', '%"discovery_run_id"%', _FH])
        # Nor a WINNER walk (the "more wallets" review): the alpha loop's,
        # nobody asked for it, and every attempt -- failed ones too -- was a
        # "Winner excavation" row. The TOPTRADERS filter still lists it.
        from services.top_traders_queue import not_winner_walk
        nw, nw_args = not_winner_walk()
        where.append(nw)
        args.extend(nw_args)
    if telegram_id is not None:
        where.append("telegram_id=?")
        args.append(int(telegram_id))
    if status:
        where.append("status=?")
        args.append(status)
    if since:
        where.append("started_at>=?")
        args.append(int(since))
    return (("WHERE " + " AND ".join(where)) if where else ""), args


def holder_outcome(r: dict, st: dict | None = None) -> dict | None:
    """A holder scan's OWN outcome (`scan_outcome`): the stored one, or --
    for a run recorded before outcomes were stored -- read from its status
    and words, marked `derived`. None while it runs. Never COMPLETE for a
    failed run, never a failure for a done one."""
    from services import scan_outcome as SO
    st = st if isinstance(st, dict) else (engine.decode(r.get("stages")) or {})
    st = st if isinstance(st, dict) else {}
    oc = st.get("outcome")
    if isinstance(oc, dict) and oc.get("code"):
        return oc
    status = r.get("status")
    if status == DONE:
        n = r.get("holders_read")
        n = st.get("stage1_holders") if n is None else n
        base = SO.of_holders(n) if n is not None else SO.outcome(SO.COMPLETE)
        return {**base, "derived": True}
    if status == FAILED:
        return {**SO.classify(error=r.get("error") or "the scan failed"),
                "derived": True}
    return None


def run_outcome(r: dict) -> dict | None:
    """The CONTRACT's outcome on a run page: the holder scan's, combined
    with its top-traders walk (`scan_outcome.combine` -- holders read but
    the walk failed is PARTIAL, never success)."""
    from services import scan_outcome as SO
    h = holder_outcome(r, r.get("stages") if isinstance(r.get("stages"),
                                                        dict) else None)
    if h is None:
        return None
    tt = r.get("top_traders") if isinstance(r.get("top_traders"), dict) \
        else None
    # `stopped`: a finished walk a refusal cut short is PARTIAL here too,
    # as on the contract list and the job (`walk_links`).
    walk = ({"state": str(tt.get("state") or "").upper(),
             "why": tt.get("why"),
             "stopped": (tt.get("coverage") or {}).get("stopped")
             if isinstance(tt.get("coverage"), dict) else None}
            if tt else None)
    return SO.combine(h, walk)


def _shape_run(r: dict) -> dict:
    st = engine.decode(r.pop("stages", None)) or {}
    r["outcome"] = holder_outcome(r, st if isinstance(st, dict) else {})
    r["scan_mode"] = scan_mode_of_run({"source": r.get("source"),
                                       "stages": st if isinstance(st, dict)
                                       else {}})
    # Older runs predate the stored counts; their stages still say it.
    if r.get("holders_read") is None:
        r["holders_read"] = st.get("stage1_holders")
    if r.get("enriched") is None:
        r["enriched"] = st.get("stage4_deep")
    r["categories"] = st.get("cohorts_found") or None
    r["what_changed"] = st.get("diff")
    return r


@safe({"rows": [], "total": 0, "limit": 0, "offset": 0, "order": "asc"})
def runs_page(*, chain=None, token=None, source=None, telegram_id=None,
              status=None, since=None, limit: int = 10, offset: int = 0,
              order: str = "asc") -> dict:
    """One page of the ledger, with the total under the same filter.

    Ascending by default -- #1, #2, #3 -- as asked; `order=desc` for newest
    first (Scan History). One query for the page, one for the count.
    """
    clause, args = _run_where(chain, token, source, telegram_id, status, since)
    direction = "DESC" if order == "desc" else "ASC"
    rows = engine.query(
        f"SELECT {RUN_COLUMNS} FROM discovery_runs {clause} "
        f"ORDER BY id {direction} LIMIT ? OFFSET ?",
        (*args, int(limit), int(offset))) or []
    total = engine.scalar(f"SELECT COUNT(*) FROM discovery_runs {clause}",
                          tuple(args), default=0) or 0
    rows = [_shape_run(r) for r in rows]
    _name_runs(rows)
    return {"rows": rows, "total": int(total), "limit": limit,
            "offset": offset, "order": order.lower()}


def _name_runs(rows: list) -> None:
    missing = [(r["chain"], r["token"]) for r in rows if not r.get("symbol")]
    if missing:
        from services import query_service as _qs
        names = _qs.token_labels(missing)
        for r in rows:
            if not r.get("symbol"):
                r["symbol"] = (names.get((r["chain"], r["token"])) or {}).get("symbol")


def _num(v):
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


RECORD_WINDOWS = (7, 30, 120, 360)
_records_cache: dict = {}


@safe({"rows": {}, "summary": {}})
def run_records(run_id: int, days: int = 30) -> dict:
    """Each top wallet's own record over a window, and the run's totals.

    Asked with a screenshot of a run: "tell average entry of holders, all
    wallets, average exit, RPNL, UPNL, and fix the track record and
    evidence -- with a button for the last 7, 30, 120, 360 days". The track
    record column mixed a scan tally with GMGN's 30 days, and the evidence
    column said "needs evidence" on every row. Now, per wallet, from
    RayTrack's ledger of its trades (`wallet_ledger.window`): realised and
    unrealised P&L, wins and losses over the window, the entry and exit
    market cap on THIS token, and whether its history has been read. Local
    reads only; cached a minute per (run, window).
    """
    import time as _time
    days = int(days) if int(days) in RECORD_WINDOWS else 30
    key = (int(run_id), days)
    hit = _records_cache.get(key)
    age = _time.time() - hit[0] if hit else None
    if hit and age < RECORDS_TTL_S:
        return hit[1]
    # SERVED while a thread rebuilds it, and ONE build per key (.565; owner,
    # 2026-10-28: pages needing "refresh 2 times"). The build replays up to
    # 500 wallets' ledgers -- 68 s cold on production -- and the client's
    # retry after its 45 s timeout started a SECOND full build beside the
    # first. Only a key never built (or older than RECORDS_STALE_S) waits.
    if hit and age < RECORDS_TTL_S + RECORDS_STALE_S:
        _records_later(run_id, days, key)
        return hit[1]
    with _records_lock(key):
        hit = _records_cache.get(key)
        if hit and _time.time() - hit[0] < RECORDS_TTL_S:
            return hit[1]
        return _build_run_records(run_id, days, key)


#: How long a run's records are reused, and how long past that they are
#: served while a thread rebuilds them (`run_records`).
RECORDS_TTL_S = 60
RECORDS_STALE_S = 1800


def _register_records_reset() -> None:
    """Run ids restart with a fresh store (tests): its answers go with it."""
    from data import store as _store
    if _records_cache.clear not in _store.ON_RESET:
        _store.ON_RESET.append(_records_cache.clear)
_records_guard = threading.Lock()
_records_locks: dict = {}
_records_building: set = set()


def _records_lock(key) -> threading.Lock:
    with _records_guard:
        return _records_locks.setdefault(key, threading.Lock())


def _records_later(run_id: int, days: int, key) -> None:
    with _records_guard:
        if key in _records_building:
            return
        _records_building.add(key)

    def run():
        try:
            with _records_lock(key):
                _build_run_records(run_id, days, key)
        except Exception as e:                               # noqa: BLE001
            print("[discovery] background records failed", type(e).__name__)
        finally:
            with _records_guard:
                _records_building.discard(key)
    try:
        threading.Thread(target=run, name="run-records", daemon=True).start()
    except Exception:                                        # noqa: BLE001
        with _records_guard:
            _records_building.discard(key)


def _build_run_records(run_id: int, days: int, key) -> dict:
    import time as _time
    run = engine.one("SELECT chain, token FROM discovery_runs WHERE id=?", (run_id,))
    if not run:
        return {"rows": {}, "summary": {}, "days": days}
    chain, token = run["chain"], run["token"]
    # The run's top wallets by TODAY's rule, as the table lists them -- a
    # rich holder an older rule discarded is on the table, so it has a record.
    kept = results(run_id, scope="qualified", limit=500).get("rows") or []
    wallets = [r["wallet"] for r in kept]
    history = {}
    if wallets:
        marks = ",".join("?" for _ in wallets)
        history = {b["wallet"]: b for b in (engine.query(
            f"SELECT wallet, state, tx_seen FROM wallet_backfills WHERE chain=? "
            f"AND wallet IN ({marks})", (chain, *wallets)) or [])}
    from services import wallet_ledger as _wl
    since = int(_time.time()) - days * 86400
    # ONE BATCH, not one ledger per wallet. This loop called
    # `wallet_ledger.ledger` for each of up to 500 wallets, and each call is
    # five queries -- the trades, three market sources and the symbols -- so
    # filling one table was about 2,500 reads. `ledgers` makes the same reads
    # once for the whole set and hands them to the SAME accounting function,
    # so the numbers are the ones this page has always shown.
    books = _wl.ledgers(chain, [r["wallet"] for r in kept]) or {}
    rows: dict = {}
    entries, exits = [], []
    rp = up = 0.0
    rp_n = up_n = wins = graded = 0
    tok_rp = tok_up = 0.0
    tok_rp_n = tok_up_n = 0
    for r in kept:
        w = r["wallet"]
        tm = r.get("token_metrics")
        tm = (engine.decode(tm) if isinstance(tm, str) else tm) or {}
        sc = tm.get("scan") or {}
        book = books.get(_wl.norm_address(chain, w)) or {}
        win = _wl.window(book, since) if book else {}
        b = (book.get("books") or {}).get(token) or {}
        # The FIRST buy's and LAST sell's own caps -- the moments this table
        # has always meant, beside the scan's first-buy entry it falls back
        # on. `entry_market`/`exit_market` became position AVERAGES (the
        # STONK report, 2026-10-10); read here they would have changed this
        # column's meaning silently (review). An older cached book has no
        # first_buy_market, and its entry_market WAS the first buy.
        entry = (b.get("first_buy_market") or b.get("entry_market")
                 or {}).get("mcap_usd")
        entry_from = "ledger" if entry is not None else None
        if entry is None and sc.get("entry_mcap") is not None:
            entry, entry_from = sc["entry_mcap"], "scan"
        exit_ = (b.get("last_sell_market") or b.get("exit_market")
                 or {}).get("mcap_usd")
        h = history.get(w) or {}
        n_trades = len(book.get("trades") or []) if book else 0
        # What the scan itself read, for every cell the ledger cannot answer
        # yet (.186: "I need all entries filled") -- each with its source, and
        # never summed into the ledger's totals: GMGN's 30 days only in the
        # 30D window, and this token's realised/open P&L at the scan.
        tok_real = _num(sc.get("realised_usd"))
        tok_open = _num(sc.get("floating_usd"))
        if tok_open is None and _num(sc.get("net_usd")) is not None:
            tok_open = _num(sc.get("net_usd")) - (tok_real or 0.0)
        gm = None
        if days == 30 and sc.get("gmgn_win_rate") is not None:
            gm = {"win_rate": _num(sc.get("gmgn_win_rate")),
                  "tokens": sc.get("gmgn_tokens"),
                  "realised_usd": _num(sc.get("gmgn_realised_usd")),
                  "unrealised_usd": _num(sc.get("gmgn_unrealised_usd"))}
        rows[w] = {
            "realised_usd": win.get("realised_usd"),
            "unrealised_usd": win.get("unrealised_usd"),
            "win_rate": win.get("win_rate"),
            "wins": win.get("wins") or 0, "losses": win.get("losses") or 0,
            "buys": win.get("buys") or 0, "sells": win.get("sells") or 0,
            "ungraded_sells": win.get("ungraded_sells") or 0,
            "entry_mcap": entry, "entry_from": entry_from,
            "exit_mcap": exit_,
            "history": h.get("state") or "NOT_STARTED",
            "history_tx": h.get("tx_seen"),
            "ledger_trades": n_trades,
            "gmgn_30d": gm,
            "token_realised_usd": tok_real,
            "token_unrealised_usd": tok_open,
            "token_buys": sc.get("buys"), "token_sells": sc.get("sells"),
        }
        if tok_real is not None:
            tok_rp += tok_real
            tok_rp_n += 1
        if tok_open is not None:
            tok_up += tok_open
            tok_up_n += 1
        if entry is not None:
            entries.append(float(entry))
        if exit_ is not None:
            exits.append(float(exit_))
        if win.get("realised_usd") is not None:
            rp += float(win["realised_usd"])
            rp_n += 1
        if win.get("unrealised_usd") is not None:
            up += float(win["unrealised_usd"])
            up_n += 1
        wins += win.get("wins") or 0
        graded += (win.get("wins") or 0) + (win.get("losses") or 0)
    out = {"days": days, "rows": rows, "summary": {
        "wallets": len(kept),
        "avg_entry_mcap": (sum(entries) / len(entries)) if entries else None,
        "entries": len(entries),
        "avg_exit_mcap": (sum(exits) / len(exits)) if exits else None,
        "exits": len(exits),
        "realised_usd": rp if rp_n else None, "realised_wallets": rp_n,
        "unrealised_usd": up if up_n else None, "unrealised_wallets": up_n,
        "win_rate": (100.0 * wins / graded) if graded else None,
        "graded": graded,
        "read": sum(1 for x in rows.values() if x["history"] in ("COMPLETE", "PARTIAL")),
        "queued": sum(1 for x in rows.values() if x["history"] in ("QUEUED", "RUNNING")),
        # This token only, from the scan, kept apart from the ledger's totals.
        "token_realised_usd": tok_rp if tok_rp_n else None, "token_realised_wallets": tok_rp_n,
        "token_unrealised_usd": tok_up if tok_up_n else None, "token_unrealised_wallets": tok_up_n,
    }}
    _records_cache[key] = (_time.time(), out)
    if len(_records_cache) > 200:
        _records_cache.clear()
    return out


DISCOVERED_ORDERS = ("recent", "worth", "position", "trades", "realised")

#: How one run's wallets may be sorted. Lifted out of `results()` so the
#: ROUTE can publish the list and the page can offer it -- all seven were
#: implemented and the page hard-coded "rank" with no control, so six of
#: them existed only for somebody editing the URL by hand.
RESULT_ORDERS = {"rank": "rank ASC", "alpha": "alpha_quality DESC",
                 "discovery": "discovery_score DESC",
                 "trust": "trust_score DESC",
                 "early": "early_entry DESC", "sample": "sample_size DESC",
                 "bot": "bot_score ASC"}


#: How a wallet came to be in Discovery's list (.399): a top HOLDER a scan
#: kept, one of the top 30 TRADERS of a token a /scan or Discovery run had
#: walked, or both. The filter is inclusive: "holder" lists every wallet
#: found as a holder, those also found as a trader included.
HOLDER, TRADER, BOTH = "holder", "trader", "holder+trader"
#: A wallet a /watch alert named on a watched token (the 2026-10-10 report:
#: "no list of wallets which were found from /watchlist ca's which were put
#: under /watch"). Read from the permanent sightings `record.watch_alert`
#: writes (`wallet_observations`, source WATCH_ALERT) -- an alert row is
#: pruned, the sighting never is. `found_as` joins every way a wallet was
#: found with "+" in this order (holder, trader, watch): "holder+watch",
#: "trader+watch", "holder+trader+watch", "watch".
WATCH = "watch"
WATCH_SOURCE = "WATCH_ALERT"
#: Tokens named per watch row (newest first); the rest are counted.
WATCH_TOKENS_MAX = 5
#: The source / role filter (master prompt section 6: "All Wallets must
#: offer a visible source/role filter (holder / top trader / watch /
#: tracked ...)"). TRACKED is a ROLE, not a way of being found: the listed
#: wallets somebody tracks now (`personal.tracked_addresses`, read per
#: page -- tracking changes faster than the cached list), never a part of
#: `found_as`. Every tracked wallet, found or not, is on the Tracked tab.
TRACKED = "tracked"
FOUND_AS = ("all", HOLDER, TRADER, WATCH, TRACKED)
#: The ways a wallet can be found, in `found_as` order.
FOUND_PARTS = (HOLDER, TRADER, WATCH)


def found_as_of(*, holder: bool, trader: bool, watch: bool) -> str:
    """The `found_as` word for a row: its ways, in FOUND_PARTS order."""
    parts = [p for p, on in ((HOLDER, holder), (TRADER, trader),
                             (WATCH, watch)) if on]
    return "+".join(parts) or HOLDER

#: Whether a found wallet is GOOD, on ONE rule (the 2026-10-09 brief: "find
#: the wallets which are good"). GOOD is membership of the good-wallet
#: roster (`wallet_roster`), so All wallets' Good count is the Good wallets
#: tab's, never a second reading of the verdicts. NOT_GOOD has a stored
#: verdict and is not on the roster. NOT_JUDGED has no verdict yet and
#: always says why (`_not_judged_why`) -- unknown is not bad, and a failed
#: read is never a finding. REMOVED is the OWNER's act, never RayTrack's
#: judgement (the wallet-pages QA, 2026-10-15, H2): a wallet removed by hand
#: on a proven, 77%-won record read as a red "not good" and was counted
#: under Not good -- a verdict the data does not support.
GOOD, NOT_GOOD, NOT_JUDGED = "GOOD", "NOT_GOOD", "NOT_JUDGED"
REMOVED = "REMOVED"
VERDICT_FILTERS = {"good": GOOD, "not_good": NOT_GOOD,
                   "not_judged": NOT_JUDGED, "removed": REMOVED}
#: The Type filter's words -> `groups_of` groups. A dormant whale is in
#: Whales AND Dormants; a trader no scan kept as a holder has no group.
GROUP_FILTERS = {"whales": "whale", "rich": "rich", "dormants": "dormant",
                 "freshies": "freshie"}


def _not_judged_why(history: str | None, trades: int) -> str:
    """Why a found wallet has no verdict yet, from its backfill state. A
    read that failed says so, never "no record"; a wallet with no read yet
    says that, never "no trades"."""
    if history == "FAILED":
        return "history read failed"
    if history in ("COMPLETE", "PARTIAL"):
        return ("history read, waiting for its verdict" if trades else
                "history read, no trades recorded")
    return "history not read yet"


def _pairs_query(sql: str, pairs: list, size: int = 400) -> list:
    """`sql` with one `{marks}` slot for `(chain, wallet) IN (...)`, run in
    chunks: a holder list and thirty traders per walked token, every one of
    them, is past what one statement should bind."""
    out: list = []
    for i in range(0, len(pairs), size):
        part = pairs[i:i + size]
        marks = ",".join("(?,?)" for _ in part)
        out += engine.query(sql.format(marks=marks),
                            tuple(x for p in part for x in p)) or []
    return out


def _discovery_trader_rows(chain: str | None,
                           tokens: list | None = None) -> list:
    """Every trader PLAY (one row per wallet per token) of the tokens a
    Discovery request walked -- `_discovery_traders`' one query, its rule
    in its docstring. `tokens` narrows it (one run's token, or a page of
    contracts batched: `_attach_found_counts`)."""
    from services.top_traders_queue import ALL_WALLETS_ORIGINS
    where = ["p.source=?", "p.role=?"]
    args: list = ["TOP_TRADERS", "trader"]
    if chain:
        where.append("p.chain=?")
        args.append(chain)
    toks = [t for t in (tokens or []) if t]
    if tokens is not None:
        if not toks:
            return []
        where.append("p.token IN (" + ",".join("?" * len(toks)) + ")")
        args.extend(toks)
    likes = " OR ".join("CAST(token_context AS TEXT) LIKE ?"
                        for _ in ALL_WALLETS_ORIGINS)
    return engine.query(
        "SELECT p.chain, p.wallet, p.token, p.symbol, p.rank, p.realised_usd, "
        "p.unrealised_usd, p.total_usd, p.pnl_basis, p.still_holding, "
        "p.return_pct, p.invested_usd, p.strong, p.run_id, p.found_at, "
        "p.updated_at, p.evidence FROM wallet_plays p JOIN (SELECT DISTINCT chain AS qc, "
        "token AS qt FROM top_traders_requests WHERE walk_run_id IS NOT NULL "
        "UNION SELECT chain AS qc, token AS qt FROM discovery_runs WHERE "
        f"COALESCE(source,'DASHBOARD')='TOPTRADERS' AND ({likes})) "
        "q ON q.qc = p.chain AND q.qt = p.token WHERE "
        + " AND ".join(where),
        (*(f'%"{o}"%' for o in ALL_WALLETS_ORIGINS), *args)) or []


def _discovery_traders(chain: str | None, token: str | None = None) -> dict:
    """{(chain, wallet): its newest trader play} for every token a Discovery
    request (/scan or the Discovery page) had walked -- the `wallet_plays`
    rows, written by the walk; no second wallet list. Linked by TOKEN, not
    by walk id: a token walked again from /toptraders moves its plays to the
    newer walk, and they are still the traders of a token Discovery asked
    about. `token` narrows it to one run's token (`run_check`).

    A TRADERS-ONLY SCAN's walk counts too (owner, 2026-10-11: `/scan <CA>
    traders`, Discovery's "Top traders only"): it is a walk with no request
    row, asked from SCAN_TRADERS / DISCOVERY_TRADERS (its token context's
    `asked_from`), and its traders are Discovery's like a scan's. A typed
    /toptraders walk stays out, as before.

    So does a WINNER's walk (owner, 2026-10-14: "I need more wallets"): the
    excavation of a 5x+ winner ranks its top traders in the same walk that
    finds its first buyers (`wallet_import.excavate_winner`), asked from
    `top_traders_queue.WINNER` -- every origin in `ALL_WALLETS_ORIGINS`."""
    rows = _discovery_trader_rows(chain, [token] if token else None)
    out: dict = {}
    tokens: dict = {}
    for r in rows:
        key = (r["chain"], r["wallet"])
        tokens.setdefault(key, set()).add(r["token"])
        best = out.get(key)
        if best is None or ((r.get("updated_at") or 0), r.get("found_at") or 0) \
                > ((best.get("updated_at") or 0), best.get("found_at") or 0):
            out[key] = r
    for key, r in out.items():
        r["tokens"] = len(tokens.get(key) or ())
    return out


def _watch_wallets(chain: str | None) -> dict:
    """{(chain, wallet): {tokens, token_count, alerts, first_ts, last_ts}}
    for every wallet a /watch alert named -- one GROUP BY over the alert
    sightings (`ix_obs_source`), never a second wallet list. `tokens` is
    the newest WATCH_TOKENS_MAX, each with its symbol, alert count and when
    it was last seen there."""
    where, args = ["source = ?", "token IS NOT NULL"], [WATCH_SOURCE]
    if chain:
        where.append("chain = ?")
        args.append(chain)
    rows = engine.query(
        "SELECT chain, wallet, token, MAX(symbol) AS symbol, "
        "COUNT(*) AS alerts, MIN(observed_at) AS first_ts, "
        "MAX(observed_at) AS last_ts FROM wallet_observations WHERE "
        + " AND ".join(where) + " GROUP BY chain, wallet, token",
        tuple(args)) or []
    out: dict = {}
    for r in rows:
        key = (r["chain"], r["wallet"])
        x = out.setdefault(key, {"tokens": [], "alerts": 0,
                                 "first_ts": None, "last_ts": None})
        n = int(r.get("alerts") or 0)
        x["tokens"].append({"token": r["token"], "symbol": r.get("symbol"),
                            "alerts": n, "last_ts": r.get("last_ts")})
        x["alerts"] += n
        if r.get("first_ts") is not None and (
                x["first_ts"] is None or r["first_ts"] < x["first_ts"]):
            x["first_ts"] = r["first_ts"]
        if r.get("last_ts") is not None and (
                x["last_ts"] is None or r["last_ts"] > x["last_ts"]):
            x["last_ts"] = r["last_ts"]
    for x in out.values():
        x["tokens"].sort(key=lambda t: t.get("last_ts") or 0, reverse=True)
        x["token_count"] = len(x["tokens"])
        x["tokens"] = x["tokens"][:WATCH_TOKENS_MAX]
    return out


#: The verdict fields every found-wallet surface carries (`_verdict_states`).
VERDICT_FIELDS = ("verdict_state", "verdict_label", "verdict_reason",
                  "verdict_warnings", "evidence_state", "data_confidence",
                  "coverage_mode", "history_complete")
_VERDICT_COLS = ("wallet", "evidence_state", "trader_quality",
                 "data_confidence", "concerns", "why", "coverage_mode",
                 "history_complete", "follow_state", "follow_basis",
                 "follow_why", "lifetime_quality", "recent_form",
                 # `judge`'s quiet route reads them (DORMANT now, or inside
                 # the form's window, with 90 days unread).
                 "activity_state", "dormant_last_at", "assessed_at")

#: A stored verdict `judge` calls GOOD with no roster row yet: the rules
#: moved (a VERSION wave, the quiet route) and the wave or the build has not
#: reached it. Waiting, never "not good".
JOINING_ROSTER_WHY = ("good on the new rules, joining the roster at the "
                      "next pass")
#: A wallet the OWNER removed from Good Wallets (`wallet_roster_manual`):
#: whatever its verdict says, it never rejoins by itself (master prompt
#: 6.2), so it is REMOVED with this word -- never "joining the roster", and
#: never NOT_GOOD, which is a verdict RayTrack reached.
REMOVED_LABEL = "REMOVED BY YOU"
REMOVED_WHY = "removed from Good wallets by hand; it is never re-added by itself"


def _verdict_states(pairs: list, *, history: dict | None = None,
                    trades: dict | None = None) -> dict:
    """ONE ENGINE'S VIEW OF "GOOD" for found wallets (owner, 2026-10-11: "a
    wallet never gets conflicting verdicts by discovery method").
    {(chain, wallet): {verdict_state, verdict_label, verdict_reason,
    evidence_state, data_confidence, coverage_mode, history_complete}} for
    EVERY pair, from two batched reads per 400:

      GOOD        on the `wallet_roster` table (the Good wallets tab's
                  rule), label and reason the roster's own, and its
                  stored warnings (`verdict_warnings`: under the rule /
                  recent form weak -- a member stays GOOD, said beside)
      NOT_GOOD    a stored verdict, not on the roster; label and reason
                  from `wallet_roster.judge` over the stored row -- the same
                  function that decides the roster
      NOT_JUDGED  no verdict; the reason is `_not_judged_why` when the
                  caller hands the backfill `history` and `trades` counts,
                  else "not assessed yet" -- never "not good". Also a
                  verdict `judge` calls GOOD with no roster row yet
                  (`JOINING_ROSTER_WHY`): pending, never NOT_GOOD
      REMOVED     the owner removed it by hand (`REMOVED_LABEL`), whatever
                  its verdict: the owner's act, never "not good"

    The verdict is keyed (chain, wallet), so a wallet found as a holder and
    as a trader has exactly one, and every surface (All wallets, the run's
    wallet check, the walk panel) reads it through here."""
    out: dict = {}
    if not pairs:
        return out
    try:
        from services import wallet_roster as _roster
        judge, warnings = _roster.judge, _roster.warnings
        lapse = ", " + ", ".join(_roster.LAPSE_COLS)
    except Exception:                                        # noqa: BLE001
        judge = warnings = None
        lapse = ""
    # The roster row's stored warning rides with GOOD (`verdict_warnings`,
    # `wallet_roster.warnings` -- the Good table's ONE reading): a member
    # under the rule showed plain GOOD with its old reason on All wallets,
    # a play's good wallets and the walk panel (the review).
    roster = {(r["chain"], r["wallet"]): r for r in _pairs_query(
        "SELECT chain, wallet, label, reason" + lapse + " FROM wallet_roster "
        "WHERE (chain, wallet) IN ({marks})", pairs)}
    manual = {(r["chain"], r["wallet"]) for r in _pairs_query(
        "SELECT chain, wallet FROM wallet_roster_manual WHERE removed=1 "
        "AND (chain, wallet) IN ({marks})", pairs)}
    verdicts = {(r["chain"], r["wallet"]): r for r in _pairs_query(
        "SELECT chain, " + ", ".join(_VERDICT_COLS) + " FROM wallet_verdicts "
        "WHERE (chain, wallet) IN ({marks})", pairs)}
    for key in pairs:
        v = verdicts.get(key)
        g = roster.get(key)
        base = {"evidence_state": (v or {}).get("evidence_state"),
                "data_confidence": (v or {}).get("data_confidence"),
                "coverage_mode": (v or {}).get("coverage_mode"),
                "history_complete": (bool(v.get("history_complete"))
                                     if v and v.get("history_complete")
                                     is not None else None)}
        if g is None and key in manual:
            out[key] = {**base, "verdict_state": REMOVED,
                        "verdict_label": REMOVED_LABEL,
                        "verdict_reason": REMOVED_WHY}
            continue
        if g is not None:
            out[key] = {**base, "verdict_state": GOOD,
                        "verdict_label": g.get("label"),
                        "verdict_reason": g.get("reason"),
                        "verdict_warnings": (warnings(
                            {**g, "recent_form": (v or {}).get("recent_form")})
                            if warnings else [])}
            continue
        if v is not None:
            row = dict(v)
            row["concerns"] = engine.decode(row.get("concerns")) \
                if isinstance(row.get("concerns"), str) else row.get("concerns")
            if not isinstance(row.get("concerns"), list):
                row["concerns"] = []
            j = judge(row) if judge else {}
            if j.get("state") == "GOOD":
                # Good by today's rule with no roster row: between a deploy
                # and the wave or build, a quiet-route row showed NOT_GOOD
                # labelled with a good word (the review). The roster is
                # what "good" counts, so it is waiting -- never not good.
                out[key] = {**base, "verdict_state": NOT_JUDGED,
                            "verdict_label": None,
                            "verdict_reason": JOINING_ROSTER_WHY}
                continue
            out[key] = {**base, "verdict_state": NOT_GOOD,
                        "verdict_label": j.get("label"),
                        "verdict_reason": j.get("why")}
            continue
        if history is not None:
            n = int(((trades or {}).get(key) or 0))
            why = _not_judged_why(history.get(key), n)
        else:
            why = "not assessed yet"
        out[key] = {**base, "verdict_state": NOT_JUDGED,
                    "verdict_label": None, "verdict_reason": why}
    return out


@safe({"rows": [], "total": 0})
def discovered_wallets(*, chain: str | None = None, order: str = "recent",
                       limit: int = 50, offset: int = 0,
                       found_as: str | None = "all",
                       verdict: str | None = "all",
                       group: str | None = "all",
                       _fresh: bool = False) -> dict:
    """Every wallet Discovery has found, once each: the TOP holders its
    scans kept (latest run) and -- since .399 -- the top 30 traders of every
    token a /scan or Discovery run had walked, ONE row per wallet with
    `found_as` holder | trader | holder+trader.

    The Wallets page's default view. The general inventory holds every wallet
    RayTrack ever glimpsed -- 965 of them, most with one sighting and nothing
    else, so its columns were dashes. These are the ones the top-wallet rule
    kept (runs recorded under it: `notable IS NOT NULL`), with what the scan
    read, what category put them there, and what RayTrack has since learned
    of their trades. Sorted over the whole set, not the page; `found_as`
    (all / holder / trader) filters it on the server, so the pager's total
    and the export are the filtered set's.

    Each row also says whether the wallet is good (the 2026-10-09 brief):
    `verdict_state` GOOD / NOT_GOOD / NOT_JUDGED / REMOVED (see GOOD),
    `verdict_why` for a NOT_JUDGED one, and `group`, the Type groups of its
    scan-time category. `verdict` (all / good / not_good / not_judged /
    removed) and `group`
    (all / whales / rich / dormants / freshies) filter on the server like
    `found_as`. Each filter's counts are over the rows the OTHER filters
    keep (`_discovered_page`): `verdict_counts`, by `verdict_state`, under
    found-as and type -- None when found-as is TRACKED and who is tracked
    could not be read (unknown, never three zeros).

    A page (a `limit` up to `_RECORDS_PAGE_MAX`, the route's cap -- never
    the export's 5,000) also carries `win_records`: the 90D and lifetime POSITION win rate from
    the ledger now (`wallet_overview.window_records`, the Good list's and
    the wallet page's one record), so the list and the page it opens print
    one win rate.
    """
    fa = found_as if found_as in FOUND_AS else "all"
    vf = verdict if verdict in VERDICT_FILTERS else "all"
    gf = (group if group in GROUP_FILTERS
          else {v: k for k, v in GROUP_FILTERS.items()}.get(group, "all"))
    # BUILT ONCE PER WINDOW, PAGED FROM THE RESULT.
    #
    # The sort keys come out of `token_metrics`, which is JSON, so a global
    # order cannot be expressed in SQL -- the whole set has to be read,
    # decoded and sorted to answer "page 3 of worth". That is correct and
    # it is also what made this the most expensive read on the Wallets
    # page: four queries over every top wallet plus a JSON decode each,
    # repeated on every poll AND on every page turn, to change a slice.
    #
    # Thirty seconds, keyed on what changes the ORDER (chain and sort) and
    # not on what changes the slice. A new scan's wallets appear a few
    # seconds late; the alternative was rebuilding the same list for a
    # pager click.
    ck = (chain or "", order or "recent")
    if not _fresh:
        _LAST_READ[0] = time.time()
        if ck == WARM_KEY:
            _load_snapshot()
    hit = None if _fresh else _DISCOVERED_CACHE.get(ck)
    age = time.time() - hit[0] if hit else None
    # STALE WHILE IT REBUILDS (owner, 2026-10-27: All wallets sat on its
    # skeleton). The build is a dozen chunked aggregates over every found
    # wallet, and each poll after the 30 s went through all of it with
    # the viewer waiting. A list under `_DISCOVERED_STALE_S` is served at
    # once while ONE thread rebuilds it; only a cold cache waits.
    if hit and (age < _DISCOVERED_TTL or (
            age < _servable_s(ck) and _rebuild_behind(ck))):
        return {**_discovered_page(hit[1], fa, limit, offset, vf, gf),
                "chains": _discovered_chains()}
    # ONE BUILD AT A TIME (owner, 2026-10-29: "every fucking opening
    # category is slow" -- All wallets on its skeleton for minutes). Every
    # request that found the list cold built it, the page's own poll
    # included: /health caught five builds of the same list at once, each
    # 30 s+, holding all six read connections, while Good wallets waited
    # 53-105 s and the chain strip 26 s for a reader. One build runs; a
    # request arriving meanwhile waits for it and is served what it built.
    with _BUILD_LOCK:
        if not _fresh:
            hit = _DISCOVERED_CACHE.get(ck)
            if hit and time.time() - hit[0] < _servable_s(ck):
                return {**_discovered_page(hit[1], fa, limit, offset, vf, gf),
                        "chains": _discovered_chains()}
        return _build_discovered(ck, chain, order, fa, limit, offset, vf, gf)


def _build_discovered(ck: tuple, chain: str | None, order: str, fa: str,
                      limit: int, offset: int, vf: str, gf: str) -> dict:
    """The whole (chain, order) list, built, cached and paged. Called only
    under `_BUILD_LOCK` (`discovered_wallets`)."""
    where = ["d.excluded=0", "r.notable IS NOT NULL"]
    args: list = []
    if chain:
        where.append("d.chain=?")
        args.append(chain)
    clause = " AND ".join(where)
    rows = engine.query(
        f"SELECT d.chain, d.wallet, d.run_id, d.label, d.token_metrics, "
        f"d.observed_at, r.token, r.symbol, g.runs FROM discovery_wallets d "
        f"JOIN discovery_runs r ON r.id = d.run_id "
        f"JOIN (SELECT d2.chain AS gc, d2.wallet AS gw, MAX(d2.run_id) AS grid, "
        f"      COUNT(*) AS runs FROM discovery_wallets d2 JOIN discovery_runs r2 "
        f"      ON r2.id = d2.run_id WHERE d2.excluded=0 AND r2.notable IS NOT NULL "
        f"      GROUP BY d2.chain, d2.wallet) g "
        f"ON g.gc = d.chain AND g.gw = d.wallet AND g.grid = d.run_id "
        f"WHERE {clause}", tuple(args)) or []
    # The top 30 traders of every token Discovery walked (.399), merged in
    # below: one row per wallet, never a second list beside this one.
    traders = _discovery_traders(chain)
    # And every wallet a /watch alert named (the 2026-10-10 report), merged
    # the same way: one row per wallet, `found_as` saying every way.
    watched = _watch_wallets(chain)
    if not rows and not traders and not watched:
        return _discovered_page([], fa, limit, offset, vf, gf)
    pairs = list(dict.fromkeys([(r["chain"], r["wallet"]) for r in rows]
                               + list(traders) + list(watched)))
    trades = {(t["chain"], t["wallet"]): t for t in _pairs_query(
        "SELECT chain, wallet, COUNT(*) AS n, MAX(ts) AS last_ts FROM trades "
        "WHERE (chain, wallet) IN ({marks}) GROUP BY chain, wallet", pairs)}
    realised = {(p["chain"], p["wallet"]): p for p in _pairs_query(
        "SELECT chain, wallet, SUM(realised_usd) AS realised, "
        "SUM(CASE WHEN closed_ts IS NULL AND qty > 0 THEN 1 ELSE 0 END) AS open, "
        "SUM(sells) AS sells "
        "FROM positions WHERE (chain, wallet) IN ({marks}) "
        "GROUP BY chain, wallet", pairs)}
    history = {(b["chain"], b["wallet"]): b["state"] for b in _pairs_query(
        "SELECT chain, wallet, state FROM wallet_backfills "
        "WHERE (chain, wallet) IN ({marks})", pairs)}
    # The ONE verdict view (`_verdict_states`): the walk panel and a run's
    # wallet check read the same function, so "good" cannot differ by the
    # door a wallet came through.
    verdicts = _verdict_states(
        pairs, history=history,
        trades={k: int(v.get("n") or 0) for k, v in trades.items()})
    # When RayTrack first and last observed each wallet (the registry row).
    seen_at = {(w["chain"], w["address"]): w for w in _pairs_query(
        "SELECT chain, address, first_seen, last_seen FROM wallets "
        "WHERE (chain, address) IN ({marks})", pairs)}

    def ledger(key) -> dict:
        t = trades.get(key) or {}
        p = realised.get(key) or {}
        n = int(t.get("n") or 0)
        hist = history.get(key) or "NOT_STARTED"
        vs = verdicts.get(key) or {}
        state = vs.get("verdict_state") or NOT_JUDGED
        seen = seen_at.get(key) or {}
        return {
            "trades": n,
            "last_trade_ts": t.get("last_ts"),
            "realised_usd": (round(float(p["realised"]), 2)
                             if t.get("n") and p.get("realised") is not None
                             else None),
            "open_positions": p.get("open"),
            # Sales over its positions: 0 is "buys only so far" (All
            # wallets says so -- a buys-only wallet's realised is not a $0
            # outcome); None with no position row (unknown).
            "sells": (int(p["sells"]) if t.get("n") and p.get("sells")
                      is not None else None),
            "history": hist,
            "verdict_state": state,
            "verdict_why": (vs.get("verdict_reason")
                            if state == NOT_JUDGED else None),
            # The verdict's own words, passing or failing: the roster's
            # label and reason for GOOD, `wallet_roster.judge`'s for
            # NOT_GOOD, the not-judged reason otherwise.
            "verdict_label": vs.get("verdict_label"),
            "verdict_reason": vs.get("verdict_reason"),
            "verdict_warnings": vs.get("verdict_warnings") or [],
            "evidence_state": vs.get("evidence_state"),
            "data_confidence": vs.get("data_confidence"),
            "coverage_mode": vs.get("coverage_mode"),
            "history_complete": vs.get("history_complete"),
            "first_seen": seen.get("first_seen"),
            "last_seen": seen.get("last_seen"),
        }

    def trader_of(tp: dict | None) -> dict | None:
        # What the walk measured ON THAT TOKEN -- the play, never the
        # wallet's verdict (that is its own ledger's, a separate question).
        if not tp:
            return None
        ev = engine.decode(tp.get("evidence"))
        ev = ev if isinstance(ev, dict) else {}
        return {"token": tp["token"], "symbol": tp.get("symbol"),
                "rank": tp.get("rank"), "run_id": tp.get("run_id"),
                "realised_usd": tp.get("realised_usd"),
                # The rank's P&L said apart: the open bag at the walk's
                # price and the total (NULL on a play ranked by realised).
                "unrealised_usd": tp.get("unrealised_usd"),
                "total_usd": tp.get("total_usd"),
                "pnl_basis": tp.get("pnl_basis"),
                # No realised figure is "it never sold" (sells 0) or
                # "unknown" (it sold, no sale priced) -- never one word
                # for both. None on a play recorded before sells were kept.
                "sells": ev.get("sells"),
                "realised_why": ev.get("realised_why"),
                # What the open bag was valued at, and when; or why it
                # carries no mark (never valued, or retired by a later
                # walk that did not rank it).
                "mark_usd": ev.get("mark_usd"), "mark_ts": ev.get("mark_ts"),
                "still_holding": (bool(tp["still_holding"])
                                  if tp.get("still_holding") is not None
                                  else None),
                "unrealised_why": ev.get("unrealised_why"),
                "return_pct": tp.get("return_pct"),
                "invested_usd": tp.get("invested_usd"),
                "strong": bool(tp.get("strong")),
                "found_at": tp.get("found_at"), "tokens": tp.get("tokens"),
                # Provenance of the play: the scan / Discovery run that
                # asked for the walk, the door it came through, and whether
                # the walk read the token's whole history.
                "discovery_run_id": ev.get("discovery_run_id"),
                "found_via": ev.get("found_via"),
                "walk_complete": ev.get("walk_complete")}

    def watch_of(key) -> dict | None:
        # The tokens it was seen on by a /watch alert, newest first.
        return watched.get(key)

    out = []
    seen: set = set()
    for r in rows:
        tm = engine.decode(r.get("token_metrics")) or {}
        sc = tm.get("scan") or {}
        key = (r["chain"], r["wallet"])
        seen.add(key)
        tp = traders.get(key)
        because = tm.get("selected_because") or []
        cat = category_of([c for c in (tm.get("categories") or [])
                           if c in ("dormant", "freshie")], tm)
        out.append({
            "chain": r["chain"], "wallet": r["wallet"], "run_id": r["run_id"],
            "found_on": {"token": r["token"], "symbol": r["symbol"]},
            "found_at": r["observed_at"], "runs": r["runs"],
            "found_as": found_as_of(holder=True, trader=bool(tp),
                                    watch=key in watched),
            "holder_rank": tm.get("rank"),
            "trader": trader_of(tp),
            "watch": watch_of(key),
            "categories": tm.get("categories") or [],
            # The owner's category, by the one rule, whatever the run stored.
            "category": cat,
            "group": groups_of(cat),
            "because": because[0] if because else None,
            "worth_usd": sc.get("worth_usd"),
            "position_usd": tm.get("usd"),
            "stable_usd": sc.get("stable_usd"),
            **ledger(key),
            "evidence": r.get("label"),
        })
    for key, tp in traders.items():
        if key in seen:
            continue
        seen.add(key)
        # A trader no scan kept as a holder: what the holder scan reads
        # (worth, holding, stables, category) was never read for it, so
        # those are None -- not read, never $0.
        out.append({
            "chain": key[0], "wallet": key[1], "run_id": None,
            "found_on": {"token": tp["token"], "symbol": tp.get("symbol")},
            "found_at": tp.get("found_at"), "runs": 0,
            "found_as": found_as_of(holder=False, trader=True,
                                    watch=key in watched),
            "holder_rank": None,
            "trader": trader_of(tp),
            "watch": watch_of(key),
            "categories": [], "category": None, "group": [],
            "because": (f"top trader #{tp['rank']} on this token"
                        if tp.get("rank") is not None else "top trader"),
            "worth_usd": None, "position_usd": None, "stable_usd": None,
            **ledger(key),
            "evidence": None,
        })
    for key, wk in watched.items():
        if key in seen:
            continue
        # Found ONLY by a /watch alert: no holder scan read its worth and no
        # walk ranked it, so those are None -- not read, never $0. Its
        # "found on" is the token it was most recently alerted on.
        newest = (wk.get("tokens") or [{}])[0]
        n, k = wk.get("alerts") or 0, wk.get("token_count") or 0
        out.append({
            "chain": key[0], "wallet": key[1], "run_id": None,
            "found_on": {"token": newest.get("token"),
                         "symbol": newest.get("symbol")},
            "found_at": wk.get("last_ts"), "runs": 0,
            "found_as": WATCH, "holder_rank": None,
            "trader": None, "watch": wk,
            "categories": [], "category": None, "group": [],
            "because": (f"named by {n} /watch alert{'s' if n != 1 else ''}"
                        f" on {k} watched token{'s' if k != 1 else ''}"),
            "worth_usd": None, "position_usd": None, "stable_usd": None,
            **ledger(key),
            "evidence": None,
        })
    keys = {"recent": lambda x: x["found_at"] or 0,
            "worth": lambda x: x["worth_usd"],
            "position": lambda x: x["position_usd"],
            "trades": lambda x: x["trades"],
            "realised": lambda x: x["realised_usd"]}
    key = keys.get(order, keys["recent"])
    known = [x for x in out if key(x) is not None]
    unknown = [x for x in out if key(x) is None]
    known.sort(key=key, reverse=True)
    ordered = known + unknown
    built = time.time()
    _DISCOVERED_CACHE[ck] = (built, ordered)
    _FROM_DISK.discard(ck)
    if ck == WARM_KEY and built - _SNAP_SAVED[0] >= SNAPSHOT_EVERY_S:
        _SNAP_SAVED[0] = built
        from data import page_snapshots
        page_snapshots.save(SNAPSHOT_NAME, ordered, built)
    # Bounded: five chains times five orders is the whole key space, but it
    # is reachable from a query string and a cache nobody bounds is a leak.
    if len(_DISCOVERED_CACHE) > 40:
        for old in sorted(_DISCOVERED_CACHE,
                          key=lambda k: _DISCOVERED_CACHE[k][0])[:20]:
            _DISCOVERED_CACHE.pop(old, None)
    return {**_discovered_page(ordered, fa, limit, offset, vf, gf),
            "chains": _discovered_chains()}


def _discovered_chains() -> list | None:
    """The chains the WHOLE list holds a row on, from a fresh all-chain
    build (any order holds the same rows) -- the page's chain strip offers
    only those (`ChainTabs only=`). All wallets offered ETHEREUM over zero
    rows (the wallet-pages QA, 2026-10-15, L1). None when no all-chain
    build is fresh (a chain-filtered read builds only its own chain):
    unknown, so the strip hides nothing and keeps the last answer."""
    now = time.time()
    for (c, o), (at, rows) in list(_DISCOVERED_CACHE.items()):
        if c == "" and now - at < _servable_s((c, o)):
            return sorted({r["chain"] for r in rows if r.get("chain")})
    return None


def _discovered_page(ordered: list, found_as: str, limit: int,
                     offset: int, verdict: str = "all",
                     group: str = "all") -> dict:
    """One page of the ordered list under the found-as, verdict and type
    filters. The cache holds the whole ordered set per (chain, order); the
    filters are applied here, so a filter change costs no rebuild and the
    total is the filtered set's. `counts` is the whole set's, per exact
    `found_as`. The counts each filter SHOWS are over the rows the OTHER
    filters keep (the 2026-10-14 UX pass, when the page first drew them):
    `found_counts` per way found, inclusive (a holder+watch wallet counts
    once under each), and `tracked_count`, under the verdict and type
    filters; `verdict_counts` under found-as and type -- so "Good · 6"
    lists six, never the good wallets of a source the list is not showing.
    With no filter set every one of them is the whole set's."""
    counts = {HOLDER: 0, TRADER: 0, BOTH: 0}
    for x in ordered:
        fa = x.get("found_as") or HOLDER
        counts[fa] = counts.get(fa, 0) + 1
    mine = _tracked_pairs({x.get("chain") for x in ordered})
    tracked_error = None

    def by_found(x) -> bool:
        if found_as in FOUND_PARTS:
            # Inclusive: "holder" lists every wallet found as a holder,
            # those also found as a trader or by a /watch alert included.
            return found_as in (x.get("found_as") or HOLDER).split("+")
        if found_as == TRACKED:
            # Unreadable: no rows and an error (below) -- read as "nobody
            # tracks anything" this would be an empty list under a filter
            # that promised the tracked ones.
            return mine is not None and (x.get("chain"), x["wallet"]) in mine
        return True

    def by_verdict(x) -> bool:
        return (verdict not in VERDICT_FILTERS
                or x.get("verdict_state") == VERDICT_FILTERS[verdict])

    def by_group(x) -> bool:
        return (group not in GROUP_FILTERS
                or GROUP_FILTERS[group] in (x.get("group") or ()))

    if found_as == TRACKED and mine is None:
        tracked_error = ("who is tracked could not be read, so the "
                         "tracked wallets cannot be listed")
    found_counts = {p: 0 for p in FOUND_PARTS}
    verdict_counts = {GOOD: 0, NOT_GOOD: 0, NOT_JUDGED: 0, REMOVED: 0}
    tracked_n = 0
    rows = []
    for x in ordered:
        f, v, g = by_found(x), by_verdict(x), by_group(x)
        if v and g:
            for p in (x.get("found_as") or HOLDER).split("+"):
                if p in found_counts:
                    found_counts[p] += 1
            if mine is not None and (x.get("chain"), x["wallet"]) in mine:
                tracked_n += 1
        if f and g:
            st = x.get("verdict_state") or NOT_JUDGED
            verdict_counts[st] = verdict_counts.get(st, 0) + 1
        if f and v and g:
            rows.append(x)
    # How many of the listed wallets somebody tracks; None when who is
    # tracked could not be read -- unknown, never 0.
    tracked_count = None if mine is None else tracked_n
    page = [dict(x) for x in rows[offset:offset + limit]]
    # The TRACKED role on each row (the 2026-10-14 UX brief: Found as shows
    # tracked beside how it was found, and Track becomes "tracked") from the
    # same read as the chip's count; None when it could not be read --
    # unknown, never "not tracked".
    for x in page:
        x["tracked"] = (None if mine is None
                        else (x.get("chain"), x["wallet"]) in mine)
    _attach_found_from(page)
    # A PAGE asks for at most the route's cap; the export asks for 5,000
    # and never replays a ledger per row.
    records_error = (_attach_win_records(page)
                     if limit <= _RECORDS_PAGE_MAX else None)
    if found_as == TRACKED and mine is None:
        # The review (2026-10-14): every row failed `by_found`, so the
        # strip read "Good · 0 · Not good · 0 · Not judged yet · 0" beside
        # the error -- an unknown shown as zero. Unknown is None.
        verdict_counts = None
    return {"rows": page, "total": len(rows),
            "orders": list(DISCOVERED_ORDERS), "found_as": found_as,
            "found_as_options": list(FOUND_AS), "counts": counts,
            "found_counts": found_counts,
            # The role chip's count (not a way found, so not in
            # `found_counts`); None when who is tracked was unreadable.
            "tracked_count": tracked_count,
            "verdict": verdict, "verdict_options": ["all", *VERDICT_FILTERS],
            "group": group, "group_options": ["all", *GROUP_FILTERS],
            "verdict_counts": verdict_counts,
            **({"records_error": records_error} if records_error else {}),
            **({"error": tracked_error} if tracked_error else {})}


#: The win records are read for a PAGE -- the route's own cap -- never for
#: an export's 5,000 rows (a ledger replay per wallet).
_RECORDS_PAGE_MAX = 200
#: The windows the Performance cell reads: 90D, else the recorded history.
WIN_RECORD_WINDOWS = ("90d", "all")


def _attach_win_records(rows: list) -> str | None:
    """Each page row's `win_records` -- {"90d": rec, "all": rec}, the
    POSITION win rate over 90 days before NOW and over the recorded history
    -- from `wallet_overview.window_records`, the cache the Good list and
    the wallet page read (the review, 2026-10-14: the cell showed the
    verdict's STORED 90D, so a stale verdict and the page it opened gave
    two win rates for one wallet). A row with no trade reads nothing (None:
    nothing to measure); a failed batch leaves its rows None and returns
    why, once -- never "no trades"."""
    from services import wallet_overview as _wo
    by: dict = {}
    for r in rows:
        r["win_records"] = None
        if r.get("trades"):
            by.setdefault(r.get("chain") or "", []).append(r)
    error = None
    for ch, part in by.items():
        got = _wo.window_records(ch, [r["wallet"] for r in part])
        if got is None:
            error = "the win rates could not be read"
            continue
        for r in part:
            e = got.get(norm_address(ch, r["wallet"]))
            r["win_records"] = ({w: e.get(w) for w in WIN_RECORD_WINDOWS}
                                if e else None)
    return error


def _tracked_pairs(chains) -> set | None:
    """Every (chain, address) somebody tracks on the listed chains --
    `personal.tracked_addresses(chain)`, the webhook's own reader, per
    chain, because chain is part of identity (one EVM address on Base and
    on Ethereum is two wallets) -- or None when it could not be read."""
    try:
        import personal
        return {(ch, a) for ch in chains if ch
                for a in personal.tracked_addresses(ch)}
    except Exception as e:                                   # noqa: BLE001
        print("[discovered tracked]", type(e).__name__, str(e)[:100])
        return None


def _attach_found_from(rows: list) -> None:
    """Every way RayTrack found each wallet on THIS page -- the scans,
    Discovery runs and walks, each with its token, rank and run id
    (`found_from.for_wallets`, a fixed number of reads per 200 per chain).
    Page-only, never inside the cached build: a pager click reads 50
    wallets' provenance, not the whole list's. A failed read leaves
    `found_from` None (unknown), never []."""
    by: dict = {}
    for r in rows:
        by.setdefault(r.get("chain") or "solana", []).append(r["wallet"])
    got: dict = {}
    try:
        from services import found_from as _ff
        for ch, ws in by.items():
            for w, v in (_ff.for_wallets(ch, ws) or {}).items():
                got[(ch, w)] = v
        ok = True
    except Exception as e:                                   # noqa: BLE001
        print("[discovery] found_from", type(e).__name__, str(e)[:100])
        ok = False
    for r in rows:
        v = got.get((r.get("chain") or "solana", r["wallet"]))
        r["found_from"] = ((v or {}).get("entries") or []) if ok else None
        r["found_from_text"] = (v or {}).get("text") if ok else None


# The ordered list, per (chain, order). See `discovered_wallets`.
_DISCOVERED_CACHE: dict = {}
_DISCOVERED_TTL = 30.0
# How old a list may be served while a rebuild runs behind it. An hour, not
# ten minutes (2026-10-29): the owner coming back to the page after a break
# waited out a whole cold build; the copy is replaced on the page's next poll.
_DISCOVERED_STALE_S = 3600.0
_REBUILDING: set = set()
_REBUILD_LOCK = __import__("threading").Lock()
#: Held for every build of the list (`discovered_wallets`): never two at once.
_BUILD_LOCK = threading.Lock()
#: When a person last asked for the list (`keep_warm`).
_LAST_READ = [0.0]
#: The default view (every chain, newest found) is rebuilt this often while
#: the page has been read inside WARM_WHILE_READ_S, and once at boot, so
#: opening All wallets serves a built list instead of waiting for one.
WARM_EVERY_S = 240.0
WARM_WHILE_READ_S = 1800.0


#: The default view: what the boot warm-up builds and the snapshot keeps.
WARM_KEY = ("", "recent")
#: THE LAST BUILT LIST, KEPT ACROSS A RESTART (owner, 2026-10-29: "slow",
#: All wallets on its skeleton right after .569 deployed). Every release
#: empties the cache above, so the first visitor paid a 30 s+ cold build
#: while the new process's boot passes held the disk. The default list is
#: written to the store (`data.page_snapshots`) at most every
#: SNAPSHOT_EVERY_S, read once per process, and served as an OLD copy -- up
#: to SNAPSHOT_STALE_S, while one rebuild runs behind it.
SNAPSHOT_NAME = "all_wallets"
SNAPSHOT_EVERY_S = 900.0
SNAPSHOT_STALE_S = 12 * 3600.0
_FROM_DISK: set = set()
_SNAP_SAVED = [0.0]
_SNAP_LOADED = [False]


def _servable_s(ck: tuple) -> float:
    """How old a cached list may be and still be served while it rebuilds:
    a snapshot loaded at boot gets SNAPSHOT_STALE_S, a built one the usual
    `_DISCOVERED_STALE_S`."""
    return SNAPSHOT_STALE_S if ck in _FROM_DISK else _DISCOVERED_STALE_S


def _load_snapshot() -> bool:
    """Put the last saved default list in the cache, once per process and
    only when nothing newer is there. True when it loaded one."""
    if _SNAP_LOADED[0]:
        return False
    _SNAP_LOADED[0] = True
    if WARM_KEY in _DISCOVERED_CACHE:
        return False
    from data import page_snapshots
    got = page_snapshots.load(SNAPSHOT_NAME)
    if not got or not isinstance(got[1], list):
        return False
    built_at, rows = got
    if time.time() - built_at >= SNAPSHOT_STALE_S:
        return False
    _DISCOVERED_CACHE.setdefault(WARM_KEY, (built_at, rows))
    _FROM_DISK.add(WARM_KEY)
    return True


def keep_warm() -> bool:
    """Start a background rebuild of the default list when it is missing
    (a fresh process) or older than WARM_EVERY_S while somebody is using
    the page. Starts a thread and returns at once: safe on the loop. A
    fresh process first takes the saved snapshot, so the page has a list
    while the rebuild runs."""
    ck = WARM_KEY
    _load_snapshot()
    hit = _DISCOVERED_CACHE.get(ck)
    if hit and ck in _FROM_DISK:
        return _rebuild_behind(ck)
    now = time.time()
    if hit and (now - hit[0] < WARM_EVERY_S
                or now - _LAST_READ[0] > WARM_WHILE_READ_S):
        return False
    return _rebuild_behind(ck)


def expire_discovered() -> None:
    """Every cached list made due for a rebuild WITHOUT dropping it: the next
    read serves it while one rebuild runs behind. `clear()` made that read a
    cold build -- a Track or a Run check now press put the owner back on the
    skeleton for the whole build."""
    due = time.time() - _DISCOVERED_TTL - 1
    for k, (at, rows) in list(_DISCOVERED_CACHE.items()):
        _DISCOVERED_CACHE[k] = (min(at, due), rows)


def _rebuild_behind(ck: tuple) -> bool:
    """Start ONE background rebuild of (chain, order); True when one is
    running for it now. A thread that cannot start answers False, and the
    caller builds inline as before."""
    import threading
    with _REBUILD_LOCK:
        if ck in _REBUILDING:
            return True
        _REBUILDING.add(ck)

    def run():
        try:
            discovered_wallets(chain=ck[0] or None, order=ck[1], limit=1,
                               _fresh=True)
        except Exception as e:                               # noqa: BLE001
            print("[discovery] list rebuild", type(e).__name__, str(e)[:100])
        finally:
            with _REBUILD_LOCK:
                _REBUILDING.discard(ck)
    try:
        threading.Thread(target=run, name="all-wallets-rebuild",
                         daemon=True).start()
        return True
    except Exception:                                        # noqa: BLE001
        with _REBUILD_LOCK:
            _REBUILDING.discard(ck)
        return False


#: A top-traders walk's run row (`top_traders.RUN_SOURCE`). Spelled here so
#: the contract list's SQL needs no import of the walk module.
_IS_WALK = "COALESCE(source,'DASHBOARD')='TOPTRADERS'"
HOLDER_SCAN, TOP_TRADERS_WALK = "holder_scan", "top_traders_walk"

#: A FINISHED holder scan that is a RESULT: it read holders. A run recorded
#: before the counts were stored (NULL) is what it always was.
#:
#: PRESERVE OLD DATA (Track D, 2026-10-14: "a newer scan that failed or came
#: back empty because a provider refused must never replace a contract's
#: last good result on the page or in 'Previously scanned'"). A failed scan
#: never did (`status=done` only), but the EVM explorer's "returned no
#: holders -- worth asking again" is recorded DONE with no holders (a valid
#: EMPTY, by `run_pipeline`), and as the newest finished run it became the
#: contract's row: $BRETT's 50 holders replaced by "no holders" over a bad
#: minute at Blockscout. A scan with no holders never stands in front of
#: one with them; it is the contract's LAST TRY beside it
#: (`_attach_last_attempt`).
_HAS_HOLDERS = "COALESCE(holders_read, 1) > 0"


def _contract_groups(source: str | None) -> tuple[str, list]:
    """One row per (chain, token) with a finished run: `sid` its newest
    HOLDER SCAN, `wid` its newest top-traders walk, and how many of each.

    THE CONTRACT LIST IS THE HOLDER SCANS (the 2026-10-10 report: three
    contracts listed "Scans 2 · Top wallets: not ranked", and Open showed
    run #372 -- "68 holders read, and none is a top wallet"). Since .399
    every /scan asks for its token's top-30 walk, which records its OWN
    run, opened later: MAX(id) over every run picked the WALK, so the row
    had no notable count, the scan count doubled, and Open opened a page
    with no holders on it."""
    where = ["status=?"]
    args: list = [DONE]
    if source:
        where.append("COALESCE(source,'DASHBOARD')=?")
        args.append(source.upper())
    if (source or "").upper() != "TOPTRADERS":
        # A WINNER walk is not a contract anybody scanned (the "more
        # wallets" review): it added walk-only rows to the list and a walk
        # to a scanned contract's count. Asked for by name, walks are walks.
        from services.top_traders_queue import not_winner_walk
        nw, nw_args = not_winner_walk()
        where.append(nw)
        args.extend(nw_args)
    clause = " AND ".join(where)
    return (f"SELECT chain AS gc, token AS gt, "
            f"MAX(CASE WHEN {_IS_WALK} THEN NULL ELSE id END) AS sid, "
            # The newest holder scan that READ holders: what the row shows
            # (`_HAS_HOLDERS`); `sid` only when the contract has none.
            f"MAX(CASE WHEN {_IS_WALK} THEN NULL WHEN {_HAS_HOLDERS} "
            f"THEN id ELSE NULL END) AS gid, "
            f"MAX(CASE WHEN {_IS_WALK} THEN id ELSE NULL END) AS wid, "
            f"SUM(CASE WHEN {_IS_WALK} THEN 0 ELSE 1 END) AS n_scans, "
            f"SUM(CASE WHEN {_IS_WALK} THEN 1 ELSE 0 END) AS n_walks, "
            f"MAX(symbol) AS gsym "
            f"FROM discovery_runs WHERE {clause} GROUP BY chain, token"), args


@safe({"rows": [], "total": 0})
def recent_contracts(*, limit: int = 10, offset: int = 0,
                     source: str | None = None, chain: str | None = None,
                     token: str | None = None) -> dict:
    """Every contract ever scanned, ONE row each -- its latest finished
    HOLDER SCAN, newest first, with how many holder scans it had. What the
    Discovery page lists so a previous CA is one click away, without a row
    per run.

    A contract nobody holder-scanned (the Top Traders page walks one by
    itself) falls back to its newest walk and says so: `walk_only`, kind
    `top_traders_walk`, `scans` = its walks. `walks` is how many top-traders
    walks the contract had, beside its scans, never added to them."""
    groups, args = _contract_groups(source)
    # ONE CONTRACT, when asked (Track D): the page's own press reads back
    # the row it just changed -- its saved result and its last try -- with
    # the same rule as the list, never a second reading of "latest".
    pick, pick_args = "", []
    if chain and token:
        pick = " WHERE g.gc=? AND g.gt=?"
        pick_args = [chain, norm_address(chain, token)]
    rows = engine.query(
        f"SELECT {RUN_COLUMNS}, g.n_scans, g.n_walks, g.sid FROM "
        f"discovery_runs r JOIN ({groups}) g "
        f"ON r.id = COALESCE(g.gid, g.sid, g.wid){pick} "
        f"ORDER BY r.id DESC LIMIT ? OFFSET ?",
        (*args, *pick_args, int(limit), int(offset))) or []
    # Same groups, so the total is the rows' own rule: every contract once.
    total = (len(rows) if pick else
             engine.scalar(f"SELECT COUNT(*) FROM ({groups}) q", tuple(args),
                           default=0) or 0)
    out = []
    for r in rows:
        walk_only = r.pop("sid", None) is None
        n_scans, n_walks = int(r.pop("n_scans") or 0), int(r.pop("n_walks") or 0)
        r["walk_only"] = walk_only
        r["kind"] = TOP_TRADERS_WALK if walk_only else HOLDER_SCAN
        r["scans"] = n_walks if walk_only else n_scans
        r["walks"] = n_walks
        out.append(_shape_run(r))
    _name_runs(out)
    _attach_last_attempt(out)
    walks = _attach_contract_outcome(out)
    _attach_found_counts(out, walks)
    _attach_sentences(out)
    return {"rows": out, "total": int(total)}


# Why a contract row's trader count is unknown, by its walk link's state:
# a walk still going, failed, not read on the chain or not asked for has no
# count yet -- never 0 (the redesign's history table, 2026-10-15).
_TRADERS_WHY = {"QUEUED": "still being walked", "RUNNING": "still being walked",
                "FAILED": "the walk failed", "UNSUPPORTED": "not read on this chain",
                "OFF": "not asked for", "NOT_REQUESTED": "not asked for"}


def _attach_found_counts(rows: list, walks: dict | None) -> None:
    """Each contract row's `found` -- {holders, traders, good, traders_why}
    -- the counts ITS RUN'S WALLET CHECK gives (`run_check`: the kept
    holders, the token's traders unless notable holders only were asked
    for, good = on the roster over the two once), batched for the page: one
    holder read, one trader read and `_verdict_states` over every pair, so
    the history table's Traders and Good columns (the redesign brief,
    2026-10-15: "holders / traders / good counts") are the latest result's
    numbers, never a second reading of them
    (`test_redesign_discovery_history_counts_are_the_runs_wallet_check`).

    A trader count is None with its why while the walk has not answered
    (none recorded yet and the link still queued / running, failed,
    unsupported or not asked for) -- never 0. `good` is None when the
    verdict read failed -- a failed read is not "none good". A contract
    only ever walked is its walk's own check (`run_check`, rare)."""
    scans = [r for r in rows if not r.get("walk_only") and r.get("id")]
    for r in rows:
        if r.get("walk_only") and r.get("id"):
            chk = None
            try:
                chk = run_check(int(r["id"]))
            except Exception as e:                           # noqa: BLE001
                print("[discovery] found counts (walk)", type(e).__name__,
                      str(e)[:90])
            r["found"] = ({"holders": None,
                           "traders": chk["by_role"]["traders"]["found"],
                           "good": chk["good"], "traders_why": None}
                          if chk else
                          {"holders": None, "traders": None, "good": None,
                           "traders_why": "the walk has no ranked traders yet"})
    if not scans:
        return
    try:
        ids = [int(r["id"]) for r in scans]
        held: dict = {}
        for i in range(0, len(ids), 400):
            chunk = ids[i:i + 400]
            for h in engine.query(
                    "SELECT run_id, chain, wallet FROM discovery_wallets "
                    "WHERE excluded=0 AND run_id IN ("
                    + ",".join("?" * len(chunk)) + ")", tuple(chunk)) or []:
                held.setdefault(int(h["run_id"]), set()).add(
                    (h["chain"], h["wallet"]))
        want = [r for r in scans if r.get("scan_mode") != NOTABLE]
        traded: dict = {}
        if want:
            for p in _discovery_trader_rows(
                    None, sorted({r["token"] for r in want})):
                traded.setdefault((p["chain"], p["token"]), set()).add(
                    (p["chain"], p["wallet"]))
        found: dict = {}
        for r in scans:
            hs = {k for k in held.get(int(r["id"]), ()) if k[0] == r["chain"]}
            ts = (traded.get((r["chain"], r["token"]), set())
                  if r.get("scan_mode") != NOTABLE else set())
            found[int(r["id"])] = (hs, ts)
        pairs = sorted({k for hs, ts in found.values() for k in hs | ts})
        states = _verdict_states(pairs) if pairs else {}
        # WHICH of the unjudged are IN the history line (owner, 2026-10-26:
        # "are wallets not being judged and filtered out or it takes hours
        # and days"): a full line refuses a bulk scan's wallets, and those
        # were counted "waiting" beside the ones actually queued.
        unjudged = [k for k in pairs
                    if ((states.get(k) or {}).get("verdict_state")
                        or NOT_JUDGED) == NOT_JUDGED]
        in_line = {(r["chain"], r["wallet"]) for r in _pairs_query(
            "SELECT chain, wallet FROM wallet_backfills WHERE state IN "
            "('QUEUED','RUNNING','RATE_LIMITED','PARTIAL','COMPLETE') "
            "AND (chain, wallet) IN ({marks})", unjudged)} if unjudged else set()
    except Exception as e:                                   # noqa: BLE001
        print("[discovery] found counts", type(e).__name__, str(e)[:90])
        return
    for r in scans:
        hs, ts = found[int(r["id"])]
        link = (walks or {}).get(int(r["id"])) or {}
        why = None
        if r.get("scan_mode") == NOTABLE:
            why = "not asked for"
        elif not ts:
            why = _TRADERS_WHY.get(str(link.get("state") or "").upper())
        both = hs | ts
        # JUDGED vs WAITING (owner, 2026-10-25, of a page of "Good 0": "how is
        # it no scan is giving any good wallet? It should not be possible").
        # A found wallet is judged only once its history is read -- the
        # backfill's scan line, hours behind on a bulk paste -- so a bare 0
        # beside 37 unread wallets said "none good" where the truth is "not
        # checked yet". Unknown is not zero.
        waiting = sum(1 for k in both
                      if ((states.get(k) or {}).get("verdict_state")
                          or NOT_JUDGED) == NOT_JUDGED)
        r["found"] = {
            "holders": len(hs),
            "traders": None if why else len(ts),
            "good": sum(1 for k in both
                        if (states.get(k) or {}).get("verdict_state") == GOOD),
            "judged": len(both) - waiting,
            "waiting": waiting,
            # Of the waiting: never put in the history line (a full line
            # refused them) -- read later by the registry sweep, if ever.
            "not_queued": sum(1 for k in both
                              if ((states.get(k) or {}).get("verdict_state")
                                  or NOT_JUDGED) == NOT_JUDGED
                              and k not in in_line),
            "traders_why": why}


def _attach_sentences(rows: list) -> None:
    """Each row's outcomes in ONE sentence a person reads (`scan_outcome.
    sentence`: what happened, what was kept, what to do). A row IS a saved
    result, so its last try always says the saved one is preserved; its own
    outcome is said only when it is not a plain complete read."""
    from services import scan_outcome as SO
    for r in rows:
        la = r.get("last_attempt")
        if isinstance(la, dict) and la.get("outcome"):
            la["outcome"] = SO.with_sentence(la["outcome"], preserved=True)
        for k in ("outcome", "contract_outcome"):
            oc = r.get(k)
            if isinstance(oc, dict) and oc.get("code") not in (None,
                                                               SO.COMPLETE):
                r[k] = SO.with_sentence(oc, preserved=None)


@safe(None)
def good_scans_of(pairs: list) -> dict | None:
    """{(chain, token): newest holder scan that READ holders} for the
    contracts given -- the saved result a failed or empty try leaves in
    place (`_HAS_HOLDERS`). One read per 200 tokens; a contract with none is
    absent. Batched for the job's failures, single for a run page. None when
    the read failed -- a failed read is not "no saved result" (the
    sentence then says neither)."""
    out: dict = {}
    want = {(c, t) for c, t in pairs if c and t}
    toks = sorted({t for _, t in want})
    for i in range(0, len(toks), 200):
        chunk = toks[i:i + 200]
        for r in engine.query(
                "SELECT chain, token, MAX(id) AS gid FROM discovery_runs "
                "WHERE status=? AND NOT (" + _IS_WALK + ") AND "
                + _HAS_HOLDERS + " AND token IN ("
                + ",".join("?" * len(chunk)) + ") GROUP BY chain, token",
                (DONE, *chunk)) or []:
            k = (r["chain"], r["token"])
            if k in want and r.get("gid"):
                out[k] = int(r["gid"])
    return out


def _attach_contract_outcome(rows: list) -> dict:
    """Each holder-scan row's CONTRACT outcome (`scan_outcome.combine`): its
    holder read with what became of its top-traders walk -- holders read
    but the walk failed is PARTIAL, never "complete"; a walk still going is
    `pending`. One batched read (`walk_links`); a failed read attaches
    nothing and the row keeps its holder outcome, said as such."""
    from services import scan_outcome as SO
    scans = [r for r in rows if not r.get("walk_only") and r.get("outcome")]
    if not scans:
        return {}
    try:
        walks = walk_links([r["id"] for r in scans])
    except Exception as e:                                   # noqa: BLE001
        print("[discovery] contract outcome", type(e).__name__, str(e)[:90])
        return {}
    for r in scans:
        r["contract_outcome"] = SO.combine(r["outcome"], walks.get(int(r["id"])))
    # The same links say why a row's trader count is not known yet
    # (`_attach_found_counts`): one read, never a second.
    return walks


def walk_links(run_ids: list) -> dict:
    """{holder-scan run id: {state, why, walk_run_id, traders}} for the
    top-traders walks these runs asked for -- the request row's state
    (QUEUED / RUNNING / DONE / FAILED; the link on the run goes stale the
    moment the walk moves), the walk's ranked count once it finished, and
    for a run with no request row the link on the run itself (EVM ->
    UNSUPPORTED, OFF, NOT_REQUESTED, a refusal at start). Batched. The ONE
    read of "what became of a scan's walk" for the contract list and the
    Rescan job (`discovery_queue.job_status`)."""
    out: dict = {}
    ids = [int(i) for i in run_ids if i]
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        for q in engine.query(
                "SELECT discovery_run_id, state, error, walk_run_id, "
                "finished_at FROM top_traders_requests WHERE "
                "discovery_run_id IN ("
                + ",".join("?" * len(chunk)) + ")", tuple(chunk)) or []:
            out[int(q["discovery_run_id"])] = {
                "state": str(q.get("state") or ""), "why": q.get("error"),
                "walk_run_id": q.get("walk_run_id"),
                "finished_at": q.get("finished_at")}
    missing = [i for i in ids if i not in out]
    for i in range(0, len(missing), 400):
        chunk = missing[i:i + 400]
        for r in engine.query(
                "SELECT id, stages FROM discovery_runs WHERE id IN ("
                + ",".join("?" * len(chunk)) + ")", tuple(chunk)) or []:
            st = engine.decode(r.get("stages")) or {}
            link = (st.get("top_traders") if isinstance(st, dict)
                    and isinstance(st.get("top_traders"), dict) else {})
            out[int(r["id"])] = {"state": str(link.get("state") or ""),
                                 "why": link.get("why"),
                                 "walk_run_id": link.get("run_id"),
                                 "traders": None, "finished_at": None}
    wids = sorted({int(v["walk_run_id"]) for v in out.values()
                   if v.get("walk_run_id")})
    walk_rows = {}
    for i in range(0, len(wids), 400):
        chunk = wids[i:i + 400]
        # `stopped` without decoding every walk's stages (a 100-trader walk
        # is ~80 KB of JSON, and this runs on every Discovery poll): a
        # cheap text test first, the decode only for the rare walk it
        # flags. Both spellings: SQLite stores `encode`'s compact JSON,
        # Postgres' JSONB prints a space after the colon.
        for w in engine.query(
                "SELECT id, status, qualified, finished_at, CASE WHEN "
                "CAST(stages AS TEXT) LIKE ? OR CAST(stages AS TEXT) LIKE ? "
                "THEN 1 ELSE 0 END AS cut FROM discovery_runs WHERE id IN ("
                + ",".join("?" * len(chunk)) + ")",
                ('%"stopped":"%', '%"stopped": "%', *chunk)) or []:
            walk_rows[int(w["id"])] = w
    stops = _walk_stops([wid for wid, w in walk_rows.items()
                         if w.get("status") == DONE and int(w.get("cut") or 0)])
    for v in out.values():
        w = walk_rows.get(int(v["walk_run_id"])) if v.get("walk_run_id") \
            else None
        done = bool(w) and w.get("status") == DONE
        v["traders"] = (int(w["qualified"]) if done
                        and w.get("qualified") is not None else None)
        # When the walk ENDED (the request row's time; for a link with no
        # request row, the finished walk run's): the Rescan job ends on its
        # last walk (`discovery_queue.job_status`).
        if not v.get("finished_at") and done:
            v["finished_at"] = w.get("finished_at")
        # A FINISHED walk cut short by a refusal (`coverage.stopped`, which
        # only a refusal sets -- `top_traders.walk_solana`): the request
        # reads DONE, yet part of the history went unread. Said, so the
        # contract is PARTIAL (`scan_outcome.combine`), never COMPLETE, and
        # never skipped by Rescan all as "complete".
        v["stopped"] = stops.get(int(v["walk_run_id"])) if done else None
    return out


def _walk_stops(walk_ids: list) -> dict:
    """{walk run id: why it stopped} for the finished walks given whose
    coverage says a refusal cut them short. Decodes only those rows."""
    out: dict = {}
    ids = [int(i) for i in walk_ids if i]
    for i in range(0, len(ids), 200):
        chunk = ids[i:i + 200]
        for r in engine.query(
                "SELECT id, stages FROM discovery_runs WHERE id IN ("
                + ",".join("?" * len(chunk)) + ")", tuple(chunk)) or []:
            st = engine.decode(r.get("stages")) or {}
            tt = st.get("top_traders") if isinstance(st, dict) else None
            cov = tt.get("coverage") if isinstance(tt, dict) else None
            why = cov.get("stopped") if isinstance(cov, dict) else None
            if why:
                out[int(r["id"])] = str(why)
    return out


def _attach_last_attempt(rows: list) -> None:
    """A contract's NEWER holder-scan attempt that did not finish -- failed
    or still running -- as `last_attempt` {run_id, status, started_at,
    outcome}, beside the stored result the row shows (master prompt
    2026-10-14, 3.2: a truthful outcome per CONTRACT). The list is the
    newest FINISHED scan of each contract, so a rescan refused by a used-up
    Helius allowance or a timeout was invisible here: the row kept saying
    "Last scanned" with the old answer and no word that the newer read
    failed. One read for the page's contracts; a failed read attaches
    nothing (the row is still true -- it never claims a newer attempt)."""
    if not rows:
        return
    try:
        toks = sorted({r["token"] for r in rows if r.get("token")})
        low = min(int(r["id"]) for r in rows)
        # Not finished -- or finished with NO holders (`_HAS_HOLDERS`): an
        # empty answer newer than the saved result is a last try too, never
        # the row (Track D).
        found = engine.query(
            "SELECT id, chain, token, status, error, stages, started_at, "
            "finished_at, holders_read FROM discovery_runs WHERE "
            "(status<>? OR NOT (" + _HAS_HOLDERS + ")) AND id>? AND "
            "NOT (" + _IS_WALK + ") AND token IN ("
            + ",".join("?" * len(toks)) + ") ORDER BY id DESC",
            (DONE, low, *toks)) or []
    except Exception as e:                                   # noqa: BLE001
        print("[discovery] last attempt", type(e).__name__, str(e)[:90])
        return
    newest: dict = {}
    for f in found:
        newest.setdefault((f["chain"], f["token"]), f)
    for r in rows:
        f = newest.get((r.get("chain"), r.get("token")))
        if not f or int(f["id"]) <= int(r["id"]):
            continue
        r["last_attempt"] = {
            "run_id": int(f["id"]), "status": f.get("status"),
            "started_at": f.get("started_at"),
            "finished_at": f.get("finished_at"),
            "outcome": holder_outcome(f)}


@safe([])
def all_scanned_contracts(*, source: str | None = None,
                          limit: int = 5000) -> list:
    """EVERY contract the ledger holds, one row each: {chain, token, symbol}.

    The set "Queue all N" counts and the set it queued were two
    different queries. The button's N is `recent_contracts`'s total --
    DISTINCT contracts with a finished run -- and the route built its
    list from `runs_page(limit=1000)`, which is RUN rows, newest first.
    So on a ledger with more than a thousand runs, pressing a button
    labelled with every contract queued the newest thousand runs and
    silently left the oldest contracts out: the ones most worth
    re-scanning, since their reading is the stalest.

    Same groups (`_contract_groups`), same `status=DONE` filter, same
    order -- each contract by its newest HOLDER SCAN, a walk-only contract
    by its walk -- so the number on the button and the set behind it are
    one query's answer.
    """
    groups, args = _contract_groups(source)
    return engine.query(
        f"SELECT gc AS chain, gt AS token, gsym AS symbol FROM ({groups}) q "
        f"ORDER BY COALESCE(sid, wid) DESC LIMIT ?",
        (*args, max(1, int(limit)))) or []


@safe([])
def retryable_failed_contracts(*, limit: int = 5000) -> list:
    """Contracts with NO finished holder scan whose NEWEST holder scan
    FAILED with a retryable outcome (`holder_outcome`: a used-up Helius
    allowance, a rate limit, a timeout, a provider down): {chain, token,
    symbol, outcome}.

    Rescan all's other half (the review of 2026-10-14). The contract list
    is the FINISHED scans (`_contract_groups`), so a contract whose every
    scan failed -- every Solana /scan made while production's Helius
    allowance was used up -- was never revisited, and nothing picked them
    up when the quota recovered. A permanent failure (invalid address,
    unsupported chain, a key nobody set) stays out: asking again changes
    nothing. One indexed read (`ix_drun_status`); only each contract's
    newest failed row is decoded."""
    from services import scan_outcome as SO
    out = []
    for (chain, token), r in _failed_only_newest(limit=limit).items():
        oc = holder_outcome(r) or {}
        if not oc.get("retryable") or oc.get("code") in (
                SO.INVALID_ADDRESS, SO.UNSUPPORTED_CHAIN):
            continue
        out.append({"chain": chain, "token": token, "symbol": r.get("symbol"),
                    "outcome": oc.get("code")})
    return out


def _failed_only_newest(*, limit: int = 5000) -> dict:
    """{(chain, token): its NEWEST holder-scan row} for every contract with
    NO finished holder scan and none running, whose newest holder scan
    FAILED -- newest first. The ONE read of "a contract whose every scan
    failed", shared by Rescan all's other half (`retryable_failed_
    contracts`) and Needs attention (`never_read_contracts`), so the
    button's "+ N failed" and the contracts the page lists are one set."""
    done = {(r["gc"], r["gt"]) for r in engine.query(
        "SELECT DISTINCT chain AS gc, token AS gt FROM discovery_runs "
        "WHERE status=? AND NOT (" + _IS_WALK + ")", (DONE,)) or []}
    # A newer scan of it running now is the contract's latest try too: not
    # "failed" (and `create_job` skips it as being scanned).
    live = {(r["gc"], r["gt"]) for r in engine.query(
        "SELECT chain AS gc, token AS gt FROM discovery_runs WHERE status=? "
        "AND NOT (" + _IS_WALK + ")", (RUNNING,)) or []}
    # An 0x contract READ on one EVM chain is read, whatever chain an older
    # failed try was filed under. A failed /scan has no result to say its
    # chain, and before 2026-10-15 it took the Base default: ASTEROID, an
    # Ethereum token with a finished Ethereum scan, sat in Needs attention
    # as a Base contract "never read", and Rescan all queued a Base scan of
    # it (the review of the chain repair).
    from audit.chains import family as _family
    read_evm = {t for _, t in (done | live) if _family(t) == "evm"}
    newest: dict = {}
    for r in engine.query(
            "SELECT id, chain, token, symbol, status, error, stages, "
            "started_at, finished_at, COALESCE(source,'DASHBOARD') AS source "
            "FROM discovery_runs WHERE status=? AND NOT (" + _IS_WALK + ") "
            "ORDER BY id DESC", (FAILED,)) or []:
        k = (r["chain"], r["token"])
        if k in done or k in live or k in newest or r["token"] in read_evm:
            continue
        newest[k] = r
        if len(newest) >= int(limit):
            break
    return newest


#: How many never-read contracts Needs attention lists (the rest are counted).
NEVER_READ_SHOWN = 20


@safe(None)
def never_read_contracts(*, limit: int = NEVER_READ_SHOWN) -> dict | None:
    """The contracts whose EVERY holder scan failed, for Needs attention
    (the Track D review: they have no row in "Previously scanned", so the
    quota-refused /scans -- the owner's own example, "Helius quota exhausted
    ... max usage reached" -- appeared nowhere on Discovery but as "+ 2
    failed" on the Rescan all button). {rows, total, permanent}: `rows` =
    the ones a person can act on -- worth asking again, or a key to fix --
    newest first, THEN the permanent ones (a bad address, an unsupported
    chain: asking again changes nothing), each with its newest failed run
    and its outcome in ONE sentence (`preserved` False: there is no earlier
    result) and severity, up to `limit`; `total` counts them all and
    `permanent` the second kind. Listed, never only counted: the page's
    severity tiles count what it lists, and a count beside them that
    included a listed contract twice disagreed with them (the QA pass).
    None when the read failed -- a failed read is not "nothing failed"."""
    from services import scan_outcome as SO
    act, perm = [], []
    for (chain, token), r in _failed_only_newest().items():
        oc = holder_outcome(r) or SO.outcome(SO.INTERNAL_ERROR, r.get("error"))
        row = {"chain": chain, "token": token,
               "symbol": r.get("symbol"), "run_id": int(r["id"]),
               "started_at": r.get("started_at"),
               "finished_at": r.get("finished_at"),
               "source": r.get("source"),
               "outcome": SO.with_sentence(oc, preserved=False)}
        if not oc.get("retryable") and oc.get("code") != SO.QUOTA_OR_KEY:
            perm.append(row)
        else:
            act.append(row)
    rows = (act + perm)[:int(limit)]
    _name_runs(rows)
    return {"rows": rows, "total": len(act) + len(perm),
            "permanent": len(perm)}


@safe([])
def runs(chain: str | None = None, token: str | None = None,
         limit: int = 50) -> list:
    """Run history. SS24: older runs are never destroyed by a newer one."""
    clause, args = _run_where(chain, token)
    rows = engine.query(
        f"SELECT {RUN_COLUMNS} "
        f"FROM discovery_runs {clause} ORDER BY started_at DESC LIMIT ?",
        (*args, limit)) or []
    rows = [_shape_run(r) for r in rows]
    # Runs recorded before the scan's ticker was kept have none. Resolved from
    # everything else the store knows about the contract, never guessed.
    missing = [(r["chain"], r["token"]) for r in rows if not r.get("symbol")]
    if missing:
        from services import query_service as _qs
        names = _qs.token_labels(missing)
        for r in rows:
            if not r.get("symbol"):
                r["symbol"] = (names.get((r["chain"], r["token"])) or {}).get("symbol")
    return rows


def _attach_verdicts(rows: list) -> None:
    """Each row's STORED quality verdict as `verdict`, in one batched read
    per chain (`data.wallet_verdicts.for_alert`), or None when the wallet
    has not been assessed -- unknown, never "NEW".

    TWO QUESTIONS, TWO FIELDS (owner section 5). `selected_because` and the
    category say WHY RAYTRACK FOUND the wallet in this scan; `verdict` says
    whether the wallet is actually good, from its own ledger. Neither is
    computed from the other, and the page shows them as separate columns.
    """
    by: dict = {}
    for r in rows or []:
        if r.get("wallet"):
            by.setdefault(r.get("chain") or "solana", []).append(r["wallet"])
    got: dict = {}
    try:
        from data import wallet_verdicts as WV
        for ch, ws in by.items():
            for w, v in (WV.for_alert(ch, ws) or {}).items():
                got[(ch, w)] = v
    except Exception as e:                                   # noqa: BLE001
        print("[discovery] verdicts", type(e).__name__, str(e)[:120])
    for r in rows or []:
        v = got.get((r.get("chain") or "solana", r.get("wallet")))
        r["verdict"] = dict(v) if v else None


@safe({"rows": [], "total": 0})
def results(run_id: int, *, scope: str = "qualified", limit: int = 100,
            offset: int = 0, order: str = "rank", filters=None) -> dict:
    """One run's wallets, filtered and sorted IN SQL.

    SS30: the export and the page must agree, which is only guaranteed if both
    read the same filtered query rather than one of them slicing a list in
    Python. `total` is the count under the same filter, so "24 wallets match"
    and the export of 24 come from one place.
    """
    where = ["run_id=?"]
    args: list = [run_id]
    if scope == "qualified":
        where.append("excluded=0")
    elif scope == "excluded":
        # A filter's rejections. "Read, not notable" is its own scope: it was
        # never a candidate, and listing it as EXCLUDED implied a judgement.
        where.append("excluded=1 AND COALESCE(exclusion_code,'') NOT IN (?,?)")
        args += [NOT_NOTABLE, NOT_PROFILED]
    elif scope == "not_notable":
        where.append("excluded=1 AND exclusion_code IN (?,?)")
        args += [NOT_NOTABLE, NOT_PROFILED]

    f = filters or {}
    for key, col in (("min_alpha", "alpha_quality"),
                     ("min_discovery", "discovery_score"),
                     ("min_trust", "trust_score"),
                     ("min_early", "early_entry"),
                     ("min_quality", "wallet_quality"),
                     ("min_sample", "sample_size")):
        if f.get(key) is not None:
            where.append(f"{col} >= ?")
            args.append(float(f[key]))
    if f.get("max_bot") is not None:
        # NULL is unknown, not clean. A wallet whose automation was never
        # measured survives a max_bot filter only because excluding it would
        # be a claim the data does not support -- the caution says so instead.
        where.append("(bot_score IS NULL OR bot_score <= ?)")
        args.append(float(f["max_bot"]))
    if f.get("label"):
        where.append("label = ?")
        args.append(f["label"])

    order_sql = RESULT_ORDERS.get(order, "rank ASC")

    # Qualified and not-notable are the one rule (`category_of`) applied to
    # what every stored row can prove, on every read -- so a run recorded
    # under an older rule shows today's categories (a $53K "whale" is rich;
    # a rich holder the $100K rule discarded is back) without a rescan, and
    # the stored run is never rewritten (SS36).
    if scope in ("qualified", "not_notable"):
        base = ["run_id=?"]
        bargs: list = [run_id]
        extra = [w for w in where[1:] if not w.startswith("excluded")]
        eargs = args[1:] if scope == "qualified" else args[3:]
        every = engine.query(
            "SELECT * FROM discovery_wallets WHERE " + " AND ".join(
                base + ["(excluded=0 OR exclusion_code IN (?,?))"] + extra)
            + f" ORDER BY {order_sql} NULLS LAST",
            (*bargs, NOT_NOTABLE, NOT_PROFILED, *eargs)) or []
        keep, rest, counts = [], [], {c: 0 for c in CATEGORY_ORDER}
        group_counts = {g: 0 for g in GROUP_ORDER}
        for r in every:
            for k in ("token_metrics", "performance", "early", "evidence"):
                r[k] = engine.decode(r.get(k))
            tm = r.get("token_metrics") or {}
            cohorts = [c for c in (tm.get("categories") or [])
                       if c in ("dormant", "freshie")]
            cat = category_of(cohorts, tm)
            r["category"] = cat
            r["groups"] = groups_of(cat)
            if cat:
                tm["category"] = cat
                tm.setdefault("selected_because", notable_reason(cohorts, tm))
                counts[cat] += 1
                for g in r["groups"]:
                    group_counts[g] += 1
                keep.append(r)
            else:
                rest.append(r)
        rows = keep if scope == "qualified" else rest
        page = rows[offset:offset + limit]
        _attach_verdicts(page)
        return {"rows": page, "total": len(rows),
                "scope": scope, "order": order, "counts": counts,
                "orders": list(RESULT_ORDERS),
                "group_counts": group_counts,
                "notable": len(keep), "not_notable": len(rest),
                "rule": "whales $100K+, rich $20K-$100K (wallet, stables or any "
                        "holding), dormant and fresh wallets"}

    clause = " AND ".join(where)
    total = engine.scalar(
        f"SELECT COUNT(*) n FROM discovery_wallets WHERE {clause}",
        tuple(args), default=0) or 0
    rows = engine.query(
        f"SELECT * FROM discovery_wallets WHERE {clause} "
        f"ORDER BY {order_sql} NULLS LAST LIMIT ? OFFSET ?",
        (*args, limit, offset)) or []
    for r in rows:
        for k in ("token_metrics", "performance", "early", "evidence"):
            r[k] = engine.decode(r.get(k))
    _attach_verdicts(rows)
    # `group_counts` and `notable` are deliberately ABSENT on this branch,
    # and the page must clear what it holds rather than keep the last
    # scope's numbers -- see the note at its call site.
    return {"rows": rows, "total": total, "scope": scope, "order": order,
            "orders": list(RESULT_ORDERS)}


@safe([])
def wallet_runs(chain: str, wallet: str, limit: int = 50) -> list:
    """Every run that has ever seen this wallet, with its rank each time.

    SS25's rank-change history, and the cross-token evidence SS18 is built on.
    """
    return engine.query(
        "SELECT d.run_id, d.rank, d.alpha_quality, d.discovery_score, "
        "d.trust_score, d.early_entry, d.label, d.excluded, d.observed_at, "
        "r.token, r.symbol, r.chain FROM discovery_wallets d "
        "JOIN discovery_runs r ON r.id = d.run_id "
        "WHERE d.chain=? AND d.wallet=? ORDER BY d.observed_at DESC LIMIT ?",
        (chain, norm_address(chain, wallet), limit)) or []


# ------------------------------------------------------------- stage 1 --

async def read_holders(chain: str, token: str, *, client=None) -> list:
    """The holder rows alone. Kept for callers that want only these."""
    rows, _ = await read_holders_and_token(chain, token, client=client)
    return rows


def chain_supported(chain: str) -> tuple[bool, str | None]:
    """Can a discovery run read this chain at all? (True, None) or (False,
    the sentence that says what is missing).

    THE ONE PREDICATE, like `top_traders.supported`. "Can this chain be
    discovered" was decided three times -- `run_pipeline` (wallet history),
    `scan_evm` (the holder list) and `/discovery/vocabulary` (wallet history
    again) -- so the form could offer a chain the scanner then refused.
    `run_pipeline`, the vocabulary and the chain capability map
    (`coverage.chain_features`) all read this now. A run needs BOTH: the
    holder list to find wallets, and wallet history to judge them.
    """
    from audit import chains as _chains
    # BY_KEY, not `get`: `get` resolves an unknown key to Solana, and "yes"
    # about a chain nobody named is Solana's answer, not this chain's.
    ch = _chains.BY_KEY.get((chain or "").strip().lower())
    if ch is None:
        return False, f"unknown chain {chain!r}"
    if not ch.can(_chains.WALLET_HISTORY):
        return False, (f"{ch.name} cannot supply wallet history on a free "
                       f"provider, so discovery would have nothing to judge. "
                       f"Missing: "
                       f"{', '.join(ch.missing_signals()) or 'wallet history'}.")
    if not ch.can(_chains.HOLDERS):
        return False, (f"{ch.name} has no holder list on a free provider, so "
                       f"discovery would have no wallets to read.")
    return True, None


async def run_pipeline(chain: str, token: str, *, symbol=None,
                       requested_by=None, token_context=None,
                       source: str = "DASHBOARD",
                       mode: str = "both", background: bool = False) -> dict:
    """One contract, start to finish. THE one implementation.

    `mode` "both" (the default: today's run) reads the holders and asks
    for the top-traders walk; "notable" reads the holders only. The
    traders-only mode is a walk (`start_traders_scan`), never this.

    Lifted out of `dashboard/api.discovery_start` when the queue needed
    the same thing: a second copy would have been a second place to
    forget `set_cost`, or to record a failure differently, and the two
    would have disagreed about what a run is within a release.

    Stage 1 -- reading holders -- is the only part that touches a
    provider. Everything after reads rows the bot already has.
    """
    import time as _time
    from audit import chains as _chains
    from audit.redact import redact as _redact

    from services import scan_outcome as SO

    ch = _chains.get(chain or None)
    if not ch:
        return {"ok": False, "error": f"unknown chain {chain!r}", "status": 400,
                "outcome": SO.outcome(SO.UNSUPPORTED_CHAIN,
                                      f"unknown chain {chain!r}",
                                      retryable=False)}
    ok, why = chain_supported(ch.key)
    if not ok:
        # NOT AN EMPTY RESULT. An empty list reads as "no good wallets
        # here", which is a claim about the token rather than about the
        # chain's free providers.
        return {"ok": False, "status": 422, "error": why,
                "outcome": SO.outcome(SO.UNSUPPORTED_CHAIN, why,
                                      retryable=False)}
    # REFUSED BEFORE ANY SPEND, and no run recorded: nothing was read, and
    # a FAILED row would stand as the contract's "latest scan" in front of
    # the last good one (`_contract_groups`). A malformed address is
    # permanent; a used-up Helius allowance resumes when it recovers
    # (`scan_outcome.helius_block` reads the quota state only -- the one
    # probe is spent by the next real call once the cooldown runs out).
    bad = address_problem(ch, token)
    if bad:
        return {"ok": False, "status": 400, "error": bad,
                "outcome": SO.outcome(SO.INVALID_ADDRESS, bad,
                                      retryable=False)}
    if not ch.is_evm:
        block = SO.helius_block("queue" if background else "holders")
        if block:
            return {"ok": False, "status": 503,
                    "error": f"{block['why']}. {SO.HELIUS_MESSAGE}",
                    "outcome": block, "blocked": True}

    run_id = start_run(ch.key, token, symbol=symbol,
                       requested_by=requested_by,
                       token_context=token_context, source=source)
    if not run_id:
        # NOT A BUG OF THE SCAN: the store would not take the run. Its own
        # outcome (Track D), retryable; nothing was read, nothing replaced.
        return {"ok": False, "status": 503,
                "error": "the durable store is unavailable",
                "outcome": SO.outcome(SO.NOT_SAVED,
                                      "the durable store is unavailable: the "
                                      "store would not open a run for this "
                                      "scan")}

    started = _time.time()
    mode = mode if mode in (BOTH_MODE, NOTABLE) else DEFAULT_MODE
    try:
        # A DEADLINE (3.1: provider timeouts). Without one a provider that
        # never answers left the run RUNNING and the button spinning; the
        # Telegram /scan has had its HARD_TIMEOUT all along.
        holders, summary = await asyncio.wait_for(
            # Asked only when true: a person's scan calls exactly as before.
            read_holders_and_token(ch.key, token,
                                   **({"background": True} if background else {})),
            timeout=scan_timeout_s())
    except Exception as e:                                   # noqa: BLE001
        oc = SO.classify(e)
        if oc["code"] == SO.EMPTY:
            # A holder list that answered with nobody on it is a valid,
            # empty scan -- recorded as done, never as a failure, and never
            # as a token with holders we could not read.
            finish_run(run_id, counts={"holders_read": 0, "notable": 0},
                       status=DONE,
                       stages={"outcome": oc, "scan_mode": mode},
                       duration_ms=int((_time.time() - started) * 1000))
            tt = {"state": "NOT_REQUESTED",
                  "why": "the holder list answered with no holders"}
            link_top_traders(run_id, tt)
            return {"ok": True, "run_id": run_id, "symbol": symbol,
                    "mode": mode, "counts": {"holders_read": 0, "notable": 0},
                    "outcome": oc, "top_traders": tt}
        finish_run(run_id, counts={}, status=FAILED,
                   stages={"outcome": oc, "scan_mode": mode},
                   duration_ms=int((_time.time() - started) * 1000),
                   error=f"{type(e).__name__}: {_redact(e)[:200]}")
        return {"ok": False, "status": _STATUS_OF.get(oc["code"], 502),
                "run_id": run_id, "outcome": oc,
                "error": f"could not read holders: {oc['why'] or type(e).__name__}"
                         + (f". {SO.HELIUS_MESSAGE}" if oc.get("helius") else "")}

    # The scan read the token's ticker, name and market. Kept on the run so
    # the page and the history name the token rather than its address.
    partial_why = summary.pop("partial_why", None)
    sym = symbol or summary.get("symbol")
    context = {**(token_context or {}),
               **{k: v for k, v in summary.items() if v is not None}}
    set_token(run_id, symbol=sym, token_context=context)

    # THE HOLDER COUNT, ONTO THE TOKEN ROW. The scan has just read the
    # holder list -- the one expensive thing it does -- and was keeping
    # the count only on the run. Everything else reads
    # `tokens.holder_count`: the Holders column and the Telegram
    # cards. So a token could be scanned and still
    # show "no holder audit has been run on these yet", and the button
    # offering to scan it could not fill the column it promised.
    #
    # `stats.uniqueOwners`, never `len(holders)`: the list is the TOP
    # holders and its length is a page size, which is the "a floor is
    # not a total" rule one table over.
    try:
        from data import repo as _repo
        if summary.get("holders") is not None:
            _repo.upsert_token(ch.key, token, symbol=sym,
                               holder_count=summary.get("holders"))
    except Exception as e:                                   # noqa: BLE001
        print("[discovery] holder count not stored",
              type(e).__name__, str(e)[:90])

    # A person's Discovery run is a scan: its wallets jump the backfill's
    # line. A bulk QUEUE re-scan is not, and stays under the background cap
    # -- forty-one re-scanned contracts must not refill the scan line.
    oc = SO.of_holders(len(holders or []), partial_why=partial_why)
    try:
        # IN A THREAD, as the Telegram /scan's `record_scan` already runs
        # this same function: every Discovery press, Rescan-all row and
        # bulk re-scan ran its hundreds of store statements on the event
        # loop (2026-10-21, the loop watchdog). The default executor's
        # bound is the bound: the queue worker runs one contract at a
        # time, and the dashboard's run is one person's press.
        out = await asyncio.to_thread(
            analyse, ch.key, token, holders, run_id=run_id, symbol=sym,
            token_context=context, scan=(source == "DASHBOARD"),
            extra_stages={"scan_mode": mode, "outcome": oc})
    except Exception as e:                                   # noqa: BLE001
        # The holders WERE read; what they showed was not kept. Never left
        # RUNNING, never called a provider failure.
        oc = analysis_failed(e)
        finish_run(run_id, counts={}, status=FAILED,
                   stages={"outcome": oc, "scan_mode": mode},
                   error=oc["why"])
        return {"ok": False, "status": _STATUS_OF.get(oc["code"], 500),
                "run_id": run_id, "outcome": oc, "error": oc["why"]}
    set_cost(run_id, duration_ms=(_time.time() - started) * 1000,
             provider_calls=summary.get("provider_calls"))
    # The wallets the holders showed did not all land (`analyse` closed the
    # run FAILED / NOT_SAVED): never a success, and no walk is asked for a
    # scan that is not on record.
    if ((out or {}).get("outcome") or {}).get("code") == SO.NOT_SAVED:
        return {"ok": False, "status": 503, "run_id": run_id,
                "outcome": out["outcome"], "error": out["outcome"]["why"]}
    # A DB WRITE THAT FAILED IS NOT A FINISHED RUN (3.1). `finish_run` is
    # @safe: a full volume or a locked store returned False and the run
    # stood RUNNING for ever, the button saying "scanning" to the next
    # visitor. Read back; close it honestly if the write did not land --
    # NOT_SAVED (Track D), never "internal error".
    if _run_status(run_id) == RUNNING:
        oc = SO.outcome(SO.NOT_SAVED,
                        "the scan's result could not be written to the store")
        finish_run(run_id, counts={}, status=FAILED,
                   stages={"outcome": oc, "scan_mode": mode},
                   error=oc["why"])
        return {"ok": False, "status": 503, "run_id": run_id,
                "outcome": oc, "error": oc["why"]}
    # THE OTHER HALF OF THE CONTRACT (.399): its top 30 TRADERS, not only
    # its holders -- the wallets that made the most usually sold, which a
    # holder list cannot show. Started in the background (never awaited
    # here) or queued behind the walk running now. A person's Discovery
    # run asks; a bulk re-scan from the queue does not, because forty-one
    # queued contracts would be forty-one 20-call walks on the alert key.
    if mode == NOTABLE:
        tt = {"state": "NOT_REQUESTED", "why": NOTABLE_ONLY_WHY}
        link_top_traders(run_id, tt)
    elif source in ("DASHBOARD", RESCAN_SOURCE):
        # The pool from the market this run's own holder read reported
        # (`token_summary`), read as the run started. A RESCAN (Rescan
        # all, the 2026-10-14 master prompt 3.4) walks too -- "refresh
        # holders, walk top traders with the pool rule" -- but its asks
        # queue BEHIND every person's (`top_traders_queue.RESCAN`), one
        # walk at a time as always, and a walk of the token inside
        # REUSE_SECONDS at the pool answers it without a walk.
        tt = request_top_traders(
            ch.key, token, discovery_run_id=run_id,
            source=("DISCOVERY" if source == "DASHBOARD" else RESCAN_SOURCE),
            pool=_pool_of_market(summary, read_at=int(started)))
    else:
        tt = {"state": "NOT_REQUESTED",
              "why": "bulk re-scans from the queue do not walk top traders "
                     "(each walk is up to 20 Helius calls); run the "
                     "contract from Discovery or the Top Traders page"}
        link_top_traders(run_id, tt)
    return {"ok": True, "run_id": run_id, "symbol": sym, "mode": mode,
            **(out or {"counts": {}}), "outcome": oc, "top_traders": tt}


#: The source a Rescan-all job runs its contracts under (`discovery_queue`
#: jobs). Stored on the run as DASHBOARD (`start_run` knows two sources);
#: the job id rides in the run's token context (`rescan_job`).
RESCAN_SOURCE = "RESCAN"

#: The HTTP status each failure answers with on the dashboard route.
_STATUS_OF = {"PROVIDER_RATE_LIMITED": 503, "QUOTA_OR_KEY": 503,
              "TIMEOUT": 504, "INVALID_ADDRESS": 400,
              "UNSUPPORTED_CHAIN": 422, "INTERNAL_ERROR": 500,
              "MALFORMED_RESPONSE": 502, "NOT_SAVED": 503}


def analysis_failed(exc: BaseException) -> dict:
    """The outcome of a scan whose holders WERE read and whose `analyse`
    raised -- `run_pipeline` and `record_scan` both close on it. A store
    that refused the write (locked, full, gone: `scan_outcome.
    store_failure`) is NOT_SAVED, retryable; anything else is our own
    failure. The Track D review: only `_persist` is @safe, so "database is
    locked" from any other write in `analyse` read "the scan could not be
    stored", filed INTERNAL_ERROR -- "failed inside RayTrack (our error)" --
    the very persistence failure NOT_SAVED exists for. The two whys use
    words `classify` reads back the same way."""
    from audit.redact import redact as _redact
    from services import scan_outcome as SO
    said = f"{type(exc).__name__}: {_redact(str(exc))[:120]}"
    if SO.store_failure(exc):
        return SO.outcome(SO.NOT_SAVED,
                          f"the holders were read but the result could not "
                          f"be saved: {said}")
    return SO.outcome(SO.INTERNAL_ERROR,
                      f"the holders were read but analysing them failed: "
                      f"{type(exc).__name__}")


def scan_timeout_s() -> float:
    """`DISCOVERY_SCAN_TIMEOUT_S` (default 600, the Telegram /scan's
    HARD_TIMEOUT), read at call time; at least a minute."""
    try:
        v = float(os.environ.get("DISCOVERY_SCAN_TIMEOUT_S") or 600)
    except (TypeError, ValueError):
        v = 600.0
    return max(60.0, v)


def address_problem(ch, token: str) -> str | None:
    """Why `token` cannot be a contract on chain `ch`, or None. Checked
    BEFORE a run opens or a provider is asked: a Solana mint is base58 of
    32-44 characters, an EVM contract 0x + 40 hex. The chain's own reader
    still decides whether the address is a token."""
    from audit import evm as _evm
    tok = (token or "").strip()
    if not tok:
        return "a token contract address is required"
    if getattr(ch, "is_evm", False):
        if not _evm.EVM_ADDRESS.match(tok):
            return (f"that is not a {ch.name} contract address "
                    f"(0x followed by 40 hex characters)")
        return None
    if not _evm.B58_ADDRESS.match(tok):
        return ("that is not a Solana mint address (base58, 32 to 44 "
                "characters)")
    return None


@safe(None)
def _run_status(run_id: int) -> str | None:
    return engine.scalar("SELECT status FROM discovery_runs WHERE id=?",
                         (int(run_id),), default=None)


#: A holder scan still RUNNING this long after it started is dead: the
#: Discovery route answers inside `scan_timeout_s` (600s) and a Telegram
#: scan inside HARD_TIMEOUT (600s). Boot closes every one older than the
#: process; this is the bound for a run some earlier process left.
STALE_SCAN_S = 15 * 60


@safe(0)
def close_interrupted(before_ts: int | None = None) -> int:
    """Close HOLDER SCANS left RUNNING by a process that died (3.1: "a run
    stuck RUNNING after a restart must be closed honestly"). At boot every
    holder scan started before this process is dead -- nothing in the new
    process holds it -- so `before_ts` is the boot time; with none (the
    re-scan worker's idle sweep, `app.discovery_queue_worker`), only those
    older than STALE_SCAN_S and past the scan deadline -- a scan hung in
    THIS process is closed too, never left "scanning" for the next
    visitor. FAILED with the reason, outcome
    INTERNAL_ERROR (retryable): an interrupted scan proved nothing about
    the token. Walks (TOPTRADERS) are not touched: `top_traders` and its
    queue close their own (`STALE_RUNNING`, `top_traders_queue.settle`)."""
    from services import scan_outcome as SO
    # Never inside a live scan's own deadline: a raised timeout would let
    # this close a run the route is still about to finish.
    stale = max(STALE_SCAN_S, int(scan_timeout_s()) + 300)
    cutoff = int(before_ts) if before_ts else _now() - stale
    rows = engine.query(
        "SELECT id, stages FROM discovery_runs WHERE status=? AND "
        "started_at < ? AND NOT (" + _IS_WALK + ")", (RUNNING, cutoff)) or []
    oc = SO.outcome(SO.INTERNAL_ERROR,
                    ("interrupted by a restart before it finished; scan it "
                     "again") if before_ts else
                    (f"still running {stale // 60} minutes after it started, "
                     f"past every deadline -- closed as dead; scan it again"),
                    retryable=True)
    n = 0
    for r in rows:
        st = engine.decode(r.get("stages")) or {}
        st = st if isinstance(st, dict) else {}
        st["outcome"] = oc
        if engine.affected(
                "UPDATE discovery_runs SET status=?, finished_at=?, error=?, "
                "stages=? WHERE id=? AND status=?",
                (FAILED, _now(), oc["why"], engine.encode(st), int(r["id"]),
                 RUNNING)):
            n += 1
    return n


@safe(None)
def running_scans(limit: int = 5) -> list:
    """Holder scans RUNNING right now: {run_id, chain, token, symbol,
    started_at, source}. Read with the re-scan queue's status on the one
    poll the Discovery page already makes (`discovery_queue.status`), so a
    "Run holder scan" or a row's Rescan pressed before a reload -- or in
    another tab -- still shows as scanning, with its start time, after it.
    Only live runs: one a dead process left is closed at boot and one past
    every deadline by the worker's sweep (`close_interrupted`), so this
    never lists a dead scan as running."""
    rows = engine.query(
        "SELECT id, chain, token, symbol, started_at, source, token_context "
        "FROM discovery_runs WHERE status=? AND NOT (" + _IS_WALK + ") "
        "ORDER BY id DESC LIMIT ?", (RUNNING, max(1, int(limit)))) or []
    out = []
    for r in rows:
        ctx = engine.decode(r.get("token_context")) or {}
        ctx = ctx if isinstance(ctx, dict) else {}
        out.append({"run_id": int(r["id"]), "chain": r.get("chain"),
                    "token": r.get("token"), "symbol": r.get("symbol"),
                    "started_at": r.get("started_at"),
                    "source": r.get("source"),
                    "rescan_job": ctx.get("rescan_job")})
    return out


async def read_holders_and_token(chain: str, token: str, *,
                                 client=None, background: bool = False) -> tuple[list, dict]:
    """The one step that touches a provider: who holds this contract.

    Reuses the scanner the Telegram `/scan` already runs rather than a second
    holder reader. That matters more than it looks: the scanners carry every
    hard-won provider workaround in this codebase -- Blockscout's random 500s
    and the four-attempt retry, the `token_entry` deadline that stops a large
    token timing out a scan, the DexScreener-then-GeckoTerminal fallback -- and
    a fresh reader here would rediscover all of it the expensive way.

    Normalised to the shape `analyse` wants, because the two scanners return
    different keys: Solana's rows carry `owner` and `uiAmount`, the EVM one
    carries its own. Normalising here keeps `analyse` fetch-free and testable
    against a fixture, which is what lets the whole pipeline be exercised
    without a network.

    Returns [] when the token has no readable holder list. That is an empty
    RESULT, not an empty finding -- the caller records the run either way, so
    "we looked and the explorer would not answer" stays distinguishable from
    "we looked and nobody holds it".
    """
    from audit import chains as _chains
    ch = _chains.get(chain)

    if ch.is_evm:
        from audit.scan_evm import run_scan_evm
        result = await run_scan_evm(token, chain=ch) or {}
    else:
        from audit.scan import run_scan
        # THE QUOTA TIERS (owner, 2026-10-25): live tracked alerts and
        # confluence ride HELIUS_API_KEY -- the webhook's deliveries are
        # billed to its account -- so a holder scan the QUEUE runs (a bulk
        # paste, Rescan all) reads on the history ring, which never falls
        # onto that key (`helius_quota.ring`). A person's single scan keeps
        # the alert key, as it always has.
        key = None
        if background:
            from providers import solana_history as _sh
            key = _sh._key() or None
        result = await run_scan(token, api_key=key) or {}
    return rows_from_scan(result)


def rows_from_scan(result: dict) -> tuple[list, dict]:
    """A scan result, in the shape `analyse` wants. Shared by the dashboard
    run above and a Telegram /scan (`record_scan`), so both read holders the
    same way."""
    rows: list = []
    for h in ((result or {}).get("holders") or []):
        addr = h.get("owner") or h.get("address") or h.get("wallet")
        if not addr:
            continue
        rec = h.get("record") or {}
        pnl = h.get("pnl") or {}
        gm = h.get("gmgn") or {}
        rows.append({
            "address": addr,
            "labels": h.get("labels") or ([h["label"]] if h.get("label") else []),
            # The scanners name the holding's value `positionUsd`. This read
            # `usd` and `valueUsd`, which neither scanner writes -- so every
            # position was None, the deep-profile shortlist was sorted on
            # nothing, and the Position column was a dash for every wallet.
            # Left absent rather than zeroed where the scan could not price it.
            "usd": h.get("positionUsd") or h.get("usd") or h.get("valueUsd"),
            "qty": h.get("uiAmount") or h.get("qty"),
            "pct": h.get("pct"),
            "rank": h.get("rank"),
            # What the scan ALREADY read about the wallet, discarded before.
            # Facts from the holder scan, carried beside the scores rather
            # than into them: alpha and trust are judged on RayTrack's own
            # history and their meaning does not change here.
            "scan": {
                "worth_usd": (h.get("usdTotal") if h.get("usdKnown", True)
                              else None),
                "tx_count": h.get("txCount"),
                "buys": h.get("buys"), "sells": h.get("sells"),
                "entry_mcap": h.get("entryMcap"),
                "entry_ts": h.get("entryTs"),
                # How it came to hold the token and how the entry was priced
                # (.189): "buy", "airdrop" or "transfer"; "candles" or "the buy".
                "entry_how": h.get("entryHow"),
                "entry_from": h.get("entryFrom"),
                "entry_price_basis": h.get("entryPriceBasis"),
                "entry_miss": h.get("entryPriceMiss"),
                "pnl_pct": h.get("pnlPct"),
                "net_usd": pnl.get("netUsd"),
                "realised_usd": pnl.get("realisedUsd"),
                "floating_usd": pnl.get("floatingUsd"),
                "open_cost_usd": pnl.get("openCostUsd"),
                "has_sold": pnl.get("hasSold"),
                "record_closes": rec.get("closes"),
                "record_wins": rec.get("wins"),
                "record_win_rate": rec.get("winRate"),
                "gmgn_period": gm.get("period"),
                "gmgn_win_rate": gm.get("winRate"),
                "gmgn_tokens": gm.get("tokens"),
                "gmgn_realised_usd": gm.get("realisedUsd"),
                "gmgn_unrealised_usd": gm.get("unrealisedUsd"),
                "gmgn_net_usd": gm.get("netUsd"),
                "first_ever_action": h.get("firstEverAction"),
                "dormant_gap_days": h.get("dormantGapDays"),
                "notable": h.get("notable"),
                # Text only. The classifier's reasons are {label, text}
                # objects, and storing them whole put "[object Object]" in
                # the dashboard's Why column.
                "reasons": [(r.get("text") if isinstance(r, dict) else str(r))
                            for r in (h.get("reasons") or [])
                            if (r.get("text") if isinstance(r, dict) else r)][:4],
                "position_usd": h.get("positionUsd"),
                "stable_usd": (h.get("stableUsd")
                               if h.get("usdKnown", True) else None),
                # The facts the Whales / Dormants / Freshies tabs show. The
                # scan read every one of them; only the category word was
                # being kept, so a Dormants tab had nothing to say about how
                # long the wallet slept or when it woke.
                "first_tx_ts": h.get("firstTxTs") or None,
                "last_tx_ts": h.get("lastTxTs") or None,
                "last_active_before_ts": h.get("lastActiveBeforeTs"),
                "dormant_gap_sec": h.get("dormantGapSec"),
                "woke_sec": h.get("wokeSec"),
            },
        })
    summary = token_summary(result)
    summary["provider_calls"] = ((result or {}).get("stats") or {}).get("apiCalls")
    # A holder list a later page's refusal or the clock cut short (the EVM
    # reader's `HolderPage.partial_why`): the run is PARTIAL, never
    # complete. Popped by both writers before the summary is stored.
    summary["partial_why"] = ((result or {}).get("stats") or {}).get(
        "holdersPartial")
    return rows[:MAX_HOLDERS], summary


def token_summary(result: dict) -> dict:
    """What the page shows above the wallet list, from the same scan."""
    tok = (result or {}).get("token") or {}
    market = (result or {}).get("market") or {}
    out = {"symbol": tok.get("symbol"), "name": tok.get("name"),
           "mcap": market.get("marketCap") or tok.get("mcap"),
           "liquidity": market.get("liquidityUsd"),
           "price": market.get("priceUsd"),
           "holders": (result or {}).get("stats", {}).get("uniqueOwners"),
           # Which index answered, and whether its "cap" was GeckoTerminal's
           # FDV standing in: the top-traders pool is raised only on a
           # VERIFIED market cap (`top_traders.pool_for`), never an FDV.
           "market_source": market.get("source")}
    if market.get("capIsFdv"):
        out["mcap_is_fdv"] = True
    return out


@safe(None)
def record_scan(result: dict | None, *, source: str, identity: dict | None = None,
                duration_ms=None, ok: bool = True, error: str | None = None,
                chain: str | None = None, token: str | None = None,
                diff: dict | None = None, mode: str = "both") -> int | None:
    """Put one finished (or failed) scan into the global ledger.

    `mode` is the scan's (`SCAN_MODES`): "both" -- plain /scan, today's
    behaviour -- records the holders AND asks for the token's top-traders
    walk; "notable" records the holders and asks for no walk. (A traders-
    only /scan never reaches here: it is a walk, `top_traders.run`.)

    The Telegram /scan path calls this after its card is sent, through the
    `audit.command.record_scan` hook. No provider is called here: the holders
    are the ones the scan already read, and `analyse` is local reads only --
    so recording a scan never spends a credit the scan did not already spend.
    A failed or timed-out scan is recorded as FAILED with its error.
    """
    tok = (result or {}).get("token") or {}
    token = token or tok.get("mint") or (result or {}).get("mint") or ""
    if not token:
        return None
    # The one decision every writer shares (`audit.chains.chain_for`): what
    # the caller and the scanner READ, the token's own family deciding. An
    # 0x scan is never filed under Solana, whatever arrived without a chain.
    from audit.chains import chain_for
    chain = chain_for(token, chain, tok.get("chain"),
                      (result or {}).get("chain"), guess=False)
    if chain is None:
        # Nothing this scan READ names an EVM chain (a failed scan has no
        # result): what the store already read for the token decides
        # before the Base default -- its finished scans, alerts, watch
        # (`chain_repair.stored_chain`, no call). Without it a failed
        # Ethereum /scan was filed under Base beside the Ethereum run, and
        # the token was split in Scan History and Needs attention again.
        from data.chain_repair import stored_chain
        chain = chain_for(token, stored_chain(token))
    run_id = start_run(chain, token, symbol=tok.get("symbol"), source=source,
                       identity=identity)
    if not run_id:
        return None
    from services import scan_outcome as SO
    if not ok or not result:
        # ITS OUTCOME, in the one vocabulary (3.2): the Telegram path hands
        # the error as text ("HeliusQuotaExhausted: ...", "timed out after
        # 10 minutes"), so it is classified from the words. A holder list
        # that answered empty is a valid EMPTY scan, recorded as done.
        oc = SO.classify(error=str(error or "the scan did not finish"))
        empty = oc["code"] == SO.EMPTY
        finish_run(run_id,
                   counts={"holders_read": 0, "notable": 0} if empty else {},
                   status=DONE if empty else FAILED,
                   stages={"outcome": oc},
                   error=None if empty else
                   str(error or "the scan did not finish")[:200],
                   duration_ms=int(duration_ms) if duration_ms else None)
        # No walk for a scan that never read the token: it may not be one.
        link_top_traders(run_id, {"state": "NOT_REQUESTED",
                                  "why": "the holder list answered with no "
                                         "holders" if empty else
                                         "the scan did not finish"})
        _set_scan_mode(run_id, mode)
        return run_id
    mode = mode if mode in SCAN_MODES else DEFAULT_MODE
    holders, summary = rows_from_scan(result)
    partial_why = summary.pop("partial_why", None)
    set_token(run_id, symbol=summary.get("symbol"),
              token_context={k: v for k, v in summary.items() if v is not None})
    extra = {"scan_mode": mode,
             "outcome": SO.of_holders(len(holders), partial_why=partial_why)}
    if diff is not None:
        extra["diff"] = {"available": bool(diff.get("available")),
                         "reason": diff.get("reason"),
                         "counts": {k: sum(1 for c in (diff.get("changes") or [])
                                           if c.get("kind") == k)
                                    for k in ("new", "gone", "upsized",
                                              "reduced", "now_notable")}}
    # THE SAME HONEST CLOSE AS `run_pipeline` (Track D, 2026-10-14). This
    # is @safe: `analyse` raising returned None with the run still RUNNING,
    # and the idle sweep later closed it "past every deadline -- closed as
    # dead", a story about a hang that never happened; a store that did not
    # take the run's final write left it the same way.
    try:
        out = analyse(chain, token, holders[:MAX_HOLDERS], run_id=run_id,
                      symbol=summary.get("symbol"), token_context=summary,
                      extra_stages=extra,
                      queue_history=(source == "DASHBOARD"
                                     or telegram_runs_read_history()),
                      # A /scan is somebody asking about this token now: its
                      # wallets are read ahead of the backlog (the
                      # 2026-10-09 brief).
                      scan=True)
    except Exception as e:                                   # noqa: BLE001
        oc = analysis_failed(e)
        finish_run(run_id, counts={}, status=FAILED,
                   stages={"outcome": oc, "scan_mode": mode}, error=oc["why"])
        return run_id
    set_cost(run_id, duration_ms=int(duration_ms or 0),
             provider_calls=summary.get("provider_calls"))
    if ((out or {}).get("outcome") or {}).get("code") == SO.NOT_SAVED:
        return run_id
    if _run_status(run_id) == RUNNING:
        oc = SO.outcome(SO.NOT_SAVED,
                        "the scan's result could not be written to the store")
        finish_run(run_id, counts={}, status=FAILED,
                   stages={"outcome": oc, "scan_mode": mode}, error=oc["why"])
        return run_id
    if mode == NOTABLE:
        link_top_traders(run_id, {"state": "NOT_REQUESTED",
                                  "why": NOTABLE_ONLY_WHY})
        return run_id
    # AND ITS TOP TRADERS (.399): "/scan is finding notable wallets, I
    # want it to also find top traders". This runs in a thread after the
    # card is sent, so the request is QUEUED durably and the drain starts
    # it on the event loop -- the scan never waits on a walk. The pool is
    # the CARD's own decision (`scan_top_traders`), so the card's "top 100"
    # and the walk can never disagree; a card that made none (no hook) is
    # decided here from the scan's own market reading.
    tt_line = (result or {}).get("topTraders")
    pool = tt_line.get("pool") if isinstance(tt_line, dict) else None
    if not isinstance(pool, dict):
        pool = _pool_of_market((result or {}).get("market"),
                               read_at=_now() - int((duration_ms or 0) / 1000))
    request_top_traders(chain, token, discovery_run_id=run_id,
                        source="SCAN", identity=identity, pool=pool)
    return run_id


# ------------------------------------------------- top traders (.399) --
#
# Every /scan and every dashboard Discovery run on a Solana token also asks
# for that token's top-30 walk (`services/top_traders`), so one contract
# yields both its top HOLDERS and its top TRADERS, in the one wallet store
# (`wallet_observations` sightings + `wallet_plays`), told apart by how
# each was found (`discovered_wallets`, `found_as`). The queue and the
# one-walk-at-a-time rule are `services/top_traders_queue`.

#: THE SCAN MODES (owner, 2026-10-11: "one scan workflow for notable holders
#: and historical traders"). DECISION: a mode-less /scan or Discovery run is
#: "both" -- exactly today's behaviour: the holder card / run, plus the
#: token's top-traders walk in the background. "notable" is holders only,
#: and the walk is recorded NOT_REQUESTED with that reason. "traders" is the
#: walk alone, no holder read: it stays a TOPTRADERS walk (never a
#: holder-less discovery run, which every latest-run reader would read as
#: "read 0 holders").
BOTH_MODE, NOTABLE, TRADERS = "both", "notable", "traders"
DEFAULT_MODE = BOTH_MODE
SCAN_MODES = {BOTH_MODE: "Notable holders + top traders",
              NOTABLE: "Notable holders only",
              TRADERS: "Top traders only"}
SCAN_MODE_HINTS = {
    BOTH_MODE: "the token's notable holders, and its top traders walked in "
               "the background (30, or 100 above a verified $50M market cap)",
    NOTABLE: "the token's notable holders only; no top-traders walk",
    TRADERS: "the token's historical top traders only (buys, sells, "
             "realised P&L, hold), no holder read",
}
#: The words /scan and the dashboard accept for each mode.
MODE_WORDS = {"both": BOTH_MODE, "all": BOTH_MODE,
              "notable": NOTABLE, "holders": NOTABLE, "holder": NOTABLE,
              "traders": TRADERS, "trader": TRADERS, "toptraders": TRADERS}
NOTABLE_ONLY_WHY = "notable holders only, as asked"


def scan_mode_of(word) -> str | None:
    """The scan mode a typed word names: DEFAULT_MODE for none, None for a
    word that names no mode (the caller answers with the usage)."""
    w = str(word or "").strip().lower().lstrip("-")
    if not w:
        return DEFAULT_MODE
    return MODE_WORDS.get(w)


def modes_vocabulary() -> list:
    """The modes the dashboard offers, from this one table: key, label,
    hint, and the chains a mode can run on (None = every chain Discovery
    runs; traders: Solana only, with the walk's own reason for the rest)."""
    from services import top_traders as TT
    return [{"key": key, "label": label, "hint": SCAN_MODE_HINTS.get(key),
             "default": key == DEFAULT_MODE,
             "chains": ["solana"] if key == TRADERS else None,
             "unsupported_why": (TT.supported("evm")[1] if key == TRADERS
                                 else None)}
            for key, label in SCAN_MODES.items()]


def _pool_of_market(market, *, read_at) -> dict:
    """The top-traders pool from a market reading a scan already made."""
    from services import top_traders as TT
    return TT.pool_for(market, read_at=read_at)


@safe(False)
def _set_scan_mode(run_id: int, mode: str) -> bool:
    """`stages.scan_mode` on a run whose stages `analyse` never wrote (a
    failed scan)."""
    r = engine.one("SELECT stages FROM discovery_runs WHERE id=?",
                   (int(run_id),))
    if r is None:
        return False
    st = engine.decode(r.get("stages")) or {}
    st = st if isinstance(st, dict) else {}
    st["scan_mode"] = mode if mode in SCAN_MODES else DEFAULT_MODE
    return engine.execute("UPDATE discovery_runs SET stages=? WHERE id=?",
                          (engine.encode(st), int(run_id)), write=True)


def scan_mode_of_run(r: dict) -> str:
    """The mode a stored run was made in: a walk is the traders half (its
    own page); a holder scan says `stages.scan_mode`; one stored before
    modes is "notable" when its walk was NOT_REQUESTED, else "both"."""
    if (r.get("source") or "").upper() == _WALK_SOURCE:
        return TRADERS
    st = r.get("stages")
    st = st if isinstance(st, dict) else (engine.decode(st) or {})
    st = st if isinstance(st, dict) else {}
    if st.get("scan_mode") in SCAN_MODES:
        return st["scan_mode"]
    link = st.get("top_traders") if isinstance(st.get("top_traders"),
                                               dict) else None
    if link and str(link.get("state") or "").upper() == "NOT_REQUESTED":
        return NOTABLE
    return BOTH_MODE


async def start_traders_scan(chain: str | None, token: str, *, source: str,
                             identity: dict | None = None,
                             requested_by=None) -> dict:
    """THE traders-only scan (Discovery's "Top traders only"; Telegram's
    `/scan <CA> traders` awaits `top_traders.run` instead, behind its
    progress message): the token's top-traders walk, started in the
    background at the pool its verified market cap decides
    (`top_traders.begin`). EVM is UNSUPPORTED with the walk's own reason;
    a second walk while one runs is BUSY (one at a time). Returns `begin`'s
    answer: {state, run_id, reused, pool, why}."""
    from services import top_traders as TT
    tok = (token or "").strip()
    ch = TT.chain_of(tok, chain)
    ok, why = TT.supported(ch)
    if not ok:
        return {"state": TT.UNSUPPORTED, "chain": ch, "why": why}
    if tok.lower().startswith("0x"):
        return {"state": TT.UNSUPPORTED, "chain": ch,
                "why": "that is an EVM address, not a Solana mint"}
    return await TT.begin(ch, tok, source=source, identity=identity,
                          requested_by=requested_by,
                          context={"mode": TRADERS})


def scan_walks_traders() -> bool:
    """A /scan or Discovery run asks for its token's top-30 walk unless
    SCAN_TOP_TRADERS=0 (the switch if the Helius key needs the room: each
    walk is up to 20 calls)."""
    return os.environ.get("SCAN_TOP_TRADERS", "").strip() != "0"


@safe(False)
def link_top_traders(run_id: int, link: dict) -> bool:
    """The discovery run's side of the link: `stages.top_traders` =
    {run_id (the walk), state, reused, queued_at, ...}, merged into what is
    there. Read-modify-write of the one JSON column, after `finish_run`
    froze the rest of the stages."""
    r = engine.one("SELECT stages FROM discovery_runs WHERE id=?",
                   (int(run_id),))
    if r is None:
        return False
    st = engine.decode(r.get("stages")) or {}
    if not isinstance(st, dict):
        st = {}
    cur = st.get("top_traders") if isinstance(st.get("top_traders"), dict) \
        else {}
    st["top_traders"] = {**cur, **(link or {})}
    return engine.execute("UPDATE discovery_runs SET stages=? WHERE id=?",
                          (engine.encode(st), int(run_id)), write=True)


def request_top_traders(chain: str | None, token: str, *,
                        discovery_run_id: int, source: str,
                        identity: dict | None = None,
                        pool: dict | None = None) -> dict:
    """THE one way a /scan or a Discovery run asks for its token's top 30
    historical traders. Called by `record_scan` (Telegram, in a thread) and
    `run_pipeline` (the dashboard, on the event loop) after the run is
    recorded. Never blocks the caller and never raises.

      * not Solana -> UNSUPPORTED with `top_traders`' own reason; no walk;
      * on the loop with the walk slot free -> started in the background
        (or a walk of the same token inside REUSE_SECONDS is reused);
      * another walk running, or called off the loop -> QUEUED durably and
        drained one at a time (`top_traders_queue`), never dropped.

    The link is recorded both ways: the run's `stages.top_traders` and the
    `top_traders_requests` row; the walk carries this run's id.

    `pool` is the asking scan's decision (`top_traders.pool_for`: 30, or
    100 above a verified $50M cap, with its reason). It is stored on the
    link -- the run shows the fallback reason -- and on the request row,
    and the walk is walked at it."""
    from services import top_traders as TT, top_traders_queue as Q
    t = _now()
    out: dict = {"requested_at": t, "origin": source, "run_id": None,
                 "reused": False}
    if isinstance(pool, dict):
        out["pool"] = pool
    try:
        tok = (token or "").strip()
        ch = TT.chain_of(tok, chain)
        if not discovery_run_id or not tok:
            return {**out, "state": "FAILED",
                    "why": "no recorded run or token to walk"}
        if not scan_walks_traders():
            out.update(state="OFF", why="scan-triggered top-trader walks "
                                        "are switched off (SCAN_TOP_TRADERS=0)")
            link_top_traders(discovery_run_id, out)
            return out
        ok, why = TT.supported(ch)
        if not ok or tok.lower().startswith("0x"):
            out.update(state=TT.UNSUPPORTED,
                       why=why or "that is an EVM address, not a Solana mint")
            link_top_traders(discovery_run_id, out)
            return out
        tok = norm_address(ch, tok)
        try:
            import asyncio as _aio
            _aio.get_running_loop()
            on_loop = True
            Q.remember_loop()
        except RuntimeError:
            on_loop = False
        # FIRST IN LINE ONLY: a request that finds others waiting queues
        # behind them rather than taking the slot they are waiting for --
        # except bulk Rescan-all asks, which a person's never waits behind
        # (`top_traders_queue.waiting(ahead_of=)`).
        # And never while the walk's Helius allowance is used up: the walk
        # would be refused before its first call and its ask failed for
        # it. Queued instead, it walks when the quota recovers (3.4).
        from services import scan_outcome as _so
        if (on_loop and not TT.busy() and not Q.waiting(ahead_of=source)
                and not _so.helius_block("walk")):
            st = TT.start(ch, tok, source=source, identity=identity,
                          context={"discovery_run_id": int(discovery_run_id)},
                          pool=pool,
                          complete_only=source in Q.BULK_ORIGINS)
            if st.get("state") == TT.OK:
                reused = bool(st.get("reused"))
                Q.record_started(discovery_run_id, ch, tok, origin=source,
                                 walk_run_id=st["run_id"], reused=reused,
                                 identity=identity, pool=pool)
                if not reused:
                    try:
                        TT.spawn(st["run_id"], st["chain"], st["token"],
                                 pause_s=TT.BACKGROUND_PAUSE_S)
                    except Exception as e:                   # noqa: BLE001
                        TT.release(st["chain"], st["token"])
                        out.update(state="FAILED", run_id=st["run_id"],
                                   why=f"the walk could not be started: "
                                       f"{type(e).__name__}")
                        link_top_traders(discovery_run_id, out)
                        return out
                out.update(state="REUSED" if reused else "RUNNING",
                           run_id=st["run_id"], reused=reused, started_at=t)
                link_top_traders(discovery_run_id, out)
                return out
            if st.get("state") != TT.BUSY:
                out.update(state=st.get("state") or "FAILED",
                           why=st.get("why"))
                link_top_traders(discovery_run_id, out)
                return out
        row = Q.enqueue(discovery_run_id, ch, tok, origin=source,
                        identity=identity, pool=pool)
        if not row:
            out.update(state="FAILED", why="the store would not queue it")
            link_top_traders(discovery_run_id, out)
            return out
        out.update(state="QUEUED", queued_at=row.get("requested_at") or t)
        link_top_traders(discovery_run_id, out)
        if on_loop:
            Q.schedule_drain()
        else:
            Q.kick()
        return out
    except Exception as e:                                   # noqa: BLE001
        print("[discovery] top traders", type(e).__name__, str(e)[:120])
        return {**out, "state": "FAILED", "why": f"{type(e).__name__}"}


#: What the Discovery panel says a walk's state is, from the stored rows.
_WALK_STATE = {"done": "done", "failed": "failed", "running": "running",
               "stalled": "failed"}


#: The fields of a walk's row the run page's traders table shows. The
#: P&L is three numbers with their basis, never one: realised (exits), the
#: open bag marked at the walk's price (unrealised), and their total -- the
#: rank (the 2026-10-10 report). A page never shows unrealised as realised.
WALK_ROW_FIELDS = (
    "wallet", "rank", "realised_usd", "unrealised_usd", "total_usd",
    "pnl_basis", "open_unmarked", "unrealised_why", "held_qty",
    "mark_usd", "mark_ts", "realised_state", "realised_why",
    "unpriced_exits", "transfers_out", "kept_for",
    "return_pct", "return_cost_usd", "invested_usd", "hold_seconds",
    "still_holding",
    "first_ts", "trades", "buys", "sells", "confidence", "strong",
    "strong_why")


def _walk_block(walk_id: int, r: dict, *, holders: set,
                holders_unread: bool = False) -> dict:
    """One walk's state and rows (with stored verdicts), for the panel of
    the scan that asked for it or for the walk's own page
    (`holders_unread`: no holder scan of its own stands behind it)."""
    from services import top_traders as TT
    res = TT.result(int(walk_id), with_quality=False) or {}
    status = res.get("status")
    state = _WALK_STATE.get(status, "running")
    why = None
    if status == "failed":
        why = res.get("why") or "the walk failed"
    elif status == "stalled":
        why = "the walk stopped without finishing; ask again to walk it"
    cov = res.get("coverage") or {}
    rows = []
    for x in res.get("rows") or []:
        if not x.get("wallet"):
            continue
        row = {"chain": res.get("chain") or r.get("chain"),
               **{k: x.get(k) for k in WALK_ROW_FIELDS}}
        row["found_as"] = BOTH if x["wallet"] in holders else TRADER
        rows.append(row)
    _attach_verdicts(rows)
    # "Is it good" in the ONE engine's words (`_verdict_states`), the same
    # field All wallets and the run's wallet check carry -- the raw stored
    # verdict stays beside it as `verdict`.
    vs = _verdict_states([(x["chain"], x["wallet"]) for x in rows])
    for x in rows:
        x.update(vs.get((x["chain"], x["wallet"])) or {})
    said = _walk_said({"state": state, "why": why},
                      scan_kept=not holders_unread)
    return {"state": state, "why": why, "rows": rows,
            "sentence": said.get("sentence"), "outcome": said.get("outcome"),
            # This walk's own pool (30, or 100 above a verified $50M cap)
            # and the reason, and HOW it was filled (`pool_rule`:
            # "interleaved" = exactly that many unique wallets; "union" =
            # an older walk's three cuts together, said as such).
            "candidate_cap": res.get("candidate_cap") or TT.CANDIDATES,
            "pool_rule": res.get("pool_rule"),
            "realised_cap": res.get("realised_cap"),
            "pool": res.get("pool"),
            "symbol": res.get("symbol"), "walk_status": status,
            "started_at": res.get("started_at"),
            "finished_at": res.get("finished_at"),
            "strong": res.get("strong"), "measured": res.get("measured"),
            "unmeasured": res.get("unmeasured"),
            "realised_count": res.get("realised_count"),
            "marked": res.get("marked"), "mark": res.get("mark"),
            # Under the size floor: counted, never ranked; and what the
            # ranking is over, in words (the Cali report: a partial walk is
            # "most profitable in what was read", never "top 30").
            "dust": res.get("dust"),
            "rank_min_size_usd": res.get("rank_min_size_usd"),
            "scope": res.get("scope"),
            # "Read the full history" (the Cali report, item 4): the cost
            # said before the press, refused while the allowance is used
            # up, and the ask's state once pressed. None: nothing to offer.
            "depth": res.get("depth"),
            "full_history": TT.full_history_of(int(walk_id), res),
            "rank_basis": res.get("rank_basis"),
            "by_total": res.get("by_total"),
            "realised_extra": res.get("realised_extra"),
            # And the best returns over the cost floor (the 2026-10-14
            # report's "pnl $ and pnl %"); None on an older walk.
            "return_extra": res.get("return_extra"),
            "return_min_cost_usd": res.get("return_min_cost_usd"),
            "walk_found_via": res.get("found_via"),
            "coverage": {k: cov.get(k) for k in (
                "complete", "reached_start", "more_history",
                "transactions_read", "signatures_seen",
                "unread_transactions", "stopped", "trades",
                "traders", "transfers_out")} if cov else None}


#: A trader play's fields the scan page's "other walks" rows carry -- the
#: subset of WALK_ROW_FIELDS a `wallet_plays` row stores.
PLAY_ROW_FIELDS = ("rank", "realised_usd", "unrealised_usd", "total_usd",
                   "pnl_basis", "still_holding", "return_pct",
                   "invested_usd")


def _traders_beside_walk(r: dict, rows: list, held: set) -> list:
    """THE TOKEN'S TOP TRADERS THE LINKED WALK DOES NOT LIST (the
    rd-discovery review, 2026-10-15, D2). The scan's wallet check counts
    its token's traders BY TOKEN (`run_check` -> `_discovery_traders`: a
    re-walk moves the plays to the newer walk, and a winner's or a
    Rescan's walk adds its own), while the panel listed ONE walk's rows by
    id -- so "Top traders 4" opened onto "No wallet has a realised result"
    (a reused walk with no rows of its own). These are the counted traders
    that walk does not have, each with the walk that ranked it
    (`walk_run_id`): walk rows + these = the set the count counts, the one
    read both use. A notable-holders-only scan counts no trader: none."""
    if scan_mode_of_run(r) == NOTABLE:
        return []
    listed = {x.get("wallet") for x in rows or []}
    plays = _discovery_traders(r.get("chain"), r.get("token"))
    out = []
    for (ch, w), p in plays.items():
        if w in listed:
            continue
        x = {"chain": ch, "wallet": w, **{k: p.get(k) for k in PLAY_ROW_FIELDS},
             "strong": None if p.get("strong") is None else bool(p["strong"]),
             "walk_run_id": p.get("run_id"),
             "found_as": BOTH if w in held else TRADER}
        x["still_holding"] = (None if x["still_holding"] is None
                              else bool(x["still_holding"]))
        out.append(x)

    def best(x):
        v = x["total_usd"] if x["total_usd"] is not None else x["realised_usd"]
        return (v is None, -(v or 0), x["wallet"])
    out.sort(key=best)
    _attach_verdicts(out)
    vs = _verdict_states([(x["chain"], x["wallet"]) for x in out])
    for x in out:
        x.update(vs.get((x["chain"], x["wallet"])) or {})
    return out


@safe(None)
def top_traders_of(run_id: int, *, row: dict | None = None) -> dict | None:
    """The 'Top traders' panel of one Discovery run: the linked walk's
    state (queued / running / done / unsupported / failed / off /
    not_requested, with why) and, once walked, its rows -- realised $ and
    return % ON THE TOKEN, hold, size, strong -- with each wallet's STORED
    verdict beside them ("is it good": its own ledger, a separate question
    from the play). Store reads only; no provider is called."""
    from services import top_traders as TT, top_traders_queue as Q
    r = row or engine.one("SELECT id, chain, token, source, stages, "
                          "token_context FROM discovery_runs WHERE id=?",
                          (int(run_id),))
    if not r:
        return None
    if (r.get("source") or "").upper() == TT.RUN_SOURCE:
        # A WALK'S OWN PAGE shows its own rows (the 2026-10-10 report: run
        # #372 opened with no traders on it at all -- this returned None).
        ctx = r.get("token_context")
        ctx = ctx if isinstance(ctx, dict) else (engine.decode(ctx) or {})
        asked = str(ctx.get("asked_from") or "").upper() or None
        out = {"discovery_run_id": ctx.get("discovery_run_id"),
               "chain": r.get("chain"), "token": r.get("token"),
               "origin": asked, "found_via": Q.origin_label(asked),
               "requested_at": None, "queued_at": None, "reused": False,
               "walk_run_id": int(run_id), "rows": [], "is_walk": True,
               # A "Read the full history" walk names the partial walk it
               # read further.
               "deepens": ctx.get("deepens"),
               # The walk's own run page (the Top traders tab lists good
               # wallets, not walks, since the 2026-10-14 report).
               "page": f"/admin/discovery?run={int(run_id)}"}
        out.update(_walk_block(int(run_id), r, holders=set(),
                               holders_unread=True))
        return out
    stages = r.get("stages")
    stages = stages if isinstance(stages, dict) else (engine.decode(stages)
                                                      or {})
    link = stages.get("top_traders") if isinstance(
        stages.get("top_traders"), dict) else {}
    req = Q.for_run(int(run_id)) or {}
    walk_id = req.get("walk_run_id") or link.get("run_id")
    origin = req.get("origin") or link.get("origin")
    status = _walk_status(int(run_id), r)
    out = {"discovery_run_id": int(run_id), "chain": r.get("chain"),
           "token": r.get("token"), "origin": origin,
           "found_via": Q.origin_label(origin),
           "requested_at": req.get("requested_at") or link.get("requested_at"),
           "queued_at": link.get("queued_at"),
           "reused": bool(req.get("reused") or link.get("reused")),
           "walk_run_id": walk_id, "rows": [],
           # The pool the scan ASKED at, with its reason (a fallback to 30
           # says why); a finished walk's own pool replaces it below.
           "pool": status.get("pool"),
           "candidate_cap": TT.pool_size(status.get("pool")),
           # The walk's run page once there is one; the Top traders tab
           # (good wallets found as top traders) before.
           "page": (f"/admin/discovery?run={walk_id}" if walk_id
                    else "/admin/top-traders")}
    if not link and not req:
        out.update(state="not_requested", why=status.get("why"))
        return out
    if walk_id:
        # Which of the walk's traders the scan ALSO kept as a holder, so a
        # row says found as trader or holder+trader -- the scan page then
        # names every wallet it found, and how, on its own.
        held = {h["wallet"] for h in engine.query(
            "SELECT wallet FROM discovery_wallets WHERE run_id=? AND chain=? "
            "AND excluded=0", (int(run_id), r.get("chain"))) or []}
        out.update(_walk_block(int(walk_id), r, holders=held))
        out["asked_pool"] = status.get("pool")
        # The partial walk this scan had before a full read replaced it
        # (`top_traders_queue._relink_deepened`), so the panel can say so.
        out["deepened_from"] = link.get("deepened_from")
        out["others"] = _traders_beside_walk(r, out["rows"], held)
        return out
    out.update(state=status["state"], why=status.get("why"),
               sentence=status.get("sentence"), outcome=status.get("outcome"))
    if status["state"] == "queued":
        out["position"] = status.get("position")
    return out


def scan_top_traders(chain: str | None, token: str | None, *,
                     market: dict | None = None,
                     read_at: int | float | None = None,
                     mode: str = "both") -> dict | None:
    """For the /scan card's one line (the `audit.command.scan_top_traders`
    hook): whether recording this scan will ask for its token's top-traders
    walk, at which pool, and whether a walk inside REUSE_SECONDS at least
    that wide already answers it. None when it will not ask (a notable-only
    scan, EVM, switched off) -- the card then says nothing, rather than
    promising a read nobody will make.

    `market` is the scan's own reading (`audit.market.market_for`, read as
    the scan began: `read_at`): the pool is 100 only when it verifies a
    current market cap over $50M (`top_traders.pool_for`), else 30 with the
    reason. `record_scan` walks at THIS decision, so card and walk agree."""
    try:
        from services import top_traders as TT
        if mode == NOTABLE:
            return None
        tok = (token or "").strip()
        ch = TT.chain_of(tok, chain)
        if (not tok or not scan_walks_traders() or not TT.supported(ch)[0]
                or tok.lower().startswith("0x")):
            return None
        pool = TT.pool_for(market, read_at=read_at)
        prior = TT.recent_run(ch, norm_address(ch, tok),
                              min_pool=TT.pool_size(pool))
        out = {"recent": bool(prior), "pool": pool}
        scope = (prior or {}).get("scope")
        if isinstance(scope, dict) and scope.get("complete") is False:
            # A recent walk that read PART of the history (the Cali
            # report): the card says it as that, never "top 30". A complete
            # one adds nothing -- the card stays byte-identical.
            out["scope"] = scope
        return out
    except Exception:                                        # noqa: BLE001
        return None


_register_records_reset()
