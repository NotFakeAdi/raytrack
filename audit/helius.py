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

RPC_HOST = "https://mainnet.helius-rpc.com"
API_HOST = "https://api.helius.xyz"


class HeliusError(RuntimeError):
    pass


class Helius:
    def __init__(self, api_key: str, *, rps: float = 8.0, timeout: float = 30.0,
                 meter: str = "helius"):
        if not api_key:
            raise HeliusError("HELIUS_API_KEY is not set")
        self.api_key = api_key
        # WHICH KEY'S BOOK THIS CLIENT SPENDS FROM. History reads can run on
        # their own key (HELIUS_BACKFILL_API_KEY), and counting those credits
        # into the main key's month made its "remaining" figure wrong for the
        # one key whose budget keeps alerts arriving.
        self.meter = meter
        self.rpc_url = f"{RPC_HOST}/?api-key={api_key}"
        self.min_interval = 1.0 / rps
        self.timeout = timeout
        self.calls = 0
        self._next = 0.0
        self._lock = asyncio.Lock()
        self._client: httpx.AsyncClient | None = None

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

    async def _post(self, url: str, body: dict, attempt: int = 0) -> dict:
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
            raise HeliusError(f"{method}: {err.get('message') or err}")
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

    async def get_signatures(self, address: str, *, limit: int = 1000, before: str | None = None):
        opts: dict = {"limit": limit}
        if before:
            opts["before"] = before
        return await self.rpc("getSignaturesForAddress", [address, opts]) or []

    async def token_account(self, owner: str, mint: str) -> str | None:
        """The account holding one wallet's balance of one mint.

        Its signature history is that wallet's history WITH that token, and
        nothing else -- which is the only reliable way to tell a first buy from
        the tenth. Position value cannot: a wallet whose portfolio failed to
        price looks empty, and empty looks new.
        """
        res = await self.rpc("getTokenAccountsByOwner",
                             [owner, {"mint": mint}, {"encoding": "jsonParsed"}])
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
