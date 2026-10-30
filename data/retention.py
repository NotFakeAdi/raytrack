"""What the store is allowed to keep.

Railway's 4.4GB volume reached 100%, and the owner saw "Tracking could not
be saved." SQLite cannot write to a full disk, so every write raised,
`repo.safe` turned each into its caller's default, and the failure surfaced
as a sentence about the one thing that was not broken.

Two tables had filled it, and NEITHER HAD ANY BOUND AT ALL:

    autonomous_checkpoints   1,951,558 rows, each with `snapshot` and
                             `changed` JSON blobs -- the bulk of 4.28GB
    learning_outcomes        2,692,808 rows

Both belonged to subsystems that have since been retired whole (the
autonomous engine and the learning layer), and both are now in
`schema.DROPPED_TABLES`, so `drop_retired_tables` removes them. The age
prunes that bounded them, the one-shot emergency drop and the batched
shadow-data clear went with them: nothing writes those tables any more,
and a DROP frees what a batched DELETE took a week of passes to.

`api_usage` was the obvious suspect and was wrong: 642,237 rows, and its
retention policy already existed. (It had never been CALLED, which is its
own bug and fixed in the same release -- see `app.py._reclaim_store_space`.)

So this module exists because "the table nobody bounded" is a category, not
an incident. Anything here is a table that grows once per event, forever,
with nothing deleting it -- and a new one gets its bound written here the
same day the table is created, not after the volume fills.

THE RULE THIS MODULE IS BUILT AROUND: a retention pass must never delete
the rows a reader depends on.
"""
from __future__ import annotations

import time

from . import engine
from .repo import safe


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


#: Forward-return rows kept per (chain, wallet): the newest by buy time.
#:
#: `buy_forward_returns` grows once per tracked-wallet buy, and a history
#: backfill can hand one wallet thousands of old buys at once (most with no
#: snapshot at all, since sampling began long after them). The wallet's
#: aggregate (`services/forward_returns.refresh_stats`) reads exactly this
#: many newest rows, so the cap can never remove a row the reader uses: the
#: two share this one constant. 300 is ten times the episode count the
#: signal ladder's top rung needs.
FORWARD_KEEP_PER_WALLET = 300

#: Wallets trimmed per retention pass. One grouped read finds them; each is
#: then one bounded DELETE.
FORWARD_WALLETS_PER_PASS = 200

#: An OPEN capture younger than this is still awaiting its re-check
#: (`forward_returns.CAPTURE_MAX_AGE`) and is never trimmed, whatever its
#: rank: a row with its measurement pending is not aged out.
FORWARD_OPEN_GRACE = 30 * 86400


@safe(0)
def prune_forward_returns(keep: int = FORWARD_KEEP_PER_WALLET,
                          wallets: int = FORWARD_WALLETS_PER_PASS) -> int:
    """Keep each wallet's newest `keep` forward-return rows.

    PER WALLET, NOT BY AGE. A plain age cut would take the whole record of a
    wallet that went quiet -- exactly the dormant wallet whose old buys are
    the evidence when it wakes. Dormant wallets are classified, never
    deleted, and neither is their evidence. The per-wallet aggregate in
    `wallet_forward_stats` is not touched: one row per wallet, and it was
    computed over these same newest rows.
    """
    now = int(time.time())
    keep = max(1, int(keep))
    over = engine.query(
        "SELECT chain, wallet FROM buy_forward_returns GROUP BY chain, wallet "
        "HAVING COUNT(*) > ? LIMIT ?", (keep, int(wallets))) or []
    removed = 0
    for r in over:
        # IN STEPS (.557): one DELETE of a wallet's whole excess held the
        # store's write lock 1-9 s a wallet (/health store_lock, 2026-10-28),
        # and the webhook's writes on the event loop waited behind it. The
        # keep-th newest row (the same buy_ts DESC, id DESC order) is the
        # edge; everything older than it goes FORWARD_DELETE_STEP at a time.
        edge = engine.one(
            "SELECT buy_ts, id FROM buy_forward_returns WHERE chain=? AND "
            "wallet=? ORDER BY buy_ts DESC, id DESC LIMIT 1 OFFSET ?",
            (r["chain"], r["wallet"], keep - 1))
        if not edge:
            continue
        for _ in range(FORWARD_DELETE_MAX_STEPS):
            n = engine.affected(
                "DELETE FROM buy_forward_returns WHERE id IN ("
                "SELECT id FROM buy_forward_returns WHERE chain=? AND wallet=? "
                "AND (buy_ts < ? OR (buy_ts = ? AND id < ?)) "
                "AND NOT (COALESCE(capture_state,'')='OPEN' AND buy_ts >= ?) "
                "LIMIT ?)",
                (r["chain"], r["wallet"], edge["buy_ts"], edge["buy_ts"],
                 edge["id"], now - FORWARD_OPEN_GRACE, FORWARD_DELETE_STEP))
            removed += n
            if n < FORWARD_DELETE_STEP:
                break
            time.sleep(0.05)        # the loop's writes get the lock between
    return removed


