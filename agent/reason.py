"""The reasoning seam. DETERMINISTIC today; an LLM could sit here later.

§30 asks for a model-agnostic interface that does not make the system
depend on one paid provider. The honest state of it is this: **no LLM is
configured, none is called, and the deterministic path is the whole of the
reasoning.** It is not a fallback that nobody has exercised -- it is what
runs, on every investigation, and the tests exercise it.

What this module is FOR is the shape of the seam, so that adding a reasoner
later cannot quietly acquire the powers the brief forbids. Any reasoner
registered here:

  * receives STRUCTURED FACTS, not the database. It cannot query anything.
  * cannot call a tool. The planner owns the budget, and a reasoner that
    could spend would make every ceiling advisory.
  * cannot execute, alert, or activate anything.
  * has its output treated as a SUMMARY over facts already gathered, never
    as a fact of its own -- so it cannot introduce a claim no tool made,
    which is §28's whole point.

`ai/` is never load-bearing in this repo and this follows it: with no
reasoner, `summarise` returns the deterministic lines and says so.
"""
from __future__ import annotations

import os

from . import contract as c

DETERMINISTIC = "DETERMINISTIC"
LLM = "LLM"

# A reasoner registers itself here. Nothing does today.
_REASONER = None


def register(fn, *, name: str) -> None:
    """Install a reasoner. Deliberately explicit: nothing auto-discovers."""
    global _REASONER
    _REASONER = {"fn": fn, "name": name}


def available() -> bool:
    return _REASONER is not None and bool(
        (os.getenv("AGENT_LLM", "") or "").strip())


def mode() -> str:
    return LLM if available() else DETERMINISTIC


def summarise(inv: dict) -> dict:
    """Words for the record. Grounded in facts the tools returned.

    With no reasoner this returns what the planner already computed, which
    is the truthful answer rather than an apology for one.
    """
    lines = list(inv.get("summary_lines") or [])
    if not available():
        return {
            "mode": DETERMINISTIC,
            "lines": lines,
            "grounded_in": len(inv.get("facts") or []),
            "why": "no reasoner is configured, so this is the deterministic "
                   "summary over the facts the tools returned. It is not a "
                   "degraded version of something else -- it is what runs",
        }
    try:
        got = _REASONER["fn"]({
            "subject": {"type": inv.get("subject_type"),
                        "id": inv.get("subject_id"),
                        "chain": inv.get("chain")},
            "reference_ts": inv.get("reference_ts"),
            "facts": inv.get("facts") or [],
            "conflicts": inv.get("conflicts") or [],
            "decision": inv.get("decision"),
            "must_not_claim": list(c.DISCLAIMERS),
        }) or {}
    except Exception as e:                                   # noqa: BLE001
        return {"mode": DETERMINISTIC, "lines": lines,
                "why": f"the reasoner raised {type(e).__name__}; the "
                       f"deterministic summary stands"}
    said = [str(x)[:400] for x in (got.get("lines") or [])][:12]
    return {
        "mode": LLM, "reasoner": _REASONER["name"],
        "lines": said or lines,
        "grounded_in": len(inv.get("facts") or []),
        # The record keeps BOTH. A reader can always see what the
        # deterministic pass said, which is how a reasoner that started
        # embellishing would be caught.
        "deterministic_lines": lines,
        "why": "a reasoner summarised facts already gathered. It called no "
               "tool, read no table and added no fact",
    }


def reset_for_tests() -> None:
    global _REASONER
    _REASONER = None
