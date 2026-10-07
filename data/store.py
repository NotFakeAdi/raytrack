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
        out["intel"] = _intel_counts()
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
    try:
        union = " UNION ALL ".join(
            f"SELECT '{n}' AS t, COUNT(*) AS n FROM {n}" for n in names)
        for row in engine.query(union) or []:
            counts[row["t"]] = row["n"]
    except Exception:
        return _BIG["rows"]
    ranked = sorted(((v or 0, k) for k, v in counts.items()), reverse=True)
    _BIG["rows"] = {k: v for v, k in ranked[:top] if v}
    _BIG["ts"] = time.time()
    _BIG["bytes"] = measure_table_bytes(counts, top=top)
    return _BIG["rows"]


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


def _intel_counts() -> dict:
    import time as _time
    now = _time.monotonic()
    if now - _INTEL_CACHE["ts"] < _INTEL_EVERY and _INTEL_CACHE["rows"]:
        return _INTEL_CACHE["rows"]
    rows = {}
    for t in _INTEL_TABLES:
        try:
            rows[t] = engine.scalar(f"SELECT COUNT(*) FROM {t}", default=None)
        except Exception:                                    # noqa: BLE001
            rows[t] = None          # a missing table is not a zero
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
    _setup_done = False
    _setup_result = {}
    return setup()
