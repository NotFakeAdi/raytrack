"""Measuring a pattern on the observations it was NOT discovered from.

The only part of this package that can move a pattern towards being read by
anything that decides, and it is deliberately the strictest.

Discovery looks at one half of the entities and finds what is interesting
there. This looks at the other half -- wallets the miner never fitted to --
and asks whether the same claim survives. A pattern measured on the rows that
produced it always looks good; that number is a restatement, not evidence,
and publishing it as evidence is the single easiest way to build a layer that
is confidently wrong.

Two things it will not do:

* **It cannot make a pattern ACTIVE.** VALIDATED is the furthest an automatic
  measurement can take anything. Switching a pattern on is an operator's act,
  because ACTIVE is the state in which a mined correlation starts
  contributing to what the bot says to a person.
* **It never re-mines.** It reads stored observations and filters by the
  split recorded on them, so it is measuring exactly the rows discovery set
  aside, rather than a fresh selection that might overlap.
"""
from __future__ import annotations

import time

from data.repo import safe

from . import contract as c
from . import ledger

# How much worse than its discovery rate a pattern may do on the holdout and
# still be considered to have held up. Some fall-off is expected -- discovery
# picked this combination BECAUSE it looked good, so its discovery number is
# the optimistic end by construction -- and demanding no fall-off at all
# would reject every real pattern along with the false ones.
ALLOWED_FALL_OFF = 0.35


def _now() -> int:
    return int(time.time())


def _measure(rows) -> dict:
    graded = [r for r in rows if r.get("outcome_state") == c.COMPUTED
              and r.get("outcome_pct") is not None]
    if not graded:
        return {"sample": 0, "entities": 0, "positive": 0, "rate": None}
    from .mining import POSITIVE_PCT
    positive = [r for r in graded
                if float(r["outcome_pct"]) >= POSITIVE_PCT]
    return {
        "sample": len(graded),
        "entities": len({(r.get("chain"), r.get("entity_id"))
                         for r in graded}),
        "positive": len(positive),
        "rate": c.rate(len(positive), len(graded)),
    }


@safe({"ok": False, "why": "the pattern could not be validated"})
def validate(pattern_key: str, now: int | None = None) -> dict:
    """Test one pattern against its holdout. Returns what it decided and why.

    Four outcomes, and three of them are not failures:

    * not enough held-back evidence yet -> back to CANDIDATE, wait
    * held up -> VALIDATED, and an operator may now switch it on
    * fell apart -> DEGRADED, with the two rates on the row
    * no baseline to compare against -> nothing moves, and it says so
    """
    now = int(now or _now())
    row = ledger.current(pattern_key)
    if not row:
        return {"ok": False, "why": "no such pattern"}
    status = row.get("status")
    if status not in (c.CANDIDATE, c.VALIDATING, c.DEGRADED):
        return {"ok": False, "status": status,
                "why": f"a {status} pattern is not waiting on validation"}

    held = _measure(ledger.observations(pattern_key, split="HOLDOUT",
                                        limit=2000))
    found = _measure(ledger.observations(pattern_key, split="DISCOVERY",
                                         limit=2000))
    baseline = row.get("baseline_rate")
    out = {"ok": True, "pattern_key": pattern_key, "holdout": held,
           "discovery": found, "baseline_rate": baseline}

    ledger.restate(pattern_key, {"holdout_sample": held["sample"],
                                 "holdout_rate": held["rate"]},
                   why="validated against the holdout", now=now)

    if held["sample"] < c.MIN_HOLDOUT:
        # Not a verdict. The holdout is entities discovery never saw, and
        # those entities may simply not have produced enough graded
        # observations yet.
        why = (f"{held['sample']} graded observations in the holdout is "
               f"under the floor of {c.MIN_HOLDOUT}; waiting for more")
        if status != c.CANDIDATE:
            ledger.set_status(pattern_key, c.CANDIDATE, why, now)
        out.update({"decided": c.CANDIDATE, "why": why})
        return out

    if baseline is None or held["rate"] is None:
        out.update({"decided": status,
                    "why": "there is no baseline rate to compare against"})
        return out

    if status == c.CANDIDATE:
        ledger.set_status(pattern_key, c.VALIDATING,
                          f"measuring against {held['sample']} held-back "
                          f"observations", now)
    elif status == c.DEGRADED:
        ledger.set_status(pattern_key, c.VALIDATING,
                          "re-measuring after degrading", now)

    held_lift = c.lift(held["rate"], baseline)
    kept_enough = (found["rate"] is None
                   or held["rate"] >= found["rate"] * (1 - ALLOWED_FALL_OFF))
    out["holdout_lift"] = held_lift

    if held_lift is not None and held_lift >= c.MIN_LIFT and kept_enough:
        why = (f"held up on {held['sample']} observations from "
               f"{held['entities']} entities discovery never saw: "
               f"{held['rate']:.0%} against a baseline of {baseline:.0%}")
        ledger.set_status(pattern_key, c.VALIDATED, why, now)
        ledger.restate(pattern_key, {
            "quality": c.quality_of(found["sample"], held["sample"],
                                    held_lift, row.get("coverage"))},
            why="quality re-measured after validation", now=now)
        out.update({"decided": c.VALIDATED, "why": why})
        return out

    why = (f"did not hold up: {held['rate']:.0%} on the holdout against "
           f"{(found['rate'] or 0):.0%} in discovery and a baseline of "
           f"{baseline:.0%}")
    ledger.set_status(pattern_key, c.DEGRADED, why, now)
    out.update({"decided": c.DEGRADED, "why": why})
    return out


