"""Finding combinations that recur, and measuring what happened after them.

A bounded itemset miner over named predicates. Deterministic, interpretable,
and deliberately small: the brief asks for fewer, stronger, explainable
patterns rather than a catalogue, and the defences below throw away far more
candidates than they keep.

The method, in one paragraph. Every alert that carries a frozen feature row
becomes a MOMENT with a set of named predicates true of it. Predicate sets of
one, two and three are enumerated -- combinations, because "a dormant wallet
bought" is ordinary and "a dormant wallet with a track record bought a
six-hour-old token on thin liquidity" may not be. Each set is measured
against the outcomes the alert ledger already grades, and against the
BASELINE rate of every moment in the same window. What survives the defences
is written to the ledger as DISCOVERED, and nothing here may promote anything
past CANDIDATE.

**The split is the point.** Discovery reads the DISCOVERY half only. The
HOLDOUT half is counted and stored and never looked at while deciding what is
interesting, so `validation.py` has observations to test against that this
module has never seen. Measuring a pattern on the rows that produced it and
calling the result evidence is the single easiest way to build a layer that
is confidently wrong.
"""
from __future__ import annotations

import itertools
import time

from data.repo import safe

from . import contract as c
from . import features, ledger

# What counts as a hit. Named and stored on every pattern, because "success
# rate" without a definition is the ambiguity section 33 rules out -- and
# because a bar of "any gain at all" makes a coin flip look like a finding in
# a market where half of everything moves a few percent by lunchtime.
POSITIVE_PCT = 25.0
NEGATIVE_PCT = -25.0

# Ceilings. Mining is combinatorial and this is the only thing between a
# quiet afternoon and a pass that never ends.
MAX_PREDICATE_SET = 3
MAX_MOMENTS = 4000
MAX_CANDIDATES = 4000
# A predicate that appears on nearly every moment carries no information: it
# is the population, not a pattern. Dropped before combining, or every pair
# and triple it is part of inherits the same emptiness.
UNINFORMATIVE_SUPPORT = 0.90


def _now() -> int:
    return int(time.time())


def _median(values):
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    n = len(vals)
    mid = n // 2
    return vals[mid] if n % 2 else round((vals[mid - 1] + vals[mid]) / 2.0, 4)


# ===========================================================================
# The population
# ===========================================================================

@safe({"moments": [], "state": c.UNAVAILABLE})
def population(*, since: int, until: int | None = None,
               chain: str | None = None, horizon: str = c.DEFAULT_HORIZON,
               limit: int = MAX_MOMENTS) -> dict:
    """Every moment in the window, with its predicates and its outcome.

    Built once and reused by every candidate, because the expensive part is
    the sequence predicates -- one read per moment -- and recomputing them
    per candidate would multiply that by the number of candidates.
    """
    rows = features.alert_moments(since=since, until=until, chain=chain,
                                  limit=limit) or []
    outs = features.outcomes([r.get("alert_id") for r in rows], horizon)
    moments = []
    for row in rows:
        m = features.moment_of(row)
        preds = features.frozen_predicates(row)
        preds |= features.sequence_predicates(
            m["chain"], m.get("wallet"), m.get("token"), m["as_of"])
        out = outs.get(int(row.get("alert_id") or 0)) or {}
        m["predicates"] = preds
        m["outcome_pct"] = out.get("pct")
        m["outcome_basis"] = out.get("basis")
        m["outcome_state"] = out.get("state") or c.NOT_COMPUTED
        m["outcome_at"] = out.get("at")
        m["horizon"] = horizon
        moments.append(m)
    return {
        "moments": moments,
        "horizon": horizon,
        "coverage": features.outcome_coverage(since, horizon),
        "funding": features.funding_coverage(chain),
        "fan_out": features.fan_out(since, chain),
        "state": c.COMPUTED if moments else c.INSUFFICIENT_DATA,
    }


