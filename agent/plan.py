"""The bounded investigation. Seven steps, and it stops when it has enough.

§6. The shape matters more than any individual step: cheap stored evidence
first, then a decision about which MISSING evidence could actually change
the answer, then only those tools. An investigation that fetches everything
is not thorough, it is expensive and slow, and it buries the two facts that
mattered under eighteen that did not.

The weighing is NOT done here. `autonomous.decisions.assess` has weighed
this repo's evidence since Phase 3 and it is what runs; this module gathers,
cross-checks, detects contradictions, self-checks and maps the result into
the agent's own four-state vocabulary. A second assessor would be a second
answer to a question that already has one.

DETERMINISTIC. There is no LLM here and none is configured. The reasoning
interface in `agent/reason.py` is a seam for one, and with none present this
is the whole of it -- which is why the deterministic path is the real path
and not a fallback nobody has run.
"""
from __future__ import annotations

import time

from data.models import norm_address

from . import contract as c
from . import selfcheck
from .budget import Run

# Facts worth carrying into the verdict as SUPPORTING or ADVERSE. Everything
# else is context: it appears on the record, it is not evidence for or
# against, and the difference is why an unreadable axis cannot drift into
# the adverse column.
_ADVERSE_IF = {
    "funding_from_service": lambda f: False,      # never adverse on its own
    "cluster_membership": lambda f: (f.get("value") or 0) > 0
    and f.get("confidence") in ("likely", "strong"),
}

_SUPPORTING_IF = {
    "deployer_graded_outcomes": lambda f: (f.get("value") or 0) >= 3,
    "wallet_measured_trades": lambda f: (f.get("value") or 0) >= 10,
    "nansen_labelled_holders": lambda f: (f.get("value") or 0) > 0,
}


def _now() -> int:
    return int(time.time())


