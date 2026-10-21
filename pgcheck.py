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
    # `_q` too: the boot chain repair runs its statements on one cursor per
    # table (`engine.cursor` + `engine._q`), which the verbs above never see.
    for name in ("execute", "query", "one", "scalar", "affected",
                 "returning_id", "executemany", "_q"):
        real = getattr(dbe, name)

        def wrapper(sql, *a, _real=real, _name=name, **kw):
            SEEN.setdefault(str(sql).strip(), _name)
            return _real(sql, *a, **kw)
        setattr(dbe, name, wrapper)


#: The fixture's identities. Solana spellings (never folded), so the same
#: strings reach every reader unchanged.
W1 = "PgWa11etA" + "a" * 35          # a consistent trader
W2 = "PgWa11etB" + "b" * 35          # its privately funded sibling
W3 = "PgWa11etC" + "c" * 35          # a losing trader
TOK = "PgT0ken" + "t" * 37
TOK2 = "PgT0kenB" + "u" * 36
FUNDER = "Pg1Funder" + "f" * 35
BINANCE = "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9"


def _guard_sockets() -> None:
    """Loopback only. A GET route is never supposed to call a provider; if
    one does, this run fails loudly instead of spending a key or hanging.
    The same guard `conftest.py` puts round pytest."""
    import ipaddress
    import socket

    real = socket.socket.connect

    def guard(self, address, *a, **kw):
        if isinstance(address, tuple) and address:
            host = str(address[0])
            try:
                local = ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = host in ("localhost",)
            if not local:
                raise OSError(f"pgcheck: outbound connection to {host} refused")
        return real(self, address, *a, **kw)
    socket.socket.connect = guard