def _measure(moments, *, split: str | None = None) -> dict:
    """The arithmetic, over whichever moments were handed in."""
    # Split by ENTITY. Hashing the observation would scatter one wallet's
    # appearances across both halves, and a pattern driven by that wallet
    # would then be "validated" on more of the same wallet.
    pool = [m for m in moments
            if split is None
            or ledger.split_for(m.get("chain"), m.get("entity_id")) == split]
    graded = [m for m in pool if m.get("outcome_state") == c.COMPUTED
              and m.get("outcome_pct") is not None]
    positive = [m for m in graded if float(m["outcome_pct"]) >= POSITIVE_PCT]
    negative = [m for m in graded if float(m["outcome_pct"]) <= NEGATIVE_PCT]

    # The DIRECTION may be pooled across bases -- a price return and a cap
    # return both answer "was it worth more later". The MAGNITUDE may not, so
    # the median is taken over the dominant basis alone and the basis is
    # named beside it.
    bases: dict = {}
    for m in graded:
        bases[m.get("outcome_basis")] = bases.get(m.get("outcome_basis"),
                                                  0) + 1
    dominant = max(bases, key=bases.get) if bases else None
    median = _median([float(m["outcome_pct"]) for m in graded
                      if m.get("outcome_basis") == dominant])
    return {
        "observations": len(pool),
        "entities": len(_entities(pool)),
        "sample": len(graded),
        "graded_entities": len(_entities(graded)),
        "positive": len(positive),
        "negative": len(negative),
        "rate": c.rate(len(positive), len(graded)),
        "median": median,
        "basis": dominant,
        "other_basis_dropped_from_median": len(graded) - bases.get(
            dominant, 0) if dominant else 0,
    }


def _key(moment) -> str:
    return c.observation_key(moment.get("_pattern_key") or "",
                             moment.get("entity_id") or "",
                             moment.get("as_of") or 0)


def _moment_id(m) -> tuple:
    """A moment's identity, INDEPENDENT of any pattern.

    The dedupe compares which moments two patterns describe, so the id must
    not contain the pattern. It did -- `observation_key` hashes the pattern
    key in -- so two patterns over exactly the same twenty-four moments
    produced two disjoint key sets, overlapped at zero, and both survived. On
    the fixture that turned one real finding into three hundred and
    seventy-seven rows, which is precisely the catalogue of cosmetic patterns
    the defences exist to prevent.
    """
    return (m.get("chain"), m.get("entity_id"), m.get("as_of"))


def _entities(moments) -> set:
    """The distinct subjects behind a set of moments.

    Reported beside every sample, because forty observations of four wallets
    is a different claim from forty observations of forty wallets and the
    count alone cannot tell them apart.
    """
    return {(m.get("chain"), m.get("entity_id")) for m in moments
            if m.get("entity_id")}


# ===========================================================================
# The candidates
# ===========================================================================

def candidates(moments, *, min_support: int = c.MIN_SAMPLE) -> list:
    """Predicate sets of one to three that appear often enough to measure.

    A bounded apriori: a set can only be frequent if all of its subsets are,
    so each level is built from the last rather than from every combination
    of every predicate. Without that, twenty predicates is 1,350 triples and
    fifty is 20,000 -- and mining that many is how a layer produces hundreds
    of cosmetic patterns nobody reads.
    """
    n = len(moments)
    if n < min_support:
        return []
    support: dict = {}
    for m in moments:
        for p in m.get("predicates") or ():
            support[p] = support.get(p, 0) + 1

    # Frequent, and informative. A predicate true of ninety per cent of
    # moments describes the population.
    level = sorted(p for p, k in support.items()
                   if k >= min_support and k <= n * UNINFORMATIVE_SUPPORT)
    sets = [(p,) for p in level]
    frequent = list(sets)
    prev = sets
    for size in range(2, MAX_PREDICATE_SET + 1):
        made = []
        for a, b in itertools.combinations(prev, 2):
            combo = tuple(sorted(set(a) | set(b)))
            if len(combo) != size or combo in made:
                continue
            hits = sum(1 for m in moments
                       if set(combo) <= (m.get("predicates") or set()))
            if hits >= min_support and hits <= n * UNINFORMATIVE_SUPPORT:
                made.append(combo)
            if len(frequent) + len(made) >= MAX_CANDIDATES:
                break
        made = sorted(set(made))
        frequent.extend(made)
        prev = made
        if not prev or len(frequent) >= MAX_CANDIDATES:
            break
    return frequent[:MAX_CANDIDATES]


def _matching(moments, combo):
    want = set(combo)
    return [m for m in moments if want <= (m.get("predicates") or set())]


def _name(combo, chain=None) -> str:
    """A sentence, not an id. It is what a person reads on the page.

    The chain is part of it when there is one, because it is part of the KEY:
    the same combination on Solana and on Base are two patterns -- Solana's
    launch rhythm is not Base's and merging them would average both away --
    and two rows with one name and no way to tell them apart is a page nobody
    can trust.
    """
    words = [str(p).replace("_", " ") for p in combo]
    said = (words[0].capitalize() if len(words) == 1 else
            (", ".join(words[:-1]) + " and " + words[-1]).capitalize())
    return f"{said} ({chain})" if chain else said


# ===========================================================================
# The defences
# ===========================================================================