def investigate(subject_type: str, subject_id: str, chain: str, *,
                reference_ts: int | None = None, trigger: str = "MANUAL",
                budget: dict | None = None, run_id: int | None = None,
                now: int | None = None) -> dict:
    """One investigation. Always returns a record; never raises.

    `reference_ts` is the moment being investigated. Absent, it is now and
    the investigation is a CURRENT reading; present and in the past, the
    investigation is historical and the self-check holds every fact to it.
    """
    now = int(now or _now())
    chain = (chain or "").strip().lower()
    subject_id = norm_address(chain, subject_id or "")
    t0 = int(reference_ts or now)
    historical = bool(reference_ts) and (now - t0) > 300

    run = Run(budget, now=now)
    inv: dict = {
        "agent_version": c.AGENT_VERSION,
        "mode": c.mode(),
        "subject_type": subject_type, "subject_id": subject_id,
        "chain": chain, "reference_ts": t0, "is_historical": historical,
        "trigger": trigger, "started_at": now,
        "facts": [], "supporting": [], "adverse": [], "unknown": [],
        "conflicts": [], "summary_lines": [], "steps": [],
    }

    if not subject_id or chain not in (
            "solana", "ethereum", "base", "bnb", "robinhood"):
        inv.update({
            "decision": c.BLOCKED,
            "why": "the investigation names no subject on a watched chain",
            "budget": run.report(), "completed_at": _now(),
            "self_check": {"ok": True, "checks": {}, "failed": [],
                           "fatal": [], "passed": []},
            "coverage": 0.0, "status": c.COMPLETED,
        })
        return inv

    def add(step: str, facts: list, why: str = "") -> list:
        inv["facts"].extend(facts)
        inv["steps"].append({"step": step, "facts": len(facts), "why": why})
        return facts

    # --- STEP 1: initial context -----------------------------------------
    if run.step("context"):
        if subject_type == "wallet":
            add("context", run.call("get_wallet", chain=chain,
                                    wallet=subject_id, reference_ts=t0))
        else:
            add("context", run.call("get_token", chain=chain,
                                    token=subject_id, reference_ts=t0))

    # --- STEP 2: cheap triage --------------------------------------------
    # The engine's own stored blocks. No provider, no recomputation.
    triage_facts: list = []
    if run.step("triage"):
        if subject_type == "wallet":
            triage_facts += run.call("get_wallet_performance", chain=chain,
                                     wallet=subject_id, reference_ts=t0)
            triage_facts += run.call("get_funding_graph", chain=chain,
                                     wallet=subject_id, reference_ts=t0)
        else:
            triage_facts += run.call("get_market", chain=chain,
                                     token=subject_id, reference_ts=t0)
            triage_facts += run.call("get_scan", chain=chain,
                                     token=subject_id, reference_ts=t0,
                                     run_id=run_id)
            # The buyers a scan FOUND, stamped when it found them. The
            # engine's buyer block reads current state; this one can answer
            # about a past moment.
            triage_facts += run.call("get_token_buyers", chain=chain,
                                     token=subject_id, reference_ts=t0)
            triage_facts += run.call("get_deployer", chain=chain,
                                     token=subject_id, reference_ts=t0)
        add("triage", triage_facts)

    triage = _triage_state(inv["facts"])
    inv["triage"] = triage

    # --- STEP 3: what is missing that could change the answer -------------
    gaps = _gaps(subject_type, inv["facts"], triage)
    inv["gaps"] = gaps

    # --- STEP 4: targeted tools, and only these ---------------------------
    if gaps and run.step("targeted"):
        got: list = []
        for gap in gaps[:4]:
            # The deployer, if the cheap pass found one -- the history gap
            # needs an address and the subject is the token.
            who = next((f.get("value") for f in inv["facts"]
                        if f.get("fact") == "deployer"
                        and f.get("data_state") == c.AVAILABLE), None)
            for name, kwargs in _tools_for(gap, subject_type, subject_id,
                                           chain, t0, run_id, deployer=who):
                got += run.call(name, **kwargs)
        add("targeted", got, why="; ".join(g["gap"] for g in gaps[:4]))

    # --- STEP 5: cross-check ---------------------------------------------
    if run.step("cross_check"):
        got = []
        if subject_type != "wallet":
            got += run.call("get_scan_assessment", chain=chain,
                            token=subject_id, reference_ts=t0, run_id=run_id)
            got += run.call("get_model_predictions", chain=chain,
                            token=subject_id, reference_ts=t0)
            got += run.call("get_historical_cases", chain=chain,
                            token=subject_id, reference_ts=t0)
            got += run.call("get_nansen_enrichment", chain=chain,
                            token=subject_id, reference_ts=t0)
        else:
            got += run.call("get_wallet_relationships", chain=chain,
                            wallet=subject_id, reference_ts=t0)
            got += run.call("get_cluster", chain=chain, wallet=subject_id,
                            reference_ts=t0)
        add("cross_check", got)
        inv["conflicts"] = _conflicts(inv["facts"])

    # --- STEP 6: assess ---------------------------------------------------
    inv["facts"] = inv["facts"][:run.limits["max_context_items"]]
    _sort_evidence(inv)
    verdict = _assess(inv)
    inv["engine_verdict"] = verdict
    decision = c.FROM_ENGINE.get(verdict.get("decision") or "",
                                 c.INSUFFICIENT_EVIDENCE)
    inv["coverage"] = _coverage(inv["facts"])
    inv["summary_lines"] = _summary(inv, verdict, decision)

    # --- STEP 7: self-check, then stop ------------------------------------
    inv["budget"] = run.report()
    # The log rides beside the report rather than inside it: the report is
    # a summary a health block prints, and a hundred call entries in it
    # would make every poll carry them.
    inv["tool_log"] = run.log
    check = selfcheck.run(inv)
    inv["self_check"] = check
    if not check["ok"]:
        decision, why = selfcheck.degrade(decision, check)
        inv["degraded_why"] = why

    # CONTROLLED is the only mode that may reach the candidate state, and
    # even there it is a row. In SHADOW it becomes INVESTIGATE, which is
    # what the reading actually supports minus the ability to act on it.
    if decision == c.ALERT_CANDIDATE and not c.may_alert_candidate():
        inv["candidate_withheld"] = (
            f"the reading reached ALERT_CANDIDATE and the agent is in "
            f"{c.mode()} mode, where it may not produce one")
        decision = c.INVESTIGATE

    inv["decision"] = decision
    inv["why"] = inv.get("degraded_why") or verdict.get("why") or ""
    inv["completed_at"] = _now()
    inv["status"] = c.COMPLETED
    inv["disclaimers"] = list(c.DISCLAIMERS)
    return inv


# ------------------------------------------------------------- the steps ---

def _triage_state(facts: list) -> dict:
    """What the cheap evidence already settles, and what it does not."""
    readable = [f for f in facts if f.get("data_state") == c.AVAILABLE]
    return {
        "facts_read": len(facts),
        "readable": len(readable),
        "state": (c.AVAILABLE if len(readable) >= 3 else
                  c.PARTIAL if readable else c.UNKNOWN),
        "why": (f"{len(readable)} of {len(facts)} cheap facts answered"
                if facts else "nothing cheap could be read"),
    }


