"""The cost gate. Everything about whether a request may happen at all.

`providers.core.Provider` already paces, coalesces and backs off. This adds
the ceilings that are about MONEY rather than about politeness, and it is a
separate module so that "may we spend" is answerable without going near the
code that spends.

Every ceiling is bounded and every refusal says which one stopped it, which
matters more than it sounds: "no Nansen data" and "the per-pass ceiling was
reached" look identical on a dashboard that only stores the first.

Default OFF. `NANSEN_ENABLED=1` is the only thing that turns it on, and
with it unset nothing in this package opens a socket -- asserted by a test
that removes the socket constructor.
"""
from __future__ import annotations

import os
import time

from data import engine
from data.repo import safe

from . import contract as nc

# Conservative, and every one overridable. The defaults are chosen so that
# a misconfigured loop costs a bounded amount before somebody notices,
# rather than being chosen to make the layer useful on day one.
DEFAULTS = {
    "NANSEN_MAX_PER_PASS": 12,       # requests one worker pass may spend
    "NANSEN_MAX_PER_MINUTE": 60,     # across the process
    "NANSEN_CONCURRENCY": 2,
    "NANSEN_DAY_CALLS": 0,           # 0 = no daily request ceiling
    # The FREE TIER's whole daily grant, measured from the provider's own
    # plan notice. It is the default because it is small: one page of
    # labelled holders costs 5 of it and one historical snapshot costs 25,
    # so an install nobody has configured must not be able to spend past
    # the free allowance by accident. Raise it deliberately on a paid plan.
    "NANSEN_DAY_CREDITS": 10,
    "NANSEN_CACHE_TTL_S": 21600,     # 6h for a label; see TTL below
    "NANSEN_TRIES": 3,
    "NANSEN_TIMEOUT_S": 20,
    "NANSEN_COOLDOWN_S": 120,
}

# TTL is a property of the DATA, the same rule `data/cache.py` already
# follows. A label changes rarely and a net flow changes every block, and
# one global TTL would have to be short enough for the second -- which
# would re-buy the first every six hours for no reason.
TTL = {
    "labels_wallet": 7 * 86400,
    "profile_wallet": 86400,
    "related_wallets": 7 * 86400,
    "counterparties": 7 * 86400,
    "token_holders": 3600,
    "token_flow": 900,
    "who_bought_sold": 900,
    "token_screen": 3600,
    "smart_money_netflow": 600,
    "smart_money_dex_trades": 600,
    # A reconstructed past day cannot change. It is cached for a long time
    # because re-buying an immutable answer is the purest waste there is.
    "historical_top_holders": 30 * 86400,
    "historical_token_flow": 30 * 86400,
    "historical_balances": 30 * 86400,
}

REFUSALS = {
    "OFF": "NANSEN_ENABLED is not 1",
    "NO_KEY": f"{nc.KEY_ENV} is not set",
    "NOT_ALLOWED": "the endpoint is not in NANSEN_ENDPOINTS",
    "CHAIN": "this chain has no verified Nansen slug",
    "PASS_CEILING": "this pass has spent its request ceiling",
    "MINUTE_CEILING": "the per-minute ceiling is reached",
    "DAY_CALLS": "the daily request ceiling is spent",
    "DAY_CREDITS": "the daily credit budget is spent",
    "COOLDOWN": "the provider is in cooldown after repeated failure",
    # Two separate refusals, because they need different actions. The first
    # is a balance the provider reported; the second is this call in
    # particular costing more than is left, which can happen with plenty of
    # credits for a cheaper endpoint.
    "NO_CREDITS": "the provider reports no credits remaining",
    "CANNOT_AFFORD": "this endpoint costs more credits than remain",
}


def setting(name: str) -> int:
    try:
        v = int((os.getenv(name) or "").strip() or DEFAULTS[name])
    except (ValueError, KeyError):
        return int(DEFAULTS.get(name, 0))
    return v if v >= 0 else int(DEFAULTS.get(name, 0))


def ttl_for(endpoint_key: str) -> int:
    """How long an answer from this endpoint stays usable."""
    base = TTL.get(endpoint_key, setting("NANSEN_CACHE_TTL_S"))
    override = setting("NANSEN_CACHE_TTL_S")
    # An explicit override lowers a TTL but never raises an immutable one:
    # a reconstructed past day does not become fresher because somebody
    # shortened the cache.
    if endpoint_key in nc.HISTORICAL:
        return base
    return min(base, override) if override else base


def enabled() -> bool:
    return (os.getenv("NANSEN_ENABLED", "") or "").strip().lower() in (
        "1", "on", "true", "yes")


def configured() -> bool:
    return bool((os.environ.get(nc.KEY_ENV) or "").strip())