#: Rows per DELETE when a wallet's forward rows are trimmed, and a ceiling on
#: steps per wallet per pass (the rest go on the next pass).
FORWARD_DELETE_STEP = 200
FORWARD_DELETE_MAX_STEPS = 50


#: The ceilings for the operator and cleanup tables. Here, not in the
#: services that write them, because `data/` imports nothing from above it;
#: `services/operators.MAX_ROWS` and `wallet_cleanup.RUNS_KEEP` read these.
OPERATOR_MAX_ROWS = 20000
CLEANUP_RUNS_KEEP = 100


@safe(0)
def prune_operator_assignments(max_rows: int | None = None) -> int:
    """Keep `wallet_operators` under its ceiling, oldest assignments first.

    One row per grouped wallet, so it grows with the graph rather than per
    event -- but a graph is exactly the thing that can grow without anyone
    noticing, and this table is new. The derivation already removes rows
    for wallets no longer linked; this is the backstop. Dropping an
    assignment unlinks a wallet in the rankings until the next pass; it
    never touches the wallet.
    """
    if max_rows is None:
        max_rows = OPERATOR_MAX_ROWS
    n = int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_operators",
                          default=0) or 0)
    extra = n - int(max_rows)
    if extra <= 0:
        return 0
    # The exact oldest rows, by key -- not `computed_at <= cut`: a pass
    # stamps its whole batch with one timestamp, so a cut by time alone
    # could take every row written by the newest pass.
    rows = engine.query(
        "SELECT chain, wallet FROM wallet_operators "
        "ORDER BY computed_at ASC, chain, wallet LIMIT ?",
        (min(extra, 50000),)) or []
    for i in range(0, len(rows), 500):
        engine.executemany(
            "DELETE FROM wallet_operators WHERE chain=? AND wallet=?",
            [(r["chain"], r["wallet"]) for r in rows[i:i + 500]])
    return len(rows)


#: A candidate with no NEW winner in this long is dropped. `updated_at`
#: moves every time a further winner proposes it again, so this is "no
#: subsequent win in 14 days", not "14 days old".
CANDIDATE_STALE_S = 14 * 86400


@safe(0)
def prune_stale_candidates(now: int | None = None) -> int:
    """Delete PENDING and OFFERED candidates no winner has touched lately.

    Safe to delete rather than mark, unlike most of this store: a
    candidate row is DERIVED. The evidence it was built from -- the
    wallet's place among each winner's first buyers -- stays in
    `winner_buyers`, so a wallet that turns up early in another winner is
    proposed again with its whole history. PROMOTED rows are a decision
    somebody made and are kept; REJECTED rows go 14 days after the
    rejection (.396).

    NEVER A DORMANT WALLET'S ROW (the 2026-10-14 brief: "a bad dormant
    stays in dormant history and must NOT be deleted by any cleanup /
    retention / pruning"). `registry.known_dormant` decides, batched per
    chain like `prune_wallet_plays`; the rest go by key (SELECT, then
    DELETE by id -- Postgres has no DELETE ... LIMIT).

    The other bounds here are the dormant decision too, and need no
    exemption: `forward_returns` and `entry_outcomes` are capped per
    wallet, never by age, and are derived from `trades`, which no pass
    deletes; `wallet_plays` already skips dormant wallets.
    """
    import time as _time
    from . import registry
    cutoff = int(now or _time.time()) - CANDIDATE_STALE_S
    # Undecided and untouched by a new winner; or REJECTED on the dashboard
    # more than 14 days ago (.396). A rejected wallet early in another
    # winner after that is proposed again -- the evidence is kept, the
    # verdict on it is not.
    where = ("(state IN ('PENDING','OFFERED') AND updated_at < ?) OR "
             "(state = 'REJECTED' AND COALESCE(decided_at, updated_at) < ?)")
    rows = engine.query(
        f"SELECT id, chain, address FROM wallet_candidates WHERE {where}",
        (cutoff, cutoff)) or []
    by: dict = {}
    for r in rows:
        by.setdefault(r["chain"], set()).add(r["address"])
    dormant = set()
    for chain, ws in by.items():
        ws = sorted(ws)
        for i in range(0, len(ws), 500):
            part = ws[i:i + 500]
            # None = a dormant source could not be read: keep the batch.
            got = registry.dormant_among(chain, part)
            dormant |= {(chain, w) for w in (part if got is None else got)}
    ids = [r["id"] for r in rows
           if (r["chain"], r["address"]) not in dormant]
    for i in range(0, len(ids), 500):
        engine.executemany("DELETE FROM wallet_candidates WHERE id=?",
                           [(x,) for x in ids[i:i + 500]])
    return len(ids)


