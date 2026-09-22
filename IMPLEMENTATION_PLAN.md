# RayTrack / Phooka — Implementation Plan

> **HISTORICAL.** The Phase 1-5 plan as written on 2026-09-08. Kept for the
> measurements and the reasoning; superseded as instructions by `CLAUDE.md`
> and `.claude/rules/*.md`.

Phase 1 output: what exists today, measured rather than assumed, and the map
for Phases 2–5.

Written 2026-09-08 against `2026.09.08.68`. Every number in the "measured"
tables came from a live call made while writing this, not from reading code.

**Nothing in Phases 2–5 has been built.** Phase 1 changed four things: nine
regression tests protecting the watch system, one honest correction to
CLAUDE.md, this document, and the `state.explorers` observability added in
`.68`. No production behaviour was altered.

---

## 0. The chain-scope question, answered first

The brief requires Solana, Ethereum, Base, BNB Chain and Robinhood Chain, and
makes Robinhood conditional on free infrastructure. Two of those five are not
currently supported, and the reasons differ. This was settled by probing, not
by reading the existing notes — the existing note about BNB turned out to be
half right for a reason it did not state.

### Measured capability, 2026-09-08

| Capability | Solana | Ethereum | Base | **BNB** | **Robinhood** |
|---|---|---|---|---|---|
| Price / mcap / pools | ✅ | ✅ | ✅ | ✅ Gecko+DS | ✅ Gecko+DS |
| Buy detection | ✅ webhook | ✅ `eth_getLogs` | ✅ `eth_getLogs` | ✅ verified | ✅ verified |
| Token metadata | ✅ | ✅ | ✅ | ✅ `eth_call` | ✅ `eth_call` |
| Native balance | ✅ | ✅ | ✅ | ✅ | ✅ |
| Wallet history → **Dormant** | ✅ | ✅ | ✅ | ❌ | ❌ |
| Wallet age → **Freshie** | ✅ | ✅ | ✅ | ❌ | ❌ |
| Priced portfolio → **Whale** | ✅ | ✅ | ✅ | ⚠️ native floor | ⚠️ native floor |
| Holder list → `/scan`, `/holders` | ✅ | ✅ | ✅ | ❌ | ❌ |

### What was actually probed

**BNB.** No keyless Blockscout exists — `bsc.`, `bnb.`, `binance.` and
`opbnb.blockscout.com` all 404. Routescan's Etherscan-shaped API answers on
its host but returns `{"status":"0","message":"chain not supported"}` for
chain 56 on every module (`txlist`, `tokentx`, `balance`,
`addresstokenbalance`, `tokeninfo`, `tokenholderlist`). BscScan needs a key.
Public RPC works well: `eth_getLogs`, `eth_call` and current-block
`eth_getTransactionCount` all answered.

The interesting near-miss: dormancy and age *could* be derived without an
explorer by binary-searching `eth_getTransactionCount` across block height —
a wallet's nonce only rises when it sends, so the block where it last changed
is the last outbound activity. This needs **archive** access. Free public
nodes refuse it: `bsc-rpc.publicnode.com` returns *"Archive requests require a
personal token"*, and `bsc-dataseed*` return *"missing trie node"*.
`bsc.drpc.org` did serve one archive nonce read, but the same host then
refused `eth_getBlockByNumber` at the same height, so it is not a dependable
free archive. **Treat the nonce walk as unavailable until an archive endpoint
is proven stable over a day, not one call.**

**Robinhood Chain.** It exists and is live: chain ID 4663 (`0x1237`), head
block ~57.4M, two working public RPCs. Both DexScreener (`chainId:
"robinhood"`) and GeckoTerminal (network `robinhood`) index it — Uniswap v4
pairs, real liquidity. There *is* a Blockscout instance,
`robinhoodchain.blockscout.com`, and its `/api/v2/tokens/{ca}` returns exactly
the shape `audit/evm.py` already parses (`holders_count`, `decimals`,
`symbol`).

But it is behind Cloudflare bot management, and the block is client
fingerprinting rather than a header: `curl` with a browser User-Agent gets
200, while **httpx gets 403 with both its default UA and an explicit one**.
That is TLS/HTTP2 fingerprinting. Working around it would be detection
evasion and is out of scope, so the honest position is that Robinhood's
explorer is **not reachable from this bot's HTTP client**. It may relax on
its own; it should be re-probed each phase, and the check is one call.

Also note `robinhood-rpc.publicnode.com` refuses `eth_getLogs` on any historic
range — only `rpc.mainnet.chain.robinhood.com` serves the sweep.

