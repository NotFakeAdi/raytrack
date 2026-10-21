"""Helius client. Throttling, retries and call accounting in one place.

Ported from the Node scanner. Async httpx to match the rest of RayTrack, and a
class rather than module functions because a scan needs to count its own calls —
`h.calls` after a run is how you find out a token cost 300 credits before the
monthly quota tells you.

The throttle is per instance and the rate limiter is shared with nothing, so two
concurrent scans would double the request rate. Scans are serialised upstream
for exactly that reason.
"""
import asyncio
import time

import httpx

import usage
from audit import helius_quota as HQ

RPC_HOST = "https://mainnet.helius-rpc.com"
API_HOST = "https://api.helius.xyz"


class HeliusError(RuntimeError):
    pass


class HeliusQuotaExhausted(HeliusError, HQ.QuotaExhausted):
    """The key's allowance is used up ("max usage reached"): skipped
    without a request, or refused and NOT retried. A HeliusError, so every
    caller that already handles one handles this; its text starts with
    `helius_quota.REASON`, so the why it records says so."""


def _body(res) -> str:
    try:
        return res.text or ""
    except Exception:                                        # noqa: BLE001
        return ""


async def quota_probe(client, api_key: str, key: str | None = None) -> None:
    """ONE cheap call -- `getSlot`, a credit -- for a key whose quota
    cooldown has run out (`helius_quota.admit` answered PROBE). Returns when
    the key answered (and clears it, which sends the recovery notice);
    raises HeliusQuotaExhausted when it is still used up (a new cooldown) or
    the probe proved nothing (asked again in PROBE_RETRY_S). Every raw
    caller -- this client, the webhook sync, `enrich` -- probes the same
    way, so the probe is never a 100-credit parse."""
    key = key or HQ.label_for(api_key)
    try:
        res = await client.post(f"{RPC_HOST}/?api-key={api_key}", json={
            "jsonrpc": "2.0", "id": "quota-probe", "method": "getSlot",
            "params": []}, timeout=20)
    except Exception as e:                                   # noqa: BLE001
        HQ.release_probe(key, type(e).__name__)
        raise HeliusQuotaExhausted(key, "the probe did not answer") from None
    try:
        data = res.json()
    except Exception:                                        # noqa: BLE001
        data = None
    err = data.get("error") if isinstance(data, dict) else None
    text = _body(res)
    if (res.status_code >= 400 or err) and HQ.is_quota_body(text):
        HQ.trip(key, text)
        raise HeliusQuotaExhausted(key, HQ.state(key).get("why"))
    if res.status_code < 400 and not err:
        HQ.clear(key)
        return
    HQ.release_probe(key, str(res.status_code))
    raise HeliusQuotaExhausted(key, f"the probe was refused ({res.status_code})")


