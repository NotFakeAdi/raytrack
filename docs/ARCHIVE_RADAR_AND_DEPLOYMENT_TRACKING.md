# ARCHIVE — DEX Radar and Deployment Tracking

**Status: RETIRED. Nothing described here runs.** Both subsystems were removed
from the product in `.383`. No worker starts them, no route serves them, no
table stores them, and no command reaches them. This file is the only thing
left, and it exists so the work can be rebuilt rather than re-derived.

Read this before proposing to bring either back. Most of what follows is not
code — it is the measurements that decided each number, and those are the
expensive part.

---

## Why they were retired

Both were CHAIN-WIDE TOKEN MONITORING, which `docs/RAYTRACK_OBJECTIVE.md`
names as a thing this product is NOT. RayTrack is wallet-first: track useful
wallets, auto-watch what they buy, measure outcomes, excavate winners' early
buyers, promote the wallets that repeat. A feed of every new token on Solana
answers a different question, and it answered it expensively:

- `deployments` was **844MB of a 2,542MB store** — the largest table by a
  wide margin, at roughly 1.2M rows, on a Railway volume billed by usage.
- Solana alone produces about **55,000 new pools a day**. The whole five-stage
  design below exists to throw almost all of them away cheaply, which is a lot
  of machinery whose only output is "no".
- The radar's funnel ended in a table. Of the tokens it admitted, the number
  that became a watch through evidence rather than through a human pressing a
  button never justified the surface area.

What survived is listed under "What was deliberately kept" below.

---

## PART 1 — DEX RADAR

### The funnel

    DEX UNIVERSE -> CHEAP FILTER -> CANDIDATE -> LIGHT OBSERVATION

A candidate cost one row. It became a real Token Watch only on EVIDENCE: a
tracked wallet bought it, several did, or the market moved in a way the stored
numbers could already see.

**The cost rule, which is the only reason it was affordable:** one listing read
per enabled preset per pass, and nothing per candidate. The filter ran over
rows the listing had already returned. A token that failed was stored as SEEN
and never asked about again unless it came back through the listing on its
own. A radar that spent one provider call per candidate would have cost more
than everything else in the product combined.

### Modules

| File | Owned |
|---|---|
| `services/radar.py` | ~3,600 lines. Presets, bounds, `passes`, the sweep, the universe, the candidate funnel, escalation |
| `intel/source_gate.py` | The Pump.fun + Raydium hard source gate (fail closed) |
| `intel/volume_regime.py` | SURGING / STEADY / UNKNOWN from stored volume readings |
| `services/dex_paid.py` | DexScreener paid-promotion feed (three list endpoints, no key) |
| `services/dex_seen.py` | Top-by-volume and trending pools, priced on arrival |
| `dashboard/product_api.py` | `/radar*` routes |
| `dashboard/web/src/pages/Radar.tsx`, `RadarSettings.tsx`, `components/RadarFilters.tsx` | The UI |
| `docs/RADAR_FIELDS.md` | Every bound, what answered it, and what did not |

### Tables

```sql
radar_presets     -- a saved filter: ~40 bound columns (min/max mc, liquidity,
                  -- holders, volume, change_24h, tx, buys, sells, buy_ratio,
                  -- unique_buyers, tracked_buyers, dev_pct, socials, dex,
                  -- dex_paid, token_type) + cursor_ts/cursor_id, UNIQUE(name)
radar_chains      -- chain -> enabled. An ABSENT row means ENABLED, so a new
                  -- chain is on by default and the table holds only exceptions
radar_candidates  -- what radar saw: chain, token, seen_at, mc, liquidity,
                  -- holders, volume_24h, age_sec, dex, state (SEEN/ESCALATED/
                  -- DROPPED), source (SWEEP/MANUAL/WATCHLIST), escalate_why,
                  -- dropped_why. UNIQUE(chain, token, preset_id)
dex_pools         -- tokens ON the dex (top-by-volume, trending). Arrive PRICED:
                  -- fdv, mcap, liq, vol24h, change24h, buys/sells/buyers,
                  -- pool_created_at, venue. UNIQUE(chain, token)
dex_paid          -- tokens somebody PAID DexScreener to promote. A claim about
                  -- INTENT, not about origin. UNIQUE(chain, token)
```

