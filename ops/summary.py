"""The Command Centre's operations line, trimmed to what it shows.

`/ops/overview` is the Operations page's document: every worker row, the
playbook catalogue, the human boundary, the producer registry. The home
page renders none of that -- it renders ONE STRIP of chips, plus a panel
when something needs a person -- and fetching the long document to show
the short line made the Command Centre poll a THIRD endpoint.

That is the exact regression `_command_centre`'s docstring is about. The
home page is the default route and the one most likely to be left open all
day; it was six clocks and 790 requests an hour before §20 cut it to two,
and `CommandOps` quietly made it three again by polling for itself. The
rule in `dashboard.md` is the one being followed here: a widget that needs
data gets a section on `/command`, not its own `useLive`.

Nothing decides anything here. Every value is selected out of the same
function the Operations page reads, so the two screens cannot disagree
about whether routing is configured -- the failure mode `worth.py` exists
to prevent, applied to health rather than to money.

Cost: `supervisor.health()` asks every registered worker for its own
health, so this is not free. `dashboard/api.py` caches it on its own,
longer clock than the rest of `/command` for that reason -- the page's
numbers move in seconds, the shape of the machinery does not.
"""
from __future__ import annotations

from data.repo import safe

from . import contract as c


def _fallback(why: str) -> dict:
    """What the strip renders when this could not be built.

    Not an empty document: empty reads as "nothing wrong, nothing to
    repair, no destinations", which is the reassuring version of a failed
    read. `state` UNKNOWN and a reason, like every other surface here.
    """
    return {
        # NOT merely `enabled: False`. A switched-off layer and a layer
        # that could not be read arrive at the same zeros, and the strip
        # would say "operations off -- nothing is being supervised" for
        # both. One of those is a decision somebody made; the other is this
        # module failing, and announcing the first when the second happened
        # is the exact thing CLAUDE.md's longest section forbids.
        "read_failed": True,
        "enabled": False,
        "why_off": why,
        "needs_you": [],
        "repairs": [],
        "coverage": {"state": c.UNKNOWN, "active": 0, "stale": 0,
                     "why": why, "counts": {}},
        "routing": {"configured": False, "why": why, "destinations": 0,
                    "live_rules": 0, "families_unrouted": []},
        "delivery": {"state": c.UNKNOWN, "sent": 0, "failed": 0, "facts": 0,
                     "coalesced": 0, "deferred": 0, "delivering": False,
                     "messages_per_fact": None, "why": why},
        "supervisor": {"state": c.UNKNOWN, "repairing": False,
                       "workers": {"state": c.UNKNOWN, "registered": 0,
                                   "declared": len(c.WORKER_SUBSYSTEMS),
                                   "by_state": {}}},
        "qa": {"state": c.UNKNOWN, "open_findings": 0,
               "browser": {"available": False, "state": c.UNKNOWN,
                           "why": why}},
    }


# The fallback is built lazily by the wrapper below rather than passed to
# `@safe` as a literal, because `@safe` holds ONE object and a caller that
# mutated it would poison every later failure.
@safe(None)
def _build() -> dict:
    from . import coverage as COV
    from . import incidents as I
    from . import qa as QA
    from . import routing as R
    from . import supervisor as SUP

    # ONE supervisor read. It already carries delivery and the worker
    # registry, and calling `delivery.health()` again beside it would run
    # the same GROUP BY twice for one screen.
    sup = SUP.health() or {}
    workers = sup.get("workers") or {}
    dl = sup.get("delivery") or {}
    cov = COV.report() or {}
    route = R.configured() or {}
    qa = QA.health() or {}
    br = qa.get("browser") or {}

    return {
        "read_failed": False,
        "enabled": c.enabled(),
        "why_off": None if c.enabled() else (
            "OPS_ENABLED is not 1. Nothing is supervised, repaired or "
            "delivered; what follows is whatever was recorded before it "
            "was switched off"),
        # Only what a person has to act on, and only the columns the panel
        # prints. `detail` and `repair_packet` are JSON blobs the home page
        # never opens -- carrying them would put kilobytes of diagnostics
        # on the most-polled response in the product.
        "needs_you": [
            {"id": r.get("id"), "subsystem": r.get("subsystem"),
             "severity": r.get("severity"), "title": r.get("title"),
             "occurrences": r.get("occurrences"),
             "detected_at": r.get("detected_at")}
            for r in (I.open_incidents(limit=6, needs_human=True) or [])
        ],
        "repairs": [
            {"id": r.get("id"), "subsystem": r.get("subsystem"),
             "playbook": r.get("playbook"), "action": r.get("action"),
             "status": r.get("status"), "verified": r.get("verified"),
             "created_at": r.get("created_at"),
             "verification_result": r.get("verification_result")}
            for r in (I.recent_repairs(limit=6) or [])
        ],
        # `chains` and `areas` are the Operations page's tables; the home
        # page shows the verdict and the counts behind it.
        "coverage": {"state": cov.get("state") or c.UNKNOWN,
                     "active": cov.get("active") or 0,
                     "stale": cov.get("stale") or 0,
                     "why": cov.get("why") or "",
                     "counts": cov.get("counts") or {}},
        "routing": {"configured": bool(route.get("configured")),
                    "why": route.get("why") or "",
                    "destinations": route.get("destinations") or 0,
                    "live_rules": route.get("live_rules") or 0,
                    "families_unrouted": route.get("families_unrouted") or []},
        "delivery": {"state": dl.get("state") or c.UNKNOWN,
                     "sent": dl.get("sent") or 0,
                     "failed": dl.get("failed") or 0,
                     "facts": dl.get("facts") or 0,
                     "coalesced": dl.get("coalesced") or 0,
                     "deferred": dl.get("deferred") or 0,
                     "delivering": bool(dl.get("delivering")),
                     "messages_per_fact": dl.get("messages_per_fact"),
                     "why": dl.get("why")},
        "supervisor": {
            "state": sup.get("state") or c.UNKNOWN,
            "repairing": bool(sup.get("repairing")),
            # The worker ROWS are dropped: the panel shows "9 / 9" and the
            # spread of states, and the rows are a click away on /admin/ops.
            "workers": {"state": workers.get("state") or c.UNKNOWN,
                        "registered": workers.get("registered") or 0,
                        "declared": workers.get("declared")
                        or len(c.WORKER_SUBSYSTEMS),
                        "by_state": workers.get("by_state") or {}},
        },
        "qa": {"state": qa.get("state") or c.UNKNOWN,
               "open_findings": qa.get("open_findings") or 0,
               "browser": {"available": bool(br.get("available")),
                           "state": br.get("state") or c.UNKNOWN,
                           "why": br.get("why") or ""}},
    }


def for_command() -> dict:
    """The block `/command` carries. Never raises, never returns None."""
    return _build() or _fallback(
        "the operations layer could not be read, so none of these four "
        "answers is being given -- this is a failed read, not a clean bill "
        "of health")