class Helius:
    def __init__(self, api_key: str, *, rps: float = 8.0, timeout: float = 30.0,
                 meter: str = "helius"):
        if not api_key:
            # Only the POOL set: start on its first key.
            api_key = next(iter(HQ.pool_values()), "")
        if not api_key:
            raise HeliusError("HELIUS_API_KEY is not set")
        self.api_key = api_key
        # WHICH KEY'S BOOK THIS CLIENT SPENDS FROM. History reads can run on
        # their own key (HELIUS_BACKFILL_API_KEY), and counting those credits
        # into the main key's month made its "remaining" figure wrong for the
        # one key whose budget keeps alerts arriving.
        self.meter = meter
        # WHICH KEY'S QUOTA STATE gates this client (`helius_quota`): the
        # backfill key is judged apart from the alert key when it is set.
        self.quota_key = HQ.label_for(api_key)
        self.rpc_url = f"{RPC_HOST}/?api-key={api_key}"
        # THE KEY RING (owner, 2026-10-20: "one stops the other one takes
        # over"): this client's own key, then HELIUS_API_KEYS in order, then
        # the other named key (`helius_quota.ring`). A key used up is
        # skipped without a request; a call refused "max usage reached" is
        # asked again, whole, on the next key. One key = the old behaviour.
        self._ring = HQ.ring(api_key) or [(self.quota_key, api_key)]
        self._ri = 0
        self._own_meter = meter
        self.min_interval = 1.0 / rps
        self.timeout = timeout
        self.calls = 0
        self._next = 0.0
        self._lock = asyncio.Lock()
        self._client: httpx.AsyncClient | None = None

    def _use(self, i: int) -> None:
        """Spend ring key `i` from the next request on."""
        label, key = self._ring[i]
        self._ri = i
        self.api_key = key
        self.quota_key = label
        self.rpc_url = f"{RPC_HOST}/?api-key={key}"
        # Its own book: a pool key's credits are not the alert key's month.
        self.meter = (self._own_meter if i == 0
                      else {HQ.ALERT: "helius", HQ.BACKFILL: "helius_backfill"}
                      .get(label, "helius_pool"))

    def _next_key(self) -> bool:
        """Move to the next ring key that is not used up. False when none is
        left -- the caller then raises as it always did."""
        for j in range(self._ri + 1, len(self._ring)):
            if not HQ.blocked(self._ring[j][0]):
                self._use(j)
                return True
        return False

    async def __aenter__(self):
        # Connection retries and a short connect timeout, matching the app's
        # shared client. A bare AsyncClient retries nothing, so the first call
        # after an idle spell can die on a socket the far end already closed --
        # which shows up as "works the second time" and, inside a background
        # task, as a message that never finishes.
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout, connect=8.0),
            transport=httpx.AsyncHTTPTransport(retries=2))
        return self

    async def __aexit__(self, *_):
        if self._client:
            await self._client.aclose()
            self._client = None

    async def _throttle(self):
        # Reserve a slot under the lock, then sleep outside it, so eight
        # coroutines line up one interval apart instead of all waking together.
        async with self._lock:
            now = time.monotonic()
            at = max(now, self._next)
            self._next = at + self.min_interval
        wait = at - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)

    def _meter(self, ok: bool, ms: int, status=None, method: str = "post",
               retries: int = 0) -> None:
        """Helius is the one provider here that bills per call, so its rows are
        the ones an estimated cost can eventually be attached to."""
        try:
            from data import usage as _usage
            _usage.record(self.meter, method, chain="solana", ok=ok,
                          latency_ms=ms, status=status, retries=retries,
                          rate_limited=str(status) == "429")
        except Exception:
            pass

    async def _quota_gate(self) -> None:
        """Before a call's FIRST try: skip it outright while this key's
        allowance is used up (no request, no retry -- 2,748 refused calls in
        forty minutes was the loop this stops), or, when the cooldown has run
        out, spend the ONE cheap probe first."""
        while True:
            gate = HQ.admit(self.quota_key)
            if gate == HQ.SKIP:
                # Used up: the next key in the ring, without a request.
                if self._next_key():
                    continue
                raise HeliusQuotaExhausted(self.quota_key)
            if gate != HQ.PROBE:
                return
            if self._client is None:
                HQ.release_probe(self.quota_key, "no client")
                raise HeliusError("Helius used outside its context manager")
            await self._throttle()
            self.calls += 1
            t0 = time.time()
            try:
                await quota_probe(self._client, self.api_key, self.quota_key)
            except HeliusQuotaExhausted:
                self._meter(False, int((time.time() - t0) * 1000),
                            status="quota", method="getSlot")
                if self._next_key():
                    continue
                raise
            self._meter(True, int((time.time() - t0) * 1000), method="getSlot")
            break
        if self.meter == "helius":
            try:
                usage.record("getSlot")
            except Exception:
                pass

    def _quota_refused(self, res) -> bool:
        """A refusal whose body says the allowance is used up: trips the
        key's state (one notice per flip) so every later caller skips."""
        return HQ.observe(self.quota_key, _body(res), status=res.status_code)

    async def _post(self, url: str, body: dict, attempt: int = 0) -> dict:
        if not attempt:
            before = self.api_key
            await self._quota_gate()
            # The gate may have moved to the next ring key: the URL must
            # carry THAT key, or the old key's refusal is read as the new
            # key's and every key in the ring is tripped in turn.
            if self.api_key != before:
                url = url.replace(before, self.api_key)
        await self._throttle()
        self.calls += 1
        if not attempt and self.meter == "helius":
            # Only the first try: a retry is the same work, and counting it
            # twice would make a bad network look like heavy usage. And only
            # the MAIN key's calls: this monthly book is set against
            # HELIUS_MONTHLY_CREDITS, which is that key's plan.
            try:
                usage.record(body.get("method") or "parseTransactions")
            except Exception:
                pass
        client = self._client
        if client is None:
            raise HeliusError("Helius used outside its context manager")

        # Metered on the OUTCOME, not on entry, so a call that is retried four
        # times is one row with retries=4 rather than five rows that make a bad
        # minute look like heavy usage. That is the same rule the in-process
        # counter above already follows.
        _m = (body.get("method") or "parseTransactions")
        _t0 = time.time()
        try:
            res = await client.post(url, json=body)
        except httpx.HTTPError as e:
            if attempt >= 4:
                self._meter(False, int((time.time() - _t0) * 1000),
                            status=type(e).__name__, method=_m, retries=attempt)
                raise
            await asyncio.sleep(2**attempt)
            return await self._post(url, body, attempt + 1)

        if res.status_code == 429 or res.status_code >= 500:
            # "max usage reached" is the ACCOUNT, not a burst: retrying it
            # five times with backoff is the waste, so it is not retried.
            if res.status_code == 429 and self._quota_refused(res):
                self._meter(False, int((time.time() - _t0) * 1000),
                            status="429", method=_m, retries=attempt)
                old = self.api_key
                if self._next_key():
                    # The SAME request on the next key, from its gate.
                    return await self._post(url.replace(old, self.api_key), body)
                raise HeliusQuotaExhausted(
                    self.quota_key, HQ.state(self.quota_key).get("why"))
            if attempt >= 5:
                self._meter(False, int((time.time() - _t0) * 1000),
                            status=str(res.status_code), method=_m,
                            retries=attempt)
                raise HeliusError(f"Helius {res.status_code} after retries")
            await asyncio.sleep(min(2**attempt, 16))
            return await self._post(url, body, attempt + 1)
        if res.status_code >= 400:
            self._meter(False, int((time.time() - _t0) * 1000),
                        status=str(res.status_code), method=_m, retries=attempt)
            if self._quota_refused(res):
                old = self.api_key
                if self._next_key():
                    return await self._post(url.replace(old, self.api_key), body)
                raise HeliusQuotaExhausted(
                    self.quota_key, HQ.state(self.quota_key).get("why"))
            raise HeliusError(f"Helius {res.status_code}: {res.text[:200]}")
        self._meter(True, int((time.time() - _t0) * 1000), method=_m,
                    retries=attempt)
        return res.json()

    async def rpc(self, method: str, params):
        data = await self._post(self.rpc_url, {
            "jsonrpc": "2.0", "id": "1", "method": method, "params": params,
        })
        if data.get("error"):
            err = data["error"]
            msg = (err.get("message") if isinstance(err, dict) else None) or err
            # The same words can come back as a JSON-RPC error on a 200.
            if HQ.observe(self.quota_key, str(msg)):
                if self._next_key():
                    return await self.rpc(method, params)
                raise HeliusQuotaExhausted(
                    self.quota_key, HQ.state(self.quota_key).get("why"))
            raise HeliusError(f"{method}: {msg}")
        return data.get("result")

    async def get_account_info(self, address: str):
        res = await self.rpc("getAccountInfo", [address, {"encoding": "jsonParsed"}])
        return (res or {}).get("value")

    async def get_multiple_accounts(self, addresses: list[str]) -> dict:
        """Batch of up to 100. Always prefer this over looping getAccountInfo."""
        out: dict[str, dict | None] = {}
        for i in range(0, len(addresses), 100):
            chunk = addresses[i:i + 100]
            res = await self.rpc("getMultipleAccounts", [chunk, {"encoding": "jsonParsed"}])
            for addr, val in zip(chunk, (res or {}).get("value") or []):
                out[addr] = val
        return out

    async def get_signatures(self, address: str, *, limit: int = 1000,
                             before: str | None = None,
                             commitment: str | None = None,
                             min_slot: int | None = None):
        opts: dict = {"limit": limit}
        if before:
            opts["before"] = before
        if commitment:
            opts["commitment"] = commitment
        if min_slot:
            opts["minContextSlot"] = int(min_slot)
        return await self.rpc("getSignaturesForAddress", [address, opts]) or []

    async def token_account(self, owner: str, mint: str, *,
                            commitment: str | None = None,
                            min_slot: int | None = None) -> str | None:
        """The account holding one wallet's balance of one mint.

        Its signature history is that wallet's history WITH that token, and
        nothing else -- which is the only reliable way to tell a first buy from
        the tenth. Position value cannot: a wallet whose portfolio failed to
        price looks empty, and empty looks new.

        `commitment`/`min_slot`: the first-buy check reads at `confirmed`, no
        older than the buy's slot -- at the default `finalized` the account a
        first buy just created is not there yet (2026-10-21 watchlist audit).
        """
        cfg: dict = {"encoding": "jsonParsed"}
        if commitment:
            cfg["commitment"] = commitment
        if min_slot:
            cfg["minContextSlot"] = int(min_slot)
        res = await self.rpc("getTokenAccountsByOwner",
                             [owner, {"mint": mint}, cfg])
        vals = (res or {}).get("value") or []
        return vals[0].get("pubkey") if vals else None

    async def get_balance(self, owner: str) -> int | None:
        """Lamports held, from the chain itself.

        The cheapest possible read, and the one that still answers when the
        indexer does not: DAS has to have indexed a wallet before it will
        price it, and a wallet minutes old has not been. One credit.
        """
        try:
            res = await self.rpc("getBalance", [owner])
        except Exception:
            return None
        v = (res or {}).get("value")
        return int(v) if isinstance(v, (int, float)) else None

    async def get_supply(self, mint: str) -> dict:
        return (await self.rpc("getTokenSupply", [mint]) or {}).get("value") or {}

    async def largest_accounts(self, mint: str) -> list[dict]:
        """The twenty biggest token accounts, ordered by balance, in one call.

        Paging every account gives a true top-50 but costs a call per thousand
        holders, and -- the part that actually bit -- the pages are not sorted,
        so stopping early gives the top of a SAMPLE. This is capped at twenty
        and counts accounts rather than owners, but it is correct at any token
        size, which is what a quote needs.
        """
        res = await self.rpc("getTokenLargestAccounts", [mint])
        return (res or {}).get("value") or []

    async def get_token_accounts(self, mint: str, *, page: int = 1, limit: int = 1000) -> dict:
        """Every token account for a mint, paginated.

        The only realistic route to a true top-50: getTokenLargestAccounts caps
        at 20 and counts token accounts rather than owners.
        """
        return await self.rpc("getTokenAccounts", {
            "mint": mint, "page": page, "limit": limit,
            "options": {"showZeroBalance": False},
        }) or {}

    async def get_asset(self, mint: str):
        return await self.rpc("getAsset", {"id": mint})

    async def search_fungible(self, owner: str):
        """Every fungible position a wallet holds, already priced, plus SOL.

        One call per wallet, and the whole basis for the size tiers.
        """
        return await self.rpc("searchAssets", {
            "ownerAddress": owner, "tokenType": "fungible", "limit": 1000, "page": 1,
            "displayOptions": {"showNativeBalance": True, "showZeroBalance": False},
        })

    async def parse_transactions(self, signatures: list[str]) -> list[dict]:
        url = f"{API_HOST}/v0/transactions?api-key={self.api_key}"
        out: list[dict] = []
        for i in range(0, len(signatures), 100):
            res = await self._post(url, {"transactions": signatures[i:i + 100]})
            if isinstance(res, list):
                out.extend(res)
        return out