@safe(0)
def prune_cleanup_runs(keep: int | None = None) -> int:
    """Keep the newest cleanup runs. A run row is written per click; the
    per-wallet classification lives on `wallet_classes` (one row per
    wallet) and does not depend on old run rows."""
    if keep is None:
        keep = CLEANUP_RUNS_KEEP
    cut = engine.scalar(
        "SELECT id FROM wallet_cleanup_runs ORDER BY id DESC LIMIT 1 OFFSET ?",
        (int(keep),), default=None)
    if cut is None:
        return 0
    n = int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_cleanup_runs "
                          "WHERE id <= ?", (int(cut),), default=0) or 0)
    engine.execute("DELETE FROM wallet_cleanup_runs WHERE id <= ?",
                   (int(cut),), write=True)
    return n


#: `wallet_plays` grows per wallet x play: about 30 rows per /toptraders
#: walk and up to 50 per excavated winner. A backstop far above the pace
#: production writes at, not a working limit.
PLAYS_MAX_ROWS = 100000


@safe(0)
def prune_wallet_plays(max_rows: int | None = None) -> int:
    """Keep `wallet_plays` under its ceiling, oldest ORDINARY plays first.

    Never taken, whatever their age (a bound must not break a reader): a
    STRONG play, a winner's early buy (the excavation's evidence), any play
    of a wallet with two or more plays (a repeat trader -- the reason the
    table exists), and any play of a DORMANT wallet (section 21: dormant
    wallets are permanent, and so is the evidence about them). What can go
    is a one-off, not-strong top-trader row, which the run's own JSON in
    `discovery_runs` still holds.
    """
    from . import registry
    cap = PLAYS_MAX_ROWS if max_rows is None else int(max_rows)
    n = int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_plays",
                          default=0) or 0)
    extra = n - cap
    if extra <= 0:
        return 0
    rows = engine.query(
        "SELECT p.id, p.chain, p.wallet FROM wallet_plays p "
        "WHERE p.strong=0 AND p.role='trader' AND NOT EXISTS ("
        "SELECT 1 FROM wallet_plays q WHERE q.chain=p.chain "
        "AND q.wallet=p.wallet AND q.id<>p.id) "
        "ORDER BY p.updated_at ASC, p.id ASC LIMIT ?",
        (min(extra + 500, 20000),)) or []
    by: dict = {}
    for r in rows:
        by.setdefault(r["chain"], set()).add(r["wallet"])
    dormant = set()
    for chain, ws in by.items():
        ws = sorted(ws)
        for i in range(0, len(ws), 500):
            part = ws[i:i + 500]
            # None = a dormant source could not be read: a failed read is
            # not a finding that nobody is dormant, so the batch is kept.
            got = registry.dormant_among(chain, part)
            dormant |= {(chain, w) for w in (part if got is None else got)}
    ids = [r["id"] for r in rows
           if (r["chain"], r["wallet"]) not in dormant][:extra]
    for i in range(0, len(ids), 500):
        engine.executemany("DELETE FROM wallet_plays WHERE id=?",
                           [(x,) for x in ids[i:i + 500]])
    return len(ids)


#: Tokens whose stored candles are kept (`token_candles`), the most recently
#: fetched first. ~500 candles a fetch, so this bounds the table near a
#: million small rows. A pruned token loses its state row with its candles,
#: so a page still showing it queues it again -- the bound never leaves a
#: reader with a state that claims candles it no longer has.
CANDLE_TOKENS_KEEP = 1500