def survives(measured: dict, baseline: dict, coverage_value) -> tuple:
    """(keep, why not). Section 18, as a function rather than a paragraph."""
    if measured["sample"] < c.MIN_SAMPLE:
        return False, (f"{measured['sample']} graded observations is under "
                       f"the floor of {c.MIN_SAMPLE}")
    if coverage_value is not None and coverage_value > c.MAX_COVERAGE:
        return False, (f"it describes {coverage_value:.0%} of the window, "
                       f"which is the population rather than a pattern")
    if coverage_value is not None and coverage_value < c.MIN_COVERAGE:
        return False, "it is too rare in this window to measure"
    if measured["rate"] is None or baseline.get("rate") is None:
        return False, "there is no rate to compare against a baseline"
    value = c.lift(measured["rate"], baseline["rate"])
    if value is None:
        return False, "the baseline rate is zero, so there is no lift to take"
    if value < c.MIN_LIFT:
        return False, (f"lift {value:.2f} is under {c.MIN_LIFT}, which is "
                       f"not distinguishable from the baseline")
    return True, ""


def dedupe(kept: list) -> list:
    """Drop a longer pattern that describes the same moments as a shorter one.

    Adding a predicate that excludes nobody produces a "new" pattern with an
    identical observation set and a longer name. Left alone, one real finding
    becomes a page of near-duplicates that all rise and fall together, and a
    reader cannot tell that they are one thing. The SIMPLER one wins, and the
    longer one has to earn its place by actually being better.
    """
    out = []
    for row in sorted(kept, key=lambda r: (len(r["predicates"]),
                                           -(r["lift"] or 0), r["name"])):
        mine = row["_moment_keys"]
        twin = None
        for prev in out:
            theirs = prev["_moment_keys"]
            if not mine or not theirs:
                continue
            overlap = len(mine & theirs) / float(len(mine | theirs))
            if overlap >= c.MAX_OVERLAP:
                twin = prev
                break
        if twin is None:
            row.setdefault("equivalent_to", [])
            out.append(row)
            continue
        # The longer one is kept ONLY if it is meaningfully stronger.
        if (row["lift"] or 0) > (twin["lift"] or 0) * c.MIN_LIFT:
            row["equivalent_to"] = sorted(
                set(twin.get("equivalent_to") or []) | {twin["name"]})
            out.remove(twin)
            out.append(row)
        else:
            # Kept as an ALIAS rather than thrown away. "A dormant wallet
            # bought" and "a whale bought" describing the same twenty-four
            # moments is a real fact about this window -- the two cannot be
            # told apart from the data -- and saying so is more useful than
            # silently printing whichever one sorted first.
            twin.setdefault("equivalent_to", [])
            if row["name"] not in twin["equivalent_to"]:
                twin["equivalent_to"].append(row["name"])
    return out


# ===========================================================================
# The pass
# ===========================================================================

