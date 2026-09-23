""""Have we seen this before?" -- with the reason it thinks so.

Two questions, one mechanism. Which entities behave like this one, and which
past cases resemble the one in front of us now. Both answer with the
OVERLAPPING TRAITS and the ones that differ, never with a bare number: a
similarity of 0.82 that cannot say what is similar is a number nobody can
check, disagree with, or learn anything from, and the brief rules it out by
name.

The comparison is over NAMED traits -- the same predicates the miner works
in, plus any archetypes an entity has earned -- which is what makes the
explanation free. Two wallets are similar because they are both early buyers
who add to positions and were funded shortly before entering, and that
sentence falls out of the arithmetic rather than being written afterwards.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import norm_address, safe

from . import contract as c

# How many entities a comparison scans. Similarity is a pairwise question and
# the bound is what keeps it from being a quadratic one.
MAX_CANDIDATES = 400
# Below this there is nothing worth calling a resemblance.
MIN_SIMILARITY = 0.25
# An entity with fewer traits than this cannot be meaningfully compared: with
# one trait each, everything matches everything.
MIN_TRAITS = 2


def _now() -> int:
    return int(time.time())


def jaccard(a: set, b: set) -> float:
    """Shared traits over total traits. Symmetric, bounded, explainable."""
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


@safe(set())
def traits_of(chain: str, entity_type: str, entity_id: str,
              before: int | None = None) -> set:
    """Every named trait an entity carries, as of a moment.

    Two sources, both already named: the predicates recorded on its pattern
    observations, and the archetypes it has earned. `before` bounds the read,
    so asking what a wallet looked like at the time of an old investigation
    does not hand back what it looks like today.
    """
    ident = norm_address(chain, entity_id)
    out: set = set()
    where, args = ["chain=?", "entity_type=?", "entity_id=?"], [
        chain, entity_type, ident]
    if before:
        where.append("as_of<=?")
        args.append(int(before))
    for row in engine.query(
            f"SELECT features FROM pattern_observations "
            f"WHERE {' AND '.join(where)} ORDER BY as_of DESC LIMIT 100",
            tuple(args)) or []:
        got = engine.decode(row.get("features")) or {}
        for p in (got.get("predicates") or []):
            out.add(str(p))
    for row in engine.query(
            "SELECT archetype FROM entity_archetypes WHERE chain=? AND "
            "entity_type=? AND entity_id=?" + (
                " AND first_seen<=?" if before else ""),
            tuple(args if before else args[:3])) or []:
        out.add(f"archetype:{row['archetype']}")
    return out


@safe({"matches": [], "state": c.INSUFFICIENT_DATA})
def similar(chain: str, entity_type: str, entity_id: str, *,
            limit: int = 10, before: int | None = None) -> dict:
    """Entities whose traits overlap this one's, with the overlap named."""
    ident = norm_address(chain, entity_id)
    mine = traits_of(chain, entity_type, ident, before)
    if len(mine) < MIN_TRAITS:
        return {"matches": [], "state": c.INSUFFICIENT_DATA, "traits": sorted(mine),
                "why": (f"{len(mine)} known traits is too few to compare on; "
                        f"with one trait each, everything resembles "
                        f"everything")}

    others = engine.query(
        "SELECT DISTINCT entity_id FROM pattern_observations WHERE chain=? "
        "AND entity_type=? AND entity_id<>? ORDER BY entity_id LIMIT ?",
        (chain, entity_type, ident, MAX_CANDIDATES)) or []
    matches = []
    for row in others:
        theirs = traits_of(chain, entity_type, row["entity_id"], before)
        if len(theirs) < MIN_TRAITS:
            continue
        score = jaccard(mine, theirs)
        if score < MIN_SIMILARITY:
            continue
        matches.append({
            "entity_id": row["entity_id"],
            "similarity": round(score, 3),
            "shared": sorted(mine & theirs),
            "only_theirs": sorted(theirs - mine)[:8],
            "only_mine": sorted(mine - theirs)[:8],
            "traits": len(theirs),
        })
    matches.sort(key=lambda m: m["similarity"], reverse=True)
    return {
        "matches": matches[:max(1, int(limit))],
        "traits": sorted(mine),
        "compared_against": len(others),
        "state": c.COMPUTED if matches else c.OBSERVED,
        "why": ("similarity is trait overlap, not a claim that two wallets "
                "are run by the same person"),
    }


