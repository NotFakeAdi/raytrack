"""One database layer over two backends: PostgreSQL, or SQLite for local work.

Why two, rather than picking one and moving on:

PostgreSQL is the durable source of truth in production. SQLite is what the
test suite and a laptop get, because `python tests.py` has to run anywhere with
no server, no container and no credentials -- that is the rule the whole test
file is built on and it is not worth giving up for this.

So the SQL is written once, in the subset both speak, and the handful of places
they genuinely differ are translated here rather than at four hundred call
sites. The differences are small and known:

    placeholder     ?            ->  %s
    autoincrement   INTEGER PK   ->  BIGSERIAL
    json            TEXT         ->  JSONB
    float           REAL         ->  DOUBLE PRECISION
    upsert          ON CONFLICT  ->  ON CONFLICT      (both, since SQLite 3.24)

Everything else -- timestamps as integer epochs, no stored procedures, no
triggers, no dialect functions -- is deliberately the boring intersection.

THIS IS A SEPARATE DATABASE FROM db.py, and that is the most important line in
this file. The legacy store owns `events`, `alerts`, `seen`, `first_seen` and
`followups`, and the new schema needs a table called `alerts` that means
something else entirely. Sharing one SQLite file would have the new DDL collide
with live production data on the first boot. Nothing here opens db.py's file,
nothing here writes to its tables, and migrate.py COPIES out of it rather than
changing it. The old bot keeps working if every line below is deleted.
"""
from __future__ import annotations
from audit.redact import redact

import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager

import config

# Postgres when a URL is configured, SQLite otherwise. One environment variable
# is the whole switch, so a deploy with no Postgres provisioned yet keeps
# running on a file instead of failing to boot -- which matters because this
# ships to a bot that is already live.
DATABASE_URL = (os.getenv("DATABASE_URL") or "").strip()

# Railway and Heroku both hand out postgres:// and psycopg only accepts
# postgresql://. One character, and it is the difference between a working
# deploy and a driver that will not parse its own connection string.
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + DATABASE_URL[len("postgres://"):]

SQLITE_PATH = os.getenv("DATA_DB_PATH", str(config.DATA_DIR / "raytrack-data.db"))

_lock = threading.RLock()
_conn = None
_backend = None
_failed = False       # a broken store must not keep retrying inside an alert


def backend() -> str:
    """"postgres" or "sqlite". Read after connect(); it is what the dialect
    translation keys off, and /health reports it."""
    return _backend or ("postgres" if DATABASE_URL else "sqlite")


def is_postgres() -> bool:
    return backend() == "postgres"


# --------------------------------------------------------------- dialect ---

# Written once in SQLite's spelling, translated on the way to Postgres. The
# tokens are uppercase and distinctive so a substitution cannot hit a column
# name: there is no column called PK_ or JSON_.
_TYPES = {
    "postgres": {"PK_": "BIGSERIAL PRIMARY KEY", "JSON_": "JSONB",
                 "REAL_": "DOUBLE PRECISION", "INT_": "BIGINT",
                 "BOOL_": "BOOLEAN", "TEXT_": "TEXT"},
    "sqlite": {"PK_": "INTEGER PRIMARY KEY AUTOINCREMENT", "JSON_": "TEXT",
               "REAL_": "REAL", "INT_": "INTEGER",
               "BOOL_": "INTEGER", "TEXT_": "TEXT"},
}


def ddl(sql: str, for_backend: str | None = None) -> str:
    """Render one CREATE statement for the backend in use."""
    types = _TYPES[for_backend or backend()]
    for token, real in types.items():
        sql = sql.replace(token, real)
    return sql


_PLACEHOLDER = re.compile(r"\?")


def _q(sql: str) -> str:
    """`?` -> `%s` for psycopg.

    Only safe because every statement in this package writes its parameters as
    placeholders and never inlines a literal string containing a question mark.
    That is a rule about how the SQL here is written, so it is asserted in the
    test suite rather than left as an assumption.
    """
    return _PLACEHOLDER.sub("%s", sql) if is_postgres() else sql


