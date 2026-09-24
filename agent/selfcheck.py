"""The checklist an investigation runs against itself before it concludes.

§27. Every check is deterministic and reads the facts the investigation
actually collected -- none of them asks the planner what it intended.

The important design choice is that a FATAL failure DEGRADES the decision.
A checklist whose failures are logged and ignored is worse than no checklist,
because it reads as assurance: somebody sees twelve green ticks and stops
looking. So a failed fatal check turns the conclusion into
INSUFFICIENT_EVIDENCE or BLOCKED and says which check did it.

Each check answers `True` for PASSED. A check that cannot be evaluated is
not a pass -- it is reported as such, which is the same rule the rest of the
repo follows about unknowns.
"""
from __future__ import annotations

from . import contract as c

# A fan-out past this is shared infrastructure. The same number
# `autonomous.decisions` uses, referenced rather than re-chosen: two
# constants for one idea drift.
SERVICE_FAN_OUT = 500


def _facts(inv: dict) -> list:
    return [f for f in (inv.get("facts") or []) if isinstance(f, dict)]


def run(inv: dict) -> dict:
    """Every check, with what it looked at. Never raises."""
    facts = _facts(inv)
    t0 = int(inv.get("reference_ts") or 0)
    results: dict = {}

    def note(key: str, passed: bool | None, why: str, **extra):
        results[key] = {"passed": passed, "why": why,
                        "fatal": c.CHECKS[key]["fatal"],
                        "asks": c.CHECKS[key]["asks"], **extra}

    # --- 1. future information -------------------------------------------
    # A fact whose knowledge time is after T0 was not available then. This
    # is the check that keeps the whole point-in-time story true, so it is
    # fatal and it names the offenders.
    late = [f["fact"] for f in facts
            if t0 and f.get("knowledge_ts")
            and int(f["knowledge_ts"]) > t0]
    note("future_information", not late,
         "no fact was retrieved after the reference time" if not late
         else f"{len(late)} fact(s) were known to this bot only after the "
              f"reference time", offenders=late[:6])

    # --- 2. unknown treated as negative ----------------------------------
    adverse = [f.get("fact") for f in inv.get("adverse") or []
               if isinstance(f, dict)]
    unknown_names = {f["fact"] for f in facts
                     if f.get("data_state") in (c.UNKNOWN, c.UNAVAILABLE)}
    leaked = sorted(set(adverse) & unknown_names)
    note("unknown_as_negative", not leaked,
         "nothing unreadable was counted against the subject" if not leaked
         else "an unreadable axis appears in the adverse evidence",
         offenders=leaked[:6])

    # --- 3. current data used for a historical moment ---------------------
    # A mutable reading answers about NOW however it was asked for. Using
    # one for a past reference is the quiet version of check 1.
    historical = bool(t0) and bool(inv.get("is_historical"))
    # Only a current reading that actually ANSWERED can leak. A mutable
    # source that came back UNKNOWN carries no value into the reading, so
    # flagging it would block every historical investigation that so much
    # as asked the market block a question -- a check that fires on
    # everything tells you nothing, and the honest failure it exists to
    # catch would be lost in it.
    # What REACHED the assessor, not what was gathered. `plan` records the
    # fact names it actually built the evidence from; a `current_only` fact
    # it dropped never touched the decision, and failing on its presence
    # would fire on every historical investigation that merely asked the
    # market block a question. If the planner recorded nothing, fall back
    # to presence -- an unknown is not a pass.
    used = inv.get("reasoning_used")
    current_used = [f["fact"] for f in facts
                    if f.get("current_only")
                    and f.get("data_state") == c.AVAILABLE
                    and (f["fact"] in used if used is not None else True)]
    bad = current_used if historical else []
    note("current_for_historical", not bad,
         "no mutable current reading was used for a past moment"
         if not bad else
         f"{len(bad)} current reading(s) were used for a past reference, "
         f"where they describe today rather than then", offenders=bad[:6])

    # --- 4. unattributed provider claim -----------------------------------
    unattributed = [f["fact"] for f in facts
                    if f.get("source") not in (None, "", "RAYTRACK")
                    and not f.get("record")]
    note("unattributed_provider_claim", not unattributed,
         "every outside claim names where it came from" if not unattributed
         else "an outside claim has no source record", offenders=unattributed[:6])

    # --- 5. a cash-out read as funding ------------------------------------
    # `funding_edges.is_exchange` means the money came FROM a service. This
    # repo has already paid once for the version that stamped it when
    # either end matched.
    # This read `inv["read_destination_as_source"]`, a key NOTHING has ever
    # written -- so the check passed vacuously and was worse than absent,
    # because it read as assurance. It now asks the fact itself: the
    # funding tool queries `dst=?` only and stamps `direction="inbound"`,
    # so a funding fact WITHOUT that stamp came from somewhere that has not
    # promised the direction, and that is what the check is for.
    src = _value(facts, "funding_from_service")
    total = _value(facts, "funding_sources")
    funding_facts = [f for f in facts
                     if str(f.get("fact") or "").startswith("funding_")
                     and f.get("data_state") == c.AVAILABLE]
    undirected = [f["fact"] for f in funding_facts
                  if f.get("direction") != "inbound"
                  and f["fact"] == "funding_sources"]
    note("cex_destination_as_source", not undirected,
         "every funding edge read was one this wallet RECEIVED"
         if not undirected else
         "a funding fact does not say which direction it was read from, "
         "and a cash-out to a service is not funding by one",
         funded_by_service=src, edges=total, offenders=undirected[:6])

    # --- 6. infrastructure read as coordination ---------------------------
    dropped = _attr(facts, "funding_private_sources", "dropped_high_fanout")
    private = _value(facts, "funding_private_sources")
    coordination_claimed = any(
        f.get("fact") == "cluster_membership"
        and (f.get("value") or 0) for f in facts)
    ok = (not coordination_claimed) or (private is None) or (private > 0) \
        or (dropped in (None, 0))
    note("infrastructure_as_coordination", ok,
         "a high fan-out source was excluded before any relationship was "
         "read from it" if ok else
         "the only shared source was a high fan-out address, which is "
         "infrastructure and not a relationship",
         dropped_high_fanout=dropped)

    # --- 7. overstated model ----------------------------------------------
    # The model facts are present or they are not; what matters is that
    # nothing in the written summary turned one into a chance.
    said = " ".join(str(x) for x in (inv.get("summary_lines") or []))
    overstated = any(p in said.lower() for p in
                     ("% chance", "chance this", "likely to go",
                      "will probably", "probability that this token"))
    note("overstated_model", not overstated,
         "no shadow output was stated as a chance of anything"
         if not overstated else
         "the summary states a model output as a chance")

    # --- 8..12: the non-fatal ones ----------------------------------------
    rep = inv.get("budget") or {}
    note("budget_exceeded", bool(rep.get("within_budget", True)),
         "the investigation finished inside its ceilings"
         if rep.get("within_budget", True)
         else f"it stopped at {rep.get('stopped_because')}",
         stopped_because=rep.get("stopped_because"))

    names = [f["fact"] for f in facts]
    dupes = sorted({n for n in names if names.count(n) > 1})
    note("duplicate_evidence", not dupes,
         "each fact appears once" if not dupes
         else f"{len(dupes)} fact name(s) appear more than once",
         offenders=dupes[:6])

    conflicts = [x for x in (inv.get("conflicts") or [])
                 if isinstance(x, dict)]
    unresolved = [x for x in conflicts
                  if x.get("resolution") == c.CONFLICT_UNRESOLVED]
    note("unresolved_contradiction", not unresolved,
         "no source disagreement is outstanding" if not unresolved
         else f"{len(unresolved)} disagreement(s) are carried unresolved. "
              f"They are recorded, not hidden", count=len(unresolved))

    samples = [f.get("sample") for f in facts if f.get("sample") is not None]
    biggest = max(samples) if samples else 0
    thin = biggest < 3
    note("sample_too_small", not thin,
         f"the largest sample behind any fact is {biggest}" if not thin
         else f"the largest sample behind any fact is {biggest}, which "
              f"cannot support a confident reading", largest_sample=biggest)

    immature = [f["fact"] for f in facts
                if f.get("fact") == "outcomes_measured"
                and (f.get("value") or 0) == 0
                and (f.get("not_mature") or 0) > 0]
    note("outcome_not_mature", not immature,
         "no outcome is being read before it matured" if not immature
         else "an outcome for this subject has not matured, and a reading "
              "of it would be a reading of an unfinished measurement")

    failed = [k for k, v in results.items() if v["passed"] is False]
    fatal = [k for k in failed if c.CHECKS[k]["fatal"]]
    return {
        "checks": results,
        "passed": [k for k, v in results.items() if v["passed"] is True],
        "failed": failed,
        "fatal": fatal,
        "ok": not fatal,
        "why": ("every check passed" if not failed else
                f"{len(failed)} check(s) failed"
                + (f", {len(fatal)} of them fatal" if fatal else
                   " -- none fatal, so the reading stands with them recorded")),
    }


def degrade(decision: str, check: dict) -> tuple[str, str]:
    """What a failed self-check does to a conclusion.

    A fatal failure never leaves a positive reading standing. It becomes
    BLOCKED when the investigation cannot be trusted at all -- future
    information, or a current reading used for the past -- and
    INSUFFICIENT_EVIDENCE otherwise, because "we could not conclude" is a
    different statement from "we concluded nothing is here".
    """
    fatal = check.get("fatal") or []
    if not fatal:
        return decision, ""
    hard = {"future_information", "current_for_historical"}
    if set(fatal) & hard:
        return c.BLOCKED, (
            f"the reading was withdrawn: {', '.join(sorted(set(fatal) & hard))}"
            f" failed, so it rests on information the bot did not have at "
            f"the reference time")
    return c.INSUFFICIENT_EVIDENCE, (
        f"the reading was degraded: {', '.join(fatal)} failed, and a "
        f"conclusion resting on that would be an invention")


def _value(facts: list, name: str):
    for f in facts:
        if f.get("fact") == name:
            return f.get("value")
    return None


def _attr(facts: list, name: str, key: str):
    for f in facts:
        if f.get("fact") == name:
            return f.get(key)
    return None