@safe(0)
def prune_token_candles(keep: int | None = None) -> int:
    """Keep the candles of the newest CANDLE_TOKENS_KEEP tokens. Returns the
    candle rows removed."""
    cap = CANDLE_TOKENS_KEEP if keep is None else int(keep)
    n = int(engine.scalar("SELECT COUNT(*) AS n FROM token_candle_state",
                          default=0) or 0)
    if n <= cap:
        return 0
    rows = engine.query(
        "SELECT chain, token FROM token_candle_state ORDER BY "
        "COALESCE(fetched_at, tried_at, 0) ASC, token ASC LIMIT ?",
        (min(n - cap, 2000),)) or []
    gone = 0
    for r in rows:
        gone += int(engine.scalar(
            "SELECT COUNT(*) AS n FROM token_candles WHERE chain=? AND "
            "token=?", (r["chain"], r["token"]), default=0) or 0)
        engine.execute("DELETE FROM token_candles WHERE chain=? AND token=?",
                       (r["chain"], r["token"]), write=True)
        engine.execute("DELETE FROM token_candle_state WHERE chain=? AND "
                       "token=?", (r["chain"], r["token"]), write=True)
    return gone


#: How long a good-wallet roster change is kept. The roster itself is one
#: row per good wallet and needs no bound; its event log grows per change.
ROSTER_EVENTS_KEEP_S = 180 * 86400


@safe(0)
def prune_roster_events(now: int | None = None) -> int:
    """Delete `wallet_roster_events` older than ROSTER_EVENTS_KEEP_S.

    Only the CHANGE LOG goes: the roster row, the wallet, its verdict and
    every trade stay, so a dormant wallet loses nothing by this. A change
    still unannounced after six months goes too -- a card about it would
    be news about last season, not an update.

    The OWNER's manual removals and add-backs (`kind` 'manual', master
    prompt 6.2) are KEPT: they are the record of who changed membership,
    when and why, bounded by the owner's own clicks."""
    import time as _time
    cutoff = int(now or _time.time()) - ROSTER_EVENTS_KEEP_S
    where = "ts < ? AND (kind IS NULL OR kind <> 'manual')"
    n = int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_roster_events "
                          f"WHERE {where}", (cutoff,), default=0) or 0)
    if n:
        engine.execute(f"DELETE FROM wallet_roster_events WHERE {where}",
                       (cutoff,), write=True)
    return n


#: Entry outcomes kept per (chain, wallet): the newest by entry time. One
#: row per position a tracked wallet opened; a busy wallet opens dozens a
#: day. The dashboard and the daily snapshot read a wallet's recent
#: entries, never its whole life.
ENTRY_OUTCOMES_KEEP_PER_WALLET = 500

#: Wallets trimmed per pass; each is one bounded DELETE.
ENTRY_OUTCOMES_WALLETS_PER_PASS = 200


@safe(0)
def prune_entry_outcomes(keep: int = ENTRY_OUTCOMES_KEEP_PER_WALLET,
                         wallets: int = ENTRY_OUTCOMES_WALLETS_PER_PASS) -> int:
    """Keep each wallet's newest `keep` `tracked_entry_outcomes` rows, and
    NEVER an open one whatever its rank: a position still held is still
    being sampled and may still cross a rung, and a row with a measurement
    pending is not aged out (the rule `prune_forward_returns` follows).

    `token_performance_snapshots` is NOT bounded here, deliberately. The
    entry sampler (`watch_passes.entry_snapshot_pass`) makes it grow faster
    -- up to ~288 rows per young token per day -- and it was already
    unbounded; a safe bound must keep what its readers use: forward
    returns' 27h after each buy and MAX to the close within 30 days, the
    wallet evaluator's MAX since the first buy, the ledger's newest row and
    this sampler's range since each entry's last reading. Thinning old rows
    to a daily max/min/last per token would keep all of them; until that
    is written, nothing is deleted."""
    from .entry_outcomes import OPEN_STATES
    over = engine.query(
        "SELECT chain, wallet FROM tracked_entry_outcomes "
        "GROUP BY chain, wallet HAVING COUNT(*) > ? LIMIT ?",
        (int(keep), int(wallets))) or []
    marks = ",".join("?" for _ in OPEN_STATES)
    removed = 0
    for r in over:
        removed += engine.affected(
            "DELETE FROM tracked_entry_outcomes WHERE chain=? AND wallet=? "
            f"AND state NOT IN ({marks}) "
            "AND id NOT IN (SELECT id FROM tracked_entry_outcomes "
            "WHERE chain=? AND wallet=? ORDER BY entry_ts DESC, id DESC "
            "LIMIT ?)",
            (r["chain"], r["wallet"], *OPEN_STATES, r["chain"], r["wallet"],
             int(keep)))
    return removed