def build_fixture(now: int) -> dict:
    """A small store written through the SURVIVING write paths -- the real
    writers, not hand INSERTs, so the statements captured are the ones
    production issues. Returns the ids the route sweep fills paths with.

    Before `.387` this was `tests_patterns_fixtures` and the learning
    fixtures; both went with the layers they served, and the sweep fell
    from 54 routes to 5. Everything below is a writer the product still
    calls.
    """
    from data import engine as dbe, registry, repo, universe
    from data.models import Trade
    day = 86400

    # Trades: two consistent traders and a losing one, through the one
    # ingest path (positions are rebuilt by it).
    for w, win in ((W1, 1.3), (W2, 1.25), (W3, 0.6)):
        for i in range(8):
            tok = f"PgPos{i}" + "p" * 35
            opened = now - (60 - i * 7) * day
            repo.ingest_trade(Trade(chain="solana", tx_hash=f"{w[:9]}-b{i}",
                                    wallet=w, token=tok, side="buy", qty=100.0,
                                    usd=1000.0, price_usd=10.0, ts=opened,
                                    source="pgcheck"))
            repo.ingest_trade(Trade(chain="solana", tx_hash=f"{w[:9]}-s{i}",
                                    wallet=w, token=tok, side="sell",
                                    qty=100.0, usd=1000.0 * win,
                                    price_usd=10.0 * win, ts=opened + day,
                                    source="pgcheck"))
        repo.ingest_trade(Trade(chain="solana", tx_hash=f"{w[:9]}-tok",
                                wallet=w, token=TOK, side="buy", qty=50.0,
                                usd=900.0, price_usd=18.0, ts=now - 3600,
                                source="pgcheck"))

    # Funding: a private funder of two (an operator group), an exchange.
    repo.record_funding("solana", {"src": FUNDER, "dst": W1, "sig": "pg1",
                                   "ts": now - 90 * day, "usd": 100})
    repo.record_funding("solana", {"src": FUNDER, "dst": W2, "sig": "pg2",
                                   "ts": now - 90 * day, "usd": 100})
    repo.record_funding("solana", {"src": BINANCE, "dst": W3, "sig": "pg3",
                                   "ts": now - 90 * day, "usd": 100})
    repo.record_flow("solana", {"token": TOK, "sig": "pgflow", "wallet": W1,
                                "direction": "in", "counterparty": W2,
                                "qty": 5.0, "ts": now - day,
                                "kind": "transfer_in", "source": "pgcheck"})

    # An alert, its wallets, an outcome, and the sightings it writes.
    ev = repo.record_watch_event("solana", TOK, W1, "whale",
                                 labels=["whale"], buy_usd=900.0,
                                 tx_hash="pgev", ts=now - 3600)
    alert = repo.record_alert(
        "solana", TOK, "whale", symbol="PGT", watch_event_id=ev,
        trigger_price=18.0, trigger_mcap=500_000.0,
        wallets=[{"wallet": W1, "labels": ["whale"], "buy_usd": 900.0,
                  "worth_usd": 150_000.0, "worth_kind": "exact"}],
        chat_id=-1, message_id=1)
    if alert:
        for h, _sec in (repo.perf_horizons() or ())[:2]:
            repo.record_performance(alert, h, price_usd=20.0,
                                    mcap_usd=550_000.0, trigger_price=18.0,
                                    trigger_mcap=500_000.0)
    registry.observe("solana", W3, source="WATCH_ALERT", token=TOK2,
                     alert_type="dormant", observed_at=now - 30 * day)
    registry.set_status("solana", W1, "INTERESTING", reason="pgcheck",
                        by="pgcheck")
    registry.add_watcher("solana", W1, reason="pgcheck", by="pgcheck")

    # A discovery run (a Telegram /scan), through the real recorder.
    from services import wallet_discovery as wd
    wd.record_scan({
        "token": {"chain": "solana", "mint": TOK2, "symbol": "PG2"},
        "market": {"marketCap": 500_000.0, "liquidityUsd": 40_000.0,
                   "priceUsd": 0.05},
        "stats": {"uniqueOwners": 6, "apiCalls": 2},
        "holders": [{"owner": w, "rank": i + 1, "positionUsd": 25_000.0,
                     "usdTotal": 140_000.0, "usdKnown": True, "txCount": 20,
                     "buys": 8, "sells": 3, "entryMcap": 100_000.0,
                     "entryTs": now - day, "entryHow": "buy", "notable": True}
                    for i, w in enumerate((W1, W2, W3))]},
        source="TELEGRAM", identity={"telegram_id": 1, "chat_id": -1})

    # Tracking a token in a room, and a wallet-bought token watch.
    from services import tracking_service
    tracking_service.enable(-1, "solana", TOK, symbol="PGT", created_by=1)
    watch = universe.open_watch("solana", TOK, reason="TRACKED_WALLET_BUY",
                                symbol="PGT", first_wallet=W1, mc=500_000.0)
    if watch:
        universe.join_watch(watch, "solana", TOK, W1, usd=900.0,
                            mc=500_000.0, ts=now - 3600, tags=["whale"])
    universe.upsert_wallet("solana", W1, source="discovery")
    repo.record_command("scan", telegram_id=1, chat_id=-1)
    repo.record_activity(1, "command", chat_id=-1)

    return {
        "alert_id": alert or dbe.scalar("SELECT MIN(id) AS n FROM alerts",
                                        default=1) or 1,
        "run_id": dbe.scalar("SELECT MIN(id) AS n FROM discovery_runs",
                             default=1) or 1,
        "tracking_id": dbe.scalar("SELECT MIN(id) AS n FROM tracking",
                                  default=1) or 1,
    }


PG_CUBE = "0x33" + "c" * 34 + "8b02"      # a Base token the old writers
PG_AST = "0xa5" + "d" * 36 + "0e"          # filed under Solana / as Base
PG_REG = "0x5e" + "9" * 38                 # placed only by the registry
PG_BUYER = "0x" + "b1" * 20


