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

import os
import time

from data import engine, registry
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
    marks = ",".join("?" for _ in wallets)
    return engine.query(
        f"SELECT o.wallet, o.token, o.observed_at AS entry_ts, "
        f"a.trigger_mcap AS entry_mcap, tk.first_seen AS token_first_ts "
        f"FROM wallet_observations o "
        f"LEFT JOIN alerts a ON a.id = o.alert_id "
        f"LEFT JOIN tokens tk ON tk.chain=o.chain AND tk.address=o.token "
        f"WHERE o.chain=? AND o.wallet IN ({marks}) "
        f"ORDER BY o.observed_at LIMIT 2000", (chain, *wallets)) or []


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
    _persist(run_id, chain, rows)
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
    if with_top_traders:
        r["top_traders"] = top_traders_of(run_id, row=r)
    if with_check:
        r["wallet_check"] = run_check(run_id, row=r)
    return r


#: `top_traders.RUN_SOURCE`, spelled here so reading a run needs no import
#: of the walk module.
_WALK_SOURCE = "TOPTRADERS"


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
        "below_cut": (with_pnl - ranked
                      if with_pnl is not None and ranked is not None
                      else None),
        "realised_extra": tt.get("realised_extra"),
        "excluded": tt.get("excluded_count"),
        "rank_basis": tt.get("rank_basis") or ("realised" if ok else None),
    }


#: How many good wallets a run's check names; the rest are counted.
RUN_CHECK_NAMED = 20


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
    the panel is not drawn -- never 0."""
    r = row or engine.one("SELECT id, chain, token, source, stages FROM "
                          "discovery_runs WHERE id=?", (run_id,))
    if not r:
        return None
    chain, token = r["chain"], r["token"]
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
        traders = list(dict.fromkeys(x["wallet"] for x in ranked))
    else:
        holders = [h["wallet"] for h in engine.query(
            "SELECT wallet FROM discovery_wallets WHERE run_id=? AND chain=? "
            "AND excluded=0 ORDER BY COALESCE(rank, 999999), wallet",
            (run_id, chain)) or []]
        plays = _discovery_traders(chain, token)
        traders = [k[1] for k, _ in sorted(
            plays.items(), key=lambda kv: (kv[1].get("rank") is None,
                                           kv[1].get("rank") or 0, kv[0][1]))
            if k[1] not in set(holders)]
    held = set(holders)
    found = list(dict.fromkeys(holders + traders))
    pairs = [(chain, w) for w in found]
    states = {b["wallet"]: b["state"] for b in _pairs_query(
        "SELECT chain, wallet, state FROM wallet_backfills "
        "WHERE (chain, wallet) IN ({marks})", pairs)} if pairs else {}
    from data import wallet_verdicts as WV
    judged = WV.for_alert(chain, found) if found else {}
    good, _ = _good_and_judged(pairs) if pairs else ({}, set())
    out = {"found": len(found), "holders": len(holders),
           "traders": len(traders), "read": 0, "waiting": 0, "failed": 0,
           "not_queued": 0, "judged": 0, "good": 0, "good_wallets": []}
    for w in found:
        st = states.get(w)
        if st in ("COMPLETE", "PARTIAL"):
            out["read"] += 1
        elif st in ("QUEUED", "RUNNING", "RATE_LIMITED"):
            out["waiting"] += 1
        elif st == "FAILED":
            out["failed"] += 1
        else:
            out["not_queued"] += 1
        if w in judged:
            out["judged"] += 1
        if (chain, w) in good:
            out["good"] += 1
            if len(out["good_wallets"]) < RUN_CHECK_NAMED:
                out["good_wallets"].append({
                    "chain": chain, "wallet": w,
                    "found_as": HOLDER if w in held else TRADER,
                    "label": good[(chain, w)]})
    return out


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
        where.append(
            "(COALESCE(source,'DASHBOARD')<>'TOPTRADERS' OR NOT EXISTS "
            "(SELECT 1 FROM top_traders_requests q "
            "WHERE q.walk_run_id = discovery_runs.id))")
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


def _shape_run(r: dict) -> dict:
    st = engine.decode(r.pop("stages", None)) or {}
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
    if hit and _time.time() - hit[0] < 60:
        return hit[1]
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
FOUND_AS = ("all", HOLDER, TRADER, WATCH)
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
#: read is never a finding.
GOOD, NOT_GOOD, NOT_JUDGED = "GOOD", "NOT_GOOD", "NOT_JUDGED"
VERDICT_FILTERS = {"good": GOOD, "not_good": NOT_GOOD,
                   "not_judged": NOT_JUDGED}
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


def _discovery_traders(chain: str | None, token: str | None = None) -> dict:
    """{(chain, wallet): its newest trader play} for every token a Discovery
    request (/scan or the Discovery page) had walked -- the `wallet_plays`
    rows, written by the walk; no second wallet list. Linked by TOKEN, not
    by walk id: a token walked again from /toptraders moves its plays to the
    newer walk, and they are still the traders of a token Discovery asked
    about. `token` narrows it to one run's token (`run_check`)."""
    where = ["p.source=?", "p.role=?"]
    args: list = ["TOP_TRADERS", "trader"]
    if chain:
        where.append("p.chain=?")
        args.append(chain)
    if token:
        where.append("p.token=?")
        args.append(token)
    rows = engine.query(
        "SELECT p.chain, p.wallet, p.token, p.symbol, p.rank, p.realised_usd, "
        "p.unrealised_usd, p.total_usd, p.pnl_basis, p.still_holding, "
        "p.return_pct, p.invested_usd, p.strong, p.run_id, p.found_at, "
        "p.updated_at, p.evidence FROM wallet_plays p JOIN (SELECT DISTINCT chain AS qc, "
        "token AS qt FROM top_traders_requests WHERE walk_run_id IS NOT NULL) "
        "q ON q.qc = p.chain AND q.qt = p.token WHERE "
        + " AND ".join(where), tuple(args)) or []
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


