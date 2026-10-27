---
paths:
  - "providers/**/*.py"
  - "services/wallet_backfill.py"
---

# Outside providers and the wallet history backfill (v35)

`providers/` holds every data provider added in v35 behind one set of rules
(`providers/core.py`). `services/wallet_backfill.py` is the one consumer
that reads a wallet's past with them.

**Every provider is optional.** With no key the answer is `UNAVAILABLE`
and names the env var. That is never an empty list, which would read as
"this wallet has no history". Plan refusals are `UNSUPPORTED`, and a 429
puts the provider into a cooldown; neither is retried in a loop. A refusal stored on disk carries a digest of the
keys that earned it (`_keys_fp`); new keys are not held to it. Keys go
in headers or URLs and are scrubbed from every error string.
`registry.status()` and `/health` print env var NAMES only.

**Every provider takes a key POOL** (owner, 2026-10-21): `NAME_API_KEYS`
(comma-separated) beside each `NAME_API_KEY` (`Provider.pool_env`). `key()`
is the first key not cooling and not spent today; a 429 strikes THAT key
(doubling cooldown, `KEY_COOLDOWN_MAX`) and the same call is swapped onto
the next (`_swap`: URL, params, body, headers, raw and Basic-auth forms);
`day_budget` = per key x keys and `remaining()` sums each key's (one key's
reported "0" never stops the others). /health says counts (`keys`,
`keys_cooling`) and env NAMES only; `redact` masks every `*_API_KEYS` value.
Keys under ONE provider account share its allowance -- a pool only helps
with keys from separate accounts.

**Measured 2026-09-18 with the supplied keys.** Re-measure before trusting
this table.

| Provider | What answered | What did not |
|---|---|---|
| Zerion (`ZERION_API_KEY`) | Portfolio, positions, and CLASSIFIED transactions with a USD value at the time on each transfer, on solana, ethereum, base, binance-smart-chain and robinhood | Demo tier: **1 req/s and 300 req/day per org** (`ratelimit-org-day-limit`), so it is kept for explicit investigations and has a reserve of 40 |
| Alchemy (`ALCHEMY_API_KEY`) | Portfolio Data API on eth, base, bnb and solana (priced), and the Prices API (hourly SOL/ETH, 200+ days back) | RPC is enabled for eth-mainnet only; base, bnb, solana and robinhood return 403 "not enabled for this app" until they are ticked in the Alchemy dashboard |
| CoinGecko (`COINGECKO_API_KEY`, demo) | `market_chart/range`, hourly up to 90 days | Anything older than 365 days (401). The native-price-history fallback here; the same keys also answer GeckoTerminal's 429s through `/onchain` (`audit/gecko.py`, `market-data.md`) |
| Etherscan V2 (`ETHERSCAN_API_KEY`, else `BSCSCAN_API_KEY`) | Ethereum (1) and Robinhood (4663) on the free plan; `getcontractcreation` | Base (8453) and BNB (56) answer "Free API access is not supported". The V1 bscscan host is dead |
| Solscan (`SOLSCAN_API_KEY`) | The key authenticates | EVERY Pro v2 account and token endpoint answers 401 "upgrade your api key level", and the legacy hosts are 404. It is wired as the Solana SECONDARY and reports UNSUPPORTED on this plan. Its normalisation has only been tested against fixtures |

**The backfill is bounded, idempotent and checkpointed.**
- Bounded: `BACKFILL_MAX_PAGES` (default 6) pages per run and
  `BACKFILL_MAX_DAYS` (default 365). Nothing follows counterparties.
  EXCEPT a dormant read (below): no age bound, a page ceiling instead.
- Idempotent: every row it writes has a natural key, so a page read twice
  adds nothing.
- Checkpointed: `newest_ref` stops a re-run at what it already read, and
  `cursor` continues backwards.
