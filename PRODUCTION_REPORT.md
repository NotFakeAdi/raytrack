# RayTrack / Phooka — Production Report

> **HISTORICAL.** Dated reports, each true of the release it names. This is
> not the current state of the repository: `CLAUDE.md` plus
> `.claude/rules/*.md` are the current instructions, `SOURCE_OF_TRUTH.md`
> the current architecture, and `docs/CLAUDE_PROJECT_MAP.md` the map.

Final state after Phases 1–5. Written 2026-09-08 against `2026.09.08.71`.
**Updated 2026-09-11** for the release-candidate audit (`2026.09.11.122`):
§13d records what it verified, fixed and left open. Earlier sections keep
the figures of the date they name. **§13l (2026-09-18, `.150`)** is the wallet intelligence terminal. **§13k (2026-09-17, `.149`)** is the
master finalization pass: the dashboard redesign, the first real Postgres
run, and the launchpad queue weight.

Every capability claim below was probed live rather than read off the code.
`validate_chains.py` reproduces the probes; the numbers in §2 and §10 came from
running it while writing this.

**Nothing in Phases 1–5 changed what a Dormant, Freshie or Whale alert means.**
The judge, its thresholds, its deduplication and its cards are the code that
existed before Phase 1, and 178 tests / 2035 checks passed against them
then (512 tests / 5,659 checks on 2026-09-11, §13d).

---

## 1. Final architecture

```
Telegram ──POST /telegram──┐
Dashboard ─/admin/api──────┤
                           ├─► services/ ──► audit/  (watch, scan, render)
                           │                 data/   (Postgres or SQLite)
Helius ───POST /helius─────┤                 intel/  (deterministic engine)
minute worker ─────────────┘                 ai/     (optional reasoning)

event → existing detection → dedup → ALERT DECIDED
                                        └─► intelligence → tier → Claude → extra text
```

Five packages, each additive over the one before it:

| Package | Owns | Deleting it costs |
|---|---|---|
| `audit/`, `app.py`, `commands.py` | the original bot | everything |
| `data/` | durable store, cache, API usage | history and cache persistence |
| `intel/` | trades, positions, features, scores | wallet intelligence |
| `services/` | one implementation per operation | the dashboard |
| `ai/` | Claude tools, context, tiers | the extra line under a card |
| `dashboard/` | admin API + React app | admin visibility |

The layering is enforced by direction: `audit/` imports none of the four newer
packages. That is what makes "the bot still works without them" a structural
fact rather than a promise.

---

## 2. Supported chains

Probed 2026-09-08 06:51 UTC.

| Capability | Solana | Ethereum | Base | BNB | Robinhood |
|---|---|---|---|---|---|
| Prices / pools / mcap | ✅ | ✅ | ✅ | ✅ | ✅ |
| Buy detection | ✅ webhook | ✅ logs | ✅ logs | ✅ logs¹ | ✅ logs |
| Token metadata | ✅ | ✅ | ✅ | ✅ `eth_call` | ✅ `eth_call` |
| Native balance | ✅ | ✅ | ✅ | ✅ | ✅ |
| Wallet history → **Dormant** | ✅ | ✅ | ✅ | ❌ | ❌ |
| Wallet age → **Freshie** | ✅ | ✅ | ✅ | ❌ | ❌ |
| Priced portfolio → **Whale** | ✅ | ✅ | ✅ | ⚠️ floor | ⚠️ floor |
| Holders → `/scan`, `/holders` | ✅ | ✅ | ✅ | ❌ | ❌ |
| Archive log reads | n/a | ❌ 64-block window | ✅ | ❌ | ❌ |

¹ BNB's public RPC requires an `address` filter on `eth_getLogs`; the sweep
always supplies pool addresses, so this is satisfied in practice.

**BNB.** No keyless explorer exists. `bsc.`, `bnb.`, `binance.` and
`opbnb.blockscout.com` return 404; Routescan answers on its own host and then
returns `"chain not supported"` for chain 56 on every module. BscScan needs a
key. The nonce-walk alternative for dormancy needs archive access that no free
BSC endpoint serves dependably (`publicnode` demands a token, `bsc-dataseed*`
return "missing trie node", `drpc` served one archive call then refused the
next). Ships at the watch-and-price tier with dormant/fresh/whale **not
offered**.

**Robinhood Chain.** Live (id 4663), indexed by both price indexes, Uniswap v4
liquidity, and `rpc.mainnet.chain.robinhood.com` serves `eth_getLogs`. There is
a Blockscout instance whose `/api/v2/tokens/{ca}` returns exactly the shape
`audit/evm.py` parses — but it sits behind Cloudflare bot management that
fingerprints the client: **curl gets 200, httpx gets 403** with default and
explicit User-Agent alike. Working around that would be detection evasion, so
the explorer is treated as unreachable and the capability is not claimed. **No
paid Robinhood provider was added.** If that host ever answers httpx, Robinhood
becomes a full-tier chain by changing `capabilities=RPC_ONLY` to `FULL` and
setting `scan` — nothing else.

Its quote table was read off the chain rather than guessed: **USDG is 6
decimals**, and assuming 18 is the CUBE "0 tokens" bug exactly.

---

## 3. Provider matrix

| Provider | Auth | Used for | Cache | TTL |
|---|---|---|---|---|
| Helius | key | Solana webhook, signatures, parsed txs, DAS portfolio | wallet | 6h, durable |
| Blockscout (eth, base) | none | EVM history, balances, token meta, holders | wallet | 6h, durable |
| Blockscout Pro | key | `tokentx` first-entry lookups | — | — |
| EVM RPC ×4 | none | `eth_getLogs`, `eth_call`, `eth_getCode`, balances | quotes | 300s |
| DexScreener | none | primary market data | market | 25s |
| Jupiter | none | Solana price, meta, exact holder counts | market | 25s |
| GeckoTerminal | none | pools, OHLCV, fallback prices | market | 25s |
| GMGN | key | Solana 30-day trader records | record | 6h, durable |
| Anthropic | key | **optional** enrichment | analysis | 12h |

Every one of these is metered into `api_usage`, cache hits included — the hit
rate is the number that says whether the durable cache is paying for itself.

---

## 4. Database

36 tables, Postgres when `DATABASE_URL` is set and SQLite otherwise. **Separate
from `db.py`'s legacy store**, which is opened read-only and copied out of.

Core: `chains`, `wallets`, `tokens`, `contracts`, `transactions`,
`transaction_events`, `token_transfers`, `swaps`, `trades`, `positions`,
`position_snapshots`, `wallet_features`, `wallet_scores`,
`wallet_classifications`.
Watch: `watchlists`, `watch_targets`, `watch_events`, `alerts`,
`alert_wallets`, `alert_performance`, `token_performance_snapshots`.
Intelligence: `prices`, `funding_edges`, `wallet_relationships`,
`wallet_clusters`, `cluster_members`, `wallet_profiles`, `intel_cursors`.
Ops: `users`, `user_activity`, `commands`, `scans`, `api_usage`,
`api_usage_daily`, `cache_entries`, `schema_meta`.

Three invariants, each of which was a bug once:

- **Chain is part of identity.** Every unique constraint naming an address
  names a chain first. EVM addresses are lower-cased on the way in; Solana's
  are not, because base58 is case-sensitive.
- **Unknown is not zero.** Nullable columns stay NULL, and every upsert is
  `COALESCE(excluded.x, table.x)` so a failed read cannot blank a good one.
- **Nothing is pruned but raw `api_usage`.** The legacy store deletes alerts
  after 7 days, which is why alert performance was previously unanswerable.

31 indexes, all on paths the queries actually take: `(chain, address)`,
`(chain, token, ts)`, `(chain, wallet, ts)`, alert timestamps, `status/due_ts`
for the performance worker, and the user/command/scan timestamps.

---

## 5. Watch system

Unchanged in semantics and re-verified by 9 Phase 1 regression tests plus the
existing suite.

| Gate | Value |
|---|---|
| Minimum first buy | `$250` |
| Top-up floor / cooldown | `$100` / `300s` |
| Per-token enrichment cap | `40/hour` |
| Dormant | `≥7d` (`dormant_7d`), `≥10d` (`dormant_10d`) |
| Freshie | `≤7d old` **AND** `<15 tx` |
| Whale | `≥$100k`, and the card must be able to show it |
| Machinery | `50,000` sent txs — **EVM only**, see §12 |

Deduplication is a claim-before-await: the wallet is written with
`claimed: True` before the first `await`, so concurrent buys take the top-up
path. Tested on both judges, including that nothing awaits between the last
gate and the write.

---

## 6. Wallet intelligence

Deterministic. No model computes a blockchain fact.

> **Superseded in part by §13l (2026-09-18).** The scoring pipeline below is
> unchanged; what changed is that the wallet PAGE is now built on
> `services/wallet_ledger.py` -- the one place trades become money -- and
> leads with the transaction rather than with the score. Three defects in the
> figures described here were fixed in that pass; §13l lists them.

`decoders` (V2/V3/V4 pool events, signed amounts, router attribution) →
`trades` (confidence-gated, split routes merged) → `positions` (average cost,
partial sells, realised/unrealised) → `features` (activity, trading, entry,
exit, automation) → `scores` (ten independent axes) → `profile`.

Two collapses are refused structurally:

- **Activity is not automation.** Two wallets with identical transaction counts
  score >25 points apart on rhythm, repetition and hours.
- **Size is not behaviour.** `whale` reads holdings only, and returns `None`
  when the money cannot be shown.

`MIN_SAMPLES` is checked before any arithmetic, so a thin wallet gets `None` —
"we cannot say" — never a low score. One 100x with nothing else scores nothing.

Relationships are `possible` / `likely` / `strong`; `confirmed` does not exist.
A shared *exchange* funder is refused outright rather than scored low.

### The permanent wallet record

**Token watching is temporary. Wallet intelligence is permanent.** Every wallet
an alert names is written to `wallet_observations` — immutably, with what was
believed at that instant — and scans add the holders they actually flagged.
Removing a token from the watchlist touches none of it; the retention test
empties `watch_targets` outright and asserts every observation, trail, status,
watcher row and export still answers.

`wallets` carries rollup columns (`discovery_count`, `unique_tokens`,
`discovery_value`, …) that are a **cache** of a GROUP BY over the observations,
maintained on write and rebuildable from them. A cache that cannot be rebuilt
from the thing it caches is a second answer wearing a performance argument.

### Three numbers, and none of them is the other two

| | Question | Module |
|---|---|---|
| Wallet Quality | how good a trader does this appear to be | `intel/scores.py` |
| Discovery Value | how much has this wallet been worth to **us** | `intel/discovery.py` |
| Trust | how much should either of those be believed | `intel/trust.py` |

They disagree by design and the dossier shows all three together. A superb
trader seen twice has high quality, no discovery value and low trust — and none
of those readings is wrong.

Trust is a statement about the **evidence**, not the wallet: "of the things
that would let us judge this wallet, we hold 91% of them". It ships its `why`
and `cautions` lists and returns `None` below `MIN_MEASURABLE` rather than a
low number, which would read as a finding.

`intel/style.py` describes behaviour where the evidence supports it and reports
what it could not decide **by name** — momentum, breakout and bottom-buying are
claims about the price at the moment of entry, and without priced buys against
a token range they go in `unavailable` rather than being guessed.

### Windows, and no future leakage

`services/wallet_perf.py` measures 30d / 90d / 6m / 1y / all. Every window
filters **when the signal happened** (`alerts.triggered_at`,
`positions.closed_ts`); nothing filters on `measured_at`, because that would
drop the signals whose outcome arrived late and keep the ones that resolved
fast — a survivorship filter with a date on it.

An ungraded signal is not a loss: rates are over measured outcomes only and the
ungraded count is reported beside them. Unrealised PnL is `None` with a reason,
never 0 — there is no stored price for an open position.

Eleven rankings, each enforcing a minimum sample **in the query** with HAVING
rather than filtering afterwards, and each publishing the floor it used. Bots
are excluded by default and never deleted; a wallet with no automation score is
still shown, because unscored is not the same as clean.

### Wallet tracking

`services/wallet_tracking.py` imports the token tracker's vocabulary rather
than restating it, so `15m` is the same 900 seconds on both sides. It stores on
`wallet_watchers` (which already had `config`, `chat_id`, `last_checked_ts`,
`next_check_ts`) and writes through `registry.add_watcher`, so a tracked wallet
is a WATCHER by construction — there is no dashboard-only subscription.

Every event reads a row the bot already wrote: **zero provider calls** for the
life of a subscription. It is bounded by the same fact — it sees the wallet on
tokens RayTrack watches or has alerted on, not the whole chain — and the panel
and the Telegram card both say so.

### Exports

TXT (readable), CSV (a spreadsheet), JSON (a program), for one token, one
wallet or the filtered database. Built from durable rows only: no provider
call, no live price, so the same request twice gives the same file.

**The export is the filter.** `/intel/wallets` and `/intel/export` take the
identical parameter set and both end in one `leaderboard` call, so "42 wallets
match" and the file cannot disagree. Everything attached to a row is batched —
the discovery trail was previously an N+1 hiding inside a loop.

A field the database never read prints `unknown` in TXT and an **empty cell** in
CSV. Never 0: a spreadsheet sums a column, and a zero that meant "not read"
becomes part of a total somebody acts on.

---

## 7. Alert performance analytics

Every alert stores the market cap it fired at and is measured at 5m, 15m, 30m,
1h, 6h and 24h, plus running ATH/ATL, peak ROI and max drawdown.