#: How long a tracked-wallet card that was NOT delivered is kept.
TRACKED_ALERTS_UNSENT_KEEP_S = 180 * 86400


@safe(0)
def prune_tracked_alerts(now: int | None = None) -> int:
    """Delete SUPPRESSED and FAILED `tracked_alerts` rows older than
    TRACKED_ALERTS_UNSENT_KEEP_S. SENT rows are KEPT: each is the message a
    later follow-up replies to (`tracked_alerts.anchor` / `rooms_for`) and
    the room's history on the dashboard. A reason a card was not sent half
    a year ago explains nothing about today."""
    cutoff = int(now or time.time()) - TRACKED_ALERTS_UNSENT_KEEP_S
    return int(engine.affected(
        "DELETE FROM tracked_alerts WHERE state IN ('SUPPRESSED','FAILED') "
        "AND created_at < ?", (cutoff,)) or 0)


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
    so there is no marker to keep in step. It can only ever take a table a
    retired subsystem left behind, which is why it may also run first on a
    FULL volume (`app._reclaim_store_space`) where nothing else can.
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


#: The relationship kinds drawn from funding, removed with the funding
#: tables (owner, 2026-10-30: "remove funding links ... completely").
FUNDING_KINDS = ("shared_funder", "recurring_funding", "funding_cluster",
                 "funded_group")
#: The funding passes' cursors in `pattern_cursors`, gone with them.
FUNDING_CURSORS = ("relations:funding", "funding:flags")
#: The tracked-alert kinds only token transfers raised (moved out, airdrop,
#: mint): their history rows go with them.
TRANSFER_ALERT_KINDS = ("transfer_out", "airdrop", "mint")
#: Rows deleted per statement, so no one DELETE holds the store's lock long.
PURGE_STEP = 2000


def purge_funding_relationships() -> int:
    """Delete what funding left in the tables that stay: relationship rows
    of a funding kind, the funding passes' cursors, and each wallet's stored
    `funder`. In steps, a short hold each. Idempotent: once they are gone it
    finds nothing."""
    marks = ",".join("?" for _ in FUNDING_KINDS)
    n = 0
    try:
        while True:
            # By the primary key (no rowid on Postgres); SELECT then DELETE,
            # as Postgres has no DELETE ... LIMIT.
            rows = engine.query(
                f"SELECT chain, wallet_a, wallet_b, kind FROM wallet_relationships "
                f"WHERE kind IN ({marks}) LIMIT ?", (*FUNDING_KINDS, PURGE_STEP)) or []
            if not rows:
                break
            engine.executemany(
                "DELETE FROM wallet_relationships WHERE chain=? AND wallet_a=? "
                "AND wallet_b=? AND kind=?",
                [(r["chain"], r["wallet_a"], r["wallet_b"], r["kind"]) for r in rows])
            n += len(rows)
            if len(rows) < PURGE_STEP:
                break
        engine.execute(
            "DELETE FROM pattern_cursors WHERE job IN ("
            + ",".join("?" for _ in FUNDING_CURSORS) + ")",
            FUNDING_CURSORS, write=True)
    except Exception as e:                                   # noqa: BLE001
        print("[retention] funding relationships", type(e).__name__,
              str(e)[:120])
    try:
        while True:
            rows = engine.query(
                "SELECT id FROM tracked_alerts WHERE kind IN ("
                + ",".join("?" for _ in TRANSFER_ALERT_KINDS) + ") LIMIT ?",
                (*TRANSFER_ALERT_KINDS, PURGE_STEP)) or []
            if not rows:
                break
            engine.executemany("DELETE FROM tracked_alerts WHERE id=?",
                               [(r["id"],) for r in rows])
            n += len(rows)
            if len(rows) < PURGE_STEP:
                break
    except Exception as e:                                   # noqa: BLE001
        print("[retention] transfer alerts", type(e).__name__, str(e)[:120])
    # The column left `schema.TABLES` with the rest; a store built before
    # keeps it, so its values are cleared here (no DROP COLUMN: that
    # rewrites the whole table on a volume that just ran out of room). A
    # store built after has no such column, which is the except.
    try:
        while True:
            rows = engine.query(
                "SELECT chain, address FROM wallets WHERE funder IS NOT NULL "
                "LIMIT ?", (PURGE_STEP,)) or []
            if not rows:
                break
            engine.executemany(
                "UPDATE wallets SET funder=NULL WHERE chain=? AND address=?",
                [(r["chain"], r["address"]) for r in rows])
            n += len(rows)
            if len(rows) < PURGE_STEP:
                break
    except Exception:                                        # noqa: BLE001
        pass
    return n


