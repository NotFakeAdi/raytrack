"""Nansen: the transport half. Endpoints, headers, credits, refusals.

This module knows URLs and nothing else. It does not know what a Smart Money
label MEANS, whether a wallet deserves one, or what RayTrack should do with
a net flow figure -- that is `nansen/`, and the split is deliberate. A
provider module that starts making judgements is a provider you cannot
replace.

Built on `providers.core.Provider`, so pacing, concurrency, in-flight
coalescing, the daily budget and reserve, cooldown after a 429, key
scrubbing and usage accounting are the same rules every other provider
follows. Three things are Nansen's own:

  * **It is OFF by default.** Every other provider here answers the moment a
    key is present. This one also needs `NANSEN_ENABLED=1`, because it is
    the first provider in this repo that costs money per call and a key
    left in the environment should not start spending on its own.
  * **Credits are measurable.** `X-Nansen-Credits-Cost` comes back on the
    response, so cost is recorded rather than estimated. It is recorded in
    CREDITS and never converted to dollars -- the credit-to-dollar rate is
    a property of a plan this code cannot see, and a made-up dollar figure
    on a cost dashboard is worse than no figure.
  * **Two path families.** `/api/v1/` answers about now; `/api/v1beta1/`
    reconstructs a past day. They are not versions of each other.
"""
from __future__ import annotations

import os
import time

import httpx

from . import core
from nansen import contract as nc

# Well under the documented free-tier ceiling (15/s, 300/min). The limit
# this bot should respect is its own budget, not the provider's patience:
# being throttled is a signal that something is looping, and a client paced
# at the provider's maximum cannot tell the difference.
DEFAULT_RPS = 3.0
DEFAULT_CONCURRENCY = 2
DEFAULT_TIMEOUT = 20.0
DEFAULT_TRIES = 3


def _int_env(name: str, default: int) -> int:
    try:
        v = int((os.getenv(name) or "").strip() or default)
        return v if v > 0 else default
    except ValueError:
        return default


def _float_env(name: str, default: float) -> float:
    try:
        v = float((os.getenv(name) or "").strip() or default)
        return v if v > 0 else default
    except ValueError:
        return default


def enabled() -> bool:
    """`NANSEN_ENABLED=1` and nothing else turns this on.

    Default OFF, which is the opposite of every other provider in this
    package and is the point: with the switch off nothing here opens a
    socket, the module still imports, and every caller gets UNAVAILABLE
    naming the switch rather than an exception.
    """
    return (os.getenv("NANSEN_ENABLED", "") or "").strip().lower() in (
        "1", "on", "true", "yes")


class _Nansen(core.Provider):
    """The base provider, plus Nansen's header vocabulary."""

    def read_headers(self, r: httpx.Response) -> dict:
        """Credits, request id and the rate-limit window, per call.

        `X-Nansen-Credits-Cost` is the provider's own quote for what this
        request cost. It is absent when the request was rejected before
        pricing, and absent is NOT zero -- a missing cost is stored as None
        so the cost dashboard can say "not quoted" instead of adding a
        fictional nothing to a running total.
        """
        h = r.headers
        cost = h.get("x-nansen-credits-cost")
        try:
            credits = float(cost) if cost not in (None, "") else None
        except (TypeError, ValueError):
            credits = None
        out = {
            "credits": credits,
            "request_id": h.get("x-request-id") or None,
            "rate_scope": h.get("x-nansen-ratelimit-scope") or None,
            # The provider's OWN balance, which is the only trustworthy
            # budget signal: it survives a restart, and it accounts for
            # credits this process did not spend. Measured on a live call
            # -- it is not in the documentation.
            "plan_notice": h.get("x-nansen-plan-notice") or None,
        }
        for src, dst in (("x-nansen-credits-remaining", "credits_remaining"),
                         ("x-nansen-credits-used", "credits_used")):
            v = h.get(src)
            if v is not None:
                try:
                    out[dst] = float(v)
                except (TypeError, ValueError):
                    pass
        for src, dst in (("x-ratelimit-remaining", "rate_remaining"),
                         ("x-ratelimit-limit", "rate_limit"),
                         ("x-ratelimit-reset", "rate_reset")):
            v = h.get(src)
            if v is not None:
                try:
                    out[dst] = int(float(v))
                except (TypeError, ValueError):
                    pass
        # Self-throttle on the SMALLER of the two remaining counters when the
        # provider sends both: they are two windows (per second and per
        # minute) and obeying only one of them obeys neither.
        rem = out.get("rate_remaining")
        alt = h.get("ratelimit-remaining")
        if alt is not None:
            try:
                alt_i = int(float(alt))
                rem = alt_i if rem is None else min(rem, alt_i)
                out["rate_remaining"] = rem
            except (TypeError, ValueError):
                pass
        return out