`query_service.signal_performance` reports median ROI, average ROI, positive
rate, 2x/5x/10x rates, best and worst — per signal type and per combination
(`dormant_whale`, `dormant_fresh`). Two rules:

- Only **measured** rows count. An unread horizon contributes nothing rather
  than a zero; averaging unmeasured calls in as flat understates a good signal
  and flatters a bad one equally.
- Under `MEANINGFUL_SAMPLE` (10), the row is returned with
  `meaningful: false` and the UI labels it "too few to conclude".

Alerts with no captured baseline schedule no horizons at all — a percentage
against a trigger nobody recorded is invented from two unknowns.

---

## 8. Dashboard

React + TypeScript + Vite at `dashboard/web`, nineteen pages in five groups —
Command (command centre, alpha feed, activity), Wallets (wallets, candidates,
watchers, rankings, compare), Market (watchlist, alerts, tokens, scans),
Analytics (performance, behaviour, users) and System (health, API usage,
database) — plus the alert, token, wallet, scan and user detail pages.

The `dist/` build is committed and served from disk; there is no build step on
Railway, so a source change nobody rebuilt is a change nobody deployed.

**It is an intelligence terminal, not a CRUD panel.** The command centre is
organised around three questions — what is happening now, who is interesting,
what is performing — rather than a wall of equal panels. Tables sort, filter,
paginate and click through; a score carries its reasoning on hover so nobody
opens a wallet to find out what an 84 means; and every number that cannot be
computed is a dash that sorts as **absent**, never as the bottom of the
ranking.

Reachability is tested, not assumed: one test asserts each page is routed and
in the navigation, and that the **built bundle** contains the `/intel` calls —
the gap that catches a page which exists in `src/` and was never wired up.

**Fails closed.** With no `ADMIN_API_TOKEN` set, every route returns 503 and
the dashboard does not exist. The token is compared with `hmac.compare_digest`.

**The browser cannot reach Postgres.** A test walks the frontend source for
`postgres://`, `psycopg`, `DATABASE_URL` and any pg dependency. The app talks
to `/admin/api`; those routes call `services/`.

**No duplicated business logic.** A [Watch] button and `/watch CA` both end in
`watch_service.start`. Asserted by stripping docstrings and searching the code
— a flat search found the promise in the module docstring and reported it as
the violation.

Destructive actions require `{"confirm": true}` server-side, not just a modal.

---

## 9. Claude architecture

Optional in the strict sense: no key, no SDK, an outage or a malformed response
all end with the alert going out unchanged.

Thirteen narrow read-only tools, an allowlist, and **no generic query hatch** —
a generic tool would make the model decide what to fetch and how to combine it,
which is the work `intel/` exists to make deterministic.

Cost control, in order of saving: tier gating (most alerts never reach a model);
caching on `(wallet, chain, feature_version, input_hash)` hashed over facts and
never timestamps; model routing (Haiku summarises, Opus reasons); compact
structured context that drops whole sections rather than slicing.

The context carries `missing` and `stale` as sections. A context that silently
omits what it could not read invites the model to fill the gap, and a fluent
paragraph about history that was never read is the worst failure available.

---

## 10. API usage and cache

Metered at every provider choke point — `_scan`, `rpc`, `_post`, `_call`,
`_note` — on the **outcome**, so a call retried four times is one row with
`retries=4` rather than five rows that make a bad minute look like heavy use.

Cache TTL is a property of the data, not the caller:

| Class | TTL | Contents |
|---|---|---|
| stable | 30d | contract metadata, verification, deployer, token decimals, token→chain |
| semi | 6h | wallet profiles, records, holders, classifications |
| volatile | 60s | balances, prices, liquidity |
| realtime | 10s | watch events |

Failure never overwrites success, and an empty payload never displaces a
non-empty one — enforced in `cache.put`, which returns `False` for a refused
write rather than silently accepting it.

The largest single saving: the wallet and GMGN caches now survive a redeploy.
They were 6-hour in-process dicts on a bot that redeploys on every push.

---

## 11. Failure resilience

| Failure | Behaviour |
|---|---|
| Blockscout 5xx | 4 retries; a 404 is an answer and is not retried |
| Blockscout timeout | 2 retries — a timeout costs the full timeout |
| Blockscout host down | `ExplorerDown`, distinct from "contract not found" |
| Chain has no explorer | `NoExplorer`, named before any call is made |
| RPC refuses a wide range | chunked catch-up, cursor advances per chunk (§12) |
| Market index refuses | DexScreener → Jupiter → GeckoTerminal |
| Store down | every write returns quietly; alerts unaffected |
| Claude fails | returns `None`; card goes out unchanged |
| Duplicate webhook | idempotent on `(chain, tx, wallet, token, side)` |
| Malformed log | refused rather than halved or read unsigned |

Concurrency is bounded at every fan-out: `BASE_SIGNERS=8`, `MAX_LOG_CHUNKS=6`,
EVM judging in batches of 4 under a 90s ceiling, scans in batches, `_map_limit`
on Solana, `HOURLY_LOOKUPS=40` per token, and hard token/timeout ceilings on
the model layer.

---

## 11b. Deployment intelligence

Chain-wide surveillance for new token launches, the wallet behind each one,
and a Telegram card when that wallet is worth knowing about. Configured per
chat with `/deployintel`; it ships OFF and sends nothing until a chat enables
it. Collection is **not** gated on that — see below.

Every claim below is labelled: **[code]** verified from source or the offline
suite, **[live]** observed in production on 2026-09-10, **[limit]** a known
limitation.

### Architecture

Two halves, deliberately independent **[code]**:

```
COLLECT  (always on, cheap, ~13 provider calls/pass)
    rpc_first_mint    address-less eth_getLogs -> token creation
    gt_new_pools      GeckoTerminal /new_pools -> new pools
        both merged onto ONE row per (chain, token)
             |
        deployments table, priority scored from local data only
             |
ENRICH   (bounded, prioritised, resumable -- MAX_ENRICH_PER_POLL = 36) [code]
    claim -> resolve deployer -> history -> wealth -> funding -> signal
             |
    candidate disposition, then ONE disposition per (candidate, chat)
             |
    Telegram send -> deployment_alerts
```

The single production loop is `app.deployintel_worker`, started at
`app.py:125` and cancelled on shutdown; `POLL_SECONDS = 60` **[code]**. There
is no second loop — a `deploy_worker.worker()` that nothing started was
removed, and a test asserts exactly one `while True` deployment loop exists
**[code]**.

**Collection is unconditional.** It runs whether or not any chat has alerts
on, because the deployment record is what every later first-ever and dormancy
verdict is built from and it cannot be backfilled for an hour nobody was
listening. Only *sending* is gated per chat **[code]**.

### Chain coverage

| Chain | Creation detection | Pool discovery | Deployer | Wallet wealth / funding |
|---|---|---|---|---|
| Ethereum | yes, address-less `eth_getLogs` | yes | yes | yes |
| Base | yes, address-less `eth_getLogs` | yes | yes | yes |
| Robinhood | yes, address-less `eth_getLogs` | yes | yes | no explorer |
| Solana | **no** — pool discovery only | yes | yes | yes |
| BNB | **no** — pool discovery only | yes | yes | no explorer |

Solana is pool-only because the token program emits >100 signatures a second,
which cannot be paged on any budget. BNB is pool-only because no free RPC
answers an address-less log query. Both are recorded as such on `/health`
and neither is a configuration away **[code]**.

BNB and Robinhood can name a deployer and can never read that deployer's
wallet — no Blockscout instance exists for either. No wealth-requiring
trigger can fire there, and the card says so rather than printing zeroes
**[code]**.

### Queue and fairness

Three mechanisms, weakest to strongest **[code]**:

1. **Age bonus** — `effective_priority` adds up to 25 points over 6 hours.
   Soft; deliberately never enough to lift a worthless row over a known rich
   deployer.
2. **Oldest reserve** — 2 slots per pass go to the longest waiters whatever
   they score. Each fairness rule draws its **own** bounded candidate set;
   a single ranked pool sliced three ways meant the longest waiter was not
   in the pool at all.
3. **Creation reserve** — pool-less creations cannot earn liquidity points
   and would otherwise never win a slot.

Verified by driving the store **[code]**: an old low-priority row is claimed
on the very next pass against 60 higher-scoring arrivals; one pool-less
creation at priority 5 is claimed alongside 200 rich pools at priority 90+.

**Lifecycle.** `claim_for_enrichment` increments `attempts` on every claim and
selects `attempts < max_attempts` (3). Measured end to end **[code]**:

```
attempt 1 fail -> FAILED, attempts=1, retry in 900s
attempt 2 fail -> FAILED, attempts=2, retry in 1800s
attempt 3 fail -> FAILED, attempts=3, retry in 3600s
attempt 4      -> NOT CLAIMABLE (attempts == max)
after 24h      -> retire_stale moves it to STALE
```

At every step the raw row — chain, token, source, kind, timestamps — is
intact, and the row is never deleted. STALE removes a candidate from the
**queue**, not from the table. A pool arriving for a pool-less creation
resets `attempts` to 0 and re-queues the row for a second look, on the same
row rather than a new one **[code]**.

### Deduplication

One row per `(chain, token)`; both feeds merge onto it and both sources are
kept, with `first_source` recording which saw it first **[code]**. Alerts are
unique per `(chain, deployment, chat, trigger)`. `already_alerted` tests
`message_id IS NOT NULL` rather than row existence, so a card Telegram
refused is retried rather than suppressed as a duplicate forever **[code]**.

### Send accounting

`_send_one` returns `(result, error)` and only a real delivery increments
`alerted`. All response shapes verified **[code]**: a dict with
`result.message_id` and a bare integer both count as sent; `{"ok": false}`, a
raised exception, `None`, and a malformed `{}` all count as failures, store no
`message_id`, and leave the candidate retryable.

### Dispositions

Every enriched candidate gets one outcome, and every `(candidate, chat)` pair
gets its own — `_widest` decides only what to **enrich**, never what to send.
Two chats with different chains, triggers and floors reach different verdicts
from one shared assessment **[code]**.

Observed over 5 consecutive passes, 50 enriched candidates **[live]**:

```
stage-2 exclusions   NO_DEPLOYER 33 · STALE 5 · NOT_TRADEABLE 5
candidate verdicts   AWAITING_POOL 16 · WOULD_ALERT 1
per-chat rejections  AWAITING_POOL 32 · BELOW_SCORE 2
sends                0 attempted, 0 delivered, 0 failed
```

So the current zero-alert result is **coverage-dominated, not threshold-
dominated**: two thirds of enriched candidates cannot have their deployer
resolved at all, and the next largest group is correctly waiting for a pool.
Only two candidate-chat pairs in the window were rejected on score.

### Provider usage

Measured over the same 5 passes **[live]**:

```
detected            837   (gt_new_pools 456 · rpc_first_mint 381)
new rows stored     129
enriched             50   (capped at 10/pass by the idle/active budget)
provider calls      234
calls per enriched candidate   4.68
```

Detection is ~13 calls per pass; the rest is enrichment. No paid provider is
used anywhere in this pipeline.

### Deployer resolution, and why it expires

The single largest coverage failure, and what was done about it.

**The mechanism.** The EVM resolver walks a token's logs back from the chain
head, bounded by `max_log_lookback`. On Ethereum that is 64 blocks -- 12.8
minutes -- while the enrichment queue runs hours behind. Measured against
live pools 2026-09-10: Solana 8/8 at ~5 minutes, Base 8/8 up to 23 minutes,
**Ethereum 1/8**, with everything past 33 minutes returning "no logs in the
recent range". `NO_DEPLOYER` was 33 of 50 enriched candidates. [live]

**The asymmetry that fixes it.** A log RANGE expires; a transaction HASH does
not. Measured on Base: `eth_getTransactionByHash` answered for transactions
6.7, 60 and 360 minutes old, ~240ms each. [live] So the creation feed's own
`deploy_tx` is now tried first and the range walk is the fallback.

**Why that was not free.** The creation scan cannot tell a new token's first
mint from an established token minting -- both are Transfer-from-zero. An
earlier attempt at this shortcut was reverted after ground truth on Base
showed the two routes disagreeing on half of candidates, with USDC among
them: its stored transaction is a routine 2026 mint, and trusting it would
have named that mint's sender as USDC's deployer at HIGH confidence. The
discriminator is the mint count -- genuine launches showed 1-2 mints in a
200-block window, established tokens 45-343, USDC 41 [live] -- so above
`CREATION_MAX_MINTS` the INITIATOR is still recorded and the DEPLOYER claim
is withheld with `NOT_A_CREATION`. [code]

**Detection-time facts (A2).** `deploy_block`, `mint_to` and `mint_logs` are
captured from the log the feed already read and persisted on the row.
`deploy_block` was previously computed and discarded on the way to the
table. [code]

**Deadlines and urgency (A4/A5).** Each chain's resolution window is derived
from its own log lookback at 80% for safety -- Ethereum 10.2 min, Base and
Robinhood 53.3, BNB 80.0 -- and Solana uses an explicitly documented assumed
window of 30 minutes, because its limit is signature depth rather than time
and no honest wall-clock figure exists. [code] Candidates inside the window
gain priority; candidates already past it gain none, because a slot spent on
one buys a failure. Three slots per pass are reserved for expiring
candidates, taken from the ranked share and never from the oldest reserve,
so the starvation guarantee is untouched. [code]