class Budget:
    """One pass's allowance, and the process-wide counters behind it.

    A pass takes a Budget, spends against it, and reports what it spent.
    The alternative -- every call site checking a global -- is how a
    ceiling ends up enforced in three places and obeyed in two.
    """

    def __init__(self, limit: int | None = None, *, why: str = ""):
        self.limit = int(limit if limit is not None
                         else setting("NANSEN_MAX_PER_PASS"))
        self.why = why
        self.spent = 0
        self.credits = 0.0
        self.cached = 0
        self.refused: dict[str, int] = {}
        self.endpoints: dict[str, int] = {}

    def refuse(self, code: str) -> dict:
        self.refused[code] = self.refused.get(code, 0) + 1
        return {"state": nc.UNAVAILABLE, "why": REFUSALS.get(code, code),
                "refusal": code}

    def note_cache_hit(self, endpoint_key: str) -> None:
        self.cached += 1
        self.endpoints[endpoint_key] = self.endpoints.get(endpoint_key, 0) + 1

    def note_spend(self, endpoint_key: str, credits: float | None) -> None:
        self.spent += 1
        self.endpoints[endpoint_key] = self.endpoints.get(endpoint_key, 0) + 1
        if credits:
            self.credits += float(credits)
        _tick(credits)

    def left(self) -> int:
        return max(0, self.limit - self.spent)

    def report(self) -> dict:
        return {
            "requests": self.spent, "cache_hits": self.cached,
            "credits": round(self.credits, 4) if self.credits else None,
            "ceiling": self.limit, "left": self.left(),
            "by_endpoint": dict(self.endpoints),
            "refused": dict(self.refused),
            # Named so a report can say "this is what was not asked" rather
            # than showing a gap and letting a reader assume an empty answer.
            "refusal_meaning": {k: REFUSALS[k] for k in self.refused
                                if k in REFUSALS},
        }


# Process-wide counters. Deliberately in memory: they are a throttle, not a
# ledger. The durable record of what was spent is `nansen_calls`, and a
# restart resetting a per-minute window is the correct behaviour for a
# throttle and the wrong behaviour for an audit trail.
_MINUTE = {"at": 0, "n": 0}
_DAY = {"at": 0, "calls": 0, "credits": 0.0}

# The provider's OWN balance, from `x-nansen-credits-remaining`. This is a
# better budget signal than anything this process can count: it survives a
# restart and it accounts for credits spent elsewhere. None means nobody has
# made a call yet, which is not the same as zero.
_BALANCE = {"remaining": None, "plan_notice": None, "exhausted_until": 0}


def note_balance(remaining, plan_notice=None) -> None:
    """Record what the provider says is left. Called after every response."""
    try:
        _BALANCE["remaining"] = float(remaining)
    except (TypeError, ValueError):
        return
    if plan_notice:
        _BALANCE["plan_notice"] = str(plan_notice)[:200]
    if _BALANCE["remaining"] > 0:
        _BALANCE["exhausted_until"] = 0


def note_exhausted(seconds: int | None = None) -> None:
    """The provider refused for credits. Stop asking.

    The API rate-limits credit FAILURES on their own counter, so a caller
    that keeps trying while broke gets throttled for being unable to pay --
    which then looks like a rate problem rather than a billing one.
    """
    _BALANCE["exhausted_until"] = int(time.time()) + int(
        seconds or setting("NANSEN_COOLDOWN_S"))


def balance() -> dict:
    now = int(time.time())
    return {
        "remaining": _BALANCE["remaining"],
        "plan_notice": _BALANCE["plan_notice"],
        "exhausted": _BALANCE["exhausted_until"] > now,
        "exhausted_for_s": max(0, _BALANCE["exhausted_until"] - now) or None,
        "measured_costs": dict(nc.CREDIT_COST),
        "unmeasured_cost": nc.UNMEASURED_COST,
        "cost_note": nc.COST_NOTE,
        "plan_note": nc.PLAN_NOTE,
    }


def _tick(credits: float | None = None) -> None:
    now = int(time.time())
    if now // 60 != _MINUTE["at"]:
        _MINUTE["at"], _MINUTE["n"] = now // 60, 0
    _MINUTE["n"] += 1
    if now // 86400 != _DAY["at"]:
        _DAY["at"], _DAY["calls"], _DAY["credits"] = now // 86400, 0, 0.0
    _DAY["calls"] += 1
    if credits:
        _DAY["credits"] += float(credits)


