"""The one door into the data layer.

Everything outside this package imports `data.store` and nothing else. That is
not tidiness: it is what lets Phase 3 move a table, change a backend or put a
service layer in front without touching a single call site in app.py,
commands.py or audit/.

Every function here is best-effort. `ready()` is the only one that says whether
the store is actually there, and the answer is allowed to be no.
"""
from __future__ import annotations
from audit.redact import redact

import time

from . import cache, engine, migrate, repo, usage        # noqa: F401  (re-exported)
from .models import (Contract, ContractInteraction, FundingEvent,  # noqa: F401
                     Swap, Token, Trade, Transaction, Transfer, Wallet,
                     key, norm_address)

_setup_done = False
_setup_result: dict = {}


def setup(verbose: bool = False, import_legacy: bool = False) -> dict:
    """Open the store, apply migrations, mirror the chain table.

    Idempotent and safe on every boot. Never raises: a store that will not come
    up is reported and the bot carries on without it, exactly as it did before
    this package existed.
    """
    global _setup_done, _setup_result
    if _setup_done:
        return _setup_result
    try:
        _setup_result = migrate.setup(verbose=verbose)
        if import_legacy:
            _setup_result["legacy"] = migrate.import_legacy()
    except Exception as e:
        _setup_result = {"errors": [f"{type(e).__name__}: {redact(e)[:160]}"],
                         "backend": engine.backend()}
        print("[data] setup failed:", type(e).__name__, redact(e)[:160])
    # The nickname map is read on the alert path, which must add no query:
    # load it once here, at boot, so no card ever pays for the first read.
    try:
        from data import nicknames
        nicknames.all_names()
    except Exception:                                        # noqa: BLE001
        pass
    _setup_done = True
    return _setup_result


def ready() -> bool:
    """Is there a store to write to? Callers use this to skip work, never to
    decide whether to alert."""
    return engine.connect() is not None


def health() -> dict:
    """What /health reports. Small, and safe to compute on every hit."""
    out = engine.health()
    if out.get("connected"):
        out["cache"] = cache.stats()
        out["intel"] = _intel_cached()
        # READ ONLY. Both of these are filled in by a background pass; the
        # health route is synchronous, and a COUNT over every table of a
        # four-gigabyte store would block the event loop for as long as it
        # took. Measuring the disk is what this whole section is for -- doing
        # it in a way that stalls the bot would be its own outage.
        if _BIG["rows"]:
            out["biggest"] = _BIG["rows"]
        if _BIG.get("bytes"):
            # ESTIMATED, and named so. The true figure needs `dbstat`,
            # which is not in this build. Ranking is what it is for.
            out["biggest_mb_est"] = _BIG["bytes"]
        if _BIG.get("index_bytes"):
            # Reported separately because the fix is different: a fat
            # table wants a retention policy, a fat index wants dropping.
            out["index_mb_est"] = _BIG["index_bytes"]
        if _BIG.get("orphans"):
            # A table on the volume that the schema no longer names. The
            # agent_* four sat there full of rows after their subsystem
            # was deleted, invisible to every count.
            out["unlisted_tables"] = _BIG["orphans"]
        dups = {t: d for t, d in (_BIG.get("duplicates") or {}).items()
                if d and d.get("groups")}
        if dups:
            # A unique key that held a NULL and so never deduplicated.
            out["duplicate_keys"] = dups
        if _BIG.get("ts"):
            out["measured_at"] = int(_BIG["ts"])
        if _RECLAIM:
            out["reclaim"] = _RECLAIM
        if _setup_result.get("errors"):
            out["setup_errors"] = _setup_result["errors"][:3]
    return out


# The largest tables by row count, and what the last reclaim managed.
#
# `/health` could not see the disk, so a full volume presented as a tracking
# bug for a day. Knowing it is full is only half an answer: the next question
# is always WHICH table, and without `dbstat` -- not compiled into this
# build -- row counts are the closest thing available.
_BIG: dict = {"ts": 0.0, "rows": {}, "bytes": {}}
_RECLAIM: dict = {}


def note_reclaim(what: dict) -> None:
    """Remember what the boot reclaim did, so /health can show it ran."""
    _RECLAIM.update(what)


