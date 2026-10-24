---
paths:
  - "services/wallet_*.py"
  - "services/token_candles.py"
  - "data/candles.py"
  - "services/query_service.py"
  - "services/coverage.py"
  - "services/position_service.py"
  - "services/tracked_outcomes.py"
  - "data/entry_outcomes.py"
  - "data/perf_history.py"
  - "intel/positions.py"
  - "data/repo.py"
  - "data/record.py"
  - "flows.py"
  - "dashboard/web/src/components/WalletIntel.tsx"
  - "dashboard/web/src/lib/walletintel.ts"
  - "dashboard/web/src/pages/WalletDetail.tsx"
---

# Wallet money: ledger, positions, measured outcomes

Where trades become money, and what the store can and cannot answer.

**`alert_performance.status='done'` is a status nothing writes.**
`repo.record_performance` stores `'ok'`, or `'unreadable'` when nothing would
quote the token. Five readers filtered `status='done'`, so every win rate,
median ROI, consistency ranking and outcome column read as ungraded in
production -- while the bot was measuring the horizons and storing them
perfectly. It survived because the TESTS inserted `'done'` by hand: each reader
was asserted against a spelling the writer does not produce, which is "assert
the call, not the helper" arriving through the fixtures. `repo.measured_sql()`
is the one place that decides now. **When a test seeds a value, check that the
writer produces that value.**

**An unpriced sell must still take its cost out of the bag.** Quantity leaving
while the cost stays raises the average entry on every exit nobody could price,
so the wallet shows a higher entry than it paid -- and a smaller profit than it
made -- for the rest of that position's life. The matching rule: realised P&L
is taken over the PRICED share of the bag only, and proceeds from the rest are
`unbacked_proceeds_usd`, which is not profit. Selling a bag whose cost was
never known realises an UNKNOWN, never a zero.

### What the store actually holds

Read `SOURCE_OF_TRUTH.md` before trusting any wallet metric. The short version:
`transaction_events` and `swaps` never had a writer and are dropped
(`schema.DROPPED_TABLES`); `wallet_clusters` is filled by the funding-cluster
pass since `.198`.
`trades` gets alerted buys plus, since `.138`, every buy and sell a TRACKED
wallet makes (from the webhook), and `transactions` gets tracked wallets'
signed transactions -- so positions close for tracked wallets only. Since
`.150`, `token_transfers` and `funding_edges` are written from the same
webhook (`flows.py`), again for tracked wallets only: every other wallet's
transfers, airdrops and funding are simply not recorded, and the wallet page
says `alerted_buys_only` rather than showing an empty table as a finding.
Since `.151` there is a third writer: the bounded history BACKFILL of any
wallet somebody investigated (`services/wallet_backfill.py`,
`.claude/rules/providers.md`). Its mode is `backfilled`, and its periods
are judged only over the window it read.

