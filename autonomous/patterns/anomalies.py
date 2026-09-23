"""Something an entity did that its OWN history does not explain.

UNUSUAL, and nothing more. The brief is explicit and the distinction is the
whole value: an anomaly is not a finding, not a warning and not a verdict --
it is a flag that says "this does not look like the rest of this entity's
record", and an investigation decides why. A wallet trading eighty times its
usual size might be a fund rebalancing, a new owner, or nothing at all.

Two rules do the work.

**Against ITSELF, not against the population.** A $50,000 buy is routine for
one wallet and unprecedented for another, and a single global cutoff cannot
tell them apart. Every baseline here is built from the entity's own earlier
rows.

**Median and MAD, never mean and standard deviation.** One $400,000 buy in a
wallet's record moves a mean enough to hide itself: the outlier inflates the
very number it is being compared against, and the more extreme it is the
better it hides. The median absolute deviation does not move, which is the
entire reason for using it.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import norm_address, safe

from . import contract as c

# A robust deviation needs a scale that is not zero. A wallet that has made
# forty identical $500 trades has a MAD of zero, and every different number
# would be infinitely unusual -- so a floor is applied, expressed as a share
# of the median rather than as dollars, because the right floor for a $500
# wallet and a $500,000 wallet are not the same number.
MIN_SCALE_FRACTION = 0.10
# Rows read per entity when building a baseline. Bounded like everything
# else: an entity with ten thousand trades does not get a ten-thousand-row
# read every pass.
BASELINE_ROWS = 400
# How far back an anomaly pass looks for new behaviour.
WINDOW_S = 7 * 86400


def _now() -> int:
    return int(time.time())


def _median(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    n = len(vals)
    mid = n // 2
    return vals[mid] if n % 2 else (vals[mid - 1] + vals[mid]) / 2.0


def deviation(value, history) -> dict:
    """How unusual one number is against a list of earlier ones.

    Returns the arithmetic, always, so a row can show its own working: the
    baseline, the scale, and how many observations the scale came from. A
    deviation with no sample beside it is a number nobody can argue with.
    """
    clean = [float(h) for h in (history or []) if h is not None]
    if len(clean) < c.MIN_BASELINE_SAMPLE:
        return {"state": c.INSUFFICIENT_DATA, "sample": len(clean),
                "why": (f"{len(clean)} earlier observations is under the "
                        f"floor of {c.MIN_BASELINE_SAMPLE}; this entity has "
                        f"no baseline yet")}
    med = _median(clean)
    if med is None or value is None:
        return {"state": c.UNKNOWN, "sample": len(clean),
                "why": "there is no number to compare"}
    mad = _median([abs(x - med) for x in clean]) or 0.0
    # 1.4826 makes the MAD comparable to a standard deviation for normal
    # data, which is what makes the sigma threshold mean the usual thing.
    scale = max(mad * 1.4826, abs(med) * MIN_SCALE_FRACTION)
    if scale <= 0:
        return {"state": c.INSUFFICIENT_DATA, "sample": len(clean),
                "why": "this entity's history has no spread to measure "
                       "against"}
    return {"state": c.COMPUTED, "sample": len(clean), "baseline": med,
            "scale": round(scale, 6), "observed": float(value),
            "deviation": round((float(value) - med) / scale, 2)}


def _key(chain, entity_type, entity_id, kind, ts) -> str:
    return c._fp(chain, entity_type, entity_id, kind, int(ts))


@safe(None)
def _store(chain, entity_type, entity_id, kind, ts, got, why) -> dict | None:
    key = _key(chain, entity_type, entity_id, kind, ts)
    now = _now()
    engine.execute(
        "INSERT INTO entity_anomalies(anomaly_key,chain,entity_type,"
        "entity_id,kind,ts,baseline,observed,deviation,sample,data_state,why,"
        "evidence,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (anomaly_key) DO NOTHING",
        (key, chain, entity_type, entity_id, kind, int(ts),
         got.get("baseline"), got.get("observed"), got.get("deviation"),
         got.get("sample", 0), got.get("state") or c.COMPUTED, why,
         engine.encode({k: v for k, v in got.items() if k != "state"}), now),
        write=True)
    return {"anomaly_key": key, "kind": kind, "why": why, **got}


# ===========================================================================
# Wallets against their own record
# ===========================================================================

@safe([])
def wallet_size(chain: str, wallet: str, *, since: int | None = None,
                now: int | None = None) -> list:
    """A trade far outside the size this wallet usually trades.

    The baseline is every trade BEFORE the one being judged, so a burst
    cannot raise the bar it is measured against -- which is how a wallet that
    suddenly starts trading large would hide its own change by the third
    trade.
    """
    now = int(now or _now())
    since = int(since or (now - WINDOW_S))
    w = norm_address(chain, wallet)
    rows = engine.query(
        "SELECT id, usd, ts FROM trades WHERE chain=? AND wallet=? "
        "AND usd IS NOT NULL ORDER BY ts ASC LIMIT ?",
        (chain, w, BASELINE_ROWS)) or []
    out = []
    for i, row in enumerate(rows):
        if int(row.get("ts") or 0) < since:
            continue
        history = [r["usd"] for r in rows[:i]]
        got = deviation(row.get("usd"), history)
        if got.get("state") != c.COMPUTED:
            continue
        if abs(got["deviation"]) < c.DEVIATION_SIGMA:
            continue
        why = (f"${float(row['usd']):,.0f} against a usual ${got['baseline']:,.0f} "
               f"over {got['sample']} earlier trades")
        made = _store(chain, c.E_WALLET, w, c.AN_SIZE, row["ts"], got, why)
        if made:
            out.append(made)
    return out


@safe([])
def wallet_cadence(chain: str, wallet: str, *, now: int | None = None) -> list:
    """A burst of activity far outside this wallet's usual rhythm."""
    now = int(now or _now())
    w = norm_address(chain, wallet)
    rows = engine.query(
        "SELECT ts FROM trades WHERE chain=? AND wallet=? ORDER BY ts ASC "
        "LIMIT ?", (chain, w, BASELINE_ROWS)) or []
    stamps = [int(r["ts"]) for r in rows if r.get("ts")]
    if len(stamps) < c.MIN_BASELINE_SAMPLE + 1:
        return []
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    latest = gaps[-1]
    # A SHORT gap is the anomaly here: a wallet that usually waits a day and
    # suddenly trades twice in a minute. A long gap is dormancy, which the
    # product already has an owner for.
    got = deviation(latest, gaps[:-1])
    if got.get("state") != c.COMPUTED or got["deviation"] > -c.DEVIATION_SIGMA:
        return []
    why = (f"{latest}s between trades against a usual "
           f"{int(got['baseline'])}s over {got['sample']} earlier gaps")
    made = _store(chain, c.E_WALLET, w, c.AN_CADENCE, stamps[-1], got, why)
    return [made] if made else []