@safe({"ok": False})
def promote(pattern_key: str, why: str, now: int | None = None) -> dict:
    """Switch a validated pattern on. An OPERATOR's act, never automatic.

    Nothing in the worker calls this. ACTIVE is the state in which a mined
    correlation begins contributing to what the bot tells a person, and the
    brief is explicit that a discovered pattern must not become a production
    signal by itself. The route that reaches this is an admin POST, and the
    transition table refuses it unless the pattern is VALIDATED.
    """
    row = ledger.current(pattern_key)
    if not row:
        return {"ok": False, "why": "no such pattern"}
    if row.get("status") != c.VALIDATED:
        return {"ok": False, "status": row.get("status"),
                "why": "only a VALIDATED pattern can be switched on"}
    if (row.get("quality") or c.INSUFFICIENT) in (c.INSUFFICIENT, c.LOW):
        return {"ok": False, "status": row.get("status"),
                "why": f"its evidence is {row.get('quality')}, which is not "
                       f"enough to let it influence anything"}
    return ledger.set_status(pattern_key, c.ACTIVE, str(why)[:280],
                             int(now or _now()))


@safe({"ok": False})
def retire(pattern_key: str, why: str, now: int | None = None) -> dict:
    """Take a pattern out of service. Always allowed, from anywhere."""
    return ledger.set_status(pattern_key, c.RETIRED, str(why)[:280],
                             int(now or _now()))


@safe({"validated": 0, "degraded": 0, "waiting": 0, "looked": 0})
def sweep(limit: int = 25, now: int | None = None) -> dict:
    """Validate the patterns that are waiting on it. Bounded."""
    now = int(now or _now())
    out = {"validated": 0, "degraded": 0, "waiting": 0, "looked": 0}
    for row in (ledger.page(status=c.CANDIDATE, limit=limit, order="sample")
                or []):
        got = validate(row["pattern_key"], now)
        out["looked"] += 1
        decided = got.get("decided")
        if decided == c.VALIDATED:
            out["validated"] += 1
        elif decided == c.DEGRADED:
            out["degraded"] += 1
        else:
            out["waiting"] += 1
    return out


# ------------------------------------------------------- the signal bridge --

@safe({"patterns": [], "state": c.NOT_APPLICABLE})
def evidence_for(chain: str, entity_type: str, predicates) -> dict:
    """What the ACTIVE patterns say about a subject that matches them.

    THE BRIDGE, and deliberately a narrow one (section 22). It returns
    EVIDENCE -- which patterns match, on what sample, with what lift -- and
    never a decision. A pattern may raise interest or confidence in something
    already being investigated; no pattern may cause an alert by itself, and
    nothing here returns anything a caller could mistake for one.

    Only ACTIVE patterns are read. A candidate reaching this function is the
    failure the whole lifecycle exists to prevent, and `ledger.live` is the
    single place that filter lives.
    """
    have = {str(p) for p in (predicates or []) if p}
    if not have:
        return {"patterns": [], "state": c.NOT_APPLICABLE,
                "why": "nothing was known about this subject to match on"}
    hits = []
    for row in ledger.live(chain, entity_type) or []:
        want = set(row.get("predicates") or [])
        if want and want <= have:
            hits.append({
                "pattern_key": row["pattern_key"], "name": row["name"],
                "lift": row.get("lift"), "sample": row.get("sample"),
                "rate": row.get("pattern_rate"),
                "baseline_rate": row.get("baseline_rate"),
                "quality": row.get("quality"), "horizon": row.get("horizon"),
                "predicates": sorted(want),
            })
    hits.sort(key=lambda h: (h.get("lift") or 0), reverse=True)
    return {
        "patterns": hits[:10],
        "state": c.COMPUTED if hits else c.OBSERVED,
        "why": ("a pattern is a measured association over past observations, "
                "not a forecast; it is evidence and never a decision"),
        "matched": len(hits),
    }