**A trade is ONE swap under its OWN signature -- never a sum** (the $Dacity
"ADDED $12.5k · Buys 3" for three $2.5k buys, 2026-10-21). A watch top-up
stored its quiet window's summed usd/qty under the LAST clip's signature;
the backfill or tracked feed then wrote the window's swaps under theirs,
the last a no-op against the sum and the others new: $7.5k + $2.5k + $2.5k
in the ledger and every follow-up. `watch._hold` keeps each clip's `sig`,
chain `ts` and `qty` (`CLIPS_KEPT`, the rest counted as `clipsCut`);
`record._clip_trades` writes one row per TRANSACTION (an EVM buy routed
through two pools is two clips under one hash, summed; a part unpriced makes
it unknown) through `repo.ingest_trades` -> `record_trades` (ONE commit:
the note is also sent from the webhook's judge); `buyUsd` is a card figure
only. Every per-signature writer shares
the key, so whichever lands first owns the row. Rows already summed are
NOT repaired: a sum cannot be split back into its swaps (LIMITATION).

So bot scores are always `None`, and win rate / realised PnL / hold time /
profit capture are structurally unavailable rather than merely sparse. The
scorers are right to say "not enough evidence"; what was missing was any way to
tell that apart from "we looked and found nothing", which is what
`services/coverage.py` and `/admin/coverage` now say out loud.

Do not "fix" a blank column by defaulting it. Check the Coverage page first.

### The ledger's own rules (`.150`)

- `services/wallet_ledger.py` is the ONLY place trades become money;
  `repo.apply_trade_to_position` rebuilds through `intel.positions.build`
  so the stored row and the page are one arithmetic.
- **A busy pair is rebuilt by the worker, never per leg** (the loop
  watchdog, 2026-10-21: ~2 s a leg on the event loop). Past
  `repo.LIVE_REBUILD_MAX_ROWS` (1000, = `wallet_ledger.LIVE_BAG_MAX_ROWS`)
  `ingest_trade` MARKS the row (`positions.rebuild_due`, one statement with
  the cap probe) -- and so does `ingest_trades` (a top-up's clips, sent from
  the webhook's judge; one decider, `repo._rebuild_live`, which never takes
  `_due_lock`) -- and `repo.rebuild_due_positions` rebuilds it in a thread
  (`offloop`, before the tracking checks), paged (`_pair_trades`, keyset on
  (ts, id)), by the same `build`. A mark made after a rebuild STARTED
  survives it; a marked row stays the worker's even back under the cap
  (`_due_lock` around every full rebuild off the loop). A marked row is
  UNKNOWN to every ALERT-path reader -- `app._ledger_position`, confluence
  `_positions`, tracking `_trade_events` / `_position_cross` -- never a
  figure one leg behind. A reader that STORES what it read rebuilds the
  pair first, in its own thread: `data.followup._settled_position` (the
  checkpoint is insert-once -- a stale bag recorded "reduced" for good; a
  failed rebuild records nothing and the sweep retries). LIMITATION: the
  descriptive readers (`query_service.wallet_detail`, `wallet_perf`,
  `token_intel.early_cohorts`, the other `positions` reads) show the row
  as of its last rebuild (`updated_ts`), unsaid. For a busy wallet the
  alert path is unknown on EVERY leg, so its light trims count toward a
  sell confluence (an unknown share always counts) and its buys are never
  "first on record". Its sell card says the bag was "not read live"
  (`ledger_busy`, the cap), never "could not be read". A pair with no row
  yet is built inline, once.
- 30D and 60D are both shown and never substituted. A horizon longer
  than RayTrack's view of the wallet (`observed_from`) is refused with
  the days it covers, never answered from a shorter one.
- Unrealised uses the newest STORED reading, only under 24h old, and
  carries its age. No dashboard GET calls a provider.
- A trade's market cap is `recorded` or `derived` (price x implied
  supply) or unknown, and says which.
- **A position's Entry / Exit MC are AVERAGES on ONE supply**
  (`_supply_for` -> `_avg_market`): cost-weighted over the priced buys
  (cost / tokens x supply), proceeds-weighted over the sells. STONK read
  Entry $9.74M / Exit $169M (17x) beside ROI +7%: they were the FIRST buy
  and LAST sell, each on its own basis. Supply order: on record -> latest
  reading's implied -> the median implied by readings recorded AT its
  trades. A recorded reading is not mixed in when a supply exists (it may
  be circulating vs total); with none, recorded readings are averaged and
  the basis says so. `first_buy_market` / `last_sell_market` keep the
  single-trade caps for readers that mean one moment (`behaviour`, the
  first-buy record, the discovery sighting, a run's per-wallet record in
  `wallet_discovery.run_records`) -- grep for `entry_market` before adding
  a reader: it is the average now.
- **Peak MC never sits below a traded price** (`peak_caps`, decided per
  outcome row in `wallet_terminal.outcomes_for`, so the cached-book custom
  query gets it too): the highest reading over THAT position's holding
  window (first buy -> last event, or now) on the same supply -- candle
  high, else sampled snapshot `price x supply` -- floored at the highest
  cap the wallet itself traded at (`traded_high`), `kind` `at_least` and
  "at least" in the note when the readings are lower or missing. Agency
  printed a $5.62M peak under a $12.73M entry: the old read took snapshots
  since the earliest first buy of ANY token, with no end, on their own cap.