def run_all() -> dict:
    """Every retention policy, once. What the worker calls.

    Returns what it removed rather than nothing, so /health and the logs can
    show the pass ran and found nothing -- "off" and "on and finding
    nothing" look identical from outside and are different problems.
    """
    from . import usage
    # The table drop FIRST. On a full volume a DELETE cannot run (it is a
    # transaction and needs journal room) while a DROP unlinks a page tree
    # and frees pages for everything after it -- which is what the retired
    # `emergency_drop_checkpoints` did by hand, once.
    return {"retired_tables": drop_retired_tables(),
            "retired_indexes": drop_retired_indexes(),
            "funding_relationships": purge_funding_relationships(),
            "api_usage": usage.prune(),
            "expired_cache": prune_expired_cache(),
            "forward_returns": prune_forward_returns(),
            "operator_assignments": prune_operator_assignments(),
            "cleanup_runs": prune_cleanup_runs(),
            "stale_candidates": prune_stale_candidates(),
            "wallet_plays": prune_wallet_plays(),
            "roster_events": prune_roster_events(),
            # Tracked follow-ups: entries newest-500 a wallet (never an
            # open one), undelivered cards after 180 days (SENT kept: they
            # are thread anchors). `wallet_perf_daily` is kept whole -- it
            # grows wallets x days, never per event.
            "entry_outcomes": prune_entry_outcomes(),
            "tracked_alerts": prune_tracked_alerts(),
            # Stored candles for wallets' positions: the newest-fetched
            # CANDLE_TOKENS_KEEP tokens.
            "token_candles": prune_token_candles(),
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

#: Pages one `incremental_vacuum` step frees under the store's lock (1 MB at
#: 4 KB pages), and the pause between steps OUTSIDE it -- `threading.RLock`
#: is not fair, and a thread that lets go and takes it straight back can
#: keep the waiting event loop out for the whole pass (`db.STEP_PAUSE_S`).
RECLAIM_STEP_PAGES = 256
STEP_PAUSE_S = 0.002


def _page_count(cur) -> int | None:
    """The file's size in pages, read on the cursor holding the lock."""
    row = cur.execute("PRAGMA page_count").fetchone()
    if row is None:
        return None
    v = row[0] if not isinstance(row, dict) else next(iter(row.values()))
    return None if v is None else int(v)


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
    # A STEP of pages per hold of the store's lock (`RECLAIM_STEP_PAGES`),
    # the lock let go between steps: this runs in a thread now (`offloop`,
    # 2026-10-21), and 64 MB in one pragma under the one lock was the
    # webhook's every store call waiting for all of it, thread or not.
    #
    # MEASURED PER HOLD. The freelist read before the first step and after
    # the last is no measure once the lock is let go between steps: the
    # loop's inserts reuse free pages in between (the report grew by them
    # -- MB "returned to the volume" that never left the file) and its
    # deletes add some (the report shrank, to 0). Nothing else writes while
    # one hold lasts, so the file's own page count either side of each step
    # is exactly what that step handed back (the review, 2026-10-21).
    left, freed = pages, 0
    while left > 0:
        n = min(left, RECLAIM_STEP_PAGES)
        # FETCHED, NOT JUST EXECUTED, and this is the whole trick. SQLite
        # frees ONE page per step of this pragma, so `cur.execute` on its
        # own returns a prepared statement nobody drove and the file does
        # not move -- it looks like a working call that reclaims nothing.
        # Measured: 1052 free pages, execute() alone left 1052, the same
        # statement with fetchall() left 52.
        with engine.cursor(write=True) as cur:
            if cur is None:
                break                   # what the steps so far freed stands
            before = _page_count(cur)
            cur.execute(f"PRAGMA incremental_vacuum({n})").fetchall()
            after = _page_count(cur)
        # `is None`, never `or`: a page count is never 0 on a real file, but
        # an unread one must not be read as one.
        if before is not None and after is not None:
            freed += max(0, before - after)
        left -= n
        if left:
            time.sleep(STEP_PAUSE_S)
    got = round(freed * size / 1048576, 1)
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
        # a deadlock only a DROP (`drop_retired_tables`) can escape.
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