### Recommendation

Treat chains as **capability sets, not booleans.** Add a `capabilities` field
to `audit/chains.py` and let each feature ask rather than assume. Then:

- **Solana, Ethereum, Base** — full support, unchanged. (Today.)
- **BNB** — add at the *watch + price* tier: buy detection, market cap, token
  metadata, native-balance floor. `/scan`, `/holders` and `/walletcheck`
  refuse with a sentence naming the missing capability. Dormant and Freshie
  are **not offered** on BNB, and the watch card must say which signals it
  could not look for rather than implying it looked and found nothing.
- **Robinhood** — same tier as BNB, gated behind a startup probe of its
  Blockscout. If that probe ever returns 200 from httpx, Robinhood upgrades to
  the full Base/Ethereum tier by flipping one capability flag; until then it
  ships with the same reduced set, or stays off entirely if partial support is
  judged not worth the surface.

This is a design decision the brief's own conditional clause anticipates
("mark it unsupported… rather than adding paid infrastructure"). The one thing
that must not happen is a chain row that *looks* complete: a card that omits
"dormant" because it could not look is indistinguishable, to a reader, from a
card that looked and found the wallet active. That is the single most repeated
rule in CLAUDE.md and it is what makes partial chains dangerous rather than
merely limited.

---

## 1. Current architecture

```
Telegram  ──POST /telegram──┐
                            ├─► commands.py ──► audit/command.py ──► audit/*
Helius    ──POST /helius────┤        (routing)      (scan/price/holders)
                            │
minute worker (app.py) ─────┤   followup_worker(): follow-ups, expiry,
                            │                      base_sweep(), leaves
                            └─► watch.judge / judge_base ──► alerts / cards
```

- **FastAPI** (`app.py`), single container on Railway, deployed from `main`.
- **One long-lived process.** This is load-bearing: every cache in the system
  is an in-process dict, and a three-minute scan is only possible because
  nothing is serverless.
- **Two ingest paths.** Solana is *pushed* (Helius webhook, sub-second). Every
  EVM chain is *pulled* (`eth_getLogs` once a minute, all pools in one call).
- **Rendering is centralised** in `audit/render.py`; all user-facing wording
  lives there.
- **`audit/chains.py` is already a chain-adapter table** — a `Chain`
  dataclass, one frozen row per chain, and an explicit rule that
  `if chain == ...` outside that file is a smell. This is the single most
  important existing asset for the multi-chain work: it means adding a chain
  is mostly a row, not a subclass.
- A parallel Discord surface exists (`dcord/`, `discord_app.py`) and is
  currently **broken at import** (see §13).

---

## 2. Existing commands

54 distinct commands route through `commands.py` and `audit/command.py`:

| Group | Commands |
|---|---|
| Audit | `scan` `walletscan` `wallet` `walletcheck` `walletinfo` `wc` `price` `p` `holders` `holdercount` `hc` |
| Watch | `watch` `unwatch` `watchlist` `watches` `watching` `watcherlist` `dormants` `dormantlist` `sleepers` |
| Track | `add` `remove` `list` `top` `tracked` |
| Flags | `flag` `unflag` `flags` `flagged` `flaglist` |
| Access | `lock` `lockdown` `redeem` `newcode` `chats` `users` `dmuser` `dmusers` `leavein` `terminatebot` |
| Ops | `health` `status` `stats` `state` `usage` `credits` `diagnose` `checkup` `selftest` `settings` `set` |
| Misc | `help` `start` `announce` `post` |

All of these are in the "must not break" set (§20).

---

## 3. Current watch flow

Two ingest paths converge on two judges and one card.

```
SOLANA                              EVM (base/ethereum)
Helius webhook                      followup_worker, once a minute
  POST /helius                        base_sweep()
  hook()                              watch.poll_all_evm()
  watch_buys(tx)                        per chain: poll_evm()
  watch.buys(tx, mints)                   evm_mints() -> pools
    ├ drops failed txs                    b.block_number()
    ├ requires the wallet PAID SOL        cursor: _db["<chain>_cursor"]
    └ leg{wallet,mint,qty,sol,sig,ts}     b.logs(pools, from, head)   ← ONE call
                                          evm.parse_swaps(...)
  watch.judge(client, leg, sol_price)     floor: MIN_BUY_USD
                                          cap:   BASE_SIGNERS = 8
                                          evm.resolve_signers()
                                        watch.judge_base(client, leg, entry)
                     │                              │
                     └──────────┬───────────────────┘
                                ▼
                   labels + reasons  →  _supported()  →  drop unevidenced
                                ▼
                   render.watch_alert()  →  Telegram (per chat)
```