### Stored candles (`token_candles`, `services/token_candles.py`)

The empty Entry timing / MFE 24h / Capture cells ("also see empty spaces"):
they read post-buy snapshots, and only tokens watched live have any.

- **The page queues, the worker fetches, nobody waits.** `outcomes_for`
  calls `token_candles.read` (store reads only); a row a snapshot left a
  gap in, whose window is not covered (`data.candles.covering`, the
  state's fetched `ranges`), is put on the in-memory want-list and its
  cells' state is `fetching` -- ONLY when `want` took it; a full list is
  `queue_full`, said on the cell. The `candle_worker` (app.py, supervised, on
  /health `state.token_candles`) takes at most `CALLS_PER_PASS` (3)
  GeckoTerminal calls every `PASS_EVERY` (20s) -- 9/min of the ~30/min
  free tier the sampler, scans and charts share -- page asks first, then a
  15-minute sweep of traded positions with no covering range and no snapshot.
- **One position, one window, one resolution.** The want-list is keyed
  (chain, token, window start): another wallet's position on the token is
  its own entry, never merged into one span, and the sweep groups trades by
  (chain, token, WALLET). `plan()` decides a position's step once (finest
  spanning first buy - 1 day -> later of its end and +24h, in <=500
  candles); the reader passes it to `covering(max_step=)`, so a coarser
  stored range is NOT coverage. A merged MIN..MAX span read a two-day trade
  off 12h candles. The peak counts only candles that START at or after the
  first buy and END by the exit (`ts <= last event - step`; open: to now).
- **Per window:** `audit.chart.pools` once per token (deepest pool that
  existed at the window start, and the earliest pool's created time; both
  in the state row), then `audit.prices._candles` `full=True` with the
  token's side named at `plan()`'s step, plus 26 1h candles after the
  opening buy when that step is coarser. A fetched window is recorded even
  when empty, or every page open re-queues it.
- **A refusal is not a finding.** `_candles(full=True)` and `chart.pools`
  return None on a refusal -- a timeout or bad JSON included -- and [] on
  an answer: None is `FAILED` (retried after 30 min, the pass cools 5 min,
  the cell's state stays `fetching`); `NO_POOL` answers every window of the
  token for 7 days, an empty window is covered and reads "no candle". Each
  HTTP attempt (`_candles` retries 429/5xx twice) is a call against the
  pass budget with its own usage row (`attempts=`). A position older than
  the free history (~190 days) says so.
- **Cells** (`token_candles.cells`; snapshot values WIN, candles fill):
  MFE 24h = highest <=1h high in the 24h after the opening buy / that buy's
  price - 1; Capture = (avg exit - avg entry) / (peak - avg entry), closed
  positions only, peak never below a traded price; Entry timing is
  `forward_returns.entry_timing` -- the snapshot classifier, ONE definition
  for the column -- fed the candle 24h MFE, the 24h candle count as its
  samples and the age from `forward_returns.launch_times` (contract, watch)
  else the earliest pool's created time. Each cell is {value, basis, source,
  state, why}. The wallet page (the concise page, 2026-10-14) prints NO
  column for them: a cell with a value joins the token's hover in Wins &
  losses, and one without (`fetching`, `queue_full`, no candle) is left
  out -- never the word `fetching`, never a dash per row.
- **Bounded:** `retention.prune_token_candles` keeps the newest-fetched
  1500 tokens; a pruned token loses its state row too, so it is re-queued.
- `coverage_mode` is `tracked` (exits visible), `backfilled` (exits
  visible inside the read window; `history_complete` when the read reached
  the wallet's first transaction) or `alerted_buys_only` (holding
  unverified: "value if still held").
- `ledger(held=...)` reconciles open positions against a COMPLETE holdings
  snapshot. A bag the wallet no longer holds is `not_held` and is never
  unrealised profit. `wallet_terminal.book_for` is the only way to get the
  pair, so the page, its tables and /walletcheck agree.
