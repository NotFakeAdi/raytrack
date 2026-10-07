"""Verify the data foundation's SQL against PostgreSQL. Two modes.

    python pgcheck.py            # grammar only, no server needed
    DATABASE_URL=postgresql://localhost/raytrack python pgcheck.py --execute

**The two are not the same claim and this script refuses to blur them.** With
no server it reads every statement the subsystem issues with a PostgreSQL
grammar and reports PARSED. With `--execute` and a real `DATABASE_URL` it
creates the schema, runs the write paths and the admin reads against the
server, and reports EXECUTED. It prints which one it did, every time, in
those words -- because "we checked it against Postgres" has meant both
things in this repo's history and only one of them is worth anything.

Why it exists at all: production runs SQLite, Railway has no `DATABASE_URL`,
and no phase so far has had a PostgreSQL runtime available on the machine the
code was written on. This is the path somebody who DOES have one can run
without reconstructing what to test.

The grammar mode needs `sqlglot` (pip install sqlglot); without it the script
says so and exits rather than pretending to have checked anything.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
import time

# Every statement the subsystem issued, captured at execution. Recording them
# here rather than extracting them from source is the difference between
# checking the SQL that runs and checking a guess about it: half of these are
# built from f-strings whose fragments are column lists and IN-marks.
SEEN: dict = {}


def _spy(dbe):
    for name in ("execute", "query", "one", "scalar", "affected",
                 "returning_id", "executemany"):
        real = getattr(dbe, name)

        def wrapper(sql, *a, _real=real, _name=name, **kw):
            SEEN.setdefault(str(sql).strip(), _name)
            return _real(sql, *a, **kw)
        setattr(dbe, name, wrapper)


def exercise(now: int) -> dict:
    """Drive every path whose SQL this script exists to check.

    The autonomous engine, the pattern layer and the learning layer were the
    bulk of this once; all three were retired (docs/ARCHIVE_AUTONOMOUS_AND_
    LEARNING.md). What is left is the data foundation they sat on, the job
    cursors that outlived them, and the optional Nansen layer.
    """
    from data import cursors, repo

    out = {"routes": 0, "route_errors": []}

    # The foundation writers.
    binance = "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9"
    repo.record_funding("solana", {"src": "Pg1Funder" + "f" * 35,
                                   "dst": "Pg1Ch1ld" + "c" * 36,
                                   "sig": "pg1", "ts": now, "usd": 100})
    repo.record_funding("solana", {"src": binance, "dst": "Pg2Ch1ld" + "c" * 36,
                                   "sig": "pg2", "ts": now, "usd": 100})
    repo.reconcile_funding_flags(0, 500)

    from services import wallet_intel
    wallet_intel.reconcile_funding_pass()
    wallet_intel.derive_funding_relationships(full=True)
    wallet_intel.derive_funding_relationships()
    wallet_intel.derive_cotrading()
    wallet_intel.derive_clusters()
    wallet_intel.repair_funding_flags(batches=2, size=100)
    wallet_intel.foundation(90)
    # The cursor store the retirement moved into `data/`. Its upsert uses
    # GREATEST and a CASE on `excluded`, both of which have to parse.
    cursors.advance("pgcheck", ts=now, row_id=1, state={"ok": 1})
    cursors.cursor("pgcheck")

    # The optional layer, so its SQL is captured too. It is OFF in
    # production and its READS still have to parse on Postgres.
    from nansen import facts as nfacts, gate as ngate, reconcile as nrec
    from nansen import worker as nworker
    nfacts.call_summary(24)
    nfacts.health()
    nrec.report(limit=5)
    nrec.wallet("solana", "A1phaWa11et00" + "a" * 30)
    ngate.spend_today()
    nworker.health()
    asyncio.run(nworker.pass_once())

    # Every GET on the Nansen router, plus the moved foundation read.
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from dashboard.nansen_api import router as nansen_router
    from dashboard.api import router as admin_router

    app = FastAPI()
    app.include_router(nansen_router)
    app.include_router(admin_router)
    client = TestClient(app)
    head = {"Authorization": f"Bearer {os.environ['ADMIN_API_TOKEN']}"}
    urls = []
    for route in nansen_router.routes:
        path = getattr(route, "path", "")
        if "POST" in getattr(route, "methods", set()) or "{" in path:
            continue
        if path.endswith("/nansen/subject"):
            path += "?chain=solana&address=A1phaWa11et00" + "a" * 30
        urls.append(path)
    urls.append("/admin/api/intel/foundation")
    for url in urls:
        got = client.get(url, headers=head)
        out["routes"] += 1
        if got.status_code >= 500:
            out["route_errors"].append(f"{url} -> {got.status_code}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true",
                    help="run against the real DATABASE_URL, not just parse")
    args = ap.parse_args()

    url = (os.environ.get("DATABASE_URL") or "").strip()
    executing = bool(args.execute and url)
    if args.execute and not url:
        print("--execute needs DATABASE_URL. Nothing was run.")
        return 2

    os.environ.setdefault("ADMIN_API_TOKEN", "pgcheck-local-only")
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

    from data import engine as dbe, store as ds
    if not executing:
        # A throwaway SQLite file. The point of this run is the STATEMENTS,
        # and they are the same whichever backend answers them.
        ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "pgcheck.db"))
    else:
        ds.setup()
    _spy(dbe)

    now = int(time.time())
    got = exercise(now)
    backend = dbe.backend()

    print()
    if executing:
        print(f"EXECUTED against {backend}: every statement below actually "
              f"ran on the server.")
    else:
        print(f"PARSED only. The statements ran on {backend}; what is checked "
              f"against PostgreSQL is their GRAMMAR, not their execution.")
    print(f"  routes exercised: {got['routes']}")
    for err in got["route_errors"]:
        print(f"  ROUTE ERROR: {err}")
    print(f"  distinct statements captured: {len(SEEN)}")

    if executing:
        print("  schema:", dbe.scalar(
            "SELECT COUNT(*) AS n FROM information_schema.tables "
            "WHERE table_schema='public'", default=0), "tables")
        return 1 if got["route_errors"] else 0

    try:
        import sqlglot
        from sqlglot.errors import ParseError, TokenError
    except ImportError:
        print("\n  sqlglot is not installed, so NOTHING was checked against a "
              "PostgreSQL grammar. `pip install sqlglot` and run again.")
        return 2

    from data.engine import ddl, to_pyformat
    from data import schema

    bad = []
    for sql in sorted(SEEN):
        try:
            sqlglot.parse_one(
                to_pyformat(sql).replace("%s", "?").replace("%%", "%"),
                dialect="postgres")
        except (ParseError, TokenError) as e:
            bad.append((sql[:120], str(e)[:110]))
    ddl_bad = []
    for name, sql in sorted(schema.TABLES.items()):
        try:
            sqlglot.parse_one(ddl(sql, for_backend="postgres"),
                              dialect="postgres")
        except (ParseError, TokenError) as e:
            ddl_bad.append((name, str(e)[:110]))
    idx_bad = []
    for sql in getattr(schema, "INDEXES", ()) or ():
        try:
            sqlglot.parse_one(ddl(sql, for_backend="postgres"),
                              dialect="postgres")
        except (ParseError, TokenError) as e:
            idx_bad.append((str(sql)[:60], str(e)[:90]))

    print(f"  parsed as PostgreSQL: {len(SEEN) - len(bad)}/{len(SEEN)}")
    print(f"  table DDL:            {len(schema.TABLES) - len(ddl_bad)}"
          f"/{len(schema.TABLES)}")
    print(f"  indexes:              "
          f"{len(schema.INDEXES) - len(idx_bad)}/{len(schema.INDEXES)}")
    for what, why in bad + ddl_bad + idx_bad:
        print(f"    FAIL {what}: {why}")
    print("\n  This is a grammar check. It cannot catch a type mismatch, a "
          "missing index, a locking problem or a transaction boundary -- run "
          "with --execute against a real server for those.")
    return 1 if (bad or ddl_bad or idx_bad or got["route_errors"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