def _gaps(subject_type: str, facts: list, triage: dict) -> list:
    """Which MISSING evidence could materially change the answer.

    Not "everything not yet fetched". A gap is only a gap if filling it
    could move the reading -- otherwise the targeted step becomes a second
    round of fetching everything, which is the thing §6 exists to stop.
    """
    have = {f["fact"] for f in facts if f.get("data_state") == c.AVAILABLE}
    gaps = []
    if subject_type != "wallet":
        if "deployer" not in have:
            gaps.append({"gap": "deployer_unresolved",
                         "why": "who shipped it is unknown, and a deployer "
                                "with a record would change the reading"})
        elif "deployer_prior_launches" not in have:
            gaps.append({"gap": "deployer_history_missing",
                         "why": "the deployer is known and what they shipped "
                                "before is not"})
        if "scan_notable_wallets" in have and "learning_example_families" \
                not in have:
            gaps.append({"gap": "features_missing",
                         "why": "a scan found notable wallets and no "
                                "point-in-time features exist for it"})
    else:
        if "wallet_relationships" not in have:
            gaps.append({"gap": "relationships_unresolved",
                         "why": "no link has been drawn to this wallet"})
        if "wallet_measured_trades" not in have:
            gaps.append({"gap": "history_missing",
                         "why": "no priced trade has been read for it"})
    if triage["state"] == c.UNKNOWN:
        gaps.append({"gap": "nothing_readable",
                     "why": "the cheap pass read nothing, so anything "
                            "would be an improvement"})
    return gaps


def _tools_for(gap: dict, subject_type: str, subject_id: str, chain: str,
               t0: int, run_id, deployer: str | None = None) -> list:
    """The minimum tools that could fill one gap. Never a sweep."""
    g = gap["gap"]
    if g == "deployer_unresolved":
        return [("get_deployer", {"chain": chain, "token": subject_id,
                                  "reference_ts": t0})]
    if g == "deployer_history_missing":
        # This was a verbatim copy of the branch above, so the gap named
        # "we know who shipped it and not what they shipped before" fetched
        # the deployer again -- coalesced to nothing by the budget -- and
        # the history was never read at all.
        return [("get_deployer_history", {"chain": chain,
                                          "deployer": deployer,
                                          "reference_ts": t0,
                                          "exclude_token": subject_id})]
    if g == "features_missing":
        return [("get_learning_features", {"chain": chain,
                                           "token": subject_id,
                                           "reference_ts": t0})]
    if g == "relationships_unresolved":
        return [("get_wallet_relationships", {"chain": chain,
                                              "wallet": subject_id,
                                              "reference_ts": t0})]
    if g == "history_missing":
        return [("get_wallet_performance", {"chain": chain,
                                            "wallet": subject_id,
                                            "reference_ts": t0})]
    if g == "nothing_readable" and subject_type != "wallet":
        return [("get_token_history", {"chain": chain, "token": subject_id,
                                       "reference_ts": t0})]
    return []


def _sort_evidence(inv: dict) -> None:
    """Split the facts three ways. UNKNOWN is its own column, never adverse."""
    for f in inv["facts"]:
        name, state = f.get("fact"), f.get("data_state")
        if state in (c.UNKNOWN, c.UNAVAILABLE):
            inv["unknown"].append(f)
            continue
        if name in _ADVERSE_IF and _ADVERSE_IF[name](f):
            inv["adverse"].append(f)
        elif name in _SUPPORTING_IF and _SUPPORTING_IF[name](f):
            inv["supporting"].append(f)