`dex_pools` and `deployments` were deliberately separate, and the reason is
worth keeping: `deployments` was the launch feed and could only ever hold what
it caught ARRIVING — `new_pools` covers about thirty seconds of Solana per page
against 55,000 new pools a day, and **a pool missed in a gap is missed for
ever, because that endpoint never shows it again.** `dex_pools` was the other
half: one page of top-by-volume spans ages from hours to three years.

### The defaults the owner actually wanted

Settled after four rounds of complaint, and this is the version that was right:

```python
UNIVERSE_DAYS   = 1825          # five years. NOT one year, not static
STARTING_FILTER = {"min_age_sec": 0, "max_age_sec": None,
                   "min_mc": 250_000, "max_mc": None,
                   "min_liquidity": 25_000}
```

**Never cap the highest market cap.** A `max_mc` ceiling is why `500k–1M`,
`1M–5M` and `5M+` were silently not offered at all — they sat entirely above
the filter's own ceiling, so they could never match, and the UI dropped them
before the owner ever saw them. Three separate bug reports came from that one
default. If this is rebuilt: `max_mc = None`, and the band strip must print the
active range beside the chips so a missing size says why.

**A band showing zero has to say what rejected them.** The counts were in the
response the whole time and were hidden behind a "show why" link. Print the
top-2 rejection reasons inline.

### The source gate (`intel/source_gate.py`)

A hard gate: admit only tokens whose ORIGIN is Pump.fun, plus what reached
Raydium. Fail closed.

```python
PUMP_MINT_SUFFIX = "pump"       # Pump.fun mints carry a ground vanity suffix
PUMP_CURVE_VENUES = {...}       # the bonding curve
RAYDIUM_VENUES    = {...}
GRADUATED_VENUES  = {..., "pumpswap"}   # see below
RADAR_SOURCE_GATE       # env: strict mode
RADAR_GRADUATION_VENUES # env: override the graduated set
```

**Four bugs this gate cost, all worth knowing before rebuilding one:**

1. **A PROVIDER floor admitted nothing.** `deploy_worker` attributed origin
   from the venue, which is WEAK evidence, so a gate demanding provider-grade
   origin refused everything. Fixed by accepting the bonding-curve venue and
   the mint suffix as origin evidence.
2. **Zero Raydium graduations, ever.** Pump.fun stopped graduating to Raydium;
   it graduates to **PumpSwap**. The gate admitted 4 tokens. After adding
   pumpswap to the graduated set: **147**.
3. **The gate ran on 1 of 4 sources.** It was applied inside one universe
   builder instead of once over the assembled universe. Run it ONCE, over
   everything, before hand-picked rows are added.
4. **`deployments.venue` held two facts.** Newest-wins overwrote the BIRTH
   venue when a token graduated, so a token counted as graduated or not
   depending which pool was looked at last. Venue went into `_KEEP_EARLIEST`,
   and **graduation became one-way**: a non-Raydium venue can no longer replace
   a Raydium one.

The venue backfill (`venue_pass`) parked dead mints with a NULL venue and a
`VENUE_RETRY_S = 6h` cooldown, because it otherwise re-asked the same dead
mints for ever. And a provider refusal was distinguished from "no pool" by a
`_covered` set returned from the batch call — without it, an outage read as a
finding.

### The batch-call facts that made it cheap

- **GeckoTerminal `tokens/multi` IS a real batch**: 30 addresses per call,
  `include=top_pools` gives the venue in the same response.
- **DexScreener's multi-address call is NOT a batch**: it returns 30 **pairs**
  in total, not 30 tokens.
- GeckoTerminal's `new_pools` row carries `volume_usd.h24` and
  `price_change_percentage.h24` **free**, in the same response as fdv and
  liquidity. The original shaper discarded both, so a volume bound could only
  ever answer "quiet (no volume_24h in the listing)" and a price-change bound
  was written off as needing a per-token call. It needs no call at all.
- Socials are NOT free. `new_pools` carries none; DexScreener's pair row has
  them in `info`. Hence a separate `socials_at` column, because NULL in
  `twitter` otherwise means both "no account" and "nobody looked".

### HTTP API (all under `/admin/api`, removed)

```
GET    /radar                        candidates + the bounds the editor renders
GET    /radar/scan                   the live screen
POST   /radar/preset                 create/update a filter
POST   /radar/preset/{id}/enabled
DELETE /radar/preset/{id}
POST   /radar/chain                  enable/disable a chain for the sweep
POST   /radar/candidate              put one CA on the radar by hand
POST   /radar/remove
POST   /radar/link-watchlist         mirror the live watchlist onto the radar
```

