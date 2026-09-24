"""The ceilings, and the one place a tool is actually called.

Every tool call in the system goes through `Run.call`. That is the point:
budgets enforced in three places are budgets obeyed in two, and an executor
that is also the authorisation check and the deduplicator cannot be bypassed
by a planner that forgot one of them.

What it enforces, in the order that costs least to check:

  * the tool exists and is allowed (§31 -- a name not in the registry is a
    refusal, not an arbitrary call)
  * the step, call, duration and repeat ceilings
  * the PROVIDER and NANSEN ceilings, which default to ZERO, so a default
    investigation reads stored records and spends nothing
  * identical calls are coalesced -- the same tool with the same arguments
    inside one investigation answers once

A refusal is recorded with its reason and the investigation carries on. An
investigation that stopped dead because one tool was over budget would
report less than it knew.
"""
from __future__ import annotations

import json
import time

from . import contract as c
from . import tools as T


class Run:
    """One investigation's allowance, and its record of what it spent."""

    def __init__(self, budget: dict | None = None, *, now: int | None = None):
        self.limits = dict(budget or c.budget())
        self.started = time.monotonic()
        self.started_at = int(now or time.time())
        self.steps = 0
        self.calls = 0
        self.provider_calls = 0
        self.nansen_calls = 0
        self.cache_hits = 0
        self.errors = 0
        self._seen: dict = {}          # key -> facts, for coalescing
        self._repeats: dict = {}       # tool name -> count
        self.log: list = []            # one entry per call ATTEMPT
        self.refusals: dict = {}
        self.stopped: str | None = None

    # ------------------------------------------------------------- limits --
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def out_of_time(self) -> bool:
        return self.elapsed() >= float(self.limits["max_duration_s"])

    def step(self, name: str) -> bool:
        """Begin a plan step. False means the plan must stop here."""
        if self.steps >= self.limits["max_steps"]:
            self.stop("max_steps")
            return False
        if self.out_of_time():
            self.stop("max_duration_s")
            return False
        self.steps += 1
        return True

    def stop(self, why: str) -> None:
        # The FIRST reason is kept. A run that ran out of time and then ran
        # out of calls stopped because of the time.
        if self.stopped is None:
            self.stopped = why

    def _refuse(self, name: str, code: str) -> list:
        self.refusals[code] = self.refusals.get(code, 0) + 1
        self.log.append({"tool": name, "state": "REFUSED", "why": code,
                         "ms": 0})
        return [T.unknown(
            name, f"not called: {code}", state=c.UNAVAILABLE,
            record="agent.budget")]

    # --------------------------------------------------------------- call --
    def call(self, name: str, **kwargs) -> list:
        """Call one tool. Always returns facts, never raises.

        A tool that throws is an ERROR fact and one line in the log -- §34's
        "one bad tool does not corrupt the whole investigation". The
        alternative is an investigation that vanishes because a column was
        renamed.
        """
        spec = T.REGISTRY.get(name)
        if spec is None:
            # §31: the registry IS the authorisation boundary.
            return self._refuse(name, "UNKNOWN_TOOL")

        key = _key(name, kwargs)
        if key in self._seen:
            self.cache_hits += 1
            self.log.append({"tool": name, "state": "COALESCED", "ms": 0,
                             "args": _short(kwargs)})
            return self._seen[key]

        if self.calls >= self.limits["max_tool_calls"]:
            self.stop("max_tool_calls")
            return self._refuse(name, "MAX_TOOL_CALLS")
        if self.out_of_time():
            self.stop("max_duration_s")
            return self._refuse(name, "MAX_DURATION")
        if self._repeats.get(name, 0) >= self.limits["max_repeated_tool"]:
            return self._refuse(name, "MAX_REPEATED_TOOL")
        if spec["provider"] and \
                self.provider_calls >= self.limits["max_provider_calls"]:
            return self._refuse(name, "MAX_PROVIDER_CALLS")
        if spec["nansen"] and \
                self.nansen_calls >= self.limits["max_nansen_calls"]:
            return self._refuse(name, "MAX_NANSEN_CALLS")

        t0 = time.monotonic()
        try:
            got = spec["fn"](**kwargs) or []
        except Exception as e:                               # noqa: BLE001
            self.errors += 1
            ms = int((time.monotonic() - t0) * 1000)
            self.log.append({"tool": name, "state": "ERROR", "ms": ms,
                             "why": f"{type(e).__name__}",
                             "args": _short(kwargs)})
            return [T.unknown(name, f"the tool raised {type(e).__name__}",
                              state=c.UNAVAILABLE, record="agent.budget")]

        ms = int((time.monotonic() - t0) * 1000)
        self.calls += 1
        self._repeats[name] = self._repeats.get(name, 0) + 1
        if spec["provider"]:
            self.provider_calls += 1
        if spec["nansen"]:
            self.nansen_calls += 1
        facts = [f for f in got if isinstance(f, dict)]
        self._seen[key] = facts
        self.log.append({"tool": name, "state": "OK", "ms": ms,
                         "facts": len(facts), "args": _short(kwargs)})
        return facts

    # ------------------------------------------------------------- report --
    def report(self) -> dict:
        return {
            "steps": self.steps,
            "tool_calls": self.calls,
            "coalesced": self.cache_hits,
            "provider_calls": self.provider_calls,
            "nansen_calls": self.nansen_calls,
            "errors": self.errors,
            "duration_ms": int(self.elapsed() * 1000),
            "stopped_because": self.stopped,
            "limits": dict(self.limits),
            "refused": dict(self.refusals),
            "within_budget": self.stopped is None,
        }


def _key(name: str, kwargs: dict) -> str:
    try:
        return name + "|" + json.dumps(kwargs, sort_keys=True, default=str)
    except Exception:                                        # noqa: BLE001
        return name + "|" + repr(sorted(kwargs.items(), key=lambda kv: kv[0]))


def _short(kwargs: dict) -> dict:
    """Arguments for the log. Addresses truncated; nothing secret is here,
    and a log line the width of a screen is a log line nobody reads."""
    out = {}
    for k, v in (kwargs or {}).items():
        if isinstance(v, str) and len(v) > 16:
            out[k] = v[:8] + "…" + v[-4:]
        elif isinstance(v, (list, tuple)):
            out[k] = f"[{len(v)}]"
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
    return out