def _good_and_judged(pairs: list) -> tuple[dict, set]:
    """({(chain, wallet): roster label} for the wallets on the good-wallet
    roster, {(chain, wallet)} with a stored verdict) -- two batched reads,
    the roster table itself rather than a re-reading of the verdicts, so
    the Good count here is the Good wallets tab's."""
    good = {(r["chain"], r["wallet"]): r.get("label") for r in _pairs_query(
        "SELECT chain, wallet, label FROM wallet_roster "
        "WHERE (chain, wallet) IN ({marks})", pairs)}
    judged = {(r["chain"], r["wallet"]) for r in _pairs_query(
        "SELECT chain, wallet FROM wallet_verdicts "
        "WHERE (chain, wallet) IN ({marks})", pairs)}
    return good, judged


@safe({"rows": [], "total": 0})
def discovered_wallets(*, chain: str | None = None, order: str = "recent",
                       limit: int = 50, offset: int = 0,
                       found_as: str | None = "all",
                       verdict: str | None = "all",
                       group: str | None = "all") -> dict:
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
    `verdict_state` GOOD / NOT_GOOD / NOT_JUDGED (see GOOD), `verdict_why`
    for a NOT_JUDGED one, and `group`, the Type groups of its scan-time
    category. `verdict` (all / good / not_good / not_judged) and `group`
    (all / whales / rich / dormants / freshies) filter on the server like
    `found_as`; `verdict_counts` counts the whole set by `verdict_state`.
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
    hit = _DISCOVERED_CACHE.get(ck)
    if hit and time.time() - hit[0] < _DISCOVERED_TTL:
        return _discovered_page(hit[1], fa, limit, offset, vf, gf)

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
        "SUM(CASE WHEN closed_ts IS NULL AND qty > 0 THEN 1 ELSE 0 END) AS open "
        "FROM positions WHERE (chain, wallet) IN ({marks}) "
        "GROUP BY chain, wallet", pairs)}
    history = {(b["chain"], b["wallet"]): b["state"] for b in _pairs_query(
        "SELECT chain, wallet, state FROM wallet_backfills "
        "WHERE (chain, wallet) IN ({marks})", pairs)}
    good, judged = _good_and_judged(pairs)

    def ledger(key) -> dict:
        t = trades.get(key) or {}
        p = realised.get(key) or {}
        n = int(t.get("n") or 0)
        hist = history.get(key) or "NOT_STARTED"
        state = (GOOD if key in good else NOT_GOOD if key in judged
                 else NOT_JUDGED)
        return {
            "trades": n,
            "last_trade_ts": t.get("last_ts"),
            "realised_usd": (round(float(p["realised"]), 2)
                             if t.get("n") and p.get("realised") is not None
                             else None),
            "open_positions": p.get("open"),
            "history": hist,
            "verdict_state": state,
            "verdict_why": (_not_judged_why(hist, n)
                            if state == NOT_JUDGED else None),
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
                "found_at": tp.get("found_at"), "tokens": tp.get("tokens")}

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
    _DISCOVERED_CACHE[ck] = (time.time(), ordered)
    # Bounded: five chains times five orders is the whole key space, but it
    # is reachable from a query string and a cache nobody bounds is a leak.
    if len(_DISCOVERED_CACHE) > 40:
        for old in sorted(_DISCOVERED_CACHE,
                          key=lambda k: _DISCOVERED_CACHE[k][0])[:20]:
            _DISCOVERED_CACHE.pop(old, None)
    return _discovered_page(ordered, fa, limit, offset, vf, gf)