### Queue mathematics

Measured live 2026-09-10 [live]:

```
arrival rate      41.2 /min        queue depth   6,977
enrichment rate   10.0 /min        oldest wait   261.8 min
net              +31.2 /min
```

**Is current capacity capable of preserving deployer resolution?** By
throughput alone, no. Inside the shortest window (Ethereum, 10.2 min) 102
candidates can be enriched against 422 arriving -- a structural loss of ~76%
for candidates that depend on the window. What the exact-transaction route
changes is which candidates depend on it: creation-feed rows carry a
transaction and are age-independent, and they were 381 of 837 detections
(~45%) in the sampled window. Pool-feed rows still depend on the log
window. [live]

### Semantic resolution states

Eight states replace one `NO_DEPLOYER` code plus free text. [code] The
distinction that matters operationally is `evaluable`: `PROVIDER_RATE_LIMITED`,
`PROVIDER_FORBIDDEN`, `HISTORY_TOO_DEEP` and `UNSUPPORTED` mean the pipeline
never reached a verdict, so an absent alert is a coverage gap; `NOT_A_CREATION`
and `DEPLOYER_RESOLVED` mean it did. A provider failure is no longer rendered
as an alert dismissal.

### Dashboard data contracts

* **Discovered deployers** read `deployments` LEFT JOINed to alerts, so a
  wallet that never alerted appears with `alerts = 0`. It previously read
  `deployment_alerts` alone, which made the tab a second view of the alert
  list -- empty during a zero-alert period while thousands of deployers sat
  in the record. [code]
* **The zero-alert funnel** reports detected / resolved / unknown / enriched
  / alerted plus the resolution and disposition breakdowns, so "deployers =
  0" is never inferred from "alerts = 0". [code]
* **Detection coverage** is rendered from the scanner's own capability table
  rather than a sentence. The page previously claimed "a new-pool feed
  across all five chains", which stopped being true when the creation scan
  shipped. [code]
* **No dashboard route makes a provider call.** Asserted by failing the
  socket for any non-loopback address across every deployment route. [code]

### Market provider cooldown

DexScreener answered 2,712 calls with 669 refusals -- 24.7% -- and 12 of 19
in one window. [live] Singleflight coalesced concurrent asks for the same
token but did nothing about many different tokens, so every caller after a
429 spent another refusal learning what the last one already knew. A refusal
now parks the host for `DEX_COOLDOWN_SECONDS` (20) and callers go straight to
the Jupiter/GeckoTerminal fallbacks that already existed and were already
working (4/4 and 2/2 in the same window). Verified: one 429 followed by 25
different tokens makes zero further calls, and the host reopens when the
window clears. [code]

### Known limitations

1. **The queue cannot drain, and rows will age out unexamined.** [live]
   Measured across 5 consecutive passes: arrivals 17–38 new rows/pass against
   an enrichment budget of 10, `waiting` growing monotonically 5,969 → 6,012,
   `oldest_waiting_age` 13,274s → 13,548s. `/health` states this itself:
   *"never at this rate ... candidates over that age are retired unexamined."*
   The 24h stale horizon is what bounds the backlog; the backlog had not yet
   reached it, so `STALE` was still 0 during the window. The oldest cohort
   does drain (5 → 3 → 1 rows in that second before moving on), so the
   fairness reserve is working — it is simply outpaced.

2. **Deployer resolution fails once a candidate is older than the chain's log
   lookback window.** [live] The EVM route walks back from the chain head, and
   `max_log_lookback` is 64 blocks on Ethereum — **12.8 minutes** of history —
   against a backlog running ~3.8 hours behind. Measured against live pools:
   Solana 8/8 at ~5 minutes, Base 8/8 up to 23 minutes, Ethereum 1/8 with
   everything past 33 minutes returning *"no logs in the recent range"*. This
   is the direct cause of `NO_DEPLOYER 33/50` above, and it means limitation 1
   and this one compound: the longer the queue, the fewer candidates are
   resolvable at all.

3. **The creation feed cannot tell a new token's first mint from an
   established token's routine mint.** [live] `_events` keeps the earliest
   mint log per contract *within the scan window*, and the only guard is
   `MAX_MINTS_PER_TOKEN = 40`. USDC on Base
   (`0x833589fcd6edb6…`) was observed being emitted as a `token_creation`,
   and its stored `deploy_tx` is a routine 2026 mint rather than its creation
   — the explorer names a different transaction entirely. These rows currently
   fail resolution rather than producing false alerts, but the permanent
   record is polluted, and that record is what first-ever verdicts read.

4. **`deploy_tx` is captured and never used.** [code] `deploy_mints` stores
   the transaction hash of the mint log it detected; `intel/deployer` re-
   derives the transaction by walking logs instead. Using the stored hash
   would be one call and age-independent — but per limitation 3 it is not
   reliably the creation transaction, so it cannot simply be trusted. Fixing
   3 is a precondition for fixing this.

5. **Funding trace is one hop.** [code] §16 permits 2–3; only the direct
   funder is walked.

6. **`funded_buy` has no detector.** [code] The trigger is listed in the
   settings vocabulary and marked pending in `/deployintel`; nothing can
   currently emit it, and the toggle refuses rather than storing a preference
   nothing reads.
---

---

## 11c. Token validation, tradeability and risk

Added after deployment alerts scored 98/100 on tokens that could not be sold.
The premise of the change: **a deployment signal and a trade rating are
different numbers**, and the system had only the first.

Three results now, stored separately and rendered separately: [code]

| | answers | lives in |
|---|---|---|
| DEPLOYMENT SIGNAL | how interesting the deployer is | `intel/deploy_score` |
| TRADEABILITY | whether a route exists both ways | `intel/token_validation` |
| RISK | what is obviously wrong with the token | `intel/deploy_risk` |

### What can actually be established [code]

| Check | Solana | EVM | Source |
|---|---|---|---|
| buy route | ✅ quote | ❌ no quote path | Jupiter `lite-api` |
| sell route (round trip) | ✅ quote | ❌ no quote path | Jupiter `lite-api` |
| liquidity / venue | ✅ | ✅ | existing market blob |
| mint / freeze authority | ✅ | n/a (ERC-20) | Helius mint account |
| contract verified / proxy | n/a | ✅ | Blockscout `/addresses` |
| holder concentration | ✅ | ✅ | `audit/quote` (pool share excluded) |
| **LP lock / burn** | ❌ | ❌ | **no provider — reported UNKNOWN** |
| tax / blacklist / transfer hooks | ❌ | ❌ | not measurable in this build |

No provider was added. The quote endpoint is the same host `audit/market.py`
already calls for Jupiter market data.

### The round trip, and the measurement that shaped it [live]

Sellability is quoted by buying 0.05 SOL of the token and selling back exactly
what that buy would produce. An earlier draft quoted a fixed dust amount:

    fixed dust sell   6 of 6 tokens "No routes found"   -- 100% false positive
    round-trip sell   4 of 6 route fine, 97.2-99.7% back

The dust version would have hard-blocked four tokens that trade perfectly.

### Blockers vs warnings [code]

Hard blocks are for CONFIRMED conditions only, and the list is three long:
`NO_ACTIONABLE_ROUTE` (the venue itself refuses), `NO_POOL`, and
`VERY_LOW_LIQUIDITY`. Everything else warns, including a refused sell leg --
a pool minutes old may not have its reverse leg indexed, and one call cannot
tell that from a sell restriction. `block_sell_failures` makes it a block for
a chat that wants it.

### Limitations this introduces [limit]

1. **Tradeability can only reach VERIFIED on Solana.** No EVM chain in this
   build has a quote path. Ethereum, Base, BNB and Robinhood report
   UNSUPPORTED, which is never ACTIONABLE. (`require_tradeable` used to be
   named here; it was removed in .108 -- see the actionability section.)
2. **LP lock status is never establishable.** Reported UNKNOWN on every chain.
   The UI must not render that as unlocked.
3. **A quote proves a route, not a transfer.** Nothing here simulates a
   transaction, so a token with a transfer hook that fails only on execution
   would still quote.
4. **The two original bad alerts are annotated, not blocked**, under the
   default policy. They carry TRADEABILITY: BUYABLE_ONLY and RISK: MEDIUM.

---

## 11d. Actionable vs intelligence-only

The token validation in §11c established WHAT IS TRUE about a token. It did not
say what RayTrack was telling you to DO, and the default policy let this go out
as an ordinary Telegram card: [live]

    SIGNAL: 98 EXCEPTIONAL
    TRADEABLE: not checked
    RISK: not_checked

Every field is accurate. Together they tell an operator nothing, and the card's
shape -- identical to a fully verified one -- implies they should act.

### The fourth concept [code]

| | answers |
|---|---|
| DEPLOYMENT SIGNAL | how interesting the deployer is |
| TRADEABILITY | whether a route was established |
| RISK | what is wrong with the token |
| **ACTIONABILITY** | **what RayTrack is telling you to do** |

`ACTIONABLE` / `INTELLIGENCE_ONLY` / `BLOCKED`, in `intel/actionability.py`.

### Capability-aware policy [code]

    chain CAN quote a route   -> verification REQUIRED for an actionable alert
    chain CANNOT              -> INTELLIGENCE_ONLY, and the card says why

Only Solana can quote (`services/token_check.QUOTABLE`). Requiring
verification uniformly would silence four chains and look broken; sending
anyway is what produced the card above. An unsupported chain is never called
tradeable and never called untradeable -- it is called unverifiable.

`alert_mode` defaults to `actionable_only`. **This means Ethereum, Base, BNB
and Robinhood send nothing to Telegram by default**, and an operator on those
chains must choose `actionable_and_intel`. That is a deliberate trade and the
Alerts page says so in generated text.

### The bad alerts, re-run [live]

| case | signal | tradeability | actionability | telegram |
|---|---|---|---|---|
| rich dormant, $39,822 pool, no sell route | 98 | BUYABLE_ONLY | INTELLIGENCE_ONLY | no |
| rich first-ever, no sell route | 98 | BUYABLE_ONLY | INTELLIGENCE_ONLY | no |
| tradeability never checked | 98 | NOT_CHECKED | INTELLIGENCE_ONLY | no |
| on Base, nothing quotable | 98 | UNSUPPORTED | INTELLIGENCE_ONLY | no |
| venue refuses outright | 98 | NO_ACTIONABLE_ROUTE | BLOCKED | no |
| verified Solana token | 98 | BUYABLE_SELLABLE_VERIFIED | ACTIONABLE | **sends** |

Live pass, 60 deployments observed / 12 validated: [live]
3 actionable, 5 intelligence-only, 4 blocked; 3 verified, 9 unknown, 0 failed.

### Current values [code]

    MAX_ENRICH_PER_POLL   36
    alert_mode            actionable_only
    min_liquidity         $1,000
    max_allowed_risk      HIGH
    block_sell_failures   off (BUYABLE_ONLY is already non-actionable)

`require_tradeable` was REMOVED. It contradicted `alert_mode`: on, an
unverified candidate came out BLOCKED; off, the same candidate came out
INTELLIGENCE_ONLY -- two settings deciding one thing in opposite directions,
and the card could not say which had spoken. A stored value from before the
change is ignored rather than honoured.

### One control per decision [code]

| decision | controlled by |
|---|---|
| confirmed conditions, and this chat's floors | the risk gate (`deploy_risk.gate`) |
| whether a verified route is required | `actionability.decide` — capability-aware, not a setting |
| whether INTELLIGENCE_ONLY reaches Telegram | `alert_mode` |
| whether an unverified sell blocks rather than warns | `block_sell_failures` |

Final Telegram behaviour: ACTIONABLE sends; INTELLIGENCE_ONLY sends only under
`actionable_and_intel`; BLOCKED never sends.

### BUYABLE_ONLY is UNVERIFIED, not a confirmed failure [code]

`token_check` establishes that the buy routed and the sell leg did not answer.
Mapping that to `SELL_CHECK_FAILED` -- "the sell leg was refused" -- claimed a
finding nobody made. Two separate flags now:

    SELLABILITY_UNVERIFIED        what BUYABLE_ONLY actually means
    SELL_CHECK_FAILED_CONFIRMED   a sell established as failing

Nothing in this build can produce the second. It exists so the first cannot
quietly occupy its meaning.

### The card never prints an internal state [code]

    VERIFIED          both legs quoted
    UNVERIFIED        a leg did not answer -- never "not checked" alone
    NOT VERIFIABLE    this chain has no quote path; not a fault
    FAILED            the venue refused, or there is no usable market

Suffixed with the actionability, so a reader is never left holding a bare
state name: `TRADEABILITY: NOT VERIFIABLE — INTELLIGENCE ONLY`.

### Limitations [limit]

1. **Only Solana can be actionable.** No EVM quote path exists without a new
   provider.
2. **LP lock is never establishable** on any chain. Reported UNKNOWN, which the
   UI must never render as unlocked.
3. **A quote proves a route, not a transfer.** Nothing simulates execution.
4. **The default silences four chains.** Intentional, reversible in one
   setting, and stated on the Alerts page.

## 11e. Launchpad attribution, 2026-09-11 [live] [test]

### The supported set [code]

| Platform | Identified by | Confidence |
|---|---|---|
| Pump.fun | creation program | VERIFIED |
| Bonk.fun / LaunchLab | creation program | VERIFIED |
| Stonk.fun | Jupiter label `stonkfun`; issues through LaunchLab | PROVIDER |
| Bags.fm | creation program | VERIFIED |
| Boop.fun | creation program | VERIFIED |
| Meteora DBC | creation program | VERIFIED |
| Jupiter Studio | Jupiter label `jup-studio`; issues through Meteora DBC | PROVIDER |

