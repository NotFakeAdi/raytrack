"""CoinGecko: the FALLBACK for a native coin's historical price. Nothing else.

It is not a market-data source here. DexScreener, Jupiter and GeckoTerminal
already describe tokens, and a fourth index answering the same question would
be a fourth chance to disagree. The one real gap it fills is the past: what
SOL, ETH or BNB cost in a given hour, when Alchemy's price history does not
answer.

Measured 2026-09-18 on the demo key: `market_chart/range` returns hourly
points for ranges up to 90 days, and refuses anything older than 365 days
("Public API users are limited to querying historical data within the past
365 days"). A trade older than that stays UNPRICED unless Alchemy has it.
Demo keys use api.coingecko.com with `x-cg-demo-api-key`; a Pro key is
recognised by COINGECKO_PRO=1 and goes to pro-api.coingecko.com.

The SAME keys (COINGECKO_API_KEY, then COINGECKO_API_KEYS) also answer
GeckoTerminal's 429s through CoinGecko's `/onchain` copy of that index --
`audit/gecko.py`, which keeps its own per-key cooldowns (audit/ does not
import this package). Both spend one plan's allowance.
"""
from __future__ import annotations

import os

from .core import Provider, Result, Unsupported

PROVIDER = Provider("coingecko", ("COINGECKO_API_KEY",), rps=0.4,
                    concurrency=1, tries=2)

COINS = {"SOL": "solana", "ETH": "ethereum", "BNB": "binancecoin"}
MAX_AGE_DAYS = 365


def _base() -> tuple[str, dict]:
    key = PROVIDER.key() or ""
    if os.environ.get("COINGECKO_PRO") == "1":
        return ("https://pro-api.coingecko.com/api/v3",
                {"x-cg-pro-api-key": key, "accept": "application/json"})
    return ("https://api.coingecko.com/api/v3",
            {"x-cg-demo-api-key": key, "accept": "application/json"})


async def price_history(symbol: str, start: int, end: int) -> Result:
    coin = COINS.get(symbol)
    if not coin:
        return Result("unsupported", provider="coingecko",
                      why=f"no CoinGecko id for {symbol}")
    base, headers = _base()

    def parse(b):
        if isinstance(b, dict) and b.get("error"):
            raise Unsupported(str((b["error"].get("status") or {})
                                  .get("error_message") or b["error"])[:160])
        return sorted((int(p[0] // 1000), float(p[1]))
                      for p in (b.get("prices") or []) if len(p) == 2)

    return await PROVIDER.request(
        "GET", f"{base}/coins/{coin}/market_chart/range",
        params={"vs_currency": "usd", "from": str(int(start)),
                "to": str(int(end))},
        headers=headers, feature="price_history", entity=symbol, parse=parse)