**Shared gates, in order:**

| Gate | Value | Where |
|---|---|---|
| Human "quiet" flag | — | `flags.is_quiet` (Solana only) |
| Minimum first buy | `$250` | `MIN_BUY_USD` |
| Already alerted? | — | `_prior()` → top-up path |
| Top-up floor | `$100` | `MIN_DCA_USD` |
| Top-up cooldown | `300s` | `DCA_COOLDOWN` |
| Per-token enrichment cap | `40/hour` | `_may_look_up()` |
| Machinery | `50,000` sent txs | `MACHINE_TXS` — **EVM only**, see §13 |
| Evidence check | — | `_supported()` |

**Deduplication** is a claim-before-await: the wallet is written into
`entry["alerted"]` with `claimed: True` *before* the first `await`, so
concurrent buys from the same wallet take the top-up path instead of each
producing a full card. There is no await between the last gate and that write,
and Phase 1 added a test that asserts it on both judges.

---

## 4. Dormant flow

- **Question:** was this wallet silent for a long time before this buy?
- **Data:** `w["recentTs"]` — up to 300 block timestamps from
  `SolanaAdapter.enrich` (3 pages × 1000 signatures) or `EvmChain.enrich`
  (Blockscout `/addresses/{w}/transactions`).
- **Decision:** `audit/solana.py :: dormancy_gap(recent_ts, entry_ts)`, shared
  by both judges.
- **Episode collapsing:** consecutive activity within `EPISODE_STEP` (1h), up
  to `EPISODE_SPAN` (3h) and `EPISODE_TXS` (12), counts as one waking episode
  rather than as activity — otherwise a wallet that was funded 20 minutes
  before buying would read as "active", which is the *more* interesting kind
  of dormant, not the less.
- **Thresholds:** `dormantShortDays: 7` → `dormant_7d`;
  `dormantLongDays: 10` → `dormant_10d`. No upper bound.
- **Honesty rule:** `dormancy_gap` returns `None` for "not knowable" — no
  history cached, no timestamp on the buy, first-ever action, or a wallet busy
  for as far back as we can see. `None` must never render as zero.
- **Companion:** `waking_span()` produces "woke up N before the buy and moved
  straight into it".
- **Failure mode:** explorer down → `recentTs` is `[]` → gap is `None` → no
  label. The watch goes silent rather than guessing. Verified against the live
  Base outage on 2026-09-08.

## 5. Freshie flow

- **Question:** is this a newly created wallet?
- **Data:** `w["firstTxTs"]` and `w["txCount"]` from the same enrichment.
- **Decision:** inline in both judges — an **AND**, deliberately:
  `0 ≤ (buy_ts − firstTxTs) ≤ 7 days` **and** `txCount < 15`.
- Written as an OR it would tag every old wallet that trades rarely. Phase 1
  pinned both halves.
- **Failure mode:** no `firstTxTs` → no label, no guess.

## 6. Whale flow

- **Question:** is this wallet big, *and can the card prove it?*
- **Data:** `EvmChain.worth()` / `SolanaAdapter.portfolio()`, falling back to a
  native-balance floor.
- **Decision:** `audit/worth.py` — the one module both the badge and the body
  line read, so they cannot disagree. Four readings:

  | kind | meaning |
  |---|---|
  | `exact` | the index priced everything |
  | `empty` | it answered; the wallet holds nothing — a **finding** |
  | `floor` | the index refused, but something definite says *at least* this |
  | `unpriced` | holds N tokens, none priceable — **not** empty |
  | `unknown` | nothing definite. Only now is "could not be priced" honest |

- **Threshold:** `whaleUsd: 100_000`, applied to `at_least()`, so a definite
  floor over the line still counts.
- **Evidence rule:** `_supported()` removes the badge *and the money sentence*
  when `is_whale()` cannot stand behind it. This has been fixed four times and
  regressed three; `worth.py` exists so the disagreement is not expressible.

---

## 7. Existing APIs

