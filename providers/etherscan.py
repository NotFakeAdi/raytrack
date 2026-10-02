"""The Etherscan family, through API V2 -- one key, one host, a `chainid`.

Measured 2026-09-18 with the key supplied as BSCSCAN_API_KEY:

* `api.bscscan.com/api` (V1) answers "You are using a deprecated V1
  endpoint, switch to Etherscan API V2". So there is no separate BscScan,
  BaseScan or Etherscan client to build: V2 is one client, and the old env
  name is read as a fallback so an existing deployment keeps working.
* On the FREE plan V2 serves Ethereum (1) and Robinhood Chain (4663). Base
  (8453) and BNB (56) answer "Free API access is not supported for this
  chain". That refusal is UNSUPPORTED, remembered for a day, and printed --
  not retried, and not reported as "no transactions".
* `getcontractcreation` works on Ethereum: the actual contract creator and
  the creating transaction, which is the evidence the deployment pipeline
  otherwise reconstructs from the token's oldest log.
"""
from __future__ import annotations

from .core import OK, PARTIAL, Provider, Refused, Result, Unsupported

PROVIDER = Provider("etherscan", ("ETHERSCAN_API_KEY", "BSCSCAN_API_KEY"),
                    rps=4.0, concurrency=2, day_budget=90_000, tries=3)

URL = "https://api.etherscan.io/v2/api"
CHAIN_IDS = {"ethereum": 1, "base": 8453, "bnb": 56, "robinhood": 4663}
PAGE = 1000


def supports(chain: str) -> bool:
    return chain in CHAIN_IDS and not PROVIDER.is_unsupported(chain)


def _parse(chain: str):
    def parse(b):
        if not isinstance(b, dict):
            raise Refused("not an Etherscan response")
        status, msg = str(b.get("status")), str(b.get("message") or "")
        res = b.get("result")
        if status == "1":
            return res
        text = res if isinstance(res, str) else msg
        if "No transactions found" in msg or "No records found" in msg \
                or res == []:
            return []
        if "not supported" in (text or "") or "upgrade" in (text or "").lower():
            PROVIDER.mark_unsupported(chain)
            raise Unsupported(f"Etherscan V2 free plan does not serve {chain}")
        raise Refused(f"Etherscan: {msg} {text}"[:160])
    return parse


async def account(chain: str, action: str, wallet: str, *,
                  startblock: int = 0, endblock: int | None = None,
                  page: int = 1, offset: int = PAGE,
                  priority: int = 5) -> Result:
    """txlist / tokentx / txlistinternal for one wallet, newest first."""
    cid = CHAIN_IDS.get(chain)
    if cid is None or PROVIDER.is_unsupported(chain):
        return Result("unsupported", provider="etherscan",
                      why=f"Etherscan V2 does not serve {chain} on this plan")
    params = {"chainid": str(cid), "module": "account", "action": action,
              "address": wallet, "startblock": str(startblock),
              "endblock": str(endblock if endblock is not None else 99999999),
              "page": str(page),
              "offset": str(offset), "sort": "desc",
              "apikey": PROVIDER.key() or ""}
    return await PROVIDER.request("GET", URL, params=params,
                                  feature="history", chain=chain,
                                  entity=wallet, priority=priority,
                                  parse=_parse(chain))