- **An unread gap is recorded, never hidden** (the Recent checkup review):
  a pass from the TOP that runs out before the mark an earlier read
  stored (a resume's newest pages, another provider without this one's
  mark) still moves the mark, so the stretch between is never read.
  `run` keeps it in `detail.unread_gaps` (newest `UNREAD_GAPS_KEPT`, with
  `cut_by` when a failure cut the pass); the checkup reads it. An unread
  gap is NOT whole history: `full_history` is False while one is
  recorded (the profile dicts of `wallet_quality.coverage_for` and
  `wallet_terminal._backfill` carry `unread_gaps` for it), and
  `history_coverage` lists each in `missing` and `gaps` (one
  `gap_line`, shared with the checkup) and words `why` "read to its first
  transaction, but N stretch(es) never read" (the second checkup review:
  "its whole history" and "First bought" beside a named hole). Every other
  `why` names the count too (`_gaps_said`: an age-bounded or short read
  said nothing of a stretch inside it -- the third review). Only a
  dormant RE-WALK re-reads a gap: once it reaches the start, `run` drops
  the gaps recorded before `detail.reopened.at` (`gaps_reread`); a gap
  recorded since stays. LIMITATION: nothing else re-reads one. A REFRESH
  short of the mark records NO gap here (its mark stays): the fifth
  checkup review UNDID a clip-what-each-pass-read rule (`_read_from_top`)
  -- a resume that meets the mark turns to OLDER history from the cursor
  in the same pass, so its oldest time says nothing of what lies between,
  and the clip erased a gap nothing read ("read to its first transaction"
  over 9 of 13 trades). Never clear a gap by a pass's oldest time. The
  Recent checkup keeps that stretch on its OWN row (`services.md`).
  Each pass also stores its own span and time (`last_run.at` /
  `oldest_ts` / `newest_ts`) and `from_top` -- SAID BY THE READER
  (`page["from_top"]`): an EVM pass paging older from the cursor did not
  start at the top, and a cursor its reader cannot parse (Alchemy's legacy
  "more", a non-integer Etherscan / Solscan cursor) did. A raise inside `run` goes
  through `crashed` (the worker and the checkup): a refresh back to its
  finished state, an ordinary pass FAILED and retried in 10 minutes.
- Positions are rebuilt once per touched token at the end of a run.

