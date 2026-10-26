---
paths:
  - "audit/market.py"
  - "audit/store.py"
  - "audit/prices.py"
  - "audit/gecko.py"
  - "audit/chart.py"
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

### GeckoTerminal through one door (owner, 2026-10-21)

**Every GeckoTerminal GET goes through `audit/gecko.get`** (geckoterminal
"Rate limited", 103 calls/h, and three CoinGecko keys). The public host is keyless and limited PER IP (~30/min, one IP for the
whole bot); CoinGecko serves the same index at `/api/v3/onchain` + the SAME
path and parameters, limited per KEY. A public 429 (or its running cooldown,
60s doubling to 5 min) retries on `COINGECKO_API_KEY`, then each of
`COINGECKO_API_KEYS`; a key's 429 cools THAT key (60s doubling to 1h, a 401
the full hour, but only a KEY 401 -- 10002/10010/10011; a 10005/10012 is
the request's own refusal, returned with no key cooled, `_key_refused`)
and moves on -- one strike per window, so a concurrent
burst is one refusal, not a doubling each; every key cooling asks the
public host again.
`COINGECKO_PRO=1` is the pro host and header. Only the three documented
paths route (`tokens/{a}/pools`, `tokens/multi/{a,b}` -- 30 on demo,
`pools/{p}/ohlcv/day|hour|minute` -- six months on demo); anything else keeps
the public answer. No key = today's behaviour exactly. Callers keep their
own status handling (a refusal is still None, never []); a row the fallback
answered says `source: "coingecko onchain"`, and `gecko.index_of` treats it
as GeckoTerminal's index (the misread re-ask, tracking's same-index basis).
`attempts=` counts every request, so a fallback call spends the candle
pass's `CALLS_PER_PASS`. /health `market_cooldown.geckoterminal`: counts
per key SLOT and env NAMES, never a key. No module but `audit/gecko.py`
(and `validate_chains.py`'s probe) may build an api.geckoterminal.com URL --
a test greps. LIMITATIONS: usage rows still file a fallback call under
`geckoterminal`; the watch sampler's `calls` is per chunk, not per request;
these key cooldowns are not shared with `providers/coingecko.py`'s; and the
demo plan's monthly credit cap (unmeasured here) is shared by both.