PROVIDER = _Nansen(
    "nansen", (nc.KEY_ENV,),
    rps=_float_env("NANSEN_RPS", DEFAULT_RPS),
    concurrency=_int_env("NANSEN_CONCURRENCY", DEFAULT_CONCURRENCY),
    timeout=_float_env("NANSEN_TIMEOUT_S", DEFAULT_TIMEOUT),
    tries=_int_env("NANSEN_TRIES", DEFAULT_TRIES),
    # A daily REQUEST ceiling, not a credit one: requests are what this code
    # can count before making them. The credit budget is enforced separately
    # in `nansen.gate`, from what the provider actually charged.
    day_budget=None, budget_env="NANSEN_DAY_CALLS", reserve=0,
)


# The last balance the provider reported. In memory, because it is a
# throttle reading and not a ledger -- the durable record of what was spent
# is `nansen_calls`.
_BALANCE: dict = {"remaining": None, "plan_notice": None}


def _headers() -> dict:
    return {nc.AUTH_HEADER: PROVIDER.key() or "",
            "Content-Type": "application/json"}


def status() -> dict:
    """What `/health` says. Env var NAMES only, never a value."""
    st = PROVIDER.status()
    st.update({
        "enabled": enabled(),
        "credits_remaining": _BALANCE.get("remaining"),
        "plan_notice": _BALANCE.get("plan_notice"),
        # Configured and switched off is its own state. Without this,
        # "nothing is happening" and "the key is missing" look identical,
        # which is the failure mode this repo has paid for repeatedly.
        "state": (core.UNAVAILABLE if not enabled() else st["state"]),
        "why": (None if enabled()
                else "NANSEN_ENABLED is not 1, so no request is made"),
        "allowlist": sorted(nc.allowlist()),
        "chains": sorted(nc.CHAINS),
    })
    return st


async def call(endpoint_key: str, body: dict, *, chain: str | None = None,
               entity: str | None = None, priority: int = 5,
               cache: tuple | None = None) -> core.Result:
    """One request to one VERIFIED endpoint. The only way out of this module.

    The endpoint key is looked up in the registry rather than a path being
    passed in, so a typo is a refusal here and not a 404 discovered in
    production. An endpoint outside the allowlist is refused the same way.
    """
    if not enabled():
        return core.Result(core.UNAVAILABLE, provider="nansen",
                           why="NANSEN_ENABLED is not 1")
    ep = nc.ENDPOINTS.get(endpoint_key)
    if ep is None:
        return core.Result(core.UNSUPPORTED, provider="nansen",
                           why=f"{endpoint_key} is not a verified endpoint")
    if endpoint_key not in nc.allowlist():
        return core.Result(core.UNAVAILABLE, provider="nansen",
                           why=f"{endpoint_key} is not in NANSEN_ENDPOINTS")
    if chain and not nc.slug(chain):
        # Not an error and not a zero: this chain is simply not one Nansen
        # serves under a name we have verified.
        return core.Result(core.UNSUPPORTED, provider="nansen",
                           why=f"{chain} has no verified Nansen chain slug")
    res = await PROVIDER.request(
        "POST", ep["url"], feature=f"nansen:{endpoint_key}", chain=chain,
        entity=entity, json=body, headers=_headers(), priority=priority,
        cache=cache, parse=_parse)
    return _note_balance(res)


