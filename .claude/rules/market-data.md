---
paths:
  - "audit/market.py"
  - "audit/store.py"
  - "audit/prices.py"
  - "audit/quote.py"
  - "enrich.py"
  - "holders.py"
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

**`enrich.token`'s Jupiter half is a SEARCH.** Only the entry whose `id`
is the mint is read (it took `data[0]`, whatever token it was); the
DexScreener half keeps base-token pools only. **A failed SOL price read
never replaces a good one** (`enrich.sol_price`): it answers the last good
price while usable (`SOL_PRICE_USABLE` = `app.LEG_PRICE_MAX_AGE`), else
None -- unread, never 0.0 -- and is not re-asked for `SOL_RETRY_S` (the
failure is remembered apart, `_cache["__sol_fail__"]`; one read in flight).
Caching the failure as 0.0 stored every tracked leg for 15 minutes with no
cost basis, for good, and valued a watched SOL-paid buy at a known $0.

### A scan's entry price (`.189`)

Candles first (`audit/prices.entry_prices`: the deepest pool, then the
earliest). A buy the candles do not reach -- a launch-curve buy, before the
pool the index covers existed -- is priced from ITS OWN transaction:
`activity.net_events` reads the leg with `flows.read` (SOL + stables paid,
fee included), and `scan._price_entries` values the SOL at that hour from
`SOL_USDC_POOL`'s candles. `entryPriceBasis` says "candles" or "the buy".
A wallet whose first acquisition was not a trade is `entryHow` "airdrop"
(one tx to 3+ wallets) or "transfer" (with `entryFrom`), and has NO entry
price -- said as what it was, never "no entry priced".
