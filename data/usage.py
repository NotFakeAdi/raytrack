"""What every provider is actually costing us.

The question this answers is "which API is consuming the most resources", and
it cannot be answered today: `usage.json` holds command counters, `market.py`
keeps a tiny in-process status dict, and nothing at all knows how many
Blockscout calls a Base scan makes or how many of them were cache hits.

Two tables and one rule.

**Cache hits are recorded, not skipped.** A hit is the cheapest row in the
table and the most interesting one, because the hit RATE is what says whether
the durable cache from Phase 2 is paying for itself. Recording only misses
would make an improving cache look like a shrinking workload.

**Raw rows roll up daily and can then be dropped; the rollup is kept forever.**
A busy day is tens of thousands of rows, worth having for a week to debug a
spike and not worth keeping for a year. The daily aggregate is small and is
what a dashboard actually reads.

Cost is recorded only where it is measurable. Helius and GMGN bill per call so
a per-call estimate is meaningful; Blockscout, the public RPCs, DexScreener,
GeckoTerminal and Jupiter are free and their `est_cost` is NULL rather than
zero -- because zero is a measurement and NULL is the truth.
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager

from . import engine

# Every provider the bot talks to. The names are the vocabulary the dashboard
# groups by, so they are fixed here rather than passed as free text.
SOURCES = ("helius", "gmgn", "blockscout", "blockscout_pro", "rpc",
           "dexscreener", "geckoterminal", "jupiter", "telegram", "claude",
           "zerion", "alchemy", "coingecko", "etherscan", "solscan",
           "nansen")

# Per-call cost in USD where a provider actually bills per call. None means
# free, or billed in a way a single call does not map onto -- and NULL is then
# stored, never 0.0. Deliberately conservative and easy to correct: these are
# estimates and are labelled as such in the column name.
UNIT_COST: dict[str, float | None] = {
    "helius": 0.0000,          # credit-based; set from the plan when known
    "gmgn": None,
    "blockscout": None,
    "blockscout_pro": None,
    "rpc": None,
    "dexscreener": None,
    "geckoterminal": None,
    "jupiter": None,
    "telegram": None,
    "claude": None,            # priced per token, not per call
    # v35 providers, all on free tiers: the limit is a quota, not a bill.
    "zerion": None,
    "alchemy": None,
    "coingecko": None,
    "etherscan": None,
    "solscan": None,
    # Nansen bills in CREDITS, and the credit-to-dollar rate is a property
    # of a plan this process cannot see. The provider quotes the credit cost
    # of each call on the response and that number is stored in
    # `nansen_calls`; converting it to a dollar figure here would be an
    # invention on the one page whose whole job is to be trusted about cost.
    "nansen": None,
}

# Raw rows older than this are rolled up and dropped. The rollup is permanent.
RAW_RETENTION_DAYS = 14

_pending: list[tuple] = []
_FLUSH_AT = 25
#: One background flush at a time (`_flush_soon`).
_flushing = threading.Lock()


def _flush_soon() -> None:
    """Write the buffer in a thread. `record` is called from the event loop
    (every Helius call, every webhook delivery) and its inline flush held
    the store's write lock 9 s on the loop (/health store_lock, 2026-10-28,
    "loading is still slow"). A flush already running takes the rows that
    arrive meanwhile on its next turn."""
    if not _flushing.acquire(blocking=False):
        return

    def run():
        try:
            flush_pending()
        except Exception:                                    # noqa: BLE001
            pass
        finally:
            _flushing.release()
    try:
        threading.Thread(target=run, name="usage-flush", daemon=True).start()
    except Exception:                                        # noqa: BLE001
        _flushing.release()


def record(source: str, category: str, *, chain: str | None = None,
           entity: str | None = None, cache_hit: bool = False,
           latency_ms: int | None = None, ok: bool = True,
           status: str | None = None, retries: int = 0,
           rate_limited: bool = False, est_cost: float | None = None,
           flush: bool = False) -> None:
    """One outbound call, or one cache hit that avoided it.

    Buffered. A row per API call, written individually, would put a database
    write inside the alert path -- which is the one place this package is not
    allowed to cost anything. Buffered writes go out in batches of 25 or
    whenever something asks for a report.
    """
    if est_cost is None:
        est_cost = UNIT_COST.get(source)
        if est_cost == 0.0:
            est_cost = None          # a free call has no cost, not a zero one
    _pending.append((
        source, category, chain, (entity or "")[:120], 1 if cache_hit else 0,
        latency_ms, 1 if ok else 0, status, retries,
        1 if rate_limited else 0, est_cost, int(time.time())))
    if flush:
        flush_pending()
    elif len(_pending) >= _FLUSH_AT:
        _flush_soon()


def flush_pending() -> int:
    """Write the buffer. Safe to call from anywhere, including a shutdown."""
    global _pending
    if not _pending:
        return 0
    rows, _pending = _pending, []
    ok = engine.executemany(
        "INSERT INTO api_usage(source,category,chain,entity,cache_hit,"
        "latency_ms,ok,status,retries,rate_limited,est_cost,ts) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    if not ok:
        # The store is down. Dropped rather than queued forever: usage
        # accounting is diagnostic, and an unbounded buffer in a long-lived
        # process is a leak that outlives the outage that caused it.
        return 0
    for r in rows:
        _bump_daily(r)
    return len(rows)


def _bump_daily(row: tuple) -> None:
    source, category, chain = row[0], row[1], row[2] or ""
    cache_hit, latency, ok = row[4], row[5] or 0, row[6]
    rate_limited, cost, ts = row[9], row[10], row[11]
    day = ts - (ts % 86400)
    engine.execute(
        "INSERT INTO api_usage_daily(day,source,category,chain,calls,"
        "cache_hits,failures,rate_limited,latency_ms_total,est_cost) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (day,source,category,chain) DO UPDATE SET "
        "calls=api_usage_daily.calls+excluded.calls, "
        "cache_hits=api_usage_daily.cache_hits+excluded.cache_hits, "
        "failures=api_usage_daily.failures+excluded.failures, "
        "rate_limited=api_usage_daily.rate_limited+excluded.rate_limited, "
        "latency_ms_total=api_usage_daily.latency_ms_total+excluded.latency_ms_total, "
        "est_cost=api_usage_daily.est_cost+excluded.est_cost",
        (day, source, category, chain, 1, int(cache_hit),
         0 if ok else 1, int(rate_limited), int(latency), float(cost or 0.0)),
        write=True)


@contextmanager
def timed(source: str, category: str, **kw):
    """Wrap a call and record how it went, including how it failed.

        with usage.timed("blockscout", "wallet_history", chain="base"):
            rows = await client.get(...)

    Latency and outcome come out of the context manager rather than out of a
    caller remembering to record both -- the version where the caller does it
    by hand records the successes and forgets the failures, and the failures
    are the interesting half.
    """
    t0 = time.time()
    ok, status = True, None
    try:
        yield
    except Exception as e:
        ok, status = False, type(e).__name__
        raise
    finally:
        record(source, category, latency_ms=int((time.time() - t0) * 1000),
               ok=ok, status=status, **kw)


# Which sources have a cache in front of them that reports its hits.
#
# The distinction this exists for: a source with no caching and a source whose
# cache is not instrumented both come back with `SUM(cache_hit) = 0`, and the
# API Usage page rendered both as "cache hits: 0" -- which reads as "the cache
# never helps" about a cache that does. Anything not in here reports its hit
# count as UNKNOWN rather than as nothing, because that is what it is.
#
# Add a source the moment something calls `record(..., cache_hit=True)` for
# it; leaving one out understates a saving, and putting one in early claims a
# measurement that was never taken.
#
# The list is a floor, never a ceiling: an actual recorded hit always wins
# over it. Caught by `test_api_usage_counts_the_hits_as_well_as_the_calls`,
# which records a blockscout hit directly -- a whitelist that could suppress a
# measurement somebody took is worse than no whitelist, because the number it
# hides is the one that was true.
CACHE_REPORTED = frozenset({"dexscreener", "helius", "gmgn", "claude"})


def summary(hours: int = 24) -> dict:
    """Per-source totals over a window. What /health and the dashboard read."""
    flush_pending()
    cutoff = int(time.time()) - hours * 3600
    rows = engine.query(
        "SELECT source, COUNT(*) AS calls, SUM(cache_hit) AS hits, "
        "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failures, "
        "SUM(rate_limited) AS limited, "
        "SUM(COALESCE(latency_ms,0)) AS latency, "
        "SUM(COALESCE(est_cost,0)) AS cost "
        "FROM api_usage WHERE ts>=? GROUP BY source ORDER BY calls DESC",
        (cutoff,))
    out = {}
    for r in rows:
        calls = int(r["calls"] or 0)
        hits = int(r["hits"] or 0)
        # Live calls are what actually cost something. A source answered
        # entirely from cache shows calls without spend, which is the number
        # worth looking at.
        live = calls - hits
        counted = hits > 0 or r["source"] in CACHE_REPORTED
        out[r["source"]] = {
            # None, not 0, where nothing counts hits for this source. A dash
            # says "we do not know"; a zero says "there were none", and only
            # one of those is true.
            "calls": calls, "cache_hits": hits if counted else None,
            "cache_counted": counted,
            "live": live,
            "failures": int(r["failures"] or 0),
            "rate_limited": int(r["limited"] or 0),
            "avg_ms": round((r["latency"] or 0) / live) if live else None,
            "est_cost": round(float(r["cost"] or 0), 4) or None,
        }
    return {"hours": hours, "sources": out}


def busiest(hours: int = 24, limit: int = 10) -> list[dict]:
    """Which source+category pairs cost the most live calls."""
    flush_pending()
    cutoff = int(time.time()) - hours * 3600
    return engine.query(
        "SELECT source, category, chain, COUNT(*) AS calls, "
        "SUM(cache_hit) AS hits FROM api_usage WHERE ts>=? "
        "GROUP BY source, category, chain "
        "ORDER BY (COUNT(*) - SUM(cache_hit)) DESC LIMIT ?", (cutoff, limit))


def prune(days: int = RAW_RETENTION_DAYS) -> int:
    """Drop raw rows past the retention window. The daily rollup survives."""
    cutoff = int(time.time()) - days * 86400
    n = engine.scalar("SELECT COUNT(*) AS n FROM api_usage WHERE ts<?",
                      (cutoff,), default=0) or 0
    if n:
        engine.execute("DELETE FROM api_usage WHERE ts<?", (cutoff,), write=True)
    return int(n)


def failure_digest(hours: int = 24, limit: int = 12,
                   source: str | None = None) -> list[dict]:
    """Repeated provider failures, collapsed into one line each (§18).

    The activity feed printed one row per refusal, so a rate-limited hour
    read as forty identical lines and buried everything an operator actually
    needed to see. Nothing is lost: the count, the first and the latest are
    all here, and the raw rows are still in `api_usage`.

    Grouped in SQL, so a busy day costs one query rather than a scan the
    page has to fold up itself.
    """
    try:
        flush_pending()
    except Exception:
        pass
    cutoff = int(time.time()) - hours * 3600
    # Never raises into a page. `api_usage` is the one table with a retention
    # policy and the one a fresh store may not have yet, and a diagnostics
    # panel is the last thing that should take a dashboard down.
    try:
        # `source` narrows it to one provider, because the panel sits on a
        # page with a Provider filter and used to ignore it: picking
        # `helius` left a table listing every provider's refusals, under
        # a chip saying helius.
        src_sql = " AND source=?" if source else ""
        rows = engine.query(
            "SELECT source, category, "
            "SUM(CASE WHEN rate_limited=1 THEN 1 ELSE 0 END) AS limited, "
            "COUNT(*) AS n, MIN(ts) AS first_ts, MAX(ts) AS last_ts, "
            "MAX(status) AS status "
            f"FROM api_usage WHERE ts>=? AND ok=0{src_sql} "
            "GROUP BY source, category ORDER BY n DESC LIMIT ?",
            ((cutoff, source, int(limit)) if source
             else (cutoff, int(limit)))) or []
    except Exception:
        return []
    out: list[dict] = []
    for r in rows:
        n = int(r["n"] or 0)
        limited = int(r["limited"] or 0)
        out.append({
            "source": r["source"], "category": r["category"],
            "count": n, "rate_limited": limited,
            "first_ts": r["first_ts"], "last_ts": r["last_ts"],
            "status": r.get("status"),
            # The sentence the feed shows instead of forty stack traces.
            "headline": (f"{r['source']} rate limited" if limited >= n / 2
                         else f"{r['source']} failing"),
            "detail": (f"{n} refusal(s) on {r['category']}"
                       + (f", HTTP {r['status']}" if r.get("status") else "")),
        })
    return out


# What each recorded category is FOR, where that is knowable. §20 asks for
# the feature responsible; what `api_usage` actually stores is the technical
# operation -- an RPC method, an endpoint path -- because that is what the
# call sites had to hand. These are the ones whose purpose is unambiguous.
#
# Deliberately partial. Attributing every call to a feature means threading a
# label through every call site, and a guessed attribution on a cost page is
# worse than an honest "operation" column: it would send somebody optimising
# the wrong thing.
CATEGORY_PURPOSE = {
    "eth_getLogs": "chain-wide deployment scan, and the Base/ETH buy sweep",
    "eth_getTransactionByHash": "deployer resolution",
    # Recorded by intel/deployer.py with its own prefix, so these cannot be
    # confused with the same RPC methods called for wallet history.
    "deployer:getSignaturesForAddress": "deployer resolution",
    "deployer:getTransaction": "deployer resolution",
    "eth_getBlockByNumber": "deployment timestamps",
    "eth_blockNumber": "sweep and scan cursors",
    "eth_call": "token metadata",
    "getSignaturesForAddress": "wallet history and deployer resolution",
    "getTransaction": "deployer resolution",
    "searchAssets": "wallet portfolio valuation",
    "getAccountInfo": "token and mint metadata",
    "market": "market snapshots for cards and the watchboard",
    "alert_performance": "alert follow-up pricing",
    "tracking": "tracking subscription checks",
    "addresses": "explorer wallet reads",
    "transactions": "explorer wallet history",
}


def by_category(hours: int = 24, limit: int = 40) -> list[dict]:
    """Where a provider's calls actually went (§20).

    The page showed one number per provider -- "DexScreener 8,132" -- which
    says a cost exists and nothing about what to do about it.
    """
    try:
        flush_pending()
    except Exception:
        pass
    cutoff = int(time.time()) - hours * 3600
    try:
        rows = engine.query(
            "SELECT source, category, COUNT(*) AS calls, "
            "SUM(cache_hit) AS hits, "
            "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failures, "
            "SUM(rate_limited) AS limited, "
            "AVG(COALESCE(latency_ms,0)) AS avg_ms "
            "FROM api_usage WHERE ts>=? GROUP BY source, category "
            "ORDER BY calls DESC LIMIT ?", (cutoff, int(limit))) or []
    except Exception:
        return []
    out = []
    for r in rows:
        calls = int(r["calls"] or 0)
        hits = int(r["hits"] or 0)
        out.append({
            "source": r["source"], "category": r["category"],
            "calls": calls, "cache_hits": hits, "live": max(0, calls - hits),
            "failures": int(r["failures"] or 0),
            "rate_limited": int(r["limited"] or 0),
            "avg_ms": round(float(r["avg_ms"] or 0), 1),
            # None where we cannot say, rather than a guess.
            "purpose": CATEGORY_PURPOSE.get(r["category"]),
        })
    return out


NOT_ATTRIBUTED = "not attributed"


def breakdown(hours: int = 24, top: int = 40) -> dict:
    """Where the calls went, three ways, from one grouped read.

    Part 32 asks for provider usage broken down by FEATURE and by CHAIN. Both
    are rollups of the same rows `by_category` already reads, so they come
    from the same query -- grouped by chain as well -- rather than two more
    passes over a day of `api_usage`.

    A feature is the category's `purpose` where that is recorded
    unambiguously, Telegram for Telegram's own calls, and "not attributed"
    otherwise. The unattributed share is reported, not spread across the
    others: a guessed attribution on a cost page sends somebody optimising
    the wrong thing.
    """
    try:
        flush_pending()
    except Exception:
        pass
    cutoff = int(time.time()) - int(hours) * 3600
    try:
        rows = engine.query(
            "SELECT source, category, chain, COUNT(*) AS calls, "
            "SUM(cache_hit) AS hits, "
            "SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS failures, "
            "SUM(rate_limited) AS limited, "
            "SUM(COALESCE(latency_ms,0)) AS ms "
            "FROM api_usage WHERE ts>=? GROUP BY source, category, chain",
            (cutoff,)) or []
    except Exception:
        return {"by_category": [], "by_feature": [], "by_chain": []}

    def blank():
        return {"calls": 0, "cache_hits": 0, "failures": 0,
                "rate_limited": 0, "ms": 0, "sources": {}}

    cats: dict = {}
    feats: dict = {}
    chains_: dict = {}
    for r in rows:
        calls = int(r["calls"] or 0)
        hits = int(r["hits"] or 0)
        fails = int(r["failures"] or 0)
        limited = int(r["limited"] or 0)
        ms = int(r["ms"] or 0)
        purpose = CATEGORY_PURPOSE.get(r["category"])
        feature = ("Telegram" if r["source"] == "telegram"
                   else purpose or NOT_ATTRIBUTED)
        for bucket, key in ((cats, (r["source"], r["category"])),
                            (feats, feature),
                            (chains_, r["chain"] or "none recorded")):
            b = bucket.setdefault(key, blank())
            b["calls"] += calls
            b["cache_hits"] += hits
            b["failures"] += fails
            b["rate_limited"] += limited
            b["ms"] += ms
            b["sources"][r["source"]] = b["sources"].get(r["source"], 0) + calls

    def finish(b: dict) -> dict:
        calls = b["calls"]
        return {"calls": calls, "cache_hits": b["cache_hits"],
                "live": max(0, calls - b["cache_hits"]),
                "failures": b["failures"], "rate_limited": b["rate_limited"],
                "avg_ms": round(b["ms"] / calls, 1) if calls else 0.0,
                "sources": dict(sorted(b["sources"].items(),
                                       key=lambda kv: -kv[1]))}

    by_category = sorted(
        ({"source": s, "category": c, "purpose": CATEGORY_PURPOSE.get(c),
          **{k: v for k, v in finish(b).items() if k != "sources"}}
         for (s, c), b in cats.items()),
        key=lambda x: -x["calls"])[:int(top)]
    by_feature = sorted(({"feature": f, **finish(b)} for f, b in feats.items()),
                        key=lambda x: -x["calls"])
    by_chain = sorted(({"chain": c, **finish(b)} for c, b in chains_.items()),
                      key=lambda x: -x["calls"])
    return {"by_category": by_category, "by_feature": by_feature,
            "by_chain": by_chain}
