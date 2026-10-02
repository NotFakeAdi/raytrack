"""What every outside data provider has in common, decided once.

Four providers joined in v35 (Zerion, Alchemy, CoinGecko, the Etherscan V2
family) and each one could have grown its own retry loop, its own idea of a
rate limit and its own way of failing. That is how the Helius client and the
Blockscout client ended up with different answers to "what does a 429 mean".
So the rules live here and a provider module only knows its own URLs:

* **Optional.** No key, no call: the answer is UNAVAILABLE with the env var
  that would fix it, never an exception and never an empty result that reads
  as "this wallet has nothing".
* **Paced.** A minimum interval per provider (Zerion's free tier is one call
  a second) and a concurrency ceiling, per event loop.
* **Coalesced.** Two features asking for the same URL at once share one
  request. The wallet page and a /walletcheck for the same wallet should not
  cost two reads.
* **Backed off.** A 5xx or a timeout is retried a bounded number of times
  with exponential backoff and jitter. A 429 is NOT hammered: the provider
  goes into a cooldown, and every caller during it gets RATE_LIMITED at once.
* **Budgeted.** A daily ceiling, lowered by what the provider itself reports
  remaining. Below the reserve, only explicit investigations may spend.
* **Counted.** Every call and every cache hit goes to `data.usage` with the
  feature that asked, so "what is Zerion's quota going on" has an answer.
* **Never leaks a key.** Keys ride in headers or URLs; every error string is
  scrubbed of them before it is returned, printed or stored.
"""
from __future__ import annotations

import asyncio
import os
import random
import time
from dataclasses import dataclass, field

import httpx

OK = "ok"
UNAVAILABLE = "unavailable"        # not configured
RATE_LIMITED = "rate_limited"
FAILED = "failed"
UNSUPPORTED = "unsupported"        # configured, but this chain/plan is not served
PARTIAL = "partial"

EXPLICIT = 1                       # priority of an operator's own investigation


@dataclass
class Result:
    state: str
    data: object = None
    provider: str = ""
    why: str = ""
    cached: bool = False
    status: int | None = None
    meta: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.state == OK


def _day() -> int:
    return int(time.time()) // 86400