#: Rows per statement when a big table is counted (`count_rows`). 100,000
#: held the lock 1-4 s a step on production (.553 /health store_lock, every
#: slow hold "intel-counts"), back to back, while the webhook's writes
#: waited 2.5-7.5 s each and /health took over two minutes to answer.
COUNT_STEP_ROWS = 20_000
#: After each step the counter waits AT LEAST as long as the step held the
#: lock (`threading.Lock` is not fair: a 20 ms breath after a 3 s hold let
#: the counter take the lock straight back), so it never holds more than
#: about half of it. Bounded so a cold step cannot stall the count.
COUNT_PAUSE_MIN_S = 0.02
COUNT_PAUSE_MAX_S = 2.0


def count_rows(table: str) -> int | None:
    """COUNT(*) of `table`, a range of ids per statement when it has an
    integer `id` key (else, on SQLite, of rowids), with a breath outside the
    lock between ranges as long as the range held it.

    One COUNT over 1.86M trades held the store's one lock 25 s on a cold
    page cache (/health store_lock, 2026-10-27); a thread does not shorten a
    statement, and every page and webhook waited behind it. None when it
    could not be read -- unknown, never zero."""
    from . import schema
    import re
    ddl = schema.TABLES.get(table) or ""
    if not table.replace("_", "").isalnum():
        return None
    if re.search(r"^\s*id\s+PK_", ddl, re.M):
        col = "id"
    elif not engine.is_postgres() and "WITHOUT ROWID" not in ddl.upper():
        # A table with no `id` was ONE whole COUNT: wallet_relationships
        # (389K rows) held the lock 6.7 s right after .555 booted. On SQLite
        # every ordinary table is keyed by its rowid, so it steps the same.
        col = "rowid"
    else:
        return engine.scalar(f"SELECT COUNT(*) AS n FROM {table}",
                             default=None)
    # TWO statements: SQLite answers a lone MIN or MAX from the key, but
    # MIN and MAX together is a scan of the table -- 24.5 s on trades (.541).
    lo_row = engine.one(f"SELECT MIN({col}) AS v FROM {table}")
    hi_row = engine.one(f"SELECT MAX({col}) AS v FROM {table}")
    if lo_row is None or hi_row is None:
        return None
    lo, hi = lo_row.get("v"), hi_row.get("v")
    if lo is None:
        return 0
    total, at = 0, int(lo)
    while at <= int(hi):
        began = time.monotonic()
        n = engine.scalar(f"SELECT COUNT(*) AS n FROM {table} "
                          f"WHERE {col} >= ? AND {col} < ?",
                          (at, at + COUNT_STEP_ROWS), default=None)
        held = time.monotonic() - began
        if n is None:
            return None
        total += int(n)
        at += COUNT_STEP_ROWS
        time.sleep(min(COUNT_PAUSE_MAX_S, max(COUNT_PAUSE_MIN_S, held)))
    return total


def measure_tables(top: int = 14) -> dict:
    """Row counts for the biggest tables. SLOW -- never call this inline.

    One UNION ALL rather than a round trip per table, the same shape (and
    the same reasoning) as `query_service.database_stats`. Table names come
    from `schema.TABLES` and are checked against it before being
    interpolated, because an identifier reaching SQL by string is worth one
    cheap assertion whatever its provenance.
    """
    from . import schema
    names = [n for n in schema.TABLES if n.replace("_", "").isalnum()]
    counts: dict = {}
    # ONE COUNT PER STATEMENT, a breath between. It was one UNION ALL over
    # every table: 26.5 s holding the store's one lock at boot (/health
    # store_lock, 2026-10-27), with every page and webhook waiting. Apart,
    # each hold is one table's count, and the loop gets the lock between.
    for n in names:
        try:
            counts[n] = count_rows(n)
        except Exception:                                    # noqa: BLE001
            counts[n] = None      # unread, never empty
        time.sleep(0.05)
    counts = {k: v for k, v in counts.items() if v is not None}
    if not counts:
        return _BIG["rows"]
    ranked = sorted(((v or 0, k) for k, v in counts.items()), reverse=True)
    _BIG["rows"] = {k: v for v, k in ranked[:top] if v}
    # EMPTY, which is not the same claim as unused. A table at zero that
    # has a writer is waiting for its first event; one with no writer at
    # all is refused by `test_every_table_in_the_schema_has_a_writer`.
    # Only a COUNTED zero is listed -- a table the count could not read is
    # absent from `counts`, and unknown is not empty.
    _BIG["empty"] = sorted(k for k, v in counts.items() if v == 0)
    _BIG["ts"] = time.time()
    _BIG["bytes"] = measure_table_bytes(counts, top=top)
    return _BIG["rows"]


