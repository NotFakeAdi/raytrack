"""Alchemy: priced holdings across networks, and a native coin's price history.

Measured 2026-09-18 with the configured key:

* The Portfolio Data API (`/data/v1/{key}/assets/tokens/by-address`) answers
  for `eth-mainnet`, `base-mainnet`, `bnb-mainnet` AND `solana-mainnet` in one
  request, with prices -- whatever networks the app has enabled for RPC.
* The Prices API (`/prices/v1/{key}/tokens/historical`) returns hourly SOL/ETH
  prices, 200 days back and beyond. That is the missing half of a Solana
  backfill: Helius tells us 4.1 SOL was paid, and this says what 4.1 SOL was
  worth that hour.
* Plain RPC is enabled for `eth-mainnet` only on this app. Base, BNB, Solana
  and Robinhood answer 403 "not enabled for this app" until somebody ticks
  them in the Alchemy dashboard, so `transfers` treats that 403 as
  UNSUPPORTED for the day rather than as a failure worth retrying.
"""
from __future__ import annotations

import time
from datetime import datetime

from .core import OK, PARTIAL, Provider, Result, Unsupported

PROVIDER = Provider("alchemy", ("ALCHEMY_API_KEY",), rps=5.0, concurrency=2,
                    tries=3)

NETWORKS = {"ethereum": "eth-mainnet", "base": "base-mainnet",
            "bnb": "bnb-mainnet", "solana": "solana-mainnet",
            "robinhood": "robinhood-mainnet"}
SYMBOLS = {"solana": "SOL", "ethereum": "ETH", "base": "ETH",
           "robinhood": "ETH", "bnb": "BNB"}


def _data(path: str) -> str:
    return f"https://api.g.alchemy.com/{path.format(key=PROVIDER.key())}"


# At most this many pages for one wallet's holdings. Alchemy serves 100
# tokens a page, so 2,000 tokens is the ceiling, and a wallet past it is
# reported as a floor exactly as before. Bounded because an unbounded
# follow-the-cursor loop on a provider that charges per call is how a
# dusted wallet with 40,000 airdrops spends a day's quota on one job.
HOLDINGS_MAX_PAGES = 20


async def holdings(chain: str, wallet: str, *, priority: int = 5) -> Result:
    """Every token the wallet holds on one network, with Alchemy's price.

    IT FOLLOWS ITS OWN CURSOR NOW. This read one page, saw `pageKey` in the
    reply, and reported `more: True` -- which the backfill stores as
    `complete: False`, and `complete` is the flag that lets the ledger
    reconcile: the "sold or sent in history RayTrack has not read" rows are
    only emitted for a COMPLETE balance read. So a wallet with 101 tokens
    had its reconciliation switched off permanently by a cursor nobody
    followed, while the page said "its largest holdings" and looked
    deliberate.

    `more` is still true past `HOLDINGS_MAX_PAGES`, so the floor is still a
    floor when there really is more than this will read.
    """
    net = NETWORKS.get(chain)
    if not net:
        return Result("unsupported", provider="alchemy",
                      why=f"Alchemy has no network for {chain}")

    def parse(b):
        d = (b or {}).get("data") or {}
        rows = []
        for x in d.get("tokens") or []:
            if x.get("error"):
                continue
            meta = x.get("tokenMetadata") or {}
            try:
                raw = int(x.get("tokenBalance") or "0", 16) \
                    if str(x.get("tokenBalance") or "").startswith("0x") \
                    else int(x.get("tokenBalance") or 0)
            except ValueError:
                continue
            dec = meta.get("decimals")
            addr = x.get("tokenAddress")
            if dec is None and addr is None:
                dec = 9 if chain == "solana" else 18
            if dec is None or raw <= 0:
                continue
            qty = raw / (10 ** int(dec))
            price = None
            for p in x.get("tokenPrices") or []:
                if (p.get("currency") or "").lower() == "usd":
                    try:
                        price = float(p.get("value"))
                    except (TypeError, ValueError):
                        price = None
            rows.append({"token": addr, "native": addr is None,
                         "symbol": meta.get("symbol") or (
                             SYMBOLS.get(chain) if addr is None else None),
                         "qty": qty, "price_usd": price,
                         "usd": (qty * price) if price is not None else None})
        return {"rows": rows, "next": d.get("pageKey") or None}

    rows: list = []
    seen: set = set()
    page_key = None
    pages = 0
    last = None
    while pages < HOLDINGS_MAX_PAGES:
        body = {"addresses": [{"address": wallet, "networks": [net]}],
                "withMetadata": True, "withPrices": True,
                "includeNativeTokens": True}
        if page_key:
            body["pageKey"] = page_key
        last = await PROVIDER.request(
            "POST", _data("data/v1/{key}/assets/tokens/by-address"),
            json=body, feature="holdings", chain=chain, entity=wallet,
            priority=priority, parse=parse)
        if not last.ok:
            # A refusal on page four is not a reason to discard pages one
            # to three -- but it IS a reason not to call the result
            # complete, which `more` is what says.
            if rows:
                return Result(PARTIAL, {"rows": rows, "more": True},
                              provider="alchemy",
                              why=last.why or "a later page was refused",
                              status=last.status)
            return last
        pages += 1
        for x in (last.data or {}).get("rows") or []:
            # A cursor that repeats a token is a cursor that did not move.
            # Deduped on identity rather than trusted, because the same
            # token twice would double the wallet's worth.
            k = (x.get("token") or "", bool(x.get("native")))
            if k in seen:
                continue
            seen.add(k)
            rows.append(x)
        page_key = (last.data or {}).get("next")
        if not page_key:
            return Result(OK, {"rows": rows, "more": False},
                          provider="alchemy", cached=last.cached)
    return Result(OK, {"rows": rows, "more": True}, provider="alchemy",
                  cached=False)


