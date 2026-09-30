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
            "retired_tables": drop_retired_tables(),
            "shadow_data": retire_shadow_data()}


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
#     deployments, tokens, watch_targets, tracking, token_watches
#
# Those are small, they are read by things that still run, and several of
# them are the product.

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
