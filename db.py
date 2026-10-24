"""SQLite state: dedup, cluster windows, cooldowns, positions, follow-ups."""
import sqlite3, time, threading
from contextlib import contextmanager
from config import DB_PATH

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  sig TEXT NOT NULL, wallet TEXT NOT NULL, mint TEXT NOT NULL,
  side TEXT NOT NULL, sol REAL NOT NULL, ts INTEGER NOT NULL,
  PRIMARY KEY (sig, wallet, mint)
);
CREATE INDEX IF NOT EXISTS ix_events_mint_ts ON events(mint, ts);
CREATE INDEX IF NOT EXISTS ix_events_wallet_mint ON events(wallet, mint);
CREATE TABLE IF NOT EXISTS alerts (
  mint TEXT NOT NULL, kind TEXT NOT NULL, ts INTEGER NOT NULL,
  wallets INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_alerts_mint_ts ON alerts(mint, ts);
CREATE TABLE IF NOT EXISTS seen (sig TEXT PRIMARY KEY, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS first_seen (mint TEXT PRIMARY KEY, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS followups (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mint TEXT NOT NULL, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
  kind TEXT NOT NULL, symbol TEXT, wallet TEXT,
  price0 REAL, mcap0 REAL, sol_spent REAL, usd_spent REAL, read0 REAL,
  created_ts INTEGER NOT NULL, due_ts INTEGER NOT NULL,
  done INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_followups_due ON followups(done, due_ts);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id INTEGER NOT NULL, user_id INTEGER, entity TEXT, type TEXT NOT NULL,
  subscription TEXT, subscription_version INTEGER, event_id TEXT NOT NULL,
  created_at INTEGER NOT NULL, sent_at INTEGER, suppressed_at INTEGER,
  suppression_reason TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_notifications_event
  ON notifications(chat_id, event_id);
CREATE INDEX IF NOT EXISTS ix_notifications_created ON notifications(created_at);
"""

# Columns added after the first release; ALTER is a no-op when present.
MIGRATIONS = [
    "ALTER TABLE events ADD COLUMN qty REAL DEFAULT 0",
    "ALTER TABLE events ADD COLUMN venue TEXT",
    # A follow-up lifecycle, replacing the single `done` flag.
    #
    # `done` could only say "the worker reached this row", and the worker set
    # it in a finally -- so a Telegram timeout, a 429, or any exception marked
    # the follow-up complete and it was never retried. Worse, commands.tg
    # RETURNS {"ok": false} rather than raising, so a refusal did not even
    # reach the except: the update vanished with no log line at all.
    # Demonstrated 2026-09-08 by running the worker's own pattern against a
    # failing send -- one scheduled, zero pending, zero due, no retry.
    "ALTER TABLE followups ADD COLUMN status TEXT DEFAULT 'pending'",
    "ALTER TABLE followups ADD COLUMN attempts INTEGER DEFAULT 0",
    "ALTER TABLE followups ADD COLUMN last_attempt_ts INTEGER",
    "ALTER TABLE followups ADD COLUMN next_try_ts INTEGER",
    "ALTER TABLE followups ADD COLUMN last_error TEXT",
    "ALTER TABLE followups ADD COLUMN sent_ts INTEGER",
    # The buy's DOLLAR size (`flows.value_leg`), beside `sol_spent`. The
    # follow-up's "Followed" row sized itself from `sol_spent` alone, which
    # is the leg's NATIVE side: a USDC-paid buy stored the fee plus ATA rent
    # (~0.002 SOL) and printed "Followed +<$1 · on 0.00205 SOL" for a
    # $14,000 position. NULL = not measured (rows from before this column).
    # In SCHEMA too, so a store built from SCHEMA alone can still insert.
    "ALTER TABLE followups ADD COLUMN usd_spent REAL",
    # The market READING at the alert, beside the base it was stored with
    # (`price0`, the buy's own fill when it was credible). The follow-up
    # compares a fill with a fresh reading only when the reading at the
    # alert described that fill (`alerts.followup_card`): on a `.479` buy
    # the index read another pool, the worker re-read the same pool an hour
    # later, and a token that had not moved read "RUGGED ▼ 63%". NULL =
    # rows from before this column, judged as they always were.
    "ALTER TABLE followups ADD COLUMN read0 REAL",
]


_shared: sqlite3.Connection | None = None


@contextmanager
def conn():
    """One connection, reused, under the module lock.

    Measured four ways on the same inserts: a fresh connection per call costs
    1.87ms, and the write-ahead log makes that WORSE (2.83ms) because every new
    connection has to attach the log. Reusing one connection with the log on is
    0.03ms -- sixty times cheaper than where this started, and every webhook
    event does at least one write.

    check_same_thread is off because the only thing making these calls safe to
    share is the lock every caller already holds, not the thread they happen to
    be on.
    """
    global _shared
    if _shared is None:
        _shared = sqlite3.connect(DB_PATH, timeout=15, check_same_thread=False)
        _shared.row_factory = sqlite3.Row
        # auto_vacuum FIRST, before the journal mode -- the order data/engine.py
        # learned. On a fresh file it takes effect at once; on an existing one
        # it is recorded and takes effect after the one-time VACUUM in
        # `reclaim()`. Without it `prune()` deleted a week of rows every pass
        # and the file never gave a byte back.
        for pragma in ("PRAGMA auto_vacuum=INCREMENTAL",
                       "PRAGMA journal_mode=WAL", "PRAGMA synchronous=NORMAL"):
            try:
                _shared.execute(pragma)
            except sqlite3.Error as e:
                print("[db]", pragma, "failed:", e)
    try:
        yield _shared
        _shared.commit()
    except Exception:
        try:
            _shared.rollback()
        except sqlite3.Error:
            pass
        raise


def close() -> None:
    """Let go of the file on the way down.

    Under the lock: `prune` and `reclaim` run in a thread the shutdown does
    not wait for, and closing the shared connection under a step in flight
    would pull it from under that thread. A step is short; this waits it out.
    """
    global _shared, _closing
    with _lock:
        # Set under the lock, read by `_step` under it: a pass mid-walk stops
        # at its next step instead of calling conn(), which would reopen the
        # file during the shutdown and never close it (the review).
        _closing = True
        if _shared is not None:
            try:
                _shared.commit()
                _shared.close()
            except sqlite3.Error:
                pass
            _shared = None


#: Set by `close()`: the stepped passes (`prune`, `reclaim`) stop.
_closing = False


@contextmanager
def _step():
    """`_lock` and the connection for ONE step of a stepped pass, or None
    once `close()` has run -- checked under the lock, BEFORE `conn()`."""
    with _lock:
        if _closing:
            yield None
            return
        with conn() as c:
            yield c


def reset_for_tests(path: str):
    """Point the module at a fresh database and forget the cached connection.

    Without this, setting DB_PATH does nothing: conn() caches `_shared` on
    first use, so every test after the first keeps writing to the first test's
    file and their row counts contaminate each other. Found when three
    follow-up tests each saw the others' rows.

    Mirrors data/engine.py :: reset_for_tests, deliberately -- two stores with
    two different testing idioms is one more thing to get wrong.
    """
    global _shared, DB_PATH, _closing
    if _shared is not None:
        try:
            _shared.close()
        except Exception:
            pass
        _shared = None
    DB_PATH = path
    _closing = False
    init()


def init():
    with _lock, conn() as c:
        c.executescript(SCHEMA)
        for stmt in MIGRATIONS:
            try:
                c.execute(stmt)
            except sqlite3.OperationalError:
                pass                      # already applied


def mark_seen(sig: str) -> bool:
    """True if this signature is new (we should process it)."""
    with _lock, conn() as c:
        try:
            c.execute("INSERT INTO seen(sig, ts) VALUES(?,?)", (sig, int(time.time())))
            return True
        except sqlite3.IntegrityError:
            return False


def record(sig, wallet, mint, side, sol, ts, qty=0.0, venue=None):
    with _lock, conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO events(sig,wallet,mint,side,sol,ts,qty,venue) "
            "VALUES(?,?,?,?,?,?,?,?)", (sig, wallet, mint, side, sol, ts, qty, venue))
        c.execute("INSERT OR IGNORE INTO first_seen(mint, ts) VALUES(?,?)", (mint, ts))


def first_seen(mint: str):
    with _lock, conn() as c:
        r = c.execute("SELECT ts FROM first_seen WHERE mint=?", (mint,)).fetchone()
    return r["ts"] if r else None


def position(wallet: str, mint: str) -> dict:
    """What we have observed this wallet do in this token.

    Only counts trades seen since the bot started, so it is a running view of
    the position rather than the wallet's full history.
    """
    with _lock, conn() as c:
        rows = c.execute(
            "SELECT side, SUM(sol) sol, SUM(qty) qty, COUNT(*) n "
            "FROM events WHERE wallet=? AND mint=? GROUP BY side",
            (wallet, mint)).fetchall()
    out = {"buy_sol": 0.0, "sell_sol": 0.0, "buy_qty": 0.0, "sell_qty": 0.0,
           "buys": 0, "sells": 0}
    for r in rows:
        if r["side"] == "buy":
            out.update(buy_sol=r["sol"] or 0, buy_qty=r["qty"] or 0, buys=r["n"])
        else:
            out.update(sell_sol=r["sol"] or 0, sell_qty=r["qty"] or 0, sells=r["n"])
    out["held_qty"] = max(0.0, out["buy_qty"] - out["sell_qty"])
    out["avg_cost_sol"] = (out["buy_sol"] / out["buy_qty"]) if out["buy_qty"] else 0.0
    out["sold_pct"] = (100 * out["sell_qty"] / out["buy_qty"]) if out["buy_qty"] else 0.0
    out["realized_sol"] = out["sell_sol"] - (out["avg_cost_sol"] * out["sell_qty"])
    return out


# `cluster_for` lived here: the CONVICTION cluster's buyers, summed in SOL
# from this log. A buy paid in USDC (or in wSOL the wallet already held) is
# 0 SOL here, so it fell under the floor or read as $0, and linked wallets
# counted as independent. `services/confluence` reads `trades` in USD now.


def last_alert(mint: str):
    with _lock, conn() as c:
        r = c.execute("SELECT kind, ts, wallets FROM alerts WHERE mint=? "
                      "ORDER BY ts DESC LIMIT 1", (mint,)).fetchone()
    return dict(r) if r else None


def log_alert(mint: str, kind: str, wallets: int = 0):
    with _lock, conn() as c:
        c.execute("INSERT INTO alerts(mint,kind,ts,wallets) VALUES(?,?,?,?)",
                  (mint, kind, int(time.time()), wallets))


# --- follow-ups -------------------------------------------------------------

def schedule_followup(mint, chat_id, message_id, kind, symbol, wallet,
                      price0, mcap0, sol_spent, delay_min, usd_spent=None,
                      read0=None):
    """`usd_spent` is the buy's dollar size, or None when nobody could price
    it -- never 0 for unknown (the card then says "buy size unpriced").
    `read0` is the market reading at the alert (`alerts.followup_basis`)."""
    now = int(time.time())
    with _lock, conn() as c:
        c.execute(
            "INSERT INTO followups(mint,chat_id,message_id,kind,symbol,wallet,"
            "price0,mcap0,sol_spent,usd_spent,read0,created_ts,due_ts) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (mint, chat_id, message_id, kind, symbol, wallet, price0, mcap0,
             sol_spent, usd_spent, read0, now, now + delay_min * 60))


# How many times a follow-up may be attempted, and how long to wait between
# tries. Bounded exponential: a Telegram outage must not become an infinite
# retry loop, and a transient blip must not lose the update. Five attempts span
# about an hour, which is longer than any Telegram incident this bot has seen.
MAX_ATTEMPTS = 5
BACKOFF_SEC = (60, 180, 420, 960, 1800)

# Errors that will never succeed on a retry. Retrying these spends the budget
# on an update that was never deliverable: the chat is gone, or the bot was
# removed from it.
PERMANENT = ("chat not found", "bot was blocked", "user is deactivated",
             "bot was kicked", "have no rights", "chat_id is empty",
             "message to reply not found", "topic_closed",
             "not enough rights")


def is_permanent(error) -> bool:
    """Would retrying this ever work?"""
    text = str(error or "").lower()
    return any(p in text for p in PERMANENT)


def claim_followups(limit: int = 20):
    """Take the due follow-ups and mark them in flight, atomically.

    CLAIMED rather than merely selected, so two workers -- or one worker and
    the restart of another -- cannot both send the same update. The claim runs
    inside the same lock and connection as the read, so there is no window
    between seeing a row and owning it.
    """
    now = int(time.time())
    with _lock, conn() as c:
        # done=0 is what makes a row open. An unexpected status must not
        # hide it: a row nobody can claim and nobody counts is a lost update
        # that looks like a delivered one.
        rows = c.execute(
            "SELECT * FROM followups WHERE done=0 "
            "AND (status IS NULL OR status <> 'sending') "
            "AND due_ts<=? AND (next_try_ts IS NULL OR next_try_ts<=?) "
            "ORDER BY due_ts LIMIT ?", (now, now, limit)).fetchall()
        got = [dict(r) for r in rows]
        for r in got:
            c.execute(
                "UPDATE followups SET status='sending', attempts=attempts+1, "
                "last_attempt_ts=? WHERE id=? AND done=0 "
                "AND (status IS NULL OR status <> 'sending')",
                (now, r["id"]))
            r["attempts"] = (r.get("attempts") or 0) + 1
    return got


def followup_sent(fid: int):
    """It actually reached Telegram. The ONLY thing that closes one as done."""
    now = int(time.time())
    with _lock, conn() as c:
        c.execute("UPDATE followups SET done=1, status='sent', sent_ts=? "
                  "WHERE id=?", (now, fid))


def open_followups(limit: int = 200):
    """Every follow-up still owed, regardless of when it falls due.

    Distinct from `due_followups`, which answers "what should be sent now".
    This answers "what is still outstanding at all", which is the question the
    untracked drain has to ask: a row queued for six hours' time is exactly as
    unwanted as one queued for a minute ago, and waiting until it comes due to
    discover that means interrupting somebody first.
    """
    with _lock, conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, chat_id, mint, kind, due_ts, created_ts FROM followups "
            "WHERE done=0 ORDER BY due_ts LIMIT ?", (limit,)).fetchall()]


def followup_untracked(fid: int) -> None:
    """Close one that nobody subscribed to. Terminal, and NOT a failure.

    A row queued before tracking existed, or by a room that has since stopped
    tracking, must not send -- but it is not an error either, and filing it as
    `failed` would show up in /health as a delivery problem and send somebody
    looking for a bug that is not there.

    The row is kept. `sent_ts` stays NULL and `status` says exactly why it
    ended, so "how many follow-ups did the tracking change stop" is a question
    the data can still answer.
    """
    with _lock, conn() as c:
        c.execute("UPDATE followups SET done=1, status='untracked' WHERE id=?",
                  (fid,))


def followup_failed(fid: int, error, attempts: int = 0) -> str:
    """It did not send. Schedule a retry, or give up loudly.

    Giving up sets status='failed' and done=1 so it stops being selected, but
    `last_error` and `attempts` stay on the row -- a lost update is countable
    in /health rather than indistinguishable from a delivered one, which is
    exactly what a single `done` flag could not express.
    """
    now = int(time.time())
    text = str(error or "")[:300]
    permanent = is_permanent(text)
    give_up = permanent or attempts >= MAX_ATTEMPTS
    delay = BACKOFF_SEC[min(max(0, attempts - 1), len(BACKOFF_SEC) - 1)]
    with _lock, conn() as c:
        if give_up:
            c.execute(
                "UPDATE followups SET done=1, status=?, last_error=? WHERE id=?",
                ("permanent" if permanent else "failed", text, fid))
        else:
            c.execute(
                "UPDATE followups SET status='retrying', next_try_ts=?, "
                "last_error=? WHERE id=?", (now + delay, text, fid))
    return "given_up" if give_up else "retrying"


def recover_followups(older_than: int = 900) -> int:
    """Put anything stuck in 'sending' back into the queue.

    A worker killed mid-send -- a Railway restart is the ordinary case -- leaves
    the row claimed forever, and a claimed row is never picked up again. This
    is what makes a restart safe rather than a slow leak of lost updates.
    """
    cutoff = int(time.time()) - older_than
    with _lock, conn() as c:
        cur = c.execute(
            "UPDATE followups SET status='retrying' WHERE done=0 AND "
            "status='sending' AND (last_attempt_ts IS NULL OR "
            # Inclusive. With an exclusive `<`, older_than=0 recovers nothing
            # -- the row was claimed at exactly `now` -- so the one call an
            # operator would reach for to force recovery is the one that does
            # nothing. Found by a test asking for exactly that.
            "last_attempt_ts <= ?)", (cutoff,))
        return cur.rowcount or 0


def due_followups(limit: int = 20):
    """Read-only view of what is due. A worker uses claim_followups."""
    now = int(time.time())
    with _lock, conn() as c:
        rows = c.execute(
            "SELECT * FROM followups WHERE done=0 "
            "AND (status IS NULL OR status <> 'sending') AND due_ts<=? "
            "AND (next_try_ts IS NULL OR next_try_ts<=?) "
            "ORDER BY due_ts LIMIT ?", (now, now, limit)).fetchall()
    return [dict(r) for r in rows]


def close_followup(fid: int):
    """Deprecated: use followup_sent or followup_failed.

    Kept so nothing calling it breaks, but it records that the outcome was NOT
    observed rather than claiming the update was delivered.
    """
    with _lock, conn() as c:
        c.execute("UPDATE followups SET done=1, status='closed' WHERE id=?",
                  (fid,))


def pending_followups() -> int:
    with _lock, conn() as c:
        # Every open row, whatever its status. This and followup_health used
        # to disagree about NULL -- the display called it pending, the SQL
        # excluded it -- so /health could show a row the counter denied.
        return c.execute(
            "SELECT COUNT(*) n FROM followups WHERE done=0").fetchone()["n"]


def followup_health() -> dict:
    """What /health reports. A lost update has to be countable."""
    with _lock, conn() as c:
        # Lifetime counts, and OPEN counts, from two queries.
        #
        # Deriving "pending" from a GROUP BY over every row was wrong the
        # moment it met production: follow-ups closed before this lifecycle
        # existed have done=1 and picked up status='pending' from the column
        # default, so /health reported 447 pending beside an oldest-due of
        # None -- two numbers that cannot both be true. Anything still OPEN is
        # a done=0 question and has to be asked as one.
        lifetime = c.execute("SELECT status, COUNT(*) n FROM followups "
                             "GROUP BY status").fetchall()
        live = c.execute("SELECT status, COUNT(*) n FROM followups "
                         "WHERE done=0 GROUP BY status").fetchall()
        oldest = c.execute(
            "SELECT MIN(due_ts) t FROM followups WHERE done=0 AND "
            "(status IS NULL OR status <> 'sending')").fetchone()["t"]
        failed = c.execute(
            "SELECT COUNT(*) n FROM followups WHERE status IN "
            "('failed','permanent')").fetchone()["n"]
    by = {(r["status"] or "pending"): r["n"] for r in lifetime}
    open_by = {(r["status"] or "pending"): r["n"] for r in live}
    # Pending is "open and not in flight", counted from the open rows rather
    # than from a list of known status names -- a status nobody anticipated
    # still shows up as work outstanding instead of disappearing.
    in_flight = open_by.get("sending", 0)
    return {"by_status": by,
            "open_by_status": open_by,
            "pending": sum(open_by.values()) - in_flight,
            "in_flight": in_flight,
            "failed": failed,
            # Closed because nobody subscribed, which is a policy outcome and
            # NOT a delivery failure -- named on its own line so it cannot be
            # read as one. `failed` above deliberately does not include it.
            "stopped_untracked": by.get("untracked", 0),
            "oldest_due_ts": oldest}


#: Rows one prune STEP may look at while it holds `_lock`. That lock is
#: taken by every webhook event (`mark_seen`, `record`), and the old prune
#: was one DELETE per table under it: `events` and `seen` have no index on
#: `ts`, so each was a scan of the whole table -- 11-13 s holding the event
#: loop after every boot on production (a 489 MB file read cold; the loop
#: watchdog, 2026-10-21). A step is a rowid RANGE: an index seek of at most
#: this many rows, whatever the table's size. Measured on a seeded 652 MB
#: file: the old prune held the lock 12.5-19.9 s (46 s from a thread, with
#: the loop's `mark_seen` waiting all of it); 500-row steps held it 8 ms
#: median, 128 ms p95 -- each deleted row touches three random-keyed
#: indexes -- so 250.
PRUNE_STEP_ROWS = 250

#: Steps per table per pass. A backlog (a long downtime) is cleared over
#: several passes, never in one sitting.
PRUNE_MAX_STEPS = 400

#: Between two steps, OUTSIDE the lock. `threading.Lock` is not fair: a
#: thread that lets go and takes it straight back can keep a waiting event
#: loop out for the whole pass, which would be the old stall in a thread.
STEP_PAUSE_S = 0.002

#: (table, its time column, the rest of the DELETE's condition).
_PRUNED = (("events", "ts", ""), ("seen", "ts", ""), ("alerts", "ts", ""),
           ("followups", "created_ts", "done=1 AND "))


def prune(days: int = 7, *, step: int = PRUNE_STEP_ROWS,
          max_steps: int = PRUNE_MAX_STEPS) -> dict:
    """Delete what is older than `days`, a rowid step at a time, `_lock`
    held per step only. Returns the rows removed per table.

    Each table is walked from its OLDEST rowid and the walk stops at the
    first step whose rows are all newer than the cutoff: rows arrive in time
    order, so everything after it is newer still -- a pass with nothing to
    delete is one step per table, not a scan. A late row carrying an old
    time (a redelivered webhook) goes once the walk reaches it, at most one
    retention period late, never early. The worker runs this in a thread.
    """
    cutoff = int(time.time()) - days * 86400
    return {table: _prune_table(table, col, extra, cutoff, max(1, int(step)),
                                int(max_steps))
            for table, col, extra in _PRUNED}


def _prune_table(table: str, col: str, extra: str, cutoff: int, step: int,
                 max_steps: int) -> int:
    removed = steps = 0
    with _step() as c:
        if c is None:
            return removed
        lo = c.execute(f"SELECT MIN(rowid) FROM {table}").fetchone()[0]
    while lo is not None and steps < max_steps:
        if steps:
            time.sleep(STEP_PAUSE_S)
        steps += 1
        hi = lo + step
        with _step() as c:
            if c is None:
                break
            # The step's oldest time BEFORE the delete: after it, every row
            # left is new by construction and would end the walk early.
            oldest = c.execute(f"SELECT MIN({col}) FROM {table} "
                               f"WHERE rowid>=? AND rowid<?", (lo, hi)).fetchone()[0]
            if oldest is not None and oldest >= cutoff:
                break
            if oldest is not None:
                n = c.execute(f"DELETE FROM {table} WHERE rowid>=? AND rowid<? "
                              f"AND {extra}{col}<?", (lo, hi, cutoff)).rowcount
                removed += max(0, n or 0)
            lo = c.execute(f"SELECT MIN(rowid) FROM {table} WHERE rowid>=?",
                           (hi,)).fetchone()[0]
    return removed


#: MB handed back per `reclaim()` pass. Bounded for the same reason as
#: data/retention.RECLAIM_MB_PER_PASS: the pragma holds this module's ONE
#: lock while it runs, and every webhook event takes that lock for dedup.
RECLAIM_MB_PER_PASS = 32

#: Pages one incremental step frees while it holds `_lock` (1 MB at 4 KB
#: pages). The pass's 32 MB was one pragma under one lock: in a thread
#: that is still the webhook's dedup waiting for all of it.
RECLAIM_STEP_PAGES = 256

#: Free space that justifies the one-time rebuild into INCREMENTAL mode.
#: Below it a VACUUM costs more pause than it saves bytes.
REBUILD_MIN_FREE_MB = 16


def disk() -> dict:
    """The legacy file's size, its free pages and its vacuum mode.

    /health reported this file as one opaque number (158MB on production)
    with no way to tell live rows from pages `prune()` had emptied.
    """
    try:
        with _lock, conn() as c:
            size = int(c.execute("PRAGMA page_size").fetchone()[0] or 0)
            pages = int(c.execute("PRAGMA page_count").fetchone()[0] or 0)
            free = int(c.execute("PRAGMA freelist_count").fetchone()[0] or 0)
            mode = int(c.execute("PRAGMA auto_vacuum").fetchone()[0] or 0)
    except sqlite3.Error as e:
        return {"error": f"{type(e).__name__}"}
    return {"file_mb": round(size * pages / 1048576, 1),
            "free_pages_mb": round(size * free / 1048576, 1),
            "auto_vacuum": {0: "NONE", 1: "FULL", 2: "INCREMENTAL"}.get(mode, mode)}


def reclaim(mb: int = RECLAIM_MB_PER_PASS) -> dict:
    """Give the pages `prune()` emptied back to the volume.

    THE SAME GAP data/retention.incremental_reclaim closed for the main
    store: a DELETE moves a page to the freelist and nothing else, so the
    file sat at its high-water mark for ever on a volume billed by the
    gigabyte.

    Two shapes. A file already in INCREMENTAL mode hands back at most `mb`
    per pass. A file still in NONE (every file created before this) is
    rebuilt ONCE with VACUUM, which also switches it to INCREMENTAL because
    `conn()` set the pragma first -- but only when there is enough free
    space to be worth the pause.
    """
    try:
        with _step() as c:
            if c is None:
                return {"freed_mb": 0.0, "why": "closing"}
            size = int(c.execute("PRAGMA page_size").fetchone()[0] or 0)
            free = int(c.execute("PRAGMA freelist_count").fetchone()[0] or 0)
            mode = int(c.execute("PRAGMA auto_vacuum").fetchone()[0] or 0)
            if not size or not free:
                return {"freed_mb": 0.0, "mode": mode}
            # The ONE long hold left here, once per file: a rebuild cannot
            # be cut into steps. Production's file is INCREMENTAL already
            # (/health `legacy_db`, 2026-10-21), so it never comes back.
            if mode != 2:
                if free * size < REBUILD_MIN_FREE_MB * 1048576:
                    return {"freed_mb": 0.0, "mode": mode,
                            "why": "too little free space to justify a rebuild"}
                # Outside any transaction: `conn()` commits at the end of
                # every block, so nothing is open here, and VACUUM refuses
                # to run inside one.
                c.commit()
                # SET HERE, not only in conn(). VACUUM rebuilds into whatever
                # mode the connection currently holds, and relying on the
                # first-open pragma meant anything that touched it since
                # would silently rebuild back into NONE -- a full pause that
                # left the file unable to reclaim again.
                c.execute("PRAGMA auto_vacuum=INCREMENTAL")
                c.execute("VACUUM")
                after = int(c.execute("PRAGMA freelist_count").fetchone()[0] or 0)
                return {"freed_mb": round(max(0, free - after) * size / 1048576, 1),
                        "mode": int(c.execute("PRAGMA auto_vacuum").fetchone()[0] or 0),
                        "rebuilt": True}
        pages = min(free, max(1, int(mb) * 1048576 // size))
        # Measured PER HOLD, the file's page count either side of each step
        # (`retention.incremental_reclaim`'s review, 2026-10-21): the
        # freelist before the first step and after the last counted the
        # webhook's inserts between steps -- pages reused, not handed back
        # -- and its deletes against it.
        left, freed = pages, 0
        while left > 0:
            n = min(left, RECLAIM_STEP_PAGES)
            with _step() as c:
                if c is None:
                    break               # closing: what was freed stands
                before = c.execute("PRAGMA page_count").fetchone()
                # FETCHED, not just executed: SQLite frees one page per STEP
                # of this pragma, and an undriven statement frees nothing.
                # The main store measured 1052 pages left by execute()
                # alone, 52 with fetchall().
                c.execute(f"PRAGMA incremental_vacuum({n})").fetchall()
                after = c.execute("PRAGMA page_count").fetchone()
            # `is None`, not `or`: an unread count is not a zero one.
            if before is not None and after is not None:
                freed += max(0, int(before[0]) - int(after[0]))
            left -= n
            if left:
                time.sleep(STEP_PAUSE_S)
        return {"freed_mb": round(freed * size / 1048576, 1), "mode": 2}
    except sqlite3.Error as e:
        return {"freed_mb": 0.0, "error": f"{type(e).__name__}: {e}"}


def stats(hours: int = 24):
    cutoff = int(time.time()) - hours * 3600
    with _lock, conn() as c:
        ev = c.execute("SELECT COUNT(*) n FROM events WHERE ts>=?", (cutoff,)).fetchone()["n"]
        al = c.execute("SELECT COUNT(*) n FROM alerts WHERE ts>=?", (cutoff,)).fetchone()["n"]
    return {"events": ev, "alerts": al, "hours": hours}


# --- the notification ledger -------------------------------------------------
#
# Every unsolicited message is claimed here before it is sent, and the row says
# afterwards whether it went and, if not, why. Two questions nobody could answer
# before: "why did this send?" and "why did that one not?". The unique key on
# (chat_id, event_id) is also the dedup: one semantic event reaches a chat once,
# however many providers or retries report it.

def notify_claim(chat_id, event_id: str, kind: str, *, entity=None,
                 user_id=None, subscription=None, version=None) -> int | None:
    """Claim the right to send `event_id` to `chat_id`. None if already claimed."""
    now = int(time.time())
    with _lock, conn() as c:
        cur = c.execute(
            "INSERT OR IGNORE INTO notifications(chat_id,user_id,entity,type,"
            "subscription,subscription_version,event_id,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (int(chat_id), user_id, entity, kind, subscription, version,
             str(event_id), now))
        return cur.lastrowid if cur.rowcount else None


def notify_sent(nid: int) -> None:
    with _lock, conn() as c:
        c.execute("UPDATE notifications SET sent_at=? WHERE id=?",
                  (int(time.time()), nid))


def notify_suppressed(nid: int, reason: str) -> None:
    with _lock, conn() as c:
        c.execute("UPDATE notifications SET suppressed_at=?, suppression_reason=? "
                  "WHERE id=?", (int(time.time()), str(reason)[:200], nid))


def notify_skip(chat_id, event_id: str, kind: str, reason: str, **kw) -> None:
    """Record a notification that was decided against before any claim."""
    nid = notify_claim(chat_id, event_id, kind, **kw)
    if nid:
        notify_suppressed(nid, reason)


def notified_any(chat_id, event_ids) -> bool:
    """Did any of these events actually REACH this chat? One indexed read.

    For a tracked confluence: a card at this tier or higher already sent in
    this window (or the last) means the room has been told, and a window
    boundary is not a reason to tell it again."""
    ids = [str(e) for e in event_ids or () if e]
    if not ids:
        return False
    marks = ",".join("?" for _ in ids)
    with _lock, conn() as c:
        r = c.execute(
            f"SELECT 1 FROM notifications WHERE chat_id=? AND event_id IN "
            f"({marks}) AND sent_at IS NOT NULL LIMIT 1",
            (int(chat_id), *ids)).fetchone()
    return bool(r)


def notifications(limit: int = 100, chat_id=None) -> list[dict]:
    q = "SELECT * FROM notifications"
    args: tuple = ()
    if chat_id is not None:
        q, args = q + " WHERE chat_id=?", (int(chat_id),)
    with _lock, conn() as c:
        rows = c.execute(q + " ORDER BY id DESC LIMIT ?", args + (int(limit),))
        return [dict(r) for r in rows.fetchall()]