Retired, so not selectable, not attributable and not in Select All:
Printr, Moonit, Dexlab, Moonshot, tren.ch, Heaven, Believe, Daos.fun,
Virtuals, Token Mill. Old rows keep the name they were saved with. Jupiter
*routing* is refused by rule rather than by a list entry.

Stonk.fun was retired in .119 as "named by no provider". That was a reading
of GeckoTerminal alone. Jupiter labelled 71 of 139 fresh launches `stonkfun`
in one measured window, so it is back.

### Evidence, strongest first [code]

creation program (VERIFIED) > provider label (PROVIDER) > pool venue (WEAK).
Never a token's name, symbol, website or socials: `launchpads.attribute()`
takes no parameter those could arrive through.

A **front end** issues through another entry's program. Stonk.fun uses
LaunchLab; Jupiter Studio uses Meteora DBC. The chain can prove only the
infrastructure, so a provider label naming a front end on the *same*
infrastructure refines the verdict: the protocol is the front end, confidence
is PROVIDER, `corroborated` is true, and the infrastructure is kept. A label
naming a platform on *different* infrastructure is a disagreement. The chain
wins and the disagreement stays in the evidence.

A stored verdict never gets weaker on a re-check (`record_deployment`), except
through that refinement.

### What was broken, found by running the real pipeline [live]

- The pool feed discarded GeckoTerminal's `relationships.dex`, so venue
  evidence never reached attribution.
- Jupiter's launchpad label was never fetched. Every live event had
  `launchpad=None`, so provider attribution had never run once, and Jupiter
  Studio, which has no program, could never be attributed at all.
- The alias table had `letsbonk` and `jup studio`, but Jupiter writes
  `letsbonk.fun` and `jup-studio`. Labels are now normalised: case, spaces,
  dots, dashes and underscores are ignored.
- Rows excluded early (for example no liquidity) never reached attribution.

Two live Solana passes through `pass_once` into a throwaway store:

| | first run with labels | final |
|---|---|---|
| launches stored | 58 | 71 |
| no platform | **27** | **2** |
| `stonkfun`-labelled → Stonk.fun | 2 of 4 | **2 of 2** |
| "unrecognised" labels reported | `pump.fun`, `met-dbc`, `stonkfun` (wrong) | none |

The unrecognised-label report first asked the table for rows with a label
and no protocol, which measures whether attribution *ran*. It now asks
`launchpads.recognises()`.

### Cost [code]

About one batched Jupiter search per eight claimed Solana launches (the batch
size `market` measured against single reads), and only for claimed rows
lacking a label. The label is stored in `launchpad_label`, so it is never
fetched twice. Venue attribution is free because it's on the event already.

### Where it is shown [code] [test]

`/deployerstatus` and the dashboard's **Launchpads** tab read the same
function (`deploy_status._protocols`), so they cannot disagree. Neither calls
a provider. For a label-identified platform, NOT_DETECTED is reported only if
labels were read in the window; with none read it is UNVERIFIED, which is a
gap in what we can see, not a quiet platform. `/deployintel` and the dashboard
both have a platform selector. *All platforms* ticks every supported one and
still excludes launches no platform was established for. *Any* removes the
filter.

### Limitations [limit]

1. **Stonk.fun and Jupiter Studio depend on Jupiter's label.** Without it a
   Stonk launch reads as Bonk.fun / LaunchLab and a Studio launch as Meteora
   DBC, which is true of the infrastructure. A candidate Stonk program
   (`J7pourVw…`) appeared in both readable creations but could not be proven
   exclusive, because every other LaunchLab pool reachable had over 1,000
   signatures and no readable creation. It is not used as an identifier.
2. **Bags.fm, Boop.fun, Bonk.fun and Jupiter Studio produced no launches in
   any live test window** (a few minutes each). Their programs were verified
   in the discovery pass. The live flow has not yet been observed attributing
   one of them.
3. **Labels exist on Solana only.** EVM chains have no launchpad attribution.

---

## 12. Known limitations

> §13l adds six more, all of them about what a WALLET page can and cannot say,
> and all of them printed on the page itself rather than left to be inferred.

1. **The machinery gate is EVM-only.** `MACHINE_TXS` lives in `judge_base`.
   It cannot simply be copied: it needs `txCountExact`, and Solana's enrichment
   stops at 3,000 signatures, so `exact AND ≥50,000` is unsatisfiable there. On
   Solana the protection against a bridge solver wearing a WHALE badge is a
   human `flags.is_quiet` and the GMGN bot/arb labels.
2. ~~**Nothing writes `transactions` rows yet.**~~ Since `.124` the Helius
   webhook writes each tracked Solana wallet's own signed transactions, so
   automation, bot and arbitrage accrue real samples [TEST]. EVM and untracked
   wallets still have none [LIMITATION].
3. **Ethereum's public RPC serves ~96 blocks of logs.** Handled by
   `max_log_lookback=64` and chunked catch-up, but a stall longer than
   `64 × 6` blocks still loses the oldest blocks — reported in the log rather
   than skipped silently.
4. **BNB and Robinhood cannot do dormant, freshie or whale.** Stated on every
   card via `chain.missing_signals()`.
5. **`intel/` is not wired into the Telegram cards** beyond the enrichment
   tail. `/walletcheck` still uses the original path.
