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
- **Nothing is pruned but raw `api_usage`.** `db.py :: prune` deletes alerts
  after seven days, which is exactly why "what happened after our dormant
  alerts last month" could not be answered.

`data/cache.py` is the durable cache, and it is the largest API saving in the
codebase: the wallet and GMGN caches were six-hour in-process dicts on a bot
that redeploys on every push. TTL is a property of the DATA (`stable` 30d /
`semi` 6h / `volatile` 60s / `realtime` 10s), not of the caller.

To run a real Postgres check, use the `postgres-check` skill.