def encode(value) -> str | None:
    """A dict or list on its way into a JSON_ column.

    Text on both backends: psycopg adapts a Python dict to JSONB by itself, but
    only if it is passed as a dict, and the same call has to work against
    SQLite where it must be a string. One shape for both, and JSONB accepts a
    JSON string perfectly well.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), default=str)


def decode(value):
    """The other direction. Postgres hands back a parsed object, SQLite a
    string, and callers should not have to care which."""
    if value is None or isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------ connection ---

def connect():
    """Open the shared connection, or return the one already open.

    One connection under one lock, exactly as db.py does it and for the reason
    measured there: a fresh connection per call costs 1.87ms against 0.03ms
    reused, and every webhook event writes at least once.
    """
    global _conn, _backend, _failed
    with _lock:
        if _conn is not None:
            return _conn
        if _failed:
            return None
        try:
            if DATABASE_URL:
                import psycopg
                from psycopg.rows import dict_row
                _conn = psycopg.connect(DATABASE_URL, autocommit=False,
                                        row_factory=dict_row,
                                        connect_timeout=10)
                _backend = "postgres"
            else:
                _conn = sqlite3.connect(SQLITE_PATH, timeout=15,
                                        check_same_thread=False)
                _conn.row_factory = sqlite3.Row
                for pragma in ("PRAGMA journal_mode=WAL",
                               "PRAGMA synchronous=NORMAL",
                               "PRAGMA foreign_keys=ON"):
                    try:
                        _conn.execute(pragma)
                    except sqlite3.Error as e:
                        print("[data]", pragma, "failed:", e)
                _backend = "sqlite"
        except Exception as e:
            # A store that will not open must not take the bot down with it.
            # Every writer in this package is best-effort by design; the bot
            # alerted for months with no durable store at all and must keep
            # doing so if Postgres is unreachable.
            _failed = True
            print("[data] could not open the store:", type(e).__name__, redact(e)[:160])
            return None
        return _conn


def close() -> None:
    global _conn, _backend
    with _lock:
        if _conn is not None:
            try:
                _conn.commit()
                _conn.close()
            except Exception:
                pass
            _conn = None
            _backend = None


def reset_for_tests(path: str | None = None) -> None:
    """Point the store at a fresh file. Tests only.

    Exists so the suite can build a real database, exercise real migrations
    against it and throw it away, rather than asserting on SQL strings and
    hoping. A test that never opens a connection cannot catch a typo in DDL.
    """
    global _conn, _backend, _failed, SQLITE_PATH, DATABASE_URL
    close()
    DATABASE_URL = ""
    _failed = False
    if path:
        SQLITE_PATH = path


@contextmanager
def cursor(write: bool = False):
    """A cursor, committed on success and rolled back on failure.

    Yields None when the store is unavailable, and every caller checks. That is
    deliberately not an exception: persistence is a side effect of alerting,
    never a precondition for it, and a raise here would surface as a missing
    alert.
    """
    c = connect()
    if c is None:
        yield None
        return
    with _lock:
        cur = c.cursor()
        try:
            yield cur
            if write:
                c.commit()
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            raise
        finally:
            try:
                cur.close()
            except Exception:
                pass


def _rows(cur) -> list[dict]:
    got = cur.fetchall()
    if not got:
        return []
    if isinstance(got[0], dict):
        return [dict(r) for r in got]
    return [dict(r) for r in got]          # sqlite3.Row supports dict()


# Part 58: how much the store is asked, and how slowly. Process-wide
# counters, no table: what the Health page needs is "is the database the slow
# part right now", and a write per query to answer that would be the problem.
QUERY_STATS: dict = {"reads": 0, "writes": 0, "ms": 0.0, "slow": 0,
                     "since": time.time(), "slowest_ms": 0.0,
                     "slowest_sql": None}
SLOW_QUERY_MS = 250.0


def _count(sql: str, started: float, *, write: bool) -> None:
    ms = (time.perf_counter() - started) * 1000.0
    QUERY_STATS["writes" if write else "reads"] += 1
    QUERY_STATS["ms"] += ms
    if ms >= SLOW_QUERY_MS:
        QUERY_STATS["slow"] += 1
    if ms > QUERY_STATS["slowest_ms"]:
        # The statement's shape only -- never its parameters, which can be
        # addresses, chat ids or anything a caller bound.
        QUERY_STATS["slowest_ms"] = round(ms, 1)
        QUERY_STATS["slowest_sql"] = " ".join(str(sql).split())[:160]


def query_stats() -> dict:
    s = dict(QUERY_STATS)
    n = s["reads"] + s["writes"]
    s["avg_ms"] = round(s["ms"] / n, 2) if n else None
    s["ms"] = round(s["ms"], 1)
    s["per_min"] = round(n / max(1.0, (time.time() - s["since"]) / 60.0), 1)
    return s


def execute(sql: str, params: tuple = (), *, write: bool = False) -> bool:
    """Run one statement. True when it ran, False when the store is down."""
    with cursor(write=write) as cur:
        if cur is None:
            return False
        t0 = time.perf_counter()
        cur.execute(_q(sql), params)
        _count(sql, t0, write=write)
        return True


def affected(sql: str, params: tuple = ()) -> int:
    """Run a write and report how many rows it actually changed.

    Distinct from execute(), which answers "did the statement run". The two
    differ on exactly the statement that matters most here: an
    `ON CONFLICT DO NOTHING` insert of a row that already exists RUNS fine and
    changes nothing, and a caller that treats "ran" as "inserted" will fold the
    same trade into a position twice.

    Helius redelivers webhooks it is not answered about quickly enough, so that
    is not a hypothetical -- it is the normal case for any transaction judged
    slowly, and it would show up as a wallet appearing to buy twice.
    """
    with cursor(write=True) as cur:
        if cur is None:
            return 0
        cur.execute(_q(sql), params)
        n = cur.rowcount
        # sqlite3 reports -1 for statements it cannot count. Treated as one
        # row rather than zero: over-counting a write is a wrong number, while
        # under-counting it to zero would make a caller drop a real trade.
        return n if n is not None and n >= 0 else 1


def query(sql: str, params: tuple = ()) -> list[dict]:
    """Rows as plain dicts, on both backends. [] when the store is down."""
    with cursor() as cur:
        if cur is None:
            return []
        t0 = time.perf_counter()
        cur.execute(_q(sql), params)
        out = _rows(cur)
        _count(sql, t0, write=False)
        return out


def one(sql: str, params: tuple = ()) -> dict | None:
    got = query(sql, params)
    return got[0] if got else None


def scalar(sql: str, params: tuple = (), default=None):
    row = one(sql, params)
    if not row:
        return default
    return next(iter(row.values()), default)


def executemany(sql: str, rows: list[tuple], *, write: bool = True) -> bool:
    if not rows:
        return True
    with cursor(write=write) as cur:
        if cur is None:
            return False
        cur.executemany(_q(sql), rows)
        return True


def returning_id(sql: str, params: tuple = ()) -> int | None:
    """INSERT ... and hand back the new row's id.

    The one place the two backends cannot be papered over with a token swap:
    Postgres appends RETURNING id, SQLite reads cursor.lastrowid. Callers write
    the INSERT and this adds whichever is needed.
    """
    with cursor(write=True) as cur:
        if cur is None:
            return None
        if is_postgres():
            cur.execute(_q(sql.rstrip().rstrip(";") + " RETURNING id"), params)
            row = cur.fetchone()
            if not row:
                return None
            return int(next(iter(dict(row).values())))
        cur.execute(sql, params)
        return int(cur.lastrowid or 0) or None


def now() -> int:
    """Epoch seconds, as an int, everywhere.

    Integers rather than timestamp columns on purpose. Every existing table in
    this codebase stores epochs, every card does its own formatting, and the
    two backends disagree about timezone handling in exactly the ways that
    produce an off-by-an-hour nobody notices for a week.
    """
    return int(time.time())


def health() -> dict:
    """What /health says about the store. Booleans and counts, never values."""
    c = connect()
    if c is None:
        return {"backend": backend(), "connected": False,
                "reason": "unavailable" if _failed else "not opened"}
    out = {"backend": backend(), "connected": True}
    try:
        from . import schema
        out["schema_version"] = schema.current_version()
        out["tables"] = len(schema.TABLES)
    except Exception:
        # The connection opened but schema_meta is not there, which means
        # migrations have not run yet. Said plainly: an exception class name in
        # a health payload tells a reader nothing they can act on, and this is
        # the one state where the fix is obvious.
        out["schema"] = "not migrated"
    return out
