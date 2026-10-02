"""Behavioural traits an entity earned, measured against the population.

Traits, not identities, and multi-label by construction. A wallet is every
trait it qualifies for and most wallets are none -- which is the point: a
label everything carries distinguishes nothing, and the brief is explicit
that no entity should be forced into exactly one box.

**The thresholds are not written down here.** Each measure is computed for
every entity in the pass, and a trait is granted to the tail of the
population's own distribution -- the top or bottom decile of what this store
actually contains. A hardcoded "an early buyer enters within five minutes"
would be a guess about a market that changes, and worse, it would keep
granting the same trait to everybody as the market moved. Deciles move with
the data.

Every trait needs `MIN_ARCHETYPE_SAMPLE` of the entity's own record behind
it, and the sample is stored on the row. A trait from three trades is a first
impression, and the page has to be able to tell one from a finding.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import norm_address, safe

from . import contract as c

# Which tail of the population earns a trait.
TOP_DECILE = 0.90
BOTTOM_DECILE = 0.10
# Entities looked at per pass, and rows read per entity. Both bounded.
MAX_ENTITIES = 400
MAX_ROWS = 300
# A regular-interval wallet is bot-like. The measure is the spread of its
# gaps relative to their middle: a machine's gaps barely vary and a person's
# vary a great deal.
BOT_SPREAD = 0.15


def _now() -> int:
    return int(time.time())


def _pct(values, q):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    i = min(len(vals) - 1, max(0, int(round(q * (len(vals) - 1)))))
    return vals[i]


def _median(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    n = len(vals)
    mid = n // 2
    return vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0


# ===========================================================================
# What each entity measures
# ===========================================================================

@safe({})
def wallet_measures(chain: str, wallet: str, now: int) -> dict:
    """The numbers a wallet's traits are decided from. All from `trades`."""
    w = norm_address(chain, wallet)
    rows = engine.query(
        "SELECT token, side, usd, ts FROM trades WHERE chain=? AND wallet=? "
        "ORDER BY ts ASC LIMIT ?", (chain, w, MAX_ROWS)) or []
    if len(rows) < c.MIN_ARCHETYPE_SAMPLE:
        return {"sample": len(rows), "state": c.INSUFFICIENT_DATA}

    buys = [r for r in rows if r.get("side") == "buy"]
    sells = [r for r in rows if r.get("side") == "sell"]
    sizes = [float(r["usd"]) for r in rows if r.get("usd") is not None]
    stamps = [int(r["ts"]) for r in rows if r.get("ts")]
    gaps = [b - a for a, b in zip(stamps, stamps[1:])] if len(stamps) > 1 \
        else []

    # How early it enters, against the first trade this bot recorded for the
    # token. A floor on the token's age rather than its launch, which is what
    # the profile layer already says about the same measure.
    lateness = []
    for r in buys[:60]:
        first = engine.scalar(
            "SELECT MIN(ts) AS t FROM trades WHERE chain=? AND token=?",
            (chain, r.get("token")))
        if first and r.get("ts"):
            lateness.append(max(0, int(r["ts"]) - int(first)))

    # How long it holds: first buy to first sell, per token it has done both
    # in. Unknown when it has not sold, which is NOT a long hold.
    holds = []
    by_token: dict = {}
    for r in rows:
        by_token.setdefault(r.get("token"), []).append(r)
    for token, trades in by_token.items():
        first_buy = next((t["ts"] for t in trades if t.get("side") == "buy"),
                         None)
        first_sell = next((t["ts"] for t in trades if t.get("side") == "sell"),
                          None)
        if first_buy and first_sell and first_sell > first_buy:
            holds.append(int(first_sell) - int(first_buy))

    spread = None
    if len(gaps) >= 4:
        mid = _median(gaps) or 0
        if mid > 0:
            spread = (_median([abs(g - mid) for g in gaps]) or 0) / float(mid)

    return {
        "state": c.COMPUTED,
        "sample": len(rows),
        "buys": len(buys), "sells": len(sells),
        "tokens": len(by_token),
        "median_size": _median(sizes),
        "median_lateness": _median(lateness),
        "median_hold": _median(holds) if holds else None,
        "sell_ratio": (len(sells) / float(len(rows))) if rows else None,
        "gap_spread": spread,
        "size_growth": ((_median(sizes[len(sizes) // 2:]) or 0)
                        / (_median(sizes[:len(sizes) // 2]) or 1)
                        if len(sizes) >= 8 else None),
    }


@safe({})
def deployer_measures(chain: str, deployer: str, now: int) -> dict:
    d = norm_address(chain, deployer)
    rows = engine.query(
        "SELECT COALESCE(deployed_at, detected_at) AS ts FROM deployments "
        "WHERE chain=? AND deployer=? ORDER BY ts ASC LIMIT ?",
        (chain, d, MAX_ROWS)) or []
    stamps = [int(r["ts"]) for r in rows if r.get("ts")]
    if len(stamps) < c.MIN_ARCHETYPE_SAMPLE:
        return {"sample": len(stamps), "state": c.INSUFFICIENT_DATA}
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    mid = _median(gaps) or 0
    spread = ((_median([abs(g - mid) for g in gaps]) or 0) / float(mid)
              if mid > 0 else None)
    # `is_exchange` means the SOURCE is a named service, which is exactly
    # the question here -- but it is asked as a column rather than trusted
    # blindly, because rows written before the semantics were split can still
    # carry the old either-end value until the reconciliation pass reaches
    # them. `flags_at IS NOT NULL` is how a reconciled row says so.
    funders = int(engine.scalar(
        "SELECT COUNT(DISTINCT src) AS n FROM funding_edges WHERE chain=? "
        "AND dst=? AND (is_exchange=0 OR flags_at IS NULL)",
        (chain, d), default=0) or 0)
    return {"state": c.COMPUTED, "sample": len(stamps),
            "launches": len(stamps), "median_gap": mid,
            "gap_spread": spread, "distinct_funders": funders,
            "quiet_before_last": (stamps[-1] - stamps[-2]) if len(stamps) > 1
            else None}


@safe({})
def token_measures(chain: str, token: str, now: int) -> dict:
    t = norm_address(chain, token)
    rows = engine.query(
        "SELECT wallet, side, usd, ts FROM trades WHERE chain=? AND token=? "
        "ORDER BY ts ASC LIMIT ?", (chain, t, MAX_ROWS)) or []
    if len(rows) < c.MIN_ARCHETYPE_SAMPLE:
        return {"sample": len(rows), "state": c.INSUFFICIENT_DATA}
    stamps = [int(r["ts"]) for r in rows if r.get("ts")]
    buyers = {r["wallet"] for r in rows if r.get("side") == "buy"}
    first = min(stamps) if stamps else None
    early = [r for r in rows if first and int(r.get("ts") or 0) - first <= 300]
    liq = engine.query(
        "SELECT liquidity_usd, ts FROM token_performance_snapshots "
        "WHERE chain=? AND token=? AND liquidity_usd IS NOT NULL "
        "ORDER BY ts ASC LIMIT 50", (chain, t)) or []
    trend = None
    if len(liq) >= 2:
        a, b = float(liq[0]["liquidity_usd"]), float(liq[-1]["liquidity_usd"])
        trend = (b - a) / a if a > 0 else None
    swings = None
    if len(liq) >= 4:
        vals = [float(r["liquidity_usd"]) for r in liq]
        mid = _median(vals) or 0
        swings = ((_median([abs(v - mid) for v in vals]) or 0) / float(mid)
                  if mid > 0 else None)
    return {"state": c.COMPUTED, "sample": len(rows), "buyers": len(buyers),
            "early_trades": len(early), "span_s": (max(stamps) - first)
            if stamps else None, "liquidity_trend": trend,
            "liquidity_swing": swings,
            "early_share": (len(early) / float(len(rows))) if rows else None}


# ===========================================================================
# Granting the traits
# ===========================================================================

def _grant(measures: dict, cuts: dict, entity_type: str) -> list:
    """Which traits this entity's numbers earn, given the population's."""
    got = []
    m = measures

    def high(key):
        cut = cuts.get(f"{key}_high")
        v = m.get(key)
        return v is not None and cut is not None and v >= cut

    def low(key):
        cut = cuts.get(f"{key}_low")
        v = m.get(key)
        return v is not None and cut is not None and v <= cut

    if entity_type == c.E_WALLET:
        if low("median_lateness"):
            got.append((c.A_EARLY_BUYER, m.get("median_lateness")))
        if high("median_size"):
            got.append((c.A_ACCUMULATOR, m.get("median_size")))
        if high("sell_ratio") and m.get("sells", 0) >= 3:
            got.append((c.A_PROFIT_TAKER, m.get("sell_ratio")))
        if low("median_hold") and m.get("median_hold") is not None:
            got.append((c.A_FAST_EXIT, m.get("median_hold")))
        if high("median_hold"):
            got.append((c.A_LONG_HOLD, m.get("median_hold")))
        if high("median_lateness"):
            got.append((c.A_MOMENTUM, m.get("median_lateness")))
        if high("size_growth"):
            got.append((c.A_ACCUMULATOR, m.get("size_growth")))
        spread = m.get("gap_spread")
        if spread is not None and spread <= BOT_SPREAD and m.get("sample", 0) >= 12:
            got.append((c.A_BOT_LIKE, spread))
        if (m.get("sell_ratio") is not None
                and 0.4 <= m["sell_ratio"] <= 0.6
                and m.get("tokens", 0) <= 3 and m.get("sample", 0) >= 20):
            # Buys and sells the same few tokens in near-equal measure: the
            # shape of providing liquidity rather than taking a position.
            got.append((c.A_MM_LIKE, m["sell_ratio"]))
    elif entity_type == c.E_DEPLOYER:
        if high("launches"):
            got.append((c.D_FREQUENT, m.get("launches")))
        if low("gap_spread"):
            got.append((c.D_STEADY_CADENCE, m.get("gap_spread")))
        if high("quiet_before_last"):
            got.append((c.D_REACTIVATED, m.get("quiet_before_last")))
        if m.get("distinct_funders") == 1 and m.get("launches", 0) >= 3:
            got.append((c.D_SERIAL_FUNDER, 1))
    elif entity_type == c.E_TOKEN:
        if high("early_share"):
            got.append((c.T_FAST_LAUNCH, m.get("early_share")))
        if low("early_share"):
            got.append((c.T_SLOW_ACCUMULATION, m.get("early_share")))
        if high("liquidity_trend"):
            got.append((c.T_LIQUIDITY_GROWING, m.get("liquidity_trend")))
        if high("liquidity_swing"):
            got.append((c.T_LIQUIDITY_UNSTABLE, m.get("liquidity_swing")))
    # De-duplicated, keeping the strongest score for a trait granted twice.
    best: dict = {}
    for name, score in got:
        if name not in best or (score or 0) > (best[name] or 0):
            best[name] = score
    return sorted(best.items())


def cutoffs(population: list, keys) -> dict:
    """The deciles this store's own entities sit at, per measure.

    A cut is only produced when the distribution has a TAIL to cut. If most
    entities share a value -- every wallet trading the same size, every
    deployer on the same cadence -- the ninetieth percentile equals the
    middle, `value >= cut` is true of everybody, and the trait is granted to
    the entire population. Measured on the fixture: LARGE_ACCUMULATOR went to
    fifteen wallets out of fifteen, which is a label that distinguishes
    nothing while looking like a finding.

    So a degenerate measure produces no cut and grants no trait, and the
    population is reported as having no spread on it rather than as being
    uniformly remarkable.
    """
    cuts = {}
    for key in keys:
        vals = [m.get(key) for m in population if m.get(key) is not None]
        if len(vals) < c.MIN_ARCHETYPE_SAMPLE:
            continue
        mid = _median(vals)
        top, bottom = _pct(vals, TOP_DECILE), _pct(vals, BOTTOM_DECILE)
        if mid is None:
            continue
        if top is not None and top > mid:
            cuts[f"{key}_high"] = top
        if bottom is not None and bottom < mid:
            cuts[f"{key}_low"] = bottom
    return cuts


@safe(0)
def _store(chain, entity_type, entity_id, archetype, score, sample, quality,
           evidence, now) -> int:
    return 1 if engine.execute(
        "INSERT INTO entity_archetypes(chain,entity_type,entity_id,archetype,"
        "score,sample,quality,evidence,first_seen,last_seen) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain, entity_type, entity_id, archetype) DO UPDATE SET "
        "score=excluded.score, sample=excluded.sample, "
        "quality=excluded.quality, evidence=excluded.evidence, "
        "last_seen=excluded.last_seen",
        (chain, entity_type, entity_id, archetype,
         float(score) if score is not None else None, int(sample), quality,
         engine.encode(evidence), now, now), write=True) else 0


_MEASURE_KEYS = {
    c.E_WALLET: ("median_size", "median_lateness", "median_hold",
                 "sell_ratio", "gap_spread", "size_growth"),
    c.E_DEPLOYER: ("launches", "median_gap", "gap_spread",
                   "quiet_before_last"),
    c.E_TOKEN: ("buyers", "early_share", "liquidity_trend",
                "liquidity_swing"),
}
_MEASURERS = {c.E_WALLET: wallet_measures, c.E_DEPLOYER: deployer_measures,
              c.E_TOKEN: token_measures}
_SUBJECTS = {
    c.E_WALLET: ("SELECT chain, wallet AS id, COUNT(*) AS n FROM trades "
                 "GROUP BY chain, wallet HAVING COUNT(*)>=? "
                 "ORDER BY COUNT(*) DESC LIMIT ?"),
    c.E_DEPLOYER: ("SELECT chain, deployer AS id, COUNT(*) AS n FROM "
                   "deployments WHERE deployer IS NOT NULL "
                   "GROUP BY chain, deployer HAVING COUNT(*)>=? "
                   "ORDER BY COUNT(*) DESC LIMIT ?"),
    c.E_TOKEN: ("SELECT chain, token AS id, COUNT(*) AS n FROM trades "
                "GROUP BY chain, token HAVING COUNT(*)>=? "
                "ORDER BY COUNT(*) DESC LIMIT ?"),
}


@safe({"granted": 0, "entities": 0, "state": c.UNAVAILABLE})
def refresh(entity_type: str = c.E_WALLET, *, limit: int = MAX_ENTITIES,
            now: int | None = None) -> dict:
    """Measure the population, then grant traits to its tails. Bounded.

    Two passes on purpose: a decile cannot be known until every entity has
    been measured, and granting a trait from a threshold computed on a
    partial population would mean the same wallet earning a trait or not
    depending on how many others were read that day.
    """
    now = int(now or _now())
    measurer = _MEASURERS.get(entity_type)
    if not measurer:
        return {"granted": 0, "entities": 0, "state": c.NOT_APPLICABLE,
                "why": f"no measures are defined for {entity_type}"}

    subjects = engine.query(_SUBJECTS[entity_type],
                            (c.MIN_ARCHETYPE_SAMPLE,
                             max(1, min(int(limit), MAX_ENTITIES)))) or []
    measured = []
    for row in subjects:
        m = measurer(row["chain"], row["id"], now)
        if m.get("state") != c.COMPUTED:
            continue
        m["_chain"], m["_id"] = row["chain"], row["id"]
        measured.append(m)

    if len(measured) < c.MIN_ARCHETYPE_SAMPLE:
        return {"granted": 0, "entities": len(measured),
                "state": c.INSUFFICIENT_DATA,
                "why": (f"{len(measured)} entities with enough of their own "
                        f"record is too few to take a decile from")}

    cuts = cutoffs(measured, _MEASURE_KEYS[entity_type])
    granted = 0
    for m in measured:
        for archetype, score in _grant(m, cuts, entity_type):
            quality = (c.MEDIUM if m["sample"] >= c.MIN_ARCHETYPE_SAMPLE * 3
                       else c.LOW)
            granted += _store(
                m["_chain"], entity_type, m["_id"], archetype, score,
                m["sample"], quality,
                {k: v for k, v in m.items() if not k.startswith("_")}, now)
    return {"granted": granted, "entities": len(measured),
            "cutoffs": cuts, "state": c.COMPUTED,
            "why": ("traits are granted to the tails of this store's own "
                    "distribution, so they move as the data does")}


# ------------------------------------------------------------- the reads --

@safe([])
def of(chain: str, entity_type: str, entity_id: str) -> list:
    rows = engine.query(
        "SELECT * FROM entity_archetypes WHERE chain=? AND entity_type=? "
        "AND entity_id=? ORDER BY archetype",
        (chain, entity_type, norm_address(chain, entity_id))) or []
    for r in rows:
        r["evidence"] = engine.decode(r.get("evidence")) or {}
    return rows


@safe([])
def population(entity_type: str | None = None, limit: int = 100) -> list:
    """Each archetype with how many entities carry it, and an example."""
    where, args = [], []
    if entity_type:
        where.append("entity_type=?")
        args.append(entity_type)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    rows = engine.query(
        f"SELECT entity_type, archetype, COUNT(*) AS size, "
        f"AVG(sample) AS avg_sample, MAX(last_seen) AS last_seen "
        f"FROM entity_archetypes{clause} GROUP BY entity_type, archetype "
        f"ORDER BY COUNT(*) DESC LIMIT ?",
        (*args, max(1, int(limit)))) or []
    # ONE QUERY FOR EVERY EXAMPLE, not one per archetype. This issued a
    # `LIMIT 3` read inside the loop, so a hundred archetypes was a
    # hundred and one queries -- the N+1 §25 names, wearing the same
    # disguise it always wears: a one-line call inside a `for`.
    #
    # The window function does the per-archetype ordering in SQL (SQLite
    # 3.25+ and Postgres both have it), and the outer WHERE takes the top
    # three of each group. Scoped to the archetypes actually listed above,
    # so the rank is computed over the rows that will be read and not over
    # the whole table.
    want = [(r["entity_type"], r["archetype"]) for r in rows]
    examples: dict = {}
    if want:
        pairs = " OR ".join("(entity_type=? AND archetype=?)" for _ in want)
        flat: list = []
        for et, at in want:
            flat += [et, at]
        for x in engine.query(
                f"SELECT entity_type, archetype, chain, entity_id, score, "
                f"sample FROM (SELECT entity_type, archetype, chain, "
                f"entity_id, score, sample, ROW_NUMBER() OVER ("
                f"PARTITION BY entity_type, archetype ORDER BY sample DESC"
                f") AS rn FROM entity_archetypes WHERE {pairs}) t "
                f"WHERE rn <= 3", flat) or []:
            examples.setdefault((x["entity_type"], x["archetype"]), []).append(
                {"chain": x["chain"], "entity_id": x["entity_id"],
                 "score": x["score"], "sample": x["sample"]})
    for r in rows:
        r["examples"] = examples.get((r["entity_type"], r["archetype"])) or []
        r["avg_sample"] = round(float(r.get("avg_sample") or 0), 1)
    return rows