def _discovered_page(ordered: list, found_as: str, limit: int,
                     offset: int, verdict: str = "all",
                     group: str = "all") -> dict:
    """One page of the ordered list under the found-as, verdict and type
    filters. The cache holds the whole ordered set per (chain, order); the
    filters are applied here, so a filter change costs no rebuild and the
    total is the filtered set's. `counts` and `verdict_counts` are the
    whole set's. `counts` is per exact `found_as`; `found_counts` per way
    found, inclusive (a holder+watch wallet counts once under each) -- the
    numbers the Found as chips show, the rows each filter lists."""
    counts = {HOLDER: 0, TRADER: 0, BOTH: 0}
    found_counts = {p: 0 for p in FOUND_PARTS}
    verdict_counts = {GOOD: 0, NOT_GOOD: 0, NOT_JUDGED: 0}
    for x in ordered:
        fa = x.get("found_as") or HOLDER
        counts[fa] = counts.get(fa, 0) + 1
        for p in fa.split("+"):
            if p in found_counts:
                found_counts[p] += 1
        st = x.get("verdict_state") or NOT_JUDGED
        verdict_counts[st] = verdict_counts.get(st, 0) + 1
    if found_as in FOUND_PARTS:
        # Inclusive: "holder" lists every wallet found as a holder, those
        # also found as a trader or by a /watch alert included.
        rows = [x for x in ordered
                if found_as in (x.get("found_as") or HOLDER).split("+")]
    else:
        rows = ordered
    if verdict in VERDICT_FILTERS:
        rows = [x for x in rows
                if x.get("verdict_state") == VERDICT_FILTERS[verdict]]
    if group in GROUP_FILTERS:
        rows = [x for x in rows if GROUP_FILTERS[group] in (x.get("group") or ())]
    return {"rows": rows[offset:offset + limit], "total": len(rows),
            "orders": list(DISCOVERED_ORDERS), "found_as": found_as,
            "found_as_options": list(FOUND_AS), "counts": counts,
            "found_counts": found_counts,
            "verdict": verdict, "verdict_options": ["all", *VERDICT_FILTERS],
            "group": group, "group_options": ["all", *GROUP_FILTERS],
            "verdict_counts": verdict_counts}


# The ordered list, per (chain, order). See `discovered_wallets`.
_DISCOVERED_CACHE: dict = {}
_DISCOVERED_TTL = 30.0


#: A top-traders walk's run row (`top_traders.RUN_SOURCE`). Spelled here so
#: the contract list's SQL needs no import of the walk module.
_IS_WALK = "COALESCE(source,'DASHBOARD')='TOPTRADERS'"
HOLDER_SCAN, TOP_TRADERS_WALK = "holder_scan", "top_traders_walk"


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
    clause = " AND ".join(where)
    return (f"SELECT chain AS gc, token AS gt, "
            f"MAX(CASE WHEN {_IS_WALK} THEN NULL ELSE id END) AS sid, "
            f"MAX(CASE WHEN {_IS_WALK} THEN id ELSE NULL END) AS wid, "
            f"SUM(CASE WHEN {_IS_WALK} THEN 0 ELSE 1 END) AS n_scans, "
            f"SUM(CASE WHEN {_IS_WALK} THEN 1 ELSE 0 END) AS n_walks, "
            f"MAX(symbol) AS gsym "
            f"FROM discovery_runs WHERE {clause} GROUP BY chain, token"), args


