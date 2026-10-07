"""What the store is allowed to keep.

Railway's 4.4GB volume reached 100%, and the owner saw "Tracking could not
be saved." SQLite cannot write to a full disk, so every write raised,
`repo.safe` turned each into its caller's default, and the failure surfaced
as a sentence about the one thing that was not broken.

Two tables had filled it, and NEITHER HAD ANY BOUND AT ALL:

    autonomous_checkpoints   1,951,558 rows, each with `snapshot` and
                             `changed` JSON blobs -- the bulk of 4.28GB
    learning_outcomes        2,692,808 rows

`api_usage` was the obvious suspect and was wrong: 642,237 rows, and its
retention policy already existed. (It had never been CALLED, which is its
own bug and fixed in the same release -- see `app.py._reclaim_store_space`.)

So this module exists because "the table nobody bounded" is a category, not
an incident. Anything here is a table that grows once per event, forever,
with nothing deleting it.

THE RULE THIS MODULE IS BUILT AROUND: a retention pass must never delete
the rows a reader depends on. `autonomous/investigations.py` compares the
latest TWO snapshots of an investigation to decide what changed, and fewer
than two is INSUFFICIENT_DATA rather than "nothing changed" -- so pruning
purely by age would silently convert a quiet investigation into an
unanswerable one. The age cutoff is therefore applied EXCEPT to the newest
few rows of each investigation, which is the difference between a retention
policy and data loss.
"""
from __future__ import annotations

import time

from . import engine
from .repo import safe

# How long each table keeps a row it is not otherwise obliged to keep.
#
# Not one shared number: these are different costs. A checkpoint carries two
# JSON blobs and is the reason the disk filled; an outcome is a handful of
# numbers and is the learning corpus, which is worth more per row and costs
# far less to hold.
CHECKPOINT_DAYS = 21
OUTCOME_DAYS = 180

# The newest N checkpoints of every investigation survive any age cutoff,
# because `investigations.changed_since` reads the latest two and treats one
# as INSUFFICIENT_DATA. Two would be the minimum that works; three leaves a
# margin so a single extra read does not fall off the end.
KEEP_PER_INVESTIGATION = 3


@safe(0)
def prune_checkpoints(days: int = CHECKPOINT_DAYS,
                      keep: int = KEEP_PER_INVESTIGATION) -> int:
    """Drop old investigation checkpoints, keeping the newest few of each.

    The window function is the whole point. `DELETE ... WHERE ts < cutoff`
    is one line shorter and would remove the last snapshot of every
    investigation that has been quiet for three weeks -- which is exactly
    the set of investigations whose next check needs it.

    `ROW_NUMBER() OVER (PARTITION BY ...)` is supported by both backends, so
    there is one implementation rather than one per engine.
    """
    cutoff = int(time.time()) - days * 86400
    keeper = (
        "SELECT id FROM (SELECT id, ROW_NUMBER() OVER ("
        "PARTITION BY investigation_id ORDER BY ts DESC, id DESC) AS rn "
        "FROM autonomous_checkpoints) ranked WHERE rn <= ?")
    n = engine.scalar(
        "SELECT COUNT(*) AS n FROM autonomous_checkpoints "
        f"WHERE ts < ? AND id NOT IN ({keeper})",
        (cutoff, keep), default=0) or 0
    if n:
        engine.execute(
            "DELETE FROM autonomous_checkpoints "
            f"WHERE ts < ? AND id NOT IN ({keeper})",
            (cutoff, keep), write=True)
    return int(n)


@safe(0)
def prune_learning_outcomes(days: int = OUTCOME_DAYS) -> int:
    """Drop outcomes that have been measured and have aged out.

    ONLY MEASURED ROWS. A row with `measured_at` NULL is still waiting for
    its horizon to come due -- it is the future of the corpus, not its past,
    and an age test on `due_ts` alone would delete exactly the rows the
    measurement pass is about to fill in.
    """
    cutoff = int(time.time()) - days * 86400
    n = engine.scalar(
        "SELECT COUNT(*) AS n FROM learning_outcomes "
        "WHERE measured_at IS NOT NULL AND measured_at < ?",
        (cutoff,), default=0) or 0
    if n:
        engine.execute(
            "DELETE FROM learning_outcomes "
            "WHERE measured_at IS NOT NULL AND measured_at < ?",
            (cutoff,), write=True)
    return int(n)