| API | Auth | Used for | Cached | TTL |
|---|---|---|---|---|
| **Helius** (`api.helius.xyz`, `mainnet.helius-rpc.com`) | key | Solana webhook, signatures, parsed txs, DAS portfolio, balances | wallet cache | 6h, in-process |
| **Blockscout** (`base.`, `eth.`) | none | EVM wallet history, balances, token meta, holders | wallet cache | 6h, in-process |
| **Blockscout Pro** (`api.blockscout.com/v2/api`) | key | `tokentx` first-entry lookups | no | — |
| **EVM RPC** (publicnode, mainnet.base.org) | none | `eth_getLogs`, `eth_call`, `eth_getCode`, balances | quote prices | 300s |
| **DexScreener** | none | primary market data | `market._cache` | 25s |
| **Jupiter** (`lite-api.jup.ag`) | none | Solana price/meta/holder count | via market cache | 25s |
| **GeckoTerminal** | none | pools, OHLCV, fallback prices | via market cache | 25s |
| **GMGN** (`openapi.gmgn.ai`) | key | Solana 30-day trader records | gmgn cache | 6h, in-process |
| **Telegram** | token | everything user-facing | — | — |

**Claude is not currently integrated anywhere.** No Anthropic SDK, no API
calls. §18 is greenfield.

## 8. Blockscout usage

All through `EvmChain._scan()`, which is the only retry policy in the EVM path:

- `/tokens/{ca}` — metadata + `holders_count` (free holder count)
- `/addresses/{ca}` — verified / proxy / creator flags
- `/tokens/{ca}/holders` — the holder list (`/scan`)
- `/addresses/{w}` — native balance
- `/addresses/{w}/token-balances` — portfolio
- `/addresses/{w}/transactions` — history → dormancy, age
- `/addresses/{w}/token-transfers` — the 30-day record

Retry policy, and it is asymmetric on purpose: `SCAN_TRIES = 4` for 5xx/429
(Base refuses at random and refuses *fast*, ~1s), `TIMEOUT_TRIES = 2` for
timeouts (a timeout costs the full timeout — four tries turned a 25s stall
into 101s). A 404 is never retried, because it is an *answer* that
`resolve_chain` depends on.

## 9. EVM RPC usage

- `eth_blockNumber` — sweep head, once per chain per minute
- `eth_getLogs` — **all pools in one call** via an address array; this is what
  makes 30 watched tokens cost the same as one
- `eth_getTransactionByHash` — signer resolution, capped at `BASE_SIGNERS = 8`
  buys per token per sweep
- `eth_call` — `decimals()`, `name()`, `symbol()`
- `eth_getCode` — contract-vs-wallet in `identify()`
- `eth_getBalance` — native floor

`MAX_BLOCK_SPAN` bounds one `eth_getLogs`; a sweep that falls behind says so
in the logs rather than silently skipping blocks.

## 10. Solana data sources

- **Helius webhook** — pool addresses registered per watch; `watch.buys()`
  extracts buyers by requiring the wallet *paid* SOL (a pool receives it)
- **`getSignaturesForAddress`** — 3 × 1000, `txCountExact: False` past that
- **`v0/transactions`** — parsed txs, **100 signatures per call regardless of
  owner**; `token_activity_many` and `resolve_funders` exploit this
- **DAS `searchAssets`** — priced portfolio
- **Jupiter** — price, metadata, exact holder counts (free; preferred over
  Helius where it answers)
- **GMGN** — 30-day trading record, 2s global throttle, free tier IP-bans on
  overuse

---

## 11. Existing storage and cache

**SQLite** (`raytrack.db`, on the Railway volume) — one shared connection, WAL,
measured at 0.03ms/write vs 1.87ms for connection-per-call:

| Table | Holds | Class |
|---|---|---|
| `events` | sig/wallet/mint/side/sol/ts/qty/venue | historical |
| `alerts` | mint/kind/ts/wallets | historical |
| `seen` | signature dedup | temporary |
| `first_seen` | mint → first sighting | permanent |
| `followups` | scheduled re-price of an alert | watcher state |

**JSON on the volume:** `watches.json` (watch state + sweep cursors),
`access.json`, `trackprefs.json`, `alertprefs.json`, `flags.json`,
`holders.json`, `quota.json`, `usage.json`, `broadcasts.json`, `wallets.json`,
`version.json`, `inflight-scans.json`.

**In-process only — lost on every redeploy:**

| Cache | TTL | Cost to rebuild |
|---|---|---|
| `store._wallets` | 6h | 1 enrich + 1 portfolio **per wallet** |
| `store._gmgn` | 6h | 1–2 GMGN calls per wallet (throttled 2s apart) |
| `market._cache` | 25s | 1 index call |
| `evm._COIN_CACHE` | 120s | 1 call per chain |
| `command._scans` | 1h | a **full scan** (minutes) |

### What is missing for a permanent intelligence database

Everything durable about *wallets* and *outcomes*:

- no wallet table — identity, first seen, labels, chain, worth history
- no trades or positions — `events` is Solana-only, has no chain column, and
  is never read back for analytics