@safe({"cases": [], "state": c.INSUFFICIENT_DATA})
def similar_cases(chain: str, predicates, *, entity_type: str = c.E_WALLET,
                  before: int | None = None, limit: int = 10,
                  exclude_entity: str | None = None) -> dict:
    """Past moments that looked like this one, and what happened next.

    The capability section 15 asks for, and the one a later reasoning agent
    would reach for first: given what is true of a subject right now, find
    the historical cases that shared those traits and show how they turned
    out -- with the shared traits listed, so the resemblance can be argued
    with.

    `before` is the guard that makes it honest for a LIVE investigation: a
    case from after the moment being investigated is not a precedent, it is
    the answer. Callers investigating something now leave it unset; callers
    reconstructing a past decision must pass it.
    """
    want = {str(p) for p in (predicates or []) if p}
    if len(want) < MIN_TRAITS:
        return {"cases": [], "state": c.INSUFFICIENT_DATA,
                "why": f"{len(want)} traits is too few to match a case on"}

    where, args = ["chain=?", "entity_type=?"], [chain, entity_type]
    if before:
        where.append("as_of<=?")
        args.append(int(before))
    if exclude_entity:
        where.append("entity_id<>?")
        args.append(norm_address(chain, exclude_entity))
    rows = engine.query(
        f"SELECT entity_id, as_of, features, outcome_pct, outcome_basis, "
        f"outcome_horizon, outcome_state, alert_id FROM pattern_observations "
        f"WHERE {' AND '.join(where)} ORDER BY as_of DESC LIMIT ?",
        (*args, MAX_CANDIDATES)) or []

    seen, cases = set(), []
    for row in rows:
        got = engine.decode(row.get("features")) or {}
        theirs = {str(p) for p in (got.get("predicates") or [])}
        score = jaccard(want, theirs)
        if score < MIN_SIMILARITY:
            continue
        mark = (row["entity_id"], row["as_of"])
        if mark in seen:
            continue
        seen.add(mark)
        cases.append({
            "entity_id": row["entity_id"], "as_of": row["as_of"],
            "similarity": round(score, 3),
            "shared": sorted(want & theirs),
            "differed": sorted(theirs ^ want)[:8],
            "outcome_pct": row.get("outcome_pct"),
            "outcome_basis": row.get("outcome_basis"),
            "outcome_horizon": row.get("outcome_horizon"),
            # Never a blank. "We have not measured this one" and "it went
            # nowhere" are different answers and the page has to show which.
            "outcome_state": row.get("outcome_state") or c.NOT_COMPUTED,
            "alert_id": row.get("alert_id"),
        })
    cases.sort(key=lambda m: m["similarity"], reverse=True)
    cases = cases[:max(1, int(limit))]

    graded = [x for x in cases if x["outcome_state"] == c.COMPUTED
              and x["outcome_pct"] is not None]
    from .mining import POSITIVE_PCT
    positive = [x for x in graded if float(x["outcome_pct"]) >= POSITIVE_PCT]
    return {
        "cases": cases,
        "considered": len(rows),
        "graded": len(graded),
        "ungraded": len(cases) - len(graded),
        "positive": len(positive),
        "rate": c.rate(len(positive), len(graded)),
        "positive_at": POSITIVE_PCT,
        "state": c.COMPUTED if cases else c.OBSERVED,
        "why": ("these are past cases that shared traits with this one; a "
                "resemblance is not a forecast, and the rate is over "
                f"{len(graded)} graded cases out of {len(cases)} shown"),
    }