class Provider:
    """One outside provider: its key, its pace, its budget and its failures."""

    def __init__(self, name: str, env: tuple, *, rps: float = 2.0,
                 concurrency: int = 2, day_budget: int | None = None,
                 reserve: int = 0, timeout: float = 25.0, tries: int = 3,
                 budget_env: str | None = None):
        self.name = name
        self.env = tuple(env)
        self.min_interval = 1.0 / rps if rps else 0.0
        self.concurrency = concurrency
        self._day_budget = day_budget
        self.budget_env = budget_env
        self.reserve = reserve
        self.timeout = timeout
        self.tries = tries
        # Tests swap this for an httpx.MockTransport; production leaves it None.
        self.transport = None
        self.cooldown_until = 0.0
        self.last_error: str | None = None
        self.calls_today = 0
        self._counted_day = _day()
        self.reported_remaining: int | None = None
        self.unsupported: dict[str, float] = {}     # scope -> until
        self._loops: dict[int, dict] = {}
        self._pooled_client: tuple | None = None    # (client, its event loop)

    # ------------------------------------------------------------ settings --
    def key(self) -> str | None:
        for name in self.env:
            v = (os.environ.get(name) or "").strip()
            if v:
                return v
        return None

    @property
    def configured(self) -> bool:
        return bool(self.key())

    @property
    def day_budget(self) -> int | None:
        if self.budget_env:
            try:
                v = int(os.environ.get(self.budget_env) or 0)
                if v > 0:
                    return v
            except ValueError:
                pass
        return self._day_budget

    def scrub(self, text: str) -> str:
        """Every secret this provider could be holding, removed (.197).

        It used to remove `key()` only, which is the FIRST non-empty env var
        of `self.env` -- so with both `ETHERSCAN_API_KEY` and its
        `BSCSCAN_API_KEY` fallback set, an error quoting the second went
        through untouched into `last_error`, the logs and the coverage page.
        The rule here is that a key never leaves this process, and a scrubber
        that knows about one of two keys does not enforce it.
        """
        text = str(text or "")
        for name in self.env:
            v = (os.environ.get(name) or "").strip()
            if v:
                text = text.replace(v, "***")
        return text

    def _roll_day(self) -> None:
        d = _day()
        if d != self._counted_day:
            self._counted_day, self.calls_today = d, 0
            self.reported_remaining = None

    def remaining(self) -> int | None:
        """Calls left today: the provider's own count when it gives one."""
        self._roll_day()
        ours = (None if self.day_budget is None
                else max(0, self.day_budget - self.calls_today))
        theirs = self.reported_remaining
        if ours is None:
            return theirs
        return ours if theirs is None else min(ours, theirs)

    def mark_unsupported(self, scope: str, seconds: int = 86400) -> None:
        until = time.time() + seconds
        self.unsupported[scope] = until
        # Remembered on disk as well. In memory only, every restart forgot it
        # and /health printed Solscan as "ok" -- a key that authenticates and
        # can answer nothing -- until something happened to call it again.
        try:
            from data import cache as _cache
            _cache.put("*", self.name, "plan_refusal", scope, {"until": until},
                       ttl=int(seconds))
        except Exception:                                    # noqa: BLE001
            pass

    def is_unsupported(self, scope: str) -> bool:
        until = self.unsupported.get(scope)
        if until is None:
            try:
                from data import cache as _cache
                hit = _cache.get("*", self.name, "plan_refusal", scope)
                until = float((hit or {}).get("until") or 0) or None
                if until:
                    self.unsupported[scope] = until
            except Exception:                                # noqa: BLE001
                until = None
        return bool(until and until > time.time())

    def status(self) -> dict:
        """What /health and the coverage page say about this provider.

        Names of env vars only -- never a value, and never a prefix of one.
        """
        now = time.time()
        return {
            "provider": self.name,
            "configured": self.configured,
            "env": list(self.env),
            # A refused PLAN is the provider's state: configured, and able
            # to answer nothing this bot asks. Narrower refusals (one chain)
            # stay in `unsupported` beside an honest "ok".
            "state": (UNAVAILABLE if not self.configured else
                      UNSUPPORTED if self.is_unsupported("plan") else
                      RATE_LIMITED if self.cooldown_until > now else OK),
            "cooldown_s": max(0, int(self.cooldown_until - now)) or None,
            "calls_today": self.calls_today,
            "remaining_today": self.remaining(),
            "day_budget": self.day_budget,
            "last_error": self.last_error,
            "unsupported": sorted(k for k, v in self.unsupported.items()
                                  if v > now),
        }

    # ------------------------------------------------------------- plumbing --
    def _loop_state(self) -> dict:
        # asyncio primitives bind to the loop that first waits on them, and
        # the tests (and the Telegram handlers) run more than one loop in a
        # process. One set per loop, created on first use.
        loop = asyncio.get_running_loop()
        st = self._loops.get(id(loop))
        if st is None or st["loop"] is not loop:
            st = {"loop": loop, "sem": asyncio.Semaphore(self.concurrency),
                  "lock": asyncio.Lock(), "next": 0.0, "inflight": {}}
            self._loops[id(loop)] = st
        return st

    async def _pace(self, st: dict) -> None:
        if not self.min_interval:
            return
        async with st["lock"]:
            now = time.monotonic()
            at = max(now, st["next"])
            st["next"] = at + self.min_interval
        wait = at - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)

    def _record(self, feature: str, **kw) -> None:
        try:
            from data import usage as _usage
            _usage.record(self.name, feature, **kw)
        except Exception:                                    # noqa: BLE001
            pass

    def _client(self) -> httpx.AsyncClient:
        if self.transport is not None:
            return httpx.AsyncClient(transport=self.transport,
                                     timeout=self.timeout)
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=8.0),
            transport=httpx.AsyncHTTPTransport(retries=1),
            limits=httpx.Limits(max_keepalive_connections=4,
                                max_connections=8))

    def _pooled(self) -> httpx.AsyncClient:
        """One client per provider per event loop, kept open (.191).

        Every call used to build its own `AsyncClient` and close it again, so
        each one paid a fresh TCP connection and TLS handshake to a host this
        bot talks to hundreds of times an hour. Keeping it open reuses the
        connection.

        Per LOOP, because a client is bound to the loop that created it and
        the suites run `asyncio.run` many times over: a client from a closed
        loop is dropped rather than reused, which is the bug this shape
        exists to avoid. A test transport is never pooled -- tests swap
        `self.transport` between calls and must see the new one.
        """
        loop = asyncio.get_running_loop()
        got = self._pooled_client
        if got is not None:
            client, owner = got
            if owner is loop and not client.is_closed:
                return client
            self._pooled_client = None      # its loop is gone; let it go
        client = self._client()
        self._pooled_client = (client, loop)
        return client

    # ---------------------------------------------------------------- calls --
    async def request(self, method: str, url: str, *, feature: str,
                      chain: str | None = None, entity: str | None = None,
                      params: dict | None = None, json: dict | None = None,
                      headers: dict | None = None, priority: int = 5,
                      cache: tuple | None = None, parse=None) -> Result:
        """One call, with every rule above applied.

        `cache` is (chain, kind, entity[, ttl]) in `data.cache` terms: a fresh
        entry answers without a call. `parse(response_json)` may raise
        `Unsupported(why)` to mark a plan/chain refusal that is not an error.
        """
        if not self.configured:
            return Result(UNAVAILABLE, provider=self.name,
                          why=f"{' or '.join(self.env)} is not set")
        if cache:
            try:
                from data import cache as _cache
                hit = _cache.get(cache[0], self.name, cache[1], cache[2])
            except Exception:                                # noqa: BLE001
                hit = None
            if hit is not None:
                self._record(feature, chain=chain, entity=entity,
                             cache_hit=True)
                return Result(OK, hit, provider=self.name, cached=True)
        now = time.time()
        if self.cooldown_until > now:
            return Result(RATE_LIMITED, provider=self.name,
                          why=f"cooling down after a rate limit for "
                              f"{int(self.cooldown_until - now)}s")
        left = self.remaining()
        if left is not None and (left <= 0 or (
                priority > EXPLICIT and left <= self.reserve)):
            return Result(RATE_LIMITED, provider=self.name,
                          why=("the daily quota is spent" if left <= 0 else
                               f"the last {self.reserve} calls of today's "
                               f"quota are kept for explicit investigations"))

        st = self._loop_state()
        key = (method, url, repr(sorted((params or {}).items())),
               repr(json) if json is not None else "")
        pending = st["inflight"].get(key)
        if pending is not None:
            return await asyncio.shield(pending)
        task = asyncio.ensure_future(self._call(
            st, method, url, feature=feature, chain=chain, entity=entity,
            params=params, json=json, headers=headers, cache=cache,
            parse=parse))
        st["inflight"][key] = task
        try:
            return await asyncio.shield(task)
        finally:
            st["inflight"].pop(key, None)

    async def _call(self, st, method, url, *, feature, chain, entity, params,
                    json, headers, cache, parse) -> Result:
        attempt = 0
        async with st["sem"]:
            while True:
                await self._pace(st)
                self._roll_day()
                self.calls_today += 1
                t0 = time.time()
                try:
                    if self.transport is not None:
                        async with self._client() as cl:
                            r = await cl.request(method, url, params=params,
                                                 json=json, headers=headers)
                    else:
                        r = await self._pooled().request(
                            method, url, params=params, json=json,
                            headers=headers)
                except (httpx.TimeoutException, httpx.TransportError) as e:
                    ms = int((time.time() - t0) * 1000)
                    if attempt + 1 < self.tries:
                        attempt += 1
                        await asyncio.sleep(min(8.0, 2 ** attempt)
                                            + random.random() / 2)
                        continue
                    why = self.scrub(f"{type(e).__name__}: {e}")[:200]
                    self.last_error = why
                    self._record(feature, chain=chain, entity=entity,
                                 latency_ms=ms, ok=False,
                                 status=type(e).__name__, retries=attempt)
                    return Result(FAILED, provider=self.name, why=why)
                ms = int((time.time() - t0) * 1000)
                self._note_quota(r)
                try:
                    hmeta = self.read_headers(r) or {}
                except Exception:                            # noqa: BLE001
                    hmeta = {}
                if r.status_code == 429:
                    asked = _retry_after(r)
                    wait = 2.0 if asked is None else asked
                    if attempt + 1 < self.tries and wait <= 4:
                        attempt += 1
                        await asyncio.sleep(max(wait, 1.0) + random.random())
                        continue
                    # Not hammered. Everybody waits, and says why.
                    #
                    # THE PROVIDER'S OWN NUMBER when it sent one, floored at
                    # MIN_COOLDOWN so a header of 0 cannot become a hammer,
                    # and DEFAULT_COOLDOWN when it said nothing. This was
                    # `max(wait, 30.0)` on every path, so a provider asking
                    # for five seconds was given thirty -- twenty-five
                    # seconds of a free tier's budget spent waiting for
                    # permission that had already been granted.
                    self.cooldown_until = time.time() + (
                        DEFAULT_COOLDOWN if asked is None
                        else max(asked, MIN_COOLDOWN))
                    self.last_error = "429 rate limited"
                    self._record(feature, chain=chain, entity=entity,
                                 latency_ms=ms, ok=False, status="429",
                                 retries=attempt, rate_limited=True)
                    return Result(RATE_LIMITED, provider=self.name,
                                  status=429, meta=dict(hmeta),
                                  why="the provider rate-limited "
                                      "this key")
                if r.status_code >= 500 and attempt + 1 < self.tries:
                    attempt += 1
                    await asyncio.sleep(min(8.0, 2 ** attempt)
                                        + random.random() / 2)
                    continue
                break

        if r.status_code >= 400:
            text = self.scrub(r.text)[:200]
            self.last_error = f"{r.status_code} {text[:80]}"
            self._record(feature, chain=chain, entity=entity, latency_ms=ms,
                         ok=False, status=str(r.status_code), retries=attempt)
            # A plan refusal ("upgrade your api key level") is not an outage:
            # the key works and this call is simply not on its plan.
            plan_refusal = r.status_code in (401, 402, 403) and \
                "upgrade" in r.text.lower()
            state = UNSUPPORTED if (r.status_code in (402, 403)
                                    or plan_refusal) else FAILED
            return Result(state, provider=self.name, status=r.status_code,
                          meta=dict(hmeta),
                          why=f"{r.status_code}: {text}")
        try:
            body = r.json()
        except ValueError:
            self._record(feature, chain=chain, entity=entity, latency_ms=ms,
                         ok=False, status="not_json", retries=attempt)
            return Result(FAILED, provider=self.name, status=r.status_code,
                          meta=dict(hmeta),
                          why="the provider answered with something that is "
                              "not JSON")
        try:
            data = parse(body) if parse else body
        except Unsupported as e:
            self._record(feature, chain=chain, entity=entity, latency_ms=ms,
                         ok=False, status="unsupported", retries=attempt)
            return Result(UNSUPPORTED, provider=self.name,
                          status=r.status_code, meta=dict(hmeta),
                          why=self.scrub(str(e))[:200])
        except Refused as e:
            self._record(feature, chain=chain, entity=entity, latency_ms=ms,
                         ok=False, status="refused", retries=attempt)
            return Result(FAILED, provider=self.name, status=r.status_code,
                          meta=dict(hmeta),
                          why=self.scrub(str(e))[:200])
        self.last_error = None
        self._record(feature, chain=chain, entity=entity, latency_ms=ms,
                     ok=True, retries=attempt)
        if cache and data not in (None, [], {}):
            try:
                from data import cache as _cache
                ttl = cache[3] if len(cache) > 3 else None
                _cache.put(cache[0], self.name, cache[1], cache[2], data,
                           ttl=ttl)
            except Exception:                                # noqa: BLE001
                pass
        return Result(OK, data, provider=self.name, status=r.status_code,
                      meta={"headers_remaining": self.reported_remaining,
                            **hmeta})

    def read_headers(self, r: httpx.Response) -> dict:
        """Provider-specific response headers worth keeping, as meta.

        Overridden rather than special-cased here: Nansen returns a per-call
        credit cost and a request id, and the alternative to a hook was a
        `self.last_headers` dict, which two concurrent calls would have
        raced over and one of them would have read the other's cost.
        Whatever this returns is merged into `Result.meta` for THAT call.
        """
        return {}

    def _note_quota(self, r: httpx.Response) -> None:
        for h in ("ratelimit-org-day-remaining", "x-ratelimit-remaining-day"):
            v = r.headers.get(h)
            if v is not None:
                try:
                    self.reported_remaining = int(v)
                except ValueError:
                    pass
                return


class Unsupported(Exception):
    """The provider answered, and the answer is "not on your plan/chain"."""


class Refused(Exception):
    """The provider answered with an application-level error."""


#: How long to wait after a 429 that carried no Retry-After. The provider
#: told us nothing, so the only safe assumption is a long one.
DEFAULT_COOLDOWN = 30.0
#: And the shortest we will honour even when the provider asks for less --
#: a header saying 0 is an invitation to hammer.
MIN_COOLDOWN = 5.0


def _retry_after(r: httpx.Response) -> float | None:
    """What the provider asked us to wait, or None if it did not say.

    None and 2.0 were the same value before, which lost the difference
    between "wait two seconds" and "no idea" -- and the caller then floored
    everything at thirty, so a provider asking for five got thirty. On a
    free tier that is twenty-five seconds of budget thrown away per
    refusal, and the provider is the authority on its own limit.
    """
    for h in ("retry-after", "ratelimit-reset"):
        v = r.headers.get(h)
        if v:
            try:
                return min(60.0, float(v))
            except ValueError:
                continue
    return None