- no alert **outcome** — `followups` re-prices once and closes; nothing keeps
  the result, so "which signal performs best" is unanswerable today
- no token registry — every scan re-derives symbol, decimals, chain
- no users / commands / scans tables — `usage.json` is counters, not history
- no API-usage accounting per provider
- no chain column anywhere in SQLite

---

## 12. Current API inefficiencies

Ranked by credits saved, highest first.

1. **Every cache dies on redeploy.** The wallet and GMGN caches are 6-hour
   in-process dicts, and Railway redeploys on every push. After a deploy, the
   first alert on a known wallet re-pays a full enrichment *and* a portfolio
   *and* a GMGN record. **Persisting these three is the single biggest saving
   available**, and it needs no logic change — `audit/store.py` already
   documents itself as "swap the six functions for Postgres and nothing else
   changes".
2. **`resolve_chain` is uncached and probes every chain on a miss.** A token's
   chain is *immutable*, yet every `/price`, `/holders`, `/scan` and paste of
   an EVM address re-derives it — 1 index call, then up to N explorer calls.
   A permanent `token → chain` map removes this outright.
3. **Token metadata is re-fetched constantly.** `decimals`, `symbol`, `name`
   never change. Only `total_supply` can, and rarely.
4. **DexScreener is one IP and rate-limits hard** — measured 48 refusals in 49
   calls. `market_for` already falls through to Jupiter and GeckoTerminal, but
   nothing batches. GeckoTerminal's `/tokens/multi/{addrs}` **is** a real batch
   (verified: agrees with DexScreener on BONK to 0.05%); DexScreener's
   multi-address endpoint is **not** and must never be used — it caps at 30
   pairs *total*, silently halving market caps.
5. **`judge` may read the market twice** — `_token_snapshot()` then `_mcap()`
   as a fallback. Inside the 25s market cache this is usually free; outside it
   is a second call at exactly the busiest moment.
6. **`token_entry` on EVM** is the most expensive call in a scan — measured up
   to 101s per holder on DEGEN. Already bounded by `ENTRY_DEADLINE`, and the
   Pro `tokentx` path helps (61.6s → 5.8s on real holders), but it remains the
   reason a Base scan is slow.

Already done well, and worth *not* regressing: `eth_getLogs` batching across
pools, Helius 100-signature batching in `token_activity_many` and
`resolve_funders`, the 300s quote-price cache, `coin_price` caching, and
`worthTriedAt` preventing repeat priced reads inside an alert storm.

---

## 13. Current risks

1. **The machinery gate is EVM-only, and CLAUDE.md reads as if it were
   universal.** `MACHINE_TXS` is applied in `judge_base` and nowhere else.
   Worse, it could not simply be copied: the gate needs `txCountExact`, and
   Solana's enrichment stops at 3 × 1000 signatures — so a Solana wallet can
   never present both an exact count *and* one over 50,000
   (3,000 < 50,000). On Solana the only protection against a bridge solver
   wearing a WHALE badge is a human `flags.is_quiet` and the GMGN `bot`/`arb`
   labels. Pinned by a Phase 1 test; CLAUDE.md corrected.
2. **Base's Blockscout goes down as a whole host.** Verified 2026-09-08: 503
   on every call including `/stats`, for over an hour, with the Pro API
   proxying the same dead upstream. Base loses `/scan`, `/holders`,
   `/walletcheck` and all three signals; the watch correctly goes silent.
3. **Single point of failure per chain.** Each EVM chain has exactly one
   explorer and one RPC. No failover.
4. **All state is one container's disk.** No backup, no replication.
5. **Test-suite drift.** Four auxiliary suites are stale (see §Baseline).
   `test_discord.py` fails at import — `audit.menu` does not exist — so the
   entire Discord surface is untested and possibly broken in production.
6. **`test_policy.py` cluster/escalation coverage is inert**: the test double
   `fake_send()` lacks the `cluster_n`/`cluster_sol` kwargs the real `send()`
   grew, so both paths raise `TypeError` inside the test and are reported as
   "did not fire". Cluster alerting is currently unverified.
7. **In-process caches + one process = no horizontal scaling.** Fine today,
   blocking for a dashboard.
8. **Some hosts fingerprint the HTTP client.** Robinhood's Blockscout returns
   403 to httpx and 200 to curl. Any new explorer must be probed *with the
   bot's own client*, not with curl.

---

## 14. Proposed PostgreSQL architecture

Postgres becomes the durable layer; SQLite is migrated and retired. Redis (or
a Postgres-backed table) takes the short-TTL caches.