def _evidence_from_facts(inv: dict) -> dict:
    """The gathered facts, in the shape `autonomous.decisions` reads.

    THE FIX THAT MAKES A HISTORICAL INVESTIGATION HISTORICAL. This used to
    call `autonomous.engine._evidence`, which reads the database with no
    reference time at all -- so an investigation could gather point-in-time
    facts for T0 with great care and then hand the assessor today's market,
    today's deployer count and today's buyers. The decision was current;
    only the evidence page was historical, and nothing in the output would
    have shown it.

    So the assessor now sees ONLY what this investigation gathered. It reads
    no table, which also makes the decision a pure function of the facts on
    the record: the same facts always produce the same verdict, and a reader
    can reconstruct it.

    Two exclusions are deliberate:

      * `outcome_only` facts are dropped. They are measured after the moment
        and are future information by construction.
      * `current_only` facts are dropped from a HISTORICAL investigation.
        They describe now, and now is not what was asked about. They stay on
        the record, marked, so the gap is visible rather than silent.
    """
    facts = {}
    dropped = {"outcome_only": [], "current_only": []}
    historical = bool(inv.get("is_historical"))
    for f in (inv.get("facts") or []):
        if not isinstance(f, dict):
            continue
        if f.get("outcome_only"):
            dropped["outcome_only"].append(f.get("fact"))
            continue
        if historical and f.get("current_only"):
            dropped["current_only"].append(f.get("fact"))
            continue
        # Last writer wins, and facts arrive in plan order, so a targeted
        # read overrides the cheap one it was fetched to improve.
        facts[f.get("fact")] = f
    # What actually reached the assessor. The self-check reads this rather
    # than the presence of a fact on the record: a `current_only` fact that
    # was dropped here never touched the decision, and blocking a reading
    # because it was GATHERED would fire on every historical investigation
    # that so much as asked.
    inv["reasoning_used"] = sorted(facts)

    def val(name):
        f = facts.get(name)
        if not f or f.get("data_state") not in (c.AVAILABLE, c.PARTIAL):
            return None
        return f.get("value")

    def seen(name):
        return (facts.get(name) or {}).get("observed_at")

    ev = {
        "subject": {"type": inv.get("subject_type"),
                    "id": inv.get("subject_id"), "chain": inv.get("chain")},
        "gathered_at": int(inv.get("reference_ts") or 0),
        "depth": "agent",
        "dropped_from_reasoning": dropped,
    }

    # --- market. Absent entirely on a historical run, because every field
    # of it is a current reading. An absent block reads as NOT_MEASURED,
    # which is honest; a present block full of Nones would be a claim.
    mcap, liq = val("market_cap_usd"), val("liquidity_usd")
    if mcap is not None or liq is not None:
        ev["market"] = {
            "mcap_usd": mcap, "liquidity_usd": liq,
            "volume_usd": val("volume_usd"),
            "as_of": seen("liquidity_usd") or seen("market_cap_usd"),
            "data_state": "CURRENT",
        }

    # --- deployer. `prior_deploys` is the knowledge-bounded count.
    who, prior = val("deployer"), val("deployer_prior_launches")
    if who is not None or prior is not None:
        ev["deployer"] = {
            "prior_deploys": prior,
            "worth_usd": val("deployer_worth_usd"),
            "quality": val("deployer_quality"),
            "as_of": seen("deployer_prior_launches"),
            "data_state": ("CURRENT" if prior is not None
                           else "INSUFFICIENT_DATA"),
        }

    # --- buyers. The rows ride on the fact; `decisions._buyers` counts
    # DISTINCT wallets by category, and a count computed here would be a
    # second implementation of that.
    rows = (facts.get("token_buyers") or {}).get("rows")
    if isinstance(rows, list) and rows:
        ev["buyers"] = rows

    # --- funding and cluster, for a wallet subject.
    private = val("funding_private_sources")
    if private is not None:
        ev["funding"] = {
            "shared_funder": bool(private),
            "fan_out": private,
            "hops": (facts.get("funding_private_sources") or {}).get("hops"),
            "as_of": seen("funding_sources"),
            "data_state": "CURRENT",
        }
    members = val("cluster_membership")
    if members is not None:
        cf = facts.get("cluster_membership") or {}
        ev["cluster"] = {
            "level": cf.get("confidence"), "size": cf.get("size"),
            "as_of": seen("cluster_membership"), "data_state": "CURRENT",
        }
    return ev