### Telegram

`/dexradar` (alias `/radar`) — home rooms only. Stored rows only; it never
called a provider, so it cost nothing.

---

## PART 2 — DEPLOYMENT TRACKING (deploy-intel)

### The five stages, cheap before expensive

    1  DETECT     one feed call per chain per poll     services/deploy_feed
    2  FILTER     free -- the row and what is on record intel/deploy_filter
    3  RESOLVE    2-5 calls, only for survivors        intel/deployer
    4  ENRICH     wealth, history, funding             intel/deploy_funding
    5  SIGNAL     deterministic, no calls              intel/deploy_score

Stage 2 ran BEFORE stage 3 on purpose, even though the deployer is what most
filters want: liquidity and freshness dismissed the large majority for nothing,
and paying three RPC calls to learn a pool has $40 in it spends the budget the
design exists to protect.

**The tier gate inside ENRICH**, which was the single biggest cost cut:

| Tier | What | Calls |
|---|---|---|
| 1 | resolve the deployer | 1–5, and the point of the pass |
| 2 | stored reputation | 0, a local read |
| 3 | wallet worth + funding | 1–3, the expensive half |
| 4 | score and decide | 0 |

Tier 3 became EARNED rather than automatic, behind
`DEPLOY_TIER3_MIN_LIQ` (default $15,000 — deliberately well above
`deploy_feed.MIN_LIQ_USD` of $1,000, which only decides tradeability at all).
Measured live: **4.68 provider calls per enriched candidate**, which is why the
per-poll ceiling could only afford ten a minute while 41 a minute arrived.
With most candidates stopping at Tier 2 the average fell well under two, and
`MAX_ENRICH_PER_POLL` went 12 → 36 for about the same spend.

### Two detection sources, neither complete

- `services/deploy_feed.py` — new POOLS, GeckoTerminal, `source="gt_new_pools"`
- `services/deploy_mints.py` — first MINTS via RPC, `source="rpc_first_mint"`

`deploy_mints` catches a token with no pool and misses a contract that never
mints. `deploy_feed` catches the opposite. **Neither is complete coverage, and
`source` travelled on every row so no reader could claim otherwise.**

### Resolving the deployer

**From the chain, not an explorer.** The route is the token's oldest log, then
that transaction's `from`. Measured 2026-09-10: resolved **15 of 15** tokens
across all five chains. Blockscout's creator field resolved **1 of 10** on
Base — factory deploys return 200 with null.

**BNB and Robinhood can name a deployer but can never read its wallet.** No
explorer, so no worth, no dormancy, no funding trace, and wealth triggers
cannot fire there. The card said so. Those fields were never defaulted to zero.

### Modules

| File | Owned |
|---|---|
| `services/deploy_intel.py` | The five stages. Its docstring was the design |
| `services/deploy_worker.py` | The polling loop that sent what qualified |
| `services/deploy_feed.py`, `services/deploy_mints.py` | Detection |
| `intel/deployer.py`, `intel/deploy_resolution.py` | Who launched it, and how sure |
| `intel/deploy_filter.py`, `deploy_risk.py`, `deploy_score.py`, `deploy_priority.py`, `deploy_funding.py`, `deploy_history.py`, `deploy_disposition.py`, `deploy_funnel.py` | Stage logic |
| `intel/launchpads.py` | Launch platform identification; `resolve_venue_protocol` knew `pump`, `pump-fun` and `pumpswap` are one platform |
| `services/deploy_settings.py`, `deploy_status.py`, `deploy_explain.py`, `deploy_diag.py`, `deploy_export.py` | Per-chat settings, health, "why no alert", dry run, export |
| `data/deploy_store.py` | Rows, alerts, queue |
| `deployintel_menu.py` | `/deployintel` |
| `autonomous/pool_watcher.py` | `deployments` rows → POOL_CREATED / TOKEN_CREATED events |

### Tables

```sql
deployments          -- chain, token, pool, symbol, name, deployer, deploy_tx,
                     -- deployed_at, detected_at, source, kind, deployer_via,
                     -- quality, factory, fdv_usd, liq_usd, vol24h_usd,
                     -- change24h_pct, website/twitter/telegram/socials_at,
                     -- stage, excluded, exclude_detail. UNIQUE(chain, token)
deploy_cursors       -- (chain, source) -> where the log scan got to. Advanced
                     -- only AFTER the rows from that range are committed, so a
                     -- crash mid-range re-reads rather than loses
deployment_alerts    -- what the scorer knew THEN, frozen at alert time.
                     -- UNIQUE(chain, deployment_id, chat_id, trigger)
deployintel_settings -- per chat: enabled, chains, triggers, filters,
                     -- thresholds. Defaults live in the service, never in DDL
```