```sql
chains(key PK, name, family, capabilities JSONB)
tokens(id PK, chain, address, symbol, name, decimals, first_seen,
       supply, UNIQUE(chain, address))
wallets(id PK, chain, address, first_tx_ts, tx_count, tx_count_exact,
        last_enriched, worth_usd, worth_kind, labels JSONB,
        UNIQUE(chain, address))
wallet_history(wallet_id, ts, kind, payload JSONB)      -- append-only
trades(id PK, chain, tx_hash, wallet_id, token_id, side, qty,
       usd, quote_symbol, ts, venue, UNIQUE(chain, tx_hash, wallet_id, token_id))
positions(wallet_id, token_id, qty, cost_usd, realised_usd,
          opened_ts, closed_ts, PRIMARY KEY(wallet_id, token_id))
price_snapshots(token_id, ts, price_usd, mcap_usd, liquidity_usd)
watches(id PK, token_id, chat_id, user_id, started_ts, ends_ts, params JSONB)
watch_events(id PK, watch_id, wallet_id, kind, ts, payload JSONB)
alerts(id PK, watch_event_id, chat_id, message_id, sent_ts, card_kind)
alert_outcomes(alert_id, horizon_min, price_usd, mcap_usd, pct_change, ts)
users(id PK, telegram_id, first_seen, tier)
commands(id PK, user_id, chat_id, command, args, ts, ok, ms)
scans(id PK, token_id, user_id, ts, holders_read, duration_ms, params JSONB)
api_usage(provider, endpoint, chain, ts, ms, status, cached BOOL)
system_health(ts, release, explorer_state JSONB, index_state JSONB)
```

Key decisions:

- **`(chain, address)` is the identity everywhere.** The same 40 hex digits are
  a different wallet on every EVM chain, and `audit/store.py` already learned
  this the hard way — its `_key()` namespaces every chain except Solana, which
  keeps the bare address so warm entries survive. The schema keeps that.
- **`trades` is append-only and idempotent** on `(chain, tx_hash, wallet, token)`
  — replay-safe, which the Helius webhook needs.
- **`alert_outcomes` is the table that makes §8 of the brief answerable.** It
  does not exist in any form today.

## 15. Proposed wallet-intelligence architecture

```
audit/chains.py (capabilities)
        │
   ChainAdapter  ── solana | evm(eth, base, bnb, robinhood)
        │            .token() .holders() .history() .portfolio() .logs()
        ▼
   normalise/  ──► one Trade / Wallet / Token shape, chain-tagged
        ▼
   engine/trades  ──► positions + realised/unrealised P&L
        ▼
   engine/features ──► dormancy, age, worth, diversification, win rate,
                       hold time, entry timing, counterparties
        ▼
   engine/classify ──► dormant · fresh · whale · bundler · sniper · KOL · bot
        ▼
   service/  ◄──── Telegram AND dashboard both call THIS
```

The rule that must survive: **one place decides one fact.** `audit/worth.py`
exists because two places deciding "is this a whale" drifted for releases. The
feature layer generalises that — every derived fact has exactly one function,
and both surfaces read it.

`judge` and `judge_base` collapse into one judge over the adapter interface
**only after** the Phase 1 tests prove the two currently agree on all three
label rules. That test exists now.

## 16. Proposed performance database

Answering the brief's questions, mapped to the schema in §14:

| Question | Answered by |
|---|---|
| What CAs have we watched? | `watches ⋈ tokens` |
| What alerts fired? | `watch_events ⋈ alerts` |
| What happened after each alert? | `alert_outcomes` (1h/6h/24h/7d horizons) |
| Which signal type performs best? | `alert_outcomes` grouped by `watch_events.kind` |
| Which wallets produce good signals? | `alert_outcomes ⋈ wallets` |
| Who uses the bot, and for what? | `users ⋈ commands` |
| Who scanned what? | `scans` |
| How is the bot performing? | `system_health` |
| Which API costs most? | `api_usage` grouped by provider |

`alert_outcomes` should be filled by generalising the existing
`followup_worker` — it already re-prices an alerted token once and closes it.
Writing that result instead of discarding it is a small change with
disproportionate value, and is the earliest point at which the bot can start
grading its own signals.

## 17. Proposed dashboard

FastAPI + server-rendered pages on the same container, mounted at `/admin`,
behind the existing `access.py` admin check. Sections per the brief: Overview,
Users, Watches, Alerts, Tokens, Wallets, Scans, Wallet intelligence, API
usage, System health, Database, Bot controls.