@safe([])
def deployer_cadence(chain: str, deployer: str, *,
                     now: int | None = None) -> list:
    """A deployer launching far faster than it usually does."""
    now = int(now or _now())
    d = norm_address(chain, deployer)
    rows = engine.query(
        "SELECT COALESCE(deployed_at, detected_at) AS ts FROM deployments "
        "WHERE chain=? AND deployer=? ORDER BY ts ASC LIMIT ?",
        (chain, d, BASELINE_ROWS)) or []
    stamps = [int(r["ts"]) for r in rows if r.get("ts")]
    if len(stamps) < c.MIN_BASELINE_SAMPLE + 1:
        return []
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    got = deviation(gaps[-1], gaps[:-1])
    if got.get("state") != c.COMPUTED or got["deviation"] > -c.DEVIATION_SIGMA:
        return []
    why = (f"{gaps[-1] // 3600}h between launches against a usual "
           f"{int(got['baseline']) // 3600}h over {got['sample']} earlier "
           f"gaps")
    made = _store(chain, c.E_DEPLOYER, d, c.AN_CADENCE, stamps[-1], got, why)
    return [made] if made else []


@safe([])
def synchronised_entry(chain: str, token: str, *, window_s: int = 30,
                       now: int | None = None) -> list:
    """Several wallets entering one token inside a few seconds.

    Coordination EVIDENCE and never a claim of ownership. Wallets can enter
    together because they are run by one person, because they follow the same
    signal, or because a bot fires on the same trigger they do -- and this
    cannot tell those apart, so it says what it measured and stops.
    """
    now = int(now or _now())
    t = norm_address(chain, token)
    rows = engine.query(
        "SELECT wallet, ts FROM trades WHERE chain=? AND token=? "
        "AND side='buy' ORDER BY ts ASC LIMIT ?",
        (chain, t, BASELINE_ROWS)) or []
    if len(rows) < 3:
        return []
    out, i = [], 0
    while i < len(rows):
        start = int(rows[i]["ts"] or 0)
        group = [r for r in rows[i:]
                 if int(r.get("ts") or 0) - start <= window_s]
        wallets = {r["wallet"] for r in group if r.get("wallet")}
        if len(wallets) >= 3:
            got = {"state": c.COMPUTED, "sample": len(rows),
                   "baseline": float(window_s), "observed": float(len(wallets)),
                   "deviation": float(len(wallets)),
                   "wallets": sorted(wallets)[:12]}
            why = (f"{len(wallets)} wallets bought within {window_s}s of each "
                   f"other; evidence of coordination, not proof of shared "
                   f"ownership")
            made = _store(chain, c.E_TOKEN, t, c.AN_SYNCHRONY, start, got, why)
            if made:
                out.append(made)
            i += len(group)
        else:
            i += 1
    return out