#: How often the storage audit re-measures. Daily: the tables it ranks
#: grow over days, and every pass is a COUNT and a GROUP BY over the store.
MEASURE_EVERY_S = 86400

#: Duplicate groups counted per key at most, and the whole duplicate pass's
#: time budget. A key with ten thousand duplicate groups is already the
#: finding; counting the rest only holds the store's one connection longer.
_DUP_GROUP_CAP = 10_000
_DUP_BUDGET_S = 60.0


def measure_due(now: float | None = None) -> bool:
    """Has the storage audit not run for a day? Boot runs it regardless."""
    return ((now or time.time()) - float(_BIG.get("ts") or 0)
            >= MEASURE_EVERY_S)


def measure_all() -> dict:
    """The whole storage audit: biggest tables, bytes, and duplicate keys.
    SLOW -- a thread at boot and once a day from the worker, never inline."""
    rows = measure_tables()
    measure_duplicates()
    _save_audit()
    return rows


#: Where the last audit is kept across restarts (`boot_audit`).
AUDIT_META_KEY = "storage_audit"
_AUDIT_KEYS = ("ts", "rows", "bytes", "index_bytes", "empty", "orphans",
               "duplicates", "duplicates_ts")


def _save_audit() -> None:
    try:
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (AUDIT_META_KEY, engine.encode(
                {k: _BIG[k] for k in _AUDIT_KEYS if k in _BIG}),
             engine.now()), write=True)
    except Exception:                                        # noqa: BLE001
        pass                       # the next boot measures again


def boot_audit() -> dict:
    """The audit at boot: today's stored one when there is one, else a
    fresh measure.

    Every push restarts the bot, and each boot measured again on a cold
    page cache: 31 s counting tables and 16 s on duplicates holding the
    store's one lock (/health store_lock, 2026-10-27), right when the
    owner opened the dashboard to see the deploy. A day-old answer is what
    the daily pass would have shown anyway; `measured_at` keeps saying
    when it was taken."""
    try:
        row = engine.one("SELECT value FROM schema_meta WHERE key=?",
                         (AUDIT_META_KEY,)) or {}
        got = engine.decode(row.get("value")) or {}
    except Exception:                                        # noqa: BLE001
        got = {}
    if got.get("ts") and time.time() - float(got["ts"]) < MEASURE_EVERY_S:
        for k in _AUDIT_KEYS:
            if k in got:
                _BIG[k] = got[k]
        return _BIG["rows"]
    return measure_all()


def _ddl_columns(ddl: str) -> dict:
    """{column: NOT NULL?} from one CREATE TABLE. Pure, never raises."""
    import re
    out: dict = {}
    try:
        body = ddl[ddl.index("(") + 1:ddl.rindex(")")]
    except ValueError:
        return out
    for line in body.split("\n"):
        text = re.sub(r"--.*", "", line).strip().rstrip(",")
        m = re.match(r"([a-z_][a-z0-9_]*)\s+([A-Z_]+)(.*)", text)
        if not m or m.group(1).upper() in ("UNIQUE", "PRIMARY", "FOREIGN",
                                           "CHECK", "CONSTRAINT"):
            continue
        rest = (m.group(2) + m.group(3)).upper()
        out[m.group(1)] = ("NOT NULL" in rest or "PRIMARY KEY" in rest
                           or m.group(2) == "PK_")
    return out