- Airdrops/claims/mints never enter trading PnL. A distribution is one
  tx handing a token to >=3 wallets (`likely`); a lone inbound transfer
  is `transfer_in`, never called an airdrop.
- Full methodology: `SOURCE_OF_TRUTH.md`, section "The wallet ledger"
  (grep for it; do not read the file whole).

### One truth layer (`.152`)

The report behind it: `/walletcheck` showed "$148K, 31 priced positions"
and the page showed "0 trades, 0 positions, cost basis $0" for the same
wallet. Both were true: one was a BALANCE read, the other a ledger of
trades RayTrack had never seen. Nothing joined them. The rules now:

- **Holdings are balance-led and ledger-costed**
  (`wallet_ledger.canonical_holdings`, via `wallet_terminal.balances_of`).
  A token with no recorded buy has a real value and `cost_state:
  not_measured`. Native coin, stablecoins and wrapped SOL are
  `not_applicable`. A quantity the ledger and the balance disagree on
  carries `discrepancy` with both numbers.
- **Unrealised is over the PRICED share of a bag**, like realised. A bag
  bought mostly in unpriceable trades showed +$321 on $0.51 of known cost.
- **`reconcile()` says why the numbers differ** (source, age, coverage of
  each figure). The page and `/walletcheck` print the same statements.
  GMGN's 30D is always labelled as GMGN's, beside RayTrack's graded-sells
  count, and never merged.
- **Cost basis is None, not $0**, when nothing is open.
- **`/walletcheck` investigates first** (`audit.command._attach` → hook
  `investigate`): at most 2 pages inline, the rest queued at priority 1. A
  fresh complete `/walletcheck` balance read is reused by the backfill,
  never re-read.
- **`audit/store._key` lower-cases EVM addresses** like `data.models.key`.
  A checksummed write was a read the page could never find.
- **Falsy zero:** `age or 1 << 30` made a read 0 seconds old the stalest.
  Write `age is None`.

### What the page knows about a wallet's entry (`.178`)

- **One resolver for a scanned wallet's entry:** `wallet_terminal.scan_entries`
  reads the latest holder scan of each token for the wallet (position, value,
  entry MC at first buy, first-buy time, category, reasons). The sightings AND
  the holdings read it; the page showed "not read" in both while the scan had
  every figure. Scan-sourced figures say so in their basis.
- **A scan sighting's token context is the market AT THE SCAN**, never the
  wallet's entry (`_observation_row`, `.177`).
- **A page never shows a bare address it could name, and never calls a
  provider to name it:** `_name_rows` asks `query_service.token_labels`, and
  queues the rest with `wallet_backfill.want_described`; the worker's
  `describe_pass` names and sizes them (Helius DAS, 200 per call) and also
  sweeps unnamed Solana tokens in runs, sightings and trades every 15 minutes.

### Transfers out, trade quality, size (metrics)

- **A token sent out is not a sale.** `ledger` reads `token_transfers`
  rows with `kind='transfer_out'` beside the trades (`transfers_out`, one
  read per 200 wallets in `ledgers`, internal-tagged in one batched
  `operators.assignments`) and replays them as side `transfer_out`
  (`intel/positions.py`): pro-rata quantity AND cost leave, nothing is
  realised. A round trip a transfer EMPTIED is
  `closed_positions()["transferred"]` -- never graded, never in a win rate
  or `last100`; a partly transferred one is graded over `traded_cost_usd`.
  A transfer whose (tx, token) is also a recorded trade IS the trade; a
  token never bought makes no position. `book["events"]` stays buys and
  sells only. The stored `positions` row (`repo.apply_trade_to_position`)
  still folds trades only.
