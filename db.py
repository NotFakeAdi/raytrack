"""SQLite state: dedup, cluster windows, alert cooldowns."""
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
CREATE TABLE IF NOT EXISTS alerts (
  mint TEXT NOT NULL, kind TEXT NOT NULL, ts INTEGER NOT NULL,
  wallets INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_alerts_mint_ts ON alerts(mint, ts);
CREATE TABLE IF NOT EXISTS seen (sig TEXT PRIMARY KEY, ts INTEGER NOT NULL);
"""

@contextmanager
def conn():
    """sqlite3's own context manager commits but never closes -- do both."""
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()

def init():
    with _lock, conn() as c:
        c.executescript(SCHEMA)

def mark_seen(sig: str) -> bool:
    """True if this signature is new (we should process it)."""
    with _lock, conn() as c:
        try:
            c.execute("INSERT INTO seen(sig, ts) VALUES(?,?)", (sig, int(time.time())))
            return True
        except sqlite3.IntegrityError:
            return False

def record(sig, wallet, mint, side, sol, ts):
    with _lock, conn() as c:
        c.execute(
            "INSERT OR IGNORE INTO events(sig,wallet,mint,side,sol,ts) VALUES(?,?,?,?,?,?)",
            (sig, wallet, mint, side, sol, ts))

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

def prune(days: int = 7):
    cutoff = int(time.time()) - days * 86400
    with _lock, conn() as c:
        c.execute("DELETE FROM events WHERE ts<?", (cutoff,))
        c.execute("DELETE FROM seen   WHERE ts<?", (cutoff,))
        c.execute("DELETE FROM alerts WHERE ts<?", (cutoff,))

def stats(hours: int = 24):
    cutoff = int(time.time()) - hours * 3600
    with _lock, conn() as c:
        ev = c.execute("SELECT COUNT(*) n FROM events WHERE ts>=?", (cutoff,)).fetchone()["n"]
        al = c.execute("SELECT COUNT(*) n FROM alerts WHERE ts>=?", (cutoff,)).fetchone()["n"]
    return {"events": ev, "alerts": al, "hours": hours}
