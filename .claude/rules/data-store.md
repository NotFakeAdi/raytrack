---
paths:
  - "data/**/*.py"
  - "db.py"
---

# The durable store (`data/`)

Schema, engine, Postgres/SQLite, and the three identity rules.

### The durable store (`data/`)

Added in Phase 2 and **additive by construction**: delete the directory and the
bot works exactly as it did. Nothing in `data/` is awaited by anything that
decides an alert, no function in it raises into a card, and every writer is
wrapped. Persistence is a side effect of alerting, never a precondition — the
alternative is an exception inside `judge()` and a card that never arrives.

`from data import store` is the only import anything outside the package needs.

**It is a SEPARATE DATABASE from `db.py`.** The legacy store owns `events`,
`alerts`, `seen`, `first_seen` and `followups`, and the new schema needs an
`alerts` table meaning something else. Sharing one SQLite file would have the
new DDL collide with live data on first boot. `migrate.import_legacy()` opens
the old file **read-only** (`mode=ro`) and copies out of it.

Postgres when `DATABASE_URL` is set, SQLite otherwise — so a deploy with no
Postgres provisioned keeps running on a file. SQL is written once in SQLite's
spelling and translated in `engine.py`; the type tokens (`PK_`, `JSON_`,
`INT_`, `REAL_`, `BOOL_`, `TEXT_`) are uppercase and distinctive so a
substitution cannot hit a column name.

**`BOOL_` is an integer on BOTH backends** -- `SMALLINT` on Postgres,
`INTEGER` on SQLite -- since `.149`. It was `BOOLEAN` on Postgres, and the
first real Postgres run (2026-09-17, local Postgres 16) showed what that
cost: `DEFAULT 1` on a boolean is a type error, so eight tables were never
created, and the ~30 queries written `ok=0`, `SUM(cache_hit)`, `active=1`
all raised. Write boolean columns the integer way: `ok=0`, `rate_limited=1`,
`SUM(cache_hit)`. `NOT ok` is now the WRONG spelling (a Postgres error on a
smallint). Python `True`/`False` bind as 1/0 on Postgres
(`engine._bools_as_ints`).

**Three more things only a real Postgres showed.** `engine.to_pyformat` turns
`?` into `%s` quote-aware and doubles every literal `%` -- a bare regex had
made `COALESCE(source,'?')` a second placeholder and `LIKE '%fresh%'` a
malformed one. And SQLite's two-argument `MAX(a, b)` does not exist on
Postgres: write `GREATEST`/`LEAST`, which `engine` registers on SQLite with
Postgres's NULL-ignoring meaning. To re-check Postgres, install one into a
scratch conda env (`conda create -p <dir> -c conda-forge postgresql=16`),
`initdb -E UTF8` (the default can be SQL_ASCII, which makes psycopg return
bytes), and point `DATABASE_URL` at it; SOURCE_OF_TRUTH.md "Postgres,
measured" lists what was run.

Three rules the schema enforces, each of which was a bug once:

- **Chain is part of identity.** Every unique constraint naming an address
  names a chain first. EVM addresses are lower-cased on the way in and Solana's
  are not — base58 is case-sensitive, and folding it corrupts every mint.
  **And ONE function decides the chain** (owner, 2026-10-15: CUBE, a Base
  token, on the Tokens page twice -- 12 alerts as Solana, 8 as Base; "it
  happened with asteroid on eth as well"). A dozen writers each decided it:
  `hit.get("chain") or "solana"` in `record.watch_alert` (the only writer
  of `alerts`), `entry.get("chain") or "solana"` in the top-up note, and
  `evm.chain_of(mint)` -- Base for ANY 0x, "a fallback, not a reading" --
  in the scan ledger. Now every writer files through
  `audit.chains.chain_for(address, *readings)`: base58 is Solana, an 0x
  address takes the first EVM READING (index chainId, the watch entry,
  the scanner's own chain, `market.known_chain`), else the labelled Base
  default (`guess=False` refuses instead) -- never Solana. Under them,
  `repo.filed` re-files a contradicted chain in every token-keyed writer
  and COUNTS it (`repo.REFILED`, /health `state.chain_repair.
  refiled_at_write`, which should stay empty).
  `test_no_writer_keeps_its_own_solana_default` fails on a writer that
  goes back to its own default. **The rows already written** are re-filed
  once at boot by `data/chain_repair.py` (`schema_meta` `chain_repair_v1`,
  bounded, in a thread): evidence only (a sibling row in a table whose
  writer READ its chain, a finished scan, the watch registry handed in),
  never a call; no evidence or two EVM chains = counted, not moved;
  duplicates dropped with references re-pointed, aggregates folded,
  positions rebuilt. Its table lists must cover every (chain, address)
  table (`test_every_chain_keyed_table_is_covered_by_the_chain_repair`).
  Readers group a stray 0x-under-Solana row under the EVM default and say
  so (`query_service._shown_chain_sql`, `chain_guessed`; the alerts feed,
  the Tokens list's extras and `watch_service.everything` too).
  The adversarial review's rules (each with a `test_cube_twice_*` /
  `test_asteroid_on_eth_*`):
  - **A writer that read nothing asks the store before the default.** A
    failed 0x /scan takes the watch entry (`watch.entry_chain(guess=False)`),
    then `chain_repair.stored_chain` (the one EVM chain the READ evidence
    names) -- `market.known_chain` is DexScreener's cache only and is empty
    whenever DexScreener did not answer. `_failed_only_newest` treats an 0x
    contract read on ANY EVM chain as read.
  - **A family placeholder is not a reading.** `chain_for(token, "evm")`
    is the Base DEFAULT; a card that may only name what was read passes
    `guess=False` (`render._tt_chain`: `/toptraders 0x…` was headed Base).
  - **`repo.filed` moves the write, not the read behind it.** A writer
    whose row is a FINDING read on that chain drops a wrong-family write
    (`repo.read_on_wrong_chain`, counted as `<writer> (dropped)`): the
    candle sweep's NO_POOL "on solana" overwrote the Base token's state.
  - **A merge folds a baseline WHOLE** (`FOLD[...]["together"]`): first
    MC, its wallet and its time from the row with the earliest first buy,
    or `update_market` measures a fabricated multiple. Running totals
    (`token_watch_wallets`) are summed, a priced trade copy fills the
    survivor's NULLs (trades are MERGE), migrate.py's columns are folded
    (`_cols`), and derived counts are recounted after (`_refresh_watches`,
    `_refresh_rollups`).
  - **A page is not a cap.** Each pass reads every address in pages of
    `MAX_ADDRESSES`; only the clock cuts one, PARTIAL, with its place in
    `schema_meta` `chain_repair_v1:cursor` for the next boot. /health errors
    are `_scrub`bed of addresses (a Postgres DETAIL quotes the key).
- **Unknown is not zero.** Nullable columns stay NULL. A missing market cap is
  not a market cap of nothing, and `COALESCE(excluded.x, table.x)` on every
  upsert means a failed read cannot blank a good one.
- **Keep by default; bound what grows per event.** `db.py :: prune` deletes
  alerts after seven days, which is exactly why "what happened after our
  dormant alerts last month" could not be answered. That lesson stands: do
  not prune anything somebody will ask a historical question about.
  But "keep everything" is not a policy either. On 2026-09-27 Railway's
  4.4GB volume reached 100% and EVERY WRITE FAILED -- the owner saw
  "Tracking could not be saved.", a sentence about the one thing that was
  not broken, because `repo.safe` turns each failed write into its caller's
  default. `autonomous_checkpoints` was 1.95M rows of JSON snapshots and
  `learning_outcomes` 2.69M, neither with any bound at all (both
  subsystems are now retired and their tables dropped).
  `data/retention.py` is the one place bounds live. Two rules:
  - **A bound must not break a reader.** A plain `WHERE ts < cutoff`
    takes the newest row of everything that went quiet, which is often
    the set a reader needs; a row with its measurement still NULL is
    awaiting a horizon, not aged out.
  - **A store at 0 bytes cannot free itself.** Freeing space is a
    transaction and a transaction needs journal room: the checkpoint and
    the DELETE both returned OperationalError on production. `DROP TABLE`
    unlinks a page tree instead of journalling rows, which is why
    `retention.drop_retired_tables` runs FIRST in `run_all` and is the
    FULL-volume rescue at boot. It only ever drops `schema.DROPPED_TABLES`,
    so it is idempotent and needs no marker.
- **A retired subsystem's tables go in `schema.DROPPED_TABLES`, with their
  indexes out of `INDEXES`** (an index over a dropped table makes migrate
  log an error every boot). **`pattern_cursors` is NOT retired** though its
  pattern layer is: `data/cursors.py` keeps the live job cursors in it
  (forward returns, the operator pass, tracked outcomes), and dropping it
  restarts each from zero. A column a store built earlier still holds is
  cleared by retention, never DROP COLUMN (a table rewrite on a volume
  that just ran out of room): `wallets.funder` (2026-10-30).
- **Token transfers and funding links are gone** (owner, 2026-10-30, the
  30 GB volume full): their five tables are in `DROPPED_TABLES`, the
  webhook stores trade legs only, and `retention.purge_funding_relationships`
  clears what they left in the tables that stay. `intel.md` has the rule.
- **Store passes run OFF the event loop, in short holds** (the loop
  watchdog, 2026-10-21: the site stopped answering). `offloop.run(name,
  fn)` is the one hand-off for a worker's store pass: one copy per name
  (a pass a `wait_for` orphaned answers `busy`), `MAX_THREADS` (4) of its
  own threads, never the default executor's; /health `state.loop.offloop`.
  A thread does not shorten a statement: the store has ONE connection under
  ONE lock, and the loop waits for it whoever holds it -- so a moved pass
  is made of short statements or STEPPED: `db.prune` walks each table a
  rowid range at a time (`PRUNE_STEP_ROWS` 250, `PRUNE_MAX_STEPS` a pass,
  a pause outside the lock -- `threading.Lock` is not fair), `db.reclaim`
  and `retention.incremental_reclaim` free `RECLAIM_STEP_PAGES` per hold.
  Measured on a seeded 1 GB legacy file: the old prune held the lock 3.5 s
  (318 ms with nothing to delete: a scan); stepped, max hold 89 ms, 0.1 ms
  steady. LOCK ORDER: `engine._lock` and `db._lock` are LEAVES -- nothing
  is acquired while either is held (`engine.checkpoint` takes `_lock` too)
  -- `repo._due_lock` before `engine._lock`, and no threading lock is held
  across an `await` (`test_owner_the_store_locks_never_wait_on_each_other`
  measures the order). A pass that WRITES the same rows as the loop needs
  its own rule before it moves (`_due_lock`, the deferred rebuilds).
  The review's rules (each with a `test_review_stalls_*`):
  - **"Made of short statements" is measured, never assumed.**
    `derive_cotrading`'s opening GROUP BY was ONE statement over every
    token: 6.7 s held on a seeded 1M-observation store. It reads a page of
    tokens per statement now (`wallet_intel._quiet_tokens`, keyset on
    `ix_obs_token`): 56 ms. The rescoring is per-wallet statements, NOT
    measured at production size.
  - **A figure measured across holds is not one fact.** The reclaim's MB is
    the file's page count either side of EACH step, inside that hold (the
    freelist before the first and after the last counted the loop's inserts
    in between as "returned to the volume").
  - **A closed legacy store stays closed.** `db.close()` sets `_closing`
    under `_lock`; every prune / reclaim step takes `db._step()`, which
    checks it BEFORE `conn()` -- a step after close would reopen the file
    during shutdown and never close it.
- **Reads have their own connections (SQLite, `.556`; owner: "Loading is
  slow ... I said like 5 times").** `engine.query` sends a plain SELECT to
  a pool of `READERS` (env `STORE_READERS`, 6; 0 = the old one-lock path)
  read-only WAL connections, `READER_CACHE_KIB` each, never under `_lock`;
  `connect()` returns an open connection without the lock. A read stays on
  the one connection when its thread holds `_lock` (a write block), when
  its OWN thread left uncommitted work (`_pending`, cleared by any commit
  or rollback -- another thread's open write never sends a read back to
  the lock), for anything but SELECT / a DML-free WITH (`_read_only`), and
  when a reader fails (closed, the statement re-run on the lock -- a TEMP
  table, a missing schema). `close()` closes the readers (a generation
  counter retires one still out), or a reset test store keeps the old file
  open. /health `store_lock.readers`: reads, waits, fallbacks, errors.
  `count_rows` steps by rowid on SQLite when a table has no `id`, and
  pauses as long as each step held. `test_owner_reads_do_not_queue_*`.
  **A cursor read is the id range, never an index on `chain` (`.570`).**
  `WHERE id > ? AND id <= ? AND chain=? ... ORDER BY id` made SQLite walk
  `ix_trades_wallet_token`'s chain prefix -- every Solana trade -- and sort:
  the tracked-outcomes entries pass held a reader 312-549 s on production,
  every pass. Write `chain || '' = ?` (and `kind || ''` etc.) so only the
  rowid range is read; check EXPLAIN QUERY PLAN says INTEGER PRIMARY KEY.
  **Built pages survive a restart (`.570`, `data/page_snapshots.py`):** a
  gzipped copy in `schema_meta` (`page_snapshot:<name>`), served as an OLD
  copy up to 12 h while one rebuild runs -- All wallets' default list and
  Good wallets' records.
  **Readers in three classes (`.571`):** the loop takes any and never
  waits; a dashboard request (`_REQUEST` set by the admin middleware,
  inherited by its threadpool / `to_thread` work) takes all but
  `LOOP_RESERVE` and waits `REQUEST_WAIT_S` (2 s); background work (a warm-up
  thread, an off-loop pass -- no `_REQUEST`) all but `LOOP_RESERVE +
  REQUEST_RESERVE`, waiting `READER_WAIT_S`. `READERS` 8. A thread started
  from a request does NOT inherit `_REQUEST` (threading copies no context):
  it is background, which is right for a rebuild behind a page.
  **The event loop never waits for a reader (`.569`):** on a thread
  running a loop (`_on_loop`), a full pool means the one connection at
  once (`loop_fallbacks` on /health); a worker thread may hold all but
  `LOOP_RESERVE` readers and waits `READER_WAIT_S` (15 s) before taking the
  lock -- a heavy page read that gave up after 2 s took the lock every
  write waits for. .567's /health had the webhook's alert delivery waiting
  2.5 s here behind Good wallets' page builds.
  `test_owner_the_loop_never_waits_for_a_read_connection`.
- **The WAL is folded OFF the lock (`.558`).** `engine.passive_checkpoint`
  (its own connection, PASSIVE, no `_lock`) runs every
  `CHECKPOINT_EVERY_S` from `app._checkpoint_loop`, which also calls
  `take_over_checkpoints` (commits checkpoint inline only past
  `WAL_AUTOCHECKPOINT_PAGES`, a safety net; SQLite's 1000 made a commit
  copy and sync the log inside the write lock: 1-9 s writes).
  `engine.checkpoint` folds first, then TRUNCATEs under the lock waiting
  at most `TRUNCATE_BUSY_MS` for readers (it held the lock the full 15 s
  busy timeout waiting on the read connections). /health
  `store_lock.checkpoints`. Writes from the event loop wait on the lock
  however short the statement: a side-effect write in a loop path goes in
  `asyncio.to_thread`, awaited (the webhook's `_record_tx`, `data.usage`
  flushes, the backfill worker's boot
  UPDATEs and `registry_sweep`).
- **/health reports the disk** -- room left, the db and its `-wal` sized
  separately, the biggest tables, and what the last reclaim managed. None of
  it existed while a full volume spent a day presenting as a tracking bug. A
  volume filled by the journal and one filled by data look identical from
  outside and are fixed differently. The table counts are measured in a
  thread and only read from cache: a COUNT over 94 tables of a 4GB store
  inside the synchronous health route is its own outage.
- **The storage audit (`store.measure_all`) runs at boot AND daily** from
  the worker's retention pass, in a thread: biggest tables by rows and
  bytes, empty tables, and `measure_duplicates` -- every unique key whose
  DDL lets a NULL in (`nullable_unique_keys`) with the copies it let
  through, bounded by a group cap and a time budget (None = not measured,
  never "clean"). It reports and never deletes. `engine.disk` names
  `stale_db_files` (database-shaped files that are neither the live store
  nor `db.py`'s still-written legacy file -- a prefix match once hid
  `raytrack-data.db.bak`) and `wal_runaway` (`wal_verdict`: over
  max(512 MB, 25% of the db); None when the db is unsized). The supervisor
  raises DISK_FULL / DISK_LOW / WAL_RUNAWAY as DATABASE_DEGRADED incidents;
  the Database page's Storage panel reads `store.storage_report()`, the
  same cache.
- **Every schema table needs a writer** (`test_every_table_in_the_schema_
  has_a_writer`). `transaction_events`, `swaps`, `scans` and `watchlists`
  had none and no reader, and are in `DROPPED_TABLES`.

`data/cache.py` is the durable cache, and it is the largest API saving in the
codebase: the wallet and GMGN caches were six-hour in-process dicts on a bot
that redeploys on every push. TTL is a property of the DATA (`stable` 30d /
`semi` 6h / `volatile` 60s / `realtime` 10s), not of the caller.

**`deployments` market columns are the LAUNCH, not now (`.383`).**
`fdv_usd`, `liq_usd`, `vol24h_usd` are frozen at detection -- for a
Pump.fun token, its bonding curve (~$3K liquidity). The radar admitted
graduated tokens and then judged them on those numbers, so it stayed empty.
Current numbers live in `dex_pools`, and `dex_pools.market_at` (not
`last_seen_at`, which venue-only writes bump) says when they were read.
Venue writes go through `repo.graduated_venue_sql()`: graduation is
one-way in every writer.

**`temp_store=FILE` on every connection, never MEMORY** (owner, 2026-11-04:
Memory was $26.20 of a $31.67 Railway bill, RAM in spikes of 10-60 GB). In
MEMORY an unindexed sort / GROUP BY holds its whole temp B-tree in RAM with
no bound, once per connection. RAM is billed by the GB-minute; /health
`state.memory` splits the process from page cache.

**A NULLABLE column in a unique key needs a NULL-SAFE index** (2026-10-25,
the since-dropped `token_transfers`: a row with an unknown counterparty was
inserted on every re-delivery). A `COALESCE(..., '')` unique index and a
target-less `ON CONFLICT DO NOTHING` keep it at zero;
`store._nullsafe_guard` answers such a key from the index's existence.

**`@safe(default)` builds the default fresh on each failure (`.383`).**
`@safe(list)` used to return the `list` TYPE (truthy, so `f() or []`
crashed the caller), and `@safe({})` shared one dict across failures.

To run a real Postgres check, use the `postgres-check` skill.