@safe({"state": c.UNAVAILABLE, "why": "the mining pass could not run"})
def mine(*, since: int, until: int | None = None, chain: str | None = None,
         horizon: str = c.DEFAULT_HORIZON, family: str = c.F_OUTCOME,
         persist: bool = True, now: int | None = None) -> dict:
    """One bounded discovery pass. Returns what it found and what it refused.

    The refusals are returned deliberately. A miner that reports only its
    survivors cannot be tuned and cannot be trusted: "we considered four
    hundred combinations and eleven cleared the bar" is the sentence that
    makes the eleven worth reading.
    """
    now = int(now or _now())
    pop = population(since=since, until=until, chain=chain, horizon=horizon)
    moments = pop.get("moments") or []
    out = {
        "state": pop.get("state"), "horizon": horizon, "chain": chain,
        "window": {"since": since, "until": until or now},
        "population": len(moments), "considered": 0, "kept": 0,
        "refused": {}, "patterns": [], "coverage": pop.get("coverage"),
        "funding": pop.get("funding"), "fan_out": pop.get("fan_out"),
        "positive_at": POSITIVE_PCT,
        # Said on every result, because it changes what a lift MEANS. The
        # population is alerts -- buys that already passed the bot's judge --
        # so a lift of 2.0 is "twice as good as our other alerts", never
        # "twice as good as the market". There is no stored universe of buys
        # the judge turned down, so a market baseline is not available to be
        # computed, and calling this one a market baseline would be the most
        # flattering available lie.
        "baseline_is": "other alerts in the same window, not the market",
    }
    if len(moments) < c.MIN_SAMPLE:
        out["why"] = (f"{len(moments)} moments in this window is under the "
                      f"floor of {c.MIN_SAMPLE}; nothing was mined")
        out["state"] = c.INSUFFICIENT_DATA
        return out

    # The baseline is every moment in the window, measured the same way. A
    # pattern is only ever interesting RELATIVE to this.
    baseline = _measure(moments)
    out["baseline"] = baseline
    if baseline.get("rate") is None:
        out["why"] = ("no moment in this window has a graded outcome, so "
                      "there is no baseline to measure anything against")
        out["state"] = c.INSUFFICIENT_DATA
        return out

    combos = candidates(moments)
    out["considered"] = len(combos)
    kept = []
    for combo in combos:
        hits = _matching(moments, combo)
        key = c.pattern_key(family, hits[0]["entity_type"], chain, combo)
        for m in hits:
            m["_pattern_key"] = key
        # DISCOVERY half only. The holdout is counted and set aside.
        found = _measure(hits, split="DISCOVERY")
        held = _measure(hits, split="HOLDOUT")
        cov = c.coverage(found["observations"], len(moments))
        ok, why = survives(found, baseline, cov)
        if not ok:
            out["refused"][why.split(",")[0][:60]] = out["refused"].get(
                why.split(",")[0][:60], 0) + 1
            continue
        kept.append({
            "pattern_key": key, "predicates": list(combo),
            "name": _name(combo, chain), "entity_type": hits[0]["entity_type"],
            "lift": c.lift(found["rate"], baseline["rate"]),
            "coverage": cov, "found": found, "held": held,
            "equivalent_to": [],
            "first_seen": min(m["as_of"] for m in hits),
            "last_seen": max(m["as_of"] for m in hits),
            "_moments": hits,
            "_moment_keys": {_moment_id(m) for m in hits},
        })

    kept = dedupe(kept)
    out["kept"] = len(kept)
    if persist:
        for row in kept:
            _persist(row, baseline, family, chain, horizon, len(moments), now)
    out["patterns"] = [{k: v for k, v in r.items()
                        if not k.startswith("_")} for r in kept]
    return out


def _persist(row: dict, baseline: dict, family: str, chain, horizon: str,
             population_size: int, now: int) -> None:
    """Write one finding: the pattern, its observations, its measurements."""
    found, held = row["found"], row["held"]
    pattern = ledger.declare(
        family=family, entity_type=row["entity_type"], chain=chain,
        predicates=row["predicates"], name=row["name"],
        description=(f"{found['sample']} graded observations at {horizon}; "
                     f"{found['rate']:.0%} reached +{POSITIVE_PCT:.0f}% "
                     f"against a baseline of {baseline['rate']:.0%}"),
        now=now)
    if not pattern:
        return
    key = pattern["pattern_key"]
    ledger.record([{
        "pattern_key": key, "chain": m["chain"],
        "entity_type": m["entity_type"], "entity_id": m["entity_id"],
        # THE MOMENT'S OWN predicates, not the pattern's. The pattern's
        # are already on the pattern row; what an observation is FOR is
        # saying what was true of this subject at this moment -- which is
        # what similarity and historical case matching compare on. Storing
        # the pattern's three predicates instead left every observation
        # describing the pattern rather than the moment, and made two
        # wallets that matched one pattern look identical.
        "as_of": m["as_of"],
        "features": {"predicates": sorted(m.get("predicates") or ()),
                     "matched": row["predicates"]},
        "outcome_pct": m.get("outcome_pct"),
        "outcome_basis": m.get("outcome_basis"),
        "outcome_horizon": horizon, "outcome_at": m.get("outcome_at"),
        "outcome_state": m.get("outcome_state"),
        "alert_id": m.get("alert_id"),
    } for m in row["_moments"]])

    quality = c.quality_of(found["sample"], held["sample"], row["lift"],
                           row["coverage"])
    ledger.restate(key, {
        "observations": found["observations"] + held["observations"],
        "sample": found["sample"], "positive": found["positive"],
        "negative": found["negative"], "pattern_rate": found["rate"],
        "baseline_rate": baseline["rate"], "lift": row["lift"],
        "coverage": row["coverage"], "median_outcome": found["median"],
        "baseline_median": baseline["median"], "horizon": horizon,
        "holdout_sample": held["sample"], "holdout_rate": held["rate"],
        "population": population_size, "quality": quality,
        "last_seen": row["last_seen"],
    }, why="re-measured by a discovery pass", now=now)

    # DISCOVERED to CANDIDATE, and no further. Everything past this is
    # validation's to grant, on observations this pass never read.
    if (pattern.get("status") == c.DISCOVERED
            and found["sample"] >= c.MIN_SAMPLE):
        ledger.set_status(key, c.CANDIDATE,
                          f"{found['sample']} graded observations with lift "
                          f"{row['lift']:.2f} in the discovery half", now)
