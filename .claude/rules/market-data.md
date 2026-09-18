---
paths:
  - "audit/market.py"
  - "audit/store.py"
  - "audit/prices.py"
  - "audit/quote.py"
  - "enrich.py"
  - "holders.py"
  - "services/token_check.py"
---

# Market data and caches

Which index answers a price, and why batching is a trap.

**Reading only the first index.** `market_for` is the full chain
(DexScreener → Jupiter → GeckoTerminal). `get_market` is DexScreener alone.
DexScreener rate-limits by IP and this bot is one IP — measured at 48 refusals
in 49 calls. Anything user-visible must use `market_for`.

**Cache aliasing.** `store.get_wallet` returns a copy and `put_wallet` refuses
to overwrite a good price with a failed one. Both exist because concurrent
tasks blanked each other's readings.

**DexScreener's multi-address endpoint is not a batch read.** It accepts
comma-separated addresses and looks like the obvious fix for the rate limit.
It is not: the response is capped at **30 pairs total across all addresses**,
so each token comes back with an arbitrary subset of its pools. Measured
2026-09-07:

| Query | BONK pairs | BONK deepest pool |
|---|---|---|
| BONK alone | 30 | **$330,173** |
| BONK + SOL | 19 | $154,553 |
| BONK + SOL + USDC | 19 | $154,553, and USDC came back with *nothing* |

`_fetch_market` picks the deepest pool, so batching silently halves the market
cap, picks the wrong `pairAddress`, and returns a `pools` list that a watch
would then register with Helius — the "bought on a pool the bot wasn't
watching" bug, reintroduced from the data source rather than the code. It also
drops whole tokens once the pair budget is spent. Do not use it. This was
written, tested green against a stub, and only caught by comparing a batch read
against a single read on live data.

GeckoTerminal's `/networks/{net}/tokens/multi/{addrs}` **is** a real batch —
one entry per token, up to 30, no pair budget, and it agreed with DexScreener
on BONK to within 0.05%. That is the one to reach for, bearing in mind it is a
different index from the one the cards read first.
