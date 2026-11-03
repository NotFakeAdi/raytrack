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

import asyncio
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

#: WHO HELD THE ONE LOCK, AND FOR HOW LONG (owner, 2026-10-25: "website
#: loading is very slow"). The loop watchdog saw 69 stalls up to 21.6 s,
#: each an event-loop call waiting in `connect` / `cursor` -- the waiter,
#: never the holder, and nothing named the thread holding the lock. A hold
#: of LOCK_SLOW_S or more is recorded with the holder's own stack (taken
#: while it still holds it), newest first, on /health `state.store_lock`.
LOCK_SLOW_S = 1.0
LOCK_RING = 25
_holds: list = []
LOCK_STATS = {"slow": 0, "max_s": 0.0, "since": int(time.time())}


def _where(skip: int = 2) -> list:
    """The holder's stack, our frames only, innermost last, engine dropped."""
    import traceback
    keep = []
    for f in traceback.extract_stack()[:-skip]:
        fn = f.filename.replace("\\", "/")
        if ("/site-packages/" in fn or "/lib/python" in fn.lower()
                or "/Lib/" in fn or fn.endswith("data/engine.py")):
            continue
        # The last two path parts ("services/x.py"); a frame with no
        # directory ("<string>") is kept whole -- an IndexError here would
        # drop the record the stall needed.
        keep.append(f"{'/'.join(fn.split('/')[-2:])}:{f.lineno} {f.name}")
    return keep[-8:]


def _note_hold(held: float, what: str) -> None:
    if held < LOCK_SLOW_S:
        return
    try:
        LOCK_STATS["slow"] += 1
        LOCK_STATS["max_s"] = max(LOCK_STATS["max_s"], round(held, 2))
        _holds.insert(0, {"at": int(time.time()), "s": round(held, 2),
                          "thread": threading.current_thread().name,
                          "what": what, "where": _where(3)})
        del _holds[LOCK_RING:]
    except Exception:                                        # noqa: BLE001
        pass


def lock_status() -> dict:
    """The slow holds of the store lock, for /health. Reads memory only."""
    return {**LOCK_STATS, "slow_s": LOCK_SLOW_S, "recent": list(_holds[:12]),
            "readers": {**READER_STATS, "size": READERS, "open": _ropen,
                        "cache_kib": READER_CACHE_KIB,
                        "recent_slow": list(_slow_reads[:12])},
            "checkpoints": dict(CHECKPOINT_STATS)}


# ------------------------------------------------------- read connections ---
#
# READS NO LONGER QUEUE BEHIND THE ONE LOCK (owner, 2026-10-28: "Loading is
# slow as fuck. I need it fixed. I said like 5 times"). Every read and write
# in the process shared ONE connection under ONE lock, so a dashboard page
# waited behind every webhook write, every worker pass and the background
# row count: /health on .553/.555 showed holds of 6-10 s back to back and
# /admin timing out at 30 s. The store is in WAL mode, where readers on
# their OWN connections run beside the writer and beside each other. So a
# plain SELECT goes to a small pool of read-only connections (SQLite only);
# writes, and every read that must see this connection's uncommitted work,
# stay on the one connection exactly as before:
#   - a thread already holding `_lock` (a write block) reads on it;
#   - while the connection has an open transaction (a DML that did not
#     commit yet), every read uses it, so nothing reads around its own write;
#   - anything that is not a SELECT (or a WITH with no DML) uses it;
#   - a reader that fails is closed and the statement runs on the one
#     connection (a TEMP table, a schema not there yet): never a new error.
# `STORE_READERS=0` is the old behaviour exactly.
READERS = max(0, int(os.getenv("STORE_READERS", "8") or 0))
#: Each reader's page cache. The writer keeps its 64 MB; 8 x 16 MB is the
#: most this adds to the process (a Railway OOM restarts the bot). 6, not
#: 4: .556's first four minutes had 196 reads wait for a free reader; 8, not
#: 6 (.571): the boot warm-ups and passes hold several for minutes each.
READER_CACHE_KIB = 16384
#: How long a BACKGROUND thread's read (a warm-up, an off-loop pass) waits
#: for a free reader before it takes the one lock instead (the old path,
#: never an error). Fifteen seconds, not two (2026-10-29): a heavy read that
#: gave up took the lock every write waits for -- the loop's included -- 55
#: times in .567's first three minutes. Ten MINUTES, not fifteen seconds
#: (.573): the candle sweep gave up at boot, ran its 302 s GROUP BY on the
#: one connection, and a webhook-loop write waited 264 s behind it -- the
#: whole bot frozen. Background work can wait for a reader; writes cannot
#: wait for background work. The EVENT LOOP never waits here.
READER_WAIT_S = 600.0
#: How long a DASHBOARD REQUEST's read waits (`_REQUEST` is set). Short: a
#: page makes ten or thirty small reads, and at fifteen seconds each the
#: scan queue's 11 took 66 s on .570's boot (owner: "slow").
REQUEST_WAIT_S = 2.0
#: Readers a worker thread may never take: kept for the event loop, whose
#: every wait froze every request (`_take_reader`).
LOOP_RESERVE = 1
#: And readers BACKGROUND work may never take: kept for dashboard requests,
#: so a warm-up or a boot pass holding readers for minutes cannot leave a
#: page's small reads queueing behind it (.570's boot).
REQUEST_RESERVE = 2
READER_STATS = {"reads": 0, "fallbacks": 0, "waits": 0, "errors": 0,
                "slow": 0, "max_s": 0.0, "loop_fallbacks": 0}
