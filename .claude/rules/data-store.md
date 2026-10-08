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
  pattern layer is: `data/cursors.py` keeps the live `relations:funding`
  and `funding:flags` cursors in it, and dropping it rebuilds the
  relationship graph from zero.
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

**`@safe(default)` builds the default fresh on each failure (`.383`).**
`@safe(list)` used to return the `list` TYPE (truthy, so `f() or []`
crashed the caller), and `@safe({})` shared one dict across failures.

To run a real Postgres check, use the `postgres-check` skill.