async def contract_creation(chain: str, addresses: list) -> Result:
    """{contract: {creator, tx_hash, block, ts}} for up to five contracts.

    ONE CALL, FIVE ANSWERS, AND FIVE CACHE ENTRIES. The endpoint takes five
    contracts per request and this already passed five -- but it cached the
    reply under the JOINED, SORTED address list, so the entry was only ever
    reusable by a caller asking for exactly that same set. Nothing asks
    twice for the same five. The batch capability was therefore real and
    completely unreachable: the one caller passes a single token, and the
    same token asked for again a minute later paid for another call.

    Every contract is cached under its OWN address now. A batch of five
    fills five entries that a later single lookup hits, a batch whose
    members are all known makes no call at all, and a batch of three known
    and two unknown asks only for the two. A creator never changes, which
    is what makes keeping the answer safe.
    """
    cid = CHAIN_IDS.get(chain)
    if cid is None or PROVIDER.is_unsupported(chain):
        return Result("unsupported", provider="etherscan",
                      why=f"Etherscan V2 does not serve {chain} on this plan")

    # Deduplicated, because five slots asking the same thing twice is four
    # answers, and lower-cased, because that is how the parse keys them.
    want: list = []
    for a in addresses:
        k = (a or "").lower()
        if k and k not in want:
            want.append(k)
    want = want[:5]
    if not want:
        return Result(OK, {}, provider="etherscan", cached=True)

    from data import cache as _cache
    have: dict = {}
    miss: list = []
    for a in want:
        try:
            hit = _cache.get(chain, "etherscan", "deployer", a)
        except Exception:                                    # noqa: BLE001
            hit = None
        if hit is None:
            miss.append(a)
        else:
            have[a] = hit
            # Counted like any other hit, so the usage panel keeps showing
            # what the cache saved rather than silently under-reporting it.
            PROVIDER._record("deployer", chain=chain, entity=a, cache_hit=True)
    if not miss:
        return Result(OK, have, provider="etherscan", cached=True)

    params = {"chainid": str(cid), "module": "contract",
              "action": "getcontractcreation",
              "contractaddresses": ",".join(miss),
              "apikey": PROVIDER.key() or ""}

    def parse(b):
        rows = _parse(chain)(b) or []
        return {(r.get("contractAddress") or "").lower(): {
            "creator": (r.get("contractCreator") or "").lower() or None,
            "tx_hash": r.get("txHash"),
            "block": int(r["blockNumber"]) if r.get("blockNumber") else None,
            "ts": int(r["timestamp"]) if r.get("timestamp") else None}
            for r in rows if isinstance(r, dict)}

    r = await PROVIDER.request(
        "GET", URL, params=params, feature="deployer", chain=chain,
        entity=",".join(miss), parse=parse)
    if not r.ok:
        # What the cache already knew is still true. Throwing it away with
        # the refusal would report "could not read" about contracts this
        # function is holding the answer for -- and PARTIAL is the word for
        # exactly that, rather than OK over an incomplete set.
        if have:
            return Result(PARTIAL, have, provider="etherscan",
                          why=r.why or f"{len(miss)} of {len(want)} unread",
                          status=r.status)
        return r
    fresh = r.data or {}
    for a, row in fresh.items():
        try:
            _cache.put(chain, "etherscan", "deployer", a, row)
        except Exception:                                    # noqa: BLE001
            pass
    out = {**have, **fresh}
    # A contract the endpoint had no record of is NOT cached as absent: the
    # absence may be the indexer lagging a launch by a minute, and a day of
    # remembering "no creator" would outlive the reason for it.
    unread = [a for a in want if a not in out]
    if unread:
        return Result(PARTIAL, out, provider="etherscan",
                      why=f"Etherscan returned no creation record for "
                          f"{len(unread)} of {len(want)}")
    return Result(OK, out, provider="etherscan")


def as_moves(chain: str, wallet: str, txlist: list, tokentx: list,
             internal: list) -> list[dict]:
    """The three Etherscan lists -> the generic moves `evm_pairing.pair` reads."""
    me = wallet.lower()
    out = []
    for x in tokentx or []:
        frm, to = (x.get("from") or "").lower(), (x.get("to") or "").lower()
        if me not in (frm, to):
            continue
        try:
            qty = int(x.get("value") or 0) / 10 ** int(x.get("tokenDecimal") or 0)
        except (TypeError, ValueError):
            continue
        out.append({"hash": (x.get("hash") or "").lower(),
                    "ts": int(x.get("timeStamp") or 0),
                    "block": int(x.get("blockNumber") or 0) or None,
                    "token": (x.get("contractAddress") or "").lower() or None,
                    "symbol": x.get("tokenSymbol"), "qty": qty,
                    "direction": "in" if to == me else "out",
                    "counterparty": frm if to == me else to, "native": False})
    for rows, kind in ((txlist, "external"), (internal, "internal")):
        for x in rows or []:
            if str(x.get("isError") or "0") == "1":
                continue
            frm, to = (x.get("from") or "").lower(), (x.get("to") or "").lower()
            try:
                qty = int(x.get("value") or 0) / 1e18
            except (TypeError, ValueError):
                continue
            if qty <= 0 or me not in (frm, to):
                continue
            out.append({"hash": (x.get("hash") or "").lower(),
                        "ts": int(x.get("timeStamp") or 0),
                        "block": int(x.get("blockNumber") or 0) or None,
                        "token": None, "symbol": None, "qty": qty,
                        "direction": "in" if to == me else "out",
                        "counterparty": frm if to == me else to,
                        "native": True})
    return out