#: Reads on a reader taking LOCK_SLOW_S or more, with the reader's stack,
#: newest first (owner, 2026-10-28: a wallet page slow on production while
#: its whole document builds in ~200 ms locally -- a read slow on the disk
#: holds no lock, so nothing else would name it).
_slow_reads: list = []
_rcond = threading.Condition(threading.Lock())   # a LEAF: nothing taken under it
_rpool: list = []
_ropen = 0
_rgen = 0
_DML = re.compile(r"\b(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER)\b", re.I)


def _read_only(sql: str) -> bool:
    head = sql.lstrip()[:6].upper()
    if head == "SELECT":
        return not re.search(r"\bRETURNING\b", sql, re.I)
    return head.startswith("WITH") and not _DML.search(sql)


#: Threads that left uncommitted work on the one connection (a DML run
#: without `write=True`): their reads stay on it until a commit or rollback.
#: Another thread's open write never sends a read back to the lock -- that
#: read takes the last committed state instead of waiting for the writer.
_pending: set = set()


def _use_reader(sql: str) -> bool:
    if READERS <= 0 or _backend != "sqlite" or _conn is None:
        return False
    owned = getattr(_lock, "_is_owned", None)
    if owned is None or owned():
        return False
    if _pending and threading.get_ident() in _pending:
        try:
            if _conn.in_transaction:
                return False
        except Exception:                                    # noqa: BLE001
            return False
    return _read_only(sql)


def _open_reader():
    c = sqlite3.connect(SQLITE_PATH, timeout=15, check_same_thread=False,
                        isolation_level=None)
    c.row_factory = sqlite3.Row
    _portable_functions(c)
    for pragma in ("PRAGMA query_only=ON",
                   f"PRAGMA cache_size=-{READER_CACHE_KIB}",
                   # FILE, not MEMORY: see the writer's pragmas.
                   "PRAGMA temp_store=FILE",
                   "PRAGMA busy_timeout=15000"):
        c.execute(pragma)
    return c


def _on_loop() -> bool:
    """True on a thread running an event loop (the webhook, every worker's
    awaits)."""
    try:
        return asyncio._get_running_loop() is not None
    except Exception:                                        # noqa: BLE001
        return False


def _take_reader():
    """(connection, generation), or (None, None) when none came free in
    time or one would not open -- the caller takes the lock.

    THE EVENT LOOP NEVER WAITS FOR A READER (owner, 2026-10-29: "every
    fucking opening category is slow"). /health on .567: the webhook's
    alert delivery (`tracked_alerts.claim`) and the scan queue's claim sat
    2.5-5.8 s in this wait while Good wallets' page builds held all six,
    and every request froze with them. On the loop a busy pool means the
    one connection at once; a worker thread may hold all but LOOP_RESERVE
    readers and waits up to READER_WAIT_S for one.

    THREE CLASSES (.571): the loop may take every reader and never waits; a
    dashboard request (`_REQUEST` set) all but LOOP_RESERVE, waiting
    REQUEST_WAIT_S; background work all but LOOP_RESERVE + REQUEST_RESERVE,
    waiting READER_WAIT_S -- so minutes-long background reads can never
    take the readers a page's small reads need."""
    global _ropen
    loop = _on_loop()
    request = not loop and _REQUEST.get() is not None
    cap = (READERS if loop else
           max(1, READERS - LOOP_RESERVE) if request else
           max(1, READERS - LOOP_RESERVE - REQUEST_RESERVE))
    with _rcond:
        waited = False
        deadline = time.monotonic() + (0.0 if loop else
                                       REQUEST_WAIT_S if request else READER_WAIT_S)
        while True:
            if _ropen - len(_rpool) < cap:
                if _rpool:
                    return _rpool.pop(), _rgen
                if _ropen < READERS:
                    _ropen += 1
                    gen = _rgen
                    break
            left = deadline - time.monotonic()
            if left <= 0:
                if loop:
                    READER_STATS["loop_fallbacks"] += 1
                return None, None
            if not waited:
                READER_STATS["waits"] += 1
                waited = True
            _rcond.wait(left)
    try:
        return _open_reader(), gen
    except Exception:                                        # noqa: BLE001
        with _rcond:
            if gen == _rgen:
                _ropen -= 1
            _rcond.notify()
        return None, None