`quality` was nullable **without a DEFAULT** on purpose. NULL means "not
resolved", which is what let `COALESCE` leave an earlier good verdict alone
when a later read failed. With `NOT NULL DEFAULT 'unknown'` the re-read wrote
the literal string, the upsert then failed the constraint, and a provider
having a bad minute stopped the row's liquidity and market cap updating too.

`deployment_alerts` was separate from `deployments` for the reason `alert_intel`
is separate from `alerts`: it holds what was known THEN and must never acquire a
column that could name a future fact.

### HTTP API (removed)

```
GET  /deployments                      GET  /deployments/stages
GET  /deployments/alerts               GET  /deployments/funnel
GET  /deployments/launchpads           GET  /deployments/launchpads/{key}
GET  /deployments/rules                GET  /deployments/detail/{chain}/{token}
GET  /deployments/rich                 GET  /deployments/deployer/{chain}/{addr}
GET  /deployments/export               GET  /deployments/vocabulary
GET  /deployments/settings/{chat_id}   POST /deployments/settings/{chat_id}
GET  /intel/deployments/diagnose       GET  /intel/deployments/queue
```

### Telegram

`/deployintel` (aliases `/deploy`, `/deployments`) and `/deployerstatus`
(aliases `/deploystatus`, `/feedstatus`). Copy buttons were Telegram
`copy_text` (Bot API 7.11) — `callback_data` cannot reach a clipboard.

### Environment

`DEPLOY_TIER3_MIN_LIQ` (15000), `DEPLOY_RPC_COOLDOWN` (15),
`RADAR_SOURCE_GATE`, `RADAR_GRADUATION_VENUES`. **All four are now dead.**
Remove them from Railway; nothing reads them.

---

## What was deliberately kept

Removing these two subsystems must not cost the product anything it was
actually for. Kept, and still live:

- **The whole wallet-first engine** — `wallet_universe`, `token_watches`,
  `token_watch_wallets`, `token_watch_events`, `winner_buyers`,
  `wallet_candidates`, `discovery_queue`, every wallet ledger and intel table.
- **`services/watch_passes.py`** — `volume_pass` and `coordination_pass` lived
  in `services/radar.py` purely by accident of where they were written. They
  read `token_watches` (the wallet-first watchlist), not radar candidates, and
  they feed live alert triggers. They were MOVED, not deleted.
- **`intel/coordination_live.py`** — coordinated buying on a watched token,
  from `trades` the webhook already writes. One indexed read per watched token,
  no provider call. Nothing in it is marked `verified`, and the reason travels
  with every verdict.
- **`intel/volume_regime.py`** — SURGING / STEADY / UNKNOWN. Reads
  `token_performance_snapshots`, written by pricing passes that still run.
- **`audit/coordination.py`** and `audit/known_services.py` — the `/scan`-time
  bundle and cluster detection, which predates all of this.
- **`RADAR_DISCOVERY` as a watch source constant.** No new watch is created
  with it, but historical rows carry it and a stored row must still be
  describable. Unknown is not zero; a retired source is not a blank one.

## What it would take to rebuild

1. A detection source. The cheapest honest one is still GeckoTerminal
   `new_pools` per chain, plus `tokens/multi` (30/call, `include=top_pools`) for
   venue and price. Budget it before writing it: 55,000 Solana pools a day.
2. A store with a bound. `deployments` had no retention policy and reached
   844MB. Whatever replaces it needs its cap written in `data/retention.py` the
   same day the table is created, not after the volume fills.
3. The tier gate. Do not pay for wallet worth and a funding trace on a $40
   pool. That one change was worth more than everything else in stage 4.
4. The source gate's four corrections above, which are not re-derivable from
   documentation — they came from production counts.
5. A UI that prints its own active range and its own rejection reasons. Both
   bugs that made the radar look broken were the page declining to say what it
   had already computed.

**The lesson that outlived both subsystems:** making a thing report itself
found every bug that reading the code missed. The gate's counts, the venue
pass's venue breakdown and `/health`'s per-block timings each named a cause in
one reading after several rounds of wrong guesses.