@safe(0)
def prune_expired_cache() -> int:
    """Drop cache rows whose own `expires_at` has passed.

    THE TABLE SAID WHEN EACH ROW DIED AND NOTHING EVER BURIED ONE.
    `data/cache.py` writes `expires_at` on every entry and every reader
    checks it, so an expired row is already invisible -- it is simply
    never returned. That made the leak silent: the cache behaved
    perfectly while the rows accumulated for ever underneath it, each one
    carrying a JSON payload.

    A row with `expires_at` NULL is kept. NULL here means "no expiry",
    not "expired at the epoch", and the difference is the whole of
    `data-store.md`'s unknown-is-not-zero rule: an age test that treats
    the missing value as zero deletes exactly the entries somebody chose
    to keep for ever.
    """
    now = int(time.time())
    n = engine.scalar(
        "SELECT COUNT(*) AS n FROM cache_entries "
        "WHERE expires_at IS NOT NULL AND expires_at < ?",
        (now,), default=0) or 0
    if n:
        engine.execute(
            "DELETE FROM cache_entries "
            "WHERE expires_at IS NOT NULL AND expires_at < ?",
            (now,), write=True)
    return int(n)


def drop_retired_tables() -> list:
    """Remove the tables a deleted subsystem left behind.

    Taking a table out of `schema.TABLES` stops it being CREATED and does
    exactly nothing to the one already on the volume. Deleting the
    investigation agent left four tables full of rows with no code able to
    read them, bound them or ever mention them again -- and "the table
    nobody bounded" is the category this whole module exists for. An
    orphaned one is the worst case of it, because no future reader will
    even know to look.

    NOT IN `migrate.py`, deliberately. A migration runs on every boot, and
    a destructive verb on the boot path is one bad edit away from wiping
    production -- `test_the_schema_actually_builds_and_migrations_are_repeatable`
    forbids one there and is right to. Deletion already lives here, this
    runs on the reclaim path rather than the boot path, and it says what it
    did.

    `DROP TABLE IF EXISTS` is idempotent and free once the table is gone,
    so there is no marker to keep in step -- unlike the emergency drop
    below, which destroys live data and must never run twice.
    """
    from . import schema
    out = []
    for name in getattr(schema, "DROPPED_TABLES", ()):
        try:
            engine.execute(f"DROP TABLE IF EXISTS {name}", write=True)
            out.append(name)
        except Exception as e:                               # noqa: BLE001
            # A store with no journal room cannot drop anything. Reported,
            # never raised: the reclaim pass that would free that room is
            # the same pass, and failing it here would strand the store.
            out.append(f"{name}: {type(e).__name__}")
    return out


def drop_retired_indexes() -> list:
    """Remove indexes a wider one has made redundant.

    SEPARATE FROM THE TABLE DROP ABOVE, and not merely for tidiness: a
    test asserts exactly which tables that one reports, because "the
    subsystem's tables are gone" is a specific claim. Folding indexes
    into the same list made it answer a question it was not asked.

    The gap this closes is the same one, though. Taking a line out of
    `schema.INDEXES` stops a NEW store building that index and does
    nothing whatever to the copy already on the volume, because
    `CREATE INDEX IF NOT EXISTS` adds and never removes. An index whose
    columns are the leading columns of a wider one is a second copy of
    the same keys -- disk on every page, a write on every INSERT, and a
    plan SQLite would never choose while the wider one exists.

    Dropping an index is the safest schema change available: no row is
    touched and every query still has a plan.
    """
    from . import schema
    out = []
    for name in getattr(schema, "DROPPED_INDEXES", ()):
        try:
            engine.execute(f"DROP INDEX IF EXISTS {name}", write=True)
            out.append(name)
        except Exception as e:                               # noqa: BLE001
            # Same reason as the table drop: a store with no journal room
            # cannot drop anything, and the pass that would free that room
            # is this one.
            out.append(f"{name}: {type(e).__name__}")
    return out