6. **Auxiliary test suites, as of 2026-09-11** [test]: `test_discord.py`
   passes, with no network access (it made 15 Helius requests a run until the
   RC audit stubbed its address check). `test_cards.py` passes (its stale
   "unavailable" expectation now names the card's deliberate wording).
   `test_commands.py` still has **17 stale failures**: `/id`, `/tier`, `/mute`,
   `/unmute` and the admin-only `/add` model, all removed or redesigned before
   2026-09-04. `test_policy.py` and `test_parse.py` are manual live scripts that
   need a real Helius key and were not run.
7. ~~**The dashboard builds but has not been run against a live bot.**~~
   Superseded 2026-09-11 [live]: the real app was served locally over a store
   seeded by live Solana passes through `pass_once`, and Deployment
   Intelligence was opened in a browser. Alerts, Detected, Launchpads,
   Deployers and Unresolved all render populated, and every API request the
   page made returned 200. The run was local, not against production's
   Postgres, and auth was disabled in that process only, so the login gate
   itself was not exercised in the browser. It is covered by the socket-guard
   route test, which asserts 401 without a token.

---

## 13. Remaining risks

1. **Single provider per chain.** No failover for any explorer or RPC.
2. **`test_policy.py`'s stale double means cluster and escalation alerting is
   unverified.** This is the highest-value cheap fix available.
3. ~~**`dcord/` is broken at import**~~ — **wrong, and worth keeping because
   it was wrong in a specific way.** Measured 2026-09-11: `dcord`, `dcord.api`,
   `dcord.alerts`, `dcord.fmt` and `dcord.bot` all import cleanly, and
   `discord.py==2.7.1` is pinned in `requirements.txt`. What was broken was
   `test_discord.py`, which still imported `audit.menu` — a module deleted
   with `/audit` in a2be465 — and asserted that `/id` and `/audit` answer,
   two commands that no longer exist. So a router test could only ever fail,
   the script was unrunnable, and nobody saw either fact. Fixed rather than
   removed: **Discord is a supported surface** and `python test_discord.py`
   now reports `all discord checks passed` [test].
4. **All state on one container's disk** unless Postgres is provisioned.
5. **Robinhood's Cloudflare posture may change in either direction** — re-probe
   with `validate_chains.py` each release.
6. **No Postgres has been exercised.** The dual-backend layer is tested against
   real SQLite; the Postgres path is tested for SQL generation only. Still
   true on 2026-09-11: production's `/health` reports `store.backend:
   sqlite`, schema 20.

---

## 13b. Measured cost, 2026-09-11 [live] [test]

Everything here was counted rather than estimated. Query counts come from a
cursor wrapper around `data/engine`, request rates from the poll intervals in
`dashboard/web/src`, provider figures from the `api_usage` table.

### Dashboard database queries per request [test]

| Endpoint | Before | After | What it was |
|---|---|---|---|
| `/health` (public) | **254** | **24** | one alert read per candidate, plus one delivery check per candidate PER CHAT — so it grew with the number of rooms |
| `/deployments/alerts` | 49 | **2** | one tradeability read per row, against a limit of 500 |
| `/intel/wallets/{c}/{w}/performance` | 20 | **4** | five window reads, five of them the identical open-position count |
| `/intel/wallets/{c}/{w}` (dossier) | 61 | **45** | carries the above |
| `/wallets/{c}/{w}` | 17 | **10** | carries the above |

Measured against a seeded store of 500 deployments / 400 alerts / 300 wallets
with two chats enabled. The `/health` figure is the one that mattered most:
it is polled, and the old shape was rows × rooms.

### Browser request rate [code]

| Page | Before | After |
|---|---|---|
| Command centre (the default route) | **790/hr** | **420/hr** |
| Health | 420/hr | 300/hr |
| Alert detail | 300/hr | 201/hr |
| Scan detail | 240/hr | 181/hr |
| API usage | 240/hr | 200/hr |

The command centre was ten endpoints on six clocks; it is `/command` plus
`/alerts` now. 180/hr of every figure is the always-on status bar and activity
feed, which is why none of them reaches zero.

### Provider calls [code]

- One `/addresses/{token}` per EVM creation candidate instead of two.
  `_confirm_creation` and `deployer.resolve` wanted two fields of the same
  body and each fetched it.
- No dashboard GET reaches any provider. Asserted with a socket guard over
  every route, not read off the source [test].

### Queries that grow with the record [test]

Nothing deletes a deployment (the record is the product), so a query that
scans the whole table gets slower every day. Measured on SQLite at three
sizes; production arrives at ~39 rows/min, about 1M rows in 2½ weeks.

| Query | 50k | 250k | 1M | Status |
|---|---|---|---|---|
| `collect()` whole-table `COUNT(*)`, twice a pass | 0.0ms | 2.3ms | 10.5ms | **replaced** by a `MAX(id)` bracket, constant (<0.01ms). Small on SQLite, which production runs today (`/health` `store.backend`, read 2026-09-11); it is a full scan on Postgres |
| funnel, 24h window | 4.4ms | 23ms | 101ms | **fixed**: `COALESCE(detected_at,0)` hid a NOT NULL column from its index |
| `/health` funnel, all time | 17ms | 85ms | 404ms | not changed: `/health` is not Railway's health check here |
| `queue_health` status GROUP BY, once a pass | 5.7ms | 43ms | 211ms | **not changed; a known limitation.** It needs a status summary kept on write, which is a design change, not a fix |

### What is NOT claimed

The wall-clock latency of `/health` in production did not visibly change
(~0.5s before and after), because it is dominated by the round trip to
Railway and by the other work the endpoint does. The query reduction is real
and is measured; the visible latency win is on Postgres, where 230 saved
queries are 230 saved network round trips rather than 230 in-process reads.

---

## 13c. Queue and Telegram, 2026-09-11 [live]

### The deployment queue, before and after the free-rejection sweep

Both readings are two samples 75 seconds apart from production's own
`/health`, on releases .110 and .111.

| | .110 | .111 |
|---|---|---|
| waiting | 8,522 | **3,035** |
| oldest waiting | 9h 22m | **4h 51m**, and falling |
| arrivals | 51.1/min | 44.0/min |
| enrichment | 25.1/min | **32.0/min** |
| net | **-26.0/min** | **-12.0/min** |
| past freshness window | 6,025 | **708** |
| deadline passed before enrichment | 4,028 (21.1%) | 1,792 (8.7%) |
| detected rows never judged | 44.6% | **14.7%** |

**The queue is still GROWING**, at 12 a minute against 26 before. It is not
fixed and this report does not say it is. What changed is that the budget is
no longer spent reaching verdicts that need no provider call: 5,500 rows left
the queue with their reason recorded rather than waiting to be claimed and
dismissed one slot at a time.

Coverage -- the share of everything detected that ever reached enrichment --
is **22.7%**, effectively unchanged from 22.1%. Sweeping does not enrich
more candidates; it stops wasting slots on ones that were never going to
qualify. Raising coverage needs either a higher budget (which buys throughput
with provider load) or a cheaper candidate.

### Telegram [test]

`callback_data` across all five chains, worst case: **60 bytes of 64**
(`a:tk:ed:robinhood:` plus a 42-byte address). Nothing is over. Built through
`render.cb()`, which returns None rather than a truncated string.

`/watchlist` reads the durable snapshot first and calls a provider only for
rows it cannot answer or that are over ten minutes old. Previously up to one
DexScreener call per row on every open.

## 13d. Release-candidate audit, 2026-09-11 [live] [test] [code]

Against `2026.09.11.121` (baseline zip identical to `HEAD`), fixes shipped as
`.122`.

### Tests [test]

| Suite | Result | Network attempts |
|---|---|---|
| `tests.py` | 512 tests, 5,659 checks, ALL PASS | 0 |
| `pytest` | 12 passed, 1 skipped (`--live` only) | 0 |
| `test_discord.py` | all checks pass | 0 |
| `test_cards.py` | 22/22 | 0 |
| `test_commands.py` | 27 pass, **17 stale** (see §12.6) | 0 |
| `test_policy.py`, `test_parse.py` | manual live scripts, not run | — |
| dashboard `tsc` + `vite build` | clean; build reproduces the committed bundle | — |

Network attempts were counted with a socket and DNS guard loaded into every
interpreter. Before this audit three normal tests reached providers and
passed on the swallowed failure: `test_a_stuck_scan_can_be_cancelled_and_restarted`
(Helius, DexScreener), `test_joining_a_watch_that_already_exists` (DexScreener,
GeckoTerminal, Jupiter) and the Discord pasted-mint check (15 Helius requests a
run). All three are hermetic now, with unchanged assertions.

### Fixed

- **Provider keys could reach stored and served error text.** Status errors
  carry the request URL; `str(e)[:90]` of one against a keyed Helius or
  env-configured RPC URL reached into the key, and deploy-pipeline errors are
  served by the public `/health`. `audit/redact.py` now strips URLs to their
  host and removes `key=`/token values at every such sink [test].
- **`/remove` asked only `TELEGRAM_CHAT_IDS`** whether anyone still followed a
  wallet, so one room could drop a wallet from the shared registry while an
  unlocked room still followed it. It now asks the alert audience [code].
- **Launchpad mute grid moved under the finger** (seen on a real client): the
  conditional «Unmute all» row shifted every button. The row is permanent [test].
- **`/deployerstatus` queue line printed a signed net** («-13.1/min») that read
  as shrinking and was not the depth change. It names the two rates [code].
- **`/deployintel` did not say what it sends.** Default `actionable_only` sends
  verified-route launches only (Solana); the panel now says so [test].
- **Retired launchpad labels** (e.g. `moonshot`) were reported as unrecognised.
- **Unknown dashboard routes** showed React Router's raw error screen; a
  catch-all now shows «No page here» [live].
- **The public `/announce` note** was the multi-chain release text; rewritten.

### Live verification [live]

- Telegram, bot DM, real client at phone width: `/deployerstatus` (production
  data), launchpad mute and unmute, `/deployintel` panel and Launchpads
  submenu, `/help`, the «/» autocomplete (24 commands; 34 in the owner DM),
  `/watch` + `/unwatch`, `/watchlist`, token alert settings (opened, cancelled),
  `/dormantlist`, `/walletcheck` (EVM chain picker, Ethereum card), `/scan`
  progress. Every tap edited in place; no duplicate messages.
- Dashboard: every page and five detail pages on a local instance over a
  seeded store; auth disabled in that process only. Production's dashboard was
  not opened (it needs the admin token).
- Production queue, nine samples over 8.2 min on `.121`: depth flat at
  2,307–2,326, oldest ~2h25m, 43–47 arrivals vs 32 enrichments a minute,
  `expired_before_enrichment` +23. Stable, not shrinking.

### Measured [test]

All 77 dashboard GET routes at 1x and 10x data: query counts constant except
`/intel/tokens/{c}/{t}/export` (9 → 29, grows with wallets). Response size grows
with data on `/tokens/{c}/{t}` (its wallet list has no LIMIT), `/intel/export`
and `/intel/dormant/export` (exports, by design). `/command` costs 48 queries
per request, constant. Not changed.

### Open

1. ~~**Rate-limited deployer lookups are finalised, not retried.**~~
   Fixed in `.124` (§13e).
   `deploy_resolution.RETRYABLE` is defined and used nowhere; such rows are
   FILTERED as NO_DEPLOYER («could not be identified»). 14,243 production rows.
2. **EVM launches never send under the default alert mode**, and the mode is
   dashboard-only.
3. **The queue does not drain**: arrivals exceed enrichment; depth is held flat
   by filtering and expiry, not by throughput.
4. **Postgres: NOT LIVE VERIFIED.** No Postgres environment exists here and
   production runs SQLite.
5. **`transactions` rows are never written** (`repo.record_transaction` has no
   caller), so bot/arbitrage/automation scores stay `None` in production.

## 13e. Final diagnostic: why no deployment alerts, 2026-09-11

Release `2026.09.11.124`. Tags: [LIVE] measured on production or on live
chains, [TEST] asserted by the suite, [CODE] read off the code, [LIMITATION].

### The zero-alert window

Production, last 100 enriched candidates, three chats enabled [LIVE,
`/health` `alert_diagnosis`]: NO_DEPLOYER 65, NOT_TRADEABLE 18,
INSUFFICIENT_EVIDENCE 7, NO_TRIGGER 5, AWAITING_POOL 2, ESTABLISHED_TOKEN 2,
WOULD_ALERT 1. Token validation ran **0** times, so tradeability and risk
never blocked anything. The one WOULD_ALERT candidate met none of the chats'
own trigger floors; one chat also had 32% CHAIN_DISABLED.

Local instrumented run, 8 live passes, 288 candidates assessed through the
production `pass_once`, default settings [LIVE]: 0 reached WOULD_ALERT. First
stopping reason: ESTABLISHED_TOKEN 43%, INSUFFICIENT_EVIDENCE 31% (only 2
axes measurable; inflated locally, where no Helius client was passed and
Solana wealth could not be read — production passes one), NO_DEPLOYER 11%,
NO_TRIGGER 7% (scored 25–51, no rich/first/dormant/funded condition),
NOT_TRADEABLE 7%.

**Root cause:** mostly no qualifying candidate under the current settings
(A), with deployer resolution failing on most of the rest (C/F). Of Solana's
rate-limited lookups, 20 of 23 were this code's own 15-second RPC cooldown
refusing the call, and every one was finalised. Not B, not G
(`duplicate_suppressed` 0).

### Fixed in .124

- **Provider refusals were final.** A rate-limited or failed deployer lookup
  was stored FILTERED as NO_DEPLOYER although `RETRYABLE` existed and the
  cooldown's docstring promised a retry. It now takes the queue's FAILED
  path: backoff from 15 minutes, 3 attempts, inside the freshness window
  [TEST]. Re-running the lookup later for 24 such candidates resolved 20
  (83%); 4 were genuinely too deep [LIVE].
- **The diagnosis replay dropped the launchpad**, so production reported one
  chat 100/100 PROTOCOL_EXCLUDED while the worker's live counts said 2/8
  [TEST].
- **Alert mode is set from Telegram**: `/deployintel` → 🔁 Change mode
  (ACTIONABLE ONLY / ACTIONABLE + INTELLIGENCE ONLY), current mode on the
  panel [TEST].
- **`/deployerstatus`** shows DETECTION, ENRICHMENT and ALERTING as separate
  sections on every page, with the newest detection named [TEST].
- **`transactions` is written** from the Helius webhook: each tracked
  wallet's own signed transactions, as delivered. Automation, bot and
  arbitrage features have real samples from now on [TEST]. A sample, not
  full history; EVM and untracked wallets still have none [LIMITATION].

### Fixed in .125

- **`/deployerstatus` straight after a restart** read "— waiting ·
  enrichment lag never" while 2,491 rows waited [LIVE, production]. The
  worker's in-process queue view is empty until its first pass; the card now
  reads the queue from the store until then [TEST].
- **A newest detection with no symbol yet** read "$?" — Robinhood creations
  arrive before their metadata [LIVE]. It is named by its address [TEST].

### Telegram smoke on production [LIVE, bot DM, .124]

| Check | Result |
|---|---|
| `/deployerstatus`: DETECTION, ENRICHMENT, ALERTING on Overview, Chains, Launchpads, Health, Recent | pass |
| A launchpad mute survived the deploy restart (Boop.fun still 🔕) | pass |
| Unmute all → "Nothing muted"; the keyboard keeps its height | pass |
| Overview reached from every page | pass |
| Refresh pressed twice quickly → one edited message, nothing duplicated | pass |
| `/deployintel` shows Alert mode ✅ ACTIONABLE ONLY with its explanation | pass |
| 🔁 Change mode → both modes explained, the current one ticked | pass |
| Switch to ACTIONABLE + INTELLIGENCE ONLY, press it again, switch back | pass |
| Every tap acknowledged (no stuck spinner) | pass |

### Production after .124 [LIVE, `/health` 2.4 h after the deploy]

Last 100 candidates: NO_DEPLOYER **37** (65 before), ESTABLISHED_TOKEN 20,
INSUFFICIENT_EVIDENCE 16, NO_TRIGGER 10, NOT_TRADEABLE 9, AWAITING_POOL 8;
validated 0. 115 refused lookups wait for their retry (13 scheduled in the
last pass). One chat reads PROTOCOL_EXCLUDED 75/100 — its own launchpad
filter, no longer the replay's 100/100. The queue still grows: 44.4 arrivals
against 32.3 enriched a minute, oldest waiting 2.4 h [LIMITATION].

### Cost and coverage [LIVE, local run]

| Measure | Value |
|---|---|
| Provider calls per candidate | mean 1.94, p50 1, max 8 |
| Time per candidate | mean 0.77 s, p50 0.43 s |
| DB work per candidate | 22.4 reads, 10.4 writes |
| Share of pass time in assessment | 84% |
| Cheap rejects per pass | 18 of 36 claimed |
| Stored rows never claimed in the window | 42% |
| Re-seen events (duplicates, merged) | 50% |

Most expensive outcomes per candidate: NO_TRIGGER 5.3 calls, tier-3 4.8,
INSUFFICIENT_EVIDENCE 3.3. The budget was **not** raised: nothing measured
shows provider headroom for it, and the refused lookups were the larger waste.

Deployer resolution by chain [LIVE, local]: Base 19/19, BNB 17/17, Robinhood
13/16, Solana 58/83 (23 rate-limited), Ethereum 5/9 (4 history too deep).
Methods: `oldest_signature` (Solana) 58, `rpc_first_log` (EVM) 54.

### Still open

1. Postgres: **NOT LIVE VERIFIED** — no environment here; production runs
   SQLite.
2. The queue still takes more than it enriches; 42% of rows were never
   claimed in the local window.
3. Ethereum's creation scan mostly finds existing tokens (85% refuted).
4. BNB and Robinhood cannot reach three scoring axes without wallet data.

## 13f. Core optimization pass, 2026-09-12

Release `2026.09.12.129`. Tags: [LIVE] measured on production or against live
chains, [TEST] asserted by the suite, [CODE] read off the code, [LIMITATION].

### What was actually costing

Eight production passes, sampled 20s apart [LIVE]: 78.2 detections a pass,
36 claimed (the budget, every pass), 32.6 enriched, 77.8 provider calls.
Exclusions across those passes: **NO_DEPLOYER 208, NOT_TRADEABLE 14,
ESTABLISHED_TOKEN 13** -- 89% of every enrichment outcome was "the wallet
behind this could not be identified".

Two causes, both measured:

1. **The exact-transaction resolver could not reach the launches it was
   written for.** `_evm_from_tx` reads the creation transaction by hash --
   one call, age-independent -- and `known_tx` was passed to it only when the
   explorer CONFIRMED creation. The explorer cannot confirm a factory deploy;
   it returns no creation record at all, which is what most real launches
   look like. Those rows fell through to a log walk bounded by the chain's
   lookback (64 blocks on Ethereum, about 13 minutes), which a queued
   candidate has usually outlived [CODE].
2. **Refusals we generated ourselves spent candidates' attempts.** 84 of 288
   assessed candidates came back PROVIDER_RATE_LIMITED, and production had
   skipped 1,594 calls on the host cooldown in an hour [LIVE]. Each one
   consumed an enrichment slot and one of the candidate's three attempts, so
   a token could be closed as unresolvable having never been asked about.

### EVM creation precision [LIVE]

One scan window per chain (base 240 blocks, ethereum 40, robinhood 240),
every candidate checked against the explorer's own creation record: **143
emitted candidates, of which 3 were confirmed creations (2%), 88 were
provably refuted (62%) and 52 unresolvable (36%)**.

The free discriminator, from logs the scan already holds:

| Distinct transactions the supply minted in | Candidates | Confirmed creations |
|---|---|---|
| 1 | 78 | 3 |
| 2 | 27 | 0 |
| 3 or more | 38 | 0 |

So refuting at three transactions and more than one block removes **38 of 143
candidates (27%) for free, and no confirmed creation** [LIVE]. The threshold
deliberately keeps the two-transaction case: a launch that mints a team
allocation or an LP position separately is the most legitimate multi-mint
shape there is, and a lost launch cannot be recovered later while a wasted
explorer call can [TEST].

### Before and after, same pipeline, live chains

| Measure (eight passes each, live chains) | Before | After |
|---|---|---|
| Candidates assessed | 288 | 247 |
| Refuted free on the FIRST pass, before any lookup | 0 | 21 |
| Refuted free over eight passes | 72 | 90 |
| Candidates left in the queue by a parked host | 0 (no such path) | 41 |
| Ended NO_DEPLOYER | 31% | 5% |
| Deployer named | 30% | 51% |
| Refused by our own cooldown | 29% | 2% |
| Provider calls per candidate | 1.76 | 2.58 |

The first three rows are the changes themselves. The rest are **not a
controlled comparison**: the two runs are different eight-minute windows on
live chains, with a cold store each time, and the candidate mix differs
(Ethereum supplied 99 of 106 EVM candidates in one and 102 of 105 in the
other). Calls per candidate rose because more Solana lookups SUCCEEDED --
292 calls to the Solana RPC against 167 -- not because more were wasted.
The controlled measurement of the refutation is the ground-truth table
above; the production effect is measured after the deploy.

### Fixed

- **Routine minting is refuted for free**, in `free_exclusion` and in the
  bulk sweep, from two counters the mint scan now keeps [TEST].
- **A factory launch is resolved from the mint already seen**, when the
  explorer answered and holds no creation record, guarded by the free
  single-transaction evidence and by `_evm_from_tx`'s own mint-count refusal
  [TEST].
- **A candidate refused by our own cooldown keeps its attempts** and its
  place in the queue; parked chains are not claimed into [TEST].

### What production did, measured

Nine sampled passes on each release. `.129` shipped the three fixes; `.130`
and `.131` repaired the throughput they cost.

| Per pass | .128 before | .131 after |
|---|---|---|
| Detections | 78.2 | 123.1 |
| Of which from the pool feed | 14% | 31% |
| Enrichment slots used | 32.6 | 30.2 |
| Provider calls | 77.8 | 93.2 |
| Candidates sent back for a retry | 8.5 | 1.2 |
| Arrivals a minute | 20.6 | 42.5 |
| Enriched a minute | 33.0 | 30.5 |
| Queue over the window | 2,110 → 1,947 | 1,746 → 1,658 |

The queue still drains with arrivals at twice the rate. Calls per pass rose
with detections, not with waste: calls skipped by the RPC cooldown went from
**1,594 an hour to 0**, because a parked host is no longer called into at
all -- the slot is handed to a chain that is answering (18 of 36 in one
sampled pass, all 18 refilled).

**The correction worth recording.** Releasing a parked candidate (`.129`)
without refilling its slot cut enrichment to 17.4 a pass and the queue's net
drain from 12.4 a minute to 1.5. Deferring it inside the pass (`.130`)
recovered part of it. Only claiming a replacement (`.131`) restored the
budget. Handing work back is not the same as moving it, and only the
production numbers showed the difference.

### Still NO_DEPLOYER

91% of exclusions on `.131`, against 89% before. The exact-transaction route
only serves candidates detected since `.129`: the fix reads `mint_txs` and
`mint_blocks`, and every row already in the queue has them NULL. The backlog
was ~1,700 rows at the deploy [LIMITATION].

### Not fixed, and why

- **GeckoTerminal refuses the pool feed on production.** Solana's pool feed
  errored on 8 of 8 sampled passes and the other four chains on 6-8 of 8, so
  86% of detections came from the EVM mint scan alone [LIVE]. The same
  endpoint answers 200 from this machine, so it is Railway's shared egress
  being rate limited, not the call pattern. Solana and BNB are pool-only, so
  Solana launch detection is largely dark in production [LIMITATION].
- **Solana deployer resolution still runs on the public RPC**, which parks
  about 20% of the time [LIVE]. Moving it to the Helius key already
  configured would fix both, and is a capability change this pass was told
  not to make [LIMITATION]. **Done in `.134`, see 13g.**

---

## 13g. Dashboard shell and Solana on Helius, 2026-09-13 to 09-15 [live] [test]

`.134` (commit `9376acd`): the admin dashboard rebuilt around one page
registry (`lib/nav.ts`), one live-data store (`lib/refresh.tsx`) and URL
state (`lib/urlstate.ts`); Solana deployer resolution moved to Helius behind
an hourly allowance. The Helius key was replaced on Railway the same day.

### Helius, one hour before and after the key swap [live]

| | Old key (09-13) | New key (09-15) |
|---|---|---|
| Calls | 3,255 | 1,245 |
| Rate limited | **1,816** | **0** |
| Failures | 1,816 | 5 |

The new key's webhook was read directly: active, enhanced, `SWAP`, 92
addresses (84 tracked wallets and 8 watched pools), pointing at `/helius`
with an auth header set. The LIST endpoint returns `accountAddresses`
empty -- only the single-webhook read shows them, so do not diagnose a
missing webhook from the list. A webhook left on the old key's account
cannot double-alert: `app.py` drops a signature it has already seen.

### Solana deployer resolution [live]

Counters since the restart that followed the key swap:

| Answered by Helius | Answered by the public RPC | Helius refused, public took over | Sent to public because the hour's allowance was spent |
|---|---|---|---|
| 2,281 | 2,809 | 1 | 3,416 |

The 300-call allowance is reached every hour (301 at the sample). All-time
resolution totals, same store:

| | 09-13, before `.134` | 09-15 | Added |
|---|---|---|---|
| DEPLOYER_RESOLVED | 28,360 | 39,852 | +11,492 |
| HISTORY_TOO_DEEP | 30,260 | 37,224 | +6,964 |
| PROVIDER_RATE_LIMITED | 19,272 | 19,791 | +519 |

Of outcomes added since, 2.7% were rate limited, against 24.9% of every row
before. That is not a controlled comparison: the key swap landed the same
day and removed Helius's own refusals too [LIMITATION].

**HISTORY_TOO_DEEP is now the largest failure.** Both routes write it --
Solana after 4,000 signatures without reaching the creation, EVM when the log
range has expired -- and the all-time total cannot say which. `.135` adds
`queue.resolution_24h` (chain, feed, launchpad, state; a day on
`ix_deploy_detected`, recomputed at most every ten minutes) so the next fix
goes to the route that is actually failing. On Solana a deep history also
costs up to four Helius calls for no answer, which spends the allowance.

### Queue [live]

Enriched 28.1 a pass against 52.7 arriving: the backlog is growing again,
with detection up since the pool feed recovered.

### Dashboard [test]

Verified against a seeded store in the browser, every page and detail page:
navigation, Back to the remembered list, Ctrl+K, Clear all, the Launchpads
table, System health, API usage by feature and chain. The Command Centre
makes `/command` and `/alerts` only, plus the shell's `/health`. All 96
dashboard routes call `_auth`; the public `/health` carries no secret.

### Not done in this pass

Everything listed here as not done was done in `.136`-`.140`; see 13h.
**Postgres: NOT LIVE VERIFIED** -- production reports `backend: sqlite`.
`test_commands.py` fails 17 checks identically on the commit before this
pass; the script also exits 0 when it fails.

---

## 13h. Detection that keeps up, and the rest of the finalization brief, 2026-09-15 to 09-16 [live] [test]

`.135` measurement, `.136` Robinhood/BNB resolution, `.137` discovery and
tickers, `.138` sells and logs, `.139` the mint scan, `.140` store load.

### Why HISTORY_TOO_DEEP was the largest failure [live]

`.135` split resolution by chain, feed and launchpad over a day. Of 1,077
HISTORY_TOO_DEEP: **Robinhood 782 (73%)**, BNB pool feed 209, Solana 84. Three
causes, found in order, each hiding the next:

1. **No explorer, so no creation proof.** The creation check needs an explorer;
   Robinhood has none, so its launches never reached the exact-transaction
   route. `.136` proves creation from the chain's own state at detection --
   `eth_getCode` at the block before the first mint, which Robinhood's node
   answers truthfully for 3,600-7,200 blocks and refuses (not lies about)
   beyond. Live, 600 blocks: new tokens CONFIRMED, existing ones REFUTED,
   including one that minted once in one transaction.
2. **Block times wrong in the chain table.** BNB 0.45s (table: 3), Robinhood
   0.1s (table: 2). Deadlines read 6.7x and 20x too long, and Robinhood's
   2,000-block log walk covered three minutes. `.136` corrected both and added
   `Chain.mint_search_blocks` (Robinhood 2,000,000; BNB 7,000), a mint-filtered
   search the nodes serve far wider than a full log walk. BNB's free node
   refuses anything past ~8,000 blocks from the head, paged or not.
3. **The mint scan itself was days behind.** Measured 2026-09-16: Robinhood's
   cursor **3,851,748 blocks (about 4.5 days) behind** the head -- 240 blocks a
   pass against ~600 produced a minute -- so every "first mint" enriched that
   day was days old, beyond both the proof and the search. Base's cursor had
   sat for hours on three blocks holding 5,016 mint events: ten blocks
   answered HTTP 500, thirty "backend response too large", and the narrowing
   stopped at thirty. `.139`: a two-hour backlog cap (skipped blocks reported
   as a pass error), several windows a pass, Robinhood 1,500 blocks a window,
   narrowing to one block on a size refusal or HTTP 500, and a single block
   refused for size stepped over and named.

Live check with production's cursors (local store, read-only against the
nodes): Base skipped 129,430 blocks and read 720 (323 events); Robinhood
skipped 3,851,748 and read 6,000 in four windows (475 events) in 9s. Proven
Robinhood launches resolved **15 of 15** on the exact-transaction route.

On production after `.139`: Base caught up on the first pass; Robinhood went
from 72,000 blocks behind (after the jump) to 51,060 ten minutes later while
its node returned intermittent 429s. About eight minutes later (21:07 UTC,
`.140` live) it was **40,724 blocks behind** -- the cursor gained 15,000 blocks
while the head moved 4,664, a net ~1,300 blocks a minute, so on that rate it
reaches the head in roughly half an hour. Base was 49 blocks behind, Ethereum 8.
At 21:37 UTC Robinhood was **1,349 blocks (about two minutes) behind**, Base 70,
with no pass errors; the waiting set had grown to 7,994.
The 24-hour resolution split is still dominated by launches detected before
`.139` (Robinhood mint feed: 927 HISTORY_TOO_DEEP against 19 resolved); a
post-fix split is **NOT MEASURED** until that window rolls over. Catching up
also raised arrivals to 266 a minute against 32.7 enriched a minute, so the
waiting set grew to 5,171.

### Queue, 24h (`queue.outcomes_24h`, first available 09-15) [live]

| | 09-15 (first read) | 09-16 |
|---|---|---|
| Detected | 7,446 | 12,050 |
| Enriched | 26.5% | 27.7% |
| NO_DEPLOYER | 16.8% | 13.8% |
| ESTABLISHED_TOKEN | 5.6% | 5.5% |
| STALE | 13.9% | 27.3% |
| Wait p50 / p95 | 28m / 119m | 31m / 120m |

STALE rose with detection volume (arrivals ~53 a pass against ~28-31
enriched); the queue is capacity-bound, and nothing in this pass raised
concurrency.

### Bugs found and fixed [test]

| Severity | Bug | Fix |
|---|---|---|
| High | Robinhood mint scan 4.5 days behind; every Robinhood launch detected days late | `.139` backlog cap, chunks, 1,500-block windows |
| High | Base mint scan stuck on a mass-mint range | `.139` narrowing to one block, HTTP 500 narrows |
| High | Discovery discarded the scan's per-holder facts (`positionUsd` read as `usd`) | `.137` read the scanner's fields; facts kept beside scores |
| High | Tracked wallets' sells never recorded; no position ever closed | `.138` `_record_leg` from the webhook |
| High | Robinhood/BNB block times wrong (20x / 6.7x) | `.136` measured values |
| Medium | Wallet alerts list never sent `intel` -- Signal column blank for every scored alert | `.137` |
| Medium | Secrets reachable in logs; `tg()` network-failure description carried the bot-token URL onto public `/health` | `.138` stream masking, redaction |
| Medium | Discovery runs, scans, deployment rows showed addresses where a ticker was known | `.137` `token_labels` / `fill_symbols` |
| Medium | Deployment card had no launchpad line | `.137`, evidence-only |
| Medium | Search: scan hits opened the users page; unindexed token-OR-deployer scan | `.134` |
| Low | Command Centre polled a third endpoint for launchpads | `.134` folded into `/command` |
| Low | Activity page duplicated the feed's request | `.134` |
| Low | Clicking a control inside a clickable row also opened the row | `.137` |
| Low | Token page alert rows reloaded the whole app | `.136` |
| Low | Claims stamped wall-clock time while the backoff used the pass clock | `.140` |

### Store load [test, local at production-like volume]

160,000 deployments and 400,000 api_usage rows:

| Read | Before | After |
|---|---|---|
| `deployer_summary_stats` 24h (Command Centre, 30s) | 1,677 ms | 583 ms, response cached 15s |
| `usage.summary` + `breakdown` 24h (API usage) | ~3,000 ms a load | cached 60s |
| `queue_health` all-time totals | full GROUP BY every pass | once per 10 min |
| waiting-row filters | full scan (`COALESCE`) | `ix_deploy_queue` |

### Dashboard and Telegram

Every page named in the brief was opened against a seeded store and checked
for errors, including detail pages, quick views, filters and Back. Telegram
at phone width in the bot's DM: /deployerstatus (and its Launchpads tab, which
edits in place), /deployintel, /watchlist -- two short buttons a row, nothing
clipped. The Helius webhook on the new key: active, 92 addresses.

### What the fix did, measured 2026-09-16 05:22 UTC [live]

Eight hours after `.140`, with the 24-hour window now mostly post-fix data.
Robinhood's cursor sat **216 blocks (about 22 seconds) behind the head**, and
the only pass error left was a rate-limited pool feed.

| Chain, 24h | Launches | Resolved | Too deep |
|---|---|---|---|
| Ethereum | 630 | 626 (99.4%) | 3 |
| Base | 2,129 | 2,076 (97.5%) | 52 |
| BNB | 1,691 | 1,388 (82.1%) | 303 |
| Solana | 5,127 | 3,959 (77.2%) | 650 |
| **Robinhood** | 4,856 | **3,304 (68.0%)** | 1,191 (24.5%) |

Robinhood was 86 of 1,270 (6.8%) resolved eight hours earlier, against 82.4%
HISTORY_TOO_DEEP. All-time counts moved by 7,591 DEPLOYER_RESOLVED against 562
HISTORY_TOO_DEEP over those hours -- about thirteen resolved for every one too
deep, where the all-time ratio is 1.3:1.

The queue is now the whole of the remaining problem: 39,509 detected in the
day, 28.8% enriched, 31.4% stale, 9,260 waiting, 74 arriving a minute against
29 enriched, wait p50 1h56m and p95 6h15m. Detection got five times faster;
enrichment did not move.

### Phone width, every page [test, seeded store]

`.141`. All 23 navigation pages plus the token, wallet, alert and scan detail
pages measured at 375px: the document is 375px wide on every one, so nothing
scrolls sideways. Three pages did before, and the causes were three:

- a grid item's default `min-width: auto` is as wide as its content, so a
  panel holding a wide table grew the page instead of letting `.table-wrap`
  scroll (API usage; `.grid > * { min-width: 0 }`);
- Discovery's address field asked for 220px in a row narrower than that, and
  the row did not wrap;
- a wallet timeline row is a flex row holding a full token address, which is
  wider than a phone, and it did not wrap either.

Also checked at that width: the menu drawer (opens, and now closes on Escape
as well as on the veil and on navigation), the command palette, and the
quick-view drawer's `min(420px, 100vw)`.

### Still not verified

**Postgres: NOT LIVE VERIFIED** (production runs SQLite). Per-route API
latency and DB query counts are on the admin `/health`, which needs the admin
token and was not read in production. Per-launchpad alert counts were not read
from `/deployerstatus`; the 24h total across all chains was 1, which bounds
every launchpad's count at 1.

---

## 13i. Brief 3: data correctness, filters, detail pages, callback gate, 2026-09-16 [test] [local]

`.145`. Base was `.144` (another session's server-side column sort, saved
views, pinned/recent, grouped search, loading/error states).

### Bugs found and fixed

| Severity | Bug | Root cause | Fix | Verified |
|---|---|---|---|---|
| High | Every WATCHED token's page lost its whole market section | `_token_market` called `.values()` on `watch.chats`, which `watch_service.one()` returns as a list | read `seats`; earliest room's cap | test |
| High | Buttons kept working in locked rooms and during lockdown (incl. tracking, which spends provider calls; list pages, which show tracked wallets). A custom client can also send any callback data | `handle_callback` never checked `access.is_allowed` | acknowledge-only unless allowed room or owner | test_commands |
| Medium | Same token priced on the watchboard, unpriced on its page | token page read snapshots only; watchboard preferred the fresher in-process reading | one `_cached_market` rule, with LIVE/STALE | test |
| Medium | Launch-feed FDV labelled market cap on the token page, the deployments table and the Telegram card | label | `measure: fdv`, "FDV" everywhere | test |
| Medium | Alpha feed's chain filter reached 3 of 6 event kinds | `chain_clause` only on observation queries | chain, kind and floors on every query | test |
| Medium | A stalled Solana feed made every launchpad read NOT_DETECTED ("nothing launched") | no feed-health input | ERROR state when the feed is stalled or silent | test |
| Medium | Activity listed repeated provider errors row by row | ungrouped read | grouped by provider/category/status with a count | test |
| Medium | `test_commands.py` and `test_cards.py` exited 0 with failures; 17 command checks were stale | no exit status; tests written for the admin-only `/add`, `/id`, `/tier`, `/mute` | rewritten to the room-scoped design; `SystemExit(1)` | 44/44 |
| Low | Watchers' "Provider calls" was a literal 0 in the page; zero statuses showed "—" | hardcoded; missing keys read as unknown | from tracking health; real zeros once loaded | QA |
| Low | Token list `first_mcap` was `MIN(trigger_mcap)` | wrong aggregate (unused) | renamed `lowest_mcap` | code |
| Low | Command Centre widgets one per row, half the screen empty | flat list | dense adaptive grid | QA |

### What is new

Deployment detail (pipeline trail, first stop, per-chat verdicts), launchpad
detail, quick views for alert / deployment / launchpad with contextual actions,
chain tabs, filter chips and a first/last pager with server totals on Tokens,
Alerts, Deployments, Dormant and Wallets; Part 26 filters (launchpad,
tradeability, risk, actionability, signal floor); Candidates lifecycle tabs
with matching counts; Watchers tabs, next check and an explained empty state;
Dormant gap/confidence presets; Rankings sample floor (raise only) and
compare-top-5; Performance by chain and alert type with meaningful-sample
charts; token page holders (from the newest stored scan), risk/tradeability
panel with explicit unknowns, chart ranges with real-timestamp markers, trade
price/venue; Command Centre queue, provider and activity widgets on `/command`;
bell events for a queue losing launches, a launchpad feed in ERROR, a
deployment card sent, Telegram refusing sends; `/deployerstatus` per-chain
enrichment rate, queue and lag, and refused sends; queue `value_coverage` by
priority band and `creation_precision` for the mint scan.

### Not done

Postgres NOT LIVE VERIFIED (no instance; static finding: boolean/integer SQL in
older usage queries). `/walletcheck` still shows no stored RayTrack record --
`audit/` may not import services, so it needs a caller-side hook. Production
dashboard not opened (admin token).

---

## 13j. The parts brief 3 left PARTIAL, 2026-09-17 [test] [local]

`.147`. Everything below is covered by an offline test that ran with the
network guard and logged no outbound connection.

### Bugs found and fixed

| Severity | Bug | Root cause | Fix | Verified |
|---|---|---|---|---|
| Medium | The deployment export ignored the page's chain, launchpad, tradeability, risk, actionability and signal filters | `/deployments/export` took `window` and `trigger` only | `recent_alerts(**filters)` applies `_recent_where` to the deployment; the page sends every filter | test, local (URL captured) |
| Low | Public `/health` published both groups' Telegram chat ids | per-chat breakdowns keyed by id | `_anonymise_rooms`: "room N", same numbering in both; worker state untouched | test |
| Low | API usage showed GeckoTerminal at 7 calls/day while it fed 147,511 launches | the new-pools poll never called `usage.record` | one row per page, 429 as rate limited | test |
| Low | Telegram failures readable only as "400"/"403" (63 of 451 in a day) | status was the HTTP code | status is `"<code> <kind>"` | test |
| Low | Tokens list MC fell back to FDV silently | `mcap_usd or fdv_usd` | `mcap_measure: "fdv"` and an FDV tag | test |
| Low | Candidates tabs stopped at 60 rows under counts of 84 without saying so | fixed page size | "showing 60 of 84" | local |
| Low | Watchers' "View tracked" opened the WATCHER status list | wrong link | Candidates → Tracked | local |

### What is new

`/walletcheck` shows the stored RayTrack record through a hook `commands.py`
installs (`audit/` still imports no `services/`). Candidates has a Tracked tab
over the webhook list (`store.py`), counted from the same rows. Launchpads are
searchable (supported registry only). Tokens and Wallet alerts have the
Columns control. Saved views offer the Part 46 examples. Queue triage adds 8
for a supported launchpad venue and 8 for a proven creation (Part 33).

### Measured locally (QA store, TestClient, median of 7, before = `.146` worktree)

| Route | .146 | .147 | Size |
|---|---|---|---|
| `/command` | 139.8 ms | 152.9 ms | 7.2 KB |
| `/deployments?window=7d&limit=100` | 77.9 ms | 76.9 ms | 186 KB |
| `/deployments` + chain + protocol | 29.5 ms | 29.1 ms | 187 KB |
| `/tokens?limit=100` | 2.1 ms | 2.2 ms | 6.8 KB |
| `/alerts?limit=80` | 5.9 ms | 5.4 ms | 58 KB |
| `/intel/dormant?limit=150` | 5.9 ms | 5.6 ms | 73 KB |
| `/search?q=pump` | 7.2 ms | 7.5 ms | 2.2 KB |
| `/health` (admin) | 84.5 ms | 86.9 ms | 4.0 KB |

No route got meaningfully slower. The deployments list is the heaviest
payload (about 1.9 KB a row).

### Verified in production after deploy (2026-09-17, `.147`) [live]

- Public `/health`: no `-100…` chat id anywhere; the diagnosis breakdown reads
  `room 1`, `room 2`.
- API usage: GeckoTerminal went from 7 calls/day to 13 within minutes of the
  deploy, so the new-pools poll is now counted.
- Bot DM: `/walletcheck` on a tracked wallet shows **IN RAYTRACK -- Status
  OBSERVED · tracked · tier A**; Record and Wallet page buttons edit in place
  and the section survives paging; Record says "rate-limited" rather than
  "no record" when GMGN refuses.
- Bot DM: `/deployerstatus` → Launchpads → tap Boop.fun shows "muted" and
  "Unmute all (1)"; tapping again returns "Nothing muted". Deploy alerts are
  off in the DM, so the toggle changed nothing that sends.

`.148` removes three unreferenced helpers found by a reference scan of
`commands.py`, `audit/`, `services/` and `dashboard/api.py`, one of them a
fail-open `_is_admin` (True for everyone when no admin ids are set).
`wallet_intel.refresh_trust` is also unreferenced but is a real scoring job
nothing schedules yet -- kept and noted, not deleted.

### Still not done

Postgres NOT LIVE VERIFIED; reading the SQL, the first boot on Postgres is
expected to fail at schema creation (integer defaults on BOOLEAN columns) --
see `SOURCE_OF_TRUTH.md`, "Postgres, statically". Production dashboard not
opened (admin token). Whether the triage weights raise launchpad value
coverage has to be read from production after a day.

---

## 13k. Master finalization: dashboard redesign, Postgres run, launchpad triage, 2026-09-17 [local] [test] [live]

`.149`. Base was `.148` (`bcd2b8b`). Tags: [CODE] read in source, [TEST]
asserted by `tests.py`, [LOCAL] run on the development machine against a
seeded store or a local Postgres, [LIVE] read from production `/health`,
[LIMITATION] known and not fixed.

### What changed in the dashboard [LOCAL] [TEST]

The visible product, not only its plumbing. Verified by running the real app
(workers stubbed, no provider calls) against a seeded store and driving the
browser at 375, 768, 1280, 1440 and 1920 px.

- **Design system.** Navy field with a blue-to-teal brand beam; panels with a
  header band and lit edge; 13.5px base type and 10.5-11px labels (were
  9-9.5px); separate KPI cards instead of hairline cells; segmented controls
  for every tab row; one stroke icon set (`lib/icons.tsx`) replacing unicode
  glyphs, three of which were the same diamond.
- **Shell.** The RayTrack mark is a router link home (`aria-label="RayTrack
  Command Centre"`, no reload -- checked: one navigation entry after the
  click). Six sidebar groups per Part 4, collapsible to an icon rail; a
  drawer under 900px. Top bar: search with the ⌘K/Ctrl K hint, health pill,
  watching count, store, UTC and local clock with the last-refresh age, LIVE /
  PAUSED, speed, refresh, bell, admin menu (density, sign out).