# The provider says "insufficient_credits" with a 403, which `core` classifies
# as UNSUPPORTED -- a plan refusal. It is not one. "You cannot afford this"
# and "your plan does not serve this chain" are different problems with
# different fixes, and reading the first as the second would have the layer
# report a capability gap while the real answer was a balance.
#
# It is also the one error worth stopping on immediately: the API rate-limits
# credit FAILURES separately (`x-ratelimit-limit-credit-fails-minute`), so a
# caller that keeps trying gets throttled for being unable to pay.
INSUFFICIENT = "insufficient_credits"


def out_of_credits(res: core.Result) -> bool:
    return (res.status in (402, 403)
            and INSUFFICIENT in (res.why or "").lower())


def _note_balance(res: core.Result) -> core.Result:
    """Record the provider's own balance, and stop on an unaffordable call."""
    meta = res.meta or {}
    if meta.get("credits_remaining") is not None:
        try:
            from nansen import gate as _gate
            _gate.note_balance(meta["credits_remaining"],
                               meta.get("plan_notice"))
        except Exception:                                    # noqa: BLE001
            pass
    if out_of_credits(res):
        # Everybody waits, and the reason says balance rather than capability.
        PROVIDER.cooldown_until = max(
            PROVIDER.cooldown_until,
            time.time() + _float_env("NANSEN_COOLDOWN_S", 120.0))
        PROVIDER.last_error = "insufficient credits"
        try:
            from nansen import gate as _gate
            _gate.note_exhausted()
        except Exception:                                    # noqa: BLE001
            pass
        return core.Result(core.RATE_LIMITED, provider="nansen",
                           status=res.status, meta=dict(meta),
                           why="the Nansen credit balance will not cover "
                               "this call. Not a capability problem: the "
                               "endpoint works and the account cannot pay "
                               "for it")
    return res


def _parse(body):
    """Nansen's envelope, checked for the shapes that are not data.

    A 200 carrying an `error` key is an application-level refusal, and
    returning it as data would put a dict with an `error` key where a list
    of holders belongs -- which reads downstream as one holder with some
    unusual fields.
    """
    if isinstance(body, dict):
        err = body.get("error") or body.get("message")
        if err and "data" not in body:
            text = str(err)[:160]
            if "not supported" in text.lower() or "not available" in text.lower():
                raise core.Unsupported(text)
            raise core.Refused(text)
    return body


def rows(result: core.Result) -> list:
    """The `data` array, or an empty list -- callers must check state first.

    Empty here means the provider had nothing, which `nansen.facts` turns
    into UNKNOWN. It is never turned into a count of zero.
    """
    body = result.data
    if isinstance(body, dict):
        got = body.get("data")
        return list(got) if isinstance(got, list) else []
    return list(body) if isinstance(body, list) else []


def is_last_page(result: core.Result) -> bool:
    body = result.data
    if isinstance(body, dict):
        page = body.get("pagination")
        if isinstance(page, dict) and "is_last_page" in page:
            return bool(page["is_last_page"])
    return True


def page(n: int = 1, size: int = 100) -> dict:
    return {"page": max(1, int(n)), "per_page": max(1, min(1000, int(size)))}


# ------------------------------------------------------------ the calls -----
#
# One function per endpoint, each building the body that endpoint actually
# wants. The chain parameter is `chain` on Token God Mode and Profiler and
# `chains` on Smart Money; that is not a detail any caller should have to
# remember, so it lives here and nowhere else.

def _chain_arg(endpoint_key: str, chain: str) -> dict:
    ep = nc.ENDPOINTS[endpoint_key]
    got = nc.slug(chain)
    if ep["chain_param"] == "chains":
        return {"chains": [got]}
    return {"chain": got}


