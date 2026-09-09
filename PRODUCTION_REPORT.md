# RayTrack / Phooka — Production Report

Final state after Phases 1–5. Written 2026-09-08 against `2026.09.08.71`.

Every capability claim below was probed live rather than read off the code.
`validate_chains.py` reproduces the probes; the numbers in §2 and §10 came from
running it while writing this.

**Nothing in Phases 1–5 changed what a Dormant, Freshie or Whale alert means.**
The judge, its thresholds, its deduplication and its cards are the code that
existed before Phase 1, and 178 tests / 2035 checks pass against them.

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

## 12. Known limitations

1. **The machinery gate is EVM-only.** `MACHINE_TXS` lives in `judge_base`.
   It cannot simply be copied: it needs `txCountExact`, and Solana's enrichment
   stops at 3,000 signatures, so `exact AND ≥50,000` is unsatisfiable there. On
   Solana the protection against a bridge solver wearing a WHALE badge is a
   human `flags.is_quiet` and the GMGN bot/arb labels.
2. **Nothing writes `transactions` rows yet.** The automation features
   therefore have no samples in production, and `bot`/`arbitrage` return `None`
   there. The engine is correct and tested; the feed is not wired.
3. **Ethereum's public RPC serves ~96 blocks of logs.** Handled by
   `max_log_lookback=64` and chunked catch-up, but a stall longer than
   `64 × 6` blocks still loses the oldest blocks — reported in the log rather
   than skipped silently.
4. **BNB and Robinhood cannot do dormant, freshie or whale.** Stated on every
   card via `chain.missing_signals()`.
5. **`intel/` is not wired into the Telegram cards** beyond the enrichment
   tail. `/walletcheck` still uses the original path.
6. **Auxiliary test suites are stale**: `test_commands.py` (17 failures,
   pre-existing, `/id` and other removed fixtures), `test_cards.py` (1, pins
   wording deliberately improved), `test_policy.py` (2, stale `fake_send`
   double masking cluster coverage), `test_discord.py` (ImportError,
   `audit.menu` does not exist). None regressed during Phases 1–5; all four
   verified identical before and after.
7. **The dashboard builds but has not been run against a live bot.**
   `npm install && npm run build` succeeds (46 modules, 224 kB, TypeScript
   clean under `noUnusedLocals`/`strict`), and the build caught two unused
   imports that shipping unverified would have left in. It has not been opened
   against a running instance, so the API shapes are checked by types and by
   the Python tests, not end to end in a browser.

---

## 13. Remaining risks

1. **Single provider per chain.** No failover for any explorer or RPC.
2. **`test_policy.py`'s stale double means cluster and escalation alerting is
   unverified.** This is the highest-value cheap fix available.
3. **`dcord/` is broken at import** and therefore untested — decide whether
   Discord is supported or remove it.
4. **All state on one container's disk** unless Postgres is provisioned.
5. **Robinhood's Cloudflare posture may change in either direction** — re-probe
   with `validate_chains.py` each release.
6. **No Postgres has been exercised.** The dual-backend layer is tested against
   real SQLite; the Postgres path is tested for SQL generation only.

---

## 14. Future improvements

1. Write `transactions` rows so automation scoring works in production (§12.2).
2. Fix `test_policy.py`'s double; restore cluster coverage.
3. Provision Postgres, set `DATABASE_URL`, run `migrate.import_legacy()` once,
   then measure the API-call drop with the `api_usage` table.
4. Secondary RPC/explorer per chain, chosen by the capability table.
5. Wire `intel/` profiles into `/walletcheck`.
6. Build and serve the dashboard bundle from FastAPI.