def nullable_unique_keys() -> list:
    """Every unique key in the schema that can hold a NULL.

    NULLS ARE DISTINCT IN A UNIQUE KEY, on both backends, so a key with a
    nullable column is a dedup that is quietly OFF for every row where that
    column is NULL: `ON CONFLICT` never fires and each write inserts. It
    cost `notification_routes` a second row per toggle (ops.md). Parsed
    from the DDL rather than listed, because the next one will be added by
    someone who has not read that note.

    A composite PRIMARY KEY counts on SQLite only: SQLite lets a non-integer
    primary key column hold NULL, Postgres does not.
    """
    import re
    from . import schema
    pk_too = engine.backend() == "sqlite"
    keys: list = []
    for table, ddl in schema.TABLES.items():
        cols = _ddl_columns(ddl)
        found = [[c.strip() for c in m.group(1).split(",")]
                 for m in re.finditer(r"UNIQUE\s*\(([^)]*)\)", ddl)]
        if pk_too:
            found += [[c.strip() for c in m.group(1).split(",")]
                      for m in re.finditer(r"PRIMARY KEY\s*\(([^)]*)\)", ddl)]
        # Column-level `x TEXT_ UNIQUE` with no NOT NULL.
        for line in ddl.split("\n"):
            m = re.match(r"\s*([a-z_][a-z0-9_]*)\s+[A-Z_]+[^-]*\bUNIQUE\b",
                         line)
            if m and m.group(1) in cols:
                found.append([m.group(1)])
        for stmt in schema.INDEXES:
            m = re.match(r"CREATE UNIQUE INDEX IF NOT EXISTS \w+ ON "
                         + re.escape(table) + r"\s*\(([^)]*)\)", stmt)
            if m:
                found.append([c.strip().split()[0]
                              for c in m.group(1).split(",")])
        for key in found:
            if not key or not all(c.replace("_", "").isalnum() for c in key):
                continue
            nullable = [c for c in key if not cols.get(c, False)]
            if nullable:
                keys.append({"table": table, "key": key,
                             "nullable": nullable})
    return keys


def _nullsafe_guard(table: str, key: list) -> str | None:
    """The NULL-safe unique index (`schema.INDEXES`, COALESCE over the
    nullable columns) that enforces `key` on `table`, when the store has it."""
    import re
    from . import schema
    for stmt in schema.INDEXES:
        m = re.match(r"CREATE UNIQUE INDEX IF NOT EXISTS (\w+) ON "
                     + re.escape(table) + r"\s*\((.*)\)\s*$", stmt)
        if not m or "COALESCE" not in m.group(2):
            continue
        cols = re.findall(r"COALESCE\((\w+)|(?<![\w(])(\w+)(?=\s*(?:,|$))",
                          m.group(2))
        named = {a or b for a, b in cols}
        if set(key) <= named:
            try:
                from .migrate import _index_exists
                return m.group(1) if _index_exists(m.group(1)) else None
            except Exception:                                # noqa: BLE001
                return None
    return None


def measure_duplicates(budget_s: float = _DUP_BUDGET_S) -> dict:
    """Rows a nullable unique key failed to deduplicate. SLOW; a thread only.

    Counts groups of rows sharing every key column where a nullable one IS
    NULL -- the only rows the constraint does not already guarantee unique,
    so the WHERE keeps the scan to them. Bounded twice: at most
    `_DUP_GROUP_CAP` groups per key, and the pass stops at `budget_s`. A key
    the budget never reached, or whose read failed, is None -- not
    measured, which is a different answer from "no duplicates".

    Reports, never deletes. Which copy of a duplicated row is the right
    one is a question about that table's meaning, not about storage.
    """
    out: dict = {}
    deadline = time.monotonic() + budget_s
    for k in nullable_unique_keys():
        label = f"{k['table']}({', '.join(k['key'])})"
        if time.monotonic() > deadline:
            out[label] = None
            continue
        # A key a NULL-SAFE unique index already enforces cannot hold a
        # copy, so it is not scanned: token_transfers' OR-of-NULLs could use
        # no index and scanned 2M rows, 70 s holding the store's one lock
        # (/health store_lock, 2026-10-27). Only when the store HAS the
        # index -- it is built after the dedupe, and before it this is a
        # real question.
        guard = _nullsafe_guard(k["table"], k["key"])
        if guard:
            out[label] = {"table": k["table"], "key": k["key"],
                          "nullable": k["nullable"], "groups": 0,
                          "extra_rows": 0, "capped": False,
                          "guarded_by": guard}
            continue
        where = " OR ".join(f"{c} IS NULL" for c in k["nullable"])
        try:
            row = engine.one(
                f"SELECT COUNT(*) AS g, SUM(n) AS r FROM ("
                f"SELECT COUNT(*) AS n FROM {k['table']} WHERE {where} "
                f"GROUP BY {', '.join(k['key'])} HAVING COUNT(*) > 1 "
                f"LIMIT {int(_DUP_GROUP_CAP)}) d")
        except Exception:                                    # noqa: BLE001
            row = None
        if row is None:
            out[label] = None
            continue
        groups, rows = int(row.get("g") or 0), int(row.get("r") or 0)
        out[label] = {"table": k["table"], "key": k["key"],
                      "nullable": k["nullable"], "groups": groups,
                      # The copies beyond the first: what a dedup would free.
                      "extra_rows": max(0, rows - groups),
                      "capped": groups >= _DUP_GROUP_CAP}
    _BIG["duplicates"] = out
    _BIG["duplicates_ts"] = time.time()
    return out