def chain_repair_fixture(now: int) -> None:
    """What the old writers filed, written by the REAL writers with the old
    chain decisions put back for the duration (`hit.get("chain") or
    "solana"`, no guard below): the duplicates, aggregates and children
    the repair has to move, fold and re-point."""
    from data import record, repo, tracking, universe
    from services import scan_diff, wallet_discovery

    def hit(chain, mint, sig, buyer=PG_BUYER):
        # The shape `watch._note` sends since the $Dacity "ADDED" fix
        # (2026-10-21): the window's clips, each under its own signature,
        # are the trades the recorder stores -- a top-up with no clips
        # stores none, and this fixture silently stopped writing the
        # misfiled 0x trades the repair's MERGE / DEDUPE must meet (and
        # `repo.record_trades` went unexercised on Postgres). tests.py's
        # `_cube_hit` is its sibling.
        h = {"kind": "dca", "mint": mint, "owner": buyer,
             "labels": ["whale"], "buyUsd": 1900.0, "qty": 1.5e6, "sig": sig,
             "symbol": "CUBE", "token": {"mcap": 569000.0, "price": 0.00057},
             "usdKnown": True, "usdTotal": 9275.0, "ts": now, "buyTs": now,
             "buys": 1, "clips": [{"usd": 1900.0, "ts": now, "sig": sig,
                                   "qty": 1.5e6}]}
        if chain:
            h["chain"] = chain
        return h
    record.watch_alert(hit("base", PG_CUBE, "0x" + "1" * 64), chat_id=-1)
    universe.open_watch("base", PG_CUBE, reason=universe.TRACKED_WALLET_BUY)
    tracking.upsert(-1, "base", PG_CUBE, starts_at=now, expires_at=now + 86400)
    run = wallet_discovery.start_run("ethereum", PG_AST, source="TELEGRAM")
    wallet_discovery.finish_run(run, counts={"holders_read": 1})
    saved = (record.hit_chain, repo.filed)
    record.hit_chain = lambda h: h.get("chain") or "solana"
    repo.filed = lambda chain, address, writer="": chain
    try:
        record.watch_alert(hit(None, PG_CUBE, "0x" + "1" * 64), chat_id=-1)
        record.watch_alert(hit(None, PG_CUBE, "0x" + "2" * 64), chat_id=-1)
        record.watch_alert(hit(None, PG_AST, "0x" + "3" * 64,
                               "0x" + "a2" * 20), chat_id=-1)
        record.watch_alert(hit(None, PG_REG, "0x" + "4" * 64,
                               "0x" + "a3" * 20), chat_id=-1)
        wid = universe.open_watch("solana", PG_CUBE,
                                  reason=universe.MANUAL_WATCH)
        universe.note_watch(wid, "opened", "pgcheck")
        sid = tracking.upsert(-1, "solana", PG_CUBE, starts_at=now - 5,
                              expires_at=now + 99)
        tracking.record_check(sid, result="NO_CHANGE", next_check_ts=now,
                              chat_id=-1, chain="solana", token=PG_CUBE)
        scan_diff.capture({"market": {}, "stats": {}}, chat_id=-1,
                          chain="base", token=PG_AST)
        wallet_discovery.record_scan(None, source="TELEGRAM", ok=False,
                                     error="timed out", chain="base",
                                     token=PG_AST)
    finally:
        record.hit_chain, repo.filed = saved