- **Back and breadcrumbs.** A real "← Back to <list>" button above every
  detail page, separate from a Home-first trail ("Home / Tokens / Token /
  $ZCAT"). Checked: Wallets, Wallet Alerts, Detected, Launchpads each
  return to the filtered list they were opened from; a launchpad opened cold
  returns to the Launchpads tab; browser Back/Forward still work.
- **Command Centre.** Six instruments (value, trend against the previous
  window, sparkline, age, link) from one extra block on `/command`
  (`_command_trends`: indexed range counts, cached with the response); eight
  quick actions; the widget grid. Still two polls (`/command`, `/alerts`)
  [TEST].
- **Tokens.** Total / Active 24h / Watching / Alerts 24h; State, Activity and
  Tradeability filters applied in SQL; optional deployer, launchpad, wallet
  count, best signal, tradeability, risk, first alert, peak columns (three
  batched reads); header sorting of the whole set for token, chain, holders,
  alerts, last activity, first alert, peak, drawdown [TEST].
- **Token detail.** Fixed tiles: current MC, MC at watch, at first alert, at
  last alert, detection MC (FDV where that is what was read), peak sampled;
  current liquidity, at watch (NOT MEASURED -- a watch records the cap, not
  the pool), at alert, at detection -- each with its timestamp. Tabs:
  Overview, Holders, Trades, Alerts, Deployment, Risk. Actions: Watch (room
  picker, `/rooms`), Stop watch, Track, Alerts, Compare wallets, Copy CA,
  Explorer, Pin.
- **Wallet Alerts.** Total / Today / Measured / Positive / Unmeasured from the
  server, over chain and type but not outcome [TEST]. Type is the buyer
  category (DORMANT includes DORMANT + WHALE); DCA, BUY, SELL and CLUSTER are
  shown disabled with the reason -- the pipeline does not write them.
- **Wallets.** Status tabs incl. TRACKED (the webhook list); WHALE ($100k
  stored worth, the judge's floor) and AUTOMATED behaviours; Data quality
  segmented; four highlight rankings; both new filters reach the export
  [TEST]. **Wallet detail** is eight tabs with Candidate / Watcher / Track /
  Compare / Copy / Export / Explorer in the header.
- **Discovery, Dormant, Candidates, Watchers, Rankings, Alpha, Performance,
  Activity** keep their data and get first-class filter rows. Discovery
  takes `?chain&token&focus` (the "Run holder scan" action and a token's
  empty Holders tab link to it), shows WHY and MISSING EVIDENCE on every
  card, and has row actions and a CSV of the rows shown. Candidates gets a
  Promote button and SUGGESTED in the lifecycle strip. Rankings get wealth
  and row actions.
- **Deployment Intel.** The tabs lead; the Alerts table is first on its tab
  (rules and "where deployments stop" follow, rules collapsed); the Alerts
  tab takes chain, launchpad, trigger, signal, age, actionability,
  tradeability and risk -- it took window and trigger only [TEST]. New Age
  filter shared with Detected and the export. Launchpads adds chain, per
  hour and an Open link.

Phone width: all 36 routes (27 pages and tabs, 8 detail pages, the not-found
page) measured at 375px, document width 375 on every one [LOCAL].

### Bugs found and fixed

| Severity | Bug | Root cause | Fix | Verified |
|---|---|---|---|---|
| High | On Postgres, 8 tables were never created (api_usage, watch_targets, deployintel_settings, ...) | `BOOLEAN` column with `DEFAULT 1` | `BOOL_` = SMALLINT, bools bound as 0/1 | local PG + test |
| High | On Postgres, every wallet sighting's registry upsert failed | SQLite-only two-argument `MAX()` | `GREATEST`/`LEAST`, registered on SQLite | local PG + test |
| Medium | On Postgres, Health's resolution split and the Fresh ranking failed | `'?'` and `'%'` literals read as placeholders | quote-aware `to_pyformat` | local PG + test |
| Medium | Launchpad launches assessed before going stale only 40.2% of the time | launchpad weight 8 lost to any deep unattributed pool | weight 16 (still below rich/dormant deployers) | test; production effect to be read after a day |
| Medium | Command Centre deployment widget showed NOT MEASURED verdicts for every row | its rows skipped the verdict fill | `_with_verdicts` shared with the Deployments route | test |
| Medium | Deployment Intel's Alerts tab ignored every filter but window/trigger | route took two parameters | full deployment filter set | test |
| Medium | Back on a detail page walked through its own tabs | stack compared full URLs | stack compares paths | local + test |
| Low | Changing chain on page 2+ asked the new chain for the old offset | `useUrlState` dropped `page` only | drops `offset` too, except display-only keys | test |
| Low | A clickable DataTable row also fired when its token link was clicked | no inner-control guard | same guard as `ui.Table` | local |
| Low | Search: "zc" found nothing; "%%" matched every deployment of the week | exact symbol only; LIKE wildcards passed through | symbol prefix on `tokens`; wildcards stripped | test |
| Low | `/watchlist` asked DexScreener for tokens the sweep had priced minutes earlier | in-process cache not consulted | cache step after the snapshot, same 10-minute bar | handler test, mutation-checked |
| Low | `/deployerstatus` Launchpads tab had no attributed count | not rendered | "N of M attributed" | test |
| Low | Several stylesheet rules read undefined variables (`--hover`, `--fg`, `--chip`) | never defined | defined | local |
| Low | 404 page reloaded the app | `<a href>` | router `Link` | test |

### Postgres [LOCAL]

First run ever, against Postgres 16.15 on the development machine. After the
fixes above: 53 tables and 65 indexes with no errors; all 101 admin GET
routes and 45 write paths clean on both Postgres and SQLite; durable cache,
cursors, scan diffs, tracking and the legacy import (idempotent) all work.
Details in SOURCE_OF_TRUTH.md, "Postgres, measured". **Not live verified**:
production has no `DATABASE_URL` [LIMITATION].

### Production, read 2026-09-17 ~10:30 UTC on `.148` [LIVE]

Public `/health` only; the admin API (per-feature cost, route latency) needs
the admin token, which this pass did not have [LIMITATION].

Queue, last 24h (`queue.outcomes_24h`):

| | 09-16 (§13h) | 09-17 |
|---|---|---|
| Detected | 39,509 | 50,745 |
| Enriched | 28.8% | 46.5% (23,592) |
| Stale | 31.4% | 21.3% |
| Wait p50 / p95 | 1h56m / 6h15m | 1h57m / 11h11m |
| Waiting now | 9,260 | 10,302 (growing 30.8/min: 63.0 in, 32.2 out) |

Value coverage (assessed before stale): high 100% (11), medium 91.7% (984),
low 72.9% (49,750), **launchpad 40.2%** (16,935: 6,086 assessed, 9,035
stale). Creation precision: Robinhood 69.1% confirmed, Base 57.0%,
Ethereum 18.2% (57.8% refuted). The launchpad figure is what `.149`'s weight
change targets; its effect must be read from the same field a day after
deploy [LIMITATION].

Alert funnel (all-time funnel stages): DETECTED 178,334 → DEPLOYER_RESOLVED
52,152 → INTELLIGENCE_READY 33,672 → SENT 2. Last 100 examined: AWAITING_POOL
46, INSUFFICIENT_EVIDENCE 25, NOT_TRADEABLE 12, NO_TRIGGER 7,
ESTABLISHED_TOKEN 5, NO_DEPLOYER 4, WOULD_ALERT 1. Room 1 additionally
excludes 54 by chain and 31 by launchpad -- its own settings. No threshold
was loosened.

Providers since boot (`state.api`): Helius 14,106 calls (44 cache hits, 121
failures, 0 rate limited, 213 ms); RPC 13,720 (616 rate limited); Blockscout
11,954 (328 rate limited); DexScreener 3,698 (1,682 cache hits = 45%, 152
rate limited); Jupiter 2,632 (59 failures); GeckoTerminal 2,087 (284 rate
limited = 13.6%); Telegram 422 (79 failures = 18.7%); GMGN 214 (16 cache
hits). Solana deployer resolution used the full 300-call Helius hour; RPC
entered cooldown 287 times, the market cooldown 67 times (131 calls
skipped). The durable cache reported 0 hits in 235 lookups since boot --
those are the lookups the in-process cache already missed, dominated by
wallets seen for the first time, not evidence the layer is broken.

### Tests [TEST]

`tests.py` ALL PASS (6,366+ checks before the last additions; final count in
the commit), `pytest` 12 passed / 1 skipped, `test_commands.py` 45 PASS,
`test_cards.py` ALL PASS, `test_discord.py` pass. `test_parse.py` and
`test_policy.py` need a live Helius key and make live calls by design; not
run [LIMITATION]. Frontend `tsc -b` and `vite build` clean.

### Still not done

- Postgres in production (no instance).
- Trust is not a Wallets column: nothing stores it (`refresh_trust` is not
  scheduled), and computing it per row is the N+1 the list exists to avoid.
- Per-feature provider cost and route latency from production (admin token).
- DCA / BUY / SELL / CLUSTER wallet-alert types: not written by the pipeline.
- The launchpad weight's effect on production coverage.
- Webhooks accept unauthenticated posts when their secret is unset; both
  secrets are set in production (`config.helius_auth`,
  `config.telegram_secret` true, `missing: []`).

---

## 13l. The wallet intelligence terminal (v33), 2026-09-18 [test] [local]

The brief: make a wallet page answer the twenty-five questions an operator
actually opens a wallet to settle — why RayTrack found it, what it bought and
sold, what it holds, what it realised over 30 and 60 days, its best and worst
results, where its money came from, what arrived for free — and say plainly
which of those the store cannot answer.

**Status: READY WITH KNOWN LIMITATION.** The limitation is not in the build;
it is the shape of the data, it was already true before this pass, and the
page now states it on every response instead of leaving it to be inferred.

### What the audit found before anything was written

Tracing the pipeline end to end turned up four defects, three of them shipped
and affecting numbers already on screen:

| Found | Where | What it cost | Fixed in |
|---|---|---|---|
| A tracked wallet's buy was sized from its **native balance change** | `app.parse` | A purchase paid in USDC or in held wSOL was stored at the transaction FEE — a $14,000 position at about a cent, and every later sell of it reading as a 20,000x | `flows.py` |
| `alert_performance.status='done'` filtered by five readers | `wallet_perf` x4, `wallet_intel` | The worker writes `'ok'`. **Every** win rate, median ROI, consistency ranking and outcome column read as ungraded in production | `repo.measured_sql()` |
| An unpriced sell left its cost in the bag | `intel/positions.py`, `data/repo.py` | The average entry rose on every exit nobody could price, shrinking every profit reported afterwards | `intel.positions.replay` |
| "Realised PnL over time" plotted sells minus buys | `query_service._realised_series` | Cash flow drawn as profit: a wallet that had just bought showed a cliff | `wallet_ledger.series` |

The second one is the instructive one. It survived because the TESTS inserted
`status='done'` by hand, so each reader was asserted against a spelling the
writer does not produce — "assert the call, not the helper", arriving through
the fixtures. The fixtures now write what the bot writes.

A fifth, latent: `intel/funding.py` lower-cased every address it stored, which
would have corrupted every Solana wallet in `funding_edges`. It had no caller
until this pass added one.

### What was built

**Capture.** `flows.py` reads one webhook transaction into three kinds of fact
— trades, transfers, funding — and `token_transfers` and `funding_edges` have
a writer for the first time (tracked wallets only). Payment is read from where
the wallet ended up, net, with a third-token payment stored UNPRICED. Airdrop
classification is evidence-based: one transaction handing a token to three or
more wallets is a distribution (`likely`); a single transfer from an unknown
address is `transfer_in` and is explicitly **not** called an airdrop.

**Accounting.** `services/wallet_ledger.py` is the one place trades become
money, replaying `intel/positions.py` — weighted average cost, the priced-share
rule, an unpriced sell taking its basis out. `data/repo.py` writes the position
row through the same function, so the stored row and the page are one
arithmetic rather than three that agreed by accident.

**The document.** `services/wallet_terminal.py` assembles nineteen sections
from one ledger read: discovery context, financials, horizons, holdings,
positions, wins/losses, per-token performance, the trade ledger, the replay,
activity, freshie and dormancy evidence, inflows, entry/exit behaviour,
funding, relationships, deployments, alerts and coverage.

**The page.** `/wallets/{chain}/{address}/intelligence` — one request builds
all of it. The paged tables (trades, tokens, activity, replay) call their own
route only when an operator sorts, filters or pages one. Measured in the
browser: opening a wallet is **4 admin API calls**, and the page holds three
clocks.

**Context.** `?from=alert:91` / `token:<ca>` / `dormant` / `discovery:7`
travels with every wallet link, survives a refresh and a copied link, and is
RESOLVED server-side against the record — a context the store cannot support
says so rather than being rendered from the query string.

### The rules the numbers follow

* 30D and 60D are both shown and never substituted. A period longer than
  RayTrack has been able to see the wallet is **refused**, with the days it
  actually covers.
* Unrealised value uses the newest STORED reading, only while it is under 24h
  old, and every figure carries the reading's age. No dashboard GET touches a
  provider.
* Airdrops, claims and mints are valued separately and never enter trading
  PnL. Selling a bag whose cost was never known realises an UNKNOWN, not a
  zero; the money is reported as `unbacked_proceeds_usd`.
* An entry market cap says whether it was **recorded** at the trade or
  **derived** from that trade's price and the supply the latest reading
  implies.

### Verification

| | |
|---|---|
| [TEST] | `python tests.py` — ALL PASS, including 14 new tests, one per defect and per claim above |
| [TEST] | `pytest` 13 golden tests pass; `test_commands.py`, `test_cards.py`, `test_discord.py` pass |
| [TEST] | `tsc -b` clean; `vite build` clean; `dist/` rebuilt and committed |
| [LOCAL] | Seeded store driven in a real browser: four wallet shapes (tracked, alerted-only whale, freshie, empty), replay, filters, server sort, paging, quick view, 375px |
| [LOCAL] | 4 admin API calls to open a wallet; no provider call at all (workers stubbed, no keys in the environment) |
| [LIMITATION] | **Not live verified.** Nothing here has run against production data; the QA store is seeded, and seeded data is not production verification |

### Known limitations, stated on the page itself

1. **For an untracked wallet RayTrack sees only the buys it alerted on.** Its
   sells are invisible, so realised PnL is usually unknown and a position is
   what the wallet BOUGHT, never proof it still holds. `coverage_mode` says
   `alerted_buys_only` and the page prints it.
2. **Transfers, airdrops and funding exist for tracked wallets only.** The
   webhook streams those wallets; nothing has ever looked at the others.
3. **A market cap at a trade is often derived, not measured**, and says so.
4. **Peak market cap is the highest SAMPLED reading**, not a continuous high.
5. **Wallet balance before/after a trade is not recorded.** The webhook
   carries balance CHANGES, not balances, so those columns are NOT MEASURED
   rather than estimated.
6. **`transactions` is still thin**, so bot/automation scores remain `None`
   (§12.2, unchanged by this pass).

---

## 14. Future improvements

1. Write `transactions` rows so automation scoring works in production (§12.2).
   **Decision 2026-09-11: LEFT AS A KNOWN LIMITATION.** The data is not
   cheaply available from the current provider set — it needs a full
   transaction history per wallet, which on Solana means paging signatures
   (capped at 3,000, see CLAUDE.md) and on EVM means an explorer call per
   wallet. `bot` and `arbitrage` therefore return `None` in production, which
   the scorers report honestly as "not enough evidence" and Coverage says out
   loud. Manufacturing the score by adding a paid provider is the one thing
   the brief and the user's standing constraint both rule out.
2. Fix `test_policy.py`'s double; restore cluster coverage.
3. Provision Postgres, set `DATABASE_URL`, run `migrate.import_legacy()` once,
   then measure the API-call drop with the `api_usage` table. **2026-09-17:**
   the code now runs cleanly on a local Postgres 16 (§13k); only the
   production instance and its measurement remain.
4. Secondary RPC/explorer per chain, chosen by the capability table.
5. Wire `intel/` profiles into `/walletcheck`.
6. Build and serve the dashboard bundle from FastAPI.
