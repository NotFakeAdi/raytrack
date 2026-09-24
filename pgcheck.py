"""Verify the intelligence layer's SQL against PostgreSQL. Two modes.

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
    """Drive every path whose SQL this script exists to check."""
    from data import deploy_store, engine as dbe, repo
    import tests_patterns_fixtures as fixtures

    out = {"routes": 0, "route_errors": []}
    fixtures.build(now)

    # The foundation writers.
    binance = "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9"
    repo.record_funding("solana", {"src": "Pg1Funder" + "f" * 35,
                                   "dst": "Pg1Ch1ld" + "c" * 36,
                                   "sig": "pg1", "ts": now, "usd": 100})
    repo.record_funding("solana", {"src": binance, "dst": "Pg2Ch1ld" + "c" * 36,
                                   "sig": "pg2", "ts": now, "usd": 100})
    repo.reconcile_funding_flags(0, 500)

    from services import wallet_intel
    wallet_intel.derive_funding_relationships(full=True)
    wallet_intel.derive_cotrading()
    wallet_intel.derive_clusters()

    deploy_store.record_deployment(
        {"chain": "solana", "token": "PgT0ken" + "t" * 37,
         "kind": "pool_created", "source": "geckoterminal/new_pools",
         "pool": "PgP00l" + "p" * 38, "deployed_at": now - 300,
         "detected_at": now - 200, "liq_usd": 40_000.0},
        {"deployer": "PgDep1oyer" + "q" * 34})

    # The autonomous engine and the pattern layer, every job.
    from autonomous import engine as auto, watchers
    watchers.seed_defaults()
    for _ in range(4):
        asyncio.run(auto.pass_once())
    auto.health()

    from autonomous.patterns import (anomalies, archetypes, ledger, mining,
                                     similarity, universe, validation, worker)
    for _ in range(10):
        asyncio.run(worker.pass_once())
    rows = ledger.page(limit=3) or []
    for r in rows:
        validation.validate(r["pattern_key"], now)
        ledger.versions(r["pattern_key"])
        ledger.observations(r["pattern_key"], split="HOLDOUT")
    if rows:
        validation.promote(rows[0]["pattern_key"], "pg check")
        validation.retire(rows[-1]["pattern_key"], "pg check")
    validation.evidence_for("solana", "wallet", ["dormant_wallet"])
    mining.mine(since=now - 90 * 86400, persist=False, now=now)
    ledger.decay(now)
    ledger.unmeasured()
    anomalies.sweep(now=now)
    anomalies.recent()
    anomalies.counts_by_kind()
    for kind in ("wallet", "token", "deployer"):
        archetypes.refresh(kind, now=now)
        archetypes.population(kind)
    similarity.similar("solana", "wallet", "A1phaWa11et00" + "a" * 30)
    similarity.similar_cases("solana", ["alert_dormant", "whale_wallet"])
    universe.counts(now - 90 * 86400)
    universe.observations(since=now - 90 * 86400, limit=20)
    universe.coverage(now - 90 * 86400)
    worker.health()

    # The learning layer: examples, outcomes, splits, a fit and a refusal.
    # Driven through the real passes rather than through hand-written SQL,
    # because half the statements in this subsystem are built from f-strings
    # whose fragments are column lists and IN-marks.
    import tests_learning_fixtures as lfixtures
    from learning import dataset as ldataset, models as lmodels
    from learning import training as ltraining, worker as lworker

    lfixtures.build(now, wallets=14, tokens=10, per_wallet=8)
    for _ in range(8):
        if not ldataset.build_pass(limit=200).get("read"):
            break
    for _ in range(8):
        if not ldataset.outcome_pass(limit=200).get("read"):
            break
    ldataset.split_pass(limit=5000)
    ldataset.health()
    for target, spec in lmodels.TARGETS.items():
        kind = "linear" if spec["kind"] == "REGRESSION" else "logistic"
        got = ltraining.train(target, kind=kind)
        ltraining.train(target, kind="base_rate")
        if got.get("model_key"):
            ltraining.shadow_predict(got["model_key"], limit=50)
    ltraining.settle(limit=200)
    ltraining.status()
    lmodels.registry()

    # Phase 4.5: scans as a population, the shadow assessment, the case lab.
    from services import wallet_discovery as _wd
    from learning import cases as lcases

    tok = "PgScan" + "s" * 38
    _wd.record_scan({
        "token": {"chain": "solana", "mint": tok, "symbol": "PG"},
        "market": {"marketCap": 500_000.0, "liquidityUsd": 40_000.0,
                   "priceUsd": 0.05},
        "stats": {"uniqueOwners": 12, "apiCalls": 2},
        "holders": [{"owner": "PgW%s" % str(i).zfill(40), "rank": i + 1,
                     "positionUsd": 800.0, "usdTotal": 40_000.0,
                     "usdKnown": True, "txCount": 20, "buys": 8, "sells": 3,
                     "entryMcap": 100_000.0, "entryTs": now - 86400,
                     "entryHow": "buy", "notable": i < 4}
                    for i in range(12)]},
        source="TELEGRAM", identity={"telegram_id": 1, "chat_id": -1})
    for _ in range(4):
        if not ldataset.build_pass(limit=100,
                                   origin=ldataset.ORIGIN_SCAN).get("read"):
            break
    ldataset.assess_pass(limit=50)
    lcases.import_cases(f"solana,{tok},FAILED_CASE,pgcheck", author="pgcheck")
    lcases.run_batch(limit=10)
    lcases.library(limit=5)
    got_case = dbe.scalar("SELECT MIN(id) AS n FROM learning_cases",
                          default=1) or 1
    lcases.detail(got_case)

    # Phase 4.75: evaluation, the reports and the shadow calibrations.
    from learning import validate as lvalidate

    for _ in range(4):
        if not lvalidate.evaluate_pass(limit=100).get("read"):
            break
    lvalidate.verdict_report()
    lvalidate.axis_report()
    lvalidate.coverage_report()
    lvalidate.health()
    for setting in lvalidate.SETTINGS:
        lvalidate.calibrate(setting)
    lvalidate.candidates()
    lcases.benchmark(got_case)
    lcases.benchmark_batch(limit=10)
    asyncio.run(lworker.pass_once())
    lworker.health()

    # The optional layers, so their SQL is captured too. Both are OFF in
    # production and their READS still have to parse on Postgres -- a
    # grammar check that skipped them would have been reporting a number
    # about the code it already covered.
    from nansen import facts as nfacts, gate as ngate, reconcile as nrec
    from nansen import caselab as ncase, worker as nworker
    nfacts.call_summary(24)
    nfacts.health()
    nrec.report(limit=5)
    nrec.wallet("solana", "A1phaWa11et00" + "a" * 30)
    ncase.plan(limit=5)
    ngate.spend_today()
    nworker.health()
    asyncio.run(nworker.pass_once())

    from agent import memory as agmem, plan as agplan, worker as agworker
    got_inv = agplan.investigate(
        "token", dbe.scalar("SELECT token AS n FROM discovery_runs LIMIT 1",
                            default="So" + "a" * 30) or "So" + "a" * 30,
        "solana", trigger="PGCHECK")
    ag_id = agmem.store(got_inv) or 1
    agmem.evidence(ag_id)
    agmem.tool_calls(ag_id)
    agmem.recent(limit=5)
    agmem.health()
    agmem.expire()
    agplan.investigate("wallet", "A1phaWa11et00" + "a" * 30, "solana",
                       trigger="PGCHECK")
    agworker.enqueue("token", "So" + "b" * 30, "solana")
    asyncio.run(agworker.pass_once())
    agworker.health()

    # The outcome loop's own writes and reads, which the pass alone may not
    # reach: it only picks investigations whose outcomes are unsettled.
    from agent import outcomes as agout
    agout.evaluate_one(ag_id)
    agout.evaluate_pass(limit=3)
    agout.for_investigation(ag_id)
    agout.report()
    agout.health()

    # Every admin route on all five routers.
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from dashboard.autonomous_api import router as auto_router
    from dashboard.patterns_api import router as pat_router
    from dashboard.learning_api import router as learn_router
    from dashboard.nansen_api import router as nansen_router
    from dashboard.agent_api import router as agent_router

    app = FastAPI()
    app.include_router(auto_router)
    app.include_router(pat_router)
    app.include_router(learn_router)
    app.include_router(nansen_router)
    app.include_router(agent_router)
    client = TestClient(app)
    head = {"Authorization": f"Bearer {os.environ['ADMIN_API_TOKEN']}"}
    inv_id = dbe.scalar("SELECT MIN(id) AS n FROM autonomous_investigations",
                        default=1) or 1
    key = rows[0]["pattern_key"] if rows else "x"
    example_id = dbe.scalar("SELECT MIN(id) AS n FROM learning_examples",
                            default=1) or 1
    for route in (list(auto_router.routes) + list(pat_router.routes)
                  + list(learn_router.routes) + list(nansen_router.routes)
                  + list(agent_router.routes)):
        path = getattr(route, "path", "")
        if "POST" in getattr(route, "methods", set()):
            continue
        url = (path.replace("{investigation_id}", str(inv_id))
                   .replace("{watcher_id}", "sys:wallets"))
        if "{" in url:
            continue
        if "/patterns/detail" in url or "/patterns/versions" in url:
            url += f"?pattern_key={key}"
        elif "/patterns/similar" in url:
            url += "?chain=solana&entity_id=" + "A1phaWa11et00" + "a" * 30
        elif "/patterns/cases" in url:
            url += "?chain=solana&predicates=alert_dormant,whale_wallet"
        elif "/learning/example" in url and "/examples" not in url:
            url += f"?example_id={example_id}"
        elif url.endswith("/learning/scan"):
            url += f"?run_id={dbe.scalar('SELECT MIN(id) AS n FROM discovery_runs', default=1) or 1}"
        elif url.endswith("/learning/case/benchmark"):
            url += f"?case_id={dbe.scalar('SELECT MIN(id) AS n FROM learning_cases', default=1) or 1}"
        elif url.endswith("/learning/case"):
            url += f"?case_id={dbe.scalar('SELECT MIN(id) AS n FROM learning_cases', default=1) or 1}"
        elif url.endswith("/nansen/subject"):
            url += "?chain=solana&address=A1phaWa11et00" + "a" * 30
        elif url.endswith("/agent/investigation"):
            url += f"?id={ag_id}"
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
    os.environ.pop("AUTONOMOUS_ENGINE", None)
    os.environ.pop("AUTONOMOUS_PATTERNS", None)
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