It **must** call `service/` — the same layer Telegram calls. A dashboard with
its own queries is the two-places-deciding-one-fact bug at architecture scale.

**Status, 2026-09-15 (`.134`–`.138`): built, differently from this proposal.**
Not server-rendered: a React + Vite app (`dashboard/web`, committed `dist/`)
served by `app.py` at `/admin`, reading `/admin/api/*` (`dashboard/api.py`,
bearer `ADMIN_API_TOKEN`, not `access.py`). The service-layer rule held: every
route calls `services/` or `data/`, and no route calls a provider. The shell is
one page registry (`lib/nav.ts`), one live-data store (`lib/refresh.tsx`) and
URL state (`lib/urlstate.ts`); pages are listed in CLAUDE.md's dashboard table
and each release's changes in `PRODUCTION_REPORT.md` §13g onward. Bot controls
beyond wallet status, watchers, tracking and watch stop were deliberately not
built: settings live in Telegram and a second copy would drift.

**`.145` (brief 3):** one quick-view drawer for five entity kinds, deployment
and launchpad detail pages, chain tabs / filter chips / a real pager on the
major lists with server-side totals, Part 26 filters on Deployment Intel,
lifecycle tabs whose counts match their rows, value-coverage and creation
precision on the queue view, and a callback gate in the bot. See
`PRODUCTION_REPORT.md` §13i.

**`.147`:** the parts `.145` left partial -- `/walletcheck`'s stored record,
a Candidates Tracked tab, launchpads in search, Columns on Tokens and Wallet
alerts, suggested saved views, an export that honours every filter, launch
kind in queue triage, GeckoTerminal and Telegram usage made readable, chat ids
off public `/health`. See §13j.

## 18. Proposed Claude architecture

Greenfield; nothing exists today. Claude should sit **beside** the deterministic
engine, never inside the alert path:

- **Never** in the alert path. Alerts are latency-bound and must be
  reproducible; an LLM in that path makes every card unreproducible.
- **Yes** for on-demand narrative: "explain this wallet", "summarise what
  happened after our dormant alerts this week".
- **Yes** for scheduled digests written from `alert_outcomes`.
- Feed it **only rows from our own database**, never raw third-party API text.
- Every number in Claude output must come from a tool call against
  `service/`, never from the model's own recollection — the same rule the
  cards already follow.
- Model: `claude-opus-5` for analysis, `claude-haiku-4-5-20251001` for
  high-volume summarisation.

---

## 19. The five-phase migration

**Phase 1 — Understand and protect. ✅ COMPLETE**
Repo read; test baseline recorded; watch system traced; 9 regression tests
(95 checks) added; chain feasibility measured; this document.

**Phase 2 — Chain adapter + capabilities. (recommended next)**
Add `capabilities` to `Chain`. Extract `ChainAdapter` over the existing
`SolanaAdapter` / `EvmChain` without changing either. Make every feature ask
the capability instead of assuming. Add BNB and Robinhood rows at the
watch+price tier, with cards that state what they could not look for. Keep
`judge`/`judge_base` untouched. *Exit: full suite green, Base/Eth/Solana
behaviour byte-identical, BNB watch alerts working.*

**Phase 2 — Durable data foundation. ✅ COMPLETE (2026.09.08.69)**
`data/` package: dual-backend engine (Postgres via `DATABASE_URL`, SQLite
otherwise), 29 tables, idempotent non-destructive migrations, read-only import
from the legacy SQLite, normalized models, source-aware TTL cache with
write-through from `audit/store.py`, API-usage accounting at every provider
choke point, and alert performance measured at six horizons. `audit/chains.py`
gained capability sets plus BNB and Robinhood rows. 11 new tests (267 checks).

**Phase 3 — Deterministic intelligence engine. ✅ COMPLETE (2026.09.08.70)**
`intel/`: trade reconstruction from pool events with per-trade confidence and a
refusal threshold; a price engine that never turns a missing price into zero; a
position engine with average-cost P&L and partial sells; wallet features
(activity, trading, entry, exit, automation); ten independent scores with
evidence and sample-size gates; a funding graph that marks exchanges; wallet
relationships and conservative clusters that never claim common ownership; a
canonical profile carrying its own `data_quality`; and incremental updates that
touch only what changed. 14 tests (161 checks), mutation-verified.

Open gap: nothing writes `transactions` rows yet, so automation features have
no samples in production — the engine is correct, the feed is Phase 4.

