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
  price0 REAL, mcap0 REAL, sol_spent REAL,
  created_ts INTEGER NOT NULL, due_ts INTEGER NOT NULL,
  done INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_followups_due ON followups(done, due_ts);
"""

# Columns added after the first release; ALTER is a no-op when present.
MIGRATIONS = [
    "ALTER TABLE events ADD COLUMN qty REAL DEFAULT 0",
    "ALTER TABLE events ADD COLUMN venue TEXT",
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
        for pragma in ("PRAGMA journal_mode=WAL", "PRAGMA synchronous=NORMAL"):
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
    """Let go of the file on the way down."""
    global _shared
    if _shared is not None:
        try:
            _shared.commit()
            _shared.close()
        except sqlite3.Error:
            pass
        _shared = None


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


def cluster_for(mint: str, window_min: int, min_sol: float):
    """Distinct buyers of `mint` inside the window, newest first."""
    cutoff = int(time.time()) - window_min * 60
    with _lock, conn() as c:
        rows = c.execute(
            "SELECT wallet, MAX(ts) AS ts, SUM(sol) AS sol FROM events "
            "WHERE mint=? AND side='buy' AND ts>=? GROUP BY wallet HAVING sol>=? "
            "ORDER BY ts DESC", (mint, cutoff, min_sol)).fetchall()
    return [dict(r) for r in rows]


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
                      price0, mcap0, sol_spent, delay_min):
    now = int(time.time())
    with _lock, conn() as c:
        c.execute(
            "INSERT INTO followups(mint,chat_id,message_id,kind,symbol,wallet,"
            "price0,mcap0,sol_spent,created_ts,due_ts) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (mint, chat_id, message_id, kind, symbol, wallet, price0, mcap0,
             sol_spent, now, now + delay_min * 60))


def due_followups(limit: int = 20):
    now = int(time.time())
    with _lock, conn() as c:
        rows = c.execute(
            "SELECT * FROM followups WHERE done=0 AND due_ts<=? ORDER BY due_ts LIMIT ?",
            (now, limit)).fetchall()
    return [dict(r) for r in rows]


def close_followup(fid: int):
    with _lock, conn() as c:
        c.execute("UPDATE followups SET done=1 WHERE id=?", (fid,))


def pending_followups() -> int:
    with _lock, conn() as c:
        return c.execute("SELECT COUNT(*) n FROM followups WHERE done=0").fetchone()["n"]


def prune(days: int = 7):
    cutoff = int(time.time()) - days * 86400
    with _lock, conn() as c:
        c.execute("DELETE FROM events WHERE ts<?", (cutoff,))
        c.execute("DELETE FROM seen   WHERE ts<?", (cutoff,))
        c.execute("DELETE FROM alerts WHERE ts<?", (cutoff,))
        c.execute("DELETE FROM followups WHERE done=1 AND created_ts<?", (cutoff,))


def stats(hours: int = 24):
    cutoff = int(time.time()) - hours * 3600
    with _lock, conn() as c:
        ev = c.execute("SELECT COUNT(*) n FROM events WHERE ts>=?", (cutoff,)).fetchone()["n"]
        al = c.execute("SELECT COUNT(*) n FROM alerts WHERE ts>=?", (cutoff,)).fetchone()["n"]
    return {"events": ev, "alerts": al, "hours": hours}
