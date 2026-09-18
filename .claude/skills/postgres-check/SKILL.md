---
name: postgres-check
description: Run RayTrack's durable store against a real local Postgres 16 to prove SQL portability. Use when a change adds or alters SQL in data/ or services/ and the brief asks for Postgres verification.
---

# Check the store on a real Postgres

Production runs SQLite. Railway has no `DATABASE_URL`, and `/health`
reports `store.backend`. So a Postgres pass is **LOCALLY VERIFIED** at
best. Without one, say **NOT LIVE VERIFIED** and never claim it was tested.

1. **Cheap first:** grep the diff for SQLite-only spellings before starting
   a server:
   - two-argument `MAX(a, b)` / `MIN(a, b)`: use `GREATEST` / `LEAST`;
   - `NOT ok` on a `BOOL_` column: write `ok=0`;
   - a bare `%` or `?` inside a SQL literal (`engine.to_pyformat` handles
     both, but check).
2. **Cluster:** in a scratch directory run
   `conda create -p <dir> -c conda-forge postgresql=16`, then
   `initdb -E UTF8 -D <dir>/pg` (the default may be SQL_ASCII, and then
   psycopg returns bytes). Start it with `pg_ctl -D <dir>/pg -l <dir>/pg.log start`.
3. **Point the store at it:** set
   `DATABASE_URL=postgresql://localhost/<db>` and run `store.setup()`. It
   should create every table and index with no errors. Then exercise the
   write paths you touched and the admin GET routes that read them.
4. **Record it:** add the result to `SOURCE_OF_TRUTH.md` under
   "Postgres, measured". Grep for that heading; don't read the file whole.
   Stop the cluster afterwards.