def run_all() -> dict:
    """Every retention policy, once. What the worker calls.

    Returns what it removed rather than nothing, so /health and the logs can
    show the pass ran and found nothing -- "off" and "on and finding
    nothing" look identical from outside and are different problems.
    """
    from . import usage
    return {"checkpoints": prune_checkpoints(),
            "learning_outcomes": prune_learning_outcomes(),
            "api_usage": usage.prune(),
            "expired_cache": prune_expired_cache(),
            "retired_tables": drop_retired_tables(),
            "retired_indexes": drop_retired_indexes(),
            "shadow_data": retire_shadow_data(),
            # LAST, AND IT IS THE ONLY STEP THAT RETURNS BYTES TO THE
            # VOLUME. Everything above frees PAGES, which SQLite keeps for
            # its own reuse; the file itself never shrinks by a single
            # byte. On a pay-per-gigabyte plan that distinction is the
            # whole bill.
            "reclaimed_mb": incremental_reclaim()}


# ------------------------------------------------------------- the file ---

#: How much the no-lock trim will hand back in one pass, in MB.
#:
#: Bounded because `PRAGMA incremental_vacuum` holds the write lock for as
#: long as it runs and this process has exactly ONE connection under ONE
#: lock -- an unbounded trim of a multi-gigabyte freelist would stall the
#: webhook, the workers and the dashboard together. 64 MB a pass against a
#: ten-minute cadence is ~9 GB a day of reclaim capacity, which is far more
#: than this store can dirty, while each individual pause stays short.
RECLAIM_MB_PER_PASS = 64