def _give_reader(c, gen, broken: bool = False) -> None:
    global _ropen
    with _rcond:
        if not broken and gen == _rgen:
            _rpool.append(c)
            c = None
        elif gen == _rgen:
            _ropen -= 1
        _rcond.notify()
    if c is not None:
        try:
            c.close()
        except Exception:                                    # noqa: BLE001
            pass


def _close_readers() -> None:
    """Every idle reader closed; one still out is closed when it comes back
    (its generation is old). A reset store must not keep the old file open."""
    global _ropen, _rgen
    with _rcond:
        idle = list(_rpool)
        _rpool.clear()
        _ropen = 0
        _rgen += 1
        _rcond.notify_all()
    for c in idle:
        try:
            c.close()
        except Exception:                                    # noqa: BLE001
            pass


def _reader_rows(sql: str, params: tuple):
    """Rows from a reader, or None when the caller must use the one lock."""
    c, gen = _take_reader()
    if c is None:
        READER_STATS["fallbacks"] += 1
        return None
    try:
        cur = c.cursor()
        began = time.perf_counter()
        try:
            cur.execute(sql, params)
            out = _rows(cur)
        finally:
            cur.close()
        took = time.perf_counter() - began
        if took >= LOCK_SLOW_S:
            try:
                READER_STATS["slow"] += 1
                READER_STATS["max_s"] = max(READER_STATS["max_s"], round(took, 2))
                _slow_reads.insert(0, {"at": int(time.time()), "s": round(took, 2),
                                       "thread": threading.current_thread().name,
                                       "where": _where(3)})
                del _slow_reads[LOCK_RING:]
            except Exception:                                # noqa: BLE001
                pass
    except sqlite3.Error:
        READER_STATS["errors"] += 1
        _give_reader(c, gen, broken=True)
        return None
    _give_reader(c, gen)
    READER_STATS["reads"] += 1
    return out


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
#
# BOOL_ is SMALLINT on Postgres, not BOOLEAN. Measured 2026-09-17 against a
# real Postgres 16: with BOOLEAN, eight tables never got created at all
# (`DEFAULT 1` on a boolean column is a type error -- api_usage,
# watch_targets and deployintel_settings among them), and the thirty-odd
# queries written in SQLite's integer spelling (`ok=0`, `SUM(cache_hit)`,
# `active=1`, an INSERT of `1 if ok else 0`) all raise. Production runs
# SQLite, where these columns ARE integers, so an integer column on Postgres
# is the reading that matches the data the bot already has. Python bools are
# bound as 0/1 below for the same reason.
_TYPES = {
    "postgres": {"PK_": "BIGSERIAL PRIMARY KEY", "JSON_": "JSONB",
                 "REAL_": "DOUBLE PRECISION", "INT_": "BIGINT",
                 "BOOL_": "SMALLINT", "TEXT_": "TEXT"},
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


def to_pyformat(sql: str) -> str:
    """SQLite's `?` placeholders as psycopg's `%s`, quote-aware.

    It used to be a bare `?` -> `%s` substitution, safe only while no
    statement held a `?` or a `%` of its own. Two did, and both were found by
    running the dashboard against a real Postgres (2026-09-17):
    `COALESCE(source,'?')` became a second placeholder with no parameter, and
    `LIKE '%fresh%'` was read by psycopg as a malformed one. So: a `?` inside
    a quoted literal is left alone, and every literal `%` -- in or out of
    quotes -- is doubled, which is how psycopg spells a percent sign.
    """
    out = []
    quoted = False
    for ch in sql:
        if ch == "'":
            quoted = not quoted          # '' inside a literal toggles twice
            out.append(ch)
        elif ch == "%":
            out.append("%%")
        elif ch == "?" and not quoted:
            out.append("%s")
        else:
            out.append(ch)
    return "".join(out)


def _q(sql: str) -> str:
    """The statement as the backend in use wants it."""
    return to_pyformat(sql) if is_postgres() else sql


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
    # An open connection is returned WITHOUT the lock: every read asks for
    # it first, and taking the lock just to look at a global queued the
    # read connections behind the writer all over again.
    got = _conn
    if got is not None:
        return got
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
                _bools_as_ints(_conn)
                _backend = "postgres"
            else:
                _conn = sqlite3.connect(SQLITE_PATH, timeout=15,
                                        check_same_thread=False)
                _conn.row_factory = sqlite3.Row
                _portable_functions(_conn)
                # THE PAGE CACHE WAS THE DEFAULT 2 MB, against a file that
                # is now 5.4 GB. Every index seek the dashboard makes was
                # evicting the pages the next one needed, so reads that
                # should be memory were physical I/O -- and because there
                # is ONE connection under ONE lock, that I/O was serialised
                # across the whole process: the bot, the workers and every
                # dashboard panel waited behind it.
                #
                # 64 MB (negative means KiB) rather than the 256 MB that
                # would fit the hot set: this is a hard floor on the
                # process's RSS, there is exactly one connection holding
                # it, and a Railway container that OOMs restarts the bot.
                # Raise it in steps against measured memory, not in one go.
                #
                # `temp_store=FILE`, NOT MEMORY (owner, 2026-11-04: Memory
                # was $26.20 of a $31.67 Railway bill, the RAM graph in
                # spikes of 10-60 GB). In MEMORY a sort or GROUP BY with
                # no index keeps its whole temp B-tree in RAM, with no
                # bound: a pass sorting every trade held tens of GB, on
                # nine connections at once. In FILE a sorter keeps about
                # its cache in RAM and spills the rest to the container's
                # temp dir (SQLITE_TMPDIR / /tmp -- not the billed volume).
                #
                # NO `mmap_size`. A mapped read of a volume-backed file
                # surfaces an I/O error as SIGBUS, which kills the process
                # rather than raising something `@safe` can catch -- and
                # the store failing must never take the bot down with it.
                #
                # `auto_vacuum=INCREMENTAL` IS FIRST FOR A REASON, and on an
                # existing file it does nothing until the next VACUUM --
                # SQLite only accepts a change to it on an empty database or
                # through a full rebuild. It is set here anyway because the
                # alternative is what production is living with: the store
                # has deleted millions of rows (1.95M checkpoints, 2.69M
                # outcomes) and kept every freed page, so roughly 3.5 GB of
                # a 5.4 GB file is empty space being billed by the gigabyte.
                # In DEFAULT (NONE) mode the only way to give those pages
                # back is a full VACUUM, which rewrites the whole file under
                # the one lock this process has. In INCREMENTAL mode
                # `retention.incremental_reclaim` hands them back a few
                # megabytes at a time with no long lock at all, which is the
                # difference between a maintenance window and a background
                # pass. A new deployment gets that from its first boot; this
                # one gets it after `retention.vacuum()` runs once.
                for pragma in ("PRAGMA auto_vacuum=INCREMENTAL",
                               "PRAGMA journal_mode=WAL",
                               "PRAGMA synchronous=NORMAL",
                               "PRAGMA foreign_keys=ON",
                               "PRAGMA cache_size=-65536",
                               "PRAGMA temp_store=FILE",
                               "PRAGMA busy_timeout=15000",
                               *((f"PRAGMA wal_autocheckpoint={WAL_AUTOCHECKPOINT_PAGES}",)
                                 if CHECKPOINT_STATS["owned"] else ())):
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


def _greatest(*args):
    vals = [a for a in args if a is not None]
    return max(vals) if vals else None


def _least(*args):
    vals = [a for a in args if a is not None]
    return min(vals) if vals else None


def _portable_functions(conn) -> None:
    """GREATEST and LEAST on SQLite, with Postgres's meaning.

    SQL here was written with SQLite's two-argument MAX/MIN, which Postgres
    does not have. Writing GREATEST/LEAST instead needs SQLite to know them;
    NULLs are ignored, as Postgres ignores them, so a column that was never
    set does not pin the result to NULL.
    """
    for name, fn in (("GREATEST", _greatest), ("LEAST", _least)):
        try:
            conn.create_function(name, -1, fn, deterministic=True)
        except (TypeError, sqlite3.NotSupportedError):
            conn.create_function(name, -1, fn)


def _bools_as_ints(conn) -> None:
    """Bind Python True/False as 1/0, text and binary alike.

    BOOL_ columns are SMALLINT here (see `_TYPES`), and Postgres has no
    implicit cast from boolean to smallint, so a writer passing `True` --
    `tx_count_exact`, `verified`, `enabled` -- would raise on insert. SQLite
    stores the same values as 1/0, which is what this makes Postgres do.
    """
    import struct
    from psycopg.types.numeric import Int2BinaryDumper, Int2Dumper

    class _BoolText(Int2Dumper):
        def dump(self, obj):
            return b"1" if obj else b"0"

    class _BoolBinary(Int2BinaryDumper):
        def dump(self, obj):
            return struct.pack("!h", 1 if obj else 0)

    conn.adapters.register_dumper(bool, _BoolText)
    conn.adapters.register_dumper(bool, _BoolBinary)


def close() -> None:
    global _conn, _backend
    _close_readers()
    _pending.clear()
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
    global _failed, SQLITE_PATH, DATABASE_URL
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
        held_from = time.perf_counter()
        cur = c.cursor()
        try:
            yield cur
            if write:
                c.commit()
                _pending.clear()        # everyone's open work committed
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            _pending.clear()
            raise
        finally:
            try:
                cur.close()
            except Exception:
                pass
            if not write and _backend == "sqlite":
                try:
                    if c.in_transaction:
                        _pending.add(threading.get_ident())
                except Exception:                            # noqa: BLE001
                    pass
            _note_hold(time.perf_counter() - held_from,
                       "write" if write else "read")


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


# Per request, for the dashboard's latency table: how many queries one
# route made and how long they took. A contextvar holding a mutable pair, so
# FastAPI's threadpool (which copies the context) adds to the same counter.
import contextvars as _cv
_REQUEST: _cv.ContextVar = _cv.ContextVar("rt_request_queries", default=None)


def begin_request():
    return _REQUEST.set([0, 0.0])


def end_request(token) -> tuple[int, float]:
    got = _REQUEST.get() or [0, 0.0]
    try:
        _REQUEST.reset(token)
    except Exception:                                        # noqa: BLE001
        pass
    return int(got[0]), round(float(got[1]), 1)


def _count(sql: str, started: float, *, write: bool) -> None:
    ms = (time.perf_counter() - started) * 1000.0
    req = _REQUEST.get()
    if req is not None:
        req[0] += 1
        req[1] += ms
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
    """Rows as plain dicts, on both backends. [] when the store is down.
    A plain read goes to a read connection when it can (`_use_reader`)."""
    if connect() is not None and _use_reader(sql):
        t0 = time.perf_counter()
        out = _reader_rows(sql, params)
        if out is not None:
            _count(sql, t0, write=False)
            return out
    with cursor() as cur:
        if cur is None:
            return []
        t0 = time.perf_counter()
        cur.execute(_q(sql), params)
        out = _rows(cur)
        _count(sql, t0, write=False)
        return out


def answered(sql: str, params: tuple = ()) -> list[dict] | None:
    """`query`, but None when the store is DOWN rather than [] -- for a
    reader whose caller prints a finding from an empty answer. `query`'s []
    made a store that dropped between a caller's `ready()` and its read
    look like "no row", and a card said "no record in RayTrack yet" off a
    failed read (the review, 2026-10-21). Asks `connect()` (the open
    connection, cached) and then reads THROUGH `query`, so the alert path's
    query counters still see this read."""
    if connect() is None:
        return None
    return query(sql, params)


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
        # An `ON CONFLICT DO NOTHING` that inserted nothing: `lastrowid` is
        # then the CONNECTION's last insert -- some unrelated row -- and the
        # second room's alerts.watch_event_id pointed at it on production
        # (SQLite), silently mis-grouping every reader that groups alerts by
        # event. None, as Postgres's RETURNING already says (the review,
        # 2026-10-21). Finding the existing row's id is the caller's.
        if cur.rowcount == 0:
            return None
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
    out["disk"] = disk()
    return out


#: `disk()` is the single most expensive thing the dashboard does, and
#: it is not the database. Measured on the Command Centre: 54ms per
#: request, of which 0.9ms was SQL and 53ms was this -- a `disk_usage`
#: syscall plus a `listdir` and a `getsize` per file on the volume. The
#: Command Centre polls on a clock and /health calls it too, so a page
#: nobody was touching paid for it every tick.
#:
#: A FREE-SPACE READING DOES NOT NEED TO BE INSTANT. The number exists
#: to catch a volume filling up, which happens over minutes and hours --
#: the incident behind this function took a day to develop. Thirty
#: seconds of cache keeps every bit of that and takes the syscall off
#: the hot path. `force=True` is for a caller that just wrote a lot and
#: wants the real figure.
#: 60 s, not 30 (the perf audit): the status bar polls /health every 20 s,
#: so a 30 s cache listed the volume's directory on every other poll.
_DISK_TTL = 60.0
_disk_cache: dict = {"at": 0.0, "value": None}

#: A -wal above BOTH of these is runaway: 512 MB is far beyond what a busy
#: hour writes, and a quarter of the database is where the journal stops
#: being a buffer and becomes a storage problem of its own.
WAL_RUNAWAY_MB = 512.0
WAL_RUNAWAY_SHARE = 0.25

#: What a database file on the volume looks like, by NAME. Nothing is
#: opened to check. A bare `.bak` is NOT one: production's volume holds
#: `access.bak`, a JSON backup; `raytrack-data.db.bak` is caught by the
#: `.db.` in its name instead.
_DB_FILE_ENDINGS = (".db", ".sqlite", ".sqlite3", ".db3", "-journal", "-wal",
                    "-shm")


def wal_verdict(db_mb, wal_mb) -> dict:
    """Is this write-ahead log runaway? Pure, so the rule is testable.

    None when the database itself could not be sized: an unread size is not
    a healthy one. No -wal file at all (`wal_mb` None with the db sized) is a
    journal of nothing, which is False, not unknown.
    """
    if db_mb is None:
        return {"wal_runaway": None}
    limit = max(WAL_RUNAWAY_MB, WAL_RUNAWAY_SHARE * float(db_mb))
    return {"wal_limit_mb": round(limit, 1),
            "wal_runaway": float(wal_mb or 0.0) > limit}


def _is_stale_db_file(name: str) -> bool:
    """A database-shaped file that is neither the live store (skipped by the
    caller) nor the legacy one.

    The legacy file (`db.py`: events, alerts, notifications) is STILL
    WRITTEN, and listing it as stale would point the owner at the one other
    database a running bot needs.
    """
    low = name.lower()
    shaped = (low.endswith(_DB_FILE_ENDINGS) or ".db." in low
              or ".sqlite." in low)
    if not shaped:
        return False
    legacy = os.path.basename(str(getattr(config, "DB_PATH", "") or ""))
    if legacy and name in (legacy, legacy + "-wal", legacy + "-shm",
                           legacy + "-journal"):
        return False
    return True


def disk(force: bool = False) -> dict:
    """How much room the store has left, and what is using it.

    THIS IS HERE BECAUSE ITS ABSENCE COST A DAY. Railway's 5GB volume filled
    up; SQLite cannot write to a full disk, so every write raised, `repo.safe`
    caught each one and returned its default, and the failure surfaced to the
    owner as "Tracking could not be saved." -- a sentence about tracking, in
    a card about tracking, with nothing wrong with tracking. /health is the
    only window into the running bot and it could not see the disk, so the
    one number that explained everything was the one number nobody had.

    Sizes and a percentage. No paths beyond a basename, nothing a key could
    hide in.

    The `-wal` file is listed separately and deliberately. In WAL mode a
    checkpoint can only recycle the log while no reader is mid-transaction,
    so a busy worker can hold one open and the log grows without bound -- a
    volume filled by the journal rather than the data reads as "the database
    is huge" and is fixed completely differently.
    """
    now = time.time()
    if (not force and _disk_cache["value"] is not None
            and now - _disk_cache["at"] < _DISK_TTL):
        # The age travels with it. A cached reading presented as a live
        # one is the same mistake this module warns about everywhere
        # else, and the operator reading FULL deserves to know whether
        # it was measured now or twenty-nine seconds ago.
        return {**_disk_cache["value"],
                "measured_age_s": round(now - _disk_cache["at"], 1)}

    out: dict = {}
    try:
        import shutil
        d = os.path.dirname(SQLITE_PATH) or "."
        total, used, free = shutil.disk_usage(d)
        out["free_mb"] = round(free / 1048576, 1)
        out["total_mb"] = round(total / 1048576, 1)
        out["used_pct"] = round(100.0 * used / total, 1) if total else None
        # The threshold is not cosmetic: SQLite needs room for the journal to
        # commit ANY transaction, a DELETE that frees space included, so a
        # store this full cannot always tidy itself up.
        out["state"] = ("FULL" if free < 64 * 1048576 else
                        "LOW" if free < 512 * 1048576 else "ok")
    except Exception:
        out["state"] = "unknown"
    for suffix in ("", "-wal", "-shm"):
        try:
            n = os.path.getsize(SQLITE_PATH + suffix)
            out[(os.path.basename(SQLITE_PATH) if not suffix
                 else suffix.lstrip("-")) + "_mb"] = round(n / 1048576, 1)
        except OSError:
            pass
    # EVERYTHING ELSE ON THE VOLUME. The database files came to 4,294MB of a
    # 4,469MB volume with nothing free, which leaves ~175MB in files nobody
    # had listed -- and on a store that cannot commit a transaction for want
    # of journal room, the only way out is a file that can be deleted without
    # asking SQLite for anything. Names and sizes; no contents, and the
    # runtime JSON here holds no keys.
    try:
        d = os.path.dirname(SQLITE_PATH) or "."
        base = os.path.basename(SQLITE_PATH)
        live = {base, base + "-wal", base + "-shm"}
        others, stale = [], []
        for name in os.listdir(d):
            # EXACTLY the three live names, not a prefix. A prefix also
            # hid `raytrack-data.db.bak` -- a whole second copy of the
            # store, and the first file anyone would delete.
            if name in live:
                continue                      # the db, -wal and -shm, above
            try:
                mb = os.path.getsize(os.path.join(d, name)) / 1048576
            except OSError:
                continue
            others.append((round(mb, 2), name))
            if _is_stale_db_file(name):
                stale.append((round(mb, 2), name))
        others.sort(reverse=True)
        if others:
            out["other_files"] = {n: mb for mb, n in others[:12]}
            out["other_total_mb"] = round(sum(mb for mb, _ in others), 1)
        # A DATABASE FILE NOTHING OPENS. A copy, a backup, a retired
        # subsystem's own store: each is pure cost on a volume billed by
        # the gigabyte, and the only thing that can free space when the
        # store is too full to commit a DELETE. Named and sized, never
        # deleted here -- deleting a file is the owner's call.
        stale.sort(reverse=True)
        out["stale_db_files"] = {n: mb for mb, n in stale[:12]}
        out["stale_db_mb"] = round(sum(mb for mb, _ in stale), 1)
    except Exception:
        pass
    # A RUNAWAY JOURNAL. The -wal only shrinks at a TRUNCATE checkpoint,
    # which cannot recycle the log while a reader holds a transaction, so
    # a busy worker grows it without bound -- and a volume filled by the
    # journal looks like data growth from outside.
    out.update(wal_verdict(out.get(os.path.basename(SQLITE_PATH) + "_mb"),
                           out.get("wal_mb")))
    # HOW MUCH OF THE FILE IS EMPTY, which is a different question from how
    # big the file is and was the one nobody could answer. A deleted row
    # does not shrink a SQLite database: the page goes on the freelist and
    # is reused by the next INSERT, so a store that has pruned millions of
    # rows stays exactly as large as its high-water mark for ever. Measured
    # on production: ~1.4 GB of live data in the five biggest tables against
    # a 5.4 GB file. Without this figure the bill looks like data growth and
    # gets answered with a bigger plan, which is the one fix that does not
    # work -- the owner had already bought Pro and the file was unchanged.
    #
    # O(1) header reads, inside the same 30s cache as everything else here
    # -- and ONE round trip, through the pragma table functions: the
    # Database page now reads this too, and four PRAGMA statements were four
    # of its round trips (`test_the_database_page_counts_every_table_
    # without_a_round_trip_each`).
    try:
        if _backend == "sqlite":
            p = one("SELECT (SELECT page_size FROM pragma_page_size()) AS ps, "
                    "(SELECT freelist_count FROM pragma_freelist_count()) "
                    "AS fl, (SELECT page_count FROM pragma_page_count()) "
                    "AS pc, (SELECT auto_vacuum FROM pragma_auto_vacuum()) "
                    "AS av") or {}
            size = int(p.get("ps") or 0)
            free = int(p.get("fl") or 0)
            total = int(p.get("pc") or 0)
            out["free_pages_mb"] = round(free * size / 1048576, 1)
            out["auto_vacuum"] = {0: "NONE", 1: "FULL", 2: "INCREMENTAL"}.get(
                int(p.get("av") or 0), "?")
            # The share, because the absolute number means nothing without
            # it: 200 MB free in a 5 GB file is healthy slack, and the same
            # 200 MB in a 300 MB file is a store that should be vacuumed.
            out["free_pages_pct"] = (round(100.0 * free / total, 1)
                                     if total else None)
    except Exception:                                        # noqa: BLE001
        pass
    _disk_cache["at"] = now
    _disk_cache["value"] = out
    return {**out, "measured_age_s": 0.0}


#: How long the TRUNCATE step may wait for readers while it holds the lock.
TRUNCATE_BUSY_MS = 250
#: The app's checkpoint loop (`app._checkpoint_loop`) folds the log this
#: often, off the lock; while it runs, a commit checkpoints inline only past
#: WAL_AUTOCHECKPOINT_PAGES (a safety net), not SQLite's default 1000 -- a
#: commit that crosses it copies (and syncs) the log INSIDE the write lock,
#: the 1-9 s writes .557 measured for a 200-row DELETE or one trade.
CHECKPOINT_EVERY_S = 10.0
WAL_AUTOCHECKPOINT_PAGES = 20000
CHECKPOINT_STATS = {"runs": 0, "errors": 0, "last_ms": None, "max_ms": 0.0,
                    "busy": None, "owned": False}


def passive_checkpoint() -> dict | None:
    """Copy the write-ahead log into the database on a connection of its
    own, under no lock: readers and the writer carry on (SQLite's PASSIVE
    mode never waits on them). None when there is nothing to do it on."""
    if _backend != "sqlite" or _conn is None:
        return None
    c = None
    try:
        t0 = time.perf_counter()
        c = sqlite3.connect(SQLITE_PATH, timeout=5, isolation_level=None)
        row = c.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone() or (None, None, None)
        ms = round((time.perf_counter() - t0) * 1000.0, 1)
        CHECKPOINT_STATS.update(runs=CHECKPOINT_STATS["runs"] + 1, last_ms=ms,
                                max_ms=max(CHECKPOINT_STATS["max_ms"], ms),
                                busy=row[0])
        return {"busy": row[0], "log": row[1], "copied": row[2], "ms": ms}
    except Exception:                                        # noqa: BLE001
        CHECKPOINT_STATS["errors"] += 1
        return None
    finally:
        if c is not None:
            try:
                c.close()
            except Exception:                                # noqa: BLE001
                pass


def take_over_checkpoints() -> bool:
    """The app's checkpoint loop is running: commits stop checkpointing at
    SQLite's default 1000 pages and only past the safety net. Applied again
    on a reconnect (`connect`)."""
    CHECKPOINT_STATS["owned"] = True
    c = connect()
    if c is None or _backend != "sqlite":
        return False
    with _lock:
        c.execute(f"PRAGMA wal_autocheckpoint={WAL_AUTOCHECKPOINT_PAGES}")
    return True


def checkpoint() -> dict:
    """Fold the write-ahead log back into the database and truncate it.

    SQLite checkpoints on its own, but only opportunistically: the log is
    recycled when no reader is inside a transaction, and this process runs a
    worker that reads continuously. A log that never gets truncated is a file
    that only grows, on a volume shared with the database it belongs to.

    TRUNCATE rather than PASSIVE because PASSIVE is what has already been
    happening. The point is to return the bytes to the filesystem.

    Best-effort by construction: it runs at boot, where a failure must not
    stop the process coming up, and it reports what it did so /health can
    show that it ran at all.
    """
    if backend() != "sqlite":
        return {"skipped": backend()}
    before = 0
    try:
        before = os.path.getsize(SQLITE_PATH + "-wal")
    except OSError:
        pass
    try:
        c = connect()
        if c is None:
            return {"error": "store unavailable"}
        # The log is FOLDED first on a connection of its own, with no lock:
        # a PASSIVE checkpoint runs beside readers and the writer. Then the
        # TRUNCATE under the lock has nothing left to copy and waits at most
        # TRUNCATE_BUSY_MS for readers -- it held the write lock exactly the
        # 15 s busy timeout twice on .557 (/health store_lock, 2026-10-28),
        # waiting for the read connections. A reader still busy means the
        # file is not shrunk this time (`busy` 1), never a long hold.
        passive_checkpoint()
        # Under the lock: retention runs in a thread (boot's reclaim and
        # the worker's hourly pass, `offloop`), and the one shared
        # connection must not take this pragma between another thread's
        # statements. `_lock` is a leaf: nothing is acquired under it.
        with _lock:
            held_from = time.perf_counter()
            c.execute(f"PRAGMA busy_timeout={TRUNCATE_BUSY_MS}")
            try:
                row = c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            finally:
                c.execute("PRAGMA busy_timeout=15000")
            _note_hold(time.perf_counter() - held_from, "wal_checkpoint")
        after = 0
        try:
            after = os.path.getsize(SQLITE_PATH + "-wal")
        except OSError:
            pass
        return {"busy": (row or [1])[0], "freed_mb": round(
            (before - after) / 1048576, 1), "wal_mb": round(after / 1048576, 1)}
    except Exception as e:
        return {"error": type(e).__name__}