def may_spend(endpoint_key: str, chain: str | None,
              budget: "Budget | None" = None) -> dict | None:
    """None means go ahead. A dict is a refusal, and it says which ceiling.

    Checked in the order that costs least to check, so a switched-off layer
    never touches the clock and a missing key never touches the database.
    """
    if not enabled():
        return (budget.refuse("OFF") if budget else
                {"state": nc.UNAVAILABLE, "why": REFUSALS["OFF"],
                 "refusal": "OFF"})
    if not configured():
        return (budget.refuse("NO_KEY") if budget else
                {"state": nc.UNAVAILABLE, "why": REFUSALS["NO_KEY"],
                 "refusal": "NO_KEY"})
    if endpoint_key not in nc.allowlist():
        return (budget.refuse("NOT_ALLOWED") if budget else
                {"state": nc.UNAVAILABLE, "why": REFUSALS["NOT_ALLOWED"],
                 "refusal": "NOT_ALLOWED"})
    if chain and not nc.slug(chain):
        return (budget.refuse("CHAIN") if budget else
                {"state": nc.UNAVAILABLE, "why": REFUSALS["CHAIN"],
                 "refusal": "CHAIN"})
    if budget is not None and budget.left() <= 0:
        return budget.refuse("PASS_CEILING")

    now = int(time.time())
    per_min = setting("NANSEN_MAX_PER_MINUTE")
    if per_min and _MINUTE["at"] == now // 60 and _MINUTE["n"] >= per_min:
        return (budget.refuse("MINUTE_CEILING") if budget else
                {"state": nc.UNAVAILABLE, "why": REFUSALS["MINUTE_CEILING"],
                 "refusal": "MINUTE_CEILING"})

    day_calls = setting("NANSEN_DAY_CALLS")
    if (day_calls and _DAY["at"] == now // 86400
            and _DAY["calls"] >= day_calls):
        return (budget.refuse("DAY_CALLS") if budget else
                {"state": nc.UNAVAILABLE, "why": REFUSALS["DAY_CALLS"],
                 "refusal": "DAY_CALLS"})

    # The credit budget is enforced from what the provider ACTUALLY charged
    # on previous calls, not from a guess at what this one will cost. It can
    # therefore overshoot by one call, which is stated rather than hidden:
    # a budget that refused on an estimate would refuse on a fiction.
    day_credits = setting("NANSEN_DAY_CREDITS")
    if (day_credits and _DAY["at"] == now // 86400
            and _DAY["credits"] >= day_credits):
        return (budget.refuse("DAY_CREDITS") if budget else
                {"state": nc.UNAVAILABLE, "why": REFUSALS["DAY_CREDITS"],
                 "refusal": "DAY_CREDITS"})

    # THE BALANCE THE PROVIDER ITSELF REPORTS, which is the only one that
    # is actually true. Checked last because it is the only one that needs
    # a previous call to have happened.
    if _BALANCE["exhausted_until"] > now:
        return (budget.refuse("NO_CREDITS") if budget else
                {"state": nc.UNAVAILABLE, "why": REFUSALS["NO_CREDITS"],
                 "refusal": "NO_CREDITS"})
    left = _BALANCE["remaining"]
    if left is not None:
        cost = nc.cost_of(endpoint_key)
        if left <= 0:
            return (budget.refuse("NO_CREDITS") if budget else
                    {"state": nc.UNAVAILABLE, "why": REFUSALS["NO_CREDITS"],
                     "refusal": "NO_CREDITS"})
        if left < cost:
            # Refused BEFORE the call. Making it would spend nothing and
            # still count against the provider's separate credit-failure
            # rate limit, so an affordable endpoint would then be throttled
            # because of an unaffordable one.
            return (budget.refuse("CANNOT_AFFORD") if budget else
                    {"state": nc.UNAVAILABLE,
                     "why": f"{endpoint_key} costs {cost:.0f} credits and "
                            f"{left:.0f} remain",
                     "refusal": "CANNOT_AFFORD"})
    return None


def counters() -> dict:
    now = int(time.time())
    return {
        "minute": _MINUTE["n"] if _MINUTE["at"] == now // 60 else 0,
        "minute_ceiling": setting("NANSEN_MAX_PER_MINUTE"),
        "day_calls": _DAY["calls"] if _DAY["at"] == now // 86400 else 0,
        "day_call_ceiling": setting("NANSEN_DAY_CALLS") or None,
        "day_credits": (round(_DAY["credits"], 4)
                        if _DAY["at"] == now // 86400 else 0.0),
        "day_credit_ceiling": setting("NANSEN_DAY_CREDITS") or None,
        "per_pass_ceiling": setting("NANSEN_MAX_PER_PASS"),
        # Credits are the provider's own quote. If a call was rejected
        # before pricing there is no quote, and that is None rather than 0.
        "credits_are_measured": True,
        **balance(),
        "dollars": None,
        "why_no_dollars": (
            "Nansen bills in credits and the credit-to-dollar rate belongs "
            "to a plan this process cannot read. A dollar figure here would "
            "be invented"),
    }


@safe({})
def spend_today() -> dict:
    """What was actually spent today, from the durable call ledger."""
    day = int(time.time()) // 86400 * 86400
    row = engine.one(
        "SELECT COUNT(*) AS calls, SUM(credits) AS credits, "
        "SUM(ok) AS ok, SUM(cached) AS cached "
        "FROM nansen_calls WHERE created_at >= ?", (day,))
    got = dict(row or {})
    return {
        "calls": int(got.get("calls") or 0),
        "ok": int(got.get("ok") or 0),
        # NULL, not 0.0, when nothing was ever quoted -- a credit total of
        # zero over a hundred calls is a claim, and an absent one is a fact.
        "credits": (float(got["credits"])
                    if got.get("credits") is not None else None),
        "cached": int(got.get("cached") or 0),
        "since": day,
    }


def reset_for_tests() -> None:
    _MINUTE.update({"at": 0, "n": 0})
    _DAY.update({"at": 0, "calls": 0, "credits": 0.0})
    _BALANCE.update({"remaining": None, "plan_notice": None,
                     "exhausted_until": 0})