- **A buy DELIVERED to another wallet leaves at once** (`trades.recipient`,
  the $FTR review: the payer's bag never closed). `replay`
  (`_with_deliveries`) follows such a buy with its own `transfer_out` --
  EXACTLY its quantity and cost, never pro rata (a $3 delivery out of a $1
  bag left the payer's own tokens at $2) -- so the ledger, the live bag,
  the stored `positions` row and the top-traders walk all close it from the
  trade row alone. Every SELECT feeding `replay` must carry `recipient`
  (`_TRADE_COLS`, `ledgers`, `bag_around`, `_rebuild_position`,
  `intel/profile.build`, `intel/incremental.apply_trade`); every
  writer passes it (`app._record_leg`, the backfill, `record.watch_alert`
  -- a top-up's clips too, `_clip_trades`, each under its own signature;
  a `recipientMixed` window's clips store NO quantity, main's one-row
  rule per clip: the wf/integrate-3 merge dropped both and the payer held
  2,000 tokens it never had).
  No `token_transfers` row is written for it. The stored row's `closed_ts`
  is `Position.closed_ts` (the later of the last sale and the last
  transfer out): `last_exit_ts` alone left a delivered bag qty 0 and
  "open", and `followup._classify` called the payer 'holding'.
  LIMITATION: `record_trade` keeps the FIRST row (DO NOTHING). The
  history backfill names a recipient on a buy stored without one
  (`repo.attach_recipient`, NULLs only, then the rebuild); the webhook
  never does (no new store work on that path), and the Solscan normaliser
  (Solana SECONDARY) and Zerion (FALLBACK) never set `recipient` -- a
  delivered buy only THEY read keeps the payer's bag open.
- **The watch's position walk nets each transaction** (`token_position`,
  got minus out): the real $FTR route passed the token THROUGH the
  payer's own account, and the gross walk read a $3.9k bag. A delivered
  window is never walked (`_note`), a delivered sleeper row never
  (`backfill_positions`, the card says "Sent to"), and `judge` keeps
  `recipient` on the alerted rec for both.
- **Every `_position_stats` key is shown** (`life.<key>` in
  `WalletQuality.tsx`), typed on `HorizonRow` and copied by
  `top_wallets._POSITION_FIELDS`; a test fails on a key that is not.
- **Forward rows carry entry quality** (`forward_returns.entry_context`):
  cap/liquidity recorded at the buy, else the nearest snapshot within 15m;
  age only from a STORED launch time (`contracts.creation_ts`, or
  `token_watches.started_at - token_age_sec`), never `tokens.first_seen`.
  A buy under `MEANINGFUL_BUY_USD` is stored but never an episode.

### What became of a tracked buy (`services/tracked_outcomes.py`)

Reported: a tracked buy at a $338k entry went ~12x and the bot said nothing
-- no 2x, no 3x, nothing about the wallet selling, taking profit or moving
the bag -- and "make a database of its performance over time".

- **One entry row per position** (`tracked_entry_outcomes`, written ONLY by
  `data/entry_outcomes.py`): `entries_pass` reads trades and `transfer_out`
  rows of wallets tracked NOW (Solana; EVM lists are save-only) past two
  cursors (`outcomes:trades`, `outcomes:transfers`) and REBUILDS each touched
  (wallet, token) from its whole history through `wallet_ledger.ledger`
  (prefetch of that token's trades). Cycles are cut at the ledger's own
  `Position.is_open`; every money figure is a difference of two ledger
  states (cost = invested delta, realised = the replay's `realised_here`).
  `sold_share` is a QUANTITY ratio. No known sell realises NULL; a partly
  priced set says "priced sells only". A buy after an exit is a new row; a
  backfilled older buy does NOT re-key a row the rooms were told about.
  Cycles opened >30 days ago get no new row. The read filters age IN SQL
  and a short read jumps the cursor to the head (old backfill must never
  fill the LIMIT); the FIRST run seeds both cursors at the last
  `SEED_WINDOW` (1 day) -- from id 0 it walked ~350k rows of history for
  hours ahead of post-deploy buys. A failed rebuild (transfers read None,
  ledger {}, entries read None, an upsert None) HOLDS both cursors below
  that wallet's first row, for `HOLD_PASSES`, then lets go with the reason
  on /health; `EO.for_wallets` is None on failure, never {}.
- **Multiples are PRICE ratios** against the wallet's own fill, folded from
  stored snapshots newer than `last_price_ts` (`sample_pass`). A rung counts
  from the first SAMPLE at or past it; the peak is "at least" the sampled
  max. An unpriced entry has no multiple, ever. Nor has one whose own cap
  `credible_cap` refuses (a stored zero, under `cardkit.
  MIN_CREDIBLE_CAP_USD`, or under twice the buy -- all `cardkit.cap_fits`,
  the one rule); the note names which test it failed
  (`not_credible_why`, ONE sentence for `_fold` and the page).
  LIMITATION: a real launch snipe (30 SOL on a fresh pump.fun curve, an
  ~$8.4k fill cap against 2 x $4.5k) is refused too -- a false negative
  kept on purpose, since the card's cap rule and the multiples are one.
- **Sampling** (`watch_passes.entry_snapshot_pass`): every followed entry's
  token, not only `wallet_universe` watches -- GeckoTerminal `tokens/multi`
  (30 a call), <=60 tokens a pass, 5 min while an entry is under 72h, 30 min
  after, skipped when any writer stored a fresher snapshot; the budget is on
  /health `state.tracked_outcomes.budget`. Followed = open entries under 14
  days, plus closed ones for 48h after the exit (the room that bought on the
  card still wants the run).
- **Replies, never broadcasts** (`multiples_pass`): only rooms SENT an entry
  card for that wallet+token since the entry (`tracked_alerts.rooms_for`),
  only if that list still has the wallet with `multiples` on
  (`trackprefs.kinds_on`, `personal.still_wants`), claimed per room per rung
  (`multiple:{token}:{wallet}:{entry_tx}:{rung}`), one reply carrying the
  highest NEW rung (1.5x -> 12x says 10x once). A refusal is FAILED, never
  SENT, and is not retried at that rung. Four traps, each shipped once:
  a CLOSED entry's rooms end at its exit + `CARD_LAG` and before the
  wallet's next entry (`rooms_for(until=)`), or its 10x threads under the
  NEXT buy card; a room is told only rungs first SAMPLED at/after its
  FIRST card (`_room_rung`, `first_at`) -- a late add card at 6x is not
  told "5x"; one reply per rung per CARD (`tracked_alerts.thread_rung`) --
  a confluence card is one message with N member rows; and the bot mute /
  room pause gate it exactly as `alerts.deliver` does (SUPPRESSED "the bot
  is muted (N min left)" / "paused", rung spent).
- **One outcome view** (2026-10-25): `tracked_outcomes.entry_view` (a
  fill `credible_entry` refuses loses `ENTRY_MULTIPLES`, `multiple_why`
  says why) and `peak_stats` (best / median / 2x-5x-10x / unmeasured) are
  what EVERY surface shows: `tracked_feed.entry_row` / `entry_summary`
  (Tracked Alerts, Tracked Wallets cards), `tracked_performance._view` /
  `calls_summary`, the daily table. Tracked Alerts printed a 213,371x best
  peak Tracked Performance hid. +1h / +6h / +24h: ONE rule,
  `forward_returns.horizon_point` (nearest sample inside `HORIZONS`'
  tolerance; +6h is ±1h, clear of +4h's window). `measure` (the wallet
  page's forward returns, `ret_6h_pct`) and `_fold` (`horizon_marks` ->
  `tracked_entry_outcomes.horizons`, an earlier pass's mark competing with
  a closer later one, x over the credible base) both read it;
  `horizon_x` serves `x_1h` / `x_6h` / `x_24h`. Rows measured before
  `.517` have no +6h (never backfilled).
- **Daily table** (`wallet_perf_daily`, `tracked_wallets.snapshot_daily`):
  once per UTC day from `performance(who="all", fresh=True)` + stored
  verdict + entry counts. Unknown money stays NULL beside the unvalued count.
- **Retention**: entries newest 500 per wallet, never an open one; undelivered
  `tracked_alerts` after 180 days, SENT kept (thread anchors); the daily
  table is kept. `token_performance_snapshots` is still unbounded and grows
  faster with entry sampling -- see `retention.prune_entry_outcomes`.