@safe({"rows": [], "total": 0})
def recent_contracts(*, limit: int = 10, offset: int = 0,
                     source: str | None = None) -> dict:
    """Every contract ever scanned, ONE row each -- its latest finished
    HOLDER SCAN, newest first, with how many holder scans it had. What the
    Discovery page lists so a previous CA is one click away, without a row
    per run.

    A contract nobody holder-scanned (the Top Traders page walks one by
    itself) falls back to its newest walk and says so: `walk_only`, kind
    `top_traders_walk`, `scans` = its walks. `walks` is how many top-traders
    walks the contract had, beside its scans, never added to them."""
    groups, args = _contract_groups(source)
    rows = engine.query(
        f"SELECT {RUN_COLUMNS}, g.n_scans, g.n_walks, g.sid FROM "
        f"discovery_runs r JOIN ({groups}) g ON r.id = COALESCE(g.sid, g.wid) "
        f"ORDER BY r.id DESC LIMIT ? OFFSET ?",
        (*args, int(limit), int(offset))) or []
    # Same groups, so the total is the rows' own rule: every contract once.
    total = engine.scalar(f"SELECT COUNT(*) FROM ({groups}) q", tuple(args),
                          default=0) or 0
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
    return {"rows": out, "total": int(total)}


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


async def run_pipeline(chain: str, token: str, *, symbol=None,
                       requested_by=None, token_context=None,
                       source: str = "DASHBOARD") -> dict:
    """One contract, start to finish. THE one implementation.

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

    ch = _chains.get(chain or None)
    if not ch:
        return {"ok": False, "error": f"unknown chain {chain!r}", "status": 400}
    if not ch.can(_chains.WALLET_HISTORY):
        # NOT AN EMPTY RESULT. An empty list reads as "no good wallets
        # here", which is a claim about the token rather than about the
        # chain's free providers.
        return {"ok": False, "status": 422,
                "error": (f"{ch.name} cannot supply wallet history on a free "
                          f"provider, so discovery would have nothing to "
                          f"judge. Missing: "
                          f"{', '.join(ch.missing_signals()) or 'wallet history'}.")}

    run_id = start_run(ch.key, token, symbol=symbol,
                       requested_by=requested_by,
                       token_context=token_context, source=source)
    if not run_id:
        return {"ok": False, "status": 503,
                "error": "the durable store is unavailable"}

    started = _time.time()
    try:
        holders, summary = await read_holders_and_token(ch.key, token)
    except Exception as e:                                   # noqa: BLE001
        finish_run(run_id, counts={}, status=FAILED,
                   error=f"{type(e).__name__}: {_redact(e)[:200]}")
        return {"ok": False, "status": 502, "run_id": run_id,
                "error": f"could not read holders: {type(e).__name__}"}

    # The scan read the token's ticker, name and market. Kept on the run so
    # the page and the history name the token rather than its address.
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
    out = analyse(ch.key, token, holders, run_id=run_id, symbol=sym,
                  token_context=context, scan=(source == "DASHBOARD"))
    set_cost(run_id, duration_ms=(_time.time() - started) * 1000,
             provider_calls=summary.get("provider_calls"))
    # THE OTHER HALF OF THE CONTRACT (.399): its top 30 TRADERS, not only
    # its holders -- the wallets that made the most usually sold, which a
    # holder list cannot show. Started in the background (never awaited
    # here) or queued behind the walk running now. A person's Discovery
    # run asks; a bulk re-scan from the queue does not, because forty-one
    # queued contracts would be forty-one 20-call walks on the alert key.
    if source == "DASHBOARD":
        tt = request_top_traders(ch.key, token, discovery_run_id=run_id,
                                 source="DISCOVERY")
    else:
        tt = {"state": "NOT_REQUESTED",
              "why": "bulk re-scans from the queue do not walk top traders "
                     "(each walk is up to 20 Helius calls); run the "
                     "contract from Discovery or the Top Traders page"}
        link_top_traders(run_id, tt)
    return {"ok": True, "run_id": run_id, "symbol": sym,
            **(out or {"counts": {}}), "top_traders": tt}


async def read_holders_and_token(chain: str, token: str, *,
                                 client=None) -> tuple[list, dict]:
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
        result = await run_scan(token) or {}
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
    return rows[:MAX_HOLDERS], summary


def token_summary(result: dict) -> dict:
    """What the page shows above the wallet list, from the same scan."""
    tok = (result or {}).get("token") or {}
    market = (result or {}).get("market") or {}
    return {"symbol": tok.get("symbol"), "name": tok.get("name"),
            "mcap": market.get("marketCap") or tok.get("mcap"),
            "liquidity": market.get("liquidityUsd"),
            "price": market.get("priceUsd"),
            "holders": (result or {}).get("stats", {}).get("uniqueOwners")}


@safe(None)
def record_scan(result: dict | None, *, source: str, identity: dict | None = None,
                duration_ms=None, ok: bool = True, error: str | None = None,
                chain: str | None = None, token: str | None = None,
                diff: dict | None = None) -> int | None:
    """Put one finished (or failed) scan into the global ledger.

    The Telegram /scan path calls this after its card is sent, through the
    `audit.command.record_scan` hook. No provider is called here: the holders
    are the ones the scan already read, and `analyse` is local reads only --
    so recording a scan never spends a credit the scan did not already spend.
    A failed or timed-out scan is recorded as FAILED with its error.
    """
    tok = (result or {}).get("token") or {}
    chain = chain or tok.get("chain") or (result or {}).get("chain") or "solana"
    token = token or tok.get("mint") or (result or {}).get("mint") or ""
    if not token:
        return None
    run_id = start_run(chain, token, symbol=tok.get("symbol"), source=source,
                       identity=identity)
    if not run_id:
        return None
    if not ok or not result:
        finish_run(run_id, counts={}, status=FAILED,
                   error=str(error or "the scan did not finish")[:200],
                   duration_ms=int(duration_ms) if duration_ms else None)
        # No walk for a scan that never read the token: it may not be one.
        link_top_traders(run_id, {"state": "NOT_REQUESTED",
                                  "why": "the scan did not finish"})
        return run_id
    holders, summary = rows_from_scan(result)
    set_token(run_id, symbol=summary.get("symbol"),
              token_context={k: v for k, v in summary.items() if v is not None})
    extra = {}
    if diff is not None:
        extra["diff"] = {"available": bool(diff.get("available")),
                         "reason": diff.get("reason"),
                         "counts": {k: sum(1 for c in (diff.get("changes") or [])
                                           if c.get("kind") == k)
                                    for k in ("new", "gone", "upsized",
                                              "reduced", "now_notable")}}
    analyse(chain, token, holders[:MAX_HOLDERS], run_id=run_id,
            symbol=summary.get("symbol"), token_context=summary,
            extra_stages=extra,
            queue_history=(source == "DASHBOARD" or telegram_runs_read_history()),
            # A /scan is somebody asking about this token now: its wallets
            # are read ahead of the backlog (the 2026-10-09 brief).
            scan=True)
    set_cost(run_id, duration_ms=int(duration_ms or 0),
             provider_calls=summary.get("provider_calls"))
    # AND ITS TOP 30 TRADERS (.399): "/scan is finding notable wallets, I
    # want it to also find top traders". This runs in a thread after the
    # card is sent, so the request is QUEUED durably and the drain starts
    # it on the event loop -- the scan never waits on a walk.
    request_top_traders(chain, token, discovery_run_id=run_id,
                        source="SCAN", identity=identity)
    return run_id


# ------------------------------------------------- top traders (.399) --
#
# Every /scan and every dashboard Discovery run on a Solana token also asks
# for that token's top-30 walk (`services/top_traders`), so one contract
# yields both its top HOLDERS and its top TRADERS, in the one wallet store
# (`wallet_observations` sightings + `wallet_plays`), told apart by how
# each was found (`discovered_wallets`, `found_as`). The queue and the
# one-walk-at-a-time rule are `services/top_traders_queue`.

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
                        identity: dict | None = None) -> dict:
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
    `top_traders_requests` row; the walk carries this run's id."""
    from services import top_traders as TT, top_traders_queue as Q
    t = _now()
    out: dict = {"requested_at": t, "origin": source, "run_id": None,
                 "reused": False}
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
        # behind them rather than taking the slot they are waiting for.
        if on_loop and not TT.busy() and not Q.waiting():
            st = TT.start(ch, tok, source=source, identity=identity,
                          context={"discovery_run_id": int(discovery_run_id)})
            if st.get("state") == TT.OK:
                reused = bool(st.get("reused"))
                Q.record_started(discovery_run_id, ch, tok, origin=source,
                                 walk_run_id=st["run_id"], reused=reused,
                                 identity=identity)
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
                        identity=identity)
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
    "return_pct", "invested_usd", "hold_seconds", "still_holding",
    "first_ts", "trades", "buys", "sells", "confidence", "strong",
    "strong_why")