# ===========================================================================
# The reads
# ===========================================================================

@safe([])
def recent(*, chain=None, entity_type=None, kind=None, limit: int = 100,
           offset: int = 0) -> list:
    where, args = [], []
    for col, val in (("chain", chain), ("entity_type", entity_type),
                     ("kind", kind)):
        if val:
            where.append(f"{col}=?")
            args.append(val)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    rows = engine.query(
        f"SELECT * FROM entity_anomalies{clause} ORDER BY ts DESC, id DESC "
        f"LIMIT ? OFFSET ?",
        (*args, max(1, min(int(limit), 500)), max(0, int(offset)))) or []
    for r in rows:
        r["evidence"] = engine.decode(r.get("evidence")) or {}
    return rows


@safe(0)
def count(*, chain=None, entity_type=None, kind=None) -> int:
    where, args = [], []
    for col, val in (("chain", chain), ("entity_type", entity_type),
                     ("kind", kind)):
        if val:
            where.append(f"{col}=?")
            args.append(val)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    return int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM entity_anomalies{clause}", tuple(args),
        default=0) or 0)


@safe({})
def counts_by_kind() -> dict:
    got = {k: 0 for k in c.ANOMALY_KINDS}
    for r in engine.query("SELECT kind, COUNT(*) AS n FROM entity_anomalies "
                          "GROUP BY kind") or []:
        if r.get("kind") in got:
            got[r["kind"]] = int(r.get("n") or 0)
    return got


# ===========================================================================
# The pass
# ===========================================================================

@safe({"found": 0, "entities": 0, "state": c.UNAVAILABLE})
def sweep(*, limit: int = 40, since: int | None = None,
          now: int | None = None) -> dict:
    """Look at the entities that have been active lately. Bounded.

    Only entities with NEW activity: an anomaly is about a change, and an
    entity that has done nothing since the last pass cannot have changed.
    """
    now = int(now or _now())
    since = int(since or (now - WINDOW_S))
    out = {"found": 0, "entities": 0, "wallets": 0, "deployers": 0,
           "tokens": 0, "state": c.COMPUTED, "since": since}

    wallets = engine.query(
        "SELECT chain, wallet, COUNT(*) AS n FROM trades WHERE ts>=? "
        "GROUP BY chain, wallet HAVING COUNT(*)>=1 ORDER BY COUNT(*) DESC "
        "LIMIT ?", (since, max(1, int(limit)))) or []
    for row in wallets:
        out["wallets"] += 1
        out["entities"] += 1
        out["found"] += len(wallet_size(row["chain"], row["wallet"],
                                        since=since, now=now) or [])
        out["found"] += len(wallet_cadence(row["chain"], row["wallet"],
                                           now=now) or [])

    deployers = engine.query(
        "SELECT chain, deployer, COUNT(*) AS n FROM deployments "
        "WHERE deployer IS NOT NULL AND COALESCE(deployed_at, detected_at)>=? "
        "GROUP BY chain, deployer ORDER BY COUNT(*) DESC LIMIT ?",
        (since, max(1, int(limit // 2)))) or []
    for row in deployers:
        out["deployers"] += 1
        out["entities"] += 1
        out["found"] += len(deployer_cadence(row["chain"], row["deployer"],
                                             now=now) or [])

    tokens = engine.query(
        "SELECT chain, token, COUNT(DISTINCT wallet) AS n FROM trades "
        "WHERE ts>=? AND side='buy' GROUP BY chain, token "
        "HAVING COUNT(DISTINCT wallet)>=3 ORDER BY COUNT(*) DESC LIMIT ?",
        (since, max(1, int(limit // 2)))) or []
    for row in tokens:
        out["tokens"] += 1
        out["entities"] += 1
        out["found"] += len(synchronised_entry(row["chain"], row["token"],
                                               now=now) or [])
    return out