def exercise(now: int) -> dict:
    """Drive every path whose SQL this script exists to check: the fixture
    writers, the derivation passes, and every GET on every admin router."""
    from data import cursors, engine as dbe, repo, retention

    out = {"routes": 0, "route_errors": [], "route_status": {}}
    ids = build_fixture(now)
    repo.reconcile_funding_flags(0, 500)

    # The follow-up sweep over the fixture's alert after a top-up card
    # about the same wallet (the $Dacity "ADDED" fix, 2026-10-21): the
    # clips' one transaction (`repo.record_trades`), the alert payload,
    # `observe`'s reads and `_told`'s -- the sent checkpoints' details,
    # the later alerts JOIN alert_wallets with EXISTS over
    # alert_performance.
    from data import followup, record
    record.watch_alert({
        "kind": "dca", "chain": "solana", "mint": TOK, "owner": W1,
        "labels": ["whale"], "buyUsd": 300.0, "buys": 2, "qty": 20.0,
        "sig": "pgtop1", "ts": now, "symbol": "PGT",
        "token": {"mcap": 500_000.0, "price": 18.0},
        "clips": [{"usd": 150.0, "ts": now + 60, "sig": "pgtop0", "qty": 10.0},
                  {"usd": 150.0, "ts": now + 120, "sig": "pgtop1",
                   "qty": 10.0}]}, chat_id=-1, message_id=2)
    followup.sweep()
    followup.due()
    followup.outcome(ids["alert_id"])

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

    # Operators, the cleanup and discovery effectiveness: every write path
    # of the three tables and the reads over them.
    from services import discovery_effectiveness, operators, wallet_cleanup
    operators.derive(force=True, now=now)
    operators.independent_count("solana", [W1, W2, W3])
    wallet_cleanup.CHUNK_PAUSE_S = 0
    wallet_cleanup.preview(by="pgcheck", wait=True)
    wallet_cleanup.apply(by="pgcheck")
    wallet_cleanup.wallets(cls="linked")
    discovery_effectiveness.report()
    # The boot-time chain repair (`data/chain_repair.py`) over rows the OLD
    # writers filed under the wrong chain: every MOVE, DEDUPE, MERGE, the
    # children, the EVM-guess pass and the wallet pass issue their SQL.
    chain_repair_fixture(now)
    from data import chain_repair
    chain_repair.run(registry={PG_REG: "ethereum"}, force=True)
    chain_repair.health()
    retention.prune_operator_assignments()
    retention.prune_cleanup_runs()
    retention.prune_expired_cache()

    # The optional layer, so its SQL is captured too. It is OFF in
    # production and its READS still have to parse on Postgres.
    from nansen import facts as nfacts, gate as ngate, reconcile as nrec
    from nansen import worker as nworker
    nfacts.call_summary(24)
    nfacts.health()
    nrec.report(limit=5)
    nrec.wallet("solana", W1)
    ngate.spend_today()
    nworker.health()
    asyncio.run(nworker.pass_once())

    # EVERY GET on every admin router, paths filled from the fixture. The
    # common query parameters are appended to every URL: FastAPI ignores
    # the ones a route does not take, and a route that needs one answers
    # with SQL instead of a 422.
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from dashboard import api as dapi
    from dashboard.nansen_api import router as nansen_router
    from dashboard.ops_api import router as ops_router
    from dashboard.product_api import router as product_router

    app = FastAPI()
    routers = (dapi.router, ops_router, nansen_router, product_router)
    for r in routers:
        app.include_router(r)
    client = TestClient(app, raise_server_exceptions=False)
    head = {"Authorization": f"Bearer {os.environ['ADMIN_API_TOKEN']}"}
    op_id = dbe.scalar("SELECT MIN(operator_id) AS n FROM wallet_operators",
                       default="op_none") or "op_none"
    try:
        from services import wallet_perf
        kinds = [k.get("kind") or k.get("key") for k in
                 (wallet_perf.rankings_available() or []) if isinstance(k, dict)]
        kind = next((k for k in kinds if k), "consistency")
    except Exception:                                        # noqa: BLE001
        kind = "consistency"
    fill = {"{alert_id}": str(ids["alert_id"]), "{run_id}": str(ids["run_id"]),
            "{chain}": "solana", "{address}": W1, "{token}": TOK,
            "{mint}": TOK, "{tracking_id}": str(ids["tracking_id"]),
            "{telegram_id}": "1", "{operator_id}": op_id, "{kind}": kind}
    common = (f"chain=solana&address={W1}&token={TOK}&wallet={W1}"
              f"&chat_id=-1&category=WHALE_BUY")
    # `kinds` means a ranking on one route and an event filter on others,
    # so it is given only where it is the ranking's.
    extra = {"/admin/api/intel/rankings/top": f"&kinds={kind}"}
    seen = set()
    for r in routers:
        for route in r.routes:
            if "GET" not in getattr(route, "methods", set()):
                continue
            url = route.path
            for k, v in fill.items():
                url = url.replace(k, v)
            if "{" in url or url in seen:
                continue
            seen.add(url)
            dapi._RESPONSE_CACHE.clear()
            got = client.get(f"{url}?{common}{extra.get(url, '')}",
                             headers=head)
            out["routes"] += 1
            out["route_status"][got.status_code] = \
                out["route_status"].get(got.status_code, 0) + 1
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
    # No provider is asked anything: the keys are cleared and every
    # non-loopback socket is refused for the whole run.
    for key in ("HELIUS_API_KEY", "GMGN_API_KEY", "TELEGRAM_BOT_TOKEN",
                "ZERION_API_KEY", "ALCHEMY_API_KEY", "COINGECKO_API_KEY",
                "ETHERSCAN_API_KEY", "SOLSCAN_API_KEY", "NANSEN_API_KEY"):
        os.environ.pop(key, None)
    os.environ["NANSEN_ENABLED"] = "0"
    _guard_sockets()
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
    print(f"  routes exercised: {got['routes']}  (status codes: "
          f"{dict(sorted(got['route_status'].items()))})")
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