async def price_history(symbol: str, start: int, end: int, *,
                        interval: str = "1h") -> Result:
    """[(ts, usd)] for a coin by symbol, oldest first."""
    def parse(b):
        out = []
        for p in (b or {}).get("data") or []:
            try:
                ts = int(datetime.fromisoformat(
                    p["timestamp"].replace("Z", "+00:00")).timestamp())
                out.append((ts, float(p["value"])))
            except (KeyError, TypeError, ValueError):
                continue
        return sorted(out)

    return await PROVIDER.request(
        "POST", _data("prices/v1/{key}/tokens/historical"),
        json={"symbol": symbol, "startTime": int(start), "endTime": int(end),
              "interval": interval},
        feature="price_history", entity=symbol, parse=parse)


async def transfers(chain: str, wallet: str, *, direction: str,
                    page_key: str | None = None,
                    from_block: int | None = None,
                    priority: int = 5) -> Result:
    """One page of `alchemy_getAssetTransfers` (newest first), EVM only.

    `direction` is "from" or "to" -- Alchemy filters one side per request.
    `page_key` continues OLDER from the page that returned it (`next`);
    `from_block` cuts the read at a block already read, so an incremental
    pass over a finished wallet asks only for what is new.
    """
    net = NETWORKS.get(chain)
    if not net or chain == "solana":
        return Result("unsupported", provider="alchemy",
                      why=f"asset transfers are an EVM call; not {chain}")
    if PROVIDER.is_unsupported(f"rpc:{net}"):
        return Result("unsupported", provider="alchemy",
                      why=f"{net} is not enabled for this Alchemy app")
    params = {"fromBlock": hex(max(0, int(from_block or 0))),
              "toBlock": "latest",
              "category": ["external", "internal", "erc20"],
              "withMetadata": True, "excludeZeroValue": True,
              "maxCount": "0x3e8", "order": "desc",
              f"{direction}Address": wallet}
    if page_key:
        params["pageKey"] = page_key

    def parse(b):
        err = (b or {}).get("error")
        if err:
            msg = str(err.get("message") or err)
            if "not enabled" in msg:
                PROVIDER.mark_unsupported(f"rpc:{net}")
                raise Unsupported(f"{net} is not enabled for this Alchemy app")
            raise Unsupported(msg[:160])
        res = (b or {}).get("result") or {}
        return {"items": res.get("transfers") or [],
                "next": res.get("pageKey")}

    r = await PROVIDER.request(
        "POST", f"https://{net}.g.alchemy.com/v2/{PROVIDER.key()}",
        json={"jsonrpc": "2.0", "id": 1, "method": "alchemy_getAssetTransfers",
              "params": [params]},
        feature="history", chain=chain, entity=wallet, priority=priority,
        parse=parse)
    if r.status == 403:
        PROVIDER.mark_unsupported(f"rpc:{net}")
    return r


def as_moves(chain: str, wallet: str, items: list) -> list[dict]:
    """Alchemy transfers -> the generic moves `evm_pairing.pair` reads."""
    me = wallet.lower()
    out = []
    for x in items or []:
        frm, to = (x.get("from") or "").lower(), (x.get("to") or "").lower()
        if me not in (frm, to):
            continue
        try:
            ts = int(datetime.fromisoformat(
                (x.get("metadata") or {}).get("blockTimestamp", "")
                .replace("Z", "+00:00")).timestamp())
        except ValueError:
            ts = 0
        raw = x.get("rawContract") or {}
        cat = x.get("category")
        out.append({
            "hash": (x.get("hash") or "").lower(), "ts": ts,
            "block": int(x.get("blockNum") or "0x0", 16) if x.get("blockNum")
            else None,
            "token": None if cat in ("external", "internal")
            else (raw.get("address") or "").lower() or None,
            "symbol": x.get("asset"),
            "qty": float(x.get("value") or 0),
            "direction": "in" if to == me else "out",
            "counterparty": frm if to == me else to,
            "native": cat in ("external", "internal"),
        })
    return out


def now() -> int:
    return int(time.time())