async def labels_wallet(chain: str, address: str, *, priority: int = 5,
                        ttl: int | None = None) -> core.Result:
    """The labels Nansen currently attaches to ONE address.

    One address per call -- the endpoint does not take a batch, which is the
    single most important cost fact in this integration and the reason
    `nansen.enrich` selects holders rather than labelling all of them.
    """
    return await call("labels_wallet",
                      {**_chain_arg("labels_wallet", chain),
                       "address": address, "pagination": page(1, 100)},
                      chain=chain, entity=address, priority=priority,
                      cache=("*", "nansen:labels", f"{chain}:{address}",
                             ttl) if ttl else None)


async def profile_wallet(chain: str, address: str, *, priority: int = 5,
                         ttl: int | None = None) -> core.Result:
    return await call("profile_wallet",
                      {**_chain_arg("profile_wallet", chain),
                       "address": address},
                      chain=chain, entity=address, priority=priority,
                      cache=("*", "nansen:profile", f"{chain}:{address}",
                             ttl) if ttl else None)


async def related_wallets(chain: str, address: str, *, priority: int = 5,
                          ttl: int | None = None) -> core.Result:
    return await call("related_wallets",
                      {**_chain_arg("related_wallets", chain),
                       "address": address, "pagination": page(1, 50)},
                      chain=chain, entity=address, priority=priority,
                      cache=("*", "nansen:related", f"{chain}:{address}",
                             ttl) if ttl else None)


async def counterparties(chain: str, address: str, *, priority: int = 5,
                         ttl: int | None = None) -> core.Result:
    return await call("counterparties",
                      {**_chain_arg("counterparties", chain),
                       "address": address, "pagination": page(1, 50)},
                      chain=chain, entity=address, priority=priority,
                      cache=("*", "nansen:counterparties",
                             f"{chain}:{address}", ttl) if ttl else None)


async def token_holders(chain: str, token: str, *, limit: int = 100,
                        label_type: str | None = None,
                        priority: int = 5, ttl: int | None = None
                        ) -> core.Result:
    """Top holders NOW, each with whatever label Nansen has for it.

    This is the highest-value single call in the integration: it answers
    "which of this token's holders are labelled" in ONE request, where
    labelling them individually would be one request per holder.
    """
    body = {**_chain_arg("token_holders", chain), "token_address": token,
            "pagination": page(1, limit)}
    if label_type:
        body["label_type"] = label_type
    return await call("token_holders", body, chain=chain, entity=token,
                      priority=priority,
                      cache=("*", "nansen:holders",
                             f"{chain}:{token}:{limit}:{label_type or 'all'}",
                             ttl) if ttl else None)


async def token_flow(chain: str, token: str, *, timeframe: str = "1d",
                     priority: int = 5, ttl: int | None = None
                     ) -> core.Result:
    """Flow by wallet category over ONE window.

    The timeframe is part of the request and part of the fact's identity.
    There is no "the" flow figure.
    """
    ep = nc.ENDPOINTS["token_flow"]
    if timeframe not in ep["timeframes"]:
        return core.Result(core.UNSUPPORTED, provider="nansen",
                           why=f"{timeframe} is not one of "
                               f"{', '.join(ep['timeframes'])}")
    return await call("token_flow",
                      {**_chain_arg("token_flow", chain),
                       "token_address": token, "timeframe": timeframe},
                      chain=chain, entity=token, priority=priority,
                      cache=("*", "nansen:flow",
                             f"{chain}:{token}:{timeframe}",
                             ttl) if ttl else None)