@safe(0.0)
def incremental_reclaim(mb: int = RECLAIM_MB_PER_PASS) -> float:
    """Hand free pages back to the filesystem, a little at a time.

    THE ONE THING A DELETE DOES NOT DO. Pruning a row moves its page to
    the freelist and nothing else: the file stays at its high-water mark
    for ever, and the next INSERT quietly reuses the page. That is the
    right default for a disk you own and the wrong one for a volume
    billed by the gigabyte -- production carried roughly 3.5 GB of empty
    pages in a 5.4 GB file, measured as ~1.4 GB of live data across the
    five biggest tables.

    Returns 0.0 and does nothing at all unless the database is in
    INCREMENTAL auto-vacuum mode. SQLite will not accept a change to that
    mode on a populated file, so an existing store stays in NONE until
    `vacuum()` rebuilds it once; `engine.connect` sets the pragma so that
    any NEW deployment is in the right mode from its first boot and never
    needs the rebuild at all.
    """
    if engine._backend != "sqlite":          # Postgres has its own autovacuum
        return 0.0
    if int(engine.scalar("PRAGMA auto_vacuum", default=0) or 0) != 2:
        return 0.0
    size = int(engine.scalar("PRAGMA page_size", default=0) or 0)
    free = int(engine.scalar("PRAGMA freelist_count", default=0) or 0)
    if not size or not free:
        return 0.0
    pages = min(free, max(1, int(mb) * 1048576 // size))
    # FETCHED, NOT JUST EXECUTED, and this is the whole trick. SQLite frees
    # ONE page per step of this pragma, so `cur.execute` on its own returns
    # a prepared statement nobody drove and the file does not move -- it
    # looks like a working call that reclaims nothing. Measured: 1052 free
    # pages, execute() alone left 1052, the same statement with fetchall()
    # left 52.
    with engine.cursor(write=True) as cur:
        if cur is None:
            return 0.0
        cur.execute(f"PRAGMA incremental_vacuum({pages})").fetchall()
    # NOT `scalar(...) or free`. A fully drained freelist reads as 0, and
    # `0 or free` is `free` -- so the one pass that reclaimed EVERYTHING
    # reported reclaiming nothing. Measured: 1052 pages freed, 0.0 MB
    # announced. `or` is the right spelling for a missing row and the
    # wrong one for a real zero, which is this store's own
    # unknown-is-not-zero rule read from the other end.
    after = engine.scalar("PRAGMA freelist_count", default=None)
    after = free if after is None else int(after)
    got = round(max(0, free - after) * size / 1048576, 1)
    # Same WAL rule as `vacuum()`: the pages are given up inside the log
    # and the file on the volume does not shrink until the log is folded
    # back. Only when something was actually reclaimed -- a TRUNCATE
    # checkpoint on every idle pass is a write nobody asked for.
    if got:
        engine.checkpoint()
    return got


#: Set `STORE_VACUUM=1` to let one boot rebuild the file.
#:
#: NOT AUTOMATIC, and the reason is the lock rather than the risk. VACUUM
#: is safe -- it builds a new file and swaps, so a crash mid-rebuild leaves
#: the original untouched -- but it holds this process's single connection
#: for minutes on a multi-gigabyte store, and everything the bot does
#: queues behind it. A deploy is already a restart, so the owner flipping
#: an env var chooses that window deliberately instead of discovering it.
_VACUUM_KEY = "store_vacuum_done"


@safe(dict)
def vacuum(force: bool = False, min_free_mb: int = 256) -> dict:
    """Rebuild the file: reclaim every free page and switch to INCREMENTAL.

    This is the one-shot that pays off the debt already on the volume, and
    its real value is the mode change rather than the bytes -- after it,
    `incremental_reclaim` keeps the file honest for ever with no long lock,
    and this never needs to run again.

    Three refusals, each measured rather than theoretical:

    * Not on Postgres, which vacuums itself.
    * Not without room. VACUUM writes a complete second copy before it
      swaps, so a volume with less free space than the database holds
      cannot finish one -- and the state this module exists for is a FULL
      volume, where attempting it would turn a slow store into a wedged
      one.
    * Not for a trivial gain. Rebuilding 5 GB to recover 20 MB spends a
      multi-minute lock on nothing.
    """
    out: dict = {"ran": False}
    if engine._backend != "sqlite":
        return {**out, "why": "postgres"}
    if not force and _done(_VACUUM_KEY):
        return {**out, "why": "already done"}
    size = int(engine.scalar("PRAGMA page_size", default=0) or 0)
    free = int(engine.scalar("PRAGMA freelist_count", default=0) or 0)
    mode = int(engine.scalar("PRAGMA auto_vacuum", default=0) or 0)
    waste_mb = round(free * size / 1048576, 1)
    out["free_pages_mb"] = waste_mb
    # The mode change alone is worth a rebuild even with nothing to
    # reclaim: it is what stops this ever being needed a second time.
    if not force and waste_mb < min_free_mb and mode == 2:
        return {**out, "why": f"only {waste_mb}MB free, already INCREMENTAL"}
    import os
    try:
        db_mb = os.path.getsize(engine.SQLITE_PATH) / 1048576
        import shutil
        room_mb = shutil.disk_usage(
            os.path.dirname(engine.SQLITE_PATH) or ".").free / 1048576
    except OSError as e:
        return {**out, "why": f"cannot size the store: {type(e).__name__}"}
    out["db_mb"] = round(db_mb, 1)
    if room_mb < db_mb * 1.1:
        # Reported, never attempted. A failed VACUUM on a full volume is
        # the deadlock `emergency_drop_checkpoints` exists to escape.
        return {**out, "why": f"needs {round(db_mb * 1.1)}MB free, "
                              f"has {round(room_mb)}MB"}
    t0 = time.time()
    # auto_vacuum FIRST: the pragma is what the rebuild reads to decide the
    # mode of the file it writes, so setting it after would rebuild into
    # the same mode it started in and waste the whole lock.
    engine.execute("PRAGMA auto_vacuum=INCREMENTAL", write=True)
    engine.execute("VACUUM", write=True)
    out["ran"] = True
    out["seconds"] = round(time.time() - t0, 1)
    # THE CHECKPOINT IS NOT OPTIONAL AND IS NOT COSMETIC. In WAL mode the
    # rebuilt pages live in the log until something folds them back, so
    # the database file is unchanged the instant VACUUM returns --
    # measured here as a vacuum that reclaimed 5.5MB and reported
    # `freed_mb: 0.0`. An operator reading that concludes the lever does
    # not work and stops pulling it, which is the worst outcome available.
    engine.checkpoint()
    try:
        out["after_mb"] = round(os.path.getsize(engine.SQLITE_PATH) / 1048576, 1)
        out["freed_mb"] = round(out["db_mb"] - out["after_mb"], 1)
    except OSError:
        pass
    out["auto_vacuum"] = int(engine.scalar("PRAGMA auto_vacuum", default=0) or 0)
    _mark(_VACUUM_KEY, str(int(time.time())))
    return out


def _done(key: str) -> bool:
    return bool(engine.scalar(
        "SELECT value FROM schema_meta WHERE key=?", (key,), default=None))


def _mark(key: str, value: str) -> None:
    engine.execute(
        "INSERT INTO schema_meta(key, value) VALUES(?,?) "
        "ON CONFLICT (key) DO UPDATE SET value=excluded.value",
        (key, value), write=True)


# --------------------------------------------------------------- rescue ---

# The one-shot that got the bot writing again, and the marker that stops it
# ever running twice.
_DONE_KEY = "emergency_drop_checkpoints"


def _marked() -> bool:
    return bool(engine.scalar(
        "SELECT value FROM schema_meta WHERE key=?", (_DONE_KEY,), default=None))


def emergency_drop_checkpoints(force: bool = False) -> dict:
    """Give a wedged store its pages back by dropping the biggest table.

    THE DEADLOCK THIS EXISTS FOR. At 0 bytes free, SQLite cannot free space,
    because freeing space is a transaction and a transaction needs journal
    room. The boot reclaim proved it on production: the checkpoint and the
    DELETE both came back OperationalError. Retention cannot run, a VACUUM
    needs roughly twice the file, and every write the bot makes fails.

    DROP TABLE is the way out. It unlinks a page tree rather than journalling
    a row at a time, so it needs almost nothing to do a great deal -- and
    `autonomous_checkpoints` was 1.95M rows of JSON, the bulk of the file.
    The pages return to SQLite's free list, so the FILE DOES NOT SHRINK and
    the volume still reads as full; what changes is that SQLite now has pages
    to reuse, and writes start working again immediately.

    RUNS ONCE, EVER. That is not a nicety. The file stays full afterwards, so
    a condition like "disk is FULL" would be true on the next boot too, and
    every restart would destroy the checkpoints written since the last one.
    The marker goes in `schema_meta` -- written AFTER the drop, when there is
    finally room to write it.

    Destructive and deliberate: the owner asked for this table specifically,
    having been shown the row count and what reads it. No alert path reads
    it; `investigations.changed_since` does, and rebuilds from the next pass.
    """
    from . import schema
    if not force and _marked():
        return {"skipped": "already done"}
    before = engine.scalar("SELECT COUNT(*) AS n FROM autonomous_checkpoints",
                           default=None)
    # ESCALATING, because the first attempt on production failed and the
    # reason matters. At 0 bytes free even a DROP can be refused: in WAL
    # mode it still records the freed pages, and the log cannot grow.
    #
    #   1. DROP TABLE            unlinks a page tree; least work by far
    #   2. DELETE FROM (no WHERE) SQLite's truncate optimisation -- it frees
    #                             the tree without walking rows, which is the
    #                             next cheapest thing to a DROP
    #
    # Every failure is REPORTED rather than swallowed. The first run of this
    # returned OperationalError into a log nobody could read, and the whole
    # reason this outage lasted is that the one useful sentence was never
    # written down anywhere a person could see it.
    tried = []
    for label, sql in (("drop", "DROP TABLE IF EXISTS autonomous_checkpoints"),
                       ("truncate", "DELETE FROM autonomous_checkpoints")):
        try:
            engine.execute(sql, write=True)
            tried.append(label + ":ok")
            break
        except Exception as e:
            tried.append(f"{label}:{type(e).__name__}")
    else:
        return {"error": "could not free", "tried": tried,
                "rows": before,
                "why": "no journal room for any write; the volume must grow "
                       "or a file must be removed from outside SQLite"}
    # Recreate immediately. A missing table is a different outage, and the
    # writer does not create it.
    try:
        engine.execute(engine.ddl(schema.TABLES["autonomous_checkpoints"]),
                       write=True)
    except Exception as e:
        return {"dropped": before, "recreate_failed": type(e).__name__,
                "tried": tried}
    for sql in schema.INDEXES:
        if "autonomous_checkpoints" in sql:
            try:
                engine.execute(sql, write=True)
            except Exception:
                pass
    # Only now is there room to record that this happened.
    try:
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (_DONE_KEY, str(int(time.time())), int(time.time())), write=True)
    except Exception:
        pass
    return {"dropped_rows": before, "recreated": True, "tried": tried}


# ------------------------------------------------- the retired subsystems --
#
# The autonomous engine and the learning layer default to OFF since
# 2026-09-30. Switching them off stops the growth; it does not give back
# what is already there, and what is already there is most of the database:
#
#     learning_outcomes        3,101,336      +267,232 in one afternoon
#     autonomous_checkpoints   2,253,240      +201,405
#     learning_features          873,753       +76,874
#     autonomous_events          289,427       +26,755
#     learning_examples          128,219       +10,982
#     autonomous_investigations  104,082        +9,676
#
# WHAT IS NOT HERE MATTERS MORE THAN WHAT IS. §20: do not delete valuable
# intelligence merely because it came from a retired subsystem. These six
# are DERIVED -- snapshots, measurements and recomputable features. The
# intelligence proper is untouched and is not listed below:
#
#     wallet_profiles, wallet_clusters, wallet_relationships, patterns,
#     pattern_observations, trades, positions, alerts, alert_intel,
#     tokens, watch_targets, tracking, token_watches
#
# Those are small, they are read by things that still run, and several of
# them are the product.
#
# `deployments` USED TO BE ON THAT LIST and is not any more. It is not
# emptied here either: the whole deployment pipeline was retired, so the
# table has no reader left at all and is DROPPED by `drop_retired_tables`
# above -- `schema.DROPPED_TABLES` names it. A DROP unlinks a page tree
# instead of journalling 1.2M rows, which is the only shape of deletion a
# store this close to full can complete. 844MB of a 2,542MB file.

RETIRED_TABLES = (
    "learning_outcomes",
    "autonomous_checkpoints",
    "learning_features",
    "autonomous_events",
    "learning_examples",
    "autonomous_investigations",
)

_RETIRED_KEY = "retired_shadow_data_cleared"
#: Rows per statement. A single DELETE of three million rows is one
#: transaction that needs journal room proportional to what it removes --
#: which is the shape of the failure that filled the volume in the first
#: place. Batched, it is bounded whatever the table holds.
BATCH = 50_000


def retire_shadow_data(force: bool = False, budget: int = 40) -> dict:
    """Empty the retired subsystems' derived tables, in bounded batches.

    NOT a DROP: the dashboard pages for these still exist and a missing
    table is an error where an empty one is a true statement -- the
    subsystem is off and has nothing to show. Reversible by switching the
    subsystem back on and letting it rebuild, which is what "derived"
    means.

    `budget` bounds one call, so a reclaim pass cannot become the thing
    that stalls the worker. It is resumable: the marker is only written
    once every table is actually empty.
    """
    out: dict = {"deleted": {}, "done": False}
    if not force and bool(engine.scalar(
            "SELECT value FROM schema_meta WHERE key=?", (_RETIRED_KEY,),
            default=None)):
        out["done"] = True
        return out
    statements = 0
    remaining = 0
    for name in RETIRED_TABLES:
        while statements < budget:
            try:
                left = int(engine.scalar(
                    f"SELECT COUNT(*) AS n FROM (SELECT 1 FROM {name} "
                    f"LIMIT {BATCH}) t", default=0) or 0)
            except Exception:                                # noqa: BLE001
                left = 0                     # table gone; nothing to do
                break
            if not left:
                break
            # `rowid` IS SQLITE-ONLY. Postgres has `ctid` and would have
            # raised on every batch -- the store is Postgres-portable
            # (`pgcheck.py` runs it against a real one) and prod being
            # SQLite today is not a reason to write SQL that only works
            # there. The row identifier is the one difference, so it is
            # the only thing that varies.
            rid = "ctid" if engine.backend() == "postgres" else "rowid"
            try:
                engine.execute(
                    f"DELETE FROM {name} WHERE {rid} IN "
                    f"(SELECT {rid} FROM {name} LIMIT {BATCH})",
                    write=True)
            except Exception as e:                           # noqa: BLE001
                out.setdefault("errors", []).append(
                    f"{name}: {type(e).__name__}")
                break
            statements += 1
            out["deleted"][name] = out["deleted"].get(name, 0) + left
        try:
            if int(engine.scalar(f"SELECT COUNT(*) AS n FROM {name} ",
                                 default=0) or 0):
                remaining += 1
        except Exception:                                    # noqa: BLE001
            pass
    if not remaining:
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (_RETIRED_KEY, str(engine.now()), engine.now()), write=True)
        out["done"] = True
    return out
