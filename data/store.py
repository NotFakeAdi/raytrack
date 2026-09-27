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
_BIG: dict = {"ts": 0.0, "rows": {}}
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
    return _BIG["rows"]


# Counts only -- never an address, and nothing a key could hide in.
#
# The background passes added in `.198` (wallet profiles, funding clusters)
# have exactly the failure this project keeps writing rules about: a pass that
# is off and a pass that is running and finding nothing look identical from
# outside, and /health is the only window into the running bot. These are the
# three tables whose emptiness makes a scorer say "not enough evidence", so a
# zero here is the answer to "why is that column a dash".
# `alert_intel` and `trades` joined the list when the pattern layer shipped,
# for the same reason: mining needs a population of moments that were FROZEN
# at the time they describe, and `alert_intel` is the only table that holds
# them. A pattern page showing nothing is either a miner that has not run or a
# store with nothing to mine, and those are completely different problems --
# this is the number that separates them, from the one window into the bot
# that does not need an admin token.
_INTEL_TABLES = ("wallet_profiles", "wallet_clusters", "wallet_relationships",
                 "alert_intel", "trades", "funding_edges", "patterns",
                 "pattern_observations")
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
    # Aggregates cached for minutes belong to the store they were read from.
    try:
        from . import deploy_store as _ds
        _ds.reset_caches()
    except Exception:                                        # noqa: BLE001
        pass
    _setup_done = False
    _setup_result = {}
    return setup()
