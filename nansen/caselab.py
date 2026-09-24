"""Bounded Nansen enrichment for the Case Lab. Explicit, planned, counted.

§16. A case batch is 10-50 operator-supplied tokens, and the naive shape --
every endpoint for every case -- is the most expensive thing anybody could
ask this integration to do and would look like one button press. So there
is a PLAN first: what would be requested, how many requests that is, and
which cases cannot be enriched at all. A person sees the plan before a
credit is spent.

Two rules carried in from elsewhere and worth restating:

  * **The annotation never reaches the data.** A case labelled FAILED_CASE
    is enriched exactly as a SUCCESS_CASE is, with the same endpoints and
    the same bounds. A label that changed what was fetched would make the
    enrichment a description of the operator's opinion.
  * **Repeats are free.** Two cases on the same token, or a wallet seen in
    three cases, share one stored fact. The plan counts DISTINCT subjects,
    which is also why the plan's number is smaller than the case count and
    why that is not a mistake.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe

from . import contract as nc
from . import enrich, facts, gate

# A batch cap that matches the Case Lab's own. Fifty cases is the ceiling
# the lab already enforces, and an enrichment plan that could exceed it
# would be a second, invisible limit.
MAX_CASES = 50

# The endpoints a case batch may use. Deliberately ONE per token: the
# holder call answers "who holds this and what are they" in a single
# request, and adding flow and screener here would triple the bill for
# evidence nobody has asked a question about yet.
PLAN_ENDPOINTS = ("token_holders",)


def _now() -> int:
    return int(time.time())


@safe({})
def plan(limit: int = MAX_CASES) -> dict:
    """What a batch WOULD cost, without spending anything.

    Reads only. The number that matters is `requests`, and it is the count
    of distinct subjects with no usable stored fact -- not the count of
    cases, which is always larger and always flatters the estimate.
    """
    limit = max(1, min(int(limit), MAX_CASES))
    rows = engine.query(
        "SELECT id, chain, token, case_type, reconstructable "
        "FROM learning_cases ORDER BY id ASC LIMIT ?", (limit,)) or []

    want: dict = {}
    skipped: list = []
    for r in rows:
        chain, token = r["chain"], r["token"]
        if not nc.slug(chain):
            skipped.append({"case_id": r["id"], "token": token,
                            "why": f"{chain} has no verified Nansen slug"})
            continue
        key = (chain, token)
        want.setdefault(key, {"cases": [], "stored": None})
        want[key]["cases"].append(r["id"])

    fresh = stale = 0
    for (chain, token), v in want.items():
        got = facts.get(chain, token, "nansen_labeled_holder_share",
                        endpoint="token_holders")
        v["stored"] = bool(got)
        if got and facts.fresh(got, gate.ttl_for("token_holders")):
            v["fresh"] = True
            fresh += 1
        else:
            v["fresh"] = False
            stale += 1

    return {
        "cases": len(rows),
        "distinct_subjects": len(want),
        "already_stored": fresh,
        "requests": stale,
        "endpoints": list(PLAN_ENDPOINTS),
        "per_pass_ceiling": gate.setting("NANSEN_MAX_PER_PASS"),
        "cannot_enrich": skipped,
        "enabled": gate.enabled(),
        "configured": gate.configured(),
        "why": (
            f"{len(rows)} cases over {len(want)} distinct tokens; "
            f"{fresh} already answered from storage, so {stale} request(s) "
            f"would be made"),
        "annotation_note": (
            "the operator's label does not change what is fetched. A "
            "FAILED_CASE and a SUCCESS_CASE are enriched identically, "
            "because enrichment that followed the label would describe the "
            "label"),
        "state": (nc.AVAILABLE if gate.enabled() else nc.UNAVAILABLE),
    }


async def enrich_batch(limit: int = MAX_CASES, *,
                       budget=None) -> dict:
    """Run the plan, inside a budget, and report exactly what happened.

    Reports the four things §16 asks for -- calls made, endpoint
    distribution, failures, and cases that could not be enriched -- and
    reports them even when the answer to all four is nothing, because a
    batch that spent nothing and a batch that was never run look the same
    otherwise.
    """
    got = plan(limit)
    if not gate.enabled():
        return {**got, "ran": False, "state": nc.UNAVAILABLE,
                "why": gate.REFUSALS["OFF"]}

    budget = budget or gate.Budget()
    done: dict = {}
    failed: list = []
    rows = engine.query(
        "SELECT id, chain, token FROM learning_cases ORDER BY id ASC "
        "LIMIT ?", (max(1, min(int(limit), MAX_CASES)),)) or []

    for r in rows:
        chain, token = r["chain"], r["token"]
        key = f"{chain}:{token}"
        if key in done:
            # Already answered inside this batch. Counted as a repeat
            # rather than silently skipped, because "we asked once for
            # three cases" is the saving this whole design is for.
            done[key]["cases"].append(r["id"])
            continue
        if not nc.slug(chain):
            failed.append({"case_id": r["id"], "why": "unsupported chain"})
            continue
        if budget.left() <= 0:
            failed.append({"case_id": r["id"],
                           "why": "the batch ceiling was reached before "
                                  "this case"})
            continue
        try:
            res = await enrich.token_holders(chain, token, budget=budget,
                                             reason=enrich.BY_CASE)
            done[key] = {"cases": [r["id"]], "state": res.get("state"),
                         "requested": bool(res.get("requested")),
                         "answered_by": res.get("answered_by"),
                         "sample": res.get("sample")}
            if res.get("state") in (nc.ERROR, nc.UNAVAILABLE):
                failed.append({"case_id": r["id"], "why": res.get("why")})
        except Exception as e:                               # noqa: BLE001
            failed.append({"case_id": r["id"],
                           "why": f"{type(e).__name__}: {str(e)[:80]}"})

    report = budget.report()
    return {
        **got,
        "ran": True,
        "subjects": done,
        "repeats_shared": sum(max(0, len(v["cases"]) - 1)
                              for v in done.values()),
        "calls": report["requests"],
        "cache_hits": report["cache_hits"],
        "by_endpoint": report["by_endpoint"],
        "credits": report["credits"],
        "refused": report["refused"],
        "failures": failed,
        "could_not_enrich": got["cannot_enrich"] + failed,
        "state": nc.AVAILABLE if done else nc.UNKNOWN,
        # No case is promoted by any of this. The Case Lab's own states are
        # untouched and no model changes status because a token turned out
        # to have labelled holders.
        "promotes_nothing": (
            "enrichment adds evidence to a case. It does not change the "
            "case's reconstructability, does not make it trainable, and "
            "promotes no model"),
    }