**Phase 4 — the read path and the service layer.**
The schema, the cache and the usage accounting all landed in Phase 2, so what
is left of the original Phase 3 is: provision Postgres and set `DATABASE_URL`
(the code already switches on it), run `migrate.import_legacy()` once, and then
measure the API-call drop from the durable cache using the `api_usage` table
that now exists. After that, `service/`.

**Phase 4 — Trade / position / feature engines + `service/`.**
Normalisation, trades, positions, P&L, wallet features. Introduce `service/`
and move Telegram onto it one command at a time. Start writing
`alert_outcomes` from the follow-up worker. *Exit: every command served
through `service/`, suite green.*

**Phase 5 — Analytics, dashboard, Claude.**
Signal-performance analytics, admin dashboard on `service/`, Claude reasoning
layer. *Exit: the §16 questions answerable from the dashboard.*

---

## 20. Features that must never be broken

Non-negotiable across every phase. Each has tests today.

**Behaviour**
1. All 54 commands keep their names, arguments and semantics.
2. Solana watch: Helius webhook → `buys` → `judge` → card.
3. EVM watch: minute sweep → one `eth_getLogs` → `judge_base` → card.
4. Dormant (7d/10d), Freshie (7d AND <15 tx), Whale ($100k, evidenced).
5. Deduplication: one full card per wallet per token; the rest are top-ups.
6. Cooldowns and floors: `$250` / `$100` / `300s` / `40 per hour`.
7. Persistence: watches, tracked wallets, access, flags survive restart.
8. Every unasked message goes through `broadcast.py`'s approval gate.
9. Destructive buttons confirm and name what will go.

**Honesty rules — these are the product**
10. **A failed lookup is never a finding.** "No record found" ≠ "could not
    read the record". This is the rule the whole codebase is organised around.
11. A floor is stated as "at least $X", never as a total.
12. Unknown history is not zero history.
13. If a badge claims money, the card must be able to show the money.
14. One place decides one fact (`audit/worth.py`, `audit/chains.py`).
15. **`render.fit()` is the only way a card may end.** Never
    `"\n".join(L)[:CAP]` — a cut inside an HTML tag makes Telegram reject the
    *whole* message, so the card does not arrive short, it does not arrive at
    all. Measured: twelve dormant rows = 4096 chars exactly.

**Operational**
16. `changelog.py`'s top version bumps on every user-visible change.
17. `/health` stays the window into the running bot.
18. `python tests.py` is ALL PASS before every commit.

---

## Appendix — Test baseline, 2026-09-08

**Before Phase 1:** `tests.py` — 127 tests, 1137 checks, **ALL PASS**.
**After Phase 1:** `tests.py` — 136 tests, 1232 checks, **ALL PASS**.

Auxiliary suites (pre-existing state, **not** fixed in Phase 1 — the brief
forbids editing tests to make them pass, and each is a real signal):

| Suite | State | Cause |
|---|---|---|
| `test_cards.py` | 1 FAIL | pins the word "unavailable"; the card now says the lookup failed, which is a **deliberate improvement** under rule 10 |
| `test_commands.py` | **17 FAIL** | asserts `/id` and a dozen other stale fixtures. Phase 1 recorded this as 1 failure — that count was wrong, taken from a `grep` truncated at 20 lines. Verified unchanged before and after Phase 2. |
| `test_policy.py` | 2 FAIL | stale double: `fake_send()` lacks `cluster_n`/`cluster_sol` → cluster + escalation **untested** |
| `test_discord.py` | ImportError | `audit.menu` does not exist → Discord surface untested |
| `test_parse.py`, `test_e2e.py` | pass with env | hardcoded `../.helius_key`; fine when `HELIUS_API_KEY` is set |

> **Status 2026-09-11:** `test_discord.py` and `test_cards.py` pass;
> `test_commands.py` has 17 stale failures; `test_policy.py` and
> `test_parse.py` are manual live scripts. See PRODUCTION_REPORT.md
> §12.6 and §13d. The table above is the Phase 1 record.
>
> **Status 2026-09-17 (`.149`):** `tests.py`, `test_commands.py` (45/45),
> `test_cards.py`, `test_discord.py` and `pytest` all pass;
> `test_policy.py` and `test_parse.py` remain manual live scripts. §14's
> Postgres architecture has now been exercised on a local Postgres 16 and
> needed four fixes (PRODUCTION_REPORT.md §13k); production still runs
> SQLite. The dashboard proposed in §17 was redesigned and verified in a
> browser at five widths (§13k).

Recommended Phase 2 opener: fix `test_policy.py`'s double (restores real
cluster coverage) and decide whether `dcord/` is supported or removed. Both
are cheap and both are currently hiding whether something is broken.