**Where history comes from.**
- Solana: Helius signatures, then the enhanced parser, then `flows.read`
  (the webhook's own parser). Legs are valued by `flows.value_leg` at the
  hourly SOL price (`providers/prices.py`); no price within 2h makes the
  leg UNPRICED.
- EVM: Etherscan/Alchemy transfers are paired per tx hash by
  `providers/evm_pairing.py`. Zerion's own trades carry their own USD.
- Zerion `execute` operations (bots and custom routers) are never counted
  as trades.

**States:** NOT_STARTED, QUEUED, RUNNING, PARTIAL (the page budget ran out),
COMPLETE, FAILED and RATE_LIMITED.
- `reached_start` means everything inside the bound was read.
  `detail.age_bounded` says the cut was the bound, not the wallet's first
  transaction; `detail.age_bound_ts` is WHERE (`coverage_start` reads it,
  never today's setting) and `detail.bound_ts` the bound each pass used
  (None = none). An age-bounded read is COMPLETE and NOT whole history:
  `wallet_backfill.full_history` is the ONE "whole history" predicate
  (`wallet_terminal.history_complete` calls it) and `history_coverage`
  the one describer (from/to dates, why it stopped, missing data,
  unpriced trades; a row never requested is "not read yet", never empty).
- Coverage (`coverage_start`) feeds `_observed_from`. A wallet read to its
  first transaction has every period COMPLETE (`history_complete`); a
  PARTIAL one is judged only over the window it read.

**Priority 1 is an explicit investigation:** the dashboard button, or
`/walletcheck`. Dashboard GETs never enqueue anything. The worker runs
Solana reads on the Helius pool up to `readers()` at once
(`BACKFILL_READERS`, default 3; owner, 2026-10-27: one at a time reached
~1,900 of 6,000 pages an hour), each claimed by `run` before its first
await. A Zerion fallback (`skip`) and EVM reads still run alone: day
quotas. The hour's allowance is checked per pick, so it can overshoot by
up to `readers() - 1` passes.

### Resume and sweep (`.155`)

A PARTIAL backfill carries `next_run_ts` and `next_job` takes it; it stops at
the history start, a pass that read nothing (`more_history: unavailable`), or
`BACKFILL_MAX_TOTAL_PAGES` (`more_history: exists`). The idle worker runs
`sweep()` every 30 min: personally tracked wallets (priority 2) and EVM
wallets an alert named in the last day (3), never-read only. Solana alert
wallets are NOT swept unless `BACKFILL_SWEEP_SOLANA=1` -- Solana history
spends the Helius key the webhook runs on. A whole-plan refusal
(`mark_unsupported("plan")`) is the provider's `state` and is cached on disk,
so a restart does not print Solscan as "ok" again.

**Tracked refresh** (2026-10-10, `tracked_refresh`): a COMPLETE (or stopped
PARTIAL) row is otherwise never read again, so a sell the webhook missed
never reached the position catch-up's 6h window. Every
`TRACKED_REFRESH_EVERY` (3h) a tracked Solana wallet whose read finished
longer ago is re-queued (`requested_by="tracked_refresh"`, priority 2,
`force`) for its NEWEST page only: no holdings read, no resume, pages kept
out of the depth ceiling, `newest_ref` moved only when the page met it.
Cost per wallet per refresh: the signatures call (1 credit), plus one
parse (100) ONLY when something is newer than the stored mark
(`_solana_pages` cuts the chunk there before parsing), at most
`TRACKED_REFRESH_PER_HOUR` (20; 0 = off) wallets an hour, 4 per 10-min look,
on the history key (the webhook's own unless `HELIUS_BACKFILL_API_KEY` is
set) and NOT counted in the background allowance (so it never starves a
scan); /health `providers.backfill.tracked_refresh`.

### Helius webhook credits

Each webhook EDIT (create / PUT / delete) costs 100 credits, each delivery
1; the free plan allows up to 5 webhooks. RayTrack keeps two: the main
SWAP one (`PUBLIC_URL/helius`, watched pools -- PUT on every
`sync_webhook`, as always) and the tracked wallets' own, every type
(`?feed=transfers`, PUT only when its fingerprint -- addresses, secret,
TYPES -- changes; the switch to ANY is one edit). While the tracked one is
SYNCED the main one omits tracked wallets, so their swaps bill once; ANY
adds their non-swap deliveries (transfers, UNKNOWN-typed trades, mints and
spam airdrops to them) at a credit each.

### Discovery history reads (`.169`, widened `.186`)

The owner asked for every cell of a run's table filled, for past and future
runs. So EVERY top wallet of a run is queued (priority 3,
`requested_by="discovery"`; `DISCOVERY_BACKFILL_CAP` default 100),
Telegram-recorded runs included (`DISCOVERY_BACKFILL_TELEGRAM=0` turns that
off). A Discovery read is ONE 3-page pass (`DISCOVERY_BACKFILL_MAX_PAGES`
default 3 since 2026-10-26, was 9: ~7 pages a read judged ~49 wallets an
hour against ~690 arriving from bulk pastes) -- a triage; `promising_sweep`
reads the ones that show a profit deeper. **`scan_refill`** (every
`SCAN_REFILL_EVERY`, the worker's own clock) fills the scan line's FREE
room with never-read Solana wallets of the last `SCAN_REFILL_DAYS` of
scans (kept holders + trader plays), newest first -- never past
`scan_line_max`, never a drop: a full background line refused a bulk
scan's wallets and nothing brought them back ("N not queued"). A first read goes before a resume at the same priority
(`next_job` order): on `.186`'s first boot 36 old partials took the hour
and the new run waited.

**A scan's own wallets are THE SCAN LINE (the 2026-10-09 brief).**
`request(..., scan=True)` -- `record_scan`, a DASHBOARD `run_pipeline`,
`top_traders.adopt` -- is NOT refused by `BACKGROUND_QUEUE_CAP`: the cap
had turned a fresh scan's wallets away while older runs filled the line. A
bulk QUEUE re-scan passes `scan=False` and stays capped. The exemption
holds only for a row the line counts (priority 3, `requested_by=
"discovery"`), and the line has its own ceiling, `SCAN_LINE_MAX` (300,
about a day at 40 pages an hour): a request that would add to a full line
first DROPS its oldest never-run, untracked row (`_make_scan_room`; SELECT
then DELETE by key -- Postgres has no `DELETE ... LIMIT`), and refuses out
loud when nothing can go. A dropped wallet reads "not read", which is
true. `/health` providers.backfill `scan_line` = {waiting, max,
dropped_since_start, dropped_winner_rows_since_start}. Unbounded, this
exemption is the 589 -> 840 blow-up the cap was built to stop.
**The line scales with the key, and a bulk walk waits for room** (owner,
2026-10-16, Rescan all · 68: "make sure it goes through the top traders").
`scan_line_max()` = SCAN_LINE_MAX x the hour's allowance / 40 (900 with
`HELIUS_BACKFILL_API_KEY`); every reader of the ceiling calls it, never the
constant. `top_traders_queue.claim_next` starts a BULK (Rescan-all) walk
only when `bulk_room` -- the line has room for its whole pool -- or each
walk's traders evicted the previous walk's unread ones.
**A WINNER walk's traders are behind every person (the "more wallets"
review).** `top_traders.adopt` passes `request(winner=True)` for a walk
asked from `top_traders_queue.WINNER`: the row's `reason` starts
`WINNER_REASON` (after a dormant prefix), `next_job` sorts it behind every
other priority-3 row (before the newest-bucket rule), a full line lets it
drop only ANOTHER winner row (else NOT_QUEUED, said), a person's request
drops winner rows FIRST, and it never re-marks a waiting P<=3 row a person
asked for. A person's scan (or a promotion) claiming a winner row strips
the mark (`_strip_winner`).

**A Top-100 walk is bigger on both sides (owner, 2026-10-11).** A token
whose CURRENT market cap is verified over $50M (`top_traders.pool_for`)
walks the top 100: `walk_budget(100)` reads 10 signature + 9 + 6 parse
calls (<= 25 Helius calls; env `TOPTRADERS_LARGE_NEWEST_PAGES` /
`TOPTRADERS_LARGE_EARLIEST_PAGES` drop it back to 6/4 = 20), and `rank`
keeps EXACTLY 100 unique wallets (`interleave`; it was the union, up to
130) -- <= 100 wallets into this scan line, where they can push older
scans' unread wallets out (`_make_scan_room`, which then read "not read").
Still one walk at a time, queued walks paced by `BACKGROUND_PAUSE_S`.
Either walk may spend up to `launch_sig_calls()` (20) MORE signature calls
(a credit each, about 2% of a walk's credits; parse budget unchanged)
while it has not reached the first signature, so its earliest slice is the
launch (the 2026-10-15 Cali report): at most 40 / 45 calls, the winner
excavation's worst case. "Read the full history" is a person's press with
its cost said first (`full_history_estimate`: up to 50 signature + 120
parse calls, ~12,050 credits), queued through the same one-at-a-time line
and refused while `helius_block("walk")` (services.md). A
typed walk (/toptraders, `/scan <CA> traders`, the Top Traders page,
Discovery's traders mode) spends ONE extra `market_for` call for its pool
-- none when a recent walk already answers it -- and DexScreener refusing
falls through Jupiter / GeckoTerminal, else 30 with the reason.

**Newest scan first.** Right after the stored priority, `next_job` sorts
priority-3 rows by 10-minute bucket of `requested_ts`, newest bucket first:
one bucket is one scan, and the scan somebody just ran no longer waits
behind every older run's wallets. Inside a bucket the old order holds
(first read before resume, dormant first, oldest request). Tiers 0-2 still
come before every scan.

**`history_sweep` is gone** (with `DISCOVERY_SWEEP_*` and
`_queued_discovery`). It only re-queued wallets the cap had refused, and
under newest-first its fresh timestamps would have pushed old runs ahead of
the scan just run. Old runs' never-read Solana wallets are still reached by
`registry_sweep` (P4); old runs' never-read EVM holders are not re-queued.

**A wallet is judged as soon as its read lands.** After a successful
`run()` (PARTIAL or COMPLETE) the worker calls `_verdict_after` ->
`wallet_evaluator.refresh_verdicts([(chain, wallet)], limit=1)`, which also
updates the good-wallet roster. Never inside `run()` (the inline
`/walletcheck` read must not pay for it); a failed read is not judged; the
10-minute `sweep_verdicts` stays the catch-up.

**The Helius allowance is what makes that safe.** Background Solana reads
(priority >= 3) get `BACKFILL_SOLANA_PAGES_PER_HOUR` pages an hour (default
40 on the shared key, 120 with `HELIUS_BACKFILL_API_KEY`; each page is a
signatures call plus an enhanced parse). Past it the job
waits (`next_run_ts`, which QUEUED rows now honour) and anything more urgent
runs first; investigations and tracked wallets are never held back. Raise the
allowance only after checking Helius's 429 count on /health.

**Who gets the hour is a TIER, worked out at pick time (`.402`).**
`next_job` orders by `_tier_sql()` before the stored priority:
investigation, tracked (`personal.tracked_addresses`), qualified inbox
candidate (`wallet_import.VIEWS["qualified"]`), scan/Discovery (P3), the
rest (P4+). The stored priority is NOT raised, so a tracked wallet first
read by the registry sweep jumps the line but stays under the allowance.
Two traps it fixed: a spent hour parked each job on its OWN 180s timer, so
the queue took turns by whose timer expired first -- `_park` now parks the
whole background line together (resumes only, under the reserve; just the
job, when another provider can take the rest). And a RATE_LIMITED row is
due whatever its `attempts`: counting 429s against MAX_ATTEMPTS had
dropped 132 wallets for good. `/health` providers.backfill
`waiting_by_tier` is the line.

**Dormant wallets read deepest (section 21; full history, the 2026-10-14
brief).** A read whose `reason` starts `dormant` (set by
`request(dormant=True)`, or found by `registry.known_dormant` -- asked at
EVERY priority now -- and kept across later requests) goes first among
background reads after never-read wallets, reads `DORMANT_PASS_PAGES` (5) a
pass, resumes to `dormant_ceiling()` = max(`DORMANT_BACKFILL_MAX_PAGES`
(200), `BACKFILL_MAX_TOTAL_PAGES`) at every priority (counted past
`detail.reopened.base_pages`), and may queue to twice `BACKGROUND_QUEUE_CAP`.
It has NO age bound (`DORMANT_BACKFILL_MAX_DAYS`, 0 = none). At the ceiling
it is PARTIAL, "older history exists" -- never COMPLETE without the first
transaction. A dormant RESUME on a day-budgeted provider (Zerion: Base/BNB
history) waits while under half the day is left (`_day_budget_low`). The
hourly allowance and FIRST_READ_RESERVE are UNCHANGED: priority moves which
wallet gets the hour, never how many pages.
- **`dormant_sweep`** (every 30 min, own clock in `worker`, in a thread,
  only under HALF the cap, `DORMANT_SWEEP_BATCH` 8, exchanges skipped) over
  `registry.dormant_population()`: marks every dormant wallet's existing
  read dormant, queues never-read ones (P4, `requested_by="dormant_sweep"`),
  then `reopen_dormant`s legacy age-bounded reads (re-walked from the
  NEWEST transaction: the stored cursor skipped the crossing page's dropped
  half; `newest_ts`/`newest_ref`/`cursor` cleared, `oldest_ts` kept; state
  PARTIAL with a turn, so it is a resume behind never-read wallets and
  under FIRST_READ_RESERVE), then stopped PARTIALs under today's ceiling,
  then reads FAILED for a day. A reopened read is demoted to background
  (priority >= 4) and its `requested_by` reset (a tracked-refresh marker
  would cut it to one page). Reopened PARTIALs are not in
  `queued_background()`; the batch (8 per 30 min) is their bound.
- `_make_scan_room` never drops a dormant read (`reason NOT LIKE ?`).
- /health `providers.backfill.dormant`: the population's coverage as the
  last sweep measured it (None until it ran -- not zero), reads by state,
  the ceiling and the bound. LIMITATION: price history (Alchemy ~200+ days,
  CoinGecko demo 365) leaves years-old legs UNPRICED; Base/BNB depend on
  Zerion's 300 calls a day.

**Promising wallets read deeper (owner, 2026-10-14: "I need more
wallets").** `promising_sweep` (every 30 min, own clock in `worker`, in a
thread, Solana only, `PROMISING_SWEEP_BATCH` 12) marks the reads of
wallets whose STORED verdict is promising (`promising_sql`: evidence >=
EARLY_EVIDENCE, `realised_usd > 0`, off the roster, no HARD veto --
`wallet_roster.HARD_VETO_SQL`, built from `VETO_SQL`'s parts, Python twin
`hard_veto`; a "not yet" `insufficient_evidence` DO_NOT_FOLLOW is not one;
Worth watching is inside it) `requested_by = "promising"`, priority 4. A
DORMANT read is never promising (`is_promising_job`, `_promising_where`):
`request(dormant)` drops the mark, and both sweeps clear it. A stopped
PARTIAL is resumed, a waiting P4+ read is marked, a never-read one queued
(half-cap gate like every sweep); dormant (own rule), P<=2 (own depth)
and waiting P3 (the scan tier) are left alone; a marked read whose wallet
left the set loses the mark (only on an uncut read). `next_job` sorts a
promising read FIRST inside its tier, ahead of first-read-before-resume
(else a resume never beats the registry's first reads) -- never ahead of
a scan (tier 3). `PROMISING_PASS_PAGES` (5) a pass, resumes to
`promising_ceiling()` (= `BACKFILL_MAX_TOTAL_PAGES`, 60) INSIDE the age
bound (older legs are unpriced and grade nothing). The hour is not
widened: pages count in `_bg_pages` and FIRST_READ_RESERVE as before, and
promising reads take at most `PROMISING_SHARE` (half) of the hour
(`promising_room`); past it `_park_promising` parks them together and the
worker clamps a pass to what the share has left. /health
`providers.backfill.promising` = queued now, population by kind (None
until a sweep ran), the share. Trade-off: dormant resumes now wait behind
promising ones within that half.

**`registry.plan` reads every cached refusal.** Etherscan's chain,
Zerion's coverage, Solscan's plan AND Alchemy's network (`rpc:{net}`, the
day-long 403 cache `alchemy.transfers` writes; history only -- holdings and
prices are other Alchemy APIs). Unread, the plan called Alchemy usable for
Base/BNB history, the backfill spent a call relearning it, and the chain
capability map read "configured" off it.

**Alchemy pages by `pageKey`.** The cursor is JSON (per direction: key,
done, `again`; plus `below`, the block floor already released). "from" and
"to" page independently, so a page releases only transfers above the floor
both unfinished lists cover. The old literal cursor `"more"` reads as a
fresh start.

Until the ledger has a wallet, `run_records` carries what the scan read --
GMGN's 30 days (30D window ONLY), this token's realised and open P&L at the
scan -- as separate, labelled fields; they are never summed into the
ledger's totals.

## History reads can have their own Helius key

`HELIUS_BACKFILL_API_KEY` (optional). Every history read -- the backfill and
`/toptraders` -- goes through `providers/solana_history._key()`, which prefers
it and falls back to `HELIUS_API_KEY`. Alerts and the webhook use
`audit/helius.py` directly and never touch it. With it set:

- history calls are metered as `helius_backfill`, and only the main key's
  calls reach the monthly counter set against `HELIUS_MONTHLY_CREDITS`;
- the background allowance defaults to `DEDICATED_PAGES_PER_HOUR` (120)
  for EACH history-ring key not used up (`history_keys_usable`: the
  history key + every `HELIUS_API_KEYS` pool key, never the alert key), up
  to `HISTORY_PAGES_CEILING` (600) -- 2026-10-25, the owner's "add 5 helius
  keys": spare keys were reserve and never speed while scans waited. A dry
  key drops out on the next read; still overridden by
  `BACKFILL_SOLANA_PAGES_PER_HOUR`; /health `providers.backfill.history_keys`;
- running that key dry pauses the backfill and nothing else.

**A KEY POOL: `HELIUS_API_KEYS`** (owner, 2026-10-20: "one stops the other
one takes over"), comma- or space-separated. Every Helius client and
`enrich._rpc` read on a RING (`helius_quota.ring`): its own key, the pool in
order, then the other named key -- but a history read NEVER falls onto
`HELIUS_API_KEY` (its credits keep alerts arriving). A used-up key is skipped
with no request; a "max usage reached" refusal is asked again on the next
key (`Helius._next_key`; the request URL is rebuilt with the new key, or
every key is tripped by the first one's refusal -- a test holds it). Each
pool key has its own state (`pool1`..), its own `env_name`, its own meter
(`helius_pool`), and is a secret of its own in `redact`. "Blocked" is EVERY key in the ring (`all_blocked(SH._key())`) at EVERY
caller deciding whether to start -- the backfill's `read_blocker`, the
checkup, the winner excavation, `helius_block`; never `blocked(one key)`
(2026-10-24: the dedicated key spent, the pool serving, and three of
them refused as used up). /health `helius_quota.pool` counts usable
keys; the webhook stays on `HELIUS_API_KEY`.

**Quota tiers (2026-10-25).** (1) live tracked alerts and confluence ride
`HELIUS_API_KEY` -- the webhook's deliveries are billed to its account --
so (2) a holder scan the QUEUE runs (a bulk paste, Rescan all) reads on
the HISTORY ring (`run_pipeline(background=True)` ->
`read_holders_and_token` -> `run_scan(api_key=SH._key())`, blocker
`helius_block("queue")`), which never falls onto that key; a person's
single /scan keeps the alert key. (3) walks and (4) the backfill share the
history ring under the hour's allowance as before. **The queue cap scales
with that allowance** (`background_queue_cap()`: 60 at 40 pages, 180 at
120); every reader calls it, never `BACKGROUND_QUEUE_CAP`. /health
`providers.backfill` says `pages_per_hour`, `pages_last_hour`, `queue_cap`.
**The one-time EVM re-read** (`evm_reread_sweep`, the Oct 15 open item):
scan-kept ETH / Base / BNB wallets read before `EVM_REREAD_BEFORE` are
reopened once from their newest transaction (rows are insert-if-new),
`EVM_REREAD_BATCH` a pass under the half-cap gate, resuming to the old
read's depth; cursor `(chain, wallet)` in `schema_meta`, DONE at the end;
/health `providers.backfill.evm_reread`.

**Never swap it in as `HELIUS_API_KEY`.** The webhook is registered on the
main key's Helius account. Both names are in `audit/redact.SECRET_ENV`.

**A used-up allowance is QUOTA_EXHAUSTED, not a 429** (2026-10-14: 2,748
refused calls in ~40 min, each retried five times, nobody told).
`audit/helius_quota` is ONE process-wide state per key -- "alert", and
"backfill" only while `HELIUS_BACKFILL_API_KEY` is set (`label_for`). A
refusal whose body matches `is_quota_body` ("max usage reached", "usage
limit", credits + an exhaustion word; a burst's "rate limited" never
matches) trips it: no retry, and for `HELIUS_QUOTA_COOLDOWN_S` (3600, read
at call time) every caller skips WITHOUT a request (`admit` -> SKIP,
counted) and records `reason(key)` = "Helius quota exhausted (ENV_NAME)".
Then ONE caller spends ONE `getSlot` (`audit.helius.quota_probe`) while the
rest keep skipping. Gated at every raw path: `Helius._post` (so every
`solana_history` read, walk, holdings and the watcher), `enrich._rpc`, and
`commands._helius_hooks` (every webhook edit follows that list read).
`solana_history._fail` maps it to RATE_LIMITED with `meta.quota` /
`retry_at`; the backfill keeps that why over later providers' and waits
until `retry_at`, never FAILED; the excavation returns "QUOTA" and records
no outcome (a refused walk would wait 6h). /health and the admin Health
route carry `providers.helius_quota` (names only); the Health page shows a
banner while a key is EXHAUSTED. Each FLIP (never a call) fires `ON_FLIP`
-> `producers.on_helius_quota` -> PROVIDER_QUOTA, which the home room gets
by a category rule (`routing.HOME_CATEGORY_DEFAULTS`, seeded once by its
own marker) while the rest of SYSTEM stays off there. `ON_CHANGE` persists
the EXHAUSTED keys in `schema_meta` (`helius_quota`): a restart restores
the episode silently and probes at the first call, which is how a NEW key
set in Railway is recognised.

**Every known Solana wallet is read once** (`registry_sweep`): never-read
registry wallets, most valuable first, priority 4 (below Discovery's 3),
`REGISTRY_PASS_PAGES` (3) in one pass, and only while the background queue
is under HALF its cap -- a full cap refuses new background jobs, and the
backlog must never be what blocks the wallets a scan just found.
Exchanges are skipped. `wallet_evaluator.sweep_verdicts` then gives every
registry wallet with a recorded trade a stored verdict; `/health`
`wallet_scoring` reports both.

A test that touches Solana resolution must set or clear `HELIUS_API_KEY`
itself; inheriting the developer's real key makes it a live call.