def _walk_block(walk_id: int, r: dict, *, holders: set) -> dict:
    """One walk's state and rows (with stored verdicts), for the panel of
    the scan that asked for it or for the walk's own page."""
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
    return {"state": state, "why": why, "rows": rows,
            "symbol": res.get("symbol"), "walk_status": status,
            "started_at": res.get("started_at"),
            "finished_at": res.get("finished_at"),
            "strong": res.get("strong"), "measured": res.get("measured"),
            "unmeasured": res.get("unmeasured"),
            "realised_count": res.get("realised_count"),
            "marked": res.get("marked"), "mark": res.get("mark"),
            "rank_basis": res.get("rank_basis"),
            "by_total": res.get("by_total"),
            "realised_extra": res.get("realised_extra"),
            "walk_found_via": res.get("found_via"),
            "coverage": {k: cov.get(k) for k in (
                "complete", "reached_start", "more_history",
                "transactions_read", "signatures_seen",
                "unread_transactions", "stopped", "trades",
                "traders", "transfers_out")} if cov else None}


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
               "candidate_cap": TT.CANDIDATES,
               "page": f"/admin/top-traders?run={int(run_id)}"}
        out.update(_walk_block(int(run_id), r, holders=set()))
        return out
    stages = r.get("stages")
    stages = stages if isinstance(stages, dict) else (engine.decode(stages)
                                                      or {})
    link = stages.get("top_traders") if isinstance(
        stages.get("top_traders"), dict) else {}
    req = Q.for_run(int(run_id)) or {}
    walk_id = req.get("walk_run_id") or link.get("run_id")
    origin = req.get("origin") or link.get("origin")
    out = {"discovery_run_id": int(run_id), "chain": r.get("chain"),
           "token": r.get("token"), "origin": origin,
           "found_via": Q.origin_label(origin),
           "requested_at": req.get("requested_at") or link.get("requested_at"),
           "queued_at": link.get("queued_at"),
           "reused": bool(req.get("reused") or link.get("reused")),
           "walk_run_id": walk_id, "rows": [],
           "candidate_cap": TT.CANDIDATES,
           "page": "/admin/top-traders" + (f"?run={walk_id}" if walk_id
                                           else "")}
    if not link and not req:
        out.update(state="not_requested",
                   why="this run was recorded before scans walked their "
                       "token's top traders (.399)")
        return out
    if walk_id:
        # Which of the walk's traders the scan ALSO kept as a holder, so a
        # row says found as trader or holder+trader -- the scan page then
        # names every wallet it found, and how, on its own.
        held = {h["wallet"] for h in engine.query(
            "SELECT wallet FROM discovery_wallets WHERE run_id=? AND chain=? "
            "AND excluded=0", (int(run_id), r.get("chain"))) or []}
        out.update(_walk_block(int(walk_id), r, holders=held))
        return out
    state = str(req.get("state") or link.get("state") or "").upper()
    if state in (Q.QUEUED, Q.RUNNING):
        ahead = Q.position(req) if req.get("state") == Q.QUEUED else None
        out.update(state="queued", position=ahead,
                   why=("waiting for the walk running now; walks go one at "
                        "a time on the Helius key the alerts use"))
    elif state == TT.UNSUPPORTED:
        out.update(state="unsupported", why=link.get("why"))
    elif state == "OFF":
        out.update(state="off", why=link.get("why"))
    elif state == "NOT_REQUESTED":
        out.update(state="not_requested", why=link.get("why"))
    else:
        out.update(state="failed",
                   why=req.get("error") or link.get("why")
                   or "the request did not start")
    return out


def scan_top_traders(chain: str | None, token: str | None) -> dict | None:
    """For the /scan card's one line (the `audit.command.scan_top_traders`
    hook): whether recording this scan will ask for its token's top-30
    walk, and whether a walk inside REUSE_SECONDS already answers it. None
    when it will not ask (EVM, switched off) -- the card then says nothing,
    rather than promising a read nobody will make."""
    try:
        from services import top_traders as TT
        tok = (token or "").strip()
        ch = TT.chain_of(tok, chain)
        if (not tok or not scan_walks_traders() or not TT.supported(ch)[0]
                or tok.lower().startswith("0x")):
            return None
        return {"recent": bool(TT.recent_run(ch, tok))}
    except Exception:                                        # noqa: BLE001
        return None