def storage_report() -> dict:
    """The storage audit as last measured, for the Database page.

    READ ONLY, from the same cache /health reads: the page polls, and a
    COUNT or a GROUP BY per poll over a multi-gigabyte store is the outage
    the cache exists to prevent. `measured_at` None means the audit has not
    run in this process yet -- not that the store is clean.
    """
    return {
        "disk": engine.disk(),
        "biggest_rows": dict(_BIG.get("rows") or {}),
        "biggest_mb_est": dict(_BIG.get("bytes") or {}),
        "index_mb_est": dict(_BIG.get("index_bytes") or {}),
        "unlisted_tables": list(_BIG.get("orphans") or []),
        "empty_tables": list(_BIG.get("empty") or []),
        "duplicates": dict(_BIG.get("duplicates") or {}),
        "reclaim": dict(_RECLAIM),
        "measured_at": int(_BIG["ts"]) if _BIG.get("ts") else None,
        "duplicates_at": (int(_BIG["duplicates_ts"])
                          if _BIG.get("duplicates_ts") else None),
        "measure_every_s": MEASURE_EVERY_S,
    }


#: Rows to sample per table when estimating how wide its rows are.
#:
#: 200 is enough to rank tables within a factor of two, which is all this
#: has to do -- it answers "which table is eating the volume", not "how
#: many bytes exactly". Higher costs a longer scan on 104 tables for
#: precision nobody acts on.
_WIDTH_SAMPLE = 200