async def smart_money_netflow(chain: str, *, token: str | None = None,
                              priority: int = 5, ttl: int | None = None
                              ) -> core.Result:
    """Smart Money net flow. Four rolling windows on every record.

    There is no date-range parameter and coverage is a rolling 30 days, so
    this is a CURRENT reading however it is sliced -- it cannot answer what
    the flow looked like last March.
    """
    body = {**_chain_arg("smart_money_netflow", chain),
            "pagination": page(1, 100)}
    if token:
        body["filters"] = {"token_address": token}
    return await call("smart_money_netflow", body, chain=chain,
                      entity=token or chain, priority=priority,
                      cache=("*", "nansen:netflow",
                             f"{chain}:{token or 'all'}",
                             ttl) if ttl else None)


async def smart_money_dex_trades(chain: str, *, token: str | None = None,
                                 priority: int = 5, ttl: int | None = None
                                 ) -> core.Result:
    body = {**_chain_arg("smart_money_dex_trades", chain),
            "pagination": page(1, 100)}
    if token:
        body["filters"] = {"token_address": token}
    return await call("smart_money_dex_trades", body, chain=chain,
                      entity=token or chain, priority=priority,
                      cache=("*", "nansen:smdex", f"{chain}:{token or 'all'}",
                             ttl) if ttl else None)


async def token_screen(chain: str, token: str, *, priority: int = 5,
                       ttl: int | None = None) -> core.Result:
    return await call("token_screen",
                      {**_chain_arg("token_screen", chain),
                       "filters": {"token_address": token},
                       "pagination": page(1, 20)},
                      chain=chain, entity=token, priority=priority,
                      cache=("*", "nansen:screen", f"{chain}:{token}",
                             ttl) if ttl else None)


# ------------------------------------------------------------ historical ----
#
# The `/api/v1beta1/` family. `as_of_date` is a CALENDAR DAY, and the caller
# is expected to have chosen it through `nansen.pit.as_of_for`, which puts
# the anchor strictly before T0's own day. Nothing here picks a date: a
# transport module choosing a point-in-time anchor is how look-ahead gets
# introduced by somebody who was only fixing a timeout.

async def historical_top_holders(chain: str, token: str, as_of_date: str, *,
                                 limit: int = 100, priority: int = 5,
                                 ttl: int | None = None) -> core.Result:
    return await call("historical_top_holders",
                      {**_chain_arg("historical_top_holders", chain),
                       "token_address": token, "as_of_date": as_of_date,
                       "pagination": page(1, limit)},
                      chain=chain, entity=token, priority=priority,
                      cache=("*", "nansen:hist_holders",
                             f"{chain}:{token}:{as_of_date}",
                             ttl) if ttl else None)


async def historical_token_flow(chain: str, token: str, as_of_date: str, *,
                                date_from: str | None = None,
                                priority: int = 5, ttl: int | None = None
                                ) -> core.Result:
    body = {**_chain_arg("historical_token_flow", chain),
            "token_address": token, "as_of_date": as_of_date}
    if date_from:
        body["date_from"] = date_from
    return await call("historical_token_flow", body, chain=chain,
                      entity=token, priority=priority,
                      cache=("*", "nansen:hist_flow",
                             f"{chain}:{token}:{date_from or ''}:{as_of_date}",
                             ttl) if ttl else None)


async def historical_balances(chain: str, address: str, as_of_date: str, *,
                              priority: int = 5, ttl: int | None = None
                              ) -> core.Result:
    return await call("historical_balances",
                      {**_chain_arg("historical_balances", chain),
                       "address": address, "as_of_date": as_of_date,
                       "pagination": page(1, 100)},
                      chain=chain, entity=address, priority=priority,
                      cache=("*", "nansen:hist_bal",
                             f"{chain}:{address}:{as_of_date}",
                             ttl) if ttl else None)


def reset_for_tests() -> None:
    PROVIDER.cooldown_until = 0.0
    PROVIDER.last_error = None
    PROVIDER.calls_today = 0
    PROVIDER.reported_remaining = None
    PROVIDER.unsupported.clear()
    PROVIDER._loops.clear()
    PROVIDER._pooled_client = None
    PROVIDER.transport = None
    PROVIDER._counted_day = int(time.time()) // 86400