def _assess(inv: dict) -> dict:
    """The ENGINE's assessor, on the evidence THIS investigation gathered.

    The same function the engine has used since Phase 3 -- not a second
    implementation -- but handed a pure dict, reading nothing. If it raises,
    the investigation still concludes with INSUFFICIENT_EVIDENCE, which is
    what "we could not weigh it" means.

    `now` is the REFERENCE time, not the wall clock. `decisions._state_of`
    marks a reading STALE when it is more than fifteen minutes older than
    `now`, and the question worth asking of a historical investigation is
    whether its readings were fresh AT THE MOMENT -- not whether they are
    fresh today, which they never are.
    """
    ev = _evidence_from_facts(inv)
    try:
        from autonomous import decisions as ad
        got = ad.assess(ev, now=int(inv.get("reference_ts") or _now())) or {}
        if got.get("decision"):
            got["evidence_used"] = {k: v for k, v in ev.items()
                                    if k != "dropped_from_reasoning"}
            got["dropped_from_reasoning"] = ev["dropped_from_reasoning"]
            return got
    except Exception as e:                                   # noqa: BLE001
        return {"decision": "INSUFFICIENT_EVIDENCE",
                "why": f"the assessor could not run ({type(e).__name__}), "
                       f"so nothing was concluded",
                "axes": {}, "missing": [], "kinds_read": [],
                "dropped_from_reasoning": ev["dropped_from_reasoning"]}
    return {"decision": "INSUFFICIENT_EVIDENCE",
            "why": "the assessor returned nothing to read",
            "axes": {}, "missing": [], "kinds_read": [],
            "dropped_from_reasoning": ev["dropped_from_reasoning"]}


def _conflicts(facts: list) -> list:
    """Where two sources say different things about the same subject.

    §17: never silently choose. A conflict is a row with both sides on it,
    and the resolution is either a STATED weighting or the honest
    UNRESOLVED.
    """
    out = []
    by_name = {}
    for f in facts:
        by_name.setdefault(f.get("fact"), []).append(f)

    # Nansen says a holder carries a service label while RayTrack's own
    # reading treats the wallets as ordinary. Two sources, one question.
    nansen_smart = next((f for f in facts
                         if f.get("fact") == "nansen_labelled_holders"
                         and (f.get("value") or 0) > 0), None)
    rt_notable = next((f for f in facts
                       if f.get("fact") == "scan_notable_wallets"), None)
    if nansen_smart and rt_notable and (rt_notable.get("value") or 0) == 0:
        out.append({
            "about": "wallet_quality",
            "a": {"source": "RAYTRACK", "says": "no notable wallet",
                  "record": rt_notable.get("record")},
            "b": {"source": "NANSEN",
                  "says": f"{nansen_smart.get('value')} labelled holder(s)",
                  "record": nansen_smart.get("record")},
            # Not a disagreement about a measurement: the two ask different
            # questions. Saying so is more useful than a weighting.
            "resolution": c.CONFLICT_NOT_COMPARABLE,
            "why": "RayTrack's 'notable' is about what THIS bot has seen a "
                   "wallet do; a Nansen label is an outside identity. Both "
                   "can be true at once",
        })

    # The same fact name answered twice with different values.
    for name, group in by_name.items():
        vals = {f.get("value") for f in group
                if f.get("data_state") == c.AVAILABLE
                and isinstance(f.get("value"), (int, float))}
        if len(vals) > 1:
            out.append({
                "about": name,
                "a": {"source": group[0].get("source"),
                      "says": group[0].get("value"),
                      "record": group[0].get("record")},
                "b": {"source": group[-1].get("source"),
                      "says": group[-1].get("value"),
                      "record": group[-1].get("record")},
                "resolution": c.CONFLICT_UNRESOLVED,
                "why": "two readings of the same fact differ and nothing "
                       "here decides between them",
            })
    return out


def _coverage(facts: list) -> float:
    """Share of the facts gathered that could actually be answered.

    The denominator is what was ASKED, not what came back -- a coverage
    figure computed over answers is always 100%.
    """
    if not facts:
        return 0.0
    ok = len([f for f in facts if f.get("data_state") == c.AVAILABLE])
    return round(ok / float(len(facts)), 3)


def _summary(inv: dict, verdict: dict, decision: str) -> list:
    """Short, deterministic, and it never claims more than it read."""
    lines = []
    subject = f"{inv['subject_type']} on {inv['chain']}"
    lines.append(
        f"{len(inv['facts'])} facts gathered about this {subject}; "
        f"{len(inv['unknown'])} could not be answered.")
    if verdict.get("kinds_read"):
        lines.append("The assessor read: "
                     + ", ".join(verdict["kinds_read"]) + ".")
    else:
        lines.append("The assessor could read nothing, so there is no "
                     "reading to report.")
    if inv["supporting"]:
        lines.append(f"{len(inv['supporting'])} fact(s) support looking "
                     f"further.")
    if inv["adverse"]:
        lines.append(f"{len(inv['adverse'])} fact(s) point the other way.")
    if inv["conflicts"]:
        lines.append(f"{len(inv['conflicts'])} source disagreement(s) are "
                     f"recorded and not resolved.")
    lines.append(c.DECISION_MEANING.get(decision, ""))
    return lines