def measure_table_bytes(counts: dict, top: int = 14) -> dict:
    """The biggest tables BY BYTES, which is a different list from by rows.

    THIS EXISTS BECAUSE ROW COUNTS POINTED AT THE WRONG TABLE. Measured
    2026-10-06, after the vacuum: the store grew 1,034 MB/day and the
    fourteen biggest tables BY ROW COUNT accounted for 124 MB of it.
    `deployments` -- 1.2M rows, by far the longest list and the obvious
    suspect -- was 30 MB/day. Eighty-eight per cent of the growth was in
    tables /health could not see at all, because a table with eight
    thousand rows of fat JSON ranks below one with a million narrow ones
    and is many times the size.

    So: rows answer "what is busy", bytes answer "what is expensive", and
    only the second one is the question when a volume is billed by the
    gigabyte.

    Estimated, not exact, and it says so in the key name. `dbstat` would
    give the true page count per table but is not compiled into this
    build, so each table's width is sampled from its NEWEST rows and
    multiplied by the count. Newest rather than oldest because the
    question is what is arriving now; a table whose rows got fatter last
    week reads as thin if sampled from the front.
    """
    if engine.backend() != "sqlite":
        # Postgres answers this properly through pg_total_relation_size,
        # and guessing alongside a real figure is worse than not guessing.
        return {}
    counts = dict(counts or {})
    # ENUMERATED FROM THE DISK, NOT FROM THE SCHEMA, and that is the point.
    # `measure_tables` counts what `schema.TABLES` names, so a table that
    # exists on the volume and NOT in the schema is invisible to it -- which
    # is exactly how four agent_* tables sat there full of rows after the
    # subsystem was deleted. The thing taking the space is most likely to be
    # the thing nobody is listing any more, so this asks the file.
    orphans: list = []
    try:
        for row in engine.query(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'") or []:
            name = row["name"]
            if name in counts:
                continue
            got = engine.scalar(f"SELECT COUNT(*) AS n FROM {name}",
                                default=None)
            if got:
                counts[name] = got
                orphans.append(name)
    except Exception:                                        # noqa: BLE001
        pass
    if orphans:
        _BIG["orphans"] = sorted(orphans)
    out: dict = {}
    index_mb: dict = {}
    for name, n in counts.items():
        if not n or not name.replace("_", "").isalnum():
            continue
        try:
            rows = engine.query(
                f"SELECT * FROM {name} ORDER BY rowid DESC LIMIT ?",
                (_WIDTH_SAMPLE,))
        except Exception:                                    # noqa: BLE001
            # A WITHOUT ROWID table has no rowid to order by. Worth one
            # retry unordered rather than dropping the table from the
            # ranking entirely -- an absent row is read as "small".
            try:
                rows = engine.query(
                    f"SELECT * FROM {name} LIMIT ?", (_WIDTH_SAMPLE,))
            except Exception:                                # noqa: BLE001
                continue
        if not rows:
            continue
        total = 0
        for r in rows:
            for v in dict(r).values():
                total += _width(v)
        out[name] = round(n * (total / len(rows)) / 1048576, 1)
        index_mb[name] = _index_mb(name, rows, n)
    _BIG["index_bytes"] = {
        k: v for v, k in sorted(((v, k) for k, v in index_mb.items()),
                                reverse=True)[:top] if v}
    ranked = sorted(((v, k) for k, v in out.items()), reverse=True)
    return {k: v for v, k in ranked[:top] if v}


def _width(v) -> int:
    if v is None:
        return 0
    return len(v) if isinstance(v, (bytes, bytearray)) else len(str(v))


def _index_mb(table: str, rows: list, n: int) -> float:
    """What this table's INDEXES cost, estimated the same way.

    THE ROW DATA IS NOT THE TABLE. Measured on production: the fourteen
    biggest tables held 1,065 MB of row payload inside a 2,509 MB file,
    and most of the difference is index pages -- `deployments` alone
    carries seven indexes over 1.2M rows, so its keys are stored eight
    times in total. A storage audit that reports only row bytes points at
    the wrong half of the cost and recommends pruning a table whose real
    expense is the indexes on it.

    Each index entry is its columns plus the rowid it points at; ~10
    bytes covers the rowid and the varint headers. Approximate on
    purpose, like everything else here -- it has to rank, not invoice.
    """
    try:
        idx = engine.query(f"PRAGMA index_list({table})") or []
    except Exception:                                        # noqa: BLE001
        return 0.0
    per_row = 0
    for i in idx:
        try:
            cols = [c["name"] for c in
                    engine.query(f"PRAGMA index_info({i['name']})") or []]
        except Exception:                                    # noqa: BLE001
            continue
        if not cols:
            continue
        width = sum(_width(dict(r).get(c)) for r in rows for c in cols)
        per_row += width / len(rows) + 10
    return round(n * per_row / 1048576, 1)


# Counts only -- never an address, and nothing a key could hide in.
#
# The background passes added in `.198` (wallet profiles, funding clusters)
# have exactly the failure this project keeps writing rules about: a pass that
# is off and a pass that is running and finding nothing look identical from
# outside, and /health is the only window into the running bot. These are the
# three tables whose emptiness makes a scorer say "not enough evidence", so a
# zero here is the answer to "why is that column a dash".
# `alert_intel` and `trades` joined the list with the (since retired)
# pattern layer and stay: `alert_intel` is the only table holding moments
# FROZEN at the time they describe, and an empty one is a different problem
# from a reader that has not run -- this separates them, from the one window
# into the bot that does not need an admin token.
_INTEL_TABLES = ("wallet_profiles", "wallet_clusters", "wallet_relationships",
                 "alert_intel", "trades", "funding_edges")
_INTEL_CACHE: dict = {"ts": 0.0, "rows": {}}
_INTEL_EVERY = 60.0


#: How old the background count may get before /health asks for another.
#: An hour, not ten minutes (2026-10-29: "slow"): each count steps through
#: every row of the biggest tables, and on production its reads sat beside
#: every dashboard page's in /health's slow list -- for a number nobody
#: needs fresher than the hour.
_INTEL_REFRESH_S = 3600.0
_INTEL_BUSY = __import__("threading").Lock()


def _intel_cached() -> dict:
    """/health's intel counts, READ ONLY: the last background count, and a
    new count started in a thread when it is older than _INTEL_REFRESH_S.

    The health route counted inline whenever its 60 s cache had lapsed:
    COUNT(*) over trades and funding edges, 23.9 s holding the store's one
    lock on a cold boot (/health store_lock, 2026-10-27) -- the page that
    reports the stalls caused one each time it was read."""
    import threading
    import time as _time
    rows = _INTEL_CACHE["rows"]
    stale = _time.monotonic() - _INTEL_CACHE["ts"] >= _INTEL_REFRESH_S
    if (stale or not rows) and _INTEL_BUSY.acquire(blocking=False):
        def run():
            try:
                _intel_counts(force=True)
            except Exception:                                # noqa: BLE001
                pass
            finally:
                _INTEL_BUSY.release()
        try:
            threading.Thread(target=run, name="intel-counts",
                             daemon=True).start()
        except Exception:                                    # noqa: BLE001
            _INTEL_BUSY.release()
    if not rows:
        return {"state": "MEASURING",
                "why": "counted in the background; not measured yet in "
                       "this process"}
    return rows


def _intel_counts(force: bool = False) -> dict:
    import time as _time
    now = _time.monotonic()
    if (not force and now - _INTEL_CACHE["ts"] < _INTEL_EVERY
            and _INTEL_CACHE["rows"]):
        return _INTEL_CACHE["rows"]
    rows = {}
    for t in _INTEL_TABLES:
        try:
            rows[t] = count_rows(t)
        except Exception:                                    # noqa: BLE001
            rows[t] = None          # a missing table is not a zero
        _time.sleep(0.05)           # the loop gets the lock between tables
    # How far the flag repair has got. Not a COUNT: `flags_at IS NULL` has no
    # index and would scan fifty thousand rows on every poll. The cursor row
    # and MAX(id) answer the same question off the primary key.
    #
    # It is here because "the repair exists" and "the repair has run" are
    # different claims, and until this number reached the top every unvisited
    # row was still carrying the old either-end meaning of `is_exchange` --
    # which is to say, still excluded from the relationship graph. Without a
    # number nobody can tell a repair that finished from one that never began.
    try:
        top = engine.scalar("SELECT MAX(id) AS n FROM funding_edges",
                            default=0) or 0
        # Read directly, not through `cursors.cursor`: that one is @safe
        # and answers zeros on a failed read, which would print an
        # unreadable store as a repair that has not started.
        got = engine.one("SELECT cursor_id FROM pattern_cursors WHERE job=?",
                         ("funding:flags",)) or {}
        through = int(got.get("cursor_id") or 0)
        rows["funding_flags"] = {
            "reconciled_through": through, "top": int(top),
            "behind": max(0, int(top) - through),
            "state": "CAUGHT UP" if through >= int(top) else "CATCHING UP",
        }
    except Exception:                                        # noqa: BLE001
        rows["funding_flags"] = None    # unreadable is not finished
    _INTEL_CACHE["ts"], _INTEL_CACHE["rows"] = now, rows
    return rows


def close() -> None:
    """Flush what is buffered and let go of the connection."""
    try:
        usage.flush_pending()
    except Exception:
        pass
    engine.close()


#: Process-held state a FRESH store must not inherit, registered by the
#: module that owns it (data/ imports no service). Called only by
#: `reset_for_tests`, so production never runs one. The hour's background
#: page allowance (`services/wallet_backfill._bg_pages`) counted every page
#: earlier tests read: the full suite reached the backfill worker test with
#: 49 pages against a 40-page hour and the worker parked its job, while the
#: test passed alone.
ON_RESET: list = []


def reset_for_tests(path: str | None = None) -> dict:
    """A fresh, real, migrated database. Tests only.

    Real rather than mocked on purpose: DDL that is never executed is DDL
    nobody has checked, and a schema test that asserts on SQL strings passes
    happily with a comma missing.
    """
    global _setup_done, _setup_result
    engine.reset_for_tests(path)
    cache.clear_hot()
    usage._pending.clear()
    # The nickname map is held in process; a fresh store must not inherit
    # the last one's names.
    from data import nicknames
    nicknames.reload()
    for forget in list(ON_RESET):
        forget()
    _setup_done = False
    _setup_result = {}
    return setup()
